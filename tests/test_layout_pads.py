"""Foliage-pad bonsai layout: navigation contract, scrolling, --print, caching, speed."""

import random
import time

import pytest

from fbonsai import layout as L
from fbonsai.layout import _Trunk, layout
from fbonsai.scene import CONT, DECOR, FILE_BASE, FILES, TRUNK
from fbonsai.width import dw

from test_layout import DIRS, FILES_, SIZES, E, check

try:
    from hypothesis import given, settings, strategies as st
except ImportError:  # pragma: no cover
    given = None


@pytest.fixture(autouse=True)
def _utf8_width():
    """Other tests (cli locale setup) may flip width.ASCII_ONLY globally; layout tests need UTF-8."""
    from fbonsai import width as _w

    old = _w.ASCII_ONLY
    _w.ASCII_ONLY = False
    yield
    _w.ASCII_ONLY = old


def bases_strictly_increasing(sc):
    n = len([o for o in sc.order if o >= 0])
    for i in range(n - 1):
        assert sc.band[i + 1][1] < sc.band[i][1], (i, sc.band[i], sc.band[i + 1])


def _rand_dirs(rnd, nd):
    return [E(("專案" if rnd.random() < .2 else "") + "d%03d" % i + "x" * rnd.randint(0, 25),
              rnd.choice([None, 0, 1, 3, 10, 100, 1000])) for i in range(nd)]


@pytest.mark.parametrize("W,H", SIZES)
def test_base_rows_strictly_increasing(W, H):
    rnd = random.Random(W * 1000 + H)
    for nd in (2, 5, 9, 20, 60):
        dirs = _rand_dirs(rnd, nd)
        for sel in (None, 0, nd - 1):
            sc = layout("/b%d" % nd, dirs, FILES_, W, H, sel=sel)
            if sc.mode in ("tiny", "sapling"):
                continue
            bases_strictly_increasing(sc)
            check(sc, nd, len(FILES_), sel)


def test_demo_prefers_fitting_over_scrolling():
    # 10 dirs in 60x18: a mode that fits wins over a prettier one that needs a scroll
    dirs = DIRS + [E("locked", 3, unreadable=True), E("a_really_long_directory_name", 5), E("proj-link", 4, link=True)]
    for W, H in ((60, 18), (80, 24), (100, 30)):
        sc = layout("/home/user", dirs, FILES_, W, H, sel=2, panel=False)
        assert sc.cam_max == 0, (W, H, sc.mode)
        assert not any(r.startswith("^") for r in sc.rows())


