"""正準形とハッシュ（ADR-0009 決定2）。正準形はすべてこのモジュールを使う。

`strict=True`（既定）は「すべての値は文字列」を確かめる。`strict=False` は JSON にできる値をそのまま許す
（記録の JSON の列。ADR-0020 決定5の2）。どちらもキーは `str` だけとする。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any


def _plain(obj: Any, *, strict: bool, path: str) -> Any:
    """辞書・配列の木を dict と list にそろえ、キーと葉の型を確かめる。"""
    if isinstance(obj, Mapping):
        out: dict[str, Any] = {}
        for key, value in obj.items():
            if not isinstance(key, str):
                raise TypeError(f"正準形のキーは文字列だけ: {path} のキー {key!r}")
            out[key] = _plain(value, strict=strict, path=f"{path}.{key}")
        return out
    if isinstance(obj, (list, tuple)):
        return [_plain(value, strict=strict, path=f"{path}[{i}]") for i, value in enumerate(obj)]
    if isinstance(obj, str):
        return obj
    if strict:
        raise TypeError(f"正準形の値は文字列だけ: {path} が {type(obj).__name__}（{obj!r}）")
    return obj


def canonical_str(obj: Any, *, strict: bool = True) -> str:
    return json.dumps(
        _plain(obj, strict=strict, path="$"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def canonical_bytes(obj: Any, *, strict: bool = True) -> bytes:
    return canonical_str(obj, strict=strict).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def content_hash(obj: Any) -> str:
    """正準形の内容のハッシュ（`sha256:` ＋小文字16進64桁）。"""
    return "sha256:" + sha256_hex(canonical_bytes(obj))


def text_hash(text: str) -> str:
    """本文そのもののハッシュ（`jobs.recipe_sha256` など。ADR-0020 決定1）。"""
    return "sha256:" + sha256_hex(text.encode("utf-8"))
