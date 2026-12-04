"""［手動で操作］→［AI に戻す］の後に、人の答えが要る問いが来ても、問いが画面に出て、答えられる（REQ-86。ADR-0042 決定4。gui/ai_pane.py・gui/ai_asker.py）。

［手動で操作］は、待っている問いを取り消す。それで「以後の問いは聞かずに止める」状態を立てるが、［AI に戻す］で元に戻す。
本物の聞く部品（``AiAsker``）を通す（画面は開かない。偽の端末・偽の LLM。値は架空）：

- 戻した後に承認が要るコマンドが来ると、承認の問いが出て、承認すると送られる（承認モードが手動でも）
- 承認の問いが出ている間に［手動で操作］→［AI に戻す］としても、次のコマンドの承認の問いが出る（取り消した問いは使い回さない）
- AI の質問・続けるかの問いが出ている間に［手動で操作］→［AI に戻す］としたら、同じ問いがもう一度出る
- 人の番のまま中止すると、作業は終わり、問いは出ない
"""

from __future__ import annotations

import pytest

from commandpilot.gui import ai_pane
from commandpilot.settings.config import ApprovalStage
from tests.flows.helpers import blocks_of
from tests.flows.investigate_support import Brain, plan, sufficient
from tests.gui.ai_support import make_ai_rig
from tests.safety.gate.fake_device import signal
from tests.terminal.fakes import wait_until

ASK = "web01 の nginx が 502 を返す原因を調べてください"
QUESTION = {"text": "どの時間帯のログを見ますか？", "choices": ["今朝", "昨晩"], "recommended": 2}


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


def sent(device) -> list[str]:
    from tests.flows.investigate_support import sent_commands

    return sent_commands(device)


def press_during_sending(rig, device, command: str) -> None:
    """コマンドを送っている途中に［手動で操作］が押された形にする（結果を受け取ってから人の番になる）。"""
    behavior = device.behaviors[command]
    original = behavior.output

    def in_flight(dev, line, marker):  # noqa: ANN001
        rig.panes.manual(1)
        dev.say(line + "\r\n" + original + signal(marker, 0) + dev.prompt)

    behavior.handler = in_flight


def resume_when_human_turn(rig, count: int = 1) -> None:
    rig.events.wait("ai_human_turn", count=count)
    assert wait_until(lambda: rig.panes.pane(1).human_waiting, 10)
    assert rig.panes.resume(1) == {"ok": True}


def approvals_after(rig, seen: int) -> list[dict]:
    """これまでに出た問いのうち、``seen`` 個より後のもの。"""
    assert wait_until(lambda: len(rig.events.of("ai_ask")) > seen, 10), rig.events.types()
    return rig.events.of("ai_ask")[seen:]


def test_after_returning_to_ai_a_command_that_needs_approval_shows_the_question_and_is_sent_when_approved(rigs):
    rig = rigs(brain=Brain(plans=[plan("ls /var/log"), plan("systemctl restart nginx"), sufficient()]))
    device, target = rig.new_device({"ls /var/log": {"output": "nginx\r\n"}, "systemctl restart nginx": {"output": ""}})
    press_during_sending(rig, device, "ls /var/log")
    assert rig.panes.start(target, ASK)["ok"]
    resume_when_human_turn(rig)
    (ask,) = approvals_after(rig, 0)[:1]
    assert ask["kind"] == "approval" and ask["commands"] == ["systemctl restart nginx"]  # 窓が出た（聞かずに止めない）
    assert "systemctl restart nginx" not in sent(device)  # 答えるまで送らない
    assert rig.panes.answer(1, ask["id"], "approve", ask["binding_hash"]) == {"ok": True}
    finished = rig.events.wait("ai_finished")[0]
    assert finished["outcome"]["exit_code"] == 0
    assert "systemctl restart nginx" in sent(device)  # 承認したので送られた
    assert finished["outcome"]["end_kind"] != "awaiting_approval"


