"""誤り（AttachmentError）と、符号の一覧。

文言は持たない。製品の側が符号から文を出す。符号の意味は README の「符号の一覧」に書く。
"""

from __future__ import annotations

from typing import Any, Final

# 読み取りを断ったときの符号（AttachmentError.code）
ERROR_CODES: Final = (
    "invalid_name",
    "unsupported_type",
    "empty_file",
    "file_too_large",
    "too_many_files",
    "invalid_options",
    "type_mismatch",
    "broken_file",
    "encrypted",
    "macro",
    "zip_too_many_entries",
    "zip_too_large",
    "zip_bad_path",
    "xml_forbidden",
    "too_deep",
    "too_many_pages",
    "decode_failed",
    "image_too_large",
    "dependency_missing",
    "timeout",
    "memory_limit",
    "worker_failed",
)

# 切り詰めや印のときの符号（Document.warnings）
WARNING_CODES: Final = (
    "chars_truncated",
    "sections_truncated",
    "pdf_pages_truncated",
    "images_truncated",
    "image_downscaled",
    "depth_truncated",
    "elements_truncated",
    "control_chars_removed",
    "hidden_sheet",
    "hidden_rows",
    "formula_without_value",
    "external_links_ignored",
    "page_out_of_range",
    "image_page_failed",
    "sheet_not_found",
)


def _plain(value: Any) -> str | int | float | bool:
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


class AttachmentError(Exception):
    """資料を読めない・読まないときの誤り。``code`` と ``params``（文字と数だけの辞書）を持つ。``str()`` は符号だけ。"""

    def __init__(self, code: str, params: dict[str, Any] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.params: dict[str, str | int | float | bool] = {str(k): _plain(v) for k, v in (params or {}).items()}

    def __str__(self) -> str:
        return self.code

    def __repr__(self) -> str:
        return f"AttachmentError({self.code!r}, {self.params!r})"

    def __reduce__(self):  # 子のプロセスから親へ渡せるように
        return (AttachmentError, (self.code, self.params))
