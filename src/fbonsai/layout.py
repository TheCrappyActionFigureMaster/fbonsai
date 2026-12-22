"""Bonsai layout: a pure function from a directory listing to a Scene.

Nothing here imports curses, so it can be unit-tested and ported.

Art direction "foliage pads" (moyogi, informal upright):

* a thick outlined trunk flares into roots above the pot, follows a seeded
  S-curve and tapers to a single column at the apex.  The edges follow the
  ideal curve with hysteresis (an error accumulator): an edge only steps
  once the curve has moved half a cell past it *in the direction the curve
  is going*, so edges never zigzag back and forth;
* every subdirectory is a short branch that leaves the trunk, rises
  diagonally and carries a cloud-shaped FOLIAGE PAD of ``&`` (3 rows when
  there is room, 2 or 1 when space is short).  The pad width grows with the
  log2 bucket of the child count, and its outer end stays inside a dome
  envelope ``E(t) = A * (1 - 0.55 * t**1.6)`` so the silhouette is a squat
  triangle;
* the files of the directory are the apex pad; a directory without files
  still gets a small tuft of leaves on top instead of a bare stump.

Navigation contract: branch i+1 always starts on a strictly higher row than
branch i (``band[i+1][1] < band[i][1]``) AND its label sits on a strictly
higher row than branch i's label, so j/k order is the visual bottom -> top
order and a left and a right pad never share a base row or a label row.

Algorithm (all in "v" space, v = rows above the pot, independent of the
camera):

1. the trunk outline is generated for a target height;
2. branches are placed bottom-up by a greedy packer: branch i gets the
   lowest base row > base(i-1) whose footprint (wood + pad + label) does
   not touch the trunk or any earlier footprint (with a one-cell halo) and
   whose label row is above label(i-1);
3. the apex pad is packed above the last branch base;
4. this is done for a ladder of modes -- normal (3-row pads with a blank
   row between them), relaxed (3-row pads touching), mixed (3-row pads in
   the lower half, 2-row above), compact (2-row), slim (2-row below,
   1-row above), dense (1-row pads) -- and the roomiest one that fits on
   the screen without scrolling wins.  Only when nothing fits does the tree
   scroll (compact while it stays within 2.5 screens, else dense).

The packing does not depend on the selection or the camera, so it is
cached per (path, size, seed, listing shape); child counts enter the key
only as log2 buckets, so background counting does not reshuffle the tree.
Moving the selection only re-renders the visible rows.
"""

import math
import os
from bisect import bisect_left, bisect_right
from typing import List, Optional, Sequence

from .rng import Rng, fnv1a64
from .scene import (
    BOLD, CONT, DECOR, DIM, FILE_BASE, FILES, LEAF_BRIGHT, LEAF_DARK, POT, REVERSE, TEXT, TRUNK,
    WOOD_BRIGHT, WOOD_DARK, Scene,
)
from .width import cw, dw, sanitize, truncate_end, truncate_left

LABEL = 7  # default-foreground text role (see theme.py)

POT_B1 = [
    ":___________./~~~\\.___________:",
    " \\                           / ",
    "  \\_________________________/ ",
    "  (_)                     (_)  ",
]
POT_B2 = [
    "(---./~~~\\.---)",
    " (           ) ",
    "  (_________)  ",
]
ROOT = "_/~|~\\_"

BIG = 10 ** 6  # "unbounded" height for --print


def tree_width(W: int, panel: bool) -> int:
    if panel and W >= 72:
        P = max(24, min(40, round(W * 0.33)))
        return W - P - 1
    return W


def pretty_path(path: str, home: Optional[str]) -> str:
    p = sanitize(path)
    if home:
        h = sanitize(home.rstrip("/"))
        if h and (p == h or p.startswith(h + "/")):
            p = "~" + p[len(h):]
    if not p.endswith("/"):
        p += "/"
    return p


class _Canvas:
    def __init__(self, sc: Scene, top: int, bot: int, xmax: int) -> None:
        self.sc = sc
        self.top, self.bot, self.xmax = top, bot, xmax
        self.cells = sc.cells

    def inside(self, y: int, x: int) -> bool:
        return self.top <= y <= self.bot and 0 <= x < self.xmax

    def free(self, y: int, x: int, s: str) -> bool:
        for c in s:
            k = cw(c)
            for dx in range(k):
                if not self.inside(y, x + dx) or (y, x + dx) in self.cells:
                    return False
            x += k
        return True

    def _unsplit(self, y: int, x: int) -> None:
        """About to overwrite (y, x): drop the other half of a wide char living there."""
        old = self.cells.get((y, x))
        if old is None:
            return
        if old[0] == CONT:
            lead = self.cells.get((y, x - 1))
            if lead is not None and lead[0] != CONT:
                del self.cells[(y, x - 1)]
        elif dw(old[0]) == 2:
            nxt = self.cells.get((y, x + 1))
            if nxt is not None and nxt[0] == CONT:
                del self.cells[(y, x + 1)]

    def put(self, y: int, x: int, s: str, style: int, node: int, keys: Optional[list] = None) -> None:
        last = None  # cell of the previous glyph of s (combining marks attach to it)
        for c in s:
            k = cw(c)
            if k == 0:
                if last is not None:
                    ch, st, nd = self.cells[last]
                    self.cells[last] = (ch + c, st, nd)
                continue
            last = None
            if self.inside(y, x) and (k == 1 or self.inside(y, x + 1)):
                old = self.cells.get((y, x))
                if old is not None and old[2] != node and old[2] not in (DECOR,) and node != DECOR:
                    self.sc.collisions.append((y, x, old[2], node))
                self._unsplit(y, x)
                if k == 2:
                    self._unsplit(y, x + 1)
                self.cells[(y, x)] = (c, style, node)
                last = (y, x)
                if keys is not None:
                    keys.append((y, x))
                if k == 2:
                    self.cells[(y, x + 1)] = (CONT, style, node)
            x += k

    def clear_row(self, y: int, x0: int = 0, x1: Optional[int] = None) -> None:
        """Blank columns x0..x1-1 of row y without leaving half of a wide char behind."""
        if x1 is None:
            x1 = self.xmax
        for x in range(x0, x1):
            self.cells.pop((y, x), None)
        c = self.cells.get((y, x1))
        if c is not None and c[0] == CONT:
            del self.cells[(y, x1)]
        if x0 > 0:
            c = self.cells.get((y, x0 - 1))
            if c is not None and c[0] != CONT and dw(c[0]) == 2:
                del self.cells[(y, x0 - 1)]


