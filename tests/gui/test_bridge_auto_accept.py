"""ホスト鍵が違っても自動で許可する設定（REQ-25。ADR-0027 決定6）。偽の SSH サーバー（127.0.0.1）。値はすべて架空。

全体の設定（config.toml の [safety] host_key_auto_accept）を既定にし、フォルダごとに inherit・true・false で上書きできる。
オンのフォルダの機器で鍵が違ったら、記録を新しい鍵に差し替えてつなぐ（監査ログに host_key_auto_accepted。枠とタイトルに「ホストキーを自動で受け入れ済み」）。
初めての鍵には効かない。踏み台は、鍵が違った段の機器が入っているフォルダの設定で決める。手で下げた設定は、画面で確かめるまで効かない。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.safety.audit import AuditError, verify_audit_log
from commandpilot.settings.config import Config, Safety, save_config
from commandpilot.settings.credentials.book import CredentialBook
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import save_devices
from commandpilot.terminal.hostkeys import HostKeyInfo
from commandpilot.terminal.known_hosts import load_known_hosts
from commandpilot.terminal.link import host_key_info_from_pkey
from commandpilot.terminal.ssh_errors import ChangedHostKey, StageInfo
from tests.gui.helpers import Rig, confirm_file_values, wait_for
from tests.terminal.fake_ssh_hosts import PASSWORD, USERNAME, FakeSshHost, make_key, record_host_key


@pytest.fixture
def hosts():
    made: list[FakeSshHost] = []

    def make(**options) -> FakeSshHost:
        # 機器一覧の機器は、保存した資格情報（write_files が置く "lab"）で入る。窓は出さず、none も送らない（REQ-55）
        host = FakeSshHost(**options)
        made.append(host)
        return host

    yield make
    for host in made:
        host.close()


@pytest.fixture
def rigs(tmp_path: Path):
    made: list[Rig] = []

    def make(**options) -> Rig:
        options.setdefault("credentials_file", tmp_path / "settings" / "credentials.toml")  # 資格情報の置き場所
        r = Rig(tmp_path, **options)
        made.append(r)
        return r

    yield make
    for r in made:
        r.close()


CREDENTIAL = "lab"  # 機器に付ける資格情報の名前（保存したパスワードで入る。パスワードは架空の値）


def ssh_device(name: str, host: FakeSshHost, folder: tuple[str, ...], **extra) -> Device:
    extra.setdefault("credential", CREDENTIAL)
    return Device(name=name, host="127.0.0.1", kind="ssh", port=host.port, username=USERNAME, encoding="utf-8",
                  hostname=None, folder=folder, **extra)


def write_files(tmp_path: Path, folders: list[Folder], devices: list[Device], *, global_auto: bool = False,
                confirm: bool = True) -> Path:
    path = tmp_path / "settings" / "devices.json"
    save_devices(path, DeviceList(roots=folders, devices=devices))
    if devices:  # 資格情報は、画面で確かめた記録を書く前に置く
        CredentialBook(tmp_path / "settings" / "credentials.toml", path).add(CREDENTIAL, USERNAME, "password", PASSWORD)
    save_config(Config(safety=Safety(host_key_auto_accept=global_auto)), tmp_path / "settings" / "config.toml")
    if confirm:
        confirm_file_values(tmp_path, path)  # 画面で確かめた記録
    return path


def change_key(host: FakeSshHost) -> HostKeyInfo:
    host.replace_host_key(make_key("ed25519"))
    return host_key_info_from_pkey(host.host_key)


def auto_lines(r: Rig) -> list[dict]:
    return [e for e in (json.loads(x) for x in r.audit_file.read_text("utf-8").splitlines()) if e["kind"] == "host_key_auto_accepted"]


def adhoc(host: FakeSshHost, **extra) -> dict:
    return {"kind": "ssh", "host": "127.0.0.1", "port": str(host.port), "username": USERNAME, "password": PASSWORD,
            "columns": 80, "rows": 24, **extra}


def by_device(name: str) -> dict:
    return {"device_name": name, "columns": 80, "rows": 24}


# ---- その場で打つ接続：全体の設定 ----


def test_the_global_setting_on_connects_through_a_changed_key_and_leaves_an_audit_record(tmp_path, hosts, rigs):
    host = hosts()
    write_files(tmp_path, [Folder("検証")], [], global_auto=True)
    r = rigs()
    record_host_key(r.known_hosts, host)
    old = host_key_info_from_pkey(host.host_key)
    new = change_key(host)
    result = r.api.connect(adhoc(host))
    assert result["ok"] is True
    assert result["title"] == f"127.0.0.1 - SSH [ホストキー自動受け入れ：オン] [ホストキーを自動で受け入れ済み]"
    assert result["marks"] == ["ホストキー自動受け入れ：オン", "ホストキーを自動で受け入れ済み"] and result["lowered"] == "ホストキー自動受け入れ：オン　ホストキーを自動で受け入れ済み"
    assert len(result["auto_accepted"]) == 1 and "段目" not in result["auto_accepted"][0] and "127.0.0.1:" in result["auto_accepted"][0]
    # 記録は新しい鍵に差し替わった
    record = load_known_hosts(r.known_hosts).get(f"127.0.0.1:{host.port}")
    assert record is not None and record.fingerprint == new.fingerprint and record.fingerprint != old.fingerprint
    # 監査ログ：古い指紋と新しい指紋。機器一覧に無い接続であることも書く。host_key_replaced（人が確かめた記録）は書かない
    [line] = auto_lines(r)
    assert line["actor"]["entrance"] == "gui"
    assert line["payload"] == {"target": f"127.0.0.1:{host.port}", "key_type": new.key_type, "fingerprint": new.fingerprint,
                               "old_key_type": old.key_type, "old_fingerprint": old.fingerprint, "device": None,
                               "stage": f"127.0.0.1:{host.port}", "in_device_list": False}
    assert [e["kind"] for e in map(json.loads, r.audit_file.read_text("utf-8").splitlines())][-1] == "host_key_auto_accepted"
    assert verify_audit_log(r.audit_file).status == "ok" and PASSWORD not in r.audit_file.read_text("utf-8")
    notices = [n for n in r.screen.of("notice") if n["code"] == "host_key_auto_accepted"]
    assert len(notices) == 1 and old.fingerprint in notices[0]["message"] and new.fingerprint in notices[0]["message"]
    again = r.api.connect(adhoc(host))  # 差し替わったので、次は何も起きない
    assert again["ok"] is True and again["auto_accepted"] == [] and "ホストキーを自動で受け入れ済み" not in again["title"]
    assert len(auto_lines(r)) == 1


def test_the_connection_that_was_auto_accepted_can_be_used_by_the_ai(tmp_path, hosts, rigs):
    host = hosts()
    write_files(tmp_path, [Folder("検証")], [], global_auto=True)
    r = rigs()
    record_host_key(r.known_hosts, host)
    change_key(host)
    result = r.api.connect(adhoc(host))
    assert result["ok"] is True
    session = r.session_of(result["generation"])
    session.begin_ai_turn()  # AI の番を始められる（自動で許可した接続でも、AI は止まらない）
    assert wait_for(lambda: r.screen.of("title"))
    assert r.screen.of("title")[-1]["title"] == "127.0.0.1 - SSH [AI 実行中] [ホストキー自動受け入れ：オン] [ホストキーを自動で受け入れ済み]"


def test_with_the_default_setting_a_changed_key_is_still_refused_and_offers_the_replace_door(tmp_path, hosts, rigs):
    host = hosts()
    write_files(tmp_path, [Folder("検証")], [])
    r = rigs()
    record_host_key(r.known_hosts, host)
    new = change_key(host)
    result = r.api.connect(adhoc(host))
    assert result["ok"] is False and result["code"] == "host_key_changed" and result["replace_available"] is True
    assert result["new_fingerprint"] == new.fingerprint
    assert not r.audit_file.exists() or auto_lines(r) == []


def test_a_first_key_is_not_accepted_automatically_even_when_the_global_setting_is_on(tmp_path, hosts, rigs):
    host = hosts()
    write_files(tmp_path, [Folder("検証")], [], global_auto=True)
    r = rigs()
    result = r.api.connect(adhoc(host))
    assert result["ok"] is False and result["code"] == "host_key_unknown" and result["passcode"]
    assert not r.known_hosts.exists() and host.auth_log == []
    assert not r.audit_file.exists() or auto_lines(r) == []


def test_a_global_setting_edited_by_hand_does_not_take_effect_until_it_is_confirmed(tmp_path, hosts, rigs):
    host = hosts()
    path = write_files(tmp_path, [Folder("検証")], [], global_auto=True, confirm=False)  # 手で true にしただけ
    r = rigs()
    record_host_key(r.known_hosts, host)
    change_key(host)
    result = r.api.connect(adhoc(host))
    assert result["ok"] is False and result["code"] == "host_key_changed"
    assert r.api.app_info()["manual_edit_count"] >= 1 and path.exists()
    confirm_file_values(tmp_path)  # 画面で確かめた
    assert r.api.connect(adhoc(host))["ok"] is True


def test_the_audit_failure_refuses_without_replacing(tmp_path, hosts, rigs, monkeypatch):
    host = hosts()
    write_files(tmp_path, [Folder("検証")], [], global_auto=True)
    r = rigs()
    record_host_key(r.known_hosts, host)
    old = host_key_info_from_pkey(host.host_key)
    change_key(host)

    def boom(kind, **fields):
        raise AuditError("write_failed", "監査ログに書けません")

    monkeypatch.setattr(r.api._audit, "record", boom)
    result = r.api.connect(adhoc(host))
    assert result["ok"] is False and result["code"] == "audit_error" and "自動で受け入れていません" in result["message"]
    assert load_known_hosts(r.known_hosts).get(f"127.0.0.1:{host.port}").fingerprint == old.fingerprint  # type: ignore[union-attr]


def test_without_an_audit_log_place_the_auto_accept_cannot_run(tmp_path, hosts, rigs):
    host = hosts()
    write_files(tmp_path, [Folder("検証")], [], global_auto=True)
    r = rigs()
    record_host_key(r.known_hosts, host)
    api_without_audit = Rig(tmp_path / "other", audit_file=None, config_file=tmp_path / "settings" / "config.toml")
    try:
        record_host_key(api_without_audit.known_hosts, host)
        change_key(host)
        result = api_without_audit.api.connect(adhoc(host))
    finally:
        api_without_audit.close()
    assert result["ok"] is False  # 記録（監査ログ）が無いので、自動許可は効かない（初期値）か、書けないので断る


# ---- 機器一覧の機器：フォルダの設定と引き継ぎ ----


def test_a_device_in_a_folder_that_is_on_connects_and_writes_the_device_and_the_list_flag(tmp_path, hosts, rigs):
    host = hosts()
    write_files(tmp_path, [Folder("検証", host_key_auto_accept=True)], [ssh_device("sw1", host, ("検証",))])
    path = tmp_path / "settings" / "devices.json"
    r = rigs(devices_file=path)
    record_host_key(r.known_hosts, host, device="sw1")
    old = host_key_info_from_pkey(host.host_key)
    new = change_key(host)
    result = r.api.connect(by_device("sw1"))
    assert result["ok"] is True and result["title"] == "sw1 - SSH [ホストキー自動受け入れ：オン] [ホストキーを自動で受け入れ済み]"
    [line] = auto_lines(r)
    assert line["payload"]["device"] == "sw1" and line["payload"]["in_device_list"] is True
    assert (line["payload"]["old_fingerprint"], line["payload"]["fingerprint"]) == (old.fingerprint, new.fingerprint)
    record = load_known_hosts(r.known_hosts).get(f"127.0.0.1:{host.port}")
    assert record is not None and record.device == "sw1" and record.fingerprint == new.fingerprint


def test_a_folder_set_to_false_refuses_even_when_the_global_setting_is_on(tmp_path, hosts, rigs):
    host = hosts()
    write_files(tmp_path, [Folder("検証", host_key_auto_accept=False)], [ssh_device("sw1", host, ("検証",))], global_auto=True)
    r = rigs(devices_file=tmp_path / "settings" / "devices.json")
    record_host_key(r.known_hosts, host, device="sw1")
    old = host_key_info_from_pkey(host.host_key)
    change_key(host)
    result = r.api.connect(by_device("sw1"))
    assert result["ok"] is False and result["code"] == "host_key_changed" and result["replace_available"] is True
    assert not r.audit_file.exists() or auto_lines(r) == []
    assert load_known_hosts(r.known_hosts).get(f"127.0.0.1:{host.port}").fingerprint == old.fingerprint  # type: ignore[union-attr]


def test_a_folder_set_to_true_connects_even_when_the_global_setting_is_off(tmp_path, hosts, rigs):
    host = hosts()
    write_files(tmp_path, [Folder("検証", host_key_auto_accept=True)], [ssh_device("sw1", host, ("検証",))], global_auto=False)
    r = rigs(devices_file=tmp_path / "settings" / "devices.json")
    record_host_key(r.known_hosts, host, device="sw1")
    change_key(host)
    assert r.api.connect(by_device("sw1"))["ok"] is True


def test_a_child_folder_inherits_the_parent_and_the_global_setting_is_the_top(tmp_path, hosts, rigs):
    host_child, host_other, host_top = hosts(), hosts(), hosts()
    parent = Folder("本社", host_key_auto_accept=True, children=[Folder("コア")])
    other_parent = Folder("支社", host_key_auto_accept=False, children=[Folder("コア")])
    top = Folder("最上位")  # 最上位まで引き継ぐ：全体の設定（オン）
    write_files(tmp_path, [parent, other_parent, top], [
        ssh_device("child", host_child, ("本社", "コア")), ssh_device("other", host_other, ("支社", "コア")),
        ssh_device("top", host_top, ("最上位",))], global_auto=True)
    r = rigs(devices_file=tmp_path / "settings" / "devices.json")
    for name, host in (("child", host_child), ("other", host_other), ("top", host_top)):
        record_host_key(r.known_hosts, host, device=name)
        change_key(host)
    assert r.api.connect(by_device("child"))["ok"] is True  # 親（本社）がオン
    refused = r.api.connect(by_device("other"))
    assert refused["ok"] is False and refused["code"] == "host_key_changed"  # 親（支社）がオフ：全体のオンより親が優先
    assert r.api.connect(by_device("top"))["ok"] is True  # 全体の設定
    assert sorted(line["payload"]["device"] for line in auto_lines(r)) == ["child", "top"]


def test_a_folder_value_edited_by_hand_does_not_take_effect_until_it_is_confirmed(tmp_path, hosts, rigs):
    host = hosts()
    write_files(tmp_path, [Folder("検証", host_key_auto_accept=True)], [ssh_device("sw1", host, ("検証",))], confirm=False)
    r = rigs(devices_file=tmp_path / "settings" / "devices.json")
    record_host_key(r.known_hosts, host, device="sw1")
    change_key(host)
    result = r.api.connect(by_device("sw1"))
    assert result["ok"] is False and result["code"] == "host_key_changed"
    assert r.api.app_info()["manual_edit_count"] >= 1


# ---- 踏み台：段ごとに、その段の機器のフォルダの設定 ----


def jump_files(tmp_path: Path, jump: FakeSshHost, target: FakeSshHost, *, jump_auto, target_auto) -> Path:
    folders = [Folder("踏み台", host_key_auto_accept=jump_auto), Folder("本番", host_key_auto_accept=target_auto)]
    devices = [ssh_device("jump1", jump, ("踏み台",)), ssh_device("target", target, ("本番",), jump_hosts=("jump1",))]
    return write_files(tmp_path, folders, devices)


def prepare_jump(tmp_path, hosts, rigs, *, jump_auto, target_auto, change_jump=True, change_target=True):
    jump, target = hosts(relay=True), hosts()
    path = jump_files(tmp_path, jump, target, jump_auto=jump_auto, target_auto=target_auto)
    r = rigs(devices_file=path)
    record_host_key(r.known_hosts, jump, device="jump1")
    record_host_key(r.known_hosts, target, device="target")
    if change_jump:
        change_key(jump)
    if change_target:
        change_key(target)
    return r, jump, target


def test_each_jump_stage_uses_the_folder_of_its_own_device(tmp_path, hosts, rigs):
    r, jump, target = prepare_jump(tmp_path, hosts, rigs, jump_auto=True, target_auto=True)
    result = r.api.connect(by_device("target"))
    assert result["ok"] is True and len(result["auto_accepted"]) == 2
    stages = [line["payload"]["stage"] for line in auto_lines(r)]
    assert ["1/2段目" in stages[0], "2/2段目" in stages[1]] == [True, True]
    assert [line["payload"]["device"] for line in auto_lines(r)] == ["jump1", "target"]


def test_a_jump_stage_that_is_off_refuses_at_that_stage_even_if_the_target_is_on(tmp_path, hosts, rigs):
    r, jump, target = prepare_jump(tmp_path, hosts, rigs, jump_auto=False, target_auto=True)
    result = r.api.connect(by_device("target"))
    assert result["ok"] is False and result["code"] == "host_key_changed"
    assert result["stage"]["index"] == 1 and "jump1" in result["stage"]["label"] and result["type_name"] == "jump1"
    assert not r.audit_file.exists() or auto_lines(r) == []  # 途中の踏み台は、最終の機器の設定では許可しない


def test_the_target_stage_that_is_off_refuses_after_the_jump_stage_was_accepted(tmp_path, hosts, rigs):
    r, jump, target = prepare_jump(tmp_path, hosts, rigs, jump_auto=True, target_auto=False)
    result = r.api.connect(by_device("target"))
    assert result["ok"] is False and result["code"] == "host_key_changed"
    assert result["stage"]["index"] == 2 and result["type_name"] == "target"
    assert [line["payload"]["device"] for line in auto_lines(r)] == ["jump1"]  # 1段目だけ自動で許可した（記録に残る）


def test_a_stage_whose_key_did_not_change_is_not_touched(tmp_path, hosts, rigs):
    r, jump, target = prepare_jump(tmp_path, hosts, rigs, jump_auto=True, target_auto=True, change_jump=False)
    result = r.api.connect(by_device("target"))
    assert result["ok"] is True and len(result["auto_accepted"]) == 1
    assert [line["payload"]["device"] for line in auto_lines(r)] == ["target"]


# ---- 1回の接続で各段1回まで ----


def test_the_retry_happens_once_per_stage(tmp_path, hosts, rigs):
    host = hosts()
    write_files(tmp_path, [Folder("検証")], [], global_auto=True)
    calls: list[int] = []
    holder: dict = {}

    def opener(target, **kwargs):
        calls.append(1)
        record = load_known_hosts(holder["rig"].known_hosts).get(f"127.0.0.1:{host.port}")
        fresh = host_key_info_from_pkey(make_key("ed25519"))  # 何度つないでも、また違う鍵が来る
        stage = StageInfo(1, 1, f"127.0.0.1:{host.port}", f"127.0.0.1:{host.port}")
        raise ChangedHostKey(stage, expected_fingerprint=record.fingerprint, actual_fingerprint=fresh.fingerprint,  # type: ignore[union-attr]
                             known_hosts=holder["rig"].known_hosts, host_key=fresh, expected_key_type=record.key_type)  # type: ignore[union-attr]

    r = rigs(opener=opener)
    holder["rig"] = r
    record_host_key(r.known_hosts, host)
    result = r.api.connect(adhoc(host))
    assert result["ok"] is False and result["code"] == "host_key_changed" and len(calls) == 2  # 1回目 → 差し替え → 2回目で断る
    assert len(auto_lines(r)) == 1
