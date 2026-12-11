"""監査ログの鎖（ADR-0022 決定2。ConvoyPilot の core/evidence/audit.py から写し、追記だけの JSONL に書き直した）。

1行が1件。各行は前の行のハッシュを含めた鎖になっていて、途中の行の書き換え・削除・入れ替えは `verify_audit_log` が見つける。
鎖のハッシュの計算式は写し元のまま：``sha256(前の行の hash の ASCII ＋ 記録の正準形の UTF-8)``。最初の行の前は 0 を64個並べた値。

- 書く口は `AuditLog.record` の1つだけ。消す口・書き換える口は無い（ファイルは O_APPEND で開き、書くだけ）
- 書く前に、kind・欄・入口を表（kinds.py）で確かめる。秘密の欄名は断る。誤りの文に値は入れない
- 同時に書いても通し番号が重ならないよう、同じプロセスの鍵とファイルの鍵（隣の ``audit.lock``）を取ってから、
  最後の行を確かめて追記する。最後の行が読めないときは、鎖を壊さないよう追記しない（`chain_broken`）

限界：最後の行（何行でも）を消したときと、ファイルごと消したときは、鎖だけでは見つけられない（後ろに続く行が無いため）。
別に控えた最後のハッシュを `expect_head` に渡せば見つけられる（CLI からは使わない）。
"""

from __future__ import annotations

import getpass
import json
import os
import threading
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from commandpilot.safety.audit import kinds
from commandpilot.safety.audit.canonical import canonical_str, sha256_hex
from commandpilot.safety.audit.errors import AuditError
from commandpilot.settings import file_lock

GENESIS_PREV_HASH = "0" * 64
BROKEN_KINDS = ("unreadable", "not_canonical", "seq_gap", "hash_mismatch", "prev_hash_mismatch", "incomplete")

_LINE_KEYS = frozenset({"seq", "record_id", "at", "kind", "actor", "task_id", "payload", "prev_hash", "hash"})
_MAX_SEQ_DIGITS = 18
_THREAD_LOCKS: dict[str, threading.Lock] = {}
_THREAD_LOCKS_GUARD = threading.Lock()


@dataclass(frozen=True)
class AuditRecord:
    """書いた1行。"""

    seq: int
    record_id: str
    at: str
    kind: str
    os_user: str
    entrance: str
    task_id: str | None
    payload: Mapping[str, Any]
    record_json: str  # ハッシュを取った部分（prev_hash と hash を除いた正準形）
    prev_hash: str
    hash: str
    line: str  # ファイルに書いた1行（改行を除く）


@dataclass(frozen=True)
class AuditEntry:
    """一覧用に読んだ1行（ハッシュは確かめていない）。"""

    line: int  # ファイルの1行目を 1 とする行の番号
    seq: int
    record_id: str
    at: str
    kind: str
    os_user: str
    entrance: str
    task_id: str | None
    payload: Mapping[str, Any]


@dataclass(frozen=True)
class AuditReading:
    entries: tuple[AuditEntry, ...]
    unreadable_lines: tuple[int, ...]  # 読めなかった行の番号


@dataclass(frozen=True)
class AuditHead:
    seq: int
    hash: str


@dataclass(frozen=True)
class AuditChainResult:
    status: str  # ok／broken
    records: int  # ファイルの行数
    first_broken_line: int | None  # 切れた行の番号（1行目が 1）
    broken_kind: str | None  # BROKEN_KINDS のどれか
    expect_found: bool | None  # expect_head を渡したとき、その hash がファイルの中にあったか


def chain_hash(prev_hash: str, record_json: str) -> str:
    """鎖のハッシュ（``sha256(prev_hash の ASCII ＋ record_json の UTF-8)`` の16進）。"""
    return sha256_hex(prev_hash.encode("ascii") + record_json.encode("utf-8"))


def iso_ms(moment: datetime) -> str:
    """タイムゾーン付きのミリ秒までの日時（例 2026-11-16T10:00:00.000+09:00）。"""
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("監査ログの日時はタイムゾーン付きにする")
    return moment.isoformat(timespec="milliseconds")


def _default_now() -> datetime:
    return datetime.now().astimezone()


def _default_os_user() -> str:
    try:
        name = getpass.getuser()
    except (OSError, KeyError, ImportError):
        return "unknown"
    return name if isinstance(name, str) and name else "unknown"


def _reason(exc: OSError) -> str:
    return exc.strerror or type(exc).__name__


# ---------------------------------------------------------------- 鍵


def _thread_lock(path: Path) -> threading.Lock:
    key = os.path.abspath(path)
    with _THREAD_LOCKS_GUARD:
        return _THREAD_LOCKS.setdefault(key, threading.Lock())


