"""Wind: the leaves sway slowly.

A pure render-time effect on a finished Scene: rows of leaves shift one
column with a slow gust, the lowest row of every pad stays attached to its
branch, and a leaf only ever moves into an empty cell, so labels, wood and
other pads are never touched.  The layout (and its cache) is not involved.
"""

import math
from dataclasses import replace
from typing import Dict, List, Tuple

from .scene import CONT, FILES, LEAF_BRIGHT, LEAF_DARK, ROLE_MASK, Scene

PERIOD = 8.0  # seconds per gust cycle: slow
STEP = 0.5  # seconds between wind frames
THRESH = 0.3  # how far into a gust a row must be before it leans

Run = Tuple[int, int, int, int, bool]  # (y, node, x0, x1, anchored)


def _is_leaf(cell) -> bool:
    ch, st, node = cell
    return (
        ch not in (CONT, ".", ":", "x")
        and (st & ROLE_MASK) in (LEAF_DARK, LEAF_BRIGHT)
        and (node >= 0 or node == FILES)
    )


def runs(sc: Scene) -> List[Run]:
    """Horizontal runs of leaf cells, per node and row. Cached on the scene."""
    cached = getattr(sc, "_wind_runs", None)
    if cached is not None:
        return cached
    by_row: Dict[Tuple[int, int], List[int]] = {}
    for (y, x), cell in sc.cells.items():
        if _is_leaf(cell):
            by_row.setdefault((cell[2], y), []).append(x)
    lowest: Dict[int, int] = {}
    for (node, y) in by_row:
        lowest[node] = max(lowest.get(node, y), y)
    out: List[Run] = []
    for (node, y), xs in by_row.items():
        xs.sort()
        start = prev = xs[0]
        for x in xs[1:] + [None]:
            if x is not None and x == prev + 1:
                prev = x
                continue
            # the lowest row of a branch pad holds on to the branch; the crown sways everywhere
            out.append((y, node, start, prev, node != FILES and y == lowest[node]))
            if x is not None:
                start = prev = x
    out.sort()
    sc._wind_runs = out  # type: ignore[attr-defined]
    return out


def offsets(sc: Scene, t: float) -> Tuple[int, ...]:
    """Desired shift (-1, 0, +1) of every run at time t (before collision checks)."""
    res = []
    base = 2 * math.pi * t / PERIOD
    for (y, node, _x0, _x1, anchored) in runs(sc):
        if anchored:
            res.append(0)
            continue
        # one gust for the whole tree, reaching higher rows and other pads a bit later
        s = math.sin(base - 0.06 * (sc.H - y) - 0.3 * (node % 5)) + 0.25 * math.sin(2.3 * base + node)
        res.append(1 if s > THRESH else (-1 if s < -THRESH - 0.45 else 0))
    return tuple(res)


def sway(sc: Scene, t: float) -> Tuple[Scene, Tuple[int, ...]]:
    """Return (scene with swayed leaves, signature). The signature changes only
    when something visibly moves, so callers can skip identical redraws."""
    rs = runs(sc)
    if not rs:
        return sc, ()
    want = offsets(sc, t)
    xmax = (sc.tree_w or sc.W) - 1
    cells = sc.cells
    new = None
    sig = []
    for (y, node, x0, x1, _a), off in zip(rs, want):
        if off == 0:
            sig.append(0)
            continue
        # the cell the run moves into, plus one beyond it, must be empty (keeps a gap before labels)
        head = x1 + 1 if off > 0 else x0 - 1
        beyond = head + off
        if not (0 <= head <= xmax) or (y, head) in cells or ((y, beyond) in cells and 0 <= beyond <= xmax):
            sig.append(0)
            continue
        if new is None:
            new = dict(cells)
        tail = x0 if off > 0 else x1
        moved = [(x, cells[(y, x)]) for x in range(x0, x1 + 1)]
        new.pop((y, tail), None)
        for x, cell in moved:
            new[(y, x + off)] = cell
        sig.append(off)
    if new is None:
        return sc, tuple(sig)
    return replace(sc, cells=new), tuple(sig)
