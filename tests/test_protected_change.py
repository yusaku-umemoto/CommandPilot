"""保護された設定の変更：計画 → 確認 → 監査ログ → ファイル（REQ-25。ADR-0005 決定4）。値はすべて架空。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.safety.audit import AuditLog
from commandpilot.safety.protected import change, describe, detect
from commandpilot.safety.protected.change import ChangeError, SettingChange
from commandpilot.settings.config import ApprovalStage, Config, load_config
from commandpilot.settings.devices import model
from tests.protected_support import ID_A, ID_B, World, loosen_folder, make_device, sample_devices


@pytest.fixture
def world(tmp_path: Path) -> World:
    w = World(tmp_path)
    w.write_devices()
    w.write_config(Config())
    w.confirm_everything()
    return w


def set_(place: str, setting: str, value) -> SettingChange:
    return SettingChange(place, setting, value)


def changed_lines(world: World) -> list[dict]:
    return [e["payload"] for e in world.audit_entries() if e["kind"] == "protected_setting_changed"]


# ---- 下げる変更と上げる変更の見分け ----


def test_lowering_the_approval_stage_needs_a_confirmation_and_writes_nothing_yet(world: World):
    config_before, devices_before, audit_before = (world.config_file.read_bytes(), world.devices_file.read_bytes(),
                                                   world.audit_file.read_bytes())
    plan = change.plan_change(world.paths, [set_("config.toml", "safety.approval_stage", "auto")])
    assert plan.needs_confirm and [l.setting for l in plan.lowerings] == ["safety.approval_stage"]
    assert (plan.lowerings[0].stage_from, plan.lowerings[0].stage_to) == ("semi_auto", "auto")
    assert [(i.place, i.setting, i.before, i.after) for i in plan.items] == [
        ("config.toml", "safety.approval_stage", "semi_auto", "auto")]
    assert (world.config_file.read_bytes(), world.devices_file.read_bytes(), world.audit_file.read_bytes()) == (
        config_before, devices_before, audit_before)  # 計画では何も書かない


def test_raising_the_approval_stage_is_not_a_lowering(world: World):
    plan = change.plan_change(world.paths, [set_("config.toml", "safety.approval_stage", "manual")])
    assert not plan.needs_confirm and plan.lowerings == ()
    applied = change.apply_plan(world.paths, plan, world.log())
    assert applied.items == 1 and applied.config_written is True and applied.devices_written is False
    config = load_config(world.config_file)
    assert config.safety.approval_stage is ApprovalStage.MANUAL
    assert [(p["setting"], p["before"], p["after"]) for p in changed_lines(world)][-1:] == [
        ("safety.approval_stage", "semi_auto", "manual")]


@pytest.mark.parametrize("setting, value, lowering", [
    ("safety.approval_stage", "auto", "safety.approval_stage"),
    ("safety.host_key_auto_accept", True, "safety.host_key_auto_accept"),
])
def test_global_lowerings_are_named(world: World, setting, value, lowering):
    plan = change.plan_change(world.paths, [set_("config.toml", setting, value)])
    assert [l.setting for l in plan.lowerings] == [lowering]


@pytest.mark.parametrize("value", [True, False])
def test_the_hidden_target_check_mode_is_refused_as_an_unknown_name(world: World, value: bool):
    """REQ-68：接続先確認モードは公開の前に隠した。変更の受け付けは「知らない設定の名前」として断り、何も書かない。"""
    before = (world.config_file.read_bytes(), world.devices_file.read_bytes(), world.audit_file.read_bytes())
    with pytest.raises(ChangeError) as caught:
        change.plan_change(world.paths, [set_("config.toml", "safety.target_check_mode", value)])
    assert caught.value.code == "invalid_input" and "知らない設定の名前" in caught.value.message
    assert (world.config_file.read_bytes(), world.devices_file.read_bytes(), world.audit_file.read_bytes()) == before


def test_a_folder_lowering_spreads_to_the_devices_and_folders_below_it(world: World):
    plan = change.plan_change(world.paths, [set_("folder:東京", "must_approve.dangerous", False)])
    assert plan.needs_confirm
    [lowering] = plan.lowerings
    assert lowering.setting == "must_approve.dangerous"
    assert set(lowering.devices) == {"core1", "hq1"}  # 大阪の機器は入らない
    assert set(lowering.folders) == {"東京", "東京/本社", "東京/本社/コア", "東京/支社"}


def test_a_child_that_has_its_own_value_is_not_lowered_by_the_parent(world: World):
    world.save_on_screen("folder:東京/本社", "must_approve.dangerous", True, before="inherit")
    world.edit_devices(lambda d: loosen_folder(d, ("東京", "本社"), dangerous=True))
    plan = change.plan_change(world.paths, [set_("folder:東京", "must_approve.dangerous", False)])
    [lowering] = plan.lowerings
    assert "東京/本社" not in lowering.folders and "東京/本社/コア" not in lowering.folders
    assert lowering.devices == ()  # 本社の下の機器は、自分の値で止まっている


def test_a_change_that_inherits_a_looser_parent_is_a_lowering(world: World):
    """子を「引き継ぐ」にすると、緩い親の値が効くようになる（引き継ぎで広がる）。"""
    world.save_on_screen("folder:東京", "must_approve.dangerous", False, before="inherit")
    world.save_on_screen("folder:東京/本社", "must_approve.dangerous", True, before="inherit")
    world.edit_devices(lambda d: (loosen_folder(d, ("東京",), dangerous=False), loosen_folder(d, ("東京", "本社"), dangerous=True)))
    plan = change.plan_change(world.paths, [set_("folder:東京/本社", "must_approve.dangerous", "inherit")])
    [lowering] = plan.lowerings
    assert set(lowering.devices) == {"core1", "hq1"}


def test_raising_a_folder_value_is_applied_without_a_confirmation(world: World):
    world.save_on_screen("folder:東京", "must_approve.dangerous", False, before="inherit")
    world.edit_devices(lambda d: loosen_folder(d, ("東京",), dangerous=False))
    plan = change.plan_change(world.paths, [set_("folder:東京", "must_approve.dangerous", True)])
    assert not plan.needs_confirm
    change.apply_plan(world.paths, plan, world.log())
    assert world.read_devices().folder(("東京",)).must_approve["dangerous"] is True  # type: ignore[union-attr]
    assert world.effective().device_by_name("core1").must_approve["dangerous"] is True  # type: ignore[union-attr]


def test_widening_the_llm_permission_names_the_added_profiles_and_devices(world: World):
    plan = change.plan_change(world.paths, [set_("folder:東京", "llm_profiles", [ID_A, ID_B])])
    [lowering] = plan.lowerings
    assert lowering.setting == "llm_profiles" and set(lowering.added_profiles) == {ID_A, ID_B}
    assert set(lowering.devices) == {"core1", "hq1"}
    narrowing = change.plan_change(world.paths, [set_("folder:東京", "llm_profiles", "none")])
    assert len(narrowing.items) == 1 and not narrowing.needs_confirm  # 「許可なし」を明示する：効く値は同じ（もともと許可なし）


def test_narrowing_the_llm_permission_is_not_a_lowering(world: World):
    world.save_on_screen("folder:東京", "llm_profiles", [ID_A, ID_B], before="inherit")
    world.edit_devices(lambda d: loosen_folder(d, ("東京",), llm_profiles=model.permission_of([ID_A, ID_B])))
    plan = change.plan_change(world.paths, [set_("folder:東京", "llm_profiles", [ID_A])])
    assert not plan.needs_confirm and len(plan.items) == 1


def test_a_global_auto_accept_gathers_the_devices_below(world: World):
    plan = change.plan_change(world.paths, [set_("config.toml", "safety.host_key_auto_accept", True)])
    [lowering] = plan.lowerings
    assert lowering.setting == "safety.host_key_auto_accept"
    assert set(lowering.devices) == {"core1", "hq1", "osaka1"}


def test_a_folder_auto_accept_true_is_a_lowering_and_false_is_not(world: World):
    on = change.plan_change(world.paths, [set_("folder:大阪", "host_key_auto_accept", True)])
    assert [l.setting for l in on.lowerings] == ["host_key_auto_accept"] and on.lowerings[0].devices == ("osaka1",)
    world.save_on_screen("config.toml", "safety.host_key_auto_accept", True, before=False)
    world.edit_config(host_key_auto_accept=True)
    off = change.plan_change(world.paths, [set_("folder:大阪", "host_key_auto_accept", False)])
    assert not off.needs_confirm and len(off.items) == 1


def test_moving_a_device_to_a_looser_folder_is_a_lowering_and_to_a_stricter_one_is_not(world: World):
    world.save_on_screen("folder:大阪", "must_approve.dangerous", False, before="inherit")
    world.edit_devices(lambda d: loosen_folder(d, ("大阪",), dangerous=False))
    world.confirm_everything()
    plan = change.plan_change(world.paths, [change.move_device_change("core1", "大阪")])
    assert plan.needs_confirm and plan.devices_changed is True
    [lowering] = plan.lowerings
    assert lowering.setting == "must_approve.dangerous" and lowering.devices == ("core1",)
    assert [(i.place, i.setting, i.before, i.after) for i in plan.items] == [
        ("device:core1", "folder", "東京/本社/コア", "大阪")]
    back = change.plan_change(world.paths, [change.move_device_change("osaka1", "東京/支社")])
    assert back.lowerings == ()  # 下がる項目は無い（REQ-28：移す変更は、安全側でも必ず確認の窓を通る。次のテスト）


def test_moving_a_device_always_needs_the_confirm_window_even_when_nothing_is_lowered(world: World):
    """REQ-28：依頼書は「移す前に、移した後に効く値が今とどう変わるかを見せて確かめる」としている。安全側に変わる移動も確認になり、
    計画には、移す機器ごとの今の値と移した後の値が入る。"""
    back = change.plan_change(world.paths, [change.move_device_change("osaka1", "東京/支社")])
    assert back.lowerings == () and back.needs_confirm
    [move] = back.moves
    assert (move.device, move.old_folder, move.new_folder) == ("osaka1", "大阪", "東京/支社")
    assert move.before.must_approve == move.after.must_approve and move.before.llm_profiles == ()


# ---- 札の流れ・監査ログの前後の値 ----


def test_applying_a_lowering_writes_the_audit_log_first_and_then_both_files(world: World):
    plan = change.plan_change(world.paths, [set_("folder:東京", "must_approve.dangerous", False),
                                            set_("config.toml", "safety.approval_stage", "auto")])
    applied = change.apply_plan(world.paths, plan, world.log())
    assert applied.items == 2 and applied.config_written and applied.devices_written
    assert [(p["place"], p["setting"], p["before"], p["after"]) for p in changed_lines(world)][-2:] == [
        ("folder:東京", "must_approve.dangerous", "inherit", False),
        ("config.toml", "safety.approval_stage", "semi_auto", "auto")]
    assert load_config(world.config_file).safety.approval_stage is ApprovalStage.AUTO
    assert world.read_devices().folder(("東京",)).must_approve["dangerous"] is False  # type: ignore[union-attr]
    effective = world.effective()  # 画面で保存したので、新しい値が効く
    assert effective.approval_stage is ApprovalStage.AUTO
    assert effective.device_by_name("core1").must_approve["dangerous"] is False  # type: ignore[union-attr]
    assert detect.find_manual_edits(effective) == []  # 手での書き換えとしては見つからない


def test_the_audit_entries_are_written_from_the_screen_entrance_only(world: World):
    plan = change.plan_change(world.paths, [set_("config.toml", "safety.approval_stage", "auto")])
    change.apply_plan(world.paths, plan, world.log())
    assert world.audit_entries()[-1]["actor"]["entrance"] == "gui"
    with pytest.raises(Exception):  # noqa: B017 - CLI の入口からは書けない（表の決まり）
        change.apply_plan(world.paths, plan, AuditLog(world.audit_file, entrance="cli"))


def test_when_the_audit_log_cannot_be_written_the_files_are_not_written(world: World, tmp_path: Path):
    plan = change.plan_change(world.paths, [set_("config.toml", "safety.approval_stage", "auto"),
                                            set_("folder:東京", "must_approve.dangerous", False)])
    blocker = tmp_path / "blocker"
    blocker.write_text("x")
    config_before, devices_before = world.config_file.read_bytes(), world.devices_file.read_bytes()
    with pytest.raises(ChangeError) as caught:
        change.apply_plan(world.paths, plan, AuditLog(blocker / "audit.jsonl", entrance="gui"))
    assert caught.value.code == "audit_error" and "書き換えていません" in caught.value.message
    assert (world.config_file.read_bytes(), world.devices_file.read_bytes()) == (config_before, devices_before)


def test_without_an_audit_log_nothing_can_be_applied(world: World):
    plan = change.plan_change(world.paths, [set_("config.toml", "safety.approval_stage", "manual")])
    with pytest.raises(ChangeError) as caught:
        change.apply_plan(world.paths, plan, None)
    assert caught.value.code == "audit_unavailable"
    assert load_config(world.config_file).safety.approval_stage is ApprovalStage.SEMI_AUTO


def test_a_file_that_changed_after_the_plan_is_refused(world: World):
    plan = change.plan_change(world.paths, [set_("config.toml", "safety.approval_stage", "auto")])
    lines = len(world.audit_entries())
    world.edit_devices(lambda d: loosen_folder(d, ("大阪",), outbound=False))  # 確認を出したあとで、手で書き換えられた
    with pytest.raises(ChangeError) as caught:
        change.apply_plan(world.paths, plan, world.log())
    assert caught.value.code == "stale" and "もう一度" in caught.value.message
    assert len(world.audit_entries()) == lines  # 監査ログも書かない
    assert load_config(world.config_file).safety.approval_stage is ApprovalStage.SEMI_AUTO


def test_a_failure_to_write_a_file_is_reported_and_the_next_start_finds_it_as_a_manual_edit(world: World, monkeypatch):
    plan = change.plan_change(world.paths, [set_("config.toml", "safety.approval_stage", "auto")])

    def boom(config, path):
        raise OSError(13, "denied")

    monkeypatch.setattr(change, "save_config", boom)
    with pytest.raises(ChangeError) as caught:
        change.apply_plan(world.paths, plan, world.log())
    assert caught.value.code == "write_error" and "安全側" in caught.value.message
    assert changed_lines(world)[-1]["after"] == "auto"  # 監査ログには書いてある
    effective = world.effective()
    assert effective.approval_stage is ApprovalStage.SEMI_AUTO  # ファイルが半自動のまま：厳しいほうで動く
    edits = detect.find_manual_edits(effective)
    assert [(e.setting, e.saved, e.found, e.lowered) for e in edits] == [("safety.approval_stage", "auto", "semi_auto", False)]


def test_no_change_means_no_items_and_nothing_is_written(world: World):
    plan = change.plan_change(world.paths, [set_("config.toml", "safety.approval_stage", "semi_auto"),
                                            set_("folder:東京", "must_approve.dangerous", "inherit")])
    assert plan.items == () and not plan.needs_confirm and not plan.config_changed and not plan.devices_changed
    lines = len(world.audit_entries())
    assert change.apply_plan(world.paths, plan, world.log()).items == 0
    assert len(world.audit_entries()) == lines


# ---- 手での書き換えを確かめる ----


def test_adopting_a_lowered_value_goes_through_a_confirmation_and_only_writes_the_record(world: World):
    world.edit_config(approval_stage=ApprovalStage.AUTO)
    changes = change.adopt_changes(world.paths, [("config.toml", "safety.approval_stage")])
    assert [(c.setting, c.value) for c in changes] == [("safety.approval_stage", "auto")]
    plan = change.plan_change(world.paths, changes)
    assert plan.needs_confirm and plan.config_changed is False  # ファイルは書き換えない
    config_before = world.config_file.read_bytes()
    change.apply_plan(world.paths, plan, world.log())
    assert world.config_file.read_bytes() == config_before  # 記録だけ
    assert changed_lines(world)[-1] == {"place": "config.toml", "setting": "safety.approval_stage", "before": "semi_auto",
                                        "after": "auto"}
    assert world.effective().approval_stage is ApprovalStage.AUTO and detect.find_manual_edits(world.effective()) == []


def test_adopting_a_raised_value_needs_no_confirmation(world: World):
    world.edit_config(approval_stage=ApprovalStage.MANUAL)
    plan = change.plan_change(world.paths, change.adopt_changes(world.paths, [("config.toml", "safety.approval_stage")]))
    assert not plan.needs_confirm


def test_reverting_writes_the_saved_value_back_and_records_it(world: World):
    world.edit_config(approval_stage=ApprovalStage.AUTO)
    world.edit_devices(lambda d: loosen_folder(d, ("東京",), dangerous=False))
    picks = [("config.toml", "safety.approval_stage"), ("folder:東京", "must_approve.dangerous")]
    plan = change.plan_change(world.paths, change.revert_changes(world.paths, picks))
    assert not plan.needs_confirm  # 保存した値へ戻すのは、効く値が下がらない
    change.apply_plan(world.paths, plan, world.log())
    assert load_config(world.config_file).safety.approval_stage is ApprovalStage.SEMI_AUTO
    assert world.read_devices().folder(("東京",)).must_approve["dangerous"] == "inherit"  # type: ignore[union-attr]
    assert [(p["setting"], p["before"], p["after"]) for p in changed_lines(world)][-2:] == [
        ("safety.approval_stage", "auto", "semi_auto"), ("must_approve.dangerous", False, "inherit")]
    assert detect.find_manual_edits(world.effective()) == []


def test_reverting_a_place_without_a_record_is_refused(world: World):
    world.edit_devices(lambda d: (loosen_folder(d, ("大阪",), dangerous=False),
                                  d.devices.append(replace(d.devices[0], name="osaka2", host="198.51.100.6", folder=("大阪",)))))
    with pytest.raises(ChangeError) as caught:
        change.revert_changes(world.paths, [("device:osaka2", "folder")])
    assert caught.value.code == "invalid_input" and "元には戻せません" in caught.value.message


def test_a_pick_that_is_not_a_manual_edit_is_refused(world: World):
    for picks in ([("config.toml", "safety.approval_stage")],):
        with pytest.raises(ChangeError) as caught:
            change.adopt_changes(world.paths, picks)
        assert caught.value.code == "not_found"


# ---- 入力の確かめ ----


@pytest.mark.parametrize("place, setting, value, code", [
    ("config.toml", "safety.approval_stage", "full", "invalid_input"),
    ("config.toml", "safety.approval_stage", 1, "invalid_input"),
    ("config.toml", "safety.target_check_mode", "true", "invalid_input"),
    ("config.toml", "safety.host_key_auto_accept", 1, "invalid_input"),
    ("config.toml", "safety.unknown", True, "invalid_input"),
    ("folder:東京", "must_approve.dangerous", "off", "invalid_input"),
    ("folder:東京", "must_approve.other", True, "invalid_input"),
    ("folder:東京", "host_key_auto_accept", "yes", "invalid_input"),
    ("folder:東京", "llm_profiles", [], "invalid_input"),
    ("folder:東京", "llm_profiles", ["not-an-id"], "invalid_input"),
    ("folder:東京", "llm_profiles", "everyone", "invalid_input"),
    ("folder:無い", "must_approve.dangerous", False, "not_found"),
    ("device:nothing", "folder", "東京", "not_found"),
    ("device:core1", "folder", "無い/フォルダ", "not_found"),
    ("device:core1", "folder", "", "invalid_input"),
    ("device:core1", "name", "x", "invalid_input"),
    ("elsewhere", "x", True, "invalid_input"),
])
def test_bad_requests_are_refused_and_write_nothing(world: World, place, setting, value, code):
    lines = len(world.audit_entries())
    with pytest.raises(ChangeError) as caught:
        change.plan_change(world.paths, [set_(place, setting, value)])
    assert caught.value.code == code
    assert len(world.audit_entries()) == lines


def test_an_empty_request_and_missing_paths_are_refused(world: World):
    with pytest.raises(ChangeError):
        change.plan_change(world.paths, [])
    with pytest.raises(ChangeError):
        change.plan_change(replace(world.paths, config_file=None), [set_("config.toml", "safety.approval_stage", "auto")])


def test_a_broken_settings_file_cannot_be_changed(world: World):
    world.config_file.write_text("not = = toml", "utf-8")
    with pytest.raises(ChangeError) as caught:
        change.plan_change(world.paths, [set_("config.toml", "safety.approval_stage", "auto")])
    assert caught.value.code == "config_error"


# ---- 例と警告の文 ----


def test_the_texts_for_each_lowering(world: World):
    stage_auto = describe.describe(change.plan_change(world.paths, [set_("config.toml", "safety.approval_stage", "auto")]).lowerings[0])
    assert "show running-config" in stage_auto.examples and "systemctl restart nginx" in stage_auto.examples
    assert "configure terminal" in stage_auto.examples and "自動" in stage_auto.title
    world.save_on_screen("config.toml", "safety.approval_stage", "manual", before="semi_auto")
    world.edit_config(approval_stage=ApprovalStage.MANUAL)
    to_semi = describe.describe(change.plan_change(world.paths, [set_("config.toml", "safety.approval_stage", "semi_auto")]).lowerings[0])
    assert to_semi.examples == ("show running-config", "df -h") and "半自動" in to_semi.title
    for item in model.MUST_APPROVE_ITEMS:
        text = describe.describe(describe.Lowering(f"must_approve.{item}", ("core1",)))
        assert text.warning.startswith("警告") and text.examples and model.MUST_APPROVE_LABELS[item] in text.title
    auto = describe.describe(describe.Lowering("host_key_auto_accept", ("core1",)))
    assert "機器の交換" in auto.warning and "なりすまし" in auto.warning
    assert any("初めて接続するホスト" in note for note in auto.notes)
    glob = describe.describe(describe.Lowering("safety.host_key_auto_accept"))
    assert any("その場で入力した" in note for note in glob.notes)
    llm = describe.describe(describe.Lowering("llm_profiles", ("core1",), added_profiles=(ID_A,)))
    assert ID_A in llm.notes[0] and "マスキング" in llm.notes[0]


def test_the_affected_devices_are_listed_up_to_twenty_and_the_rest_is_a_count():
    names = [f"sw{i:02d}" for i in range(25)]
    text = describe.describe(describe.Lowering("must_approve.dangerous", tuple(names)))
    assert text.device_count == 25
    assert "sw19" in text.devices and "sw20" not in text.devices and "ほか 5 台" in text.devices
    assert describe.names_text(names[:20]) == "、".join(names[:20])
    assert describe.names_text([]) == ""


def test_the_item_view_has_readable_labels_and_values():
    item = describe.item_view("folder:東京/本社", "must_approve.dangerous", "inherit", False)
    assert item["label"] == "フォルダ 東京/本社：承認必須「危険」"
    assert item["before_text"] == "親フォルダから継承" and item["after_text"] == "承認必須にしない（オフ）"
    stage = describe.item_view("config.toml", "safety.approval_stage", "semi_auto", "auto")
    assert (stage["before_text"], stage["after_text"]) == ("半自動", "自動") and stage["label"].startswith("全体の設定")
    moved = describe.item_view("device:core1", "folder", None, "大阪")
    assert moved["before_text"] == "（記録なし）" and moved["label"] == "機器 core1：所属フォルダ"
    assert describe.item_view("folder:東京", "llm_profiles", "inherit", [ID_A, ID_B])["after_text"] == f"{ID_A}、{ID_B}"
    assert describe.item_view("folder:東京", "llm_profiles", "none", "inherit")["before_text"] == "許可しない"


def test_the_many_devices_lowering_is_capped_in_a_real_plan(world: World):
    devices = sample_devices()
    devices.devices.extend(make_device(f"extra{i:02d}", ("東京", "支社"), host=f"192.0.2.{50 + i}") for i in range(25))
    world.write_devices(devices)
    world.confirm_everything()
    plan = change.plan_change(world.paths, [set_("folder:東京", "must_approve.dangerous", False)])
    text = describe.describe(plan.lowerings[0])
    assert text.device_count == 27 and "ほか 7 台" in text.devices
