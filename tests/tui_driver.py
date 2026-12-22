"""Drive fbonsai in a pseudo-terminal and capture the screen with pyte (dev/test helper).

    python tests/tui_driver.py --size 80x24 --dir /tmp/tree -- k k l h q
Keys: names like k, l, ENTER, ESC, UP, DOWN, LEFT, RIGHT, BS, SLEEP (pause), or text:"/foo".
"""

import argparse
import fcntl
import os
import pty
import select
import struct
import sys
import termios
import time

import pyte

KEYS = {
    "ENTER": "\r", "ESC": "\x1b", "UP": "\x1b[A", "DOWN": "\x1b[B", "RIGHT": "\x1b[C", "LEFT": "\x1b[D",
    "BS": "\x7f", "PGUP": "\x1b[5~", "PGDN": "\x1b[6~", "CTRL_C": "\x03", "CTRL_U": "\x15", "CTRL_D": "\x04",
    "CTRL_L": "\x0c", "SPACE": " ",
}
SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src")


class TUI:
    def __init__(self, args, cols=80, rows=24, env=None, cwd=None):
        self.cols, self.rows = cols, rows
        self.screen = pyte.Screen(cols, rows)
        self.stream = pyte.ByteStream(self.screen)
        pid, fd = pty.fork()
        if pid == 0:
            e = dict(os.environ)
            e.update({"TERM": "xterm-256color", "PYTHONPATH": os.path.abspath(SRC), "LANG": "en_US.UTF-8",
                      "LC_ALL": "en_US.UTF-8"})
            e.pop("NO_COLOR", None)
            if env:
                e.update(env)
            if cwd:
                os.chdir(cwd)
            os.execvpe(sys.executable, [sys.executable, "-m", "fbonsai"] + list(args), e)
        self.pid, self.fd = pid, fd
        self.resize(cols, rows)
        self.status = None

    def resize(self, cols, rows):
        self.cols, self.rows = cols, rows
        self.screen.resize(rows, cols)
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        try:
            os.kill(self.pid, 28)  # SIGWINCH
        except ProcessLookupError:
            pass

    def pump(self, secs=0.4):
        end = time.time() + secs
        while True:
            left = end - time.time()
            if left <= 0:
                break
            r, _, _ = select.select([self.fd], [], [], left)
            if not r:
                continue
            try:
                data = os.read(self.fd, 65536)
            except OSError:
                break
            if not data:
                break
            self.stream.feed(data)

    def send(self, s, wait=0.25):
        os.write(self.fd, s.encode())
        self.pump(wait)

    def key(self, name, wait=0.25):
        if name == "SLEEP":
            self.pump(0.6)
            return
        if name.startswith("text:"):
            self.send(name[5:], wait)
        else:
            self.send(KEYS.get(name, name), wait)

    def text(self):
        return "\n".join(line.rstrip() for line in self.screen.display)

    def wait_exit(self, secs=3.0):
        end = time.time() + secs
        while time.time() < end:
            self.pump(0.1)
            pid, st = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                self.status = st
                return os.waitstatus_to_exitcode(st)
        return None

    def kill(self):
        try:
            os.kill(self.pid, 9)
            os.waitpid(self.pid, 0)
        except (ProcessLookupError, ChildProcessError):
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--size", default="80x24")
    ap.add_argument("--dir", default=".")
    ap.add_argument("--args", default="--no-anim")
    ap.add_argument("--every", action="store_true", help="print the screen after every key")
    ap.add_argument("keys", nargs="*")
    a = ap.parse_args()
    cols, rows = map(int, a.size.split("x"))
    t = TUI(a.args.split() + [a.dir], cols, rows)
    t.pump(1.0)
    if a.every:
        print("=== start\n" + t.text())
    for k in a.keys:
        if k.startswith("RESIZE="):
            c, r = map(int, k[7:].split("x"))
            t.resize(c, r)
            t.pump(0.5)
        else:
            t.key(k)
        if a.every:
            print(f"=== after {k}\n" + t.text())
    if not a.every:
        print(t.text())
    code = t.wait_exit(1.0)
    if code is None:
        t.kill()
        print("[still running, killed]")
    else:
        print(f"[exit {code}]")


if __name__ == "__main__":
    main()
