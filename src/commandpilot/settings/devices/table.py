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

REQ-97：AI の欄の機器一覧の一括登録のため、次の指定を**省ける形で**足した（省くと今までと同じ動き。``pilot_attachments`` の共通部品は変えない）。
- 中身のバイト列から読む（``read_table_bytes``・``read_sheets_bytes``。添付はパスを持たない）。貼り付けた文をタブ区切りの表として読む（``table_from_text``）
- Excel の全部のシートを、シートの名前と行の並びで返す（``read_sheets_bytes``）。シートの指定（省くと1枚目）
- 見出しの行の番号（``header_row``。ファイルの何行目か。省くと1行目。上に題名の行がある表）
- 列の対応（``columns``：列の役割（COL_…）→ 列の番号（1から））。指定があるときは見出しの言葉を読み替えず、知らない見出しもエラーにしない。
  同じ列を2つの役割（機器名とホストなど）に当ててもよい
- 上の行で埋める列（``fill_down``：列の番号（1から））。結合セルで空いた欄を、上の行の値で埋める（行が全部空かの判定は、埋める前の値で行う）
"""

from __future__ import annotations

import csv
import io
from collections.abc import Mapping, Sequence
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


def read_table(path: Path, *, sheet: str | None = None, header_row: int | None = None, columns: Mapping[str, int] | None = None,
               fill_down: Sequence[int] = ()) -> Table:
    """表を読む。読めなければ TableError。``sheet``・``header_row``・``columns``・``fill_down`` は REQ-97 の省ける指定（省くと今までと同じ）。"""
    return build_table(read_raw_rows(path, sheet=sheet), header_row=header_row, columns=columns, fill_down=fill_down)


def read_raw_rows(path: Path, *, sheet: str | None = None) -> RawRows:
    """表を、見出しを読み替える前の行（行番号とセルの並び）にして読む。UnisonPilot の台帳かどうかを元の見出しで見分けるために分けてある。
    ``sheet``（REQ-97）は Excel のシートの名前（省くと並びの1枚目）。"""
    suffix = path.suffix.casefold()
    if suffix == XLS_SUFFIX:
        raise TableError("古い Excel の形式（.xls）は読めません。.xlsx で保存し直してください")
    if suffix == XLSX_SUFFIX:
        return _xlsx_rows(path, sheet)
    if suffix == CSV_SUFFIX:
        return _delimited_rows(path, ",", "CSV")
    return _delimited_rows(path, "\t", "TSV")


@dataclass(frozen=True)
class Sheet:
    """表のシート1枚（REQ-97）。name はシートの名前（CSV・TSV・貼り付けた表は空）、rows は（ファイルの行番号, セルの並び）。
    merges は Excel の結合セルの範囲（最初の行・最初の列・最後の行・最後の列。どれも 1 から。REQ-103：送る列の見出しを「上 / 下」とつなぐための情報。CSV・TSV は空）。"""

    name: str
    rows: RawRows
    merges: tuple[tuple[int, int, int, int], ...] = ()


def read_sheets_bytes(name: str, data: bytes) -> list[Sheet]:
    """中身のバイト列（ファイルの名前は種類を見分けるためだけに使う）から、全部のシートを読む（REQ-97）。Excel は並びの順に全部、CSV・TSV は1枚。"""
    suffix = Path(name).suffix.casefold()
    if suffix == XLS_SUFFIX:
        raise TableError("古い Excel の形式（.xls）は読めません。.xlsx で保存し直してください")
    if suffix == XLSX_SUFFIX:
        return _xlsx_sheets(io.BytesIO(data))
    if suffix == CSV_SUFFIX:
        return [Sheet("", _delimited_rows_text(decode_tsv(data), ",", "CSV"))]
    return [Sheet("", _delimited_rows_text(decode_tsv(data), "\t", "TSV"))]


def read_table_bytes(name: str, data: bytes, *, sheet: str | None = None, header_row: int | None = None, columns: Mapping[str, int] | None = None,
                     fill_down: Sequence[int] = ()) -> Table:
    """中身のバイト列から表を読む（REQ-97）。``sheet`` を省くと1枚目。"""
    chosen = pick_sheet(read_sheets_bytes(name, data), sheet)
    return build_table(chosen.rows, header_row=header_row, columns=columns, fill_down=fill_down)


def table_from_text(text: str, *, delimiter: str = "\t", header_row: int | None = None, columns: Mapping[str, int] | None = None,
                    fill_down: Sequence[int] = ()) -> Table:
    """貼り付けた文を、区切り文字（既定はタブ）の表として読む（REQ-97。Excel から写した表）。"""
    return build_table(rows_from_text(text, delimiter), header_row=header_row, columns=columns, fill_down=fill_down)


def rows_from_text(text: str, delimiter: str = "\t") -> RawRows:
    """貼り付けた文を、行番号とセルの並びにする。"""
    return _delimited_rows_text(text, delimiter, "CSV" if delimiter == "," else "TSV")


def pick_sheet(sheets: list[Sheet], name: str | None) -> Sheet:
    """シートを名前で選ぶ（省くと1枚目。無ければ TableError）。"""
    if not sheets:
        raise TableError("シートがありません")
    if name is None:
        return sheets[0]
    for sheet in sheets:
        if sheet.name == name:
            return sheet
    raise TableError(f"シート「{name}」がありません")


def build_table(raw_rows: RawRows, *, header_row: int | None = None, columns: Mapping[str, int] | None = None,
                fill_down: Sequence[int] = ()) -> Table:
    """見出しを CommandPilot の列に読み替えて、表にする（知らない見出し・必須の見出しが無いなどは TableError）。
    ``header_row``（ファイルの何行目か。省くと1行目）・``columns``（役割 → 列の番号。1から。指定があると見出しの言葉は読み替えない）・
    ``fill_down``（上の行で埋める列の番号）は REQ-97 の省ける指定。"""
    if header_row is None and columns is None and not fill_down:
        return _build(raw_rows)
    return _build_with_spec(raw_rows, header_row, columns, tuple(fill_down))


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
    return _delimited_rows_text(decode_tsv(_read_bytes(path)), delimiter, label)


def _delimited_rows_text(text: str, delimiter: str, label: str) -> RawRows:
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
    if delimiter != ",":
        _refuse_unclosed_quote(text, delimiter, label, rows)
    return rows


def _refuse_unclosed_quote(text: str, delimiter: str, label: str, rows: RawRows) -> None:
    """TSV の閉じていない引用符：甘い読み方だと、引用符の後ろの行が全部1つの欄に飲み込まれる。厳密に読み直し、ファイルの終わりで引用符が
    開いたままなら、その行の誤りにする（ほかの引用符の乱れ、たとえば ``5" パイプ`` は今までどおり甘く読む）。"""
    try:
        for _ in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True):
            pass
    except csv.Error as exc:
        if "end of data" in str(exc):
            start = rows[-1][0] if rows else 1
            raise TableError(f"{start} 行目の引用符（\"）が閉じていません") from None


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


