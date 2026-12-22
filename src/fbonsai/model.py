"""Filesystem model: scanning, sorting, filtering and child counting."""

import mimetypes
import os
import queue
import stat
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .width import sanitize

COUNT_CAP = 1000
COUNT_BUDGET = 0.030  # seconds of synchronous counting per directory load
NET_FS = {"nfs", "nfs4", "cifs", "smb3", "smbfs", "sshfs", "fuse.sshfs", "9p", "afs", "fuse.rclone", "davfs", "fuse.s3fs"}

ARCHIVE_EXT = {
    ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".zst", ".7z", ".rar", ".lz", ".lzma", ".deb", ".rpm", ".apk", ".jar", ".iso",
}


@dataclass
class Entry:
    name: str  # raw name (may contain surrogateescape'd bytes)
    path: str
    is_dir: bool = False
    is_link: bool = False
    broken: bool = False
    hidden: bool = False
    special: str = ""  # 'b','c','s','p' for device/socket/fifo
    executable: bool = False
    size: int = 0
    mtime: float = 0.0
    mode: int = 0
    uid: int = -1
    gid: int = -1
    cnt: Optional[int] = None  # dirs: number of children (capped), None = unknown yet
    unreadable: bool = False
    err: str = ""  # why the entry could not be stat'ed / listed (shown instead of "permission denied")
    _kind: Optional[str] = field(default=None, repr=False, compare=False)

    @property
    def disp(self) -> str:
        return sanitize(self.name)

    @property
    def kind(self) -> str:
        # cached: mimetypes.guess_type is far too slow to call for every leaf on every frame
        k = self._kind
        if k is None:
            k = self._kind = self._guess_kind()
        return k

    def _guess_kind(self) -> str:
        if self.is_dir:
            return "dir"
        if self.special:
            return "special"
        if self.is_link:
            return "link"
        if self.executable:
            return "exec"
        low = self.name.lower()
        ext = os.path.splitext(low)[1]
        if ext in ARCHIVE_EXT or low.endswith((".tar.gz", ".tar.xz", ".tar.bz2", ".tar.zst")):
            return "archive"
        mt = mimetypes.guess_type(self.name)[0] or ""
        if mt.startswith(("image/", "video/", "audio/")):
            return "media"
        return "file"

    @property
    def glyph(self) -> str:
        if self.special:  # device / socket / fifo use their b/c/s/p letter (panel only)
            return self.special
        return {"link": "@", "exec": "*", "media": "%", "archive": "#"}.get(self.kind, "&")


def _netfs_mounts() -> List[str]:
    out = []
    try:
        with open("/proc/mounts", "rb") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 3 and parts[2].decode(errors="replace") in NET_FS:
                    out.append(os.fsdecode(parts[1]).replace("\\040", " "))
    except OSError:
        pass
    return out


_NETFS = None


def on_netfs(path: str) -> bool:
    global _NETFS
    if _NETFS is None:
        _NETFS = _netfs_mounts()
    for m in _NETFS:
        if path == m or path.startswith(m.rstrip("/") + "/"):
            return True
    return False


def count_children(path: str, cap: int = COUNT_CAP) -> Optional[int]:
    """Number of entries in a directory (capped). Raises PermissionError / OSError."""
    n = 0
    with os.scandir(path) as it:
        for _ in it:
            n += 1
            if n >= cap:
                break
    return n


def _make_entry(de: "os.DirEntry") -> Entry:
    e = Entry(name=de.name, path=de.path, hidden=de.name.startswith("."))
    try:
        e.is_link = de.is_symlink()
    except OSError:
        pass
    try:
        st = de.stat(follow_symlinks=True)
    except OSError:
        try:
            st = de.stat(follow_symlinks=False)
        except OSError as ex:
            # e.g. ENAMETOOLONG / EACCES on the entry itself: still classify it from d_type
            # (DirEntry.is_dir needs no syscall when the kernel filled d_type) instead of
            # silently turning a directory into a file.
            e.err = ex.strerror or "cannot stat"
            try:
                e.is_dir = de.is_dir(follow_symlinks=False)
            except OSError:
                pass
            e.unreadable = e.is_dir
            return e
        e.broken = e.is_link
    e.mode = st.st_mode
    e.size = st.st_size
    e.mtime = st.st_mtime
    e.uid = st.st_uid
    e.gid = st.st_gid
    m = st.st_mode
    if stat.S_ISDIR(m) and not e.broken:
        e.is_dir = True
    elif stat.S_ISBLK(m):
        e.special = "b"
    elif stat.S_ISCHR(m):
        e.special = "c"
    elif stat.S_ISSOCK(m):
        e.special = "s"
    elif stat.S_ISFIFO(m):
        e.special = "p"
    elif stat.S_ISREG(m) and m & 0o111:
        e.executable = True
    return e


