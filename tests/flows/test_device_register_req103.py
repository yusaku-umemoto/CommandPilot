"""REQ-103：AI の一括登録で、機種が分からないときは聞かずに空のまま出し（機種が空の行）、2段の見出しをつないで見せる。LLM は呼ばない。値はすべて架空
（アドレスは 192.0.2.0/24・198.51.100.0/24・203.0.113.0/24）。

- 「機種が空」の見分け：機種の列が無い表・機種の欄が空の表・文の行・画像の行・台帳。unsupported と読み替えられない値（「謎」）は空ではない
- 行ごとに機種を選ぶと、まとめて入れる対象（``blank_rows``）から外れる
- 2段の見出し：Excel の結合セル・CSV の同じ見出しの並びを「上 / 下」とつなぐ。値の例は下の段より下から取る。送る文は変えない。1段の見出しは今のまま
"""

from __future__ import annotations

import io

import pytest
from openpyxl import Workbook

from commandpilot.flows import device_register as reg
from commandpilot.parts.device_list import part as list_part
from commandpilot.settings.devices.model import DeviceList

ROW_REASONS_BLANK = reg.REASON_PLATFORM_BLANK


def csv_source(*lines: str) -> reg.Source:
    made = reg.load_table_bytes("list.csv", ("\n".join(lines) + "\n").encode("utf-8"))
    assert isinstance(made, reg.Source), made
    return made


def xlsx_source(rows: list[list], merges: tuple[str, ...] = ()) -> reg.Source:
    book = Workbook()
    for row in rows:
        book.active.append(row)
    for cell_range in merges:
        book.active.merge_cells(cell_range)
    buffer = io.BytesIO()
    book.save(buffer)
    made = reg.load_table_bytes("list.xlsx", buffer.getvalue())
    assert isinstance(made, reg.Source), made
    return made


def reading(**more) -> list_part.TableReading:
    base = {
        "sheet": 1, "header_row": 1, "columns": [{"role": "name", "column": 1}, {"role": "host", "column": 2}],
        "fill_down_columns": [], "kind_values": [], "kind_default": "ssh",
        "platform_values": [{"value": "Linux", "to": "linux"}, {"value": "IOS", "to": "cisco-ios"}, {"value": "NX-OS", "to": "unsupported"}],
        "platform_default": "", "folder_plan": {"mode": "fixed", "fixed": "東京"}, "skip_rows": [], "skip_values": [],
    }
    base.update(more)
    return list_part.TableReading.model_validate(base)


PLATFORM_COLUMNS = [{"role": "name", "column": 1}, {"role": "host", "column": 2}, {"role": "platform", "column": 3}]


def text_row(name: str, host: str, platform: str = "", folder: str = "東京") -> list_part.TextRow:
    return list_part.TextRow(name=name, host=host, kind="ssh", platform=platform, folder=folder)


def evaluated(proposal: reg.Proposal, **more) -> reg.Evaluation:
    result = reg.evaluate(proposal, DeviceList(), None, None, **more)
    assert not result.problem, result.problem
    return result


# ---------------------------------------------------------------- 「機種が空」の見分け


def test_a_table_without_a_platform_column_and_an_empty_default_gives_blank_platform_rows():
    source = csv_source("name,host", "sw1,192.0.2.11", "sw2,192.0.2.12", "sw3,192.0.2.13")
    proposal = reg.proposal_from_reading(source, reading())
    assert proposal.rows == () and [reason for _row, reason in proposal.pending] == [ROW_REASONS_BLANK] * 3
    result = evaluated(proposal)
    assert result.rows == () and [item.row for item in result.excluded] == [2, 3, 4]
    assert all(item.blank_platform and item.pickable for item in result.excluded)
    assert result.blank_rows == (2, 3, 4)


def test_a_table_with_a_platform_default_has_no_blank_row():
    source = csv_source("name,host", "sw1,192.0.2.11")
    proposal = reg.proposal_from_reading(source, reading(platform_default="cisco-ios"))
    assert [row.cells["name"] for row in proposal.rows] == ["sw1"] and proposal.pending == ()
    assert evaluated(proposal).blank_rows == ()


def test_an_empty_cell_in_the_platform_column_is_blank_but_a_value_that_cannot_be_read_is_not():
    source = csv_source("name,host,platform", "sw1,192.0.2.11,IOS", "sw2,192.0.2.12,", "sw3,192.0.2.13,謎", "sw4,192.0.2.14,NX-OS")
    proposal = reg.proposal_from_reading(source, reading(columns=PLATFORM_COLUMNS))
    reasons = {row.cells["name"]: reason for row, reason in proposal.pending}
    assert reasons == {"sw2": ROW_REASONS_BLANK, "sw3": reg.REASON_PLATFORM_UNKNOWN, "sw4": reg.REASON_UNSUPPORTED}
    result = evaluated(proposal)
    assert {item.name: item.blank_platform for item in result.excluded} == {"sw2": True, "sw3": False, "sw4": False}
    assert result.blank_rows == (3,)  # 空なのは sw2 だけ（「謎」は書かれた値、unsupported は扱えない機種）


