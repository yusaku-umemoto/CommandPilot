"""pilot-call の依頼のファイル（``pilot.call-request``。シリーズの合意 4章）を読む、どの操作にも共通の部品（REQ-29・REQ-43）。

操作ごとの欄は、その操作のファイル（``records_request.py``）が確かめる。中身は信用しないデータとして扱う。
形が違えば ``RequestError``（文には場所だけを書き、値は入れない）。code は合意 v1.1 の標準：

- ``request_not_found``：依頼のファイルが無い／``request_too_large``：1MiB を超える
- ``unsupported_schema_version``：``schema_version`` が文字で「1」以外／``operation_mismatch``：``operation`` が呼んだ操作と違う
- ``secret_not_supported``：``secret_on_stdin: true``（CommandPilot の操作は秘密を受けない）
- ``request_invalid``：上のどれにも当たらない形の誤り（JSON でない・欄の形・読めないファイルなど）

- ファイルは1MiB まで。UTF-8（BOM なし）として厳密に読む。JSON のオブジェクトであること
- ``schema`` は "pilot.call-request"、``schema_version`` は "1"、``operation`` は呼んだ操作
- ``caller``：``product``（1〜64文字）・``version``（64文字まで）・``correlation_id``（ASCII の英数字と ``.`` ``_`` ``:`` ``-`` だけ、1〜128文字）。
  ``product``・``version`` は制御文字なし
- ``secret_on_stdin``：省略すると false
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA = "pilot.call-request"
SCHEMA_VERSION = "1"
MAX_REQUEST_BYTES = 1024 * 1024
MAX_ID = 128
MAX_PRODUCT = 64

# error の code（合意 v1.1 の標準）
CODE_REQUEST_NOT_FOUND = "request_not_found"
CODE_REQUEST_TOO_LARGE = "request_too_large"
CODE_REQUEST_INVALID = "request_invalid"
CODE_UNSUPPORTED_SCHEMA_VERSION = "unsupported_schema_version"
CODE_OPERATION_MISMATCH = "operation_mismatch"
CODE_SECRET_NOT_SUPPORTED = "secret_not_supported"

# correlation_id に使える字。re.ASCII で英数字を ASCII だけにし、fullmatch で全体に当てる（末尾の改行も通さない）
_CORRELATION_ID = re.compile(r"[A-Za-z0-9._:\-]{1,128}", re.ASCII)


class RequestError(Exception):
    """依頼のファイルの形が違う。code は error の code、message は人が読む文（場所だけで、値は入れない）。"""

    def __init__(self, message: str, code: str = CODE_REQUEST_INVALID) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def read_request_bytes(path: Path) -> bytes:
    """依頼のファイルを読む（1MiB + 1 バイトまで）。無ければ ``request_not_found``。"""
    try:
        with path.open("rb") as handle:
            return handle.read(MAX_REQUEST_BYTES + 1)
    except (FileNotFoundError, NotADirectoryError):
        raise RequestError("依頼のファイルがありません", CODE_REQUEST_NOT_FOUND) from None
    except OSError as exc:
        raise RequestError(f"依頼のファイルを読めません（{exc.strerror or type(exc).__name__}）") from None


@dataclass(frozen=True)
class Header:
    """どの操作にも共通の、依頼の頭（呼んだソフトと correlation_id）。"""

    product: str
    version: str
    correlation_id: str


def parse_document(data: bytes) -> dict[str, Any]:
    """大きさ・BOM・UTF-8 の JSON・オブジェクトであることを確かめる。"""
    if len(data) > MAX_REQUEST_BYTES:
        raise RequestError("依頼のファイルが大きすぎます（1MiB まで）", CODE_REQUEST_TOO_LARGE)
    if data.startswith(b"\xef\xbb\xbf"):
        raise RequestError("依頼のファイルに BOM があります（UTF-8・BOM なしにしてください）")
    try:
        document = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise RequestError("依頼のファイルが UTF-8 の JSON として読めません") from None
    if not isinstance(document, dict):
        raise RequestError("依頼のファイルは JSON のオブジェクトにしてください")
    return document


def parse_header(document: dict[str, Any], operation: str) -> Header:
    """schema・schema_version・operation・caller を確かめる（どの操作にも共通）。"""
    if document.get("schema") != SCHEMA:
        raise RequestError(f"schema は {SCHEMA} にしてください")
    schema_version = document.get("schema_version")
    if not isinstance(schema_version, str):
        raise RequestError("schema_version は文字にしてください")
    if schema_version != SCHEMA_VERSION:
        raise RequestError(f'schema_version は "{SCHEMA_VERSION}" にしてください', CODE_UNSUPPORTED_SCHEMA_VERSION)
    called = document.get("operation")
    if not isinstance(called, str):
        raise RequestError("operation は文字にしてください")
    if called != operation:
        raise RequestError(f"operation が呼ばれた操作（{operation}）と違います", CODE_OPERATION_MISMATCH)

    caller = document.get("caller")
    if not isinstance(caller, dict):
        raise RequestError("caller はオブジェクトにしてください")
    product = _text(caller.get("product"), "caller.product", 1, MAX_PRODUCT)
    version = _text(caller.get("version"), "caller.version", 0, MAX_PRODUCT)
    correlation_id = _correlation_id(caller.get("correlation_id"))
    return Header(product, version, correlation_id)


def parse_secret_flag(document: dict[str, Any], operation: str) -> None:
    """``secret_on_stdin`` の形を確かめる。true は ``secret_not_supported``（CommandPilot の操作は秘密を受けない）。"""
    secret = document.get("secret_on_stdin", False)
    if not isinstance(secret, bool):
        raise RequestError("secret_on_stdin は true か false にしてください")
    if secret:
        raise RequestError(f"{operation} は secret_on_stdin: true を受け付けません（秘密を使いません）", CODE_SECRET_NOT_SUPPORTED)


def _has_control(text: str) -> bool:
    return any(ord(c) < 0x20 or ord(c) == 0x7F for c in text)


def _correlation_id(value: Any) -> str:
    if not isinstance(value, str) or _CORRELATION_ID.fullmatch(value) is None:
        raise RequestError(f"caller.correlation_id は英数字と . _ : - だけの1〜{MAX_ID}文字にしてください")
    return value


def _text(value: Any, name: str, low: int, high: int) -> str:
    if not isinstance(value, str) or not low <= len(value) <= high or _has_control(value):
        raise RequestError(f"{name} は{low}〜{high}文字の文字（制御文字なし）にしてください" if low else f"{name} は{high}文字までの文字（制御文字なし）にしてください")
    return value


def absolute_path(value: Any, name: str) -> Path:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise RequestError(f"{name} は絶対パスの文字にしてください")
    path = Path(value)
    if not path.is_absolute():
        raise RequestError(f"{name} は絶対パスにしてください")
    return path
