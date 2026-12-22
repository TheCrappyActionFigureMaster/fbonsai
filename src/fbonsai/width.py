"""Display-width helpers that are safe for CJK / wide characters."""

import os
import unicodedata

# Set to True when the locale cannot display non-ASCII text.
ASCII_ONLY = False


def _bad(c: str) -> bool:
    o = ord(c)
    if 0xD800 <= o <= 0xDFFF:  # lone surrogate (surrogateescape'd bytes)
        return True
    cat = unicodedata.category(c)
    if cat in ("Cc", "Cs", "Co", "Cn"):
        return True
    if cat == "Cf" and o not in (0x200D,):  # keep ZWJ out of trouble below
        return True
    return False


def sanitize(s: str) -> str:
    """Replace characters that must never reach the terminal with '?'."""
    out = []
    for c in s:
        if _bad(c) or c == "\u200d":
            out.append("?")
        elif ASCII_ONLY and ord(c) > 0x7E:
            out.append("?")
        else:
            out.append(c)
    return "".join(out)


def cw(c: str) -> int:
    # combining marks and variation selectors (VS15/VS16) attach to the previous char
    if unicodedata.combining(c) or c in "\ufe0e\ufe0f" or unicodedata.category(c) in ("Mn", "Me"):
        return 0
    if unicodedata.east_asian_width(c) in ("W", "F"):
        return 2
    return 1


def dw(s: str) -> int:
    return sum(cw(c) for c in s)


def _take(s: str, w: int) -> str:
    """Longest prefix of s whose display width is <= w."""
    out = []
    used = 0
    for c in s:
        k = cw(c)
        if used + k > w:
            break
        out.append(c)
        used += k
    return "".join(out)


def _take_tail(s: str, w: int) -> str:
    out = []
    used = 0
    for c in reversed(s):
        k = cw(c)
        if used + k > w:
            break
        out.append(c)
        used += k
    while out and cw(out[-1]) == 0:  # never start with an orphan combining mark
        out.pop()
    return "".join(reversed(out))


def pad(s: str, w: int) -> str:
    return s + " " * max(0, w - dw(s))


def truncate_end(s: str, w: int) -> str:
    """Truncate to display width <= w, ending with '~' when cut.

    Never splits a wide char; when one does not fit the result is one column
    narrower ("語言~", not "語言 ~").  Combining marks stay with their base char.
    """
    if w <= 0:
        return ""
    if dw(s) <= w:
        return s
    head = _take(s, w - 1)
    return head + "~"


def truncate_mid(s: str, w: int) -> str:
    """Truncate in the middle, keeping the file extension: very_lon~al.pdf"""
    if w <= 0:
        return ""
    if dw(s) <= w:
        return s
    root, ext = os.path.splitext(s)
    if not ext or dw(ext) + 4 > w:
        return pad(truncate_end(s, w), w)
    budget = w - dw(ext) - 1
    tail_w = min(max(1, budget // 3), dw(root))
    head = _take(root, budget - tail_w)
    tail = _take_tail(root, budget - dw(head))
    return pad(head + "~" + tail + ext, w)


def truncate_left(s: str, w: int) -> str:
    """Keep the end of a path: ...b/c/"""
    if w <= 0:
        return ""
    if dw(s) <= w:
        return s
    if w <= 3:
        return _take_tail(s, w)
    return "..." + _take_tail(s, w - 3)
