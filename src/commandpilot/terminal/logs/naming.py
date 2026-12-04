"""ログのファイル名を決めて、上書きせずに作る（ADR-0008 決定3）。

名前は ``<日時>_<機器名>_<方式>``。①は ``.log``、②は同じ名前の ``.events.jsonl``。日時は手元の時刻の ``YYYYMMDD-HHMMSS``。
同じ名前があれば ``_2``・``_3``…を付け、①②の組で同じ番号にする。作るときは「無ければ作る（あれば失敗する）」の開き方で、
別の処理が先に作っても上書きしない。権限は持ち主だけが読み書きできる形（0600。Windows では無視される）。
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, Final

RAW_SUFFIX: Final = ".log"
EVENTS_SUFFIX: Final = ".events.jsonl"
MAX_NAME_CHARS: Final = 100  # 機器名を直した後の長さの上限
MAX_NUMBER: Final = 10_000  # 同じ名前の番号の上限（これを超えたら作れないとして失敗する）

_BAD_CHARS = re.compile(r'[\\/:*?"<>|\s\x00-\x1f\x7f]')

# ファイルを開く関数。mode は "x"（無ければ作る。あれば FileExistsError）と "a"（作らずに追記で開く。無ければ FileNotFoundError）
OpenFile = Callable[[Path, str], BinaryIO]


def sanitize_name(name: str) -> str:
    """ファイル名に使えない文字（``\\ / : * ? " < > |``・空白・制御文字）を ``_`` に直し、長すぎれば100文字で切る。"""
    return _BAD_CHARS.sub("_", name)[:MAX_NAME_CHARS]


_RESERVED_NAMES = frozenset({"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$", *(f"{port}{i}" for port in ("COM", "LPT") for i in "123456789¹²³")})


def _is_reserved(name: str) -> bool:
    """Windows が予約している名前か（``COM3``・``com3``・``COM3.foo``）。どの OS でも同じに見る（ログを Windows へ持っていくことがあるため）。"""
    return name.split(".")[0].rstrip().upper() in _RESERVED_NAMES


def _avoid_reserved(name: str) -> str:
    """予約名なら、最初のピリオドの前に ``_`` を足す（``COM3`` → ``COM3_``、``COM3.foo`` → ``COM3_.foo``）。"""
    if not _is_reserved(name):
        return name
    base, dot, rest = name.partition(".")
    return f"{base}_{dot}{rest}"


def clean_log_name(name: str) -> str:
    """人が打った新しいログの名前（拡張子なし）を、ファイル名に使える形に直す（REQ-31：ログのファイルの切り替え）。

    使えない文字は _ にし、末尾の .log・.events.jsonl は取り、長さは100文字で切る。前後の空白・ピリオドは除く。
    空・.・..・Windows の予約名（CON・NUL・COM1 など）になるときは ValueError（理由の文つき）。
    """
    text = name.strip()
    for suffix in (EVENTS_SUFFIX, RAW_SUFFIX):
        if text.lower().endswith(suffix):
            text = text[: -len(suffix)]
            break
    cleaned = sanitize_name(text.strip()).strip(".")
    if not cleaned:
        raise ValueError("ログの名前が空です")
    if _is_reserved(cleaned):
        raise ValueError(f"ログの名前に使えない名前です（{cleaned}）。Windows が予約している名前です")
    return cleaned


# ファイル名の規則（2026-11-20。Tera Term の「標準ログファイル名（strftime フォーマット可）」と同じ考え方）。
# strftime の書式（%Y・%m・%d・%H・%M・%S など）に、{device}（登録名。無ければホスト）・{host}・{kind}（方式）を足した形
DEFAULT_NAME_FORMAT: Final = "%Y%m%d-%H%M%S_{device}_{kind}"
NAME_PLACEHOLDERS: Final = ("{device}", "{host}", "{kind}")
MAX_FORMAT_CHARS: Final = 200
MAX_STEM_CHARS: Final = 150