# ---------------------------------------------------------------------------
# tree layout

# mode: (pad rows lower half, pad rows upper half, vertical halo between pads, apex rows,
#        pad width factor)
MODES = {
    "normal": (3, 3, 1, 3, 1.0),
    "relaxed": (3, 3, 0, 3, 1.0),
    "mixed": (3, 2, 0, 3, 1.0),
    "compact": (2, 2, 0, 2, 0.9),
    "slim": (2, 1, 0, 2, 0.85),
    "dense": (1, 1, 0, 1, 0.7),
}
RISE = {3: (1, 2), 2: (1, 1), 1: (0, 0)}  # branch rise (rows) for a pad of that height


def _bucket(cnt) -> Optional[int]:
    """log2 bucket of a child count: None stays None, 0 stays 0, 1 -> 1, 2-3 -> 2, 4-7 -> 3..."""
    if cnt is None:
        return None
    try:
        c = int(cnt)
    except (TypeError, ValueError):
        return None
    return max(0, min(c, 1 << 20)).bit_length()


def _shape_key(e) -> tuple:
    return (e.name, _bucket(getattr(e, "cnt", None)), bool(getattr(e, "unreadable", False)),
            bool(getattr(e, "is_link", False)))


HUGE = 400  # above this many subdirectories the pad size ignores child counts


def _shape_keys(dirs) -> tuple:
    """Cache-key part of the listing; hot path (runs on every keypress).

    Child counts only enter as log2 buckets.  In huge listings they only tell empty from
    non-empty, so counts trickling in from the background counter do not force a relayout.
    """
    huge = len(dirs) > HUGE
    try:
        out = []
        app = out.append
        for e in dirs:
            c = e.cnt
            if c is not None:
                if c.__class__ is not int or not 0 <= c < 1 << 20:
                    raise AttributeError
                c = c.bit_length()
            if huge:
                c = 0 if c == 0 else 3
            app((e.name, c, bool(e.unreadable), bool(e.is_link)))
        return tuple(out)
    except AttributeError:
        keys = [_shape_key(e) for e in dirs]
        if huge:
            keys = [(k[0], 0 if k[1] == 0 else 3, k[2], k[3]) for k in keys]
        return tuple(keys)


class _Br:
    """Shape parameters of one branch; derived only from its cache-key tuple."""

    __slots__ = ("i", "side", "rnd", "kind", "lab", "lw", "t", "cb", "link")


def _params(i: int, key: tuple, base: str, seed: int, side: int, n: int) -> _Br:
    name, cb, unreadable, link = key
    b = _Br()
    b.i, b.side, b.cb, b.link = i, side, cb, link
    r = Rng(fnv1a64(os.fsencode(base.rstrip("/") + "/" + name)) ^ seed)
    b.rnd = [r.below(1 << 16) for _ in range(16)]  # fixed draw count: portable
    if unreadable:
        b.kind = "dead"
    elif cb == 0:
        b.kind = "bare"
    else:
        b.kind = "pad"
    b.lab = sanitize(name) + ("@" if link else "/")
    b.lw = dw(b.lab)
    b.t = i / (n - 1) if n > 1 else 0.0  # 0 = lowest tier, 1 = highest
    return b


def _follow(e: int, target: float, slope: float, last: int) -> int:
    """One step of a hysteresis rounder (an error accumulator on the edge position).

    The edge moves toward target only in the direction the curve travels, by half a
    cell of accumulated error -- a full cell when that would reverse its last move, so
    an edge turns round smoothly at the ends of the S-curve instead of zigzagging.
    """
    err = target - e
    up = 0.5 if last >= 0 else 1.0
    dn = 0.5 if last <= 0 else 1.0
    if err >= up and slope > 1e-9:
        return e + 1
    if err <= -dn and slope < -1e-9:
        return e - 1
    if err >= 1.5:
        return e + 1
    if err <= -1.5:
        return e - 1
    return e


