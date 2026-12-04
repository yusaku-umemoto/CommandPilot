"""利用者が足すページャの表示の検査（ADR-0012 決定2。REQ-35）。パスワードと確認の質問の形に当たるものは断る。"""

from __future__ import annotations

import pytest

from commandpilot.terminal.completion import (
    CommandWatch,
    PagerAdditionError,
    check_pager_addition,
    check_pager_additions,
    prepare_command,
)
from commandpilot.terminal.completion.prompt import learn_prompt


@pytest.mark.parametrize(
    "text",
    [
        "Proceed with reload? [confirm]",
        "[confirm]",
        "Really? [Y/n]",
        "[y/N]",
        "continue (yes/no)?",
        "(yes/no)",
        "(yes/no/[fingerprint])?",
        "Password:",
        "password",
        "Enter passphrase",
        "passphrase for key",
        "[sudo] password for admin:",
        "Destination filename [startup-config]?",
        "PASSWORD",
        "PassWord:",
    ],
)
def test_a_display_with_a_password_or_confirmation_shape_is_refused(text):
    with pytest.raises(PagerAdditionError) as caught:
        check_pager_addition(text)
    assert caught.value.text == text


@pytest.mark.parametrize("text", ["", "   ", "\t\n", "?", "]?", ":", "]", "(yes", "word", "continue"])
def test_empty_or_so_short_that_it_would_hit_a_question_line_is_refused(text):
    with pytest.raises(PagerAdditionError):
        check_pager_addition(text)


@pytest.mark.parametrize("text", ["Press any key to continue", "---- More ----", "<--- More --->", "Press SPACE for more", "more...", "[more]"])
def test_an_ordinary_pager_display_is_accepted(text):
    assert check_pager_addition(text) == text.strip()


def test_the_accepted_text_is_stripped():
    assert check_pager_addition("  ---- More ----  ") == "---- More ----"


def test_the_reason_holds_only_the_text_that_was_added_not_the_matched_line():
    with pytest.raises(PagerAdditionError) as caught:
        check_pager_addition("?")
    message = str(caught.value)
    assert "'?'" in message
    assert "Destination" not in message and "Proceed" not in message and "Password" not in message


def test_one_bad_display_refuses_the_whole_list():
    with pytest.raises(PagerAdditionError):
        check_pager_additions(["---- More ----", "[confirm]"])
    assert check_pager_additions(["---- More ----", "Press any key"]) == ("---- More ----", "Press any key")


def test_the_watch_refuses_a_bad_display_when_it_is_added():
    state = learn_prompt("core-sw01#")
    prepared = prepare_command("show version", use_marker=False)
    with pytest.raises(PagerAdditionError):
        CommandWatch(prepared, state=state, started_at=0.0, extra_pagers=["[confirm]"])
    with pytest.raises(PagerAdditionError):
        CommandWatch(prepared, state=state, started_at=0.0, extra_pagers=["Password:"])
    CommandWatch(prepared, state=state, started_at=0.0, extra_pagers=["Press any key"])


def test_a_non_string_is_refused():
    with pytest.raises(PagerAdditionError):
        check_pager_addition(None)  # type: ignore[arg-type]
