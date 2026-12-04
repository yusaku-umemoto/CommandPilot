"""起動（REQ-76。ADR-0040）：窓のアイコンの既定はピクセル風。``[gui] character`` がオンの config.toml なら Character 版が起動の口へ渡る。
設定を保存したら、動いている間のアイコンを切り替える関数が（窓を渡して）呼ばれる。偽の webview・偽の OS の口。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from commandpilot.gui import app_icon, launch
from commandpilot.gui.bridge import Api
from commandpilot.settings.config import Gui
from tests.gui.test_launch import Exited, fake_webview, locations_in, stop_notifiers  # noqa: F401 - stop_notifiers は自動で使う道具

ON = 'schema_version = "1"\n[gui]\ncharacter = true\n'


def run_and_get(tmp_path, monkeypatch, platform: str, config_text: str | None = None):
    calls: dict = {}
    monkeypatch.setitem(sys.modules, "webview", fake_webview(calls))
    monkeypatch.setattr(os, "_exit", lambda code: (_ for _ in ()).throw(Exited(code)))
    monkeypatch.setattr(sys, "platform", platform)
    locations = locations_in(tmp_path)
    if config_text is not None:
        locations.settings_dir.mkdir(parents=True)
        locations.config_file.write_text(config_text, "utf-8")
    created: list[Api] = []
    original = launch.Api

    def spy(**kwargs):
        api = original(**kwargs)
        created.append(api)
        return api

    monkeypatch.setattr(launch, "Api", spy)
    with pytest.raises(Exited):
        launch.run(launch.prepare(locations), environ={})
    return calls, created[0]


@pytest.mark.parametrize("platform, name", [("win32", "CommandPilot_Business.ico"), ("darwin", "CommandPilot_Business_1024.png"),
                                            ("linux", "CommandPilot_Business_1024.png")])
def test_by_default_the_pixel_icon_is_given_to_the_window(tmp_path, monkeypatch, platform, name):
    calls, api = run_and_get(tmp_path, monkeypatch, platform)
    _args, start_kwargs = calls["start"]
    assert Path(start_kwargs["icon"]).name == name and Path(start_kwargs["icon"]).is_file()
    api._shutdown()


@pytest.mark.parametrize("platform, name", [("win32", "CommandPilot_Character.ico"), ("darwin", "CommandPilot_Character_1024.png")])
def test_with_the_character_on_in_config_toml_the_character_icon_is_given_to_the_window(tmp_path, monkeypatch, platform, name):
    calls, api = run_and_get(tmp_path, monkeypatch, platform, ON)
    _args, start_kwargs = calls["start"]
    assert Path(start_kwargs["icon"]).name == name and Path(start_kwargs["icon"]).is_file()
    api._shutdown()


def test_with_a_broken_config_file_the_default_is_off_and_the_pixel_icon_is_used(tmp_path, monkeypatch):
    calls, api = run_and_get(tmp_path, monkeypatch, "darwin", "this is = not [valid toml")
    _args, start_kwargs = calls["start"]
    assert Path(start_kwargs["icon"]).name == "CommandPilot_Business_1024.png"
    assert launch.prepare(locations_in(tmp_path / "other")).gui == Gui(character=False)
    api._shutdown()


def test_prepare_reads_the_gui_table_and_a_value_that_is_not_a_boolean_is_off(tmp_path):
    locations = locations_in(tmp_path)
    locations.settings_dir.mkdir(parents=True)
    locations.config_file.write_text(ON, "utf-8")
    assert launch.prepare(locations).gui.character is True
    locations.config_file.write_text('schema_version = "1"\n[gui]\ncharacter = "yes"\n', "utf-8")
    assert launch.prepare(locations).gui.character is False


def test_the_api_gets_the_setting_and_a_function_that_switches_the_running_icon_with_the_window(tmp_path, monkeypatch):
    calls: list = []
    monkeypatch.setattr(app_icon.RunningIcon, "follow", lambda self, character, windows=(): calls.append((character, list(windows))))
    run_calls, api = run_and_get(tmp_path, monkeypatch, "darwin", ON)
    assert api._gui == Gui(character=True)
    assert api._icon_follow is not None
    api._icon_follow(False)
    assert calls == [(False, [run_calls["window"]])]  # 窓は1つだけ。その窓を渡す
    api._shutdown()


def test_icon_path_is_the_pixel_icon_for_each_os():
    assert launch.icon_path("win32").name == "CommandPilot_Business.ico"
    assert launch.icon_path("darwin").name == "CommandPilot_Business_1024.png"
    assert launch.icon_path("linux").name == "CommandPilot_Business_1024.png"
