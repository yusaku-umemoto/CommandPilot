"""承認の問いの照合値（REQ-45。safety/gate/port.py の ``ApprovalQuestion.binding_hash``）。

承認の問いに、ゲートが作る「承認に結び付けた中身のハッシュ」（ADR-0015 決定5）の欄を足した。作業記録の「承認を求めた」に書く値と同じで、
画面は、見せた中身の照合値とこの値が合うかで、答えを受けるか断るかを決める。承認の要否・判定は変わらない（CLI の口・偽の口はそのまま動く）。値はすべて架空。
"""

from __future__ import annotations

from commandpilot.safety.gate import port
from commandpilot.safety.gate.run_result import RunStatus
from tests.safety.gate.support import FakeHuman, step
from tests.safety.gate.test_run_dialogs import _confirm_device


def asked_hashes(w) -> list[str]:  # noqa: ANN001
    return [row["binding_hash"] for row in w.record.rows if row["type"] == "approval_asked"]


def test_the_question_for_a_command_has_the_same_hash_as_the_asked_event(make_device_world):
    w = make_device_world()
    w.device.script("touch /tmp/x")
    result = w.run(step("touch /tmp/x"))
    assert result.status is RunStatus.FINISHED
    (question,) = w.human.of_type(port.ApprovalQuestion)
    (digest,) = asked_hashes(w)
    assert question.binding_hash == digest and len(digest) == 64  # 作業記録の「承認を求めた」と同じ値（SHA-256）


def test_the_question_for_the_answer_to_a_confirm_question_has_the_same_hash_as_its_asked_event(make_device_world):
    w = make_device_world()
    _confirm_device(w, "reboot")
    result = w.run(step("reboot", reply="y"))
    assert result.status is RunStatus.FINISHED and result.reply_sent is True
    first, second = w.human.of_type(port.ApprovalQuestion)
    hashes = asked_hashes(w)
    assert [first.binding_hash, second.binding_hash] == hashes
    assert first.binding_hash != second.binding_hash  # 元のコマンドと、答えの組は別の値


def test_a_different_command_gets_a_different_hash(make_device_world):
    w = make_device_world()
    w.device.script("touch /tmp/a")
    w.device.script("touch /tmp/b")
    w.run(step("touch /tmp/a"))
    w.run(step("touch /tmp/b"))
    first, second = w.human.of_type(port.ApprovalQuestion)
    assert first.binding_hash and second.binding_hash and first.binding_hash != second.binding_hash


def test_the_approval_decision_is_unchanged_by_the_new_field(make_device_world):
    """欄を足しても、承認の要否・答えの扱いは変わらない：断れば送らない・承認なら送る。"""
    declined = make_device_world(human=FakeHuman(approval=port.ApprovalChoice.DECLINE))
    declined.device.script("touch /tmp/x")
    result = declined.run(step("touch /tmp/x"))
    assert result.status is RunStatus.STOPPED and declined.device.link.lines == []
    approved = make_device_world()
    approved.device.script("touch /tmp/x")
    assert approved.run(step("touch /tmp/x")).status is RunStatus.FINISHED


def test_the_field_defaults_to_empty_so_the_cli_port_and_fake_ports_keep_working():
    question = port.ApprovalQuestion(
        device="core1", hostname=None, stage="semi_auto", stage_label="半自動", unit_configured="per_step", unit_effective="per_step",
        unit_note="", commands=("ls",), send_texts=("ls",), lines=(), need_reasons=(),
    )
    assert question.binding_hash == ""
