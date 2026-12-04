"""REQ-65：送信ゲートの、乗り込みの行の決まり（承認・LLM の許可・例外・足した文・1段だけ）。偽の機器・偽の人を使う。値はすべて架空。"""

from __future__ import annotations

import inspect
from dataclasses import replace

import pytest

from commandpilot.safety.classify import Category, load_rules
from commandpilot.safety.gate import approval, binding, hop_form, port, reasons, record
from commandpilot.safety.gate.gate import SendGate
from commandpilot.safety.gate.hop_form import HopScope
from commandpilot.safety.gate.result import GateStatus
from commandpilot.safety.gate.run_result import RunStatus
from commandpilot.settings.config import ApprovalStage
from commandpilot.settings.devices import model
from tests.safety.gate.fake_device import FakeDevice
from tests.safety.gate.run_support import FakeRecord, make_run_gate
from tests.safety.gate.support import (
    PROFILE_ID,
    FakeClock,
    FakeHuman,
    counter_ids,
    default_rules,
    make_device,
    make_world,
    sample_devices,
    screen,
    step,
)

SEMI, AUTO, MANUAL = ApprovalStage.SEMI_AUTO, ApprovalStage.AUTO, ApprovalStage.MANUAL


def scope(*, destination: bool = False) -> HopScope:
    return HopScope(PROFILE_ID, lambda device: device.username, destination=destination)


def hop_gate(*, stage=SEMI, root_must=None, child_must=None, devices=None, human=None, rules=None, read_judge=None, destination=False):
    human = human if human is not None else FakeHuman()
    protected, config = make_world(stage=stage, root_must=root_must, child_must=child_must, devices=devices)
    gate = SendGate(
        rules=rules if rules is not None else default_rules(), protected=protected, config=config, human=human, clock=FakeClock(),
        id_factory=counter_ids(), task_id="task-1", hop=scope(destination=destination), read_judge=read_judge,
    )
    return gate, human


def evaluate(gate, command, device="core1", **kw):
    return gate.evaluate(step(command, device, **kw), screen("core-sw01#"))


# ---- 行き先のフォルダの LLM の許可 ----


def test_a_destination_folder_without_the_llm_permission_is_not_sent():
    gate, human = hop_gate()
    result = evaluate(gate, "ssh lab1")  # lab1 は「検証」フォルダ（LLM の許可なし）
    assert result.status is GateStatus.REFUSED
    assert result.stop.code == reasons.HOP_LLM_NOT_ALLOWED
    assert human.approvals_asked == 0
    assert "lab1" in result.stop_detail


def test_a_destination_folder_with_the_permission_for_the_main_profile_is_judged():
    gate, _human = hop_gate()
    result = evaluate(gate, "ssh web01")
    assert result.stop is None or result.status is not GateStatus.REFUSED
    assert result.hop is not None and result.hop.dest == "web01"


def test_a_destination_folder_that_allows_only_other_profiles_is_not_sent():
    devices = sample_devices()
    devices.roots[0].llm_profiles = model.LlmPermission(model.LIST_MODE, ("b" * 32,))  # 本番は別のプロファイルだけ許可
    gate, _human = hop_gate(devices=devices)
    # 乗り込み元（core1）も許可が無いが、ゲートは行き先を見て断る（主のプロファイルを許していない）
    result = evaluate(gate, "ssh web01")
    assert result.stop.code == reasons.HOP_LLM_NOT_ALLOWED


# ---- 乗り込みの形でも送らないとき ----


@pytest.mark.parametrize(
    ("command", "code"),
    [
        ("ssh nobody", reasons.HOP_NOT_LISTED),
        ("telnet 192.0.2.99", reasons.HOP_NOT_LISTED),
        ("ssh core1", reasons.HOP_SELF),
        ("ssh 192.0.2.11", reasons.HOP_SELF),
    ],
)
def test_unlisted_or_self_destinations_are_refused_with_a_reason(command, code):
    gate, human = hop_gate()
    result = evaluate(gate, command)
    assert result.status is GateStatus.REFUSED and result.stop.code == code
    assert human.approvals_asked == 0
    assert result.send == ()


