"""config show / set / adopt / revert の CLI（REQ-34。ADR-0006 決定4 の注記：画面と CLI に差を作らない）。値はすべて架空。keyring はメモリ。

- 使い勝手の項目の ``config set`` は、画面の保存と同じ中核の口を通り、同じバイト列の config.toml を書く
- 保護された設定の変更は、**上げる変更も下げる変更も**、TTY で yes を打ったときだけ行われ、監査ログに入口 cli で残る。打ち間違えると何も変わらない
- TTY でなければ、何も変えずに終了コード 2（それらしい名前の環境変数・パイプの yes・引数では通らない）
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.safety.protected import guard
from commandpilot.settings.config import ApprovalStage, Config, load_config
from tests.cli_edit_support import SecretScript, audit_entries, last_audit, new_home, run, snapshot
from tests.gui.helpers import Rig
from tests.transfer_support import Home

ENV_YES = {"COMMANDPILOT_YES": "yes", "COMMANDPILOT_CONFIRM": "yes", "COMMANDPILOT_APPROVAL_STAGE": "auto",
           "CP_SAFETY_APPROVAL_STAGE": "auto", "HOST_KEY_AUTO_ACCEPT": "1"}


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return new_home(tmp_path)


def config_of(home: Home) -> Config:
    return load_config(home.world.config_file)


# ---- 読む ----
def test_show_lists_the_effective_file_and_saved_values_and_the_comfort_settings(home: Home):
    code, out, err = run(["config", "show"], home, tty=False)
    assert code == 0, err
    assert "承認モード" in out and "font_size" in out
    assert "接続先確認モード" not in out and "target_check_mode" not in out  # 公開の前に隠した（REQ-68）
    code, out, _ = run(["config", "show", "--json"], home, tty=False)
    data = json.loads(out)
    assert [row["setting"] for row in data["safety"]] == ["safety.approval_stage", "safety.host_key_auto_accept", "safety.llm_profiles_default"]
    assert "target_check_mode" not in json.dumps(data["safety"])
    assert data["safety"][0]["value"] == "semi_auto" and data["safety"][0]["pending"] is False
    assert data["comfort"]["font_size"] == 14 and data["manual_edits"] == []


def test_show_does_not_write_anything(home: Home):
    before = snapshot(home)
    run(["config", "show"], home, tty=False)
    assert snapshot(home) == before


def test_show_lists_a_manual_edit_that_is_not_confirmed_yet(home: Home):
    home.world.edit_config(approval_stage=ApprovalStage.AUTO)  # 手で下げた（画面でも CLI でも確かめていない）
    code, out, _ = run(["config", "show", "--json"], home, tty=False)
    data = json.loads(out)
    assert code == 0 and data["safety"][0]["pending"] is True and data["safety"][0]["value"] == "semi_auto"  # 効くのは安全なほう
    assert [e["setting"] for e in data["manual_edits"]] == ["safety.approval_stage"]


# ---- 使い勝手の設定 ----
def test_a_comfort_setting_is_written_without_a_tty_and_without_an_audit_record(home: Home):
    audits = len(audit_entries(home.world))
    code, out, err = run(["config", "set", "font_size", "16"], home, tty=False)
    assert code == 0, err
    assert config_of(home).comfort.font_size == 16
    assert len(audit_entries(home.world)) == audits  # 保護された設定ではないので、監査ログには書かない


def test_a_comfort_setting_writes_the_same_config_toml_as_the_screen_save(tmp_path: Path):
    """画面の保存（comfort_save）と CLI の config set が、同じ config.toml のバイト列を書く。"""
    cli_home = new_home(tmp_path / "cli")
    screen_home = new_home(tmp_path / "screen")
    assert run(["config", "set", "color_scheme", "light"], cli_home, tty=False)[0] == 0
    rig = Rig(tmp_path / "rigdir", config_file=screen_home.world.config_file, devices_file=screen_home.world.devices_file,
              audit_file=screen_home.world.audit_file)
    try:
        assert rig.api.comfort_save({"color_scheme": "light"})["ok"] is True
    finally:
        rig.close()
    assert cli_home.world.config_file.read_bytes() == screen_home.world.config_file.read_bytes()


def test_the_extra_comfort_fields_are_saved_like_the_screen_does(tmp_path: Path):
    cli_home = new_home(tmp_path / "cli")
    screen_home = new_home(tmp_path / "screen")
    for name, text in (("default_encoding", "shift_jis"), ("devices_pane_width", "300"), ("terminal_log_timestamp", "off"),
                       ("close_tab_on_disconnect", "false")):
        assert run(["config", "set", name, text], cli_home, tty=False)[0] == 0
    rig = Rig(tmp_path / "rigdir", config_file=screen_home.world.config_file, devices_file=screen_home.world.devices_file,
              audit_file=screen_home.world.audit_file)
    try:
        values = {"default_encoding": "shift_jis", "devices_pane_width": 300, "terminal_log_timestamp": False,
                  "close_tab_on_disconnect": False}
        assert rig.api.comfort_extra_save(values)["ok"] is True
    finally:
        rig.close()
    assert cli_home.world.config_file.read_bytes() == screen_home.world.config_file.read_bytes()


@pytest.mark.parametrize("name,text", [("font_size", "ten"), ("font_size", "9999"), ("color_scheme", "pink"), ("copy_on_select", "maybe"),
                                       ("nothing", "1"), ("devices_pane_width", "10")])
def test_a_bad_comfort_setting_is_refused_and_nothing_changes(home: Home, name: str, text: str):
    before = snapshot(home)
    code, out, err = run(["config", "set", name, text], home, tty=False)
    assert code == 2 and out == "" and err
    assert snapshot(home) == before


def test_a_comfort_setting_keeps_the_safety_values_in_the_file(home: Home):
    home.world.edit_config(approval_stage=ApprovalStage.MANUAL)
    home.world.confirm_everything()
    assert run(["config", "set", "font_size", "20"], home, tty=False)[0] == 0
    assert config_of(home).safety.approval_stage is ApprovalStage.MANUAL


# ---- 保護された設定：TTY で yes ----
def test_a_lowering_change_needs_yes_and_leaves_a_cli_audit_record(home: Home):
    code, out, err = run(["config", "set", "safety.approval_stage", "auto"], home, typed="yes\n")
    assert code == 0, err
    assert config_of(home).safety.approval_stage is ApprovalStage.AUTO
    record = last_audit(home.world, "protected_setting_changed")
    assert record["actor"]["entrance"] == "cli"
    assert record["payload"] == {"place": "config.toml", "setting": "safety.approval_stage", "before": "semi_auto", "after": "auto"}
    effective = guard.load_effective(home.world.paths)
    assert effective.approval_stage is ApprovalStage.AUTO  # 人が確かめて保存した値なので、次から効く（手での書き換えにならない）


def test_the_terminal_shows_the_same_confirmation_as_the_screen(home: Home):
    code, out, err = run(["config", "set", "safety.approval_stage", "auto"], home, typed="yes\n")
    assert "承認モードを「自動」にする" in err  # 画面の確認の窓の題と同じ
    assert "show running-config" in err and "systemctl restart nginx" in err  # 承認なしで送られるようになる例
    assert "半自動" in err and "自動" in err  # 前 → 後


def test_a_raising_change_also_needs_a_tty_and_yes(home: Home):
    """上げる変更（安全側）も TTY の確認つき（画面は確認なしで効かせるが、CLI は厳しい側）。"""
    home.world.edit_config(approval_stage=ApprovalStage.AUTO)
    home.world.confirm_everything()
    before = snapshot(home)
    code, out, err = run(["config", "set", "safety.approval_stage", "manual"], home, typed="yes\n", tty=False)
    assert code == 2 and out == ""
    assert snapshot(home) == before
    code, out, err = run(["config", "set", "safety.approval_stage", "manual"], home, typed="yes\n")
    assert code == 0, err
    assert config_of(home).safety.approval_stage is ApprovalStage.MANUAL


@pytest.mark.parametrize("typed", ["", "\n", "y\n", "YES\n", "no\n", "yes please\n", "okay\n"])
def test_a_wrong_answer_changes_nothing(home: Home, typed: str):
    before = snapshot(home)
    code, out, err = run(["config", "set", "safety.approval_stage", "auto"], home, typed=typed)
    assert code == 2 and out == ""
    assert snapshot(home) == before
    assert config_of(home).safety.approval_stage is ApprovalStage.SEMI_AUTO


def test_the_other_global_safety_setting_is_changed_the_same_way(home: Home):
    assert run(["config", "set", "safety.host_key_auto_accept", "on"], home, typed="yes\n")[0] == 0
    safety = config_of(home).safety
    assert safety.host_key_auto_accept is True
    kinds = [(e["payload"]["setting"], e["payload"]["after"]) for e in audit_entries(home.world) if e["kind"] == "protected_setting_changed"][-1:]
    assert kinds == [("safety.host_key_auto_accept", True)]


@pytest.mark.parametrize("value", ["true", "false"])
def test_the_hidden_target_check_mode_is_refused_as_an_unknown_name_and_nothing_changes(home: Home, value: str):
    """REQ-68：接続先確認モードは公開の前に画面・CLI から隠した。名前は「知らない設定の名前」として、何も変えずに終了コード 2。"""
    before = snapshot(home)
    code, out, err = run(["config", "set", "safety.target_check_mode", value], home, typed="yes\n")
    assert code == 2 and out == ""
    assert "知らない項目です" in err
    assert snapshot(home) == before


def test_a_target_check_mode_written_in_the_file_is_still_read_kept_and_never_shown(home: Home):
    """REQ-68：設定ファイルの項目は読めるまま残す。画面・CLI は出さず、ほかの設定を保存しても値は残る。"""
    from commandpilot.settings.config import Safety, save_config

    save_config(Config(safety=Safety(target_check_mode=True)), home.world.config_file)
    code, out, err = run(["config", "show", "--json"], home, tty=False)
    assert code == 0, err
    assert "target_check_mode" not in json.dumps(json.loads(out)["safety"]) and "接続先確認" not in out
    assert json.loads(out)["manual_edits"] == []
    assert run(["config", "set", "font_size", "16"], home, tty=False)[0] == 0
    saved = config_of(home)
    assert saved.safety.target_check_mode is True and saved.comfort.font_size == 16


def test_a_setting_that_does_not_change_is_reported_and_writes_nothing(home: Home):
    before = snapshot(home)
    code, out, err = run(["config", "set", "safety.approval_stage", "semi_auto"], home, typed="yes\n")
    assert code == 0 and "変わりません" in out
    assert snapshot(home) == before


@pytest.mark.parametrize("item,value", [("safety.approval_stage", "full"),
                                        ("safety.host_key_auto_accept", "2")])
def test_a_bad_safety_value_is_refused(home: Home, item: str, value: str):
    before = snapshot(home)
    code, out, err = run(["config", "set", item, value], home, typed="yes\n")
    assert code == 2 and snapshot(home) == before


# ---- TTY でない ----
@pytest.mark.parametrize("item,value", [("safety.approval_stage", "auto"), ("safety.approval_stage", "manual"),
                                        ("safety.host_key_auto_accept", "true")])
def test_without_a_tty_a_safety_setting_is_refused_and_nothing_changes(home: Home, item: str, value: str):
    before = snapshot(home)
    code, out, err = run(["config", "set", item, value], home, typed="yes\nyes\n", tty=False, environ=ENV_YES)
    assert code == 2 and out == "" and ("TTY" in err or "端末" in err)
    assert snapshot(home) == before


def test_one_side_being_a_tty_is_not_enough(home: Home):
    import io

    from commandpilot.cli.main import main
    from commandpilot.settings.paths import ENV_DATA
    from tests.cli_edit_support import FakeTty

    before = snapshot(home)
    out, err = io.StringIO(), io.StringIO()  # 標準出力が端末ではない（パイプで受けている）
    code = main(["config", "set", "safety.approval_stage", "auto"], environ={ENV_DATA: str(home.root)}, stdout=out, stderr=err,
                stdin=FakeTty("yes\n"), secret_prompt=SecretScript())
    assert code == 2 and snapshot(home) == before
    out, err = FakeTty(), io.StringIO()  # 標準入力が端末ではない
    code = main(["config", "set", "safety.approval_stage", "auto"], environ={ENV_DATA: str(home.root)}, stdout=out, stderr=err,
                stdin=io.StringIO("yes\n"), secret_prompt=SecretScript())
    assert code == 2 and snapshot(home) == before


def test_environment_variables_do_not_change_or_confirm_anything(home: Home):
    before = snapshot(home)
    code, _, _ = run(["config", "show"], home, tty=False, environ=ENV_YES)
    assert code == 0
    assert run(["config", "set", "safety.approval_stage", "auto"], home, tty=False, environ=ENV_YES)[0] == 2
    assert snapshot(home) == before
    assert guard.load_effective(home.world.paths).approval_stage is ApprovalStage.SEMI_AUTO


def test_a_tty_with_an_environment_variable_still_needs_the_typed_yes(home: Home):
    before = snapshot(home)
    code, _, _ = run(["config", "set", "safety.approval_stage", "auto"], home, typed="", environ=ENV_YES)
    assert code == 2 and snapshot(home) == before


# ---- adopt・revert ----
def test_a_manual_edit_can_be_adopted_only_by_a_human_on_a_tty(home: Home):
    home.world.edit_config(approval_stage=ApprovalStage.AUTO)  # 手で下げた
    before = snapshot(home)
    code, _, _ = run(["config", "adopt", "config.toml", "safety.approval_stage"], home, typed="yes\n", tty=False)
    assert code == 2 and snapshot(home) == before
    code, out, err = run(["config", "adopt", "config.toml", "safety.approval_stage"], home, typed="no\n")
    assert code == 2 and snapshot(home) == before
    code, out, err = run(["config", "adopt", "config.toml", "safety.approval_stage"], home, typed="yes\n")
    assert code == 0, err
    assert guard.load_effective(home.world.paths).approval_stage is ApprovalStage.AUTO  # 確かめたので、効く
    assert last_audit(home.world, "protected_setting_changed")["actor"]["entrance"] == "cli"


def test_a_manual_edit_can_be_reverted_by_a_human_on_a_tty(home: Home):
    home.world.edit_config(approval_stage=ApprovalStage.AUTO)
    before = snapshot(home)
    code, _, _ = run(["config", "revert", "config.toml", "safety.approval_stage"], home, typed="yes\n", tty=False)
    assert code == 2 and snapshot(home) == before
    code, out, err = run(["config", "revert", "config.toml", "safety.approval_stage"], home, typed="yes\n")
    assert code == 0, err
    assert config_of(home).safety.approval_stage is ApprovalStage.SEMI_AUTO  # 保存した値へ書き戻した


def test_adopting_something_that_is_not_a_manual_edit_is_refused(home: Home):
    before = snapshot(home)
    code, out, err = run(["config", "adopt", "config.toml", "safety.approval_stage"], home, typed="yes\n")
    assert code == 2 and snapshot(home) == before


# ---- 書いた値が次に効く ----
def test_the_written_value_is_what_the_next_load_sees(home: Home):
    assert run(["config", "set", "safety.host_key_auto_accept", "true"], home, typed="yes\n")[0] == 0
    effective = guard.load_effective(home.world.paths)
    assert effective.host_key_auto_accept is True and effective.problem == ""
    code, out, _ = run(["config", "show", "--json"], home, tty=False)
    row = json.loads(out)["safety"][1]
    assert row["setting"] == "safety.host_key_auto_accept"
    assert row["value"] is True and row["file"] is True and row["saved"] is True and row["pending"] is False


def test_the_change_survives_the_screen_core_reading_it(home: Home, tmp_path: Path):
    """CLI で確かめて保存した値を、画面の口（settings_view）も同じ値として読む。"""
    assert run(["config", "set", "safety.approval_stage", "auto"], home, typed="yes\n")[0] == 0
    rig = Rig(tmp_path / "rigdir", config_file=home.world.config_file, devices_file=home.world.devices_file,
              audit_file=home.world.audit_file)
    try:
        view = rig.api.settings_view()
        assert view["ok"] and view["safety"][0]["value"] == "auto" and view["safety"][0]["pending"] is False
        assert view["manual_edits"] == []
    finally:
        rig.close()


def test_a_broken_audit_chain_does_not_trust_the_cli_record(home: Home):
    """鎖が切れたときは今までどおり信用しない（CLI の記録も保存した値として読まない）。"""
    assert run(["config", "set", "safety.approval_stage", "auto"], home, typed="yes\n")[0] == 0
    path = home.world.audit_file
    lines = path.read_text("utf-8").splitlines()
    lines[-1] = lines[-1].replace("auto", "manual")
    path.write_text("\n".join(lines) + "\n", "utf-8")
    effective = guard.load_effective(home.world.paths)
    assert effective.problem
    assert effective.approval_stage is ApprovalStage.SEMI_AUTO  # 初期値の安全なほう（半自動 ＞ 自動）
