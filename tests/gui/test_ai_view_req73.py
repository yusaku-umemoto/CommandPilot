"""画面へ送る AI の質問の形（REQ-73。gui/ai_view.py）：見えない文字を直す・上限で切る・おすすめの印・「その他」の文・選んだ状態の既定が無い・進み具合の1行。"""

from __future__ import annotations

import json

from commandpilot.flows import progress as pg
from commandpilot.flows.human import ASK_DURING, AiQuestionSet, AskedQuestion
from commandpilot.gui import ai_view
from commandpilot.parts.ask_user import MAX_CHOICE_CHARS, MAX_QUESTION_CHARS


def view(*items: AskedQuestion, phase: str = "before", number: int = 1) -> dict:
    return ai_view.ai_question_view(AiQuestionSet(phase, number, items))


def test_the_view_has_the_questions_the_choices_the_recommended_number_and_the_fixed_texts():
    shown = view(AskedQuestion("どちらを調べますか？", ("Gi1/0/3", "Gi1/0/12"), 2), AskedQuestion("範囲は？", ("A", "B"), None), phase=ASK_DURING, number=2)
    assert shown["kind"] == ai_view.KIND_AI_QUESTION == "ai_question" and shown["title"] == "AI からの質問"
    assert shown["phase"] == "during" and shown["number"] == 2
    assert shown["questions"] == [
        {"text": "どちらを調べますか？", "choices": ["Gi1/0/3", "Gi1/0/12"], "recommended": 2},
        {"text": "範囲は？", "choices": ["A", "B"], "recommended": None},
    ]
    assert shown["other_label"] == "その他（自由に書く）" and shown["recommended_mark"] == "（おすすめ）"
    json.dumps(shown)  # JSON にできる


def test_there_is_no_default_selection_in_the_view_not_even_the_recommended_one():
    shown = view(AskedQuestion("どちらを調べますか？", ("A", "B"), 1))
    assert set(shown) == {"kind", "title", "phase", "number", "questions", "other_label", "recommended_mark"}  # 選んだ状態を持つ欄は無い
    assert set(shown["questions"][0]) == {"text", "choices", "recommended"}


def test_invisible_and_bidi_characters_are_fixed_so_the_screen_shows_them_as_escapes():
    shown = view(AskedQuestion("色\x1b[31m\u202e付き", ("A\u200bB", "C\x00D"), None))
    text = json.dumps(shown, ensure_ascii=False)
    for raw in ("\x1b", "\u202e", "\u200b", "\x00"):
        assert raw not in text
    assert "\\x1b" in shown["questions"][0]["text"] and "\\u202e" in shown["questions"][0]["text"]
    assert "\\u200b" in shown["questions"][0]["choices"][0]


def test_long_texts_are_cut_at_the_limits():
    shown = view(AskedQuestion("あ" * (MAX_QUESTION_CHARS + 50), ("い" * (MAX_CHOICE_CHARS + 50), "B"), None))
    assert shown["questions"][0]["text"] == "あ" * MAX_QUESTION_CHARS + "…"
    assert shown["questions"][0]["choices"][0] == "い" * MAX_CHOICE_CHARS + "…"


def test_an_html_looking_text_is_kept_as_plain_text_for_the_screen_to_put_in_with_textcontent():
    payload = '<img src=x onerror="alert(1)"><script>x()</script>'
    shown = view(AskedQuestion(payload, (payload, "B"), None))
    assert shown["questions"][0]["text"] == payload and shown["questions"][0]["choices"][0] == payload  # 文字のまま（HTML にしない）


def test_a_recommended_number_out_of_range_is_dropped():
    assert view(AskedQuestion("q", ("A", "B"), 3))["questions"][0]["recommended"] is None
    assert view(AskedQuestion("q", ("A", "B"), 0))["questions"][0]["recommended"] is None


def test_the_progress_lines_are_asked_answered_and_no_one_to_answer():
    asked = ai_view.progress_view(pg.AiQuestionProgress(pg.AI_QUESTION_ASKED, "before", 1, ("どちらを調べますか？",)))
    assert asked["section"] == "progress" and asked["kind"] == "ai_question" and asked["state"] == "asked"
    assert asked["text"] == "AI が質問しました：どちらを調べますか？"
    answered = ai_view.progress_view(pg.AiQuestionProgress(pg.AI_QUESTION_ANSWERED, "during", 2, ("q",), ("Gi1/0/12", "（その他）昨日")))
    assert answered["text"] == "答え：Gi1/0/12 / （その他）昨日" and answered["answers"] == ["Gi1/0/12", "（その他）昨日"]
    none = ai_view.progress_view(pg.AiQuestionProgress(pg.AI_QUESTION_UNANSWERED, "before", 1, ("q",)))
    assert none["text"] == "答えられる人がいないため停止しました"


def test_the_progress_text_fixes_invisible_characters_too():
    item = ai_view.progress_view(pg.AiQuestionProgress(pg.AI_QUESTION_ASKED, "before", 1, ("a\u202eb",)))
    assert "\u202e" not in item["text"] and "\\u202e" in item["text"]
