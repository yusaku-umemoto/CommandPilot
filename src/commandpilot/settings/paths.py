"""設定とデータの置き場所を決める（ADR-0005 決定2）。

- Windows の zip 版（凍結した exe）: exe の隣の ``settings\\`` と ``data\\``
- Mac の ``.app``（凍結した exe）: ``~/Library/Application Support/CommandPilot/``（設定はその直下、データは ``data/``）
- 開発（凍結していない）: 環境変数 ``COMMANDPILOT_DATA`` の下。なければ Mac と同じ場所（どの OS でも）

場所を返す処理はフォルダを作らない。書けるかの確認（``ensure_writable``）だけがフォルダを作る。
書けないときは場所と理由を出して止め、別の場所へは書かない。
"""

from __future__ import annotations

import os
import sys
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

ENV_DATA = "COMMANDPILOT_DATA"
CONFIG_FILE_NAME = "config.toml"


class LocationError(Exception):
    """置き場所が使えない。場所と理由を持つ。"""

    def __init__(self, path: Path, reason: str) -> None:
        self.path = path
        self.reason = reason
        super().__init__(f"書けません: {path}（{reason}）")


@dataclass(frozen=True)
class Locations:
    """設定のフォルダ・設定ファイル・データのフォルダ。"""

    settings_dir: Path
    config_file: Path
    data_dir: Path


def _mac_style_base(home: Path) -> Path:
    return home / "Library" / "Application Support" / "CommandPilot"


def resolve_locations(
    *,
    frozen: bool | None = None,
    environ: Mapping[str, str] | None = None,
    platform: str | None = None,
    exe_path: Path | str | None = None,
    home: Path | str | None = None,
) -> Locations:
    """置き場所を返す（フォルダは作らない）。引数は差し替え用。省略すると今の実行の値を使う。"""
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if environ is None:
        environ = os.environ
    if platform is None:
        platform = sys.platform
    home_path = Path(home) if home is not None else Path.home()

    if frozen and platform.startswith("win"):
        # 凍結した exe は環境変数を見ない。exe の隣に置く
        exe = Path(exe_path) if exe_path is not None else Path(sys.executable)
        exe_dir = Path(os.path.abspath(exe)).parent
        settings_dir = exe_dir / "settings"
        return Locations(settings_dir, settings_dir / CONFIG_FILE_NAME, exe_dir / "data")

    if frozen:
        base = _mac_style_base(home_path)
    else:
        env_value = environ.get(ENV_DATA, "")
        if env_value.strip():
            base = Path(os.path.abspath(os.path.expanduser(env_value)))
        else:
            base = _mac_style_base(home_path)
    return Locations(base, base / CONFIG_FILE_NAME, base / "data")


LOG_DIR_NAME = "logs"


def terminal_log_directory(locations: Locations, configured: str = "", *, home: Path | str | None = None) -> Path:
    """端末ログ（ADR-0008）の置き場所（フォルダは作らない）。

    設定（``[comfort] terminal_log_dir``）が空なら、データのフォルダの下の ``logs``。そうでなければ設定の値
    （先頭の ``~`` はホームのフォルダに直す）。端末ログの部品は設定ファイルを読まず、ここで決めた値を受け取る。
    """
    if not configured:
        return locations.data_dir / LOG_DIR_NAME
    if home is not None and (configured == "~" or configured.startswith(("~/", "~\\"))):
        return Path(home) / configured[2:] if len(configured) > 1 else Path(home)
    return Path(os.path.expanduser(configured))


KNOWN_HOSTS_NAME = "known_hosts.json"


def known_hosts_path(locations: Locations) -> Path:
    """SSH のホスト鍵の記録 known_hosts.json の場所（データのフォルダの直下。フォルダは作らない。ADR-0005 決定2）。

    OS の known_hosts は読まない。端末の部品は設定を読まず、ここで決めた場所を受け取る。
    """
    return locations.data_dir / KNOWN_HOSTS_NAME


AUDIT_DIR_NAME = "audit"
AUDIT_FILE_NAME = "audit.jsonl"


def audit_log_path(locations: Locations) -> Path:
    """監査ログ（追記だけ。ハッシュの連鎖）の場所：データのフォルダの下の ``audit/audit.jsonl``（フォルダは作らない。書く口が作る。ADR-0005 決定2）。"""
    return locations.data_dir / AUDIT_DIR_NAME / AUDIT_FILE_NAME


def ensure_writable(directory: Path) -> None:
    """フォルダを作り、試しのファイルを書いて消す。できなければ ``LocationError``。"""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / f".write-test-{uuid.uuid4().hex}"
        probe.write_bytes(b"")
        probe.unlink()
    except OSError as exc:
        reason = exc.strerror or type(exc).__name__
        raise LocationError(directory, reason) from exc
