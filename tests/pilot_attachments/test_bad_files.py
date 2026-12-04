"""悪いファイルの資料集。どれも、全体を失敗にするか（AttachmentError の符号）、切り詰めて警告の符号を付ける。"""

from __future__ import annotations

import io
import json
import struct
import zipfile
from datetime import date, timedelta

import pytest

from pilot_attachments import AttachmentError, ExtractOptions, Limits
from pilot_attachments._extract import _extract_in_process

from . import builders as b
from .helpers import joined, read, texts


def code_of(name: str, data: bytes, **options) -> str:
    with pytest.raises(AttachmentError) as caught:
        read(name, data, **options)
    return caught.value.code


def patch_central(data: bytes, offset: int, packer: str, value: int) -> bytes:
    """zip の中央ディレクトリの全項目の、先頭から ``offset`` 番目の値を書き換える（宣言を偽る・暗号化の印を付ける試験用）。"""
    out = bytearray(data)
    position = 0
    while True:
        position = out.find(b"PK\x01\x02", position)
        if position < 0:
            return bytes(out)
        struct.pack_into(packer, out, position + offset, value)
        position += 4


# ---- zip -----------------------------------------------------------------------------------------------------------


def rewrite(data: bytes, replacements: dict[str, bytes | str]) -> bytes:
    """zip の中の項目を差し替える。"""
    archive = zipfile.ZipFile(io.BytesIO(data))
    parts: dict[str, bytes | str] = {name: archive.read(name) for name in archive.namelist()}
    parts.update(replacements)
    return b.make_zip(parts)


def docx_with_part(name: str, content: bytes | str) -> bytes:
    return b.docx(b.para("x"), extra_parts={name: content})


def test_zip_bomb_declared_entry_size():
    data = docx_with_part("word/media/big.bin", b"\0" * (40 * 1024 * 1024))
    assert len(data) < 1_000_000  # 小さなファイルで、展開すると大きい
    assert code_of("bomb.docx", data) == "zip_too_large"


def test_zip_bomb_declared_total_size():
    parts = {f"word/media/p{n}.bin": b"\0" * (30 * 1024 * 1024) for n in range(5)}
    assert code_of("bomb.docx", b.docx(b.para("x"), extra_parts=parts)) == "zip_too_large"


def test_zip_bomb_with_forged_declared_size_is_not_expanded():
    data = docx_with_part("word/media/big.bin", b"\0" * (40 * 1024 * 1024))
    forged = patch_central(data, 24, "<I", 10)  # 宣言（展開後の大きさ）を 10 バイトと偽る
    assert code_of("bomb.docx", forged) in ("zip_too_large", "broken_file")


def test_actual_expansion_total_is_enforced_while_reading():
    """宣言が上限内でも、実際に読んだ分を数えて止める（合計の上限）。"""
    from pilot_attachments.safezip import SafeZip

    limits = Limits(zip_max_entry_bytes=1000, zip_max_total_bytes=1500)
    data = b.make_zip({"a.bin": b"a" * 700, "b.bin": b"b" * 700, "c.bin": b"c" * 100, "d.bin": b"d" * 100})
    package = SafeZip(data, Limits())
    package._limits = limits  # 宣言と実際が食い違う zip への備え（宣言の確かめをすり抜けた場合の、実際に読んだ分の数え）
    package.read("a.bin")
    package.read("b.bin")
    package.read("c.bin")
    with pytest.raises(AttachmentError) as caught:
        package.read("d.bin")
    assert caught.value.code == "zip_too_large"


def test_zip_too_many_entries():
    parts = {f"word/extra/{n}.txt": "x" for n in range(1001)}
    assert code_of("many.docx", b.docx(b.para("x"), extra_parts=parts)) == "zip_too_many_entries"


def test_zip_encrypted_flag():
    data = patch_central(b.docx(b.para("x")), 8, "<H", 0x0001)
    assert code_of("secret.docx", data) == "encrypted"


