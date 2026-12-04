"""保護された値の取り出し・最後に画面で保存した値の読み方・安全なほうを採る規則（REQ-25）。値はすべて架空。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.safety.protected import guard, history, values
from commandpilot.settings.config import ApprovalStage, Config, Safety
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import INHERIT, MUST_APPROVE_ITEMS, DeviceList
from tests.protected_support import ID_A, ID_B, ID_C, World, loosen_folder, sample_devices


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


# ---- 値の取り出し ----


def test_every_protected_value_in_the_files_is_listed_with_place_and_name():
    devices = sample_devices()
    found = values.file_values(Config(), devices)
    keys = {(item.place, item.setting) for item in found}
    assert ("config.toml", "safety.approval_stage") in keys
    assert ("config.toml", "safety.target_check_mode") not in keys  # 公開の前に隠した（REQ-68）
    assert ("config.toml", "safety.host_key_auto_accept") in keys
    assert ("config.toml", "safety.llm_profiles_default") in keys  # REQ-70：全体の既定の LLM プロファイル
    for path in ("東京", "東京/本社", "東京/本社/コア", "東京/支社", "大阪"):
        for setting in ("llm_profiles", "must_approve.unknown", "must_approve.outbound", "must_approve.disconnect_risk",
                        "must_approve.dangerous", "must_approve.hop", "host_key_auto_accept", "always_approve", "ai_shell_inherit_env", "ai_shell_load_rc",
                        "rag_cases"):
            assert (f"folder:{path}", setting) in keys, (path, setting)
    for name in ("core1", "hq1", "osaka1"):
        assert (f"device:{name}", "folder") in keys
    assert len(found) == 3 + 5 * 11 + 3  # 全体3つ（REQ-70 で全体の既定の LLM プロファイルが増えた）・フォルダごとに11つ（REQ-63 で、常に承認と AI のシェルの2つの設定が、REQ-75 で RAG で検索する案件が増えた）


def test_the_values_are_in_the_shape_the_audit_log_can_hold():
    devices = sample_devices()
    devices.folder(("東京",)).llm_profiles = model.permission_of([ID_A, ID_B])  # type: ignore[union-attr]
    devices.folder(("大阪",)).llm_profiles = model.PERMISSION_NONE  # type: ignore[union-attr]
    by_key = {(i.place, i.setting): i.value for i in values.file_values(Config(), devices)}
    assert by_key[("folder:東京", "llm_profiles")] == [ID_A, ID_B]
    assert by_key[("folder:大阪", "llm_profiles")] == "none"
    assert by_key[("folder:東京/本社", "llm_profiles")] == "inherit"
    assert by_key[("config.toml", "safety.approval_stage")] == "semi_auto"
    assert by_key[("device:core1", "folder")] == "東京/本社/コア"


def test_the_built_in_defaults():
    assert values.default_value("config.toml", "safety.approval_stage") == "semi_auto"
    assert values.default_value("config.toml", "safety.target_check_mode") is None  # 隠した設定は、値の表に無い
    assert values.default_value("config.toml", "safety.host_key_auto_accept") is False
    assert values.default_value("folder:東京", "llm_profiles") == "inherit"
    assert values.default_value("folder:東京", "must_approve.dangerous") == "inherit"
    assert values.default_value("device:core1", "folder") is None


def test_device_places_ignore_case_but_folder_places_do_not():
    assert values.key_of("device:Core1", "folder") == values.key_of("device:core1", "folder")
    assert values.key_of("folder:Tokyo", "llm_profiles") != values.key_of("folder:tokyo", "llm_profiles")


@pytest.mark.parametrize("place, folder, device", [
    ("folder:東京/本社", ("東京", "本社"), None),
    ("device:core1", None, "core1"),
    ("config.toml", None, None),
    ("folder:", None, None),
])
def test_places_are_parsed(place, folder, device):
    assert values.parse_folder_place(place) == folder
    assert values.parse_device_place(place) == device


# ---- 保存した値の読み方 ----


def test_without_any_record_every_saved_value_is_the_default(world: World):
    state = history.read_saved(world.audit_file)
    assert state.recorded == {} and state.problem == ""
    assert state.get("config.toml", "safety.approval_stage") == "semi_auto"
    assert state.get("device:core1", "folder") is None
    assert history.read_saved(None).recorded == {}


def test_the_last_saved_value_wins(world: World):
    world.save_on_screen("config.toml", "safety.approval_stage", "auto", before="semi_auto")
    world.save_on_screen("config.toml", "safety.approval_stage", "manual", before="auto")
    world.save_on_screen("folder:東京", "must_approve.dangerous", False, before="inherit")
    state = history.read_saved(world.audit_file)
    assert state.get("config.toml", "safety.approval_stage") == "manual"
    assert state.get("folder:東京", "must_approve.dangerous") is False
    assert state.has("folder:東京", "must_approve.dangerous") and not state.has("folder:東京", "must_approve.outbound")


def test_only_lines_written_from_the_screen_count(world: World):
    """入口が画面・CLI（設定の取り込みを TTY で確かめたあと。REQ-32）以外の protected_setting_changed は、表の決まりで書けない。
    device_placed は CLI（取り込み）も読む。"""
    from commandpilot.safety.audit import AuditError

    with pytest.raises(AuditError):
        world.save_on_screen("config.toml", "safety.approval_stage", "auto", entrance="pilot_call")
    world.place_on_screen("core1", "東京/本社/コア", source="import", entrance="cli")
    world.place_on_screen("hq1", "東京/本社", source="screen", entrance="gui")
    state = history.read_saved(world.audit_file)
    assert state.get("device:core1", "folder") == "東京/本社/コア" and state.get("device:hq1", "folder") == "東京/本社"
    assert not state.recorded.get(values.key_of("config.toml", "safety.approval_stage"))


def test_a_manual_edit_record_is_not_a_saved_value(world: World):
    world.log().record("protected_setting_manual_edit_found", place="config.toml", setting="safety.approval_stage",
                       saved="semi_auto", found="auto")
    state = history.read_saved(world.audit_file)
    assert state.get("config.toml", "safety.approval_stage") == "semi_auto"
    assert state.reported[values.key_of("config.toml", "safety.approval_stage")] == ("semi_auto", "auto")
    world.save_on_screen("config.toml", "safety.approval_stage", "auto", before="semi_auto")
    assert history.read_saved(world.audit_file).reported == {}  # 画面で確かめたら、見つけた記録は忘れる


def test_the_newer_of_device_placed_and_the_changed_folder_record_wins(world: World):
    world.place_on_screen("core1", "東京/本社")
    world.save_on_screen("device:core1", "folder", "大阪", before="東京/本社")
    assert history.read_saved(world.audit_file).get("device:CORE1", "folder") == "大阪"  # 機器名は大文字小文字を区別しない
    world.place_on_screen("Core1", "東京/支社")
    assert history.read_saved(world.audit_file).get("device:core1", "folder") == "東京/支社"


def test_a_broken_chain_is_not_trusted_and_everything_falls_back_to_the_defaults(world: World):
    world.save_on_screen("config.toml", "safety.approval_stage", "auto", before="semi_auto")
    world.save_on_screen("config.toml", "safety.host_key_auto_accept", True, before=False)
    lines = world.audit_file.read_bytes().split(b"\n")
    lines[0] = lines[0].replace(b'"auto"', b'"manual"')  # 途中の行を書き換える
    world.audit_file.write_bytes(b"\n".join(lines))
    state = history.read_saved(world.audit_file)
    assert state.recorded == {} and state.problem == history.CHAIN_BROKEN_TEXT
    assert state.get("config.toml", "safety.approval_stage") == "semi_auto"


def test_an_unreadable_audit_log_is_not_trusted(world: World):
    world.audit_file.parent.mkdir(parents=True)
    world.audit_file.write_bytes(b"{not a record}\n")
    state = history.read_saved(world.audit_file)
    assert state.recorded == {} and state.problem


# ---- 安全なほうを採る規則 ----


@pytest.mark.parametrize("file, saved, expected", [
    ("auto", "semi_auto", "semi_auto"),
    ("manual", "auto", "manual"),   # 手で上げた値はすぐ効く
    ("auto", "manual", "manual"),   # 手で下げた値は効かない
    ("semi_auto", "semi_auto", "semi_auto"),
])
def test_the_stricter_approval_stage_wins(file, saved, expected):
    assert guard.stricter_stage(ApprovalStage(file), ApprovalStage(saved)) is ApprovalStage(expected)


@pytest.mark.parametrize("file, saved, expected", [
    (True, True, True),
    (True, False, False),  # 手でオンにしても、確かめるまで効かない
    (False, True, False),  # 手でオフにしたら、すぐ効く
    (False, False, False),
])
def test_host_key_auto_accept_needs_both_to_be_on(file, saved, expected):
    a = guard.GlobalEff(ApprovalStage.SEMI_AUTO, file)
    b = guard.GlobalEff(ApprovalStage.SEMI_AUTO, saved)
    assert guard.combine_global(a, b).host_key_auto_accept is expected


def test_llm_permission_is_the_common_part_and_must_approve_is_on_when_either_is_on():
    all_on = dict.fromkeys(MUST_APPROVE_ITEMS, True)
    file = guard.Eff((ID_A, ID_B), {**all_on, "dangerous": False, "outbound": False}, True)
    saved = guard.Eff((ID_B, ID_C), {**all_on, "dangerous": True, "unknown": False}, False)
    combined = guard.combine(file, saved)
    assert combined.llm_profiles == (ID_B,)
    assert combined.must_approve == {"unknown": True, "outbound": True, "disconnect_risk": True, "dangerous": True, "hop": True}
    assert combined.host_key_auto_accept is False
    both_off = guard.combine(guard.Eff((), {**all_on, "dangerous": False}, False), guard.Eff((), {**all_on, "dangerous": False}, False))
    assert both_off.must_approve["dangerous"] is False


def test_lowered_dimensions_and_global_name_what_got_less_safe():
    all_on = dict.fromkeys(MUST_APPROVE_ITEMS, True)
    before = guard.Eff((ID_A,), all_on, False)
    after = guard.Eff((ID_A, ID_B), {**all_on, "dangerous": False}, True)
    assert guard.lowered_dimensions(before, after) == ["llm_profiles", "must_approve.dangerous", "host_key_auto_accept"]
    assert guard.lowered_dimensions(after, before) == []  # 上げる側は下がっていない
    low = guard.GlobalEff(ApprovalStage.AUTO, True)
    high = guard.GlobalEff(ApprovalStage.MANUAL, False)
    assert guard.lowered_global(high, low) == ["safety.approval_stage", "safety.host_key_auto_accept"]
    assert guard.lowered_global(low, high) == []


# ---- ファイルの値 + 保存した値 → 効く値 ----


def test_without_records_a_loosened_file_does_not_take_effect_but_a_stricter_one_does(world: World):
    devices = sample_devices()
    loosen_folder(devices, ("東京",), dangerous=False, host_key_auto_accept=True)
    world.write_devices(devices)
    world.write_config(Config(safety=Safety(approval_stage=ApprovalStage.AUTO)))
    effective = world.effective()
    assert effective.approval_stage is ApprovalStage.SEMI_AUTO  # 手で自動にしても、確かめるまで初期値（半自動）
    core = effective.device_by_name("core1")
    assert core is not None and core.must_approve["dangerous"] is True and core.host_key_auto_accept is False
    world.write_config(Config(safety=Safety(approval_stage=ApprovalStage.MANUAL, target_check_mode=True)))  # 隠した設定がファイルにあっても読める
    effective = world.effective()
    assert effective.approval_stage is ApprovalStage.MANUAL  # 手で上げた値はすぐ効く
    assert effective.config.safety.target_check_mode is True and not hasattr(effective, "target_check_mode")


def test_after_the_screen_saved_the_loosened_values_they_take_effect(world: World):
    devices = sample_devices()
    loosen_folder(devices, ("東京",), dangerous=False, host_key_auto_accept=True, llm_profiles=model.permission_of([ID_A]))
    world.write_devices(devices)
    assert world.confirm_everything() > 0
    core = world.effective().device_by_name("core1")
    assert core is not None
    assert core.must_approve_off == ("危険",) and core.host_key_auto_accept is True and core.llm_profiles == (ID_A,)
    assert core.pending is False
    osaka = world.effective().device_by_name("osaka1")
    assert osaka is not None and osaka.must_approve_off == () and osaka.host_key_auto_accept is False


def test_an_unrecorded_device_runs_on_the_defaults_even_in_a_loosened_folder(world: World):
    devices = sample_devices()
    loosen_folder(devices, ("大阪",), dangerous=False)
    world.write_devices(devices)
    # 大阪のフォルダの値は画面で確かめたが、機器の置き場所は記録していない（devices.json に手で足した機器）
    world.save_on_screen("folder:大阪", "must_approve.dangerous", False, before="inherit")
    osaka = world.effective().device_by_name("osaka1")
    assert osaka is not None and osaka.must_approve["dangerous"] is True and osaka.pending is True
    world.place_on_screen("osaka1", "大阪")
    osaka = world.effective().device_by_name("osaka1")
    assert osaka is not None and osaka.must_approve["dangerous"] is False and osaka.pending is False


def test_a_device_moved_by_hand_uses_the_saved_place(world: World):
    devices = sample_devices()
    loosen_folder(devices, ("大阪",), dangerous=False)
    world.write_devices(devices)
    world.confirm_everything()  # 大阪の緩い値も、3台の置き場所も、画面で確かめた
    assert world.effective().device_by_name("core1").must_approve["dangerous"] is True  # type: ignore[union-attr]
    # core1 を、手で、緩い大阪へ移す
    world.edit_devices(lambda d: d.devices.__setitem__(0, replace(d.devices[0], folder=("大阪",))))
    moved = world.effective().device_by_name("core1")
    assert moved is not None and moved.must_approve["dangerous"] is True and moved.pending is True  # 保存した置き場所の値で動く
    world.place_on_screen("core1", "大阪")  # 画面で確かめた（置き場所を記録した）
    moved = world.effective().device_by_name("core1")
    assert moved is not None and moved.must_approve["dangerous"] is False and moved.pending is False


def test_the_folder_view_shows_effective_file_and_saved_values(world: World):
    devices = sample_devices()
    loosen_folder(devices, ("東京",), outbound=False)
    world.write_devices(devices)
    view = world.effective().folder_view(("東京", "本社"))
    assert view is not None
    assert view.file_eff.must_approve["outbound"] is False and view.saved_eff.must_approve["outbound"] is True
    assert view.effective.must_approve["outbound"] is True and view.pending is True
    assert world.effective().folder_view(("無い",)) is None


def test_the_adhoc_connection_uses_the_global_auto_accept_and_all_must_approve_on(world: World):
    world.write_devices()
    world.write_config(Config(safety=Safety(host_key_auto_accept=True)))
    assert world.effective().adhoc().host_key_auto_accept is False  # 確かめるまで効かない
    world.save_on_screen("config.toml", "safety.host_key_auto_accept", True, before=False)
    adhoc = world.effective().adhoc()
    assert adhoc.host_key_auto_accept is True and adhoc.must_approve_off == () and adhoc.llm_profiles == ()


def test_a_broken_chain_makes_everything_default_and_says_why(world: World):
    world.write_devices()
    world.save_on_screen("config.toml", "safety.approval_stage", "manual", before="semi_auto")
    world.write_config(Config(safety=Safety(approval_stage=ApprovalStage.MANUAL)))
    assert world.effective().approval_stage is ApprovalStage.MANUAL
    world.audit_file.write_bytes(world.audit_file.read_bytes()[:-5])  # 最後の行を壊す
    effective = world.effective()
    assert effective.problem
    assert effective.approval_stage is ApprovalStage.MANUAL  # ファイルのほうが厳しいので、そのまま効く（安全なほう）


def test_the_saved_tree_overlays_saved_values_on_the_files_folders(world: World):
    world.write_devices()
    world.save_on_screen("folder:東京", "llm_profiles", [ID_A], before="inherit")
    world.save_on_screen("folder:東京/本社", "must_approve.dangerous", False, before="inherit")
    tree = world.effective().saved_devices
    assert tree.folder(("東京",)).llm_profiles == model.permission_of([ID_A])  # type: ignore[union-attr]
    assert tree.folder(("東京", "本社")).must_approve["dangerous"] is False  # type: ignore[union-attr]
    assert tree.folder(("大阪",)).llm_profiles.mode == INHERIT  # type: ignore[union-attr]
    assert isinstance(tree, DeviceList) and tree.devices == []  # 機器は含めない
