"""調査の流れ（機器）の AI の質問（REQ-73。ADR-0038。flows/ai_questions.py・flows/investigate.py）。

偽の端末（機器）＋偽の LLM＋偽の人だけを使う。値はすべて架空。
- あいまいな依頼で依頼の整理が聞き、選んだ答えで依頼の整理をやり直し、完了の条件に答えが入る
- 調べる途中で次の一手が聞き、答えでコマンドの案が変わる（送ったコマンドで確かめる）
- 「その他」に書いた文は区切りのデータで渡り、伏せ字が当たる（作業記録にも秘密が残らない）
- 聞けるのは3回まで：4回目の問いは聞かずに進み、報告に「聞けなかった点」が出る。やり直しの依頼の型に「聞くこと」の欄が無い
- 問いが全部決まりに外れたら、聞けない形でやり直す
- 人がいない（NoHuman）：調べる前なら機器へ何も送らず 3 とコードの報告・結果に問い／途中なら 3 と報告・結果に問い
- 答えを待つ間に中止すると、何も送らず 130。答えを待つ時間は上限に数えない
- 作業記録の human_asked・human_answered・ai_question_skipped。答えを待ったまま切れた記録は、終わっていない作業として読み直せる
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.flows import investigate as flow
from commandpilot.flows import progress as pg
from commandpilot.flows.human import ASK_BEFORE, ASK_DURING, AiAnswer, NoHuman
from commandpilot.parts.ask_user import OTHER_LABEL
from commandpilot.tasks.unfinished import find_unfinished
from tests.flows.helpers import blocks_of
from tests.flows.investigate_support import SECRET_WORD, Brain, make_flow_world, plan, sent_commands, sufficient
from tests.safety.gate.support import FakeHuman

BASE = {"hostname": {"output": "web01\r\n"}, "uname -a": {"output": "Linux web01 6.1.0 x86_64\r\n"}}
SCRIPTS = {**BASE, "df -h": {"output": "Filesystem Size\r\n"}, "free -m": {"output": "Mem: 1000\r\n"}}

INTAKE_QUESTION = {"text": "どの時間帯のログを見ますか？", "choices": ["今朝", "昨晩", "先週"], "recommended": 2}
NEXT_QUESTION = {"text": "どちらを先に調べますか？", "choices": ["ディスク", "メモリ"], "recommended": None}


def asking_intake(*questions: dict) -> dict:
    return {"purpose": "", "conditions": [], "kind": "investigate", "questions": list(questions)}


def answer_line(sources: dict[str, str]) -> str:
    """「利用者の答え」の区切りの、最後の「答え：」の文。"""
    return [line for line in sources["利用者の答え"].splitlines() if line.startswith("答え")][-1].split("：", 1)[1]


def intake_by_answer(first: dict | None = None):
    """答えが無ければ聞き、答えがあれば完了の条件に答えを入れる偽の依頼の整理。"""

    def respond(prompt: str) -> dict:
        sources = blocks_of(prompt)
        if "利用者の答え" in sources:
            return {"purpose": "502 の原因を調べる", "conditions": [f"{answer_line(sources)}の 502 の原因が分かる"], "kind": "investigate", "questions": []}
        return first if first is not None else asking_intake(INTAKE_QUESTION)

    return respond


def next_step_by_answer(prompt: str) -> dict:
    """答えが無ければ聞き、「メモリ」と答えられたら free -m、ほかは df -h を挙げる偽の次の一手。"""
    sources = blocks_of(prompt)
    if "利用者の答え" not in sources:
        return {"sufficient": False, "condition_numbers": [], "commands": [], "send_together": False, "leave": False, "questions": [NEXT_QUESTION]}
    command = "free -m" if "メモリ" in sources["利用者の答え"] else "df -h"
    if "調査メモ" in sources and "確認した" in sources["調査メモ"]:
        return sufficient(1)
    return plan(command)


@pytest.fixture
def worlds(tmp_path):
    made = []

    def make(**kw):
        world = make_flow_world(tmp_path / f"w{len(made)}", **kw)
        made.append(world)
        return world

    yield make
    for world in made:
        world.device.close()


def kinds_of(w) -> list[str]:
    return w.kinds()


# --- 調べる前：依頼の整理が聞く ---


def test_intake_asks_then_is_redone_with_the_answer_and_the_condition_has_the_answer(worlds):
    human = FakeHuman(ai_answers=[(AiAnswer(choice=2),)])
    brain = Brain(plans=[plan("df -h"), sufficient(1)], respond={"intake": intake_by_answer()})
    w = worlds(brain=brain, human=human, scripts=SCRIPTS)
    outcome = w.run()
    assert outcome.exit_code == 0
    assert brain.parts().count("intake") == 2  # 聞いて、答えを受けてやり直した
    assert [text for _id, text in outcome.conditions] == ["昨晩の 502 の原因が分かる"]
    assert human.ai_sets[0].phase == ASK_BEFORE and human.ai_sets[0].number == 1
    asked = human.ai_sets[0].questions[0]
    assert asked.text == INTAKE_QUESTION["text"] and asked.choices == ("今朝", "昨晩", "先週") and asked.recommended == 2
    assert OTHER_LABEL not in asked.choices  # 「その他」はコードが付ける（問いには入っていない）
    first, second = brain.of("intake")
    assert "利用者の答え" not in first and "答え：昨晩" in second["利用者の答え"]


def test_the_answer_is_given_to_every_later_part_intake_next_step_and_report(worlds):
    human = FakeHuman(ai_answers=[(AiAnswer(choice=2),)])
    brain = Brain(plans=[plan("df -h"), sufficient(1)], respond={"intake": intake_by_answer()})
    w = worlds(brain=brain, human=human, scripts=SCRIPTS)
    w.run()
    for part in ("intake", "next_step", "report"):
        assert all(("利用者の答え" in sources) for sources in brain.of(part)[-1:]), part
    assert "答え：昨晩" in brain.of("next_step")[0]["利用者の答え"] and "答え：昨晩" in brain.of("report")[0]["利用者の答え"]


def test_the_progress_notices_say_the_ai_asked_and_the_answer(worlds):
    human = FakeHuman(ai_answers=[(AiAnswer(choice=1),)])
    brain = Brain(plans=[plan("df -h"), sufficient(1)], respond={"intake": intake_by_answer()})
    w = worlds(brain=brain, human=human, scripts=SCRIPTS)
    w.run()
    items = w.progress.of(pg.AiQuestionProgress)
    assert [item.kind for item in items] == [pg.AI_QUESTION_ASKED, pg.AI_QUESTION_ANSWERED]
    assert items[0].questions == (INTAKE_QUESTION["text"],) and items[1].answers == ("今朝",)
    assert pg.section_of(items[0]) == pg.SECTION_PROGRESS


def test_the_other_answer_text_is_passed_and_shown_in_the_progress(worlds):
    human = FakeHuman(ai_answers=[(AiAnswer(other="先々週の火曜日"),)])
    brain = Brain(plans=[plan("df -h"), sufficient(1)], respond={"intake": intake_by_answer()})
    w = worlds(brain=brain, human=human, scripts=SCRIPTS)
    outcome = w.run()
    assert outcome.conditions[0][1] == "先々週の火曜日の 502 の原因が分かる"
    assert "答え（その他）：先々週の火曜日" in brain.of("intake")[1]["利用者の答え"]
    assert w.progress.of(pg.AiQuestionProgress)[1].answers == ("（その他）先々週の火曜日",)


# --- 調べる途中：次の一手が聞く ---


def test_next_step_asks_midway_and_the_answer_changes_the_command(worlds):
    for answer, expected in ((1, "df -h"), (2, "free -m")):
        human = FakeHuman(ai_answers=[(AiAnswer(choice=answer),)])
        brain = Brain(respond={"next_step": next_step_by_answer})
        w = worlds(brain=brain, human=human, scripts=SCRIPTS)
        outcome = w.run()
        assert outcome.exit_code == 0, answer
        assert expected in sent_commands(w.device) and {"df -h", "free -m"} - {expected} - set(sent_commands(w.device)), answer
        assert human.ai_sets[0].phase == ASK_DURING
        assert brain.parts().count("next_step") >= 2  # 聞いて、答えを受けて、やり直した


def test_asking_midway_does_not_count_as_a_new_round_or_a_replan(worlds):
    human = FakeHuman(ai_answers=[(AiAnswer(choice=1),)])
    brain = Brain(respond={"next_step": next_step_by_answer})
    w = worlds(brain=brain, human=human, scripts=SCRIPTS)
    outcome = w.run()
    assert outcome.rounds == 2  # 1周目は、聞いてやり直した次の一手で df -h を送る。2周目で「十分」。聞いたことは周に数えない
    assert human.continue_answer is False and not [q for q in human.questions if getattr(q, "kind", None)]  # 「続けますか」は聞いていない


# --- 秘密 ---


def test_a_secret_written_in_the_other_answer_never_reaches_the_llm_or_the_task_record(worlds):
    secret_text = f"認証は {SECRET_WORD} と password=hunter2abc です"
    human = FakeHuman(ai_answers=[(AiAnswer(other=secret_text),)])
    brain = Brain(plans=[plan("df -h"), sufficient(1)], respond={"intake": intake_by_answer()})
    w = worlds(brain=brain, human=human, scripts=SCRIPTS)
    outcome = w.run(known_secrets=(SECRET_WORD,))
    assert outcome.exit_code == 0
    sent = "\n".join(w.client.prompts)
    assert SECRET_WORD not in sent and "hunter2abc" not in sent
    assert "利用者の答え" in sent and "<既知の秘密>" in brain.of("intake")[1]["利用者の答え"]  # 伏せ字の印がある
    record_text = w.task.path.read_text(encoding="utf-8")
    assert SECRET_WORD not in record_text and "hunter2abc" not in record_text
    shown = json.dumps([item.answers for item in w.progress.of(pg.AiQuestionProgress)], ensure_ascii=False)
    assert SECRET_WORD not in shown and "hunter2abc" not in shown  # 進み具合にも出さない


def test_a_secret_in_the_ai_question_is_masked_in_what_the_human_sees_and_in_the_record(worlds):
    leaky = {"text": f"{SECRET_WORD} を使いますか？", "choices": ["はい", "いいえ"], "recommended": None}
    human = FakeHuman(ai_answers=[(AiAnswer(choice=1),)])
    brain = Brain(plans=[plan("df -h"), sufficient(1)], respond={"intake": intake_by_answer(asking_intake(leaky))})
    w = worlds(brain=brain, human=human, scripts=SCRIPTS)
    w.run(known_secrets=(SECRET_WORD,))
    assert SECRET_WORD not in human.ai_sets[0].questions[0].text
    assert SECRET_WORD not in w.task.path.read_text(encoding="utf-8")


# --- 回数の上限 ---


def always_asking_next_step(prompt: str) -> dict:
    return {"sufficient": False, "condition_numbers": [], "commands": [], "send_together": False, "leave": False, "questions": [NEXT_QUESTION]}


def test_the_fourth_question_is_not_asked_and_the_report_says_what_could_not_be_asked(worlds):
    answers = [(AiAnswer(choice=1),)] * 3
    human = FakeHuman(ai_answers=list(answers))
    # 次の一手は、聞ける形の間は聞き続け、聞けない形（欄が無い）になったら df -h → 十分と進む
    replies = []

    def next_step(prompt: str) -> dict:
        can_ask = '"questions"' in prompt  # 型の例（questions の欄）が文に入っているのは、聞ける形のときだけ
        replies.append(can_ask)
        if can_ask:
            return always_asking_next_step(prompt)
        return sufficient(1) if "確認した" in blocks_of(prompt)["調査メモ"] else plan("df -h")

    brain = Brain(respond={"next_step": next_step})
    w = worlds(brain=brain, human=human, scripts=SCRIPTS)
    outcome = w.run()
    assert len(human.ai_sets) == 3  # 人に聞いたのは3回まで
    assert outcome.report is not None
    unknowns = "\n".join(outcome.report.unknowns)
    assert "聞けなかった点：" in unknowns and NEXT_QUESTION["text"] in unknowns  # 4回目の問いそのものを載せる
    skipped = w.of("ai_question_skipped")
    assert len(skipped) == 1 and skipped[0]["reason"] == "limit" and NEXT_QUESTION["text"] in skipped[0]["text"]
    assert replies[-1] is False and replies.count(True) >= 4  # 4回目の問いのあと、聞けない形（欄が無い型）で呼んだ


def test_after_the_limit_every_call_uses_the_type_without_the_questions_field(worlds):
    human = FakeHuman(ai_answers=[(AiAnswer(choice=1),)] * 3)
    shapes: list[tuple[str, bool]] = []

    def next_step(prompt: str) -> dict:
        can_ask = '"questions"' in prompt
        shapes.append(("next_step", can_ask))
        if can_ask:
            return always_asking_next_step(prompt)
        return sufficient(1) if "確認した" in blocks_of(prompt)["調査メモ"] else plan("df -h")

    brain = Brain(respond={"next_step": next_step})
    w = worlds(brain=brain, human=human, scripts=SCRIPTS)
    w.run()
    closed_at = shapes.index(("next_step", False))
    assert all(can_ask is False for _name, can_ask in shapes[closed_at:])  # 印を立てた後は、全部「聞けない」


def test_a_question_cannot_slip_through_after_the_limit_even_if_the_llm_insists(worlds):
    """聞けない形の答えに「聞くこと」を入れても、欄が無いので読まれない（目的も条件も無い答えは使えない）。"""
    human = FakeHuman(ai_answers=[(AiAnswer(choice=1),)] * 3)
    brain = Brain(respond={"next_step": always_asking_next_step})
    w = worlds(brain=brain, human=human, scripts=SCRIPTS)
    outcome = w.run()
    assert len(human.ai_sets) == 3  # 聞けなくなった後は、LLM が聞き続けても人には聞かない
    assert outcome.exit_code != 0 and not outcome.ai_questions  # 先へ進めず止まる。でも「答えを待っていた問い」ではない


# --- 問いが決まりに外れた ---


def test_questions_that_break_the_rules_are_thrown_away_and_the_part_is_called_again_without_asking(worlds):
    bad = asking_intake({"text": "選択肢が1つ", "choices": ["A"], "recommended": None})
    human = FakeHuman()
    shapes: list[bool] = []

    def intake(prompt: str) -> dict:
        can_ask = '"questions"' in prompt
        shapes.append(can_ask)
        if can_ask:
            return bad
        return {"purpose": "502 の原因を調べる", "conditions": ["502 の原因が分かる"], "kind": "investigate"}

    brain = Brain(plans=[plan("df -h"), sufficient(1)], respond={"intake": intake})
    w = worlds(brain=brain, human=human, scripts=SCRIPTS)
    outcome = w.run()
    assert shapes == [True, False]  # 聞けない形でやり直した
    assert human.ai_sets == []  # 人には聞いていない
    assert outcome.exit_code == 0 and outcome.report is not None
    assert any(text.startswith("聞けなかった点：") for text in outcome.report.unknowns)
    skipped = w.of("ai_question_skipped")
    assert len(skipped) == 1 and skipped[0]["reason"] == "invalid"


def test_a_discarded_round_does_not_use_up_one_of_the_three_questions(worlds):
    """決まりに外れた問いは、聞いた回数に数えない（その後も3回は聞ける）。"""
    bad = {"sufficient": False, "condition_numbers": [], "commands": [], "send_together": False, "leave": False, "questions": [{"text": "", "choices": ["A", "B"], "recommended": None}]}
    human = FakeHuman(ai_answers=[(AiAnswer(choice=1),)])
    calls = {"n": 0}

    def next_step(prompt: str) -> dict:
        calls["n"] += 1
        if '"questions"' not in prompt:
            return sufficient(1) if "確認した" in blocks_of(prompt)["調査メモ"] else plan("df -h")
        if calls["n"] == 1:
            return bad  # 1回目：決まりに外れた問い
        if "利用者の答え" not in blocks_of(prompt):
            return always_asking_next_step(prompt)  # 良い問い
        return sufficient(1) if "確認した" in blocks_of(prompt)["調査メモ"] else plan("df -h")

    brain = Brain(respond={"next_step": next_step})
    w = worlds(brain=brain, human=human, scripts=SCRIPTS)
    w.run()
    assert len(human.ai_sets) == 1 and human.ai_sets[0].number == 1  # 捨てた回は数えていない


# --- 人がいない ---


def test_with_no_human_before_the_investigation_it_stops_with_3_and_a_code_report_and_sends_nothing_to_the_device(worlds):
    brain = Brain(respond={"intake": intake_by_answer()})
    w = worlds(brain=brain, human=NoHuman(), scripts=SCRIPTS)
    outcome = w.run()
    assert outcome.exit_code == flow.EXIT_NEEDS_HUMAN == 3 and outcome.stop_reason == flow.STOP_AI_QUESTION == "ai_question"
    assert outcome.end_kind == flow.END_NEEDS_HUMAN
    assert sent_commands(w.device) == []  # 機器へは何も送っていない（基本情報も）
    assert outcome.report is not None and outcome.report.made_by == "code"
    assert any("答えを得られなかったため調べていません" in text for text in outcome.report.unknowns)
    assert [q.text for q in outcome.ai_questions] == [INTAKE_QUESTION["text"]] and outcome.ai_question_phase == ASK_BEFORE
    assert outcome.ai_questions[0].choices == ("今朝", "昨晩", "先週")
    assert brain.parts() == ["intake"]  # 報告も作らない（LLM はこの1回だけ）


def test_with_no_human_midway_it_stops_with_3_and_a_report_and_the_question_is_in_the_result(worlds):
    brain = Brain(respond={"next_step": next_step_by_answer})
    w = worlds(brain=brain, human=NoHuman(), scripts=SCRIPTS)
    outcome = w.run()
    assert outcome.exit_code == 3 and outcome.stop_reason == "ai_question"
    assert [q.text for q in outcome.ai_questions] == [NEXT_QUESTION["text"]] and outcome.ai_question_phase == ASK_DURING
    assert outcome.report is not None and any("答えを得られなかった" in text for text in outcome.report.unknowns)
    assert "report" in brain.parts()
    assert sent_commands(w.device)[:2] == ["hostname", "uname -a"]  # 基本情報までは調べた


def test_an_unreadable_answer_is_treated_as_no_answer(worlds):
    for bad in ([(AiAnswer(choice=9),)], [(AiAnswer(choice=1), AiAnswer(choice=1))], [(AiAnswer(other="改行\nあり"),)], [(AiAnswer(other="あ" * 501),)]):
        human = FakeHuman(ai_answers=list(bad))
        w = worlds(brain=Brain(respond={"intake": intake_by_answer()}), human=human, scripts=SCRIPTS)
        outcome = w.run()
        assert outcome.exit_code == 3 and outcome.stop_reason == "ai_question", bad  # 範囲の外の番号・数が合わない・制御文字・長すぎ


def test_a_human_port_that_raises_is_treated_as_no_answer(worlds):
    class Boom(FakeHuman):
        def ask_ai_questions(self, question):
            raise RuntimeError("壊れた口")

    w = worlds(brain=Brain(respond={"intake": intake_by_answer()}), human=Boom(), scripts=SCRIPTS)
    outcome = w.run()
    assert outcome.exit_code == 3 and outcome.stop_reason == "ai_question"


# --- 中止・待つ時間 ---


class Flag:
    def __init__(self) -> None:
        self.value = False

    def __call__(self) -> bool:
        return self.value


def test_stopping_while_waiting_for_the_answer_sends_nothing_more_and_ends_with_130(worlds):
    flag = Flag()
    human = FakeHuman(ai_answers=[(AiAnswer(choice=1),)], on_ai_question=lambda question: setattr(flag, "value", True))
    brain = Brain(respond={"intake": intake_by_answer()})
    w = worlds(brain=brain, human=human, scripts=SCRIPTS)
    outcome = w.run(should_stop=flag)
    assert outcome.exit_code == flow.EXIT_INTERRUPTED == 130 and outcome.report is None
    assert brain.parts() == ["intake"]  # 答えの後に LLM へは何も送らない
    assert sent_commands(w.device) == []
    finished = w.of("task_finished")
    assert finished[-1]["exit_code"] == 130
    assert w.of("human_answered") == []  # 答えとして記録しない


def test_the_time_spent_waiting_for_the_answer_does_not_count_toward_any_limit(worlds):
    human = FakeHuman(ai_answers=[(AiAnswer(choice=2),)])
    brain = Brain(plans=[plan("df -h"), sufficient(1)], respond={"intake": intake_by_answer()})
    w = worlds(brain=brain, human=human, scripts=SCRIPTS)
    human.on_ai_question = lambda question: w.clock_value.__setitem__(0, w.clock_value[0] + 2 * 3600)  # 人が2時間考えた
    outcome = w.run()
    assert outcome.exit_code == 0 and outcome.waited_seconds == 0  # 待った時間として数えない
    assert outcome.report is not None and outcome.report.made_by == "llm"


# --- 作業記録 ---


def test_the_task_record_has_the_asked_the_answered_and_the_skipped(worlds):
    human = FakeHuman(ai_answers=[(AiAnswer(choice=2),), (AiAnswer(other="メモリです"),)])
    questions = {"n": 0}

    def next_step(prompt: str) -> dict:
        sources = blocks_of(prompt)
        if "メモリです" not in sources.get("利用者の答え", "") and '"questions"' in prompt:
            return always_asking_next_step(prompt)
        return sufficient(1) if "確認した" in sources["調査メモ"] else plan("free -m")

    brain = Brain(respond={"intake": intake_by_answer(), "next_step": next_step})
    w = worlds(brain=brain, human=human, scripts=SCRIPTS)
    w.run()
    asked = [row for row in w.of("human_asked") if row.get("question") == "ai_question"]
    answered = [row for row in w.of("human_answered") if row.get("question") == "ai_question"]
    assert [row["phase"] for row in asked] == ["before", "during"] and [row["number"] for row in asked] == [1, 2]
    assert asked[0]["questions"] == [{"text": INTAKE_QUESTION["text"], "choices": ["今朝", "昨晩", "先週"], "recommended": 2}]
    assert answered[0]["answers"] == [{"choice": 2}] and answered[0]["answer"] == "answered"
    assert answered[1]["answers"] == [{"other": "メモリです"}]


def test_the_record_with_a_question_left_unanswered_is_read_back_as_an_unfinished_task(worlds):
    """答えを待ったまま切れた記録（human_asked だけで終わっている）は、今までどおり「終わっていない作業」として読み直せる。"""
    w = worlds(brain=Brain(), scripts=SCRIPTS)
    w.task.append("request_received", {"ask": "調べて", "device": "core1", "profile_id": "default", "profile": "偽"})
    w.task.append("human_asked", {"question": "ai_question", "phase": "before", "number": 1, "questions": [{"text": "どちら？", "choices": ["A", "B"], "recommended": None}]})
    unfinished = find_unfinished(w.root / "data")
    assert [item.task_id for item in unfinished] == [w.task.task_id] and unfinished[0].ask == "調べて"


def test_a_no_human_stop_records_the_question_and_the_no_answer(worlds):
    w = worlds(brain=Brain(respond={"intake": intake_by_answer()}), human=NoHuman(), scripts=SCRIPTS)
    w.run()
    assert [row["phase"] for row in w.of("human_asked")] == ["before"]
    assert w.of("human_answered")[0]["answer"] == "none" and w.of("human_answered")[0]["answers"] == []
    assert w.of("flow_stopped")[-1]["reason"] == "ai_question"
