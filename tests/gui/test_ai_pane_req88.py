"""REQ-88：AI の欄が画面へ渡す、利用者が打った依頼の文（会話の吹き出しの、利用者の側）の全角の空白は、そのまま出る。

- ``ai_started`` の依頼の文・前の会話を開いたときの各回の依頼の文：全角の空白（U+3000）はそのまま。幅のない空白・向きを変える文字は ``\\uNNNN`` に直る
- 流れに渡す依頼の文（pane が持つ文・LLM へ送る文）は、全角の空白のまま（置き換えない）
- 同じ作業の答えの行（LLM から来た文）・進み具合の欄の依頼の文は、今までどおり ``\\u3000`` に直る

偽の端末（機器）＋偽の LLM だけを使う。値はすべて架空。
"""

from __future__ import annotations

import pytest

from commandpilot.gui.ai_pane import AiPanes
from commandpilot.settings.paths import audit_log_path
from tests.flows.investigate_support import Brain, plan, sufficient
from tests.gui.ai_support import make_ai_rig
from tests.gui.test_ai_pane_req86 import new_device

FULL_WIDTH = "\u3000"
BACKSLASH = chr(92)
ASK = "ログを調べて" + FULL_WIDTH + "nginx の" + FULL_WIDTH + FULL_WIDTH + "エラーを探して"


@pytest.fixture
def rigs(tmp_path):
    made = []

    def make(**kw):
        rig = make_ai_rig(tmp_path / f"r{len(made)}", **kw)
        made.append(rig)
        return rig

    yield make
    for rig in made:
        rig.close()


def test_ai_started_shows_the_ask_with_the_full_width_space_as_it_is(rigs):
    rig = rigs(brain=Brain(plans=[plan("ls /var/log"), sufficient()]))
    _device, target, _log = new_device(rig, {"ls /var/log": {"output": "nginx\r\n"}})
    assert rig.panes.start(target, ASK)["ok"]
    rig.events.wait("ai_finished", count=1)
    started = rig.events.of("ai_started")[0]
    assert started["ask"] == ASK and FULL_WIDTH in started["ask"]
    assert rig.panes.pane(1).ask_text == ASK  # 流れに渡す文は、全角の空白のまま


def test_zero_width_and_direction_characters_in_the_ask_are_escaped_while_the_full_width_space_stays(rigs):
    ask = "調べて" + FULL_WIDTH + "a\u200bb\u202ec"
    rig = rigs(brain=Brain(plans=[sufficient()]))
    _device, target, _log = new_device(rig)
    assert rig.panes.start(target, ask)["ok"]
    rig.events.wait("ai_finished", count=1)
    started = rig.events.of("ai_started")[0]
    assert started["ask"] == "調べて" + FULL_WIDTH + "a" + BACKSLASH + "u200bb" + BACKSLASH + "u202ec"
    assert rig.panes.pane(1).ask_text == ask


def test_the_ask_given_to_the_flow_and_the_record_keep_the_full_width_space(rigs):
    import json

    rig = rigs(brain=Brain(plans=[sufficient()]))
    _device, target, _log = new_device(rig)
    started = rig.panes.start(target, ASK)
    rig.events.wait("ai_finished", count=1)
    (file,) = rig.task_files()
    rows = [json.loads(line) for line in file.read_text("utf-8").splitlines()]
    request = [row for row in rows if row["type"] == "request_received"][0]
    assert started["ok"] and ASK in json.dumps(request, ensure_ascii=False)  # 作業記録・LLM へ送る依頼の文は置き換えない
    assert any(ASK in content for _part, sources in rig.brain.calls for content in sources.values())


def test_an_opened_previous_conversation_shows_each_ask_with_the_full_width_space_as_it_is(rigs):
    rig = rigs(brain=Brain(plans=[sufficient()]))
    _device, target, _log = new_device(rig)
    assert rig.panes.start(target, ASK)["ok"]
    rig.events.wait("ai_finished", count=1)
    conversation_id = rig.events.of("ai_started")[0]["conversation_id"]
    again = AiPanes(rig.events, rig.locations, audit_log_path(rig.locations), rig.hooks)
    opened = again.open_conversation(target, conversation_id)
    assert opened["ok"]
    (turn,) = opened["turns"]
    assert turn["ask"] == ASK
    again.cancel_all()


def test_the_lines_that_came_from_the_llm_still_turn_the_full_width_space_into_an_escape(rigs, monkeypatch):
    from commandpilot.gui import ai_pane

    # 答えの数行は、LLM が作った報告の文から作る。そこに全角の空白が入ったときも、今までどおり直る（利用者の文の決まりを使わない）
    monkeypatch.setattr(ai_pane.conv, "answer_lines", lambda *args, **kw: ["原因" + FULL_WIDTH + "は app の停止"])
    rig = rigs(brain=Brain(plans=[sufficient(1, 2)]))
    _device, target, _log = new_device(rig)
    assert rig.panes.start(target, "調べて" + FULL_WIDTH + "ください")["ok"]
    rig.events.wait("ai_finished", count=1)
    started, finished = rig.events.of("ai_started")[0], rig.events.of("ai_finished")[0]
    assert started["ask"] == "調べて" + FULL_WIDTH + "ください"  # 利用者の文は、そのまま
    assert finished["answer_lines"] == ["原因" + BACKSLASH + "u3000は app の停止"]  # LLM から来た文は、今までどおり直る
