"""共通の部品 ``parts/ask_user.py``（REQ-73。ADR-0038 決定1・2・3）：AI の問いの確かめと整え・利用者の答えの区切り。

偽の値だけを使う（LLM は呼ばない）。
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from commandpilot.llm.gateway import DataBlock, Value
from commandpilot.parts import ask_user
from commandpilot.parts.ask_user import (
    MAX_CHOICE_CHARS,
    MAX_CHOICES,
    MAX_OTHER_CHARS,
    MAX_QUESTION_CHARS,
    MAX_QUESTIONS,
    MAX_USER_ANSWERS,
    OTHER_LABEL,
    AiQuestion,
    UserAnswer,
    answers_block,
    check_answers,
    clean_questions,
    has_control,
)


def question(text: str = "どちらを調べますか？", choices=("Gi1/0/3", "Gi1/0/12"), recommended=None) -> AiQuestion:
    return AiQuestion(text=text, choices=list(choices), recommended=recommended)


# --- 数の上限 ---


def test_more_than_three_questions_are_cut_to_three():
    cleaned = clean_questions([question(f"問い{n}") for n in range(1, 6)])
    assert [item.text for item in cleaned.questions] == ["問い1", "問い2", "問い3"] and MAX_QUESTIONS == 3
    assert cleaned.discarded is False


def test_more_than_five_choices_are_cut_to_five():
    cleaned = clean_questions([question(choices=[f"案{n}" for n in range(1, 9)])])
    assert cleaned.questions[0].choices == ["案1", "案2", "案3", "案4", "案5"] and MAX_CHOICES == 5


def test_empty_choices_and_repeated_choices_are_dropped_and_spaces_are_trimmed():
    cleaned = clean_questions([question(choices=[" A ", "", "   ", "A", "B"])])
    assert cleaned.questions[0].choices == ["A", "B"]


def test_a_question_with_fewer_than_two_choices_left_is_thrown_away():
    assert clean_questions([question(choices=["A"])]).questions == ()
    assert clean_questions([question(choices=["A", "A", ""])]).questions == ()
    assert clean_questions([question(choices=[])]).questions == ()


def test_a_bad_question_is_dropped_but_the_good_ones_stay():
    cleaned = clean_questions([question("良い問い"), question("", ["A", "B"]), question("もう1つ")])
    assert [item.text for item in cleaned.questions] == ["良い問い", "もう1つ"]
    assert cleaned.discarded is False  # 1つでも残れば、全部捨てた印は立たない


# --- 空・長すぎる・制御文字 ---


def test_an_empty_or_blank_question_text_is_thrown_away():
    assert clean_questions([question("")]).questions == ()
    assert clean_questions([question("   ")]).questions == ()


def test_a_too_long_question_text_or_choice_throws_the_whole_question_away():
    assert clean_questions([question("あ" * MAX_QUESTION_CHARS)]).questions != ()
    assert clean_questions([question("あ" * (MAX_QUESTION_CHARS + 1))]).questions == ()
    assert clean_questions([question(choices=["A", "い" * MAX_CHOICE_CHARS])]).questions != ()
    assert clean_questions([question(choices=["A", "い" * (MAX_CHOICE_CHARS + 1)])]).questions == ()


@pytest.mark.parametrize(
    "bad",
    ["改行\nを含む", "タブ\tを含む", "ヌル\x00を含む", "ゼロ幅\u200bを含む", "右から左\u202eを含む", "行区切り\u2028を含む", "段落区切り\u2029を含む", "ESC\x1b[31mを含む"],
)
def test_a_control_or_invisible_character_in_the_text_or_a_choice_throws_the_question_away(bad: str):
    assert has_control(bad)
    assert clean_questions([question(bad)]).questions == ()
    assert clean_questions([question(choices=["A", bad])]).questions == ()


def test_ordinary_japanese_and_symbols_are_not_control_characters():
    for text in ("通常の文。", "Gi1/0/12（err-disabled）", "a b", "全角　空白"):
        assert has_control(text) is False


def test_the_surrounding_whitespace_is_trimmed_before_the_check_so_a_trailing_newline_is_harmless():
    cleaned = clean_questions([question("  問い\n", ["A\n", " B"])])
    assert cleaned.questions[0].text == "問い" and cleaned.questions[0].choices == ["A", "B"]


# --- おすすめ ---


def test_the_recommended_number_follows_the_dropped_choices():
    cleaned = clean_questions([question(choices=["", "A", "B", "C"], recommended=3)])  # 3番目は B。空を落とすと B は2番目
    assert cleaned.questions[0].choices == ["A", "B", "C"] and cleaned.questions[0].recommended == 2


def test_the_recommended_is_none_when_out_of_range_or_when_the_recommended_choice_was_dropped():
    assert clean_questions([question(recommended=0)]).questions[0].recommended is None
    assert clean_questions([question(recommended=3)]).questions[0].recommended is None
    assert clean_questions([question(recommended=-1)]).questions[0].recommended is None
    dropped = clean_questions([question(choices=["A", "", "B"], recommended=2)])  # 空の選択肢を指していた
    assert dropped.questions[0].recommended is None
    cut = clean_questions([question(choices=[f"案{n}" for n in range(1, 8)], recommended=7)])  # 6つ目から落とした先を指していた
    assert cut.questions[0].recommended is None
    assert clean_questions([question(recommended=1)]).questions[0].recommended == 1


def test_a_boolean_recommended_is_a_type_error():
    with pytest.raises(ValidationError):
        AiQuestion(text="x", choices=["A", "B"], recommended=True)


# --- 全部捨てた印 ---


def test_when_nothing_is_left_the_discarded_mark_is_set():
    cleaned = clean_questions([question(""), question(choices=["A"])])
    assert cleaned.questions == () and cleaned.discarded is True


def test_no_questions_at_all_is_not_a_discard():
    cleaned = clean_questions([])
    assert cleaned.questions == () and cleaned.discarded is False


def test_the_other_label_is_not_part_of_the_ai_answer_and_is_one_shared_text():
    assert OTHER_LABEL == "その他（自由に書く）"
    cleaned = clean_questions([question(choices=["A", OTHER_LABEL, "B"])])
    assert OTHER_LABEL in cleaned.questions[0].choices  # AI が自分で書いても、それは1つの選択肢として残るだけ（コードは付け足さない）
    assert clean_questions([question()]).questions[0].choices == ["Gi1/0/3", "Gi1/0/12"]  # コードは付けない（表示する側が付ける）


# --- 利用者の答え ---


def test_the_user_answers_block_has_the_question_and_the_answer_as_separate_values():
    block = answers_block(
        [UserAnswer(question="どちらを調べますか？", answer="Gi1/0/12"), UserAnswer(question="いつから？", answer="昨日の朝", other=True)]
    )
    assert isinstance(block, DataBlock) and block.source == "利用者の答え"
    assert block.content == "問い1：どちらを調べますか？\n答え：Gi1/0/12\n問い2：いつから？\n答え（その他）：昨日の朝"
    values = [piece.text for piece in block.pieces or () if isinstance(piece, Value)]
    assert values == ["どちらを調べますか？", "Gi1/0/12", "いつから？", "昨日の朝"]  # 1つずつ、伏せ字にかける値


def test_no_answers_make_no_block():
    assert answers_block([]) is None


def test_a_user_answer_with_an_empty_long_or_control_text_is_refused():
    with pytest.raises(ValidationError):
        UserAnswer(question="", answer="x")
    with pytest.raises(ValidationError):
        UserAnswer(question="q", answer="   ")
    with pytest.raises(ValidationError):
        UserAnswer(question="q", answer="あ" * (MAX_OTHER_CHARS + 1))
    with pytest.raises(ValidationError):
        UserAnswer(question="q", answer="改行\nあり", other=True)
    with pytest.raises(ValidationError):
        UserAnswer(question="あ" * (MAX_QUESTION_CHARS + 1), answer="x")
    assert UserAnswer(question="q", answer="あ" * MAX_OTHER_CHARS, other=True).other is True


def test_at_most_nine_answers_are_accepted():
    answers = [UserAnswer(question="q", answer="a")] * MAX_USER_ANSWERS
    assert check_answers(answers) == answers
    with pytest.raises(ValueError):
        check_answers(answers + [UserAnswer(question="q", answer="a")])


def test_the_module_does_not_import_the_safety_layer():
    source = ask_user.__file__
    with open(source, encoding="utf-8") as handle:
        text = handle.read()
    assert "commandpilot.safety" not in text
