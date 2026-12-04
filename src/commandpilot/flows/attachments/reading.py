"""タブごとの添付の一覧と、資料の読み取り（REQ-72 §1、ADR-0037 決定2）。

読み取りは共通部品 ``pilot_attachments.extract``（子プロセスの中。時間とメモリの上限つき）で行い、結果はこの一覧が Python の側に持つ。
画面へ返すのは、要約（名前・形式・大きさ・区切りの数・警告の文・選べるシート）と、縮小画像（長い辺 256 px の data: の URL）だけ。

- **パスは持たない**：持つのは番号・名前（ファイル名だけ）・中身のバイト・SHA-256・読み方の指定・読み取りの結果
- **読み取りの結果は（SHA-256・読み方の指定）の組ごとに覚える**。伏せ字の選択を変えても、同じ組なら読み直さない
  （伏せ字はあとで、取り出した文だけにかけ直す）
- 同じ中身の資料は2つ足さない。ファイルの数（10）・1ファイルの大きさ（20 MiB）・合計の大きさ（64 MiB）は、読む前に確かめる
- 範囲の指定は ``ExtractOptions``（PDF は文字を読むページと画像にするページ、xlsx はシートとセルの範囲、テキスト系は行の範囲）
"""

from __future__ import annotations

import base64
import hashlib
import re
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Final

from commandpilot.flows.attachments import texts
from pilot_attachments import AttachmentError, Document, ExtractOptions, Limits, sanitize_image
from pilot_attachments import extract as extract_document

MAX_TOTAL_BYTES: Final = 64 * 1024 * 1024
THUMB_EDGE: Final = 256
LINE_RANGE_KINDS: Final = frozenset({"text", "csv", "tsv", "yaml", "xml"})
_CELL_RANGE = re.compile(r"^[A-Za-z]{1,3}[0-9]{1,7}(:[A-Za-z]{1,3}[0-9]{1,7})?$")

Extractor = Callable[[str, bytes, ExtractOptions], Document]


def _default_extractor(name: str, data: bytes, options: ExtractOptions) -> Document:
    return extract_document(name, data, options)


def options_key(options: ExtractOptions) -> tuple[Any, ...]:
    """読み取りの結果を覚えるときの、読み方の指定の部分（上限は固定なので入れない）。"""
    return (options.pdf_text_pages, options.pdf_image_pages, options.sheets, options.cell_range, options.line_range)


@dataclass
class Item:
    """添えた資料1つ。パスは持たない。"""

    id: int
    name: str
    data: bytes
    sha256: str
    options: ExtractOptions
    document: Document | None = None
    error_code: str = ""
    error_params: dict[str, Any] = field(default_factory=dict)

    @property
    def readable(self) -> bool:
        return self.document is not None


@dataclass(frozen=True)
class Result:
    """操作の結果。ok が偽なら code と text（人に見せる文）がある。"""

    ok: bool
    code: str = ""
    text: str = ""
    id: int | None = None