def check_name_format(name_format: str) -> str:
    """ファイル名の規則を確かめる。空・長すぎ・フォルダの区切り・書式の誤り・名前にならない形は ValueError（理由の文つき）。"""
    text = name_format.strip() if isinstance(name_format, str) else ""
    if not text:
        raise ValueError("ファイル名の規則が空です")
    if len(text) > MAX_FORMAT_CHARS:
        raise ValueError(f"ファイル名の規則が長すぎます（{MAX_FORMAT_CHARS} 文字まで）")
    if "/" in text or "\\" in text:
        raise ValueError("ファイル名の規則に / や \\ は使えません（フォルダは「置き場所」で決めます）")
    sample = log_stem(datetime(2026, 1, 2, 3, 4, 5), "core-sw01", "192.0.2.1", "ssh", text)
    if not sample.strip("._"):
        raise ValueError("ファイル名の規則から、名前が作れません")
    return text


def log_stem(now: datetime, device_name: str, host: str, kind: str, name_format: str = DEFAULT_NAME_FORMAT) -> str:
    """番号を付ける前のファイル名（拡張子なし）。機器名が無い接続はホスト（シリアルはポート名）を使う。

    規則の strftime の書式を先に当て、そのあとで {device}・{host}・{kind} を入れる（機器名の中の % を書式として読まないため）。
    使えない文字は _ に直し、Windows の予約名（シリアルの COM3 など）は _ を足して避ける。書式の誤りは ValueError。"""
    label = sanitize_name(device_name.strip()) if device_name.strip() else ""
    if not label:
        label = sanitize_name(host.strip())
    if not label:
        label = "unknown"
    marks = {mark: f"\x00{index}\x00" for index, mark in enumerate(NAME_PLACEHOLDERS)}
    protected = name_format
    for mark, token in marks.items():
        protected = protected.replace(mark, token)
    try:
        text = now.strftime(protected)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"ファイル名の規則の書式が読めません（{exc}）") from None
    values = {"{device}": label, "{host}": sanitize_name(host.strip()) or "unknown", "{kind}": sanitize_name(kind) or "unknown"}
    for mark, token in marks.items():
        text = text.replace(token, values[mark])
    return _avoid_reserved(sanitize_name_long(text) or "unknown")


def sanitize_name_long(name: str) -> str:
    """規則から作った名前を、ファイル名に使える形にする（使えない文字は _。150 文字で切る。前後のピリオドは除く）。"""
    return _BAD_CHARS.sub("_", name)[:MAX_STEM_CHARS].strip(".")


def numbered_stem(stem: str, number: int) -> str:
    return stem if number <= 1 else f"{stem}_{number}"


def open_log_file(path: Path, mode: str) -> BinaryIO:
    """ログのファイルを開く（書き込みは溜めない）。``x`` は新しく作る（0600）、``a`` は既にあるものへ追記する。"""
    binary = getattr(os, "O_BINARY", 0)
    if mode == "x":
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_APPEND | binary, 0o600)
        return os.fdopen(fd, "ab", buffering=0)  # type: ignore[return-value]
    if mode == "a":
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | binary)  # O_CREAT を付けない（置き場所が消えたときに作り直さない）
        return os.fdopen(fd, "ab", buffering=0)  # type: ignore[return-value]
    raise ValueError(f"開き方が違う: {mode!r}")


@dataclass(frozen=True)
class LogPaths:
    raw: Path
    events: Path

    @property
    def stem(self) -> str:
        return self.raw.name[: -len(RAW_SUFFIX)]


def create_log_files(directory: Path, stem: str, opener: OpenFile = open_log_file) -> tuple[LogPaths, BinaryIO, BinaryIO]:
    """①②を作る。置き場所のフォルダが無ければ作る。同じ名前があれば、①②のどちらにも無い番号まで進む。

    作れなければ ``OSError``（このとき途中まで作った①は消す）。
    """
    directory.mkdir(parents=True, exist_ok=True)
    for number in range(1, MAX_NUMBER + 1):
        name = numbered_stem(stem, number)
        paths = LogPaths(directory / f"{name}{RAW_SUFFIX}", directory / f"{name}{EVENTS_SUFFIX}")
        try:
            raw = opener(paths.raw, "x")
        except FileExistsError:
            continue
        try:
            events = opener(paths.events, "x")
        except FileExistsError:
            _discard(raw, paths.raw)  # ②だけ先にあった。今作った空の①を消して次の番号へ
            continue
        except BaseException:
            _discard(raw, paths.raw)
            raise
        return paths, raw, events
    raise FileExistsError(f"同じ名前のログが多すぎる: {directory / stem}")


def _discard(handle: BinaryIO, path: Path) -> None:
    try:
        handle.close()
    except OSError:
        pass
    try:
        path.unlink()
    except OSError:
        pass
