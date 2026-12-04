"""20 拡張子それぞれの読み取りと出典（架空の資料。試験の中で作る）。"""

from __future__ import annotations

import json

import pytest

from pilot_attachments import SUPPORTED_EXTENSIONS, Source

from . import builders as b
from .helpers import joined, read, texts

SAMPLES: dict[str, bytes] = {}


def test_twenty_extensions():
    assert len(SUPPORTED_EXTENSIONS) == 20


# ---- 画像・PDF -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name,data_factory", [("a.png", b.png), ("a.jpg", b.jpeg), ("a.jpeg", b.jpeg), ("a.webp", b.webp)])
def test_images(name, data_factory):
    document = read(name, data_factory())
    assert document.kind == "image"
    assert document.sections == ()
    (image,) = document.images
    assert image.id == "i1"
    assert image.source == Source(file=name)
    assert image.mime in ("image/jpeg", "image/png")
    assert image.data[:3] == b"\xff\xd8\xff" or image.data[:4] == b"\x89PNG"
    assert (image.width, image.height) == (64, 48) or name.endswith("webp")


def test_png_with_alpha_stays_png():
    document = read("t.png", b.png(alpha=True))
    assert document.images[0].mime == "image/png"


def test_pdf_text_pages_and_source():
    data = b.pdf(["first page text", "second page text", "third page text"])
    document = read("doc.pdf", data)
    assert document.kind == "pdf"
    assert [s.source.page for s in document.sections] == [1, 2, 3]
    assert "second page text" in document.sections[1].text
    assert document.sections[0].source.file == "doc.pdf"


def test_pdf_page_selection():
    data = b.pdf(["alpha one", "beta two", "gamma three"])
    document = read("doc.pdf", data, pdf_text_pages=(3, 1))
    assert [s.source.page for s in document.sections] == [3, 1]
    assert "gamma" in document.sections[0].text


def test_pdf_page_out_of_range_warns():
    document = read("doc.pdf", b.pdf(["only"]), pdf_text_pages=(1, 9))
    assert "page_out_of_range" in document.warnings
    assert [s.source.page for s in document.sections] == [1]


def test_pdf_image_pages():
    document = read("doc.pdf", b.pdf(["one", "two"]), pdf_text_pages=(), pdf_image_pages=(2,))
    assert document.sections == ()
    (image,) = document.images
    assert image.source.page == 2
    assert image.mime == "image/jpeg"
    assert max(image.width, image.height) <= 2048


# ---- Office --------------------------------------------------------------------------------------------------------


def test_docx_body_table_header_footnote_source():
    body = b.para("First paragraph") + b.para("Second paragraph") + b.docx_table([["Host", "Address"], ["sw1", "192.0.2.1"]]) + b.docx_sdt("Control text")
    data = b.docx(body, headers=("Header text",), footers=("Footer text",), footnotes=("Footnote text",))
    document = read("memo.docx", data)
    assert document.kind == "docx"
    by_part = {s.source.part: s for s in document.sections}
    assert set(by_part) == {"body", "header1", "footer1", "footnotes"}
    body_section = by_part["body"]
    assert "First paragraph" in body_section.text and "Host | Address" in body_section.text and "sw1 | 192.0.2.1" in body_section.text
    assert "Control text" in body_section.text
    assert (body_section.source.line_start, body_section.source.line_end) == (1, 7)
    assert by_part["header1"].text == "Header text"
    assert by_part["footnotes"].text == "[1] Footnote text"
    assert "Footnote text" not in body_section.text


def test_docx_textbox_is_not_duplicated():
    body = b.para("Before") + b.docx_textbox_paragraph("Outer text", "Inside the box", shape_id=7)
    document = read("box.docx", b.docx(body))
    everything = joined(document)
    assert everything.count("Inside the box") == 1
    box = [s for s in document.sections if s.source.shape_id]
    assert len(box) == 1 and box[0].source.shape_id == "7" and box[0].text == "Inside the box"
    outer = [s for s in document.sections if not s.source.shape_id]
    assert "Inside the box" not in outer[0].text and "Outer text" in outer[0].text


def test_xlsx_values_and_source():
    rows = b.row(1, b.cell("A1", 0, kind="s") + b.cell("B1", 1, kind="s")) + b.row(2, b.cell("A2", 2, kind="s") + b.cell("B2", 42))
    data = b.xlsx({"Inventory": rows}, shared=["Host", "Role", "sw1"])
    document = read("inv.xlsx", data)
    (section,) = document.sections
    assert section.source.sheet == "Inventory"
    assert section.source.cell_range == "A1:B2"
    assert section.text.splitlines() == ["1| Host | Role", "2| sw1 | 42"]


def test_xlsx_sheet_and_range_selection():
    sheet = "".join(b.row(r, b.cell(f"A{r}", r) + b.cell(f"B{r}", r * 10) + b.cell(f"C{r}", r * 100)) for r in range(1, 6))
    data = b.xlsx({"One": sheet, "Two": b.row(1, b.cell("A1", 7))})
    only_two = read("w.xlsx", data, sheets=("Two",))
    assert [s.source.sheet for s in only_two.sections] == ["Two"]
    ranged = read("w.xlsx", data, sheets=("One",), cell_range="B2:C3")
    (section,) = ranged.sections
    assert section.source.cell_range == "B2:C3"
    assert section.text.splitlines() == ["2| 20 | 200", "3| 30 | 300"]
    assert "sheet_not_found" in read("w.xlsx", data, sheets=("Nope",)).warnings


