"""ファイル名の確かめと、拡張子から形式（kind）を決める。"""

from __future__ import annotations

import re
from typing import Final

from .errors import AttachmentError

KIND_BY_EXTENSION: Final[dict[str, str]] = {
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".webp": "image",
    ".pdf": "pdf",
    ".docx": "docx",
    ".xlsx": "xlsx",
    ".pptx": "pptx",
    ".vsdx": "vsdx",
    ".csv": "csv",
    ".tsv": "tsv",
    ".txt": "text",
    ".md": "text",
    ".log": "text",
    ".cfg": "text",
    ".conf": "text",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".xml": "xml",
}
SUPPORTED_EXTENSIONS: Final = frozenset(KIND_BY_EXTENSION)

# 書字方向の制御文字（ファイル名の見かけを偽れる）と、そのほかの制御文字（行区切り・段落区切りも）
_BIDI = re.compile("[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029]")
MAX_NAME_LENGTH: Final = 255


def check_name(name: object) -> tuple[str, str, str]:
    """名前を確かめ、``(名前, 拡張子（小文字）, kind)`` を返す。悪い名前は invalid_name、知らない拡張子は unsupported_type。"""
    if not isinstance(name, str) or not name.strip():
        raise AttachmentError("invalid_name", {"reason": "empty"})
    if len(name) > MAX_NAME_LENGTH:
        raise AttachmentError("invalid_name", {"reason": "too_long"})
    if _BIDI.search(name):
        raise AttachmentError("invalid_name", {"reason": "bidi_control"})
    if _CONTROL.search(name):
        raise AttachmentError("invalid_name", {"reason": "control_char"})
    if "/" in name or "\\" in name:
        raise AttachmentError("invalid_name", {"reason": "path_separator"})
    if name in (".", "..") or name != name.strip():
        raise AttachmentError("invalid_name", {"reason": "bad_form"})
    dot = name.rfind(".")
    extension = name[dot:].lower() if dot > 0 else ""
    kind = KIND_BY_EXTENSION.get(extension)
    if kind is None:
        raise AttachmentError("unsupported_type", {"extension": extension})
    return name, extension, kind
