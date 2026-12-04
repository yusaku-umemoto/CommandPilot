"""接続欄から直接つないだシリアルのタブで AI を使う（REQ-80。ADR-0041。gui/ai_pane.py）。

偽の端末（機器）＋偽の LLM だけを使う（画面は開かない。本物の機器・LLM・外のネットワークには接続しない）。値はすべて架空。
"""

from __future__ import annotations

import json

import pytest

from commandpilot.gui import ai_pane
from commandpilot.safety.audit import AuditError, read_audit_log
from commandpilot.settings.devices.model import AlwaysApprove
from commandpilot.settings.paths import audit_log_path
from tests.flows.investigate_support import Brain, plan, sent_commands, sufficient
from tests.gui.ai_support import FakeTarget, make_ai_rig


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


CISCO_PROMPT = "R1# "
CISCO_SCRIPTS = {
    "terminal length 0": {"output": ""},
    "show version": {"output": "Cisco IOS Software, Version 15.9(3)M\r\nR1 uptime is 3 days\r\n"},
    "show ip interface brief": {"output": "Interface IP-Address Status\r\nGigabitEthernet0/1 192.0.2.1 up\r\n"},
}


def task_rows(rig) -> list[dict]:
    files = rig.task_files()
    assert len(files) == 1
    return [json.loads(line) for line in files[0].read_text("utf-8").splitlines()]


def audit_entries(rig, kind: str):
    return [entry for entry in read_audit_log(audit_log_path(rig.locations)).entries if entry.kind == kind]


# ---- 使えるタブか ----


def test_a_direct_serial_tab_can_use_the_ai_pane_and_the_choices_come_from_the_serial_folder(rigs):
    rig = rigs()
    _device, target = rig.new_serial_device()
    found = rig.panes.options(target)
    assert found["ok"] is True
    assert [choice["id"] for choice in found["choices"]] == ["default"]  # 使えるプロファイルは「シリアル」フォルダの許可から出る
    assert found["serial"] == {"port": "COM3", "baud": 9600, "platform_guess": "cisco-ios", "prompt_name": "core-sw01"}  # 推した機種とプロンプトの名前（画面を読むだけ）


def test_without_permission_the_current_guide_for_the_serial_folder_is_returned(rigs):
    rig = rigs(serial_folder="inherit")
    device, target = rig.new_serial_device()
    found = rig.panes.options(target)
    assert found["ok"] is False and found["code"] == "folder_no_llm_permission"
    assert found["folder"] == "シリアル" and found["open_safety"] is True  # 全体の既定を引き継いでいるので、「安全」タブも開ける
    started = rig.panes.start(target, "調べてください", platform="cisco-ios")
    assert started["ok"] is False and started["code"] == "folder_no_llm_permission"
    assert sent_commands(device) == [] and rig.task_files() == []
    assert rigs(serial_folder=None).panes.options(rig.new_serial_device()[1])["open_safety"] is False  # 許可なしを書いてあるときは、そのフォルダで直す


def test_a_missing_serial_folder_refuses_without_writing_anything(rigs):
    rig = rigs(serial_folder="absent")
    device, target = rig.new_serial_device()
    found = rig.panes.options(target)
    assert found["ok"] is False and found["code"] == "serial_folder_missing"
    assert "『シリアル』フォルダがありません" in found["message"] and "何も送っていません" in found["message"]
    started = rig.panes.start(target, "調べてください", platform="cisco-ios")
    assert started["code"] == "serial_folder_missing"
    assert sent_commands(device) == [] and rig.task_files() == [] and audit_entries(rig, "direct_serial_policy_applied") == []


def test_a_direct_ssh_or_telnet_tab_is_still_refused_as_before(rigs):
    rig = rigs()
    device, _ = rig.new_device()
    adhoc = FakeTarget(1, device, device_name="", in_device_list=False)
    for target in (adhoc, FakeTarget(1, device, device_name="", in_device_list=False, serial_port="", serial_baud=0)):
        assert rig.panes.options(target)["code"] == ai_pane.CODE_NOT_FROM_LIST
        assert rig.panes.start(target, "調べてください", platform="linux")["code"] == ai_pane.CODE_NOT_FROM_LIST
    assert rig.task_files() == []


def test_the_platform_is_only_looked_at_in_a_direct_serial_tab(rigs):
    rig = rigs(brain=Brain(plans=[sufficient()]))
    device, target = rig.new_device()  # 機器一覧から開いた接続：platform を渡しても見ない（渡さなくても始められる）
    assert rig.panes.start(target, "調べてください", platform="nonsense")["ok"] is True
    rig.events.wait("ai_finished")


# ---- 機種 ----


@pytest.mark.parametrize("platform", [None, "", "windows", 3])
def test_the_investigation_cannot_start_until_a_platform_is_chosen(rigs, platform):
    rig = rigs()
    device, target = rig.new_serial_device()
    refused = rig.panes.start(target, "調べてください", platform=platform)
    assert refused["ok"] is False and refused["code"] == ai_pane.CODE_PLATFORM_REQUIRED
    assert "機種を選んでください" in refused["message"] and "Cisco IOS" in refused["message"]
    assert sent_commands(device) == [] and rig.task_files() == [] and rig.events.items == []
    assert audit_entries(rig, "direct_serial_policy_applied") == []
    assert rig.panes.attach_preview(target, "調べてください", platform=platform)["code"] == ai_pane.CODE_PLATFORM_REQUIRED


