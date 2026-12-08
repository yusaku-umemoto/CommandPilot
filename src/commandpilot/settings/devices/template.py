"""機器一覧の取り込み用のひな形（REQ-95 件45）。見出しと今の機器一覧の行を、``.xlsx`` か ``.csv`` で書く。

- 見出しは ``table.py`` の ``COLUMNS`` の順に ``LABELS`` を並べて作る（書き写さない）。その下に、渡された機器を1台1行で入れる
  （決定者 2026-12-05「今の機器一覧のものが入ってないと、何を入力したらいいか分からない」）。取り込むと、同じ中身の機器は飛ばされるので、二重にならない
- 行は、取り込みで読み直すと同じ機器になるように書く（``device_cells``）。パスワード・自動ログインのプロンプト・LLM の許可は入らない
- ``.xlsx``：1枚目「機器一覧」（見出しは太字・1行目を固定。セルは全部「文字列」。式にしない）。3枚目「記入例」は架空の機器（取り込みでは読まない）。2枚目「列の説明」に、列ごとの書き方と選べる値を書く
  （選べる値は ``model.py`` の表から作る。説明の文は列ごとの表 ``_NOTES`` が持ち、試験で ``COLUMNS`` と同じ列がそろうことを確かめる）
- ``.csv``：見出しと機器の行。UTF-8 の BOM 付き・改行は CRLF（Excel で文字が化けない形。取り込みは BOM・CRLF を読める）
- 形は拡張子で決める。ほかの拡張子は断って何も書かない
- 書くときは「新しく作るときだけ開く」。同じ名前があれば上書きせず断る。書いている途中で失敗したら、書きかけを消す
- ``overwrite=True``（画面。保存のダイアログで人が「置き換える」を選んだとき）だけ、隣に書いてから入れ替える。失敗したら元のファイルのまま
"""

from __future__ import annotations

import csv
import io
import os
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from commandpilot.settings.devices import model, table
from commandpilot.settings.devices.model import Device
from commandpilot.settings.devices.table import COLUMNS, LABELS, REQUIRED_COLUMNS

DEFAULT_FILE_NAME: Final = "commandpilot-devices-template.xlsx"
HEADER_SHEET: Final = "機器一覧"
NOTES_SHEET: Final = "列の説明"
EXAMPLES_SHEET: Final = "記入例"
NOTES_HEADER: Final = ("見出し", "英語の見出し", "必須か", "書き方と選べる値", "空のとき")
REQUIRED_TEXT: Final = "必須"
OPTIONAL_TEXT: Final = "任意"
CSV_BOM: Final = "\ufeff"
TEXT_FORMAT: Final = "@"  # Excel の「文字列」
SUFFIXES: Final = (table.XLSX_SUFFIX, table.CSV_SUFFIX)


class TemplateError(Exception):
    """ひな形を書けない（理由は利用者に見せる文）。"""


def _join(values) -> str:  # noqa: ANN001
    return "・".join(str(v) for v in values)


def _bool_choices() -> str:
    return f"{_join(model.TRUE_WORDS)} / {_join(model.FALSE_WORDS)}（大文字小文字は区別しません）"


def _on_off_choices() -> str:
    return f"{_join(model.ON_WORDS)} / {_join(model.OFF_WORDS)}"