class _Trunk:
    """Trunk outline for v = 0..n: left edge L, right edge R (inclusive)."""

    def __init__(self, seed: int, x0: int, TW: int, est: int, n: int) -> None:
        r = Rng(seed ^ 0x74)
        sgn = 1 if r.below(2) else -1
        ph = (r.below(1000) / 1000.0 - 0.5) * 0.8
        per = float(max(10, min(est, 44)))
        A = max(0.5, min(per / 6.0, est / 5.0, TW / 16.0, 4.0))
        if TW >= 150 and est >= 22:
            iw0 = 5
        elif TW >= 110 and est >= 16:
            iw0 = 4
        elif TW >= 50 and est >= 9:
            iw0 = 3
        else:
            iw0 = 2 if est >= 6 else 1
        self.n = n
        s0 = math.sin(ph)

        def ideal(v: int):
            u = v - 1
            c = x0 + sgn * A * (math.sin(2 * math.pi * 0.8 * u / per + ph) - s0)
            t = u / max(1.0, est - 1.0)
            w = 1.0 + (iw0 + 1) * max(0.0, 1.0 - t / 0.75) ** 0.9
            return c - (w - 1) / 2.0, c + (w - 1) / 2.0

        L: List[int] = []
        R: List[int] = []
        plf = prf = 0.0
        dl = dr = 0  # last non-zero step of each edge
        for v in range(1, n + 1):
            lf, rf = ideal(v)
            if not L:
                lt, rt = int(math.floor(lf + 0.5)), int(math.floor(rf + 0.5))
            else:
                lp, rp = L[-1], R[-1]
                lt = _follow(lp, lf, lf - plf, dl)
                rt = _follow(rp, rf, rf - prf, dr)
                if rt < lt:
                    rt = lt
                if rt - lt > rp - lp:  # never widen going up
                    if lt < lp:
                        lt = lp
                    if rt - lt > rp - lp:
                        rt = lt + (rp - lp)
            if rt - lt == 1:
                # a two-column outline would draw as '//' or '||': taper to one column.  The
                # merge never steps an edge back against its last move; the edge on the
                # outside of the bend may close in by two cells at once (it draws as "| \").
                c = (lf + rf) / 2.0

                def cost(x):
                    if not L:
                        return (0, abs(c - x))
                    bad = 0
                    for e, de in ((L[-1], dl), (R[-1], dr)):
                        st = x - e
                        if st * de < 0 or abs(st) > 2 or (abs(st) == 2 and st * de <= 0):
                            bad += 1
                    return (bad, abs(c - x))

                best = min((lt, rt), key=cost)
                if cost(best)[0] == 0:
                    lt = rt = best
                elif L:  # merging now would zigzag: hold the outline for a row
                    lt, rt = L[-1], R[-1]
                else:
                    lt = rt = best
            plf, prf = lf, rf
            rt = max(lt, rt)
            if L and lt == rt and L[-1] != R[-1]:
                dl = dr = 0  # merged into one stroke: it starts with no direction memory
            elif L:
                if lt != L[-1]:
                    dl = lt - L[-1]
                if rt != R[-1]:
                    dr = rt - R[-1]
            L.append(lt)
            R.append(rt)
        # v = 0 is the root flare
        self.L = [L[0] - 1] + L
        self.R = [R[0] + 1] + R
        self.roots = (1 + r.below(3), 1 + r.below(3))

    def cells(self, v: int):
        """(x, ch) of the trunk row v (v >= 1, not the apex row)."""
        L, R = self.L, self.R
        lo, hi = L[v], R[v]
        nl = L[v + 1] if v + 1 <= self.n else lo
        nr = R[v + 1] if v + 1 <= self.n else hi
        if lo == hi:
            m = (nl + nr) / 2.0 - lo
            return [(lo, "/" if m > 0.4 else "\\" if m < -0.4 else "|")]
        out = [(lo, "/" if nl > lo else "\\" if nl < lo else "|")]
        out.append((hi, "/" if nr > hi else "\\" if nr < hi else "|"))
        return out

    def root_cells(self):
        lo, hi = self.L[0], self.R[0]
        a, b = self.roots
        out = [(lo - k, "_") for k in range(a, 0, -1)]
        out.append((lo, "/"))
        out.append((hi, "\\"))
        out += [(hi + k, "_") for k in range(1, b + 1)]
        return out

    def occupied(self):
        s = set()
        for v in range(0, self.n + 1):
            x0 = self.L[v] - (self.roots[0] if v == 0 else 0)
            x1 = self.R[v] + (self.roots[1] if v == 0 else 0)
            for x in range(x0, x1 + 1):
                s.add((v, x))
        return s


def _fit_label(lab: str, LW: int, i: int) -> str:
    if LW <= 0:
        return ""
    if dw(lab) <= LW:
        return lab
    if LW >= 4:
        return truncate_end(lab, LW)
    tag = f"#{i + 1}"
    return tag if dw(tag) <= LW else ""


def _pad_rows(hp: int, pw: int, rnd) -> list:
    """Spans (u_in, u_out) per pad row, bottom -> top, in outward units from the anchor."""
    j = [(rnd[4 + k] >> 3) % 2 for k in range(6)]
    if hp >= 3:
        rows = [(-1 + j[0], pw - 2 - j[1]), (-2, pw - 1), (j[2], pw - 3 - j[3])]
    elif hp == 2:
        rows = [(-1, pw - 1 - j[1]), (j[2] if pw < 6 else 1 - j[2] + j[4], pw - 2 - j[3])]
    else:
        rows = [(0, pw - 1)]
    return [(a, max(a, b)) for a, b in rows]


def _hole(rnd, k: int, u: int) -> bool:
    """About 6% of interior pad cells are left open, deterministically."""
    h = (rnd[2] << 16 | (k & 0xFF) << 8 | (u & 0xFF)) & 0xFFFFFFFF
    h = ((h ^ (h >> 16)) * 0x45D9F3B) & 0xFFFFFFFF
    h = ((h ^ (h >> 16)) * 0x45D9F3B) & 0xFFFFFFFF
    h ^= h >> 16
    return h % 16 == 0