def test_two_devices_with_the_same_host_are_ambiguous():
    devices = sample_devices()
    devices.devices.append(make_device("web02", ("本番",), host="192.0.2.20"))
    gate, _human = hop_gate(devices=devices)
    result = evaluate(gate, "ssh 192.0.2.20")
    assert result.stop.code == reasons.HOP_AMBIGUOUS
    # 名前で web02 を指しても、置き換える先のアドレスが2台に当たるので送らない（REQ-88）
    assert evaluate(gate, "ssh web02").stop.code == reasons.HOP_ADDRESS_UNUSABLE


def test_a_hop_inside_a_batch_or_with_a_reply_is_refused():
    gate, _human = hop_gate()
    batch = gate.evaluate(step(["ssh web01", "hostname"], "core1"), screen("core-sw01#"))
    assert batch.status is GateStatus.REFUSED and batch.stop.code == reasons.HOP_NOT_ALONE
    reply = gate.evaluate(step("ssh web01", "core1", reply="yes"), screen("core-sw01#"))
    assert reply.status is GateStatus.REFUSED and reply.stop.code == reasons.HOP_NOT_ALONE
    two = gate.evaluate(step(["hostname", "ssh web01"], "core1"), screen("core-sw01#"))
    assert two.stop.code == reasons.HOP_NOT_ALONE


def test_a_form_with_options_is_not_a_hop_and_is_treated_as_before():
    gate, _human = hop_gate(stage=AUTO)
    result = evaluate(gate, "ssh -o StrictHostKeyChecking=no web01")
    assert result.hop is None
    assert result.lines[0].category is not Category.READ  # 今までどおり（外への送信・シェルが変わるコマンド）
    after = evaluate(gate, "ssh web01 uptime")
    assert after.hop is None


def test_without_a_hop_scope_nothing_changes():
    from tests.safety.gate.support import make_gate

    gate, _human, _clock = make_gate(stage=AUTO)
    result = gate.evaluate(step("ssh web01", "core1"), screen("core-sw01#"))
    assert result.hop is None
    assert result.lines[0].command == "ssh web01"


# ---- 承認（元・先の「乗り込み」の承認必須と段階） ----


def must(src_off: bool, dest_off: bool) -> dict:
    """乗り込み元（本番 > コア）と行き先（本番）の承認必須「乗り込み」。"""
    root = {model.APPROVE_HOP: False} if dest_off else None
    child = None
    if src_off:
        child = {model.APPROVE_HOP: False}
    elif dest_off:
        child = {model.APPROVE_HOP: True}  # 元はオン、先はオフ
    return {"root_must": root, "child_must": child}


@pytest.mark.parametrize("stage", [SEMI, AUTO])
@pytest.mark.parametrize(("src_off", "dest_off"), [(False, False), (True, False), (False, True), (True, True)])
def test_approval_is_needed_when_either_side_has_the_item_on(stage, src_off, dest_off):
    gate, human = hop_gate(stage=stage, **must(src_off, dest_off))
    result = evaluate(gate, "ssh web01")
    needed = not (src_off and dest_off)
    assert result.approval.required is needed
    if needed:
        assert "must_hop" in result.approval.reason_codes
        assert human.approvals_asked == 1
    else:
        assert result.status is GateStatus.READY and result.approval.reason_codes == ()
        assert human.approvals_asked == 0


@pytest.mark.parametrize(("src_off", "dest_off"), [(False, False), (True, False), (False, True), (True, True)])
def test_manual_stage_always_needs_approval(src_off, dest_off):
    gate, human = hop_gate(stage=MANUAL, **must(src_off, dest_off))
    result = evaluate(gate, "ssh web01")
    assert result.approval.required is True
    assert "stage_manual" in result.approval.reason_codes
    assert human.approvals_asked == 1


