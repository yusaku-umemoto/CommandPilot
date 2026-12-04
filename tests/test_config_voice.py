"""config.toml の音声入力の4項目（REQ-59。ADR-0032 決定4）：既定値・読み書き・誤った値・保存。値はすべて架空。"""

from __future__ import annotations

import os
from dataclasses import fields
from pathlib import Path

import pytest

from commandpilot.settings import comfort_edit
from commandpilot.settings.config import (
    COMFORT_EXTRA_FIELDS,
    DISPLAY_KEY_FIELDS,
    SCHEMA_VERSION,
    VOICE_FIELDS,
    Comfort,
    Config,
    ConfigError,
    load_config,
    parse_comfort_fields,
    parse_config,
    parse_display_keys,
    parse_voice_fields,
    render_config,
    replace_voice_fields,
    save_config,
    save_voice_fields,
)

ABS = str(Path(os.path.abspath(os.sep)) / "opt" / "partspilot" / "partspilot-cli")


def test_the_four_items_and_their_defaults():
    assert VOICE_FIELDS == ("voice_enabled", "voice_llm_correct", "voice_button_mode", "voice_partspilot_cli")
    comfort = Config().comfort
    assert comfort.voice_enabled is True  # 既定オン（voice-serve が無ければ効かない）
    assert comfort.voice_llm_correct is False  # 既定オフ
    assert comfort.voice_button_mode == "toggle"  # 押すたびに始める・止める
    assert comfort.voice_partspilot_cli == ""  # 空なら自動で探す
    assert set(VOICE_FIELDS) <= {field.name for field in fields(Comfort)}
    assert not set(VOICE_FIELDS) & set(COMFORT_EXTRA_FIELDS) and not set(VOICE_FIELDS) & set(DISPLAY_KEY_FIELDS)  # 別の保存の口


def test_the_schema_version_stays_1():
    assert SCHEMA_VERSION == "1" and Config().schema_version == "1"


def test_the_items_are_read_from_the_comfort_table():
    config = parse_config({
        "schema_version": "1",
        "comfort": {"voice_enabled": False, "voice_llm_correct": True, "voice_button_mode": "hold", "voice_partspilot_cli": ABS},
    })
    assert (config.comfort.voice_enabled, config.comfort.voice_llm_correct) == (False, True)
    assert config.comfort.voice_button_mode == "hold" and config.comfort.voice_partspilot_cli == ABS
    assert config.schema_version == "1"


def test_a_missing_file_and_missing_items_give_the_defaults(tmp_path: Path):
    assert load_config(tmp_path / "none.toml").comfort.voice_enabled is True
    assert parse_config({"schema_version": "1", "comfort": {}}).comfort.voice_button_mode == "toggle"


@pytest.mark.parametrize(
    ("table", "word"),
    [
        ({"voice_enabled": "yes"}, "voice_enabled"),
        ({"voice_llm_correct": 1}, "voice_llm_correct"),
        ({"voice_button_mode": "push"}, "voice_button_mode"),
        ({"voice_button_mode": 3}, "voice_button_mode"),
        ({"voice_partspilot_cli": 5}, "voice_partspilot_cli"),
        ({"voice_partspilot_cli": "relative/partspilot-cli"}, "voice_partspilot_cli"),
        ({"voice_partspilot_cli": "   "}, "voice_partspilot_cli"),
        ({"voice_partspilot_cli": ABS + "\n"}, "voice_partspilot_cli"),
        ({"voice_partspilot_cli": " " + ABS}, "voice_partspilot_cli"),
        ({"voice_partspilot_cli": ABS + "\x00"}, "voice_partspilot_cli"),
    ],
)
def test_wrong_values_are_errors_with_the_location(table, word):
    with pytest.raises(ConfigError) as caught:
        parse_config({"schema_version": "1", "comfort": table})
    assert word in str(caught.value)


def test_unknown_items_are_still_errors():
    with pytest.raises(ConfigError):
        parse_config({"schema_version": "1", "comfort": {"voice_engine": "fast"}})  # エンジンは CommandPilot では選ばない


