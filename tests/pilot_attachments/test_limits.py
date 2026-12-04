"""上限：既定値・下げられること・上げられないこと・切り詰めと警告。"""

from __future__ import annotations

from dataclasses import fields

import pytest

from pilot_attachments import AttachmentError, Limits

from . import builders as b
from .helpers import read

MIB = 1024 * 1024

EXPECTED_DEFAULTS = {
    "max_file_bytes": 20 * MIB,
    "max_files": 10,
    "max_chars": 200_000,
    "max_sections": 2_000,
    "section_lines": 40,
    "section_chars": 8_000,
    "max_pdf_text_pages": 50,
    "max_pdf_pages": 10_000,
    "max_images": 8,
    "image_max_edge": 2_048,
    "image_max_bytes": 4 * MIB,
    "image_source_edge": 10_000,
    "image_source_pixels": 40_000_000,
    "zip_max_entries": 1_000,
    "zip_max_entry_bytes": 32 * MIB,
    "zip_max_total_bytes": 128 * MIB,
    "max_depth": 64,
    "xml_max_elements": 500_000,
    "timeout_seconds": 30.0,
    "memory_bytes": 1024 * MIB,
}


def test_defaults():
    limits = Limits()
    assert {f.name: getattr(limits, f.name) for f in fields(limits)} == EXPECTED_DEFAULTS


@pytest.mark.parametrize("name", sorted(EXPECTED_DEFAULTS))
def test_each_limit_can_be_lowered_but_not_raised(name):
    default = EXPECTED_DEFAULTS[name]
    lowered = default / 2 if name == "timeout_seconds" else max(1, default // 2)
    assert getattr(Limits(**{name: lowered}), name) == lowered
    assert getattr(Limits(**{name: default}), name) == default
    with pytest.raises(ValueError):
        Limits(**{name: default + 1})
    with pytest.raises(ValueError):
        Limits(**{name: 0})
    with pytest.raises(ValueError):
        Limits(**{name: -1})


def test_wrong_types_are_refused():
    with pytest.raises(ValueError):
        Limits(max_files=True)
    with pytest.raises(ValueError):
        Limits(max_files=2.5)
    with pytest.raises(ValueError):
        Limits(max_files="3")  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_nan_and_infinity_are_refused(bad):
    with pytest.raises(ValueError):
        Limits(timeout_seconds=bad)


def test_check_file_count():
    limits = Limits(max_files=3)
    limits.check_file_count(3)
    with pytest.raises(AttachmentError) as caught:
        limits.check_file_count(4)
    assert caught.value.code == "too_many_files"
    assert caught.value.params == {"count": 4, "limit": 3}
    Limits().check_file_count(10)
    with pytest.raises(AttachmentError):
        Limits().check_file_count(11)


def test_chars_are_cut_and_warned():
    document = read("a.txt", ("word " * 1000).encode(), limits=Limits(max_chars=100))
    assert "chars_truncated" in document.warnings
    assert sum(len(s.text) for s in document.sections) == 100


def test_sections_are_cut_and_warned():
    lines = "\n".join(f"line {n}" for n in range(1, 11))
    document = read("a.txt", lines.encode(), limits=Limits(section_lines=1, max_sections=3))
    assert len(document.sections) == 3
    assert "sections_truncated" in document.warnings
    assert [s.id for s in document.sections] == ["s1", "s2", "s3"]


def test_section_lines_are_respected():
    document = read("a.txt", "\n".join(f"l{n}" for n in range(1, 11)).encode(), limits=Limits(section_lines=4))
    assert [(s.source.line_start, s.source.line_end) for s in document.sections] == [(1, 4), (5, 8), (9, 10)]


def test_image_count_is_cut_and_warned():
    data = b.pdf(["a", "b", "c", "d"])
    document = read("p.pdf", data, pdf_text_pages=(), pdf_image_pages=(1, 2, 3, 4), limits=Limits(max_images=2))
    assert len(document.images) == 2
    assert "images_truncated" in document.warnings
    assert [image.id for image in document.images] == ["i1", "i2"]
    assert [image.source.page for image in document.images] == [1, 2]


def test_nothing_is_truncated_within_limits():
    document = read("a.txt", b"short text")
    assert document.warnings == ()
