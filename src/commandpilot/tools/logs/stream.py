"""ログの流し読み（ADR-0025 決定2・ADR-0026 の注記、REQ-29）。大きさで断らず、メモリをファイルの大きさで増やさない。

ファイルを頭から1MiB ずつ読み、行を手元に溜めずに区切りを作る。持つのは、区切りの数の上限（既定 25 個。つないだ順の末尾側）に入る分だけ。

1回目の読み（ファイルごと）：使う文字コード・行の数・置き換えた文字の数・最初と一番遅い時刻・プロンプトの機器名の数を集める。行は持たない。
    文字コードの決まりは ``decoding.py`` と同じ（指定があればそれ・UTF-8 の BOM なら utf-8-sig・厳密な UTF-8・読めなければ cp932 で頭から読み直す）。
    ファイルを並べる順と警告の文は ``load_logs`` と同じ決まり（``arrange_files``）。
2回目の読み（並べた順）：行を作り直して区切る。区切りの作り方は ``split_segments`` と同じ。区切りが閉じるごとに、
    - 大きすぎない区切りは、末尾から ``keep`` 個を持つ入れ物に入れる。押し出された区切りは「読まなかった区切り」として、
      ファイルごとの行の範囲と数だけを残す
    - 区切りの文字数（文字にした後の、改行を含む数）が ``max_segment_chars`` を超えたら、その時点で持っていた行を捨て、行の範囲だけを数える。
      「大きすぎて読まなかった区切り」に入れる（``keep`` の枠は使わない）

長すぎる1行は、先頭の ``max_segment_chars`` ＋ 1 文字までを持ち、残りは数えるだけにする（その区切りは大きすぎるので送らない）。
メモリの上限：読み込みの入れ物（1MiB）・持つ区切り ``keep`` 個と今の区切り1つ（どれも ``max_segment_chars`` 文字まで）・機器名の数え表
（異なる名前を ``MAX_DEVICE_NAMES`` 個まで。それより後に初めて出た名前は数えないので、印のすぐ後にコマンドが続く形のプロンプトとはみなさない。
極端なファイルへの守りで、普通のログには影響しない）。ファイルが大きくなっても増えない。

止める合図（``should_stop``）は、1MiB 読むごとに確かめ、真なら ``ScanStopped`` で抜ける。
"""

from __future__ import annotations

import codecs
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, Literal

from commandpilot.tools.logs.decoding import REPLACEMENT
from commandpilot.tools.logs.model import KIND_CHUNK, KIND_COMMAND, LogLine, LogReadError, Segment
from commandpilot.tools.logs.prompt import PromptMatch, counts_toward, prompt_candidate
from commandpilot.tools.logs.reader import arrange_files, file_labels
from commandpilot.tools.logs.readable import make_readable
from commandpilot.tools.logs.segments import DEFAULT_CHUNK_LINES
from commandpilot.tools.logs.timestamp import parse_timestamp

DEFAULT_KEEP_SEGMENTS = 25  # 手元に持つ区切りの数（つないだ順の末尾側）
MAX_SEGMENT_CHARS = 1_000_000  # 1つの区切りの文字数の上限。超えたら持たず、送らない
MAX_DEVICE_NAMES = 10_000  # プロンプトの機器名の数え表の、異なる名前の上限
READ_BYTES = 1024 * 1024
_BOM = "\ufeff"


class ScanStopped(Exception):
    """止める合図で、読むのを途中でやめた。"""


@dataclass(frozen=True)
class ScannedFile:
    """流し読みした1本のログ。行は持たない（行の数だけ持つ）。

    label は、警告や報告で使うファイルの呼び名（同じ名前が複数あるときだけ指定順の番号が付く）。
    """

    path: Path
    source: str
    label: str
    file_index: int
    line_count: int
    encoding: str
    encoding_auto: bool
    replaced_chars: int
    first_time: datetime | None
    last_time: datetime | None


@dataclass(frozen=True)
class SkippedRange:
    """持たなかった区切りを、ファイル1本ごとにまとめた行の範囲。count はまとめた区切りの数。"""

    file_index: int
    first_line: int
    last_line: int
    count: int


