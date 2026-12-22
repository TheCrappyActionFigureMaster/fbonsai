"""App state / key handling without a terminal: a fake curses window drives fbonsai.app.App."""

import argparse
import curses
import os
import socket
import stat
import time

import pytest

from fbonsai import app as app_mod
from fbonsai import cli, model, opener, panel
from fbonsai.app import App
from fbonsai.scene import FILE_BASE, FILES
from fbonsai.theme import Theme


class FakeScr:
    def __init__(self, W=100, H=30):
        self.W, self.H = W, H

    def getmaxyx(self):
        return (self.H, self.W)

    def __getattr__(self, name):  # addstr, erase, refresh, keypad, timeout, move...
        return lambda *a, **k: None


def opts(**kw):
    d = dict(color="never", hidden=False, seed=0, no_anim=True)
    d.update(kw)
    return argparse.Namespace(**d)


def mk(root, spec):
    """spec: list of relative paths; trailing '/' = dir."""
    for p in spec:
        full = os.path.join(root, p)
        if p.endswith("/"):
            os.makedirs(full, exist_ok=True)
        else:
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w") as f:
                f.write(p + "\n")
    return root


def start(path, W=100, H=30, **kw):
    a = App(FakeScr(W, H), str(path), opts(**kw))
    assert a.load(str(path))
    a.compute()
    return a


def keys(a, *ks):
    for k in ks:
        a.handle(k)
        a.compute()


def sel_name(a):
    e = a.selected_entry()
    return e.name if e is not None else a.sel


# ---------------------------------------------------------------- spec-01
def test_specials_not_in_crown(tmp_path):
    mk(str(tmp_path), ["a.txt", "sub/"])
    os.mkfifo(str(tmp_path / "pipe"))
    s = socket.socket(socket.AF_UNIX)
    s.bind(str(tmp_path / "sock"))
    try:
        a = start(tmp_path)
        assert [f.name for f in a.lst.tree_files] == ["a.txt"]
        assert [f.name for f in a.lst.files] == ["a.txt", "pipe", "sock"]  # specials last, panel only
        assert [f.glyph for f in a.lst.files[1:]] == ["p", "s"]
        rows = "\n".join(a.scene.rows())
        assert "(1 file)" in rows and "?" not in rows
        keys(a, "g", "g")
        assert a.sel == FILES
        assert "1 file +2 special" in a.status_left(80)
        lines = panel.file_lines(a.lst.files, 1, True, 30, 12)
        assert any(t.startswith("p pipe") for t, _ in lines)
    finally:
        s.close()


def test_print_skips_specials(tmp_path, monkeypatch):
    from fbonsai import width

    monkeypatch.setattr(width, "ASCII_ONLY", width.ASCII_ONLY)  # cli.main sets it: restore afterwards
    mk(str(tmp_path), ["a.txt"])
    os.mkfifo(str(tmp_path / "pipe"))
    r = cli_run(tmp_path)
    assert "(1 file)" in r and "?" not in r


def cli_run(path, *extra):
    import io
    import sys

    out = io.StringIO()
    old = sys.stdout
    sys.stdout = out
    try:
        assert cli.main(["--print", "--width", "60", "--color", "never", *extra, str(path)]) == 0
    finally:
        sys.stdout = old
    return out.getvalue()


# ---------------------------------------------------------- spec-02 / STATE-4
def test_enter_selects_branch0_h_reselects(tmp_path):
    mk(str(tmp_path), ["a/", "b/a2/", "b/b/", "b/c/"])
    a = start(tmp_path)
    keys(a, "k")
    assert sel_name(a) == "b"
    keys(a, "l")
    assert a.cwd.endswith("/b") and a.sel == 0 and sel_name(a) == "a2"  # not the same-named "b"
    keys(a, "h")
    assert sel_name(a) == "b"


def test_enter_files_dir_starts_at_branch0(tmp_path):
    mk(str(tmp_path), ["x.txt", "d/sub/", "d/f.txt"])
    a = start(tmp_path)
    keys(a, "g", "g")
    assert a.sel == FILES
    keys(a, "j", "l")
    assert a.sel == 0 and sel_name(a) == "sub"


