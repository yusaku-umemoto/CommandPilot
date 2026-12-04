"""ブリッジ（REQ-76。ADR-0040）：表示とキーの保存に character を渡すと、返す値・config.toml・アイコンを切り替える関数の呼び出しが正しいこと。
切り替えが例外を出しても保存は成功する。app_info と設定の窓の表示とキーの値に、character と名前が入る。窓は開かない。"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.gui.character import CHARACTER_NAME
from commandpilot.settings.config import Gui, load_config
from tests.gui.helpers import Rig


@pytest.fixture
def rig(tmp_path: Path):
    made: list[Rig] = []

    def make(**options) -> Rig:
        r = Rig(tmp_path, **options)
        made.append(r)
        return r

    yield make
    for r in made:
        r.close()


def test_app_info_has_the_character_setting_off_by_default_and_the_name_from_the_one_place(rig):
    display = rig().api.app_info()["display"]
    assert display["character"] is False and display["character_name"] == CHARACTER_NAME == "ルディ"


def test_app_info_has_the_setting_that_launch_gave(rig):
    assert rig(gui=Gui(character=True)).api.app_info()["display"]["character"] is True


def test_the_settings_window_value_has_the_character_and_the_name(rig):
    state = rig().api.settings_view()
    assert state["ok"] and state["display"]["character"] is False and state["display"]["character_name"] == CHARACTER_NAME


def test_saving_character_returns_it_writes_config_toml_and_calls_the_switch_once(rig):
    follows: list[bool] = []
    r = rig(icon_follow=follows.append)
    result = r.api.comfort_save({"character": True})
    assert result["ok"] is True and result["display"]["character"] is True and result["display"]["character_name"] == CHARACTER_NAME
    assert load_config(r.config_file).gui.character is True
    assert follows == [True]
    assert r.api.app_info()["display"]["character"] is True  # その場で効く（つなぎ直さない）
    # 同じ値をもう一度保存しても、切り替えは呼ばない
    assert r.api.comfort_save({"character": True})["ok"] is True
    assert follows == [True]
    # オフに戻すと、戻す呼び出し
    result = r.api.comfort_save({"character": False})
    assert result["ok"] is True and result["display"]["character"] is False
    assert load_config(r.config_file).gui.character is False
    assert follows == [True, False]


def test_saving_the_other_display_keys_does_not_call_the_switch_or_change_character(rig):
    follows: list[bool] = []
    r = rig(gui=Gui(character=True), icon_follow=follows.append)
    r.api.comfort_save({"character": True, "font_size": 18})
    result = r.api.comfort_save({"font_size": 20})
    assert result["ok"] and result["display"]["character"] is True and result["display"]["font_size"] == 20
    assert follows == []  # 起動のときからオンで、値は変わらない


def test_a_switch_function_that_raises_does_not_fail_the_save(rig):
    def boom(_character: bool) -> None:
        raise RuntimeError("OS の口が落ちた")

    r = rig(icon_follow=boom)
    result = r.api.comfort_save({"character": True})
    assert result["ok"] is True and result["display"]["character"] is True
    assert load_config(r.config_file).gui.character is True
    assert "message" not in result  # 替えられないときは何も知らせない


def test_a_save_without_a_switch_function_works(rig):
    r = rig()
    assert r.api.comfort_save({"character": True})["ok"] is True


@pytest.mark.parametrize("value", ["yes", 1, None, "true"])
def test_a_value_that_is_not_a_boolean_is_refused_and_nothing_is_written_or_switched(rig, value):
    follows: list[bool] = []
    r = rig(icon_follow=follows.append)
    result = r.api.comfort_save({"character": value})
    assert result["ok"] is False and result["code"] == "invalid_input"
    assert not r.config_file.exists() and follows == []
    assert r.api.app_info()["display"]["character"] is False


def test_the_bridge_adds_no_new_callable_name_for_the_screen(rig):
    """画面から呼べる口は増やさない（切り替えの関数・保存した後の処理は、下線で始まる内部の名前）。"""
    from commandpilot.gui.bridge import PUBLIC_NAMES

    assert not [name for name in PUBLIC_NAMES if "character" in name or "icon" in name]
