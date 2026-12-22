"""Command line entry point."""

import argparse
import codecs
import locale
import os
import shutil
import sys

from . import __version__, width


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="fbonsai",
        description="A terminal file explorer that grows your directories as an ASCII bonsai. "
        "The pot is the current directory, branches are subdirectories, the crown is files.",
    )
    p.add_argument("dir", nargs="?", default=".", help="directory to start in (default: .)")
    p.add_argument("--seed", type=int, default=0, help="shape seed: different seeds grow different trees")
    p.add_argument("--no-anim", action="store_true", help="disable the growth animation")
    p.add_argument("--no-wind", action="store_true", help="keep the leaves still (toggle with w)")
    p.add_argument("--color", choices=("auto", "always", "never"), default="auto", help="colour mode (honours NO_COLOR)")
    p.add_argument("--no-color", dest="color", action="store_const", const="never", help="same as --color never")
    p.add_argument("-a", "--hidden", action="store_true", help="show hidden files on start")
    p.add_argument("--print", action="store_true", help="print the bonsai of DIR to stdout and exit (like tree)")
    p.add_argument("--width", type=int, default=0, help="width for --print (default: terminal width)")
    p.add_argument("--cwd-file", "--choosedir", dest="cwd_file", metavar="PATH",
                   help="on q, write the last directory to PATH (for cd-on-quit)")
    p.add_argument("--shell-init", choices=("bash", "zsh", "fish"), help="print a cd-on-quit shell function and exit")
    p.add_argument("--fn-name", default="fb", help="name of the shell function for --shell-init (default: fb)")
    p.add_argument("--version", action="version", version=f"fbonsai {__version__}")
    return p


def _setup_locale() -> None:
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass
    # nl_langinfo(CODESET) is what ncurses sees. getpreferredencoding() lies in the C/POSIX
    # locale: Python's UTF-8 mode (PEP 540) makes it return 'utf-8' while the terminal
    # locale is ASCII, and ncurses then prints non-ASCII names as blanks.
    try:
        enc = locale.nl_langinfo(locale.CODESET) or "ascii"
    except (AttributeError, ValueError):
        enc = locale.getpreferredencoding(False) or "ascii"
    width.ASCII_ONLY = not _is_utf8(enc)


def _is_utf8(enc: str) -> bool:
    try:
        return codecs.lookup(enc).name == "utf-8"
    except LookupError:
        return False


MAX_PRINT_ROWS = 10000


def _print_scene(layout, path: str, lst, W: int, args):
    """Lay the tree out tall enough that nothing is cut: start from an estimate, then grow by
    the camera range layout reports (cam_max > 0 means it did not fit), capped at MAX_PRINT_ROWS."""
    real = os.path.realpath(path)
    home = os.path.expanduser("~")
    H = min(MAX_PRINT_ROWS, max(40, 4 * len(lst.dirs) + 24))
    sc = None
    for _ in range(6):
        sc = layout(real, lst.dirs, lst.tree_files, W, H, seed=args.seed, home=home, print_mode=True)
        if not sc.cam_max or H >= MAX_PRINT_ROWS:
            break
        H = min(MAX_PRINT_ROWS, H + sc.cam_max + 8)
    if sc.cam_max:
        print(f"fbonsai: tree taller than {MAX_PRINT_ROWS} rows; the top {sc.cam_max} rows were cut",
              file=sys.stderr)
    return sc


def _silence_stdout() -> None:
    """Point fd 1 at /dev/null so the interpreter's final flush cannot raise again."""
    try:
        fd = os.open(os.devnull, os.O_WRONLY)
        os.dup2(fd, sys.stdout.fileno())
        os.close(fd)
    except (OSError, ValueError, AttributeError):
        pass


def want_ansi(mode: str, stream=None) -> bool:
    stream = stream if stream is not None else sys.stdout
    if mode == "always":
        return True
    if mode == "never":
        return False
    try:
        tty = stream.isatty()
    except (AttributeError, ValueError):
        tty = False
    term = os.environ.get("TERM", "")
    if not tty or os.environ.get("NO_COLOR") or term in ("", "dumb"):
        return False
    return _term_colors(term, stream) >= 8


def _term_colors(term: str, stream) -> int:
    """Number of colours terminfo reports for TERM (vt100 has none). Unknown -> assume 8."""
    try:
        import curses

        curses.setupterm(term, stream.fileno())
        n = curses.tigetnum("colors")
        return n if n >= 0 else 0
    except Exception:
        return 8


