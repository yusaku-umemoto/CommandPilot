"""起動（REQ-31）：窓のアイコン（OS に合ったファイルが起動の口へ渡る。REQ-76：既定はピクセル風）とログの置き場所を選ぶ窓の関数が、窓の口へ渡ること。偽の webview。"""

from __future__ import annotations

import os
import struct
import sys
from pathlib import Path

import pytest

from commandpilot.gui import launch
from commandpilot.gui.bridge import Api
from tests.gui.test_launch import Exited, fake_webview, locations_in, stop_notifiers  # noqa: F401 - stop_notifiers は自動で使う道具


def test_the_icon_files_exist_in_the_package():
    folder = Path(launch.__file__).parent / "icons"
    for name in ("CommandPilot_Business.ico", "CommandPilot_Business_1024.png", "CommandPilot_Business.icns", "CommandPilot_Character.ico", "CommandPilot_Character_1024.png", "CommandPilot_Character_Mac_1024.png"):
        assert (folder / name).is_file() and (folder / name).stat().st_size > 0, name


def test_the_icon_for_other_systems_is_a_png_of_1024_by_1024():
    data = launch.icon_path("linux").read_bytes()[:24]
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = struct.unpack(">II", data[16:24])  # IHDR の幅と高さ
    assert (width, height) == (1024, 1024)


def test_windows_gets_the_ico_mac_gets_the_icns_and_others_get_the_png():
    assert launch.icon_path("win32").name == "CommandPilot_Business.ico"
    assert launch.icon_path("darwin").name == "CommandPilot_Business.icns"  # REQ-95：Mac は余白と角丸のある .icns（読むだけ）
    assert launch.icon_path("linux").suffix == ".png"
    for platform in ("win32", "darwin", "linux"):
        assert launch.icon_path(platform).is_file() and launch.icon_path(platform).is_absolute()
    assert launch.icon_path().name == launch.icon_path(sys.platform).name  # 引数なしは、起動している OS のもの


@pytest.mark.parametrize("platform, name", [("win32", "CommandPilot_Business.ico"), ("darwin", "CommandPilot_Business.icns")])
def test_the_window_is_opened_with_the_icon_of_the_os(tmp_path, monkeypatch, platform, name):
    calls: dict = {}
    monkeypatch.setitem(sys.modules, "webview", fake_webview(calls))
    monkeypatch.setattr(os, "_exit", lambda code: (_ for _ in ()).throw(Exited(code)))
    monkeypatch.setattr(sys, "platform", platform)
    with pytest.raises(Exited):
        launch.run(launch.prepare(locations_in(tmp_path)), environ={})
    _args, start_kwargs = calls["start"]
    assert Path(start_kwargs["icon"]).name == name and Path(start_kwargs["icon"]).is_file()  # 起動の口の引数に、アイコンのファイルが渡る


def test_the_folder_chooser_function_is_given_to_the_api_and_uses_the_window_dialog(tmp_path, monkeypatch):
    calls: dict = {}
    module = fake_webview(calls)
    module.FOLDER_DIALOG = "folder-dialog"
    monkeypatch.setitem(sys.modules, "webview", module)
    monkeypatch.setattr(os, "_exit", lambda code: (_ for _ in ()).throw(Exited(code)))
    created: list[Api] = []
    original = launch.Api

    def spy(**kwargs):
        api = original(**kwargs)
        created.append(api)
        return api

    monkeypatch.setattr(launch, "Api", spy)
    with pytest.raises(Exited):
        launch.run(launch.prepare(locations_in(tmp_path)), environ={})
    api = created[0]
    chooser = api._folder_chooser
    assert callable(chooser)
    asked: list = []
    calls["window"].create_file_dialog = lambda dialog, directory="": asked.append((dialog, directory)) or ["/chosen/place"]
    assert chooser("/start/here") == "/chosen/place"
    assert asked == [("folder-dialog", "/start/here")]
    calls["window"].create_file_dialog = lambda dialog, directory="": None  # 選ばずに閉じた
    assert chooser("/start/here") is None
    api._shutdown()
