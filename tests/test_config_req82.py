"""config.toml の ``[comfort] prompt_color_enabled`` と ``prompt_color``（REQ-82 件33。プロンプトの色）。保護された設定ではない。値はすべて架空。

- 既定はオン・cyan・読める色は5つ・知らない色や真偽でない値は誤り
- 書いて読み直すと同じ・「表示とキー」の保存の口が通す・誤った色の名前を断る
- CLI：``config set prompt_color_enabled on|off`` と ``config set prompt_color green`` が TTY なしで書け、監査ログには書かない
"""

from __future__ import annotations

import tomllib
from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.settings import comfort_edit
from commandpilot.settings.config import (
    DISPLAY_KEY_FIELDS,
    PROMPT_COLORS,
    Comfort,
    Config,
    ConfigError,
    load_config,
    parse_display_keys,
    render_config,
    save_config,
    save_display_keys,
)
from tests.cli_edit_support import audit_entries, new_home, run, snapshot
from tests.transfer_support import Home


def write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(body, encoding="utf-8")
    return path


def test_the_default_is_on_and_cyan_and_the_five_colors_are_the_choices():
    assert Comfort().prompt_color_enabled is True and Comfort().prompt_color == "cyan"
    assert PROMPT_COLORS == ("cyan", "green", "yellow", "magenta", "blue")
    assert "prompt_color_enabled" in DISPLAY_KEY_FIELDS and "prompt_color" in DISPLAY_KEY_FIELDS  # 「表示とキー」の欄の一覧に入っている
    assert load_config(Path("/nonexistent/config.toml")).comfort.prompt_color_enabled is True


@pytest.mark.parametrize("color", PROMPT_COLORS)
def test_each_color_is_read(tmp_path: Path, color: str):
    config = load_config(write(tmp_path, f'schema_version = "1"\n[comfort]\nprompt_color = "{color}"\nprompt_color_enabled = false\n'))
    assert config.comfort.prompt_color == color and config.comfort.prompt_color_enabled is False


@pytest.mark.parametrize("body", ['prompt_color = "red"', "prompt_color = 3", 'prompt_color_enabled = "yes"', "prompt_color_enabled = 1"])
def test_a_wrong_value_in_the_file_is_an_error_with_the_place(tmp_path: Path, body: str):
    with pytest.raises(ConfigError) as caught:
        load_config(write(tmp_path, f'schema_version = "1"\n[comfort]\n{body}\n'))
    assert "comfort.prompt_color" in str(caught.value)


def test_writing_and_reading_back_gives_the_same_config(tmp_path: Path):
    config = replace(Config(), comfort=replace(Config().comfort, prompt_color="magenta", prompt_color_enabled=False))
    text = render_config(config)
    table = tomllib.loads(text)["comfort"]
    assert table["prompt_color"] == "magenta" and table["prompt_color_enabled"] is False
    path = tmp_path / "nested" / "config.toml"
    save_config(config, path)
    assert load_config(path) == config


def test_the_display_save_path_takes_the_two_items_and_leaves_the_others(tmp_path: Path):
    path = tmp_path / "config.toml"
    save_config(Config(), path)
    saved = save_display_keys(path, {"prompt_color_enabled": False, "prompt_color": "blue"})
    assert saved.comfort.prompt_color_enabled is False and saved.comfort.prompt_color == "blue"
    reread = load_config(path)
    assert (reread.comfort.prompt_color_enabled, reread.comfort.prompt_color) == (False, "blue")
    assert replace(reread.comfort, prompt_color_enabled=True, prompt_color="cyan") == Config().comfort  # ほかの欄は変わらない


@pytest.mark.parametrize("values", [{"prompt_color": "red"}, {"prompt_color": 1}, {"prompt_color_enabled": "on"}, {"prompt_color_enabled": 1}])
def test_the_display_save_path_refuses_a_wrong_value_and_writes_nothing(tmp_path: Path, values: dict):
    with pytest.raises(ConfigError):
        parse_display_keys(values)
    path = tmp_path / "config.toml"
    save_config(Config(), path)
    before = path.read_bytes()
    with pytest.raises(ConfigError):
        save_display_keys(path, values)
    assert path.read_bytes() == before


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return new_home(tmp_path)


def test_config_set_writes_the_two_items_without_a_tty_and_not_to_the_audit_log(home: Home):
    before = audit_entries(home.world)
    code, out, err = run(["config", "set", "prompt_color_enabled", "off"], home, tty=False)
    assert code == 0, err
    code, out, err = run(["config", "set", "prompt_color", "green"], home, tty=False)
    assert code == 0, err
    comfort = load_config(home.world.config_file).comfort
    assert (comfort.prompt_color_enabled, comfort.prompt_color) == (False, "green")
    assert audit_entries(home.world) == before  # 保護された設定ではないので、監査ログには書かない
    assert comfort_edit.from_text("prompt_color_enabled", "on") is True


@pytest.mark.parametrize(("item", "value"), [("prompt_color", "red"), ("prompt_color_enabled", "maybe")])
def test_config_set_refuses_a_wrong_value_and_writes_nothing(home: Home, item: str, value: str):
    before = snapshot(home)
    code, _out, err = run(["config", "set", item, value], home, tty=False)
    assert code == 2 and err
    assert snapshot(home) == before
