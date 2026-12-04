"""config.toml の ``[gui] character``（REQ-76。ADR-0040 決定2）：キャラクターを出すか。保護された設定ではない。値はすべて架空。

- 既定はオフ・true で読める・真偽でない値はオフとして読む（誤りにしない）・知らない項目は誤り
- 書いて読み直すと同じ・ほかの欄は変わらない・保存の口は真偽でない値を断る
- CLI：``config set character on|off`` が TTY なしで書け、監査ログには書かない・誤った値を断る・``config show`` の文と JSON に出る
- 設定の書き出し（.cpconf）には入れない（決定者 2026-11-28）
"""

from __future__ import annotations

import json
import tomllib
from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.settings import comfort_edit
from commandpilot.settings.config import (
    GUI_FIELDS,
    Config,
    ConfigError,
    Gui,
    load_config,
    render_config,
    save_config,
    save_display_keys,
)
from commandpilot.settings.transfer import bundle as bundles
from commandpilot.settings.transfer import cpconf
from commandpilot.safety.transfer.exporting import export_config
from tests.cli_edit_support import audit_entries, new_home, run, snapshot
from tests.transfer_support import FAST_KDF, NOW, PASSPHRASE, Home


def write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(body, encoding="utf-8")
    return path


# ---- 読む ----
def test_the_default_is_off_and_the_table_can_be_left_out(tmp_path: Path):
    assert Gui().character is False and Config().gui.character is False and GUI_FIELDS == ("character", "auto_update_check")
    assert load_config(write(tmp_path, 'schema_version = "1"\n')).gui.character is False
    assert load_config(write(tmp_path, 'schema_version = "1"\n[gui]\n')).gui.character is False
    assert load_config(tmp_path / "missing.toml").gui.character is False


def test_true_is_read_as_on_and_false_as_off(tmp_path: Path):
    assert load_config(write(tmp_path, 'schema_version = "1"\n[gui]\ncharacter = true\n')).gui.character is True
    assert load_config(write(tmp_path, 'schema_version = "1"\n[gui]\ncharacter = false\n')).gui.character is False


@pytest.mark.parametrize("value", ['"yes"', '"true"', "1", "0", "2.5", "[true]", "{ a = 1 }", '""'])
def test_a_value_that_is_not_a_boolean_is_read_as_off_without_an_error(tmp_path: Path, value: str):
    assert load_config(write(tmp_path, f'schema_version = "1"\n[gui]\ncharacter = {value}\n')).gui.character is False


def test_an_unknown_item_in_the_table_is_an_error_like_the_other_tables(tmp_path: Path):
    with pytest.raises(ConfigError) as caught:
        load_config(write(tmp_path, 'schema_version = "1"\n[gui]\ncharacter = true\nsplash = true\n'))
    assert "gui.splash" in str(caught.value)
    with pytest.raises(ConfigError):
        load_config(write(tmp_path, 'schema_version = "1"\ngui = 3\n'))  # 表で書かない


# ---- 書く ----
def test_writing_and_reading_back_gives_the_same_config_and_the_table_sits_between_storage_and_llm(tmp_path: Path):
    config = replace(Config(), gui=Gui(character=True))
    text = render_config(config)
    assert "[gui]\ncharacter = true\nauto_update_check = false\n" in text and tomllib.loads(text)["gui"] == {"character": True, "auto_update_check": False}
    assert text.index("[storage]") < text.index("[gui]") < text.index("[llm]")
    path = tmp_path / "nested" / "config.toml"
    save_config(config, path)
    assert load_config(path) == config
    off = render_config(Config())
    assert "[gui]\ncharacter = false\nauto_update_check = false\n" in off


def test_saving_the_display_keys_with_character_changes_only_that_value(tmp_path: Path):
    path = tmp_path / "config.toml"
    save_config(Config(), path)
    before = load_config(path)
    updated = save_display_keys(path, {"character": True})
    assert updated.gui.character is True and updated.comfort == before.comfort and updated.safety == before.safety
    assert updated.storage == before.storage and updated.llm == before.llm
    assert load_config(path) == updated
    # ほかの表示の欄を保存しても、character は今のまま
    again = save_display_keys(path, {"font_size": 18})
    assert again.gui.character is True and again.comfort.font_size == 18
    # character を false にしても、表示とキーとほかの欄は変わらない
    off = save_display_keys(path, {"character": False})
    assert off.gui.character is False and off.comfort == again.comfort