def test_decide_for_a_hop_line_ignores_the_category_and_outbound_table():
    from tests.safety.gate.test_approval_table import line

    danger = line(Category.DANGER, ())
    for stage in (SEMI, AUTO):
        need = approval.decide(stage, [danger], {model.APPROVE_HOP: False}, hop=True, hop_dest_must=False)
        assert need.required is False  # 危険の分類でも、表は当てない
    need = approval.decide(AUTO, [danger], {model.APPROVE_HOP: True}, hop=True, hop_dest_must=False)
    assert [r.code for r in need.reasons] == ["must_hop"]
    need = approval.decide(AUTO, [danger], {model.APPROVE_HOP: False}, hop=True, hop_dest_must=True)
    assert [r.code for r in need.reasons] == ["must_hop"]


def test_the_ai_shell_reason_still_needs_approval_for_a_hop():
    need = approval.decide(
        AUTO, [], {model.APPROVE_HOP: False}, hop=True, hop_dest_must=False, ai_shell_reason="確かめが通りませんでした",
    )
    assert need.required is True and need.reasons[0].code == approval.AI_SHELL_MANUAL


# ---- この形だけの例外 ----


def test_outbound_and_shell_change_rules_do_not_apply_to_a_hop_but_do_to_other_ssh():
    gate, _human = hop_gate(stage=AUTO, **must(True, True))
    hop = evaluate(gate, "ssh web01")
    assert hop.status is GateStatus.READY and hop.approval.required is False
    # 乗り込みでない ssh には、今までどおり効く（必ず承認：わからない・外への送信・シェルが変わるコマンド）
    other = evaluate(gate, "ssh -o BatchMode=yes web01")
    assert other.approval.required is True
    assert any("シェルが変わる" in reason.section for line in other.lines for reason in line.reasons)


def test_a_hop_line_carries_no_shell_change_reason_and_is_not_offered_to_the_judge():
    calls: list[str] = []

    class Judge:
        def judge(self, command, os_kind):
            calls.append(command)
            raise AssertionError("乗り込みの行は、判定役（LLM）に回さない")

    gate, _human = hop_gate(read_judge=Judge(), **must(True, True))
    result = evaluate(gate, "ssh web01")
    assert calls == []
    line = result.lines[0]
    assert line.judge_eligible is False and line.standing is None and line.standing_candidates == ()
    assert not any("シェルが変わる" in reason.section for reason in line.reasons)


def test_the_always_allow_offer_is_not_made_for_a_hop():
    gate, human = hop_gate()
    evaluate(gate, "ssh web01")
    question = human.of_type(port.ApprovalQuestion)[0]
    assert question.standing_offer is None


# ---- 足した文（-l ユーザー）が、承認に関わるものすべてで同じになる ----


def test_the_question_shows_source_destination_folder_and_both_texts():
    gate, human = hop_gate()
    result = evaluate(gate, "ssh web01")
    question = human.of_type(port.ApprovalQuestion)[0]
    assert question.hop == port.HopView("core1", "web01", "本番", "ssh web01", True, added=("ユーザー",), host_replaced="web01 → 192.0.2.20")
    assert question.commands == ("ssh -l admin 192.0.2.20",)
    assert question.send_texts == ("ssh -l admin 192.0.2.20",)  # 終わりの目印は付けない
    assert result.send[0].text == "ssh -l admin 192.0.2.20" and result.send[0].marker_id is None
    assert result.lines[0].command == "ssh -l admin 192.0.2.20"  # 分類に渡る文
    assert "must_hop" in "".join(question.need_reasons) or question.need_reasons


def test_when_the_ai_writes_the_user_the_text_is_not_changed_and_nothing_is_marked_added():
    gate, human = hop_gate()
    evaluate(gate, "ssh -l other web01")
    question = human.of_type(port.ApprovalQuestion)[0]
    assert question.hop.user_added is False
    assert question.commands == ("ssh -l other 192.0.2.20",)


def test_the_binding_hash_contains_the_destination_and_the_added_text():
    gate, human = hop_gate()
    evaluate(gate, "ssh web01")
    first = human.of_type(port.ApprovalQuestion)[0].binding_hash
    gate2, human2 = hop_gate()
    evaluate(gate2, "ssh -l admin 192.0.2.20")  # AI が最初から同じ文を書いたとき
    assert human2.of_type(port.ApprovalQuestion)[0].binding_hash == first
    gate3, human3 = hop_gate()
    evaluate(gate3, "ssh -l other web01")
    assert human3.of_type(port.ApprovalQuestion)[0].binding_hash != first
    gate4, human4 = hop_gate()
    evaluate(gate4, "ssh rtr1")
    assert human4.of_type(port.ApprovalQuestion)[0].binding_hash != first


