import os
import shutil
import subprocess
import sys

import pytest

from fbonsai.shell import shell_init
from fixtures.mktree import mktree

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")


def run(*args, **kw):
    env = dict(os.environ, PYTHONPATH=SRC, LC_ALL="C.UTF-8")
    env.pop("NO_COLOR", None)
    return subprocess.run([sys.executable, "-m", "fbonsai", *args], capture_output=True, text=True, env=env, **kw)


@pytest.fixture(scope="module")
def tree(tmp_path_factory):
    home = mktree(str(tmp_path_factory.mktemp("t")))
    yield home
    os.chmod(os.path.join(home, "locked"), 0o755)


def test_print_plain(tree):
    r = run("--print", "--width", "80", "--color", "never", tree)
    assert r.returncode == 0, r.stderr
    assert "Documents/" in r.stdout and "專案筆記/" in r.stdout
    assert ":___________./~~~\\.___________:" in r.stdout
    assert "\x1b[" not in r.stdout
    assert r.stdout == run("--print", "--width", "80", "--color", "never", tree).stdout


def test_print_color(tree):
    r = run("--print", "--color", "always", "--width", "70", tree)
    assert "\x1b[" in r.stdout


def test_print_not_a_dir(tmp_path):
    assert run("--print", str(tmp_path / "nope")).returncode == 2


@pytest.mark.parametrize("sh", ["bash", "zsh", "fish"])
def test_shell_init_syntax(sh):
    script = shell_init(sh, "fb")
    exe = shutil.which(sh)
    if not exe:
        pytest.skip(f"{sh} not installed")
    flag = ["--no-execute"] if sh == "fish" else ["-n"]
    r = subprocess.run([exe, *flag], input=script, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_shell_init_rejects_bad_name():
    with pytest.raises(ValueError):
        shell_init("bash", "fb; rm -rf /")


def test_requires_tty():
    r = run(".", stdin=subprocess.DEVNULL)
    assert r.returncode == 2 and "--print" in r.stderr


@pytest.fixture(scope="module")
def big(tmp_path_factory):
    root = str(tmp_path_factory.mktemp("big"))
    for i in range(1500):
        os.mkdir(os.path.join(root, f"d{i:04d}"))
    for f in ("a.txt", "b.txt", "c.txt"):
        open(os.path.join(root, f), "w").close()
    return root


def test_print_big_tree_not_truncated(big):
    # 1500 branches need more than the old fixed 2000 rows
    r = run("--print", "--width", "80", "--color", "never", big)
    assert r.returncode == 0, r.stderr
    assert "(3 files)" in r.stdout  # the crown (top of the tree) is there
    assert ":___________./~~~\\.___________:" in r.stdout  # and so is the pot
    assert not any(line.startswith("^") for line in r.stdout.splitlines())
    assert r.stderr == ""


def test_print_broken_pipe_is_quiet(big):
    env = dict(os.environ, PYTHONPATH=SRC, LC_ALL="C.UTF-8")
    p = subprocess.Popen([sys.executable, "-m", "fbonsai", "--print", "--width", "80", "--color", "never", big],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    p.stdout.close()  # the reader is gone before fbonsai writes a byte
    err = p.stderr.read().decode()
    assert p.wait() == 0
    assert "Traceback" not in err and "BrokenPipe" not in err


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="needs /dev/full")
def test_print_write_error_exit_1(tree):
    with open("/dev/full", "w") as full:
        r = subprocess.run([sys.executable, "-m", "fbonsai", "--print", "--width", "80", tree], stdout=full,
                           stderr=subprocess.PIPE, text=True, env=dict(os.environ, PYTHONPATH=SRC, LC_ALL="C.UTF-8"))
    assert r.returncode == 1
    assert "write error" in r.stderr and "Traceback" not in r.stderr


def test_print_non_utf8_stdout(tree):
    env = dict(os.environ, PYTHONPATH=SRC, LC_ALL="C.UTF-8", PYTHONIOENCODING="ascii")
    r = subprocess.run([sys.executable, "-m", "fbonsai", "--print", "--width", "80", "--color", "never", tree],
                       capture_output=True, env=env)
    assert r.returncode == 0, r.stderr
    out = r.stdout.decode("ascii")
    assert "Documents/" in out and "????/" in out  # 專案筆記 -> ????


def test_print_auto_no_ansi_when_piped(tree):
    r = run("--print", "--width", "70", tree)
    assert "\x1b[" not in r.stdout


def test_print_specials_panel_only(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    os.mkfifo(str(tmp_path / "pipe"))
    r = run("--print", "--width", "60", "--color", "never", str(tmp_path))
    assert "(1 file)" in r.stdout and "?" not in r.stdout
