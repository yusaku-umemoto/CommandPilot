"""REQ-83：AI の番に押したキーを捨てたときの知らせの文と、報告の［端末に入れる］の口（ai_insert_command）。

機器は偽の端末、LLM は偽の接続、画面は偽の「画面への知らせ」だけを使う。値はすべて架空。
"""

from __future__ import annotations

import pytest

from commandpilot.gui.ai_pane import AiPane
from tests.flows.investigate_support import Brain, plan, sufficient
from tests.flows.test_investigate_req83 import INSERT_COMMAND, change_intake, squid_report
from tests.gui.helpers import wait_for
from tests.gui.test_bridge_ai import World, pending_approval, world  # noqa: F401  （world は試験の部品）

MANUAL_BUTTON = "［手動で操作］"


def dropped(w: World) -> list[dict]:
    return [event for event in w.events("notice") if event["code"] == "input_dropped"]


# ---- キーを捨てたときの知らせ ----


def test_a_key_dropped_in_the_ai_turn_says_it_was_not_sent_and_where_the_manual_button_is(world):
    w = world()
    gen = w.connect()
    w.device_of(gen).session.begin_ai_turn()
    w.api.send_input(gen, "\r")
    assert wait_for(lambda: dropped(w))
    message = dropped(w)[0]["message"]
    assert message.startswith("AI が操作中なので、キー入力は送っていません")
    assert f"自分で打つときは{MANUAL_BUTTON}を押してください" in message
    assert "文字を破棄" not in message and "AI がコマンドを実行中です" not in message
    assert dropped(w)[0]["level"] == "warning"
    assert w.device_of(gen).link.sent_bytes == b""


def test_the_manual_button_name_is_the_one_on_the_screen():
    from pathlib import Path

    html = (Path(__file__).resolve().parents[2] / "src" / "commandpilot" / "gui" / "static" / "index.html").read_text("utf-8")
    assert 'id="ai-manual"' in html and "手動で操作</button>" in html


def test_a_drop_during_an_approval_wait_also_says_where_to_answer(world):
    w = world(brain=Brain(plans=[plan("systemctl restart nginx"), sufficient()]))
    gen = w.connect()
    assert w.api.ai_start(gen, "調べて")["ok"]
    pending_approval(w, gen)  # 承認の待ちの間は、AI が番を持っている
    w.api.send_input(gen, "\r")
    assert wait_for(lambda: dropped(w))
    message = dropped(w)[0]["message"]
    assert "AI が操作中なので、キー入力は送っていません" in message and MANUAL_BUTTON in message
    assert message.endswith("AI の欄で承認を待っています")


def test_a_drop_while_a_question_waits_says_where_to_answer(world, monkeypatch):
    w = world(brain=Brain(plans=[sufficient()]))
    gen = w.connect()
    assert w.api.ai_start(gen, "調べて")["ok"]
    w.wait_event("ai_finished")
    monkeypatch.setattr(AiPane, "attention", property(lambda self: "question"))
    w.device_of(gen).session.begin_ai_turn()
    w.api.send_input(gen, "x")
    assert wait_for(lambda: dropped(w))
    assert dropped(w)[0]["message"].endswith("AI の欄で答えを待っています")


def test_a_drop_with_a_stopped_mark_says_so(world, monkeypatch):
    w = world(brain=Brain(plans=[sufficient()]))
    gen = w.connect()
    assert w.api.ai_start(gen, "調べて")["ok"]
    w.wait_event("ai_finished")
    monkeypatch.setattr(AiPane, "attention", property(lambda self: "stopped"))
    w.device_of(gen).session.begin_ai_turn()
    w.api.send_input(gen, "x")
    assert wait_for(lambda: dropped(w))
    assert dropped(w)[0]["message"].endswith("AI の欄に止まった通知があります")


# ---- ［端末に入れる］の口 ----


def change_world(world):
    brain = Brain(
        plans=[plan("df -h"), sufficient(1, 2, 3)], intake_kind="change", judge={"df -h": "read"},
        respond={"intake": change_intake, "report": squid_report},
    )
    w = world(brain=brain)
    gen = w.connect()
    assert w.api.ai_start(gen, "squid をインストールして")["ok"]
    finished = w.wait_event("ai_finished")[0]
    return w, gen, finished


def typed(w: World, gen: int) -> bytes:
    return w.device_of(gen).link.sent_bytes


def test_the_finished_change_report_carries_the_commands_for_the_button(world):
    w, gen, finished = change_world(world)
    layout = finished["outcome"]["report"]["layout"]
    assert layout["is_change"] is True and layout["commands"] == [INSERT_COMMAND] and layout["heads"]["next"] == "次にできること"
    assert w.api._ai.pane(gen).insertable == (INSERT_COMMAND,)