def _xlsx_rows(path: Path, sheet: str | None = None) -> list[tuple[int, list[str]]]:
    _read_bytes(path)  # 開けるかを先に確かめて、理由を出す
    return pick_sheet(_xlsx_sheets(path, first_only=sheet is None), sheet).rows


def _merges_of(worksheet: Any) -> tuple[tuple[int, int, int, int], ...]:
    """シートの結合セルの範囲（最初の行・最初の列・最後の行・最後の列）。読めなければ空（結合の情報は見せ方にだけ使う）。"""
    try:
        return tuple(sorted((int(item.min_row), int(item.min_col), int(item.max_row), int(item.max_col)) for item in worksheet.merged_cells.ranges))
    except Exception:  # 結合の情報が読めなくても、値は読める
        return ()


MAX_XLSX_BYTES = 20 * 1024 * 1024  # Excel のファイルの大きさの上限
MAX_XLSX_UNPACKED_BYTES = 200 * 1024 * 1024  # zip を開いたあとの大きさの合計の上限（小さく圧縮した巨大なシートを防ぐ）
MAX_XLSX_ROWS = 20000  # 1枚のシートの行数の上限
MAX_XLSX_COLUMNS = 200  # 1行の列数の上限


def _check_xlsx_size(source: Any) -> None:
    """Excel のファイルが大きすぎないか（ファイルの大きさ・開いたあとの大きさ）。大きすぎれば ``TableError``。"""
    try:
        if isinstance(source, (str, Path)):
            size = Path(source).stat().st_size
        else:
            size = source.getbuffer().nbytes
        if size > MAX_XLSX_BYTES:
            raise TableError(f"Excel のファイルが大きすぎます（{MAX_XLSX_BYTES // (1024 * 1024)} MB まで）")
        import zipfile  # noqa: PLC0415

        with zipfile.ZipFile(source) as archive:
            if sum(item.file_size for item in archive.infolist()) > MAX_XLSX_UNPACKED_BYTES:
                raise TableError("Excel のファイルを開いた大きさが大きすぎます")
        if hasattr(source, "seek"):
            source.seek(0)
    except TableError:
        raise
    except Exception:  # 壊れた zip・読めないファイルは、あとの読み込みで「読めません」の誤りにする
        if hasattr(source, "seek"):
            source.seek(0)


