"""REQ-88：自分で打った依頼の文（会話の吹き出しの、利用者の側）の全角の空白（U+3000）は、そのまま出す（gui/ai_view.py の ``shown_own``）。

``safe``（safety/gate/texts.py）の決まりは変えない：機器・LLM から来た文は、今までどおり全角の空白も ``\\u3000`` に直る。
"""

from __future__ import annotations

from commandpilot.gui import ai_view
from commandpilot.safety.gate.texts import safe

FULL_WIDTH = "\u3000"
BACKSLASH = chr(92)


def test_shown_own_keeps_the_full_width_space_as_it_is():
    assert ai_view.shown_own("Ubuntu へ\u3000SSH して") == "Ubuntu へ\u3000SSH して"
    assert ai_view.shown_own(FULL_WIDTH) == FULL_WIDTH
    assert ai_view.shown_own("\u3000先頭と末尾\u3000") == "\u3000先頭と末尾\u3000"
    assert ai_view.shown_own("a" + FULL_WIDTH * 3 + "b") == "a" + FULL_WIDTH * 3 + "b"


def test_the_same_text_through_shown_or_safe_still_turns_the_full_width_space_into_an_escape():
    text = "Ubuntu へ\u3000SSH して"
    assert ai_view.shown(text) == "Ubuntu へ" + BACKSLASH + "u3000SSH して"
    assert safe(text) == ai_view.shown(text)
    assert ai_view.full(text) == "Ubuntu へ" + BACKSLASH + "u3000SSH して"  # 承認の画面の文字


def test_zero_width_and_direction_characters_are_escaped_even_in_the_users_own_text():
    own = ai_view.shown_own("a\u200bb\u202ec\u3000d")
    assert own == "a" + BACKSLASH + "u200bb" + BACKSLASH + "u202ec" + FULL_WIDTH + "d"
    assert "\u200b" not in own and "\u202e" not in own
    for char in ("\u200b", "\u202e", "\u2066", "\ufeff", "\u200f", "\u202a"):
        assert char not in ai_view.shown_own(f"x{char}y")


def test_other_spaces_and_control_characters_are_escaped_as_before():
    assert ai_view.shown_own("a\u00a0b") == "a" + BACKSLASH + "xa0b"  # NBSP
    assert ai_view.shown_own("a\u2003b") == "a" + BACKSLASH + "u2003b"  # EM SPACE
    assert ai_view.shown_own("a\x1bb") == ai_view.shown("a\x1bb")
    assert ai_view.shown_own("a\rb") == ai_view.shown("a\rb")  # CR だけ（CRLF でない）は今までどおり


def test_newlines_and_tabs_in_the_users_own_text_are_kept_as_they_are():
    """2026-12-08：一覧と見なされなかった複数行の頼みの吹き出しが \\x0a でつながって見えていた。REQ-105 の画面（ownText）と同じく、改行・タブは残す。"""
    assert ai_view.shown_own("a\nb\tc") == "a\nb\tc"
    assert ai_view.shown_own("a\r\nb") == "a\nb"
    assert ai_view.shown_own("a\n\u200bb") == "a\n" + BACKSLASH + "u200bb"


def test_a_typed_backslash_u3000_does_not_turn_into_a_real_full_width_space():
    typed = BACKSLASH + "u3000"  # 利用者が6文字打った
    own = ai_view.shown_own("a" + typed + "b")
    assert FULL_WIDTH not in own and own == ai_view.shown("a" + typed + "b")


def test_a_text_without_full_width_spaces_is_the_same_as_shown():
    for text in ("", "plain text", "日本語の依頼", "a\u200bb", "quote \" and ' and \\ and <b>"):
        assert ai_view.shown_own(text) == ai_view.shown(text)


def test_the_length_limit_still_cuts_a_long_text():
    own = ai_view.shown_own(FULL_WIDTH * (ai_view.MAX_TEXT_CHARS + 50))
    assert own == FULL_WIDTH * ai_view.MAX_TEXT_CHARS + "…"
    assert ai_view.shown_own("x" * (ai_view.MAX_TEXT_CHARS + 1)) == ai_view.shown("x" * (ai_view.MAX_TEXT_CHARS + 1))
    assert ai_view.shown_own(None) == "" and ai_view.shown_own(12) == "12"


def test_the_progress_view_and_other_screen_texts_do_not_use_the_own_text_rule():
    from commandpilot.flows import progress as pg

    item = pg.RequestProgress(ask="a\u3000b", device="core1", profile="p", purpose="x", conditions=("c\u3000d",), kind="investigate", notice="")
    view = ai_view.progress_view(item)
    assert FULL_WIDTH not in view["ask"] and BACKSLASH + "u3000" in view["ask"]  # 進み具合の欄は、今までどおり
    assert FULL_WIDTH not in view["conditions"][0]
