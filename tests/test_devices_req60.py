"""REQ-60（中核）：新しい機器の最初の値に全体の既定（config.toml の ``[comfort] default_*``）を使う・機器の安全の表示の引き継ぎの元。

値はすべて架空（アドレスは 192.0.2.0/24）。取り込み（TSV・Excel・書き出したファイル）は対象外（今のまま）。
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.safety.protected import operations
from commandpilot.settings.config import Config, save_config
from commandpilot.settings.devices import editing, model
from commandpilot.settings.devices.editing import NewDeviceDefaults
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from tests.protected_support import ID_A, World, make_device, sample_devices

LOOSE = NewDeviceDefaults(encoding="shift_jis", enter="CRLF", backspace="BS", legacy_ssh=True)


def one_folder() -> DeviceList:
    return DeviceList(roots=[Folder("検証")], devices=[])


def raw(**changes) -> dict:
    base = {"name": "new1", "host": "192.0.2.50", "kind": "ssh", "port": "22", "folder": "検証"}
    base.update(changes)
    return base


def added(devices: DeviceList, fields: dict, defaults: NewDeviceDefaults | None = None) -> Device:
    return editing.add_device(devices, fields, defaults).devices.find_device(fields["name"])


# ---- 新しい機器の最初の値 ----
def test_new_device_raw_uses_the_defaults_for_the_four_fields_and_nothing_else():
    values = editing.new_device_raw(one_folder(), LOOSE)
    assert (values["encoding"], values["enter"], values["backspace"], values["legacy_ssh"]) == ("shift_jis", "CRLF", "BS", True)
    plain = editing.new_device_raw(one_folder())
    for key in plain:
        if key not in ("encoding", "enter", "backspace", "legacy_ssh"):
            assert values[key] == plain[key], key


def test_without_defaults_the_first_values_are_the_fixed_ones_as_before():
    values = editing.new_device_raw(one_folder())
    assert (values["encoding"], values["enter"], values["backspace"], values["legacy_ssh"]) == ("utf-8", "CR", "DEL", False)
    assert editing.new_device_raw(one_folder(), NewDeviceDefaults()) == values
    device = added(one_folder(), raw())
    assert (device.encoding, device.enter, device.backspace, device.legacy_ssh) == ("utf-8", "CR", "DEL", False)


def test_a_device_added_without_those_fields_gets_the_defaults():
    device = added(one_folder(), raw(), LOOSE)
    assert (device.encoding, device.enter, device.backspace, device.legacy_ssh) == ("shift_jis", "CRLF", "BS", True)


def test_values_passed_in_are_stronger_than_the_defaults():
    device = added(one_folder(), raw(encoding="euc-jp", enter="LF", backspace="DEL", legacy_ssh="false"), LOOSE)
    assert (device.encoding, device.enter, device.backspace, device.legacy_ssh) == ("euc-jp", "LF", "DEL", False)
    partly = added(one_folder(), raw(enter="LF"), LOOSE)
    assert (partly.encoding, partly.enter, partly.backspace, partly.legacy_ssh) == ("shift_jis", "LF", "BS", True)


@pytest.mark.parametrize("kind, host, extra", [("telnet", "192.0.2.51", {}), ("serial", "COM3", {})])
def test_legacy_ssh_default_only_works_for_ssh_devices(kind, host, extra):
    device = added(one_folder(), raw(kind=kind, host=host, port="", **extra), LOOSE)
    assert device.legacy_ssh is False
    assert (device.encoding, device.enter, device.backspace) == ("shift_jis", "CRLF", "BS")  # あとの3つは効く


def test_copy_and_edit_do_not_follow_the_defaults():
    start = DeviceList(roots=[Folder("検証")], devices=[make_device("sw1", ("検証",), host="192.0.2.11")])
    copy = editing.duplicate_device(start, "sw1", "sw1-copy").devices.find_device("sw1-copy")
    assert (copy.encoding, copy.enter, copy.backspace, copy.legacy_ssh) == ("utf-8", "CR", "DEL", False)
    edited = editing.update_device(start, "sw1", {"host": "192.0.2.12"}).devices.find_device("sw1")
    assert (edited.encoding, edited.enter, edited.backspace, edited.legacy_ssh) == ("utf-8", "CR", "DEL", False)
    # parse_device は、直す元（base）があるとき defaults を使わない
    base = start.find_device("sw1")
    parsed = editing.parse_device({"host": "192.0.2.13"}, start, original="sw1", base=base, defaults=LOOSE)
    assert (parsed.encoding, parsed.enter, parsed.backspace, parsed.legacy_ssh) == ("utf-8", "CR", "DEL", False)


def test_a_device_made_earlier_does_not_change_when_the_defaults_change():
    first = editing.add_device(one_folder(), raw(name="a1")).devices
    second = editing.add_device(first, raw(name="b1", host="192.0.2.52"), LOOSE).devices
    assert second.find_device("a1").encoding == "utf-8" and second.find_device("a1").legacy_ssh is False
    assert second.find_device("b1").encoding == "shift_jis" and second.find_device("b1").legacy_ssh is True


# ---- config.toml から作る ----
def test_the_defaults_come_from_config_toml(tmp_path: Path):
    world = World(tmp_path)
    config = Config()
    save_config(replace(config, comfort=replace(config.comfort, default_encoding="euc-jp", default_enter="LF",
                                                default_backspace="BS", default_legacy_ssh=True)), world.config_file)
    assert operations.new_device_defaults(world.paths) == NewDeviceDefaults("euc-jp", "LF", "BS", True)


def test_without_a_config_file_the_defaults_are_the_fixed_values(tmp_path: Path):
    world = World(tmp_path)
    assert not world.config_file.exists()
    assert operations.new_device_defaults(world.paths) == NewDeviceDefaults()
    assert operations.new_device_defaults(replace(world.paths, config_file=None)) == NewDeviceDefaults()


def test_a_broken_config_file_is_the_same_unreadable_error_as_other_device_edits(tmp_path: Path):
    world = World(tmp_path)
    world.settings_dir.mkdir(parents=True)
    world.config_file.write_text("[comfort\n", encoding="utf-8")
    with pytest.raises(operations.ChangeError) as caught:
        operations.new_device_defaults(world.paths)
    assert caught.value.code == "config_error" and "設定ファイルが読めない" in caught.value.message


# ---- 機器の安全の表示：引き継ぎの元 ----
def effective_of(tmp_path: Path, mutate=None):
    world = World(tmp_path)
    devices = sample_devices()
    if mutate is not None:
        mutate(devices)
    world.write_devices(devices)
    world.confirm_everything()
    return world.effective()


def test_the_device_safety_view_names_the_folder_each_value_came_from(tmp_path: Path):
    def mutate(devices: DeviceList) -> None:
        tokyo = devices.folder(("東京",))
        tokyo.must_approve["outbound"] = False
        tokyo.llm_profiles = model.permission_of([ID_A])
        hq = devices.folder(("東京", "本社"))
        hq.host_key_auto_accept = True
        hq.must_approve["dangerous"] = True

    effective = effective_of(tmp_path, mutate)
    view = operations.device_safety_view(effective, effective.devices.find_device("core1"))
    assert view["folder"] == "東京/本社/コア"
    assert view["llm_source"] == "東京" and view["llm_source_label"] == "東京"
    by_item = {row["item"]: row for row in view["must_approve"]}
    assert by_item["outbound"]["source_label"] == "東京" and by_item["outbound"]["on"] is False
    assert by_item["dangerous"]["source_label"] == "東京/本社" and by_item["dangerous"]["on"] is True
    assert by_item["unknown"]["source"] == "" and by_item["unknown"]["source_label"] == "組み込みの初期値（オン）"
    assert view["host_key_source"] == "東京/本社" and view["host_key_source_label"] == "東京/本社"
    assert view["host_key_auto_accept"] is True


def test_the_device_safety_view_shows_global_and_built_in_origins_when_no_folder_sets_the_value(tmp_path: Path):
    effective = effective_of(tmp_path)
    view = operations.device_safety_view(effective, effective.devices.find_device("osaka1"))
    assert view["llm_source"] == "" and view["llm_source_label"] == "全体の既定（許可しない）"
    assert view["host_key_source"] == "" and view["host_key_source_label"] == "全体の設定"
    assert all(row["source"] == "" and row["source_label"] == "組み込みの初期値（オン）" for row in view["must_approve"])
    # 今の欄は、そのまま残っている
    assert {"llm_profiles", "llm_text", "must_approve", "host_key_auto_accept", "pending"} <= set(view)
    assert view["llm_text"] == "許可なし"


def test_the_device_origin_is_the_same_as_the_folder_settings_window_for_the_devices_folder(tmp_path: Path):
    def mutate(devices: DeviceList) -> None:
        devices.folder(("東京",)).must_approve["unknown"] = False
        devices.folder(("東京", "本社")).llm_profiles = model.PERMISSION_NONE
        devices.folder(("東京", "本社", "コア")).host_key_auto_accept = False

    world = World(tmp_path)
    devices = sample_devices()
    mutate(devices)
    world.write_devices(devices)
    world.confirm_everything()
    effective = world.effective()
    for name in ("core1", "hq1", "osaka1"):
        device = effective.devices.find_device(name)
        device_view = operations.device_safety_view(effective, device)
        folder_view = operations.folder_settings_view(world.paths, None, model.folder_text(device.folder))
        assert device_view["llm_source_label"] == folder_view["llm_profiles"]["source_label"], name
        assert device_view["host_key_source_label"] == folder_view["host_key_auto_accept"]["source_label"], name
        assert [row["source_label"] for row in device_view["must_approve"]] == [
            row["source_label"] for row in folder_view["must_approve"]], name


def test_inherited_sources_follow_the_chain_from_parent_to_child():
    parent = Folder("親", host_key_auto_accept=False)
    child = Folder("子")
    sources = operations.inherited_sources([parent, child])
    assert sources["host_key_auto_accept"] == ("親", "親")
    assert sources["llm_profiles"] == ("", "全体の既定（許可しない）")
    assert sources["must_approve"]["unknown"] == ("", "組み込みの初期値（オン）")
    grand = Folder("孫", host_key_auto_accept=True)
    assert operations.inherited_sources([parent, child, grand])["host_key_auto_accept"] == ("親/子/孫", "親/子/孫")


def test_a_new_device_does_not_start_in_the_serial_folder():
    """最初から置いてある「シリアル」は、新しい機器の初めのフォルダにしない（ほかに無ければ空。画面が新しいフォルダを作ってもらう）。"""
    from commandpilot.settings.devices.model import DeviceList, Folder

    serial = Folder("シリアル")
    assert editing.new_device_raw(DeviceList(roots=[serial]))["folder"] == ""
    with pytest.raises(editing.EditError) as caught:
        editing.add_device(DeviceList(roots=[serial]), {"name": "a", "host": "192.0.2.1", "folder": ""})
    assert set(caught.value.errors) == {"folder"}  # フォルダが空のままでは、何も保存しない
    assert editing.new_device_raw(DeviceList(roots=[serial, Folder("東京")]))["folder"] == "東京"
