"""Side panel / floating box contents."""

import grp
import os
import pwd
import stat
import time
from typing import List, Tuple

from .model import Entry, human, is_text_file, preview_dir, preview_text
from .scene import BOLD, DIM, LEAF_BRIGHT, LEAF_DARK, REVERSE, TEXT
from .width import dw, pad, sanitize, truncate_end, truncate_mid

LABEL = 7
Line = Tuple[str, int]  # (text, style); text == "-" draws a separator

_users: dict = {}
_groups: dict = {}


def user(uid: int) -> str:
    if uid not in _users:
        try:
            _users[uid] = pwd.getpwuid(uid).pw_name
        except (KeyError, OverflowError):
            _users[uid] = str(uid)
    return _users[uid]


def group(gid: int) -> str:
    if gid not in _groups:
        try:
            _groups[gid] = grp.getgrgid(gid).gr_name
        except (KeyError, OverflowError):
            _groups[gid] = str(gid)
    return _groups[gid]


def fmt_time(t: float, short: bool = False) -> str:
    if not t:
        return "?"
    return time.strftime("%m-%d %H:%M" if short else "%Y-%m-%d %H:%M", time.localtime(t))


def count_str(e: Entry) -> str:
    if e.err:
        return "? items"
    if e.unreadable:
        return "no access"
    if e.cnt is None:
        return "? items"
    return f"{e.cnt}{'+' if e.cnt >= 1000 else ''} item{'s' if e.cnt != 1 else ''}"


class PreviewCache:
    def __init__(self) -> None:
        self.dirs: dict = {}

    def clear(self) -> None:
        self.dirs.clear()

    def dir(self, e: Entry):
        key = (e.path, e.mtime, e.mode)  # mode: a chmod does not touch mtime
        if key not in self.dirs:
            try:
                self.dirs[key] = preview_dir(e.path)
            except PermissionError:
                self.dirs[key] = "permission denied"
            except OSError as ex:
                self.dirs[key] = ex.strerror or "error"
            if len(self.dirs) > 256:
                self.dirs.pop(next(iter(self.dirs)))
        return self.dirs[key]


def dir_lines(e: Entry, cache: PreviewCache, width: int, height: int, show_hidden: bool = True) -> List[Line]:
    out: List[Line] = []
    if e.err:
        out.append((e.err, TEXT | DIM))
        return out
    res = cache.dir(e)
    if isinstance(res, str):
        out.append((res, TEXT | DIM))
        return out
    dirs, files = res  # the cache keeps the unfiltered names: toggling '.' needs no rescan
    if not show_hidden:
        dirs = [n for n in dirs if not n.startswith(".")]
        files = [n for n in files if not n.startswith(".")]
    n = len(dirs) + len(files)
    out.append((f"{n} item{'' if n == 1 else 's'}: {len(dirs)}d {len(files)}f", TEXT))
    out.append((f"mod {fmt_time(e.mtime)}", TEXT))
    if e.is_link:
        try:
            out.append(("-> " + sanitize(os.readlink(e.path)), TEXT | DIM))
        except OSError:
            pass
    out.append(("-", TEXT))
    names = [(sanitize(n) + "/", LABEL | BOLD) for n in dirs] + [(sanitize(n), LABEL) for n in files]
    room = height - len(out)
    if not names:
        out.append(("(empty)", TEXT | DIM))
    for i, (n, st) in enumerate(names):
        if i == room - 1 and len(names) > room:
            out.append(("...", TEXT))
            break
        out.append((truncate_end(n, width), st | (DIM if n.startswith(".") else 0)))
    return out


def file_lines(files: List[Entry], cur: int, focused: bool, width: int, height: int) -> List[Line]:
    """File list (+ preview of the focused file in the lower half when focused)."""
    out: List[Line] = []
    if not files:
        return [("(no files)", TEXT | DIM)]
    list_h = height
    prev: List[Line] = []
    if focused and height >= 8:
        f = files[cur]
        list_h = max(3, height // 2)
        ph = height - list_h - 1
        if f.special:
            prev = [({"b": "block device", "c": "char device", "s": "socket", "p": "fifo"}[f.special], TEXT | DIM)]
        elif f.broken:
            prev = [("broken symlink", TEXT | DIM)]
        elif f.err:
            prev = [(f.err, TEXT | DIM)]
        elif is_text_file(f.path):
            txt = preview_text(f.path, ph, width)
            if txt:
                prev = [(truncate_end(t, width), TEXT) for t in txt]
            elif f.size > 0:  # NUL bytes in the first 8 KiB: binary after all
                prev = [(f"binary  {human(f.size)}", TEXT | DIM)]
            else:
                prev = [("(empty)", TEXT | DIM)]
        else:
            prev = [(f"binary  {human(f.size)}", TEXT | DIM)]
        prev = prev[:ph]
    top = 0
    if len(files) > list_h:
        top = max(0, min(cur - list_h // 2, len(files) - list_h))
    for i in range(top, min(len(files), top + list_h)):
        f = files[i]
        size = f.special if f.special else ("?" if f.err else human(f.size))
        nw = max(1, width - 2 - dw(size) - 1)
        name = truncate_mid(f.disp, nw)
        text = f.glyph + " " + pad(name, nw) + " " + size
        st = LABEL
        if f.hidden or f.broken:
            st = TEXT | DIM
        if focused and i == cur:
            st = LABEL | REVERSE | BOLD
        out.append((text, st))
    if prev:
        out.append(("-", TEXT))
        out.extend(prev)
    return out


def leaf_style(e: Entry) -> int:
    return LEAF_BRIGHT if e.executable else LEAF_DARK


def entry_status(e: Entry, drop: int = 0) -> str:
    """ls -l-ish status text. drop: 0 full, 1 no group, 2 short date, 3 no owner."""
    mode = stat.filemode(e.mode) if e.mode else "?" * 10
    parts = [mode]
    if drop < 3:
        parts.append(user(e.uid) if e.uid >= 0 else "?")
    if drop < 1:
        parts.append(group(e.gid) if e.gid >= 0 else "?")
    if e.is_dir:
        parts.append(" " + count_str(e))
    elif e.err:
        parts.append(" ?")
    else:
        parts.append(" " + (human(e.size) if not e.special else e.special))
    parts.append(" " + fmt_time(e.mtime, short=drop >= 2))
    if e.err:
        parts.append(" (" + e.err + ")")
    return " ".join(parts)
