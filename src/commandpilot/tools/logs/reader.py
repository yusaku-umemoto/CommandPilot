"""ログの読み込み（1本）と、複数のログのつなぎ（ADR-0026 決定3）。

- 行は改行（LF）でだけ分ける。行末の CR は改行の一部として除く。行の途中の CR は行の上書きで、新しい行にしない。
  こうすると、行番号は元のファイルの物理行（1始まり）と同じになる
- 複数のファイルは、全部のファイルに時刻のある行が1つ以上あれば、最初の時刻の順に並べる（同じ時刻なら指定した順）。
  時刻のないファイルが1つでもあれば、全体を指定した順にする。時刻のない行は空のまま持ち、前の行の時刻を引き継がない
  並べ替えに使う「最初の時刻」は、ファイルの中で最初に現れた時刻（途中で時計が戻っても変えない）
- 時間が重なるファイル（あるファイルの最初の時刻が、先に並んだ時刻付きファイルの最も遅い時刻より前）は、
  並べ方に関係なく、時刻のあるファイルどうしで調べて警告の文に入れる（時刻のないファイルが混ざっていても調べる）。
  置き換えた文字があるファイル、時刻のないファイルも警告に入れる。ちょうど同じ時刻は重なりとしない
- ファイルは丸ごとメモリに読み込む。大きさの上限は設けない（この読み方は端末ログの確かめなどが使う。
  ログの調査は、メモリが増えない流し読み ``scan_logs``（stream.py）を使う）
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Literal, Protocol

from commandpilot.tools.logs.decoding import decode_log
from commandpilot.tools.logs.model import (
    ORDER_AS_GIVEN,
    ORDER_BY_TIME,
    LoadedLogs,
    LogFile,
    LogLine,
    LogReadError,
)
from commandpilot.tools.logs.readable import make_readable
from commandpilot.tools.logs.timestamp import parse_timestamp


def read_log_file(path: str | Path, *, encoding: str | None = None, file_index: int = 1) -> LogFile:
    """1本のログを読む。読めないときは LogReadError（ファイル名と理由を日本語で書く）。"""
    file_path = Path(path)
    name = file_path.name or str(file_path)
    try:
        data = file_path.read_bytes()
    except FileNotFoundError as e:
        raise LogReadError(f"{name}：ファイルがありません") from e
    except IsADirectoryError as e:
        raise LogReadError(f"{name}：フォルダを指しています（ログのファイルを指定してください）") from e
    except OSError as e:
        raise LogReadError(f"{name}：読めません（{e.strerror or type(e).__name__}）") from e
    try:
        decoded = decode_log(data, encoding)
    except LogReadError as e:
        raise LogReadError(f"{name}：{e}") from e

    pieces = decoded.text.split("\n")
    if pieces and pieces[-1] == "":
        pieces.pop()  # 最後の改行の後ろは行ではない
    lines: list[LogLine] = []
    for line_no, piece in enumerate(pieces, start=1):
        raw = piece[:-1] if piece.endswith("\r") else piece
        when, rest = parse_timestamp(raw)
        lines.append(
            LogLine(source=name, file_index=file_index, line_no=line_no, time=when, raw=raw, text=make_readable(rest))
        )
    times = [line.time for line in lines if line.time is not None]
    return LogFile(
        path=file_path,
        source=name,
        file_index=file_index,
        lines=tuple(lines),
        encoding=decoded.encoding,
        encoding_auto=decoded.auto,
        replaced_chars=decoded.replaced,
        first_time=times[0] if times else None,  # 最初に現れた時刻（並べ替えに使う）
        last_time=max(times) if times else None,  # 一番遅い時刻（重なりの検査に使う）
    )


def load_logs(paths: Sequence[str | Path], *, encoding: str | None = None) -> LoadedLogs:
    """複数のログを読んで、1列につなぐ。1本も指定されていないときは LogReadError。"""
    if not paths:
        raise LogReadError("ログのファイルが1本も指定されていません")
    given = [read_log_file(p, encoding=encoding, file_index=i) for i, p in enumerate(paths, start=1)]
    files, order, warnings = arrange_files(given)
    lines = tuple(line for f in files for line in f.lines)
    return LoadedLogs(files=tuple(files), order=order, warnings=tuple(warnings), lines=lines)


def arrange_files[F: _Arrangeable](given: Sequence[F]) -> tuple[list[F], Literal["time", "given"], list[str]]:
    """ファイルを並べる順と警告の文を決める（ファイルの中の行は見ない。1本ずつ読んだ結果の欄だけを使う）。

    ``load_logs`` と、流し読みの ``scan_logs``（tools/logs/stream.py）が同じ決まりを使う。
    """
    labels = _labels(given)
    warnings: list[str] = []
    for f in given:
        if f.replaced_chars:
            warnings.append(f"{labels[f.file_index]}：読めない文字を置き換えました（{f.replaced_chars}個。文字コード：{f.encoding}）")

    untimed = [f for f in given if f.first_time is None]
    if untimed:
        order = ORDER_AS_GIVEN
        files = given
        if len(given) >= 2:
            names = "・".join(labels[f.file_index] for f in untimed)
            warnings.append(f"時刻のないファイルがあるため、指定した順につなぎました（時刻のないファイル：{names}）")
    else:
        order = ORDER_BY_TIME
        files = sorted(given, key=lambda f: (f.first_time, f.file_index))
    # 時間の重なりは、並べ方とは別に、時刻のあるファイルどうしで調べる
    timed = sorted((f for f in given if f.first_time is not None), key=lambda f: (f.first_time, f.file_index))
    for j, later in enumerate(timed):
        for earlier in timed[:j]:
            if later.first_time < earlier.last_time:
                warnings.append(f"時間が重なっています：{labels[earlier.file_index]} と {labels[later.file_index]}")
    return list(files), order, warnings


class _Arrangeable(Protocol):
    source: str
    file_index: int
    replaced_chars: int
    encoding: str
    first_time: datetime | None
    last_time: datetime | None


def file_labels(files: Sequence[_Arrangeable]) -> dict[int, str]:
    """警告の文などで使うファイルの呼び名（指定順の番号 → 呼び名）。同じ名前が複数あるときだけ番号を添える。"""
    return _labels(files)


def _labels(files: Sequence[_Arrangeable]) -> dict[int, str]:
    """警告の文で使うファイルの呼び名。同じ名前が複数あるときだけ指定順の番号を添える。"""
    counts: dict[str, int] = {}
    for f in files:
        counts[f.source] = counts.get(f.source, 0) + 1
    return {f.file_index: (f.source if counts[f.source] == 1 else f"{f.source}（{f.file_index}番目）") for f in files}
