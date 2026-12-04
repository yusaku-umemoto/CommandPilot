"""AI の欄（gui/ai_pane.py）の AI の質問（REQ-73。ADR-0038）：偽の端末・偽の LLM・偽の画面への知らせ（画面は開かない）。値は架空。

見る：問いが画面の知らせ（ai_ask）で出る・画面の答えで依頼の整理がやり直される・進み具合に「AI が質問しました」「答え：…」が出て手の一覧には混ざらない・
報告のテキストにも出る（壊れない）・中止すると何も送らず止まる。
"""

from __future__ import annotations

import pytest

from tests.flows.helpers import blocks_of
from tests.flows.investigate_support import Brain, plan, sufficient
from tests.gui.ai_support import make_ai_rig

ASK = "web01 の nginx が 502 を返す原因を調べてください"
QUESTION = {"text": "どの時間帯のログを見ますか？", "choices": ["今朝", "昨晩"], "recommended": 2}


def intake(prompt: str) -> dict:
    sources = blocks_of(prompt)
    if "利用者の答え" in sources:
        return {"purpose": "502 の原因を調べる", "conditions": ["昨晩の 502 の原因が分かる"], "kind": "investigate", "questions": []}
    return {"purpose": "", "conditions": [], "kind": "investigate", "questions": [QUESTION]}


@pytest.fixture
def rig(tmp_path):
    made = make_ai_rig(tmp_path, brain=Brain(plans=[plan("ls /var/log"), sufficient()], respond={"intake": intake}))
    yield made
    made.close()


def start(rig):
    device, target = rig.new_device({"ls /var/log": {"output": "nginx\r\n"}})
    assert rig.panes.start(target, ASK, None)["ok"]
    return device


def test_the_question_is_shown_answered_from_the_screen_and_the_intake_is_redone(rig):
    device = start(rig)
    ask = rig.events.wait("ai_ask", gen=1)[0]
    assert ask["kind"] == "ai_question" and ask["questions"] == [{"text": QUESTION["text"], "choices": ["今朝", "昨晩"], "recommended": 2}]
    assert rig.panes.answer(1, ask["id"], "approve", None)["ok"] is False  # 文字の答えは AI の質問には通らない
    assert rig.panes.answer(1, ask["id"], [{"choice": 2}]) == {"ok": True}
    finished = rig.events.wait("ai_finished", gen=1)[0]
    assert finished["outcome"]["exit_code"] == 0
    assert [part for part, _ in rig.brain.calls].count("intake") == 2
    assert "昨晩の 502 の原因が分かる" in finished["report_text"]
    assert any(line.startswith("hostname") for line in [row.split(" ;")[0] for row in device.link.lines])


def test_the_progress_has_the_asked_and_the_answer_and_they_are_not_mixed_into_the_steps(rig):
    start(rig)
    ask = rig.events.wait("ai_ask", gen=1)[0]
    assert rig.panes.answer(1, ask["id"], [{"other": "先々週の火曜日"}]) == {"ok": True}
    finished = rig.events.wait("ai_finished", gen=1)[0]
    notes = [e for e in rig.events.of("ai_progress") if e.get("kind") == "ai_question"]
    assert [e["state"] for e in notes] == ["asked", "answered"]
    assert notes[0]["text"] == f"AI が質問しました：{QUESTION['text']}" and notes[1]["text"] == "答え：（その他）先々週の火曜日"
    steps = [e for e in rig.events.of("ai_progress") if e["section"] == "progress" and e.get("kind") not in ("substituted", "ai_question")]
    assert steps and all("number" in e for e in steps)  # 手の一覧には混ざらない
    assert "AI が質問しました" in finished["report_text"] and "答え：（その他）先々週の火曜日" in finished["report_text"]  # 報告のテキストにも出る


def test_stopping_while_the_question_waits_sends_nothing_more(rig):
    start(rig)
    rig.events.wait("ai_ask", gen=1)
    assert rig.panes.stop(1)["ok"]
    finished = rig.events.wait("ai_finished", gen=1)[0]
    assert finished["outcome"]["exit_code"] == 130 and finished["outcome"]["report"] is None
    assert [part for part, _ in rig.brain.calls] == ["intake"]  # 答えの後に LLM へは何も送らない
    assert any(e["type"] == "ai_ask_close" for e in rig.events.items)