class _Packer:
    def __init__(self, tr: _Trunk, TW: int, mode: str, x0: int) -> None:
        self.tr, self.TW, self.x0 = tr, TW, x0
        self.mp = MODES[mode]
        self.mode = mode
        self.tset = tr.occupied()
        self.blocked = set()
        # dome envelope half-width for the outer end of the pads
        self.A = max(8.0, min(TW / 2.0 - 6.0, 0.34 * TW))

    # ---- footprints ----------------------------------------------------
    def branch(self, b: _Br, vb: int):
        hp_lo, hp_hi, _vh, _cr, fac = self.mp
        hp = hp_lo if b.t < 0.5 else hp_hi
        r_lo, r_hi = RISE[hp]
        TW, tr = self.TW, self.tr
        right = b.side == 1
        d = 1 if right else -1
        vbc = min(vb, tr.n)
        edge = tr.R[vbc] + 1 if right else tr.L[vbc] - 1
        room = TW - edge if right else edge + 1
        rise = r_lo + b.rnd[0] % (r_hi - r_lo + 1)
        scale = max(0.85, min(1.6, TW / 64.0))
        cb = b.cb
        pfloor = 4 if hp >= 2 else 3
        if b.kind == "pad":
            base = 6.5 if cb is None else 6.0 + 2.2 * cb
            pw0 = max(pfloor, round(min(base, 18.0) * scale * (1.0 - 0.4 * b.t) * fac))
            hp_b = hp
        else:
            pw0, hp_b = (3 if b.kind == "bare" else 1), 1
        flat0 = round((1.0 - b.t) * 2.5 * scale) + b.rnd[1] % 2
        if self.mode == "dense":
            flat0 = min(flat0, 2)
        fmin = 1 if rise == 0 else 0
        # a branch leaving a trunk edge that leans outward would stack '//' or '\\'
        if rise and vbc + 1 <= tr.n:
            if (right and tr.R[vbc + 1] > tr.R[vbc]) or (not right and tr.L[vbc + 1] < tr.L[vbc]):
                fmin = 1
        flat0 = max(flat0, fmin)
        if b.kind == "pad":
            # dome envelope: the outer end of the pad stays inside x0 +- E(t)
            E = self.A * (1.0 - 0.55 * b.t ** 1.6)
            reach = (self.x0 + E - edge) if right else (edge - (self.x0 - E))
            pw0 = max(pfloor, min(pw0, int(reach) - flat0 - rise))
        LWfull = b.lw
        cap = max(10, min(28, TW * 2 // 5))
        LW = min(LWfull, cap)
        pw, flat = pw0, flat0
        pmin = max(pfloor, round(pw0 * 0.75)) if b.kind == "pad" else pw0
        pmin2 = max(pfloor, round(pw0 * 0.5)) if b.kind == "pad" else pw0
        while flat + rise + pw + 1 + LW > room:
            if pw > pmin:
                pw -= 1
            elif flat > fmin:
                flat -= 1
            elif pw > pmin2:
                pw -= 1
            elif LW > 12:
                LW -= 1
            elif LW > 8:
                LW -= 1
            elif pw > 3 and b.kind == "pad":
                pw -= 1
            elif LW > 4:
                LW -= 1
            elif LW > 0:
                LW = 0
            elif pw > 1:
                pw -= 1
            else:
                break
        items = []  # (v, x, text, role, k)
        for k in range(flat):
            items.append((vb, edge + d * k, "." if b.link else "_", "w", 0))
        for k in range(rise):
            items.append((vb + k, edge + d * (flat + k), "/" if right else "\\", "w", 0))
        vp = vb + rise
        anchor = edge + d * (flat + rise)
        spans = []
        if b.kind == "pad":
            rows = _pad_rows(hp_b, pw, b.rnd)
            kl = 1 if len(rows) >= 3 else 0
            # droop: a few leaves hang beside the last stretch of the rising branch
            if hp_b >= 3 and rise >= 2 and pw >= 6:
                for u in range(1, pw // 2):
                    x = anchor + d * u
                    if 0 <= x < TW:
                        items.append((vp - 1, x, "&", "l", 0))
            for k, (ui, uo) in enumerate(rows):
                v = vp + k
                vv = min(v, tr.n)
                if right:
                    lim = tr.R[vv] + 2
                    x1 = anchor + uo
                    x0 = max(anchor + ui, lim)
                else:
                    lim = tr.L[vv] - 2
                    x0 = anchor - uo
                    x1 = min(anchor - ui, lim)
                x0 = max(0, x0)
                x1 = min(TW - 1, x1)
                if x1 < x0:
                    x0 = x1 = anchor
                spans.append((v, x0, x1))
                # ragged cloud edge: now and then a stray leaf off the outer/inner end
                notch = set()
                if k != kl and x1 - x0 >= 6:
                    bits = b.rnd[12 + k] >> 4
                    if bits % 3 == 0:
                        notch.add(x1 - 1 if right else x0 + 1)
                    if (bits >> 2) % 4 == 0:
                        notch.add(x0 + 1 if right else x1 - 1)
                holed = k == kl or not notch and x1 - x0 < 7 or x1 - x0 < 5  # at most one hole
                for x in range(x0, x1 + 1):
                    if x in notch:
                        continue
                    if not holed and x0 + 1 < x < x1 - 1 and x - 1 not in notch and x + 1 not in notch \
                            and _hole(b.rnd, k, abs(x - anchor)):
                        holed = True
                        continue
                    items.append((v, x, "&", "l", k))
        else:
            bud = "x" if b.kind == "dead" else (".:." if pw >= 3 else ".")
            x0 = anchor if right else anchor - (len(bud) - 1)
            x1 = x0 + len(bud) - 1
            spans.append((vp, x0, x1))
            for k, ch in enumerate(bud):
                items.append((vp, x0 + k, ch, "l", 0))
        kl = 1 if len(spans) >= 3 else 0
        placed = None
        if LW < LWfull and len(spans) >= 2:
            # look a few rows up for room for the whole name before truncating it
            cands = [(v, sx0, sx1) for (v, sx0, sx1) in spans[kl + 1:]]
            vt, tx0, tx1 = spans[-1]
            vv = min(vt + 1, tr.n)
            if right:
                cands.append((vt + 1, None, max(tx0, tr.R[vv] + 2) - 2))
            else:
                cands.append((vt + 1, min(tx1, tr.L[vv] - 2) + 2, None))
            for (v, sx0, sx1) in cands:
                if right:
                    lx = sx1 + 2
                    if lx + LWfull <= TW:
                        placed = (v, lx, b.lab)
                        break
                else:
                    lx = sx0 - 1 - LWfull
                    if lx >= 0:
                        placed = (v, lx, b.lab)
                        break
        if placed is None:
            lv, lx0, lx1 = spans[kl]
            if right:
                LW = min(LW, TW - (lx1 + 2))
            else:
                LW = min(LW, lx0 - 1)
            text = _fit_label(b.lab, LW, b.i)
            if text:
                placed = (lv, lx1 + 2 if right else lx0 - 1 - dw(text), text)
        if placed is not None:
            items.append((placed[0], placed[1], placed[2], "t", 0))
        return items

    def apex(self, vc: int, nF: int, crng_seed: int, has_branches: bool):
        """Apex pad (files) or a small tuft of leaves, sitting on trunk row vc."""
        tr, TW = self.tr, self.TW
        vv = min(vc, tr.n)
        cc = (tr.L[vv] + tr.R[vv]) // 2
        # dense mode saves a row: the pad sits right on the trunk top, without a fork
        fork = self.mode != "dense"
        items = [(vc, cc - 1, "\\", "w", 0), (vc, cc + 1, "/", "w", 0)] if fork else []
        r0 = vc + 1 if fork else vc
        r = Rng(crng_seed)
        if not nF:
            wid = 7 if has_branches else 9
            wid = max(3, min(wid, 2 * min(cc, TW - 1 - cc) - 1))
            for k, f in enumerate((1.0, 0.6)):
                half = max(1, round(wid * f / 2.0))
                jl, jr = r.below(2), r.below(2)
                x0 = max(0, cc - half + (jl if k else 0))
                x1 = min(TW - 1, cc + half - (jr if k else 0))
                for x in range(x0, x1 + 1):
                    items.append((r0 + k, x, "&", "u", k))
            return items, cc
        Cr = self.mp[3]
        scale = max(0.75, min(1.5, TW / 64.0))
        wid = round(min(24.0, 8.0 + 2.4 * math.sqrt(nF)) * scale * (0.9 if Cr < 3 else 1.0))
        wid = max(7, min(wid, 2 * min(cc, TW - 1 - cc) - 1))
        prof = {3: [0.8, 1.0, 0.6], 2: [1.0, 0.65], 1: [1.0]}[Cr]
        spans = []
        for k, f in enumerate(prof):
            half = max(1, round(wid * f / 2.0))
            jl, jr = r.below(2), r.below(2)
            x0 = max(0, cc - half + jl)
            x1 = min(TW - 1, cc + half - jr)
            spans.append((r0 + k, x0, x1))
            for x in range(x0, x1 + 1):
                items.append((r0 + k, x, None, "c", k))
        kl = 1 if Cr == 3 else 0
        lab = f"({nF} file{'s' if nF != 1 else ''})"
        done = False
        for text in (lab, f"({nF})"):
            for k in [kl] + [j for j in range(len(spans)) if j != kl]:
                lv, lx0, lx1 = spans[k]
                if lx1 + 2 + dw(text) <= TW:
                    items.append((lv, lx1 + 2, text, "t", 0))
                    done = True
                    break
                if lx0 - 1 - dw(text) >= 0:
                    items.append((lv, lx0 - 1 - dw(text), text, "t", 0))
                    done = True
                    break
            if done:
                break
        return items, cc

    # ---- occupancy -----------------------------------------------------
    @staticmethod
    def _expand(items):
        for (v, x, text, role, k) in items:
            if role == "t":
                for c in text:
                    w = cw(c)
                    for dx in range(w):
                        yield v, x + dx, role
                    x += w
            else:
                yield v, x, role

    def free(self, items, trunk_too: bool = True) -> bool:
        bl, ts = self.blocked, self.tset
        for v, x, _r in self._expand(items):
            if (v, x) in bl or (trunk_too and (v, x) in ts):
                return False
        return True

    def add(self, items) -> None:
        bl = self.blocked
        vh = self.mp[2]
        for v, x, role in self._expand(items):
            bl.add((v, x))
            bl.add((v, x - 1))
            bl.add((v, x + 1))
            if vh and role in ("l", "c", "u"):
                bl.add((v - 1, x))
                bl.add((v + 1, x))


def _label_row(items, vb: int) -> int:
    for it in items:
        if it[3] == "t":
            return it[0]
    return vb


def _pack(branches, nF, tr, TW, mode, first, crown_seed, x0, bare_h=4):
    pk = _Packer(tr, TW, mode, x0)
    placed = []  # (vb, items, vtop) per branch
    prev = first - 1
    prev_lab = first - 1
    for b in branches:
        # strictly increasing base rows AND label rows: j/k order == what the eye
        # sees bottom -> top (the highlighted label is where the eye goes)
        v = prev + 1
        while True:
            items = pk.branch(b, v)
            lv = _label_row(items, v)
            if (pk.free(items) and lv > prev_lab) or v > prev + 400:
                break
            v += 1
        pk.add(items)
        placed.append((v, tuple(items), max([it[0] for it in items] + [v])))
        prev = v
        prev_lab = max(prev_lab, _label_row(items, v))
    vc = max(prev + 1, 3) if branches else bare_h
    while True:
        items, cc = pk.apex(vc, nF, crown_seed, bool(branches))
        if pk.free(items, trunk_too=False) or vc > prev + 400:
            break
        vc += 1
    atop = max([it[0] for it in items] + [vc])
    top = max([atop] + [p[2] for p in placed])
    fork = mode != "dense"
    return tuple(placed), (vc, tuple(items), cc, atop, fork), top


def _lower_bound(mode: str, n: int) -> int:
    hp_lo, hp_hi, vh = MODES[mode][:3]
    return max(n, (n // 2) * (min(hp_lo, hp_hi) + vh))


def _grow(branches, nF, SEED, x0, TW, vmax, print_mode, crown_seed):
    """Pick the roomiest mode that fits; returns (mode, trunk, placed, apex, used rows)."""
    n = len(branches)
    vref = max(12, int(2.5 * n) + 10)  # trunk curvature reference height

    def run(mode, first, passes=2):
        hp = MODES[mode][0]
        est = min(vmax, first + n * (hp + 1) // 2 + MODES[mode][3] + 2)
        for _p in range(passes):
            tr = _Trunk(SEED, x0, TW, max(3, min(est, vref)), est + 4 * n + 60)
            placed, apex, used = _pack(branches, nF, tr, TW, mode, first, crown_seed, x0,
                                       min(7, max(4, vmax // 3)))
            if apex[0] == est:
                break
            est = apex[0]
        return (mode, tr, placed, apex, used)

    def first_of(mode):
        return 3 if MODES[mode][0] >= 3 else 2

    ladder = (("normal", 3), ("relaxed", 3), ("relaxed", 2), ("mixed", 2), ("compact", 2),
              ("compact", 1), ("slim", 1), ("dense", 2), ("dense", 1))
    if print_mode:
        ladder = (("normal", 3),)
    res = r = None
    tried = {}
    for mode, first in ladder:
        if _lower_bound(mode, n) > vmax:
            continue
        if mode in tried and tried[mode][1] - (tried[mode][0] - first) > vmax:
            continue  # a lower first branch cannot save enough rows
        r = run(mode, first, 2 if _lower_bound(mode, n) <= 2 * vmax else 1)
        tried[mode] = (first, r[4])
        if r[4] <= vmax:
            res = r
            break
    if res is None:
        # it has to scroll: prefer 2-row pads while the scroll stays moderate
        if _lower_bound("compact", n) <= 2.5 * vmax:
            r = run("compact", 2, 1)
            if r[4] <= 2.5 * vmax:
                res = r
        if res is None:
            if r is not None and r[0] == "dense" and r[2] and r[2][0][0] == 2:
                res = r
            else:
                res = run("dense", 2, 1)
    else:
        # spare rows: lift the first branch so some bare trunk shows (about 1/5 of the tree)
        mode, used = res[0], res[4]
        f0 = res[2][0][0] if res[2] else first_of(mode)
        f1 = min(f0 + (vmax - used), max(f0, round(0.2 * used)))
        if f1 > f0 and res[2]:
            r = run(mode, f1)
            if r[4] <= vmax:
                res = r
    return res


_CACHE: dict = {}
_CACHE_MAX = 12


def _cached_grow(key, path, keys, seed, s0, nF, SEED, x0, TW, vmax, print_mode, crown_seed):
    res = _CACHE.get(key)
    if res is not None:
        # refresh LRU position without touching the (immutable) entry
        del _CACHE[key]
        _CACHE[key] = res
        return res
    n = len(keys)
    branches = [_params(i, k, path, seed, (i + s0) % 2, n) for i, k in enumerate(keys)]
    g = _grow(branches, nF, SEED, x0, TW, vmax, print_mode, crown_seed)
    placed = g[2]
    extra = {  # read-only render helpers
        "vbs": tuple(p[0] for p in placed),  # strictly increasing
        "spans": tuple((b.i, p[0], p[2]) for b, p in zip(branches, placed)),
        "side": {b.i: b.side for b in branches},
        "hmax": max([p[2] - p[0] for p in placed] or [0]),
    }
    res = g + (tuple(branches), extra)
    while len(_CACHE) >= _CACHE_MAX:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[key] = res
    return res


def layout(
    path: str,
    dirs: Sequence,
    files: Sequence,
    W: int,
    H: int,
    sel: Optional[int] = None,
    cam: int = 0,
    seed: int = 0,
    panel: bool = True,
    home: Optional[str] = None,
    print_mode: bool = False,
) -> Scene:
    """Lay out the current directory as a bonsai.

    path   -- real path of the current directory (seed source)
    dirs   -- Entry-like objects with .name .cnt .is_link .unreadable .hidden
    files  -- Entry-like objects with .glyph .broken (.special ones are ignored here)
    sel    -- selected node id (branch index or FILES) or None
    cam    -- previous camera offset (rows scrolled), adjusted to keep sel visible
    print_mode -- --print: no scrolling, H is ignored and the Scene is as tall as the tree
    """
    sc = Scene(W=W, H=H)
    if W < 20 or (H < 8 and not print_mode):
        sc.mode = "tiny"
        sc.message = f"terminal too small ({W}x{H})"
        return sc
    if not print_mode and (W < 40 or H < 12):
        return sapling(path, dirs, files, W, H, sel, cam, home)

    # devices, sockets and FIFOs are panel-only, never part of the crown
    files = [f for f in files if not getattr(f, "special", "")]

    TW = W if print_mode else tree_width(W, panel)
    sc.tree_w = TW
    sc.panel = TW != W
    pot = POT_B1 if (TW >= 35 and (print_mode or H >= 16)) else POT_B2
    potW, potH = len(pot[0]), len(pot)
    potX = (TW - potW) // 2
    x0 = potX + potW // 2

    if print_mode:
        top = 0
        vmax = BIG
    else:
        top = 1
        bot = H - 2
        potTop = bot + 1 - potH
        yb = potTop - 1
        vmax = yb - top

    SEED = fnv1a64(os.fsencode(path)) ^ seed
    s0 = Rng(SEED ^ 0x5D).below(2)
    n = len(dirs)
    nF = len(files)
    crown_seed = SEED ^ 0x63

    keys = _shape_keys(dirs)
    key = (path, seed, TW, vmax, x0, print_mode, nF, keys)
    mode, tr, placed, (Ht, apex_items, cc, atop, fork), used, branches, extra = _cached_grow(
        key, path, keys, seed, s0, nF, SEED, x0, TW, vmax, print_mode, crown_seed)
    sc.mode = mode

    if print_mode:
        yb = used + top
        potTop = yb + 1
        bot = potTop + potH - 1
        H = bot + 1
        sc.H = H
    cv = _Canvas(sc, top, bot, TW)

    # ---- camera ---------------------------------------------------------
    cam_max = 0 if print_mode else max(0, used - vmax)
    if cam_max == 0:
        cam = 0
    else:
        band = None
        if sel is not None and 0 <= sel < n:
            band = (placed[sel][0], placed[sel][2])
        elif sel == FILES and nF:
            band = (Ht, atop)
        if band:
            lo_need = band[1] + 2 - (yb - top)
            hi_need = band[0] - 2 - yb + bot
            if cam < lo_need:
                cam = lo_need
            if cam > hi_need:
                cam = hi_need
        cam = max(0, min(cam, cam_max))
    sc.cam, sc.cam_max = cam, cam_max

    def row(v: int) -> int:
        return yb - v + cam

    sel_v = None
    if sel is not None and 0 <= sel < n:
        sel_v = placed[sel][0]
    elif sel == FILES and nF:
        sel_v = Ht

    v_lo = yb - bot + cam  # lowest / highest v on screen
    v_hi = yb - top + cam

    groups = []
    # ---- trunk ------------------------------------------------------------
    for v in range(max(0, v_lo), min(Ht if fork else Ht - 1, v_hi) + 1):
        if v == 0:
            cells = tr.root_cells()
        elif v == Ht:
            cells = [((tr.L[v] + tr.R[v]) // 2, "|")]
        else:
            cells = tr.cells(v)
        style = WOOD_DARK
        if sel_v is not None and v <= sel_v:
            style = WOOD_BRIGHT | BOLD
        elif v <= 1:
            style = WOOD_BRIGHT
        tkeys: list = []
        for x, ch in cells:
            cv.put(row(v), x, ch, style, TRUNK, tkeys)
        groups.append((v, 0, tkeys))

    # ---- branches -----------------------------------------------------------
    off = yb + cam
    sc.band.update({i: (off - vt, off - vb) for (i, vb, vt) in extra["spans"]})
    sc.side.update(extra["side"])
    vbs = extra["vbs"]
    lo_i = bisect_left(vbs, v_lo - extra["hmax"])
    hi_i = bisect_right(vbs, v_hi)
    for (vb, items, vtop), b in zip(placed[lo_i:hi_i], branches[lo_i:hi_i]):
        if vb > v_hi or vtop < v_lo:
            continue  # scrolled out of view
        e = dirs[b.i]
        is_sel = sel == b.i
        hidden = bool(getattr(e, "hidden", False))
        if b.kind == "dead":
            wood = TEXT | (BOLD if is_sel else DIM)
        else:
            wood = WOOD_BRIGHT | BOLD if is_sel else WOOD_DARK
        lr = Rng(b.rnd[10] * 0x10001 + b.rnd[11])
        hp_b = 1 + max([it[4] for it in items if it[3] == "l"] or [0])
        bkeys: list = []
        for (v, x, text, role, k) in items:
            if role == "w":
                cv.put(row(v), x, text, wood, b.i, bkeys)
            elif role == "l":
                if b.kind == "dead":
                    st = TEXT | (BOLD if is_sel else DIM)
                elif is_sel:
                    st = LEAF_BRIGHT | BOLD
                else:
                    p = 30 + 45 * k // max(1, hp_b - 1) if hp_b > 1 else 45
                    st = LEAF_BRIGHT if lr.below(100) < p else LEAF_DARK
                    if hidden:
                        st |= DIM
                cv.put(row(v), x, text, st, b.i, bkeys)
            else:
                st = LABEL
                if hidden or b.kind == "dead":
                    st = TEXT | DIM
                if is_sel:
                    st = LABEL | REVERSE | BOLD
                cv.put(row(v), x, text, st, b.i, bkeys)
        groups.append((vb, 1, bkeys))

    # ---- apex: files pad (or a tuft of leaves) ---------------------------------
    is_sel = sel == FILES and nF > 0
    crng = Rng(crown_seed ^ 0xF11E)
    akeys: list = []
    for (v, x, text, role, k) in apex_items:
        if role == "w":
            st = WOOD_BRIGHT | BOLD if is_sel else WOOD_DARK
            cv.put(row(v), x, text, st, FILES if nF else TRUNK, akeys)
        elif role == "c":
            f = files[crng.below(nF)]
            bold = crng.below(100) < 35 + 20 * k
            if is_sel:
                st = LEAF_BRIGHT | BOLD
            elif getattr(f, "broken", False):
                st = TEXT | DIM
            else:
                st = LEAF_BRIGHT if bold else LEAF_DARK
            cv.put(row(v), x, getattr(f, "glyph", "&") or "&", st, FILES, akeys)
        elif role == "u":
            st = LEAF_BRIGHT if crng.below(100) < 40 + 25 * k else LEAF_DARK
            cv.put(row(v), x, text, st, TRUNK, akeys)
        else:
            st = LABEL | REVERSE | BOLD if is_sel else TEXT
            cv.put(row(v), x, text, st, FILES, akeys)
    groups.append((Ht + 1, 3, akeys))
    if nF:
        sc.band[FILES] = (row(atop), row(Ht))
        sc.side[FILES] = 2

    # ---- pot ---------------------------------------------------------------------
    for i, line in enumerate(pot):
        y = potTop + i + cam
        if i == 0:
            mid = line.index(".")
            end = line.rindex(".") + 1
            cv.put(y, potX, line[0], TEXT | BOLD, POT)
            cv.put(y, potX + 1, line[1:mid], LEAF_BRIGHT, POT)
            cv.put(y, potX + mid, line[mid:end], WOOD_BRIGHT, POT)
            cv.put(y, potX + end, line[end:-1], LEAF_BRIGHT, POT)
            cv.put(y, potX + len(line) - 1, line[-1], TEXT | BOLD, POT)
        else:
            for j, ch in enumerate(line):
                if ch != " ":
                    cv.put(y, potX + j, ch, TEXT | (BOLD if pot is POT_B1 else 0), POT)
    pt = truncate_left(pretty_path(path, home), potW - 6)
    cv.put(potTop + 1 + cam, potX + (potW - dw(pt)) // 2, pt, LABEL | BOLD, POT)

    # ---- order / animation ----------------------------------------------------------
    sc.order = list(range(n)) + ([FILES] if nF else [])
    groups.sort(key=lambda g: (g[0], g[1]))
    for _v, _o, gkeys in groups:
        sc.anim.extend(gkeys)

    # ---- scroll indicators (TUI only) -----------------------------------------------
    # The indicator takes its whole row: half-erased names would be misleading.  The
    # camera keeps the selected node two rows away from either edge, so it stays visible.
    if cam_max and not print_mode:
        if cam < cam_max:
            vis_top_v = yb - top + cam
            hidden_n = (n - bisect_left(vbs, vis_top_v)) + (1 if nF and Ht + 1 >= vis_top_v else 0)
            ind = f"^ +{hidden_n}" if hidden_n else "^"
            cv.clear_row(top)
            cv.put(top, 0, ind, TEXT | BOLD, DECOR)
        if cam > 0:
            ind = "v " + truncate_left(pretty_path(path, home), max(4, TW // 3)) + " (pot)"
            cv.clear_row(bot)
            cv.put(bot, 0, ind, TEXT | BOLD, DECOR)
    keep = set(sc.cells)
    sc.anim = [k for k in sc.anim if k in keep]
    return sc


def sapling(path, dirs, files, W, H, sel, cam, home) -> Scene:
    """Fallback for tiny terminals: a bottom-up single-column list."""
    sc = Scene(W=W, H=H, mode="sapling")
    sc.tree_w = W
    top, bot = 1, H - 2
    cv = _Canvas(sc, top, bot, W)
    order = list(range(len(dirs))) + [FILE_BASE + j for j in range(len(files))]
    sc.order = order
    rows_avail = bot - top  # rows above the root line
    list_top = top
    if len(order) > rows_avail:
        rows_avail -= 1  # row `top` is reserved for "^ more"
        list_top = top + 1
    idx = order.index(sel) if sel in order else 0
    cam_max = max(0, len(order) - rows_avail)
    if cam_max == 0:
        cam = 0
    else:
        cam = max(0, min(cam, cam_max))
        if idx < cam + 1:
            cam = max(0, idx - 1)
        if idx > cam + rows_avail - 2:
            cam = min(cam_max, idx - rows_avail + 2)
    sc.cam, sc.cam_max = cam, cam_max
    more_dn = " v more" if cam > 0 and W >= 24 else ""
    cv.put(bot, 0, "(_~/_) ", TEXT | BOLD, POT)
    cv.put(bot, 7, truncate_left(pretty_path(path, home), W - 8 - len(more_dn)), LABEL | BOLD, POT)
    if more_dn:
        cv.put(bot, W - len(more_dn) + 1, more_dn[1:], TEXT | BOLD, DECOR)
    for k, node in enumerate(order):
        y = bot - 1 - (k - cam)
        if y < list_top or y >= bot:
            continue
        is_sel = node == sel
        if node >= FILE_BASE:
            f = files[node - FILE_BASE]
            cv.put(y, 0, "|  ", WOOD_DARK, node)
            cv.put(y, 3, getattr(f, "glyph", "&") or "&", LEAF_BRIGHT if is_sel else LEAF_DARK, node)
            name = truncate_end(sanitize(f.name), W - 6)
        else:
            d = dirs[node]
            cv.put(y, 0, "|/__", WOOD_BRIGHT | BOLD if is_sel else WOOD_DARK, node)
            name = truncate_end(sanitize(d.name) + ("@" if getattr(d, "is_link", False) else "/"), W - 6)
        st = LABEL | REVERSE | BOLD if is_sel else (TEXT | DIM if name.startswith(".") else LABEL)
        cv.put(y, 5, name, st, node)
        sc.band[node] = (y, y)
        sc.side[node] = 0
    if cam < cam_max:
        cv.put(top, max(0, W - 6), "^ more", TEXT | BOLD, DECOR)
    return sc
