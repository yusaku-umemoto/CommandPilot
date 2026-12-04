"""起動時の、手での書き換えの検出（REQ-25。ADR-0005 決定4）。値はすべて架空。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.safety.audit import AuditLog, verify_audit_log
from commandpilot.safety.protected import detect
from commandpilot.settings.config import ApprovalStage, Config
from commandpilot.settings.devices import model
from tests.protected_support import ID_A, ID_B, World, loosen_folder


@pytest.fixture
def world(tmp_path: Path) -> World:
    w = World(tmp_path)
    w.write_devices()
    w.write_config(Config())
    w.confirm_everything()  # 手を入れる前は、ファイルと画面で保存した値が同じ
    return w


def run_detection(world: World):
    return detect.detect_and_record(world.effective(), world.log())


def edits_of(world: World) -> dict[tuple[str, str], detect.ManualEdit]:
    return {(e.place, e.setting): e for e in detect.find_manual_edits(world.effective())}


def test_nothing_is_found_when_the_files_match_the_saved_values(world: World):
    before = world.audit_kinds()
    result = run_detection(world)
    assert result.edits == () and result.write_error == "" and result.written == 0
    assert world.audit_kinds() == before  # 何も書かない


def test_lowering_the_config_by_hand_is_found_recorded_and_keeps_the_saved_value_in_effect(world: World):
    world.edit_config(approval_stage=ApprovalStage.AUTO, host_key_auto_accept=True)
    result = run_detection(world)
    found = {(e.place, e.setting): e for e in result.edits}
    stage = found[("config.toml", "safety.approval_stage")]
    assert (stage.saved, stage.found, stage.lowered) == ("semi_auto", "auto", True)
    auto = found[("config.toml", "safety.host_key_auto_accept")]
    assert (auto.saved, auto.found, auto.lowered) == (False, True, True)
    # 監査ログに、見つけた1件ごとに書く（場所・名前・保存した値・見つけた値）
    written = [e for e in world.audit_entries() if e["kind"] == "protected_setting_manual_edit_found"]
    assert result.written == 2 and len(written) == 2
    by_setting = {e["payload"]["setting"]: e["payload"] for e in written}
    assert by_setting["safety.approval_stage"] == {"place": "config.toml", "setting": "safety.approval_stage",
                                                    "saved": "semi_auto", "found": "auto"}
    assert verify_audit_log(world.audit_file).status == "ok"
    # 前の値で動く
    effective = world.effective()
    assert effective.approval_stage is ApprovalStage.SEMI_AUTO
    assert effective.host_key_auto_accept is False


def test_raising_the_config_by_hand_takes_effect_at_once_and_is_still_recorded(world: World):
    world.edit_config(approval_stage=ApprovalStage.MANUAL)
    result = run_detection(world)
    found = {(e.place, e.setting): e for e in result.edits}
    assert found[("config.toml", "safety.approval_stage")].lowered is False
    assert world.effective().approval_stage is ApprovalStage.MANUAL  # 上げた値はすぐ効く
    assert "protected_setting_manual_edit_found" in world.audit_kinds()


def test_the_hidden_target_check_mode_written_by_hand_is_not_a_manual_edit(world: World):
    """REQ-68：接続先確認モードは公開の前に隠した。ファイルに書いても、手での書き換えとして見つけず、監査ログにも書かない。"""
    world.edit_config(target_check_mode=True)
    before = world.audit_kinds()
    result = run_detection(world)
    assert result.edits == () and result.written == 0
    assert world.audit_kinds() == before
    assert world.effective().config.safety.target_check_mode is True  # ファイルの値は読める


def test_a_folder_value_loosened_by_hand_is_found_and_the_default_keeps_working(world: World):
    world.edit_devices(lambda d: loosen_folder(d, ("東京",), dangerous=False, host_key_auto_accept=True,
                                               llm_profiles=model.permission_of([ID_A])))
    edits = edits_of(world)
    assert set(edits) == {("folder:東京", "must_approve.dangerous"), ("folder:東京", "host_key_auto_accept"),
                          ("folder:東京", "llm_profiles")}
    assert edits[("folder:東京", "must_approve.dangerous")].saved == "inherit"
    assert edits[("folder:東京", "must_approve.dangerous")].found is False
    assert edits[("folder:東京", "llm_profiles")].found == [ID_A]
    assert all(e.lowered for e in edits.values())
    core = world.effective().device_by_name("core1")
    assert core is not None and core.must_approve["dangerous"] is True and core.llm_profiles == ()
    assert core.host_key_auto_accept is False and core.pending is True


def test_a_folder_value_raised_by_hand_is_found_as_raised_and_takes_effect(world: World):
    world.save_on_screen("folder:東京", "must_approve.dangerous", False, before="inherit")
    world.edit_devices(lambda d: loosen_folder(d, ("東京",), dangerous=False))
    world.confirm_everything()
    assert world.effective().device_by_name("core1").must_approve["dangerous"] is False  # type: ignore[union-attr]
    world.edit_devices(lambda d: loosen_folder(d, ("東京",), dangerous="inherit"))  # 手で「引き継ぐ」に戻した（厳しくなる）
    edit = edits_of(world)[("folder:東京", "must_approve.dangerous")]
    assert (edit.saved, edit.found, edit.lowered) == (False, "inherit", False)
    assert world.effective().device_by_name("core1").must_approve["dangerous"] is True  # type: ignore[union-attr]


def test_a_parent_change_hidden_by_every_child_is_still_lowered_for_the_parent_itself(world: World):
    """親の値を手で緩めると、親自身（と、自分の値を持たない子）の効く値が下がる。印は「下がる」。"""
    world.edit_devices(lambda d: loosen_folder(d, ("東京",), dangerous=False))
    assert edits_of(world)[("folder:東京", "must_approve.dangerous")].lowered is True


def test_a_folder_change_that_changes_no_effective_value_is_listed_but_not_lowered(world: World):
    """「引き継ぐ」を、効く値と同じ値（必ず承認オン）に書き換えても、効く値は変わらない。違いとしては挙げるが、下げる書き換えではない。"""
    world.edit_devices(lambda d: loosen_folder(d, ("東京",), dangerous=True))
    edit = edits_of(world)[("folder:東京", "must_approve.dangerous")]
    assert (edit.saved, edit.found, edit.lowered) == ("inherit", True, False)


def test_reordering_the_allowed_profiles_is_not_a_manual_edit(world: World):
    world.save_on_screen("folder:東京", "llm_profiles", [ID_A, ID_B], before="inherit")
    world.edit_devices(lambda d: loosen_folder(d, ("東京",), llm_profiles=model.permission_of([ID_B, ID_A])))
    assert ("folder:東京", "llm_profiles") not in edits_of(world)


def test_a_device_not_recorded_in_a_loosened_folder_is_found_and_runs_on_the_defaults(world: World):
    world.save_on_screen("folder:大阪", "must_approve.dangerous", False, before="inherit")
    world.edit_devices(lambda d: (loosen_folder(d, ("大阪",), dangerous=False),
                                  d.devices.append(replace(d.devices[0], name="osaka2", host="198.51.100.6", folder=("大阪",)))))
    edits = edits_of(world)
    placed = edits[("device:osaka2", "folder")]
    assert (placed.saved, placed.found, placed.lowered) == (None, "大阪", True)
    assert world.effective().device_by_name("osaka2").must_approve["dangerous"] is True  # type: ignore[union-attr]
    result = run_detection(world)
    assert any(e.place == "device:osaka2" for e in result.edits)
    recorded = [e["payload"] for e in world.audit_entries() if e["kind"] == "protected_setting_manual_edit_found"]
    assert {"place": "device:osaka2", "setting": "folder", "saved": None, "found": "大阪"} in recorded


def test_a_device_not_recorded_in_a_strict_folder_is_not_found(world: World):
    world.edit_devices(lambda d: d.devices.append(replace(d.devices[0], name="osaka2", host="198.51.100.6", folder=("大阪",))))
    assert ("device:osaka2", "folder") not in edits_of(world)


def test_a_device_placed_by_the_import_is_not_found(world: World):
    world.save_on_screen("folder:大阪", "must_approve.dangerous", False, before="inherit")
    world.edit_devices(lambda d: (loosen_folder(d, ("大阪",), dangerous=False),
                                  d.devices.append(replace(d.devices[0], name="osaka2", host="198.51.100.6", folder=("大阪",)))))
    world.place_on_screen("osaka2", "大阪", source="import", entrance="cli")  # 取り込み（CLI）が記録した置き場所
    assert ("device:osaka2", "folder") not in edits_of(world)
    assert world.effective().device_by_name("osaka2").must_approve["dangerous"] is False  # type: ignore[union-attr]


def test_a_device_moved_by_hand_to_a_looser_folder_is_found(world: World):
    world.save_on_screen("folder:大阪", "must_approve.dangerous", False, before="inherit")
    world.edit_devices(lambda d: (loosen_folder(d, ("大阪",), dangerous=False),
                                  d.devices.__setitem__(0, replace(d.devices[0], folder=("大阪",)))))
    edit = edits_of(world)[("device:core1", "folder")]
    assert (edit.saved, edit.found, edit.lowered) == ("東京/本社/コア", "大阪", True)


def test_a_device_moved_by_hand_to_a_stricter_place_is_not_found_and_is_stricter_at_once(world: World):
    world.save_on_screen("folder:大阪", "must_approve.dangerous", False, before="inherit")
    world.edit_devices(lambda d: loosen_folder(d, ("大阪",), dangerous=False))
    world.place_on_screen("osaka1", "大阪")
    assert world.effective().device_by_name("osaka1").must_approve["dangerous"] is False  # type: ignore[union-attr]
    world.edit_devices(lambda d: d.devices.__setitem__(2, replace(d.devices[2], folder=("東京", "支社"))))
    assert ("device:osaka1", "folder") not in edits_of(world)
    assert world.effective().device_by_name("osaka1").must_approve["dangerous"] is True  # type: ignore[union-attr]


def test_a_place_that_is_not_in_the_files_is_not_listed(world: World):
    """画面で保存した記録があっても、手で消したフォルダは挙げない。"""
    world.save_on_screen("folder:消した", "must_approve.dangerous", False, before="inherit")
    world.place_on_screen("gone", "消した")
    assert all("消した" not in e.place and e.place != "device:gone" for e in edits_of(world).values())


def test_the_same_edit_is_not_written_twice_but_is_still_shown(world: World):
    world.edit_config(approval_stage=ApprovalStage.AUTO)
    first = run_detection(world)
    assert first.written == 1 and len(first.edits) == 1
    lines = len(world.audit_entries())
    second = run_detection(world)
    assert second.written == 0 and len(second.edits) == 1 and len(world.audit_entries()) == lines  # 起動のたびに行を足さない
    world.edit_config(approval_stage=ApprovalStage.MANUAL)  # 別の値に書き換えたら、また書く
    assert run_detection(world).written == 1


def test_a_failure_to_write_the_audit_log_is_reported_but_the_edits_are_still_returned(world: World, monkeypatch):
    world.edit_config(approval_stage=ApprovalStage.AUTO)
    effective = world.effective()
    blocker = world.audit_file.parent.parent / "blocker"
    blocker.write_text("x")
    broken = AuditLog(blocker / "audit.jsonl", entrance="gui")  # 親がファイルなので書けない
    result = detect.detect_and_record(effective, broken)
    assert len(result.edits) == 1 and result.written == 0
    assert "記録できませんでした" in result.write_error


def test_without_an_audit_log_the_edits_are_returned_with_the_reason(world: World):
    world.edit_config(approval_stage=ApprovalStage.AUTO)
    result = detect.detect_and_record(world.effective(), None)
    assert len(result.edits) == 1 and "監査ログの場所が決まっていない" in result.write_error


def test_with_a_broken_audit_chain_every_setting_is_compared_with_the_defaults(world: World):
    world.edit_config(approval_stage=ApprovalStage.MANUAL, host_key_auto_accept=True)
    world.audit_file.write_bytes(world.audit_file.read_bytes()[:-5])  # 最後の行を壊す
    effective = world.effective()
    assert effective.problem
    assert effective.saved.recorded == {}
    edits = {(e.place, e.setting) for e in detect.find_manual_edits(effective)}
    assert ("config.toml", "safety.approval_stage") in edits  # 初期値（半自動）と違う
    result = detect.detect_and_record(effective, world.log())
    assert result.write_error  # 鎖が壊れているので、記録も書けない（それでも画面には知らせる）
    assert len(result.edits) >= 2


def test_a_manual_edit_that_matches_after_the_screen_confirms_it_is_not_found_again(world: World):
    world.edit_config(approval_stage=ApprovalStage.AUTO)
    run_detection(world)
    world.save_on_screen("config.toml", "safety.approval_stage", "auto", before="semi_auto")  # 画面で確かめた
    assert detect.find_manual_edits(world.effective()) == []
    assert world.effective().approval_stage is ApprovalStage.AUTO


def test_same_value_treats_lists_as_sets_and_does_not_confuse_true_with_one():
    assert detect.same_value([ID_A, ID_B], [ID_B, ID_A]) and not detect.same_value([ID_A], [ID_B])
    assert not detect.same_value(True, 1) and not detect.same_value(1, True)
    assert detect.same_value("inherit", "inherit") and not detect.same_value("inherit", False)