def scan(path: str) -> List[Entry]:
    """Read a directory. Raises PermissionError/OSError when it cannot be listed."""
    entries = []
    with os.scandir(path) as it:
        for de in it:
            entries.append(_make_entry(de))
    return entries


SORTS = ("name", "mtime", "size")


def sort_key(sort: str):
    def name_key(e: Entry):
        return (e.hidden, e.name.casefold(), e.name)

    if sort == "mtime":
        return lambda e: (-e.mtime, name_key(e))
    if sort == "size":
        return lambda e: (-(e.cnt or 0) if e.is_dir else -e.size, name_key(e))
    return name_key


def matches(name: str, flt: str) -> bool:
    if not flt:
        return True
    if any(c.isupper() for c in flt):  # smartcase
        return flt in name
    return flt.casefold() in name.casefold()


def matcher(flt: str):
    """matches() with the smartcase decision and casefold of the filter done once."""
    if any(c.isupper() for c in flt):
        return lambda name: flt in name
    f = flt.casefold()
    return lambda name: f in name.casefold()


@dataclass
class Listing:
    path: str
    dirs: List[Entry] = field(default_factory=list)
    # panel list: regular files + links, then specials (devices / sockets / fifos) at the end, so
    # files[:len(tree_files)] == tree_files and an index into the crown is also an index here
    files: List[Entry] = field(default_factory=list)
    total: int = 0
    tree_files: List[Entry] = field(default_factory=list)  # what the crown draws: no specials
    tree_size: int = 0  # total size of tree_files

    @property
    def nspecial(self) -> int:
        return len(self.files) - len(self.tree_files)


class SortCache:
    """Remembers the sorted (unfiltered) order of one entries list, so that typing a filter
    or toggling hidden files only filters (O(n)) instead of re-sorting (O(n log n))."""

    def __init__(self) -> None:
        self.key: Optional[tuple] = None
        self.entries: Optional[List[Entry]] = None
        self.val: Optional[tuple] = None
        self.version = 0  # bump when sort keys change (child counts arrived)

    def get(self, entries: List[Entry], sort: str):
        key = (sort, len(entries), self.version)
        if self.entries is not entries or self.key != key:
            k = sort_key(sort)
            dirs = sorted((e for e in entries if e.is_dir), key=k)
            files = sorted((e for e in entries if not e.is_dir and not e.special), key=k)
            spec = sorted((e for e in entries if not e.is_dir and e.special), key=k)
            self.entries, self.key, self.val = entries, key, (dirs, files, spec)
        return self.val


def make_listing(path: str, entries: List[Entry], show_hidden: bool, sort: str, flt: str,
                 cache: Optional[SortCache] = None) -> Listing:
    if cache is None:
        cache = SortCache()
    sdirs, sfiles, sspec = cache.get(entries, sort)

    if not flt:
        if show_hidden:
            dirs, files, spec = list(sdirs), list(sfiles), list(sspec)
        else:
            dirs = [e for e in sdirs if not e.hidden]
            files = [e for e in sfiles if not e.hidden]
            spec = [e for e in sspec if not e.hidden]
    else:
        m = matcher(flt)
        dirs = [e for e in sdirs if (show_hidden or not e.hidden) and m(e.name)]
        files = [e for e in sfiles if (show_hidden or not e.hidden) and m(e.name)]
        spec = [e for e in sspec if (show_hidden or not e.hidden) and m(e.name)]
    return Listing(path=path, dirs=dirs, files=files + spec, total=len(entries), tree_files=files,
                   tree_size=sum(f.size for f in files))


