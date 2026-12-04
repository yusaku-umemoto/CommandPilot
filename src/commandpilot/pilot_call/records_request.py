"""作業の記録の退避の4つの操作（records-list・records-export・records-delete・records-import）の依頼のファイルを読んで、形を確かめる（REQ-61）。

共通の決まり（1MiB まで・UTF-8 で BOM なし・schema・schema_version・operation・caller・secret_on_stdin）は ``pilot_call/request.py`` と同じ。
中身は信用しないデータとして扱う。形が違えば ``RequestError``（文には場所だけを書き、値は入れない）。

- ``llm``：省略すると "off"。off 以外は ``llm_not_supported``（4つとも LLM を使わない）
- ``secret_on_stdin`` が true なら ``secret_not_supported``
- ``params.categories``：省略すると全部（``None``）。文字の一覧（1〜16件、英小文字と ``_`` の1〜32文字）。空の一覧と形の誤りは ``request_invalid``。
  知らない種類は断らず、流れが ``skipped`` にする
- list・export・delete：``inputs`` は無いか空。何か入っていれば ``request_invalid``
- export：``output_dir``（絶対パス）が要る。中身（フォルダか・``CommandPilot.zip`` がもう無いか）は流れが確かめる
- delete：``params.method``（``delete``・``trash``）が要る。``params.manifest``（絶対パス）か ``params.categories`` のどちらかが要る
- import：``inputs`` は ``{"role": "part", "path": 絶対パス}`` の1件だけ
- ``params`` の知らない欄は無視する
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from commandpilot.pilot_call import request as common
from commandpilot.pilot_call.request import RequestError

OP_LIST: Final = "records-list"
OP_EXPORT: Final = "records-export"
OP_DELETE: Final = "records-delete"
OP_IMPORT: Final = "records-import"
RECORDS_OPERATIONS: Final = (OP_LIST, OP_EXPORT, OP_DELETE, OP_IMPORT)

METHOD_DELETE: Final = "delete"
METHOD_TRASH: Final = "trash"
METHODS: Final = (METHOD_DELETE, METHOD_TRASH)
ROLE_PART: Final = "part"

CODE_LLM_NOT_SUPPORTED: Final = "llm_not_supported"
MAX_CATEGORIES: Final = 16
_CATEGORY = re.compile(r"[a-z_]{1,32}", re.ASCII)


@dataclass(frozen=True)
class RecordsRequest:
    operation: str
    product: str
    version: str
    correlation_id: str
    categories: tuple[str, ...] | None = None  # None は「全部」
    output_dir: Path | None = None  # export だけ
    method: str | None = None  # delete だけ
    manifest: Path | None = None  # delete だけ
    part: Path | None = None  # import だけ


def read_records_request(path: Path, operation: str) -> RecordsRequest:
    """依頼のファイルを読んで確かめる。operation は呼ばれた操作の名前（依頼の operation と比べる）。"""
    return parse_records_request(common.read_request_bytes(path), operation)


def parse_records_request(data: bytes, operation: str) -> RecordsRequest:
    if operation not in RECORDS_OPERATIONS:
        raise ValueError(f"退避の操作ではありません: {operation}")
    document = common.parse_document(data)
    header = common.parse_header(document, operation)

    llm = document.get("llm", "off")
    if not isinstance(llm, str):
        raise RequestError("llm は文字にしてください")
    if llm != "off":
        raise RequestError(f"{operation} は LLM を使いません。依頼の llm は off にしてください", CODE_LLM_NOT_SUPPORTED)
    common.parse_secret_flag(document, operation)

    params = document.get("params")
    if params is not None and not isinstance(params, dict):
        raise RequestError("params はオブジェクトにしてください")
    params = params or {}
    categories = _categories(params.get("categories"))

    part: Path | None = None
    if operation == OP_IMPORT:
        part = _part(document.get("inputs"))
    else:
        inputs = document.get("inputs")
        if inputs is not None and inputs != []:
            raise RequestError(f"{operation} は inputs を受け付けません（無いか、空にしてください）")

    output_dir: Path | None = None
    if operation == OP_EXPORT:
        output_dir = common.absolute_path(document.get("output_dir"), "output_dir")

    method: str | None = None
    manifest: Path | None = None
    if operation == OP_DELETE:
        method = params.get("method")
        if method not in METHODS:
            raise RequestError("params.method は delete か trash にしてください")
        if params.get("manifest") is not None:
            manifest = common.absolute_path(params["manifest"], "params.manifest")
        if manifest is None and categories is None:
            raise RequestError("params.manifest か params.categories のどちらかが要ります")

    return RecordsRequest(
        operation=operation,
        product=header.product,
        version=header.version,
        correlation_id=header.correlation_id,
        categories=categories,
        output_dir=output_dir,
        method=method,
        manifest=manifest,
        part=part,
    )


def _categories(value: Any) -> tuple[str, ...] | None:
    if value is None:
        return None
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_CATEGORIES:
        raise RequestError(f"params.categories は1〜{MAX_CATEGORIES}件の文字の一覧にしてください")
    names: list[str] = []
    for item in value:
        if not isinstance(item, str) or _CATEGORY.fullmatch(item) is None:
            raise RequestError("params.categories の中身は、英小文字と _ だけの1〜32文字にしてください")
        if item not in names:
            names.append(item)
    return tuple(names)


def _part(value: Any) -> Path:
    if not isinstance(value, list) or len(value) != 1:
        raise RequestError("inputs は part の1件だけの一覧にしてください")
    item = value[0]
    if not isinstance(item, dict) or item.get("role") != ROLE_PART:
        raise RequestError("inputs[0].role は part にしてください")
    return common.absolute_path(item.get("path"), "inputs[0].path")