# ---------------------------------------------------------------- spec-03
def test_q_writes_realpath_and_header_matches_pot(tmp_path):
    mk(str(tmp_path), ["real/x/"])
    os.symlink("real", str(tmp_path / "link"))
    a = start(tmp_path / "link")
    assert a.real == os.path.realpath(str(tmp_path / "real"))
    assert a.handle("q") is False
    assert a.result == os.path.realpath(str(tmp_path / "real"))


# ---------------------------------------------------------------- spec-04
def test_side_jump_no_bounce(tmp_path):
    mk(str(tmp_path), [f"d{i}/" for i in range(8)])
    a = start(tmp_path)
    sc = a.scene
    for side in (0, 1):
        nodes = [n for n, s in sc.side.items() if s == side and n >= 0]
        assert nodes
        a.sel = nodes[0]
        a.compute()
        keys(a, "[" if side == 0 else "]")
        assert a.sel == nodes[0], "already in that stack: must not move"
    a.sel = [n for n, s in a.scene.side.items() if s == 0][0]
    a.compute()
    keys(a, "]")
    assert a.scene.side[a.sel] == 1


# ---------------------------------------------------------------- spec-05 / L4
def test_page_is_half_the_visible_branches(tmp_path):
    mk(str(tmp_path), [f"d{i:03d}/" for i in range(120)])
    a = start(tmp_path, 80, 24)
    H = 24
    vis = sum(1 for n, b in a.scene.band.items() if n >= 0 and min(b) >= 1 and max(b) <= H - 2)
    assert a.page() == max(1, vis // 2)
    order = list(a.scene.order)
    i0, p = order.index(a.sel), a.page()
    a.handle(curses.KEY_PPAGE)
    assert order.index(a.sel) == min(len(order) - 1, i0 + p)
    a.compute()
    i1, p = a.scene.order.index(a.sel), a.page()
    a.handle(curses.KEY_NPAGE)
    assert a.scene.order.index(a.sel) == max(0, i1 - p)


# ---------------------------------------------------------------- spec-06
def test_e_prefers_editor(monkeypatch):
    monkeypatch.setenv("VISUAL", "vis")
    monkeypatch.setenv("EDITOR", "ed -x")
    assert opener.editor_cmd() == ["vis"]
    assert opener.editor_cmd(prefer_editor=True) == ["ed", "-x"]
    seen = []
    monkeypatch.setattr(opener, "run_editor", lambda scr, p, prefer_editor=False: seen.append(prefer_editor))
    opener.open_file(None, "/x.txt", "editor")
    assert seen == [True]


# ---------------------------------------------------------- spec-07 / L11
def test_dir_preview_respects_hidden(tmp_path):
    mk(str(tmp_path), ["d/.hid", "d/vis.txt"])
    e = [x for x in model.scan(str(tmp_path)) if x.name == "d"][0]
    lines = [t for t, _ in panel.dir_lines(e, panel.PreviewCache(), 30, 20, show_hidden=False)]
    assert lines[0] == "1 item: 0d 1f" and ".hid" not in lines
    lines = [t for t, _ in panel.dir_lines(e, panel.PreviewCache(), 30, 20, show_hidden=True)]
    assert lines[0] == "2 items: 0d 2f" and ".hid" in lines


# ---------------------------------------------------------------- spec-08
def test_nul_text_file_is_binary(tmp_path):
    p = tmp_path / "data.txt"
    p.write_bytes(b"abc\0def" * 10)
    assert not model.is_text_file(str(p))
    e = model.scan(str(tmp_path))[0]
    lines = [t for t, _ in panel.file_lines([e], 0, True, 30, 12)]
    assert any(t.startswith("binary") for t in lines) and "(empty)" not in lines
    (tmp_path / "empty.txt").write_bytes(b"")
    assert model.is_text_file(str(tmp_path / "empty.txt"))


# ---------------------------------------------------------------- spec-09
def test_animation_only_on_l(tmp_path):
    mk(str(tmp_path), ["a/b/"])
    a = start(tmp_path, no_anim=False)
    a.animate_next = False
    a.go(str(tmp_path / "a"))
    assert not a.animate_next
    a.go(str(tmp_path))
    keys_no_compute = a.handle("l")
    assert keys_no_compute and a.animate_next


# ---------------------------------------------------------- spec-10 / STATE-8
def test_esc_on_filter_edit_restores_selection(tmp_path):
    mk(str(tmp_path), ["alpha/", "beta/", "gamma/", "Pictures/"])
    a = start(tmp_path)
    while sel_name(a) != "gamma":
        keys(a, "k")
    keys(a, "/", "P", "i")
    assert sel_name(a) == "Pictures"
    keys(a, "\x1b")
    assert not a.editing and a.flt == "" and sel_name(a) == "gamma"


def test_filter_hiding_selection_then_clearing_restores_it(tmp_path):
    mk(str(tmp_path), ["alpha/", "beta/", "gamma/"])
    a = start(tmp_path)
    keys(a, "k", "k")
    assert sel_name(a) == "gamma"
    keys(a, "/", "b", "\n")
    assert sel_name(a) == "beta"
    keys(a, "\x1b")  # clear the confirmed filter
    assert sel_name(a) == "gamma"


# ---------------------------------------------------------------- STATE-1
def test_reload_error_visible_and_vanished_dir_climbs(tmp_path):
    mk(str(tmp_path), ["p/q/r/"])
    a = start(tmp_path / "p" / "q" / "r")
    os.rmdir(str(tmp_path / "p" / "q" / "r"))
    os.rmdir(str(tmp_path / "p" / "q"))
    keys(a, "R")
    assert a.cwd == str(tmp_path / "p")
    assert a.msg_err and "gone" in a.msg and "reloaded" not in a.msg


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores permissions")
def test_reload_permission_error_not_overwritten(tmp_path):
    mk(str(tmp_path), ["d/x/"])
    a = start(tmp_path / "d")
    os.chmod(str(tmp_path / "d"), 0)
    try:
        keys(a, "R")
        assert a.msg_err and "permission denied" in a.msg
    finally:
        os.chmod(str(tmp_path / "d"), 0o755)


# ---------------------------------------------------------- STATE-2 / STATE-6
def test_sapling_file_focus_stays_in_sync(tmp_path):
    mk(str(tmp_path), ["d/"] + [f"f{i}.txt" for i in range(6)])
    a = start(tmp_path, 100, 30)
    keys(a, "g", "g", "l", "j", "j", "j")
    assert a.focus == "files" and a.fcur == 3
    a.scr.W, a.scr.H = 30, 20  # sapling
    a.compute()
    assert a.focus == "tree" and a.sel == FILE_BASE + 3
    keys(a, "k")  # one file up in the bottom-up column
    assert a.sel == FILE_BASE + a.fcur == FILE_BASE + 4
    opened = []
    a.open_current = lambda how: opened.append(a.lst.files[a.fcur].name)
    keys(a, "e")
    assert opened == ["f4.txt"]
    a.scr.W, a.scr.H = 100, 30
    a.compute()
    assert a.focus == "files" and a.sel == FILES and a.fcur == 4
    keys(a, "h")
    assert a.focus == "tree" and a.fcur == 4


def test_zero_files_after_filter_never_traps_focus(tmp_path):
    mk(str(tmp_path), ["d1/", "d2/", "f.txt"])
    for W, H in ((100, 30), (30, 20)):
        a = start(tmp_path, W, H)
        a.open_current = lambda how: None
        keys(a, "g", "g", "l")  # tree: file-list focus; sapling: the file itself is selected
        keys(a, "/", "d", "\n")
        assert a.focus == "tree" and a.sel in a.scene.order
        before = a.sel
        keys(a, "k")  # the cursor still moves on the tree
        assert a.sel != before


# ---------------------------------------------------------------- STATE-3
@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores permissions")
def test_count_cache_rechecks_chmod(tmp_path):
    mk(str(tmp_path), ["locked/x.txt"])
    os.chmod(str(tmp_path / "locked"), 0)
    try:
        a = start(tmp_path)
        assert a.lst.dirs[0].unreadable
        os.chmod(str(tmp_path / "locked"), 0o755)  # mtime unchanged
        keys(a, "R", "l")
        assert a.cwd.endswith("/locked")
    finally:
        os.chmod(str(tmp_path / "locked"), 0o755)


# ---------------------------------------------------------------- STATE-5
def test_file_cursor_remembered_by_name(tmp_path):
    mk(str(tmp_path), ["d/", "a.txt", "b.txt", "c.txt"])
    os.utime(str(tmp_path / "c.txt"), (1, 1))
    a = start(tmp_path)
    keys(a, "g", "g", "l", "G")
    assert a.lst.files[a.fcur].name == "c.txt"
    keys(a, "s")  # mtime: c.txt is now last-but... somewhere else
    assert a.lst.files[a.fcur].name == "c.txt"
    keys(a, "R")
    assert a.lst.files[a.fcur].name == "c.txt"
    keys(a, "/", "z", "\x1b")
    assert a.lst.files[a.fcur].name == "c.txt"
    (tmp_path / "0.txt").write_text("new")
    keys(a, "R")
    assert a.lst.files[a.fcur].name == "c.txt"


# ---------------------------------------------------------- STATE-7 (perf)
def test_navigation_does_not_relist(tmp_path, monkeypatch):
    mk(str(tmp_path), [f"d{i}/" for i in range(30)] + ["f.txt"])
    a = start(tmp_path)
    calls = []
    real = app_mod.make_listing
    monkeypatch.setattr(app_mod, "make_listing", lambda *x, **k: calls.append(1) or real(*x, **k))
    keys(a, "k", "k", "j", "[", "]", curses.KEY_PPAGE, "G", "g", "g", "i", "i")
    assert calls == []


def test_filter_on_huge_listing_reuses_sort(monkeypatch):
    entries = [model.Entry(name=f"n{i:06d}", path=f"/x/n{i:06d}", is_dir=i % 3 == 0) for i in range(60000)]
    cache = model.SortCache()
    model.make_listing("/x", entries, False, "name", "", cache)
    sorts = []
    real_sorted = model.sorted if hasattr(model, "sorted") else sorted
    monkeypatch.setattr(model, "sorted", lambda *a, **k: sorts.append(1) or real_sorted(*a, **k), raising=False)
    t = time.monotonic()
    for flt in ("n0", "n00", "n001", "n0012"):
        lst = model.make_listing("/x", entries, False, "name", flt, cache)
    assert sorts == [] and len(lst.dirs) + len(lst.files) == 100
    assert time.monotonic() - t < 2.0


# ---------------------------------------------------------- STATE-9 / TERM-10
def test_tiny_ignores_navigation_and_message_fits(tmp_path):
    mk(str(tmp_path), ["a/", "b/"])
    a = start(tmp_path, 15, 6)
    assert a.scene.mode == "tiny"
    msg = App.tiny_message(a.scene, 15, 6)
    assert msg and len(msg) <= 14
    cwd = a.cwd
    keys(a, "k", "l", "~", "G", "s", ".")
    assert a.cwd == cwd and a.sort == "name" and a.show_hidden is False
    assert a.handle("q") is False


# ---------------------------------------------------------------- TERM-9
def test_resize_keeps_help_and_edit(tmp_path):
    mk(str(tmp_path), ["a/"])
    a = start(tmp_path)
    keys(a, "?", curses.KEY_RESIZE)
    assert a.help_on
    keys(a, "x")
    assert not a.help_on
    keys(a, "/", "a", curses.KEY_RESIZE)
    assert a.editing and a.edit_buf == "a"


# ---------------------------------------------------------------- TERM-7
class _BadDirEntry:
    def __init__(self, name, path, is_dir):
        self.name, self.path, self._d = name, path, is_dir

    def is_symlink(self):
        return False

    def stat(self, follow_symlinks=True):
        raise OSError(36, "File name too long")

    def is_dir(self, follow_symlinks=True):
        return self._d


def test_unstatable_dir_still_a_dir():
    e = model._make_entry(_BadDirEntry("x" * 300, "/t/" + "x" * 300, True))
    assert e.is_dir and e.unreadable and e.err == "File name too long"
    s = panel.entry_status(e)
    assert s.startswith("?" * 10) and "File name too long" in s and "-1" not in s
    f = model._make_entry(_BadDirEntry("y", "/t/y", False))
    assert not f.is_dir and f.err
    assert "?" in panel.entry_status(f)


# ---------------------------------------------------------- TERM-4 / TERM-5
class _FakeCurses:
    def __init__(self, monkeypatch, default_colors_ok):
        self.pairs = []
        self.started = False
        monkeypatch.setattr(curses, "has_colors", lambda: True)
        monkeypatch.setattr(curses, "start_color", self.start)
        monkeypatch.setattr(curses, "use_default_colors", self.udc if default_colors_ok else self.fail)
        monkeypatch.setattr(curses, "init_pair", self.init_pair)
        monkeypatch.setattr(curses, "color_pair", lambda n: n << 8)
        monkeypatch.setattr(curses, "COLORS", 8, raising=False)

    def start(self):
        self.started = True

    def udc(self):
        pass

    def fail(self):
        raise curses.error("no default colours")

    def init_pair(self, n, fg, bg):
        if (fg == -1 or bg == -1) and self.fail_default:
            raise curses.error("-1 without use_default_colors")
        self.pairs.append((n, fg, bg))


def test_theme_without_default_colors_keeps_colours(monkeypatch):
    fc = _FakeCurses(monkeypatch, default_colors_ok=False)
    fc.fail_default = True
    t = Theme("always")
    assert t.color and len(fc.pairs) == 7
    assert all(bg == curses.COLOR_BLACK for _n, _fg, bg in fc.pairs)
    assert (7, curses.COLOR_WHITE, curses.COLOR_BLACK) in fc.pairs


def test_theme_never_inits_no_pairs(monkeypatch):
    fc = _FakeCurses(monkeypatch, default_colors_ok=True)
    fc.fail_default = False
    t = Theme("never")
    assert not t.color and fc.pairs == [] and not fc.started
    monkeypatch.setenv("NO_COLOR", "1")
    t = Theme("auto")
    assert not t.color and fc.pairs == []
    assert t(1) == curses.A_NORMAL and t(3) == curses.A_BOLD


# ---------------------------------------------------------------- L2 (cli)
def test_print_scene_grows_until_it_fits_and_caps(monkeypatch, capsys):
    class Sc:
        def __init__(self, cam_max):
            self.cam_max = cam_max

    need = 5000
    seen = []

    def fake_layout(path, dirs, files, W, H, **kw):
        seen.append(H)
        return Sc(max(0, need - H))

    lst = model.Listing(path="/", dirs=[object()] * 10)
    sc = cli._print_scene(fake_layout, "/", lst, 80, argparse.Namespace(seed=0))
    assert sc.cam_max == 0 and seen[-1] >= need
    assert capsys.readouterr().err == ""
    need = 50000
    seen.clear()
    sc = cli._print_scene(fake_layout, "/", lst, 80, argparse.Namespace(seed=0))
    assert seen[-1] == cli.MAX_PRINT_ROWS and sc.cam_max
    assert "taller than" in capsys.readouterr().err


def test_mode_key_includes_mode():
    c = model.Counter()
    e = model.Entry(name="d", path="/nonexistent-dir-xyz", is_dir=True, mtime=1.0, mode=stat.S_IFDIR | 0o755)
    c.fill([e])
    assert c.cache[e.path][0] == (1.0, e.mode)
