"""REQ-88：名前で書かれた乗り込みの行き先を、登録のホストに置き換えた文が、ゲート・承認の問い・作業記録・画面・CLI で同じになる。値はすべて架空。"""

from __future__ import annotations

from dataclasses import replace

from commandpilot.cli import render_gate
from commandpilot.gui import ai_view
from commandpilot.safety.gate import port, reasons, record
from commandpilot.safety.gate.result import GateStatus
from commandpilot.safety.gate.run_result import RunStatus
from commandpilot.settings.devices.model import DeviceList
from tests.gui.test_ai_asker import approval
from tests.safety.gate.fake_device import FakeDevice
from tests.safety.gate.support import make_device, sample_devices, step
from tests.safety.gate.test_hop_gate import evaluate, hop_gate, run_world


def _devices_with_serial() -> DeviceList:
    devices = sample_devices()
    devices.devices.append(make_device("Console1", ("本番",), host="/dev/ttyUSB9", kind="serial", port=9600))
    return devices


# ---- 承認の問い・結果・分類に渡る文 ----


def test_the_question_and_the_result_carry_the_replaced_text_and_keep_the_ai_text():
    gate, human = hop_gate()
    result = evaluate(gate, "ssh web01")
    question = human.of_type(port.ApprovalQuestion)[0]
    assert question.commands == ("ssh -l admin 192.0.2.20",) and question.send_texts == ("ssh -l admin 192.0.2.20",)
    assert result.send[0].text == "ssh -l admin 192.0.2.20" and result.lines[0].command == "ssh -l admin 192.0.2.20"
    assert result.hop is not None and result.hop.original == "ssh web01" and result.hop.host_replaced == ("web01", "192.0.2.20")
    assert question.hop == port.HopView(
        "core1", "web01", "本番", "ssh web01", True, added=("ユーザー",), host_replaced="web01 → 192.0.2.20",
    )
    assert result.to_dict()["hop"]["host_replaced"] == {"from": "web01", "to": "192.0.2.20"}


def test_by_name_with_the_user_written_by_the_ai_only_the_host_changes():
    gate, human = hop_gate()
    result = evaluate(gate, "ssh -l other web01")
    question = human.of_type(port.ApprovalQuestion)[0]
    assert question.commands == ("ssh -l other 192.0.2.20",)
    assert question.hop.user_added is False and question.hop.host_replaced == "web01 → 192.0.2.20" and question.hop.added == ()
    assert result.hop.original == "ssh -l other web01"


def test_by_host_nothing_is_replaced_and_the_view_has_no_replacement():
    gate, human = hop_gate()
    result = evaluate(gate, "ssh 192.0.2.20")
    question = human.of_type(port.ApprovalQuestion)[0]
    assert question.commands == ("ssh -l admin 192.0.2.20",)
    assert result.hop.host_replaced is None and question.hop.host_replaced == ""
    assert result.to_dict()["hop"]["host_replaced"] is None


def test_the_binding_hash_is_the_same_as_when_the_ai_wrote_the_address_itself():
    gate, human = hop_gate()
    evaluate(gate, "ssh web01")
    by_name = human.of_type(port.ApprovalQuestion)[0].binding_hash
    gate2, human2 = hop_gate()
    evaluate(gate2, "ssh 192.0.2.20")
    assert human2.of_type(port.ApprovalQuestion)[0].binding_hash == by_name  # 照合値は、実際に送る文のもの


def test_a_device_without_a_usable_registered_host_is_refused_by_the_gate_with_the_new_reason():
    gate, human = hop_gate(devices=_devices_with_serial())
    result = evaluate(gate, "ssh Console1")
    assert result.status is GateStatus.REFUSED and result.stop.code == reasons.HOP_ADDRESS_UNUSABLE
    assert "Console1" in result.stop_detail
    assert human.approvals_asked == 0 and result.send == ()


# ---- 送る処理・作業記録 ----


