"""REQ-31：[comfort] に足した3つの設定（貼り付けの確認・切断でタブを閉じる・窓の大きさの知らせ）。"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from commandpilot.settings.config import (
    CONNECT_FIELDS,
    DISPLAY_KEY_FIELDS,
    Comfort,
    Config,
    ConfigError,
    load_config,
    parse_comfort_fields,
    parse_display_keys,
    render_config,
    replace_comfort_fields,
    replace_display_keys,
    save_comfort_fields,
    save_display_keys,
)

NEW = ("paste_confirm", "close_tab_on_disconnect", "resize_notice_after_connect")


def write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(body, encoding="utf-8")
    return path


def comfort_of(tmp_path: Path, body: str) -> Comfort:
    return load_config(write(tmp_path, f'schema_version = "1"\n[comfort]\n{body}\n')).comfort


def test_defaults_are_off_on_on():
    comfort = Config().comfort
    assert (comfort.paste_confirm, comfort.close_tab_on_disconnect, comfort.resize_notice_after_connect) == (False, True, True)


def test_they_are_rendered_in_comfort_and_roundtrip(tmp_path: Path):
    table = tomllib.loads(render_config(Config()))["comfort"]
    assert table["paste_confirm"] is False and table["close_tab_on_disconnect"] is True
    assert table["resize_notice_after_connect"] is True
    comfort = comfort_of(tmp_path, "paste_confirm = true\nclose_tab_on_disconnect = false\nresize_notice_after_connect = false")
    assert (comfort.paste_confirm, comfort.close_tab_on_disconnect, comfort.resize_notice_after_connect) == (True, False, False)
    config = Config(comfort=comfort)
    assert load_config(write(tmp_path, render_config(config))) == config
    assert comfort_of(tmp_path, 'approval_unit = "per_plan"').paste_confirm is False  # 書かなければ既定


@pytest.mark.parametrize("name", NEW)
@pytest.mark.parametrize("bad", ['"yes"', "1", "0"])
def test_a_non_boolean_value_is_an_error_with_its_location(tmp_path: Path, name: str, bad: str):
    with pytest.raises(ConfigError) as caught:
        comfort_of(tmp_path, f"{name} = {bad}")
    assert caught.value.location == f"comfort.{name}"


def test_paste_confirm_is_saved_by_the_display_keys_path_only(tmp_path: Path):
    assert "paste_confirm" in DISPLAY_KEY_FIELDS and "paste_confirm" not in CONNECT_FIELDS
    assert parse_display_keys({"paste_confirm": True}) == {"paste_confirm": True}
    with pytest.raises(ConfigError) as caught:
        parse_display_keys({"paste_confirm": "yes"})
    assert caught.value.location == "comfort.paste_confirm"
    assert replace_display_keys(Config(), {"paste_confirm": True}).comfort.paste_confirm is True
    with pytest.raises(ConfigError):
        parse_comfort_fields({"paste_confirm": True})  # 接続の保存の口では書かせない
    path = write(tmp_path, 'schema_version = "1"\n[comfort]\nclose_tab_on_disconnect = false\n')
    saved = save_display_keys(path, {"paste_confirm": True})
    assert saved.comfort.paste_confirm is True and saved.comfort.close_tab_on_disconnect is False
    assert load_config(path) == saved


def test_the_two_connection_items_are_saved_by_the_connection_path_only(tmp_path: Path):
    for name in ("close_tab_on_disconnect", "resize_notice_after_connect"):
        assert name in CONNECT_FIELDS and name not in DISPLAY_KEY_FIELDS
        with pytest.raises(ConfigError) as caught:
            parse_comfort_fields({name: "no"})
        assert caught.value.location == f"comfort.{name}"
        with pytest.raises(ConfigError):
            parse_display_keys({name: False})  # 表示とキーの保存の口では書かせない
    updated = replace_comfort_fields(Config(), {"close_tab_on_disconnect": False, "resize_notice_after_connect": False})
    assert (updated.comfort.close_tab_on_disconnect, updated.comfort.resize_notice_after_connect) == (False, False)
    path = write(tmp_path, 'schema_version = "1"\n[comfort]\npaste_confirm = true\n')
    saved = save_comfort_fields(path, {"resize_notice_after_connect": False})
    assert saved.comfort.paste_confirm is True and saved.comfort.resize_notice_after_connect is False
    assert load_config(path) == saved


def test_the_new_items_are_not_protected_settings():
    """保護された設定（[safety]）ではない：[comfort] にあり、保護された設定の一覧に入らない。"""
    assert not any(name in ("approval_stage", "target_check_mode", "host_key_auto_accept") for name in NEW)
    assert all(hasattr(Config().comfort, name) and not hasattr(Config().safety, name) for name in NEW)
