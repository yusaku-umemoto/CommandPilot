"""機種 cisco-ios の CLI と調査の流れの準備（REQ-47・REQ-48）。値はすべて架空。機器は偽の端末、LLM は偽の接続だけを使う。

1回目（REQ-47）の終わりには ``profiles/cisco-ios.toml`` が無く、cisco-ios の機器で調査の流れを始めるとつなぐ前に止まっていた。
2回目（REQ-48）でファイルを置いたので、cisco-ios の機器でも流れが通る。
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from commandpilot.cli.main import main
from commandpilot.flows import investigate_setup
from commandpilot.settings.paths import ENV_DATA, Locations
from tests.test_cli_flow_investigate import investigate, make_rig


def run_rules(argv: list[str], data: Path):
    out, err = io.StringIO(), io.StringIO()
    code = main(argv, environ={ENV_DATA: str(data)}, stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def rigs():
    made = []

    def make(tmp_path: Path, **options):
        rig = make_rig(tmp_path, **options)
        made.append(rig)
        return rig

    yield make
    for rig in made:
        rig.device.close()


def set_platform(rig, platform: str) -> None:
    path = rig.root / "devices.json"
    data = json.loads(path.read_text("utf-8"))
    for item in data["devices"]:
        item["platform"] = platform
    path.write_text(json.dumps(data, ensure_ascii=False), "utf-8")


# ---- rules check ----


def test_rules_check_accepts_cisco_ios(tmp_path):
    code, out, err = run_rules(["rules", "check", "sh run", "--os", "cisco-ios"], tmp_path)
    assert code == 0 and err == ""
    assert "分類: 参照系" in out and "cisco-ios.yaml" in out
    code, out, _ = run_rules(["rules", "check", "wr e", "--os", "cisco-ios"], tmp_path)
    assert code == 0 and "分類: 危険" in out
    code, out, _ = run_rules(["rules", "check", "copy run tftp://192.0.2.10/x", "--os", "cisco-ios", "--json"], tmp_path)
    data = json.loads(out)
    assert data["category"] == "change" and "external_send" in data["marks"]


def test_rules_check_still_refuses_an_unknown_os_and_the_default_is_linux(tmp_path):
    code, out, err = run_rules(["rules", "check", "ls", "--os", "windows"], tmp_path)
    assert code == 2 and out == "" and "この OS の一覧はまだありません（使えるのは linux・cisco-ios）" in err
    code, out, _ = run_rules(["rules", "check", "reload"], tmp_path)  # 既定は linux：reload は Linux の一覧に無い
    assert code == 0 and "分類: 分類不明" in out


def test_rules_check_reads_a_file_of_cisco_lines(tmp_path):
    path = tmp_path / "lines.txt"
    path.write_text("# 架空の例\nshow version\nreload\n", encoding="utf-8")
    code, out, _ = run_rules(["rules", "check", "--file", str(path), "--os", "cisco-ios"], tmp_path)
    assert code == 0 and "参照系" in out and "危険" in out


def test_rules_check_uses_the_user_cisco_rules(tmp_path):
    directory = tmp_path / "user-rules"
    directory.mkdir()
    (directory / "cisco-ios.yaml").write_text("version: 1\ndanger:\n  - {words: \"snmp-server community\"}\n", encoding="utf-8")
    code, out, _ = run_rules(["rules", "check", "snmp-server community x", "--os", "cisco-ios"], tmp_path)
    assert code == 0 and "分類: 危険" in out and "user-rules/cisco-ios.yaml" in out


# ---- 調査の流れ ----


def test_a_linux_device_still_investigates(rigs, tmp_path):
    rig = rigs(tmp_path)
    code, out, err = rig.run(investigate())
    assert code == 0, err
    assert len(rig.opened_calls) == 1


CISCO_SCRIPTS = {
    "terminal length 0": {"output": ""},
    "show version": {"output": "Cisco IOS Software, Version 15.9(3)M\r\n"},
    "show ip interface brief": {"output": "Interface IP-Address Status\r\nGigabitEthernet0/1 192.0.2.1 up\r\n"},
    "show clock": {"output": "10:00:00.000 UTC Wed Nov 18 2026\r\n"},
}


def test_flow_run_investigate_works_for_a_cisco_device_and_sends_the_base_commands_without_a_marker(rigs, tmp_path):
    """1回目は流れの設定（cisco-ios.toml）が無くて、つなぐ前に止まっていた。2回目でファイルを置いたので動く（REQ-48）。"""
    rig = rigs(tmp_path, scripts=CISCO_SCRIPTS)
    set_platform(rig, "cisco-ios")
    code, out, err = rig.run(investigate())
    assert code == 0, err
    assert len(rig.opened_calls) == 1 and "【結論】" in out
    assert rig.sent_lines() == ["terminal length 0", "show version"]  # 目印は付かない
    assert [call["機種"] for call in rig.brain.of("next_step")] == ["cisco-ios", "cisco-ios"]  # 事実が無いうちの1周目の「十分」は断られる（REQ-56）


def test_the_screen_preparation_for_a_cisco_device_gets_the_cisco_list_and_the_flow_profile(rigs, tmp_path):
    rig = rigs(tmp_path)
    locations = Locations(rig.root, rig.root / "config.toml", rig.root / "data")
    linux = investigate_setup.prepare(locations, device_name="core1", ask="状態を調べて", profile_id=None)
    assert isinstance(linux, investigate_setup.Prepared) and linux.rules.os_kind == "linux" and linux.flow_profile.name == "linux"
    set_platform(rig, "cisco-ios")
    result = investigate_setup.prepare(locations, device_name="core1", ask="状態を調べて", profile_id=None)
    assert isinstance(result, investigate_setup.Prepared)
    assert result.rules.os_kind == "cisco-ios" and result.rules.network is not None
    assert result.flow_profile.name == "cisco-ios"
    assert result.flow_profile.base_info == ("terminal length 0", "show version")
