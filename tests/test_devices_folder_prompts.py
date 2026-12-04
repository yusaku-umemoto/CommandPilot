"""フォルダの自動ログインの聞く形（REQ-34）：直す操作・監査ログの記録・確認の中身。値はすべて架空。

フォルダの聞く形は、今まで画面では直せなかった（取り込みだけが書いた）。CLI の ``devices login-prompts --folder`` が新しい操作として直す。
記録は、取り込み（REQ-32）と同じ「場所 folder:…・名前 login_prompts.username / login_prompts.password」の形。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.safety.audit import AuditLog
from commandpilot.safety.protected import operations
from commandpilot.safety.protected.confirmed import HOW_TTY, human_confirmed
from commandpilot.settings.devices import editing
from commandpilot.settings.devices.model import INHERIT, LoginPrompts
from commandpilot.settings.devices.store import load_devices
from tests.protected_support import World, sample_devices

TOKYO = ("東京",)


@pytest.fixture
def world(tmp_path: Path) -> World:
    made = World(tmp_path)
    made.write_devices(sample_devices())
    made.confirm_everything()
    return made


def prompts_of(world: World, path: tuple[str, ...]) -> LoginPrompts | None:
    return load_devices(world.devices_file).folder(path).login_prompts


# ---- 直す操作（計算だけ） ----
def test_setting_a_folder_prompt_returns_a_copy_and_describes_the_change():
    devices = sample_devices()
    new = LoginPrompts(("login:",), ("pass:",))
    result = editing.set_folder_prompts(devices, TOKYO, new)
    assert result.devices.folder(TOKYO).login_prompts == new
    assert devices.folder(TOKYO).login_prompts is None  # 元は直さない
    assert result.change.folder_prompts == ((TOKYO, None, new),) and not result.change.empty


def test_the_same_value_changes_nothing():
    devices = sample_devices()
    assert editing.set_folder_prompts(devices, TOKYO, None).change.empty  # 今も「引き継ぐ」
    own = editing.set_folder_prompts(devices, TOKYO, LoginPrompts(("a:",), ())).devices
    assert editing.set_folder_prompts(own, TOKYO, LoginPrompts(("a:",), ())).change.empty


def test_returning_to_inherit_is_a_change_from_the_own_form():
    own = editing.set_folder_prompts(sample_devices(), TOKYO, LoginPrompts(("a:",), ())).devices
    back = editing.set_folder_prompts(own, TOKYO, None)
    assert back.devices.folder(TOKYO).login_prompts is None
    assert back.change.folder_prompts == ((TOKYO, LoginPrompts(("a:",), ()), None),)


@pytest.mark.parametrize("prompts", [LoginPrompts((".*",), ()), LoginPrompts((), ("",)), LoginPrompts(tuple(f"p{i}:" for i in range(40)), ()),
                                     LoginPrompts(("x" * 500,), ())])
def test_a_bad_pattern_is_refused(prompts: LoginPrompts):
    with pytest.raises(editing.EditError) as raised:
        editing.set_folder_prompts(sample_devices(), TOKYO, prompts)
    assert raised.value.code == "invalid_input"


def test_an_unknown_folder_is_refused():
    with pytest.raises(editing.EditError) as raised:
        editing.set_folder_prompts(sample_devices(), ("ない",), LoginPrompts(("a:",), ()))
    assert raised.value.code == "not_found"


# ---- 計画・確認の中身 ----
def test_adding_a_pattern_needs_a_confirmation_and_shows_the_added_pattern(world: World):
    plan = operations.plan_edit(world.paths, lambda d: editing.set_folder_prompts(d, TOKYO, LoginPrompts(("login:",), ("pass:",))))
    assert plan.needs_confirm and operations.tty_required(plan)
    view = operations.edit_confirm_view(plan)
    assert [p["device"] for p in view["prompts"]] == ["フォルダ 東京"]
    assert view["prompts"][0]["username"]["added"] == ["login:"] and view["prompts"][0]["password"]["added"] == ["pass:"]
    assert "パスワードを送信します" in view["prompt_warning"]


def test_removing_a_pattern_is_not_a_screen_confirmation_but_needs_a_tty_in_the_cli(world: World):
    own = LoginPrompts(("login:",), ("pass:",))
    add = operations.plan_edit(world.paths, lambda d: editing.set_folder_prompts(d, TOKYO, own))
    operations.write_plan(world.paths, add, AuditLog(world.audit_file, entrance="gui"), confirmed=human_confirmed("screen"))
    remove = operations.plan_edit(world.paths, lambda d: editing.set_folder_prompts(d, TOKYO, None))
    assert not remove.needs_confirm  # 足す形が無い（減らす・消す）
    assert operations.tty_required(remove)  # 聞く形の変更は、CLI では TTY が要る
    assert operations.edit_confirm_view(remove)["prompts"] == []  # 画面の確認には出ない
    shown = operations.edit_confirm_view(remove, all_prompts=True)["prompts"]  # CLI の確認には前と後が出る
    assert shown[0]["username"]["before"] == ["login:"] and shown[0]["username"]["after"] == []
    with pytest.raises(operations.ChangeError) as raised:  # CLI から、印なしでは書けない
        operations.write_plan(world.paths, remove, AuditLog(world.audit_file, entrance="cli"), confirmed=None, entrance="cli")
    assert raised.value.code == "confirmation_required"


def test_the_confirmation_compares_effective_forms_not_the_folders_own_values(world: World):
    """親（東京）の形を引き継いでいる本社に、同じ形を自分の形として書いても、効く形は変わらない（足す形も影響する機器も無い）。"""
    broad = LoginPrompts((), ("(?i)passw(or)?d:",))
    plan = operations.plan_edit(world.paths, lambda d: editing.set_folder_prompts(d, TOKYO, broad))
    operations.write_plan(world.paths, plan, AuditLog(world.audit_file, entrance="gui"), confirmed=human_confirmed("screen"))
    child = ("東京", "本社")
    same = operations.plan_edit(world.paths, lambda d: editing.set_folder_prompts(d, child, broad))
    assert same.prompt_adds == () and same.folder_prompt_changes[0].devices == ()
    assert same.folder_prompt_changes[0].before == same.folder_prompt_changes[0].after == broad
    cleared = operations.plan_edit(world.paths, lambda d: editing.set_folder_prompts(d, child, LoginPrompts((), ("Secret:",))))
    operations.write_plan(world.paths, cleared, AuditLog(world.audit_file, entrance="gui"), confirmed=human_confirmed("screen"))
    back = operations.plan_edit(world.paths, lambda d: editing.set_folder_prompts(d, child, None))
    item = back.folder_prompt_changes[0]
    assert item.before.password == ("Secret:",) and item.after.password == broad.password  # 親の広い形が効き始める
    assert (item.before_source, item.after_source) == ("このフォルダの形", "東京 から引き継ぐ形")
    assert item.devices == ("core1", "hq1") and back.prompt_adds == (item,) and back.needs_confirm  # 広い形が足される：確認が要る


# ---- 書く・記録 ----
def test_writing_records_the_change_in_the_import_shape_with_the_cli_entrance(world: World):
    new = LoginPrompts(("login:",), ("pass:", "secret:"))
    plan = operations.plan_edit(world.paths, lambda d: editing.set_folder_prompts(d, TOKYO, new))
    operations.write_plan(world.paths, plan, AuditLog(world.audit_file, entrance="cli"), confirmed=human_confirmed(HOW_TTY), entrance="cli")
    assert prompts_of(world, TOKYO) == new
    last = [e for e in world.audit_entries() if e["kind"] == "protected_setting_changed"][-2:]
    assert [(e["payload"]["place"], e["payload"]["setting"], e["payload"]["before"], e["payload"]["after"]) for e in last] == [
        ("folder:東京", "login_prompts.username", INHERIT, ["login:"]),
        ("folder:東京", "login_prompts.password", INHERIT, ["pass:", "secret:"])]
    assert all(e["actor"]["entrance"] == "cli" for e in last)


def test_only_the_changed_part_is_recorded(world: World):
    first = operations.plan_edit(world.paths, lambda d: editing.set_folder_prompts(d, TOKYO, LoginPrompts(("login:",), ("pass:",))))
    operations.write_plan(world.paths, first, AuditLog(world.audit_file, entrance="cli"), confirmed=human_confirmed(HOW_TTY), entrance="cli")
    before = len(world.audit_entries())
    second = operations.plan_edit(world.paths, lambda d: editing.set_folder_prompts(d, TOKYO, LoginPrompts(("login:",), ("other:",))))
    operations.write_plan(world.paths, second, AuditLog(world.audit_file, entrance="cli"), confirmed=human_confirmed(HOW_TTY), entrance="cli")
    new = world.audit_entries()[before:]
    assert [(e["payload"]["setting"], e["payload"]["after"]) for e in new] == [("login_prompts.password", ["other:"])]


def test_a_folder_prompt_change_does_not_change_the_effective_safety_values(world: World):
    before = world.effective()
    plan = operations.plan_edit(world.paths, lambda d: editing.set_folder_prompts(d, TOKYO, LoginPrompts(("login:",), ("pass:",))))
    operations.write_plan(world.paths, plan, AuditLog(world.audit_file, entrance="cli"), confirmed=human_confirmed(HOW_TTY), entrance="cli")
    after = world.effective()
    assert after.device_by_name("core1") == before.device_by_name("core1")
    assert after.problem == "" and world.effective().devices.folder(TOKYO).login_prompts is not None


def test_the_effective_prompts_of_a_device_include_the_folder_prompts_after_the_change(world: World):
    plan = operations.plan_edit(world.paths, lambda d: editing.set_folder_prompts(d, TOKYO, LoginPrompts(("login:",), ("pass:",))))
    operations.write_plan(world.paths, plan, AuditLog(world.audit_file, entrance="cli"), confirmed=human_confirmed(HOW_TTY), entrance="cli")
    devices = load_devices(world.devices_file)
    effective = devices.effective_login_prompts(devices.find_device("core1"))
    assert "login:" in effective.username and "pass:" in effective.password


def test_a_plan_refuses_without_an_audit_log_place_or_with_a_broken_chain(world: World, tmp_path: Path):
    from commandpilot.safety.protected.guard import ProtectedPaths

    no_audit = ProtectedPaths(world.config_file, world.devices_file, None)
    with pytest.raises(operations.ChangeError) as raised:
        operations.plan_edit(no_audit, lambda d: editing.set_folder_prompts(d, TOKYO, LoginPrompts(("login:",), ())))
    assert raised.value.code == "audit_unavailable"
    world.audit_file.write_text("broken\n", "utf-8")
    with pytest.raises(operations.ChangeError) as raised:
        operations.plan_edit(world.paths, lambda d: editing.set_folder_prompts(d, TOKYO, LoginPrompts(("login:",), ())))
    assert raised.value.code == "audit_error"
