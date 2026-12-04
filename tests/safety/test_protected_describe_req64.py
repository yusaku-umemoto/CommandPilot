"""REQ-64：保護された設定の確認の文は、画面（確認ダイアログ）と CLI の TTY の確認で同じ。値はすべて架空。

画面の口（``Api.protected_plan``）が返す確認の中身と、CLI が端末に出す確認の文を、同じ設定の変更で比べる。
文の中身（新しい言葉）は ``safety/protected/describe.py`` の1か所にあり、画面も CLI もそれを読む。
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from commandpilot.cli import devices_edit_cmd
from commandpilot.cli.confirm_tty import Terminal
from commandpilot.cli.render_config import render_confirm_view
from commandpilot.safety.gate.port import StandingOffer
from commandpilot.safety.protected import describe, operations, values
from commandpilot.settings.config import Config, Safety
from commandpilot.settings.devices.model import AlwaysApprove
from commandpilot.settings.paths import ENV_DATA, resolve_locations
from tests.cli_edit_support import FakeTty, new_home, run
from tests.gui.helpers import Rig
from tests.protected_support import ID_A, World

PROFILE_B = {"id": "default", "name": "既定", "api_format": "chat-completions", "model": ""}
PROFILE_A = {"id": ID_A, "name": "本番用", "api_format": "chat-completions", "model": "m1"}


def _screen_confirm(tmp_path: Path, request: dict, config: Config | None = None) -> dict:
    world = World(tmp_path)
    world.write_devices()
    world.write_config(config or Config())
    world.confirm_everything()
    profiles = tmp_path / "settings" / "llm-profiles.json"
    profiles.write_text(json.dumps({"schema_version": 1, "active": "default", "profiles": [PROFILE_B, PROFILE_A]}), "utf-8")
    rig = Rig(tmp_path, devices_file=world.devices_file, profiles_file=profiles)
    try:
        result = rig.api.protected_plan(request)
    finally:
        rig.close()
    assert result.get("confirm") is True, result
    return result


def _texts(confirm: dict) -> list[str]:
    found: list[str] = []
    for lowering in confirm["lowerings"]:
        found += [lowering["title"], lowering["warning"], *lowering["notes"], *lowering["examples"]]
    for item in confirm["items"]:
        found += [item["label"], item["before_text"], item["after_text"]]
    return [text for text in found if text]


@pytest.mark.parametrize(
    "argv, request_",
    [
        (["config", "set", "safety.approval_stage", "auto"], {"mode": "set", "changes": [{"place": "config.toml", "setting": "safety.approval_stage", "value": "auto"}]}),
        (["config", "set", "safety.host_key_auto_accept", "true"], {"mode": "set", "changes": [{"place": "config.toml", "setting": "safety.host_key_auto_accept", "value": True}]}),
    ],
)
def test_the_terminal_confirmation_has_the_same_sentences_as_the_screen_dialog(tmp_path: Path, argv: list[str], request_: dict):
    confirm = _screen_confirm(tmp_path / "gui", request_)
    texts = _texts(confirm)
    assert texts
    home = new_home(tmp_path / "cli")
    code, out, err = run(argv, home, typed="no\n")  # 確認の画面まで見て、yes と打たずに止める
    assert code != 0  # yes と打っていないので、何も変えずに終わる
    for text in texts:
        assert text in err, text
    assert err.startswith(render_confirm_view({**confirm, "lowerings": [{**item, "devices": "", "folders": ""} for item in confirm["lowerings"]]}).split("\n\n")[0])  # 前 → 後の見出しは同じ組み立て


def test_the_ai_shell_warning_text_is_one_definition_shared_by_the_screen_and_the_terminal(tmp_path: Path):
    request_ = {"mode": "set", "changes": [{"place": values.folder_place(("東京",)), "setting": "ai_shell_inherit_env", "value": True}]}
    confirm = _screen_confirm(tmp_path / "gui", request_)
    assert describe.AI_SHELL_WARNING in confirm["lowerings"][0]["warning"]
    assert describe.AI_SHELL_WARNING in render_confirm_view(confirm)


def test_the_hidden_target_check_mode_is_refused_the_same_way_on_the_screen_and_in_the_terminal(tmp_path: Path):
    """REQ-68：接続先確認モードは公開の前に画面・CLI から隠した。画面の口と CLI の両方が、確認の文を作らず「知らない設定の名前」で断る。"""
    on = Config(safety=Safety(target_check_mode=True))
    request_ = {"mode": "set", "changes": [{"place": "config.toml", "setting": "safety.target_check_mode", "value": False}]}
    home = new_home(tmp_path / "cli")
    home.world.write_config(on)
    home.world.confirm_everything()
    world = World(tmp_path / "gui")
    world.write_devices()
    world.write_config(on)
    world.confirm_everything()
    rig = Rig(tmp_path / "gui", devices_file=world.devices_file)
    try:
        result = rig.api.protected_plan(request_)
    finally:
        rig.close()
    assert result["ok"] is False and "知らない設定の名前" in result["message"] and "confirm" not in result
    code, out, err = run(["config", "set", "safety.target_check_mode", "false"], home, typed="yes\n")
    assert code == 2 and "知らない項目です" in err


def test_adding_to_the_allow_list_shows_the_same_sentences_on_the_screen_and_in_the_terminal(tmp_path: Path):
    """許可リストへの追加。画面の確認の中身（operations.protected_confirm_view。画面の口 ai_always_plan が返す）と、CLI の保存の関数が端末に出す文を比べる。"""
    offer = StandingOffer("東京/本社", ("東京", "本社"), ("systemctl", "status", "nginx", "-l"))
    home = new_home(tmp_path / "cli")
    plan = operations.plan_always_add(home.world.paths, offer.folder, AlwaysApprove.from_boundary(offer.words, 2))
    texts = _texts(operations.protected_confirm_view(plan))
    assert any("許可リスト" in text for text in texts)
    err = io.StringIO()
    term = Terminal(FakeTty("no\n"), FakeTty(), err)
    locations = resolve_locations(environ={ENV_DATA: str(home.root)})
    save = devices_edit_cmd.make_always_saver(locations, term, err)
    assert save(offer, 2) is False  # yes と打っていないので、何も書かない
    for text in texts:
        assert text in err.getvalue(), text


def test_the_setting_names_use_the_new_terms():
    assert describe.setting_label("safety.approval_stage") == "承認モード"
    assert describe.STAGE_LABELS["manual"] and "承認" in describe.STAGE_LABELS["manual"]
    for old in ("承認の段階", "必ず承認", "常に承認", "ホスト鍵"):
        for setting in ("safety.approval_stage", "safety.target_check_mode", "safety.host_key_auto_accept"):
            assert old not in describe.setting_label(setting)
