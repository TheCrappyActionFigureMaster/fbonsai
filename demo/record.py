"""Record the README demo (GIF + PNG) from a fake directory tree, without vhs.

    pip install pyte Pillow
    python demo/record.py            # writes demo/fbonsai.gif and demo/screenshot.png

fbonsai runs in a pseudo-terminal; pyte keeps the screen (characters and
colours) and Pillow paints every frame. HOME points at the fake tree and the
owner shown in the status bar is replaced by "gardener", so nothing about the
machine that recorded it ends up in the images.
"""

import fcntl
import os
import pty
import select
import shutil
import struct
import sys
import tempfile
import termios
import time

import pyte
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
from fixtures.mktree import mktree  # noqa: E402

COLS, ROWS = 100, 30
FONT_SIZE = 18
OUT_GIF = os.path.join(ROOT, "demo", "fbonsai.gif")
OUT_PNG = os.path.join(ROOT, "demo", "screenshot.png")
FONT = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
FONT_BOLD = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"

BG = (24, 26, 33)
FG = (214, 214, 204)
NAMED = {  # a calm dark palette
    "black": (40, 42, 54), "red": (224, 108, 117), "green": (120, 170, 90), "brown": (205, 160, 80),
    "yellow": (205, 160, 80), "blue": (97, 175, 239), "magenta": (198, 120, 221), "cyan": (86, 182, 194),
    "white": (200, 200, 190), "brightblack": (110, 112, 120), "brightred": (240, 130, 140),
    "brightgreen": (160, 215, 110), "brightbrown": (236, 200, 110), "brightyellow": (236, 200, 110),
    "brightblue": (130, 195, 255), "brightmagenta": (220, 150, 240), "brightcyan": (120, 210, 220),
    "brightwhite": (240, 240, 230),
}
# the 16 base colours fbonsai uses through 256-colour indices, mapped to the same palette
XTERM16 = {
    "000000": "black", "800000": "red", "008000": "green", "808000": "brown", "000080": "blue",
    "800080": "magenta", "008080": "cyan", "c0c0c0": "white", "808080": "brightblack", "ff0000": "brightred",
    "00ff00": "brightgreen", "ffff00": "brightbrown", "0000ff": "brightblue", "ff00ff": "brightmagenta",
    "00ffff": "brightcyan", "ffffff": "brightwhite",
}

RUNNER = (
    "import sys, fbonsai.panel as p\n"
    "p.user = lambda uid: 'gardener'\n"
    "p.group = lambda gid: 'gardener'\n"
    "from fbonsai.cli import main\n"
    "sys.exit(main(sys.argv[1:]))\n"
)


def pick_font(path, want):
    for i in range(12):
        try:
            f = ImageFont.truetype(path, FONT_SIZE, index=i)
        except OSError:
            break
        if f.getname()[0] == want:
            return f
    return ImageFont.truetype(path, FONT_SIZE)


def colour(c, default):
    if c == "default":
        return default
    if c in NAMED:
        return NAMED[c]
    if isinstance(c, str) and len(c) == 6:
        if c.lower() in XTERM16:
            return NAMED[XTERM16[c.lower()]]
        return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
    return default


class Recorder:
    def __init__(self, home):
        self.screen = pyte.Screen(COLS, ROWS)
        self.stream = pyte.ByteStream(self.screen)
        self.frames = []  # (time, snapshot)
        pid, fd = pty.fork()
        if pid == 0:
            env = dict(os.environ, TERM="xterm-256color", HOME=home, LANG="C.UTF-8", LC_ALL="C.UTF-8",
                       PYTHONPATH=os.path.join(ROOT, "src"), EDITOR="true")
            env.pop("NO_COLOR", None)
            os.chdir(home)
            os.execvpe(sys.executable, [sys.executable, "-c", RUNNER, "--seed", "3", home], env)
        self.pid, self.fd = pid, fd
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))

    def snapshot(self):
        buf = self.screen.buffer
        snap = []
        for y in range(ROWS):
            row = buf[y]
            snap.append(tuple((row[x].data, row[x].fg, row[x].bg, row[x].bold, row[x].reverse)
                              for x in range(COLS)))
        return tuple(snap)

    def run_for(self, secs, every=0.04):
        end = time.time() + secs
        while time.time() < end:
            r, _, _ = select.select([self.fd], [], [], every)
            if r:
                try:
                    data = os.read(self.fd, 65536)
                except OSError:
                    return
                self.stream.feed(data)
            snap = self.snapshot()
            if not self.frames or self.frames[-1][1] != snap:
                self.frames.append((time.time(), snap))

    def key(self, s, then=0.7):
        os.write(self.fd, s.encode())
        self.run_for(then)

    def close(self):
        try:
            os.write(self.fd, b"Q")
            os.waitpid(self.pid, 0)
        except OSError:
            pass