@contextmanager
def _exclusive(path: Path, *, writing: bool) -> Iterator[None]:
    """同じプロセスの鍵と、隣の ``audit.lock`` のファイルの鍵を取る。

    読むとき（writing=False）は、フォルダーがあるときだけ取る（書きかけの行を「切れている」と見誤らないため）。取れなければ取らずに読む。
    """
    with _thread_lock(path):
        lock_path = path.with_suffix(".lock")
        handle = None
        try:
            if writing:
                path.parent.mkdir(parents=True, exist_ok=True)
            if writing or path.parent.is_dir():
                handle = open(lock_path, "a+b")  # noqa: SIM115 - 下で閉じる
        except OSError as exc:
            if writing:
                raise AuditError("write_failed", f"{path}: 監査ログのロックを開けません（{_reason(exc)}）") from None
            handle = None
        try:
            locked = False
            if handle is not None:
                try:
                    file_lock.lock(handle)
                    locked = True
                except OSError as exc:
                    if writing:
                        raise AuditError("write_failed", f"{path}: 監査ログをロックできません（{_reason(exc)}）") from None
            try:
                yield
            finally:
                if locked and handle is not None:
                    file_lock.unlock(handle)
        finally:
            if handle is not None:
                handle.close()


# ---------------------------------------------------------------- 1行を読む


def _shape(obj: object) -> dict[str, Any] | None:
    """行として正しい形（項目がそろい、型が合う）なら辞書を返す。"""
    if not isinstance(obj, dict) or set(obj) != _LINE_KEYS:
        return None
    actor = obj["actor"]
    ok = (
        isinstance(obj["seq"], str) and obj["seq"].isascii() and obj["seq"].isdigit()
        and len(obj["seq"]) <= _MAX_SEQ_DIGITS  # 桁数に上限（巨大な数字で int への変換が落ちないように）
        and isinstance(obj["record_id"], str) and isinstance(obj["at"], str) and isinstance(obj["kind"], str)
        and isinstance(actor, dict) and set(actor) == {"os_user", "entrance"}
        and isinstance(actor["os_user"], str) and isinstance(actor["entrance"], str)
        and (obj["task_id"] is None or isinstance(obj["task_id"], str))
        and isinstance(obj["payload"], dict)
        and isinstance(obj["prev_hash"], str) and obj["prev_hash"].isascii()
        and isinstance(obj["hash"], str)
    )
    return obj if ok else None


def _parse(raw: bytes) -> tuple[str, dict[str, Any]] | None:
    """1行（改行なし）を UTF-8 と JSON として読み、形が合えば (文字, 辞書)。"""
    try:
        text = raw.decode("utf-8")
        obj = _shape(json.loads(text))
    except (UnicodeDecodeError, ValueError, RecursionError):  # 入れ子が深すぎる行も、読めない行として扱う
        return None
    return None if obj is None else (text, obj)


def _record_part(obj: Mapping[str, Any]) -> str:
    return canonical_str({k: v for k, v in obj.items() if k not in ("prev_hash", "hash")}, strict=False)


_CANON_ERRORS = (RecursionError, ValueError, TypeError, UnicodeError)


def _canonical_or_none(obj: Mapping[str, Any]) -> str | None:
    """行の正準形。作れない（入れ子が深すぎるなど）ときは None（読めない行として扱う）。"""
    try:
        return canonical_str(obj, strict=False)
    except _CANON_ERRORS:
        return None


def _shallow(value: object, limit: int = 8) -> bool:
    """入れ子が limit 段までか（表の欄の値は、文字の並びまでで1段。一覧の表示・JSON が深い入れ子で落ちないように）。"""
    stack: list[tuple[object, int]] = [(value, 0)]
    while stack:
        item, depth = stack.pop()
        if isinstance(item, dict):
            children = list(item.values())
        elif isinstance(item, list):
            children = item
        else:
            continue
        if depth >= limit:
            return False
        stack.extend((child, depth + 1) for child in children)
    return True


