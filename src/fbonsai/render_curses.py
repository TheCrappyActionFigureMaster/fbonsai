"""Low-level curses drawing: safe writes, scenes, boxes, growth animation."""

import curses
from typing import Iterable, List, Optional, Tuple

from .scene import CONT, TEXT, Scene
from .width import cw, dw, pad, truncate_end


def safe_addstr(win, y: int, x: int, s: str, attr: int = 0) -> None:
    """addstr that never raises, never touches the bottom-right cell and never
    starts a wide character in the last column."""
    H, W = win.getmaxyx()
    if y < 0 or y >= H or x >= W or not s:
        return
    if x < 0:
        # drop leading columns
        cut = 0
        out = []
        for c in s:
            if cut < -x:
                cut += cw(c)
                if cut > -x:  # half of a wide char hangs over the edge
                    out.append(" ")
                continue
            out.append(c)
        s = "".join(out)
        x = 0
    limit = W - x - (1 if y == H - 1 else 0)
    if limit <= 0:
        return
    if dw(s) > limit:
        # cut without splitting wide chars
        out = []
        used = 0
        for c in s:
            k = cw(c)
            if used + k > limit:
                break
            out.append(c)
            used += k
        s = "".join(out)
    try:
        win.addstr(y, x, s, attr)
    except curses.error:
        pass


def draw_cells(win, sc: Scene, theme, keys: Optional[Iterable[Tuple[int, int]]] = None) -> None:
    it = keys if keys is not None else sc.cells.keys()
    for (y, x) in it:
        c = sc.cells.get((y, x))
        if c is None or c[0] == CONT:
            continue
        safe_addstr(win, y, x, c[0], theme(c[1]))


def draw_box(win, y: int, x: int, h: int, w: int, title: str, right: str, lines: List[Tuple[str, int]], theme,
             clear: bool = True) -> None:
    """cbonsai-style +---+ box. lines: (text, style); text '-' is a separator."""
    if h < 3 or w < 6:
        return
    frame = theme(TEXT)
    inner = w - 4
    if clear:
        for yy in range(y, y + h):
            safe_addstr(win, yy, x, " " * w)
    t = "+- " + truncate_end(title, max(0, w - 8 - dw(right))) + " "
    r = (" " + right + " -+") if right else "-+"
    safe_addstr(win, y, x, t + "-" * max(0, w - dw(t) - dw(r)) + r, frame)
    for i in range(1, h - 1):
        safe_addstr(win, y + i, x, "|", frame)
        safe_addstr(win, y + i, x + w - 1, "|", frame)
    safe_addstr(win, y + h - 1, x, "+" + "-" * (w - 2) + "+", frame)
    for i, (text, st) in enumerate(lines[: h - 2]):
        if text == "-":
            safe_addstr(win, y + 1 + i, x, "|" + "-" * (w - 2) + "|", frame)
        else:
            safe_addstr(win, y + 1 + i, x + 2, pad(truncate_end(text, inner), inner), theme(st))


def animate(win, sc: Scene, theme, before, after, frames: int = 18, delay_ms: int = 16) -> None:
    """Grow the tree: draw sc.anim cells in up to `frames` steps.
    before() draws the static frame (pot, header...), after() overlays (panel, status).
    Any key press finishes the animation immediately (the key is kept)."""
    keys = sc.anim
    if not keys:
        return
    grown = set(keys)  # built once: `k not in set(keys)` per cell was O(n^2)
    pot = [k for k in sc.cells if k not in grown]
    n = len(keys)
    step = max(1, -(-n // frames))
    win.nodelay(True)
    try:
        for end in range(step, n + step, step):
            win.erase()
            before()
            draw_cells(win, sc, theme, pot)
            draw_cells(win, sc, theme, keys[: min(end, n)])
            after()
            win.refresh()
            try:
                ch = win.get_wch()
            except curses.error:
                ch = None
            if ch is not None:
                try:
                    if isinstance(ch, int):
                        curses.ungetch(ch)
                    else:
                        curses.unget_wch(ch)
                except (curses.error, OverflowError, TypeError, ValueError):
                    pass
                break
            curses.napms(delay_ms)
    finally:
        win.nodelay(False)
