"""端末ログの「組」の確かめ（作業の記録の退避。REQ-61、ADR-0034 決定2）。

端末ログのファイル名は、利用者が設定で自由に変えられる（``naming.py`` の ``name_format``）。固定なのは拡張子だけ
（①生ログ ``.log``・②出来事の記録 ``.events.jsonl``）。拡張子だけで「CommandPilot の端末ログ」とすると、利用者が同じフォルダに置いた
別の ``.log`` まで対象になってしまう。そこで、②の1行目（接続の記録）を読み、その中の ``raw_log``（組の①の名前）が
②の名前から決まる①の名前と合うものだけを、CommandPilot が書いた端末ログの組として扱う。

- ②の1行目は 64KiB まで読む。JSON のオブジェクトで、``kind`` が ``connect``、``raw_log`` が文字（フォルダの区切りを含まない）であること
- ``raw_log`` は ``<②の名前から .events.jsonl を除いたもの>.log`` と同じ。戻す操作で名前がぶつかって番号を付けた組
  （``元の名前 (2).events.jsonl``）は、``元の名前.log`` も認める
- 組の①が無くても、②が確かめられれば1件の対象にする（組の片方だけ消せたとき、残った方が二度と扱えなくなるのを避けるため）
- 確かめられない ``.log`` と、ほかの名前のファイルは対象にしない。置き場所の直下だけを見る（下のフォルダ・シンボリックリンクは見ない）
- プレーンテキストのログは、①と同じ ``.log`` に書く（別のファイルは無い）ので、組に入る
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from commandpilot.terminal.logs.naming import EVENTS_SUFFIX, RAW_SUFFIX

MAX_FIRST_LINE_BYTES: Final = 64 * 1024
KIND_CONNECT: Final = "connect"
_NUMBERED = re.compile(r"(?P<base>.+) \((?P<number>\d+)\)")


@dataclass(frozen=True)
class LogPair:
    """確かめられた端末ログの組。``raw`` は①が無ければ None。"""

    stem: str
    events: Path
    raw: Path | None

    def files(self) -> tuple[Path, ...]:
        """消す順（①が先、②が後）。"""
        return (self.raw, self.events) if self.raw is not None else (self.events,)


def is_log_name(name: str) -> bool:
    """端末ログの拡張子を持つ、空でない名前か（フォルダの区切りを含まない）。"""
    if not isinstance(name, str) or not name or "/" in name or "\\" in name or "\x00" in name:
        return False
    return (name.endswith(RAW_SUFFIX) and len(name) > len(RAW_SUFFIX)) or (name.endswith(EVENTS_SUFFIX) and len(name) > len(EVENTS_SUFFIX))


def raw_log_of(first_line: bytes) -> str | None:
    """②の1行目（改行なし）から、接続の記録の ``raw_log``。接続の記録でなければ None。"""
    try:
        record = json.loads(first_line.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(record, dict) or record.get("kind") != KIND_CONNECT:
        return None
    raw = record.get("raw_log")
    return raw if isinstance(raw, str) and raw else None


def raw_name_matches(events_name: str, raw_log: str) -> bool:
    """②の名前と、その1行目の ``raw_log`` が組として合うか。"""
    if not events_name.endswith(EVENTS_SUFFIX):
        return False
    stem = events_name[: -len(EVENTS_SUFFIX)]
    if not stem:
        return False
    if raw_log == stem + RAW_SUFFIX:
        return True
    numbered = _NUMBERED.fullmatch(stem)
    return numbered is not None and raw_log == numbered.group("base") + RAW_SUFFIX


def first_line_of_file(path: Path) -> bytes | None:
    """ファイルの1行目（64KiB まで）。読めない・1行目が長すぎる・シンボリックリンクなら None。"""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        with os.fdopen(fd, "rb") as handle:
            data = handle.read(MAX_FIRST_LINE_BYTES + 1)
    except OSError:
        return None
    line = data.split(b"\n", 1)[0].rstrip(b"\r")
    if len(data) > MAX_FIRST_LINE_BYTES and b"\n" not in data[:MAX_FIRST_LINE_BYTES]:
        return None
    return line


def events_file_is_ours(path: Path) -> bool:
    """このファイルが、CommandPilot が書いた②か（名前と1行目が合う）。"""
    line = first_line_of_file(path)
    if line is None:
        return False
    raw = raw_log_of(line)
    return raw is not None and raw_name_matches(path.name, raw)


def _regular(path: Path) -> bool:
    try:
        return path.is_file() and not path.is_symlink()
    except OSError:
        return False


def find_pairs(directory: Path) -> list[LogPair]:
    """置き場所の直下から、確かめられた組を名前順に返す。フォルダが無い・読めなければ空。"""
    try:
        with os.scandir(directory) as entries:
            names = sorted(entry.name for entry in entries if entry.name.endswith(EVENTS_SUFFIX))
    except OSError:
        return []
    pairs: list[LogPair] = []
    for name in names:
        events = directory / name
        if not _regular(events) or not events_file_is_ours(events):
            continue
        stem = name[: -len(EVENTS_SUFFIX)]
        raw = directory / (stem + RAW_SUFFIX)
        pairs.append(LogPair(stem, events, raw if _regular(raw) else None))
    return pairs


def pair_files(pairs: Iterable[LogPair]) -> list[Path]:
    return [path for pair in pairs for path in pair.files()]
