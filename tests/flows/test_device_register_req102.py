"""REQ-102：AI の一括登録で、表は送る列を選べる（外した列は見出しも値も送らず、登録の値の写しにも使わない）。画像の一覧も読む。LLM は偽。値はすべて架空。

- 列の一覧：見出し・値の例・注意の印（パスワード・ユーザー名・鍵・コミュニティらしい列）。初めは全部の列
- 列を外すと、送る文から見出しも値も消える。外した列の値は、AI の読み方から作る登録の案にも入らない（番号の振り直しも合っている）
- 全部外すと断る。外した列の名前には、見出しの無い表の値を入れない
- 指紋は、外した列と画像で変わる
- 画像：読み込み・送る文（ファイル名を入れない）・画像から読んだ行の案（空の名前・ホストは登録しない）
"""

from __future__ import annotations

import io

import pytest
from openpyxl import Workbook

from commandpilot.flows import device_register as reg
from commandpilot.parts.device_list import part as list_part
from commandpilot.parts.device_list.part import TextRow
from commandpilot.settings.devices.model import DeviceList

SECRET_VALUES = ("Zq1-first-val", "Zq2-second-val")
DEST = ["既定", "model-x", "api.example.test"]


def csv_source(header: str = "Hostname,PW,IP,備考", rows: tuple[str, ...] = ("sw1,Zq1-first-val,192.0.2.1,a", "sw2,Zq2-second-val,192.0.2.2,b")) -> reg.Source:
    made = reg.load_table_bytes("list.csv", ("\n".join([header, *rows]) + "\n").encode("utf-8"))
    assert isinstance(made, reg.Source), made
    return made


def xlsx_source() -> reg.Source:
    book = Workbook()
    for row in (["Hostname", "PW", "IP"], ["sw1", SECRET_VALUES[0], "192.0.2.1"], ["sw2", SECRET_VALUES[1], "192.0.2.2"]):
        book.active.append(row)
    buffer = io.BytesIO()
    book.save(buffer)
    made = reg.load_table_bytes("list.xlsx", buffer.getvalue())
    assert isinstance(made, reg.Source), made
    return made


def pasted_source() -> reg.Source:
    made = reg.load_pasted("Hostname\tPW\tIP\nsw1\tZq1-first-val\t192.0.2.1\nsw2\tZq2-second-val\t192.0.2.2")
    assert isinstance(made, reg.Source) and made.form == reg.FORM_TABLE, made
    return made


def text_of(source: reg.Source | reg.Refusal) -> str:
    assert isinstance(source, reg.Source), source
    made = reg.render(source)
    assert isinstance(made, reg.Rendered), made
    return made.text


def reading(**more) -> list_part.TableReading:
    base = {
        "sheet": 1, "header_row": 1, "columns": [{"role": "name", "column": 1}, {"role": "host", "column": 2}],
        "fill_down_columns": [], "kind_values": [], "kind_default": "ssh", "platform_values": [], "platform_default": "linux",
        "folder_plan": {"mode": "fixed", "fixed": "東京"}, "skip_rows": [], "skip_values": [],
    }
    base.update(more)
    return list_part.TableReading.model_validate(base)


# ---------------------------------------------------------------- 列の一覧


@pytest.mark.parametrize("make", [csv_source, xlsx_source, pasted_source])
def test_every_column_is_listed_with_its_header_and_an_example_and_all_of_them_are_sent_at_first(make):
    source = make()
    [sheet] = reg.column_infos(source)
    assert [info.header for info in sheet.columns][:3] == ["Hostname", "PW", "IP"]
    assert [info.example for info in sheet.columns][:3] == ["sw1", SECRET_VALUES[0], "192.0.2.1"]
    assert reg.select_columns(source, ()) is source  # 外す列が無ければ、渡された一覧のまま（全部の列が入る）
    text = text_of(source)
    for word in ("Hostname", "PW", "IP", *SECRET_VALUES, "sw1", "192.0.2.2"):
        assert word in text, word


