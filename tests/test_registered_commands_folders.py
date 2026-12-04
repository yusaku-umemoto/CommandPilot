"""フォルダごとの登録コマンド：devices.json の欄・引き継ぎ・同じ名前は近いフォルダが勝つ・兄弟へ漏れない（REQ-26）。値はすべて架空。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import (
    DevicesFileError,
    FolderNotFoundError,
    load_devices,
    save_devices,
    to_data,
    update_folder_commands,
)
from commandpilot.settings.registered.available import ORIGIN_GLOBAL, available_for
from commandpilot.settings.registered.model import RegisteredCommand


def c(name: str, body: str = "show version", **kw) -> RegisteredCommand:
    return RegisteredCommand(name=name, body=body, **kw)


def tree() -> DeviceList:
    core = Folder("コア", commands=(c("コアだけ"), c("共通", "show core")))
    hq = Folder("本社", commands=(c("本社だけ"), c("共通", "show hq")), children=[core])
    tokyo = Folder("東京", commands=(c("東京だけ"),), children=[hq])
    osaka = Folder("大阪", commands=(c("大阪だけ"), c("共通", "show osaka")))
    return DeviceList(
        roots=[tokyo, osaka],
        devices=[
            Device("core1", "192.0.2.10", "ssh", 22, "admin", "utf-8", None, ("東京", "本社", "コア")),
            Device("hq1", "192.0.2.11", "ssh", 22, "admin", "utf-8", None, ("東京", "本社")),
            Device("osaka1", "198.51.100.5", "telnet", 23, None, "utf-8", None, ("大阪",)),
        ],
    )


# ---- 読み書き ----


def test_the_folder_field_is_written_only_when_it_has_commands():
    data = to_data(DeviceList(roots=[Folder("東京"), Folder("大阪", commands=(c("a"),))]))
    assert "commands" not in data["folders"][0]
    assert data["folders"][1]["commands"] == [{"name": "a", "body": "show version", "mode": "prompt"}]


def test_a_file_without_the_field_reads_as_no_commands_and_the_version_stays_one(tmp_path: Path):
    path = tmp_path / "devices.json"
    save_devices(path, DeviceList(roots=[Folder("東京")]))
    assert "commands" not in path.read_text("utf-8")
    loaded = load_devices(path)
    assert loaded.roots[0].commands == () and json.loads(path.read_text("utf-8"))["schema_version"] == "1"


def test_round_trip_keeps_the_commands_and_the_other_fields(tmp_path: Path):
    path = tmp_path / "devices.json"
    original = tree()
    original.roots[0].llm_profiles = model.PERMISSION_NONE
    original.roots[0].host_key_auto_accept = True
    save_devices(path, original)
    loaded = load_devices(path)
    assert loaded == original
    assert loaded.chain(("東京", "本社", "コア"))[-1].commands[1] == c("共通", "show core")  # type: ignore[index]


@pytest.mark.parametrize("commands, where", [
    ([{"name": "a"}], "folders[0].commands[0].body"),
    ([{"name": "a", "body": "b", "mode": "wait"}], "folders[0].commands[0].wait_seconds"),
    ([{"name": "a", "body": "b", "zzz": 1}], "folders[0].commands[0].zzz"),
    ([{"name": "a", "body": "b"}, {"name": "A", "body": "c"}], "commands[1].name"),
    ("nope", "folders[0].commands"),
])
def test_a_bad_commands_field_names_the_place(tmp_path: Path, commands, where):
    path = tmp_path / "devices.json"
    save_devices(path, DeviceList(roots=[Folder("東京")]))
    data = json.loads(path.read_text("utf-8"))
    data["folders"][0]["commands"] = commands
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(DevicesFileError) as info:
        load_devices(path)
    assert where in str(info.value)


def test_saving_a_folder_with_duplicate_names_is_refused(tmp_path: Path):
    with pytest.raises(DevicesFileError):
        save_devices(tmp_path / "devices.json", DeviceList(roots=[Folder("東京", commands=(c("a"), c("A")))]))


def test_the_commands_survive_other_writes_that_load_and_save_the_list(tmp_path: Path):
    """取り込み・資格情報の名前の変更・保護された設定の変更は、読んだ一覧を書き戻す。この欄はそのまま残る。"""
    path = tmp_path / "devices.json"
    save_devices(path, tree())
    loaded = load_devices(path)
    loaded.roots[1].host_key_auto_accept = False
    save_devices(path, loaded)
    assert load_devices(path).roots[1].commands == tree().roots[1].commands


def test_update_folder_commands_changes_only_that_folder(tmp_path: Path):
    path = tmp_path / "devices.json"
    original = tree()
    original.roots[0].llm_profiles = model.PERMISSION_NONE
    save_devices(path, original)
    result = update_folder_commands(path, ("東京", "本社"), lambda items: (*items, c("足した")))
    assert [x.name for x in result] == ["本社だけ", "共通", "足した"]
    after = load_devices(path)
    expected = tree()
    expected.roots[0].llm_profiles = model.PERMISSION_NONE
    expected.roots[0].children[0].commands = result
    assert after == expected  # ほかのフォルダ・機器・保護された値はそのまま


def test_update_folder_commands_for_a_missing_folder_changes_nothing(tmp_path: Path):
    path = tmp_path / "devices.json"
    save_devices(path, tree())
    before = path.read_bytes()
    with pytest.raises(FolderNotFoundError):
        update_folder_commands(path, ("東京", "無い"), lambda items: items)
    assert path.read_bytes() == before


# ---- 使える一覧 ----


def names(items) -> list[str]:
    return [i.command.name for i in items]


def test_a_child_folder_inherits_the_parent_lists_and_the_global_list():
    devices = tree()
    global_commands = (c("全体だけ"), c("共通", "show global"))
    available = available_for(global_commands, devices, devices.find_device("core1"))
    by_origin = {(i.command.name, i.origin) for i in available.visible}
    assert by_origin == {("全体だけ", ORIGIN_GLOBAL), ("東京だけ", "東京"), ("本社だけ", "東京/本社"),
                         ("コアだけ", "東京/本社/コア"), ("共通", "東京/本社/コア")}


def test_the_same_name_nearest_folder_wins_and_the_hidden_ones_say_who_hid_them():
    devices = tree()
    global_commands = (c("共通", "show global"),)
    available = available_for(global_commands, devices, devices.find_device("core1"))
    winner = available.find("共通")
    assert winner is not None and winner.origin == "東京/本社/コア" and winner.command.body == "show core"
    hidden = {(i.origin, i.hidden_by) for i in available.hidden}
    assert hidden == {(ORIGIN_GLOBAL, "東京/本社/コア"), ("東京/本社", "東京/本社/コア")}
    assert all(i.hidden for i in available.hidden) and not any(i.hidden for i in available.visible)
    # 本社の機器では、本社のものが勝つ（コアのものは見えない）
    hq = available_for(global_commands, devices, devices.find_device("hq1"))
    assert hq.find("共通").origin == "東京/本社" and "コアだけ" not in names(hq.visible)  # type: ignore[union-attr]


def test_the_match_ignores_case_in_names():
    devices = DeviceList(roots=[Folder("東京", commands=(c("Show", "x"),))],
                         devices=[Device("d", "192.0.2.1", "ssh", 22, "u", "utf-8", None, ("東京",))])
    available = available_for((c("SHOW", "g"),), devices, devices.find_device("d"))
    assert names(available.visible) == ["Show"] and names(available.hidden) == ["SHOW"]


def test_a_sibling_folder_does_not_leak():
    devices = tree()
    osaka = available_for((), devices, devices.find_device("osaka1"))
    assert set(names(osaka.visible)) == {"大阪だけ", "共通"} and osaka.find("共通").command.body == "show osaka"  # type: ignore[union-attr]
    core = available_for((), devices, devices.find_device("core1"))
    assert "大阪だけ" not in names(core.visible)


def test_without_a_device_only_the_global_list_is_used():
    devices = tree()
    available = available_for((c("全体だけ"),), devices, None)
    assert names(available.visible) == ["全体だけ"] and available.hidden == ()
    assert available.visible[0].is_global
    assert available_for((c("a"),), None, None).find("A") is not None


def test_visible_order_is_global_first_then_far_to_near():
    devices = tree()
    available = available_for((c("全体だけ"),), devices, devices.find_device("core1"))
    assert [i.origin for i in available.visible] == [ORIGIN_GLOBAL, "東京", "東京/本社", "東京/本社/コア", "東京/本社/コア"]