def test_run_sends_the_replaced_text_and_records_the_replacement(tmp_path):
    human = None
    device, world = run_world(tmp_path, human=human)
    device.script("ssh -l admin 192.0.2.20", output="admin@192.0.2.20's password: ", marker=False, prompt="")
    result = world.run(step("ssh web01", "core1"))
    try:
        assert result.status is RunStatus.HOP_SENT
        assert device.link.lines == ["ssh -l admin 192.0.2.20"]  # 機器に届いた文は、名前でなくアドレス
        assert result.hop.original == "ssh web01" and result.hop.host_replaced == ("web01", "192.0.2.20")
        proposed = world.record.of(record.PROPOSED)[0]
        assert proposed["commands"] == ["ssh -l admin 192.0.2.20"]
        assert proposed["ai_proposal"] == "ssh web01"  # AI が書いた文は今までどおり残す
        assert proposed["host_replaced"] == {"from": "web01", "to": "192.0.2.20"}
        assert world.record.of(record.SENDING)[0]["texts"] == ["ssh -l admin 192.0.2.20"]
    finally:
        device.close()


def test_a_host_match_leaves_no_replacement_mark_in_the_record(tmp_path):
    device, world = run_world(tmp_path)
    device.script("ssh -l admin 192.0.2.20", output="x", marker=False, prompt="")
    world.run(step("ssh 192.0.2.20", "core1"))
    try:
        proposed = world.record.of(record.PROPOSED)[0]
        assert "host_replaced" not in proposed and proposed["ai_proposal"] == "ssh 192.0.2.20"
    finally:
        device.close()


def test_a_refused_replacement_sends_nothing_to_the_device(tmp_path):
    device = FakeDevice(prompt="core-sw01# ", kind="telnet")
    from tests.safety.gate.run_support import make_run_gate
    from tests.safety.gate.test_hop_gate import scope

    world = make_run_gate(device, tmp_path, hop=scope(), devices=_devices_with_serial())
    try:
        result = world.run(step("ssh Console1", "core1"))
        assert result.status is not RunStatus.HOP_SENT
        assert result.stop.code == reasons.HOP_ADDRESS_UNUSABLE
        assert device.link.lines == []
    finally:
        device.close()


# ---- 画面・CLI ----


HOP = port.HopView("core1", "web01", "本番", "ssh web01", True, added=("ユーザー",), host_replaced="web01 → 192.0.2.20")


def hop_question(hop=HOP):
    return replace(approval(), hop=hop, commands=("ssh -l admin 192.0.2.20",), send_texts=("ssh -l admin 192.0.2.20",))


def test_the_screen_dict_carries_the_replacement_through_shown():
    view = ai_view.approval_view(hop_question())
    assert view["hop"]["host_replaced"] == "web01 → 192.0.2.20" and view["hop"]["ai_proposal"] == "ssh web01"
    assert view["commands"] == ["ssh -l admin 192.0.2.20"]
    none = ai_view.approval_view(hop_question(replace(HOP, host_replaced="")))
    assert none["hop"]["host_replaced"] == ""
    odd = ai_view.approval_view(hop_question(replace(HOP, host_replaced="a\u202eb → 192.0.2.20")))
    assert "\u202e" not in odd["hop"]["host_replaced"] and "\\u202e" in odd["hop"]["host_replaced"]


def test_the_cli_text_shows_the_replacement_line_and_the_new_heading():
    text = render_gate.render_approval(hop_question())
    assert "行き先の名前を、機器一覧に登録したアドレスに置き換えました：web01 → 192.0.2.20" in text
    assert "AI の案（アドレスに置き換える前）：ssh web01" in text
    assert "ssh -l admin 192.0.2.20" in text


def test_the_cli_text_without_a_replacement_keeps_the_old_heading():
    text = render_gate.render_approval(hop_question(replace(HOP, host_replaced="")))
    assert "AI の案（ユーザーを足す前）：ssh web01" in text and "置き換えました" not in text
