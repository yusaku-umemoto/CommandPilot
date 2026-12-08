"""機器一覧の編集の計算（settings/devices/editing.py）の REQ-98 の足し分：AI から頼まれて、人が表で確かめた後だけ使う「中身ごとのフォルダの削除」と、その戻し。
画面の ``remove_folder`` は今までどおり、中に機器・フォルダがあれば断る（この試験でも確かめる）。値はすべて架空（アドレスは 192.0.2.0/24・198.51.100.0/24・203.0.113.0/24）。
"""

from __future__ import annotations

import copy

import pytest

from commandpilot.flows import device_edit
from commandpilot.safety.protected import values
from commandpilot.settings.devices import editing, model
from commandpilot.settings.devices.model import LIST_MODE, DeviceList, Folder, LlmPermission, LoginPrompts
from commandpilot.settings.registered.model import RegisteredCommand
from tests.protected_support import make_device

TOKYO = ("東京",)
HQ = ("東京", "本社")
CORE = ("東京", "本社", "コア")
BRANCH = ("東京", "支社")


def world() -> DeviceList:
    """東京（LLM 許可・登録コマンド）> 本社（登録コマンド・自動ログインのパターン）> コア、東京 > 支社、大阪。機器は5台（東京の下に4台、大阪に1台）。"""
    core = Folder("コア")
    hq = Folder("本社", children=[core], commands=(RegisteredCommand("本社の確認", "show clock\n"),),
                login_prompts=LoginPrompts(username=("login:",), password=("Password:",)))
    branch = Folder("支社")
    tokyo = Folder("東京", children=[hq, branch], llm_profiles=LlmPermission(LIST_MODE, ("default",)), commands=(RegisteredCommand("東京の確認", "show version\n"),))
    osaka = Folder("大阪")
    return DeviceList(
        roots=[tokyo, osaka],
        devices=[
            make_device("core1", CORE, host="192.0.2.11"),
            make_device("hq1", HQ, host="192.0.2.12", login_prompts=LoginPrompts(username=("user:",), password=("pass:",))),
            make_device("hq2", HQ, host="192.0.2.13", jump_hosts=("hq1",)),
            make_device("branch1", BRANCH, host="192.0.2.14", port=2222, username="branch-user", credential="branch-cred"),
            make_device("osaka1", ("大阪",), host="198.51.100.5"),
        ],
    )


def names(devices: DeviceList) -> list[str]:
    return sorted(device.name for device in devices.devices)


# ---------------------------------------------------------------- 中身ごとの削除


def test_remove_folder_tree_removes_the_devices_the_sub_folders_and_the_commands_with_the_folder():
    before = world()
    snapshot = copy.deepcopy(before)
    result = editing.remove_folder_tree(before, TOKYO)
    assert before == snapshot  # 渡した機器一覧は直さない（直した写しを返す）
    assert names(result.devices) == ["osaka1"]
    assert [root.name for root in result.devices.roots] == ["大阪"]
    assert result.devices.folder(HQ) is None and result.devices.folder(CORE) is None  # 下のフォルダ（と、その登録コマンド）も一緒に消える
    change = result.change
    assert sorted(change.removed) == ["branch1", "core1", "hq1", "hq2"]
    assert set(change.folders_removed) == {CORE, HQ, BRANCH, TOKYO} and change.folders_removed[-1] == TOKYO
    assert all(len(a) >= len(b) for a, b in zip(change.folders_removed, change.folders_removed[1:], strict=False))  # 深いフォルダが先
    assert sorted(name for name, new in change.edited) == ["branch1", "core1", "hq1", "hq2"] and all(new is None for _name, new in change.edited)
    assert [item.device for item in change.prompts] == ["hq1"] and change.prompts[0].after == LoginPrompts()  # 機器のプロンプトのパターンが消える


def test_remove_folder_tree_works_on_a_lower_folder_and_leaves_the_rest():
    result = editing.remove_folder_tree(world(), HQ)
    assert names(result.devices) == ["branch1", "osaka1"]
    assert result.devices.folder(TOKYO) is not None and result.devices.folder(BRANCH) is not None and result.devices.folder(HQ) is None
    assert result.devices.folder(TOKYO).commands == (RegisteredCommand("東京の確認", "show version\n"),)  # 上のフォルダの登録コマンドは残る


