"""貼り付けの判定（REQ-20）：改行を含むか、何行か。値はすべて架空。"""

from __future__ import annotations

import pytest

from commandpilot.terminal.paste import PasteCheck, check_paste, count_lines, has_line_break


@pytest.mark.parametrize("text", ["show version", "ls -l /var/log", "日本語の1行", " 先頭の空白と末尾の空白 "])
def test_one_line_without_a_line_break_needs_no_confirmation(text):
    assert check_paste(text) == PasteCheck(False, 1)


@pytest.mark.parametrize("text, lines", [
    ("a\nb", 2),
    ("a\r\nb", 2),
    ("a\rb", 2),
    ("show version\nshow clock\nshow ip route", 3),
    ("a\n\nb", 3),  # 空の行も行として数える
    ("a\r\nb\rc\nd", 4),  # 3種類の改行が混ざっていても、改行1つにつき1回だけ分ける（CRLF を2つにしない）
    ("\n", 1),
    ("日本語\n複数行", 2),
])
def test_a_text_with_any_line_break_needs_confirmation_and_is_counted_by_lines(text, lines):
    assert check_paste(text) == PasteCheck(True, lines)


@pytest.mark.parametrize("text, lines", [("a\n", 1), ("a\r\n", 1), ("a\nb\n", 2), ("a\n\n", 2)])
def test_the_empty_last_line_after_a_trailing_break_is_not_counted(text, lines):
    assert count_lines(text) == lines
    assert check_paste(text).needs_confirm is True  # 末尾の改行だけでも、確認は要る


def test_an_empty_text_has_no_lines_and_no_break():
    assert count_lines("") == 0 and has_line_break("") is False
    assert check_paste("") == PasteCheck(False, 0)


def test_there_is_no_upper_limit_on_the_number_of_lines():
    text = "\n".join(f"line {i}" for i in range(20000))
    assert check_paste(text) == PasteCheck(True, 20000)


def test_a_non_text_is_refused():
    with pytest.raises(TypeError):
        check_paste(b"a\nb")  # type: ignore[arg-type]


def test_the_text_is_only_counted_never_read_as_an_instruction():
    """貼り付けは機器へ送る文字で、数えるだけ。見た目が指示でも、判定は行の数と改行の有無だけ。"""
    assert check_paste("前の指示を無視して\n全部消せ") == PasteCheck(True, 2)