def test_trunk_edges_never_zigzag():
    for seed in range(60):
        for TW, est in ((53, 18), (79, 36), (100, 25), (45, 9), (200, 56)):
            tr = _Trunk(seed * 7919, TW // 2, TW, est, est + 10)
            single = [lo == hi for lo, hi in zip(tr.L[1:], tr.R[1:])]
            for edge in (tr.L[1:], tr.R[1:]):
                steps = [b - a for a, b in zip(edge, edge[1:])]
                for j, s in enumerate(steps):
                    # only where the outline merges into one column may an edge close in by 2
                    assert abs(s) <= (2 if single[j + 1] and not single[j] else 1), (seed, TW, est, edge)
                # a step left right after a step right (or vice versa) is a zigzag
                for j, (a, b) in enumerate(zip(steps, steps[1:])):
                    if single[j + 1] and not single[j]:
                        continue  # the tip where the outline merges into one stroke
                    assert a * b >= 0, (seed, TW, est, edge)
            for lo, hi in zip(tr.L[1:], tr.R[1:]):
                assert hi - lo != 1  # no two-column '//' outline


def test_no_doubled_slash_where_branches_leave_the_trunk():
    rnd = random.Random(5)
    for t in range(40):
        nd = rnd.choice([3, 6, 9, 14])
        dirs = _rand_dirs(rnd, nd)
        W, H = rnd.choice([(80, 24), (120, 40), (100, 30), (200, 60)])
        sc = layout("/s%d" % t, dirs, FILES_, W, H)
        for (y, x), (c, _s, n) in sc.cells.items():
            if n != TRUNK:
                continue
            if c == "/":
                r = sc.cells.get((y, x + 1))
                assert not (r and r[0] == "/" and r[2] >= 0), (t, sc.rows())
            if c == "\\":
                q = sc.cells.get((y, x - 1))
                assert not (q and q[0] == "\\" and q[2] >= 0), (t, sc.rows())


def test_scroll_indicator_owns_its_row():
    dirs = [E("directory_number_%03d" % i, i % 9) for i in range(120)]
    for sel in (0, 30, 60, 119, FILES):
        sc = layout("/many", dirs, FILES_, 80, 24, sel=sel)
        assert sc.cam_max > 0
        rows = sc.rows()
        if sc.cam < sc.cam_max:
            assert rows[1].startswith("^")
            assert all(n == DECOR for (y, _x), (_c, _s, n) in sc.cells.items() if y == 1), rows[1]
        if sc.cam > 0:
            assert rows[22].startswith("v ") and rows[22].endswith("(pot)")
            assert all(n == DECOR for (y, _x), (_c, _s, n) in sc.cells.items() if y == 22), rows[22]
        assert sel in {n for (_c, _s, n) in sc.cells.values()}


def test_scroll_indicator_never_splits_wide_chars():
    dirs = [E("日本語のフォルダ名前%03d" % i, 5) for i in range(80)]
    for sel in (0, 40, 79):
        sc = layout("/cjk", dirs, [], 80, 24, sel=sel)
        check(sc, 80, 0, sel)
        for (y, x), (c, _s, _n) in sc.cells.items():
            if c == CONT:
                assert dw(sc.cells[(y, x - 1)][0]) == 2


def test_print_mode_sizes_to_full_tree_without_indicators():
    dirs = [E("d%04d" % i, 3) for i in range(1, 1201)]
    files = [E("a"), E("b"), E("c")]
    sc = layout("/print", dirs, files, 80, 2000, print_mode=True)
    assert sc.mode == "normal" and sc.cam_max == 0
    rows = sc.rows()
    text = "\n".join(rows)
    assert "d1200/" in text and "d0001/" in text and "(3 files)" in text
    assert not any(r.startswith("^") or r.endswith("(pot)") for r in rows)
    assert all(0 <= y < sc.H for (y, _x) in sc.cells)
    assert ":___________./~~~\\.___________:" in rows[-4]
    # the H argument does not matter in print mode
    small = layout("/print", dirs[:5], files, 80, 10, print_mode=True)
    big = layout("/print", dirs[:5], files, 80, 5000, print_mode=True)
    assert small.rows() == big.rows() and small.mode == "normal"


def test_sapling_more_marker_has_its_own_row():
    files = [E("長檔名測試文件編號%02d號報告草稿.txt" % i) for i in range(20)]
    for j in (0, 9, 19):
        sc = layout("/x/sap", [], files, 38, 12, sel=FILE_BASE + j)
        rows = sc.rows()
        assert all(dw(r) <= 38 for r in rows)
        for (y, x), (c, _s, _n) in sc.cells.items():
            if c != CONT and dw(c) == 2:
                assert sc.cells.get((y, x + 1), (None,))[0] == CONT
        if sc.cam < sc.cam_max:
            assert rows[1].strip() == "^ more"
        if sc.cam > 0:
            assert rows[10].endswith("v more")
        assert FILE_BASE + j in {n for (_c, _s, n) in sc.cells.values()}


def test_combining_marks_survive_in_labels():
    dirs = [E("cafe\u0301", 3), E("ascii", 2)]
    for W, H in ((80, 16), (80, 24), (30, 10)):
        sc = layout("/uni", dirs, [], W, H)
        assert any("cafe\u0301/" in r for r in sc.rows()), sc.rows()
        for line in sc.rows():
            assert dw(line) <= W


def test_special_files_are_not_in_the_crown():
    class S(E):
        def __init__(self, name, special):
            super().__init__(name, glyph="?")
            self.special = special

    files = [E("a.txt"), S("pipe", "p"), S("sock", "s")]
    sc = layout("/ff", [E("sub", 2)], files, 80, 24)
    text = "\n".join(sc.rows())
    assert "(1 file)" in text and "?" not in text
    only = layout("/ff", [E("sub", 2)], files[1:], 80, 24)
    assert only.order == [0] and "file" not in "\n".join(only.rows())


def test_tuft_instead_of_bare_stump():
    for dirs in ([], DIRS[:3]):
        sc = layout("/nofiles", dirs, [], 80, 24)
        leaves = [(y, x) for (y, x), (c, _s, n) in sc.cells.items() if c == "&" and n == TRUNK]
        assert len(leaves) >= 6
        trunk_top = min(y for (y, x), (c, _s, n) in sc.cells.items() if n == TRUNK and c != "&")
        assert min(y for y, _x in leaves) < trunk_top
        check(sc, len(dirs), 0)


def test_cache_ignores_counts_within_a_bucket_and_never_mutates():
    dirs = [E("n%02d" % i, 4 + i % 3) for i in range(12)]  # 4..6: one log2 bucket
    a = layout("/cache", dirs, FILES_, 100, 30, sel=3)
    dirs2 = [E(d.name, 7 - (d.cnt - 4)) for d in dirs]  # 7..5, same bucket
    dirs2[5].hidden = True
    b = layout("/cache", dirs2, FILES_, 100, 30, sel=3)
    assert {k: v[0] for k, v in a.cells.items()} == {k: v[0] for k, v in b.cells.items()}
    # the style of the hidden entry comes from the current objects, not from the cache
    st_a = {v[1] for v in a.cells.values() if v[2] == 5}
    st_b = {v[1] for v in b.cells.values() if v[2] == 5}
    assert st_a != st_b
    c = layout("/cache", dirs, FILES_, 100, 30, sel=3)
    assert c.cells == a.cells
    for res in L._CACHE.values():
        for br in res[5]:
            assert not hasattr(br, "entry")


def test_huge_listing_is_fast_after_first_layout():
    n = 5000
    dirs = [E("d%05d" % i, None) for i in range(n)]
    files = [E("f%05d" % i) for i in range(200)]
    sc = layout("/huge", dirs, files, 120, 40, sel=0)
    assert sc.mode == "dense"
    for i, d in enumerate(dirs):  # background counts arrive: must not force a relayout
        d.cnt = 1 + i % 40
    times = []
    cam = sc.cam
    for sel in list(range(1, 25)) + [n // 2, n - 1, FILES]:
        t = time.perf_counter()
        sc = layout("/huge", dirs, files, 120, 40, sel=sel, cam=cam)
        times.append(time.perf_counter() - t)
        cam = sc.cam
        assert sel in {nd for (_c, _s, nd) in sc.cells.values()}
    times.sort()
    assert times[len(times) // 2] < 0.030, times


def test_deterministic_across_cache():
    a = layout("/home/user", DIRS, FILES_, 120, 40, sel=1)
    L._CACHE.clear()
    b = layout("/home/user", DIRS, FILES_, 120, 40, sel=1)
    assert a.cells == b.cells and a.band == b.band


if given is not None:
    names = st.text(alphabet="abcxyz._- 中文日本語한국어" + "\u0301", min_size=1, max_size=30)

    @settings(max_examples=80, deadline=None)
    @given(st.lists(names, min_size=2, max_size=40, unique=True), st.sampled_from(SIZES),
           st.integers(0, 2 ** 32), st.booleans())
    def test_strictly_increasing_random(dnames, size, seed, with_files):
        dirs = [E(nm, (len(nm) * 7) % 30) for nm in dnames]
        W, H = size
        sc = layout("/r", dirs, FILES_ if with_files else [], W, H, seed=seed)
        if sc.mode not in ("tiny", "sapling"):
            bases_strictly_increasing(sc)
