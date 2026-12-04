"""PDF（pypdfium2）。指定したページの文字と、指定したページの画像。パスワード付きは encrypted で断る。

PDFium は同時に 1 つの呼び出ししか受けないので、PDFium を呼ぶ所はこの部品の中の ``_LOCK`` で全部囲む（外へは出さない）。
"""

from __future__ import annotations

import threading
from typing import Any

from ..collector import Collector
from ..errors import AttachmentError
from ..types import ExtractOptions
from . import image as image_reader

_LOCK = threading.Lock()


def _import_pdfium() -> Any:
    try:
        import pypdfium2  # noqa: PLC0415 （使う所の中で import する）
    except ImportError as exc:
        raise AttachmentError("dependency_missing", {"module": "pypdfium2"}) from exc
    return pypdfium2


def _pages(requested: tuple[int, ...] | None, total: int, limit: int, collector: Collector, *, default_all: bool) -> list[int]:
    """読むページ（0 から数える番号）を決める。範囲外は page_out_of_range、上限を超えたら pdf_pages_truncated。"""
    if requested is None:
        numbers = list(range(1, total + 1)) if default_all else []
    else:
        numbers = list(dict.fromkeys(requested))
    inside = [n for n in numbers if n <= total]
    if len(inside) != len(numbers):
        collector.warn("page_out_of_range")
    if len(inside) > limit:
        collector.warn("pdf_pages_truncated")
        inside = inside[:limit]
    return [n - 1 for n in inside]


def read(collector: Collector, data: bytes, options: ExtractOptions) -> None:
    pdfium = _import_pdfium()
    limits = collector.limits
    with _LOCK:
        try:
            document = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as exc:
            if getattr(exc, "err_code", None) == 4:  # FPDF_ERR_PASSWORD
                raise AttachmentError("encrypted") from exc
            raise AttachmentError("broken_file", {"reason": "pdf"}) from exc
        except (OSError, ValueError, RuntimeError) as exc:
            raise AttachmentError("broken_file", {"reason": "pdf"}) from exc
        try:
            total = len(document)
            if total > limits.max_pdf_pages:
                raise AttachmentError("too_many_pages", {"pages": total, "limit": limits.max_pdf_pages})
            text_pages = _pages(options.pdf_text_pages, total, limits.max_pdf_text_pages, collector, default_all=True)
            image_pages = _pages(options.pdf_image_pages or None, total, total, collector, default_all=False)  # 枚数の上限は、描く所で見る（images_truncated）
            for index in text_pages:
                page = document[index]
                try:
                    textpage = page.get_textpage()
                    try:
                        text = textpage.get_text_bounded()
                    finally:
                        textpage.close()
                finally:
                    page.close()
                if not collector.add_text(text, page=index + 1):
                    break
            if image_pages:
                image_reader.import_pillow()  # ページの画像化は Pillow を使う（無ければ dependency_missing）
            for index in image_pages:
                if not collector.image_room:
                    collector.warn("images_truncated")
                    break
                try:
                    page = document[index]
                    try:
                        width, height = page.get_size()
                        scale = limits.image_max_edge / max(width, height, 1.0)
                        bitmap = page.render(scale=scale)
                        rendered = bitmap.to_pil()
                    finally:
                        page.close()
                    encoded = image_reader.encode(rendered, limits)
                except (pdfium.PdfiumError, OSError, ValueError, RuntimeError, AttachmentError) as exc:
                    if isinstance(exc, AttachmentError) and exc.code == "dependency_missing":
                        raise
                    collector.warn("image_page_failed")
                    continue
                collector.add_image(encoded.image, page=index + 1)
        finally:
            document.close()
