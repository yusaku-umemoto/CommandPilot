"""画面の口（gui/bridge.py）から中核へ移した処理が、前の画面の返り値と同じ中身を返すこと（REQ-34。ADR-0004「CLI に別の処理を書かない」）。値はすべて架空。

移した先：safety/protected/operations.py（効く値・フォルダの設定・変更の計画・確認の中身・書いた結果）、settings/comfort_edit.py（使い勝手の設定の保存）、
settings/registered/editing.py（登録コマンドの一覧の編集）、safety/connect/（機器から接続先を作る）。
画面の口は、これらを呼んで返す形にするだけ。画面の口のテスト（tests/gui）が前と同じ返り値を確かめている。ここは、中核の返す値と画面の返り値が同じことを直接確かめる。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.gui.device_request import target_of as screen_target_of
from commandpilot.safety.audit import AuditLog
from commandpilot.safety.connect.device_target import ConnectError, device_label, target_of, uses_credentials
from commandpilot.safety.connect.identity import CredentialLookup, identify_hop, wrap_prompts
from commandpilot.safety.protected import operations
from commandpilot.safety.protected.confirmed import HOW_SCREEN, human_confirmed
from commandpilot.settings import comfort_edit
from commandpilot.settings.config import ApprovalStage, load_config
from commandpilot.settings.devices import editing
from commandpilot.settings.registered import editing as commands_editing
from commandpilot.settings.registered.model import RegisteredCommand
from commandpilot.settings.registered.store import load_commands, save_commands
from tests.gui.helpers import Rig
from tests.protected_support import ID_A, World, loosen_folder, make_device, sample_devices
from tests.transfer_support import Home


@pytest.fixture
def world(tmp_path: Path) -> World:
    made = World(tmp_path)
    made.write_devices(sample_devices())
    made.write_config(load_config(made.config_file))
    made.confirm_everything()
    return made


@pytest.fixture
def rig(tmp_path: Path, world: World):
    made = Rig(tmp_path / "rigdir", config_file=world.config_file, devices_file=world.devices_file, audit_file=world.audit_file)
    yield made
    made.close()


# ---- 効く値・フォルダの設定の一覧 ----
def test_the_safety_state_is_what_the_settings_view_returns(world: World, rig: Rig):
    world.edit_config(approval_stage=ApprovalStage.AUTO)  # 手での書き換え
    state = operations.safety_state(world.paths)
    view = rig.api.settings_view()
    assert view["ok"] is True
    assert view["safety"] == state["safety"] and view["manual_edits"] == state["manual_edits"]
    assert view["audit_problem"] == state["audit_problem"]
    assert state["safety"][0]["pending"] is True and state["manual_edits"][0]["setting"] == "safety.approval_stage"


def test_the_folder_settings_view_is_what_the_screen_returns(world: World, rig: Rig):
    world.edit_devices(lambda d: loosen_folder(d, ("東京",), dangerous=False))
    for path in ("東京", "東京/本社/コア", "大阪"):
        core = operations.folder_settings_view(world.paths, None, path)
        screen = rig.api.folder_settings(path)
        assert screen == {"ok": True, **core}, path
    assert rig.api.folder_settings("東京")["manual_edits"] != []


def test_the_errors_are_the_same_failures(world: World, rig: Rig):
    with pytest.raises(operations.ChangeError) as raised:
        operations.folder_settings_view(world.paths, None, "ない/フォルダ")
    screen = rig.api.folder_settings("ない/フォルダ")
    assert (screen["ok"], screen["code"], screen["message"]) == (False, raised.value.code, raised.value.message)
    with pytest.raises(operations.ChangeError) as raised:
        operations.safety_state(type(world.paths)(None, world.devices_file, world.audit_file))
    assert raised.value.code == "settings_error"


def test_the_profile_choices_come_from_the_profiles_file(tmp_path: Path):
    assert operations.profile_choices(None) == []
    assert operations.profile_choices(tmp_path / "none.toml") == []


# ---- 変更の計画・確認の中身・書いた結果 ----
def test_the_protected_confirmation_is_what_the_screen_shows(world: World, rig: Rig):
    request = {"mode": "set", "changes": [{"place": "config.toml", "setting": "safety.approval_stage", "value": "auto"},
                                          {"place": "folder:大阪", "setting": "llm_profiles", "value": [ID_A]}]}
    plan = operations.plan_request(world.paths, request)
    screen = rig.api.protected_plan(request)
    assert screen["confirm"] is True
    view = operations.protected_confirm_view(plan)
    assert {key: screen[key] for key in ("items", "lowerings", "moves")} == view
    assert plan.needs_confirm and operations.tty_required(plan)


def test_the_edit_confirmation_is_what_the_screen_shows(world: World, rig: Rig):
    plan = operations.plan_edit(world.paths, lambda d: editing.update_device(d, "hq1", {"folder": "大阪"}))
    screen = rig.api.device_save("hq1", {"folder": "大阪"})
    assert screen["confirm"] is True
    view = operations.edit_confirm_view(plan)
    assert {key: screen[key] for key in view} == view
    assert view["moves"][0]["device"] == "hq1" and view["move_note"]


def test_the_edit_result_is_what_the_screen_returns_after_writing(world: World, rig: Rig):
    plan = operations.plan_edit(world.paths, lambda d: editing.add_folder(d, ("大阪",), "梅田"))
    assert not plan.needs_confirm and not operations.tty_required(plan)  # 記録だけ：確認も TTY も要らない
    applied = rig.api.folder_add("大阪", "梅田")
    result = operations.edit_result(plan.edit)
    assert applied["ok"] and all(applied[key] == value for key, value in result.items())


def test_no_change_is_a_noop(world: World):
    assert operations.is_noop(operations.plan_setting(world.paths, "config.toml", "safety.approval_stage", "semi_auto"))
    assert operations.is_noop(operations.plan_edit(world.paths, lambda d: editing.update_device(d, "hq1", {"host": "192.0.2.12"})))
    assert not operations.is_noop(operations.plan_setting(world.paths, "config.toml", "safety.approval_stage", "auto"))


def test_what_needs_a_tty_in_the_cli(world: World):
    assert operations.tty_required(operations.plan_setting(world.paths, "config.toml", "safety.approval_stage", "manual"))  # 上げる変更も
    assert not operations.tty_required(operations.plan_edit(world.paths, lambda d: editing.remove_device(d, "hq1")))
    assert not operations.tty_required(operations.plan_edit(world.paths, lambda d: editing.add_folder(d, (), "新しい")))
    assert not operations.tty_required(operations.plan_edit(world.paths, lambda d: editing.rename_folder(d, ("大阪",), "大坂")))
    assert operations.tty_required(operations.plan_edit(world.paths, lambda d: editing.move_folder(d, ("東京", "支社"), ("大阪",))))
    assert operations.tty_required(operations.plan_edit(world.paths, lambda d: editing.update_device(d, "hq1", {"folder": "大阪"})))
    assert operations.tty_required(operations.plan_edit(world.paths, lambda d: editing.update_device(d, "hq1", {"login_username": "u:"})))


def test_the_write_door_needs_the_mark_for_what_needs_a_confirmation_and_the_screen_door_does_not_for_the_rest(world: World):
    log = AuditLog(world.audit_file, entrance="gui")
    lowering = operations.plan_setting(world.paths, "config.toml", "safety.approval_stage", "auto")
    with pytest.raises(operations.ChangeError) as raised:
        operations.write_plan(world.paths, lowering, log)
    assert raised.value.code == "confirmation_required"
    raising = operations.plan_setting(world.paths, "config.toml", "safety.approval_stage", "manual")
    assert not raising.needs_confirm
    with pytest.raises(operations.ChangeError):  # CLI の入口からは、上げる変更でも印が要る
        operations.write_plan(world.paths, raising, AuditLog(world.audit_file, entrance="cli"), entrance="cli")
    operations.write_plan(world.paths, raising, log)  # 画面は、上げる変更を確認なしで書く（今までどおり）
    assert load_config(world.config_file).safety.approval_stage is ApprovalStage.MANUAL
    replanned = operations.plan_setting(world.paths, "config.toml", "safety.approval_stage", "auto")  # ファイルが変わったので、計画し直す
    with pytest.raises(operations.ChangeError) as stale:
        operations.write_plan(world.paths, lowering, log, confirmed=human_confirmed(HOW_SCREEN))  # 古い計画は、確かめた印があっても断る
    assert stale.value.code == "stale"
    operations.write_plan(world.paths, replanned, log, confirmed=human_confirmed(HOW_SCREEN))
    assert load_config(world.config_file).safety.approval_stage is ApprovalStage.AUTO


# ---- 使い勝手の設定 ----
def test_comfort_edit_writes_what_the_screen_save_writes(tmp_path: Path):
    screen_file, core_file = tmp_path / "a" / "config.toml", tmp_path / "b" / "config.toml"
    rig = Rig(tmp_path / "rigdir", config_file=screen_file)
    try:
        assert rig.api.comfort_save({"font_size": 18, "ctrl_v": "send"})["ok"]
        assert rig.api.comfort_extra_save({"default_enter": "CRLF", "terminal_log_dir": ""})["ok"]
    finally:
        rig.close()
    comfort_edit.save_display(core_file, {"font_size": 18, "ctrl_v": "send"})
    comfort_edit.save_extra(core_file, {"default_enter": "CRLF", "terminal_log_dir": ""})
    assert screen_file.read_bytes() == core_file.read_bytes()


def test_comfort_edit_text_conversion_and_the_fields(tmp_path: Path):
    assert comfort_edit.from_text("font_size", " 12 ") == 12 and comfort_edit.from_text("copy_on_select", "OFF") is False
    assert comfort_edit.from_text("paste_confirm", "Yes") is True and comfort_edit.from_text("font_family", "Menlo") == "Menlo"
    for name, text in (("font_size", "x"), ("paste_confirm", "maybe"), ("approval_stage", "auto"), ("safety.approval_stage", "auto")):
        with pytest.raises(comfort_edit.ComfortEditError):
            comfort_edit.from_text(name, text)  # 安全の項目はここでは書けない
    fields = comfort_edit.comfort_fields(load_config(tmp_path / "none.toml").comfort)
    assert set(fields) == set(comfort_edit.EDITABLE_FIELDS) and fields["color_scheme"] == "dark" and fields["font_size"] == 14


def test_comfort_edit_never_writes_a_safety_field(tmp_path: Path):
    path = tmp_path / "config.toml"
    for name in ("approval_stage", "target_check_mode", "host_key_auto_accept", "safety"):
        with pytest.raises(comfort_edit.ComfortEditError):
            comfort_edit.save_fields(path, {name: "auto"})
    assert not path.exists()


def test_comfort_edit_refuses_without_a_place_or_with_a_broken_file(tmp_path: Path):
    with pytest.raises(comfort_edit.ComfortEditError) as raised:
        comfort_edit.save_display(None, {"font_size": 12})
    assert raised.value.code == "settings_error"
    broken = tmp_path / "config.toml"
    broken.write_text("[comfort\n", "utf-8")
    with pytest.raises(comfort_edit.ComfortEditError) as raised:
        comfort_edit.save_extra(broken, {"devices_pane_width": 300})
    assert raised.value.code == "config_error" and broken.read_text("utf-8") == "[comfort\n"


# ---- 登録コマンド ----
def test_commands_editing_is_what_the_screen_does(tmp_path: Path, world: World):
    commands_file = tmp_path / "settings" / "commands.toml"
    save_commands(commands_file, (RegisteredCommand("時刻", "show clock\n"),))
    rig = Rig(tmp_path / "rigdir", config_file=world.config_file, devices_file=world.devices_file, audit_file=world.audit_file,
              commands_file=commands_file)
    try:
        places = commands_editing.list_places(commands_file, world.devices_file)
        screen = rig.api.commands_places()
        assert [(p["place"], [c["name"] for c in p["commands"]]) for p in screen["places"]] == [
            (item.place, [c.name for c in item.commands]) for item in places]
        assert places[0].place == "" and places[1].place == "東京"
        written = commands_editing.save_command(commands_file, world.devices_file, "東京", None, RegisteredCommand("経路", "show ip route\n"))
        assert written == "東京"
        assert rig.api.commands_places()["places"][1]["commands"][0]["name"] == "経路"
        assert commands_editing.delete_command(commands_file, world.devices_file, "", "時刻") == ""
        assert load_commands(commands_file) == ()
    finally:
        rig.close()


@pytest.mark.parametrize("place, name, code", [("", "ない", "invalid_input"), ("ない/フォルダ", "x", "not_found")])
def test_commands_editing_errors(tmp_path: Path, world: World, place: str, name: str, code: str):
    commands_file = tmp_path / "commands.toml"
    with pytest.raises(commands_editing.CommandsEditError) as raised:
        commands_editing.delete_command(commands_file, world.devices_file, place, name)
    assert raised.value.code == code
    with pytest.raises(commands_editing.CommandsEditError) as raised:
        commands_editing.delete_command(None, world.devices_file, "", "x")
    assert raised.value.code == "commands_error"


# ---- 機器から接続先を作る ----
def test_the_shared_target_builder_is_what_the_screen_uses(tmp_path: Path):
    home = Home(tmp_path / "me", cli=True).fill()
    devices = home.world.read_devices()
    for name in ("core1", "hq1", "osaka1"):
        device = devices.find_device(name)
        assert target_of(devices, device) == screen_target_of(devices, device)
    assert device_label(devices.find_device("hq1")) == "hq1（192.0.2.12:22）"
    assert uses_credentials(devices, devices.find_device("core1")) and not uses_credentials(devices, devices.find_device("hq1"))


def test_the_shared_target_builder_reports_errors_as_connect_errors(tmp_path: Path):
    home = Home(tmp_path / "me", cli=True).fill()
    devices = home.world.read_devices()
    no_user = make_device("nouser", ("大阪",), username=None)
    devices.devices.append(no_user)
    with pytest.raises(ConnectError):
        target_of(devices, no_user)
    from commandpilot.gui.form import FormError

    with pytest.raises(FormError):
        screen_target_of(devices, no_user)  # 画面は、同じ誤りを FormError で返す


def test_identity_and_the_prompt_wrapper_are_shared_with_the_screen_names():
    from commandpilot.gui import credential_use

    assert credential_use.identify_hop is identify_hop and credential_use.wrap_prompts is wrap_prompts
    assert credential_use.CredentialLookup is CredentialLookup
