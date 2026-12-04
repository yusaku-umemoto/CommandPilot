"""作業記録を、作業の記録の退避（REQ-61、ADR-0034）の対象として数えることと、消さずに残すかどうかの判定。

- 対象：``data/tasks/`` の直下の、作業の ID の形（``T\\d{8}-\\d{6}-[a-z0-9]{4}``）の ``.jsonl``。戻す操作で名前がぶつかったときに付ける番号つきの名前
  （``ID (2).jsonl``）も対象にする（対象にしないと、戻した写しを二度と消せなくなる）。シンボリックリンク・ファイルでない物・``.lock`` は入れない
- 残す判定（``keep_code``）は上から順に見て、最初に当たったもので決める
  1. 読めない（OS の誤り・UTF-8 でない・JSON のオブジェクトでない行がある）：``unreadable_record``
  2. 「記録を閉じた」（``task_closed``）が無く、送れたか不明の行がある：``delivery_unknown``（数え方は再起動の後の表示と同じ ``unfinished.collect_sent``）
  3. 終わりの記録（``task_finished``・``task_closed``・``pilot_call_finished``）が無い：``unfinished_task``
  4. どれにも当たらなければ、消してよい（None）
  再起動の後の表示は機器を調べる作業だけを「終わっていない作業」にするが、退避はそれより安全側（作業の種類によらず、終わりの記録が無ければ残す）
- ZIP の中の名前（``data/…``・``logs/…``）の付け方は ``archive_name``。画面の使用中の印も同じ名前を使う
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Final

from commandpilot.tasks.record import TASK_ID_PATTERN, TASKS_DIR_NAME
from commandpilot.tasks.unfinished import EVENT_CLOSED, EVENT_FINISHED, has_delivery_unknown

CODE_AUDIT_LOG: Final = "audit_log"
CODE_DELIVERY_UNKNOWN: Final = "delivery_unknown"
CODE_UNFINISHED_TASK: Final = "unfinished_task"
CODE_UNREADABLE_RECORD: Final = "unreadable_record"
KEEP_CODES: Final = (CODE_AUDIT_LOG, CODE_DELIVERY_UNKNOWN, CODE_UNFINISHED_TASK, CODE_UNREADABLE_RECORD)

EVENT_PILOT_CALL_FINISHED: Final = "pilot_call_finished"  # 他のソフトから呼ばれた調べものの、呼び出しごとの記録の最後の行
END_EVENTS: Final = (EVENT_FINISHED, EVENT_CLOSED, EVENT_PILOT_CALL_FINISHED)

SUFFIX: Final = ".jsonl"
DATA_PREFIX: Final = "data"
LOGS_PREFIX: Final = "logs"
AUDIT_ARCNAME: Final = "data/audit/audit.jsonl"

_TASK_FILE = re.compile(TASK_ID_PATTERN.pattern + r"( \(\d+\))?" + re.escape(SUFFIX))


def is_task_file_name(name: str) -> bool:
    """作業記録のファイル名か（ID の形、または番号つき）。"""
    return _TASK_FILE.fullmatch(name) is not None


def list_task_files(data_dir: Path) -> list[Path]:
    """``data/tasks/`` の直下の作業記録を名前順に返す。フォルダが無い・読めなければ空。"""
    directory = data_dir / TASKS_DIR_NAME
    try:
        with os.scandir(directory) as entries:
            names = sorted(entry.name for entry in entries if is_task_file_name(entry.name))
    except OSError:
        return []
    found: list[Path] = []
    for name in names:
        path = directory / name
        try:
            if path.is_file() and not path.is_symlink():
                found.append(path)
        except OSError:
            continue
    return found


def task_arcname(name: str) -> str:
    return f"{DATA_PREFIX}/{TASKS_DIR_NAME}/{name}"


def archive_name(path: Path, data_dir: Path) -> str:
    """ZIP の中の相対の名前。データのフォルダの中は ``data/<相対>``、外は ``logs/<ファイル名>``（内か外かは実際のパスで比べる）。"""
    try:
        relative = path.resolve().relative_to(data_dir.resolve())
    except (ValueError, OSError):
        return f"{LOGS_PREFIX}/{path.name}"
    return "/".join((DATA_PREFIX, *relative.parts))


def _read_rows(path: Path) -> list[dict[str, Any]] | None:
    """作業記録の行。読めなければ None。"""
    try:
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    rows: list[dict[str, Any]] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except (ValueError, RecursionError):
            return None
        if not isinstance(item, dict):
            return None
        rows.append(item)
    return rows


def keep_code(path: Path) -> str | None:
    """この作業記録を ``records-delete`` で消さずに残す理由の code。消してよければ None。"""
    rows = _read_rows(path)
    if rows is None:
        return CODE_UNREADABLE_RECORD
    kinds = {row["type"] for row in rows if isinstance(row.get("type"), str)}
    if EVENT_CLOSED not in kinds and has_delivery_unknown(rows):
        return CODE_DELIVERY_UNKNOWN
    if not any(kind in kinds for kind in END_EVENTS):
        return CODE_UNFINISHED_TASK
    return None
