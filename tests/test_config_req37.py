"""config.toml の ``safety.reconfirm_minutes``（REQ-37）：承認から何分たったら事前確認をやり直すか。保護された設定ではない。"""

from __future__ import annotations

import tomllib
from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.safety.protected import values
from commandpilot.settings import comfort_edit
from commandpilot.settings.config import (
    DEFAULT_RECONFIRM_MINUTES,
    Config,
    ConfigError,
    Safety,
    load_config,
    render_config,
    save_config,
    save_display_keys,
)


def write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(body, encoding="utf-8")
    return path


def with_minutes(tmp_path: Path, value: str) -> Path:
    return write(tmp_path, f'schema_version = "1"\n[safety]\nreconfirm_minutes = {value}\n')


def test_the_default_is_30_and_can_be_left_out(tmp_path: Path):
    assert DEFAULT_RECONFIRM_MINUTES == 30 and Safety().reconfirm_minutes == 30 and Config().safety.reconfirm_minutes == 30
    assert load_config(write(tmp_path, 'schema_version = "1"\n[safety]\napproval_stage = "auto"\n')).safety.reconfirm_minutes == 30
    assert load_config(tmp_path / "missing.toml").safety.reconfirm_minutes == 30


@pytest.mark.parametrize("value", [1, 10, 29, 30])
def test_a_value_up_to_30_is_read_rendered_and_roundtrips(tmp_path: Path, value: int):
    config = load_config(with_minutes(tmp_path, str(value)))
    assert config.safety.reconfirm_minutes == value
    text = render_config(config)
    assert f"reconfirm_minutes = {value}\n" in text and tomllib.loads(text)["safety"]["reconfirm_minutes"] == value
    path = tmp_path / "nested" / "config.toml"
    save_config(config, path)
    assert load_config(path) == config


def test_the_rendered_default_is_30():
    assert "reconfirm_minutes = 30\n" in render_config(Config())
    assert tomllib.loads(render_config(Config()))["safety"]["reconfirm_minutes"] == 30


@pytest.mark.parametrize("value", ["31", "60", "1440", "1000000"])
def test_a_value_over_30_is_treated_as_30_not_an_error(tmp_path: Path, value: str):
    assert load_config(with_minutes(tmp_path, value)).safety.reconfirm_minutes == 30


@pytest.mark.parametrize("value", ["true", "false", "0", "-5", '"30"', "10.5", "[10]", "{ a = 1 }", '"abc"'])
def test_a_bad_value_is_an_error_with_the_location(tmp_path: Path, value: str):
    with pytest.raises(ConfigError) as caught:
        load_config(with_minutes(tmp_path, value))
    assert caught.value.location == "safety.reconfirm_minutes" and "1 以上の整数" in caught.value.message
    assert "[safety.reconfirm_minutes]" in str(caught.value)


def test_it_is_not_a_protected_setting():
    """安全を下げる設定ではない（短くする向きにだけ効く）ので、保護された設定の一覧には入れない。"""
    assert not any("reconfirm" in name for name in values.CONFIG_SETTINGS)
    assert "reconfirm_minutes" not in values.config_values(Safety(reconfirm_minutes=5))
    assert values.config_values(Safety(reconfirm_minutes=5)) == values.config_values(Safety())  # 保護された値の比べに影響しない


def test_there_is_no_way_to_change_it_from_the_cli_or_the_screen_forms(tmp_path: Path):
    """CLI の ``config set`` が使う口（使い勝手の項目）は、この項目を知らない。画面の保存の口も、渡された欄だけを入れ替える。"""
    with pytest.raises(comfort_edit.ComfortEditError):
        comfort_edit.from_text("safety.reconfirm_minutes", "10")
    with pytest.raises(comfort_edit.ComfortEditError):
        comfort_edit.from_text("reconfirm_minutes", "10")
    path = with_minutes(tmp_path, "10")
    save_display_keys(path, {"font_size": 16})  # 画面の保存で、ほかの欄を書き換えても、この値はファイルにある値のまま
    assert load_config(path).safety.reconfirm_minutes == 10


def test_replacing_other_safety_values_keeps_the_minutes():
    config = Config(safety=Safety(reconfirm_minutes=7))
    assert replace(config, safety=replace(config.safety, host_key_auto_accept=True)).safety.reconfirm_minutes == 7


def test_unknown_items_in_safety_are_still_errors(tmp_path: Path):
    with pytest.raises(ConfigError) as caught:
        load_config(write(tmp_path, 'schema_version = "1"\n[safety]\nreconfirm_minute = 5\n'))
    assert caught.value.location == "safety.reconfirm_minute"


def test_a_hand_edit_of_the_minutes_is_not_reported_as_a_protected_edit(tmp_path: Path):
    """手で書き換えても、保護された設定の「手での書き換え」としては見つからない（保護された値の表に無いため）。"""
    from commandpilot.safety.protected import guard
    from commandpilot.safety.protected.detect import find_manual_edits
    from commandpilot.safety.protected.history import SavedState
    from commandpilot.settings.devices.model import DeviceList

    effective = guard.compute(Config(safety=Safety(reconfirm_minutes=3)), DeviceList(), SavedState())
    assert find_manual_edits(effective) == []