def _xlsx_sheets(source: Any, *, first_only: bool = False) -> list[Sheet]:
    """Excel の全部のシート（``first_only`` なら並びの1枚目だけ。作業中に選んでいたシートではない）を、名前と行の並びにして返す。式は保存された値。"""
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise TableError("openpyxl が入っていないので .xlsx は読めません（pip install openpyxl）") from None
    _check_xlsx_size(source)
    try:
        workbook = load_workbook(source, data_only=True, read_only=True)  # 流しながら読む（行・列の上限を超えたら、全部を読む前に止める）
    except Exception:  # 壊れた zip・形式違いなど、openpyxl が投げる種類は多い
        raise TableError("Excel のファイル（.xlsx）として読めません") from None
    try:
        worksheets = workbook.worksheets
        if not worksheets:
            raise TableError("シートがありません")
        if first_only:
            worksheets = worksheets[:1]
        loaded: list[tuple[str, list[tuple[int, list[str]]]]] = []
        for ws in worksheets:
            rows: list[tuple[int, list[str]]] = []
            try:
                for number, values in enumerate(ws.iter_rows(values_only=True), start=1):
                    if number > MAX_XLSX_ROWS:
                        raise TableError(f"Excel の行が多すぎます（{MAX_XLSX_ROWS} 行まで）")
                    if len(values) > MAX_XLSX_COLUMNS:
                        raise TableError(f"Excel の列が多すぎます（{MAX_XLSX_COLUMNS} 列まで）")
                    rows.append((number, [_cell_text(cell) for cell in values]))
            except TableError:
                raise
            except Exception:  # 読んでいる途中で壊れていると分かったもの
                raise TableError("Excel のファイル（.xlsx）として読めません") from None
            loaded.append((str(ws.title), rows))
    finally:
        workbook.close()
    merges = _xlsx_merges(source, [title for title, _ in loaded])
    return [Sheet(title, rows, merges.get(title, ())) for title, rows in loaded]


def _xlsx_merges(source: Any, titles: list[str]) -> dict[str, tuple[tuple[int, int, int, int], ...]]:
    """結合セルの範囲（流して読むと取れないので、上限を通った大きさのファイルだけ、もう一度ふつうに開く）。読めなければ空（見せ方にだけ使う）。"""
    from openpyxl import load_workbook  # noqa: PLC0415

    try:
        if hasattr(source, "seek"):
            source.seek(0)
        workbook = load_workbook(source, data_only=True)
    except Exception:  # 結合の情報が無くても、値は読めている
        return {}
    try:
        return {str(ws.title): _merges_of(ws) for ws in workbook.worksheets if str(ws.title) in titles}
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


