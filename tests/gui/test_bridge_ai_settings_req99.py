"""ブリッジの、AI の欄の設定の変更（REQ-99）の内部の口 ``_app_settings_state``：今の設定をファイルから読み直す・読めなければ None・公開の口は増えない・
画面の JS から呼べない。値はすべて架空。"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.flows import app_settings as flow
from commandpilot.gui.bridge import PUBLIC_NAMES, Api
from commandpilot.settings.config import DEFAULT_FONT_SIZE
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import save_devices
from tests.gui.helpers import Rig


def make(name: str, folder: tuple[str, ...], host: str) -> Device:
    return Device(name=name, host=host, port=22, folder=folder, username="admin", encoding="utf-8", hostname=None, kind="ssh")


@pytest.fixture
def rig(tmp_path: Path):
    made: list[Rig] = []

    def build(**options) -> Rig:
        devices = tmp_path / "settings" / "devices.json"
        save_devices(devices, DeviceList(roots=[Folder("東京", children=[Folder("本社")]), Folder("大阪")], devices=[make("sw-a", ("東京", "本社"), "192.0.2.11")]))
        r = Rig(tmp_path, devices_file=devices, commands_file=tmp_path / "settings" / "commands.toml", **options)
        made.append(r)
        return r

    yield build
    for r in made:
        r.close()


def test_the_public_doors_stay_138_and_the_settings_door_is_not_among_them():
    assert len(PUBLIC_NAMES) == 138 and len(set(PUBLIC_NAMES)) == 138
    for name in ("_app_settings_state", "app_settings_state", "settings_state", "app_settings", "ai_app_settings"):
        assert name not in PUBLIC_NAMES
    assert callable(Api._app_settings_state)


def test_the_state_has_the_current_values_the_places_and_the_fonts(rig):
    r = rig()
    state = r.api._app_settings_state()
    assert isinstance(state, flow.SettingsState)
    assert dict(state.values)["font_size"] == DEFAULT_FONT_SIZE and dict(state.values)["color_scheme"] == "dark" and dict(state.values)["default_enter"] == "CR"
    assert state.places[0].place == "" and state.places[0].label and state.places[0].path == ()  # 全体が先頭
    assert any(place.place == "東京/本社" and place.path == ("東京", "本社") for place in state.places)
    assert isinstance(state.fonts, tuple) and callable(state.log_example)
    assert state.log_example("{device}_%Y%m%d").endswith(".log") and "%" not in state.log_example("{device}_%Y%m%d")  # ログの名前の例（試しの機器名で作る）


def test_the_state_is_read_again_from_the_files_each_time(rig):
    r = rig()
    assert dict(r.api._app_settings_state().values)["font_size"] == DEFAULT_FONT_SIZE
    assert r.api.comfort_save({"font_size": DEFAULT_FONT_SIZE + 2})["ok"] is True  # 画面の保存と同じ口で変えたあとは、次の読みに入る
    assert dict(r.api._app_settings_state().values)["font_size"] == DEFAULT_FONT_SIZE + 2
    added = r.api.commands_save("", None, {"name": "確認", "body": "show clock", "description": "", "mode": "prompt"})
    assert added["ok"] is True, added
    state = r.api._app_settings_state()
    assert [command.name for command in state.place_of("").commands] == ["確認"]
    before = state.places
    assert r.api._app_settings_state().places == before  # 変わらなければ、読みも同じ（表を出したときと［実行］の直前を比べる元）


def test_a_config_file_that_cannot_be_read_gives_none_so_nothing_is_run(rig):
    r = rig()
    r.config_file.parent.mkdir(parents=True, exist_ok=True)
    r.config_file.write_text("これは toml ではない = = =\n", "utf-8")
    assert r.api._app_settings_state() is None


def test_without_a_config_file_place_there_is_no_state(tmp_path):
    r = Rig(tmp_path, config_file=None)
    try:
        assert r.api._app_settings_state() is None
    finally:
        r.close()


def test_the_screen_cannot_call_the_internal_door_through_the_bridge(rig):
    r = rig()
    exposed = {name for name in dir(r.api) if not name.startswith("_")}
    assert not any("settings_state" in name for name in exposed)
