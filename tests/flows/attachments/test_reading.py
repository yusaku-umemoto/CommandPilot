"""資料の読み取りと添付の一覧（REQ-72 §1。flows/attachments/reading.py・texts.py）。架空の資料だけ。"""

from __future__ import annotations

import base64
import io
import json
import re

import pytest
from PIL import Image

from commandpilot.flows.attachments import reading, texts
from commandpilot.flows.attachments.payload import document_text, source_label
from pilot_attachments import SUPPORTED_EXTENSIONS, ExtractOptions, Limits, Source
from pilot_attachments.errors import ERROR_CODES, WARNING_CODES
from tests.flows.attachments.support import IMAGE_NAMES, MARK, in_process, samples
from tests.pilot_attachments import builders as b


def new_set(**more) -> reading.AttachmentSet:
    return reading.AttachmentSet(extractor=in_process, **more)


# --- 20 拡張子 ---


def test_the_samples_cover_all_twenty_extensions():
    assert {"." + name.rsplit(".", 1)[1] for name in samples()} == set(SUPPORTED_EXTENSIONS)


@pytest.mark.parametrize("name", sorted(samples()))
def test_each_extension_is_read_and_has_a_source(name: str):
    attachments = new_set()
    result = attachments.add(name, samples()[name])
    assert result.ok, result
    [item] = attachments.items()
    document = item.document
    assert document is not None
    if name in IMAGE_NAMES:
        assert document.images and not document.sections
        return
    text = document_text(document)
    assert MARK in text or "pdf page one" in text
    assert text.startswith("[出典：" + name)  # 出典（ファイル名）が頭に付く
    assert all(section.source.file == name for section in document.sections)


def test_the_default_extractor_reads_in_a_child_process():
    attachments = reading.AttachmentSet()  # 既定の読み方（pilot_attachments.extract。子プロセス）
    assert attachments.add("a.txt", b"hello from a child\n").ok
    assert "hello from a child" in document_text(attachments.items()[0].document)


def test_source_label_has_only_the_fields_that_are_used():
    assert source_label(Source("a.pdf", page=3)) == "a.pdf、ページ 3"
    assert source_label(Source("a.xlsx", sheet="S", cell_range="A1:B2")) == "a.xlsx、シート S、セル A1:B2"
    assert source_label(Source("a.txt", line_start=1, line_end=40)) == "a.txt、1-40行"
    assert source_label(Source("a.json", json_pointer="")) == "a.json、位置 /"


# --- 範囲の指定と読み直し ---


def test_a_change_of_range_rereads_and_the_same_pair_is_not_reread():
    attachments = new_set()
    attachments.add("a.pdf", b.pdf(["alpha one", "beta two", "gamma three"]))
    assert attachments.reads == 1
    first = attachments.items()[0]
    assert attachments.set_options(first.id, {"pdf_text_pages": "3"}).ok
    assert attachments.reads == 2
    assert [s.source.page for s in first.document.sections] == [3]
    assert attachments.set_options(first.id, {"pdf_text_pages": "3"}).ok  # 同じ組：読み直さない
    assert attachments.reads == 2
    assert attachments.set_options(first.id, {"pdf_text_pages": "1-2"}).ok
    assert attachments.reads == 3
    assert attachments.set_options(first.id, {"pdf_text_pages": "3"}).ok  # 前の組に戻す：覚えているので読み直さない
    assert attachments.reads == 3


def test_pdf_image_pages_xlsx_range_and_line_range():
    attachments = new_set()
    attachments.add("a.pdf", b.pdf(["one", "two"]))
    attachments.add("w.xlsx", b.xlsx({"One": "".join(b.row(r, b.cell(f"A{r}", r) + b.cell(f"B{r}", r * 10)) for r in range(1, 6))}))
    attachments.add("a.csv", ("host\n" + "\n".join(f"sw{n}" for n in range(1, 60)) + "\n").encode())
    pdf, xlsx, csv = attachments.items()
    assert attachments.set_options(pdf.id, {"pdf_text_pages": "", "pdf_image_pages": "2"}).ok
    assert pdf.document.images and pdf.document.images[0].source.page == 2
    assert attachments.set_options(xlsx.id, {"sheets": ["One"], "cell_range": "a2:b3"}).ok
    assert xlsx.document.sections[0].source.cell_range == "A2:B3"
    assert attachments.set_options(csv.id, {"line_range": "10-12"}).ok
    assert "sw10" in csv.document.sections[0].text and "sw20" not in csv.document.sections[0].text


@pytest.mark.parametrize(
    ("kind_name", "data", "raw"),
    [
        ("a.pdf", b.pdf(["x"]), {"pdf_text_pages": "abc"}),
        ("w.xlsx", b.xlsx({"S": b.row(1, b.cell("A1", 1))}), {"cell_range": "not-a-range"}),
        ("a.txt", b"x\ny\n", {"line_range": "1,3"}),
        ("a.txt", b"x\ny\n", {"line_range": "5-2"}),
    ],
)
def test_a_bad_range_is_refused_and_the_old_one_stays(kind_name: str, data: bytes, raw: dict):
    attachments = new_set()
    attachments.add(kind_name, data)
    item = attachments.items()[0]
    before = item.options
    result = attachments.set_options(item.id, raw)
    assert not result.ok and result.code == "invalid_options" and result.text
    assert item.options == before


def test_parse_pages():
    assert reading.parse_pages("1-3, 5") == (1, 2, 3, 5)
    assert reading.parse_pages("") is None
    with pytest.raises(ValueError):
        reading.parse_pages("0")


