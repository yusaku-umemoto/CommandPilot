"""取り込みの表の読み取り（``settings/devices/table.py``）に REQ-97 で足した省ける指定：中身のバイト列から読む・貼り付けた文を表にする・全部のシート・シートの指定・
見出しの行の番号・列の対応・上の行で埋める列。**省くと今までと同じ動き**であることも確かめる。値はすべて架空。
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from commandpilot.settings.devices import table as tb
from commandpilot.settings.devices.table import TableError


def csv_bytes(*lines: str) -> bytes:
    return ("\n".join(lines) + "\n").encode("utf-8")


def xlsx_bytes(sheets: dict[str, list[list[object]]]) -> bytes:
    from openpyxl import Workbook

    book = Workbook()
    first = True
    for title, rows in sheets.items():
        ws = book.active if first else book.create_sheet()
        ws.title = title
        first = False
        for row in rows:
            ws.append(row)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def cells_of(table: tb.Table, *roles: str) -> list[tuple[str, ...]]:
    return [tuple(row.cells[role] for role in roles) for row in table.rows]


# --- 省くと今までと同じ ---


def test_without_the_new_specs_the_bytes_reader_equals_the_file_reader(tmp_path: Path):
    data = csv_bytes("name,host,kind", "sw1,192.0.2.11,ssh", "", "sw2,192.0.2.12,telnet")
    path = tmp_path / "list.csv"
    path.write_bytes(data)
    assert tb.read_table_bytes("list.csv", data) == tb.read_table(path)
    assert tb.build_table(tb.read_raw_rows(path)) == tb.read_table(path)


def test_the_old_single_sheet_reader_still_reads_only_the_first_sheet(tmp_path: Path):
    data = xlsx_bytes({"一枚目": [["name", "host", "kind"], ["sw1", "192.0.2.11", "ssh"]], "二枚目": [["name", "host", "kind"], ["sw9", "192.0.2.19", "ssh"]]})
    path = tmp_path / "list.xlsx"
    path.write_bytes(data)
    assert cells_of(tb.read_table(path), "name") == [("sw1",)]


def test_unknown_headers_are_still_an_error_without_a_column_spec():
    data = csv_bytes("装置名,管理IP,機種", "sw1,192.0.2.11,IOS")
    with pytest.raises(TableError, match="知らない見出し"):
        tb.read_table_bytes("list.csv", data)


# --- 中身のバイト列・文字コード ---


def test_shift_jis_bytes_are_read_like_utf_8():
    lines = ["機器名,ホスト,接続方式,フォルダ", "東京スイッチ,192.0.2.11,ssh,東京/本社"]
    utf8 = tb.read_table_bytes("list.csv", csv_bytes(*lines))
    sjis = tb.read_table_bytes("list.csv", ("\n".join(lines) + "\n").encode("cp932"))
    assert sjis == utf8 and cells_of(sjis, "name", "folder") == [("東京スイッチ", "東京/本社")]


def test_a_utf_8_bom_is_removed_and_bytes_that_are_neither_utf_8_nor_shift_jis_are_refused():
    bom = b"\xef\xbb\xbf" + csv_bytes("name,host,kind", "sw1,192.0.2.11,ssh")
    assert cells_of(tb.read_table_bytes("list.csv", bom), "name") == [("sw1",)]
    with pytest.raises(TableError, match="文字コード"):
        tb.read_table_bytes("list.csv", b"name,host,kind\n\x81\x20,\xff,\xfe\n")


def test_the_old_excel_format_is_refused_for_bytes_too():
    with pytest.raises(TableError, match=".xlsx"):
        tb.read_sheets_bytes("list.xls", b"x")


# --- シート ---


def test_all_the_sheets_come_back_with_their_names_and_rows():
    data = xlsx_bytes({"東京": [["name", "host", "kind"], ["sw1", "192.0.2.11", "ssh"]], "大阪": [["題名"], ["name", "host", "kind"], ["sw2", "198.51.100.12", "ssh"]]})
    sheets = tb.read_sheets_bytes("list.xlsx", data)
    assert [sheet.name for sheet in sheets] == ["東京", "大阪"]
    assert sheets[1].rows[0][0] == 1 and sheets[1].rows[0][1][0] == "題名" and sheets[1].rows[2] == (3, ["sw2", "198.51.100.12", "ssh"])


def test_a_csv_is_one_sheet_without_a_name():
    sheets = tb.read_sheets_bytes("list.csv", csv_bytes("name,host,kind", "sw1,192.0.2.11,ssh"))
    assert len(sheets) == 1 and sheets[0].name == ""


def test_the_second_sheet_is_read_by_its_name_and_a_missing_sheet_is_refused():
    data = xlsx_bytes({"東京": [["name", "host", "kind"], ["sw1", "192.0.2.11", "ssh"]], "大阪": [["name", "host", "kind"], ["sw2", "198.51.100.12", "ssh"]]})
    assert cells_of(tb.read_table_bytes("list.xlsx", data, sheet="大阪"), "name") == [("sw2",)]
    assert cells_of(tb.read_table_bytes("list.xlsx", data), "name") == [("sw1",)]  # 省くと1枚目
    with pytest.raises(TableError, match="シート「北海道」がありません"):
        tb.read_table_bytes("list.xlsx", data, sheet="北海道")
    with pytest.raises(TableError, match="シートがありません"):
        tb.pick_sheet([], None)


# --- 見出しの行・列の対応・埋める列 ---


TITLED = ["2026年度 機器台帳,", "", "装置名,管理IP,機種", "sw1,192.0.2.11,IOS", "sw2,192.0.2.12,Linux"]


def test_a_title_row_above_the_header_is_skipped_with_the_header_row_number_and_the_rows_keep_their_file_numbers():
    table = tb.read_table_bytes("list.csv", csv_bytes(*TITLED), header_row=3, columns={"name": 1, "host": 2, "platform": 3})
    assert table.columns == ("name", "host", "platform")
    assert cells_of(table, "name", "host", "platform") == [("sw1", "192.0.2.11", "IOS"), ("sw2", "192.0.2.12", "Linux")]
    assert [row.number for row in table.rows] == [4, 5]


def test_the_header_row_number_must_exist_in_the_table():
    with pytest.raises(TableError, match="見出しの行（9 行目）が表にありません"):
        tb.read_table_bytes("list.csv", csv_bytes(*TITLED), header_row=9, columns={"name": 1, "host": 2})
    with pytest.raises(TableError, match="見出しの行（2 行目）が表にありません"):  # 空の行は、行の番号があっても「見える行」ではない（空の行は読み取りが飛ばす前の番号）
        tb.build_table([(1, ["a"]), (3, ["b"])], header_row=2, columns={"name": 1})


def test_a_header_row_with_the_legacy_header_words_and_no_column_spec_reads_by_the_words():
    table = tb.read_table_bytes("list.csv", csv_bytes("題名,", "機器名,ホスト,接続方式", "sw1,192.0.2.11,ssh"), header_row=2)
    assert cells_of(table, "name", "host", "kind") == [("sw1", "192.0.2.11", "ssh")]


def test_a_column_spec_does_not_read_the_header_words_and_one_column_can_have_two_roles():
    table = tb.read_table_bytes("list.csv", csv_bytes("x,y,z", "sw1,192.0.2.11,IOS"), columns={"name": 1, "host": 2, "hostname": 1})
    assert cells_of(table, "name", "host", "hostname") == [("sw1", "192.0.2.11", "sw1")]


@pytest.mark.parametrize("columns, message", [
    ({"nothing": 1}, "知らない列の役割"), ({"name": 0}, "列の番号は1以上"), ({"name": -1}, "列の番号は1以上"), ({"name": True}, "列の番号は1以上"), ({"name": "1"}, "列の番号は1以上"),
])
def test_a_wrong_column_spec_is_refused(columns, message):
    with pytest.raises(TableError, match=message):
        tb.read_table_bytes("list.csv", csv_bytes("a,b", "x,y"), columns=columns)


def test_a_column_beyond_the_row_reads_as_empty():
    table = tb.read_table_bytes("list.csv", csv_bytes("a,b", "sw1,192.0.2.11", "sw2"), columns={"name": 1, "host": 2, "folder": 5})
    assert cells_of(table, "host", "folder") == [("192.0.2.11", ""), ("", "")]


MERGED = ["拠点,機器名,ホスト", "東京,sw1,192.0.2.11", ",sw2,192.0.2.12", "大阪,sw3,198.51.100.13", ",sw4,198.51.100.14", ",,"]


def test_a_cell_left_empty_by_a_merged_range_is_filled_from_the_row_above():
    table = tb.read_table_bytes("list.csv", csv_bytes(*MERGED), columns={"folder": 1, "name": 2, "host": 3}, fill_down=(1,))
    assert cells_of(table, "folder", "name") == [("東京", "sw1"), ("東京", "sw2"), ("大阪", "sw3"), ("大阪", "sw4")]  # 全部が空の行は、埋める前の値で見て飛ばす


def test_without_fill_down_the_empty_cells_stay_empty_and_a_column_that_starts_empty_is_not_invented():
    table = tb.read_table_bytes("list.csv", csv_bytes(*MERGED), columns={"folder": 1, "name": 2, "host": 3})
    assert cells_of(table, "folder")[1] == ("",)
    first_empty = tb.read_table_bytes("list.csv", csv_bytes("拠点,機器名,ホスト", ",sw1,192.0.2.11", "東京,sw2,192.0.2.12"), columns={"folder": 1, "name": 2, "host": 3}, fill_down=(1,))
    assert cells_of(first_empty, "folder") == [("",), ("東京",)]  # 上に値が無い欄は、作らない


def test_fill_down_also_works_with_the_legacy_header_reading_and_must_be_a_positive_integer():
    data = csv_bytes("name,host,kind,folder", "sw1,192.0.2.11,ssh,東京", "sw2,192.0.2.12,ssh,", "sw3,192.0.2.13,ssh,")
    table = tb.read_table_bytes("list.csv", data, fill_down=(4,))
    assert cells_of(table, "folder") == [("東京",), ("東京",), ("東京",)]
    for bad in (0, -2, True, "1"):
        with pytest.raises(TableError, match="上の行で埋める列の番号"):
            tb.read_table_bytes("list.csv", data, fill_down=(bad,))  # type: ignore[arg-type]


def test_filled_rows_returns_the_raw_rows_below_the_header_with_the_cells_filled():
    raw = tb.rows_from_text("題名\t\n拠点\t機器\n東京\tsw1\n\tsw2\n\t\n大阪\tsw3", "\t")
    rows = tb.filled_rows(raw, 2, (1,))
    assert rows == [(3, ["東京", "sw1"]), (4, ["東京", "sw2"]), (6, ["大阪", "sw3"])]
    with pytest.raises(TableError, match="見出しの行（8 行目）が表にありません"):
        tb.filled_rows(raw, 8)


# --- 貼り付けた文 ---


def test_a_pasted_tab_table_is_read_with_the_same_specs():
    text = "題名\t\n装置名\t管理IP\nsw1\t192.0.2.11\nsw2\t192.0.2.12"
    table = tb.table_from_text(text, header_row=2, columns={"name": 1, "host": 2})
    assert cells_of(table, "name", "host") == [("sw1", "192.0.2.11"), ("sw2", "192.0.2.12")]
    plain = tb.table_from_text("name\thost\tkind\nsw1\t192.0.2.11\tssh")
    assert cells_of(plain, "name", "kind") == [("sw1", "ssh")]
    comma = tb.table_from_text("name,host,kind\nsw1,192.0.2.11,ssh", delimiter=",")
    assert cells_of(comma, "name") == [("sw1",)]


def test_an_empty_table_and_a_broken_csv_are_refused():
    with pytest.raises(TableError, match="空"):
        tb.build_table([], header_row=1, columns={"name": 1})
    with pytest.raises(TableError, match="CSV として読めません"):
        tb.rows_from_text('name,host\n"sw1,192.0.2.11\n"x"y,1', ",")


def test_five_hundred_rows_keep_every_value_and_the_file_row_numbers():
    lines = ["装置名,管理IP,機種"] + [f"sw{i:03d},192.0.2.{i % 250 + 1},{'IOS' if i % 2 else 'Linux'}" for i in range(1, 501)]
    table = tb.read_table_bytes("list.csv", csv_bytes(*lines), columns={"name": 1, "host": 2, "platform": 3})
    assert len(table.rows) == 500 and [row.number for row in table.rows] == list(range(2, 502))
    assert all(row.cells["name"] == f"sw{i:03d}" and row.cells["host"] == f"192.0.2.{i % 250 + 1}" for i, row in enumerate(table.rows, start=1))
