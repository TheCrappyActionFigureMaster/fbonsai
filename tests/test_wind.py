import os

import pytest

from fbonsai import width, wind
from fbonsai.layout import layout
from fbonsai.scene import CONT, FILES


@pytest.fixture(autouse=True)
def _utf8():
    width.ASCII_ONLY = False


class E:
    def __init__(self, name, cnt=12, glyph="&"):
        self.name, self.cnt, self.glyph, self.is_link = name, cnt, glyph, False
        self.unreadable, self.hidden, self.broken, self.special = False, False, False, ""


DIRS = [E(n, c) for n, c in [("Documents", 14), ("Downloads", 37), ("Music", 6), ("Pictures", 0),
                             ("projects", 9), ("專案筆記", 3), ("config", 22)]]
FILES_ = [E("a"), E("b", glyph="*"), E("c"), E("d"), E("e")]
SIZES = [(80, 24), (120, 40), (60, 18), (200, 60)]


def leaves(cells):
    return sorted((c[2], y) for (y, x), c in cells.items() if wind._is_leaf(c))


@pytest.mark.parametrize("W,H", SIZES)
def test_sway_is_safe(W, H):
    sc = layout("/home/user", DIRS, FILES_, W, H, sel=2)
    moved_any = False
    for k in range(0, 40):
        t = k * wind.STEP
        sw, sig = wind.sway(sc, t)
        # same leaves per node and row, nothing else touched
        assert leaves(sw.cells) == leaves(sc.cells)
        for key, cell in sc.cells.items():
            if not wind._is_leaf(cell):
                assert sw.cells.get(key) == cell, f"non-leaf cell {key} {cell} changed at t={t}"
        for (y, x) in sw.cells:
            assert 0 <= x < (sc.tree_w or W)
        assert sw.cells.get((0, 0), (None,))[0] != CONT
        moved_any |= any(sig)
        # deterministic
        assert wind.sway(sc, t)[1] == sig
    assert moved_any, "the wind never moved anything in a full gust cycle"


def test_lowest_row_of_branch_pads_is_anchored():
    sc = layout("/home/user", DIRS, FILES_, 120, 40)
    for (y, node, _x0, _x1, anchored) in wind.runs(sc):
        if node == FILES:
            assert not anchored
    lows = {}
    for (y, node, *_rest) in wind.runs(sc):
        if node != FILES:
            lows[node] = max(lows.get(node, y), y)
    for (y, node, _x0, _x1, anchored) in wind.runs(sc):
        if node != FILES:
            assert anchored == (y == lows[node])


def test_slow():
    assert wind.PERIOD >= 5 and wind.STEP >= 0.3


def test_tui_sways_and_w_stops_it(tmp_path):
    pytest.importorskip("pyte")
    from fixtures.mktree import mktree
    from tui_driver import TUI

    home = mktree(str(tmp_path))
    try:
        t = TUI(["--no-anim", home], 100, 30)
        t.pump(1.0)
        frames = set()
        for _ in range(14):  # ~ 7 s, almost a full gust
            t.pump(0.5)
            frames.add(t.text())
        assert len(frames) > 1, "screen never changed on its own"
        t.key("w")
        t.pump(2.2)  # let the "wind off" message expire
        still = t.text()
        t.pump(2.0)
        assert t.text() == still
        t.key("Q")
        assert t.wait_exit() == 0
    finally:
        os.chmod(os.path.join(home, "locked"), 0o755)
