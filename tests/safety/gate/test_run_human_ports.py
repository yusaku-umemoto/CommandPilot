"""実際に送る処理で、同じ場面を「人がいない」「CLI（偽の TTY）」「偽」の3つの中身に通す（REQ-42。ADR-0021 決定3）。値は架空。"""

from __future__ import annotations

import io
import json

import pytest

from commandpilot.cli import render_gate
from commandpilot.cli.ask_tty import TtyHuman
from commandpilot.cli.exit_codes import ExitCode, exit_code_for_stop
from commandpilot.flows.human import NoHuman
from commandpilot.safety.gate import port, reasons
from commandpilot.safety.gate.run_result import RunStatus
from tests.safety.gate.fake_device import signal
from tests.safety.gate.support import FakeHuman, step

KINDS = ["none", "cli", "fake"]


def human_of(kind: str, typed: str, fake):  # noqa: ANN001, ANN201
    if kind == "none":
        return NoHuman(), None
    if kind == "cli":
        err = io.StringIO()
        return TtyHuman(io.StringIO(typed), err), err
    return fake, None


@pytest.mark.parametrize("kind", KINDS)
def test_a_long_stall_through_the_three_ports(make_device_world, kind):
    human, err = human_of(kind, "a\n", FakeHuman(stall=port.StallChoice.ABORT))
    w = make_device_world(human=human, long_stall=0.25)
    w.device.script("ls", chunks=["ls\r\n"])
    result = w.run(step("ls"))
    assert result.status is RunStatus.STALLED and result.stop.code == reasons.LONG_STALL
    if kind == "none":  # 人がいない：聞かずに止める（終了コード3）。機器には何もしない
        assert exit_code_for_stop(result.stop_kind) is ExitCode.NEEDS_HUMAN and b"\x03" not in w.device.link.sent_bytes
    else:  # 人が「中止する」を選んだ：Ctrl+C を送った
        from tests.terminal.fakes import wait_until

        assert wait_until(lambda: b"\x03" in w.device.link.sent_bytes) and w.device.session.abort_count == 1
    if kind == "cli":
        assert "長く止まっています" in err.getvalue()


@pytest.mark.parametrize("kind", KINDS)
def test_a_password_handover_through_the_three_ports(make_device_world, kind):
    human, err = human_of(kind, "", FakeHuman())
    w = make_device_world(human=human)
    w.device.script("ls", chunks=["Password: "])
    result = w.run(step("ls"))
    assert result.status is RunStatus.HANDED_OVER and result.waiting == "password" and w.device.chars == []
    assert exit_code_for_stop(result.stop_kind) is ExitCode.NEEDS_HUMAN  # どの中身でも、人の判断が要る（3）
    if kind == "cli":
        assert "パスワードの入力を求められています" in err.getvalue() and "LLM に送信しません" in err.getvalue()


@pytest.mark.parametrize(("kind", "typed", "sent"), [("none", "", False), ("cli", "yes\n", True), ("cli", "y\n", False), ("cli", "", False), ("fake", "", True)])
def test_an_approval_through_the_three_ports_before_sending(make_device_world, kind, typed, sent):
    human, err = human_of(kind, typed, FakeHuman())
    w = make_device_world(human=human)
    w.device.script("touch /tmp/x")
    result = w.run(step("touch /tmp/x"))
    assert (len(w.device.link.lines) == 1) is sent
    if sent:
        assert result.status is RunStatus.FINISHED and result.lines[0].ticket == "sent"
    elif kind == "none":  # 人がいない：承認が要る行の手前で止まる（終了コード5）
        assert result.status is RunStatus.STOPPED and exit_code_for_stop(result.stop_kind) is ExitCode.AWAITING_APPROVAL
    else:  # CLI で yes 以外：断られた
        assert result.stop.code == reasons.DECLINED


