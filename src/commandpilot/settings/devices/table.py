"""取り込みの表（TSV・CSV・Excel の .xlsx）を、見出しと行にして読む（claude-judgments 12・13・76。REQ-78 で CSV を足した）。

- 拡張子が ``.xlsx`` なら Excel（最初のシートだけ。式は保存された値）、``.xls`` は読めない、``.csv`` ならカンマ区切り（REQ-78）、
  それ以外は TSV。CSV は引用符の中のカンマ・改行、BOM、CRLF を読む（引用符の誤りは「CSV として読めません」）
- TSV・CSV の文字コード：先頭に BOM があれば UTF-8。無ければ UTF-8 として厳密に読み、読めなければ Shift_JIS（cp932）。
  それも読めなければ、ファイルのエラー（化けた名前が入らないよう、置き換えの文字は使わない）
- 1行目が見出し。日本語（機器名・ホスト・接続方式・ポート・ユーザー名・文字コード・フォルダ・プロンプトのホスト名）と
  （REQ-64：見出しは新しい名前に直した。古い名前（名前・方式・ホスト名・鍵ファイル・古いSSH・Enter改行・資格情報・窓の大きさを知らせない・目印を使わない）も同じ列として受け付ける）
  英語（name・host・kind・port・username・encoding・folder・hostname。大文字小文字は区別しない）を受ける。
  REQ-17 で任意の列を足した：鍵ファイル（key_file）・踏み台（jump_hosts）・キープアライブ（keepalive）・古いSSH（legacy_ssh）
  REQ-18 で任意の列を足した（シリアル）：データビット（data_bits）・パリティ（parity）・ストップビット（stop_bits）・
  フロー制御（flow_control）・DTR（dtr）・RTS（rts）
  REQ-20 で任意の列を足した（端末）：Enter改行（enter。CR・LF・CRLF）・Backspace（backspace。DEL・BS）
  REQ-31 で任意の列を足した：窓の大きさを知らせない（no_resize_notice。真偽。空なら全体の設定に従う）
  REQ-42 で任意の列を足した：シェルの種類（shell。bash・zsh・sh・busybox・other。空は bash）・目印を使わない（no_marker。真偽。空は偽）
  REQ-47 で任意の列を足した：機種（platform。linux・cisco-ios。空は linux）
  REQ-67 で任意の列を足した：乗り込むときの VRF（hop_vrf）・乗り込むときの送り元（hop_source。インタフェース名か IP アドレス）。空は無し
  REQ-23 で任意の列を足した：資格情報（credential。資格情報の名前。あるかはつなぐときに確かめる）。自動ログインの聞く形の列は作らない
  （聞く形は保護された設定で、取り込みでは変えない）
- 機器名・ホスト・接続方式の3列は必須。知らない見出しと、同じ列が2回あるのはファイルのエラー
- 全部が空の行は飛ばす。行の番号は、ファイルの何行目か
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path
from typing import Any, Final

COL_NAME: Final = "name"
COL_HOST: Final = "host"
COL_KIND: Final = "kind"
COL_PORT: Final = "port"
COL_USERNAME: Final = "username"
COL_ENCODING: Final = "encoding"
COL_FOLDER: Final = "folder"
COL_HOSTNAME: Final = "hostname"
COL_KEY_FILE: Final = "key_file"
COL_JUMP_HOSTS: Final = "jump_hosts"
COL_KEEPALIVE: Final = "keepalive"
COL_LEGACY_SSH: Final = "legacy_ssh"
COL_DATA_BITS: Final = "data_bits"
COL_PARITY: Final = "parity"
COL_STOP_BITS: Final = "stop_bits"
COL_FLOW_CONTROL: Final = "flow_control"
COL_DTR: Final = "dtr"
COL_RTS: Final = "rts"
COL_ENTER: Final = "enter"
COL_BACKSPACE: Final = "backspace"
COL_CREDENTIAL: Final = "credential"
COL_NO_RESIZE_NOTICE: Final = "no_resize_notice"
COL_SHELL: Final = "shell"
COL_NO_MARKER: Final = "no_marker"
COL_PLATFORM: Final = "platform"
COL_HOP_VRF: Final = "hop_vrf"
COL_HOP_SOURCE: Final = "hop_source"
COLUMNS: Final = (
    COL_NAME, COL_HOST, COL_KIND, COL_PORT, COL_USERNAME, COL_ENCODING, COL_FOLDER, COL_HOSTNAME,
    COL_KEY_FILE, COL_JUMP_HOSTS, COL_KEEPALIVE, COL_LEGACY_SSH,
    COL_DATA_BITS, COL_PARITY, COL_STOP_BITS, COL_FLOW_CONTROL, COL_DTR, COL_RTS,
    COL_ENTER, COL_BACKSPACE, COL_CREDENTIAL, COL_NO_RESIZE_NOTICE, COL_PLATFORM, COL_SHELL, COL_NO_MARKER,
    COL_HOP_VRF, COL_HOP_SOURCE,
)
REQUIRED_COLUMNS: Final = (COL_NAME, COL_HOST, COL_KIND)

LABELS: Final = {
    COL_NAME: "機器名",
    COL_HOST: "ホスト",
    COL_KIND: "接続方式",
    COL_PORT: "ポート",
    COL_USERNAME: "ユーザー名",
    COL_ENCODING: "文字コード",
    COL_FOLDER: "フォルダ",
    COL_HOSTNAME: "プロンプトのホスト名",
    COL_KEY_FILE: "秘密鍵ファイル",
    COL_JUMP_HOSTS: "踏み台",
    COL_KEEPALIVE: "キープアライブ",
    COL_LEGACY_SSH: "レガシーSSH",
    COL_DATA_BITS: "データビット",
    COL_PARITY: "パリティ",
    COL_STOP_BITS: "ストップビット",
    COL_FLOW_CONTROL: "フロー制御",
    COL_DTR: "DTR",
    COL_RTS: "RTS",
    COL_ENTER: "Enter送信コード",
    COL_BACKSPACE: "Backspace",
    COL_CREDENTIAL: "認証情報",
    COL_NO_RESIZE_NOTICE: "ウィンドウサイズを通知しない",
    COL_SHELL: "シェルの種類",
    COL_NO_MARKER: "終了マーカーを使わない",
    COL_PLATFORM: "機種",
    COL_HOP_VRF: "乗り込むときのVRF",
    COL_HOP_SOURCE: "乗り込むときの送り元",
}
# REQ-64：見出しの言葉を標準の言葉に直した。今までのファイルが読めなくならないよう、古い名前も同じ列として受け付ける
LEGACY_LABELS: Final = {
    "名前": COL_NAME,
    "方式": COL_KIND,
    "ホスト名": COL_HOSTNAME,
    "鍵ファイル": COL_KEY_FILE,
    "古いSSH": COL_LEGACY_SSH,
    "Enter改行": COL_ENTER,
    "資格情報": COL_CREDENTIAL,
    "窓の大きさを知らせない": COL_NO_RESIZE_NOTICE,
    "目印を使わない": COL_NO_MARKER,
}
_HEADERS: Final = {**LEGACY_LABELS, **{label: col for col, label in LABELS.items()}, **{col: col for col in COLUMNS}}

XLSX_SUFFIX: Final = ".xlsx"
XLS_SUFFIX: Final = ".xls"
CSV_SUFFIX: Final = ".csv"


class TableError(Exception):
    """表のファイルが読めない（ファイル全体の誤り）。"""


@dataclass(frozen=True)
class Row:
    """表の1行。cells は列（COL_…）→ 文字（無い列は空の文字）。overflow は見出しより右に値があること。"""

    number: int
    cells: dict[str, str]
    overflow: bool = False


@dataclass(frozen=True)
class Table:
    columns: tuple[str, ...]  # 見出しの並び（COL_…）
    rows: tuple[Row, ...]


RawRows = list[tuple[int, list[str]]]  # （ファイルの行番号, セルの並び）。見出しを読み替える前の形


def read_table(path: Path) -> Table:
    """表を読む。読めなければ TableError。"""
    return build_table(read_raw_rows(path))


def read_raw_rows(path: Path) -> RawRows:
    """表を、見出しを読み替える前の行（行番号とセルの並び）にして読む。UnisonPilot の台帳かどうかを元の見出しで見分けるために分けてある。"""
    suffix = path.suffix.casefold()
    if suffix == XLS_SUFFIX:
        raise TableError("古い Excel の形式（.xls）は読めません。.xlsx で保存し直してください")
    if suffix == XLSX_SUFFIX:
        return _xlsx_rows(path)
    if suffix == CSV_SUFFIX:
        return _delimited_rows(path, ",", "CSV")
    return _delimited_rows(path, "\t", "TSV")


def build_table(raw_rows: RawRows) -> Table:
    """見出しを CommandPilot の列に読み替えて、表にする（知らない見出し・必須の見出しが無いなどは TableError）。"""
    return _build(raw_rows)


def _read_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise TableError(f"ファイルを開けません（{exc.strerror or type(exc).__name__}）") from None


def decode_tsv(raw: bytes) -> str:
    """BOM があれば UTF-8、無ければ UTF-8 として厳密に、読めなければ Shift_JIS（cp932）として厳密に読む。"""
    if raw.startswith(b"\xef\xbb\xbf"):
        try:
            return raw[3:].decode("utf-8")
        except UnicodeDecodeError:
            raise TableError("UTF-8 として読めません") from None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode("cp932")
    except UnicodeDecodeError:
        raise TableError("文字コードを見分けられません（UTF-8 か Shift_JIS で保存してください）") from None


def _delimited_rows(path: Path, delimiter: str, label: str) -> RawRows:
    text = decode_tsv(_read_bytes(path))
    # CSV は引用符の誤りを見逃さない（strict）。TSV は今までどおり（引用符の扱いを変えない）
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=delimiter == ",")
    rows: RawRows = []
    previous_end = 0
    try:
        for cells in reader:
            rows.append((previous_end + 1, cells))
            previous_end = reader.line_num
    except csv.Error:
        raise TableError(f"{label} として読めません") from None
    return rows


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    return str(value)


def _xlsx_rows(path: Path) -> list[tuple[int, list[str]]]:
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise TableError("openpyxl が入っていないので .xlsx は読めません（pip install openpyxl）") from None
    _read_bytes(path)  # 開けるかを先に確かめて、理由を出す
    try:
        workbook = load_workbook(path, data_only=True)
    except Exception:  # 壊れた zip・形式違いなど、openpyxl が投げる種類は多い
        raise TableError("Excel のファイル（.xlsx）として読めません") from None
    try:
        sheets = workbook.worksheets
        if not sheets:
            raise TableError("シートがありません")
        sheet = sheets[0]  # 並びの1枚目（作業中に選んでいたシートではない）
        return [
            (number, [_cell_text(cell) for cell in values])
            for number, values in enumerate(sheet.iter_rows(values_only=True), start=1)
        ]
    finally:
        workbook.close()


def _build(raw_rows: list[tuple[int, list[str]]]) -> Table:
    if not raw_rows:
        raise TableError("ファイルが空です（1行目に見出しが必要です）")
    _, header_cells = raw_rows[0]
    header_cells = list(header_cells)
    while header_cells and not header_cells[-1].strip():  # 右に余った空の見出しは無いものとする
        header_cells.pop()
    columns: list[str] = []
    for cell in header_cells:
        label = cell.strip().lstrip("﻿")
        column = _HEADERS.get(label) or _HEADERS.get(label.casefold())
        if column is None:
            raise TableError(f"知らない見出しがあります: {label or '（空）'}（使えるのは {'・'.join(LABELS.values())}）")
        if column in columns:
            raise TableError(f"見出しが重なっています: {LABELS[column]}")
        columns.append(column)
    missing = [LABELS[c] for c in REQUIRED_COLUMNS if c not in columns]
    if missing:
        raise TableError(f"必須の見出しがありません: {'・'.join(missing)}")
    rows: list[Row] = []
    for number, cells in raw_rows[1:]:
        if not any(cell.strip() for cell in cells):
            continue
        overflow = any(cell.strip() for cell in cells[len(columns):])
        padded = [*cells[: len(columns)], *([""] * (len(columns) - len(cells)))]
        rows.append(Row(number, dict(zip(columns, padded, strict=True)), overflow))
    return Table(tuple(columns), tuple(rows))
