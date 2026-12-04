"""REQ-70：画面の口の確かめ。初めての起動で、フォルダを作ってから機器を保存できる・OS の名前・フォント名の一覧・全体の既定の LLM プロファイル・
AI の欄の案内（フォルダの名前つき）。値はすべて架空。窓を開くテストは ``ui`` の印（tests/gui/test_window_ui_req70.py）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.gui.bridge import platform_name
from commandpilot.settings.config import Config, load_config
from commandpilot.settings.devices.store import load_devices
from commandpilot.settings.llm_permission import PERMISSION_ALL
from tests.gui.ai_support import make_ai_rig
from tests.gui.helpers import Rig
from tests.protected_support import ID_A, World

DEVICE = {"name": "sw-first", "host": "192.0.2.10", "kind": "ssh", "port": "22", "username": "admin", "encoding": "utf-8",
          "hostname": "", "folder": ""}


@pytest.fixture
def rigs(tmp_path: Path):
    made: list[Rig] = []

    def build(**options) -> Rig:
        r = Rig(tmp_path, devices_file=tmp_path / "settings" / "devices.json", **options)
        made.append(r)
        return r

    yield build
    for r in made:
        r.close()


# ---- 初めての起動：フォルダを作ってから機器を保存できる ----


def test_a_first_launch_has_no_folder_and_nothing_is_created_by_itself(tmp_path: Path, rigs):
    r = rigs()
    detail = r.api.device_detail("")
    assert detail["ok"] is True and detail["folders"] == [] and detail["new"] is True
    assert not (tmp_path / "settings" / "devices.json").exists()  # 勝手にフォルダを作らない（ファイルも作らない）
    assert r.api.app_info()["ok"] is True
    assert not (tmp_path / "settings" / "devices.json").exists()


def test_without_a_folder_the_device_cannot_be_saved_and_says_so(tmp_path: Path, rigs):
    r = rigs()
    refused = r.api.device_save(None, dict(DEVICE))
    assert refused["ok"] is False and "folder" in refused["errors"] and "空" in refused["errors"]["folder"]
    assert not (tmp_path / "settings" / "devices.json").exists() or load_devices(tmp_path / "settings" / "devices.json").devices == []


def test_a_folder_made_in_the_device_window_lets_the_first_device_be_saved(tmp_path: Path, rigs):
    r = rigs()
    made = r.api.folder_add("", "機器")  # 機器の窓の［フォルダを作成］が呼ぶ口（今のフォルダの追加と同じ）
    assert made["ok"] is True and made["applied"] is True
    assert r.api.device_detail("")["folders"] == ["機器"]  # 窓が選べるフォルダを読み直す
    saved = r.api.device_save(None, {**DEVICE, "folder": "機器"})
    assert saved["ok"] is True and saved["applied"] is True and saved["added"] == ["sw-first"]
    devices = load_devices(tmp_path / "settings" / "devices.json")
    assert [(d.name, d.folder) for d in devices.devices] == [("sw-first", ("機器",))]
    folder = devices.folder(("機器",))  # すべて親フォルダから継承（いちばん上なので、全体の既定）
    assert folder.llm_profiles.mode == "inherit" and set(folder.must_approve.values()) == {"inherit"}
    assert folder.host_key_auto_accept == "inherit"
    # 全体の既定のまま：許可しない
    assert r.api.device_detail("sw-first")["safety"]["llm_profiles"] == []
    assert r.api.device_detail("sw-first")["safety"]["llm_source_label"] == "全体の既定（許可しない）"


def test_a_bad_folder_name_is_refused_with_a_reason_and_makes_nothing(tmp_path: Path, rigs):
    r = rigs()
    for bad in ("", "   ", "a/b"):
        result = r.api.folder_add("", bad)
        assert result["ok"] is False and result["message"]
    assert r.api.device_detail("")["folders"] == []


# ---- OS の名前（⌘ と Ctrl の出し分け）----


@pytest.mark.parametrize(("platform", "name"), [("darwin", "mac"), ("win32", "windows"), ("cygwin", "windows"), ("linux", "other")])
def test_the_platform_name_is_mac_windows_or_other(platform: str, name: str):
    assert platform_name(platform) == name


def test_the_startup_info_carries_the_platform_name(rigs):
    assert rigs(platform="darwin").api.app_info()["platform"] == "mac"
    assert rigs(platform="win32").api.app_info()["platform"] == "windows"
    assert rigs().api.app_info()["platform"] in ("mac", "windows", "other")


# ---- フォント名の一覧 ----


def test_the_font_list_is_collected_on_the_first_settings_view_only_and_remembered(rigs):
    calls: list[int] = []

    def lister() -> list[str]:
        calls.append(1)
        return ["Menlo", "Monaco"]

    r = rigs(font_lister=lister)
    r.api.app_info()
    assert calls == []  # 起動の情報では集めない（起動が遅くならない）
    assert r.api.settings_view()["font_choices"] == ["Menlo", "Monaco"]
    assert r.api.settings_view()["font_choices"] == ["Menlo", "Monaco"] and len(calls) == 1


def test_when_the_fonts_cannot_be_collected_the_default_candidates_are_shown(rigs):
    def broken() -> list[str]:
        raise RuntimeError("no fonts")

    r = rigs(font_lister=broken)
    view = r.api.settings_view()
    assert view["font_choices"] and view["font_choices"] == view["display"]["default_fonts"]


def test_a_typed_font_name_that_is_not_in_the_list_can_be_saved(rigs):
    r = rigs(font_lister=lambda: ["Menlo"])
    saved = r.api.comfort_save({"font_family": "Terminus"})
    assert saved["ok"] is True and saved["display"]["font_family"] == "Terminus"
    assert r.api.settings_view()["display"]["font_family"] == "Terminus"
    assert r.api.comfort_save({"font_family": ""})["display"]["font_family"] == ""  # 「OS の既定（空欄）」


# ---- 全体の既定の LLM プロファイル ----


@pytest.fixture
def world(tmp_path: Path) -> World:
    w = World(tmp_path)
    w.write_devices()
    w.write_config(Config())
    w.confirm_everything()
    return w


def test_the_settings_view_has_the_default_row_and_the_profiles_to_choose_from(tmp_path: Path, world: World):
    profiles = tmp_path / "settings" / "llm-profiles.json"
    profiles.write_text(json.dumps({"schema_version": 1, "active": "default", "profiles": [
        {"id": "default", "name": "既定", "api_format": "chat-completions", "model": ""},
        {"id": ID_A, "name": "本番用", "api_format": "chat-completions", "model": "m1"}]}), "utf-8")
    r = Rig(tmp_path, devices_file=world.devices_file, profiles_file=profiles)
    try:
        view = r.api.settings_view()
        rows = {row["setting"]: row for row in view["safety"]}
        row = rows["safety.llm_profiles_default"]
        assert (row["value"], row["file"], row["saved"], row["pending"]) == ("none", "none", "none", False)
        assert row["label"] == "全体の既定の LLM プロファイル"
        assert view["profile_choices"] == [{"id": "default", "name": "既定"}, {"id": ID_A, "name": "本番用"}]
        # 「すべて」は確認の画面（保護された設定）を通り、注意の文が出る。確認のあとに監査ログへ書き、設定ファイルへ書く
        plan = r.api.protected_plan({"mode": "set", "changes": [
            {"place": "config.toml", "setting": "safety.llm_profiles_default", "value": "all"}]})
        assert plan["ok"] is True and plan["confirm"] is True
        warnings = [low["warning"] for low in plan["lowerings"]]
        assert any("あとから追加したプロファイル（外の送り先を含む）にも" in text for text in warnings)
        assert load_config(world.config_file).safety.llm_profiles_default.mode == "none"  # 確認の前は書かない
        assert r.api.protected_apply(plan["token"])["ok"] is True
        assert load_config(world.config_file).safety.llm_profiles_default == PERMISSION_ALL
        assert {row["setting"]: row for row in r.api.settings_view()["safety"]}["safety.llm_profiles_default"]["value"] == "all"
        assert any(e["kind"] == "protected_setting_changed" and e["payload"]["setting"] == "safety.llm_profiles_default"
                   for e in world.audit_entries())
        # フォルダの設定の窓：継承元に「全体の既定」と出る
        folder = r.api.folder_settings("東京")
        assert folder["llm_profiles"]["source_label"] == "全体の既定（すべてのプロファイル）"
        assert folder["llm_profiles"]["effective"] == "all" and folder["llm_profiles"]["own"] == "inherit"
    finally:
        r.close()


def test_a_folder_can_choose_all_with_the_warning_in_the_confirmation(tmp_path: Path, world: World):
    r = Rig(tmp_path, devices_file=world.devices_file)
    try:
        plan = r.api.protected_plan({"mode": "set", "changes": [{"place": "folder:東京", "setting": "llm_profiles", "value": "all"}]})
        assert plan["confirm"] is True
        assert any("このフォルダの機器の出力が送られます" in low["warning"] for low in plan["lowerings"])
        assert r.api.protected_apply(plan["token"])["ok"] is True
        folder = r.api.folder_settings("東京")["llm_profiles"]
        assert folder["own"] == "all" and folder["effective"] == "all"
    finally:
        r.close()


# ---- AI の欄：許可が無いときの案内 ----


def test_the_ai_options_failure_carries_the_folder_name_for_the_button(tmp_path: Path):
    rig = make_ai_rig(tmp_path, profile_ids=None)
    try:
        _device, target = rig.new_device()
        answer = rig.panes.options(target)
        assert answer["ok"] is False and answer["code"] == "folder_no_llm_permission"
        assert answer["folder"] == "本番/コア" and answer["open_safety"] is False
        assert "フォルダ『本番/コア』" in answer["message"] and "フォルダの設定（AI・承認）" in answer["message"]
        started = rig.panes.start(target, "調べてください")
        assert started["ok"] is False and started["folder"] == "本番/コア" and started["code"] == "folder_no_llm_permission"
        assert rig.brain.calls == []  # 何も送っていない
    finally:
        rig.close()
