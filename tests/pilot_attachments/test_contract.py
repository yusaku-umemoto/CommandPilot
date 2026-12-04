"""公開の形（契約）：名前・dataclass の項目・版・拡張子・README と CHANGELOG。版を変えずにここを変えてはいけない。"""

from __future__ import annotations

import dataclasses
import inspect
import pickle
import re
from pathlib import Path

import pytest

import pilot_attachments as pkg
from pilot_attachments import (
    AttachmentError,
    Document,
    ExtractOptions,
    Image,
    Limits,
    RedactionHit,
    RedactionResult,
    Redactor,
    Section,
    Source,
)
from pilot_attachments.errors import ERROR_CODES, WARNING_CODES

PACKAGE_DIR = Path(pkg.__file__).resolve().parent

PUBLIC_NAMES = {
    "SUPPORTED_EXTENSIONS", "AttachmentError", "Document", "ExtractOptions", "Image", "Limits", "RedactionHit",
    "RedactionResult", "Redactor", "Section", "Source", "__version__", "extract", "sanitize_image",
}  # fmt: skip


def field_names(cls) -> list[str]:
    return [f.name for f in dataclasses.fields(cls)]


def test_version_and_public_names():
    assert pkg.__version__ == "1.0.0"
    assert set(pkg.__all__) == PUBLIC_NAMES
    for name in PUBLIC_NAMES:
        assert hasattr(pkg, name)


def test_dataclass_fields():
    assert field_names(Source) == ["file", "part", "page", "sheet", "cell_range", "line_start", "line_end", "slide", "shape_id", "json_pointer"]
    assert field_names(Section) == ["id", "source", "text"]
    assert field_names(Image) == ["id", "source", "mime", "data", "width", "height"]
    assert field_names(Document) == ["name", "kind", "sha256", "sections", "images", "warnings"]
    assert field_names(ExtractOptions) == ["pdf_text_pages", "pdf_image_pages", "sheets", "cell_range", "line_range", "limits"]
    assert field_names(RedactionHit) == ["rule_id", "span"]
    assert field_names(RedactionResult) == ["text", "hits"]


def test_dataclasses_are_frozen():
    source = Source(file="a.txt")
    with pytest.raises(dataclasses.FrozenInstanceError):
        source.file = "b"  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        Document("a", "text", "0").name = "x"  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        Limits().max_files = 1  # type: ignore[misc]


def test_signatures():
    assert list(inspect.signature(pkg.extract).parameters) == ["name", "data", "options"]
    assert list(inspect.signature(pkg.sanitize_image).parameters) == ["data", "limits"]
    assert list(inspect.signature(AttachmentError).parameters) == ["code", "params"]


def test_supported_extensions():
    assert pkg.SUPPORTED_EXTENSIONS == frozenset(
        ".png .jpg .jpeg .webp .pdf .docx .xlsx .pptx .vsdx .csv .tsv .txt .md .log .cfg .conf .json .yaml .yml .xml".split()
    )
    assert len(pkg.SUPPORTED_EXTENSIONS) == 20
    assert isinstance(pkg.SUPPORTED_EXTENSIONS, frozenset)


def test_redactor_is_only_a_type():
    class Fake:
        def redact(self, text, source):
            return RedactionResult(text=text.replace("secret", "***"), hits=(RedactionHit("r1", (0, 6)),))

    assert isinstance(Fake(), Redactor)
    result = Fake().redact("secret x", Source(file="a"))
    assert result.text == "*** x" and result.hits[0].rule_id == "r1"
    assert not hasattr(Redactor, "rules")


def test_attachment_error_has_no_wording_and_survives_pickle():
    error = AttachmentError("encrypted", {"module": "x", "n": 3, "odd": object})
    assert str(error) == "encrypted"
    assert error.code == "encrypted"
    assert error.params["module"] == "x" and error.params["n"] == 3
    assert all(isinstance(v, (str, int, float, bool)) for v in error.params.values())
    again = pickle.loads(pickle.dumps(error))
    assert (again.code, again.params) == (error.code, error.params)
    assert AttachmentError("x").params == {}


def test_readme_lists_every_code():
    readme = (PACKAGE_DIR / "README.md").read_text(encoding="utf-8")
    for code in (*ERROR_CODES, *WARNING_CODES):
        assert f"`{code}`" in readme, code
    assert len(set(ERROR_CODES)) == len(ERROR_CODES) and len(set(WARNING_CODES)) == len(WARNING_CODES)
    assert not set(ERROR_CODES) & set(WARNING_CODES)


def test_readme_lists_the_limits():
    readme = (PACKAGE_DIR / "README.md").read_text(encoding="utf-8")
    for field in dataclasses.fields(Limits):
        assert f"`{field.name}`" in readme, field.name
    assert "`part`" in readme and "pypdfium2>=5.15,<6" in readme and "Pillow>=13,<14" in readme


def test_every_code_used_in_the_source_is_listed():
    used = set()
    for path in PACKAGE_DIR.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        used |= set(re.findall(r'AttachmentError\(\s*"([a-z_]+)"', text))
        used |= set(re.findall(r'(?:warn|flags\.add)\(\s*"([a-z_]+)"', text))
    assert used <= set(ERROR_CODES) | set(WARNING_CODES), used - set(ERROR_CODES) - set(WARNING_CODES)
    assert used >= (set(ERROR_CODES) | set(WARNING_CODES)) - {"too_many_files"}, "使われていない符号がある"  # too_many_files は Limits.check_file_count が出す


def test_changelog_has_the_version():
    changelog = (PACKAGE_DIR / "CHANGELOG.md").read_text(encoding="utf-8")
    assert re.search(r"^## 1\.0\.0\b", changelog, re.MULTILINE)
    assert f"# pilot_attachments {pkg.__version__}" in (PACKAGE_DIR / "README.md").read_text(encoding="utf-8")


def test_document_returns_tuples():
    from .helpers import read

    document = read("a.txt", b"hello")
    assert isinstance(document.sections, tuple) and isinstance(document.images, tuple) and isinstance(document.warnings, tuple)
    assert document.sha256 == "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"
    assert document.name == "a.txt" and document.kind == "text"
