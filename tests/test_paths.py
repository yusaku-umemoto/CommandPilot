"""置き場所（settings/paths.py）のテスト。場所はすべて一時フォルダ。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from commandpilot.settings.paths import (
    ENV_DATA,
    LocationError,
    ensure_writable,
    resolve_locations,
    terminal_log_directory,
)


def _mac_base(home: Path) -> Path:
    return home / "Library" / "Application Support" / "CommandPilot"


def test_windows_frozen_uses_next_to_exe(tmp_path: Path):
    exe = tmp_path / "CommandPilot" / "CommandPilot.exe"
    loc = resolve_locations(
        frozen=True, platform="win32", exe_path=exe, environ={ENV_DATA: str(tmp_path / "ignored")},
        home=tmp_path / "home",
    )
    assert loc.settings_dir == exe.parent / "settings"
    assert loc.config_file == exe.parent / "settings" / "config.toml"
    assert loc.data_dir == exe.parent / "data"


def test_mac_frozen_uses_application_support(tmp_path: Path):
    home = tmp_path / "home"
    loc = resolve_locations(
        frozen=True, platform="darwin", exe_path=tmp_path / "x.app/Contents/MacOS/x",
        environ={ENV_DATA: str(tmp_path / "ignored")}, home=home,
    )
    base = _mac_base(home)
    assert loc.settings_dir == base
    assert loc.config_file == base / "config.toml"
    assert loc.data_dir == base / "data"


def test_frozen_ignores_environment_variable(tmp_path: Path):
    home = tmp_path / "home"
    with_env = resolve_locations(
        frozen=True, platform="darwin", environ={ENV_DATA: str(tmp_path / "env")}, home=home
    )
    without_env = resolve_locations(frozen=True, platform="darwin", environ={}, home=home)
    assert with_env == without_env


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_dev_with_environment_variable(tmp_path: Path, platform: str):
    base = tmp_path / "data-root"
    loc = resolve_locations(
        frozen=False, platform=platform, environ={ENV_DATA: str(base)}, home=tmp_path / "home"
    )
    assert loc.settings_dir == base
    assert loc.config_file == base / "config.toml"
    assert loc.data_dir == base / "data"


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_dev_without_environment_variable_uses_mac_place_on_any_os(tmp_path: Path, platform: str):
    home = tmp_path / "home"
    loc = resolve_locations(frozen=False, platform=platform, environ={}, home=home)
    base = _mac_base(home)
    assert (loc.settings_dir, loc.config_file, loc.data_dir) == (base, base / "config.toml", base / "data")


def test_dev_empty_environment_variable_is_same_as_unset(tmp_path: Path):
    home = tmp_path / "home"
    empty = resolve_locations(frozen=False, environ={ENV_DATA: "  "}, home=home)
    unset = resolve_locations(frozen=False, environ={}, home=home)
    assert empty == unset


def test_dev_relative_environment_variable_becomes_absolute(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    loc = resolve_locations(frozen=False, environ={ENV_DATA: "rel/dir"}, home=tmp_path / "home")
    assert loc.settings_dir.is_absolute()
    assert loc.settings_dir == Path.cwd() / "rel" / "dir"


def test_frozen_detected_from_sys_frozen(tmp_path: Path, monkeypatch):
    env = {ENV_DATA: str(tmp_path / "env")}
    home = tmp_path / "home"
    monkeypatch.delattr(sys, "frozen", raising=False)
    not_frozen = resolve_locations(platform="darwin", environ=env, home=home)
    assert not_frozen.settings_dir == tmp_path / "env"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    frozen = resolve_locations(platform="darwin", environ=env, home=home)
    assert frozen.settings_dir == _mac_base(home)


def test_resolve_does_not_create_folders(tmp_path: Path):
    base = tmp_path / "nothing-here"
    resolve_locations(frozen=False, environ={ENV_DATA: str(base)})
    assert not base.exists()


def test_ensure_writable_creates_folder_and_leaves_nothing(tmp_path: Path):
    target = tmp_path / "a" / "b"
    ensure_writable(target)
    assert target.is_dir()
    assert list(target.iterdir()) == []


def test_ensure_writable_reports_place_when_blocked(tmp_path: Path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    target = blocker / "sub"
    with pytest.raises(LocationError) as info:
        ensure_writable(target)
    assert info.value.path == target
    assert str(target) in str(info.value)
    # 別の場所へは書かない
    assert sorted(p.name for p in tmp_path.iterdir()) == ["file"]


# ---- 端末ログの置き場所（REQ-15） ----


def test_terminal_log_directory_defaults_to_logs_under_the_data_folder(tmp_path: Path):
    loc = resolve_locations(frozen=False, environ={ENV_DATA: str(tmp_path / "base")})
    assert terminal_log_directory(loc) == tmp_path / "base" / "data" / "logs"
    assert terminal_log_directory(loc, "") == loc.data_dir / "logs"


def test_terminal_log_directory_default_follows_the_windows_zip_layout(tmp_path: Path):
    exe = tmp_path / "CommandPilot" / "CommandPilot.exe"
    loc = resolve_locations(frozen=True, platform="win32", exe_path=exe, environ={}, home=tmp_path / "home")
    assert terminal_log_directory(loc, "") == exe.parent / "data" / "logs"


def test_terminal_log_directory_uses_the_configured_value(tmp_path: Path):
    loc = resolve_locations(frozen=False, environ={ENV_DATA: str(tmp_path / "base")})
    chosen = tmp_path / "usb" / "term-logs"
    assert terminal_log_directory(loc, str(chosen)) == chosen


def test_terminal_log_directory_expands_a_leading_tilde(tmp_path: Path):
    loc = resolve_locations(frozen=False, environ={ENV_DATA: str(tmp_path / "base")})
    home = tmp_path / "home"
    assert terminal_log_directory(loc, "~/term-logs", home=home) == home / "term-logs"
    assert terminal_log_directory(loc, "~", home=home) == home
    assert terminal_log_directory(loc, "~\\term-logs", home=home) == home / "term-logs"


def test_terminal_log_directory_does_not_create_folders(tmp_path: Path):
    loc = resolve_locations(frozen=False, environ={ENV_DATA: str(tmp_path / "base")})
    terminal_log_directory(loc, "")
    terminal_log_directory(loc, str(tmp_path / "other"))
    assert list(tmp_path.iterdir()) == []


def test_audit_log_path_is_audit_audit_jsonl_under_the_data_folder(tmp_path: Path):
    """監査ログの場所（REQ-24。ADR-0005 決定2 の data/ の下）。フォルダは作らない。"""
    from commandpilot.settings.paths import audit_log_path

    loc = resolve_locations(frozen=False, environ={ENV_DATA: str(tmp_path / "base")})
    assert audit_log_path(loc) == tmp_path / "base" / "data" / "audit" / "audit.jsonl"
    assert list(tmp_path.iterdir()) == []


def test_audit_log_path_follows_the_windows_zip_layout(tmp_path: Path):
    from commandpilot.settings.paths import audit_log_path

    exe = tmp_path / "CommandPilot" / "CommandPilot.exe"
    loc = resolve_locations(frozen=True, platform="win32", exe_path=exe, environ={}, home=tmp_path / "home")
    assert audit_log_path(loc) == exe.parent / "data" / "audit" / "audit.jsonl"