@pytest.mark.parametrize("header, words", [("PW", "PW"), ("パスワード", "パスワード"), ("Password", "Password"), ("User", "User"), ("ユーザー名", "ユーザー名"), ("Community", "Community"), ("SSH鍵", None)])
def test_a_password_or_user_like_column_gets_a_mark_and_other_columns_do_not(header, words):
    source = csv_source(f"Hostname,{header},IP", ("sw1,Zq1-first-val,192.0.2.1", "sw2,Zq2-second-val,192.0.2.2"))
    [sheet] = reg.column_infos(source)
    marked = [info for info in sheet.columns if info.warning_words]
    assert [info.column for info in marked] == [2], (header, sheet.columns)
    if words is not None:
        assert words.lower() in [word.lower() for word in marked[0].warning_words]
    assert not sheet.columns[0].warning_words and not sheet.columns[2].warning_words  # 機器名・ホストの列には出ない


def test_the_header_is_the_row_with_the_most_header_words_among_the_first_five_rows():
    source = csv_source("Site list 2026,,,", ("Hostname,IP,User,PW", "sw1,192.0.2.1,adm,Zq1-first-val"))
    [sheet] = reg.column_infos(source)
    assert [info.header for info in sheet.columns] == ["Hostname", "IP", "User", "PW"]
    assert [info.example for info in sheet.columns] == ["sw1", "192.0.2.1", "adm", "Zq1-first-val"]  # 見出しより下の最初の空でない欄


def test_the_first_row_is_the_header_when_there_is_no_header_word():
    source = csv_source("sw1,192.0.2.1,x", ("sw2,192.0.2.2,y",))
    [sheet] = reg.column_infos(source)
    assert [info.header for info in sheet.columns] == ["sw1", "192.0.2.1", "x"] and [info.example for info in sheet.columns] == ["sw2", "192.0.2.2", "y"]


def test_a_text_list_and_an_image_have_no_columns():
    text = reg.load_text("memo.txt", "sw1 は 192.0.2.1")
    assert isinstance(text, reg.Source) and reg.column_infos(text) == () and reg.select_columns(text, {(1, 1)}) is text


# ---------------------------------------------------------------- 外した列は送らない・登録にも使わない


@pytest.mark.parametrize("make", [csv_source, xlsx_source, pasted_source])
def test_an_excluded_column_leaves_neither_its_header_nor_its_values_in_the_text(make):
    source = make()
    chosen = reg.select_columns(source, {(1, 2)})
    assert isinstance(chosen, reg.Source)
    text = text_of(chosen)
    assert "PW" not in text and not any(value in text for value in SECRET_VALUES), text
    assert "Hostname" in text and "192.0.2.1" in text and "sw2" in text  # 残した列はそのまま
    assert chosen.template is None  # ひな形として読んだ結果は持たせない


def test_the_remaining_columns_are_renumbered_and_the_row_numbers_stay_as_in_the_file():
    source = csv_source("Hostname,PW,IP,備考", ("sw1,Zq1-first-val,192.0.2.1,a", "sw2,Zq2-second-val,192.0.2.2,b"))
    chosen = reg.select_columns(source, {(1, 2)})
    assert isinstance(chosen, reg.Source)
    [sheet] = chosen.sheets
    assert sheet.column_count == 3 and [number for number, _cells in sheet.rows] == [1, 2, 3]
    assert sheet.rows[1][1] == ("sw1", "192.0.2.1", "a")


