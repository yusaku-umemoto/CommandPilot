"""devices.json の読み書き（REQ-16）。値はすべて架空。"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import DevicesFileError, devices_path, load_devices, save_devices, to_data
from commandpilot.settings.paths import Locations

ID_A = "a" * 32


def _sample() -> DeviceList:
    core = Folder("コア", llm_profiles=model.PERMISSION_NONE, must_approve={**{i: "inherit" for i in model.MUST_APPROVE_ITEMS}, "dangerous": False})
    hq = Folder("本社", llm_profiles=model.permission_of([ID_A, "default"]), children=[core])
    tokyo = Folder("東京", must_approve={**{i: "inherit" for i in model.MUST_APPROVE_ITEMS}, "outbound": True}, children=[hq])
    osaka = Folder("大阪")
    return DeviceList(
        roots=[tokyo, osaka],
        devices=[
            Device("core1", "192.0.2.10", "ssh", 22, "admin", "utf-8", "core-sw1", ("東京", "本社", "コア")),
            Device("old-sw", "198.51.100.5", "telnet", 23, None, "shift_jis", None, ("東京", "本社")),
            Device("console1", "usb:0403:6001:ABC123", "serial", 9600, None, "euc-jp", None, ("大阪",)),
        ],
    )


def _valid() -> dict:
    return json.loads(json.dumps(to_data(_sample())))


def _write(path: Path, data) -> Path:
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def test_round_trip(tmp_path: Path):
    path = tmp_path / "settings" / "devices.json"  # 設定のフォルダが無くても作る
    original = _sample()
    save_devices(path, original)
    loaded = load_devices(path)
    assert loaded == original
    assert to_data(loaded) == to_data(original)
    # 往復の後も効く値が同じ
    assert loaded.effective_llm_profiles(loaded.devices[0]) == ()
    assert loaded.effective_llm_profiles(loaded.devices[1]) == (ID_A, "default")
    assert loaded.effective_must_approve(loaded.devices[0])["dangerous"] is False


def test_file_shape_and_formatting(tmp_path: Path):
    path = tmp_path / "devices.json"
    save_devices(path, _sample())
    text = path.read_text(encoding="utf-8")
    assert text.endswith("\n")
    assert "東京/本社/コア" in text  # 日本語はそのまま
    assert '\n  "schema_version": "1"' in text  # 字下げ2
    data = json.loads(text)
    assert list(data) == ["schema_version", "folders", "devices"]
    assert data["schema_version"] == "1"
    folder = data["folders"][0]
    # login_prompts は REQ-23、host_key_auto_accept は REQ-25（書くときは全部書く）
    assert list(folder) == ["name", "llm_profiles", "must_approve", "folders", "login_prompts", "host_key_auto_accept"]
    assert folder["host_key_auto_accept"] == "inherit"
    assert folder["llm_profiles"] == "inherit"
    assert list(folder["must_approve"]) == ["unknown", "outbound", "disconnect_risk", "dangerous", "hop"]
    assert folder["must_approve"]["outbound"] is True
    assert folder["folders"][0]["llm_profiles"] == [ID_A, "default"]
    assert folder["folders"][0]["folders"][0]["llm_profiles"] == "none"
    assert list(data["devices"][0]) == [
        "name", "host", "kind", "port", "username", "encoding", "hostname", "folder",
        "key_file", "jump_hosts", "keepalive", "legacy_ssh",  # REQ-17：書くときは全部書く
        "data_bits", "parity", "stop_bits", "flow_control", "dtr", "rts",  # REQ-18：シリアルの欄も全部書く
        "enter", "backspace",  # REQ-20：端末の欄も全部書く
        "credential", "login_prompts",  # REQ-23：自動ログインの欄も全部書く
        "no_resize_notice",  # REQ-31：窓の大きさを知らせない（null・true・false）
        "shell", "no_marker",  # REQ-42：シェルの種類・目印を使わない
        "platform",  # REQ-47：機種（linux・cisco-ios）
        "hop_vrf", "hop_source",  # REQ-67：乗り込むときの VRF・送り元
    ]
    assert [d["name"] for d in data["devices"]] == ["core1", "old-sw", "console1"]  # 足した順


def test_missing_file_is_empty_list_and_is_not_created(tmp_path: Path):
    path = tmp_path / "settings" / "devices.json"
    loaded = load_devices(path)
    assert loaded == DeviceList()
    assert not path.exists()
    assert not path.parent.exists()


def test_devices_path_is_directly_under_settings_dir(tmp_path: Path):
    locations = Locations(tmp_path / "s", tmp_path / "s" / "config.toml", tmp_path / "d")
    assert devices_path(locations) == tmp_path / "s" / "devices.json"


def test_empty_list_round_trip(tmp_path: Path):
    path = tmp_path / "devices.json"
    save_devices(path, DeviceList())
    assert load_devices(path) == DeviceList()


def test_unknown_top_level_field(tmp_path: Path):
    data = _valid()
    data["extra"] = 1
    with pytest.raises(DevicesFileError, match="extra"):
        load_devices(_write(tmp_path / "devices.json", data))


def test_unknown_folder_field(tmp_path: Path):
    data = _valid()
    data["folders"][0]["folders"][0]["color"] = "red"
    with pytest.raises(DevicesFileError, match=r"folders\[0\]\.folders\[0\]\.color"):
        load_devices(_write(tmp_path / "devices.json", data))


def test_unknown_device_field_names_the_place(tmp_path: Path):
    data = _valid()
    data["devices"][1]["password"] = "x"
    with pytest.raises(DevicesFileError, match=r"devices\[1\]\.password"):
        load_devices(_write(tmp_path / "devices.json", data))


def test_unknown_must_approve_item(tmp_path: Path):
    data = _valid()
    data["folders"][0]["must_approve"]["other"] = True
    with pytest.raises(DevicesFileError, match=r"must_approve\.other"):
        load_devices(_write(tmp_path / "devices.json", data))


@pytest.mark.parametrize("version", ["2", 1, None, "1.0"])
def test_schema_version_mismatch(tmp_path: Path, version):
    data = _valid()
    data["schema_version"] = version
    with pytest.raises(DevicesFileError, match="schema_version"):
        load_devices(_write(tmp_path / "devices.json", data))


def test_missing_schema_version(tmp_path: Path):
    data = _valid()
    del data["schema_version"]
    with pytest.raises(DevicesFileError, match="schema_version"):
        load_devices(_write(tmp_path / "devices.json", data))


@pytest.mark.parametrize(
    ("edit", "place"),
    [
        (lambda d: d["devices"][0].pop("hostname"), r"devices\[0\]\.hostname"),
        (lambda d: d["folders"][0].pop("must_approve"), r"folders\[0\]\.must_approve"),
        (lambda d: d["folders"][0]["must_approve"].pop("unknown"), r"must_approve\.unknown"),
        (lambda d: d["devices"][2].__setitem__("kind", "rsh"), r"devices\[2\]\.kind"),
        (lambda d: d["devices"][0].__setitem__("kind", 3), r"devices\[0\]\.kind"),
        (lambda d: d["devices"][0].__setitem__("encoding", "utf8"), r"devices\[0\]\.encoding"),
        (lambda d: d["devices"][0].__setitem__("port", "22"), r"devices\[0\]\.port"),
        (lambda d: d["devices"][0].__setitem__("port", True), r"devices\[0\]\.port"),
        (lambda d: d["devices"][0].__setitem__("port", 70000), r"devices\[0\]\.port"),
        (lambda d: d["devices"][0].__setitem__("username", 5), r"devices\[0\]\.username"),
        (lambda d: d["devices"][0].__setitem__("host", ""), r"devices\[0\]\.host"),
        (lambda d: d["devices"][2].__setitem__("host", "usb:0403:6001"), r"devices\[2\]\.host"),
        (lambda d: d["devices"][0].__setitem__("folder", "大阪/無い"), r"devices\[0\]\.folder"),
        (lambda d: d["devices"][0].__setitem__("folder", "東京//本社"), r"devices\[0\]\.folder"),
        (lambda d: d["devices"][0].__setitem__("folder", ""), r"devices\[0\]\.folder"),
        (lambda d: d["folders"][0].__setitem__("name", ""), r"folders\[0\]\.name"),
        (lambda d: d["folders"][0].__setitem__("name", "a/b"), r"folders\[0\]\.name"),
        (lambda d: d["folders"][0].__setitem__("llm_profiles", "everything"), r"folders\[0\]\.llm_profiles"),
        (lambda d: d["folders"][0].__setitem__("llm_profiles", []), r"folders\[0\]\.llm_profiles"),
        (lambda d: d["folders"][0].__setitem__("llm_profiles", ["bad"]), r"folders\[0\]\.llm_profiles"),
        (lambda d: d["folders"][0].__setitem__("llm_profiles", [ID_A, ID_A]), r"folders\[0\]\.llm_profiles"),
        (lambda d: d["folders"][0].__setitem__("llm_profiles", 1), r"folders\[0\]\.llm_profiles"),
        (lambda d: d["folders"][0]["must_approve"].__setitem__("outbound", "on"), r"must_approve\.outbound"),
        (lambda d: d["folders"][0]["must_approve"].__setitem__("outbound", 1), r"must_approve\.outbound"),
        (lambda d: d["folders"][0].__setitem__("folders", None), r"folders\[0\]\.folders"),
        (lambda d: d.__setitem__("devices", {}), r"devices"),
        (lambda d: d["devices"].__setitem__(0, "x"), r"devices\[0\]"),
    ],
)
def test_bad_values_name_the_place(tmp_path: Path, edit, place):
    data = _valid()
    edit(data)
    with pytest.raises(DevicesFileError, match=place):
        load_devices(_write(tmp_path / "devices.json", data))


def test_device_with_unknown_folder_and_duplicate_names(tmp_path: Path):
    data = _valid()
    data["devices"][0]["folder"] = "存在しない"
    with pytest.raises(DevicesFileError, match="一覧にないフォルダ"):
        load_devices(_write(tmp_path / "devices.json", data))
    data = _valid()
    data["devices"][1]["name"] = "CORE1"  # 大文字小文字だけ違う
    with pytest.raises(DevicesFileError, match=r"devices\[1\]\.name"):
        load_devices(_write(tmp_path / "devices.json", data))
    data = _valid()
    data["folders"][0]["folders"].append(copy.deepcopy(data["folders"][0]["folders"][0]))  # 兄弟で同じフォルダ名
    with pytest.raises(DevicesFileError, match="フォルダの名前が重なって"):
        load_devices(_write(tmp_path / "devices.json", data))


def test_not_json_not_utf8_and_not_object(tmp_path: Path):
    path = tmp_path / "devices.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(DevicesFileError, match="JSON として読めません"):
        load_devices(path)
    path.write_bytes("{}".encode("utf-16"))
    with pytest.raises(DevicesFileError, match="UTF-8"):
        load_devices(path)
    path.write_bytes("あ".encode("shift_jis"))
    with pytest.raises(DevicesFileError, match="UTF-8"):
        load_devices(path)
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(DevicesFileError, match="一番外"):
        load_devices(path)


def test_error_messages_do_not_contain_file_values(tmp_path: Path):
    data = _valid()
    data["devices"][0]["host"] = "secret host value"
    with pytest.raises(DevicesFileError) as info:
        load_devices(_write(tmp_path / "devices.json", data))
    assert "secret" not in str(info.value)


def test_values_are_normalized_when_read(tmp_path: Path):
    data = _valid()
    data["devices"][0]["kind"] = "SSH"
    data["devices"][0]["encoding"] = "UTF-8"
    data["devices"][2]["host"] = "usb:0ABC:FFEE:AB"
    loaded = load_devices(_write(tmp_path / "devices.json", data))
    assert loaded.devices[0].kind == "ssh"
    assert loaded.devices[0].encoding == "utf-8"
    assert loaded.devices[2].host == "usb:0abc:ffee:AB"


def test_save_leaves_no_temp_file(tmp_path: Path):
    path = tmp_path / "settings" / "devices.json"
    save_devices(path, _sample())
    save_devices(path, _sample())
    assert sorted(p.name for p in path.parent.iterdir()) == ["devices.json"]


def test_save_failure_keeps_old_file_and_removes_temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    path = tmp_path / "devices.json"
    save_devices(path, _sample())
    before = path.read_bytes()

    def boom(src, dst):
        raise OSError(13, "denied")

    monkeypatch.setattr("commandpilot.settings.devices.store.os.replace", boom)
    changed = _sample()
    changed.devices.pop()
    with pytest.raises(DevicesFileError, match="書けません"):
        save_devices(path, changed)
    assert path.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["devices.json"]


def test_save_refuses_inconsistent_list(tmp_path: Path):
    path = tmp_path / "devices.json"
    broken = _sample()
    broken.devices.append(Device("x", "192.0.2.1", "ssh", 22, None, "utf-8", None, ("無い",)))
    with pytest.raises(DevicesFileError):
        save_devices(path, broken)
    assert not path.exists()


# ---- REQ-25：フォルダのホスト鍵の自動許可 ----


def test_host_key_auto_accept_can_be_left_out_and_then_inherits(tmp_path: Path):
    data = _valid()
    for folder in data["folders"]:
        folder.pop("host_key_auto_accept", None)
    loaded = load_devices(_write(tmp_path / "devices.json", data))
    assert all(f.host_key_auto_accept == "inherit" for f in loaded.roots)


@pytest.mark.parametrize("value", [True, False, "inherit"])
def test_host_key_auto_accept_round_trips(tmp_path: Path, value):
    devices = _sample()
    devices.roots[0].children[0].host_key_auto_accept = value
    path = tmp_path / "devices.json"
    save_devices(path, devices)
    assert json.loads(path.read_text("utf-8"))["folders"][0]["folders"][0]["host_key_auto_accept"] == value
    assert load_devices(path).roots[0].children[0].host_key_auto_accept == value


@pytest.mark.parametrize("value", ["true", 1, None, "yes", []])
def test_a_bad_host_key_auto_accept_is_an_error_with_the_place(tmp_path: Path, value):
    data = _valid()
    data["folders"][0]["host_key_auto_accept"] = value
    with pytest.raises(DevicesFileError, match=r"folders\[0\]\.host_key_auto_accept"):
        load_devices(_write(tmp_path / "devices.json", data))