def test_in_the_manual_stage_every_command_after_returning_to_ai_is_asked_and_sent_when_approved(rigs):
    rig = rigs(stage=ApprovalStage.MANUAL, brain=Brain(plans=[plan("ls /var/log"), plan("df -h"), sufficient()]))
    device, target = rig.new_device({"ls /var/log": {"output": "nginx\r\n"}, "df -h": {"output": "ok\r\n"}})
    assert rig.panes.start(target, ASK)["ok"]
    answered = 0
    pressed = False
    for _ in range(30):  # 手動のモードでは、1つ1つのコマンドが承認の問いとして出る。調べるコマンドの問いが出たところで［手動で操作］→［AI に戻す］
        assert wait_until(lambda: len(rig.events.of("ai_ask")) > answered or bool(rig.events.of("ai_finished")), 10), rig.events.types()
        if rig.events.of("ai_finished"):
            break
        ask = rig.events.of("ai_ask")[answered]
        assert ask["kind"] == "approval"
        answered += 1
        if not pressed and ask["commands"] == ["ls /var/log"]:
            pressed = True
            assert rig.panes.manual(1) == {"ok": True}
            resume_when_human_turn(rig)
            continue
        assert rig.panes.answer(1, ask["id"], "approve", ask["binding_hash"]) == {"ok": True}
    finished = rig.events.wait("ai_finished")[0]
    assert pressed and finished["outcome"]["exit_code"] == 0
    assert "df -h" in sent(device)  # 戻した後のコマンドも、承認の問いが出て、承認されて送られた
    assert "ls /var/log" not in sent(device)  # 取り消した承認のコマンドは送られていない


def test_pressing_manual_while_an_approval_is_shown_then_returning_shows_the_next_approval(rigs):
    rig = rigs(brain=Brain(plans=[plan("systemctl restart nginx"), plan("systemctl reload nginx"), sufficient()]))
    device, target = rig.new_device({"systemctl restart nginx": {"output": ""}, "systemctl reload nginx": {"output": ""}})
    assert rig.panes.start(target, ASK)["ok"]
    first = approvals_after(rig, 0)[0]
    assert first["kind"] == "approval" and first["commands"] == ["systemctl restart nginx"]
    assert rig.panes.manual(1) == {"ok": True}
    assert any(e["id"] == first["id"] for e in rig.events.of("ai_ask_close")) or wait_until(lambda: bool(rig.events.of("ai_ask_close")), 10)
    resume_when_human_turn(rig)
    second = approvals_after(rig, 1)[0]
    assert second["kind"] == "approval" and second["id"] != first["id"]  # 取り消した問いは使い回さない。新しい問い
    assert "systemctl restart nginx" not in sent(device)  # 取り消した承認のコマンドは送られていない
    assert rig.panes.answer(1, first["id"], "approve", first["binding_hash"])["ok"] is False  # 前の問いには答えられない
    assert rig.panes.answer(1, second["id"], "approve", second["binding_hash"]) == {"ok": True}
    finished = rig.events.wait("ai_finished")[0]
    assert finished["outcome"]["exit_code"] == 0
    assert "systemctl restart nginx" not in sent(device) and "systemctl reload nginx" in sent(device)


def test_an_ai_question_shown_when_manual_is_pressed_is_asked_again_after_returning(rigs):
    def intake(prompt: str) -> dict:
        if "利用者の答え" in blocks_of(prompt):
            return {"purpose": "502 の原因を調べる", "conditions": ["昨晩の 502 の原因が分かる"], "kind": "investigate", "questions": []}
        return {"purpose": "", "conditions": [], "kind": "investigate", "questions": [QUESTION]}

    rig = rigs(brain=Brain(plans=[plan("ls /var/log"), sufficient()], respond={"intake": intake}))
    device, target = rig.new_device({"ls /var/log": {"output": "nginx\r\n"}})
    assert rig.panes.start(target, ASK)["ok"]
    first = approvals_after(rig, 0)[0]
    assert first["kind"] == "ai_question"
    assert rig.panes.manual(1) == {"ok": True}
    started = rig.events.wait("ai_human_turn")[0]  # 「答えられる人がいない」で終わらず、人の番になる
    assert started["phase"] == "start" and rig.events.of("ai_finished") == []
    resume_when_human_turn(rig)
    second = approvals_after(rig, 1)[0]
    assert second["kind"] == "ai_question" and second["id"] != first["id"]  # 同じ問いがもう一度出る
    assert second["questions"] == first["questions"]
    assert rig.panes.answer(1, second["id"], [{"choice": 2}]) == {"ok": True}
    finished = rig.events.wait("ai_finished")[0]
    assert finished["outcome"]["exit_code"] == 0 and "ls /var/log" in sent(device)
    assert [part for part, _ in rig.brain.calls].count("intake") == 2


