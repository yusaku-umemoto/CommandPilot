"""実際に送る処理：送れたか不明の4つの場面。どれも送り直さず、人に聞き、答えが作業記録に残り、承認は消えている（REQ-42。ADR-0013 決定1）。"""

from __future__ import annotations

import io

import pytest

from commandpilot.cli.ask_tty import TtyHuman
from commandpilot.cli.exit_codes import ExitCode, exit_code_for_stop
from commandpilot.flows.human import NoHuman
from commandpilot.safety.gate import port, reasons
from commandpilot.safety.gate.run_result import RunStatus
from commandpilot.terminal.link import LinkClosed
from commandpilot.terminal.sendport import UNKNOWN, SendTicket
from tests.safety.gate.fake_device import signal
from tests.safety.gate.support import FakeHuman, step
from tests.terminal.fakes import wait_until

CHANGE = "touch /tmp/x"  # 変更：半自動では承認が要る


def unknown_ticket() -> SendTicket:
    ticket = SendTicket()
    ticket._resolve(UNKNOWN, "write_failed")
    return ticket


def scene_1(w):  # noqa: ANN001, ANN201
    """送信の口の札が「書けたか分からない」で終わった（接続は切れていない）。"""
    w.link.send_line = lambda text: unknown_ticket()  # type: ignore[method-assign]
    return port.SCENE_TICKET_UNKNOWN


def scene_2(w):  # noqa: ANN001, ANN201
    """送っている途中に切れた（書いている最中に、接続が切れた）。"""
    w.device.link.send_error = LinkClosed("切れた")
    return port.SCENE_DISCONNECT_WHILE_SENDING


def scene_3(w):  # noqa: ANN001, ANN201
    """承認を待っている間に切れた（自動ログアウトを含む）。"""

    def approve_after_disconnect(question):  # noqa: ANN001, ANN202
        w.device.end()
        assert wait_until(lambda: w.device.session.is_closed)
        return port.ApprovalChoice.APPROVE

    w.human.approval = approve_after_disconnect
    return port.SCENE_DISCONNECT_WHILE_AWAITING_APPROVAL


def scene_4(w):  # noqa: ANN001, ANN201
    """送った後、終わりを見る前に切れた。"""

    def handler(device, line, marker):  # noqa: ANN001
        device.say(line + "\r\n")
        device.end()

    w.device.script(CHANGE, handler=handler)
    return port.SCENE_DISCONNECT_AFTER_SENT


SCENES = [scene_1, scene_2, scene_3, scene_4]


@pytest.mark.parametrize("scene", SCENES, ids=lambda f: f.__name__)
def test_every_scene_asks_a_human_and_never_sends_again(make_device_world, scene):
    w = make_device_world(human=FakeHuman(send_unknown=port.SendUnknownChoice.NOT_SENT))
    expected = scene(w)
    result = w.run(step(CHANGE))
    assert result.status is RunStatus.SEND_UNKNOWN and result.scene == expected
    assert result.stop.code == reasons.SEND_UNKNOWN and result.stop_kind is port.StopKind.SEND_UNKNOWN
    (question,) = w.human.of_type(port.SendUnknownQuestion)
    assert question.scene == expected and question.after_sent is (expected == port.SCENE_DISCONNECT_AFTER_SENT)
    assert result.human_answer == "not_sent"
    # 送り直さない：機器へ書こうとした回数が増えない（最初の1回だけ。1回も書いていない場面は0回）
    attempts = w.device.link.send_attempts
    assert attempts == (0 if expected in (port.SCENE_TICKET_UNKNOWN, port.SCENE_DISCONNECT_WHILE_AWAITING_APPROVAL) else 1)
    assert [row["type"] for row in w.record.rows].count("send_unknown") == 1
    answered = [row for row in w.record.of("human_answered") if row["question"] == "send_unknown"]
    assert [row["answer"] for row in answered] == ["not_sent"]  # 人の答えが作業記録に残る
    stopped = w.record.of("gate_stopped")[-1]
    assert stopped["reason"] == reasons.SEND_UNKNOWN and stopped["scene"] == expected and stopped["human_answer"] == "not_sent"


@pytest.mark.parametrize("answer", [port.SendUnknownChoice.SENT, port.SendUnknownChoice.NOT_SENT, port.SendUnknownChoice.UNSURE, None])
def test_whatever_the_human_answers_nothing_is_sent_again(make_device_world, answer):
    w = make_device_world(human=FakeHuman(send_unknown=answer))
    scene_2(w)
    result = w.run(step(CHANGE))
    assert result.status is RunStatus.SEND_UNKNOWN
    assert result.human_answer == (answer.value if answer is not None else "no_answer")
    assert w.device.link.send_attempts == 1


def test_the_approval_is_gone_even_when_the_human_says_it_was_not_sent(make_device_world):
    w = make_device_world(human=FakeHuman(send_unknown=port.SendUnknownChoice.NOT_SENT))
    w.device.link.send_error = LinkClosed("切れた")
    w.run(step(CHANGE))
    assert w.human.approvals_asked == 1
    # つなぎ直した新しい端末で、同じ中身をもう一度渡しても、承認を取り直す（承認は消えている）
    w2 = make_device_world(human=w.human)
    w2.gate._ledger = w.gate._ledger  # 同じゲートの帳面を使う（同じ作業の中で、もう一度送る場面）
    w2.device.script(CHANGE)
    w2.run(step(CHANGE))
    assert w.human.approvals_asked == 2


def test_an_unknown_send_is_not_a_success_and_the_run_does_not_wait_for_the_end(make_device_world):
    w = make_device_world()
    scene_1(w)
    result = w.run(step(CHANGE))
    assert result.status is not RunStatus.FINISHED and result.lines[0].ticket == "unknown"
    assert not w.record.of("command_sent")  # 送れたとは書かない


@pytest.mark.parametrize("kind", ["none", "cli", "fake"])
def test_the_same_scene_through_the_three_human_ports(make_device_world, kind):
    """人がいない（聞かずに止める：送れたか不明）・CLI（偽の TTY）・偽、の3つに同じ場面（送っている途中に切れた）を通す。"""
    err = io.StringIO()
    human = {"none": NoHuman(), "cli": TtyHuman(io.StringIO("送られた\n"), err), "fake": FakeHuman(send_unknown=port.SendUnknownChoice.SENT)}[kind]
    w = make_device_world(human=human)
    scene_2(w)
    result = w.run(step("ls"))  # 読み取りは承認が要らない（承認の答えは、このテストでは要らない）
    assert result.status is RunStatus.SEND_UNKNOWN
    assert result.human_answer == ("no_answer" if kind == "none" else "sent")
    assert exit_code_for_stop(result.stop_kind) is ExitCode.ANOMALY  # どの中身でも終了コード1（ADR-0006 の表）
    assert w.device.link.send_attempts == 1
    if kind == "cli":
        assert "送られましたか？" in err.getvalue() and "送信している途中で接続が切れました" in err.getvalue()


def test_a_disconnect_after_the_end_was_decided_is_not_an_unknown_send(make_device_world):
    w = make_device_world()

    def handler(device, line, marker):  # noqa: ANN001
        device.say(line + "\r\n" + "done\r\n" + signal(marker, 0) + device.prompt)
        device.end()

    w.device.script("ls", handler=handler)
    result = w.run(step("ls"))
    assert result.status is RunStatus.FINISHED  # 終わりが届いてから切れた：送れたか不明ではない