@dataclass(frozen=True)
class ScannedLogs:
    """流し読みの結果。

    - files：並べた順のファイル
    - order・warnings：``LoadedLogs`` と同じ決まりと文
    - segments：持った区切り（つないだ順。末尾から ``keep`` 個まで）
    - unread：``keep`` に入らず押し出された区切り（ファイルごとの範囲）
    - oversized：大きすぎて持たなかった区切り（ファイルごとの範囲）
    """

    files: tuple[ScannedFile, ...]
    order: Literal["time", "given"]
    warnings: tuple[str, ...]
    segments: tuple[Segment, ...]
    unread: tuple[SkippedRange, ...]
    oversized: tuple[SkippedRange, ...]

    @property
    def unread_count(self) -> int:
        return sum(item.count for item in self.unread)

    @property
    def oversized_count(self) -> int:
        return sum(item.count for item in self.oversized)

    @property
    def total_segments(self) -> int:
        return len(self.segments) + self.unread_count + self.oversized_count

    @property
    def labels(self) -> dict[int, str]:
        return {f.file_index: f.label for f in self.files}


# --- 行を流す ---


def _lines(
    handle: BinaryIO,
    decoder: codecs.IncrementalDecoder,
    hold: int,
    stop: Callable[[], bool] | None,
    replaced: list[int],
) -> Iterator[tuple[str, int]]:
    """(持った行の文字、行の本当の長さ) を順に返す。行は LF で分ける（行末の CR は残す。呼ぶ側が除く）。

    持つのは先頭の ``hold`` 文字まで。それより長い行は、本当の長さだけを数える。replaced[0] に置き換えの文字の数を足す。
    """
    pieces: list[str] = []  # 今の行の、持った部分
    held = 0  # 持った文字数
    total = 0  # 今の行の本当の長さ
    started = False
    while True:
        if stop is not None and stop():
            raise ScanStopped
        data = handle.read(READ_BYTES)
        text = decoder.decode(data, final=not data)
        if text:
            replaced[0] += text.count(REPLACEMENT)
            if not started:
                started = True
                if text.startswith(_BOM):
                    text = text[1:]
            parts = text.split("\n")
            last = len(parts) - 1
            for index, part in enumerate(parts):
                size = len(part)
                total += size
                if held < hold:
                    take = part if held + size <= hold else part[: hold - held]
                    pieces.append(take)
                    held += len(take)
                if index < last:
                    yield (pieces[0] if len(pieces) == 1 else "".join(pieces)), total
                    pieces = []
                    held = 0
                    total = 0
        if not data:
            break
    if total > 0:  # 最後の改行の後ろが空なら、行ではない
        yield "".join(pieces), total


def _open(path: Path, name: str) -> BinaryIO:
    try:
        return path.open("rb")
    except FileNotFoundError as e:
        raise LogReadError(f"{name}：ファイルがありません") from e
    except IsADirectoryError as e:
        raise LogReadError(f"{name}：フォルダを指しています（ログのファイルを指定してください）") from e
    except OSError as e:
        raise LogReadError(f"{name}：読めません（{e.strerror or type(e).__name__}）") from e


def _read_error(name: str, error: OSError) -> LogReadError:
    if isinstance(error, IsADirectoryError):  # Windows などでは、開いた後の読みで分かることがある
        return LogReadError(f"{name}：フォルダを指しています（ログのファイルを指定してください）")
    return LogReadError(f"{name}：読めません（{error.strerror or type(error).__name__}）")


def _decoder(encoding: str, errors: str, name: str) -> codecs.IncrementalDecoder:
    try:
        try:
            b"a".decode(encoding)  # 名前が分からない・文字の符号ではない（rot13 など）ものは LookupError（空では確かめられない）
        except UnicodeError:
            pass  # 1バイトでは読めない文字コード（utf-16 など）は、名前が正しい
        return codecs.getincrementaldecoder(encoding)(errors=errors)
    except LookupError as e:
        raise LogReadError(f"{name}：文字コードの名前が分かりません：{encoding}") from e


# --- 1回目 ---


def _candidates(handle: BinaryIO, encoding: str | None) -> list[tuple[str, str, bool]]:
    """試す文字コードの順。(名前、読めないバイトの扱い、自動で見分けたか)。"""
    if encoding:
        return [(encoding, "replace", False)]
    head = handle.read(len(codecs.BOM_UTF8))
    handle.seek(0)
    if head == codecs.BOM_UTF8:
        return [("utf-8-sig", "replace", True)]
    return [("utf-8", "strict", True), ("cp932", "replace", True)]


@dataclass
class _FirstPass:
    file: ScannedFile
    confirmed_names: frozenset[str]  # 空白の形か、印のすぐ後にコマンドが続く形で、2回以上プロンプトとして出た機器名