def do_print(args, path: str) -> int:
    from .layout import layout
    from .model import Counter, make_listing, scan
    from .render_ansi import to_text

    # stdout that cannot encode UTF-8 (PYTHONIOENCODING=latin-1, a C-locale pipe...): show
    # non-ASCII as '?' like the TUI does, and never die on an unencodable character.
    if not _is_utf8(getattr(sys.stdout, "encoding", None) or "ascii"):
        width.ASCII_ONLY = True
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass

    try:
        entries = scan(path)
    except OSError as ex:
        print(f"fbonsai: {path}: {ex.strerror}", file=sys.stderr)
        return 1
    c = Counter()
    from . import model

    model.COUNT_BUDGET = 1.0
    c.fill(entries)
    lst = make_listing(path, entries, args.hidden, "name", "")
    W = args.width or shutil.get_terminal_size((80, 24)).columns
    W = max(20, W)
    sc = _print_scene(layout, path, lst, W, args)
    color = want_ansi(args.color)
    try:
        sys.stdout.write(to_text(sc, color))
        sys.stdout.flush()
    except BrokenPipeError:  # `fbonsai --print | head`: the reader is done, so are we
        _silence_stdout()
        return 0
    except OSError as ex:  # ENOSPC, EIO...
        _silence_stdout()
        print(f"fbonsai: write error: {ex.strerror or ex}", file=sys.stderr)
        return 1
    return 0


def _check_terminal():
    """None if curses can drive this terminal, else an error message (TERM=dumb, unknown TERM,
    or no cursor addressing: ncurses would just append frames one after another)."""
    import curses

    term = os.environ.get("TERM", "")
    if term in ("", "dumb"):
        return f"terminal {term or '(TERM unset)'!s} cannot be driven full-screen (try --print)"
    try:
        curses.setupterm(term, sys.stdout.fileno())
    except (curses.error, OSError, ValueError):
        return f"unknown terminal type TERM={term!r} (try --print)"
    try:
        cup = curses.tigetstr("cup")
    except curses.error:
        cup = None
    if not cup:
        return f"terminal TERM={term!r} cannot address the cursor (try --print)"
    return None


def _wrapper(fn):
    """curses.wrapper without the unconditional start_color(): with --color never / NO_COLOR
    colours are never initialised, so ncurses emits no SGR colour codes at all (no forced
    white-on-black). Theme calls start_color() itself when colour is wanted."""
    import curses

    stdscr = curses.initscr()
    try:
        curses.noecho()
        curses.cbreak()
        stdscr.keypad(True)
        return fn(stdscr)
    finally:
        try:
            stdscr.keypad(False)
            curses.echo()
            curses.nocbreak()
        except curses.error:
            pass
        curses.endwin()


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    if args.shell_init:
        from .shell import shell_init

        try:
            sys.stdout.write(shell_init(args.shell_init, args.fn_name))
            sys.stdout.flush()
        except ValueError as ex:
            print(f"fbonsai: {ex}", file=sys.stderr)
            return 2
        except BrokenPipeError:
            _silence_stdout()
        return 0

    _setup_locale()
    path = os.path.abspath(os.path.expanduser(args.dir))
    if not os.path.isdir(path):
        print(f"fbonsai: not a directory: {args.dir}", file=sys.stderr)
        return 2
    if args.print:
        return do_print(args, path)

    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("fbonsai: needs an interactive terminal (try --print)", file=sys.stderr)
        return 2
    err = _check_terminal()
    if err:
        print(f"fbonsai: {err}", file=sys.stderr)
        return 2
    os.environ.setdefault("ESCDELAY", "25")

    import curses

    from .app import App

    result = None

    def _run(stdscr):
        nonlocal result
        app = App(stdscr, path, args)
        result = app.run()

    try:
        _wrapper(_run)
    except curses.error as ex:
        print(f"fbonsai: terminal error: {ex} (is TERM set? TERM={os.environ.get('TERM', '')!r})", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        result = None

    if result and args.cwd_file:
        try:
            with open(args.cwd_file, "w", encoding="utf-8", errors="surrogateescape") as f:
                f.write(result)
        except OSError as ex:
            print(f"fbonsai: cannot write {args.cwd_file}: {ex.strerror}", file=sys.stderr)
            return 1
    return 0
