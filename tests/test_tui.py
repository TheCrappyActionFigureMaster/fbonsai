"""End-to-end tests in a pseudo-terminal (needs pyte: pip install pyte)."""

import os

import pytest

pyte = pytest.importorskip("pyte")
from fixtures.mktree import mktree  # noqa: E402
from tui_driver import TUI  # noqa: E402


@pytest.fixture(scope="module")
def tree(tmp_path_factory):
    home = mktree(str(tmp_path_factory.mktemp("t")))
    yield home
    os.chmod(os.path.join(home, "locked"), 0o755)


def start(tree, cols=80, rows=24, extra=()):
    t = TUI(["--no-anim", *extra, tree], cols, rows)
    t.pump(1.2)
    return t


def test_start_and_quit_with_cd(tree, tmp_path):
    out = tmp_path / "cwd"
    t = start(tree, extra=["--cwd-file", str(out)])
    scr = t.text()
    assert "fbonsai" in scr and "Documents/" in scr and ":___________./~~~\\.___________:" in scr
    t.key("k")  # Documents -> Downloads? first k moves up one branch
    t.key("l")
    t.key("q")
    assert t.wait_exit() == 0
    assert out.read_text().startswith(tree + "/")


def test_Q_does_not_write(tree, tmp_path):
    out = tmp_path / "cwd"
    t = start(tree, extra=["--cwd-file", str(out)])
    t.key("Q")
    assert t.wait_exit() == 0
    assert not out.exists() or out.read_text() == ""


def test_enter_and_back_reselects(tree):
    t = start(tree)
    t.key("k")
    t.key("k")
    before = t.text().splitlines()[-1]
    t.key("l")
    assert "Downloads/" in t.text().splitlines()[0]
    t.key("h")
    assert t.text().splitlines()[-1] == before
    t.key("Q")
    t.wait_exit()


def test_filter_and_hidden(tree):
    t = start(tree)
    t.key("/")
    t.key("text:proj")
    t.key("ENTER")
    scr = t.text()
    assert "projects/" in scr and "Documents/" not in scr
    t.key("ESC")
    t.key(".")
    assert ".config/" in t.text()
    t.key("Q")
    t.wait_exit()


def test_permission_denied_message(tree):
    t = start(tree)
    for _ in range(12):
        if "locked/" in t.text().splitlines()[-1] or "no access" in t.text().splitlines()[-1]:
            break
        t.key("k")
    t.key("l")
    assert "permission denied" in t.text() or os.geteuid() == 0
    t.key("Q")
    t.wait_exit()


@pytest.mark.parametrize("size", [(120, 40), (60, 18), (36, 11), (19, 7)])
def test_sizes_and_resize(tree, size):
    t = start(tree, *size)
    scr = t.text()
    if size[0] < 20 or size[1] < 8:
        assert "too small" in scr
    elif size[0] < 40 or size[1] < 12:
        assert "(_~/_)" in scr
    else:
        assert "./~~~\\." in scr
    t.resize(80, 24)
    t.pump(0.6)
    assert "./~~~\\." in t.text()
    t.key("Q")
    assert t.wait_exit() == 0


def test_files_focus_and_help(tree):
    t = start(tree)
    t.key("G")
    t.key("g")
    t.key("g")  # gg -> crown (files)
    assert "files" in t.text().splitlines()[-1]
    t.key("l")
    assert "notes.md" in t.text() or "todo.txt" in t.text()
    t.key("h")
    t.key("?")
    assert "fbonsai help" in t.text()
    t.key("SPACE")
    t.key("Q")
    assert t.wait_exit() == 0