def test_text_rows_and_image_rows_with_an_empty_platform_are_blank_and_unsupported_ones_are_not():
    source = reg.load_text("memo.txt", "core-sw1 192.0.2.11\nweb1 192.0.2.12\nnx1 192.0.2.13")
    assert isinstance(source, reg.Source)
    proposal = reg.proposal_from_text_rows(source, [text_row("core-sw1", "192.0.2.11"), text_row("web1", "192.0.2.12", "linux"), text_row("nx1", "192.0.2.13", "unsupported")])
    assert {row.cells["name"]: reason for row, reason in proposal.pending} == {"core-sw1": ROW_REASONS_BLANK, "nx1": reg.REASON_UNSUPPORTED}
    result = evaluated(proposal)
    assert [card.device.name for card in result.rows] == ["web1"] and result.blank_rows == (1,)
    image = reg.load_image("rack.png", [type("Image", (), {"data": b"\x89PNG-example", "mime": "image/png", "width": 10, "height": 10})()])
    assert isinstance(image, reg.Source)
    from_image = reg.proposal_from_image_rows(image, [text_row("sw1", "192.0.2.21"), text_row("sw2", "192.0.2.22", "unsupported"), text_row("sw3", "192.0.2.23", "cisco-ios")])
    assert {row.cells["name"]: reason for row, reason in from_image.pending} == {"sw1": ROW_REASONS_BLANK, "sw2": reg.REASON_UNSUPPORTED}
    assert evaluated(from_image).blank_rows == (1,)


def test_choosing_a_platform_for_a_row_takes_it_out_of_the_blank_rows():
    source = csv_source("name,host", "sw1,192.0.2.11", "sw2,192.0.2.12", "sw3,192.0.2.13")
    proposal = reg.proposal_from_reading(source, reading())
    picked = evaluated(proposal, picks={3: "linux"})
    assert [card.device.name for card in picked.rows] == ["sw2"] and picked.blank_rows == (2, 4)
    assert [item.row for item in picked.picked] == [3]  # 選んだ行は、選んだ機種を見せる欄に残る（行ごとの選び直しのため）。まとめて入れる対象には入らない
    assert evaluated(proposal, picks={2: "linux", 3: "linux", 4: "cisco-ios"}).blank_rows == ()


LEDGER_HEADER = "device_id,hostname,mgmt_ip,method,platform,ledger_group"


def test_a_ledger_row_with_an_empty_platform_is_blank_and_one_with_another_platform_is_not():
    source = csv_source(LEDGER_HEADER, "d1,sw1,192.0.2.11,ssh,,tokyo", "d2,sw2,192.0.2.12,ssh,nxos,tokyo", "d3,sw3,192.0.2.13,ssh,ios,tokyo")
    assert source.template is not None and source.template.ledger is not None
    result = evaluated(reg.proposal_from_template(source))
    by_name = {item.name: item for item in result.excluded}
    assert set(by_name) == {"d1", "d2"} and by_name["d1"].blank_platform and not by_name["d2"].blank_platform  # 台帳の行の名前は device_id
    assert [card.device.name for card in result.rows] == ["d3"]
    assert result.blank_rows == (by_name["d1"].row,)
    after_pick = evaluated(reg.proposal_from_template(source), picks={by_name["d1"].row: "linux"})
    assert after_pick.blank_rows == () and "d1" in [card.device.name for card in after_pick.rows]


def test_rows_dropped_for_another_reason_are_not_blank_rows():
    source = csv_source("name,host,platform", "sw1,192.0.2.11,", "sw2,192.0.2.12,")
    proposal = reg.proposal_from_reading(source, reading(columns=PLATFORM_COLUMNS, skip_rows=[{"row": 3, "reason": "廃止"}]))
    result = evaluated(proposal)
    assert [item.name for item in result.excluded] == ["sw1", "sw2"] and result.blank_rows == (2,)


# ---------------------------------------------------------------- 2段の見出し


def two_tier_xlsx() -> reg.Source:
    """題名の行を横に結合・「管理」が2列にまたがり・拠点と機器名の列は縦に結合した、2段の見出しの表。"""
    rows = [
        ["機器一覧 2026", None, None, None],
        ["拠点", "機器名", "管理", None],
        [None, None, "IP", "方式"],
        ["東京", "sw1", "192.0.2.11", "ssh"],
        [None, "sw2", "192.0.2.12", "telnet"],
    ]
    return xlsx_source(rows, ("A1:D1", "A2:A3", "B2:B3", "C2:D2"))


