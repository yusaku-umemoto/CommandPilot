"""AI から頼まれた、フォルダを中身ごと消す・その戻し（REQ-98）の、保護された設定の確認・監査ログ・戻した後の効く値。値はすべて架空。

``plan_devices_edit``（計画：何も書かない）→ ``apply_plan``。画面の空のフォルダの削除は、今までどおり確認が要らない（この欄を作らない）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.flows import device_edit as de
from commandpilot.safety.protected import change, operations, values
from commandpilot.settings.config import Config
from commandpilot.settings.devices import editing, model
from commandpilot.settings.devices.editing import EditResult
from commandpilot.settings.devices.model import DeviceList
from tests.protected_support import ID_A, ID_B, World, loosen_folder, make_device, sample_devices

TOKYO = ("東京",)
BRANCH = ("東京", "支社")
ALLOW_A = model.LlmPermission(model.LIST_MODE, (ID_A,))


@pytest.fixture
def world(tmp_path: Path) -> World:
    w = World(tmp_path)
    devices = sample_devices()
    loosen_folder(devices, TOKYO, llm_profiles=ALLOW_A)  # 東京に、引き継ぐ以外の保護された設定を持たせる
    devices.devices.append(make_device("br1", BRANCH, host="198.51.100.7"))
    w.write_devices(devices)
    w.write_config(Config())
    w.confirm_everything()
    return w


def delete_tree(path: tuple[str, ...]):
    """AI の「フォルダを中身ごと消す」と同じ直し（消す前に、消える保護された設定を添える）。"""

    def operate(devices: DeviceList) -> EditResult:
        result = editing.remove_folder_tree(devices, path)
        return EditResult(result.devices, editing.replace(result.change, folder_settings=de.folder_settings_removed(devices, path)))

    return operate


def effective_of(world: World, name: str):
    effective = world.effective()
    device = effective.devices.find_device(name)
    assert device is not None
    return effective.device(device)


def touched_for_folder(world: World, path: tuple[str, ...]) -> de.Touched:
    """消す前の形（plan の capture と同じ中身）を作る。"""
    base = world.read_devices()
    saved = world.effective().saved.get
    tree = base.folder(path)
    inside = editing.devices_in_folder(base, path)
    return de.Touched("folder", "folder_deleted", before_path=path, before_folder=de._snapshot(tree), tree=de.copy.deepcopy(tree), tree_devices=inside,
                      device_saved=de._device_saved(inside, saved), folder_saved=de._folder_saved(base, path, saved))


def undo_of(touched: de.Touched, devices: DeviceList):
    plan = de.plan_list_undo(de.ListChange("delete_folder", (touched,)), devices)
    assert [step.kind for step in plan.steps] == ["restore_folder"], plan
    return de.undo_operate(plan)


# ---------------------------------------------------------------- 消す：確認が要る・窓の中身


def test_deleting_a_folder_with_protected_settings_needs_the_confirmation_window_and_writes_nothing_yet(world: World):
    before = (world.devices_file.read_bytes(), world.audit_file.read_bytes())
    plan = change.plan_devices_edit(world.paths, delete_tree(TOKYO), requested_by="ai")
    assert plan.needs_confirm and plan.folder_settings
    assert {item.path for item in plan.folder_settings} == {TOKYO} and not any(item.restored for item in plan.folder_settings)
    assert (world.devices_file.read_bytes(), world.audit_file.read_bytes()) == before  # 計画では何も書かない


def test_the_confirmation_window_lists_the_settings_that_vanish_with_the_title_and_the_button_text(world: World):
    plan = change.plan_devices_edit(world.paths, delete_tree(TOKYO), requested_by="ai")
    view = operations.edit_confirm_view(plan)
    assert view["title"] == "フォルダを中身ごと削除する確認" and view["apply_text"] == "削除する" and "中身ごと" in view["intro"]
    rows = view["folder_settings"]
    assert rows and all(row["note"] == "（フォルダごと消えます）" for row in rows)
    llm = [row for row in rows if row["setting"] == values.F_LLM]
    assert len(llm) == 1 and llm[0]["place"] == values.folder_place(TOKYO) and ID_A in llm[0]["before_text"] and ID_A not in llm[0]["after_text"]


def test_a_folder_without_protected_settings_needs_no_window(world: World):
    plan = change.plan_devices_edit(world.paths, delete_tree(BRANCH), requested_by="ai")  # 支社は「引き継ぐ」だけ。機器 br1 は中にある
    assert plan.folder_settings == () and not plan.needs_confirm
    assert "folder_settings" not in operations.edit_confirm_view(plan)


def test_the_screens_delete_of_an_empty_folder_is_unchanged_and_needs_no_window(world: World):
    def add_then_remove(devices: DeviceList) -> EditResult:
        added = editing.add_folder(devices, BRANCH, "空")
        return editing.remove_folder(added.devices, ("東京", "支社", "空"))

    plan = change.plan_devices_edit(world.paths, add_then_remove)
    assert plan.folder_settings == () and not plan.needs_confirm
    with pytest.raises(editing.EditError):  # 画面の remove_folder は、中身があれば今までどおり断る
        editing.remove_folder(world.read_devices(), BRANCH)


def test_the_screens_edits_never_carry_folder_settings(world: World):
    plan = change.plan_devices_edit(world.paths, lambda devices: editing.rename_folder(devices, TOKYO, "関東"))
    assert plan.folder_settings == ()


# ---------------------------------------------------------------- 消して、戻す：効く値が同じ


def test_after_delete_and_undo_the_effective_values_are_the_same_as_before(world: World):
    before_folder = world.effective().folder_view(TOKYO).effective
    before_core = effective_of(world, "core1")
    before_br = effective_of(world, "br1")
    touched = touched_for_folder(world, TOKYO)
    plan = change.plan_devices_edit(world.paths, delete_tree(TOKYO), requested_by="ai")
    change.apply_plan(world.paths, plan, world.log())
    assert world.read_devices().folder(TOKYO) is None and world.read_devices().find_device("core1") is None
    undo = change.plan_devices_edit(world.paths, undo_of(touched, world.read_devices()), requested_by="ai")
    assert undo.needs_confirm and any(item.restored for item in undo.folder_settings)  # 戻すときも確認の窓
    view = operations.edit_confirm_view(undo)
    assert view["title"] == "元に戻す変更の確認" and view["apply_text"] == "戻す"
    change.apply_plan(world.paths, undo, world.log())
    restored = world.read_devices()
    assert restored.folder(TOKYO) is not None and restored.folder(TOKYO).llm_profiles == ALLOW_A
    assert world.effective().folder_view(TOKYO).effective == before_folder
    assert effective_of(world, "core1") == before_core and effective_of(world, "br1") == before_br
    saved = world.effective().saved
    assert saved.get(values.folder_place(TOKYO), values.F_LLM) == values.folder_values(restored.folder(TOKYO))[values.F_LLM]  # 保存した値も戻る


def test_the_audit_records_of_the_delete_and_the_undo_carry_the_ai_mark_only_where_allowed(world: World):
    touched = touched_for_folder(world, TOKYO)
    change.apply_plan(world.paths, change.plan_devices_edit(world.paths, delete_tree(TOKYO), requested_by="ai"), world.log())
    change.apply_plan(world.paths, change.plan_devices_edit(world.paths, undo_of(touched, world.read_devices()), requested_by="ai"), world.log())
    rows = [entry["payload"] | {"kind": entry["kind"]} for entry in world.audit_entries()]
    mine = [row for row in rows if row.get("requested_by") == "ai"]
    assert mine and {row["kind"] for row in mine} <= {"protected_setting_changed", "device_placed", "folder_moved"}
    settings = [row for row in mine if row["kind"] == "protected_setting_changed" and row["place"] == values.folder_place(TOKYO)]
    llm = [row for row in settings if row["setting"] == values.F_LLM]
    assert len(llm) == 2 and llm[0]["before"] == llm[1]["after"] and llm[0]["after"] == llm[1]["before"]  # 消す記録（値 → 引き継ぐ）と戻す記録（引き継ぐ → 値）


# ---------------------------------------------------------------- 確かめ待ちの機器は、確かめ待ちのまま戻る


def test_a_device_whose_place_was_never_confirmed_comes_back_unconfirmed(world: World):
    devices = world.read_devices()
    devices.devices.append(make_device("hand1", BRANCH, host="203.0.113.9"))  # 手で足した（置き場所の記録が無い）
    world.write_devices(devices)
    place = values.device_place("hand1")
    assert world.effective().saved.get(place, values.D_FOLDER) is None
    before = effective_of(world, "hand1")
    touched = touched_for_folder(world, BRANCH)
    change.apply_plan(world.paths, change.plan_devices_edit(world.paths, delete_tree(BRANCH), requested_by="ai"), world.log())
    assert world.read_devices().find_device("hand1") is None
    undo = change.plan_devices_edit(world.paths, undo_of(touched, world.read_devices()), requested_by="ai")
    change.apply_plan(world.paths, undo, world.log())
    assert world.read_devices().find_device("hand1") is not None
    assert world.effective().saved.get(place, values.D_FOLDER) is None  # 削除と戻しの2回押すだけでは、確かめ済みにならない
    assert effective_of(world, "hand1") == before
    confirmed = world.effective().saved.get(values.device_place("br1"), values.D_FOLDER)
    assert confirmed == model.folder_text(BRANCH)  # 確かめ済みだった機器は、確かめ済みのまま


def test_an_unrelated_profile_is_not_touched_by_the_delete(world: World):
    other = model.LlmPermission(model.LIST_MODE, (ID_B,))
    devices = world.read_devices()
    loosen_folder(devices, ("大阪",), llm_profiles=other)
    world.write_devices(devices)
    world.confirm_everything()
    plan = change.plan_devices_edit(world.paths, delete_tree(TOKYO), requested_by="ai")
    assert {item.path for item in plan.folder_settings} == {TOKYO}  # 大阪の設定は、消える物に入らない