def _first_pass(
    path: Path, file_index: int, encoding: str | None, hold: int, stop: Callable[[], bool] | None
) -> _FirstPass:
    name = path.name or str(path)
    with _open(path, name) as probe:
        candidates = _candidates(probe, encoding)
    for position, (codec, errors, auto) in enumerate(candidates):
        try:
            return _first_pass_with(path, name, file_index, codec, errors, auto, hold, stop)
        except UnicodeDecodeError:
            if position == len(candidates) - 1:
                raise
    raise AssertionError("文字コードの候補がありません")  # pragma: no cover


def _first_pass_with(
    path: Path,
    name: str,
    file_index: int,
    codec: str,
    errors: str,
    auto: bool,
    hold: int,
    stop: Callable[[], bool] | None,
) -> _FirstPass:
    counts: dict[str, int] = {}
    replaced = [0]
    line_count = 0
    first: datetime | None = None
    last: datetime | None = None
    try:
        with _open(path, name) as handle:
            decoder = _decoder(codec, errors, name)
            for held, _total in _lines(handle, decoder, hold, stop, replaced):
                line_count += 1
                raw = held[:-1] if held.endswith("\r") else held
                when, rest = parse_timestamp(raw)
                if when is not None:
                    if first is None:
                        first = when
                    if last is None or when > last:
                        last = when
                if "$" in rest or "#" in rest or ">" in rest:
                    found = prompt_candidate(make_readable(rest))
                    if counts_toward(found):
                        assert found is not None
                        device = found.device
                        if device in counts:
                            counts[device] += 1
                        elif len(counts) < MAX_DEVICE_NAMES:
                            counts[device] = 1
    except OSError as e:
        raise _read_error(name, e) from e
    file = ScannedFile(
        path=path,
        source=name,
        label=name,  # 呼び名は、全部のファイルを見た後で付け直す
        file_index=file_index,
        line_count=line_count,
        encoding=codec,
        encoding_auto=auto,
        replaced_chars=replaced[0],
        first_time=first,
        last_time=last,
    )
    return _FirstPass(file, frozenset(device for device, count in counts.items() if count >= 2))


# --- 2回目 ---


class _Open:
    """作っている途中の区切り。lines が None のときは、大きすぎて行を持たない。"""

    __slots__ = ("chars", "command", "first_line", "last_line", "lines", "prompt")

    def __init__(self, first_line: int, prompt: PromptMatch | None) -> None:
        self.prompt = prompt
        self.command = prompt.command if prompt is not None else None
        self.first_line = first_line
        self.last_line = first_line
        self.lines: list[LogLine] | None = []
        self.chars = 0


class _Collector:
    """閉じた区切りを受け取り、末尾の keep 個を持つ。押し出したものと大きすぎるものは、範囲だけ残す。"""

    def __init__(self, keep: int) -> None:
        self._keep = keep
        self.kept: deque[Segment] = deque()
        self.unread: dict[int, list[int]] = {}
        self.oversized: dict[int, list[int]] = {}

    def add(self, segment: Segment) -> None:
        self.kept.append(segment)
        if len(self.kept) > self._keep:
            old = self.kept.popleft()
            _note(self.unread, old.file_index, old.first_line, old.last_line)

    def add_oversized(self, file_index: int, first_line: int, last_line: int) -> None:
        _note(self.oversized, file_index, first_line, last_line)


def _note(table: dict[int, list[int]], file_index: int, first_line: int, last_line: int) -> None:
    span = table.get(file_index)
    if span is None:
        table[file_index] = [first_line, last_line, 1]
        return
    span[0] = min(span[0], first_line)
    span[1] = max(span[1], last_line)
    span[2] += 1


def _ranges(table: dict[int, list[int]]) -> tuple[SkippedRange, ...]:
    return tuple(SkippedRange(index, span[0], span[1], span[2]) for index, span in table.items())


def _segment(open_: _Open, file: ScannedFile) -> Segment:
    lines = tuple(open_.lines or ())
    first, last = lines[0], lines[-1]
    if open_.prompt is not None:
        return Segment(
            kind=KIND_COMMAND,
            heading=open_.prompt.command,
            prompt=open_.prompt.prompt,
            command=open_.prompt.command,
            source=first.source,
            file_index=first.file_index,
            first_line=first.line_no,
            last_line=last.line_no,
            lines=lines,
            output="\n".join(line.text for line in lines[1:]),
        )
    return Segment(
        kind=KIND_CHUNK,
        heading=f"{first.source} {first.line_no}〜{last.line_no}行目",
        prompt=None,
        command=None,
        source=first.source,
        file_index=first.file_index,
        first_line=first.line_no,
        last_line=last.line_no,
        lines=lines,
        output="\n".join(line.text for line in lines),
    )