def test_a_continue_question_shown_when_manual_is_pressed_is_asked_again_after_returning(rigs):
    rig = rigs(brain=Brain(plans=[plan("df -h")] * 4))
    device, target = rig.new_device()
    assert rig.panes.start(target, "調べてください")["ok"]
    first = approvals_after(rig, 0)[0]
    assert first["kind"] == "continue"
    assert rig.panes.manual(1) == {"ok": True}
    rig.events.wait("ai_human_turn")
    assert rig.events.of("ai_finished") == []  # 「やめて報告する」にならない
    resume_when_human_turn(rig)
    second = approvals_after(rig, 1)[0]
    assert second["kind"] == "continue" and second["id"] != first["id"]
    assert rig.panes.answer(1, second["id"], "stop") == {"ok": True}
    finished = rig.events.wait("ai_finished")[0]
    assert finished["outcome"]["end_kind"] == "needs_human"
    assert rig.panes.pane(1).attention == ai_pane.ATTENTION_STOPPED


def test_stopping_in_the_human_turn_after_pressing_manual_on_a_question_ends_the_work_without_a_new_question(rigs):
    rig = rigs(brain=Brain(plans=[plan("systemctl restart nginx"), sufficient()]))
    device, target = rig.new_device({"systemctl restart nginx": {"output": ""}})
    assert rig.panes.start(target, ASK)["ok"]
    approvals_after(rig, 0)
    assert rig.panes.manual(1) == {"ok": True}
    rig.events.wait("ai_human_turn")
    assert wait_until(lambda: rig.panes.pane(1).human_waiting, 10)
    assert rig.panes.stop(1) == {"ok": True}
    finished = rig.events.wait("ai_finished")[0]
    assert finished["outcome"]["exit_code"] == 130 and finished["outcome"]["end_kind"] == "interrupted"
    assert len(rig.events.of("ai_ask")) == 1 and "systemctl restart nginx" not in sent(device)


def test_pressing_manual_on_the_first_base_info_approval_in_the_manual_stage_enters_the_human_turn_and_asks_it_again(rigs):
    """承認モード「手動」では、最初の問いは基本情報（hostname）の承認。ここで押しても、「確認できる人がいません」（終了コード 5）で終わらず、人の番になる。"""
    rig = rigs(stage=ApprovalStage.MANUAL, brain=Brain(plans=[plan("ls /var/log"), sufficient()]))
    device, target = rig.new_device({"ls /var/log": {"output": "nginx\r\n"}})
    assert rig.panes.start(target, ASK)["ok"]
    first = approvals_after(rig, 0)[0]
    assert first["kind"] == "approval" and first["commands"] == ["hostname"]
    assert rig.panes.manual(1) == {"ok": True}
    started = rig.events.wait("ai_human_turn")[0]
    assert started["phase"] == "start" and rig.events.of("ai_finished") == []  # 作業は終わらない
    assert "hostname" not in sent(device)  # 取り消した承認のコマンドは送られていない
    resume_when_human_turn(rig)
    second = approvals_after(rig, 1)[0]
    assert second["kind"] == "approval" and second["commands"] == ["hostname"] and second["id"] != first["id"]  # 同じ基本情報の承認の問いが、新しい問いとして出る
    answered = 1
    for _ in range(30):
        if rig.events.of("ai_finished"):
            break
        assert wait_until(lambda: len(rig.events.of("ai_ask")) > answered or bool(rig.events.of("ai_finished")), 10), rig.events.types()
        if len(rig.events.of("ai_ask")) > answered:
            ask = rig.events.of("ai_ask")[answered]
            assert rig.panes.answer(1, ask["id"], "approve", ask["binding_hash"]) == {"ok": True}
            answered += 1
    finished = rig.events.wait("ai_finished")[0]
    assert finished["outcome"]["exit_code"] == 0 and finished["outcome"]["end_kind"] != "awaiting_approval"
    assert sent(device)[0] == "hostname" and "ls /var/log" in sent(device)
