"""試験の共通の部品。ほとんどの試験は子プロセスを通さず ``_extract_in_process`` で読む（速い）。子プロセスを通す試験は test_sandbox.py。"""

from __future__ import annotations

from pilot_attachments import Document, ExtractOptions, Limits
from pilot_attachments._extract import _extract_in_process


def read(name: str, data: bytes, **options) -> Document:
    limits = options.pop("limits", None)
    opts = ExtractOptions(limits=limits or Limits(), **options)
    return _extract_in_process(name, data, opts)


def texts(document: Document) -> list[str]:
    return [section.text for section in document.sections]


def joined(document: Document) -> str:
    return "\n".join(texts(document))
