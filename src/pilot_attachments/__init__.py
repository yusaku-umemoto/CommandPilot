"""pilot_attachments：シリーズで使う資料（PDF・Office・CSV・画像など）の安全な読み取りの共通部品。

持ち主は CommandPilot。ほかの Pilot は版を決めて、このフォルダーを丸ごと写す（README.md の「写し方」）。
``commandpilot`` など製品のコードは import しない。外のライブラリは pypdfium2・Pillow だけで、使う所の中で import する。
"""

from __future__ import annotations

from .api import extract, sanitize_image
from .errors import AttachmentError
from .limits import Limits
from .names import SUPPORTED_EXTENSIONS
from .types import Document, ExtractOptions, Image, RedactionHit, RedactionResult, Redactor, Section, Source

__version__ = "1.0.0"

__all__ = [
    "SUPPORTED_EXTENSIONS",
    "AttachmentError",
    "Document",
    "ExtractOptions",
    "Image",
    "Limits",
    "RedactionHit",
    "RedactionResult",
    "Redactor",
    "Section",
    "Source",
    "__version__",
    "extract",
    "sanitize_image",
]