def test_the_items_are_written_and_read_back(tmp_path: Path):
    config = Config(comfort=Comfort(voice_enabled=False, voice_llm_correct=True, voice_button_mode="hold", voice_partspilot_cli=ABS))
    path = tmp_path / "config.toml"
    save_config(config, path)
    text = path.read_text(encoding="utf-8")
    assert "voice_enabled = false" in text and "voice_llm_correct = true" in text and 'voice_button_mode = "hold"' in text
    assert render_config(load_config(path)) == render_config(config)
    assert load_config(path).comfort.voice_partspilot_cli == ABS


def test_the_voice_save_changes_only_the_given_items(tmp_path: Path):
    path = tmp_path / "config.toml"
    save_config(Config(comfort=Comfort(font_size=20, default_encoding="shift_jis")), path)
    updated = save_voice_fields(path, {"voice_llm_correct": True, "voice_button_mode": "hold"})
    assert updated.comfort.voice_llm_correct is True and updated.comfort.voice_button_mode == "hold"
    assert updated.comfort.voice_enabled is True  # 渡さなかった欄は、そのまま
    again = load_config(path)
    assert again.comfort.font_size == 20 and again.comfort.default_encoding == "shift_jis"  # ほかの欄・安全の欄は、ファイルにある値のまま
    assert again.comfort.voice_llm_correct is True and again.safety == Config().safety


def test_the_voice_save_refuses_other_items_and_bad_values_and_a_broken_file(tmp_path: Path):
    path = tmp_path / "config.toml"
    save_config(Config(), path)
    before = path.read_bytes()
    for values in ({"font_size": 12}, {"voice_enabled": "x"}, {"voice_button_mode": "x"}, {"voice_llm_correct": True, "default_enter": "LF"}):
        with pytest.raises(ConfigError):
            save_voice_fields(path, values)
    assert path.read_bytes() == before  # 1つでも誤りなら、どれも書かない
    broken = tmp_path / "broken.toml"
    broken.write_text("[comfort\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        save_voice_fields(broken, {"voice_enabled": False})
    assert broken.read_text(encoding="utf-8") == "[comfort\n"


def test_the_other_saves_refuse_the_voice_items():
    with pytest.raises(ConfigError):
        parse_comfort_fields({"voice_enabled": False})
    with pytest.raises(ConfigError):
        parse_display_keys({"voice_enabled": False})
    assert parse_voice_fields({}) == {}
    assert replace_voice_fields(Config(), {"voice_enabled": False}).comfort.voice_enabled is False


def test_the_voice_save_creates_the_file_when_it_is_missing(tmp_path: Path):
    path = tmp_path / "sub" / "config.toml"
    save_voice_fields(path, {"voice_partspilot_cli": ABS})
    assert load_config(path).comfort.voice_partspilot_cli == ABS


def test_comfort_edit_saves_the_items_for_the_screen_and_the_cli(tmp_path: Path):
    path = tmp_path / "config.toml"
    updated, parsed = comfort_edit.save_voice(path, {"voice_enabled": False})
    assert parsed == {"voice_enabled": False} and updated.comfort.voice_enabled is False
    assert set(VOICE_FIELDS) <= set(comfort_edit.EDITABLE_FIELDS)
    shown = comfort_edit.comfort_fields(load_config(path).comfort)
    assert shown["voice_enabled"] is False and shown["voice_button_mode"] == "toggle"
    # CLI の文字：config set の値の直し方
    assert comfort_edit.from_text("voice_enabled", "off") is False
    assert comfort_edit.from_text("voice_llm_correct", "on") is True
    assert comfort_edit.from_text("voice_button_mode", "hold") == "hold"
    comfort_edit.save_fields(path, {"voice_button_mode": "hold", "voice_llm_correct": True})
    assert load_config(path).comfort.voice_button_mode == "hold"


@pytest.mark.parametrize("values", [{}, {"voice_enabled": "x"}, {"voice_button_mode": "x"}, {"font_size": 12}])
def test_comfort_edit_voice_errors_write_nothing(tmp_path: Path, values):
    path = tmp_path / "config.toml"
    save_config(Config(), path)
    before = path.read_bytes()
    with pytest.raises(comfort_edit.ComfortEditError) as caught:
        comfort_edit.save_voice(path, values)
    assert caught.value.code == "invalid_input" and path.read_bytes() == before
    with pytest.raises(comfort_edit.ComfortEditError):
        comfort_edit.save_voice(None, {"voice_enabled": False})
    with pytest.raises(comfort_edit.ComfortEditError):
        comfort_edit.save_voice(path, "not a dict")
