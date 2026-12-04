"""「PC 内の LLM」の印（REQ-72 §3、ADR-0037 決定3）：保護された設定としての扱い。値はすべて架空。

- 置き場所は llm-usage.toml のプロファイルごとの表（local_llm）。llm-profiles.json には欄を足さない
- 付ける（真）のは安全を下げる向き：確認の画面（CLI は端末で yes）を経て、先に監査ログへ書いてからファイルを書く。外す（偽）のは確認が要らない
- 手で書き換えても、画面・CLI で確かめるまで効かない（見つかって、下げる書き換えとして挙がる）
- 上限などを書く道（edit_profile・save_profile_fields・limits の保存）は、この印を書けない
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from commandpilot.llm.limits_view import LimitsRequest, save_limits
from commandpilot.safety.audit import AuditLog
from commandpilot.safety.protected import describe, detect, guard, operations, values
from commandpilot.safety.protected.confirmed import human_confirmed
from commandpilot.settings.llm_profiles import load_profiles
from commandpilot.settings.llm_usage import (
    LlmUsageError,
    LlmUsageSettings,
    edit_profile,
    load_llm_usage,
    save_profile_fields,
    update_llm_usage,
)
from tests.cli_edit_support import audit_entries, last_audit, new_home, run, snapshot
from tests.protected_support import World, sample_devices
from tests.transfer_support import Home

PROFILE = "default"
OTHER = "b" * 32


def write_profiles(directory: Path) -> Path:
    path = directory / "llm-profiles.json"
    data = {
        "schema_version": 1,
        "active": PROFILE,
        "profiles": [
            {"id": PROFILE, "name": "手元の LLM", "api_format": "chat-completions", "model": "test-model", "base_url": None},
            {"id": OTHER, "name": "外のサービス", "api_format": "anthropic-messages", "model": "m-x", "base_url": None},
        ],
    }
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture
def world(tmp_path: Path) -> World:
    made = World(tmp_path)
    made.write_devices(sample_devices())
    made.settings_dir.mkdir(parents=True, exist_ok=True)
    write_profiles(made.settings_dir)
    made.confirm_everything()
    return made


def usage_file(world: World) -> Path:
    return world.settings_dir / "llm-usage.toml"


def hand_edit_local(world: World, value: bool = True) -> None:
    """人がファイルを手で書き換えたのと同じ（確認も監査ログも通さない）。"""
    usage_file(world).write_text(
        f'schema_version = "1"\n\n[profiles."{PROFILE}"]\nlocal_llm = {"true" if value else "false"}\n', encoding="utf-8")


def apply_on(world: World, value: bool = True):
    plan = operations.plan_llm_local(world.paths, PROFILE, value)
    log = AuditLog(world.audit_file, entrance="gui")
    return plan, operations.write_plan(world.paths, plan, log, confirmed=human_confirmed("screen") if plan.needs_confirm else None)


# --- 既定は外部扱い・置き場所 ---


def test_the_default_is_external_and_nothing_is_written(world: World):
    effective = guard.load_effective(world.paths)
    assert effective.llm_local(PROFILE) is False and effective.llm_local_ids() == ()
    assert not usage_file(world).exists()
    state = operations.llm_local_state(world.paths, [PROFILE, OTHER])
    assert state[PROFILE] == {"effective": False, "file": False, "saved": False, "pending": False}


def test_profiles_json_has_no_local_field(world: World):
    apply_on(world)
    profiles_text = (world.settings_dir / "llm-profiles.json").read_text(encoding="utf-8")
    assert "local_llm" not in profiles_text and "local" not in profiles_text
    assert load_profiles(world.settings_dir / "llm-profiles.json") is not None  # 読める形のまま
    assert 'local_llm = true' in usage_file(world).read_text(encoding="utf-8")


# --- 付ける：確認と監査ログを経る ---


def test_marking_a_profile_local_needs_the_confirmation_and_writes_the_audit_record_first(world: World):
    plan = operations.plan_llm_local(world.paths, PROFILE, True)
    assert plan.needs_confirm and [item.setting for item in plan.items] == [values.P_LOCAL]
    view = operations.protected_confirm_view(plan)
    [lowering] = view["lowerings"]
    assert lowering["title"] == "プロファイルを「機密情報を送付可能な LLM」として扱う"
    assert "原文" in "".join(lowering["notes"]) and "警告" in lowering["warning"]
    assert view["items"][0]["label"].startswith("LLM プロファイル default") and view["items"][0]["after_text"] == "機密情報を送付可能な LLM として扱う"
    log = AuditLog(world.audit_file, entrance="gui")
    before = snapshot_files(world)
    with pytest.raises(operations.ChangeError) as refused:  # 確かめた印が無ければ、何も書かない
        operations.write_plan(world.paths, plan, log, confirmed=None)
    assert refused.value.code == "confirmation_required" and snapshot_files(world) == before
    assert not usage_file(world).exists()
    operations.write_plan(world.paths, plan, log, confirmed=human_confirmed("screen"))
    entries = [e for e in audit_entries(world) if e["kind"] == "protected_setting_changed"]
    assert entries[-1]["payload"] == {"place": f"llm-profile:{PROFILE}", "setting": "local_llm", "before": False, "after": True}
    effective = guard.load_effective(world.paths)
    assert effective.llm_local(PROFILE) is True and effective.llm_local_ids() == (PROFILE,)
    assert effective.llm_local(OTHER) is False


def test_the_single_save_button_asks_for_one_plan_with_the_safety_settings_and_the_local_mark_and_one_confirmation(world: World):
    """REQ-81 件23：設定の画面の［保存］は、安全タブの値と「機密情報を送付可能な LLM」の印を1つの変更の計画にまとめて頼む。
    確認は1回（計画は1つ）で、取りやめれば何も書かれない。適用すると、監査ログに1回の操作として残る（変えた項目ごとの行が並ぶ）。"""
    changes = [
        operations.change.SettingChange("config.toml", "safety.approval_stage", "auto"),
        operations.change.SettingChange("config.toml", "safety.host_key_auto_accept", True),
        operations.change.SettingChange(f"llm-profile:{PROFILE}", values.P_LOCAL, True),
    ]
    plan = operations.change.plan_change(world.paths, changes)
    assert plan.needs_confirm  # 下げる変更が混ざっているので、確認が要る
    assert {lowering.setting for lowering in plan.lowerings} == {"safety.approval_stage", "safety.host_key_auto_accept", values.P_LOCAL}
    view = operations.protected_confirm_view(plan)
    assert len(view["lowerings"]) == 3 and len(view["items"]) == 3  # 確認の画面は1つで、3項目が並ぶ
    log = AuditLog(world.audit_file, entrance="gui")
    before = snapshot_files(world)
    with pytest.raises(operations.ChangeError):  # 取りやめ（確かめた印が無い）：どれも書かれない
        operations.write_plan(world.paths, plan, log, confirmed=None)
    assert snapshot_files(world) == before
    operations.write_plan(world.paths, plan, log, confirmed=human_confirmed("screen"))
    lines = [e["payload"] for e in audit_entries(world) if e["kind"] == "protected_setting_changed"]
    assert [(p["place"], p["setting"], p["after"]) for p in lines] == [
        ("config.toml", "safety.approval_stage", "auto"), ("config.toml", "safety.host_key_auto_accept", True),
        (f"llm-profile:{PROFILE}", values.P_LOCAL, True)]  # 1回の確認で、3項目が監査ログに残る
    effective = guard.load_effective(world.paths)
    assert effective.llm_local(PROFILE) is True and effective.approval_stage.value == "auto" and effective.host_key_auto_accept is True


def test_if_the_audit_log_cannot_be_written_the_file_is_not_written(world: World, monkeypatch):
    plan = operations.plan_llm_local(world.paths, PROFILE, True)
    broken = AuditLog(world.audit_file, entrance="cli")  # 入口 cli でも protected_setting_changed は書ける。書けない場合を作る
    monkeypatch.setattr(AuditLog, "record", lambda self, *a, **k: (_ for _ in ()).throw(__import__("commandpilot.safety.audit", fromlist=["AuditError"]).AuditError("payload_invalid", "x")))
    with pytest.raises(operations.ChangeError) as raised:
        operations.write_plan(world.paths, plan, broken, confirmed=human_confirmed("screen"))
    assert raised.value.code == "audit_error"
    assert not usage_file(world).exists()


def test_a_change_of_the_file_after_the_plan_is_refused(world: World):
    plan = operations.plan_llm_local(world.paths, PROFILE, True)
    hand_edit_local(world, False)  # 計画のあとに、ファイルが変わった
    with pytest.raises(operations.ChangeError) as raised:
        operations.write_plan(world.paths, plan, AuditLog(world.audit_file, entrance="gui"), confirmed=human_confirmed("screen"))
    assert raised.value.code == "stale"


# --- 外す：確認は要らない ---


def test_clearing_the_mark_needs_no_confirmation_and_removes_the_key(world: World):
    apply_on(world, True)
    plan = operations.plan_llm_local(world.paths, PROFILE, False)
    assert not plan.needs_confirm and plan.lowerings == () and [i.after for i in plan.items] == [False]
    log = AuditLog(world.audit_file, entrance="gui")
    operations.write_plan(world.paths, plan, log, confirmed=None)  # 印は要らない
    effective = guard.load_effective(world.paths)
    assert effective.llm_local(PROFILE) is False
    assert "local_llm" not in usage_file(world).read_text(encoding="utf-8")
    assert last_audit_of(world)["payload"]["after"] is False


def test_clearing_when_already_external_changes_nothing(world: World):
    plan = operations.plan_llm_local(world.paths, PROFILE, False)
    assert operations.is_noop(plan)
    assert not usage_file(world).exists()


# --- 手で書き換えても効かない ---


def test_a_hand_edit_to_true_does_not_take_effect_and_is_found_as_a_lowering(world: World):
    hand_edit_local(world, True)
    effective = guard.load_effective(world.paths)
    assert effective.llm_local_file[PROFILE] is True
    assert effective.llm_local(PROFILE) is False  # 確かめるまで効かない（外部のまま）
    assert effective.llm_local_pending(PROFILE) is True
    [edit] = [e for e in detect.find_manual_edits(effective) if e.setting == values.P_LOCAL]
    assert (edit.place, edit.saved, edit.found, edit.lowered) == (f"llm-profile:{PROFILE}", False, True, True)
    assert operations.llm_local_state(world.paths, [PROFILE])[PROFILE]["pending"] is True
    [view] = [v for v in operations.manual_edit_view(world.paths)[0] if v["setting"] == values.P_LOCAL]
    assert view["lowered"] is True and view["found_text"] == "機密情報を送付可能な LLM として扱う" and view["saved_text"] == "機密情報を送付可能な LLM として扱わない（既定）"


def test_adopting_a_hand_edit_goes_through_the_confirmation(world: World):
    hand_edit_local(world, True)
    plan = operations.plan_adopt(world.paths, [(f"llm-profile:{PROFILE}", values.P_LOCAL)])
    assert plan.needs_confirm  # 下げる値は、確認の画面を通る
    operations.write_plan(world.paths, plan, AuditLog(world.audit_file, entrance="gui"), confirmed=human_confirmed("screen"))
    assert guard.load_effective(world.paths).llm_local(PROFILE) is True


def test_reverting_a_hand_edit_writes_the_saved_value_back(world: World):
    hand_edit_local(world, True)
    plan = operations.plan_revert(world.paths, [(f"llm-profile:{PROFILE}", values.P_LOCAL)])
    assert not plan.needs_confirm  # 保存した値（外部）へ戻すのは確認が要らない
    operations.write_plan(world.paths, plan, AuditLog(world.audit_file, entrance="gui"), confirmed=None)
    assert guard.load_effective(world.paths).llm_local(PROFILE) is False
    assert "local_llm" not in usage_file(world).read_text(encoding="utf-8")


def test_a_hand_removed_mark_takes_effect_at_once(world: World):
    apply_on(world, True)
    hand_edit_local(world, False)  # 手で外した：安全な向きなので、すぐ効く
    effective = guard.load_effective(world.paths)
    assert effective.llm_local(PROFILE) is False
    [edit] = [e for e in detect.find_manual_edits(effective) if e.setting == values.P_LOCAL]
    assert edit.lowered is False


def test_a_broken_usage_file_means_every_profile_is_external(world: World):
    apply_on(world, True)
    usage_file(world).write_text("this is not toml = = =", encoding="utf-8")
    effective = guard.load_effective(world.paths)
    assert effective.llm_local_ids() == () and effective.llm_local(PROFILE) is False


def test_a_broken_audit_chain_means_the_saved_value_is_not_trusted(world: World):
    apply_on(world, True)
    world.audit_file.write_text(world.audit_file.read_text(encoding="utf-8").replace("local_llm", "local_llx"), encoding="utf-8")
    effective = guard.load_effective(world.paths)
    assert effective.problem and effective.llm_local(PROFILE) is False  # 鎖が切れたら、記録を信用せず外部扱い


# --- 上限などを書く道では書けない ---


def test_the_limits_paths_cannot_write_the_mark(world: World):
    path = usage_file(world)
    with pytest.raises(LlmUsageError):
        save_profile_fields(path, PROFILE, {"local_llm": True})
    with pytest.raises(LlmUsageError):
        update_llm_usage(path, lambda data: edit_profile(data, PROFILE, {"local_llm": True}))
    assert not path.exists() or "local_llm" not in path.read_text(encoding="utf-8")


def test_saving_limits_keeps_an_existing_mark_and_never_adds_one(world: World):
    profiles = load_profiles(world.settings_dir / "llm-profiles.json")
    profile = profiles.get(PROFILE)
    settings = load_llm_usage(usage_file(world))
    save_limits(world_locations(world), profile, settings, LimitsRequest(limit_kind="calls", limit_value="500"))
    assert "local_llm" not in usage_file(world).read_text(encoding="utf-8")  # 上限の保存で、印は付かない
    apply_on(world, True)
    save_limits(world_locations(world), profile, load_llm_usage(usage_file(world)), LimitsRequest(limit_kind="calls", limit_value="600"))
    text = usage_file(world).read_text(encoding="utf-8")
    assert "local_llm = true" in text and "monthly_calls = 600" in text  # 印は消えない（上限の保存が壊さない）
    assert load_llm_usage(usage_file(world)).file_local_llm(PROFILE) is True


def test_only_the_change_module_writes_the_mark():
    """「PC 内」の印を書く口（edit_local_llm・save_local_llm）を呼ぶのは、保護された設定の変更の処理だけ。"""
    root = Path(__file__).resolve().parents[1] / "src"
    callers = set()
    for path in sorted((root / "commandpilot").rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel == "commandpilot/settings/llm_usage.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
                if name in ("edit_local_llm", "save_local_llm"):
                    callers.add(rel)
            if isinstance(node, ast.ImportFrom) and any(alias.name in ("edit_local_llm", "save_local_llm") for alias in node.names):
                callers.add(rel)
    assert callers == {"commandpilot/safety/protected/change.py"}


def test_the_usage_settings_parse_the_mark_and_refuse_a_wrong_type():
    from commandpilot.settings.llm_usage import parse_llm_usage

    ok = parse_llm_usage({"schema_version": "1", "profiles": {PROFILE: {"local_llm": True}}})
    assert ok.file_local_llm(PROFILE) is True and ok.file_local_llm(OTHER) is False
    with pytest.raises(LlmUsageError):
        parse_llm_usage({"schema_version": "1", "profiles": {PROFILE: {"local_llm": "yes"}}})
    assert LlmUsageSettings().file_local_llm(PROFILE) is False


def test_the_description_has_labels_for_the_new_setting():
    assert describe.setting_label(values.P_LOCAL) == "「機密情報を送付可能な LLM」の設定"
    assert describe.place_label("llm-profile:abc") == "LLM プロファイル abc"
    assert describe.value_text(values.P_LOCAL, True) == "機密情報を送付可能な LLM として扱う"
    assert describe.value_text(values.P_LOCAL, False).endswith("扱わない（既定）")


def test_invalid_requests_are_refused(world: World):
    for place, setting, value in [(f"llm-profile:{PROFILE}", "other", True), (f"llm-profile:{PROFILE}", values.P_LOCAL, "yes"),
                                  ("llm-profile:NOT-AN-ID!", values.P_LOCAL, True), ("llm-profile:", values.P_LOCAL, True)]:
        with pytest.raises(operations.ChangeError):
            operations.plan_setting(world.paths, place, setting, value)


# --- CLI ---


@pytest.fixture
def home(tmp_path: Path) -> Home:
    made = new_home(tmp_path)
    write_profiles(made.root)
    made.world.confirm_everything()
    return made


def test_cli_set_marks_the_profile_after_yes_and_leaves_a_cli_audit_record(home: Home):
    code, out, err = run(["config", "set", f"llm_local:{PROFILE}", "on"], home, typed="yes\n")
    assert code == 0, err
    assert "機密情報を送付可能な LLM" in err  # 確認の中身（画面と同じ）を端末に出す
    assert guard.load_effective(home.world.paths).llm_local(PROFILE) is True
    record = last_audit(home.world, "protected_setting_changed")
    assert record["actor"]["entrance"] == "cli"
    assert record["payload"] == {"place": f"llm-profile:{PROFILE}", "setting": "local_llm", "before": False, "after": True}


def test_cli_set_refuses_without_a_tty_and_nothing_changes(home: Home):
    before = snapshot(home)
    code, out, err = run(["config", "set", f"llm_local:{PROFILE}", "on"], home, tty=False)
    assert code == 2 and err
    assert snapshot(home) == before
    assert not (home.root / "llm-usage.toml").exists()


def test_cli_set_with_a_wrong_answer_changes_nothing(home: Home):
    before = snapshot(home)
    code, out, err = run(["config", "set", f"llm_local:{PROFILE}", "on"], home, typed="no\n")
    assert code == 2
    assert snapshot(home) == before


def test_cli_set_off_clears_the_mark(home: Home):
    assert run(["config", "set", f"llm_local:{PROFILE}", "on"], home, typed="yes\n")[0] == 0
    code, out, err = run(["config", "set", f"llm_local:{PROFILE}", "off"], home, typed="yes\n")
    assert code == 0, err
    assert guard.load_effective(home.world.paths).llm_local(PROFILE) is False


@pytest.mark.parametrize("item,value", [("llm_local:", "on"), ("llm_local:NOT-AN-ID!", "on"), (f"llm_local:{PROFILE}", "maybe")])
def test_cli_set_refuses_a_bad_request(home: Home, item: str, value: str):
    before = snapshot(home)
    code, out, err = run(["config", "set", item, value], home, typed="yes\n")
    assert code == 2 and err
    assert snapshot(home) == before


def test_cli_show_lists_the_mark_and_a_hand_edit_that_is_waiting(home: Home):
    code, out, err = run(["config", "show", "--json"], home, tty=False)
    data = json.loads(out)
    assert code == 0 and {row["id"] for row in data["llm_local"]} == {PROFILE, OTHER}
    assert all(row["effective"] is False and row["pending"] is False for row in data["llm_local"])
    (home.root / "llm-usage.toml").write_text(f'schema_version = "1"\n[profiles."{PROFILE}"]\nlocal_llm = true\n', encoding="utf-8")
    code, out, err = run(["config", "show", "--json"], home, tty=False)
    data = json.loads(out)
    row = next(r for r in data["llm_local"] if r["id"] == PROFILE)
    assert row["effective"] is False and row["pending"] is True and row["file"] is True  # 手で書いても、確かめるまで効かない
    assert [e["setting"] for e in data["manual_edits"]] == ["local_llm"]
    code, text, err = run(["config", "show"], home, tty=False)
    assert "確かめ待ち" in text and "機密情報を送付可能な LLM」の印" in text


def test_cli_show_does_not_write(home: Home):
    before = snapshot(home)
    run(["config", "show"], home, tty=False)
    assert snapshot(home) == before


# --- 道具 ---


def snapshot_files(world: World) -> tuple:
    return tuple((p.name, p.read_bytes()) for p in sorted(world.settings_dir.glob("*")) if p.is_file()) + (
        ("audit", world.audit_file.read_bytes() if world.audit_file.exists() else b""),)


def last_audit_of(world: World) -> dict:
    return [e for e in audit_entries(world) if e["kind"] == "protected_setting_changed"][-1]


def world_locations(world: World):  # noqa: ANN201
    from commandpilot.settings.paths import Locations

    return Locations(world.settings_dir, world.config_file, world.audit_file.parent.parent)