def _build_with_spec(raw_rows: RawRows, header_row: int | None, columns: Mapping[str, int] | None, fill_down: tuple[int, ...]) -> Table:
    """REQ-97：見出しの行・列の対応・上の行で埋める列の指定がある読み方。列の対応が無ければ、今までと同じ見出しの言葉の読み替え。"""
    if not raw_rows:
        raise TableError("ファイルが空です（見出しが必要です）")
    start = 0
    if header_row is not None:
        found = next((index for index, (number, _cells) in enumerate(raw_rows) if number == header_row), None)
        if found is None:
            raise TableError(f"見出しの行（{header_row} 行目）が表にありません")
        start = found
    for number in fill_down:
        if isinstance(number, bool) or not isinstance(number, int) or number < 1:
            raise TableError("上の行で埋める列の番号は1以上の整数にしてください")
    if columns is None:
        legacy = _build(raw_rows[start:])
        if not fill_down:
            return legacy
        targets = [name for position, name in enumerate(legacy.columns, start=1) if position in fill_down]
        return Table(legacy.columns, tuple(_filled(legacy.rows, targets)))
    for role, number in columns.items():
        if role not in COLUMNS:
            raise TableError(f"知らない列の役割です: {role}")
        if isinstance(number, bool) or not isinstance(number, int) or number < 1:
            raise TableError("列の番号は1以上の整数にしてください")
    roles = tuple(columns)
    carried: dict[int, str] = {}
    rows: list[Row] = []
    for number, cells in raw_rows[start + 1:]:
        if not any(cell.strip() for cell in cells):
            continue
        values = list(cells)
        for column in fill_down:  # 空いた欄を、上の行の値で埋める（行が空かの判定は、埋める前の値でした）
            index = column - 1
            current = values[index].strip() if index < len(values) else ""
            if current:
                carried[column] = values[index]
            elif column in carried:
                values.extend([""] * (index + 1 - len(values)))
                values[index] = carried[column]
        rows.append(Row(number, {role: (values[columns[role] - 1] if columns[role] - 1 < len(values) else "") for role in roles}))
    return Table(roles, tuple(rows))


def filled_rows(raw_rows: RawRows, header_row: int, fill_down: Sequence[int] = ()) -> RawRows:
    """見出しの行より下の空でない行を、上の行で埋める列（``fill_down``。列の番号は1から）を埋めて返す（REQ-97。列の対応では持てない列の値を読むときに使う）。
    行の番号は、ファイルの何行目か。全部が空の行は飛ばす（埋める前の値で見る）。"""
    index = next((i for i, (number, _cells) in enumerate(raw_rows) if number == header_row), None)
    if index is None:
        raise TableError(f"見出しの行（{header_row} 行目）が表にありません")
    carried: dict[int, str] = {}
    rows: RawRows = []
    for number, cells in raw_rows[index + 1:]:
        if not any(cell.strip() for cell in cells):
            continue
        values = list(cells)
        for column in fill_down:
            position = column - 1
            current = values[position].strip() if position < len(values) else ""
            if current:
                carried[column] = values[position]
            elif column in carried:
                values.extend([""] * (position + 1 - len(values)))
                values[position] = carried[column]
        rows.append((number, values))
    return rows


def _filled(rows: Sequence[Row], targets: list[str]) -> list[Row]:
    carried: dict[str, str] = {}
    filled: list[Row] = []
    for row in rows:
        cells = dict(row.cells)
        for name in targets:
            if cells.get(name, "").strip():
                carried[name] = cells[name]
            elif name in carried:
                cells[name] = carried[name]
        filled.append(Row(row.number, cells, row.overflow))
    return filled
