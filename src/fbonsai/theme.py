"""Colour pairs with 256 -> 8 -> monochrome fallback (cbonsai-inspired palette)."""

import curses
import os

from .scene import BOLD, DIM, REVERSE, ROLE_MASK

# role -> (256-colour index, 8-colour, needs bold on 8 colours)
_ROLES = {
    1: (2, curses.COLOR_GREEN, False),    # dark leaf
    2: (3, curses.COLOR_YELLOW, False),   # dark wood
    3: (10, curses.COLOR_GREEN, True),    # bright leaf
    4: (11, curses.COLOR_YELLOW, True),   # bright wood
    5: (8, curses.COLOR_WHITE, False),    # text / pot / frames (grey)
    6: (9, curses.COLOR_RED, True),       # error
    7: (-1, -1, False),                   # labels: default foreground
}
_MONO = {3: curses.A_BOLD, 4: curses.A_BOLD, 6: curses.A_BOLD}


def want_color(mode: str) -> bool:
    if mode == "never":
        return False
    if mode == "always":
        return True
    return "NO_COLOR" not in os.environ or not os.environ.get("NO_COLOR")


class Theme:
    def __init__(self, mode: str = "auto") -> None:
        self.attr = dict(_MONO)
        self.color = False
        if not want_color(mode):
            # Monochrome: never touch colour pairs. If someone already called start_color()
            # (curses.wrapper does), make pair 0 the terminal default instead of white-on-black.
            try:
                if curses.has_colors():
                    curses.use_default_colors()
            except curses.error:
                pass
            return
        try:
            if not curses.has_colors():
                return
            curses.start_color()
        except curses.error:
            return
        try:
            curses.use_default_colors()
            bg = -1
        except curses.error:
            bg = curses.COLOR_BLACK  # no default colours -> black background, keep colours
        n = getattr(curses, "COLORS", 8)
        for role, (c256, c8, bold8) in _ROLES.items():
            fg = c256 if n >= 256 else c8
            if fg == -1 and bg != -1:
                fg = curses.COLOR_WHITE  # "default foreground" needs default colours too
            try:
                curses.init_pair(role, fg, bg)
            except curses.error:
                continue  # keep the monochrome attribute for this role only
            a = curses.color_pair(role)
            if n < 256 and bold8:
                a |= curses.A_BOLD
            self.attr[role] = a
            self.color = True

    def __call__(self, style: int) -> int:
        a = self.attr.get(style & ROLE_MASK, curses.A_NORMAL)
        if style & BOLD:
            a |= curses.A_BOLD
        if style & REVERSE:
            a |= curses.A_REVERSE
        if style & DIM:
            a |= curses.A_DIM
        return a
