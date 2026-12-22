"""Open files with $VISUAL/$EDITOR or xdg-open."""

import curses
import os
import shlex
import shutil
import subprocess
from typing import Optional

from .model import is_text_file


def editor_cmd(prefer_editor: bool = False) -> list:
    """$VISUAL, $EDITOR, vi, nano. prefer_editor (the `e` key): $EDITOR first."""
    for var in (("EDITOR", "VISUAL") if prefer_editor else ("VISUAL", "EDITOR")):
        v = os.environ.get(var)
        if v:
            try:
                return shlex.split(v)
            except ValueError:
                return [v]
    for c in ("vi", "nano"):
        if shutil.which(c):
            return [c]
    return ["vi"]


def has_gui() -> bool:
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def run_editor(stdscr, path: str, prefer_editor: bool = False) -> Optional[str]:
    cmd = editor_cmd(prefer_editor) + [path]
    curses.def_prog_mode()
    curses.endwin()
    try:
        subprocess.call(cmd)
        err = None
    except OSError as ex:
        err = f"cannot run {cmd[0]}: {ex.strerror}"
    finally:
        curses.reset_prog_mode()
        stdscr.refresh()
    return err


def xdg_open(path: str) -> Optional[str]:
    exe = shutil.which("xdg-open")
    if not exe:
        return "xdg-open not found (press e to use $EDITOR)"
    if not has_gui():
        return "no graphical session for xdg-open (press e to use $EDITOR)"
    try:
        subprocess.Popen([exe, path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as ex:
        return f"xdg-open failed: {ex.strerror}"
    return None


def open_file(stdscr, path: str, how: str = "auto") -> Optional[str]:
    """how: auto | editor | xdg. Returns an error message or None."""
    if how == "editor" or (how == "auto" and is_text_file(path)):
        return run_editor(stdscr, path, prefer_editor=how == "editor")
    return xdg_open(path)
