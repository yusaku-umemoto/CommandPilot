"""機器一覧を画面で直したときの、確認・監査ログ・書き込み（REQ-28。ADR-0005 決定3・4）：置き場所の記録・移す確認・名前の引き継ぎ・
フォルダの名前の変更・聞く形・監査ログに書けないとき。値はすべて架空。

``plan_devices_edit``（計画：何も書かない）→ ``apply_plan``（先に監査ログ、そのあとで devices.json）。
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.safety.audit import AuditError, AuditLog
from commandpilot.safety.protected import change, detect
from commandpilot.safety.protected.change import ChangeError
from commandpilot.settings.config import Config
from commandpilot.settings.devices import editing
from commandpilot.settings.devices.model import INHERIT, Folder, LoginPrompts, permission_of
from tests.protected_support import ID_A, World, loosen_folder, make_device, sample_devices


@pytest.fixture
def world(tmp_path: Path) -> World:
    w = World(tmp_path)
    w.write_devices()
    w.write_config(Config())
    w.confirm_everything()
    return w


def new_fields(**changes) -> dict:
    base = {"name": "new1", "host": "192.0.2.50", "kind": "ssh", "port": "22", "username": "admin", "encoding": "utf-8",
            "hostname": "", "folder": "東京/本社"}
    base.update(changes)
    return base


def plan_of(world: World, operate):
    return change.plan_devices_edit(world.paths, operate)


def edit(world: World, operate) -> change.ChangePlan:
    """計画を作り、確認が要るなら確認したことにして、書く。"""
    plan = plan_of(world, operate)
    change.apply_plan(world.paths, plan, world.log())
    return plan


def files(world: World) -> tuple[bytes, bytes, bytes]:
    return world.config_file.read_bytes(), world.devices_file.read_bytes(), world.audit_file.read_bytes()


def changed_lines(world: World) -> list[dict]:
    return [e["payload"] for e in world.audit_entries() if e["kind"] == "protected_setting_changed"]


def placed_lines(world: World) -> list[dict]:
    return [e["payload"] for e in world.audit_entries() if e["kind"] == "device_placed"]


def loosen_dangerous(world: World, path: tuple[str, ...]) -> None:
    """そのフォルダの必ず承認「危険」をオフにして、画面で確かめた状態にする。"""
    world.edit_devices(lambda d: loosen_folder(d, path, dangerous=False))
    world.confirm_everything()


# ---- 足す・複製：置き場所の記録 ----


def test_adding_a_device_records_where_it_was_placed_and_asks_no_confirmation(world: World):
    plan = plan_of(world, lambda d: editing.add_device(d, new_fields()))
    assert not plan.needs_confirm and plan.lowerings == () and plan.moves == () and plan.prompt_adds == ()
    assert [(r.kind, dict(r.payload)) for r in plan.records] == [
        ("device_placed", {"device": "new1", "folder": "東京/本社", "source": "screen"})]
    before = files(world)
    assert files(world) == before  # 計画では何も書かない
    applied = change.apply_plan(world.paths, plan, world.log())
    assert applied.devices_written and applied.items == 1
    assert placed_lines(world)[-1] == {"device": "new1", "folder": "東京/本社", "source": "screen"}
    assert world.read_devices().find_device("new1") is not None
    effective = world.effective()
    assert detect.find_manual_edits(effective) == []  # 手での書き換えとしては見つからない
    assert effective.saved.get("device:new1", "folder") == "東京/本社"


def test_duplicating_a_device_also_records_its_placement(world: World):
    edit(world, lambda d: editing.duplicate_device(d, "hq1", "hq1-copy"))
    assert placed_lines(world)[-1] == {"device": "hq1-copy", "folder": "東京/本社", "source": "screen"}
    assert world.read_devices().find_device("hq1-copy").host == "192.0.2.12"


def test_editing_only_the_host_writes_no_audit_line_and_works_without_an_audit_log(world: World):
    plan = plan_of(world, lambda d: editing.update_device(d, "hq1", {"host": "192.0.2.80"}))
    assert plan.records == () and plan.items == () and plan.devices_changed and not plan.needs_confirm
    audit_before = world.audit_file.read_bytes()
    applied = change.apply_plan(world.paths, plan, None)  # 監査ログの場所が無くても、記録が無い変更は書ける
    assert applied.items == 0 and applied.devices_written
    assert world.read_devices().find_device("hq1").host == "192.0.2.80" and world.audit_file.read_bytes() == audit_before


def test_a_change_that_needs_records_cannot_be_applied_without_an_audit_log(world: World):
    plan = plan_of(world, lambda d: editing.add_device(d, new_fields()))
    devices_before = world.devices_file.read_bytes()
    with pytest.raises(ChangeError) as info:
        change.apply_plan(world.paths, plan, None)
    assert info.value.code == "audit_unavailable" and world.devices_file.read_bytes() == devices_before


# ---- 移す：確認・前と後の効く値 ----


def test_moving_a_device_needs_confirmation_and_the_plan_carries_the_values_before_and_after(world: World):
    loosen_dangerous(world, ("大阪",))
    snapshot = files(world)
    plan = plan_of(world, lambda d: editing.update_device(d, "core1", {"folder": "大阪"}))
    assert plan.needs_confirm and files(world) == snapshot  # 確かめて書くまで、ファイルは変わらない
    [move] = plan.moves
    assert (move.device, move.old_folder, move.new_folder) == ("core1", "東京/本社/コア", "大阪")
    assert move.before.must_approve["dangerous"] is True and move.after.must_approve["dangerous"] is False
    assert move.before.host_key_auto_accept is False and move.after.llm_profiles == ()
    [lowering] = plan.lowerings
    assert lowering.setting == "must_approve.dangerous" and lowering.devices == ("core1",)
    assert [(r.kind, r.payload["place"], r.payload["setting"], r.payload["before"], r.payload["after"])
            for r in plan.records] == [("protected_setting_changed", "device:core1", "folder", "東京/本社/コア", "大阪")]


def test_moving_a_device_to_a_stricter_folder_is_confirmed_too_and_nothing_is_lowered(world: World):
    plan = plan_of(world, lambda d: editing.update_device(d, "osaka1", {"folder": "東京/支社"}))
    assert plan.needs_confirm and plan.lowerings == () and [m.device for m in plan.moves] == ["osaka1"]


def test_applying_a_confirmed_move_writes_the_audit_log_first_and_then_the_file(world: World):
    loosen_dangerous(world, ("大阪",))
    plan = plan_of(world, lambda d: editing.update_device(d, "core1", {"folder": "大阪"}))
    applied = change.apply_plan(world.paths, plan, world.log())
    assert applied.items == 1 and applied.devices_written
    assert changed_lines(world)[-1] == {"place": "device:core1", "setting": "folder", "before": "東京/本社/コア", "after": "大阪"}
    assert world.read_devices().find_device("core1").folder == ("大阪",)
    effective = world.effective()  # 画面で確かめたので、移した先の値が効く
    assert effective.device_by_name("core1").must_approve["dangerous"] is False  # type: ignore[union-attr]
    assert detect.find_manual_edits(effective) == []


def test_the_settings_window_path_also_confirms_a_move_even_to_a_stricter_folder(world: World):
    plan = change.plan_change(world.paths, [change.move_device_change("osaka1", "東京/支社")])
    assert plan.needs_confirm and plan.lowerings == () and [m.device for m in plan.moves] == ["osaka1"]


# ---- 名前を変える：記録の引き継ぎ ----


def test_renaming_a_device_carries_the_saved_placement_to_the_new_name(world: World):
    edit(world, lambda d: editing.update_device(d, "core1", {"name": "core-main"}))
    assert world.read_devices().find_device("core-main").folder == ("東京", "本社", "コア")
    effective = world.effective()
    assert effective.saved.get("device:core-main", "folder") == "東京/本社/コア"
    assert effective.saved.get("device:core1", "folder") is None  # 古い名前の記録は「無し」にする
    assert detect.find_manual_edits(effective) == []
    assert changed_lines(world)[-2:] == [
        {"place": "device:core-main", "setting": "folder", "before": None, "after": "東京/本社/コア"},
        {"place": "device:core1", "setting": "folder", "before": "東京/本社/コア", "after": None}]


def test_renaming_does_not_confirm_a_device_that_was_moved_by_hand(world: World):
    """手で移されて確かめ待ちの機器は、名前を変えただけでは確かめ済みにならない（引き継ぐのは、保存した値）。"""
    loosen_dangerous(world, ("大阪",))
    world.edit_devices(lambda d: d.devices.__setitem__(0, replace(d.devices[0], folder=("大阪",))))  # 手で緩いフォルダへ移した
    assert world.effective().device_by_name("core1").pending is True  # type: ignore[union-attr]
    plan = plan_of(world, lambda d: editing.update_device(d, "core1", {"name": "core-main"}))
    assert not plan.needs_confirm and plan.moves == ()
    change.apply_plan(world.paths, plan, world.log())
    effective = world.effective()
    device = effective.device_by_name("core-main")
    assert device is not None and device.pending is True and device.must_approve["dangerous"] is True
    assert effective.saved.get("device:core-main", "folder") == "東京/本社/コア"  # 保存した値（手で移す前）のまま
    assert [(e.place, e.setting) for e in detect.find_manual_edits(effective)] == [("device:core-main", "folder")]


def test_renaming_a_device_with_no_saved_placement_writes_no_record(world: World):
    world.edit_devices(lambda d: d.devices.append(make_device("manual1", ("大阪",))))  # 手で足した（記録が無い）
    plan = plan_of(world, lambda d: editing.update_device(d, "manual1", {"name": "manual2"}))
    assert plan.records == ()


def test_renaming_and_moving_at_once_uses_the_old_names_saved_placement_as_the_before_value(world: World):
    plan = plan_of(world, lambda d: editing.update_device(d, "osaka1", {"name": "osaka-main", "folder": "東京/支社"}))
    assert plan.needs_confirm and [m.device for m in plan.moves] == ["osaka-main"]
    change.apply_plan(world.paths, plan, world.log())
    assert changed_lines(world)[-2:] == [
        {"place": "device:osaka1", "setting": "folder", "before": "大阪", "after": None},
        {"place": "device:osaka-main", "setting": "folder", "before": "大阪", "after": "東京/支社"}]
    assert detect.find_manual_edits(world.effective()) == []


def test_renaming_only_the_letter_case_keeps_the_record(world: World):
    edit(world, lambda d: editing.update_device(d, "core1", {"name": "Core1"}))
    effective = world.effective()
    assert effective.saved.get("device:Core1", "folder") == "東京/本社/コア"
    assert detect.find_manual_edits(effective) == []


# ---- 消す ----


def test_removing_a_device_sets_its_saved_placement_to_none_so_a_hand_added_one_is_not_trusted(world: World):
    loosen_dangerous(world, ("大阪",))
    edit(world, lambda d: editing.remove_device(d, "osaka1"))
    assert changed_lines(world)[-1] == {"place": "device:osaka1", "setting": "folder", "before": "大阪", "after": None}
    assert world.effective().saved.get("device:osaka1", "folder") is None
    world.edit_devices(lambda d: d.devices.append(make_device("osaka1", ("大阪",))))  # あとで同じ名前の機器を手で足した
    effective = world.effective()
    assert effective.device_by_name("osaka1").must_approve["dangerous"] is True  # type: ignore[union-attr]  # 古い記録は使われない
    assert [(e.place, e.setting) for e in detect.find_manual_edits(effective)] == [("device:osaka1", "folder")]


def test_removing_a_device_with_no_saved_placement_writes_no_record(world: World):
    world.edit_devices(lambda d: d.devices.append(make_device("manual1", ("大阪",))))
    assert plan_of(world, lambda d: editing.remove_device(d, "manual1")).records == ()


# ---- フォルダ ----


def test_renaming_a_folder_keeps_every_effective_value_and_is_not_found_as_a_manual_edit(world: World):
    world.save_on_screen("folder:東京", "llm_profiles", [ID_A], before="inherit")
    world.save_on_screen("folder:東京/本社", "must_approve.dangerous", False, before="inherit")
    world.edit_devices(lambda d: loosen_folder(d, ("東京",), llm_profiles=permission_of([ID_A])))
    world.edit_devices(lambda d: loosen_folder(d, ("東京", "本社"), dangerous=False))
    world.confirm_everything()
    before = world.effective()
    names = ["core1", "hq1", "osaka1"]
    effective_before = {name: before.device_by_name(name) for name in names}
    plan = plan_of(world, lambda d: editing.rename_folder(d, ("東京",), "関東"))
    assert not plan.needs_confirm and plan.lowerings == () and plan.moves == ()  # 効く値は変わらない
    change.apply_plan(world.paths, plan, world.log())
    after = world.effective()
    assert {name: after.device_by_name(name) for name in names} == effective_before
    assert detect.find_manual_edits(after) == []
    assert after.saved.get("folder:関東", "llm_profiles") == [ID_A]
    assert after.saved.get("folder:関東/本社", "must_approve.dangerous") is False
    assert after.saved.get("folder:東京", "llm_profiles") == INHERIT  # 古いパスの記録は「引き継ぐ」に戻す
    assert after.saved.get("folder:東京/本社", "must_approve.dangerous") == INHERIT
    assert after.saved.get("device:core1", "folder") == "関東/本社/コア"  # 保存した置き場所も新しいパスへ
    assert world.read_devices().find_device("core1").folder == ("関東", "本社", "コア")


def test_a_saved_placement_under_the_old_path_moves_to_the_new_path_even_if_the_file_says_otherwise(world: World):
    world.edit_devices(lambda d: d.devices.__setitem__(0, replace(d.devices[0], folder=("大阪",))))  # 手で移した（保存した置き場所は東京の下のまま）
    edit(world, lambda d: editing.rename_folder(d, ("東京",), "関東"))
    effective = world.effective()
    assert effective.saved.get("device:core1", "folder") == "関東/本社/コア"
    assert world.read_devices().find_device("core1").folder == ("大阪",)


def test_removing_and_adding_a_folder_resets_the_old_records_to_inherit(world: World):
    loosen_dangerous(world, ("東京", "支社"))
    assert world.effective().saved.get("folder:東京/支社", "must_approve.dangerous") is False
    edit(world, lambda d: editing.remove_folder(d, ("東京", "支社")))
    assert world.effective().saved.get("folder:東京/支社", "must_approve.dangerous") == INHERIT
    assert changed_lines(world)[-1] == {"place": "folder:東京/支社", "setting": "must_approve.dangerous", "before": False,
                                        "after": INHERIT}
    world.save_on_screen("folder:東京/横浜", "must_approve.dangerous", False, before="inherit")  # 古い記録が残っている名前
    edit(world, lambda d: editing.add_folder(d, ("東京",), "横浜"))
    assert world.effective().saved.get("folder:東京/横浜", "must_approve.dangerous") == INHERIT
    view = world.effective().folder_view(("東京", "横浜"))
    assert view is not None and view.effective.must_approve["dangerous"] is True
    world.edit_devices(lambda d: d.folder(("東京", "横浜")).__setattr__("must_approve", {**d.folder(("東京", "横浜")).must_approve, "dangerous": False}))  # type: ignore[union-attr]
    assert world.effective().folder_view(("東京", "横浜")).effective.must_approve["dangerous"] is True  # type: ignore[union-attr]  # 手で緩めても、確かめるまで効かない


def test_adding_a_folder_writes_nothing_to_the_audit_log_when_there_is_no_old_record(world: World):
    plan = plan_of(world, lambda d: editing.add_folder(d, (), "福岡"))
    assert plan.records == () and not plan.needs_confirm and plan.devices_changed
    audit_before = world.audit_file.read_bytes()
    change.apply_plan(world.paths, plan, None)
    assert world.audit_file.read_bytes() == audit_before and world.read_devices().folder(("福岡",)) is not None


# ---- 聞く形 ----


def test_adding_a_device_with_login_prompts_needs_confirmation_and_records_both_kinds(world: World):
    fields = new_fields(login_username="Login:", login_password="Password:\nパスワード:")
    plan = plan_of(world, lambda d: editing.add_device(d, fields))
    assert plan.needs_confirm and plan.lowerings == () and plan.moves == ()
    [item] = plan.prompt_adds
    assert item.device == "new1" and item.after == LoginPrompts(("Login:",), ("Password:", "パスワード:"))
    change.apply_plan(world.paths, plan, world.log())
    lines = [line for line in changed_lines(world) if line["setting"].startswith("login_prompts.")]
    assert lines == [
        {"place": "device:new1", "setting": "login_prompts.username", "before": [], "after": ["Login:"]},
        {"place": "device:new1", "setting": "login_prompts.password", "before": [], "after": ["Password:", "パスワード:"]}]
    assert world.read_devices().find_device("new1").login_prompts.password == ("Password:", "パスワード:")


def test_changing_the_login_prompts_needs_confirmation_only_when_a_new_form_is_added(world: World):
    edit(world, lambda d: editing.update_device(d, "hq1", {"login_password": "Password:\nPass:"}))
    only_removed = plan_of(world, lambda d: editing.update_device(d, "hq1", {"login_password": "Password:"}))
    assert not only_removed.needs_confirm and only_removed.prompt_adds == ()  # 消すだけは確認なし
    assert [r.payload["after"] for r in only_removed.records] == [["Password:"]]
    reordered = plan_of(world, lambda d: editing.update_device(d, "hq1", {"login_password": "Pass:\nPassword:"}))
    assert not reordered.needs_confirm and len(reordered.records) == 1  # 並べ替えだけも確認なし（記録は残る）
    swapped = plan_of(world, lambda d: editing.update_device(d, "hq1", {"login_password": "Password:\nOther:"}))
    assert swapped.needs_confirm and [p.device for p in swapped.prompt_adds] == ["hq1"]
    change.apply_plan(world.paths, only_removed, world.log())
    assert changed_lines(world)[-1] == {"place": "device:hq1", "setting": "login_prompts.password",
                                        "before": ["Password:", "Pass:"], "after": ["Password:"]}
    assert world.read_devices().find_device("hq1").login_prompts == LoginPrompts((), ("Password:",))


def test_removing_a_device_with_login_prompts_is_recorded_and_needs_no_confirmation(world: World):
    edit(world, lambda d: editing.update_device(d, "hq1", {"login_username": "Login:"}))
    plan = plan_of(world, lambda d: editing.remove_device(d, "hq1"))
    assert not plan.needs_confirm
    change.apply_plan(world.paths, plan, world.log())
    assert changed_lines(world)[-1] == {"place": "device:hq1", "setting": "login_prompts.username", "before": ["Login:"],
                                        "after": []}


def test_the_login_prompts_are_not_part_of_the_manual_edit_detection(world: World):
    """この依頼の範囲外（別の依頼書で足す）：聞く形を手で書き換えても、見つける処理には出ない。"""
    world.edit_devices(lambda d: d.devices.__setitem__(1, replace(d.devices[1], login_prompts=LoginPrompts((), ("Password:",)))))
    assert detect.find_manual_edits(world.effective()) == []


# ---- 古い記録が効いてしまう抜け道（レビューの指摘） ----


def test_renaming_a_hand_added_device_to_a_name_with_a_stale_record_clears_the_record_and_asks_nothing(world: World):
    """手で消した機器（大阪の緩い置き場所を記録していた）の名前に、記録の無い機器の名前を変えても、古い記録で確かめ済みにはならない。"""
    loosen_dangerous(world, ("大阪",))
    world.edit_devices(lambda d: d.devices.__delitem__(2))  # osaka1 を手で消した（記録だけが残る）
    world.edit_devices(lambda d: d.devices.append(make_device("manual1", ("大阪",))))  # 手で足した（記録が無い）
    assert world.effective().saved.get("device:osaka1", "folder") == "大阪"
    plan = plan_of(world, lambda d: editing.update_device(d, "manual1", {"name": "osaka1"}))
    assert plan.lowerings == () and not plan.needs_confirm  # 古い記録を無しにするので、効く値は下がらない
    assert [(r.kind, dict(r.payload)) for r in plan.records] == [
        ("protected_setting_changed", {"place": "device:osaka1", "setting": "folder", "before": "大阪", "after": None})]
    change.apply_plan(world.paths, plan, world.log())
    effective = world.effective()
    device = effective.device_by_name("osaka1")
    assert effective.saved.get("device:osaka1", "folder") is None
    assert device is not None and device.pending is True and device.must_approve["dangerous"] is True  # 確かめ待ちのまま
    assert [(e.place, e.setting) for e in detect.find_manual_edits(effective)] == [("device:osaka1", "folder")]


def test_renaming_to_a_name_with_a_stale_record_while_moving_is_confirmed_and_recorded(world: World):
    loosen_dangerous(world, ("大阪",))
    world.edit_devices(lambda d: d.devices.__delitem__(2))
    world.edit_devices(lambda d: d.devices.append(make_device("manual1", ("東京", "支社"))))
    plan = plan_of(world, lambda d: editing.update_device(d, "manual1", {"name": "osaka1", "folder": "大阪"}))
    assert plan.needs_confirm and [m.device for m in plan.moves] == ["osaka1"]  # 移すので確認が出て、記録も1件以上書かれる
    assert [r.payload["after"] for r in plan.records] == ["大阪"]


def test_a_case_only_rename_does_not_clear_the_record_of_the_same_device(world: World):
    edit(world, lambda d: editing.update_device(d, "osaka1", {"name": "OSAKA1"}))
    assert world.effective().saved.get("device:osaka1", "folder") == "大阪"


def test_removing_and_adding_a_folder_clears_the_placement_records_that_still_point_at_it(world: World):
    """手で移された機器の保存した置き場所が、消したフォルダを指したまま残ると、同じフォルダを足し直したときに効いてしまう。"""
    loosen_dangerous(world, ("東京", "本社"))
    world.edit_devices(lambda d: d.devices.__setitem__(0, replace(d.devices[0], folder=("大阪",))))  # core1 を手で移した（記録は コア のまま）
    assert world.effective().saved.get("device:core1", "folder") == "東京/本社/コア"
    remove = plan_of(world, lambda d: editing.remove_folder(d, ("東京", "本社", "コア")))
    assert not remove.needs_confirm and remove.lowerings == ()
    assert [(r.payload["place"], r.payload["before"], r.payload["after"]) for r in remove.records
            if r.payload["place"].startswith("device:")] == [("device:core1", "東京/本社/コア", None)]
    change.apply_plan(world.paths, remove, world.log())
    assert world.effective().saved.get("device:core1", "folder") is None
    add = plan_of(world, lambda d: editing.add_folder(d, ("東京", "本社"), "コア"))
    assert not add.needs_confirm and add.lowerings == () and add.records == ()  # 消したときに戻してあるので、足すときは何も無い
    change.apply_plan(world.paths, add, world.log())
    world.edit_devices(lambda d: d.devices.__setitem__(0, replace(d.devices[0], folder=("東京", "本社", "コア"))))  # 手で コア へ戻した
    effective = world.effective()
    device = effective.device_by_name("core1")
    assert device is not None and device.pending is True and device.must_approve["dangerous"] is True  # 古い記録で確かめ済みにならない
    assert [(e.place, e.setting) for e in detect.find_manual_edits(effective)] == [("device:core1", "folder")]


def test_adding_a_folder_clears_a_placement_record_that_points_at_it_and_below(world: World):
    world.place_on_screen("ghost1", "東京/横浜")
    world.place_on_screen("ghost2", "東京/横浜/港")
    world.place_on_screen("ghost3", "大阪")
    plan = plan_of(world, lambda d: editing.add_folder(d, ("東京",), "横浜"))
    assert sorted((r.payload["place"], r.payload["after"]) for r in plan.records) == [
        ("device:ghost1", None), ("device:ghost2", None)]
    assert not plan.needs_confirm and plan.lowerings == ()


def test_renaming_a_folder_clears_the_placement_records_that_point_at_the_new_path(world: World):
    world.place_on_screen("ghost1", "東京/横浜")
    plan = plan_of(world, lambda d: editing.rename_folder(d, ("東京", "支社"), "横浜"))
    assert [(r.payload["place"], r.payload["before"], r.payload["after"]) for r in plan.records
            if r.payload["place"] == "device:ghost1"] == [("device:ghost1", "東京/横浜", None)]


# ---- 確認の窓の「元」のフォルダ（レビューの指摘） ----


def test_the_move_table_shows_the_saved_placement_as_the_source_like_the_item_row(world: World):
    loosen_dangerous(world, ("大阪",))
    world.edit_devices(lambda d: d.devices.__setitem__(0, replace(d.devices[0], folder=("大阪",))))  # core1 を手で移した
    picks = [("device:core1", "folder")]
    plan = change.plan_change(world.paths, change.adopt_changes(world.paths, picks))
    [item] = plan.items
    [move] = plan.moves
    assert (item.before, item.after) == ("東京/本社/コア", "大阪")
    assert (move.old_folder, move.new_folder) == ("東京/本社/コア", "大阪")  # 上の行と移動の表が食い違わない


def test_the_move_table_falls_back_to_the_file_folder_when_there_is_no_saved_placement(world: World):
    world.edit_devices(lambda d: d.devices.append(make_device("manual1", ("大阪",))))  # 記録が無い
    plan = change.plan_change(world.paths, [change.move_device_change("manual1", "東京/支社")])
    assert [(m.old_folder, m.new_folder) for m in plan.moves] == [("大阪", "東京/支社")]


def test_a_device_edit_move_also_shows_the_saved_placement_as_the_source(world: World):
    world.edit_devices(lambda d: d.devices.__setitem__(0, replace(d.devices[0], folder=("大阪",))))
    plan = plan_of(world, lambda d: editing.update_device(d, "core1", {"folder": "東京/支社"}))
    assert [(m.old_folder, m.new_folder) for m in plan.moves] == [("東京/本社/コア", "東京/支社")]


# ---- フォルダを別のフォルダの中へ移す（REQ-30）----


def folder_moved_lines(world: World) -> list[dict]:
    return [e["payload"] for e in world.audit_entries() if e["kind"] == "folder_moved"]


def test_moving_a_folder_always_needs_confirmation_even_when_it_is_empty_and_nothing_changes(world: World):
    """決定者の回答（2026-11-16）：効く設定が変わらなくても、確認は常に出す。中が空のフォルダでも同じ。"""
    world.edit_devices(lambda d: d.roots.append(Folder("空")))
    world.confirm_everything()
    snapshot = files(world)
    plan = plan_of(world, lambda d: editing.move_folder(d, ("空",), ("大阪",)))
    assert plan.needs_confirm and plan.moves == () and plan.lowerings == ()  # 機器も下がる項目も無いが、確認は要る
    assert plan.folder_moves == (("空", "大阪/空", 0),)
    assert [(r.kind, dict(r.payload)) for r in plan.records] == [("folder_moved", {"old_path": "空", "new_path": "大阪/空"})]
    assert files(world) == snapshot  # 確かめて書くまで、ファイルは変わらない


def test_moving_a_folder_to_a_place_with_the_same_effective_values_is_still_confirmed(world: World):
    plan = plan_of(world, lambda d: editing.move_folder(d, ("東京", "本社"), ("大阪",)))  # どのフォルダも「引き継ぐ」のまま
    assert plan.needs_confirm and plan.lowerings == ()
    assert {m.device for m in plan.moves} == {"core1", "hq1"}
    assert all(m.before == m.after for m in plan.moves)  # 効く値は同じ（それでも確認を出す）


def test_the_audit_records_of_a_folder_move_are_the_folder_first_then_the_saved_values_then_one_per_device(world: World):
    world.save_on_screen("folder:東京/本社", "must_approve.dangerous", False, before="inherit")
    world.edit_devices(lambda d: loosen_folder(d, ("東京", "本社"), dangerous=False))
    world.confirm_everything()
    plan = plan_of(world, lambda d: editing.move_folder(d, ("東京", "本社"), ("大阪",)))
    kinds = [r.kind for r in plan.records]
    assert kinds[0] == "folder_moved" and kinds.count("folder_moved") == 1
    assert dict(plan.records[0].payload) == {"old_path": "東京/本社", "new_path": "大阪/本社"}
    carried = [(r.payload["place"], r.payload["setting"], r.payload["before"], r.payload["after"]) for r in plan.records[1:]
               if str(r.payload["place"]).startswith("folder:")]
    assert ("folder:大阪/本社", "must_approve.dangerous", INHERIT, False) in carried  # 保存した値を新しいパスへ
    assert ("folder:東京/本社", "must_approve.dangerous", False, INHERIT) in carried  # 古いパスは「引き継ぐ」に戻す
    devices = [(r.payload["place"], r.payload["before"], r.payload["after"]) for r in plan.records if r.kind == "protected_setting_changed"
               and str(r.payload["place"]).startswith("device:")]
    assert sorted(devices) == [("device:core1", "東京/本社/コア", "大阪/本社/コア"), ("device:hq1", "東京/本社", "大阪/本社")]
    assert kinds.index("folder_moved") < min(i for i, r in enumerate(plan.records) if str(r.payload.get("place", "")).startswith("device:"))
    # 機器の置き場所の記録は1台につき1件だけ（名前の引き継ぎの記録と重ねて書かない）
    assert [p for p, _, _ in devices].count("device:core1") == 1 and [p for p, _, _ in devices].count("device:hq1") == 1
    assert [r.kind for r in plan.records if r.kind not in ("folder_moved", "protected_setting_changed")] == []


def test_applying_a_folder_move_writes_the_records_first_then_the_file_and_keeps_every_effective_value(world: World):
    world.save_on_screen("folder:東京/本社", "must_approve.dangerous", False, before="inherit")
    world.edit_devices(lambda d: loosen_folder(d, ("東京", "本社"), dangerous=False))
    world.confirm_everything()
    before = world.effective()
    plan = plan_of(world, lambda d: editing.move_folder(d, ("東京", "本社"), ("大阪",)))
    audit_lines = len(world.audit_entries())
    applied = change.apply_plan(world.paths, plan, world.log())
    assert applied.devices_written and applied.items == len(plan.records)
    assert folder_moved_lines(world) == [{"old_path": "東京/本社", "new_path": "大阪/本社"}]
    assert world.audit_entries()[audit_lines]["kind"] == "folder_moved"  # フォルダ自体の移動が最初
    moved = world.read_devices()
    assert moved.find_device("core1").folder == ("大阪", "本社", "コア") and moved.find_device("hq1").folder == ("大阪", "本社")
    assert moved.folder(("大阪", "本社", "コア")) is not None and moved.folder(("東京", "本社")) is None
    after = world.effective()
    assert detect.find_manual_edits(after) == []  # 画面で確かめた値として、新しいパスに引き継がれている
    assert after.saved.get("folder:大阪/本社", "must_approve.dangerous") is False
    assert after.saved.get("folder:東京/本社", "must_approve.dangerous") == INHERIT
    assert after.saved.get("device:core1", "folder") == "大阪/本社/コア"
    assert after.device_by_name("hq1").must_approve["dangerous"] is False  # type: ignore[union-attr]
    assert before.device_by_name("hq1").must_approve["dangerous"] is False  # type: ignore[union-attr]


def test_moving_a_folder_under_a_looser_folder_shows_the_lowering_and_the_move_table_marks_it(world: World):
    loosen_dangerous(world, ("大阪",))
    plan = plan_of(world, lambda d: editing.move_folder(d, ("東京", "本社"), ("大阪",)))
    assert plan.needs_confirm
    [lowering] = plan.lowerings
    assert lowering.setting == "must_approve.dangerous" and set(lowering.devices) == {"core1", "hq1"}
    assert "東京/本社" not in lowering.folders and "大阪/本社" in lowering.folders  # 影響するフォルダは移した後のパス
    assert all(m.before.must_approve["dangerous"] is True and m.after.must_approve["dangerous"] is False for m in plan.moves)


def test_moving_a_folder_to_the_top_level_is_confirmed_and_carries_an_inherited_permission_away(world: World):
    world.save_on_screen("folder:東京", "llm_profiles", [ID_A], before="inherit")
    world.edit_devices(lambda d: loosen_folder(d, ("東京",), llm_profiles=permission_of([ID_A])))
    world.confirm_everything()
    plan = plan_of(world, lambda d: editing.move_folder(d, ("東京", "本社"), ()))  # 東京の許可を引き継がなくなる（安全側）
    assert plan.needs_confirm and plan.lowerings == () and plan.folder_moves == (("東京/本社", "本社", 2),)
    assert dict(plan.records[0].payload) == {"old_path": "東京/本社", "new_path": "本社"}
    assert all(m.before.llm_profiles == (ID_A,) and m.after.llm_profiles == () for m in plan.moves)
    change.apply_plan(world.paths, plan, world.log())
    assert world.read_devices().find_device("hq1").folder == ("本社",) and detect.find_manual_edits(world.effective()) == []


def test_moving_a_folder_does_not_touch_a_saved_placement_record_that_has_no_device_in_the_file(world: World):
    """手で消した機器の保存した置き場所だけが残っているとき、古いパスのまま残さず新しいパスへ引き継ぐ（同じパスを作り直しても効かないように）。"""
    world.place_on_screen("ghost1", "東京/本社")
    plan = plan_of(world, lambda d: editing.move_folder(d, ("東京", "本社"), ("大阪",)))
    ghost = [r for r in plan.records if r.payload.get("place") == "device:ghost1"]
    assert [(r.payload["before"], r.payload["after"]) for r in ghost] == [("東京/本社", "大阪/本社")]


def test_moving_a_folder_to_its_current_parent_does_nothing(world: World):
    snapshot = files(world)
    plan = plan_of(world, lambda d: editing.move_folder(d, ("東京", "本社"), ("東京",)))
    assert not plan.needs_confirm and plan.records == () and not plan.devices_changed and plan.folder_moves == ()
    assert files(world) == snapshot


def test_a_folder_move_is_refused_when_the_audit_log_cannot_be_written_and_no_file_changes(world: World):
    world.audit_file.write_text(world.audit_file.read_text("utf-8") + "これは壊れた行です\n", "utf-8")  # 鎖が切れた
    snapshot = files(world)
    with pytest.raises(ChangeError) as info:
        plan_of(world, lambda d: editing.move_folder(d, ("東京", "支社"), ("大阪",)))
    assert info.value.code == "audit_error" and files(world) == snapshot


def test_when_writing_the_folder_moved_line_fails_nothing_else_is_written(world: World, monkeypatch):
    plan = plan_of(world, lambda d: editing.move_folder(d, ("東京", "支社"), ("大阪",)))
    devices_before, audit_before = world.devices_file.read_bytes(), world.audit_file.read_bytes()

    def fail(self, kind, **fields):
        raise AuditError("write_failed", "書けません")

    monkeypatch.setattr(AuditLog, "record", fail)
    with pytest.raises(ChangeError) as info:
        change.apply_plan(world.paths, plan, world.log())
    assert info.value.code == "audit_error"
    assert world.devices_file.read_bytes() == devices_before and world.audit_file.read_bytes() == audit_before


def test_a_folder_move_plan_is_refused_without_an_audit_log_place(world: World):
    paths = replace(world.paths, audit_file=None)
    with pytest.raises(ChangeError) as info:
        change.plan_devices_edit(paths, lambda d: editing.move_folder(d, ("東京", "支社"), ("大阪",)))
    assert info.value.code == "audit_unavailable"


def test_a_folder_move_plan_is_refused_when_the_file_changed_after_it_was_made(world: World):
    plan = plan_of(world, lambda d: editing.move_folder(d, ("東京", "支社"), ("大阪",)))
    world.edit_devices(lambda d: d.devices.append(make_device("late1", ("大阪",))))
    after = files(world)
    with pytest.raises(ChangeError) as info:
        change.apply_plan(world.paths, plan, world.log())
    assert info.value.code == "stale" and files(world) == after


def test_dragging_a_device_passes_only_the_folder_field_and_is_confirmed_and_recorded_like_a_move(world: World):
    """機器のドラッグは、機器を直す今の口にフォルダの欄だけを渡す。確認と記録は、今の機器の移動と同じ。"""
    loosen_dangerous(world, ("大阪",))
    by_drag = plan_of(world, lambda d: editing.update_device(d, "core1", {"folder": "大阪"}))
    by_dialog = plan_of(world, lambda d: editing.update_device(d, "core1", {**editing.device_to_raw(d.find_device("core1")),
                                                                            "folder": "大阪"}))
    assert by_drag.needs_confirm and by_drag.folder_moves == ()
    assert [(r.kind, dict(r.payload)) for r in by_drag.records] == [(r.kind, dict(r.payload)) for r in by_dialog.records]
    assert by_drag.moves == by_dialog.moves and by_drag.lowerings == by_dialog.lowerings
    change.apply_plan(world.paths, by_drag, world.log())
    assert changed_lines(world)[-1] == {"place": "device:core1", "setting": "folder", "before": "東京/本社/コア", "after": "大阪"}
    assert folder_moved_lines(world) == []  # 機器の移動では、フォルダの移動の記録は書かない


# ---- 書けないとき ----


def test_when_the_audit_log_cannot_be_written_the_plan_is_refused_and_no_file_changes(world: World):
    world.audit_file.write_text(world.audit_file.read_text("utf-8") + "これは壊れた行です\n", "utf-8")  # 鎖が切れた
    snapshot = files(world)
    with pytest.raises(ChangeError) as info:
        plan_of(world, lambda d: editing.add_device(d, new_fields()))
    assert info.value.code == "audit_error" and "監査ログに書けないので変えていません" in info.value.message
    assert files(world) == snapshot
    plan = plan_of(world, lambda d: editing.update_device(d, "hq1", {"host": "192.0.2.80"}))  # 記録が要らない直しはできる
    change.apply_plan(world.paths, plan, None)
    assert world.read_devices().find_device("hq1").host == "192.0.2.80"


def test_when_writing_the_audit_log_fails_at_apply_the_devices_file_is_not_written(world: World, monkeypatch):
    plan = plan_of(world, lambda d: editing.add_device(d, new_fields()))
    devices_before = world.devices_file.read_bytes()

    def fail(self, kind, **fields):
        raise AuditError("write_failed", "書けません")

    monkeypatch.setattr(AuditLog, "record", fail)
    with pytest.raises(ChangeError) as info:
        change.apply_plan(world.paths, plan, world.log())
    assert info.value.code == "audit_error" and "監査ログに書けないので変えていません" in info.value.message
    assert world.devices_file.read_bytes() == devices_before


def test_a_plan_is_refused_when_the_file_changed_after_it_was_made(world: World):
    plan = plan_of(world, lambda d: editing.update_device(d, "core1", {"folder": "大阪"}))
    world.edit_devices(lambda d: d.devices.append(make_device("late1", ("大阪",))))
    after = files(world)
    with pytest.raises(ChangeError) as info:
        change.apply_plan(world.paths, plan, world.log())
    assert info.value.code == "stale" and files(world) == after


def test_wrong_input_is_returned_by_field_through_the_plan_and_writes_nothing(world: World):
    snapshot = files(world)
    with pytest.raises(ChangeError) as info:
        plan_of(world, lambda d: editing.add_device(d, new_fields(host="", port="0")))
    assert info.value.code == "invalid_input" and set(info.value.errors) == {"host", "port"}
    with pytest.raises(ChangeError) as info:
        plan_of(world, lambda d: editing.remove_device(d, "nope"))
    assert info.value.code == "not_found"
    assert files(world) == snapshot


# ---- REQ-78：足した機器の置き場所の記録の出どころ ----
def test_the_source_of_the_placement_record_is_screen_unless_import_is_given(world: World):
    plan = change.plan_devices_edit(world.paths, lambda devices: editing.add_device(devices, new_fields()))
    assert [(r.kind, dict(r.payload)) for r in plan.records] == [
        ("device_placed", {"device": "new1", "folder": "東京/本社", "source": "screen"})]
    imported = change.plan_devices_edit(world.paths, lambda devices: editing.add_device(devices, new_fields(name="new2")), "import")
    assert [(r.kind, dict(r.payload)) for r in imported.records] == [
        ("device_placed", {"device": "new2", "folder": "東京/本社", "source": "import"})]
    assert not imported.needs_confirm  # 出どころを変えても、確認は要らないままで、書ける
    change.apply_plan(world.paths, imported, world.log())
    assert [line["source"] for line in placed_lines(world) if line["device"] == "new2"] == ["import"]
