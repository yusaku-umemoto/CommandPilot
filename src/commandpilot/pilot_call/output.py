"""pilot-call の標準出力：1行1つの JSON（シリーズの合意 5章）。

- UTF-8・改行は LF。標準出力にバイトの口（``buffer``）があればそこへ書く（Windows で cp932 になったり CRLF に変わったりしないため）。
  無ければ（テストの StringIO など）文字の口へ書く
- 1行ごとに flush する。書く口はロックで守る（進み具合と最後の行が混ざらないように）
- 1行は 1MiB まで。超えそうなら ``message`` を短くし、それでも超えるなら ``internal_error`` の短い行にする
- ``error`` の message は呼ぶ側が伏せ字を当てた文を渡す（この口は中身を見ない）
"""

from __future__ import annotations

import json
import threading
from typing import Any, TextIO

MAX_LINE_BYTES = 1024 * 1024
_SHORT_MESSAGE_CHARS = 2000


def encode_line(obj: dict[str, Any]) -> bytes:
    """1行分のバイト列（末尾に LF）。大きすぎるときは message を短くする。"""
    data = _dump(obj)
    if len(data) <= MAX_LINE_BYTES:
        return data
    shorter = dict(obj)
    if isinstance(shorter.get("message"), str):
        shorter["message"] = shorter["message"][:_SHORT_MESSAGE_CHARS]
        data = _dump(shorter)
        if len(data) <= MAX_LINE_BYTES:
            return data
    return _dump({"type": "error", "code": "internal_error", "message": "出力が大きすぎます"})


def _dump(obj: dict[str, Any]) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8", errors="replace")


class JsonLineWriter:
    """標準出力に1行1つの JSON を書く口。"""

    def __init__(self, stream: TextIO) -> None:
        self._stream = stream
        self._lock = threading.Lock()

    def write(self, obj: dict[str, Any]) -> None:
        data = encode_line(obj)
        with self._lock:
            buffer = getattr(self._stream, "buffer", None)
            if buffer is not None:
                buffer.write(data)
                buffer.flush()
            else:
                self._stream.write(data.decode("utf-8"))
            self._stream.flush()

    def error(self, code: str, message: str) -> None:
        self.write({"type": "error", "code": code, "message": message})