def notes() -> dict[str, tuple[str, str]]:
    """列 → （書き方と選べる値, 空のとき）。選べる値は model.py の表から作る。"""
    ports = "、".join(f"{kind} は {port}" for kind, port in model.DEFAULT_PORTS.items())
    return {
        table.COL_NAME: ("機器の名前（重ならない名前）。", "（必須）"),
        table.COL_HOST: ("ホスト名か IP アドレス。シリアルはポートの名前（COM3・/dev/ttyUSB0 など）をそのまま書くか、port:名前・usb:VID:PID:シリアル番号 の形。", "（必須）"),
        table.COL_KIND: (f"選べる値：{_join(model.KINDS)}", "（必須）"),
        table.COL_PORT: (f"整数。シリアルは速度（bps）。既定：{ports}", "方式ごとの既定"),
        table.COL_USERNAME: ("ログインのユーザー名（パスワードは書きません）。", "無し"),
        table.COL_ENCODING: (f"選べる値：{_join(model.ENCODINGS)}", "新しい機器の最初の値に従う"),
        table.COL_FOLDER: (f"機器を入れるフォルダ。深いときは {model.PATH_SEPARATOR} で区切る（例：東京{model.PATH_SEPARATOR}本社）。",
                           "取り込み先のフォルダの指定（画面の「機器一覧の登録先フォルダ」・CLI の --folder）に従う"),
        table.COL_HOSTNAME: ("プロンプトに出るホスト名。", "無し"),
        table.COL_KEY_FILE: ("秘密鍵のファイルのパス（SSH のみ）。", "無し"),
        table.COL_JUMP_HOSTS: (f"踏み台にする機器の名前をカンマで区切る（SSH のみ。最大 {model.MAX_JUMPS} 段）。", "踏み台なし"),
        table.COL_KEEPALIVE: (f"秒（整数）。0 は送らない（SSH のみ）。既定：{model.DEFAULT_KEEPALIVE}", f"{model.DEFAULT_KEEPALIVE} 秒"),
        table.COL_LEGACY_SSH: (f"選べる値：{_bool_choices()}（SSH のみ）", "新しい機器の最初の値に従う（設定 [comfort] の default_legacy_ssh。オンにしていると、空のまま取り込んだ SSH の機器はオンになります）"),
        table.COL_DATA_BITS: (f"選べる値：{_join(model.DATA_BITS)}（シリアルのみ）", str(model.DEFAULT_DATA_BITS)),
        table.COL_PARITY: (f"選べる値：{_join(model.PARITIES)}（シリアルのみ）", model.DEFAULT_PARITY),
        table.COL_STOP_BITS: (f"選べる値：{_join(model.STOP_BITS)}（シリアルのみ）", str(model.DEFAULT_STOP_BITS)),
        table.COL_FLOW_CONTROL: (f"選べる値：{_join(model.FLOW_CONTROLS)}（シリアルのみ）", model.DEFAULT_FLOW_CONTROL),
        table.COL_DTR: (f"選べる値：{_on_off_choices()}（シリアルのみ）", "オン"),
        table.COL_RTS: (f"選べる値：{_on_off_choices()}（シリアルのみ）", "オン"),
        table.COL_ENTER: (f"選べる値：{_join(model.ENTERS)}", "新しい機器の最初の値に従う"),
        table.COL_BACKSPACE: (f"選べる値：{_join(model.BACKSPACES)}", "新しい機器の最初の値に従う"),
        table.COL_CREDENTIAL: ("認証情報の名前（CommandPilot に登録した名前。パスワードそのものは書きません）。", "無し"),
        table.COL_NO_RESIZE_NOTICE: (f"選べる値：{_bool_choices()}", "全体の設定に従う"),
        table.COL_PLATFORM: (f"選べる値：{_join(model.PLATFORMS)}", model.DEFAULT_PLATFORM),
        table.COL_SHELL: (f"選べる値：{_join(model.SHELL_KINDS)}", model.DEFAULT_SHELL),
        table.COL_NO_MARKER: (f"選べる値：{_bool_choices()}", "いいえ"),
        table.COL_HOP_VRF: ("乗り込むときに使う VRF の名前。", "無し"),
        table.COL_HOP_SOURCE: ("乗り込むときの送り元（インタフェース名か IP アドレス）。", "無し"),
    }


FOOTNOTES: Final = (
    "読むのは1枚目（機器一覧）だけです。「列の説明」と「記入例」のシートは読みません。",
    "1枚目には、今の機器一覧が入っています。下の行に、新しい機器を書き足してください。",
    "今ある機器（機器名が同じ行）は、取り込みで変わりません。行を残しても消しても、今ある機器はそのままです。",
    "見出しは英語の見出しでも、古い名前（名前・方式・ホスト名など）でも読めます。",
    "パスワードの列はありません。認証情報は、CommandPilot に登録した名前で指定します。",
)


def headers() -> list[str]:
    """1枚目の見出し行（COLUMNS の順に LABELS）。"""
    return [LABELS[column] for column in COLUMNS]


def _yes_no(value: bool) -> str:
    return "はい" if value else "いいえ"