def test_remove_folder_tree_of_an_empty_folder_is_the_same_as_the_screen_remove_folder():
    devices = world()
    tree = editing.remove_folder_tree(devices, BRANCH)
    # 支社には branch1 がいるので、空の別のフォルダで比べる
    empty = editing.add_folder(devices, TOKYO, "予備").devices
    assert editing.remove_folder_tree(empty, (*TOKYO, "予備")).devices == editing.remove_folder(empty, (*TOKYO, "予備")).devices
    assert names(tree.devices) == ["core1", "hq1", "hq2", "osaka1"]


def test_remove_folder_tree_refuses_when_a_device_inside_is_a_jump_host_of_a_device_outside_with_the_screen_reason():
    devices = world()
    outside = [*devices.devices[:-1], make_device("osaka1", ("大阪",), host="198.51.100.5", jump_hosts=("hq1",))]
    devices = DeviceList(roots=devices.roots, devices=outside)
    with pytest.raises(editing.EditError) as tree:
        editing.remove_folder_tree(devices, TOKYO)
    with pytest.raises(editing.EditError) as screen:
        editing.remove_device(devices, "hq1")
    # 画面の機器の削除は踏み台の使い手を全部挙げる（hq2 も）。中身ごとの削除は、一緒に消える使い手（hq2）を除いた、外の使い手だけを挙げる。文の形は同じ
    assert tree.value.code == "in_use" and tree.value.extra["used_by"] == ["osaka1"] and screen.value.extra["used_by"] == ["hq2", "osaka1"]
    assert tree.value.message == screen.value.message.replace("hq2、osaka1", "osaka1")


def test_remove_folder_tree_allows_jump_hosts_used_only_by_devices_that_vanish_too():
    result = editing.remove_folder_tree(world(), HQ)  # hq2 は hq1 を踏み台にしているが、どちらも消える
    assert "hq1" not in names(result.devices) and "hq2" not in names(result.devices)


def test_remove_folder_tree_refuses_the_serial_folder_and_missing_folders():
    devices = DeviceList(roots=[Folder("シリアル"), Folder("大阪")], devices=[])
    with pytest.raises(editing.EditError) as serial:
        editing.remove_folder_tree(devices, ("シリアル",))
    assert serial.value.code == "serial_folder_fixed"
    for missing in ((), ("ない",), ("大阪", "ない")):
        with pytest.raises(editing.EditError) as info:
            editing.remove_folder_tree(devices, missing)
        assert info.value.code == "not_found"


def test_the_screen_remove_folder_still_refuses_a_folder_with_contents():
    devices = world()
    with pytest.raises(editing.EditError) as info:
        editing.remove_folder(devices, TOKYO)
    assert info.value.code == "not_empty" and info.value.extra == {"devices": 4, "folders": 3}
    with pytest.raises(editing.EditError) as sub:
        editing.remove_folder(devices, BRANCH)  # 中に機器があるフォルダも同じ
    assert sub.value.code == "not_empty" and sub.value.extra == {"devices": 1, "folders": 0}


def test_the_screen_remove_folder_changes_nothing_in_the_edit_change_for_the_new_fields():
    devices = editing.add_folder(world(), TOKYO, "予備").devices
    change = editing.remove_folder(devices, (*TOKYO, "予備")).change
    assert change.folder_settings == () and change.restored_devices == ()  # 画面の操作は、AI だけの欄を作らない


# ---------------------------------------------------------------- 消える保護された設定（引き継ぐ以外の値だけ）


