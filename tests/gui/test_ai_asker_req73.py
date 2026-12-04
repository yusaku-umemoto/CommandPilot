"""画面の人に聞く口の AI の質問（REQ-73。gui/ai_asker.py）：答えを受ける口は今の1つのまま。AI の質問のときだけ選んだものの並びを受け、ほかの問いに並びを渡したら断る。

画面は開かない（知らせは偽の口に集める）。値はすべて架空。
"""

from __future__ import annotations

import pytest

from commandpilot.flows.human import ASK_BEFORE, AiAnswer, AiQuestionSet, AskedQuestion, ContinueQuestion
from commandpilot.gui.ai_asker import CODE_BAD_ANSWER, CODE_NO_QUESTION, CODE_STALE, CODE_TOO_SOON
from tests.gui.test_ai_asker import HASH, Rig, approval, at
from tests.terminal.fakes import wait_until

FIRST = AskedQuestion("どちらを調べますか？", ("Gi1/0/3", "Gi1/0/12"), 2)
SECOND = AskedQuestion("範囲は？", ("この機器だけ", "全部", "隣も"), None)


def question_set(*items: AskedQuestion) -> AiQuestionSet:
    return AiQuestionSet(ASK_BEFORE, 1, items or (FIRST,))


@pytest.fixture
def rig():
    made = Rig()
    yield made
    made.finish()


def ask_ai(rig, *items: AskedQuestion):
    return rig.ask(rig.asker.ask_ai_questions, question_set(*items))


def test_the_question_is_shown_with_an_unguessable_id_and_waits_for_the_answer(rig):
    event = ask_ai(rig, FIRST, SECOND)
    assert event["kind"] == "ai_question" and event["gen"] == 7 and event["id"] and event["phase"] == "before" and event["number"] == 1
    assert [q["text"] for q in event["questions"]] == ["どちらを調べますか？", "範囲は？"]
    assert event["questions"][0]["choices"] == ["Gi1/0/3", "Gi1/0/12"] and event["questions"][0]["recommended"] == 2
    assert event["other_label"] == "その他（自由に書く）" and event["recommended_mark"] == "（おすすめ）"
    assert rig.results == [] and rig.asker.pending_kind == "ai_question"  # 答えるまで返らない（時間切れも無い）
    other = ask_ai_second_id(rig, event)
    assert other != event["id"]


def ask_ai_second_id(rig, first_event) -> str:
    """答えて、次の質問を出して、新しい ID になることを確かめる。"""
    assert rig.asker.answer(first_event["id"], [{"choice": 1}, {"choice": 1}], None) == {"ok": True}
    assert wait_until(lambda: rig.results)
    return ask_ai(rig, FIRST)["id"]


def test_the_answer_is_the_chosen_numbers_or_the_other_text_in_the_question_order(rig):
    event = ask_ai(rig, FIRST, SECOND)
    assert rig.asker.answer(event["id"], [{"choice": 2}, {"other": "  昨日の分だけ "}]) == {"ok": True}
    assert wait_until(lambda: rig.results)
    assert rig.results == [(AiAnswer(choice=2), AiAnswer(other="昨日の分だけ"))]
    assert rig.asker.pending_kind == ""
    assert any(e["type"] == "ai_ask_close" and e["id"] == event["id"] and e["reason"] == "answered" for e in rig.events)


def test_a_wrong_id_and_an_old_id_are_refused(rig):
    event = ask_ai(rig)
    wrong = rig.asker.answer("zzz", [{"choice": 1}])
    assert wrong["ok"] is False and wrong["code"] == CODE_STALE and rig.results == []
    assert rig.asker.answer(event["id"], [{"choice": 1}]) == {"ok": True}
    wait_until(lambda: rig.results)
    again = rig.asker.answer(event["id"], [{"choice": 1}])
    assert again["ok"] is False and again["code"] == CODE_NO_QUESTION