class Counter:
    """Counts children of directories: a small synchronous budget, the rest on a thread."""

    def __init__(self) -> None:
        self.q: "queue.Queue" = queue.Queue()
        self.results: "queue.Queue" = queue.Queue()
        # path -> ((mtime, mode), cnt, unreadable, err). The key includes the mode because
        # chmod changes ctime/mode but not mtime (a dir that became readable must be re-counted).
        self.cache: Dict[str, tuple] = {}
        self.pending = 0
        self.lock = threading.Lock()
        self.generation = 0
        t = threading.Thread(target=self._run, daemon=True)
        t.start()

    def _count(self, e: Entry):
        try:
            return count_children(e.path), False, ""
        except PermissionError:
            return None, True, ""
        except OSError as ex:
            return None, True, ex.strerror or "error"

    def forget(self, parent: Optional[str] = None) -> None:
        """Drop cached counts (of the children of `parent`, or all)."""
        if parent is None:
            self.cache.clear()
            return
        pre = parent.rstrip("/") + "/"
        for p in [p for p in self.cache if p.startswith(pre) and "/" not in p[len(pre):]]:
            del self.cache[p]

    def _run(self) -> None:
        while True:
            gen, e = self.q.get()
            if gen != self.generation:
                with self.lock:
                    self.pending -= 1
                continue
            cnt, bad, err = self._count(e)
            self.results.put((gen, e.path, (e.mtime, e.mode), cnt, bad, err))

    def fill(self, entries: List[Entry]) -> None:
        """Fill e.cnt for directory entries; may leave some None and count them later."""
        self.generation += 1
        # drain stale work
        while True:
            try:
                self.q.get_nowait()
                with self.lock:
                    self.pending -= 1
            except queue.Empty:
                break
        deadline = time.monotonic() + COUNT_BUDGET
        for e in entries:
            if not e.is_dir:
                continue
            if e.err:  # could not even stat it: nothing to count
                continue
            c = self.cache.get(e.path)
            if c and c[0] == (e.mtime, e.mode):
                e.cnt, e.unreadable, e.err = c[1], c[2], c[3]
                continue
            if on_netfs(e.path):
                continue
            if time.monotonic() < deadline:
                e.cnt, e.unreadable, e.err = self._count(e)
                self.cache[e.path] = ((e.mtime, e.mode), e.cnt, e.unreadable, e.err)
            else:
                with self.lock:
                    self.pending += 1
                self.q.put((self.generation, e))

    def poll(self, entries: List[Entry]) -> bool:
        """Apply finished background counts. Returns True when something changed."""
        changed = False
        by_path = None
        while True:
            try:
                gen, path, key, cnt, bad, err = self.results.get_nowait()
            except queue.Empty:
                break
            with self.lock:
                self.pending -= 1
            self.cache[path] = (key, cnt, bad, err)
            if gen != self.generation:
                continue
            if by_path is None:
                by_path = {e.path: e for e in entries}
            e = by_path.get(path)
            if e is not None:
                e.cnt, e.unreadable, e.err = cnt, bad, err
                changed = True
        return changed

    @property
    def busy(self) -> bool:
        with self.lock:
            return self.pending > 0


def is_text_file(path: str) -> bool:
    """text/* mimetype or (<= 1 MiB), and no NUL byte in the first 8 KiB either way: a
    'notes.txt' that is really binary is not handed to the editor / previewed as text."""
    mt = mimetypes.guess_type(path)[0] or ""
    text_mt = mt.startswith("text/")
    try:
        if not text_mt and os.path.getsize(path) > 1 << 20:
            return False
        with open(path, "rb") as f:
            chunk = f.read(8192)
    except OSError:
        return text_mt
    return b"\0" not in chunk


def preview_dir(path: str, limit: int = 200):
    """Return (dirs, files) names of a child directory for the panel, or raise OSError."""
    dirs, files = [], []
    with os.scandir(path) as it:
        for i, de in enumerate(it):
            if i >= limit:
                break
            try:
                (dirs if de.is_dir() else files).append(de.name)
            except OSError:
                files.append(de.name)
    key = lambda n: (n.startswith("."), n.casefold())  # noqa: E731
    return sorted(dirs, key=key), sorted(files, key=key)


def preview_text(path: str, max_lines: int, width: int) -> List[str]:
    try:
        with open(path, "rb") as f:
            data = f.read(16384)
    except OSError as ex:
        return [f"[{ex.strerror}]"]
    if b"\0" in data[:8192]:
        return []
    text = data.decode("utf-8", errors="replace")
    lines = []
    for ln in text.splitlines()[:max_lines]:
        lines.append(sanitize(ln.replace("\t", "    ")))
    return lines


def human(n: float) -> str:
    for unit in ("B", "K", "M", "G", "T"):
        if n < 1024 or unit == "T":
            if unit == "B":
                return f"{int(n)}B"
            return f"{n:.1f}{unit}" if n < 10 else f"{n:.0f}{unit}"
        n /= 1024
    return f"{n:.0f}P"