def test_the_excluded_value_cannot_get_into_the_proposal_and_the_numbers_match_the_new_columns():
    """外す前の2列目（PW）を外すと、AI の読み方の 2 列目は IP になる。登録の案にパスワードの値は入らない。"""
    source = csv_source("Hostname,PW,IP,備考", ("sw1,Zq1-first-val,192.0.2.1,a", "sw2,Zq2-second-val,192.0.2.2,b"))
    chosen = reg.select_columns(source, {(1, 2)})
    assert isinstance(chosen, reg.Source)
    proposal = reg.proposal_from_reading(chosen, reading(columns=[{"role": "name", "column": 1}, {"role": "host", "column": 2}]))
    assert isinstance(proposal, reg.Proposal)
    cells = [dict(row.cells) for row in proposal.rows]
    assert [item[reg.COL_HOST] for item in cells] == ["192.0.2.1", "192.0.2.2"]
    assert not any(value in str(cells) + str(proposal) for value in SECRET_VALUES)
    # 外した列の番号（元の2）は、新しい表では IP の列。元の4列目（備考）は新しい3列目で、4 を指す読み方は断る
    refused = reg.proposal_from_reading(chosen, reading(columns=[{"role": "name", "column": 1}, {"role": "host", "column": 4}]))
    assert isinstance(refused, reg.Refusal)


def test_a_sheet_whose_columns_are_all_excluded_stays_as_an_empty_sheet_and_the_others_are_sent():
    book = Workbook()
    book.active.title = "機器"
    book.active.append(["Hostname", "IP"])
    book.active.append(["sw1", "192.0.2.1"])
    other = book.create_sheet("メモ")
    other.append(["PW"])
    other.append(["Zq1-first-val"])
    buffer = io.BytesIO()
    book.save(buffer)
    source = reg.load_table_bytes("list.xlsx", buffer.getvalue())
    assert isinstance(source, reg.Source) and len(source.sheets) == 2
    chosen = reg.select_columns(source, {(2, 1)})
    assert isinstance(chosen, reg.Source)
    text = text_of(chosen)
    assert "Zq1-first-val" not in text and "（空のシート）" in text and "sw1" in text
    assert [sheet.number for sheet in chosen.sheets] == [1, 2]


def test_excluding_every_column_is_refused_with_a_reason():
    source = csv_source()
    refused = reg.select_columns(source, set(reg.all_column_keys(source)))
    assert isinstance(refused, reg.Refusal) and "送る列がありません" in refused.text and "1つ以上" in refused.text


# ---------------------------------------------------------------- 外した列の名前

def test_the_excluded_column_name_uses_the_header_only_when_the_header_row_is_clear():
    source = csv_source("Hostname,PW,IP", ("sw1,Zq1-first-val,192.0.2.1",))
    assert reg.excluded_column_names(source, {(1, 2)}) == ("シート 1・列 2「PW」",)


def test_the_excluded_column_name_never_holds_a_value_when_the_table_has_no_header():
    source = csv_source("sw1,Zq1-first-val,192.0.2.1", ("sw2,Zq2-second-val,192.0.2.2",))  # 見出しの語が無い：1行目は値
    names = reg.excluded_column_names(source, {(1, 2), (1, 3)})
    assert names == ("シート 1・列 2", "シート 1・列 3")
    assert not any(value in " ".join(names) for value in (*SECRET_VALUES, "192.0.2.1", "sw1"))


def test_the_excluded_column_name_leaves_out_a_header_cell_that_looks_like_a_value():
    source = csv_source("Hostname,192.0.2.9,IP", ("sw1,Zq1-first-val,192.0.2.1",))
    assert reg.excluded_column_names(source, {(1, 2)}) == ("シート 1・列 2",)


# ---------------------------------------------------------------- 指紋


def test_the_fingerprint_changes_with_the_excluded_columns_and_the_image_and_stays_the_same_without_them():
    base = reg.fingerprint("文", DEST)
    assert reg.fingerprint("文", DEST, excluded=(), image_sha256="") == base  # どちらも無いときは今までと同じ
    one = reg.fingerprint("文", DEST, excluded=[(1, 2)])
    assert one != base and one != reg.fingerprint("文", DEST, excluded=[(1, 3)]) and one != reg.fingerprint("文", DEST, excluded=[(2, 2)])
    assert reg.fingerprint("文", DEST, excluded=[(1, 3), (1, 2)]) == reg.fingerprint("文", DEST, excluded=[(1, 2), (1, 3)])  # 並びは関係ない
    assert reg.fingerprint("文", DEST, image_sha256="a" * 64) != base
    assert reg.fingerprint("文", DEST, image_sha256="a" * 64) != reg.fingerprint("文", DEST, image_sha256="b" * 64)