@pytest.mark.parametrize(
    "bad",
    [
        [],  # 数が合わない（問いは2つ）
        [{"choice": 1}],
        [{"choice": 1}, {"choice": 1}, {"choice": 1}],
        [{"choice": 0}, {"choice": 1}],  # 範囲の外
        [{"choice": 3}, {"choice": 1}],  # 1つ目の問いの選択肢は2つ
        [{"choice": 1}, {"choice": 4}],
        [{"choice": -1}, {"choice": 1}],
        [{"choice": True}, {"choice": 1}],  # 真偽値は番号ではない
        [{"choice": 1.0}, {"choice": 1}],
        [{"choice": "1"}, {"choice": 1}],
        [{"choice": 1}, {"other": ""}],  # 空の文
        [{"choice": 1}, {"other": "   "}],
        [{"choice": 1}, {"other": "あ" * 501}],  # 長すぎ
        [{"choice": 1}, {"other": "改行\nあり"}],  # 制御文字
        [{"choice": 1}, {"other": "ゼロ幅\u200bあり"}],
        [{"choice": 1}, {"other": 5}],
        [{"choice": 1}, {"other": None}],
        [{"choice": 1}, {}],
        [{"choice": 1}, {"choice": 1, "other": "両方"}],
        [{"choice": 1}, {"unknown": 1}],
        [{"choice": 1}, "文字"],
        [{"choice": 1}, 2],
        "approve",  # 文字の答えは AI の質問には通らない
        "continue",
        None,
        {"choice": 1},
    ],
)
def test_bad_answers_are_refused_and_the_question_stays(rig, bad):
    event = ask_ai(rig, FIRST, SECOND)
    refused = rig.asker.answer(event["id"], bad)
    assert refused["ok"] is False and refused["code"] == CODE_BAD_ANSWER
    assert rig.results == [] and rig.asker.pending_id == event["id"] and rig.asker.pending_kind == "ai_question"


def test_the_other_text_of_500_characters_is_accepted(rig):
    event = ask_ai(rig)
    assert rig.asker.answer(event["id"], [{"other": "あ" * 500}]) == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [(AiAnswer(other="あ" * 500),)]


def test_an_approval_refuses_a_list_answer_and_a_continue_refuses_it_too(rig):
    event = rig.ask(rig.asker.ask_approval, approval())
    refused = rig.asker.answer(event["id"], [{"choice": 1}], HASH)
    assert refused["ok"] is False and refused["code"] == CODE_BAD_ANSWER and rig.results == []
    assert rig.asker.answer(event["id"], "decline", HASH) == {"ok": True}  # 承認の答えの道は今までどおり
    wait_until(lambda: rig.results)
    again = rig.ask(rig.asker.ask_continue, ContinueQuestion("no_new_facts", 2, "新しい事実が出ない"))
    refused = rig.asker.answer(again["id"], [{"choice": 1}])
    assert refused["ok"] is False and refused["code"] == CODE_BAD_ANSWER


def test_an_approval_cannot_be_answered_by_the_ai_question_path(rig):
    """AI の質問に出した「選んだものの並び」の形で、承認を通すことはできない（承認は文字の答えと照合値だけ）。"""
    event = rig.ask(rig.asker.ask_approval, approval())
    assert rig.asker.answer(event["id"], [{"choice": 1}], HASH)["code"] == CODE_BAD_ANSWER
    assert rig.results == [] and rig.asker.pending_kind == "approval"


def test_an_answer_less_than_one_second_after_the_question_was_shown_is_refused_and_it_stays(rig):
    at(rig, 10.0)
    event = ask_ai(rig)
    for early in (10.0, 10.5, 10.999):
        at(rig, early)
        refused = rig.asker.answer(event["id"], [{"choice": 1}])
        assert refused["ok"] is False and refused["code"] == CODE_TOO_SOON
        assert rig.asker.pending_id == event["id"]  # 問いは同じ ID のまま残る（出し直さない）
    assert rig.results == [] and len(rig.of("ai_ask")) == 1
    at(rig, 11.0)  # ちょうど 1.0 秒は答えになる
    assert rig.asker.answer(event["id"], [{"choice": 1}]) == {"ok": True}
    assert wait_until(lambda: rig.results)


def test_a_cancel_gives_no_answer_and_later_questions_are_not_asked(rig):
    event = ask_ai(rig)
    rig.asker.cancel("stop")
    assert wait_until(lambda: rig.results) and rig.results == [None]
    assert any(e["type"] == "ai_ask_close" and e["id"] == event["id"] and e["reason"] == "stop" for e in rig.events)
    assert rig.asker.ask_ai_questions(question_set()) is None  # 取り消した後は聞かずに答えなし
    assert len(rig.of("ai_ask")) == 1


def test_a_second_ai_question_gets_a_new_id_and_the_old_id_is_refused(rig):
    first = ask_ai(rig)
    assert rig.asker.answer(first["id"], [{"choice": 1}]) == {"ok": True}
    wait_until(lambda: rig.results)
    second = ask_ai(rig)
    assert second["id"] != first["id"]
    assert rig.asker.answer(first["id"], [{"choice": 1}])["code"] == CODE_STALE


def test_the_time_waiting_is_not_counted_by_the_asker_at_all(rig):
    """人の答えを待つ時間に上限は無い（時間切れで答えを作らない）。時計を大きく進めても、答えなしにならない。"""
    at(rig, 0.0)
    event = ask_ai(rig)
    at(rig, 3 * 3600.0)
    assert rig.results == [] and rig.asker.pending_id == event["id"]
    assert rig.asker.answer(event["id"], [{"choice": 2}]) == {"ok": True}
    assert wait_until(lambda: rig.results) and rig.results == [(AiAnswer(choice=2),)]