def device_cells(device: Device) -> dict[str, str]:
    """機器 → 表の1行（列 → 文字）。取り込みで読み直すと同じ機器になる。
    空にしたとき「新しい機器の最初の値」になる欄（文字コード・Enter・Backspace・レガシーSSH）は、いつも値を書く。ほかの欄は、既定の値なら空にする。"""

    def unless(value: object, default: object) -> str:
        return "" if value == default else str(value)

    return {
        table.COL_NAME: device.name,
        table.COL_HOST: device.host,
        table.COL_KIND: device.kind,
        table.COL_PORT: str(device.port),
        table.COL_USERNAME: device.username or "",
        table.COL_ENCODING: device.encoding,
        table.COL_FOLDER: model.folder_text(device.folder),
        table.COL_HOSTNAME: device.hostname or "",
        table.COL_KEY_FILE: device.key_file or "",
        table.COL_JUMP_HOSTS: ",".join(device.jump_hosts),
        table.COL_KEEPALIVE: unless(device.keepalive, model.DEFAULT_KEEPALIVE),
        table.COL_LEGACY_SSH: _yes_no(device.legacy_ssh) if device.kind == model.KIND_SSH else "",
        table.COL_DATA_BITS: unless(device.data_bits, model.DEFAULT_DATA_BITS),
        table.COL_PARITY: unless(device.parity, model.DEFAULT_PARITY),
        table.COL_STOP_BITS: unless(device.stop_bits, model.DEFAULT_STOP_BITS),
        table.COL_FLOW_CONTROL: unless(device.flow_control, model.DEFAULT_FLOW_CONTROL),
        table.COL_DTR: "" if device.dtr else model.OFF_WORDS[0],
        table.COL_RTS: "" if device.rts else model.OFF_WORDS[0],
        table.COL_ENTER: device.enter,
        table.COL_BACKSPACE: device.backspace,
        table.COL_CREDENTIAL: device.credential or "",
        table.COL_NO_RESIZE_NOTICE: "" if device.no_resize_notice is None else _yes_no(device.no_resize_notice),
        table.COL_PLATFORM: device.platform,
        table.COL_SHELL: unless(device.shell, model.DEFAULT_SHELL),
        table.COL_NO_MARKER: _yes_no(True) if device.no_marker else "",
        table.COL_HOP_VRF: device.hop_vrf or "",
        table.COL_HOP_SOURCE: device.hop_source or "",
    }


def device_rows(devices: Sequence[Device]) -> list[list[str]]:
    """1枚目の機器の行（フォルダ → 機器名の順。見出しと同じ並び）。"""
    ordered = sorted(devices, key=lambda d: (d.folder, model.name_key(d.name)))
    return [[cells[column] for column in COLUMNS] for cells in map(device_cells, ordered)]


# 記入例（架空の機器。アドレスは例示用の 192.0.2.0/24）。取り込める形であることを、試験で確かめる
_EXAMPLES: Final = (
    {table.COL_NAME: "core-sw01", table.COL_HOST: "192.0.2.1", table.COL_KIND: "ssh", table.COL_USERNAME: "admin",
     table.COL_FOLDER: "東京/本社", table.COL_PLATFORM: "cisco-ios"},
    {table.COL_NAME: "web01", table.COL_HOST: "192.0.2.20", table.COL_KIND: "ssh", table.COL_PORT: "2222", table.COL_USERNAME: "ops",
     table.COL_FOLDER: "東京/サーバー", table.COL_JUMP_HOSTS: "bastion01", table.COL_PLATFORM: "linux"},
    {table.COL_NAME: "old-sw01", table.COL_HOST: "192.0.2.30", table.COL_KIND: "telnet", table.COL_FOLDER: "大阪", table.COL_PLATFORM: "cisco-ios"},
    {table.COL_NAME: "console01", table.COL_HOST: "COM3", table.COL_KIND: "serial", table.COL_PORT: "9600",
     table.COL_FOLDER: "大阪", table.COL_PLATFORM: "cisco-ios"},
)


def example_rows() -> list[list[str]]:
    return [[example.get(column, "") for column in COLUMNS] for example in _EXAMPLES]


def note_rows() -> list[list[str]]:
    """2枚目の行（見出しの行を含む。最後に注意の行）。"""
    table_notes = notes()
    rows: list[list[str]] = [list(NOTES_HEADER)]
    for column in COLUMNS:
        how, empty = table_notes[column]
        rows.append([LABELS[column], column, REQUIRED_TEXT if column in REQUIRED_COLUMNS else OPTIONAL_TEXT, how, empty])
    rows.append([""] * len(NOTES_HEADER))
    rows.extend([f"注意：{text}", "", "", "", ""] for text in FOOTNOTES)
    return rows


@dataclass(frozen=True)
class Written:
    path: Path
    kind: str  # "xlsx" か "csv"
    devices: int  # 入れた機器の台数