def test_insert_puts_only_the_characters_into_the_terminal_and_never_sends_enter(world):
    w, gen, _ = change_world(world)
    before = typed(w, gen)
    assert w.api.ai_insert_command(gen, INSERT_COMMAND) == {"ok": True}
    assert wait_for(lambda: typed(w, gen).endswith(INSERT_COMMAND.encode()))
    sent = typed(w, gen)[len(before):]
    assert sent == INSERT_COMMAND.encode() and b"\r" not in sent and b"\n" not in sent
    assert INSERT_COMMAND not in [line.split(" ;")[0] for line in w.device_of(gen).link.lines]  # 機器が受け取った「行」には無い（Enter が無い）


def test_insert_refuses_text_that_is_not_in_the_list_and_sends_nothing(world):
    w, gen, _ = change_world(world)
    before = typed(w, gen)
    for text in ("rm -rf /", INSERT_COMMAND + " ", "sudo apt-get install squid\r", "", "sudo apt-get install squid\nls"):
        result = w.api.ai_insert_command(gen, text)
        assert result["ok"] is False and result["code"] in ("not_listed", "bad_text"), text
    assert typed(w, gen) == before


def test_insert_refuses_a_listed_text_with_a_newline_or_a_control_character(world):
    w, gen, _ = change_world(world)
    pane = w.api._ai.pane(gen)
    before = typed(w, gen)
    for bad in ("ls\rrm", "ls\nrm", "ls\x03", "ls\x1b[A", "ls rm", "ls\x85rm"):
        pane.insertable = (bad,)
        result = w.api.ai_insert_command(gen, bad)
        assert result["ok"] is False and result["code"] == "bad_text", repr(bad)
    assert typed(w, gen) == before


def test_insert_is_refused_while_it_is_the_ai_turn(world):
    w, gen, _ = change_world(world)
    before = typed(w, gen)
    w.device_of(gen).session.begin_ai_turn()
    result = w.api.ai_insert_command(gen, INSERT_COMMAND)
    assert result["ok"] is False and result["code"] == "ai_turn"
    assert typed(w, gen) == before


def test_insert_is_refused_while_the_investigation_runs(world):
    w, gen, _ = change_world(world)
    before = typed(w, gen)
    pane = w.api._ai.pane(gen)
    pane.running = True
    try:
        result = w.api.ai_insert_command(gen, INSERT_COMMAND)
    finally:
        pane.running = False
    assert result["ok"] is False and result["code"] == "running"
    assert typed(w, gen) == before


def test_insert_is_refused_while_an_approval_or_a_question_waits(world, monkeypatch):
    w, gen, _ = change_world(world)
    before = typed(w, gen)
    monkeypatch.setattr(AiPane, "waiting_for_human", property(lambda self: True))
    result = w.api.ai_insert_command(gen, INSERT_COMMAND)
    assert result["ok"] is False and result["code"] == "waiting"
    assert typed(w, gen) == before


def test_insert_is_refused_for_an_unknown_tab_and_bad_arguments(world):
    w, gen, _ = change_world(world)
    assert w.api.ai_insert_command(999, INSERT_COMMAND)["code"] == "not_connected"
    assert w.api.ai_insert_command(True, INSERT_COMMAND)["ok"] is False  # type: ignore[arg-type]
    assert w.api.ai_insert_command(gen, None)["ok"] is False  # type: ignore[arg-type]
    assert w.api.ai_insert_command(gen, 5)["ok"] is False  # type: ignore[arg-type]


def test_the_list_is_cleared_when_a_new_investigation_starts(world, monkeypatch):
    w, gen, _ = change_world(world)
    pane = w.api._ai.pane(gen)
    assert pane.insertable == (INSERT_COMMAND,)
    monkeypatch.setattr(AiPane, "_run", lambda self, *args, **kwargs: None)  # 始める処理だけを動かし、流れは動かさない
    assert w.api.ai_start(gen, "もう一度調べて")["ok"]
    assert pane.insertable == ()
    assert w.api.ai_insert_command(gen, INSERT_COMMAND)["code"] == "not_listed"


def test_an_investigation_report_has_no_commands_for_the_button(world):
    w = world(brain=Brain(plans=[sufficient()]))
    gen = w.connect()
    assert w.api.ai_start(gen, "調べて")["ok"]
    finished = w.wait_event("ai_finished")[0]
    assert finished["outcome"]["report"]["layout"]["commands"] == []
    assert w.api._ai.pane(gen).insertable == ()
    assert w.api.ai_insert_command(gen, "ls")["code"] == "not_listed"


def test_the_door_takes_no_approval_argument():
    import inspect

    from commandpilot.gui.bridge import Api

    names = list(inspect.signature(Api.ai_insert_command).parameters)
    assert names == ["self", "gen", "text"]


@pytest.mark.parametrize("text", [INSERT_COMMAND])
def test_the_ai_view_report_text_uses_the_new_heading(world, text):
    w, gen, finished = change_world(world)
    assert "【次にできること】" in finished["report_text"] and text in finished["report_text"]
    assert "調査メモ" not in finished["report_text"].split("【ステータス】")[0].split("【レポート】")[-1]
