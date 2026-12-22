"""--print: render a Scene to stdout as ANSI or plain text (like `tree`)."""

from .scene import BOLD, CONT, DIM, REVERSE, ROLE_MASK, Scene

_FG = {1: "32", 2: "33", 3: "92", 4: "93", 5: "90", 6: "91", 7: "39"}


def _sgr(style: int) -> str:
    parts = ["0", _FG.get(style & ROLE_MASK, "39")]
    if style & BOLD:
        parts.append("1")
    if style & DIM:
        parts.append("2")
    if style & REVERSE:
        parts.append("7")
    return "\x1b[" + ";".join(parts) + "m"


def to_text(sc: Scene, color: bool) -> str:
    """One pass over the cells (grouped by row): O(cells), not O(rows x cells)."""
    by_row: dict = {}
    for (y, x) in sc.cells:
        by_row.setdefault(y, []).append(x)
    if not by_row:
        return ""
    rows = []
    for y in range(min(by_row), max(by_row) + 1):
        xs = by_row.get(y)
        line = []
        cur = None
        if xs:
            for x in range(0, max(xs) + 1):
                c = sc.cells.get((y, x))
                if c is None:
                    if color and cur is not None:
                        line.append("\x1b[0m")
                        cur = None
                    line.append(" ")
                    continue
                ch, st, _n = c
                if ch == CONT:
                    continue
                if color and st != cur:
                    line.append(_sgr(st))
                    cur = st
                line.append(ch)
        if color and cur is not None:
            line.append("\x1b[0m")
        rows.append("".join(line).rstrip(" "))
    return "\n".join(rows) + "\n"
