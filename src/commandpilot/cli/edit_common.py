"""CLI の編集コマンド（config set・devices add など。REQ-34）が共有する小さな道具。保護された設定を書く口（safety/protected/operations.py）は import しない
（それを import してよい CLI のファイルは、決めた2つだけ。tests/test_protected_rules.py が見張る）。

- ``protected_paths``：設定・機器一覧・監査ログの場所
- ``cli_audit``：入口 ``cli`` の監査ログ
- ``report``：変更の誤り（``code``・``message``・欄ごとの理由）を端末に出して、終了コードを返す
- ``parse_pairs``：``欄=値`` の並び（``--set`` など）を読む。値は文字のまま持つ（確かめは中核）
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, TextIO

from commandpilot.cli.exit_codes import ExitCode
from commandpilot.cli.render_audit import safe
from commandpilot.safety.audit import AuditLog
from commandpilot.safety.protected.guard import ProtectedPaths
from commandpilot.settings.devices.store import devices_path

# 読み書きできなかった・壊れていた理由（終了コード 1）。ほかは受け付けなかった（終了コード 2）
ANOMALY_CODES = frozenset({"config_error", "devices_error", "commands_error", "write_error", "audit_error", "known_hosts_error"})


def protected_paths(locations) -> ProtectedPaths:  # noqa: ANN001
    from commandpilot.settings.paths import audit_log_path

    return ProtectedPaths(locations.config_file, devices_path(locations), audit_log_path(locations))


def cli_audit(paths: ProtectedPaths) -> AuditLog | None:
    return AuditLog(paths.audit_file, entrance="cli") if paths.audit_file is not None else None


def exit_of(code: str) -> int:
    return int(ExitCode.ANOMALY if code in ANOMALY_CODES else ExitCode.REJECTED)


def report(exc: Any, err: TextIO) -> int:
    """変更の誤り（``code``・``message``・``errors``）を端末の出力に出して、終了コードを返す。文の中の文字は制御文字を逃がす。"""
    print(safe(str(exc.message)), file=err)
    for name, reason in (getattr(exc, "errors", None) or {}).items():
        print(f"  {safe(str(name))}：{safe(str(reason))}", file=err)
    return exit_of(exc.code)


def parse_pairs(items: Sequence[str] | None, what: str) -> dict[str, str]:
    """``欄=値`` の並びを辞書にする。``=`` が無い・同じ欄が2回は ``ValueError``（文に値は入れない）。"""
    result: dict[str, str] = {}
    for item in items or ():
        key, sep, value = item.partition("=")
        key = key.strip()
        if not sep or not key:
            raise ValueError(f"{what} は 欄=値 の形で渡してください")
        if key in result:
            raise ValueError(f"{what} の {key} が2回あります")
        result[key] = value
    return result