@pytest.mark.parametrize("kind", KINDS)
def test_a_reply_approval_through_the_three_ports(make_device_world, kind):
    from tests.safety.gate.test_run_dialogs import _confirm_device

    human, err = human_of(kind, "yes\nyes\n", FakeHuman())
    w = make_device_world(human=human)
    _confirm_device(w, "reboot")
    result = w.run(step("reboot", reply="y"))
    if kind == "none":
        assert result.status is RunStatus.STOPPED and result.stop.code == reasons.AWAITING_APPROVAL  # 最初の承認から聞けない
        assert w.device.link.lines == []
    else:
        assert result.status is RunStatus.FINISHED and result.reply_sent is True
    if kind == "cli":
        text = err.getvalue()
        assert "機器の確認の質問への答えです" in text and "Are you sure? [y/N]" in text and "送る答え" in text


def test_the_reply_approval_text_shows_the_original_command_the_question_and_the_reply_with_hidden_characters_escaped():
    question = port.ApprovalQuestion(
        device="core1", hostname=None, stage="semi_auto", stage_label="半自動", unit_configured="per_step", unit_effective="per_step",
        unit_note="", commands=("reboot",), send_texts=("y",), lines=(port.LineView("reboot", "danger", "危険"),),
        need_reasons=("危険は必ず承認です",), reply_to="Proceed?\x1b[2J [y/N]", reply="y‮",
    )
    text = render_gate.render_approval(question)
    assert "\x1b" not in text and "‮" not in text and "\\x1b" in text and "\\u202e" in text
    assert "元のコマンド（素の文字）" in text and "reboot" in text and "機器の質問" in text


# ---- そのほかの、送る前に止まる場面と結果の形 ----


def test_a_never_ending_command_is_not_sent_in_any_stage_and_the_reason_and_examples_are_returned(make_device_world):
    w = make_device_world()
    result = w.run(step("tail -f /var/log/messages"))
    assert result.status is RunStatus.STOPPED and result.stop.code == reasons.NEVER_ENDS
    assert result.gate.never_ends_examples and w.device.link.sent_bytes == b"" and w.human.questions == []
    assert [row["type"] for row in w.record.rows][-1] == "gate_stopped"


def test_the_result_can_be_turned_into_a_plain_dictionary_for_the_record_and_the_cli(make_device_world):
    w = make_device_world()
    w.device.script("ls", output="a\r\n")
    data = json.loads(json.dumps(w.run(step("ls")).to_dict()))
    assert data["status"] == "finished" and data["stop"] is None and data["lines"][0]["exit_code"] == 0
    assert data["pager"]["pages"] == 0 and data["llm"]["allowed"] is True and data["target_after"]["status"] == "match"


def test_every_stop_of_a_run_has_a_reason_an_explanation_and_next_actions(make_device_world):
    w = make_device_world(human=FakeHuman(send_unknown=port.SendUnknownChoice.UNSURE))
    w.device.log.state = "failed"
    results = [w.run(step("ls"))]
    w.device.log.state = "recording"
    w.device.script("ls", chunks=["Password: "])
    results.append(w.run(step("ls")))
    w.record.fail = True
    results.append(w.run(step("ls")))
    for result in results:
        assert result.stop is not None and result.stop.title and result.stop.explanation and result.stop.next_actions
        assert result.status is not RunStatus.FINISHED


def test_a_reconfirm_return_keeps_the_approval_and_sends_nothing(make_device_world):
    w = make_device_world()
    w.device.script("touch /tmp/x")
    screen = w.link.screen_state()
    assert w.gate.evaluate(step("touch /tmp/x"), screen).ready  # 承認を取る
    w.clock.advance(minutes=31)
    result = w.run(step("touch /tmp/x"))
    assert result.status is RunStatus.STOPPED and result.stop.code == reasons.RECONFIRM
    assert w.device.link.sent_bytes == b"" and w.human.approvals_asked == 1  # 承認は残してある（聞き直さない）


def test_a_marker_signal_in_the_output_of_another_command_does_not_finish_this_one(make_device_world):
    w = make_device_world()

    def handler(device, line, marker):  # noqa: ANN001
        device.say(line + "\r\n" + signal("deadbeef", 0) + "partial\r\n")  # 別の番号の合図（古い目印）。これでは終わらない
        device.say("rest\r\n" + signal(marker, 0) + device.prompt)

    w.device.script("ls", handler=handler)
    result = w.run(step("ls"))
    assert result.status is RunStatus.FINISHED and "partial" in result.output and "rest" in result.output
