"""AI の質問の手順の部品（flows/ai_questions.py・flows/human.py。REQ-73）：人の答えの確かめと、型の決まり。偽の値だけを使う。"""

from __future__ import annotations

import pytest

from commandpilot.flows.ai_questions import MAX_ASKS, answer_text, check_answers
from commandpilot.flows.human import ASK_BEFORE, AiAnswer, AiQuestionSet, AskedQuestion, NoHuman
from commandpilot.parts.ask_user import AiQuestion

QUESTIONS = [AiQuestion(text="どちら？", choices=["A", "B"], recommended=None), AiQuestion(text="範囲は？", choices=["X", "Y", "Z"], recommended=2)]


def test_an_answer_is_either_a_number_or_a_text_never_both_or_neither():
    with pytest.raises(ValueError):
        AiAnswer()
    with pytest.raises(ValueError):
        AiAnswer(choice=1, other="x")
    assert AiAnswer(choice=1).choice == 1 and AiAnswer(other="x").other == "x"


def test_a_question_set_needs_a_known_phase():
    with pytest.raises(ValueError):
        AiQuestionSet("later", 1, ())
    assert AiQuestionSet(ASK_BEFORE, 1, ()).phase == "before"


def test_the_answers_become_the_user_answers_with_the_chosen_text_or_the_other_text():
    answers = check_answers(QUESTIONS, (AiAnswer(choice=2), AiAnswer(other="  全部と隣  ")))
    assert answers is not None
    assert [(a.question, a.answer, a.other) for a in answers] == [("どちら？", "B", False), ("範囲は？", "全部と隣", True)]


@pytest.mark.parametrize(
    "given",
    [
        (),  # 数が合わない
        (AiAnswer(choice=1),),
        (AiAnswer(choice=1), AiAnswer(choice=1), AiAnswer(choice=1)),
        (AiAnswer(choice=3), AiAnswer(choice=1)),  # 範囲の外
        (AiAnswer(choice=0), AiAnswer(choice=1)),
        (AiAnswer(choice=1), AiAnswer(choice=4)),
        (AiAnswer(choice=1), AiAnswer(other="")),
        (AiAnswer(choice=1), AiAnswer(other="  ")),
        (AiAnswer(choice=1), AiAnswer(other="あ" * 501)),
        (AiAnswer(choice=1), AiAnswer(other="改行\nあり")),
        (AiAnswer(choice=1), AiAnswer(other="ゼロ幅\u200bあり")),
        ("文字", "文字"),  # 型が違う
    ],
)
def test_bad_answers_are_not_accepted(given):
    assert check_answers(QUESTIONS, given) is None


def test_a_boolean_is_not_a_chosen_number():
    answer = AiAnswer(choice=True)  # True は 1 と等しいが、番号としては受けない
    assert check_answers(QUESTIONS[:1], (answer,)) is None


def test_the_answer_text_marks_the_other_answer():
    shown = AskedQuestion("どちら？", ("A", "B"), None)
    assert answer_text(shown, AiAnswer(choice=2)) == "B" and answer_text(shown, AiAnswer(other="C")) == "（その他）C"


def test_no_human_gives_no_answer_and_the_limit_is_three():
    assert NoHuman().ask_ai_questions(AiQuestionSet(ASK_BEFORE, 1, (AskedQuestion("q", ("A", "B"), None),))) is None
    assert MAX_ASKS == 3
