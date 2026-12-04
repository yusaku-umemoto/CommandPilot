"""照合用の写しと最後の行（ADR-0003 決定3・決定14、ADR-0022 決定3）。"""

import re

import pytest

from commandpilot.terminal.normalize import (
    apply_overwrite,
    last_line,
    matching_copy,
    strip_escapes,
    strip_interrupt_lines,
    strip_trailing_interrupts,
    tail_lines,
)

# ADR-0010 決定4 の Catalyst の interruptPattern
CATALYST_INTERRUPT = re.compile(r"%[A-Z][A-Z0-9_]*(?:-[A-Z0-9_]+)*-[0-7]-[A-Z0-9_]+:")
LOG1 = "Nov  1 10:00:00.000: %SYS-5-CONFIG_I: Configured from console by console"
LOG2 = "*Nov  1 10:00:01.000: %LINK-3-UPDOWN: Interface GigabitEthernet1/0/1, changed state to up"


@pytest.mark.parametrize("raw,expected", [
    ("abc\x1b[K", "abc"),
    ("\x1b[0;1mabc\x1b[0m", "abc"),
    ("\x1b]0;title\x07abc", "abc"),
    ("\x1b]0;title\x1b\\abc", "abc"),
    ("MORE(29%):\x1bM\r\n\x1b[Kline", "MORE(29%):\nline"),
    ("ab\x07c\x00d", "abcd"),
    ("abc\x1b", "abc"),
    ("abc\x1b[12", "abc"),
    ("abc\x1b]0;t", "abc"),
    ("abc\x1ba", "abca"),
    ("abc\rX", "Xbc"),
    ("ab\r" + "\ncd", "ab\ncd"),
    ("abc\x08\x08X", "aXc"),
    ("\x08\x08ab", "ab"),
    (" --More-- " + "\b" * 9 + " " * 8 + "\b" * 9 + "Line2\r\n", "Line2     \n"),
    ("a\tb\x1b[1mc", "a\tbc"),
    ("x\x1b[?25ly", "xy"),
    ("x\x1b(By", "x(By"),
    ("\x1b\x1b[Kab", "ab"),
])
def test_matching_copy(raw, expected):
    assert matching_copy(raw) == expected


def test_broken_csi_in_the_middle_keeps_following_chars():
    # 終わりの文字が来る前に範囲の外の文字が来た CSI は、ESC だけを除く
    assert strip_escapes("a\x1b[12\nb") == "a[12\nb"


def test_strip_then_overwrite_order():
    assert strip_escapes("ab\x08c") == "ab\x08c"
    assert apply_overwrite("abc\x1b") == "abc\x1b"
    assert matching_copy("abc\x1b[D\x08X") == "abX"


def test_lone_cr_after_prompt():
    assert last_line(matching_copy("Switch#" + "\r")) == "Switch#"


def test_more_erase_then_last_line():
    copy = matching_copy(" --More-- " + "\b" * 9 + " " * 8 + "\b" * 9 + "Line2\r\nEXAMPLE-SW01#")
    assert copy.split("\n")[0].rstrip() == "Line2"
    assert last_line(copy) == "EXAMPLE-SW01#"


def test_last_line():
    assert last_line("a\nSi-R G200# ") == "Si-R G200#"
    assert last_line("a\nb\n") == ""
    assert last_line("x　") == "x　"
    assert last_line("only\t ") == "only"
    assert last_line("") == ""


def test_strip_trailing_interrupts_catalyst_console():
    copy = "show clock\nEXAMPLE-SW01#\n" + LOG1
    stripped, removed = strip_trailing_interrupts(copy, CATALYST_INTERRUPT)
    assert stripped == "show clock\nEXAMPLE-SW01#"
    assert removed == (LOG1,)
    assert last_line(stripped) == "EXAMPLE-SW01#"


def test_strip_trailing_interrupts_log_line_then_newline():
    stripped, removed = strip_trailing_interrupts("EXAMPLE-SW01#\n" + LOG1 + "\n", CATALYST_INTERRUPT)
    assert stripped == "EXAMPLE-SW01#"
    assert removed == (LOG1,)


def test_strip_trailing_interrupts_two_log_lines_in_order():
    stripped, removed = strip_trailing_interrupts("EXAMPLE-SW01#\n" + LOG1 + "\n" + LOG2 + "\n",
                                                  CATALYST_INTERRUPT)
    assert stripped == "EXAMPLE-SW01#"
    assert removed == (LOG1, LOG2)


def test_strip_trailing_interrupts_keeps_prompt():
    copy = "show clock\n10:00:00.000 UTC\nEXAMPLE-SW01#"
    assert strip_trailing_interrupts(copy, CATALYST_INTERRUPT) == (copy, ())
    copy_nl = "line\n"
    assert strip_trailing_interrupts(copy_nl, CATALYST_INTERRUPT) == (copy_nl, ())


def test_strip_trailing_interrupts_without_pattern():
    copy = "EXAMPLE-SW01#\n" + LOG1
    assert strip_trailing_interrupts(copy, None) == (copy, ())


def test_strip_interrupt_lines():
    copy = "show clock\n*Nov  1 10:00:00.000: %LINK-3-UPDOWN: x\n10:00:00.000 UTC\nEXAMPLE-SW01#"
    assert strip_interrupt_lines(copy, CATALYST_INTERRUPT) == "show clock\n10:00:00.000 UTC\nEXAMPLE-SW01#"
    assert strip_interrupt_lines(copy, None) == copy


def test_tail_lines():
    assert tail_lines("1\n2\n3", 2) == "2\n3"
    assert tail_lines("1\n2\n3", 5) == "1\n2\n3"
    with pytest.raises(ValueError):
        tail_lines("1", 0)