def parse_pages(text: str) -> tuple[int, ...] | None:
    """「1-3,5」の形のページ・行の指定を、昇順で重なりの無い数の並びにする。空なら None。書き方が悪ければ ValueError。"""
    text = text.strip()
    if not text:
        return None
    numbers: set[int] = set()
    for chunk in text.replace("，", ",").replace("、", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        found = re.fullmatch(r"(\d{1,6})(?:\s*[-〜~]\s*(\d{1,6}))?", chunk)
        if found is None:
            raise ValueError(chunk)
        start = int(found.group(1))
        end = int(found.group(2)) if found.group(2) else start
        if start < 1 or end < start or end - start > 100_000:
            raise ValueError(chunk)
        numbers.update(range(start, end + 1))
        if len(numbers) > 100_000:
            raise ValueError(chunk)
    return tuple(sorted(numbers)) or None


def parse_options(kind: str, raw: Mapping[str, Any], limits: Limits) -> ExtractOptions:
    """画面の範囲の指定（文字の辞書）を ``ExtractOptions`` にする。書き方が悪ければ ``AttachmentError("invalid_options")``。"""
    try:
        if kind == "pdf":
            text_pages = parse_pages(str(raw.get("pdf_text_pages", "") or ""))
            image_pages = parse_pages(str(raw.get("pdf_image_pages", "") or "")) or ()
            return ExtractOptions(pdf_text_pages=text_pages, pdf_image_pages=image_pages, limits=limits)
        if kind == "xlsx":
            sheets_raw = raw.get("sheets")
            sheets = tuple(str(s) for s in sheets_raw if str(s)) if isinstance(sheets_raw, list | tuple) else None
            cell_range = str(raw.get("cell_range", "") or "").strip().upper() or None
            if cell_range is not None and _CELL_RANGE.match(cell_range) is None:
                raise ValueError(cell_range)
            return ExtractOptions(sheets=sheets or None, cell_range=cell_range, limits=limits)
        if kind in LINE_RANGE_KINDS:
            numbers = parse_pages(str(raw.get("line_range", "") or ""))
            if numbers is None:
                return ExtractOptions(limits=limits)
            if numbers != tuple(range(numbers[0], numbers[-1] + 1)):  # 行の範囲は「始め-終わり」の1つだけ
                raise ValueError("line_range")
            return ExtractOptions(line_range=(numbers[0], numbers[-1]), limits=limits)
    except ValueError as exc:
        field_name = {"pdf": "pdf_text_pages", "xlsx": "cell_range"}.get(kind, "line_range")
        raise AttachmentError("invalid_options", {"field": field_name}) from exc
    return ExtractOptions(limits=limits)


class AttachmentSet:
    """1つのタブの添付の一覧。ブリッジの呼び出しは別のスレッドから来ることがあるので、ロックで守る。"""

    def __init__(self, *, limits: Limits | None = None, extractor: Extractor | None = None) -> None:
        self._limits = limits or Limits()
        self._extractor = extractor or _default_extractor
        self._items: list[Item] = []
        self._next_id = 1
        self._cache: dict[tuple[str, tuple[Any, ...]], Document | AttachmentError] = {}
        self._lock = threading.RLock()
        self.reads = 0  # 実際に読み取りを行った回数（同じ組を読み直さないことを確かめる試験用）

    # ---------------------------------------------------------------- 足す・外す

    def add(self, name: str, data: bytes) -> Result:
        """資料を足して読む。足せなければ、何も変えずに理由を返す。読めなかった資料は足さない。"""
        with self._lock:
            try:
                self._limits.check_file_count(len(self._items) + 1)
            except AttachmentError as exc:
                return self._error(exc.code, exc.params)
            digest = hashlib.sha256(data).hexdigest()
            if any(item.sha256 == digest for item in self._items):
                return Result(False, texts.CODE_DUPLICATE, texts.error_text(texts.CODE_DUPLICATE))
            if sum(len(item.data) for item in self._items) + len(data) > MAX_TOTAL_BYTES:
                return Result(False, texts.CODE_TOO_MANY_TOTAL, texts.error_text(texts.CODE_TOO_MANY_TOTAL))
            options = ExtractOptions(limits=self._limits)
            outcome = self._read(name, data, digest, options)
            if isinstance(outcome, AttachmentError):
                return self._error(outcome.code, outcome.params)
            item = Item(self._next_id, name, bytes(data), digest, options, outcome)
            self._next_id += 1
            self._items.append(item)
            return Result(True, id=item.id)

    def remove(self, item_id: int) -> Result:
        with self._lock:
            for index, item in enumerate(self._items):
                if item.id == item_id:
                    del self._items[index]
                    # 外した資料の読み取りの結果は、もう使わない（覚えを捨てて、メモリを持ち続けない）
                    live = {(i.sha256, options_key(i.options)) for i in self._items}
                    self._cache = {key: value for key, value in self._cache.items() if key in live}
                    return Result(True, id=item_id)
            return Result(False, texts.CODE_NOT_FOUND, texts.error_text(texts.CODE_NOT_FOUND))

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._cache.clear()

    def set_options(self, item_id: int, raw: Mapping[str, Any]) -> Result:
        """範囲の指定を変えて読み直す（同じ組なら読み直さない）。読めなければ、前の指定のまま残す。"""
        with self._lock:
            item = self._find(item_id)
            if item is None:
                return Result(False, texts.CODE_NOT_FOUND, texts.error_text(texts.CODE_NOT_FOUND))
            try:
                options = parse_options(item.document.kind if item.document is not None else "", raw, self._limits)
            except AttachmentError as exc:
                return self._error(exc.code, exc.params)
            outcome = self._read(item.name, item.data, item.sha256, options)
            if isinstance(outcome, AttachmentError):
                return self._error(outcome.code, outcome.params)
            item.options, item.document = options, outcome
            return Result(True, id=item.id)

    # ---------------------------------------------------------------- 読み出し

    def items(self) -> tuple[Item, ...]:
        with self._lock:
            return tuple(self._items)

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)

    def summaries(self) -> list[dict[str, Any]]:
        """画面へ返す要約（名前・形式・大きさ・区切りの数・警告・シート・縮小画像）。中身の文とパスは入れない。"""
        with self._lock:
            return [self._summary(item) for item in self._items]

    # ---------------------------------------------------------------- 内側

    def _find(self, item_id: int) -> Item | None:
        return next((item for item in self._items if item.id == item_id), None)

    @staticmethod
    def _error(code: str, params: Mapping[str, Any] | None = None) -> Result:
        return Result(False, code, texts.error_text(code, params))

    def _read(self, name: str, data: bytes, digest: str, options: ExtractOptions) -> Document | AttachmentError:
        key = (digest, options_key(options))
        if key in self._cache:
            return self._cache[key]
        self.reads += 1
        try:
            outcome: Document | AttachmentError = self._extractor(name, data, options)
        except AttachmentError as exc:
            outcome = exc
        self._cache[key] = outcome
        return outcome

    def _summary(self, item: Item) -> dict[str, Any]:
        document = item.document
        assert document is not None
        sheets: list[str] = []
        for section in document.sections:
            sheet = section.source.sheet
            if sheet and sheet not in sheets:
                sheets.append(sheet)
        return {
            "id": item.id,
            "name": item.name,
            "kind": document.kind,
            "bytes": len(item.data),
            "sections": len(document.sections),
            "chars": sum(len(section.text) for section in document.sections),
            "images": len(document.images),
            "warnings": [texts.warning_text(code) for code in document.warnings],
            "sheets": sheets,
            "options": self._options_view(item),
            "thumbnails": [thumbnail(image.data) for image in document.images],
        }

    @staticmethod
    def _options_view(item: Item) -> dict[str, Any]:
        options = item.options

        def pages(numbers: tuple[int, ...] | None) -> str:
            return "" if not numbers else ",".join(str(n) for n in numbers)

        return {
            "pdf_text_pages": pages(options.pdf_text_pages),
            "pdf_image_pages": pages(options.pdf_image_pages),
            "sheets": list(options.sheets or ()),
            "cell_range": options.cell_range or "",
            "line_range": "" if options.line_range is None else f"{options.line_range[0]}-{options.line_range[1]}",
        }


def thumbnail(data: bytes) -> str:
    """縮小画像（長い辺 256 px の JPEG か PNG）を data: の URL にする。``sanitize_image`` で作り直すので、メタデータは無い。"""
    try:
        small = sanitize_image(data, Limits(image_max_edge=THUMB_EDGE))
    except AttachmentError:
        return ""
    return f"data:{small.mime};base64,{base64.b64encode(small.data).decode('ascii')}"


def with_limits(options: ExtractOptions, limits: Limits) -> ExtractOptions:
    return replace(options, limits=limits)
