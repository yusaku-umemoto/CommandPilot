"""作業の記録の退避の4つの操作（``commandpilot-cli pilot-call records-list・records-export・records-delete・records-import`` の中身。REQ-61、ADR-0034、合意 v1.2 の12章）。

PartsPilot の「作業の記録の退避」（PartsPilot ADR-0075）から呼ばれる。扱う種類は ``work_records`` だけ（作業記録・端末ログ・監査ログ）。LLM は使わない・機器には接続しない。

**対象**（ADR-0034 決定2）
- 作業記録：``data/tasks/`` の直下の、作業の ID の形の ``.jsonl``（番号つきの名前も。``tasks/archive.py``）
- 端末ログ：今の設定の置き場所（``terminal_log_directory``）の直下で、②の1行目の接続の記録から CommandPilot が書いたと確かめられた組
  （``terminal/logs/pairs.py``）。置き場所を設定で変えていても、その場所の中の端末ログだけ。規則に合わないファイルにはさわらない
- 監査ログ：``data/audit/audit.jsonl``。書き出しには写しを入れる。**消さない**（``audit_log``）
- さわらない：設定のフォルダの全部・``known_hosts.json``・``llm-usage.json``・OS の保管庫・ほかの名前のファイル・使用中の印のフォルダ・``.lock``

**残す**（``records-delete`` で消さず ``kept``。code 付き）：``audit_log``・``delivery_unknown``・``unfinished_task``・``unreadable_record``
（判定は ``tasks/archive.py``）。**使用中**（画面が開いている間に書いているファイル。``tasks/in_use.py`` の印）は消さずに ``in_use``。

**流れ**：依頼を確かめる → 設定を読む → 監査ログの鎖の最後を確かめる → 操作ごとの前の確かめ（出力先・manifest・ZIP）→ ``accepted`` →
本体（書き出し・消す・戻す。排他のロック ``data/records.lock`` を掛ける。一覧は何も変えないのでロックしない）→ 監査ログに1行 → ``result`` か ``error``。
受け付けた後に断ったときも、監査ログに outcome ``rejected`` と code で1行書く（呼んだソフトと correlation_id が分かる前に断った依頼は書かない）。

**戻す作業記録の中身**：ZIP の中身は信用しないデータ。作業記録は書く前に中身（UTF-8・1行ずつ JSON のオブジェクト・出来事の種類の形・
事実の文などの型と長さ・大きさ）を確かめ、合わないものは戻さない（``skipped``）。戻した記録は続けての質問の引き継ぎとして LLM へ渡る調査メモに入るため。

**ファイルの名前を出さない**：標準出力・標準エラー・誤りの文・監査ログに、ファイルの名前もパスも入れない（種類ごとの件数と大きさだけ）。
例外は、書き出しの ``result.files`` にある ZIP のパス。

終了コード：``ok`` は 0、``review``（残した物・使用中・戻せなかった物などがある）は 1、断った・始められなかったは 2、標準入力が閉じられて止めたは 130。

OS が断ったとき（権限・ロックなど）は、そのファイルを数えて続ける：消せなかった物は ``in_use``、戻せなかった物は ``skipped``。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import time
import zipfile
import zlib
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from commandpilot import PRODUCT_NAME, __version__
from commandpilot.pilot_call.records_request import (
    METHOD_DELETE,
    METHOD_TRASH,
    OP_DELETE,
    OP_EXPORT,
    OP_IMPORT,
    OP_LIST,
    RecordsRequest,
)
from commandpilot.safety.audit import AuditError, AuditLog, audit_head
from commandpilot.settings import file_lock
from commandpilot.settings.config import ConfigError, load_config
from commandpilot.settings.paths import Locations, audit_log_path, terminal_log_directory
from commandpilot.tasks import archive
from commandpilot.tasks.in_use import process_alive, read_in_use
from commandpilot.tasks.trash import FAILED, TRASHED, UNAVAILABLE, TrashSystem, trash_file
from commandpilot.terminal.logs import pairs as log_pairs
from commandpilot.terminal.logs.naming import EVENTS_SUFFIX, RAW_SUFFIX

EXIT_OK: Final = 0
EXIT_REVIEW: Final = 1
EXIT_REJECTED: Final = 2
EXIT_INTERRUPTED: Final = 130

OUTCOME_OK: Final = "ok"
OUTCOME_REVIEW: Final = "review"

CATEGORY: Final = "work_records"
SUPPORTED_CATEGORIES: Final = (CATEGORY,)
CODE_CATEGORY_NOT_SUPPORTED: Final = "category_not_supported"

ZIP_NAME: Final = "CommandPilot.zip"
MANIFEST_NAME: Final = "manifest.json"
MANIFEST_SCHEMA: Final = "pilot.records-part"
MANIFEST_SCHEMA_VERSION: Final = "1"
MAX_MANIFEST_BYTES: Final = 16 * 1024 * 1024
CHUNK: Final = 1024 * 1024
LOCK_NAME: Final = "records.lock"
RESTORED_DIR: Final = ("audit", "restored")

KIND_TASK: Final = "task"
KIND_LOG: Final = "log"
KIND_AUDIT: Final = "audit"

# error の code
ERR_SETTINGS_INVALID: Final = "settings_invalid"
ERR_AUDIT_LOG_UNAVAILABLE: Final = "audit_log_unavailable"
ERR_OUTPUT_DIR_INVALID: Final = "output_dir_invalid"
ERR_INPUT_NOT_FOUND: Final = "input_not_found"
ERR_INPUT_INVALID: Final = "input_invalid"
ERR_EXPORT_FAILED: Final = "export_failed"
ERR_STOPPED_BY_CALLER: Final = "stopped_by_caller"
ERR_INTERNAL: Final = "internal_error"

_ERROR_TEXT = {
    ERR_SETTINGS_INVALID: "設定ファイル（config.toml）を読めないため、端末ログの置き場所が決まりません。何も変えていません",
    ERR_AUDIT_LOG_UNAVAILABLE: "監査ログの鎖を確かめられないため（読めない・最後の行が合わない）、始めません。何も変えていません",
    ERR_STOPPED_BY_CALLER: "標準入力が閉じられたため、途中で止めました",
    ERR_EXPORT_FAILED: "ZIP を書けませんでした（作りかけの ZIP は消しました）。元のファイルは消していません",
    ERR_INTERNAL: "データのフォルダの排他のロックを取れませんでした",
}

# 消せない・消さない理由（ファイルごと）
REASON_KEPT: Final = "kept"
REASON_IN_USE: Final = "in_use"
REASON_CHANGED: Final = "changed"
REASON_TRASH_UNAVAILABLE: Final = "trash_unavailable"
_OUTSIDE_MANIFEST: Final = "outside_manifest"  # manifest に無い（組のもう片方が理由になるとき、changed として数える）

_TASK_SUFFIX = archive.SUFFIX

# 戻す作業記録の中身の確かめ（ZIP の中身は信用しないデータ。戻した記録は、続けての質問の引き継ぎ（memo_added の事実の文など）として
# LLM へ渡る調査メモに入るので、形の合わない記録・大きすぎる記録は戻さない）
MAX_TASK_IMPORT_BYTES: Final = 64 * 1024 * 1024  # 作業記録1つの大きさの上限
MAX_TASK_LINE_CHARS: Final = 1024 * 1024  # 1行の長さの上限
MAX_RECORD_TEXT_CHARS: Final = 8_000  # 事実の文・基本情報の中身・依頼の整理の文の長さの上限（調査メモの上限と同じ）
MAX_RECORD_COMMAND_CHARS: Final = 16_000  # 事実の根拠のコマンドの長さの上限（まとめて送った手は「 ; 」でつないである）
_EVENT_TYPE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_NUMBER_AT_END = re.compile(r"(?P<base>.+) \((?P<number>\d+)\)")
_SHA256 = re.compile(r"[0-9a-f]{64}")


# --- 型 ---


@dataclass(frozen=True)
class Item:
    """退避の対象のファイル1つ。"""

    arcname: str  # ZIP の中の名前（data/… か logs/…）
    path: Path
    kind: str
    size: int
    in_use: bool


@dataclass(frozen=True)
class Unit:
    """消す・戻す単位。端末ログの組は、①が先・②が後の2つで1単位。ほかは1つ。"""

    items: tuple[Item, ...]


@dataclass
class ListData:
    count: int = 0
    bytes: int = 0
    deletable: int = 0
    kept: int = 0
    in_use: int = 0
    custom_log_dir: bool = False


@dataclass
class ExportData:
    count: int = 0
    bytes: int = 0
    skipped: int = 0


@dataclass
class DeleteData:
    deleted: int = 0
    kept: Counter[str] = field(default_factory=Counter)
    in_use: int = 0
    trash_unavailable: int = 0
    changed: int = 0

    @property
    def kept_count(self) -> int:
        return sum(self.kept.values())

    @property
    def review(self) -> bool:
        return bool(self.kept_count or self.in_use or self.trash_unavailable or self.changed)


@dataclass
class ImportData:
    """種類ごとの restored・same・renamed・skipped。"""

    categories: dict[str, Counter[str]] = field(default_factory=dict)

    def count(self, category: str, key: str, number: int = 1) -> None:
        self.categories.setdefault(category, Counter())[key] += number

    @property
    def review(self) -> bool:
        return any(table["renamed"] or table["skipped"] for table in self.categories.values())


@dataclass
class RecordsOutcome:
    operation: str
    exit_code: int = EXIT_OK
    outcome: str | None = None
    data: ListData | ExportData | DeleteData | ImportData | None = None
    unsupported: tuple[str, ...] = ()
    selected: bool = True  # 扱う種類（work_records）が頼まれたか
    files: list[str] = field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None
    accepted: bool = False
    notices: list[str] = field(default_factory=list)


class _Rejected(Exception):
    def __init__(self, code: str, message: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.message = message or _ERROR_TEXT.get(code, code)


class _Stopped(Exception):
    pass


# --- 場所・対象 ---


@dataclass(frozen=True)
class Places:
    data_dir: Path
    log_dir: Path
    audit_file: Path

    @property
    def custom_log_dir(self) -> bool:
        try:
            return self.log_dir.resolve() != (self.data_dir / "logs").resolve()
        except OSError:
            return True


def places_of(locations: Locations) -> Places:
    """今の設定から場所を決める。config.toml が読めなければ ``settings_invalid``。"""
    try:
        config = load_config(locations.config_file)
    except ConfigError:
        raise _Rejected(ERR_SETTINGS_INVALID) from None
    return Places(locations.data_dir, terminal_log_directory(locations, config.comfort.terminal_log_dir), audit_log_path(locations))


def _regular_size(path: Path) -> int | None:
    try:
        info = path.lstat()
    except OSError:
        return None
    return info.st_size if stat.S_ISREG(info.st_mode) else None


def scan(places: Places, in_use_names: frozenset[str]) -> list[Unit]:
    """対象を単位ごとに数える（作業記録 → 端末ログの組 → 監査ログ）。残すかどうかの判定はここではしない。"""
    units: list[Unit] = []
    for path in archive.list_task_files(places.data_dir):
        size = _regular_size(path)
        if size is None:
            continue
        name = archive.task_arcname(path.name)
        units.append(Unit((Item(name, path, KIND_TASK, size, name in in_use_names),)))
    for pair in log_pairs.find_pairs(places.log_dir):
        items: list[Item] = []
        for path in pair.files():
            size = _regular_size(path)
            if size is None:
                break
            name = archive.archive_name(path, places.data_dir)
            items.append(Item(name, path, KIND_LOG, size, name in in_use_names))
        else:
            units.append(Unit(tuple(items)))
    audit_size = _regular_size(places.audit_file)
    if audit_size is not None:
        units.append(Unit((Item(archive.AUDIT_ARCNAME, places.audit_file, KIND_AUDIT, audit_size, False),)))
    return units


def keep_code_of(item: Item) -> str | None:
    """この対象を消さずに残す理由の code（消してよければ None）。作業記録はいま読んで決める。"""
    if item.kind == KIND_AUDIT:
        return archive.CODE_AUDIT_LOG
    if item.kind == KIND_TASK:
        return archive.keep_code(item.path)
    return None


def _own_reason(item: Item) -> tuple[str, str | None] | None:
    """使用中の印に載っている物は、残す判定より先に ``in_use``（動いている作業の記録は、読まずに使用中とする）。"""
    if item.in_use:
        return (REASON_IN_USE, None)
    code = keep_code_of(item)
    if code is not None:
        return (REASON_KEPT, code)
    return None


_PRECEDENCE = (REASON_KEPT, REASON_IN_USE, REASON_CHANGED, _OUTSIDE_MANIFEST)


def _strongest(reasons: list[tuple[str, str | None]]) -> tuple[str, str | None]:
    return min(reasons, key=lambda reason: _PRECEDENCE.index(reason[0]))


@contextmanager
def records_lock(data_dir: Path) -> Iterator[None]:
    """``data/records.lock`` の排他のロック（4つの操作が同時に動いても、消す・戻すが重ならない）。待つ。取れなければ OSError。"""
    data_dir.mkdir(parents=True, exist_ok=True)
    handle = open(data_dir / LOCK_NAME, "a+b")  # noqa: SIM115 - 下で閉じる
    try:
        file_lock.lock(handle)
        try:
            yield
        finally:
            file_lock.unlock(handle)
    finally:
        handle.close()


# --- manifest ---


@dataclass(frozen=True)
class ManifestEntry:
    path: str
    category: str
    size: int
    sha256: str


class _ManifestError(Exception):
    pass


def parse_manifest(data: bytes) -> dict[str, ManifestEntry]:
    """manifest.json を確かめて、``path`` → 項目の表にする。形・schema・版・product が違えば ``_ManifestError``。知らないキーは無視する。"""
    try:
        document = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise _ManifestError from None
    if not isinstance(document, dict):
        raise _ManifestError
    if document.get("schema") != MANIFEST_SCHEMA or document.get("schema_version") != MANIFEST_SCHEMA_VERSION:
        raise _ManifestError
    if document.get("product") != PRODUCT_NAME:
        raise _ManifestError
    files = document.get("files")
    if not isinstance(files, list):
        raise _ManifestError
    table: dict[str, ManifestEntry] = {}
    for item in files:
        if not isinstance(item, dict):
            raise _ManifestError
        path, category, size, sha = item.get("path"), item.get("category"), item.get("size"), item.get("sha256")
        if (
            not isinstance(path, str)
            or not path
            or not isinstance(category, str)
            or isinstance(size, bool)
            or not isinstance(size, int)
            or size < 0
            or not isinstance(sha, str)
            or _SHA256.fullmatch(sha) is None
        ):
            raise _ManifestError
        table.setdefault(path, ManifestEntry(path, category, size, sha))
    return table


def _read_manifest_file(path: Path) -> dict[str, ManifestEntry]:
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_MANIFEST_BYTES + 1)
    except (FileNotFoundError, NotADirectoryError):
        raise _Rejected(ERR_INPUT_NOT_FOUND, "manifest のファイルがありません") from None
    except OSError as exc:
        raise _Rejected(ERR_INPUT_INVALID, f"manifest のファイルを読めません（{exc.strerror or type(exc).__name__}）") from None
    if len(data) > MAX_MANIFEST_BYTES:
        raise _Rejected(ERR_INPUT_INVALID, "manifest のファイルが大きすぎます（16MiB まで）")
    try:
        return parse_manifest(data)
    except _ManifestError:
        raise _Rejected(ERR_INPUT_INVALID, f"manifest の形が違うか、product が {PRODUCT_NAME} ではありません") from None


def _sha256_of(path: Path) -> tuple[int, str] | None:
    """(大きさ, SHA-256)。普通のファイルでなければ・読めなければ None。"""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    digest = hashlib.sha256()
    size = 0
    try:
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return None
            while chunk := handle.read(CHUNK):
                digest.update(chunk)
                size += len(chunk)
    except OSError:
        return None
    return size, digest.hexdigest()


# --- 入口 ---


def run_records(
    request: RecordsRequest,
    *,
    locations: Locations,
    should_stop: Callable[[], bool] = lambda: False,
    on_accepted: Callable[[], None] = lambda: None,
    trash_system: TrashSystem | None = None,
    alive: Callable[[int], bool] = process_alive,
    now: Callable[[], datetime] | None = None,
) -> RecordsOutcome:
    """4つの操作のどれかを動かす。結果は ``RecordsOutcome``（標準出力に書くのは呼ぶ側）。

    ``trash_system``（ごみ箱の OS の口）・``alive``（プロセスが動いているかの確かめ）・``now`` は差し替え用（テストは偽物を渡す）。
    """
    outcome = RecordsOutcome(request.operation)
    clock = now or (lambda: datetime.now().astimezone())
    audit_file = audit_log_path(locations)
    audit_ready = False
    prepared = _Prepared()
    try:
        try:
            audit_head(audit_file)  # 鎖の最後が確かめられなければ、鎖を壊さないよう何もしない（この断りは監査ログに書けない）
        except AuditError:
            raise _Rejected(ERR_AUDIT_LOG_UNAVAILABLE) from None
        audit_ready = True
        places = places_of(locations)
        requested = request.categories if request.categories is not None else SUPPORTED_CATEGORIES
        outcome.unsupported = tuple(name for name in requested if name not in SUPPORTED_CATEGORIES)
        selected = CATEGORY in requested
        outcome.selected = selected
        prepared = _prepare(request, places)
        outcome.accepted = True
        on_accepted()
        in_use_names = read_in_use(places.data_dir, alive=alive)
        if request.operation == OP_LIST:
            outcome.data = _list(places, in_use_names, selected)
        else:
            try:
                with records_lock(places.data_dir):
                    _work(request, places, prepared, in_use_names, selected, outcome, should_stop, trash_system, clock)
            except OSError as exc:
                if outcome.data is None:
                    raise _Rejected(ERR_INTERNAL, f"{_ERROR_TEXT[ERR_INTERNAL]}（{exc.strerror or type(exc).__name__}）") from None
                raise
        _finish(outcome)
    except _Stopped:
        outcome.exit_code = EXIT_INTERRUPTED
        outcome.outcome = None
        outcome.error_code = ERR_STOPPED_BY_CALLER
        outcome.error_message = _ERROR_TEXT[ERR_STOPPED_BY_CALLER]
    except _Rejected as exc:
        outcome.exit_code = EXIT_REJECTED
        outcome.outcome = None
        outcome.error_code = exc.code
        outcome.error_message = exc.message
    finally:
        if prepared.zip_file is not None:
            prepared.zip_file.close()
    if audit_ready:
        _write_audit(request, audit_file, outcome, clock)
    return outcome


def audit_counts(outcome: RecordsOutcome) -> dict[str, dict[str, int]]:
    """監査ログの ``counts``（種類 → 名前 → 件数）。ファイルの名前は入れない。"""
    counts: dict[str, dict[str, int]] = {}
    data = outcome.data
    if isinstance(data, ListData):
        counts[CATEGORY] = {"count": data.count, "bytes": data.bytes, "deletable": data.deletable, "kept": data.kept, "in_use": data.in_use}
    elif isinstance(data, ExportData):
        counts[CATEGORY] = {"exported": data.count, "bytes": data.bytes, "skipped": data.skipped}
    elif isinstance(data, DeleteData):
        counts[CATEGORY] = {
            "deleted": data.deleted,
            "in_use": data.in_use,
            "trash_unavailable": data.trash_unavailable,
            "changed": data.changed,
            **{f"kept_{code}": number for code, number in sorted(data.kept.items())},
        }
    elif isinstance(data, ImportData):
        for category, table in data.categories.items():
            counts[category] = {key: table[key] for key in ("restored", "same", "renamed", "skipped")}
    if outcome.unsupported:
        counts["unsupported_categories"] = {"skipped": len(outcome.unsupported)}
    return counts


def _finish(outcome: RecordsOutcome) -> None:
    data = outcome.data
    review = bool(outcome.unsupported and outcome.operation != OP_LIST)
    if isinstance(data, ExportData):
        review = review or data.skipped > 0
    elif isinstance(data, (DeleteData, ImportData)):
        review = review or data.review
    outcome.outcome = OUTCOME_REVIEW if review else OUTCOME_OK
    outcome.exit_code = EXIT_REVIEW if review else EXIT_OK


def _write_audit(request: RecordsRequest, audit_file: Path, outcome: RecordsOutcome, clock: Callable[[], datetime]) -> None:
    if outcome.error_code is None:
        result = outcome.outcome or OUTCOME_OK
    else:
        result = "stopped" if outcome.error_code == ERR_STOPPED_BY_CALLER else "rejected"
    try:
        AuditLog(audit_file, entrance="pilot_call", now=clock).record(
            "records_operation",
            caller=request.product,
            caller_version=request.version or None,
            correlation_id=request.correlation_id,
            operation=request.operation,
            outcome=result,
            error=outcome.error_code,
            counts=audit_counts(outcome),
        )
    except AuditError as exc:
        outcome.notices.append(f"監査ログに書けませんでした（{exc.code}）")


# --- 前の確かめ ---


@dataclass
class _Prepared:
    manifest: dict[str, ManifestEntry] | None = None
    zip_file: zipfile.ZipFile | None = None
    zip_entries: dict[str, ManifestEntry] | None = None


def _prepare(request: RecordsRequest, places: Places) -> _Prepared:
    """受け付ける前の確かめ。断るときは ``_Rejected``。"""
    prepared = _Prepared()
    if request.operation == OP_EXPORT:
        assert request.output_dir is not None
        if not request.output_dir.is_dir():
            raise _Rejected(ERR_OUTPUT_DIR_INVALID, "output_dir が、あるフォルダではありません")
        if os.path.lexists(request.output_dir / ZIP_NAME):
            raise _Rejected(ERR_OUTPUT_DIR_INVALID, f"output_dir に {ZIP_NAME} がもうあります（上書きしません）")
    elif request.operation == OP_DELETE and request.manifest is not None:
        prepared.manifest = _read_manifest_file(request.manifest)
    elif request.operation == OP_IMPORT:
        assert request.part is not None
        prepared.zip_file, prepared.zip_entries = _open_part(request.part)
    return prepared


def _open_part(path: Path) -> tuple[zipfile.ZipFile, dict[str, ManifestEntry]]:
    if not path.exists():
        raise _Rejected(ERR_INPUT_NOT_FOUND, "ZIP のファイルがありません")
    try:
        archive_file = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile, EOFError, ValueError):
        raise _Rejected(ERR_INPUT_INVALID, "ZIP として読めません") from None
    try:
        info = archive_file.getinfo(MANIFEST_NAME)
        if info.file_size > MAX_MANIFEST_BYTES or info.flag_bits & 0x1:
            raise _Rejected(ERR_INPUT_INVALID, "ZIP の manifest.json を読めません（大きすぎるか、暗号化されています）")
        with archive_file.open(info) as handle:
            data = handle.read(MAX_MANIFEST_BYTES + 1)
        return archive_file, parse_manifest(data)
    except KeyError:
        archive_file.close()
        raise _Rejected(ERR_INPUT_INVALID, "ZIP に manifest.json がありません") from None
    except _ManifestError:
        archive_file.close()
        raise _Rejected(ERR_INPUT_INVALID, f"ZIP の manifest.json の形が違うか、product が {PRODUCT_NAME} ではありません") from None
    except (OSError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError):
        archive_file.close()
        raise _Rejected(ERR_INPUT_INVALID, "ZIP の manifest.json を読めません") from None
    except _Rejected:
        archive_file.close()
        raise


# --- 本体 ---


def _work(
    request: RecordsRequest,
    places: Places,
    prepared: _Prepared,
    in_use_names: frozenset[str],
    selected: bool,
    outcome: RecordsOutcome,
    should_stop: Callable[[], bool],
    trash_system: TrashSystem | None,
    clock: Callable[[], datetime],
) -> None:
    try:
        if request.operation == OP_EXPORT:
            assert request.output_dir is not None
            outcome.data = ExportData()
            if selected:
                zip_path = _export(places, in_use_names, request.output_dir, outcome.data, should_stop, clock)
                outcome.files = [str(zip_path)]
        elif request.operation == OP_DELETE:
            assert request.method is not None
            outcome.data = DeleteData()
            if selected:
                _delete(places, in_use_names, prepared.manifest, request.method, outcome.data, should_stop, trash_system)
        else:
            assert prepared.zip_file is not None and prepared.zip_entries is not None
            outcome.data = ImportData()
            _import(places, prepared.zip_file, prepared.zip_entries, outcome.data, should_stop, clock)
    finally:
        if prepared.zip_file is not None:
            prepared.zip_file.close()


def _list(places: Places, in_use_names: frozenset[str], selected: bool) -> ListData:
    data = ListData(custom_log_dir=places.custom_log_dir)
    if not selected:
        return data
    for unit in scan(places, in_use_names):
        reasons = {item.arcname: _own_reason(item) for item in unit.items}
        blocked = [reason for reason in reasons.values() if reason is not None]
        unit_reason = _strongest(blocked) if blocked else None
        for item in unit.items:
            data.count += 1
            data.bytes += item.size
            reason = reasons[item.arcname] or unit_reason
            if reason is None:
                data.deletable += 1
            elif reason[0] == REASON_KEPT:
                data.kept += 1
            else:
                data.in_use += 1
    return data


def _zip_time(moment: float) -> tuple[int, int, int, int, int, int]:
    value = time.localtime(max(moment, 315532800))  # ZIP は 1980 年以降
    return (value.tm_year, value.tm_mon, value.tm_mday, value.tm_hour, value.tm_min, value.tm_sec)


def _export(
    places: Places,
    in_use_names: frozenset[str],
    output_dir: Path,
    data: ExportData,
    should_stop: Callable[[], bool],
    clock: Callable[[], datetime],
) -> Path:
    """``output_dir`` に ``CommandPilot.zip`` を新しく作る。元のファイルは消さない。止められたら作りかけの ZIP（自分で作ったもの）を消す。"""
    zip_path = output_dir / ZIP_NAME
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(zip_path, flags, 0o600)
    except FileExistsError:
        raise _Rejected(ERR_OUTPUT_DIR_INVALID, f"output_dir に {ZIP_NAME} がもうあります（上書きしません）") from None
    except OSError as exc:
        raise _Rejected(ERR_OUTPUT_DIR_INVALID, f"output_dir に ZIP を作れません（{exc.strerror or type(exc).__name__}）") from None
    entries: list[dict[str, Any]] = []
    try:
        with os.fdopen(fd, "wb") as raw, zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as bundle:
            for unit in scan(places, in_use_names):
                for item in unit.items:
                    if should_stop():
                        raise _Stopped
                    written = _add_file(bundle, item)
                    if written is None:
                        data.skipped += 1
                        continue
                    size, sha = written
                    data.count += 1
                    data.bytes += size
                    entries.append({"path": item.arcname, "category": CATEGORY, "size": size, "sha256": sha})
            manifest = {
                "schema": MANIFEST_SCHEMA,
                "schema_version": MANIFEST_SCHEMA_VERSION,
                "product": PRODUCT_NAME,
                "version": __version__,
                "created_at": clock().isoformat(timespec="seconds"),
                "files": entries,
            }
            bundle.writestr(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    except _Stopped:
        _remove_own(zip_path)
        raise
    except (OSError, zipfile.BadZipFile, zlib.error):
        _remove_own(zip_path)
        raise _Rejected(ERR_EXPORT_FAILED) from None
    return zip_path


def _remove_own(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _add_file(bundle: zipfile.ZipFile, item: Item) -> tuple[int, str] | None:
    """ファイルを1回だけ読みながら ZIP に書き、(入れた大きさ, SHA-256) を返す。開けなければ（権限・消えた・リンク）None。"""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(item.path, flags)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as handle:
        try:
            status = os.fstat(handle.fileno())
        except OSError:
            return None
        if not stat.S_ISREG(status.st_mode):
            return None
        info = zipfile.ZipInfo(item.arcname, date_time=_zip_time(status.st_mtime))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o600 << 16
        digest = hashlib.sha256()
        size = 0
        with bundle.open(info, "w", force_zip64=True) as member:
            while chunk := handle.read(CHUNK):
                member.write(chunk)
                digest.update(chunk)
                size += len(chunk)
    return size, digest.hexdigest()


def _matches(item: Item, entry: ManifestEntry) -> bool:
    if item.size != entry.size:
        return False
    current = _sha256_of(item.path)
    return current is not None and current == (entry.size, entry.sha256)


def _remove(path: Path, method: str, trash_system: TrashSystem | None) -> str | None:
    """1つ消す。None は消えた、``in_use`` は OS に断られた、``trash_unavailable`` はごみ箱へ移せない（完全には消さない）。"""
    if not os.path.lexists(path):
        return None
    if method == METHOD_DELETE:
        try:
            os.unlink(path)
        except FileNotFoundError:
            return None
        except OSError:
            return REASON_IN_USE
        return None
    result = trash_file(path, trash_system)
    if result == TRASHED:
        return None
    return REASON_TRASH_UNAVAILABLE if result == UNAVAILABLE else REASON_IN_USE


def _count_reason(data: DeleteData, reason: tuple[str, str | None]) -> None:
    kind, code = reason
    if kind == REASON_KEPT:
        data.kept[code or "unknown"] += 1
    elif kind == REASON_IN_USE:
        data.in_use += 1
    elif kind == REASON_TRASH_UNAVAILABLE:
        data.trash_unavailable += 1
    else:
        data.changed += 1


def _delete(
    places: Places,
    in_use_names: frozenset[str],
    manifest: dict[str, ManifestEntry] | None,
    method: str,
    data: DeleteData,
    should_stop: Callable[[], bool],
    trash_system: TrashSystem | None,
) -> None:
    if method not in (METHOD_DELETE, METHOD_TRASH):
        raise ValueError("method")
    for unit in scan(places, in_use_names):
        if manifest is None:
            eligible = list(unit.items)
        else:
            eligible = [item for item in unit.items if (entry := manifest.get(item.arcname)) is not None and entry.category == CATEGORY]
        if not eligible:
            continue
        if should_stop():
            raise _Stopped
        reasons: dict[str, tuple[str, str | None] | None] = {}
        for item in unit.items:
            reason = _own_reason(item)
            if reason is None and manifest is not None:
                entry = manifest.get(item.arcname)
                if entry is None or entry.category != CATEGORY:
                    reason = (_OUTSIDE_MANIFEST, None)
                elif not _matches(item, entry):
                    reason = (REASON_CHANGED, None)
            reasons[item.arcname] = reason
        blocked = [reason for reason in reasons.values() if reason is not None]
        if blocked:
            unit_reason = _strongest(blocked)
            for item in eligible:
                reason = reasons[item.arcname] or unit_reason
                _count_reason(data, (REASON_CHANGED, None) if reason[0] == _OUTSIDE_MANIFEST else reason)
            continue
        failed: tuple[str, str | None] | None = None
        for item in unit.items:  # ①が先、②が後
            if failed is not None:
                _count_reason(data, failed)  # 組の片方が消せなかったときは、もう片方は消さない
                continue
            result = _remove(item.path, method, trash_system)
            if result is None:
                data.deleted += 1
            else:
                failed = (result, None)
                _count_reason(data, failed)


# --- 戻す ---


@dataclass(frozen=True)
class _Restore:
    """戻す1つ。``directory``/``name`` が元の場所、``unit`` は組・単独のまとまり。"""

    entry: ManifestEntry
    info: zipfile.ZipInfo
    kind: str
    directory: Path
    name: str


def _safe_parts(name: str) -> list[str] | None:
    """ZIP の中の名前を部品に分ける。絶対パス・ドライブ名・``\\``・``..``・空の区切り・NUL・制御文字があれば None。"""
    if not name or name.startswith("/") or any(ord(c) < 0x20 or ord(c) == 0x7F for c in name) or "\\" in name or ":" in name:
        return None
    parts = name.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    return parts


def _destination(parts: list[str], places: Places) -> tuple[str, Path, str] | None:
    """(種類, 戻すフォルダ, ファイル名)。戻してよい場所の外なら None。"""
    name = parts[-1]
    if len(parts) == 3 and parts[0] == "data" and parts[1] == "tasks":
        return (KIND_TASK, places.data_dir / "tasks", name) if archive.is_task_file_name(name) else None
    if parts == ["data", "audit", "audit.jsonl"]:
        return (KIND_AUDIT, places.data_dir.joinpath(*RESTORED_DIR), name)
    if not log_pairs.is_log_name(name):
        return None
    if len(parts) == 2 and parts[0] == "logs":
        return (KIND_LOG, places.log_dir, name)
    if parts[0] == "data" and len(parts) >= 3:
        allowed = [["logs"]]
        try:
            relative = places.log_dir.resolve().relative_to(places.data_dir.resolve())
            if relative.parts:
                allowed.append(list(relative.parts))
        except (ValueError, OSError):
            pass
        if parts[1:-1] in allowed:
            return (KIND_LOG, places.data_dir.joinpath(*parts[1:-1]), name)
    return None


def _first_line_in_zip(bundle: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes | None:
    try:
        with bundle.open(info) as handle:
            data = handle.read(log_pairs.MAX_FIRST_LINE_BYTES + 1)
    except (OSError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError):
        return None
    if len(data) > log_pairs.MAX_FIRST_LINE_BYTES and b"\n" not in data[: log_pairs.MAX_FIRST_LINE_BYTES]:
        return None
    return data.split(b"\n", 1)[0].rstrip(b"\r")


def _is_symlink_entry(info: zipfile.ZipInfo) -> bool:
    mode = (info.external_attr >> 16) & 0o170000
    return mode == stat.S_IFLNK


def _numbered(name: str, suffix: str, number: int) -> str:
    stem = name[: -len(suffix)]
    found = _NUMBER_AT_END.fullmatch(stem)
    base = found.group("base") if found else stem
    return f"{base} ({number}){suffix}"


def _free_number(candidates: Callable[[int], list[Path]]) -> int:
    number = 2
    while any(os.path.lexists(path) for path in candidates(number)):
        number += 1
    return number


def _state(path: Path, entry: ManifestEntry) -> str:
    if not os.path.lexists(path):
        return "absent"
    current = _sha256_of(path)
    return "same" if current == (entry.size, entry.sha256) else "differ"


def _extract(bundle: zipfile.ZipFile, restore: _Restore, target: Path) -> bool:
    """ZIP の1つを ``target`` に新しく作る（あれば失敗する・上書きしない）。大きさと SHA-256 が manifest と合わなければ、自分が作ったファイルだけを消して偽。"""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(target, flags, 0o600)
    except OSError:
        return False
    digest = hashlib.sha256()
    size = 0
    ok = False
    try:
        with os.fdopen(fd, "wb") as out, bundle.open(restore.info) as source:
            while chunk := source.read(CHUNK):
                size += len(chunk)
                if size > restore.entry.size:
                    break
                digest.update(chunk)
                out.write(chunk)
            else:
                out.flush()
                os.fsync(out.fileno())
                ok = size == restore.entry.size and digest.hexdigest() == restore.entry.sha256
    except (OSError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError):
        ok = False
    if not ok:
        _remove_own(target)
    return ok


def _import(
    places: Places,
    bundle: zipfile.ZipFile,
    entries: dict[str, ManifestEntry],
    data: ImportData,
    should_stop: Callable[[], bool],
    clock: Callable[[], datetime],
) -> None:
    """ZIP を元の場所へ戻す。ZIP の中の名前は信用しないデータとして扱う（戻してよい場所の外・リンク・名前の形の誤りは戻さず skipped）。"""
    names = Counter(info.filename for info in bundle.infolist())
    plans: list[_Restore] = []
    for entry in entries.values():
        category = entry.category if re.fullmatch(r"[a-z_]{1,32}", entry.category) else "unknown"
        if entry.category != CATEGORY:
            data.count(category, "skipped")
            continue
        parts = _safe_parts(entry.path)
        destination = _destination(parts, places) if parts is not None else None
        info = bundle.NameToInfo.get(entry.path) if names[entry.path] == 1 else None
        if (
            destination is None
            or info is None
            or info.is_dir()
            or _is_symlink_entry(info)
            or info.flag_bits & 0x1
            or info.file_size != entry.size
        ):
            data.count(CATEGORY, "skipped")
            continue
        plans.append(_Restore(entry, info, destination[0], destination[1], destination[2]))
    data.categories.setdefault(CATEGORY, Counter())

    singles: list[_Restore] = []
    pair_members: dict[tuple[Path, str], dict[str, _Restore]] = {}
    for plan in plans:
        if plan.kind != KIND_LOG:
            singles.append(plan)
            continue
        suffix = EVENTS_SUFFIX if plan.name.endswith(EVENTS_SUFFIX) else RAW_SUFFIX
        stem = plan.name[: -len(suffix)]
        pair_members.setdefault((plan.directory, stem), {})[suffix] = plan

    groups: list[list[_Restore]] = [[plan] for plan in singles]
    for (_, stem), members in pair_members.items():
        events = members.get(EVENTS_SUFFIX)
        if events is None:
            data.count(CATEGORY, "skipped", len(members))  # ②が無い①は、組だと確かめられない
            continue
        first = _first_line_in_zip(bundle, events.info)
        raw_name = log_pairs.raw_log_of(first) if first is not None else None
        if raw_name is None or not log_pairs.raw_name_matches(events.name, raw_name):
            data.count(CATEGORY, "skipped", len(members))
            continue
        raw = members.get(RAW_SUFFIX)
        groups.append([raw, events] if raw is not None else [events])

    for group in groups:
        if should_stop():
            raise _Stopped
        _restore_group(places, bundle, group, data, clock)


def _short_text(value: object, limit: int) -> bool:
    return isinstance(value, str) and len(value) <= limit


def _task_row_ok(row: object) -> bool:
    """作業記録の1行が、戻してよい形か（JSON のオブジェクト・出来事の種類の形・読む側が使う欄の型と長さ）。"""
    if not isinstance(row, dict):
        return False
    kind = row.get("type")
    if not isinstance(kind, str) or _EVENT_TYPE.fullmatch(kind) is None:
        return False
    seq = row.get("seq")
    if seq is not None and (isinstance(seq, bool) or not isinstance(seq, int) or seq < 1):
        return False
    if kind == "memo_added":
        if "statement" in row and not _short_text(row["statement"], MAX_RECORD_TEXT_CHARS):
            return False
        source = row.get("source")
        if source is not None:
            if not isinstance(source, dict):
                return False
            if "command" in source and not _short_text(source["command"], MAX_RECORD_COMMAND_CHARS):
                return False
            if "file" in source and not _short_text(source["file"], MAX_RECORD_TEXT_CHARS):
                return False
            for key in ("line_start", "line_end"):
                if key in source and (isinstance(source[key], bool) or not isinstance(source[key], int)):
                    return False
    elif kind == "device_info_text":
        items = row.get("items")
        if items is not None:
            if not isinstance(items, list):
                return False
            for item in items:
                if not isinstance(item, dict) or not _short_text(item.get("key", ""), MAX_RECORD_TEXT_CHARS):
                    return False
                if not _short_text(item.get("text", ""), MAX_RECORD_TEXT_CHARS):
                    return False
    elif kind == "intake_done":
        if "purpose" in row and not _short_text(row["purpose"], MAX_RECORD_TEXT_CHARS):
            return False
        conditions = row.get("conditions")
        if conditions is not None:
            if not isinstance(conditions, list):
                return False
            for item in conditions:
                if not isinstance(item, dict) or not _short_text(item.get("id", ""), 64) or not _short_text(item.get("text", ""), MAX_RECORD_TEXT_CHARS):
                    return False
    return True


def task_content_ok(data: bytes) -> bool:
    """戻す作業記録の中身が、戻してよい形か（大きさ・UTF-8・行ごとの形）。合わない記録は戻さない（skipped）。"""
    if len(data) > MAX_TASK_IMPORT_BYTES:
        return False
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    for line in text.splitlines():
        if not line.strip():
            continue
        if len(line) > MAX_TASK_LINE_CHARS:
            return False
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            return False
        if not _task_row_ok(row):
            return False
    return True


def _task_in_zip_ok(bundle: zipfile.ZipFile, restore: _Restore) -> bool:
    """ZIP の中の作業記録の中身を読んで確かめる（書く前）。読めなければ偽。書くときに大きさと SHA-256 を manifest と照らすので、確かめた中身と同じものが書かれる。"""
    if restore.entry.size > MAX_TASK_IMPORT_BYTES:
        return False
    try:
        with bundle.open(restore.info) as handle:
            data = handle.read(MAX_TASK_IMPORT_BYTES + 1)
    except (OSError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError):
        return False
    if len(data) != restore.entry.size or hashlib.sha256(data).hexdigest() != restore.entry.sha256:
        return False
    return task_content_ok(data)


def _restore_group(places: Places, bundle: zipfile.ZipFile, group: list[_Restore], data: ImportData, clock: Callable[[], datetime]) -> None:
    first = group[0]
    if first.kind == KIND_AUDIT:
        stamp = clock().strftime("%Y%m%d-%H%M%S")
        base = f"{stamp}-audit.jsonl"
        number = 1
        target = first.directory / base
        while os.path.lexists(target):
            number += 1
            target = first.directory / _numbered(base, ".jsonl", number)
        # 今の監査ログ（鎖）は変えない。人が読むための写しとして置くだけ
        data.count(CATEGORY, "restored" if _extract(bundle, first, target) else "skipped")
        return
    states = [_state(item.directory / item.name, item.entry) for item in group]
    if first.kind == KIND_TASK and any(state != "same" for state in states) and not _task_in_zip_ok(bundle, first):
        data.count(CATEGORY, "skipped", len(group))  # 書く前に中身を確かめる（同じ中身がもうあるときは書かないので、確かめない）
        return
    if "differ" not in states:
        for item, state in zip(group, states, strict=True):
            if state == "same":
                data.count(CATEGORY, "same")
            else:
                data.count(CATEGORY, "restored" if _extract(bundle, item, item.directory / item.name) else "skipped")
        return
    # 同じ名前で中身が違う：番号を付けて並べる（端末ログの組は同じ番号にそろえる）。今ある物は消さない・上書きしない
    def candidates(number: int) -> list[Path]:
        return [item.directory / _numbered(item.name, _suffix_of(item), number) for item in group]

    number = _free_number(candidates)
    for item, path in zip(group, candidates(number), strict=True):
        data.count(CATEGORY, "renamed" if _extract(bundle, item, path) else "skipped")


def _suffix_of(item: _Restore) -> str:
    if item.kind == KIND_TASK:
        return _TASK_SUFFIX
    return EVENTS_SUFFIX if item.name.endswith(EVENTS_SUFFIX) else RAW_SUFFIX
