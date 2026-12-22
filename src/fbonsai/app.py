"""Interactive application: state, event loop and key handling."""

import curses
import errno
import os
import random
import time
from typing import List, Optional

from . import opener, wind
from . import width as _width
from .layout import LABEL, layout, pretty_path, tree_width
from .model import SORTS, Counter, Entry, SortCache, human, make_listing, scan
from .panel import PreviewCache, dir_lines, entry_status, file_lines
from .render_curses import animate, draw_box, draw_cells, safe_addstr
from .scene import BOLD, CONT, ERROR, FILE_BASE, FILES, TEXT, Scene
from .theme import Theme
from .width import dw, sanitize, truncate_end, truncate_left, truncate_mid

KEY_ESC = 27
CTRL = lambda c: ord(c) & 0x1F  # noqa: E731

HELP = [
    ("k / Up", "climb: select the branch above (top = files crown)"),
    ("j / Down", "select the branch below"),
    ("[ / ]", "jump to the nearest branch on the left / right"),
    ("l / Right / Enter", "climb into the branch (enter dir) / file list"),
    ("h / Left / Bksp", "climb down to the parent dir"),
    ("gg / G", "top (crown) / lowest branch"),
    ("^u ^d PgUp PgDn", "move half a screen"),
    ("~", "go to $HOME"),
    (".", "toggle hidden files"),
    ("/", "prune: live filter (Esc clears)"),
    ("s", "cycle sort: name / mtime / size"),
    ("R", "reload"),
    ("B", "grow a different-looking tree (new seed)"),
    ("i", "toggle info panel"),
    ("w", "toggle the wind (leaves sway slowly)"),
    ("e / o", "files: open with $EDITOR / xdg-open"),
    ("q", "quit and cd here (with shell function)"),
    ("Q / ^c", "quit without cd"),
]