def test_the_hash_of_the_text_before_the_user_was_added_is_not_used():
    gate, human = hop_gate(human=FakeHuman(approval=port.ApprovalChoice.DECLINE))
    gate_result = evaluate(gate, "ssh web01")
    protected, config = make_world()
    old = binding.binding_hash(
        device="core1", hostname="core-sw01.example.local", commands=("ssh web01", "hop:web01"), lines=gate_result.lines,
        stage=SEMI, unit=config.comfort.approval_unit,
    )
    gate._ledger.grant("core1", old)  # 足す前の文で作った照合値の承認
    asked_before = human.approvals_asked
    evaluate(gate, "ssh web01")
    assert human.approvals_asked == asked_before + 1  # 使われず、聞き直す


def test_the_hash_of_the_added_text_is_used_in_the_ledger():
    gate, human = hop_gate(human=FakeHuman(approval=port.ApprovalChoice.APPROVE))
    first = evaluate(gate, "ssh web01")
    assert first.status is GateStatus.READY and first.approval.answered_by == "human"
    second = evaluate(gate, "ssh web01")
    assert second.approval.answered_by == "ledger"  # 同じ中身（足した後の文・行き先）の承認は有効
    assert human.approvals_asked == 1


# ---- 行き先用のゲート：2段目を止める ----


@pytest.mark.parametrize("platform", ["linux", "cisco-ios"])
def test_the_destination_gate_stops_a_second_hop_for_both_platforms(platform):
    judged: list[str] = []

    class Judge:
        def judge(self, command, os_kind):
            judged.append(command)
            raise AssertionError("2段目は判定役に回さない")

    gate, human = hop_gate(stage=AUTO, rules=load_rules(platform), read_judge=Judge(), destination=True)
    result = gate.evaluate(step("ssh web01", "core1"), screen("core-sw01#"))
    line = result.lines[0]
    assert result.hop is None
    assert line.category in (Category.UNKNOWN, Category.DANGER)
    assert line.judge_eligible is False and line.standing is None
    assert any(reason.section == "乗り込みは1段だけです" for reason in line.reasons)
    assert judged == []
    assert result.approval.required is True  # 自動でも、「わからない」は必ず承認（既定）


def test_the_destination_gate_does_not_touch_other_commands():
    gate, _human = hop_gate(stage=AUTO, destination=True)
    result = gate.evaluate(step("hostname", "core1"), screen("core-sw01#"))
    assert result.lines[0].category is Category.READ
    assert all("1段だけ" not in reason.section for reason in result.lines[0].reasons)


def test_the_destination_gate_never_plans_a_hop():
    gate, _human = hop_gate(destination=True)
    result = gate.evaluate(step("ssh web01", "core1"), screen("core-sw01#"))
    assert result.hop is None and result.send[0].text.startswith("ssh web01")  # ユーザーを足さない


# ---- 実際に送る処理（偽の機器） ----


def run_world(tmp_path, *, stage=SEMI, human=None, hop=True, **kw):
    device = FakeDevice(prompt="core-sw01# ", kind="telnet")
    world = make_run_gate(device, tmp_path, stage=stage, human=human, hop=scope() if hop else None, **kw)
    return device, world


def test_run_sends_the_added_text_and_returns_hop_sent_without_waiting_for_a_prompt(tmp_path):
    device, world = run_world(tmp_path)
    device.script("ssh -l admin 192.0.2.20", output="admin@192.0.2.20's password: ", marker=False, prompt="")
    result = world.run(step("ssh web01", "core1"))
    try:
        assert result.status is RunStatus.HOP_SENT
        assert result.hop is not None and result.hop.dest == "web01" and result.hop.original == "ssh web01"
        assert device.link.lines == ["ssh -l admin 192.0.2.20"]  # 機器に届いた文
        assert result.lines[0].raw == "ssh -l admin 192.0.2.20" and result.lines[0].marker_id is None
        assert result.stop_kind is None
    finally:
        device.close()


