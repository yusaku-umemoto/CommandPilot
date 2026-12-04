"""「シリアル」フォルダ（REQ-80。ADR-0041 決定1）：作る・見分ける・名前の変更/削除/移動を断る・書く口・初めての起動。値はすべて架空。

決定者の回答（2026-11-29）：名前で見分ける。ファイルの形は変えない。すでに同名のいちばん上の階のフォルダがあれば、そのまま使う（中身と決まりには触らない）。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from commandpilot.gui import launch
from commandpilot.safety.protected import detect, guard, operations, values
from commandpilot.settings.devices import editing, model, serial_folder
from commandpilot.settings.devices.model import INHERIT, DeviceList, Folder, LlmPermission
from commandpilot.settings.devices.store import load_devices
from commandpilot.settings.paths import resolve_locations
from tests.protected_support import World, make_device, sample_devices

ROOT = Path(__file__).resolve().parent.parent
NAME = "シリアル"


def paths_of(tmp_path: Path) -> tuple[World, guard.ProtectedPaths]:
    world = World(tmp_path)
    return world, world.paths


# ---- 見分ける・足す（計算だけ） ----


def test_the_folder_is_added_last_among_the_top_level_folders_and_inherits_everything():
    base = sample_devices()
    before = [root.name for root in base.roots]
    added = serial_folder.with_serial_folder(base)
    assert [root.name for root in added.roots] == [*before, NAME]  # いちばん上の階の最後（今ある人の「木の最初のフォルダ」は変わらない）
    assert added.roots[-1] == Folder(NAME)  # 決まりはすべて「引き継ぐ」
    assert added.roots[-1].llm_profiles.mode == INHERIT and all(value == INHERIT for value in added.roots[-1].must_approve.values())
    assert next(added.folder_paths()) == (before[0],)
    assert [root.name for root in base.roots] == before  # 元は直さない


def test_nothing_is_added_when_it_exists_and_the_existing_one_is_left_as_it_is():
    mine = Folder(NAME, llm_profiles=LlmPermission(model.LIST_MODE, ("a" * 32,)), must_approve={**Folder("x").must_approve, "dangerous": False})
    base = DeviceList(roots=[Folder("東京"), mine], devices=[make_device("sw1", (NAME,))])
    result = serial_folder.with_serial_folder(base)
    assert result.roots == base.roots and result.devices == base.devices  # 中身も決まりも、機器も、そのまま
    assert serial_folder.has_serial_folder(base)


def test_only_a_top_level_folder_with_exactly_that_name_is_the_serial_folder():
    base = DeviceList(roots=[Folder("東京", children=[Folder(NAME)]), Folder(f"{NAME} ")])
    assert not serial_folder.has_serial_folder(base)  # 下の階・名前が少し違うものは、普通のフォルダ
    assert serial_folder.is_serial_folder((NAME,)) and not serial_folder.is_serial_folder(("東京", NAME))
    assert not serial_folder.is_serial_folder((NAME, "下")) and not serial_folder.is_serial_folder(())
    assert [root.name for root in serial_folder.with_serial_folder(base).roots] == ["東京", f"{NAME} ", NAME]


def test_blank_means_only_a_serial_folder_that_inherits_everything_and_has_no_device():
    assert serial_folder.is_blank(DeviceList(roots=[Folder(NAME)]))
    assert not serial_folder.is_blank(DeviceList())
    assert not serial_folder.is_blank(DeviceList(roots=[Folder(NAME)], devices=[make_device("a", (NAME,))]))
    assert not serial_folder.is_blank(DeviceList(roots=[Folder(NAME), Folder("東京")]))
    assert not serial_folder.is_blank(DeviceList(roots=[Folder(NAME, llm_profiles=LlmPermission(model.LIST_MODE, ("a" * 32,)))]))
    assert not serial_folder.is_blank(DeviceList(roots=[Folder(NAME, children=[Folder("下")])]))


# ---- 名前の変更・削除・移動は断る。ほかの操作はできる ----


def with_serial() -> DeviceList:
    return serial_folder.with_serial_folder(sample_devices())


@pytest.mark.parametrize("operate", [
    lambda d: editing.rename_folder(d, (NAME,), "別の名前"),
    lambda d: editing.rename_folder(d, (NAME,), NAME),  # 同じ名前への変更も、動かせないものとして断る
    lambda d: editing.remove_folder(d, (NAME,)),
    lambda d: editing.move_folder(d, (NAME,), ("東京",)),
    lambda d: editing.move_folder(d, (NAME,), ()),
])
def test_rename_remove_and_move_are_refused(operate):
    devices = with_serial()
    before = [root.name for root in devices.roots]
    with pytest.raises(editing.EditError) as caught:
        operate(devices)
    assert caught.value.code == "serial_folder_fixed" and "『シリアル』フォルダ" in caught.value.message
    assert [root.name for root in devices.roots] == before


def test_a_folder_with_the_same_name_in_a_lower_level_is_an_ordinary_folder():
    devices = DeviceList(roots=[Folder("東京", children=[Folder(NAME)])])
    assert editing.rename_folder(devices, ("東京", NAME), "別").change.folders_renamed
    assert editing.remove_folder(devices, ("東京", NAME)).change.folders_removed
    assert editing.move_folder(devices, ("東京", NAME), ()).change.folders_moved


def test_putting_devices_in_and_out_adding_a_folder_below_and_changing_the_settings_are_allowed():
    devices = with_serial()
    added = editing.add_device(devices, {"name": "ttyS-sw", "host": "COM3", "kind": "serial", "port": "9600", "folder": NAME})
    assert added.devices.find_device("ttyS-sw").folder == (NAME,)
    below = editing.add_folder(added.devices, (NAME,), "予備")
    assert below.change.folders_added == ((NAME, "予備"),)
    moved = editing.update_device(below.devices, "ttyS-sw", {"folder": f"{NAME}/予備"})
    assert moved.devices.find_device("ttyS-sw").folder == (NAME, "予備")
    emptied = editing.remove_device(moved.devices, "ttyS-sw")
    assert emptied.devices.find_device("ttyS-sw") is None
    prompts = editing.set_folder_prompts(emptied.devices, (NAME,), model.LoginPrompts(("login:",), ()))
    assert prompts.change.folder_prompts


# ---- 書く口（機器一覧の編集と同じ道） ----


def test_ensure_writes_the_folder_once_and_does_nothing_afterwards(tmp_path):
    world, paths = paths_of(tmp_path)
    world.write_devices(sample_devices())
    log = world.log()
    assert operations.ensure_serial_folder(paths, log) is True
    assert [root.name for root in world.read_devices().roots] == ["東京", "大阪", NAME]
    assert operations.ensure_serial_folder(paths, log) is False  # 何度呼んでもよい。あれば何もしない
    again = world.read_devices()
    assert [root.name for root in again.roots] == ["東京", "大阪", NAME] and len(again.devices) == 3


def test_a_stale_value_in_the_audit_log_is_reset_and_nothing_counts_as_a_manual_edit(tmp_path):
    """監査ログに「シリアル」フォルダの古い値（前に消した）が残っていても、作り直したフォルダの効く値は初期値（安全なほう）。"""
    world, paths = paths_of(tmp_path)
    world.write_devices(sample_devices())
    stale = ("a" * 32,)
    world.save_on_screen(values.folder_place((NAME,)), values.F_LLM, list(stale))
    assert operations.ensure_serial_folder(paths, world.log()) is True
    effective = world.effective()
    view = effective.folder_view((NAME,))
    assert view.effective.any_llm is False and view.pending is False
    assert detect.detect_and_record(effective, world.log()).edits == ()  # 手での書き換えと見なされない


def test_ensure_does_not_write_when_the_config_is_broken(tmp_path):
    world, paths = paths_of(tmp_path)
    world.settings_dir.mkdir(parents=True)
    world.config_file.write_text("{ not toml", "utf-8")
    with pytest.raises(operations.ChangeError):
        operations.ensure_serial_folder(paths, world.log())
    assert not world.devices_file.exists()


# ---- 初めての起動 ----


def test_the_first_launch_creates_a_devices_file_with_only_the_serial_folder(tmp_path):
    locations = resolve_locations(frozen=False, environ={"COMMANDPILOT_DATA": str(tmp_path / "base")}, platform="darwin", home=tmp_path / "home")
    startup = launch.prepare(locations)
    devices = load_devices(startup.devices_file)
    assert [root.name for root in devices.roots] == [NAME] and devices.devices == []
    assert devices.roots[0] == Folder(NAME)
    again = launch.prepare(locations)  # 2回目の起動でも変わらない
    assert load_devices(again.devices_file) == devices


def test_a_launch_after_the_folder_was_deleted_by_hand_makes_it_again_and_keeps_the_rest(tmp_path):
    locations = resolve_locations(frozen=False, environ={"COMMANDPILOT_DATA": str(tmp_path / "base")}, platform="darwin", home=tmp_path / "home")
    locations.settings_dir.mkdir(parents=True)
    from commandpilot.settings.devices.store import save_devices

    save_devices(locations.settings_dir / "devices.json", sample_devices())
    startup = launch.prepare(locations)
    devices = load_devices(startup.devices_file)
    assert [root.name for root in devices.roots] == ["東京", "大阪", NAME] and len(devices.devices) == 3


def test_a_launch_with_a_broken_config_does_not_create_the_folder(tmp_path):
    locations = resolve_locations(frozen=False, environ={"COMMANDPILOT_DATA": str(tmp_path / "base")}, platform="darwin", home=tmp_path / "home")
    locations.settings_dir.mkdir(parents=True)
    locations.config_file.write_text("{ not toml", "utf-8")
    startup = launch.prepare(locations)
    assert startup.config_error and not startup.devices_file.exists()


# ---- 名前の定数は Python と JS で同じ ----


def test_the_name_constant_is_the_same_in_python_and_javascript():
    source = (ROOT / "src" / "commandpilot" / "gui" / "static" / "terminal.js").read_text("utf-8")
    found = re.search(r"const SERIAL_FOLDER_NAME = '([^']*)';", source)
    assert found is not None and found.group(1) == serial_folder.SERIAL_FOLDER_NAME == NAME
    assert "isSerialFolder = path => path === SERIAL_FOLDER_NAME" in source