# ---------------------------------------------------------------- 画像


class FakeImage:
    def __init__(self, data: bytes = b"\x89PNG-fake-bytes", mime: str = "image/png", width: int = 640, height: int = 480) -> None:
        self.data, self.mime, self.width, self.height = data, mime, width, height


def test_an_image_attachment_is_loaded_from_the_rebuilt_image_and_the_sha256_is_of_those_bytes():
    import hashlib

    fake = FakeImage()
    source = reg.load_attachment("rack-front.png", "image", b"original-bytes-with-exif", "", [fake])
    assert isinstance(source, reg.Source) and source.form == reg.FORM_IMAGE and source.image is not None
    assert source.image.sha256 == hashlib.sha256(fake.data).hexdigest() == source.sha256  # 元のバイト列ではなく、作り直した後のもの
    assert (source.image.width, source.image.height, source.image.mime) == (640, 480, "image/png")
    assert source.rows == 0


def test_an_image_attachment_without_a_rebuilt_image_is_refused():
    refused = reg.load_attachment("rack.png", "image", b"x", "", [])
    assert isinstance(refused, reg.Refusal) and "画像を読めませんでした" in refused.text


def test_the_text_for_an_image_is_a_fixed_sentence_without_the_file_name():
    source = reg.load_attachment("社外秘-rack-front.png", "image", b"x", "", [FakeImage()])
    assert isinstance(source, reg.Source)
    made = reg.render(source)
    assert isinstance(made, reg.Rendered)
    assert "画像1枚" in made.text and "幅 640 × 高さ 480 px" in made.text and "社外秘" not in made.text and "png" not in made.text
    assert made.warning_words == ()


def rows_of(*items: tuple[str, str, str]) -> list[TextRow]:
    return [TextRow(name=name, host=host, kind="ssh", platform=platform, folder="東京") for name, host, platform in items]  # type: ignore[arg-type]


def test_the_rows_read_from_an_image_become_a_proposal_marked_as_from_the_image_and_empty_names_or_hosts_are_not_registered():
    source = reg.load_attachment("rack.png", "image", b"x", "", [FakeImage()])
    assert isinstance(source, reg.Source)
    proposal = reg.proposal_from_image_rows(source, rows_of(("sw1", "192.0.2.1", "linux"), ("", "192.0.2.2", "linux"), ("sw3", "", "linux"), ("asa1", "192.0.2.4", "unsupported")))
    assert proposal.image is source.image  # 確かめの表に、画像を出すための印
    assert [row.number for row in proposal.rows] == [1]
    assert [(item.row, item.reason) for item in proposal.excluded] == [(2, reg.REASON_IMAGE_NO_NAME), (3, reg.REASON_IMAGE_NO_HOST)]
    assert [row.number for row, _reason in proposal.pending] == [4]  # 扱えない機種は、人が機種を選べば入る
    assert proposal.flags == {}  # 行は初めから選んだ状態で出す（見比べて外すのは人）


def test_the_host_shape_of_a_row_read_from_an_image_is_checked_by_the_import_check():
    """元の文が無いので名前・ホストが元の文にあるかは見ない。ホストの形（IP・ドメイン）は、今の取り込みの確かめが当たる。"""
    source = reg.load_attachment("rack.png", "image", b"x", "", [FakeImage()])
    assert isinstance(source, reg.Source)
    proposal = reg.proposal_from_image_rows(source, rows_of(("sw1", "192.0.2.1", "linux"), ("sw2", "not a host!!", "linux")))
    evaluation = reg.evaluate(proposal, DeviceList(), None, None)
    assert [card.device.name for card in evaluation.rows] == ["sw1"]
    assert [item.row for item in evaluation.excluded] == [2]