def test_run_records_use_the_added_text_everywhere(tmp_path):
    human = FakeHuman()
    device, world = run_world(tmp_path, human=human)
    device.script("ssh -l admin 192.0.2.20", output="x", marker=False, prompt="")
    world.run(step("ssh web01", "core1"))
    try:
        rec = world.record
        proposed = rec.of(record.PROPOSED)[0]
        assert proposed["commands"] == ["ssh -l admin 192.0.2.20"]
        assert proposed["ai_proposal"] == "ssh web01" and proposed["hop"] == "web01"
        question = human.of_type(port.ApprovalQuestion)[0]
        assert question.commands == ("ssh -l admin 192.0.2.20",)
        sending = rec.of(record.SENDING)[0]
        assert sending["commands"] == ["ssh -l admin 192.0.2.20"] and sending["texts"] == ["ssh -l admin 192.0.2.20"]
        sent = rec.of(record.SENT)[0]
        assert sent["command"] == "ssh -l admin 192.0.2.20"
        judged = rec.of(record.JUDGED)[0]
        assert judged["approval_required"] is True
        # 承認を求めた・承認された順（承認の照合値は、足した後の文のもの）
        assert rec.of(record.APPROVAL_ASKED)[0]["binding_hash"] == question.binding_hash
    finally:
        device.close()


def test_run_with_both_items_off_in_a_semi_auto_stage_sends_without_asking(tmp_path):
    human = FakeHuman()
    devices = sample_devices(root_must={model.APPROVE_HOP: False}, child_must={model.APPROVE_HOP: False})
    device, world = run_world(tmp_path, human=human, devices=devices)
    device.script("ssh -l admin 192.0.2.20", output="x", marker=False, prompt="")
    result = world.run(step("ssh web01", "core1"))
    try:
        assert result.status is RunStatus.HOP_SENT
        assert human.approvals_asked == 0
    finally:
        device.close()


def test_run_with_a_destination_without_the_permission_sends_nothing(tmp_path):
    device, world = run_world(tmp_path)
    result = world.run(step("ssh lab1", "core1"))
    try:
        assert result.status is RunStatus.STOPPED and result.stop.code == reasons.HOP_LLM_NOT_ALLOWED
        assert device.link.lines == []
        assert world.record.of(record.SENDING) == []
    finally:
        device.close()


def test_run_without_a_hop_scope_keeps_the_old_behavior_for_ssh(tmp_path):
    device, world = run_world(tmp_path, hop=False)
    device.script("ssh web01", output="x\r\n")
    result = world.run(step("ssh web01", "core1"))
    try:
        assert result.status is not RunStatus.HOP_SENT
        assert result.hop is None
    finally:
        device.close()


def test_a_declined_hop_is_not_sent(tmp_path):
    human = FakeHuman(approval=port.ApprovalChoice.DECLINE)
    device, world = run_world(tmp_path, human=human)
    result = world.run(step("ssh web01", "core1"))
    try:
        assert result.status is RunStatus.STOPPED and result.stop.code == reasons.DECLINED
        assert device.link.lines == []
    finally:
        device.close()


# ---- 形の確かめ ----


def test_the_gate_constructor_gets_one_more_argument_that_is_not_an_approval():
    names = [p.name for p in inspect.signature(SendGate.__init__).parameters.values()]
    assert "hop" in names
    assert not any(word in "".join(names) for word in ("approved", "confirmed", "granted"))


def test_the_hop_scope_has_no_approval_field():
    import dataclasses

    assert {f.name for f in dataclasses.fields(HopScope)} == {"main_profile_id", "username_of", "destination", "router"}


def test_hop_plan_is_a_frozen_value():
    plan = hop_form.HopPlan("core1", "web01", ("本番",), "linux", "ssh web01", "ssh -l admin 192.0.2.20", "ssh", True)
    with pytest.raises(Exception):
        plan.text = "other"  # type: ignore[misc]
    assert replace(plan, text="x").text == "x"
