"""パスワードを聞かれている行の形（REQ-15。ADR-0012 決定2）。"""

from __future__ import annotations

import pytest

from commandpilot.terminal.prompts import PASSWORD_PROMPT_PATTERNS, is_password_prompt, raw_ends_with_password_prompt


@pytest.mark.parametrize("line", [
    "Password:",
    "Password: ",
    "password:",
    "PASSWORD:",
    "admin@192.0.2.10's password:",
    "[sudo] password for admin:",
    "[SUDO] Password For admin:",
    "[sudo] password for admin: ",
    "Enter passphrase for key '/home/admin/.ssh/id_ed25519':",
    "enter passphrase",
    "ENTER PASSPHRASE FOR KEY 'x':   ",
    "Password:\t",
])
def test_fixed_shapes_match_ignoring_case_and_trailing_spaces(line: str):
    assert is_password_prompt(line)


@pytest.mark.parametrize("line", [
    "",
    "   ",
    "router#",
    "admin@host:~$ ",
    "Switch>",
    "Password",  # コロンが無い
    "Password: ok",  # 後ろに文が続く（行末で終わっていない）
    "your password: is wrong, try again",
    "passphrase",
    "[sudo] password for",
    "Last login: Sun Nov 15",
])
def test_ordinary_lines_do_not_match(line: str):
    assert not is_password_prompt(line)


def test_user_added_shapes_match_when_the_line_contains_them_ignoring_case():
    extra = ["Kennwort", "パスワード"]
    assert is_password_prompt("Bitte Kennwort eingeben", extra)
    assert is_password_prompt("KENNWORT>", extra)
    assert is_password_prompt("パスワードを入力: ", extra)
    assert not is_password_prompt("router#", extra)


def test_user_added_shapes_never_remove_the_fixed_ones():
    assert is_password_prompt("Password:", ["something else"])
    assert is_password_prompt("[sudo] password for admin:", ())
    assert len(PASSWORD_PROMPT_PATTERNS) >= 3  # 2026-12-09 に形を広げた（数は決まっていない）


def test_an_added_shape_with_trailing_spaces_matches_a_line_that_ends_there():
    # 画面に出ている形を写すと、末尾に空白が付く
    assert is_password_prompt("Bitte Kennwort: ", ["Kennwort: "])
    assert is_password_prompt("Bitte Kennwort:", ["Kennwort: "])
    assert is_password_prompt("Bitte Kennwort:   ", ["KENNWORT:\t "])
    assert raw_ends_with_password_prompt("banner\r\nBitte Kennwort: ", ["Kennwort: "])
    assert not is_password_prompt("router#", ["Kennwort: "])


def test_an_empty_added_shape_does_not_match_every_line():
    assert not is_password_prompt("router#", ["", "   "])


def test_the_last_line_of_the_raw_text_is_judged_without_escapes():
    assert raw_ends_with_password_prompt("Last login: x\r\n\x1b[1mPassword:\x1b[0m ")
    assert raw_ends_with_password_prompt("banner\r\n\x1b]0;title\x07Password: ")
    assert not raw_ends_with_password_prompt("Password: \r\nrouter# ")  # 最後の行だけを見る
    assert not raw_ends_with_password_prompt("")


def test_a_screen_overwrite_is_applied_before_judging():
    assert not raw_ends_with_password_prompt("Password:\rrouter#   ")
    assert raw_ends_with_password_prompt("xxxxxxxx\rPassword:")


def test_added_shapes_work_on_the_raw_text_too():
    assert raw_ends_with_password_prompt("banner\r\nKennwort> ", ["kennwort"])
    assert not raw_ends_with_password_prompt("banner\r\nKennwort> ")
