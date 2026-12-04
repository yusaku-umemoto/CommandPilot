"""REQ-70：LLM の許可の全体の既定（``[safety] llm_profiles_default``）と、選択肢「すべてのプロファイル」。値はすべて架空。

- 保管と読み込み：devices.json の ``"all"``・config.toml の項目。省いた古いファイルは今までどおり読める
- 効く値：何も変えなければ今と同じ（許可しない）。上まで「引き継ぐ」フォルダにだけ全体の既定が当たる。「すべて」はあとから足したプロファイルも許す
- 変えるのは保護された設定（確認・監査ログ）。手で書いた値は、画面で確かめるまで効かない
- 継承元に「全体の既定」と出る。CLI も同じ確認
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.flows import investigate_setup as setup
from commandpilot.flows.folder_permission import ProtectedFolderPermission, allowed_profiles
from commandpilot.safety.gate import reasons
from commandpilot.safety.gate.gate import SendGate
from commandpilot.safety.gate.result import GateStatus
from commandpilot.safety.protected import change, describe, detect, guard, operations, values
from commandpilot.safety.protected.change import ChangeError, SettingChange
from commandpilot.safety.protected.history import SavedState
from commandpilot.settings.config import Config, ConfigError, Safety, load_config, parse_config, render_config
from commandpilot.settings.devices import model
from commandpilot.settings.devices.store import DevicesFileError, load_devices, save_devices
from commandpilot.settings.llm_permission import PERMISSION_ALL, PERMISSION_INHERIT, PERMISSION_NONE, LlmPermission
from tests.cli_edit_support import audit_entries, last_audit, new_home, run
from tests.gui.ai_support import make_ai_rig
from tests.protected_support import ID_A, ID_B, ID_C, World, loosen_folder, sample_devices
from tests.safety.gate.support import FakeClock, FakeHuman, counter_ids, default_rules, screen, step
from tests.safety.gate.support import sample_devices as gate_devices
from tests.transfer_support import Home

LATER_ID = "d" * 32  # あとから足したプロファイル（架空）
ALL_FOLDER_WARNING = "あとから追加したプロファイル（外の送り先を含む）にも、このフォルダの機器の出力が送られます"
ALL_GLOBAL_WARNING = "あとから追加したプロファイル（外の送り先を含む）にも、全体の既定を継承しているフォルダの機器の出力が送られます"
DEFAULT_KEY = "safety.llm_profiles_default"


@pytest.fixture
def world(tmp_path: Path) -> World:
    w = World(tmp_path)
    w.write_devices()
    w.write_config(Config())
    w.confirm_everything()
    return w


def set_default(world: World, value, *, confirmed: bool = True) -> None:
    """全体の既定を、画面の確認と同じ道（計画 → 監査ログ → ファイル）で変える。"""
    plan = change.plan_change(world.paths, [SettingChange("config.toml", DEFAULT_KEY, value)])
    change.apply_plan(world.paths, plan, world.log())


def llm_of(world: World, device: str) -> tuple[tuple[str, ...], bool]:
    safety = world.effective().device_by_name(device)
    assert safety is not None
    return safety.llm_profiles, safety.llm_all


# ---- 保管と読み込み ----


def test_the_permission_all_is_a_fourth_kind_and_keeps_the_old_ones():
    assert PERMISSION_ALL.mode == "all" and PERMISSION_ALL.allows("anything") and PERMISSION_ALL.any
    assert not PERMISSION_NONE.allows(ID_A) and not PERMISSION_NONE.any and not PERMISSION_INHERIT.any
    assert LlmPermission("list", (ID_A,)).allows(ID_A) and not LlmPermission("list", (ID_A,)).allows(ID_B)
    with pytest.raises(ValueError):
        LlmPermission("all", (ID_A,))
    with pytest.raises(ValueError):
        LlmPermission("everything")
    assert model.LlmPermission is LlmPermission and model.PERMISSION_ALL is PERMISSION_ALL  # model から今までどおり読める


def test_a_folder_with_all_is_saved_as_the_word_all_and_read_back(tmp_path: Path):
    devices = sample_devices()
    loosen_folder(devices, ("東京",), llm_profiles=PERMISSION_ALL)
    file = tmp_path / "devices.json"
    save_devices(file, devices)
    data = json.loads(file.read_text("utf-8"))
    assert data["folders"][0]["llm_profiles"] == "all" and data["folders"][1]["llm_profiles"] == "inherit"
    loaded = load_devices(file)
    assert loaded.folder(("東京",)).llm_profiles == PERMISSION_ALL
    assert loaded.folder(("東京", "本社")).llm_profiles == PERMISSION_INHERIT
    assert [f.llm_profiles.mode for f in model.DeviceList(roots=loaded.roots).roots] == ["all", "inherit"]


def test_an_old_devices_file_without_all_is_read_as_before(tmp_path: Path):
    file = tmp_path / "devices.json"
    save_devices(file, sample_devices())
    loaded = load_devices(file)
    assert all(loaded.folder(path).llm_profiles == PERMISSION_INHERIT for path in loaded.folder_paths())
    data = json.loads(file.read_text("utf-8"))
    data["folders"][0]["llm_profiles"] = "everything"
    file.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(DevicesFileError, match="llm_profiles"):
        load_devices(file)


def test_the_config_has_the_default_item_and_writes_it_every_time():
    config = Config()
    assert config.safety.llm_profiles_default == PERMISSION_NONE  # 何も変えなければ今と同じ（許可しない）
    text = render_config(config)
    assert 'llm_profiles_default = "none"' in text
    assert parse_config(__import__("tomllib").loads(text)).safety.llm_profiles_default == PERMISSION_NONE
    for permission, written in ((PERMISSION_ALL, '"all"'), (LlmPermission("list", (ID_A, ID_B)), f'["{ID_A}", "{ID_B}"]')):
        shown = render_config(Config(safety=Safety(llm_profiles_default=permission)))
        assert f"llm_profiles_default = {written}" in shown
        assert parse_config(__import__("tomllib").loads(shown)).safety.llm_profiles_default == permission


def test_a_config_without_the_item_reads_as_no_permission_and_bad_values_are_refused():
    data = {"schema_version": "1", "safety": {"approval_stage": "semi_auto"}}
    assert parse_config(data).safety.llm_profiles_default == PERMISSION_NONE
    for bad in ("inherit", "everything", [], ["zzz"], [ID_A, ID_A], 5, True):
        with pytest.raises(ConfigError, match="llm_profiles_default"):
            parse_config({"schema_version": "1", "safety": {"llm_profiles_default": bad}})


def test_the_default_is_a_protected_setting_listed_with_its_place_and_name():
    assert DEFAULT_KEY in values.CONFIG_SETTINGS
    shown = {item.setting: item.value for item in values.file_values(Config(safety=Safety(llm_profiles_default=PERMISSION_ALL)), sample_devices())
             if item.place == "config.toml"}
    assert shown[DEFAULT_KEY] == "all"
    assert values.default_value("config.toml", DEFAULT_KEY) == "none"
    assert values.llm_default_from_value("inherit") == PERMISSION_NONE  # 「引き継ぐ」は無い。読めない値は厳しい側
    assert values.llm_default_from_value(["zzz"]) == PERMISSION_NONE
    assert values.llm_default_from_value("all") == PERMISSION_ALL


# ---- 効く値 ----


def test_nothing_changed_means_no_permission_as_before(world: World):
    for device in ("core1", "hq1", "osaka1"):
        assert llm_of(world, device) == ((), False)
    assert not world.effective().device_by_name("core1").any_llm
    assert world.effective().llm_default == PERMISSION_NONE


def test_a_listed_default_reaches_only_folders_that_inherit_all_the_way_up(world: World):
    set_default(world, [ID_A])
    assert [llm_of(world, d) for d in ("core1", "hq1", "osaka1")] == [((ID_A,), False)] * 3
    chosen = world.read_devices()
    chosen.folder(("東京", "本社")).llm_profiles = PERMISSION_NONE  # 途中のフォルダが決めている
    save_devices(world.devices_file, chosen)
    world.confirm_everything()
    assert llm_of(world, "core1") == ((), False) and llm_of(world, "hq1") == ((), False)  # 途中の「許可しない」が勝つ
    assert llm_of(world, "osaka1") == ((ID_A,), False)  # 継承のまま上まで行く所には当たる
    chosen.folder(("東京", "本社")).llm_profiles = LlmPermission("list", (ID_B,))
    save_devices(world.devices_file, chosen)
    world.confirm_everything()
    assert llm_of(world, "hq1") == ((ID_B,), False) and llm_of(world, "core1") == ((ID_B,), False)


def test_all_in_the_default_allows_profiles_added_later_too(world: World):
    set_default(world, "all")
    safety = world.effective().device_by_name("core1")
    assert safety.llm_all and safety.llm_profiles == () and safety.any_llm
    for profile_id in ("default", ID_A, LATER_ID, "e" * 32):
        assert safety.allows_llm(profile_id)
    permission = ProtectedFolderPermission(world.effective())
    assert permission.allows("core1", LATER_ID) and not permission.allows("nobody", LATER_ID)
    # 選べるプロファイルは、今あるもの全部（あとから足すと、その分も増える）
    assert allowed_profiles(world.effective(), "core1", ("default", ID_B)) == ("default", ID_B)
    assert allowed_profiles(world.effective(), "core1", ("default", ID_B, LATER_ID)) == ("default", ID_B, LATER_ID)
    assert allowed_profiles(world.effective(), "nobody", ("default",)) == ()


def test_all_on_a_folder_reaches_that_folder_and_below_only(world: World):
    devices = world.read_devices()
    devices.folder(("東京",)).llm_profiles = PERMISSION_ALL
    save_devices(world.devices_file, devices)
    world.confirm_everything()
    assert llm_of(world, "core1") == ((), True) and llm_of(world, "hq1") == ((), True)
    assert llm_of(world, "osaka1") == ((), False)
    assert allowed_profiles(world.effective(), "hq1", ("default", ID_A)) == ("default", ID_A)
    assert allowed_profiles(world.effective(), "osaka1", ("default", ID_A)) == ()


def test_a_listed_permission_is_unchanged_when_the_default_is_all(world: World):
    devices = world.read_devices()
    devices.folder(("大阪",)).llm_profiles = LlmPermission("list", (ID_A,))
    save_devices(world.devices_file, devices)
    set_default(world, "all")
    assert llm_of(world, "osaka1") == ((ID_A,), False)
    assert llm_of(world, "core1") == ((), True)
    assert not world.effective().device_by_name("osaka1").allows_llm(ID_B)


def test_a_hand_written_default_does_not_work_until_it_is_confirmed_on_the_screen(world: World):
    world.edit_config(llm_profiles_default=PERMISSION_ALL)  # 手で書き換えた（画面で確かめていない）
    effective = world.effective()
    assert llm_of(world, "core1") == ((), False)  # 効くのは安全な（保存した）側
    assert effective.file_global.llm_default == PERMISSION_ALL and effective.llm_default == PERMISSION_NONE
    edits = {(e.place, e.setting): e for e in detect.find_manual_edits(effective)}
    found = edits[("config.toml", DEFAULT_KEY)]
    assert (found.saved, found.found, found.lowered) == ("none", "all", True)
    world.confirm_everything()
    assert llm_of(world, "core1") == ((), True)
    # 手で「すべて」を足したフォルダも同じ
    devices = world.read_devices()
    devices.folder(("大阪",)).llm_profiles = PERMISSION_ALL
    save_devices(world.devices_file, devices)
    assert llm_of(world, "osaka1") == ((), True)  # 全体の既定が all の間は、継承で all のまま
    set_default(world, "none")
    assert llm_of(world, "osaka1") == ((), False)  # 大阪は手で書いた all（確かめていない）なので、効かない
    assert any(e.place == "folder:大阪" and e.lowered for e in detect.find_manual_edits(world.effective()))


def test_a_hand_written_default_in_a_saved_file_with_an_unreadable_record_is_the_strict_side(world: World):
    world.save_on_screen("config.toml", DEFAULT_KEY, "inherit")  # 読めない記録（全体の既定に「引き継ぐ」は無い）
    world.edit_config(llm_profiles_default=PERMISSION_ALL)
    assert llm_of(world, "core1") == ((), False)


@pytest.mark.parametrize(
    ("file", "saved", "expected"),
    [
        (PERMISSION_ALL, PERMISSION_ALL, "all"),
        (PERMISSION_ALL, LlmPermission("list", (ID_A,)), [ID_A]),
        (LlmPermission("list", (ID_A, ID_B)), PERMISSION_ALL, [ID_A, ID_B]),
        (LlmPermission("list", (ID_A, ID_B)), LlmPermission("list", (ID_B, ID_C)), [ID_B]),
        (LlmPermission("list", (ID_A,)), LlmPermission("list", (ID_B,)), "none"),
        (PERMISSION_ALL, PERMISSION_NONE, "none"),
        (PERMISSION_NONE, PERMISSION_ALL, "none"),
    ],
)
def test_the_file_value_and_the_saved_value_are_combined_to_the_safer_side(file, saved, expected):
    combined = guard.combine_llm(file, saved)
    assert values.llm_value(combined) == expected


@pytest.mark.parametrize(
    ("before", "after", "widened"),
    [
        (PERMISSION_NONE, PERMISSION_ALL, True),
        (LlmPermission("list", (ID_A,)), PERMISSION_ALL, True),
        (PERMISSION_ALL, LlmPermission("list", (ID_A,)), False),
        (PERMISSION_ALL, PERMISSION_NONE, False),
        (PERMISSION_NONE, LlmPermission("list", (ID_A,)), True),
        (LlmPermission("list", (ID_A,)), LlmPermission("list", (ID_A, ID_B)), True),
        (LlmPermission("list", (ID_A, ID_B)), LlmPermission("list", (ID_A,)), False),
        (PERMISSION_ALL, PERMISSION_ALL, False),
    ],
)
def test_widening_means_all_now_or_a_new_id(before, after, widened):
    assert guard.llm_widened(before, after) is widened


# ---- 変更の計画・確認・監査ログ ----


def test_widening_the_default_to_all_needs_a_confirmation_that_names_the_later_added_profiles(world: World):
    plan = change.plan_change(world.paths, [SettingChange("config.toml", DEFAULT_KEY, "all")])
    assert plan.needs_confirm
    (lowering,) = plan.lowerings
    assert lowering.setting == DEFAULT_KEY and lowering.all_profiles and lowering.global_default
    assert set(lowering.devices) == {"core1", "hq1", "osaka1"}  # 継承で影響を受ける機器を、全体の項目にまとめる
    assert "東京" in lowering.folders and "大阪" in lowering.folders
    text = describe.describe(lowering)
    assert text.warning == ALL_GLOBAL_WARNING + "。" and "全体の既定" in text.title
    assert text.device_count == 3
    view = operations.protected_confirm_view(plan)
    assert view["lowerings"][0]["warning"].startswith(ALL_GLOBAL_WARNING)
    assert view["items"][0]["label"] == "全体の設定：全体の既定の LLM プロファイル"
    assert (view["items"][0]["before_text"], view["items"][0]["after_text"]) == ("許可しない", "すべてのプロファイル")


def test_the_default_is_written_to_the_audit_log_and_the_file_only_after_the_plan_is_applied(world: World):
    before = world.config_file.read_text("utf-8")
    plan = change.plan_change(world.paths, [SettingChange("config.toml", DEFAULT_KEY, [ID_A])])
    assert plan.needs_confirm and plan.lowerings[0].added_profiles == (ID_A,) and not plan.lowerings[0].all_profiles
    assert world.config_file.read_text("utf-8") == before
    change.apply_plan(world.paths, plan, world.log())
    assert f'llm_profiles_default = ["{ID_A}"]' in world.config_file.read_text("utf-8")
    line = [e["payload"] for e in world.audit_entries() if e["kind"] == "protected_setting_changed"][-1]
    assert line == {"place": "config.toml", "setting": DEFAULT_KEY, "before": "none", "after": [ID_A]}
    assert load_config(world.config_file).safety.llm_profiles_default == LlmPermission("list", (ID_A,))
    assert world.effective().llm_default == LlmPermission("list", (ID_A,))  # 人が確かめて保存した値なので、すぐ効く


def test_narrowing_the_default_is_not_a_lowering_and_needs_no_confirmation(world: World):
    set_default(world, "all")
    plan = change.plan_change(world.paths, [SettingChange("config.toml", DEFAULT_KEY, [ID_A])])
    assert not plan.needs_confirm and plan.lowerings == ()
    change.apply_plan(world.paths, plan, world.log())
    assert llm_of(world, "core1") == ((ID_A,), False)
    assert not change.plan_change(world.paths, [SettingChange("config.toml", DEFAULT_KEY, "none")]).needs_confirm


def test_the_default_does_not_accept_inherit_or_a_bad_list(world: World):
    for bad in ("inherit", "everything", [], ["zzz"], 5, None):
        with pytest.raises(ChangeError) as caught:
            change.plan_change(world.paths, [SettingChange("config.toml", DEFAULT_KEY, bad)])
        assert caught.value.code == "invalid_input"


def test_choosing_all_for_a_folder_shows_the_warning_for_that_folder(world: World):
    place = values.folder_place(("東京",))
    plan = change.plan_change(world.paths, [SettingChange(place, "llm_profiles", "all")])
    assert plan.needs_confirm
    (lowering,) = plan.lowerings
    assert lowering.setting == "llm_profiles" and lowering.all_profiles and not lowering.global_default
    assert set(lowering.devices) == {"core1", "hq1"}
    assert describe.describe(lowering).warning == ALL_FOLDER_WARNING + "。"
    assert describe.value_text("llm_profiles", "all") == "すべてのプロファイル"
    assert describe.value_text("llm_profiles", "none") == "許可しない" and describe.value_text("llm_profiles", []) == "許可しない"
    change.apply_plan(world.paths, plan, world.log())
    assert world.read_devices().folder(("東京",)).llm_profiles == PERMISSION_ALL
    assert llm_of(world, "core1") == ((), True)


def test_a_folder_changing_from_all_to_a_list_or_none_is_not_widening(world: World):
    place = values.folder_place(("東京",))
    change.apply_plan(world.paths, change.plan_change(world.paths, [SettingChange(place, "llm_profiles", "all")]), world.log())
    for value in ([ID_A], "none", "inherit"):
        assert not change.plan_change(world.paths, [SettingChange(place, "llm_profiles", value)]).needs_confirm


def test_a_default_widening_while_a_folder_below_decides_for_itself_names_only_who_is_affected(world: World):
    devices = world.read_devices()
    devices.folder(("大阪",)).llm_profiles = PERMISSION_NONE
    save_devices(world.devices_file, devices)
    world.confirm_everything()
    plan = change.plan_change(world.paths, [SettingChange("config.toml", DEFAULT_KEY, "all")])
    (lowering,) = plan.lowerings
    assert set(lowering.devices) == {"core1", "hq1"} and "大阪" not in lowering.folders  # 大阪は自分で決めているので当たらない


def test_the_folder_view_tells_if_it_is_a_top_folder_and_gives_the_values_of_the_global_default(world: World):
    """REQ-81 件24：画面で「全体の既定に従う（今：○○）」と出すための値。いちばん上に見えるフォルダだけ is_top が真。保存の値（own の inherit）は変えない。"""
    top = operations.folder_settings_view(world.paths, None, "東京")
    below = operations.folder_settings_view(world.paths, None, "東京/本社")
    assert top["is_top"] is True and below["is_top"] is False
    assert top["llm_profiles"]["own"] == "inherit" and top["host_key_auto_accept"]["own"] == "inherit"  # 保存の値は inherit のまま
    default = top["global_default"]
    assert default["llm_profiles"] == [] and default["host_key_auto_accept"] is False
    assert default["must_approve"] and all(value is True for value in default["must_approve"].values())
    assert set(default["must_approve"]) == {row["item"] for row in top["must_approve"]}
    set_default(world, "all")
    assert operations.folder_settings_view(world.paths, None, "東京")["global_default"]["llm_profiles"] == "all"
    set_default(world, [ID_A, ID_B])
    assert operations.folder_settings_view(world.paths, None, "東京")["global_default"]["llm_profiles"] == [ID_A, ID_B]


def test_the_safety_tab_names_the_global_default_without_the_top_folder_wording():
    assert describe.LLM_DEFAULT_LABEL == "全体の既定の LLM プロファイル" and "いちばん上のフォルダ" not in describe.LLM_DEFAULT_LABEL
    assert "いちばん上" not in describe.setting_label(DEFAULT_KEY)


def test_the_inherit_source_says_the_global_default_with_its_value(world: World):
    view = operations.folder_settings_view(world.paths, None, "東京/本社")
    assert view["llm_profiles"]["source"] == "" and view["llm_profiles"]["source_label"] == "全体の既定（許可しない）"
    assert view["llm_profiles"]["own"] == "inherit" and view["llm_profiles"]["effective"] == []
    set_default(world, "all")
    view = operations.folder_settings_view(world.paths, None, "東京/本社")
    assert view["llm_profiles"]["source_label"] == "全体の既定（すべてのプロファイル）" and view["llm_profiles"]["effective"] == "all"
    set_default(world, [ID_A, ID_B])
    view = operations.folder_settings_view(world.paths, None, "東京/本社")
    assert view["llm_profiles"]["source_label"] == f"全体の既定（{ID_A}、{ID_B}）" and view["llm_profiles"]["effective"] == [ID_A, ID_B]
    chosen = world.read_devices()
    chosen.folder(("東京",)).llm_profiles = PERMISSION_NONE
    save_devices(world.devices_file, chosen)
    world.confirm_everything()
    view = operations.folder_settings_view(world.paths, None, "東京/本社")
    assert view["llm_profiles"]["source"] == "東京" and view["llm_profiles"]["effective"] == []
    shown = operations.device_safety_view(world.effective(), world.effective().devices.find_device("osaka1"))
    assert shown["llm_source_label"] == f"全体の既定（{ID_A}、{ID_B}）" and shown["llm_profiles"] == [ID_A, ID_B]
    set_default(world, "all")
    shown = operations.device_safety_view(world.effective(), world.effective().devices.find_device("osaka1"))
    assert shown["llm_profiles"] == "all" and shown["llm_text"] == "すべてのプロファイル"


def test_the_safety_state_has_the_default_row_with_effective_file_and_saved_values(world: World):
    state = operations.safety_state(world.paths)
    row = {r["setting"]: r for r in state["safety"]}[DEFAULT_KEY]
    assert (row["value"], row["file"], row["saved"], row["pending"]) == ("none", "none", "none", False)
    assert row["label"] == "全体の既定の LLM プロファイル"
    world.edit_config(llm_profiles_default=PERMISSION_ALL)
    row = {r["setting"]: r for r in operations.safety_state(world.paths)["safety"]}[DEFAULT_KEY]
    assert (row["value"], row["file"], row["saved"], row["pending"]) == ("none", "all", "none", True)


def test_an_exported_and_imported_device_list_keeps_all(world: World):
    devices = world.read_devices()
    devices.folder(("大阪",)).llm_profiles = PERMISSION_ALL
    plan = change.plan_import(world.paths, devices)
    assert plan.import_confirm
    assert any(item.setting == "llm_profiles" and item.after == "all" for item in plan.items)


# ---- CLI ----


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return new_home(tmp_path)


def test_config_set_of_the_default_needs_a_tty_and_changes_nothing_without_one(home: Home):
    before = home.snapshot()
    code, out, err = run(["config", "set", DEFAULT_KEY, "all"], home, tty=False)
    assert code == 2 and out == "" and err
    assert home.snapshot() == before


def test_config_set_of_the_default_shows_the_same_confirmation_and_changes_only_after_yes(home: Home):
    code, out, err = run(["config", "set", DEFAULT_KEY, "all"], home, typed="no\n")
    assert code == 2 and load_config(home.world.config_file).safety.llm_profiles_default == PERMISSION_NONE
    code, out, err = run(["config", "set", DEFAULT_KEY, "all"], home, typed="yes\n")
    assert code == 0, err
    assert ALL_GLOBAL_WARNING in err and "全体の既定" in err  # 画面の確認と同じ中身
    assert load_config(home.world.config_file).safety.llm_profiles_default == PERMISSION_ALL
    record = last_audit(home.world, "protected_setting_changed")
    assert record["actor"]["entrance"] == "cli"
    assert record["payload"] == {"place": "config.toml", "setting": DEFAULT_KEY, "before": "none", "after": "all"}
    code, out, _ = run(["config", "show", "--json"], home, tty=False)
    row = {r["setting"]: r for r in json.loads(out)["safety"]}[DEFAULT_KEY]
    assert row["value"] == "all" and row["pending"] is False


def test_config_set_of_the_default_takes_a_list_of_ids_and_refuses_bad_words(home: Home):
    code, _, err = run(["config", "set", DEFAULT_KEY, f"{ID_A},{ID_B}"], home, typed="yes\n")
    assert code == 0, err
    assert load_config(home.world.config_file).safety.llm_profiles_default == LlmPermission("list", (ID_A, ID_B))
    before = home.snapshot()
    for bad in ("inherit", "", "zzz"):
        code, out, err = run(["config", "set", DEFAULT_KEY, bad], home, typed="yes\n")
        assert code == 2 and err
    assert home.snapshot() == before
    code, _, _ = run(["config", "set", DEFAULT_KEY, "none"], home, typed="yes\n")
    assert code == 0 and load_config(home.world.config_file).safety.llm_profiles_default == PERMISSION_NONE


def test_config_show_lists_the_default_in_the_text_too(home: Home):
    code, out, _ = run(["config", "show"], home, tty=False)
    assert code == 0 and "全体の既定の LLM プロファイル" in out and "許可しない" in out


def test_the_folder_settings_command_takes_all(home: Home):
    code, out, err = run(["devices", "folder-settings", "東京/支社", "--llm-profiles", "all"], home, typed="yes\n")
    assert code == 0, err
    assert ALL_FOLDER_WARNING in err
    assert home.world.read_devices().folder(("東京", "支社")).llm_profiles == PERMISSION_ALL
    code, out, _ = run(["devices", "folder-settings", "東京/支社", "--json"], home, tty=False)
    assert json.loads(out)["llm_profiles"]["effective"] == "all"
    code, out, _ = run(["devices", "folder-settings", "東京/支社"], home, tty=False)
    assert "すべてのプロファイル" in out


def test_the_devices_list_json_says_all_for_a_folder_with_all_and_follows_the_default_in_the_file(home: Home):
    devices = sample_devices()  # フォルダはすべて「引き継ぐ」
    devices.folder(("大阪",)).llm_profiles = PERMISSION_ALL
    save_devices(home.world.devices_file, devices)
    code, out, _ = run(["devices", "list", "--json"], home, tty=False)
    by_name = {d["name"]: d["effective_llm_profiles"] for d in json.loads(out)["devices"]}
    assert by_name["osaka1"] == "all" and by_name["core1"] != "all"
    run(["config", "set", DEFAULT_KEY, "all"], home, typed="yes\n")
    code, out, _ = run(["devices", "list", "--json"], home, tty=False)
    assert all(d["effective_llm_profiles"] == "all" for d in json.loads(out)["devices"])
    assert len(audit_entries(home.world)) > 0


# ---- 関所・送信ゲート ----


def test_the_gate_allows_a_hop_to_a_folder_that_allows_all_and_still_refuses_one_that_does_not():
    devices = gate_devices()
    devices.folder(("検証",)).llm_profiles = PERMISSION_ALL  # 検証 は「すべて」
    gate, _ = make_gate_with_hop(devices)
    result = gate.evaluate(step("ssh lab1", "core1"), screen("core-sw01#"))
    assert result.hop is not None and result.hop.dest == "lab1"
    assert result.status is not GateStatus.REFUSED
    devices.folder(("検証",)).llm_profiles = PERMISSION_NONE
    gate, _ = make_gate_with_hop(devices)
    refused = gate.evaluate(step("ssh lab1", "core1"), screen("core-sw01#"))
    assert refused.status is GateStatus.REFUSED and refused.stop.code == reasons.HOP_LLM_NOT_ALLOWED


def test_the_gate_follows_the_default_for_a_hop_to_a_folder_that_inherits():
    devices = gate_devices()
    devices.folder(("検証",)).llm_profiles = PERMISSION_INHERIT
    gate, _ = make_gate_with_hop(devices, Config(safety=Safety(llm_profiles_default=PERMISSION_ALL)))
    assert gate.evaluate(step("ssh lab1", "core1"), screen("core-sw01#")).hop is not None
    gate, _ = make_gate_with_hop(devices, Config(safety=Safety(llm_profiles_default=LlmPermission("list", ("f" * 32,)))))
    assert gate.evaluate(step("ssh lab1", "core1"), screen("core-sw01#")).stop.code == reasons.HOP_LLM_NOT_ALLOWED


def make_gate_with_hop(devices: model.DeviceList, config: Config | None = None) -> tuple[SendGate, FakeHuman]:
    from commandpilot.safety.gate.hop_form import HopScope
    from tests.safety.gate.support import PROFILE_ID

    config = config if config is not None else Config()
    human = FakeHuman()
    from commandpilot.safety.protected.values import file_values

    recorded = {item.key: item.value for item in file_values(config, devices)}
    protected = guard.compute(config, devices, SavedState(recorded=recorded))
    gate = SendGate(rules=default_rules(), protected=protected, config=config, human=human, clock=FakeClock(), id_factory=counter_ids(),
                    task_id="task-1", hop=HopScope(PROFILE_ID, lambda device: device.username))
    return gate, human


def test_the_read_judge_is_asked_for_a_device_whose_folder_allows_all_and_for_the_default_all():
    from tests.safety.gate.test_read_judge_gate import FakeJudge

    for config, devices in (
        (Config(), _with_all(gate_devices())),
        (Config(safety=Safety(llm_profiles_default=PERMISSION_ALL)), _with_inherit(gate_devices())),
    ):
        judge = FakeJudge()
        human = FakeHuman()
        from commandpilot.safety.protected.values import file_values

        recorded = {item.key: item.value for item in file_values(config, devices)}
        protected = guard.compute(config, devices, SavedState(recorded=recorded))
        gate = SendGate(rules=default_rules(), protected=protected, config=config, human=human, clock=FakeClock(), id_factory=counter_ids(),
                        task_id="task-1", read_judge=judge)
        result = gate.evaluate(step("lsns", "core1"), screen("core-sw01#"))
        assert judge.calls == [("lsns", "linux")] and result.ready and human.approvals_asked == 0


def _with_all(devices: model.DeviceList) -> model.DeviceList:
    devices.folder(("本番",)).llm_profiles = PERMISSION_ALL
    return devices


def _with_inherit(devices: model.DeviceList) -> model.DeviceList:
    devices.folder(("本番",)).llm_profiles = PERMISSION_INHERIT
    return devices


# ---- AI の欄の準備（案内の文）----


def test_a_folder_without_permission_is_explained_with_the_folder_name_and_the_menu_name(tmp_path: Path):
    rig = make_ai_rig(tmp_path, profile_ids=None)
    try:
        found = setup.options(rig.locations, "core1")
        assert isinstance(found, setup.NotPrepared) and found.reason == setup.REASON_NO_PERMISSION
        assert found.message == ("フォルダ『本番/コア』は LLM の使用を許可していません。機器一覧でフォルダを右クリック →『フォルダの設定（AI・承認）』で、"
                                 "使う LLM プロファイルを選んでください。何も送っていません")
        assert found.folder == "本番/コア" and found.open_safety is False  # 本番が自分で「許可しない」を決めている
    finally:
        rig.close()


def test_a_folder_that_inherits_the_global_default_also_points_at_the_safety_tab(tmp_path: Path):
    rig = make_ai_rig(tmp_path, profile_ids=None)
    try:
        devices = load_devices(rig.root / "devices.json")
        devices.folder(("本番",)).llm_profiles = PERMISSION_INHERIT
        save_devices(rig.root / "devices.json", devices)
        World_ = World(tmp_path)
        World_.devices_file, World_.config_file = rig.root / "devices.json", rig.root / "config.toml"
        World_.audit_file = rig.root / "data" / "audit" / "audit.jsonl"
        World_.paths = guard.ProtectedPaths(World_.config_file, World_.devices_file, World_.audit_file)
        World_.confirm_everything()
        found = setup.options(rig.locations, "core1")
        assert isinstance(found, setup.NotPrepared) and found.open_safety is True and found.folder == "本番/コア"
        assert "全体の既定（設定の『安全』タブ）を継承しています" in found.message
    finally:
        rig.close()


def test_all_gives_every_profile_that_exists_now_including_ones_added_after(tmp_path: Path):
    rig = make_ai_rig(tmp_path, profile_ids=("default", ID_B))
    try:
        devices = load_devices(rig.root / "devices.json")
        devices.folder(("本番",)).llm_profiles = PERMISSION_ALL
        save_devices(rig.root / "devices.json", devices)
        paths = guard.ProtectedPaths(rig.root / "config.toml", rig.root / "devices.json", rig.root / "data" / "audit" / "audit.jsonl")
        world = World(tmp_path)
        world.devices_file, world.config_file, world.audit_file, world.paths = paths.devices_file, paths.config_file, paths.audit_file, paths
        world.confirm_everything()
        found = setup.options(rig.locations, "core1")
        assert isinstance(found, setup.Options) and [c.id for c in found.choices] == ["default", ID_B]
        path = rig.root / "llm-profiles.json"
        data = json.loads(path.read_text("utf-8"))
        data["profiles"].append({**data["profiles"][0], "id": LATER_ID, "name": "あとから足した LLM"})
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        found = setup.options(rig.locations, "core1")
        assert isinstance(found, setup.Options) and [c.id for c in found.choices] == ["default", ID_B, LATER_ID]
    finally:
        rig.close()


def test_a_folder_with_all_but_no_profiles_at_all_says_the_profiles_are_missing_not_the_permission(tmp_path: Path):
    rig = make_ai_rig(tmp_path, profile_ids=("default",), llm_profiles=False)
    try:
        devices = load_devices(rig.root / "devices.json")
        devices.folder(("本番",)).llm_profiles = PERMISSION_ALL
        save_devices(rig.root / "devices.json", devices)
        world = World(tmp_path)
        world.paths = guard.ProtectedPaths(rig.root / "config.toml", rig.root / "devices.json", rig.root / "data" / "audit" / "audit.jsonl")
        world.devices_file, world.config_file, world.audit_file = world.paths.devices_file, world.paths.config_file, world.paths.audit_file
        world.confirm_everything()
        found = setup.options(rig.locations, "core1")
        assert isinstance(found, setup.NotPrepared) and found.reason != setup.REASON_NO_PERMISSION
    finally:
        rig.close()