def test_cisco_ios_does_not_launch_the_ai_shell_and_the_flow_runs(rigs):
    rig = rigs(brain=Brain(plans=[plan("show ip interface brief"), sufficient(1, 2)]))
    device, target = rig.new_serial_device(CISCO_SCRIPTS, prompt=CISCO_PROMPT)
    started = rig.panes.start(target, "R1 の状態を調べてください", platform="cisco-ios")
    assert started["ok"] is True
    finished = rig.events.wait("ai_finished", gen=1)[0]
    assert finished["outcome"]["exit_code"] == 0
    assert device.link.fixed == []  # AI 用のシェル（Linux だけ）を起動しない
    assert sent_commands(device) == ["terminal length 0", "show version", "show ip interface brief"]


def test_linux_launches_the_ai_shell(rigs):
    rig = rigs(brain=Brain(plans=[plan("df -h"), sufficient(1, 2)]))
    device, target = rig.new_serial_device()
    assert rig.panes.start(target, "調べてください", platform="linux")["ok"] is True
    rig.events.wait("ai_finished", gen=1)
    assert len(device.link.fixed) == 3 and device.link.fixed[-1] == "'exit'"  # 立ち上げ・確かめ・exit


# ---- 作業記録・監査ログ ----


def test_the_task_record_and_the_audit_log_keep_port_baud_prompt_name_and_the_serial_folder(rigs):
    rig = rigs(brain=Brain(plans=[sufficient(1, 2)]))
    device, target = rig.new_serial_device(CISCO_SCRIPTS, prompt=CISCO_PROMPT, port="COM7", baud=115200)
    started = rig.panes.start(target, "調べてください", platform="cisco-ios")
    assert started["ok"] is True
    rig.events.wait("ai_finished")
    first = task_rows(rig)[0]
    assert first["type"] == "request_received" and first["entrance"] == "gui"
    assert first["direct_serial"] is True and first["serial_port"] == "COM7" and first["serial_baud"] == 115200
    assert first["prompt_name"] == "R1" and first["policy_folder"] == "シリアル" and first["platform"] == "cisco-ios"
    assert first["device"] == "R1（シリアル COM7）"
    [entry] = audit_entries(rig, "direct_serial_policy_applied")
    assert entry.entrance == "gui" and entry.task_id == started["task_id"]
    assert entry.payload == {"device": "R1（シリアル COM7）", "port": "COM7", "baud": 115200, "prompt_name": "R1",
                             "folder": "シリアル", "platform": "cisco-ios"}


def test_a_non_direct_tab_has_no_serial_fields_in_the_task_record(rigs):
    rig = rigs(brain=Brain(plans=[sufficient()]))
    _device, target = rig.new_device()
    assert rig.panes.start(target, "調べてください")["ok"]
    rig.events.wait("ai_finished")
    first = task_rows(rig)[0]
    assert "direct_serial" not in first and "serial_port" not in first
    assert audit_entries(rig, "direct_serial_policy_applied") == []


def test_the_investigation_does_not_start_when_the_audit_log_cannot_be_written(rigs, monkeypatch):
    rig = rigs()
    device, target = rig.new_serial_device()
    real = ai_pane.AuditLog.record

    def failing(self, kind, **fields):
        if kind == "direct_serial_policy_applied":
            raise AuditError("write_failed", "書けません")
        return real(self, kind, **fields)

    monkeypatch.setattr(ai_pane.AuditLog, "record", failing)
    refused = rig.panes.start(target, "調べてください", platform="cisco-ios")
    assert refused["ok"] is False and refused["code"] == "audit_error" and "何も送っていません" in refused["message"]
    assert sent_commands(device) == [] and rig.events.of("ai_started") == [] and rig.task_files() == []  # 作業記録も作らない
    assert rig.panes.pane(1).running is False and rig.panes.pane(1).reserved is False


# ---- 常に承認（シリアルのフォルダに覚える） ----


def test_the_standing_approval_is_read_from_the_serial_folder_for_the_direct_tab(rigs):
    entry = AlwaysApprove(("df", "-h"))
    rig = rigs(serial_edit=lambda folder: setattr(folder, "always_approve", (entry,)))
    _device, target = rig.new_serial_device()
    from commandpilot.flows.serial_direct import DirectSerial

    direct = DirectSerial("COM3", 9600, "linux", "core-sw01")
    read = rig.panes._standing_reader(direct, "core-sw01（シリアル COM3）")
    sources = read("core-sw01（シリアル COM3）")
    assert [source.entry for source in sources] == [entry] and sources[0].folder == ("シリアル",)
    assert read("core1") == ()  # 登録した機器（別のフォルダ）には、この覚えは届かない
    plain = rig.panes._standing_reader()
    assert plain("core-sw01（シリアル COM3）") == ()  # 仮の機器を入れなければ、機器一覧には無い（=聞き直す側）


# ---- 状態 ----


def test_the_options_do_not_read_the_screen_while_a_work_is_running(rigs):
    rig = rigs(brain=Brain(plans=[plan("systemctl restart nginx"), sufficient()]))
    device, target = rig.new_serial_device({"systemctl restart nginx": {"output": ""}})
    assert rig.panes.start(target, "調べてください", platform="cisco-ios")["ok"]
    from tests.gui.test_ai_pane import wait_attention

    wait_attention(rig, 1, ai_pane.ATTENTION_APPROVAL)
    found = rig.panes.options(target)
    assert found["ok"] is True and found["running"] is True and found["serial"]["platform_guess"] == ""
    rig.panes.stop(1)