def paint(snap, font, bold):
    cw = round(font.getlength("M"))
    asc, desc = font.getmetrics()
    ch = asc + desc + 2
    pad = 16
    img = Image.new("RGB", (COLS * cw + 2 * pad, ROWS * ch + 2 * pad), BG)
    d = ImageDraw.Draw(img)
    for y, row in enumerate(snap):
        x = 0
        while x < COLS:
            data, fg, bg, b, rev = row[x]
            wide = x + 1 < COLS and row[x + 1][0] == "" and data not in ("", " ")
            w = 2 if wide else 1
            f, bgc = colour(fg, FG), colour(bg, BG)
            if rev:
                f, bgc = (bgc if bg != "default" else BG), (colour(fg, FG))
            px, py = pad + x * cw, pad + y * ch
            if bgc != BG:
                d.rectangle([px, py, px + w * cw - 1, py + ch - 1], fill=bgc)
            if data and data != " ":
                d.text((px, py + 1), data, font=bold if b else font, fill=f)
            x += w
    return img


def main():
    tmp = tempfile.mkdtemp(prefix="fbonsai-demo-")
    home = mktree(tmp)
    rec = Recorder(home)
    try:
        rec.run_for(2.5)          # the tree grows, then the wind starts
        rec.run_for(3.0)          # leaves swaying
        rec.key("k", 0.8)         # climb up the branches
        rec.key("k", 1.2)
        shot = len(rec.frames) - 1  # Downloads/ selected: the panel lists its files
        rec.key("k", 0.8)
        rec.key("l", 1.8)         # into the branch: a new tree grows
        rec.key("h", 1.2)         # back down
        rec.key("/", 0.4)
        for c in "do":
            rec.key(c, 0.4)       # prune
        rec.key("\r", 1.0)
        rec.key("\x1b", 0.8)
        rec.key("g", 0.1)
        rec.key("g", 1.0)         # to the crown (files)
        rec.key("l", 0.9)         # file list
        rec.key("j", 0.5)
        rec.key("j", 0.9)
        rec.key("h", 0.6)
        rec.key("B", 3.2)         # grow a different tree, let the wind blow
    finally:
        rec.close()
        os.chmod(os.path.join(home, "locked"), 0o755)
        shutil.rmtree(tmp, ignore_errors=True)

    font = pick_font(FONT, "Noto Sans Mono CJK TC")
    bold = pick_font(FONT_BOLD, "Noto Sans Mono CJK TC")
    images, durations = [], []
    frames = rec.frames
    for i, (t, snap) in enumerate(frames):
        nxt = frames[i + 1][0] if i + 1 < len(frames) else t + 1.5
        ms = max(40, int((nxt - t) * 1000))
        if images and ms < 40:
            continue
        images.append(paint(snap, font, bold))
        durations.append(ms)
    paint(frames[shot][1], font, bold).save(OUT_PNG, optimize=True)
    pal = [im.convert("P", palette=Image.ADAPTIVE, colors=32) for im in images]
    pal[0].save(OUT_GIF, save_all=True, append_images=pal[1:], duration=durations, loop=0, optimize=True,
                disposal=1)
    print(f"{len(images)} frames, {sum(durations) / 1000:.1f}s -> {OUT_GIF} ({os.path.getsize(OUT_GIF) // 1024} KB),"
          f" {OUT_PNG} ({os.path.getsize(OUT_PNG) // 1024} KB)")


if __name__ == "__main__":
    main()