def _encodable(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _hash_matches(obj: Mapping[str, Any]) -> bool:
    """行の hash が、prev_hash と記録の正準形から計算した値と同じか。計算できないときは False。"""
    try:
        return chain_hash(obj["prev_hash"], _record_part(obj)) == obj["hash"]
    except _CANON_ERRORS:
        return False


def _split_lines(data: bytes) -> tuple[list[bytes], bool]:
    """(行のリスト, 最後が改行で終わっているか)。空のファイルは ([], True)。"""
    if not data:
        return [], True
    parts = data.split(b"\n")
    if data.endswith(b"\n"):
        return parts[:-1], True
    return parts, False


def _read_bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise AuditError("read_failed", f"{path}: 監査ログを読めません（{_reason(exc)}）") from None


# ---------------------------------------------------------------- 読む口


def verify_audit_log(path: Path, *, expect_head: str | None = None) -> AuditChainResult:
    """1行目から計算し直し、最初に合わなかった行の番号と種類を返す。ファイルが無い・空なら ok（0 行）。

    1行ごとに次の順で見る：UTF-8 と JSON で読める・項目がそろっている（unreadable）→ 正準形の文字と1文字も違わない
    （not_canonical。空白を足すなどの書き換えを見つける）→ seq が順に続いている（seq_gap）→ hash が合う（hash_mismatch）
    → prev_hash が前の行の hash と合う（prev_hash_mismatch）。最後が改行で終わっていなければ incomplete。
    """
    return verify_audit_data(read_audit_bytes(path), expect_head=expect_head)


def read_audit_bytes(path: Path) -> bytes:
    """監査ログのファイルの中身を、書きかけの行を見ないよう鍵を取って1回読む（無ければ空）。
    同じ中身から ``verify_audit_data``・``read_audit_data`` で確かめ・一覧を作れる（同じファイルを2回読まないため）。"""
    path = Path(path)
    with _exclusive(path, writing=False):
        return _read_bytes(path) or b""


def verify_audit_data(data: bytes, *, expect_head: str | None = None) -> AuditChainResult:
    """``verify_audit_log`` の、読んだ中身を渡す形。"""
    lines, terminated = _split_lines(data)
    broken_line: int | None = None
    broken_kind: str | None = None
    expected_seq = 1
    prev = GENESIS_PREV_HASH
    hashes: set[str] = set()
    for number, raw in enumerate(lines, start=1):
        parsed = _parse(raw)
        if parsed is not None:
            hashes.add(parsed[1]["hash"])
        if broken_kind is not None:
            continue  # 控えの hash を探すため、最後まで読む
        if number == len(lines) and not terminated:
            broken_line, broken_kind = number, "incomplete"
            continue
        if parsed is None:
            broken_line, broken_kind = number, "unreadable"
            continue
        text, obj = parsed
        canonical = _canonical_or_none(obj)
        if canonical is None:
            broken_line, broken_kind = number, "unreadable"
        elif canonical != text:
            broken_line, broken_kind = number, "not_canonical"
        elif int(obj["seq"]) != expected_seq:
            broken_line, broken_kind = number, "seq_gap"
        elif not _hash_matches(obj):
            broken_line, broken_kind = number, "hash_mismatch"
        elif obj["prev_hash"] != prev:
            broken_line, broken_kind = number, "prev_hash_mismatch"
        else:
            prev = obj["hash"]
            expected_seq += 1
    expect_found: bool | None = None
    if expect_head is not None:
        expect_found = expect_head.removeprefix("sha256:") in hashes
    return AuditChainResult(
        status="ok" if broken_kind is None else "broken",
        records=len(lines),
        first_broken_line=broken_line,
        broken_kind=broken_kind,
        expect_found=expect_found,
    )


def read_audit_log(path: Path) -> AuditReading:
    """一覧用に全部の行を読む（ハッシュは確かめない。改ざんの確かめは `verify_audit_log`）。ファイルが無ければ空。"""
    return read_audit_data(read_audit_bytes(path))


def read_audit_data(data: bytes) -> AuditReading:
    """``read_audit_log`` の、読んだ中身を渡す形。"""
    lines, _ = _split_lines(data)
    entries: list[AuditEntry] = []
    unreadable: list[int] = []
    for number, raw in enumerate(lines, start=1):
        parsed = _parse(raw)
        if parsed is None:
            unreadable.append(number)
            continue
        obj = parsed[1]
        canonical = _canonical_or_none(obj)  # 作れない行（入れ子が深すぎる）・UTF-8 にできない文字（対になっていないサロゲート）は読めない行
        if canonical is None or not _encodable(canonical) or not _shallow(obj["payload"]):
            unreadable.append(number)
            continue
        entries.append(AuditEntry(
            line=number, seq=int(obj["seq"]), record_id=obj["record_id"], at=obj["at"], kind=obj["kind"],
            os_user=obj["actor"]["os_user"], entrance=obj["actor"]["entrance"], task_id=obj["task_id"],
            payload=obj["payload"]))
    return AuditReading(tuple(entries), tuple(unreadable))


def _last_line(path: Path) -> bytes | None:
    """最後の行（改行なし）。空のファイルは None。最後が改行で終わっていなければ `chain_broken`。"""
    try:
        with open(path, "rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            if size == 0:
                return None
            handle.seek(size - 1)
            if handle.read(1) != b"\n":
                raise AuditError("chain_broken", f"{path}: 最後の行が改行で終わっていません。鎖を壊さないよう追記しません")
            end = size - 1
            pos = end
            buf = b""
            while True:
                start = max(0, pos - 8192)
                handle.seek(start)
                buf = handle.read(pos - start) + buf
                pos = start
                cut = buf.rfind(b"\n")
                if cut >= 0:
                    return buf[cut + 1:]
                if pos == 0:
                    return buf
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise AuditError("read_failed", f"{path}: 監査ログを読めません（{_reason(exc)}）") from None


def _tail_head(path: Path) -> AuditHead | None:
    """最後の行を確かめて（読める・正準形・hash が合う）、その seq と hash を返す。確かめられなければ `chain_broken`。"""
    raw = _last_line(path)
    if raw is None:
        return None
    parsed = _parse(raw)
    if parsed is None or _canonical_or_none(parsed[1]) != parsed[0] or not _hash_matches(parsed[1]):
        raise AuditError("chain_broken", f"{path}: 最後の行が読めないか、鎖と合いません。鎖を壊さないよう追記しません")
    return AuditHead(seq=int(parsed[1]["seq"]), hash=parsed[1]["hash"])


def audit_head(path: Path) -> AuditHead | None:
    """鎖の先頭（最後の行の `seq` と `hash`）。ファイルが無い・空なら `None`。最後の行が読めなければ `chain_broken`。"""
    path = Path(path)
    with _exclusive(path, writing=False):
        return _tail_head(path)


# ---------------------------------------------------------------- 書く口


class AuditLog:
    """監査ログに書く口。入口（gui・cli・pilot_call）は作るときに決める。時計と OS のユーザーは差し替えられる。"""

    def __init__(self, path: Path, *, entrance: str, now: Callable[[], datetime] | None = None,
                 os_user: Callable[[], str] | None = None) -> None:
        if entrance not in kinds.ENTRANCES:
            raise AuditError("entrance_not_allowed", f"知らない入口です: {entrance!r}（{'・'.join(kinds.ENTRANCES)}）")
        self._path = Path(path)
        self._entrance = entrance
        self._now = now or _default_now
        self._os_user = os_user or _default_os_user

    @property
    def path(self) -> Path:
        return self._path

    @property
    def entrance(self) -> str:
        return self._entrance

    def record(self, kind: str, *, task_id: str | None = None, **fields: Any) -> AuditRecord:
        """1行を追記して、書いた行を返す。検査（kind・秘密の欄・入口・欄）に合わなければ書かずに `AuditError`。"""
        kinds.check_field_names(kind, fields)  # 秘密の欄名を先に断る（unknown_kind もここ）
        kinds.check_entrance(kind, self._entrance)
        payload = kinds.validate_payload(kind, fields)
        if task_id is not None and not isinstance(task_id, str):
            raise TypeError("task_id は文字列か None")
        at = iso_ms(self._now())  # タイムゾーンの無い時計は ValueError
        user = self._os_user()
        if not isinstance(user, str) or not user:
            user = "unknown"
        path = self._path
        with _exclusive(path, writing=True):
            head = _tail_head(path)
            seq = 1 if head is None else head.seq + 1
            prev_hash = GENESIS_PREV_HASH if head is None else head.hash
            record_id = str(uuid.uuid4())
            record = {
                "seq": str(seq),
                "record_id": record_id,
                "at": at,
                "kind": kind,
                "actor": {"os_user": user, "entrance": self._entrance},
                "task_id": task_id,
                "payload": payload,
            }
            record_json = canonical_str(record, strict=False)
            digest = chain_hash(prev_hash, record_json)
            line = canonical_str({**record, "prev_hash": prev_hash, "hash": digest}, strict=False)
            self._append(line)
        return AuditRecord(
            seq=seq, record_id=record_id, at=at, kind=kind, os_user=user, entrance=self._entrance, task_id=task_id,
            payload=payload, record_json=record_json, prev_hash=prev_hash, hash=digest, line=line)

    def _append(self, line: str) -> None:
        """追記だけ（O_APPEND）で1行を1回で書き、fsync する。ファイルの権限は 0o600。"""
        data = (line + "\n").encode("utf-8")
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0)
        try:
            fd = os.open(self._path, flags, 0o600)
            try:
                written = os.write(fd, data)
                if written != len(data):
                    raise OSError(0, "書き込みが途中で止まりました")
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError as exc:
            raise AuditError("write_failed", f"{self._path}: 監査ログに書けません（{_reason(exc)}）") from None
