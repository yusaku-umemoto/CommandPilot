"""設定・データの置き場所と config.toml が使えるかを確かめる。機器にも LLM にも送らない。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from commandpilot.settings.config import ConfigError, load_config
from commandpilot.settings.paths import LocationError, Locations, ensure_writable

SETTINGS_DIR = "settings_dir"
DATA_DIR = "data_dir"
CONFIG_FILE = "config_file"


@dataclass(frozen=True)
class Check:
    """確かめた1項目。``detail`` は合格なら場所、不合格なら理由（場所を含む）。"""

    item: str
    ok: bool
    detail: str


@dataclass(frozen=True)
class SelfcheckResult:
    checks: tuple[Check, ...]

    @property
    def ok(self) -> bool:
        return all(check.ok for check in self.checks)


def _check_dir(item: str, directory: Path) -> Check:
    try:
        ensure_writable(directory)
    except LocationError as exc:
        return Check(item, False, str(exc))
    return Check(item, True, str(directory))


def _check_config(locations: Locations) -> Check:
    path = locations.config_file
    try:
        path.stat()
    except FileNotFoundError:
        return Check(CONFIG_FILE, True, f"無い。既定値で動く（{path}）")
    except OSError as exc:
        # 権限拒否・入出力エラーなどは「無い」ではない。確かめられなかったので不合格にする
        return Check(CONFIG_FILE, False, f"{path}: 確認できません（{exc.strerror or type(exc).__name__}）")
    try:
        load_config(path)
    except ConfigError as exc:
        return Check(CONFIG_FILE, False, str(exc))
    return Check(CONFIG_FILE, True, str(path))


def run_selfcheck(locations: Locations) -> SelfcheckResult:
    """3項目（設定のフォルダ・データのフォルダ・config.toml）を確かめる。無いフォルダは作ってから確かめる。"""
    return SelfcheckResult(
        (
            _check_dir(SETTINGS_DIR, locations.settings_dir),
            _check_dir(DATA_DIR, locations.data_dir),
            _check_config(locations),
        )
    )
