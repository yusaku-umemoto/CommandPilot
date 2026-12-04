"""子プロセスを使わずに読む本体（公開しない）。試験と、子プロセスの中身のためだけにある。

製品が呼ぶのは ``extract``（api.py）で、いつも子プロセスの中でこれが動く。
"""

from __future__ import annotations

import hashlib

from .collector import Collector
from .errors import AttachmentError
from .limits import Limits
from .names import check_name
from .types import Document, ExtractOptions

_PNG = b"\x89PNG\r\n\x1a\n"
_OLE = bytes.fromhex("D0CF11E0A1B11AE1")
_OFFICE = frozenset({"docx", "xlsx", "pptx", "vsdx"})
_TEXT = frozenset({"csv", "tsv", "text", "json", "yaml", "xml"})


def sniff(data: bytes) -> str | None:
    """中身の頭の印から、種類を当てる（png・jpeg・webp・pdf・zip・ole）。当てられなければ None。"""
    if data.startswith(_PNG):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return "zip"
    if data.startswith(_OLE):
        return "ole"
    return None


def check_options(options: object) -> ExtractOptions:
    """読み方の指定を確かめる。悪ければ invalid_options。"""
    from .readers.xlsx import parse_cell_range  # noqa: PLC0415 （循環を避ける）

    if not isinstance(options, ExtractOptions):
        raise AttachmentError("invalid_options", {"field": "options"})
    if not isinstance(options.limits, Limits):
        raise AttachmentError("invalid_options", {"field": "limits"})

    def pages(field: str, value: object, allow_none: bool) -> None:
        if value is None and allow_none:
            return
        if not isinstance(value, (tuple, list)) or any(isinstance(n, bool) or not isinstance(n, int) or n < 1 for n in value):
            raise AttachmentError("invalid_options", {"field": field})

    pages("pdf_text_pages", options.pdf_text_pages, True)
    pages("pdf_image_pages", options.pdf_image_pages, False)
    if options.sheets is not None and (
        not isinstance(options.sheets, (tuple, list)) or any(not isinstance(s, str) for s in options.sheets)
    ):
        raise AttachmentError("invalid_options", {"field": "sheets"})
    if options.cell_range is not None:
        if not isinstance(options.cell_range, str):
            raise AttachmentError("invalid_options", {"field": "cell_range"})
        parse_cell_range(options.cell_range)
    window = options.line_range
    if window is not None and (
        not isinstance(window, (tuple, list))
        or len(window) != 2
        or any(isinstance(n, bool) or not isinstance(n, int) for n in window)
        or window[0] < 1
        or window[1] < window[0]
    ):
        raise AttachmentError("invalid_options", {"field": "line_range"})
    return options


def check_input(name: str, data: object, limits: Limits) -> tuple[str, str]:
    """子を起こす前に断れる確かめ：名前・空・大きさ。``(名前, kind)`` を返す。"""
    name, _extension, kind = check_name(name)
    if not isinstance(data, (bytes, bytearray)):
        raise AttachmentError("invalid_options", {"field": "data"})
    if len(data) == 0:
        raise AttachmentError("empty_file")
    if len(data) > limits.max_file_bytes:
        raise AttachmentError("file_too_large", {"size": len(data), "limit": limits.max_file_bytes})
    return name, kind


def _check_signature(kind: str, data: bytes) -> None:
    found = sniff(data)
    if kind == "image":
        ok = found in ("png", "jpeg", "webp")
    elif kind == "pdf":
        ok = b"%PDF-" in data[:1024]
    elif kind in _OFFICE:
        if found == "ole":
            raise AttachmentError("encrypted")  # パスワード付きの Office は OLE の箱に入っている
        ok = found == "zip"
    else:
        ok = found is None
    if not ok:
        raise AttachmentError("type_mismatch", {"kind": kind, "found": found or "unknown"})


def _readers():
    from .readers import delimited, docx, image, jsonfile, pdf, pptx, text, vsdx, xlsx, xmlfile  # noqa: PLC0415

    return {
        "image": image.read,
        "pdf": pdf.read,
        "docx": docx.read,
        "xlsx": xlsx.read,
        "pptx": pptx.read,
        "vsdx": vsdx.read,
        "csv": lambda c, d, o: delimited.read(c, d, o, ","),
        "tsv": lambda c, d, o: delimited.read(c, d, o, "\t"),
        "text": text.read,
        "yaml": text.read,
        "json": jsonfile.read,
        "xml": xmlfile.read,
    }


def _extract_in_process(name: str, data: bytes, options: ExtractOptions) -> Document:
    """同じプロセスで読む（公開しない）。"""
    options = check_options(options)
    name, kind = check_input(name, data, options.limits)
    data = bytes(data)
    _check_signature(kind, data)
    collector = Collector(name, options.limits)
    try:
        _readers()[kind](collector, data, options)
    except RecursionError as exc:
        raise AttachmentError("too_deep") from exc
    return Document(
        name=name,
        kind=kind,
        sha256=hashlib.sha256(data).hexdigest(),
        sections=tuple(collector.sections),
        images=tuple(collector.images),
        warnings=tuple(collector.warnings),
    )
