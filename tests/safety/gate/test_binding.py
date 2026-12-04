"""承認の結び付けと30分（ADR-0015 決定5、ADR-0013 決定2 の4。REQ-37）。偽の時計を使う。"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify import Category, Classification, Mark
from commandpilot.safety.gate import binding, reasons
from commandpilot.safety.gate.gate import SendGate
from commandpilot.safety.gate.result import GateStatus
from commandpilot.settings.config import ApprovalStage, ApprovalUnit
from tests.safety.gate.support import FakeClock, FakeHuman, counter_ids, default_rules, judge, make_gate, make_world, screen, step

MANUAL, SEMI, AUTO = ApprovalStage.MANUAL, ApprovalStage.SEMI_AUTO, ApprovalStage.AUTO


def classification(category=Category.CHANGE, marks=()) -> Classification:
    return Classification("x", category, marks, ())


def digest(**changes) -> str:
    base = dict(
        device="core1", hostname="core-sw01.example.local", commands=("touch /tmp/x",), lines=(classification(),), stage=SEMI, unit=ApprovalUnit.PER_STEP
    )
    base.update(changes)
    return binding.binding_hash(**base)


# ---- ハッシュ ----


def test_the_hash_is_stable():
    assert digest() == digest() and len(digest()) == 64


@pytest.mark.parametrize(
    "changes",
    [
        {"device": "core2"},
        {"hostname": "other.example.local"},
        {"hostname": None},
        {"commands": ("touch /tmp/y",)},
        {"commands": ("touch /tmp/x", "ls")},
        {"commands": ("touch  /tmp/x",)},  # 空白1つの違いも別の中身
        {"lines": (classification(Category.DANGER),)},
        {"lines": (classification(marks=(Mark.EXTERNAL_SEND,)),)},
        {"stage": MANUAL},
        {"unit": ApprovalUnit.PER_PLAN},
    ],
    ids=lambda c: next(iter(c)) + "=" + str(next(iter(c.values()))),
)
def test_changing_any_part_changes_the_hash(changes):
    assert digest(**changes) != digest()


def test_the_device_name_is_compared_without_case():
    assert digest(device="CORE1") == digest(device="core1")


def test_the_order_of_marks_does_not_matter():
    a = digest(lines=(classification(marks=(Mark.EXTERNAL_SEND, Mark.CONNECTION_LOSS)),))
    b = digest(lines=(classification(marks=(Mark.CONNECTION_LOSS, Mark.EXTERNAL_SEND)),))
    assert a == b


# ---- ゲートの中：変えると承認し直し・目印の番号は入れない ----


def test_the_same_content_sent_again_after_an_ok_is_not_asked_again_until_it_is_sent():
    gate, human, _ = make_gate()
    first = judge(gate, "touch /tmp/x")
    assert first.ready and first.approval.answered_by == "human" and human.approvals_asked == 1
    again = judge(gate, "touch /tmp/x")  # 送らずに、同じ中身でもう一度呼ばれた
    assert again.ready and again.approval.answered_by == "ledger" and human.approvals_asked == 1


def test_the_marker_number_is_not_part_of_the_binding():
    gate, human, _ = make_gate()
    first = judge(gate, "touch /tmp/x")
    second = judge(gate, "touch /tmp/x")
    assert first.send[0].marker_id != second.send[0].marker_id  # 送るたびに変わる
    assert first.approval.binding_hash == second.approval.binding_hash
    assert human.approvals_asked == 1  # 聞き直さない


@pytest.mark.parametrize(
    "second",
    [
        {"command": "touch /tmp/y"},
        {"command": "touch /tmp/x ; ls"},
        {"device": "web01", "prompt": "web01#"},
        {"device": "rtr1", "prompt": "router1#"},
    ],
    ids=["command", "command2", "device", "device2"],
)
def test_changing_the_command_or_the_device_asks_again(second):
    gate, human, _ = make_gate()
    judge(gate, "touch /tmp/x")
    judge(gate, second.get("command", "touch /tmp/x"), device=second.get("device", "core1"), prompt=second.get("prompt", "core-sw01#"))
    assert human.approvals_asked == 2


def test_changing_the_stage_or_the_unit_asks_again():
    """ハッシュには段階と、設定の単位が入る（同じ帳面を使って、段階・単位だけ違う2つのゲートの代わりに、ハッシュで確かめる）。"""
    assert digest(stage=MANUAL) != digest(stage=SEMI)
    assert digest(unit=ApprovalUnit.PER_PLAN) != digest(unit=ApprovalUnit.PER_STEP)
    gate_a, human_a, _ = make_gate(stage=SEMI, unit=ApprovalUnit.PER_STEP)
    gate_b, human_b, _ = make_gate(stage=SEMI, unit=ApprovalUnit.PER_PLAN)
    a = judge(gate_a, "touch /tmp/x").approval.binding_hash
    b = judge(gate_b, "touch /tmp/x").approval.binding_hash
    assert a != b


def test_after_sending_the_approval_is_gone_and_it_is_asked_again():
    gate, human, _ = make_gate()
    first = judge(gate, "touch /tmp/x")
    gate.record_sent(first)
    judge(gate, "touch /tmp/x")
    assert human.approvals_asked == 2


def test_an_approval_is_only_for_the_device_it_was_given_for():
    gate, human, _ = make_gate()
    judge(gate, "touch /tmp/x", device="core1")
    judge(gate, "touch /tmp/x", device="web01", prompt="web01#")
    assert human.approvals_asked == 2


# ---- 30分 ----


def stale_gate(minutes_left: float = 31, **kw):
    gate, human, clock = make_gate(**kw)
    judge(gate, "touch /tmp/x")
    clock.advance(minutes=minutes_left)
    return gate, human, clock


def test_after_30_minutes_the_gate_says_to_redo_the_pre_check_and_keeps_the_approval():
    gate, human, clock = stale_gate(31)
    result = judge(gate, "touch /tmp/x")
    assert result.status is GateStatus.RECONFIRM and result.stop.code == reasons.RECONFIRM
    assert human.approvals_asked == 1  # 聞き直さない（期限切れにはしない）
    assert result.stop.explanation and result.stop.next_actions
    assert judge(gate, "touch /tmp/x").status is GateStatus.RECONFIRM  # やり直すまで同じ答え


def test_exactly_30_minutes_is_still_valid():
    gate, human, _ = stale_gate(30)
    assert judge(gate, "touch /tmp/x").ready and human.approvals_asked == 1


def test_a_shorter_setting_takes_effect():
    gate, _, _ = stale_gate(11, reconfirm_minutes=10)
    assert judge(gate, "touch /tmp/x").status is GateStatus.RECONFIRM
    gate, _, _ = stale_gate(9, reconfirm_minutes=10)
    assert judge(gate, "touch /tmp/x").ready


def test_a_longer_setting_is_treated_as_30():
    gate, _, _ = stale_gate(31, reconfirm_minutes=60)
    assert judge(gate, "touch /tmp/x").status is GateStatus.RECONFIRM
    assert binding.effective_reconfirm_minutes(60) == 30 and binding.effective_reconfirm_minutes(10) == 10
    assert binding.effective_reconfirm_minutes(0) == 1


def test_a_changed_content_after_30_minutes_is_asked_not_reconfirmed():
    gate, human, _ = stale_gate(40)
    result = judge(gate, "touch /tmp/y")
    assert result.ready and human.approvals_asked == 2


# ---- 「事前確認をやり直した」の知らせ ----


def read_and_finish(gate, command="ls /var/log", device="core1", prompt="core-sw01#"):
    result = judge(gate, command, device=device, prompt=prompt)
    assert result.ready
    gate.record_sent(result)
    gate.record_read_finished(result)
    return result


def test_the_notice_is_refused_when_nothing_waits_for_it():
    gate, _, _ = make_gate()
    notice = gate.precheck_redone("core1")
    assert notice.accepted is False and notice.stop.code == reasons.RECONFIRM_NOT_WAITING
    judge(gate, "touch /tmp/x")  # 承認はあるが、まだ待っていない（30分たっていない）
    assert gate.precheck_redone("core1").stop.code == reasons.RECONFIRM_NOT_WAITING


def test_the_notice_is_refused_without_a_finished_read_after_the_request():
    gate, _, clock = stale_gate(31)
    assert judge(gate, "touch /tmp/x").status is GateStatus.RECONFIRM
    notice = gate.precheck_redone("core1")
    assert notice.accepted is False and notice.stop.code == reasons.RECONFIRM_NO_READ
    assert judge(gate, "touch /tmp/x").status is GateStatus.RECONFIRM  # 時計は戻っていない


def test_a_read_that_finished_before_the_request_does_not_count():
    gate, _, clock = make_gate()
    read_and_finish(gate)  # 承認の前の読み取り
    judge(gate, "touch /tmp/x")
    clock.advance(minutes=31)
    assert judge(gate, "touch /tmp/x").status is GateStatus.RECONFIRM
    assert gate.precheck_redone("core1").stop.code == reasons.RECONFIRM_NO_READ


def test_a_read_on_another_device_does_not_count():
    gate, _, clock = stale_gate(31)
    assert judge(gate, "touch /tmp/x").status is GateStatus.RECONFIRM
    read_and_finish(gate, device="web01", prompt="web01#")
    assert gate.precheck_redone("core1").stop.code == reasons.RECONFIRM_NO_READ


def test_a_change_that_finished_does_not_count_as_a_read():
    gate, _, clock = stale_gate(31)
    assert judge(gate, "touch /tmp/x").status is GateStatus.RECONFIRM
    other = judge(gate, "touch /tmp/z")  # 別の中身の変更（人が OK した）
    gate.record_sent(other)
    gate.record_read_finished(other)  # 読み取りではないので書き留められない
    assert gate.precheck_redone("core1").stop.code == reasons.RECONFIRM_NO_READ


def test_after_a_read_the_notice_resets_the_clock_and_the_same_content_passes_without_asking():
    gate, human, clock = stale_gate(31)
    assert judge(gate, "touch /tmp/x").status is GateStatus.RECONFIRM
    read_and_finish(gate)
    notice = gate.precheck_redone("core1")
    assert notice.accepted is True and notice.reset_count == 1 and notice.stop is None
    again = judge(gate, "touch /tmp/x")
    assert again.ready and again.approval.answered_by == "ledger" and human.approvals_asked == 1
    clock.advance(minutes=29)  # 数え直した時刻から30分
    assert judge(gate, "touch /tmp/x").ready
    clock.advance(minutes=2)
    assert judge(gate, "touch /tmp/x").status is GateStatus.RECONFIRM


def test_the_notice_cannot_approve_a_content_that_was_never_approved():
    gate, human, clock = make_gate()
    read_and_finish(gate)
    notice = gate.precheck_redone("core1")
    assert notice.accepted is False
    result = judge(gate, "touch /tmp/never-approved")
    assert human.approvals_asked == 1 and result.approval.answered_by == "human"  # 聞いた


def test_the_notice_does_not_approve_when_the_human_declines():
    gate, human, clock = make_gate(FakeHuman(approval=None))
    result = judge(gate, "touch /tmp/x")
    assert result.status is GateStatus.AWAITING_APPROVAL
    clock.advance(minutes=31)
    read_and_finish(gate)
    gate.precheck_redone("core1")
    assert judge(gate, "touch /tmp/x").status is GateStatus.AWAITING_APPROVAL


def test_the_notice_carries_the_record_content_task_id_device_and_time():
    gate, _, clock = stale_gate(31)
    judge(gate, "touch /tmp/x")
    read_and_finish(gate)
    notice = gate.precheck_redone("CORE1")
    record = notice.to_record()
    assert record["task_id"] == "task-1" and record["device"] == "core1" and record["accepted"] is True
    assert record["at"] == clock.now.isoformat()
    refused = gate.precheck_redone("core1")  # もう待っていない
    assert refused.to_record()["accepted"] is False and refused.to_record()["stop"]["code"] == reasons.RECONFIRM_NOT_WAITING


def test_the_ledger_lives_only_in_one_gate():
    gate, human, _ = make_gate()
    judge(gate, "touch /tmp/x")
    other, other_human, _ = make_gate()
    judge(other, "touch /tmp/x")
    assert other_human.approvals_asked == 1  # 別の作業（別のゲート）の承認は引き継がない


def test_the_gate_accepts_a_custom_clock_and_ids():
    protected, config = make_world()
    clock = FakeClock()
    gate = SendGate(rules=default_rules(), protected=protected, config=config, human=FakeHuman(), clock=clock, id_factory=counter_ids("ab"))
    result = gate.evaluate(step("ls"), screen())
    assert result.send[0].marker_id == "ab00000001"


def test_the_question_the_hash_and_the_send_text_use_the_same_trimmed_command():
    """前後の空白・末尾の改行を落とした文字を、承認の問い・ハッシュ・送る文字のどれにも使う（表示と実際の送信が食い違わない）。"""
    from commandpilot.safety.gate.port import ApprovalQuestion

    gate, human, _ = make_gate()
    first = judge(gate, "touch /tmp/x\n")
    (question,) = human.of_type(ApprovalQuestion)
    assert question.commands == ("touch /tmp/x",) and first.send[0].raw == "touch /tmp/x"
    assert first.send[0].text.startswith("touch /tmp/x ; printf")
    second = judge(gate, "  touch /tmp/x")  # 同じ中身（空白だけの違い）は、聞き直さない
    assert second.approval.answered_by == "ledger" and human.approvals_asked == 1
    assert second.approval.binding_hash == first.approval.binding_hash
