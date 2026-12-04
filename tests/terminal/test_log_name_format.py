"""端末ログのファイル名の規則（strftime の書式＋{device}・{host}・{kind}。2026-11-20）。値は架空。"""

from __future__ import annotations

from datetime import datetime

import pytest

from commandpilot.settings.config import ConfigError, parse_comfort_fields
from commandpilot.terminal.logs.naming import DEFAULT_NAME_FORMAT, check_name_format, log_stem

NOW = datetime(2026, 11, 20, 9, 8, 7)


def test_the_default_keeps_the_old_name() -> None:
    assert log_stem(NOW, "core-sw01", "192.0.2.1", "ssh") == "20261120-090807_core-sw01_ssh"
    assert log_stem(NOW, "core-sw01", "192.0.2.1", "ssh", DEFAULT_NAME_FORMAT) == "20261120-090807_core-sw01_ssh"


def test_a_custom_rule_uses_strftime_and_the_placeholders() -> None:
    assert log_stem(NOW, "core-sw01", "192.0.2.1", "ssh", "{device}_%Y-%m-%d_%H%M") == "core-sw01_2026-11-20_0908"
    assert log_stem(NOW, "", "192.0.2.1", "telnet", "{host}_{kind}") == "192.0.2.1_telnet"


def test_a_percent_in_the_device_name_is_not_read_as_a_format() -> None:
    assert log_stem(NOW, "sw%Y", "192.0.2.1", "ssh", "{device}") == "sw%Y"


def test_bad_characters_become_underscores() -> None:
    assert log_stem(NOW, "a b", "192.0.2.1", "ssh", "{device}:%H") == "a_b_09"


@pytest.mark.parametrize("rule", ["", "   ", "logs/%Y", "a\\b", "x" * 201])
def test_bad_rules_are_refused(rule: str) -> None:
    with pytest.raises(ValueError):
        check_name_format(rule)


def test_the_setting_is_checked_when_saved() -> None:
    assert parse_comfort_fields({"terminal_log_name_format": "%Y%m%d_{device}"}) == {"terminal_log_name_format": "%Y%m%d_{device}"}
    with pytest.raises(ConfigError):
        parse_comfort_fields({"terminal_log_name_format": "dir/%Y"})
