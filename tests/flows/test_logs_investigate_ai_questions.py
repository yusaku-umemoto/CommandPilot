"""ログだけの調査の流れの AI の質問（REQ-73。ADR-0038。flows/logs_investigate.py）。偽の LLM・偽の関所・架空のログだけを使う。

- 人がいれば、依頼の整理が聞き、答えでやり直す（調べる前の1か所だけ。次の一手は無い）
- 人がいなければ（NoHuman）、ログは読まず 3（理由 ai_question）で止め、コードが報告を作り、結果に問いが入る
- 聞けるのは3回まで（超えた4回目は聞かずに進み、報告に「聞けなかった点」）。決まりに外れた問いは聞けない形でやり直す
- 答えは報告の作成にも渡る。答えを待つ間に中止したら、何も送らず 130
"""

from __future__ import annotations

from pathlib import Path

from commandpilot.flows import logs_investigate as flow
from commandpilot.flows.human import ASK_BEFORE, AiAnswer, NoHuman
from tests.flows.helpers import FakeHuman, blocks_of, brain, dump, part_of, read_records
from tests.flows.test_logs_investigate import run, run_with

QUESTION = {"text": "どの時間帯のログを見ますか？", "choices": ["9時台", "10時台"], "recommended": 1}


def asking(*questions: dict) -> dict:
    return {"purpose": "", "conditions": [], "kind": "investigate", "questions": list(questions or [QUESTION])}


def asks_until_answered(prompt: str) -> str:
    """答えが無ければ聞き、答えがあれば完了の条件に答えを入れる。それ以外の部品は、いつもの偽の頭。"""
    if part_of(prompt) != "intake":
        return brain(prompt)
    sources = blocks_of(prompt)
    if "利用者の答え" in sources:
        answer = [line for line in sources["利用者の答え"].splitlines() if line.startswith("答え")][-1].split("：", 1)[1]
        return dump({"purpose": "502 の原因を調べる", "conditions": [f"{answer}の 502 の原因が分かる"], "kind": "investigate", "questions": []})
    return dump(asking())


def parts_of(client) -> list[str]:
    return [part_of(prompt) for prompt in client.prompts]


def test_with_a_human_the_intake_asks_and_is_redone_with_the_answer(tmp_path: Path):
    human = FakeHuman(ai_answers=[(AiAnswer(choice=2),)])
    outcome, client, _ = run(tmp_path, respond=asks_until_answered, human=human)
    assert outcome.exit_code == 0 and outcome.report is not None and outcome.report.made_by == "llm"
    assert parts_of(client).count("intake") == 2
    assert [c.text for c in outcome.report.criteria_results] == ["10時台の 502 の原因が分かる"] * 1 + [c.text for c in outcome.report.criteria_results][1:]
    assert human.ai_sets[0].phase == ASK_BEFORE and human.ai_sets[0].questions[0].text == QUESTION["text"]
    report_prompt = [prompt for prompt in client.prompts if part_of(prompt) == "report"][0]
    assert "答え：10時台" in blocks_of(report_prompt)["利用者の答え"]  # 答えは報告の作成にも渡る
    kinds = [row["type"] for row in read_records(tmp_path)]
    assert kinds.count("human_asked") == 1 and kinds.count("human_answered") == 1


def test_with_no_human_it_stops_with_3_before_reading_any_log_and_the_question_is_in_the_result(tmp_path: Path):
    outcome, client, _ = run(tmp_path, respond=asks_until_answered, human=NoHuman())
    assert outcome.exit_code == flow.EXIT_NEEDS_HUMAN == 3 and outcome.reason == flow.REASON_AI_QUESTION == "ai_question"
    assert outcome.report is not None and outcome.report.made_by == "code"
    assert parts_of(client) == ["intake"]  # ログは読まない・報告も LLM に頼まない
    assert [q.text for q in outcome.ai_questions] == [QUESTION["text"]] and outcome.ai_questions[0].choices == ("9時台", "10時台")
    assert any("答えを得られなかったため" in text for text in outcome.report.unknowns)
    rows = read_records(tmp_path)
    assert [row["type"] for row in rows].count("human_asked") == 1 and rows[-1]["stop_reason"] == "ai_question"


def test_the_default_human_is_no_human_so_asking_without_a_human_also_stops(tmp_path: Path):
    outcome, _client, _ = run(tmp_path, respond=asks_until_answered)  # human=None
    assert outcome.exit_code == 3 and outcome.ai_questions


def test_the_fourth_question_is_not_asked_and_the_report_says_so(tmp_path: Path):
    human = FakeHuman(ai_answers=[(AiAnswer(choice=1),)] * 3)

    def always(prompt: str) -> str:
        if part_of(prompt) != "intake":
            return brain(prompt)
        if '"questions"' in prompt:  # 聞ける形のときだけ聞く
            return dump(asking())
        return dump({"purpose": "502 の原因を調べる", "conditions": ["502 の原因が分かる"], "kind": "investigate"})

    outcome, client, _ = run(tmp_path, respond=always, human=human)
    assert len(human.ai_sets) == 3 and outcome.exit_code == 0 and outcome.report is not None
    assert any(text.startswith("聞けなかった点：") and QUESTION["text"] in text for text in outcome.report.unknowns)
    assert [row["reason"] for row in read_records(tmp_path) if row["type"] == "ai_question_skipped"] == ["limit"]


def test_questions_that_break_the_rules_are_thrown_away_and_the_intake_is_called_again_without_asking(tmp_path: Path):
    bad = asking({"text": "", "choices": ["A", "B"], "recommended": None})
    shapes: list[bool] = []

    def respond(prompt: str) -> str:
        if part_of(prompt) != "intake":
            return brain(prompt)
        shapes.append('"questions"' in prompt)
        if shapes[-1]:
            return dump(bad)
        return dump({"purpose": "502 の原因を調べる", "conditions": ["502 の原因が分かる"], "kind": "investigate"})

    human = FakeHuman()
    outcome, _client, _ = run(tmp_path, respond=respond, human=human)
    assert shapes == [True, False] and human.ai_sets == [] and outcome.exit_code == 0
    assert outcome.report is not None and any(text.startswith("聞けなかった点：") for text in outcome.report.unknowns)


def test_stopping_while_waiting_sends_nothing_more_and_ends_with_130(tmp_path: Path):
    stopped = {"value": False}
    human = FakeHuman(ai_answers=[(AiAnswer(choice=1),)], on_ai_question=lambda question: stopped.__setitem__("value", True))
    outcome, client, _ = run_with(tmp_path, respond=asks_until_answered, human=human, should_stop=lambda: stopped["value"])
    assert outcome.exit_code == flow.EXIT_INTERRUPTED == 130 and outcome.report is None
    assert parts_of(client) == ["intake"]  # 答えの後に LLM へは何も送らない


def test_an_unreadable_answer_is_no_answer_and_stops_with_3(tmp_path: Path):
    human = FakeHuman(ai_answers=[(AiAnswer(choice=7),)])
    outcome, _client, _ = run(tmp_path, respond=asks_until_answered, human=human)
    assert outcome.exit_code == 3 and outcome.reason == "ai_question"
