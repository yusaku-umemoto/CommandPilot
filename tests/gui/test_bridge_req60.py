"""REQ-60（画面の口）：新しい機器の最初の値は全体の既定（config.toml の ``[comfort] default_*``）・作った後の機器は既定を変えても変わらない・
機器の窓の安全の表示に引き継ぎの元が出る。値はすべて架空。窓は開かない。"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import load_devices, save_devices
from tests.gui.helpers import Rig, confirm_file_values

DEFAULTS = {"default_encoding": "shift_jis", "default_enter": "CRLF", "default_backspace": "BS", "default_legacy_ssh": True}


def make(name: str, folder: tuple[str, ...] = ("検証",), host: str = "192.0.2.10", **kw) -> Device:
    base = dict(username="admin", encoding="utf-8", hostname=None, kind="ssh", port=22)
    base.update(kw)
    return Device(name=name, host=host, folder=folder, **base)


def fields(**changes) -> dict:
    base = {"name": "new1", "host": "192.0.2.50", "kind": "ssh", "port": "22", "folder": "検証"}
    base.update(changes)
    return base


@pytest.fixture
def rig(tmp_path: Path):
    made: list[Rig] = []

    def build(devices: list[Device] | None = None, roots: list[Folder] | None = None) -> Rig:
        path = tmp_path / "settings" / "devices.json"
        save_devices(path, DeviceList(roots=roots if roots is not None else [Folder("検証", children=[Folder("下")]), Folder("別")],
                                      devices=devices if devices is not None else [make("sw-a", host="192.0.2.11")]))
        confirm_file_values(tmp_path, devices_file=path)
        r = Rig(tmp_path, devices_file=path)
        made.append(r)
        return r

    yield build
    for r in made:
        r.close()


def devices_of(r: Rig) -> DeviceList:
    return load_devices(r.api._devices_file)


def triple(device: Device) -> tuple:
    return device.encoding, device.enter, device.backspace, device.legacy_ssh


def test_the_new_device_window_starts_with_the_global_defaults(rig):
    r = rig()
    assert r.api.comfort_extra_save(DEFAULTS)["ok"] is True
    detail = r.api.device_detail("")
    assert detail["ok"] is True and detail["new"] is True and detail["safety"] is None
    f = detail["fields"]
    assert (f["encoding"], f["enter"], f["backspace"], f["legacy_ssh"]) == ("shift_jis", "CRLF", "BS", True)


def test_the_new_device_window_without_a_config_file_starts_with_the_fixed_values(rig):
    r = rig()
    assert not r.config_file.exists()
    f = r.api.device_detail("")["fields"]
    assert (f["encoding"], f["enter"], f["backspace"], f["legacy_ssh"]) == ("utf-8", "CR", "DEL", False)


def test_an_existing_device_window_shows_the_device_values_not_the_defaults(rig):
    r = rig()
    r.api.comfort_extra_save(DEFAULTS)
    f = r.api.device_detail("sw-a")["fields"]
    assert (f["encoding"], f["enter"], f["backspace"], f["legacy_ssh"]) == ("utf-8", "CR", "DEL", False)


def test_saving_a_new_device_without_the_four_fields_puts_the_defaults_in(rig):
    r = rig()
    r.api.comfort_extra_save(DEFAULTS)
    saved = r.api.device_save(None, fields())
    assert saved["ok"] is True and saved["applied"] is True
    assert triple(devices_of(r).find_device("new1")) == ("shift_jis", "CRLF", "BS", True)


def test_the_values_the_screen_sends_win_over_the_defaults(rig):
    r = rig()
    r.api.comfort_extra_save(DEFAULTS)
    r.api.device_save(None, fields(encoding="utf-8", enter="LF", backspace="DEL", legacy_ssh=False))
    assert triple(devices_of(r).find_device("new1")) == ("utf-8", "LF", "DEL", False)


def test_the_legacy_ssh_default_does_not_reach_a_telnet_device(rig):
    r = rig()
    r.api.comfort_extra_save(DEFAULTS)
    r.api.device_save(None, fields(kind="telnet", port="23"))
    assert triple(devices_of(r).find_device("new1")) == ("shift_jis", "CRLF", "BS", False)


def test_changing_the_defaults_later_changes_neither_devices_json_nor_the_device_window_of_a_made_device(rig, tmp_path):
    r = rig()
    r.api.comfort_extra_save({"default_encoding": "euc-jp", "default_enter": "LF"})
    r.api.device_save(None, fields(name="old1"))
    before = (tmp_path / "settings" / "devices.json").read_bytes()
    old_window = r.api.device_detail("old1")["fields"]
    assert old_window["encoding"] == "euc-jp"
    r.api.comfort_extra_save(DEFAULTS)  # 接続タブの保存と同じ口
    assert (tmp_path / "settings" / "devices.json").read_bytes() == before  # 機器一覧は書き換わらない
    assert r.api.device_detail("old1")["fields"] == old_window
    assert triple(devices_of(r).find_device("old1")) == ("euc-jp", "LF", "DEL", False)
    r.api.device_save(None, fields(name="next1", host="192.0.2.51"))  # 次に足す機器だけが新しい既定
    assert triple(devices_of(r).find_device("next1")) == ("shift_jis", "CRLF", "BS", True)
    assert triple(devices_of(r).find_device("old1")) == ("euc-jp", "LF", "DEL", False)


def test_editing_a_device_does_not_follow_the_defaults(rig):
    r = rig()
    r.api.comfort_extra_save(DEFAULTS)
    r.api.device_save("sw-a", {"host": "192.0.2.99"})
    assert triple(devices_of(r).find_device("sw-a")) == ("utf-8", "CR", "DEL", False)
    r.api.device_duplicate("sw-a", "sw-copy")
    assert triple(devices_of(r).find_device("sw-copy")) == ("utf-8", "CR", "DEL", False)


def test_an_unreadable_config_file_stops_the_new_device_window_and_the_save_without_writing(rig, tmp_path):
    r = rig()
    r.config_file.parent.mkdir(parents=True, exist_ok=True)
    r.config_file.write_text("[comfort\n", encoding="utf-8")
    before = (tmp_path / "settings" / "devices.json").read_bytes()
    window = r.api.device_detail("")
    assert window["ok"] is False and window["code"] == "config_error"
    saved = r.api.device_save(None, fields())
    assert saved["ok"] is False and saved["code"] == "config_error"
    assert (tmp_path / "settings" / "devices.json").read_bytes() == before


def test_the_device_window_safety_view_names_where_each_value_came_from(rig):
    devices = [make("sw-a", ("検証", "下"), host="192.0.2.11")]
    roots = [Folder("検証", host_key_auto_accept=False, children=[Folder("下")]), Folder("別")]
    roots[0].must_approve["outbound"] = False
    r = rig(devices, roots)
    safety = r.api.device_detail("sw-a")["safety"]
    assert safety["folder"] == "検証/下"
    by_item = {row["item"]: row for row in safety["must_approve"]}
    assert by_item["outbound"]["source_label"] == "検証" and by_item["outbound"]["on"] is False  # フォルダ
    assert by_item["dangerous"]["source_label"] == "組み込みの初期値（オン）"  # 組み込みの初期値
    assert safety["host_key_source_label"] == "検証"
    assert safety["llm_source_label"] == "全体の既定（許可しない）"
    other = rig([make("sw-b", ("別",), host="192.0.2.12")])
    assert other.api.device_detail("sw-b")["safety"]["host_key_source_label"] == "全体の設定"  # 全体
