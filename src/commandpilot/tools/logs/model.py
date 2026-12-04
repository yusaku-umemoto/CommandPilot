"""ログの読み込みと区切りの型。どれも作った後に変えられない（frozen）。

ログだけの調査（ADR-0026）の流れ（REQ-09）はこの型を読む。
- ``LogLine``：ログの1行。報告の根拠（どのファイルの何行目か）を持つ
- ``LogFile``：1本のログ。使った文字コードや時刻の範囲を持つ
- ``LoadedLogs``：複数のログを1列につないだ結果。警告を持つ
- ``Segment``：「コマンドとその出力」または決まった行数の塊
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

# 並べ方：時刻順か、指定した順か
ORDER_BY_TIME = "time"
ORDER_AS_GIVEN = "given"

# 区切りの種類：コマンドとその出力か、決まった行数の塊か
KIND_COMMAND = "command"
KIND_CHUNK = "chunk"


class LogReadError(Exception):
    """ログを読めない。文にはファイル名と理由を日本語で書く。"""


@dataclass(frozen=True)
class LogLine:
    """ログの1行。

    - source：ファイル名（パスのファイル名の部分だけ。利用者のフォルダ名は入れない）
    - file_index：指定した順の番号（1始まり）。同じ名前のファイルを見分ける
    - line_no：元のファイルの物理行の番号（改行ごと、1始まり）
    - time：行頭の時刻。無ければ None。タイムゾーンは持たない（ログを取った PC の手元の時刻）
    - raw：元の文字（文字コードを解いたもの。時刻の前置きと制御文字を含む。行末の改行と CR は除く）
    - text：読む用の文字（時刻の前置きを除き、制御文字を処理したもの）
    """

    source: str
    file_index: int
    line_no: int
    time: datetime | None
    raw: str
    text: str


@dataclass(frozen=True)
class LogFile:
    """1本のログ。

    - encoding：使った文字コード名（utf-8・utf-8-sig・cp932、または指定された名前）
    - encoding_auto：自動で見分けたとき True、指定されたとき False
    - replaced_chars：読めなくて置き換えの文字（U+FFFD）になった数（読んだ後の文字の中の数）
    - first_time：ファイルの中で最初に現れた時刻（途中で時計が戻っても変えない。時刻のある行が無ければ None）
    - last_time：時刻のある行の中で一番遅い時刻（時刻のある行が無ければ None）
    """

    path: Path
    source: str
    file_index: int
    lines: tuple[LogLine, ...]
    encoding: str
    encoding_auto: bool
    replaced_chars: int
    first_time: datetime | None
    last_time: datetime | None


@dataclass(frozen=True)
class LoadedLogs:
    """複数のログをつないだ結果。

    - files：並べた順のファイルの一覧
    - order：並べ方（ORDER_BY_TIME か ORDER_AS_GIVEN）
    - warnings：警告の文の一覧（置き換えた文字・時刻のないファイル・時間の重なり）
    - lines：全部の行を、つないだ順に並べた一覧
    """

    files: tuple[LogFile, ...]
    order: Literal["time", "given"]
    warnings: tuple[str, ...]
    lines: tuple[LogLine, ...]


@dataclass(frozen=True)
class Segment:
    """ログの区切り。1つのファイルの中の、続いた行の範囲。

    - kind：KIND_COMMAND（コマンドとその出力）か KIND_CHUNK（決まった行数の塊）
    - heading：見出し。コマンドの区切りではコマンドの文、塊では「web01_0930.log 1〜200行目」の形
    - prompt・command：コマンドの区切りのときだけ持つ（塊では None）
    - source・file_index・first_line・last_line：行の範囲（元のファイルの物理行の番号）
    - lines：中の行（コマンドの区切りでは最初の行がプロンプトの行）
    - output：出力の文。コマンドの区切りではプロンプトの行より後の行の読む用の文字、塊では全部の行の読む用の文字（改行でつなぐ）
    """

    kind: Literal["command", "chunk"]
    heading: str
    prompt: str | None
    command: str | None
    source: str
    file_index: int
    first_line: int
    last_line: int
    lines: tuple[LogLine, ...]
    output: str
