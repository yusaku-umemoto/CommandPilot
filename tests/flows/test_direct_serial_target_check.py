"""直接つないだシリアルの接続先の確かめ（REQ-80。決定者 2026-11-29。ADR-0016）：調査を始めたときのプロンプトの名前を、その作業のあいだ比べる相手に使う。

途中でケーブルを挿し替えるなどでプロンプトの名前が変わったら、止めて人に聞く（文は「調査を始めたときのプロンプト」）。始めたときに名前が読めなければ、
今と同じく「確かめていない」で進む。偽の端末（機器）＋偽の LLM だけを使う。値は架空。
"""

from __future__ import annotations

import json

import pytest

from commandpilot.flows.serial_direct import DirectSerial, build_device
from commandpilot.safety.gate import port, reasons, target
from commandpilot.safety.gate.gate import SendGate
from commandpilot.safety.gate.port import TargetMismatchQuestion
from commandpilot.safety.gate.result import GateStatus
from commandpilot.safety.protected import guard
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import DeviceList, Folder, LlmPermission
from tests.flows.investigate_support import Brain, plan, sent_commands, sufficient
from tests.gui.ai_support import make_ai_rig
from tests.safety.gate.support import FakeClock, FakeHuman, counter_ids, default_rules, make_gate, make_world, screen, step

CISCO = {
    "terminal length 0": {"output": ""},
    "show version": {"output": "Cisco IOS Software, Version 15.9(3)M\r\n"},
    "show ip interface brief": {"output": "Interface IP-Address Status\r\nGigabitEthernet0/1 192.0.2.1 up\r\n"},
    "show clock": {"output": "10:00:00.000 UTC Wed Nov 18 2026\r\n"},
}


@pytest.fixture
def rigs(tmp_path):
    made = []

    def make(**kw):
        kw.setdefault("serial_folder", ("default",))
        rig = make_ai_rig(tmp_path / f"r{len(made)}", **kw)
        made.append(rig)
        return rig

    yield make
    for rig in made:
        rig.close()


def task_rows(rig) -> list[dict]:
    files = rig.task_files()
    assert len(files) == 1
    return [json.loads(line) for line in files[0].read_text("utf-8").splitlines()]


def gate_for_direct(human, prompt_name: str | None, *, platform: str = 'cisco-ios'):
    """直接つないだシリアルの仮の機器（始めたときのプロンプトの名前が prompt_name。None は読めなかった）を「シリアル」フォルダに置いた送信ゲート。"""
    devices = DeviceList(roots=[Folder('シリアル', llm_profiles=LlmPermission(model.LIST_MODE, ('a' * 32,)))])
    protected, config = make_world(devices=devices)
    device = build_device(DirectSerial('COM3', 9600, platform, prompt_name or ''))
    protected = guard.with_direct_serial(protected, device)
    gate = SendGate(rules=default_rules(), protected=protected, config=config, human=human, clock=FakeClock(), id_factory=counter_ids(), task_id='t')
    return gate, device


def test_another_prompt_name_stops_and_asks_with_the_start_prompt_wording():
    human = FakeHuman(target=None)
    gate, device = gate_for_direct(human, 'C1000')
    result = gate.evaluate(step('show clock', device.name), screen('C2000#'))
    assert result.status is GateStatus.NEEDS_HUMAN and result.stop.code == reasons.TARGET_MISMATCH and result.send == ()
    (question,) = human.of_type(port.TargetMismatchQuestion)
    assert question.registered_host == 'C1000' and question.prompt_host == 'C2000' and question.registered_origin == target.ORIGIN_START_PROMPT
    assert '調査を始めたときのプロンプト: C1000' in result.stop_detail and '機器一覧' not in result.stop_detail
    assert result.target.status == 'mismatch'


def test_the_same_prompt_name_goes_on_and_the_configuration_prompt_matches_too():
    human = FakeHuman()
    gate, device = gate_for_direct(human, 'C1000')
    for line in ('C1000#', 'c1000>', 'C1000(config-if)#'):
        assert gate.evaluate(step('show clock', device.name), screen(line)).ready
    assert human.of_type(port.TargetMismatchQuestion) == []


def test_a_name_that_could_not_be_read_at_the_start_goes_on_as_unverified():
    human = FakeHuman()
    gate, device = gate_for_direct(human, None)
    result = gate.evaluate(step('show clock', device.name), screen('C2000#'))
    assert result.ready and result.target.status == target.UNVERIFIED and human.of_type(port.TargetMismatchQuestion) == []
    assert any('未登録' in note for note in result.notes)  # 今と同じ「確かめていない」の扱い


