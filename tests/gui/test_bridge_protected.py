"""保護された設定の画面の口（REQ-25。ADR-0005 決定4）：設定の口・フォルダの設定・計画と確認の流れ・手での書き換えの確かめ・起動の知らせ。値はすべて架空。

画面の操作は口の関数を直接呼んで確かめる（窓を開くテストは ``ui`` の印。tests/gui/test_window_ui.py）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.safety.audit import AuditError, verify_audit_log
from commandpilot.settings.config import ApprovalStage, Config, load_config
from commandpilot.settings.devices.model import permission_of
from tests.gui.helpers import Rig
from tests.protected_support import ID_A, World, loosen_folder

PROFILE_A = {"id": ID_A, "name": "本番用", "api_format": "chat-completions", "model": "m1"}
PROFILE_B = {"id": "default", "name": "既定", "api_format": "chat-completions", "model": ""}


@pytest.fixture
def world(tmp_path: Path) -> World:
    w = World(tmp_path)
    w.write_devices()
    w.write_config(Config())
    w.confirm_everything()
    return w


@pytest.fixture
def rig(tmp_path: Path, world: World):
    profiles = tmp_path / "settings" / "llm-profiles.json"
    profiles.write_text(json.dumps({"schema_version": 1, "active": "default", "profiles": [PROFILE_B, PROFILE_A]}), "utf-8")
    r = Rig(tmp_path, devices_file=world.devices_file, profiles_file=profiles)
    yield r
    r.close()


def plan(rig: Rig, *changes: tuple[str, str, object]) -> dict:
    return rig.api.protected_plan({"mode": "set", "changes": [{"place": p, "setting": s, "value": v} for p, s, v in changes]})


def saved_lines(world: World) -> list[dict]:
    return [e["payload"] for e in world.audit_entries() if e["kind"] == "protected_setting_changed"]


# ---- 設定の口 ----


def test_the_settings_view_returns_the_three_safety_rows_with_effective_file_and_saved_values(rig, world):
    result = rig.api.settings_view()
    assert result["ok"] is True and result["manual_edits"] == [] and result["audit_problem"] == ""
    rows = {row["setting"]: row for row in result["safety"]}
    assert list(rows) == ["safety.approval_stage", "safety.host_key_auto_accept", "safety.llm_profiles_default"]  # 接続先確認モードは画面から隠した（REQ-68）。全体の既定の LLM プロファイルは REQ-70
    assert (rows["safety.approval_stage"]["value"], rows["safety.approval_stage"]["file"], rows["safety.approval_stage"]["saved"]) == (
        "semi_auto", "semi_auto", "semi_auto")
    assert rows["safety.host_key_auto_accept"]["value"] is False
    assert all(row["pending"] is False and row["label"] for row in rows.values())
    assert [stage["value"] for stage in result["stages"]] == ["manual", "semi_auto", "auto"]
    assert all(stage["description"] and stage["label"] for stage in result["stages"])
    assert result["config_file"] == str(world.config_file)


def test_a_manual_edit_is_shown_as_pending_and_the_old_value_stays_in_effect(rig, world):
    world.edit_config(approval_stage=ApprovalStage.AUTO, host_key_auto_accept=True)
    result = rig.api.settings_view()
    rows = {row["setting"]: row for row in result["safety"]}
    stage = rows["safety.approval_stage"]
    assert (stage["value"], stage["file"], stage["saved"], stage["pending"]) == ("semi_auto", "auto", "semi_auto", True)
    assert rows["safety.host_key_auto_accept"]["value"] is False and rows["safety.host_key_auto_accept"]["pending"] is True
    edits = {(e["place"], e["setting"]): e for e in result["manual_edits"]}
    edit = edits[("config.toml", "safety.approval_stage")]
    assert (edit["saved_text"], edit["found_text"], edit["lowered"]) == ("半自動", "自動", True)
    assert edit["label"] == "全体の設定：承認モード"


def test_a_raised_manual_edit_is_in_effect_and_not_pending(rig, world):
    world.edit_config(approval_stage=ApprovalStage.MANUAL)
    row = {r["setting"]: r for r in rig.api.settings_view()["safety"]}["safety.approval_stage"]
    assert (row["value"], row["pending"]) == ("manual", False)


def test_app_info_tells_about_the_manual_edits_and_the_audit_problem(rig, world):
    assert rig.api.app_info()["manual_edit_count"] == 0 and rig.api.app_info()["audit_problem"] == ""
    world.edit_devices(lambda d: loosen_folder(d, ("大阪",), dangerous=False, host_key_auto_accept=True))
    info = rig.api.app_info()
    assert info["manual_edit_count"] == 2 and {e["setting"] for e in info["manual_edits"]} == {
        "must_approve.dangerous", "host_key_auto_accept"}
    world.audit_file.write_bytes(world.audit_file.read_bytes()[:-3])  # 最後の行を壊す
    broken = rig.api.app_info()
    assert broken["audit_problem"] and "鎖が切れて" in broken["audit_problem"]


def test_app_info_carries_the_startup_detection_error(tmp_path, world):
    r = Rig(tmp_path, devices_file=world.devices_file, detection_error="手での書き換えを監査ログに記録できませんでした（x）")
    try:
        assert "記録できませんでした" in r.api.app_info()["detection_error"]
        assert "記録できませんでした" in r.api.settings_view()["detection_error"]
    finally:
        r.close()


def test_a_broken_config_file_is_reported_by_the_settings_view_and_the_folder_view(rig, world):
    world.config_file.write_text("not = = toml", "utf-8")
    assert rig.api.settings_view()["code"] == "config_error"
    assert rig.api.folder_settings("東京")["code"] == "config_error"
    assert rig.api.protected_plan({"mode": "set", "changes": [
        {"place": "config.toml", "setting": "safety.approval_stage", "value": "auto"}]})["code"] == "config_error"
    assert rig.api.app_info()["manual_edit_count"] == 0  # 壊れているときは検出しない


# ---- フォルダの設定 ----


def test_the_folder_settings_show_own_value_effective_value_and_where_it_came_from(rig, world):
    world.save_on_screen("folder:東京", "must_approve.dangerous", False, before="inherit")
    world.save_on_screen("folder:東京", "llm_profiles", [ID_A], before="inherit")
    world.save_on_screen("folder:東京", "host_key_auto_accept", True, before="inherit")
    world.edit_devices(lambda d: loosen_folder(d, ("東京",), dangerous=False, host_key_auto_accept=True,
                                               llm_profiles=permission_of([ID_A])))
    result = rig.api.folder_settings("東京/本社")  # 子のフォルダ：自分の値は引き継ぐ。効く値は東京から
    assert result["ok"] is True and result["path"] == "東京/本社" and result["parent"] == "東京"
    assert result["place"] == "folder:東京/本社"
    llm = result["llm_profiles"]
    assert (llm["own"], llm["effective"], llm["source"], llm["source_label"], llm["pending"]) == (
        "inherit", [ID_A], "東京", "東京", False)
    must = {row["item"]: row for row in result["must_approve"]}
    assert [row["item"] for row in result["must_approve"]] == ["unknown", "outbound", "disconnect_risk", "dangerous", "hop"]
    assert (must["dangerous"]["own"], must["dangerous"]["effective"], must["dangerous"]["source"]) == ("inherit", False, "東京")
    assert (must["outbound"]["effective"], must["outbound"]["source"], must["outbound"]["source_label"]) == (
        True, "", "組み込みの初期値（オン）")
    assert must["dangerous"]["label"] == "危険" and must["dangerous"]["setting"] == "must_approve.dangerous"
    auto = result["host_key_auto_accept"]
    assert (auto["own"], auto["effective"], auto["source"]) == ("inherit", True, "東京")
    top = rig.api.folder_settings("大阪")["host_key_auto_accept"]
    assert (top["effective"], top["source"], top["source_label"]) == (False, "", "全体の設定")
    assert [p["id"] for p in result["available_profiles"]] == ["default", ID_A]
    assert result["available_profiles"][1]["name"] == "本番用"


def test_a_pending_value_shows_both_the_effective_and_the_file_value(rig, world):
    world.edit_devices(lambda d: loosen_folder(d, ("東京",), outbound=False))
    result = rig.api.folder_settings("東京")
    row = {r["item"]: r for r in result["must_approve"]}["outbound"]
    assert (row["own"], row["saved_own"], row["effective"], row["file_effective"], row["pending"]) == (
        False, "inherit", True, False, True)
    assert [(e["place"], e["setting"]) for e in result["manual_edits"]] == [("folder:東京", "must_approve.outbound")]
    assert rig.api.folder_settings("大阪")["manual_edits"] == []


def test_bad_folder_requests(rig):
    assert rig.api.folder_settings("存在しない")["code"] == "not_found"
    assert rig.api.folder_settings("")["code"] == "invalid_input"
    assert rig.api.folder_settings(None)["code"] == "invalid_input"  # type: ignore[arg-type]
    assert rig.api.folder_settings("東京//本社")["code"] == "invalid_input"


def test_without_a_profiles_file_the_choice_list_is_empty(tmp_path, world):
    r = Rig(tmp_path, devices_file=world.devices_file)
    try:
        assert r.api.folder_settings("東京")["available_profiles"] == []
    finally:
        r.close()


# ---- 計画と確認の流れ ----


def test_lowering_returns_a_confirmation_with_examples_and_writes_nothing_until_it_is_applied(rig, world):
    before = (world.config_file.read_bytes(), world.devices_file.read_bytes(), world.audit_file.read_bytes())
    result = plan(rig, ("config.toml", "safety.approval_stage", "auto"), ("folder:東京", "must_approve.dangerous", False))
    assert result["ok"] is True and result["applied"] is False and result["confirm"] is True and result["token"]
    assert [i["label"] for i in result["items"]] == ["全体の設定：承認モード", "フォルダ 東京：承認必須「危険」"]
    assert [(i["before_text"], i["after_text"]) for i in result["items"]] == [
        ("半自動", "自動"), ("親フォルダから継承", "承認必須にしない（オフ）")]
    titles = [low["title"] for low in result["lowerings"]]
    assert "承認モードを「自動」にする" in titles and "承認必須「危険」をオフにする" in titles
    stage = next(low for low in result["lowerings"] if "承認モード" in low["title"])
    assert "systemctl restart nginx" in stage["examples"] and "show running-config" in stage["examples"]
    danger = next(low for low in result["lowerings"] if "危険" in low["title"])
    assert danger["warning"].startswith("警告") and danger["examples"] and "core1" in danger["devices"] and danger["device_count"] == 2
    assert (world.config_file.read_bytes(), world.devices_file.read_bytes(), world.audit_file.read_bytes()) == before
    done = rig.api.protected_apply(result["token"])
    assert done == {"ok": True, "applied": True, "items": 2}
    assert load_config(world.config_file).safety.approval_stage is ApprovalStage.AUTO
    assert [(p["setting"], p["before"], p["after"]) for p in saved_lines(world)][-2:] == [
        ("safety.approval_stage", "semi_auto", "auto"), ("must_approve.dangerous", "inherit", False)]
    assert verify_audit_log(world.audit_file).status == "ok"
    assert rig.api.settings_view()["safety"][0]["value"] == "auto"
    reuse = rig.api.protected_apply(result["token"])
    assert reuse["ok"] is False and reuse["code"] == "plan_invalid"  # 札は1回だけ


def test_raising_is_applied_at_once_without_a_confirmation_and_is_recorded(rig, world):
    result = plan(rig, ("config.toml", "safety.approval_stage", "manual"))
    assert result == {"ok": True, "applied": True, "items": 1} and "token" not in result
    assert load_config(world.config_file).safety.approval_stage is ApprovalStage.MANUAL
    assert saved_lines(world)[-1] == {"place": "config.toml", "setting": "safety.approval_stage", "before": "semi_auto",
                                      "after": "manual"}


def test_no_change_is_applied_with_zero_items(rig, world):
    lines = len(world.audit_entries())
    assert plan(rig, ("config.toml", "safety.approval_stage", "semi_auto")) == {"ok": True, "applied": True, "items": 0}
    assert len(world.audit_entries()) == lines


def test_a_wrong_token_writes_nothing(rig, world):
    result = plan(rig, ("config.toml", "safety.approval_stage", "auto"))
    before = (world.config_file.read_bytes(), world.audit_file.read_bytes())
    for token in ("wrong", "", result["token"][:-1]):
        refused = rig.api.protected_apply(token)
        assert refused["ok"] is False and refused["code"] == "plan_invalid"
    assert rig.api.protected_apply(None)["code"] == "invalid_input"  # type: ignore[arg-type]
    assert (world.config_file.read_bytes(), world.audit_file.read_bytes()) == before
    assert rig.api.protected_apply(result["token"])["ok"] is True  # 正しい札はまだ使える


def test_a_file_changed_after_the_confirmation_is_refused(rig, world):
    result = plan(rig, ("config.toml", "safety.approval_stage", "auto"))
    world.edit_devices(lambda d: loosen_folder(d, ("大阪",), outbound=False))
    refused = rig.api.protected_apply(result["token"])
    assert refused["ok"] is False and refused["code"] == "stale" and "もう一度" in refused["message"]
    assert load_config(world.config_file).safety.approval_stage is ApprovalStage.SEMI_AUTO


def test_when_the_audit_log_cannot_be_written_nothing_is_written(rig, world, monkeypatch):
    result = plan(rig, ("config.toml", "safety.approval_stage", "auto"))

    def boom(kind, **fields):
        raise AuditError("write_failed", "監査ログに書けません")

    monkeypatch.setattr(rig.api._audit, "record", boom)
    before = world.config_file.read_bytes()
    refused = rig.api.protected_apply(result["token"])
    assert refused["ok"] is False and refused["code"] == "audit_error" and "書き換えていません" in refused["message"]
    assert world.config_file.read_bytes() == before


def test_an_api_without_an_audit_log_cannot_change_anything(tmp_path, world):
    r = Rig(tmp_path, devices_file=world.devices_file, audit_file=None)
    try:
        result = r.api.protected_plan({"mode": "set", "changes": [
            {"place": "config.toml", "setting": "safety.approval_stage", "value": "manual"}]})
    finally:
        r.close()
    assert result["ok"] is False and result["code"] == "audit_unavailable"


@pytest.mark.parametrize("request_", [
    None, [], {}, {"mode": "other"}, {"mode": "set"}, {"mode": "set", "changes": []}, {"mode": "set", "changes": [1]},
    {"mode": "set", "changes": [{"place": "config.toml", "setting": "safety.approval_stage"}]},
    {"mode": "set", "changes": [{"place": 1, "setting": "x", "value": 1}]},
    {"mode": "adopt"}, {"mode": "adopt", "items": []}, {"mode": "revert", "items": [{"place": 1}]},
    {"mode": "set", "changes": [{"place": "config.toml", "setting": "safety.approval_stage", "value": "full"}]},
    {"mode": "set", "changes": [{"place": "folder:無い", "setting": "host_key_auto_accept", "value": True}]},
])
def test_bad_requests_return_a_failure_and_write_nothing(rig, world, request_):
    lines = len(world.audit_entries())
    result = rig.api.protected_plan(request_)  # type: ignore[arg-type]
    assert result["ok"] is False and result["code"] and result["message"]
    assert len(world.audit_entries()) == lines


def test_the_pending_plans_are_capped(rig, world):
    from commandpilot.gui.bridge import MAX_PLANS

    tokens = [plan(rig, ("config.toml", "safety.approval_stage", "auto"))["token"] for _ in range(MAX_PLANS + 2)]
    assert len(rig.api._plans) == MAX_PLANS
    assert rig.api.protected_apply(tokens[0])["code"] == "plan_invalid"  # 古い札は捨てた
    assert rig.api.protected_apply(tokens[-1])["ok"] is True


def test_a_folder_value_through_the_door_takes_effect_for_the_devices_below(rig, world):
    result = plan(rig, ("folder:東京", "llm_profiles", [ID_A, "default"]))
    assert result["confirm"] is True and any("本番用" not in note and ID_A in note for low in result["lowerings"] for note in low["notes"])
    assert rig.api.protected_apply(result["token"])["applied"] is True
    core = world.effective().device_by_name("core1")
    assert core is not None and core.llm_profiles == (ID_A, "default")
    view = rig.api.folder_settings("東京")["llm_profiles"]
    assert view["own"] == [ID_A, "default"] and view["effective"] == [ID_A, "default"]


# ---- 手での書き換えを確かめる ----


def test_adopting_a_lowered_manual_edit_goes_through_the_confirmation_and_then_takes_effect(rig, world):
    world.edit_devices(lambda d: loosen_folder(d, ("大阪",), outbound=False))
    assert world.effective().device_by_name("osaka1").must_approve["outbound"] is True  # type: ignore[union-attr]
    result = rig.api.protected_plan({"mode": "adopt", "items": [{"place": "folder:大阪", "setting": "must_approve.outbound"}]})
    assert result["confirm"] is True and result["lowerings"][0]["title"] == "承認必須「外部への送信」をオフにする"
    assert [(i["before_text"], i["after_text"]) for i in result["items"]] == [("親フォルダから継承", "承認必須にしない（オフ）")]
    assert rig.api.protected_apply(result["token"])["applied"] is True
    assert world.effective().device_by_name("osaka1").must_approve["outbound"] is False  # type: ignore[union-attr]
    assert rig.api.app_info()["manual_edit_count"] == 0


def test_reverting_a_manual_edit_writes_the_saved_value_back_without_a_confirmation(rig, world):
    world.edit_config(approval_stage=ApprovalStage.AUTO)
    result = rig.api.protected_plan({"mode": "revert", "items": [{"place": "config.toml", "setting": "safety.approval_stage"}]})
    assert result == {"ok": True, "applied": True, "items": 1}
    assert load_config(world.config_file).safety.approval_stage is ApprovalStage.SEMI_AUTO
    assert saved_lines(world)[-1] == {"place": "config.toml", "setting": "safety.approval_stage", "before": "auto",
                                      "after": "semi_auto"}
    assert rig.api.app_info()["manual_edit_count"] == 0


def test_a_pick_that_is_not_a_manual_edit_is_refused(rig):
    result = rig.api.protected_plan({"mode": "adopt", "items": [{"place": "config.toml", "setting": "safety.approval_stage"}]})
    assert result["ok"] is False and result["code"] == "not_found"


# ---- 画面の口の決まり ----


def test_the_protected_doors_always_return_a_dict(rig):
    results = [rig.api.settings_view(), rig.api.folder_settings("x"), rig.api.protected_plan(None),  # type: ignore[arg-type]
               rig.api.protected_apply("x"), rig.api.replace_and_connect({}, "p", "n")]
    assert all(isinstance(r, dict) and "ok" in r for r in results)


def test_the_only_public_doors_that_write_the_protected_settings_are_the_plan_and_the_apply():
    """設定ファイルを書き換える口は、画面の protected_plan（上げる変更）と protected_apply（確認のあと）だけ。"""
    from commandpilot.gui.bridge import PUBLIC_NAMES

    assert [name for name in PUBLIC_NAMES if "protected" in name] == ["protected_plan", "protected_apply"]