def _second_pass(
    first: _FirstPass,
    collector: _Collector,
    *,
    chunk_lines: int,
    hold: int,
    limit: int,
    stop: Callable[[], bool] | None,
) -> None:
    file = first.file
    names = first.confirmed_names
    current: _Open | None = None

    def close() -> None:
        nonlocal current
        if current is None:
            return
        if current.lines is None:
            collector.add_oversized(file.file_index, current.first_line, current.last_line)
        else:
            collector.add(_segment(current, file))
        current = None

    try:
        with _open(file.path, file.source) as handle:
            decoder = _decoder(file.encoding, "replace", file.source)
            line_no = 0
            for held, total in _lines(handle, decoder, hold, stop, [0]):
                line_no += 1
                raw = held[:-1] if held.endswith("\r") else held
                when, rest = parse_timestamp(raw)
                text: str | None = None
                found: PromptMatch | None = None
                if "$" in rest or "#" in rest or ">" in rest:
                    text = make_readable(rest)
                    found = prompt_candidate(text)
                    if found is not None and found.form == "attached" and found.device not in names:
                        found = None  # 印のすぐ後にコマンドが続く形は、同じ機器名が2回以上出たときだけ数える
                starts_command = found is not None and bool(found.command)
                if starts_command:
                    close()
                    assert found is not None
                    current = _Open(line_no, found)
                elif current is None:
                    current = _Open(line_no, None)
                current.last_line = line_no
                current.chars += total + 1
                if current.lines is not None:
                    if current.chars > limit:
                        current.lines = None  # 大きすぎる。今までの行も捨てて、範囲だけを数える
                    else:
                        if text is None:
                            text = make_readable(rest)
                        current.lines.append(
                            LogLine(
                                source=file.source,
                                file_index=file.file_index,
                                line_no=line_no,
                                time=when,
                                raw=raw,
                                text=text,
                            )
                        )
                if current.prompt is None and current.last_line - current.first_line + 1 >= chunk_lines:
                    close()  # 塊は決まった行数で閉じる
            close()
    except OSError as e:
        raise _read_error(file.source, e) from e


# --- 入口 ---


def scan_logs(
    paths: Sequence[str | Path],
    *,
    encoding: str | None = None,
    keep: int = DEFAULT_KEEP_SEGMENTS,
    chunk_lines: int = DEFAULT_CHUNK_LINES,
    max_segment_chars: int = MAX_SEGMENT_CHARS,
    should_stop: Callable[[], bool] | None = None,
) -> ScannedLogs:
    """複数のログを流し読みして、区切りの末尾 keep 個と、持たなかった区切りの範囲を返す。

    読めないときは LogReadError（ファイル名と理由を日本語で書く）。1本も指定されていないときも LogReadError。
    止める合図が真になったら ScanStopped。
    """
    if not paths:
        raise LogReadError("ログのファイルが1本も指定されていません")
    if chunk_lines < 1:
        raise ValueError("塊の行数は1以上にしてください")
    if keep < 1:
        raise ValueError("持つ区切りの数は1以上にしてください")
    hold = max_segment_chars + 1
    passes = [
        _first_pass(Path(p), index, encoding, hold, should_stop) for index, p in enumerate(paths, start=1)
    ]
    labels = file_labels([item.file for item in passes])
    firsts = [
        _FirstPass(_relabel(item.file, labels[item.file.file_index]), item.confirmed_names) for item in passes
    ]
    ordered, order, warnings = arrange_files([item.file for item in firsts])
    by_index = {item.file.file_index: item for item in firsts}
    collector = _Collector(keep)
    for file in ordered:
        _second_pass(
            by_index[file.file_index],
            collector,
            chunk_lines=chunk_lines,
            hold=hold,
            limit=max_segment_chars,
            stop=should_stop,
        )
    return ScannedLogs(
        files=tuple(ordered),
        order=order,
        warnings=tuple(warnings),
        segments=tuple(collector.kept),
        unread=_ranges(collector.unread),
        oversized=_ranges(collector.oversized),
    )


def _relabel(file: ScannedFile, label: str) -> ScannedFile:
    return ScannedFile(
        path=file.path,
        source=file.source,
        label=label,
        file_index=file.file_index,
        line_count=file.line_count,
        encoding=file.encoding,
        encoding_auto=file.encoding_auto,
        replaced_chars=file.replaced_chars,
        first_time=file.first_time,
        last_time=file.last_time,
    )
