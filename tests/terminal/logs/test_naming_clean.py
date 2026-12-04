"""人が打った新しいログの名前を、ファイル名に使える形に直す（REQ-31）。"""

from __future__ import annotations

import pytest

from commandpilot.terminal.logs.naming import MAX_NAME_CHARS, clean_log_name


@pytest.mark.parametrize("typed, expected", [
    ("20261116-100000_core-sw01_ssh", "20261116-100000_core-sw01_ssh"),
    ("  my log  ", "my_log"),  # 前後の空白は取り、中の空白は _ に直す
    ("a/b\\c:d*e?f\"g<h>i|j", "a_b_c_d_e_f_g_h_i_j"),  # 使えない文字は _ にする
    ("session.log", "session"),  # 末尾の .log は取る
    ("session.events.jsonl", "session"),  # 末尾の .events.jsonl は取る
    ("Session.LOG", "Session"),
    ("日本語の名前", "日本語の名前"),
    ("..hidden.", "hidden"),  # 前後のピリオドは除く
])
def test_a_typed_name_is_made_usable(typed: str, expected: str):
    assert clean_log_name(typed) == expected


def test_a_long_name_is_cut_at_the_limit():
    assert len(clean_log_name("x" * 500)) == MAX_NAME_CHARS


@pytest.mark.parametrize("bad", ["", "   ", ".", "..", "...", ".log", ".events.jsonl", "CON", "con", "PRN", "AUX", "NUL",
                                 "COM1", "com9", "LPT1", "nul.txt", "CON.log"])
def test_an_empty_dot_or_reserved_name_is_refused(bad: str):
    with pytest.raises(ValueError):
        clean_log_name(bad)


def test_names_that_only_look_like_reserved_names_are_fine():
    assert clean_log_name("console") == "console" and clean_log_name("com10") == "com10" and clean_log_name("comfort") == "comfort"