def test_a_registered_device_still_says_the_device_list_in_the_question():
    human = FakeHuman(target=None)
    gate, _, _ = make_gate(human)
    result = gate.evaluate(step('ls'), screen('other-sw02#'))
    (question,) = human.of_type(port.TargetMismatchQuestion)
    assert question.registered_origin == target.ORIGIN_REGISTERED and '機器一覧: core-sw01.example.local' in result.stop_detail


def test_the_work_compares_against_the_prompt_name_read_at_the_start(rigs):
    rig = rigs(brain=Brain(plans=[plan("show clock"), sufficient(1, 2)]))
    device, target_tab = rig.new_serial_device(CISCO, prompt="R1# ")
    assert rig.panes.start(target_tab, "R1 の時刻を調べてください", platform="cisco-ios")["ok"] is True
    finished = rig.events.wait("ai_finished", gen=1, timeout=20)[0]
    assert finished["outcome"]["end_kind"] == "completed"
    rows = task_rows(rig)
    assert rows[0]["prompt_name"] == "R1"
    judged = [row for row in rows if row["type"] == "gate_judged"]
    assert judged and all(row["hostname"] == "R1" for row in judged)  # 比べる相手は、始めたときのプロンプトの名前（機器一覧の登録ではない）
    assert sent_commands(device) == ["terminal length 0", "show version", "show clock"]


def test_a_prompt_that_changes_during_the_work_stops_it_before_the_next_command(rigs):
    rig = rigs(brain=Brain(plans=[plan("show ip interface brief"), plan("show clock"), sufficient(1, 2)]))
    device, target_tab = rig.new_serial_device(CISCO, prompt="R1# ")
    device.script("show ip interface brief", output="Interface IP-Address Status\r\n", prompt="R2# ")  # この手のあとで、別の機器のプロンプトに変わる（ケーブルの挿し替え）
    assert rig.panes.start(target_tab, "R1 のインタフェースを調べてください", platform="cisco-ios")["ok"] is True
    finished = rig.events.wait("ai_finished", gen=1, timeout=20)[0]
    assert finished["outcome"]["end_kind"] == "needs_human"  # 続けずに、人の判断で止まる
    assert "show clock" not in sent_commands(device)  # 変わったあとの機器へは、次の手を送らない
    stopped = [row for row in task_rows(rig) if row["type"] == "gate_stopped"]
    assert stopped and stopped[0]["reason"] == "prompt_changed"


def test_the_origin_decides_the_words_of_the_question_and_the_labels():
    assert target.registered_label() == "機器一覧" and target.registered_label(target.ORIGIN_START_PROMPT) == "調査を始めたときのプロンプト"
    assert target.registered_label("unknown") == "機器一覧"  # 知らない出どころは、今までの文
    assert TargetMismatchQuestion("d", "x", "y", "line").registered_origin == target.ORIGIN_REGISTERED  # 既定は機器一覧
    from commandpilot.gui import ai_view

    registered = ai_view.target_mismatch_view(TargetMismatchQuestion("core1", "x", "core-sw01", "x# "))
    assert registered["title"] == "接続先が機器一覧と一致しません" and registered["registered_label"] == "機器一覧のホスト名："
    started = ai_view.target_mismatch_view(TargetMismatchQuestion("C1000（シリアル COM3）", "C2000", "C1000", "C2000# ", target.ORIGIN_START_PROMPT))
    assert started["title"] == "接続先が調査を始めたときのプロンプトと一致しません"
    assert started["registered_label"] == "調査を始めたときのプロンプト：" and started["registered_host"] == "C1000" and started["prompt_host"] == "C2000"


def test_the_cli_question_uses_the_same_wording():
    from commandpilot.cli.render_gate import render_target_mismatch

    plain = render_target_mismatch(TargetMismatchQuestion("core1", "x", "core-sw01", "x# "))
    assert "接続先が機器一覧と合いません" in plain and "機器一覧のホスト名：core-sw01" in plain
    started = render_target_mismatch(TargetMismatchQuestion("C1000", "C2000", "C1000", "C2000# ", target.ORIGIN_START_PROMPT))
    assert "接続先が調査を始めたときのプロンプトと合いません" in started and "調査を始めたときのプロンプト：C1000" in started
    assert "機器一覧" not in started
