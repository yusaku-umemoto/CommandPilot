"""selfcheck（settings/selfcheck.py）のテスト。設定ファイルの「無い」と「確かめられない」の区別。"""

from __future__ import annotations

import errno
import io
import json
from pathlib import Path

import pytest

from commandpilot.cli.main import main
from commandpilot.settings.paths import ENV_DATA, resolve_locations
from commandpilot.settings.selfcheck import CONFIG_FILE, run_selfcheck


def _break_stat(monkeypatch, target: Path, exc: OSError) -> None:
    """target の情報の取得だけを、指定のエラーで失敗させる。"""
    real_stat = Path.stat

    def fake_stat(self, *args, **kwargs):
        if self == target:
            raise exc
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", fake_stat)


def _config_check(result):
    return next(check for check in result.checks if check.item == CONFIG_FILE)


def test_missing_config_is_ok(tmp_path: Path):
    locations = resolve_locations(frozen=False, environ={ENV_DATA: str(tmp_path)})
    check = _config_check(run_selfcheck(locations))
    assert check.ok is True
    assert "既定値" in check.detail


@pytest.mark.parametrize(
    "exc",
    [
        PermissionError(errno.EACCES, "Permission denied"),
        OSError(errno.EIO, "Input/output error"),
    ],
)
def test_config_stat_failure_is_not_treated_as_missing(tmp_path: Path, monkeypatch, exc: OSError):
    locations = resolve_locations(frozen=False, environ={ENV_DATA: str(tmp_path)})
    locations.config_file.write_text('schema_version = "1"\n', encoding="utf-8")
    _break_stat(monkeypatch, locations.config_file, exc)

    result = run_selfcheck(locations)

    check = _config_check(result)
    assert check.ok is False
    assert str(locations.config_file) in check.detail
    assert (exc.strerror or "") in check.detail
    assert "既定値" not in check.detail
    assert result.ok is False


def test_config_with_the_terminal_log_items_passes(tmp_path: Path):
    locations = resolve_locations(frozen=False, environ={ENV_DATA: str(tmp_path)})
    locations.config_file.write_text(
        'schema_version = "1"\n[comfort]\n'
        f"terminal_log_dir = {json.dumps(str(tmp_path / 'term-logs'))}\n"
        "terminal_log_timestamp = false\nterminal_log_omit_pager = true\n"
        'password_prompts = ["Kennwort"]\n',
        encoding="utf-8",
    )
    check = _config_check(run_selfcheck(locations))
    assert check.ok is True, check.detail
    assert "既定値" not in check.detail


@pytest.mark.parametrize(
    "line, location",
    [
        ('terminal_log_dir = "relative"', "comfort.terminal_log_dir"),
        ('terminal_log_timestamp = "on"', "comfort.terminal_log_timestamp"),
        ("terminal_log_omit_pager = 1", "comfort.terminal_log_omit_pager"),
        ('password_prompts = ["ok", ""]', "comfort.password_prompts"),
        ("terminal_log_unknown = true", "comfort.terminal_log_unknown"),
    ],
)
def test_config_with_a_bad_terminal_log_item_fails(tmp_path: Path, line: str, location: str):
    locations = resolve_locations(frozen=False, environ={ENV_DATA: str(tmp_path)})
    locations.config_file.write_text(f'schema_version = "1"\n[comfort]\n{line}\n', encoding="utf-8")
    result = run_selfcheck(locations)
    check = _config_check(result)
    assert check.ok is False
    assert location in check.detail
    assert result.ok is False


def test_cli_exits_1_when_config_cannot_be_checked(tmp_path: Path, monkeypatch):
    config = tmp_path / "config.toml"
    config.write_text('schema_version = "1"\n', encoding="utf-8")
    _break_stat(monkeypatch, config, PermissionError(errno.EACCES, "Permission denied"))

    out, err = io.StringIO(), io.StringIO()
    code = main(["selfcheck", "--json"], environ={ENV_DATA: str(tmp_path)}, stdout=out, stderr=err)

    assert code == 1
    data = json.loads(out.getvalue())
    assert data["ok"] is False
    by_item = {c["item"]: c for c in data["checks"]}
    assert by_item["config_file"]["ok"] is False
    assert str(config) in by_item["config_file"]["detail"]
    assert err.getvalue() != ""
