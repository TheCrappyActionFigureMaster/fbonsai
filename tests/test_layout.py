import string

import pytest

from fbonsai.layout import layout
from fbonsai.scene import CONT, FILES, FILE_BASE
from fbonsai.width import dw

try:
    from hypothesis import given, settings, strategies as st
except ImportError:  # pragma: no cover
    given = None


class E:
    def __init__(self, name, cnt=3, glyph="&", link=False, unreadable=False):
        self.name, self.cnt, self.glyph, self.is_link = name, cnt, glyph, link
        self.unreadable, self.hidden, self.broken = unreadable, name.startswith("."), False


DIRS = [E("Documents", 14), E("Downloads", 37), E("Music", 6), E("Pictures", 0), E("projects", 9),
        E("專案筆記", 3), E(".config", 22)]
FILES_ = [E(".bashrc"), E("notes.md"), E("run.sh", glyph="*"), E("todo.txt"), E("報告草稿.txt")]
SIZES = [(80, 24), (60, 18), (40, 12), (120, 40), (200, 60), (72, 13), (39, 11), (20, 8), (100, 16)]
@pytest.fixture(autouse=True)
def _utf8_width():
    """Other tests (cli locale setup) may flip width.ASCII_ONLY globally; layout tests need UTF-8."""
    from fbonsai import width as _w

    old = _w.ASCII_ONLY
    _w.ASCII_ONLY = False
    yield
    _w.ASCII_ONLY = old




def check(sc, ndirs, nfiles, sel=None):
    if sc.mode == "tiny":
        return
    assert not sc.collisions, sc.collisions[:5]
    for (y, x), (ch, _s, _n) in sc.cells.items():
        assert 0 <= y < sc.H and 0 <= x < sc.W
        if ch != CONT and dw(ch) == 2:
            assert sc.cells.get((y, x + 1), (None,))[0] == CONT
    for line in sc.rows():
        assert dw(line) <= sc.W
    nodes = {n for (_c, _s, n) in sc.cells.values()}
    if sc.cam_max == 0:
        for node in sc.order:
            assert node in nodes, f"node {node} has no cell (unselectable)"
    elif sel is not None and sel in sc.order:
        assert sel in nodes, f"selected node {sel} scrolled out of view"
    if sc.mode == "sapling":
        assert sc.order == list(range(ndirs)) + [FILE_BASE + j for j in range(nfiles)]
    else:
        assert sc.order == list(range(ndirs)) + ([FILES] if nfiles else [])


@pytest.mark.parametrize("W,H", SIZES)
def test_invariants_sample(W, H):
    for sel in [None, 0, 3, FILES]:
        sc = layout("/home/user", DIRS, FILES_, W, H, sel=sel)
        check(sc, len(DIRS), len(FILES_), sel)


def test_deterministic():
    a = layout("/home/user", DIRS, FILES_, 80, 24, sel=2)
    b = layout("/home/user", DIRS, FILES_, 80, 24, sel=2)
    assert a.cells == b.cells
    c = layout("/home/user", DIRS, FILES_, 80, 24, sel=2, seed=7)
    assert c.cells != a.cells


def test_mockup_golden():
    """Structural golden test of the foliage-pad bonsai (not the exact art)."""
    sc = layout("/home/user", DIRS, FILES_, 80, 24, sel=4, home="/home/user")
    rows = sc.rows()
    assert sc.mode in ("normal", "relaxed", "mixed", "compact", "slim")
    assert sc.cam_max == 0  # it fits: no scrolling
    text = "\n".join(rows)
    for d in DIRS:
        assert d.name + "/" in text, d.name
    assert "(5 files)" in text
    assert rows[19].strip() == ":___________./~~~\\.___________:"
    assert "~/" in rows[20]
    # foliage pads: every branch with children carries a pad of several leaves, on 2+ rows
    for i, d in enumerate(DIRS):
        leaves = [(y, x) for (y, x), (c, _s, n) in sc.cells.items() if n == i and c == "&"]
        if d.cnt:
            assert len(leaves) >= 4, (d.name, leaves)
            if sc.mode != "slim" or i < len(DIRS) // 2:
                assert len({y for y, _x in leaves}) >= 2, d.name
        else:
            assert not leaves and any(n == i and c == "." for (c, _s, n) in sc.cells.values())
    # a thick trunk: at least two trunk cells on the rows just above the roots
    from fbonsai.scene import TRUNK
    trunk_rows = {}
    for (y, x), (_c, _s, n) in sc.cells.items():
        if n == TRUNK:
            trunk_rows.setdefault(y, []).append(x)
    low = sorted(trunk_rows)[-4:-1]
    assert all(len(trunk_rows[y]) >= 2 for y in low), trunk_rows
    # triangular silhouette: leaves of the upper half span fewer columns than the lower half
    leaf = [(y, x) for (y, x), (c, _s, n) in sc.cells.items() if c == "&" and 0 <= n < len(DIRS)]
    ys = sorted({y for y, _x in leaf})
    mid = (ys[0] + ys[-1]) / 2.0
    up = [x for y, x in leaf if y < mid]
    lo = [x for y, x in leaf if y >= mid]
    assert max(up) - min(up) < max(lo) - min(lo)


def test_many_dirs_scrolls_and_keeps_selection_visible():
    dirs = [E(f"dir{i:03d}", i % 7) for i in range(200)]
    for sel in (0, 50, 199):
        sc = layout("/x", dirs, FILES_, 80, 24, sel=sel)
        assert sc.mode == "dense" and sc.cam_max > 0
        check(sc, 200, len(FILES_), sel)
        top, bot = sc.band[sel]
        assert 1 <= top and bot <= 22, (sel, sc.band[sel])


def test_no_dirs_no_files():
    sc = layout("/empty", [], [], 80, 24)
    assert sc.order == []
    assert any(c[0] == "|" for c in sc.cells.values())


if given is not None:
    names = st.text(alphabet=string.ascii_letters + "._- 中文日本語한국어абв" + "\u0301", min_size=1, max_size=40)

    @settings(max_examples=150, deadline=None)
    @given(st.lists(names, max_size=60, unique=True), st.integers(0, 40), st.sampled_from(SIZES),
           st.integers(0, 2 ** 32))
    def test_invariants_random(dnames, nfiles, size, seed):
        dirs = [E(n, (len(n) * 7) % 30) for n in dnames]
        files = [E(f"f{i}") for i in range(nfiles)]
        W, H = size
        for sel in (None, 0, len(dirs) - 1, FILES):
            sc = layout("/r", dirs, files, W, H, sel=sel if (sel is None or sel == FILES or sel >= 0) else None,
                        seed=seed)
            check(sc, len(dirs), nfiles, sel)
