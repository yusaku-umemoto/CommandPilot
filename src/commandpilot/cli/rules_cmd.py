"""``rules check``：コマンドの分類を確かめる口（REQ-36）。読むだけで、機器にも LLM にも監査ログにも送信の口にもつなげない。

``rules check "<コマンド>"`` は1行を、``rules check --file <ファイル>`` は1行1コマンドのファイルをまとめて分類する
（一覧を育てるときに使う。空の行と ``#`` で始まる行は飛ばす）。管理の経路は、省略か ``--mgmt unknown`` なら「分からない」（安全側）。
分かっているときは ``--mgmt-if`` と ``--mgmt-address``（何度でも）・``--mgmt-gateway`` で渡す。

終了コード：0 分類できた／1 利用者の追加に誤りがあった（分類は出す）か、既定の一覧が壊れていた／2 引数の誤りか、ファイルを読めない。
"""

from __future__ import annotations

import argparse
import ipaddress
from pathlib import Path
from typing import TextIO

from dataclasses import replace

from commandpilot.cli import edit_common, render_rules
from commandpilot.cli.exit_codes import ExitCode
from commandpilot.cli.render_audit import safe
from commandpilot.safety.classify import UNKNOWN_MANAGEMENT, ManagementPath, RuleFormatError, classify, load_rules
from commandpilot.safety.classify.loader import SUPPORTED_OS
from commandpilot.safety.protected import guard, rules_view
from commandpilot.settings.config import ConfigError
from commandpilot.settings.devices.store import DevicesFileError
from commandpilot.settings.paths import Locations

USER_RULES_DIR_NAME = "user-rules"
MAX_FILE_BYTES = 2 * 1024 * 1024


class _Rejected(Exception):
    pass


def _ip(text: str, label: str) -> str:
    try:
        return str(ipaddress.ip_address(text.strip()))
    except ValueError as exc:
        raise _Rejected(f"{label} は IP アドレスではありません: {safe(text)}") from exc


def _management(args: argparse.Namespace) -> ManagementPath:
    given = bool(args.mgmt_if or args.mgmt_address or args.mgmt_gateway)
    if args.mgmt == "unknown":
        if given:
            raise _Rejected("--mgmt unknown と、--mgmt-if・--mgmt-address・--mgmt-gateway は一緒に指定できません")
        return UNKNOWN_MANAGEMENT
    if not given:
        return UNKNOWN_MANAGEMENT
    if not args.mgmt_if:
        raise _Rejected("管理の経路を渡すときは --mgmt-if（接続元へ向かう IF の名前）が要ります")
    return ManagementPath(
        known=True,
        interface=args.mgmt_if,
        addresses=tuple(_ip(item, "--mgmt-address") for item in args.mgmt_address or ()),
        gateway=_ip(args.mgmt_gateway, "--mgmt-gateway") if args.mgmt_gateway else None,
    )


def _read_lines(path: Path) -> list[tuple[int, str]]:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            raise _Rejected(f"ファイルが大きすぎます（{MAX_FILE_BYTES // 1024 // 1024} MB まで）: {safe(str(path))}")
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _Rejected(f"UTF-8 の文字として読めません: {safe(str(path))}") from exc
    except OSError as exc:
        raise _Rejected(f"ファイルを読めません: {safe(str(path))}（{safe(str(exc))}）") from exc
    lines = []
    for number, raw in enumerate(text.split("\n"), start=1):
        line = raw.rstrip("\r")
        if line.strip() and not line.lstrip().startswith("#"):
            lines.append((number, line))
    return lines


def _effective_overrides(locations: Locations, os_kind: str):  # noqa: ANN202
    """今効いている分類の上書き（読むだけ）と、ファイルの形の誤り。設定ファイルが読めないときは、上書きなし（同梱の分類のまま＝厳しい側）。"""
    try:
        effective = guard.load_effective(edit_common.protected_paths(locations))
    except (ConfigError, DevicesFileError):
        return (), ()
    return effective.rule_overrides(os_kind), effective.rules_file_errors


def run_overrides(args: argparse.Namespace, locations: Locations, out: TextIO, err: TextIO) -> int:
    """``rules overrides``：分類の上書きの一覧（効いているもの・確かめ待ち・使えないもの）。読むだけ。"""
    if args.os not in SUPPORTED_OS:
        print(f"この OS の一覧はまだありません（使えるのは {'・'.join(SUPPORTED_OS)}）: {safe(args.os)}", file=err)
        return int(ExitCode.REJECTED)
    try:
        state = rules_view.rule_overrides_state(edit_common.protected_paths(locations), args.os)
    except rules_view.RulesViewError as exc:
        print(safe(exc.message), file=err)
        return int(ExitCode.ANOMALY)
    print(render_rules.render_overrides_json(state) if getattr(args, "json", False) else render_rules.render_overrides(state), file=out)
    return int(ExitCode.ANOMALY) if state["errors"] else int(ExitCode.OK)


def run(args: argparse.Namespace, locations: Locations, out: TextIO, err: TextIO) -> int:
    """``rules check``（と ``rules overrides``）。"""
    if getattr(args, "rules_command", "check") == "overrides":
        return run_overrides(args, locations, out, err)
    try:
        if (args.line is None) == (args.file is None):
            raise _Rejected("コマンドか --file のどちらか1つを指定してください")
        if args.os not in SUPPORTED_OS:
            raise _Rejected(f"この OS の一覧はまだありません（使えるのは {'・'.join(SUPPORTED_OS)}）: {safe(args.os)}")
        management = _management(args)
        lines = _read_lines(Path(args.file)) if args.file is not None else []
    except _Rejected as exc:
        print(exc, file=err)
        return int(ExitCode.REJECTED)
    overrides, file_errors = _effective_overrides(locations, args.os)  # REQ-84：今効いている分類の上書き
    try:
        rules = load_rules(args.os, user_rules_dir=locations.settings_dir / USER_RULES_DIR_NAME, overrides=overrides)
        if file_errors:
            rules = replace(rules, user_errors=(*rules.user_errors, *file_errors))
    except RuleFormatError as exc:
        print(f"既定の分類の一覧が壊れています: {safe(str(exc))}", file=err)
        return int(ExitCode.ANOMALY)
    except ModuleNotFoundError as exc:
        print(f"分類の一覧を読むライブラリ（PyYAML）が入っていません: {safe(str(exc))}", file=err)
        return int(ExitCode.ANOMALY)
    if args.file is not None:
        results = [(number, classify(line, rules=rules, management=management)) for number, line in lines]
        print(render_rules.render_file_json(results, rules.user_errors) if args.json else render_rules.render_file(results), file=out)
    else:
        result = classify(args.line, rules=rules, management=management)
        print(render_rules.render_one_json(result, rules.user_errors) if args.json else render_rules.render_one(result), file=out)
    if rules.user_errors:
        print(render_rules.render_user_rule_errors(rules.user_errors), file=err)
        return int(ExitCode.ANOMALY)
    return int(ExitCode.OK)
