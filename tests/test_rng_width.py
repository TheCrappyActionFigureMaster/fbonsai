import pytest
from fbonsai.rng import Rng, fnv1a64
from fbonsai.width import dw, sanitize, truncate_end, truncate_left, truncate_mid


@pytest.fixture(autouse=True)
def _utf8_width():
    """Other tests (cli locale setup) may flip width.ASCII_ONLY globally; layout tests need UTF-8."""
    from fbonsai import width as _w

    old = _w.ASCII_ONLY
    _w.ASCII_ONLY = False
    yield
    _w.ASCII_ONLY = old


def test_rng_vectors():
    r = Rng(0)
    assert r.next() == 0xE220A8397B1DCDAF
    assert r.next() == 0x6E789E6AA1B965F4
    assert fnv1a64(b"a") == 0xAF63DC4C8601EC8C


def test_display_width():
    assert dw("abc") == 3
    assert dw("專案") == 4
    assert dw("e\u0301") == 1  # combining accent


def test_truncate_end_never_splits_wide():
    s = truncate_end("專案筆記資料夾", 6)
    # a wide char that does not fit is dropped: '~' follows the text directly
    assert s == "專案~" and dw(s) == 5
    s = truncate_end("專案筆記資料夾", 7)
    assert s == "專案筆~" and dw(s) == 7
    assert truncate_end("專案筆記", 8) == "專案筆記"
    s = truncate_end("專案筆記", 4)
    assert s == "專~" and dw(s) <= 4
    assert truncate_end("abc", 5) == "abc"
    assert truncate_end("abcdef", 0) == ""


def test_truncate_mid_keeps_extension():
    s = truncate_mid("very_long_filename_final.pdf", 15)
    assert s.endswith(".pdf") and dw(s) == 15 and "~" in s


def test_truncate_left():
    assert truncate_left("/a/b/c/d/e/", 7) == ".../d/e/"[-7:] or dw(truncate_left("/a/b/c/d/e/", 7)) == 7


def test_sanitize():
    assert sanitize("a\x1b[31mb") == "a?[31mb"
    assert sanitize("bad\udcffname") == "bad?name"
    assert sanitize("中文") == "中文"


def test_combining_marks_stay_attached():
    nfd = "cafe\u0301_menu"
    assert truncate_end(nfd, 5) == "cafe\u0301~"
    assert dw(truncate_end(nfd, 5)) == 5
    # cutting right after the base char keeps the mark with it, never orphans it
    assert truncate_end("ab\u0301cdef", 3) == "ab\u0301~"
    t = truncate_left("/x/e\u0301abc/", 8)
    assert not t[3:4] == "\u0301" and dw(t) <= 8
    assert truncate_left("e\u0301xyz", 3) == "xyz"


def test_truncate_mid_keeps_exact_width_with_wide_chars():
    s = truncate_mid("專案筆記資料夾", 6)
    assert dw(s) == 6