def test_a_two_tier_xlsx_header_is_joined_and_the_examples_come_from_below_the_lower_tier():
    [sheet] = reg.column_infos(two_tier_xlsx())
    assert [info.header for info in sheet.columns] == ["拠点", "機器名", "管理 / IP", "管理 / 方式"]
    assert [info.example for info in sheet.columns] == ["東京", "sw1", "192.0.2.11", "ssh"]  # データの1行目から（下の段の「IP」「方式」は例にしない）


def test_the_text_sent_for_a_two_tier_xlsx_is_exactly_what_it_was_before():
    rendered = reg.render(two_tier_xlsx())
    assert isinstance(rendered, reg.Rendered)
    assert rendered.text == "\n".join([
        "シート 1「Sheet」（列の数 4。空でない行 5）",
        "行 1: 機器一覧 2026 |  |  | ",
        "行 2: 拠点 | 機器名 | 管理 | ",
        "行 3:  |  | IP | 方式",
        "行 4: 東京 | sw1 | 192.0.2.11 | ssh",
        "行 5:  | sw2 | 192.0.2.12 | telnet",
    ])


def test_a_header_row_with_equal_headings_in_a_csv_is_joined_with_the_row_below():
    source = csv_source("機器一覧,,,", "拠点,機器名,管理,管理", ",,IP,方式", "東京,sw1,192.0.2.11,ssh", "東京,sw2,192.0.2.12,telnet")
    [sheet] = reg.column_infos(source)
    assert [info.header for info in sheet.columns] == ["拠点", "機器名", "管理 / IP", "管理 / 方式"]
    assert [info.example for info in sheet.columns] == ["東京", "sw1", "192.0.2.11", "ssh"]


def test_a_column_with_an_empty_header_does_not_show_the_header_of_the_lower_tier_as_its_example():
    rows = [
        ["拠点", "機器名", "管理", None, None],
        [None, None, "IP", "方式", None],
        ["東京", "sw1", "192.0.2.11", "ssh", "メモ1"],
    ]
    [sheet] = reg.column_infos(xlsx_source(rows, ("C1:D1",)))
    assert sheet.columns[4].header == "" and sheet.columns[4].example == "メモ1"
    assert [info.header for info in sheet.columns[2:4]] == ["管理 / IP", "管理 / 方式"]


def test_the_lower_tier_can_be_the_row_found_as_the_header():
    """見出しの語が多いのが下の段のとき（上の1つ上と組にする）。"""
    rows = [
        ["拠点", "管理", None, "メモ欄"],
        [None, "IP", "ホスト", None],
        ["東京", "192.0.2.11", "sw1", "a"],
    ]
    [sheet] = reg.column_infos(xlsx_source(rows, ("B1:C1",)))
    assert [info.header for info in sheet.columns] == ["拠点", "管理 / IP", "管理 / ホスト", "メモ欄"]
    assert [info.example for info in sheet.columns] == ["東京", "192.0.2.11", "sw1", "a"]


def test_a_long_two_tier_header_is_cut_at_80_characters():
    top, low = "あ" * 39, "い" * 39  # 40文字以内（下の段の長さの決まり）。つなぐと 81 文字
    rows = [["機器名", top, None], ["", low, "IP"], ["sw1", "192.0.2.11", "x"]]
    [sheet] = reg.column_infos(xlsx_source(rows, ("B1:C1",)))
    assert len(sheet.columns[1].header) == 80 and sheet.columns[1].header.startswith("あ" * 39 + " / ")


def test_a_password_like_word_in_either_tier_still_gets_a_warning():
    rows = [["拠点", "機器名", "ログイン", None], [None, None, "User", "Password"], ["東京", "sw1", "admin-x", "Zq-value"]]
    [sheet] = reg.column_infos(xlsx_source(rows, ("C1:D1",)))
    assert sheet.columns[2].warning_words and sheet.columns[3].warning_words
    assert not sheet.columns[0].warning_words and not sheet.columns[1].warning_words


# ---------------------------------------------------------------- 1段の見出しは今のまま


