"""Pseudo-terminal tests for the interactive fixes (needs pyte)."""

import os
import re

import pytest

pyte = pytest.importorskip("pyte")
from fixtures.mktree import mktree  # noqa: E402
from tui_driver import TUI  # noqa: E402

COLOR_SGR = re.compile(rb"\x1b\[[0-9;]*(?:3[0-9]|4[0-9]|9[0-7]|10[0-7])[;m]")


@pytest.fixture(scope="module")
def tree(tmp_path_factory):
    home = mktree(str(tmp_path_factory.mktemp("t")))
    yield home
    os.chmod(os.path.join(home, "locked"), 0o755)


class RawTUI(TUI):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.raw = []
        feed = self.stream.feed

        def rec(data):
            self.raw.append(data)
            feed(data)

        self.stream.feed = rec

    def bytes(self):
        return b"".join(self.raw)


def start(tree, cols=80, rows=24, extra=(), env=None, raw=False):
    t = (RawTUI if raw else TUI)(["--no-anim", *extra, tree], cols, rows, env=env)
    t.pump(1.2)
    return t


def quit_(t):
    t.key("Q")
    assert t.wait_exit() == 0


def status(t):
    return t.text().splitlines()[-1]


# TERM-9
def test_resize_keeps_help_open(tree):
    t = start(tree)
    t.key("?")
    assert "fbonsai help" in t.text()
    t.resize(100, 30)
    t.pump(0.6)
    assert "fbonsai help" in t.text()
    t.key("SPACE")
    assert "fbonsai help" not in t.text()
    quit_(t)


# TERM-10 / STATE-9
def test_tiny_message_whole_and_keys_ignored(tree):
    t = start(tree, 19, 7)
    scr = t.text()
    assert "too small 19x7" in scr
    t.key("k")
    t.key("l")
    t.key("G")
    t.resize(80, 24)
    t.pump(0.6)
    head = t.text().splitlines()[0]
    assert head.rstrip().split()[1].endswith("/home/") or "/home/" in head  # still in the start dir
    assert "Downloads/" not in head and "Documents/" not in head
    assert re.search(r"\b1/\d+\s+\?:help", status(t)), status(t)  # selection untouched (branch 0)
    quit_(t)


# TERM-3
def test_c_locale_warns_and_uses_question_marks(tree):
    t = start(tree, 100, 30, env={"LC_ALL": "C", "LANG": "C"})
    scr = t.text()
    assert "non-UTF-8 locale" in status(t)
    assert "專案筆記" not in scr and "????/" in scr
    quit_(t)


# TERM-5
def test_no_color_emits_no_colour_codes(tree):
    t = start(tree, env={"NO_COLOR": "1"}, raw=True)
    t.key("k")
    quit_(t)
    assert not COLOR_SGR.search(t.bytes())


def test_color_mode_emits_colour_codes(tree):
    t = start(tree, raw=True)
    quit_(t)
    assert COLOR_SGR.search(t.bytes())


# TERM-6
@pytest.mark.parametrize("term", ["dumb", ""])
def test_dumb_terminal_refused(tree, term):
    t = TUI([tree], 80, 24, env={"TERM": term})
    code = t.wait_exit()
    assert code == 2
    assert "--print" in t.text() and "Traceback" not in t.text()


# TERM-8
@pytest.mark.parametrize("term,want", [("dumb", False), ("xterm-256color", True)])
def test_print_auto_colour_follows_term(tree, term, want):
    t = RawTUI(["--print", "--width", "70"] + [tree], 80, 24, env={"TERM": term})
    assert t.wait_exit() == 0
    assert (b"\x1b[" in t.bytes()) == want


# spec-03
def test_q_from_symlinked_dir_writes_realpath(tree, tmp_path):
    out = tmp_path / "cwd"
    t = start(os.path.join(tree, "proj-link"), extra=["--cwd-file", str(out)])
    assert "/projects/" in t.text().splitlines()[0]  # header shows the same path as the pot
    t.key("q")
    assert t.wait_exit() == 0
    assert out.read_text() == os.path.realpath(os.path.join(tree, "projects"))


# spec-02 (interactive)
def test_enter_selects_first_branch(tree):
    t = start(tree, 100, 30)
    t.key("l")  # into a_really_long... (branch 0)
    t.key("h")
    t.key("k")
    t.key("l")
    assert re.search(r"\b1/\d+\s+\?:help", status(t)), status(t)
    quit_(t)


# spec-10 (interactive)
def test_esc_cancels_filter_and_selection(tree):
    t = start(tree, 100, 30)
    t.key("k")
    t.key("k")
    before = status(t)
    t.key("/")
    t.key("text:Pic")
    t.key("ESC")
    t.pump(0.3)
    assert status(t) == before
    quit_(t)