class App:
    def __init__(self, stdscr, start: str, opts) -> None:
        self.scr = stdscr
        self.opts = opts
        self.theme = Theme(opts.color)
        self.home = os.path.expanduser("~")
        self.counter = Counter()
        self.preview = PreviewCache()
        self.sorter = SortCache()
        self.cwd = start
        self._real = self._realpath(start)
        self.entries: List[Entry] = []
        self.show_hidden = opts.hidden
        self.sort = "name"
        self.flt = ""
        self.seed = opts.seed
        self.sel: Optional[int] = 0
        self.sel_name: Optional[str] = None
        self.cam = 0
        self.focus = "tree"  # or "files"
        self.fcur = 0
        self.fname: Optional[str] = None  # name under the file cursor (survives reload / sort / filter)
        self.files_focus_saved = False  # file-list focus folded into the sapling column
        self.panel_on = True
        self.float_on = False
        self.help_on = False
        self.editing = False  # editing the filter
        self.edit_buf = ""
        self.saved_flt = ""
        self.saved_sel: Optional[str] = None
        self.msg = ""
        self.msg_err = False
        self.msg_until = 0.0
        self.pending_g = False
        self.result: Optional[str] = None  # cwd to hand to the shell on q
        self.scene: Optional[Scene] = None
        self.animate_next = False
        self.wind_on = not getattr(opts, "no_wind", False)
        self.wind_sig = None

    # ------------------------------------------------------------------ data
    @staticmethod
    def _realpath(path: str) -> str:
        try:
            return os.path.realpath(path)
        except OSError:
            return path

    def load(self, path: str, select_name: Optional[str] = None, anim: bool = False) -> bool:
        try:
            entries = scan(path)
        except PermissionError:
            self.say(f"permission denied: {sanitize(os.path.basename(path.rstrip('/')) or path)}", err=True)
            return False
        except OSError as ex:
            self.say(f"{ex.strerror or 'error'}: {sanitize(path)}", err=True)
            return False
        if path != self.cwd:
            self.flt = ""
            self.cam = 0
            self.focus = "tree"
            self.fcur = 0
            self.fname = None
            self.files_focus_saved = False
            if select_name is None:
                self.sel_name = None  # a new dir starts at branch 0 (only h re-selects)
        self.cwd = path
        self._real = self._realpath(path)
        self.entries = entries
        self.counter.fill(entries)
        self.relist(select_name, default_first=True)
        self.animate_next = anim and not self.opts.no_anim
        return True

    def relist(self, select_name: Optional[str] = None, default_first: bool = False) -> None:
        """Rebuild the listing (filter / hidden / sort changed) and restore the selection by name.
        Cheap on huge dirs: the sorted order is cached, only the filter pass is O(n)."""
        self.lst = make_listing(self.cwd, self.entries, self.show_hidden, self.sort, self.flt, self.sorter)
        dirs, tfiles = self.lst.dirs, self.lst.tree_files
        name = select_name if select_name is not None else self.sel_name
        idx = None
        if name is not None and name != "\0FILES":
            for i, d in enumerate(dirs):
                if d.name == name:
                    idx = i
                    break
        found = True
        if idx is not None:
            self.sel = idx
        elif name == "\0FILES" and tfiles:
            self.sel = FILES
        else:
            found = name is None
            if default_first or self.sel is None:
                self.sel = 0 if dirs else (FILES if tfiles else None)
            elif 0 <= self.sel < FILE_BASE and dirs:
                self.sel = min(self.sel, len(dirs) - 1)
            else:
                self.sel = FILES if tfiles else (0 if dirs else None)
        self.restore_fcur()
        if self.focus == "files" and not self.lst.files:
            self.focus = "tree"  # nothing left to focus (filter / hidden): never trap the cursor
        if found:
            # a fallback selection (wanted node filtered out) is not remembered, so clearing the
            # filter or showing hidden files again brings the old selection back
            self.remember()

    def restore_fcur(self) -> None:
        files = self.lst.files
        if self.fname is not None:
            for i, f in enumerate(files):
                if f.name == self.fname:
                    self.fcur = i
                    return
        self.fcur = max(0, min(self.fcur, len(files) - 1))

    def set_fcur(self, i: int) -> None:
        files = self.lst.files
        if not files:
            self.fcur = 0
            return
        self.fcur = max(0, min(len(files) - 1, i))
        self.fname = files[self.fcur].name

    def remember(self) -> None:
        if self.sel is not None and 0 <= self.sel < len(self.lst.dirs):
            self.sel_name = self.lst.dirs[self.sel].name
        elif self.sel == FILES or (self.sel is not None and self.sel >= FILE_BASE):
            self.sel_name = "\0FILES"

    def say(self, text: str, err: bool = False, secs: float = 2.0) -> None:
        self.msg, self.msg_err, self.msg_until = text, err, time.monotonic() + secs

    @property
    def real(self) -> str:
        return self._real

    # ---------------------------------------------------------------- layout
    def sapling_mode(self, W: int, H: int) -> bool:
        return W < 40 or H < 12

    def compute(self) -> Scene:
        H, W = self.scr.getmaxyx()
        tfiles = self.lst.tree_files
        if self.focus == "files" and not self.lst.files:
            self.focus = "tree"
        # map the selection between tree mode and sapling mode; fcur stays the one source of
        # truth for "which file", so sel and fcur can never disagree
        if self.sapling_mode(W, H):
            if self.focus == "files":  # the file list is part of the sapling column
                self.focus = "tree"
                self.files_focus_saved = True
                self.sel = FILES
            if self.sel == FILES or (self.sel is not None and self.sel >= FILE_BASE):
                if tfiles:
                    j = self.fcur if self.sel == FILES else self.sel - FILE_BASE
                    j = max(0, min(len(tfiles) - 1, j))
                    if j != self.fcur:
                        self.set_fcur(j)
                    self.sel = FILE_BASE + j
                else:
                    self.sel = 0 if self.lst.dirs else None
                    self.files_focus_saved = False
        else:
            if self.sel is not None and self.sel >= FILE_BASE:
                self.set_fcur(self.sel - FILE_BASE)
                self.sel = FILES if tfiles else (0 if self.lst.dirs else None)
                if self.files_focus_saved and self.lst.files:
                    self.focus = "files"
            self.files_focus_saved = False
        sc = layout(self.real, self.lst.dirs, tfiles, W, H, sel=self.sel, cam=self.cam, seed=self.seed,
                    panel=self.panel_on, home=self.home)
        self.cam = sc.cam
        self.scene = sc
        return sc

    # ----------------------------------------------------------------- drawing
    def selected_entry(self) -> Optional[Entry]:
        if self.sel is None:
            return None
        if 0 <= self.sel < len(self.lst.dirs):
            return self.lst.dirs[self.sel]
        if self.sel >= FILE_BASE and self.sel - FILE_BASE < len(self.lst.tree_files):
            return self.lst.tree_files[self.sel - FILE_BASE]
        return None

    def draw_header(self, W: int) -> None:
        nd, nf, nsp = len(self.lst.dirs), len(self.lst.tree_files), self.lst.nspecial
        files_part = f"{nf} file{'s' if nf != 1 else ''}" + (f" +{nsp} special" if nsp else "")
        parts = [f"{nd} dir{'s' if nd != 1 else ''}", files_part,
                 f".:{'on' if self.show_hidden else 'off'}", f"sort:{self.sort}"]
        if self.flt:
            parts.append("/" + sanitize(self.flt))
        left_min = 10 + 12
        drop = [3, 2, 1]
        right = "  ".join(parts)
        while dw(right) + 1 > W - left_min and drop:
            i = drop.pop(0)
            parts[i] = ""
            right = "  ".join(p for p in parts if p)
        path = pretty_path(self.real, self.home)  # same path as the pot (and as what q writes)
        room = W - dw(right) - 2 - 10
        left = " fbonsai  "
        safe_addstr(self.scr, 0, 0, left, self.theme(LABEL | BOLD))
        safe_addstr(self.scr, 0, dw(left), truncate_left(path, max(4, room)), self.theme(LABEL))
        if dw(right) + 1 < W - dw(left) - 4:
            safe_addstr(self.scr, 0, W - dw(right) - 1, right, self.theme(TEXT))

    def status_left(self, width: int) -> str:
        sc = self.scene
        if self.focus == "files" and self.lst.files:
            f = self.lst.files[self.fcur]
            for drop in range(4):
                s = entry_status(f, drop) + "  "
                if dw(s) + 8 < width:
                    return " " + s + truncate_mid(f.disp, max(4, width - dw(s) - 2))
            return " " + truncate_mid(f.disp, width - 2)
        if self.sel == FILES:
            n = len(self.lst.tree_files)  # what the crown counts
            ns = self.lst.nspecial
            extra = f" +{ns} special" if ns else ""
            return f" {n} file{'s' if n != 1 else ''}{extra}  {human(self.lst.tree_size)}  (l: browse files)"
        e = self.selected_entry()
        if e is None:
            if sc and sc.mode == "tiny":
                return ""
            return " (empty directory)" if not self.lst.total else " (nothing shown: . toggles hidden, Esc clears filter)"
        for drop in range(4):
            s = " " + entry_status(e, drop)
            if dw(s) <= width:
                return s
        return " " + truncate_mid(e.disp, width - 2)

    def draw_status(self, W: int, H: int) -> None:
        y = H - 1
        if self.editing:
            text = "/" + sanitize(self.edit_buf)
            safe_addstr(self.scr, y, 0, truncate_left(text, W - 2) + " ", self.theme(LABEL | BOLD))
            try:
                curses.curs_set(1)
                self.scr.move(y, min(W - 2, dw(truncate_left(text, W - 2))))
            except curses.error:
                pass
            return
        sc = self.scene
        order = sc.order if sc else []
        if self.focus == "files":
            idx = f"{self.fcur + 1}/{len(self.lst.files)}"
        elif self.sel in order:
            idx = f"{order.index(self.sel) + 1}/{len(order)}"
        else:
            idx = f"0/{len(order)}"
        right = f"{idx}  ?:help "
        if self.msg and time.monotonic() < self.msg_until:
            safe_addstr(self.scr, y, 0, truncate_end(" " + self.msg, max(1, W - dw(right) - 2)),
                        self.theme((ERROR | BOLD) if self.msg_err else (LABEL | BOLD)))
        else:
            left = self.status_left(max(1, W - dw(right) - 2))
            safe_addstr(self.scr, y, 0, truncate_end(left, max(1, W - dw(right) - 2)), self.theme(TEXT))
        safe_addstr(self.scr, y, W - dw(right) - 1, right, self.theme(TEXT))

    def panel_content(self, w: int, h: int):
        """Returns (title, right, lines) for the panel / floating box."""
        sc = self.scene
        inner = w - 4
        order = sc.order if sc else []
        if self.focus == "files" or self.sel == FILES:
            title = f"files ({len(self.lst.files)})"
            right = f"{self.fcur + 1}/{len(self.lst.files)}" if self.focus == "files" else ""
            return title, right, file_lines(self.lst.files, self.fcur, self.focus == "files", inner, h - 2)
        e = self.selected_entry()
        if e is None:
            return pretty_path(self.cwd, self.home), "", [("(empty)", TEXT)]
        right = f"{order.index(self.sel) + 1}/{len(order)}" if self.sel in order else ""
        if e.is_dir:
            return e.disp + ("@" if e.is_link else "/"), right, dir_lines(e, self.preview, inner, h - 2,
                                                                          self.show_hidden)
        return e.disp, right, file_lines([e], 0, True, inner, h - 2)

    def box(self, y: int, x: int, h: int, w: int, title: str, right: str, lines) -> None:
        """draw_box over the tree without leaving half of a wide character under its
        edges (that would shift the terminal cursor and misalign the frame)."""
        cells = self.scene.cells if self.scene else {}
        for yy in range(y, y + h):
            c = cells.get((yy, x))
            if c is not None and c[0] == CONT:  # wide char starts left of the box
                safe_addstr(self.scr, yy, x - 1, " ")
            c = cells.get((yy, x + w))
            if c is not None and c[0] == CONT:  # wide char sticks out on the right
                safe_addstr(self.scr, yy, x + w, " ")
        draw_box(self.scr, y, x, h, w, title, right, lines, self.theme)

    def draw_overlays(self) -> None:
        H, W = self.scr.getmaxyx()
        sc = self.scene
        if sc is None or sc.mode == "tiny":
            return
        if sc.panel and self.panel_on:
            x = sc.tree_w + 1
            w = W - x
            h = H - 2
            title, right, lines = self.panel_content(w, h)
            self.box(1, x, h, w, title, right, lines)
        elif self.float_on or (self.focus == "files"):
            w = min(W - 4, 40)
            h = min(H - 4, 14)
            if w >= 12 and h >= 4:
                title, right, lines = self.panel_content(w, h)
                self.box(H - 2 - h, W - w - 1, h, w, title, right, lines)
        if self.help_on:
            self.draw_help(W, H)

    def draw_help(self, W: int, H: int) -> None:
        kw = max(dw(k) for k, _ in HELP) + 2
        w = min(W - 2, kw + max(dw(d) for _, d in HELP) + 4)
        h = min(H - 2, len(HELP) + 4)
        lines = [("tree grows upward: the pot is the current dir,", TEXT), ("branches are subdirs, the crown is files", TEXT), ("-", TEXT)]
        lines += [(k.ljust(kw) + d, LABEL) for k, d in HELP]
        self.box(max(0, (H - h) // 2), max(0, (W - w) // 2), h, w, "fbonsai help", "any key", lines)

    def wind_scene(self, sc: Scene) -> Scene:
        if not self.wind_on or sc.mode in ("tiny", "sapling"):
            self.wind_sig = None
            return sc
        swayed, self.wind_sig = wind.sway(sc, time.monotonic())
        return swayed

    def wind_due(self) -> bool:
        """True when the wind has moved some leaves since the last frame."""
        sc = self.scene
        if not self.wind_on or sc is None or sc.mode in ("tiny", "sapling") or self.help_on:
            return False
        return wind.sway(sc, time.monotonic())[1] != self.wind_sig

    def render(self, recompute: bool = True) -> None:
        sc = self.compute() if recompute or self.scene is None else self.scene
        H, W = self.scr.getmaxyx()
        try:
            curses.curs_set(0)
        except curses.error:
            pass

        def before():
            self.draw_header(W)

        def after():
            self.draw_overlays()
            self.draw_status(W, H)

        if sc.mode == "tiny":
            self.scr.erase()
            msg = self.tiny_message(sc, W, H)
            safe_addstr(self.scr, H // 2, max(0, (W - dw(msg)) // 2), msg, self.theme(TEXT | BOLD))
            if self.editing:
                self.draw_status(W, H)
            self.scr.refresh()
            return
        if self.animate_next:
            self.animate_next = False
            animate(self.scr, sc, self.theme, before, after)
        self.scr.erase()
        before()
        draw_cells(self.scr, self.wind_scene(sc), self.theme)
        after()
        self.scr.refresh()

    @staticmethod
    def tiny_message(sc: Scene, W: int, H: int) -> str:
        """The too-small message, shortened so that it is never cut off."""
        for msg in (sc.message or "", f"terminal too small ({W}x{H})", f"too small {W}x{H}", "too small",
                    f"{W}x{H}", "!"):
            if msg and dw(msg) <= W - 1:
                return msg
        return ""

    # ------------------------------------------------------------- navigation
    def order(self) -> List[int]:
        return self.scene.order if self.scene else []

    def move(self, delta: int) -> None:
        if self.focus == "files":
            if self.lst.files:
                self.set_fcur(self.fcur + delta)
            return
        order = self.order()
        if not order:
            return
        i = order.index(self.sel) if self.sel in order else 0
        self.sel = order[max(0, min(len(order) - 1, i + delta))]
        if self.sel >= FILE_BASE:
            self.set_fcur(self.sel - FILE_BASE)
        self.remember()

    def jump(self, to_top: bool) -> None:
        if self.focus == "files":
            if self.lst.files:
                self.set_fcur(0 if to_top else len(self.lst.files) - 1)
            return
        order = self.order()
        if order:
            self.sel = order[-1] if to_top else order[0]
            if self.sel >= FILE_BASE:
                self.set_fcur(self.sel - FILE_BASE)
            self.remember()

    def side_jump(self, side: int) -> None:
        sc = self.scene
        if not sc or sc.mode == "sapling" or self.focus == "files":
            return
        if sc.side.get(self.sel) == side:
            return  # the closest branch of that stack is the current one: no bounce
        cur = sc.band.get(self.sel)
        cy = (cur[0] + cur[1]) / 2 if cur else sc.H
        best = None
        for node, s in sc.side.items():
            if s != side or node == self.sel:
                continue
            b = sc.band[node]
            d = abs((b[0] + b[1]) / 2 - cy)
            if best is None or d < best[0]:
                best = (d, node)
        if best:
            self.sel = best[1]
            self.remember()

    def page(self) -> int:
        """Half a screen: half the branches that are visible right now (mode / camera aware)."""
        H, _W = self.scr.getmaxyx()
        sc = self.scene
        if self.focus == "files" or (sc and sc.mode == "sapling"):
            return max(1, (H - 2) // 2)
        if not sc:
            return 1
        vis = 0
        for node, b in sc.band.items():
            if node >= 0 and min(b) >= 1 and max(b) <= H - 2:
                vis += 1
        return max(1, vis // 2)

    def climb(self) -> None:
        """l / Right / Enter."""
        if self.focus == "files":
            self.open_current("auto")
            return
        if self.sel == FILES:
            if self.lst.files:
                self.focus = "files"
                self.set_fcur(self.fcur)
            return
        e = self.selected_entry()
        if e is None:
            return
        if e.is_dir:
            if e.unreadable:
                self.say(f"{e.err or 'permission denied'}: {e.disp}/", err=True)
                return
            self.load(os.path.join(self.cwd, e.name), anim=True)  # grow only on l
        else:  # sapling mode file
            self.set_fcur(self.sel - FILE_BASE)
            self.open_current("auto")

    def descend(self) -> None:
        """h / Left / Backspace."""
        if self.focus == "files":
            self.focus = "tree"
            return
        parent = os.path.dirname(self.cwd.rstrip("/")) or "/"
        if parent == self.cwd:
            return
        child = os.path.basename(self.cwd.rstrip("/"))
        self.load(parent, select_name=child)

    def open_current(self, how: str) -> None:
        if not self.lst.files:
            return
        f = self.lst.files[self.fcur]
        if f.special:
            self.say("cannot open a special file", err=True)
            return
        err = opener.open_file(self.scr, os.path.join(self.cwd, f.name), how)
        if err:
            self.say(err, err=True, secs=3)
        if how != "xdg" and not err:
            self.reload(keep=True)

    def reload(self, keep: bool = True, forget: bool = False) -> bool:
        """Re-read the current dir. Returns True on success; errors stay visible in the status
        bar. If the dir itself is gone, climb to the nearest parent that still exists."""
        name = self.sel_name if keep else None
        try:
            entries = scan(self.cwd)
        except PermissionError:
            self.say(f"permission denied: {sanitize(os.path.basename(self.cwd.rstrip('/')) or self.cwd)}", err=True,
                     secs=3)
            return False
        except OSError as ex:
            if ex.errno in (errno.ENOENT, errno.ENOTDIR):
                self.climb_out()
            else:
                self.say(f"{ex.strerror or 'error'}: {sanitize(self.cwd)}", err=True, secs=3)
            return False
        if forget:  # R: re-check everything (chmod does not change mtime)
            self.counter.forget(self.real)
            self.counter.forget(self.cwd)
            self.preview.clear()
        self.entries = entries
        self.counter.fill(self.entries)
        self.relist(name)
        return True

    def climb_out(self) -> bool:
        """The current dir vanished: go to the nearest existing ancestor."""
        gone = self.cwd
        p = gone
        while True:
            parent = os.path.dirname(p.rstrip("/")) or "/"
            if parent == p:
                return False
            child, p = os.path.basename(p.rstrip("/")), parent
            if os.path.isdir(p) and self.load(p, select_name=child):
                gname = sanitize(os.path.basename(gone.rstrip("/")) or gone)
                self.say(f"{gname}/ is gone; moved to {pretty_path(p, self.home)}",
                         err=True, secs=4)
                return True

    def go(self, path: str) -> None:
        self.load(path)  # the growth animation only plays on l

    # ------------------------------------------------------------------- keys
    def handle_edit(self, ch) -> None:
        if ch in ("\n", "\r") or ch == curses.KEY_ENTER:
            self.editing = False
            self.flt = self.edit_buf
            self.relist()
        elif ch == "\x1b":  # cancel: previous filter and the selection from before '/'
            self.editing = False
            self.flt = self.saved_flt
            self.relist(self.saved_sel)
        elif ch in (curses.KEY_BACKSPACE, "\x7f", "\b"):
            if not self.edit_buf:
                self.editing = False
            self.edit_buf = self.edit_buf[:-1]
            self.flt = self.edit_buf
            self.relist()
        elif ch == "\x15":  # ^u
            self.edit_buf = ""
            self.flt = ""
            self.relist()
        elif isinstance(ch, str) and ch.isprintable():
            self.edit_buf += ch
            self.flt = self.edit_buf
            self.relist()
        if not self.editing:
            try:
                curses.curs_set(0)
            except curses.error:
                pass

    def handle(self, ch) -> bool:
        """Returns False to quit."""
        if ch == curses.KEY_RESIZE:  # first: a resize must not close help or end the filter edit
            try:
                curses.update_lines_cols()
            except AttributeError:
                pass
            return True
        if self.help_on:
            self.help_on = False
            return True
        if self.editing:
            self.handle_edit(ch)
            return True
        if self.scene is not None and self.scene.mode == "tiny" and ch not in ("q", "Q", "\x0c"):
            return True  # nothing is visible: don't navigate blind
        if self.pending_g:
            self.pending_g = False
            if ch == "g":
                self.jump(True)
                return True
        if ch in ("k", curses.KEY_UP):
            self.move(+1 if self.focus == "tree" else -1)
        elif ch in ("j", curses.KEY_DOWN):
            self.move(-1 if self.focus == "tree" else +1)
        elif ch in ("l", curses.KEY_RIGHT, "\n", "\r", curses.KEY_ENTER):
            self.climb()
        elif ch in ("h", curses.KEY_LEFT, curses.KEY_BACKSPACE, "\x7f", "\b"):
            self.descend()
        elif ch == "g":
            self.pending_g = True
        elif ch == "G":
            self.jump(False)
        elif ch in ("\x15", curses.KEY_PPAGE):
            self.move(self.page() if self.focus == "tree" else -self.page())
        elif ch in ("\x04", curses.KEY_NPAGE):
            self.move(-self.page() if self.focus == "tree" else self.page())
        elif ch == curses.KEY_HOME:
            self.jump(True)
        elif ch == curses.KEY_END:
            self.jump(False)
        elif ch == "[":
            self.side_jump(0)
        elif ch == "]":
            self.side_jump(1)
        elif ch == "~":
            self.go(self.home)
        elif ch == ".":
            self.show_hidden = not self.show_hidden
            self.relist()
            self.say(f"hidden files {'shown' if self.show_hidden else 'hidden'}")
        elif ch == "/":
            self.editing = True
            self.saved_flt = self.flt
            self.saved_sel = self.sel_name
            self.edit_buf = self.flt
        elif ch == "\x1b":
            if self.focus == "files":
                self.focus = "tree"
            elif self.flt:
                self.flt = ""
                self.relist()
        elif ch == "s":
            self.sort = SORTS[(SORTS.index(self.sort) + 1) % len(SORTS)]
            self.relist()
            self.say(f"sort: {self.sort}")
        elif ch == "R":
            if self.reload(forget=True):
                self.say("reloaded")
        elif ch == "B":
            self.seed = random.getrandbits(32)
            self.animate_next = not self.opts.no_anim
            self.say(f"new seed {self.seed}  (fbonsai --seed {self.seed})", secs=3)
        elif ch == "i":
            H, W = self.scr.getmaxyx()
            if tree_width(W, True) != W:
                self.panel_on = not self.panel_on
            else:
                self.float_on = not self.float_on
        elif ch in ("e", "o"):
            if self.focus == "files" or (self.sel is not None and self.sel >= FILE_BASE):
                if self.focus != "files" and self.sel is not None and self.sel >= FILE_BASE:
                    self.set_fcur(self.sel - FILE_BASE)
                self.open_current("editor" if ch == "e" else "xdg")
        elif ch == "\x0c":  # ^l
            self.scr.clear()
        elif ch == "w":
            self.wind_on = not self.wind_on
            self.say(f"wind {'on' if self.wind_on else 'off'}")
        elif ch == "?":
            self.help_on = True
        elif ch == "q":
            self.result = self._realpath(self.cwd)  # realpath(cwd)
            return False
        elif ch == "Q":
            return False
        return True

    # ------------------------------------------------------------------- loop
    def run(self) -> Optional[str]:
        if not self.load(self.cwd, anim=not self.opts.no_anim):
            raise SystemExit(f"fbonsai: cannot open {self.cwd}")
        self.scr.keypad(True)
        if _width.ASCII_ONLY:
            self.say("non-UTF-8 locale: non-ASCII names shown as ?", err=True, secs=4.0)
        dirty = True
        while True:
            if dirty:
                self.render()
                dirty = False
            waiting = self.counter.busy or (self.msg and time.monotonic() < self.msg_until)
            breeze = self.wind_on and not self.editing
            self.scr.timeout(100 if waiting else (int(wind.STEP * 1000) if breeze else -1))
            try:
                ch = self.scr.get_wch()
            except curses.error:
                ch = None
            except KeyboardInterrupt:
                return None
            if ch is None:
                if self.counter.poll(self.entries):
                    if self.sort == "size":
                        self.sorter.version += 1  # counts are sort keys: re-sort once
                        self.relist()
                    dirty = True
                if self.msg and time.monotonic() >= self.msg_until:
                    self.msg = ""
                    dirty = True
                if not dirty and self.wind_due():
                    self.render(recompute=False)
                continue
            if ch == "\x03":
                return None
            if not self.handle(ch):
                return self.result
            dirty = True