def test_only_the_values_other_than_inherit_are_listed_as_protected_settings_that_vanish():
    devices = world()
    found = {change.path: dict(change.items) for change in device_edit.folder_settings_removed(devices, TOKYO)}
    assert set(found) == {TOKYO, HQ}  # コア・支社は、すべて「引き継ぐ」なので出ない
    assert found[TOKYO]["llm_profiles"] == LlmPermission(LIST_MODE, ("default",)) or "llm_profiles" in found[TOKYO]
    assert all(not values.is_neutral(setting, value) for change in device_edit.folder_settings_removed(devices, TOKYO) for setting, value in change.items
               if not setting.startswith("login_prompts"))
    assert found[HQ]["login_prompts.username"] == ["login:"] and found[HQ]["login_prompts.password"] == ["Password:"]
    assert all(setting != "name" for change in device_edit.folder_settings_removed(devices, TOKYO) for setting, _value in change.items)
    assert device_edit.folder_settings_removed(devices, BRANCH) == ()  # 設定の無いフォルダ：確認の窓は要らない
    deepest_first = [change.path for change in device_edit.folder_settings_removed(devices, TOKYO)]
    assert deepest_first == [HQ, TOKYO]  # 深いフォルダが先


# ---------------------------------------------------------------- 戻す


def test_restore_folder_tree_and_devices_bring_back_everything_as_it_was():
    before = world()
    tree = copy.deepcopy(before.folder(TOKYO))
    inside = editing.devices_in_folder(before, TOKYO)
    removed = editing.remove_folder_tree(before, TOKYO).devices
    folder_result = editing.restore_folder_tree(removed, (), tree)
    assert set(folder_result.change.folders_added) == {TOKYO, HQ, CORE, BRANCH} and folder_result.change.folders_added[0] == TOKYO  # 親が先
    restored = folder_result.devices.folder(TOKYO)
    assert restored == before.folder(TOKYO)  # 設定・登録コマンド・下のフォルダごと、同じ形
    assert restored.llm_profiles == LlmPermission(LIST_MODE, ("default",)) and restored.commands == before.folder(TOKYO).commands
    assert folder_result.devices.folder(HQ).login_prompts == LoginPrompts(username=("login:",), password=("Password:",))
    device_result = editing.restore_devices(folder_result.devices, inside)
    assert names(device_result.devices) == names(before)
    for device in before.devices:
        assert device_result.devices.find_device(device.name) == device  # 全部の欄が元のまま（認証情報の名前・ポート・ユーザー名・プロンプトのパターンも）
    assert sorted(device_result.change.added) == sorted(device.name for device in inside)
    assert [item.device for item in device_result.change.prompts] == ["hq1"]


def test_restore_folder_tree_refuses_a_same_named_folder_and_a_missing_parent():
    devices = world()
    tree = copy.deepcopy(devices.folder(BRANCH))
    with pytest.raises(editing.EditError) as same:
        editing.restore_folder_tree(devices, TOKYO, tree)
    assert same.value.code == "duplicate"
    with pytest.raises(editing.EditError) as parent:
        editing.restore_folder_tree(devices, ("ない",), tree)
    assert parent.value.code == "not_found"
    assert devices.folder(BRANCH) is not None  # 渡した機器一覧は直さない


def test_restore_folder_tree_does_not_share_the_saved_tree_with_the_restored_one():
    devices = world()
    tree = copy.deepcopy(devices.folder(BRANCH))
    removed = editing.remove_folder_tree(devices, BRANCH).devices
    restored = editing.restore_folder_tree(removed, TOKYO, tree).devices
    restored.folder(BRANCH).name = "別の名前"
    assert tree.name == "支社"  # 覚えた木は、戻した後に直しても変わらない


def test_restore_devices_refuses_a_same_name_in_any_case_and_a_missing_folder():
    devices = world()
    clash = make_device("HQ1", HQ)
    with pytest.raises(editing.EditError) as same:
        editing.restore_devices(devices, [clash])
    assert same.value.code == "duplicate" and "hq1" in model.name_key("HQ1")
    gone = make_device("lost1", ("消えたフォルダ",))
    with pytest.raises(editing.EditError) as folder:
        editing.restore_devices(devices, [gone])
    assert folder.value.code == "not_found" and "lost1" in folder.value.message
    assert names(devices) == names(world())  # 渡した機器一覧は直さない