def test_one_tier_headers_are_listed_as_before():
    plain = csv_source("機器名,ホスト,機種,備考", "sw1,192.0.2.11,IOS,a", "sw2,192.0.2.12,Linux,b")
    assert [(i.header, i.example) for i in reg.column_infos(plain)[0].columns] == [("機器名", "sw1"), ("ホスト", "192.0.2.11"), ("機種", "IOS"), ("備考", "a")]
    titled = csv_source("機器一覧 2026,,,", "機器名,ホスト,,備考", "sw1,192.0.2.11,x,a", "sw2,192.0.2.12,y,b")
    assert [(i.header, i.example) for i in reg.column_infos(titled)[0].columns] == [("機器名", "sw1"), ("ホスト", "192.0.2.11"), ("", "x"), ("備考", "a")]
    no_word = csv_source("sw1,192.0.2.1,x", "sw2,192.0.2.2,y")
    assert [(i.header, i.example) for i in reg.column_infos(no_word)[0].columns] == [("sw1", "sw2"), ("192.0.2.1", "192.0.2.2"), ("x", "y")]
    book = xlsx_source([["機器名", "ホスト", "備考"], ["sw1", "192.0.2.11", "a"], ["sw2", "192.0.2.12", "b"]])
    assert [(i.header, i.example) for i in reg.column_infos(book)[0].columns] == [("機器名", "sw1"), ("ホスト", "192.0.2.11"), ("備考", "a")]
    merged_title = xlsx_source([["機器一覧", None, None, None], ["機器名", "ホスト", None, "備考"], ["sw1", "192.0.2.11", "x", "a"]], ("A1:D1",))
    assert [(i.header, i.example) for i in reg.column_infos(merged_title)[0].columns] == [("機器名", "sw1"), ("ホスト", "192.0.2.11"), ("", "x"), ("備考", "a")]


def test_a_merged_header_with_data_rows_right_below_it_is_listed_as_before():
    """見出しが横に結合されていても、すぐ下がデータの行（アドレスがある）なら、2段とは見ない。"""
    book = xlsx_source([["機器名", "管理", None], ["sw1", "192.0.2.11", "192.0.2.12"], ["sw2", "192.0.2.21", "192.0.2.22"]], ("B1:C1",))
    [sheet] = reg.column_infos(book)
    assert [(info.header, info.example) for info in sheet.columns] == [("機器名", "sw1"), ("管理", "192.0.2.11"), ("", "192.0.2.12")]
    csv = csv_source("機器名,ホスト,ホスト", "sw1,192.0.2.11,192.0.2.12")
    assert [(info.header, info.example) for info in reg.column_infos(csv)[0].columns] == [("機器名", "sw1"), ("ホスト", "192.0.2.11"), ("ホスト", "192.0.2.12")]


@pytest.mark.parametrize("date_cell", ["作成日 2026/12/06", "作成：情報システム課"])
def test_a_merged_title_row_with_another_cell_on_the_same_row_is_not_the_upper_tier(date_cell):
    """題名を横に結合し、同じ行の右に作成日などがある表の、1段の見出し。期待する値は、直す前のコードの出力（「機器一覧 / 拠点」などにしない）。"""
    book = xlsx_source([["機器一覧", None, None, date_cell], ["拠点", "機器名", "ホスト", "備考"], ["東京", "sw1", "192.0.2.11", "a"]], ("A1:C1",))
    assert [(i.header, i.example) for i in reg.column_infos(book)[0].columns] == [("拠点", "東京"), ("機器名", "sw1"), ("ホスト", "192.0.2.11"), ("備考", "a")]


def test_a_merged_header_over_data_rows_without_an_address_is_listed_as_before():
    """見出しを横に結合し、データの行にアドレスが無い（ホスト名だけの）表。期待する値は、直す前のコードの出力（データの1行目を下の段にしない）。"""
    book = xlsx_source([["機器名", "備考", None], ["core-sw1", "memo-a", "memo-b"], ["core-sw2", "memo-c", "memo-d"]], ("B1:C1",))
    assert [(i.header, i.example) for i in reg.column_infos(book)[0].columns] == [("機器名", "core-sw1"), ("備考", "memo-a"), ("", "memo-b")]


def test_a_title_row_alone_is_not_taken_as_the_upper_tier():
    """横に結合した題名の行（空でない欄が1つ）の下に1段の見出しがあっても、題名を上の段にしない。"""
    book = xlsx_source([["機器一覧 2026", None, None], ["拠点", "機器名", "備考"], ["東京", "sw1", "a"]], ("A1:C1",))
    assert [info.header for info in reg.column_infos(book)[0].columns] == ["拠点", "機器名", "備考"]


def test_an_excluded_column_after_a_two_tier_header_still_drops_the_values_and_keeps_the_text_the_same():
    source = two_tier_xlsx()
    chosen = reg.select_columns(source, {(1, 4)})
    assert isinstance(chosen, reg.Source)
    text = reg.render(chosen)
    assert isinstance(text, reg.Rendered) and "方式" not in text.text and "telnet" not in text.text and "192.0.2.12" in text.text
    assert reg.excluded_column_names(source, {(1, 4)}) == ("シート 1・列 4",)  # 外した列の名前の記録は、今のまま
