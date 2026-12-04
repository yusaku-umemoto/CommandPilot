"""設定の覚え方（REQ-33）：config.toml の ``[storage]``（モードと前回のファイル）の読み・書き・既定・誤り。値はすべて架空。"""

from __future__ import annotations

import tomllib
from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.safety.protected import change
from commandpilot.settings.config import (
    STORAGE_FILE,
    STORAGE_MEMORY,
    STORAGE_MODES,
    STORAGE_PERSISTENT,
    ApprovalStage,
    Comfort,
    Config,
    ConfigError,
    Safety,
    Storage,
    load_config,
    render_config,
    save_comfort_fields,
    save_config,
    save_display_keys,
    save_storage,
)

LAST = str(Path("/tmp/commandpilot-fake/settings.cpconf").absolute())


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_the_modes_are_the_three_decided_names_and_the_default_is_persistent():
    assert STORAGE_MODES == ("persistent", "file", "memory")
    assert Config().storage == Storage("persistent", "")


def test_a_config_without_storage_reads_as_persistent():
    """[storage] が無い今の config.toml は、persistent（今の形）として読む。"""
    config = load_config(Path("/nonexistent/config.toml"))
    assert config.storage.mode == STORAGE_PERSISTENT and config.storage.last_file == ""


def test_the_storage_table_is_read(tmp_path: Path):
    path = write(tmp_path, f'schema_version = "1"\n[storage]\nmode = "file"\nlast_file = {LAST!r}\n'.replace("'", '"'))
    config = load_config(path)
    assert config.storage == Storage(STORAGE_FILE, LAST)
    assert load_config(write(tmp_path, 'schema_version = "1"\n[storage]\nmode = "memory"\n')).storage == Storage(STORAGE_MEMORY, "")


def test_the_storage_table_is_written_and_read_back_with_the_other_fields_untouched(tmp_path: Path):
    config = Config(safety=Safety(approval_stage=ApprovalStage.MANUAL), storage=Storage(STORAGE_FILE, LAST))
    path = tmp_path / "config.toml"
    save_config(config, path)
    text = path.read_text("utf-8")
    assert "[storage]" in text and 'mode = "file"' in text
    assert load_config(path) == config
    assert tomllib.loads(render_config(Config()))["storage"] == {"mode": "persistent", "last_file": ""}


@pytest.mark.parametrize("line, location", [
    ('mode = "forever"', "storage.mode"),
    ("mode = 1", "storage.mode"),
    ('mode = "file"\nlast_file = "relative/place.cpconf"', "storage.last_file"),
    ('mode = "file"\nlast_file = 3', "storage.last_file"),
    ('mode = "file"\nlast_file = "/tmp/a\\nb.cpconf"', "storage.last_file"),
    ('mode = "file"\nlast_file = "   "', "storage.last_file"),
    ('unknown = true', "storage.unknown"),
])
def test_wrong_storage_values_are_errors_with_the_place(tmp_path: Path, line: str, location: str):
    with pytest.raises(ConfigError) as caught:
        load_config(write(tmp_path, f'schema_version = "1"\n[storage]\n{line}\n'))
    assert caught.value.location == location


def test_storage_must_be_a_table(tmp_path: Path):
    with pytest.raises(ConfigError) as caught:
        load_config(write(tmp_path, 'schema_version = "1"\nstorage = "file"\n'))
    assert caught.value.location == "storage"


def test_save_storage_changes_only_the_storage_table(tmp_path: Path):
    """[storage] だけを書く関数は、安全の欄・使い勝手の欄を、ファイルにある値のまま書く。"""
    path = tmp_path / "config.toml"
    original = Config(safety=Safety(approval_stage=ApprovalStage.MANUAL, target_check_mode=True),
                      comfort=Comfort(font_size=20, paste_confirm=True, terminal_log_dir=str(tmp_path / "logs")))
    save_config(original, path)
    updated = save_storage(path, STORAGE_FILE, LAST)
    assert updated == replace(original, storage=Storage(STORAGE_FILE, LAST))
    assert load_config(path) == updated
    back = save_storage(path, STORAGE_PERSISTENT, "")
    assert back == original and load_config(path) == original


def test_save_storage_refuses_wrong_values_and_an_unreadable_file_without_writing(tmp_path: Path):
    path = tmp_path / "config.toml"
    save_config(Config(), path)
    before = path.read_bytes()
    for mode, last in (("forever", ""), ("file", "relative.cpconf"), ("file", 3)):
        with pytest.raises(ConfigError):
            save_storage(path, mode, last)  # type: ignore[arg-type]
    assert path.read_bytes() == before
    broken = write(tmp_path, "schema_version = [\n")
    with pytest.raises(ConfigError):
        save_storage(broken, STORAGE_MEMORY, "")
    assert broken.read_text("utf-8") == "schema_version = [\n"


def test_the_other_saves_keep_the_storage_table(tmp_path: Path):
    """表示とキー・接続などの保存、安全の設定の書き換えは、[storage] を消さない。"""
    path = tmp_path / "config.toml"
    save_config(Config(storage=Storage(STORAGE_FILE, LAST)), path)
    save_display_keys(path, {"font_size": 18})
    save_comfort_fields(path, {"default_encoding": "shift_jis"})
    config = load_config(path)
    assert config.storage == Storage(STORAGE_FILE, LAST) and config.comfort.font_size == 18


def test_the_config_file_lock_is_shared_with_the_protected_change():
    """config.toml を書く鍵は1つ（[storage] の保存・表示とキーの保存・安全の設定の書き込みが同じ鍵で順番に書く）。"""
    from commandpilot.settings import config as config_module

    assert change.CONFIG_WRITE_LOCK is config_module.CONFIG_FILE_LOCK is change.DEVICES_WRITE_LOCK