def test_office_ole_container_is_a_password_protected_file():
    data = bytes.fromhex("D0CF11E0A1B11AE1") + b"\0" * 512
    assert code_of("secret.xlsx", data) == "encrypted"


def test_macro_vba_project_part():
    assert code_of("m.docx", docx_with_part("word/vbaProject.bin", b"\0\0")) == "macro"


def test_macro_content_type():
    assert code_of("m.docx", b.docx(b.para("x"), macro=True)) == "macro"
    assert code_of("m.xlsx", b.xlsx({"S": b.row(1, b.cell("A1", 1))}, macro=True)) == "macro"


@pytest.mark.parametrize("entry", ["../evil.xml", "/etc/evil.xml", "word\\evil.xml", "C:evil.xml"])
def test_zip_bad_entry_path(entry):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr(zipfile.ZipInfo(entry), "x")
    assert code_of("p.docx", buffer.getvalue()) == "zip_bad_path"


def test_rels_pointing_outside_are_not_followed():
    outside = b.rels([("r1", "header", "../../outside.xml"), ("r2", "footer", "/../x.xml")], external=("https://example.com/x",))
    data = rewrite(b.docx(b.para("body text")), {"word/_rels/document.xml.rels": outside})
    document = read("o.docx", data)
    assert texts(document) == ["body text"]
    assert "external_links_ignored" in document.warnings


def test_external_hyperlink_is_ignored_with_warning():
    document = read("o.docx", b.docx(b.para("see link"), external_link="https://example.com/a"))
    assert "external_links_ignored" in document.warnings


# ---- XML（DOCTYPE・ENTITY） ----------------------------------------------------------------------------------------

BILLION = '<?xml version="1.0"?>\n<!DOCTYPE lol [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]>\n<root>&b;</root>'
EXTERNAL = '<?xml version="1.0"?>\n<!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/hosts">]>\n<r>&x;</r>'


@pytest.mark.parametrize("text", [BILLION, EXTERNAL, "<!DOCTYPE html><html/>"])
@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
def test_xml_doctype_and_entity_are_refused(text, encoding):
    data = text.replace('<?xml version="1.0"?>\n', f'<?xml version="1.0" encoding="{encoding.upper()}"?>\n').encode(encoding)
    assert code_of("a.xml", data) == "xml_forbidden"


def test_xml_doctype_inside_office_part_is_refused():
    document_xml = f'{b.XML_HEAD}<!DOCTYPE d [<!ENTITY e "boom">]><w:document xmlns:w="{b.NS_W}"><w:body>{b.para("&e;")}</w:body></w:document>'
    document_xml = document_xml.replace('encoding="UTF-8"', 'encoding="UTF-16"')
    data = rewrite(b.docx(b.para("x")), {"word/document.xml": document_xml.encode("utf-16")})  # UTF-16 でも、パーサーの段で断る
    assert code_of("d.docx", data) == "xml_forbidden"


def test_xml_broken_is_broken_file():
    assert code_of("a.xml", b"<a><b></a>") == "broken_file"


def test_xml_element_count_is_cut_with_warning():
    limits = Limits(xml_max_elements=50)
    xml = "<r>" + "".join(f"<i>{n}</i>" for n in range(500)) + "</r>"
    document = read("a.xml", xml.encode(), limits=limits)
    assert "elements_truncated" in document.warnings
    assert document.sections


# ---- 大きい・深い --------------------------------------------------------------------------------------------------


def test_huge_json_is_cut():
    data = json.dumps([{"name": f"switch-{n}", "address": f"192.0.2.{n % 250}"} for n in range(60_000)]).encode()
    document = read("big.json", data)
    assert {"chars_truncated", "sections_truncated"} & set(document.warnings)
    assert sum(len(s.text) for s in document.sections) <= Limits().max_chars
    assert len(document.sections) <= Limits().max_sections


