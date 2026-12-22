"""Regression tests for issues found after the foliage-pad layout landed."""

import os
import random
import subprocess
import sys

import pytest

from fbonsai import width
from fbonsai.layout import layout
from fbonsai.scene import FILES


@pytest.fixture(autouse=True)
def _utf8():
    width.ASCII_ONLY = False
    yield
    width.ASCII_ONLY = False


class E:
    def __init__(self, name, cnt=3):
        self.name, self.cnt, self.glyph, self.is_link = name, cnt, "&", False
        self.unreadable, self.hidden, self.broken, self.special = False, False, False, ""


def label_rows(sc, names):
    rows = sc.rows()
    out = []
    for n in names:
        hits = [y for y, r in enumerate(rows) if (n + "/") in r]
        out.append(hits[0] if len(hits) == 1 else None)
    return out


@pytest.mark.parametrize("trial", range(60))
def test_label_rows_strictly_bottom_to_top(trial):
    """j/k order must equal the visual order of the labels (no ties, no inversions)."""
    rnd = random.Random(trial)
    n = rnd.choice([2, 3, 5, 7, 10, 14])
    names = [f"q{i:02d}{'x' * rnd.randint(0, 12)}" for i in range(n)]
    dirs = [E(nm, rnd.choice([0, 1, 4, 30, 300])) for nm in names]
    W, H = rnd.choice([(80, 24), (100, 28), (120, 40), (160, 50), (60, 20)])
    sc = layout(f"/lab{trial}", dirs, [E("f")] * rnd.choice([0, 3]), W, H, panel=rnd.random() < 0.5)
    if sc.cam_max:
        return
    ys = label_rows(sc, names)
    known = [(i, y) for i, y in enumerate(ys) if y is not None]
    for (i, y), (j, y2) in zip(known, known[1:]):
        assert y2 < y, f"{sc.mode}: label of #{j} (row {y2}) not above label of #{i} (row {y})"


def test_variation_selector_is_zero_width():
    assert width.cw("\ufe0f") == 0
    assert width.dw("\u2764\ufe0flove") == 5
    sc = layout("/vs", [E("\u2764\ufe0flove")], [], 80, 24)
    assert any("\u2764\ufe0flove/" in r for r in sc.rows())


def test_print_no_ansi_on_vt100(tmp_path):
    (tmp_path / "d").mkdir()
    src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
    env = dict(os.environ, TERM="vt100", PYTHONPATH=src)
    env.pop("NO_COLOR", None)
    code = ("import pty,os,sys;"
            "pid,fd=pty.fork()\n"
            "if pid==0: os.execvpe(sys.executable,[sys.executable,'-m','fbonsai','--print','--width','60',"
            f"{str(tmp_path)!r}],os.environ)\n"
            "out=b''\n"
            "while True:\n"
            " try:\n  d=os.read(fd,4096)\n except OSError: break\n"
            " if not d: break\n out+=d\n"
            "sys.stdout.write(repr(out))")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=30)
    assert "./~~~" in r.stdout
    assert "\\x1b[" not in r.stdout
