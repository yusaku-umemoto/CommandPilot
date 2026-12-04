"""devices add / edit / remove / copy / move / folder … / folder-settings / login-prompts の CLI（REQ-34。ADR-0006 決定4 の注記）。値はすべて架空。keyring はメモリ。

- 足した口は、画面の口（gui/bridge.py）と同じ中核の口を呼ぶ：同じことを画面の口でしたときと、devices.json・監査ログが同じになる（入口だけが違う）
- 移動・フォルダの移動・folder-settings・login-prompts・聞く形を持つ機器の複製は、TTY で yes を打ったときだけ行われる。打ち間違えると何も変わらない
- TTY でなければ、何も変えずに終了コード 2（ファイルと監査ログは1バイトも変わらない）。環境変数・標準入力のパイプでは通らない
- 機器・フォルダを足す・消す・名前を変えるだけは、TTY なしで書く（今の devices import と同じ）
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.safety.protected import guard
from commandpilot.settings.devices import model
from commandpilot.settings.devices.store import load_devices
from tests.cli_edit_support import audit_entries, last_audit, new_home, run, snapshot
from tests.gui.helpers import Rig
from tests.transfer_support import Home

ENV_YES = {"COMMANDPILOT_YES": "yes", "COMMANDPILOT_CONFIRM": "yes", "YES": "yes", "FORCE": "1"}


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return new_home(tmp_path / "cli")


@pytest.fixture
def screen(tmp_path: Path):
    """同じ初期状態の置き場所を、画面の口で操作する（比べる相手）。"""
    twin = new_home(tmp_path / "screen")
    rig = Rig(tmp_path / "rigdir", config_file=twin.world.config_file, devices_file=twin.world.devices_file,
              audit_file=twin.world.audit_file, commands_file=twin.commands_file)
    yield twin, rig
    rig.close()


def audit_of(home: Home) -> list[tuple[str, dict]]:
    """監査ログの（kind, 中身）の並び。入口・日時・ハッシュは比べない（入口だけが違う）。"""
    return [(entry["kind"], entry["payload"]) for entry in audit_entries(home.world)]


def entrances(home: Home, kind: str) -> set[str]:
    return {entry["actor"]["entrance"] for entry in audit_entries(home.world) if entry["kind"] == kind}


def devices_of(home: Home) -> model.DeviceList:
    return load_devices(home.world.devices_file)


def same_result(cli_home: Home, screen_home: Home) -> None:
    assert cli_home.world.devices_file.read_bytes() == screen_home.world.devices_file.read_bytes()
    assert audit_of(cli_home) == audit_of(screen_home)


def apply_on_screen(rig: Rig, result: dict) -> dict:
    """確認の窓が出たら「変更する」を押す。"""
    if result.get("confirm"):
        result = rig.api.protected_apply(result["token"])
    assert result["ok"] is True, result
    return result


# ---- 画面と同じ結果（TTY なしで書くもの）----
def test_add_writes_the_same_devices_json_and_audit_as_the_screen(home: Home, screen):
    twin, rig = screen
    code, out, err = run(["devices", "add", "dev-x", "--set", "host=192.0.2.50", "--set", "username=ops", "--set", "folder=大阪"],
                         home, tty=False)
    assert code == 0, err
    apply_on_screen(rig, rig.api.device_save(None, {"name": "dev-x", "host": "192.0.2.50", "username": "ops", "folder": "大阪"}))
    assert devices_of(home).find_device("dev-x").host == "192.0.2.50"
    same_result(home, twin)
    assert entrances(home, "device_placed") == {"gui", "cli"}  # 初期の記録は画面、足した分は CLI（入口だけが違う）
    assert last_audit(home.world, "device_placed")["actor"]["entrance"] == "cli"


def test_edit_overwrites_only_the_given_fields_like_the_screen_save(home: Home, screen):
    twin, rig = screen
    before = devices_of(home).find_device("hq1")
    code, out, err = run(["devices", "edit", "hq1", "--set", "host=192.0.2.99", "--set", "port=2200", "--set", "keepalive=0"],
                         home, tty=False)
    assert code == 0, err
    apply_on_screen(rig, rig.api.device_save("hq1", {"host": "192.0.2.99", "port": "2200", "keepalive": "0"}))
    after = devices_of(home).find_device("hq1")
    assert (after.host, after.port, after.keepalive) == ("192.0.2.99", 2200, 0)
    assert after.username == before.username and after.folder == before.folder  # 渡さなかった欄はそのまま
    same_result(home, twin)


def test_rename_keeps_the_saved_values_like_the_screen(home: Home, screen):
    twin, rig = screen
    code, out, err = run(["devices", "edit", "hq1", "--set", "name=hq-main"], home, tty=False)
    assert code == 0, err
    apply_on_screen(rig, rig.api.device_save("hq1", {"name": "hq-main"}))
    assert devices_of(home).find_device("hq-main") is not None and devices_of(home).find_device("hq1") is None
    same_result(home, twin)
    assert guard.load_effective(home.world.paths).device_by_name("hq-main").pending is False  # 保存した置き場所を引き継いだ（手での書き換えにならない）


def test_remove_matches_the_screen(home: Home, screen):
    twin, rig = screen
    code, out, err = run(["devices", "remove", "hq1"], home, tty=False)
    assert code == 0, err
    apply_on_screen(rig, rig.api.device_remove("hq1"))
    assert devices_of(home).find_device("hq1") is None
    same_result(home, twin)


def test_copy_matches_the_screen(home: Home, screen):
    twin, rig = screen
    code, out, err = run(["devices", "copy", "hq1", "hq2"], home, tty=False)
    assert code == 0, err
    apply_on_screen(rig, rig.api.device_duplicate("hq1", "hq2"))
    assert devices_of(home).find_device("hq2").host == devices_of(home).find_device("hq1").host
    same_result(home, twin)


def test_folder_add_rename_and_remove_match_the_screen(home: Home, screen):
    twin, rig = screen
    assert run(["devices", "folder", "add", "大阪", "梅田"], home, tty=False)[0] == 0
    apply_on_screen(rig, rig.api.folder_add("大阪", "梅田"))
    assert run(["devices", "folder", "add", "", "九州"], home, tty=False)[0] == 0  # 最上位
    apply_on_screen(rig, rig.api.folder_add("", "九州"))
    assert run(["devices", "folder", "rename", "大阪/梅田", "難波"], home, tty=False)[0] == 0
    apply_on_screen(rig, rig.api.folder_rename("大阪/梅田", "難波"))
    assert run(["devices", "folder", "remove", "九州"], home, tty=False)[0] == 0
    apply_on_screen(rig, rig.api.folder_remove("九州"))
    assert devices_of(home).folder(("大阪", "難波")) is not None and devices_of(home).folder(("九州",)) is None
    same_result(home, twin)


def test_a_device_still_used_as_a_jump_host_cannot_be_removed(home: Home):
    assert run(["devices", "edit", "osaka1", "--set", "jump_hosts=hq1"], home, typed="yes\n")[0] == 0
    before = snapshot(home)
    code, out, err = run(["devices", "remove", "hq1"], home, tty=False)
    assert code == 2 and "踏み台" in err
    assert snapshot(home) == before


def test_input_errors_are_reported_per_field_and_nothing_is_written(home: Home):
    before = snapshot(home)
    code, out, err = run(["devices", "add", "bad", "--set", "host=", "--set", "port=99999"], home, tty=False)
    assert code == 2 and "port" in err
    code, out, err = run(["devices", "add", "bad", "--set", "nope=1"], home, tty=False)
    assert code == 2 and "nope" in err
    code, out, err = run(["devices", "add", "bad", "--set", "name=other"], home, tty=False)
    assert code == 2
    code, out, err = run(["devices", "add", "bad", "--set", "noequals"], home, tty=False)
    assert code == 2
    assert snapshot(home) == before


def test_a_change_that_changes_nothing_writes_nothing(home: Home):
    before = snapshot(home)
    code, out, err = run(["devices", "edit", "hq1", "--set", "host=192.0.2.12"], home, tty=False)
    assert code == 0 and "変わりません" in out
    assert snapshot(home) == before


def test_json_output_describes_what_happened(home: Home):
    code, out, err = run(["devices", "add", "dev-y", "--set", "host=192.0.2.60", "--set", "folder=大阪", "--json"], home, tty=False)
    assert code == 0, err
    data = json.loads(out)
    assert data["added"] == ["dev-y"] and data["applied"] is True


# ---- 移動：TTY で yes ----
def test_move_needs_yes_and_matches_the_screen(home: Home, screen):
    twin, rig = screen
    code, out, err = run(["devices", "move", "hq1", "大阪"], home, typed="yes\n")
    assert code == 0, err
    apply_on_screen(rig, rig.api.device_save("hq1", {"folder": "大阪"}))
    assert devices_of(home).find_device("hq1").folder == ("大阪",)
    same_result(home, twin)
    assert last_audit(home.world, "protected_setting_changed")["actor"]["entrance"] == "cli"
    assert "hq1" in err and "東京/本社" in err and "大阪" in err  # 前と後（確認の中身）
    assert guard.load_effective(home.world.paths).device_by_name("hq1").pending is False  # 人が確かめた置き場所として保存された


@pytest.mark.parametrize("typed", ["", "y\n", "no\n", "YES\n", "yes!\n"])
def test_a_wrong_answer_leaves_the_move_undone(home: Home, typed: str):
    before = snapshot(home)
    code, out, err = run(["devices", "move", "hq1", "大阪"], home, typed=typed)
    assert code == 2 and out == ""
    assert snapshot(home) == before


def test_move_without_a_tty_is_refused_and_changes_nothing(home: Home):
    before = snapshot(home)
    code, out, err = run(["devices", "move", "hq1", "大阪"], home, typed="yes\nyes\n", tty=False, environ=ENV_YES)
    assert code == 2 and out == "" and ("TTY" in err or "端末" in err)
    assert snapshot(home) == before


def test_edit_that_changes_the_folder_is_a_move_and_needs_a_tty(home: Home):
    before = snapshot(home)
    assert run(["devices", "edit", "hq1", "--set", "folder=大阪"], home, typed="yes\n", tty=False)[0] == 2
    assert snapshot(home) == before
    assert run(["devices", "edit", "hq1", "--set", "folder=大阪"], home, typed="yes\n")[0] == 0
    assert devices_of(home).find_device("hq1").folder == ("大阪",)


def test_a_move_that_lowers_the_safety_shows_the_warning_and_the_example(home: Home):
    """大阪は自動許可がオン・東京は危険を承認しない。移すと効く値が変わる。確認の中身に、前と後と警告が出る。"""
    code, out, err = run(["devices", "move", "osaka1", "東京/支社"], home, typed="yes\n")
    assert code == 0, err
    assert "→" in err and "移る機器" in err


def test_folder_move_needs_yes_and_matches_the_screen(home: Home, screen):
    twin, rig = screen
    code, out, err = run(["devices", "folder", "move", "東京/支社", "大阪"], home, typed="yes\n")
    assert code == 0, err
    apply_on_screen(rig, rig.api.folder_move("東京/支社", "大阪"))
    assert devices_of(home).folder(("大阪", "支社")) is not None
    same_result(home, twin)
    assert last_audit(home.world, "folder_moved")["actor"]["entrance"] == "cli"
    assert last_audit(home.world, "folder_moved")["payload"] == {"old_path": "東京/支社", "new_path": "大阪/支社"}
    assert "移すフォルダ" in err


def test_folder_move_without_a_tty_or_with_a_wrong_answer_changes_nothing(home: Home):
    before = snapshot(home)
    assert run(["devices", "folder", "move", "東京/支社", "大阪"], home, typed="yes\n", tty=False, environ=ENV_YES)[0] == 2
    assert run(["devices", "folder", "move", "東京/支社", "大阪"], home, typed="nope\n")[0] == 2
    assert run(["devices", "folder", "move", "東京/支社", "大阪"], home, typed="")[0] == 2
    assert snapshot(home) == before


def test_folder_move_into_itself_or_a_same_name_is_refused(home: Home):
    before = snapshot(home)
    assert run(["devices", "folder", "move", "東京", "東京/本社"], home, typed="yes\n")[0] == 2
    assert snapshot(home) == before


# ---- フォルダの安全の設定 ----
def test_folder_settings_without_flags_only_shows(home: Home):
    before = snapshot(home)
    code, out, err = run(["devices", "folder-settings", "東京/本社"], home, tty=False)
    assert code == 0 and "使用を許可する LLM プロファイル" in out and "SSH ホストキーの自動受け入れ" in out
    code, out, err = run(["devices", "folder-settings", "東京/本社", "--json"], home, tty=False)
    assert json.loads(out)["llm_profiles"]["own"] == ["a" * 32]
    assert snapshot(home) == before


def test_folder_settings_change_needs_yes_and_matches_the_screen(home: Home, screen):
    twin, rig = screen
    code, out, err = run(["devices", "folder-settings", "東京/支社", "--must-approve", "dangerous=off", "--host-key-auto-accept", "on",
                          "--llm-profiles", "a" * 32 + "," + "b" * 32], home, typed="yes\n")
    assert code == 0, err
    apply_on_screen(rig, rig.api.protected_plan({"mode": "set", "changes": [
        {"place": "folder:東京/支社", "setting": "llm_profiles", "value": ["a" * 32, "b" * 32]},
        {"place": "folder:東京/支社", "setting": "must_approve.dangerous", "value": False},
        {"place": "folder:東京/支社", "setting": "host_key_auto_accept", "value": True}]}))
    folder = devices_of(home).folder(("東京", "支社"))
    assert folder.must_approve[model.APPROVE_DANGEROUS] is False and folder.host_key_auto_accept is True
    assert folder.llm_profiles.profile_ids == ("a" * 32, "b" * 32)
    # 画面の記録の並びと同じ内容（順は計画の作り方で決まるので、並べ替えて比べる）
    assert sorted(map(repr, audit_of(home))) == sorted(map(repr, audit_of(twin)))
    assert "承認必須" in err and "警告" in err  # 画面の確認の窓と同じ中身（警告・例）
    assert "SSH ホストキーが登録済みのものと異なっても自動で受け入れる" in err


def test_folder_settings_raising_back_to_inherit_needs_a_tty_as_well(home: Home):
    before = snapshot(home)
    assert run(["devices", "folder-settings", "大阪", "--host-key-auto-accept", "inherit"], home, typed="yes\n", tty=False)[0] == 2
    assert snapshot(home) == before
    assert run(["devices", "folder-settings", "大阪", "--host-key-auto-accept", "off"], home, typed="yes\n")[0] == 0
    assert devices_of(home).folder(("大阪",)).host_key_auto_accept is False


@pytest.mark.parametrize("flags", [["--llm-profiles", ""], ["--must-approve", "nothing=on"], ["--must-approve", "dangerous"],
                                   ["--host-key-auto-accept", "maybe"], ["--llm-profiles", "not-an-id"]])
def test_folder_settings_bad_values_are_refused(home: Home, flags: list[str]):
    before = snapshot(home)
    code, out, err = run(["devices", "folder-settings", "東京/本社", *flags], home, typed="yes\n")
    assert code == 2
    assert snapshot(home) == before


def test_folder_settings_wrong_answer_and_unknown_folder(home: Home):
    before = snapshot(home)
    assert run(["devices", "folder-settings", "東京/本社", "--host-key-auto-accept", "on"], home, typed="no\n")[0] == 2
    assert run(["devices", "folder-settings", "ない/フォルダ", "--host-key-auto-accept", "on"], home, typed="yes\n")[0] == 2
    assert snapshot(home) == before


def test_folder_settings_without_a_tty_is_refused_even_with_environment_variables(home: Home):
    before = snapshot(home)
    code, out, err = run(["devices", "folder-settings", "東京/本社", "--must-approve", "unknown=off"], home, typed="yes\n", tty=False,
                         environ=ENV_YES)
    assert code == 2 and out == ""
    assert snapshot(home) == before


# ---- 自動ログインの聞く形 ----
def test_login_prompts_without_flags_only_shows(home: Home):
    before = snapshot(home)
    code, out, err = run(["devices", "login-prompts", "osaka1"], home, tty=False)
    assert code == 0 and "user:" in out
    code, out, err = run(["devices", "login-prompts", "--folder", "東京/支社"], home, tty=False)
    assert code == 0 and "login name:" in out and "secret word:" in out
    code, out, err = run(["devices", "login-prompts", "--folder", "大阪"], home, tty=False)
    assert code == 0 and "親を引き継ぎ" in out
    assert snapshot(home) == before


def test_device_login_prompts_change_needs_yes_and_matches_the_screen(home: Home, screen):
    twin, rig = screen
    code, out, err = run(["devices", "login-prompts", "hq1", "--username", "Login:", "--password", "Passcode:"], home, typed="yes\n")
    assert code == 0, err
    apply_on_screen(rig, rig.api.device_save("hq1", {"login_username": "Login:", "login_password": "Passcode:"}))
    prompts = devices_of(home).find_device("hq1").login_prompts
    assert prompts.username == ("Login:",) and prompts.password == ("Passcode:",)
    same_result(home, twin)
    assert "自動ログインの聞く形" in err and "パスワードを送信します" in err  # 画面と同じ警告


def test_removing_a_login_prompt_also_needs_a_tty(home: Home):
    before = snapshot(home)
    assert run(["devices", "login-prompts", "osaka1", "--clear"], home, typed="yes\n", tty=False)[0] == 2
    assert snapshot(home) == before
    assert run(["devices", "login-prompts", "osaka1", "--clear"], home, typed="yes\n")[0] == 0
    assert not devices_of(home).find_device("osaka1").login_prompts


def test_folder_login_prompts_are_a_new_operation_recorded_in_the_import_shape(home: Home):
    """画面には無い操作。記録は取り込み（REQ-32）と同じ「場所・名前」の形。"""
    before = snapshot(home)
    assert run(["devices", "login-prompts", "--folder", "大阪", "--username", "id:"], home, typed="yes\n", tty=False)[0] == 2
    assert snapshot(home) == before
    code, out, err = run(["devices", "login-prompts", "--folder", "大阪", "--username", "id:", "--password", "pw:"], home, typed="yes\n")
    assert code == 0, err
    prompts = devices_of(home).folder(("大阪",)).login_prompts
    assert prompts.username == ("id:",) and prompts.password == ("pw:",)
    records = [e["payload"] for e in audit_entries(home.world) if e["kind"] == "protected_setting_changed"
               and e["payload"]["setting"].startswith("login_prompts.")]
    assert {(r["place"], r["setting"], tuple(r["after"])) for r in records[-2:]} == {
        ("folder:大阪", "login_prompts.username", ("id:",)), ("folder:大阪", "login_prompts.password", ("pw:",))}
    assert all(e["actor"]["entrance"] == "cli" for e in audit_entries(home.world)[-2:])
    # 親を引き継ぐ形に戻す
    assert run(["devices", "login-prompts", "--folder", "大阪", "--clear"], home, typed="yes\n")[0] == 0
    assert devices_of(home).folder(("大阪",)).login_prompts is None
    last = [e["payload"] for e in audit_entries(home.world) if e["kind"] == "protected_setting_changed"][-1]
    assert last["after"] == "inherit"


BROAD = "(?i)passw(or)?d:"


def effective_prompts(home: Home, device_name: str) -> model.LoginPrompts:
    devices = devices_of(home)
    return devices.effective_login_prompts(devices.find_device(device_name))


def parent_and_child_prompts(home: Home) -> None:
    """東京に広いパスワードの形、東京/本社に自分の形 Secret: を置く（hq1・core1 は本社の下）。"""
    assert run(["devices", "login-prompts", "--folder", "東京", "--password", BROAD], home, typed="yes\n")[0] == 0
    assert run(["devices", "login-prompts", "--folder", "東京/本社", "--password", "Secret:"], home, typed="yes\n")[0] == 0
    assert effective_prompts(home, "hq1").password == ("Secret:",)


def test_clearing_a_folder_prompt_shows_the_inherited_form_that_starts_to_apply(home: Home):
    """親（東京）の広い形が、本社を「引き継ぐ」に戻すと効き始める。確認は、前後を効く形で出す（「（なし）」ではない）。"""
    parent_and_child_prompts(home)
    code, out, err = run(["devices", "login-prompts", "--folder", "東京/本社", "--clear"], home, typed="yes\n")
    assert code == 0, err
    assert f"パスワードの形：Secret:（このフォルダの形） → {BROAD}（東京 から引き継ぐ形）" in err
    assert "（なし）" not in err.split("パスワードの形")[1]
    assert "効く形が変わる機器：" in err and "hq1" in err and "core1" in err
    assert effective_prompts(home, "hq1").password == (BROAD,)  # 書いたあとに効く形は、確認で見せたとおり
    assert effective_prompts(home, "core1").password == (BROAD,)
    assert devices_of(home).folder(("東京", "本社")).login_prompts is None


def test_setting_only_one_part_on_an_inheriting_folder_shows_that_the_inherited_other_part_stops(home: Home):
    """親を引き継いでいる本社に --username だけを渡すと、親のパスワードの形は効かなくなる。確認にそれが出る。"""
    assert run(["devices", "login-prompts", "--folder", "東京", "--password", BROAD], home, typed="yes\n")[0] == 0
    assert effective_prompts(home, "hq1").password == (BROAD,)
    code, out, err = run(["devices", "login-prompts", "--folder", "東京/本社", "--username", "login:"], home, typed="yes\n")
    assert code == 0, err
    assert f"パスワードの形：{BROAD}（東京 から引き継ぐ形） → （なし）（このフォルダの形）" in err
    assert "ユーザー名の形：（なし）（東京 から引き継ぐ形） → login:（このフォルダの形）" in err
    assert "hq1" in err
    assert effective_prompts(home, "hq1").password == () and effective_prompts(home, "hq1").username == ("login:",)  # 確認で見せたとおり


def test_a_wrong_answer_leaves_the_folder_prompts_as_they_were(home: Home):
    parent_and_child_prompts(home)
    before = snapshot(home)
    code, out, err = run(["devices", "login-prompts", "--folder", "東京/本社", "--clear"], home, typed="no\n")
    assert code == 2 and snapshot(home) == before
    assert BROAD in err  # 見せた中身は同じ


def test_a_folder_prompt_that_changes_no_effective_form_shows_no_devices(home: Home):
    """自分の形を、親から引き継ぐ形と同じものにしても、効く形は変わらない（影響する機器は出ない）。"""
    assert run(["devices", "login-prompts", "--folder", "東京", "--password", BROAD], home, typed="yes\n")[0] == 0
    code, out, err = run(["devices", "login-prompts", "--folder", "東京/本社", "--password", BROAD], home, typed="yes\n")
    assert code == 0, err
    assert "効く形が変わる機器" not in err
    assert effective_prompts(home, "hq1").password == (BROAD,)


def test_a_folder_prompt_that_matches_every_line_is_refused(home: Home):
    before = snapshot(home)
    code, out, err = run(["devices", "login-prompts", "--folder", "大阪", "--username", ".*"], home, typed="yes\n")
    assert code == 2
    assert snapshot(home) == before


def test_login_prompts_needs_exactly_one_target_and_no_clear_with_patterns(home: Home):
    before = snapshot(home)
    assert run(["devices", "login-prompts"], home, tty=False)[0] == 2
    assert run(["devices", "login-prompts", "hq1", "--folder", "大阪"], home, tty=False)[0] == 2
    assert run(["devices", "login-prompts", "hq1", "--clear", "--username", "x:"], home, typed="yes\n")[0] == 2
    assert snapshot(home) == before


def test_adding_or_copying_a_device_with_login_prompts_needs_a_tty(home: Home):
    before = snapshot(home)
    code, out, err = run(["devices", "add", "dev-p", "--set", "host=192.0.2.70", "--set", "folder=大阪", "--set", "login_username=user:"],
                         home, typed="yes\n", tty=False)
    assert code == 2 and snapshot(home) == before
    code, out, err = run(["devices", "copy", "osaka1", "osaka2"], home, typed="yes\n", tty=False)  # osaka1 は聞く形を持つ
    assert code == 2 and snapshot(home) == before
    assert run(["devices", "copy", "osaka1", "osaka2"], home, typed="no\n")[0] == 2
    assert snapshot(home) == before
    assert run(["devices", "copy", "osaka1", "osaka2"], home, typed="yes\n")[0] == 0
    assert devices_of(home).find_device("osaka2").login_prompts.username == ("user:",)
    code, out, err = run(["devices", "add", "dev-p", "--set", "host=192.0.2.70", "--set", "folder=大阪", "--set", "login_username=user:"],
                         home, typed="yes\n")
    assert code == 0, err
    assert devices_of(home).find_device("dev-p").login_prompts.username == ("user:",)


# ---- 守り ----
def test_the_comfortable_edits_do_not_ask_for_a_tty_but_every_safety_edit_does(home: Home):
    """TTY を要さないのは、効いている安全の値を変えない直しだけ。要る直しは、TTY でなければ何も書かない。"""
    for argv in (["devices", "move", "hq1", "大阪"], ["devices", "folder", "move", "東京/支社", "大阪"],
                 ["devices", "folder-settings", "大阪", "--host-key-auto-accept", "off"],
                 ["devices", "login-prompts", "hq1", "--username", "x:"], ["devices", "copy", "osaka1", "osaka9"]):
        before = snapshot(home)
        code, out, err = run(argv, home, typed="yes\n", tty=False, environ=ENV_YES)
        assert code == 2 and out == "", argv
        assert snapshot(home) == before, argv


def test_no_option_can_skip_the_confirmation(home: Home):
    for flag in ("--yes", "-y", "--force", "--confirm", "--token", "--no-confirm"):
        code, out, err = run(["devices", "move", "hq1", "大阪", flag], home, typed="yes\n")
        assert code == 2, flag
        assert devices_of(home).find_device("hq1").folder == ("東京", "本社"), flag


def test_modes_two_and_three_refuse_every_writing_command(home: Home, tmp_path: Path):
    from commandpilot.settings.config import STORAGE_MEMORY, save_storage

    save_storage(home.world.config_file, STORAGE_MEMORY, "")
    for argv in (["devices", "add", "z", "--set", "host=192.0.2.9"], ["devices", "remove", "hq1"], ["devices", "folder", "add", "", "新"],
                 ["devices", "move", "hq1", "大阪"], ["devices", "folder-settings", "大阪", "--host-key-auto-accept", "off"]):
        code, out, err = run(argv, home, typed="yes\n")
        assert code == 2 and "画面で操作してください" in err, argv