# --- 足す・外す・断る ---


def test_the_same_content_is_not_added_twice_and_names_can_repeat_with_different_content():
    attachments = new_set()
    assert attachments.add("a.txt", b"same\n").ok
    refused = attachments.add("b.txt", b"same\n")
    assert not refused.ok and refused.code == texts.CODE_DUPLICATE
    assert attachments.add("a.txt", b"different\n").ok
    assert len(attachments) == 2


def test_the_number_of_files_is_limited():
    attachments = new_set()
    for n in range(10):
        assert attachments.add(f"f{n}.txt", f"content {n}\n".encode()).ok
    refused = attachments.add("one-more.txt", b"x\n")
    assert not refused.ok and refused.code == "too_many_files" and "10" in refused.text
    assert len(attachments) == 10


def test_a_file_that_cannot_be_read_is_not_added():
    attachments = new_set()
    for name, data, code in [
        ("a.bin", b"x", "unsupported_type"),
        ("a.txt", b"", "empty_file"),
        ("a.pdf", b"not a pdf", None),
        ("a.docx", b"PK-not-really", None),
    ]:
        result = attachments.add(name, data)
        assert not result.ok
        if code is not None:
            assert result.code == code
        assert result.text
    assert len(attachments) == 0


def test_the_total_size_is_limited(monkeypatch):
    monkeypatch.setattr(reading, "MAX_TOTAL_BYTES", 100)
    attachments = new_set()
    assert attachments.add("a.txt", b"a" * 60).ok
    refused = attachments.add("b.txt", b"b" * 60)
    assert not refused.ok and refused.code == texts.CODE_TOO_MANY_TOTAL


def test_remove_drops_the_item_and_its_cache():
    attachments = new_set()
    one = attachments.add("a.txt", b"one\n").id
    two = attachments.add("b.txt", b"two\n").id
    assert attachments.remove(one).ok
    assert [item.id for item in attachments.items()] == [two]
    assert not attachments.remove(one).ok
    assert attachments.add("a.txt", b"one\n").ok  # 外した中身は、また足せる
    assert attachments.reads == 3  # 外したときに覚えを捨てたので、読み直す


# --- 画面へ返すもの ---


def test_summaries_have_no_paths_and_no_text_bodies():
    attachments = new_set()
    attachments.add("設計メモ.txt", f"{MARK} secret-looking body\n".encode())
    attachments.add("a.png", b.png())
    summaries = attachments.summaries()
    dumped = json.dumps(summaries, ensure_ascii=False)
    assert MARK not in dumped and "secret-looking" not in dumped  # 本文は返さない
    assert "/" not in summaries[0]["name"] and "\\" not in summaries[0]["name"]  # パスではなく名前だけ
    text_row, image_row = summaries
    assert (text_row["kind"], text_row["sections"], text_row["bytes"]) == ("text", 1, len(f"{MARK} secret-looking body\n".encode()))
    assert image_row["images"] == 1 and image_row["thumbnails"][0].startswith("data:image/")


def test_item_objects_hold_no_path():
    attachments = new_set()
    attachments.add("a.txt", b"x\n")
    [item] = attachments.items()
    assert set(vars(item)) == {"id", "name", "data", "sha256", "options", "document", "error_code", "error_params"}
    assert isinstance(item.options, ExtractOptions)


def test_the_thumbnail_is_small_and_has_no_metadata():
    exif_image = b.jpeg(width=600, height=400, exif=b.exif_with_gps(), comment=b"private-comment")
    assert b"private-comment" in exif_image
    url = reading.thumbnail(exif_image)
    assert url.startswith("data:image/jpeg;base64,")
    raw = base64.b64decode(url.split(",", 1)[1])
    assert b"private-comment" not in raw and b"Exif" not in raw
    with Image.open(io.BytesIO(raw)) as opened:
        assert max(opened.size) <= reading.THUMB_EDGE
        assert not opened.getexif()


def test_a_summary_lists_the_sheets_of_a_workbook():
    attachments = new_set()
    attachments.add("w.xlsx", b.xlsx({"One": b.row(1, b.cell("A1", 1)), "Two": b.row(1, b.cell("A1", 2))}))
    assert attachments.summaries()[0]["sheets"] == ["One", "Two"]


# --- 誤りの符号と警告の符号の文言 ---


def test_every_error_code_and_warning_code_has_a_japanese_text():
    for code in ERROR_CODES:
        assert texts.error_text(code), code
        assert re.search(r"[ぁ-んァ-ン一-龥]", texts.error_text(code)), code
    for code in WARNING_CODES:
        assert re.search(r"[ぁ-んァ-ン一-龥]", texts.warning_text(code)), code
    for code in (texts.CODE_DUPLICATE, texts.CODE_TOO_MANY_TOTAL, texts.CODE_NOT_FOUND, texts.CODE_READ_FAILED, texts.CODE_BAD_RANGE):
        assert texts.error_text(code)


def test_texts_do_not_echo_params():
    assert "/Users/secret" not in texts.error_text("invalid_name", {"reason": "/Users/secret"})
    assert "(" not in texts.error_text("encrypted", {"anything": "x"})
    assert texts.error_text("made-up-code")  # 知らない符号でも、中身を出さない汎用の文


def test_limits_can_be_lowered_for_the_set():
    attachments = new_set(limits=Limits(max_files=1))
    assert attachments.add("a.txt", b"x\n").ok
    assert attachments.add("b.txt", b"y\n").code == "too_many_files"
