"""config.toml の [comfort] に足した5項目（REQ-42）：stall_seconds・stall_seconds_serial・pager_page_limit・shell_change_extra_commands・pager_display_extra。

保護された設定ではない（CLI・画面で変える口は作らず、手で書く）。通らない値は、場所つきの設定の誤りにして、効かせない。
"""

from __future__ import annotations

import tomllib
from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.settings.config import Comfort, Config, ConfigError, load_config, render_config, save_config
from commandpilot.terminal.completion import defaults
from commandpilot.terminal.completion.classify import classify_last_line
from commandpilot.terminal.completion.shell_change import is_shell_change


def write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text('schema_version = "1"\n[comfort]\n' + body, encoding="utf-8")
    return path


def error_of(tmp_path: Path, body: str) -> ConfigError:
    with pytest.raises(ConfigError) as caught:
        load_config(write(tmp_path, body))
    return caught.value


def test_the_defaults_come_from_the_completion_defaults_and_can_be_left_out(tmp_path: Path):
    comfort = Comfort()
    assert (comfort.stall_seconds, comfort.stall_seconds_serial, comfort.pager_page_limit) == (1.0, 3.0, 500)
    assert (comfort.stall_seconds, comfort.stall_seconds_serial, comfort.pager_page_limit) == (
        defaults.STALL_SECONDS, defaults.STALL_SECONDS_SERIAL, defaults.PAGER_PAGE_LIMIT)
    assert comfort.shell_change_extra_commands == () and comfort.pager_display_extra == ()
    from commandpilot.settings import config

    assert config.STALL_SECONDS_MAX == defaults.LONG_STALL_SECONDS == 30.0  # 長く止まったと見なす秒数を超える値は、意味がないので誤り
    assert load_config(tmp_path / "missing.toml").comfort == comfort
    assert load_config(write(tmp_path, "approval_unit = \"per_step\"\n")).comfort == comfort


def test_values_are_read_and_written_back_and_roundtrip(tmp_path: Path):
    config = load_config(write(
        tmp_path,
        'stall_seconds = 2\nstall_seconds_serial = 4.5\npager_page_limit = 10\n'
        'shell_change_extra_commands = ["mytool", "vendor-shell enable"]\npager_display_extra = ["-- continue --"]\n',
    ))
    comfort = config.comfort
    assert (comfort.stall_seconds, comfort.stall_seconds_serial, comfort.pager_page_limit) == (2.0, 4.5, 10)
    assert comfort.shell_change_extra_commands == ("mytool", "vendor-shell enable") and comfort.pager_display_extra == ("-- continue --",)
    text = render_config(config)
    data = tomllib.loads(text)["comfort"]
    assert data["stall_seconds"] == 2.0 and data["stall_seconds_serial"] == 4.5 and data["pager_page_limit"] == 10
    assert data["shell_change_extra_commands"] == ["mytool", "vendor-shell enable"] and data["pager_display_extra"] == ["-- continue --"]
    path = tmp_path / "out" / "config.toml"
    save_config(config, path)
    assert load_config(path) == config


def test_the_rendered_defaults_show_all_five_items():
    data = tomllib.loads(render_config(Config()))["comfort"]
    assert data["stall_seconds"] == 1.0 and data["stall_seconds_serial"] == 3.0 and data["pager_page_limit"] == 500
    assert data["shell_change_extra_commands"] == [] and data["pager_display_extra"] == []


@pytest.mark.parametrize("key", ["stall_seconds", "stall_seconds_serial"])
@pytest.mark.parametrize("value", ["0", "-1", "30.5", "31", "1000", "true", '"1"', "[1]"])
def test_a_stall_time_must_be_over_0_and_up_to_30_seconds(tmp_path: Path, key: str, value: str):
    error = error_of(tmp_path, f"{key} = {value}\n")
    assert error.location == f"comfort.{key}"


@pytest.mark.parametrize("value", ["0.01", "1", "30", "29.9"])
def test_stall_times_inside_the_range_are_accepted(tmp_path: Path, value: str):
    assert load_config(write(tmp_path, f"stall_seconds = {value}\n")).comfort.stall_seconds == float(value)


@pytest.mark.parametrize("value", ["0", "-5", "1.5", "true", '"10"'])
def test_the_page_limit_must_be_an_integer_of_1_or_more(tmp_path: Path, value: str):
    assert error_of(tmp_path, f"pager_page_limit = {value}\n").location == "comfort.pager_page_limit"


@pytest.mark.parametrize("body", ['shell_change_extra_commands = "x"\n', "shell_change_extra_commands = [1]\n", 'shell_change_extra_commands = [""]\n',
                                  'shell_change_extra_commands = ["  "]\n', "shell_change_extra_commands = [\"echo 'unclosed\"]\n"])
def test_a_wrong_extra_shell_change_list_is_an_error_with_the_place(tmp_path: Path, body: str):
    assert error_of(tmp_path, body).location == "comfort.shell_change_extra_commands"


def test_the_extra_shell_change_commands_only_add_and_never_remove_the_defaults(tmp_path: Path):
    config = load_config(write(tmp_path, 'shell_change_extra_commands = ["mytool"]\n'))
    extra = config.comfort.shell_change_extra_commands
    assert is_shell_change("mytool --x", extra) and is_shell_change("sudo -i", extra) and is_shell_change("ssh host", extra)  # 既定は残る
    assert not is_shell_change("mytool --x")  # 足していなければ当たらない


@pytest.mark.parametrize(
    "shown",
    ["Password:", "[confirm]", "?", "Proceed? [confirm]", "[y/N]", "(yes/no)", "Enter passphrase for key", "", "  ", "sudo password", ":"],
)
def test_a_pager_display_that_looks_like_a_password_or_a_question_is_refused_and_never_takes_effect(tmp_path: Path, shown: str):
    error = error_of(tmp_path, f'pager_display_extra = ["{shown}"]\n')
    assert error.location == "comfort.pager_display_extra"


def test_a_pager_display_that_passes_the_check_answers_only_with_space_and_never_a_question(tmp_path: Path):
    config = load_config(write(tmp_path, 'pager_display_extra = ["-- continue --"]\n'))
    extra = config.comfort.pager_display_extra
    waiting = classify_last_line("-- continue --", extra_pagers=extra)
    assert waiting is not None and waiting.kind == "pager" and waiting.answer == " "  # 自動に送るのは Space だけ
    question = classify_last_line("Proceed? [confirm]", extra_pagers=extra)
    assert question is not None and question.kind == "confirm" and question.answer is None  # 確認の質問の形には当てない


def test_the_items_are_not_protected_settings():
    from commandpilot.safety.protected import values
    from commandpilot.settings.devices.model import DeviceList

    names = {item.key for item in values.file_values(Config(), DeviceList())}
    assert not any("stall" in name or "pager" in name or "shell_change" in name for name in names)  # 保護された設定の表に入っていない


def test_an_unknown_comfort_key_is_still_an_error(tmp_path: Path):
    assert error_of(tmp_path, "stall_second = 1\n").location == "comfort.stall_second"
    assert replace(Config(), comfort=Comfort(stall_seconds=2.0)).comfort.stall_seconds == 2.0