@pytest.mark.parametrize("value", ["yes", 1, 0, None, "true", [True]])
def test_the_save_path_refuses_a_value_that_is_not_a_boolean_and_writes_nothing(tmp_path: Path, value):
    path = tmp_path / "config.toml"
    save_config(Config(), path)
    before = path.read_bytes()
    with pytest.raises(ConfigError):
        save_display_keys(path, {"character": value})
    with pytest.raises(comfort_edit.ComfortEditError) as caught:
        comfort_edit.save_display(path, {"character": value})
    assert caught.value.code == "invalid_input"
    assert path.read_bytes() == before


def test_character_is_a_writable_field_but_not_one_of_the_display_key_list(tmp_path: Path):
    """表示とキーの欄の一覧（EDITABLE_FIELDS）の形は変えない。character は別の一覧（WRITABLE_FIELDS）で書ける。"""
    assert "character" not in comfort_edit.EDITABLE_FIELDS and "character" in comfort_edit.WRITABLE_FIELDS
    assert comfort_edit.from_text("character", "on") is True and comfort_edit.from_text("character", "OFF") is False
    with pytest.raises(comfort_edit.ComfortEditError):
        comfort_edit.from_text("character", "maybe")
    path = tmp_path / "config.toml"
    updated, parsed = comfort_edit.save_fields(path, {"character": True})
    assert updated.gui.character is True and parsed == {"character": True}
    assert comfort_edit.gui_fields(updated.gui) == {"character": True, "auto_update_check": False}
    assert "character" not in comfort_edit.comfort_fields(updated.comfort)


# ---- CLI ----
@pytest.fixture
def home(tmp_path: Path) -> Home:
    return new_home(tmp_path)


def test_config_set_character_writes_without_a_tty_and_not_to_the_audit_log(home: Home):
    before = audit_entries(home.world)
    code, out, err = run(["config", "set", "character", "on"], home, tty=False)
    assert code == 0, err
    assert "character = true" in out
    assert load_config(home.world.config_file).gui.character is True
    code, out, _ = run(["config", "set", "character", "off", "--json"], home, tty=False)
    assert code == 0 and json.loads(out) == {"item": "character", "value": False, "applied": True}
    assert load_config(home.world.config_file).gui.character is False
    assert audit_entries(home.world) == before  # 保護された設定ではないので、監査ログには書かない


@pytest.mark.parametrize("value", ["maybe", "2", ""])
def test_config_set_character_refuses_a_wrong_value_and_writes_nothing(home: Home, value: str):
    before = snapshot(home)
    code, _out, err = run(["config", "set", "character", value], home, tty=False)
    assert code == 2 and "true か false" in err
    assert snapshot(home) == before


def test_config_show_prints_the_character_setting_in_the_text_and_in_the_json(home: Home):
    code, out, _ = run(["config", "show"], home, tty=False)
    assert code == 0 and "表示（config set character|auto_update_check on|off" in out and "character = false" in out
    run(["config", "set", "character", "on"], home, tty=False)
    code, out, _ = run(["config", "show"], home, tty=False)
    assert "character = true" in out
    code, out, _ = run(["config", "show", "--json"], home, tty=False)
    data = json.loads(out)
    assert data["gui"] == {"character": True, "auto_update_check": False}
    assert "character" not in data["comfort"]  # 使い勝手の欄の一覧には入れない


def test_config_show_still_does_not_write_anything_with_the_new_table(home: Home):
    before = snapshot(home)
    run(["config", "show", "--json"], home, tty=False)
    assert snapshot(home) == before


# ---- 設定の書き出し（.cpconf）には入れない ----
def test_the_export_file_has_no_gui_or_character_in_it(tmp_path: Path):
    exported = Home(tmp_path / "a").fill()
    exported.world.config_file.parent.mkdir(parents=True, exist_ok=True)
    save_config(replace(Config(), gui=Gui(character=True)), exported.world.config_file)
    result = export_config(exported.paths, exported.root / "out.cpconf", bundles.ALL_KINDS, PASSPHRASE, audit=exported.audit(),
                           store=exported.store, now=NOW, kdf=FAST_KDF)
    content = cpconf.decode(result.path.read_bytes(), PASSPHRASE)[1]
    text = json.dumps(content, ensure_ascii=False)
    assert "gui" not in content and "character" not in text and "[gui]" not in text
    assert set(bundles.ALL_KINDS) == {"devices", "credentials", "passwords", "host_keys", "commands"}  # 書き出しの種類は5つのまま