def test_huge_csv_is_cut():
    rows = "\n".join(f"sw{n},192.0.2.{n % 250},core" for n in range(60_000))
    document = read("big.csv", ("host,address,role\n" + rows).encode())
    assert "chars_truncated" in document.warnings
    assert sum(len(s.text) for s in document.sections) <= Limits().max_chars


def test_json_deep_nesting_is_marked():
    depth = 100
    data = ("[" * depth + "1" + "]" * depth).encode()
    document = read("deep.json", data)
    assert "depth_truncated" in document.warnings
    assert "[depth limit]" in joined(document)


def test_json_extreme_nesting_is_too_deep():
    depth = 200_000
    assert code_of("deep.json", ("[" * depth + "]" * depth).encode()) in ("too_deep", "broken_file")


def test_xml_deep_nesting_is_marked():
    depth = 150
    data = ("<a>" * depth + "x" + "</a>" * depth).encode()
    document = read("deep.xml", data)
    assert "depth_truncated" in document.warnings


def test_json_nan_is_refused():
    assert code_of("n.json", b'{"a": NaN}') == "broken_file"
    assert code_of("n.json", b'{"a": Infinity}') == "broken_file"
    assert code_of("n.json", b"{not json") == "broken_file"


def test_section_text_is_split_into_short_pieces():
    document = read("long.txt", b"x" * 30_000)
    assert [len(s.text) for s in document.sections] == [8000, 8000, 8000, 6000]


# ---- PDF -----------------------------------------------------------------------------------------------------------


def test_password_protected_pdf_is_refused():
    assert code_of("locked.pdf", b.encrypted_pdf()) == "encrypted"


def test_pdf_pages_over_the_text_limit_are_cut():
    data = b.pdf([f"page number {n}" for n in range(1, 6)])
    document = read("p.pdf", data, limits=Limits(max_pdf_text_pages=2))
    assert "pdf_pages_truncated" in document.warnings
    assert [s.source.page for s in document.sections] == [1, 2]


def test_pdf_pages_over_the_ceiling_are_refused():
    data = b.pdf(["a", "b", "c", "d", "e"])
    assert code_of("p.pdf", data, limits=Limits(max_pdf_pages=3)) == "too_many_pages"


def test_broken_pdf():
    assert code_of("p.pdf", b"%PDF-1.4\nnot really a pdf") == "broken_file"


# ---- 画像 ----------------------------------------------------------------------------------------------------------


def test_image_wider_than_10000_px_is_refused():
    assert code_of("w.png", b.png(10_001, 1)) == "image_too_large"


def test_png_decompression_bomb_is_refused_before_loading():
    data = b.png(9_000, 9_000)  # 8100 万画素。ファイルは小さい
    assert len(data) < 1_000_000
    assert code_of("bomb.png", data) == "image_too_large"
    assert code_of("bomb2.png", b.png(6_500, 6_500)) == "image_too_large"  # 辺は 10000 以下だが画素数が 4000 万を超える


def test_large_image_is_downscaled():
    document = read("big.png", b.png(4_000, 3_000))
    (image,) = document.images
    assert max(image.width, image.height) == 2048
    assert "image_downscaled" in document.warnings
    assert len(image.data) <= Limits().image_max_bytes


def test_broken_image():
    assert code_of("x.png", b"\x89PNG\r\n\x1a\n" + b"garbage") == "broken_file"


# ---- 名前・中身の食い違い・大きさ -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    ["report\u202egpj.txt", "a\u200fb.txt", "a\u2066b.txt", "a\x00b.txt", "a\nb.txt", "dir/a.txt", "dir\\a.txt", "", "  ", "x" * 300 + ".txt"],
)
def test_bad_names(name):
    assert code_of(name, b"hello") == "invalid_name"


def test_unknown_extension():
    assert code_of("a.exe", b"MZ") == "unsupported_type"
    assert code_of("noext", b"x") == "unsupported_type"


def test_content_that_does_not_match_the_extension():
    assert code_of("a.png", b"just text") == "type_mismatch"
    assert code_of("a.txt", b.png()) == "type_mismatch"
    assert code_of("a.csv", b.pdf(["x"])) == "type_mismatch"
    assert code_of("a.docx", b"plain text") == "type_mismatch"
    assert code_of("a.pdf", b"plain text") == "type_mismatch"
    assert code_of("a.json", b.docx(b.para("x"))) == "type_mismatch"


def test_empty_file():
    assert code_of("a.txt", b"") == "empty_file"


def test_file_over_the_size_limit_is_not_read(monkeypatch):
    limits = Limits(max_file_bytes=100)

    def boom(*_a, **_k):
        raise AssertionError("読んではいけない")

    monkeypatch.setattr("pilot_attachments._extract._readers", boom)
    assert code_of("a.txt", b"x" * 101, limits=limits) == "file_too_large"


def test_invalid_options():
    for bad in (
        {"pdf_text_pages": (0,)},
        {"pdf_image_pages": (-1,)},
        {"cell_range": "ZZZZ"},
        {"line_range": (5, 2)},
        {"line_range": (0, 2)},
        {"sheets": (1,)},
    ):
        assert code_of("a.txt", b"x", **bad) == "invalid_options"
    with pytest.raises(AttachmentError) as caught:
        _extract_in_process("a.txt", b"x", "options")  # type: ignore[arg-type]
    assert caught.value.code == "invalid_options"


# ---- 文字コード・制御文字 ------------------------------------------------------------------------------------------


def test_cp932_and_utf16_and_bom():
    sample = "ホスト名,場所\nsw1,東京\n"
    assert joined(read("a.csv", sample.encode("cp932"))) == sample.strip()
    assert joined(read("a.csv", sample.encode("utf-16"))) == sample.strip()  # BOM 付き UTF-16
    assert joined(read("a.csv", b"\xef\xbb\xbf" + sample.encode("utf-8"))) == sample.strip()
    assert joined(read("a.txt", "設定のメモ".encode("cp932"))) == "設定のメモ"


def test_undecodable_bytes():
    assert code_of("a.txt", b"\x81\x20\xff\xfe\x80") == "decode_failed"
    assert code_of("a.csv", b"\xff\xfe\x00") == "decode_failed"  # 奇数の長さの UTF-16


def test_ansi_colored_log_is_cleaned_not_refused():
    log = "\x1b[31mERROR\x1b[0m link down\n\x1b]0;title\x07" + "abc\b\bXY\n" + "10%\r20%\r30%\r\n" + "bell\x07 and null\x00 end\n"
    document = read("console.log", log.encode())
    text = joined(document)
    assert "\x1b" not in text and "\x08" not in text and "\x07" not in text and "\x00" not in text and "\r" not in text
    assert text.splitlines()[0] == "ERROR link down"
    assert "aXY" in text  # BS は 1 つ前の字を消す
    assert "10%" in text and "30%" in text
    assert "control_chars_removed" in document.warnings


def test_bidi_controls_inside_text_are_removed():
    document = read("a.txt", "safe \u202egpj.exe\u202c text".encode())
    assert "\u202e" not in joined(document) and "control_chars_removed" in document.warnings


# ---- xlsx の細かい所 -----------------------------------------------------------------------------------------------


def test_xlsx_furigana_is_dropped():
    shared = (
        '<si><t>東京</t><rPh sb="0" eb="2"><t>トウキョウ</t></rPh><phoneticPr fontId="1"/></si>'
        "<si><r><t>Ab</t></r><r><t>Cd</t></r><rPh sb='0' eb='1'><t>furi</t></rPh></si>"
    )
    rows = b.row(1, b.cell("A1", 0, kind="s") + b.cell("B1", 1, kind="s"))
    document = read("f.xlsx", b.xlsx({"S": rows}, shared_xml=shared))
    assert joined(document) == "1| 東京 | AbCd"


def test_xlsx_dates_are_resolved():
    styles = (
        '<numFmts count="1"><numFmt numFmtId="164" formatCode="yyyy\\-mm\\-dd\\ hh:mm"/></numFmts>'
        '<cellXfs count="3"><xf numFmtId="0"/><xf numFmtId="14"/><xf numFmtId="164"/></cellXfs>'
    )
    serial = (date(2023, 3, 15) - date(1899, 12, 30)).days
    rows = b.row(1, b.cell("A1", serial, style=1) + b.cell("B1", serial + 0.5, style=2) + b.cell("C1", 1234, style=0))
    document = read("d.xlsx", b.xlsx({"S": rows}, styles_xml=styles))
    assert joined(document) == "1| 2023-03-15 | 2023-03-15T12:00:00 | 1234"
    serial_1904 = (date(2023, 3, 15) - date(1904, 1, 1)).days
    rows = b.row(1, b.cell("A1", serial_1904, style=1))
    document = read("d.xlsx", b.xlsx({"S": rows}, styles_xml=styles, date1904=True))
    assert joined(document) == "1| 2023-03-15"
    assert timedelta(days=serial) > timedelta(0)


def test_xlsx_hidden_sheet_and_rows_are_marked():
    rows = b.row(1, b.cell("A1", 1)) + b.row(2, b.cell("A2", 2), hidden=True)
    document = read("h.xlsx", b.xlsx({"Visible": b.row(1, b.cell("A1", 9)), "Secret": rows}, hidden=("Secret",)))
    by_sheet = {s.source.sheet: s.text for s in document.sections}
    assert by_sheet["Visible"] == "1| 9"
    assert by_sheet["Secret"].splitlines() == ["[hidden sheet]", "1| 1", "[hidden] 2| 2"]
    assert {"hidden_sheet", "hidden_rows"} <= set(document.warnings)


def test_xlsx_formula_values_are_stored_values_only():
    rows = b.row(1, b.cell("A1", 10) + b.cell("B1", 20, formula="A1*2") + b.cell("C1", "", formula="A1+B1"))
    document = read("f.xlsx", b.xlsx({"S": rows}))
    assert joined(document) == "1| 10 | 20"
    assert "formula_without_value" in document.warnings


def test_xlsx_cell_columns_beyond_xfd_are_skipped_not_expanded():
    """列の文字が多い番地（r="AAAAAAAAAAAA1"）で、列の並びが際限なく伸びてメモリを使い切らない。"""
    rows = b.row(1, b.cell("A1", "keep") + b.cell("AAAAAAAAAAAA1", "huge") + b.cell("XFE1", "over") + b.cell("XFD1", "last"))
    rows += f'<row r="{"9" * 5000}"><c r="A2"><v>7</v></c></row>'  # 桁の多すぎる行番号でも落ちない
    document = read("c.xlsx", b.xlsx({"S": rows}), limits=Limits(memory_bytes=256 * 1024 * 1024))
    whole = joined(document)
    assert whole.startswith("1| keep |") and "last" in whole  # 長い行は 8000 字ずつの区切りに分かれる
    assert "huge" not in whole and "over" not in whole
    assert len(whole) < 60_000  # A から XFD まで（16384 列）までの長さに収まる
    assert document.sections[0].source.cell_range.startswith("A1:XFD")


def test_xlsx_sequential_cells_stop_at_the_last_column():
    cells = "".join(f"<c><v>{n}</v></c>" for n in range(20_000))  # r の無いセル
    document = read("c.xlsx", b.xlsx({"S": f'<row r="1">{cells}</row>'}))
    assert len(document.sections[0].text.split(" | ")) <= 16384


def test_options_object_is_not_modified():
    options = ExtractOptions(line_range=(1, 2))
    _extract_in_process("a.txt", b"a\nb\nc\n", options)
    assert options.line_range == (1, 2)