def test_pptx_slides_shapes_tables_connectors():
    slide1 = b.pptx_shape(2, "Title", "Network overview", descr="diagram title") + b.pptx_shape(3, "Box", "Core switch")
    slide2 = b.pptx_table(4, [["Name", "IP"], ["fw1", "198.51.100.7"]]) + b.pptx_connector(5, 2, 3)
    document = read("deck.pptx", b.pptx([slide1, slide2]))
    assert document.kind == "pptx"
    found = {(s.source.slide, s.source.shape_id): s.text for s in document.sections}
    assert "Network overview" in found[(1, "2")] and "diagram title" in found[(1, "2")]
    assert "Core switch" in found[(1, "3")]
    assert "Name | IP" in found[(2, "4")] and "fw1 | 198.51.100.7" in found[(2, "4")]
    assert "2 -> 3" in found[(2, "5")]


def test_vsdx_shapes_properties_connections():
    page = (
        "<Shapes>"
        + b.vsdx_shape(1, "Server", "web01", {"IP": "203.0.113.5"})
        + b.vsdx_shape(2, "Switch", "sw-core")
        + b.vsdx_shape(3, "Connector")
        + "</Shapes><Connects>"
        + b.vsdx_connect(3, 1, 2)
        + "</Connects>"
    )
    document = read("net.vsdx", b.vsdx({"Layer 3": page}))
    assert document.kind == "vsdx"
    by_shape = {s.source.shape_id: s for s in document.sections if s.source.shape_id}
    assert "web01" in by_shape["1"].text and "IP=203.0.113.5" in by_shape["1"].text
    assert by_shape["1"].source.page == 1 and by_shape["1"].source.part == "Layer 3"
    link = [s for s in document.sections if not s.source.shape_id]
    assert "1 (web01) -> 2 (sw-core)" in link[0].text


# ---- 表・テキスト・構造 --------------------------------------------------------------------------------------------


def test_csv_and_tsv_rows_and_header():
    rows = ["host,address"] + [f"sw{n},192.0.2.{n}" for n in range(1, 100)]
    document = read("a.csv", ("\n".join(rows) + "\n").encode())
    assert document.kind == "csv"
    assert [(s.source.line_start, s.source.line_end) for s in document.sections] == [(1, 40), (41, 80), (81, 100)]
    assert document.sections[1].text.splitlines()[0] == "host,address"  # 2 つ目以降は見出しの行が付く
    assert document.sections[1].text.splitlines()[1] == "sw40,192.0.2.40"
    tsv = read("a.tsv", b"host\taddress\nsw1\t192.0.2.1\n")
    assert tsv.kind == "tsv" and tsv.sections[0].text == "host\taddress\nsw1\t192.0.2.1"


def test_csv_line_range_keeps_header():
    rows = ["host,address"] + [f"sw{n},192.0.2.{n}" for n in range(1, 50)]
    document = read("a.csv", "\n".join(rows).encode(), line_range=(10, 12))
    (section,) = document.sections
    assert (section.source.line_start, section.source.line_end) == (10, 12)
    assert section.text.splitlines() == ["host,address", "sw9,192.0.2.9", "sw10,192.0.2.10", "sw11,192.0.2.11"]


@pytest.mark.parametrize("name", ["a.txt", "a.md", "a.log", "a.cfg", "a.conf", "a.yaml", "a.yml"])
def test_text_like_line_ranges(name):
    lines = [f"line {n}" for n in range(1, 101)]
    document = read(name, "\n".join(lines).encode())
    assert document.kind == ("yaml" if name.endswith(("yaml", "yml")) else "text")
    assert [(s.source.line_start, s.source.line_end) for s in document.sections] == [(1, 40), (41, 80), (81, 100)]
    assert document.sections[0].text.splitlines()[-1] == "line 40"
    picked = read(name, "\n".join(lines).encode(), line_range=(5, 7))
    assert texts(picked) == ["line 5\nline 6\nline 7"]
    assert (picked.sections[0].source.line_start, picked.sections[0].source.line_end) == (5, 7)


def test_json_pointer_sections():
    payload = {"devices": [{"name": "sw1"}], "a/b": {"k": "v"}, "n": 1}
    document = read("a.json", json.dumps(payload).encode())
    assert document.kind == "json"
    assert [s.source.json_pointer for s in document.sections] == ["/devices", "/a~1b", "/n"]
    assert json.loads(document.sections[0].text) == {"devices": [{"name": "sw1"}]}
    assert "\n  " in document.sections[0].text  # indent 付き
    as_list = read("l.json", b'[{"a": 1}, 2]')
    assert [s.source.json_pointer for s in as_list.sections] == ["/0", "/1"]
    scalar = read("s.json", b'"hello"')
    assert scalar.sections[0].source.json_pointer == "" and scalar.sections[0].text == '"hello"'


def test_xml_children_with_lines():
    xml = b'<?xml version="1.0"?>\n<config>\n  <host name="sw1">\n    <ip>192.0.2.1</ip>\n  </host>\n  <host name="sw2"/>\n</config>\n'
    document = read("a.xml", xml)
    assert document.kind == "xml"
    assert [(s.source.line_start, s.source.line_end) for s in document.sections] == [(3, 5), (6, 6)]
    assert document.sections[0].text.splitlines() == ['<host name="sw1">', "  <ip>192.0.2.1</ip>", "</host>"]
    picked = read("a.xml", xml, line_range=(6, 6))
    assert [s.source.line_start for s in picked.sections] == [6]
