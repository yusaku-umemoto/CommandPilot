"""②（注釈付きログ）の1行の形（ADR-0008 決定1）。1行1件の JSON。

項目の名前は作業記録（ADR-0022）と同じ流儀：時刻は ``at``、件の種類は ``kind``、送った人は ``by``、
AI の欄は ``task``（作業の ID）と ``step``（手順の番号）。時刻はタイムゾーン付き（``2026-11-15T10:23:45.123+09:00``）。
端末ログには伏せ字をかけない（ADR-0008 決定4）。
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Final

KIND_CONNECT: Final = "connect"
KIND_DISCONNECT: Final = "disconnect"
KIND_SEND: Final = "send"
KIND_PASSWORD_INPUT: Final = "password_input"
KIND_PAGER_ANSWER: Final = "pager_answer"
KIND_END_MARKER: Final = "end_marker"
KIND_LOG_GAP: Final = "log_gap"
KIND_NOTICE: Final = "notice"
KIND_LOG_PAUSED: Final = "log_paused"  # 人が端末ログを一時停止していた時間（再開・切り替え・切断のときに1行。REQ-31）
KIND_LOG_SWITCHED: Final = "log_switched"  # 古い②の最後の行：ログのファイルを切り替えた（新しい①の名前。REQ-31）
KIND_LOGIN_SEND: Final = "login_send"  # 自動ログイン・特権のパスワードで秘密を送った（何を送ったかだけ。秘密の文字は書かない。REQ-23）

# 送った人
BY_HUMAN: Final = "human"
BY_AI: Final = "ai"
BY_REGISTERED: Final = "registered"
BY_PASTE: Final = "paste"
BY_AUTO: Final = "auto"  # 自動ログイン（login_send の行だけで使う）
SENDERS: Final = (BY_HUMAN, BY_AI, BY_REGISTERED, BY_PASTE)

PASSWORD_INPUT_NOTE: Final = "パスワードを入力（記録しない）"
# 何を送ったか → 注釈の文（誰の判断かを含む）。送った文字そのものは書かない
LOGIN_SEND_NOTES: Final = {
    "username": "ユーザー名を送った（自動ログイン）",
    "password": "パスワードを送った（自動ログイン）",
    "enable": "enable パスワードを送信した（ユーザーが選択）",
}


def iso_time(when: datetime) -> str:
    """タイムゾーン付き・ミリ秒までの時刻。"""
    if when.tzinfo is None:
        raise ValueError("時刻にタイムゾーンが要る")
    return when.isoformat(timespec="milliseconds")


def utc_offset_text(when: datetime) -> str:
    """``+09:00`` の形のタイムゾーン。"""
    return iso_time(when)[-6:]


def dump(record: dict[str, Any]) -> bytes:
    """1件を JSON の1行（改行つき・UTF-8）にする。日本語はそのまま書く。"""
    return (json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8", errors="replace")


def connect(at: datetime, *, device_name: str, kind: str, host: str, port: int | None, encoding: str,
            raw_file: str, continued_from: str | None = None) -> dict[str, Any]:
    """最初の行。ログのファイルを切り替えた後の②の最初の行には、前の①の名前を continued_from に入れる（REQ-31）。"""
    record: dict[str, Any] = {
        "at": iso_time(at),
        "kind": KIND_CONNECT,
        "device_name": device_name,
        "method": kind,
        "host": host,
        "port": port,
        "encoding": encoding,
        "raw_log": raw_file,
        "timezone": utc_offset_text(at),
    }
    if continued_from is not None:
        record["continued_from"] = continued_from
    return record


def disconnect(at: datetime, reason: str, message: str = "") -> dict[str, Any]:
    return {"at": iso_time(at), "kind": KIND_DISCONNECT, "reason": reason, "message": message}


def send(at: datetime, by: str, text: str, *, first_at: datetime | None = None,
         task: str | None = None, step: int | None = None, name: str | None = None) -> dict[str, Any]:
    """送った文字と誰が送ったか。登録コマンドの行（``registered``）には、登録コマンドの名前を ``name`` に入れる（REQ-26。ほかの行の形は変えない）。``ai`` の行には作業の ID と手順の番号の欄を置く（中身は後の依頼書。今は空）。

    人の打鍵は、まとめた最初の打鍵の時刻を ``first_at`` に入れる（``at`` はその件を書き終えた時刻）。
    """
    if by not in SENDERS:
        raise ValueError(f"送った人が違う: {by!r}")
    record: dict[str, Any] = {"at": iso_time(at), "kind": KIND_SEND, "by": by, "text": text}
    if first_at is not None:
        record["first_at"] = iso_time(first_at)
    if by == BY_AI:
        record["task"] = task
        record["step"] = step
    if name is not None and by == BY_REGISTERED:
        record["name"] = name
    return record


def password_input(at: datetime, by: str = BY_HUMAN) -> dict[str, Any]:
    """パスワードの入力中の打鍵は記録しない。この1件だけを残す。"""
    return {"at": iso_time(at), "kind": KIND_PASSWORD_INPUT, "by": by, "note": PASSWORD_INPUT_NOTE}


def login_send(at: datetime, what: str) -> dict[str, Any]:
    """自動ログイン・特権のパスワードで秘密を送った。中身は「何を送ったか」と「誰の判断か」（自動・人）だけ。"""
    if what not in LOGIN_SEND_NOTES:
        raise ValueError(f"送ったものの名前が違う: {what!r}")
    by = BY_HUMAN if what == "enable" else BY_AUTO
    return {"at": iso_time(at), "kind": KIND_LOGIN_SEND, "what": what, "by": by, "note": LOGIN_SEND_NOTES[what]}


def pager_answer(at: datetime, answer: str, by: str, *, task: str | None = None, step: int | None = None) -> dict[str, Any]:
    """欄の形だけ（書く処理は後の依頼書。ADR-0012）。"""
    return {"at": iso_time(at), "kind": KIND_PAGER_ANSWER, "by": by, "answer": answer, "task": task, "step": step}


def end_marker(at: datetime, marker: str, *, task: str | None = None, step: int | None = None) -> dict[str, Any]:
    """欄の形だけ（書く処理は後の依頼書。ADR-0011）。"""
    return {"at": iso_time(at), "kind": KIND_END_MARKER, "marker": marker, "task": task, "step": step}


def log_gap(at: datetime, start: datetime, end: datetime, reason: str = "") -> dict[str, Any]:
    """書けなかった時間の始めと終わり。"""
    return {"at": iso_time(at), "kind": KIND_LOG_GAP, "start": iso_time(start), "end": iso_time(end), "reason": reason}


def notice(at: datetime, event: str, reason: str, message: str) -> dict[str, Any]:
    """知らせの事件（送信を止めた・再開した など）の写し。説明の文には送った文字は入っていない。"""
    return {"at": iso_time(at), "kind": KIND_NOTICE, "event": event, "reason": reason, "message": message}


PAUSE_REASON_HUMAN: Final = "人が止めた"


def log_paused(at: datetime, start: datetime, end: datetime, reason: str = PAUSE_REASON_HUMAN) -> dict[str, Any]:
    """人が端末ログを止めていた時間（何時から何時まで、誰が止めたか）。"""
    return {"at": iso_time(at), "kind": KIND_LOG_PAUSED, "start": iso_time(start), "end": iso_time(end), "reason": reason}


def log_switched(at: datetime, new_raw_file: str) -> dict[str, Any]:
    """古い②の最後の行。続きは新しいファイルへ書く。"""
    return {"at": iso_time(at), "kind": KIND_LOG_SWITCHED, "raw_log": new_raw_file}