def render_csv(devices: Sequence[Device] = ()) -> bytes:
    buffer = io.StringIO(newline="")
    csv.writer(buffer, lineterminator="\r\n").writerows([headers(), *device_rows(devices)])
    return (CSV_BOM + buffer.getvalue()).encode("utf-8")


def render_xlsx(devices: Sequence[Device] = ()) -> bytes:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font
        from openpyxl.utils import get_column_letter
    except ImportError:
        raise TemplateError("openpyxl が入っていないので .xlsx は書けません（.csv にするか、pip install openpyxl）") from None
    workbook = Workbook()
    bold = Font(bold=True)

    def fill(sheet, rows: list[list[str]]) -> None:  # noqa: ANN001
        for index, label in enumerate(headers(), start=1):
            cell = sheet.cell(row=1, column=index, value=label)
            cell.font = bold
            column = sheet.column_dimensions[get_column_letter(index)]
            column.width = max(12, len(label) * 2 + 2)
            column.number_format = TEXT_FORMAT  # 書き足す行も文字列にする（日付などに直されないように）
        for number, row in enumerate(rows, start=2):
            for index, value in enumerate(row, start=1):
                cell = sheet.cell(row=number, column=index)
                cell.number_format = TEXT_FORMAT
                if value:
                    cell.value = value
                    cell.data_type = "s"  # 「=」で始まる値も、式ではなく文字として入れる
        sheet.freeze_panes = "A2"

    sheet = workbook.active
    sheet.title = HEADER_SHEET
    fill(sheet, device_rows(devices))
    explain = workbook.create_sheet(NOTES_SHEET)
    for row in note_rows():
        explain.append(row)
    for cell in explain[1]:
        cell.font = bold
    for letter, width in zip("ABCDE", (28, 20, 8, 70, 30), strict=True):
        explain.column_dimensions[letter].width = width
    for row in explain.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    explain.freeze_panes = "A2"
    fill(workbook.create_sheet(EXAMPLES_SHEET), example_rows())
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def kind_of(path: Path) -> str:
    """拡張子から形を決める。xlsx・csv 以外は TemplateError。"""
    suffix = path.suffix.casefold()
    if suffix == table.XLSX_SUFFIX:
        return "xlsx"
    if suffix == table.CSV_SUFFIX:
        return "csv"
    raise TemplateError(f"ひな形は {_join(SUFFIXES)} だけ書けます（ファイルの名前の終わりを {SUFFIXES[0]} か {SUFFIXES[1]} にしてください）")


def write_template(path: Path, devices: Sequence[Device] = (), *, overwrite: bool = False) -> Written:
    """ひな形を書く（``devices`` は、初めから入れておく今の機器）。既にあるファイル（``overwrite`` でないとき）・書けない場所・違う拡張子は TemplateError（何も書かない。書きかけも残さない）。"""
    kind = kind_of(path)
    data = render_xlsx(devices) if kind == "xlsx" else render_csv(devices)
    if overwrite and path.is_file():
        _replace(path, data)
        return Written(path, kind, len(devices))
    try:
        handle = path.open("xb")  # 新しく作るときだけ開く（既にあれば開けない）
    except FileExistsError:
        raise TemplateError(f"同じ名前のファイルがあるので書きません（上書きしません）: {path.name}") from None
    except FileNotFoundError:
        raise TemplateError(f"保存先のフォルダがありません: {path.parent}") from None
    except IsADirectoryError:
        raise TemplateError(f"フォルダの名前が指定されています。ファイルの名前を指定してください: {path}") from None
    except OSError as exc:
        raise TemplateError(f"ファイルを作れません（{exc.strerror or type(exc).__name__}）: {path}") from None
    try:
        with handle:
            handle.write(data)
    except OSError as exc:
        _remove_quietly(path)
        raise TemplateError(f"ファイルを書けません（{exc.strerror or type(exc).__name__}）: {path}") from None
    return Written(path, kind, len(devices))


def _replace(path: Path, data: bytes) -> None:
    """今あるファイルを置き換える。同じフォルダの仮のファイルに書き終えてから入れ替える。"""
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.stem}-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(data)
        os.replace(temporary, path)
    except OSError as exc:
        if temporary is not None:
            _remove_quietly(temporary)
        raise TemplateError(f"ファイルを置き換えられません（{exc.strerror or type(exc).__name__}）。Excel などで開いていれば閉じてください: {path}") from None


def _remove_quietly(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass
