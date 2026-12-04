"""JSON。頭の階層の要素ごとに区切り、出典は JSON の位置（json_pointer）。構造は壊さず、indent 付きの JSON の文字にする。"""

from __future__ import annotations

import json
from typing import Any

from ..collector import Collector
from ..errors import AttachmentError
from ..textclean import decode_text
from ..types import ExtractOptions


def _no_constant(name: str) -> Any:
    raise AttachmentError("broken_file", {"reason": "json_constant"})  # NaN・Infinity は JSON ではない


def _clip(value: Any, depth: int, collector: Collector) -> Any:
    """入れ子の上限より深い所を印に置き換える（再帰は上限の段まで）。"""
    if isinstance(value, dict):
        if depth >= collector.limits.max_depth:
            collector.warn("depth_truncated")
            return "[depth limit]"
        return {key: _clip(item, depth + 1, collector) for key, item in value.items()}
    if isinstance(value, list):
        if depth >= collector.limits.max_depth:
            collector.warn("depth_truncated")
            return "[depth limit]"
        return [_clip(item, depth + 1, collector) for item in value]
    return value


def _pointer(key: str | int) -> str:
    return "/" + str(key).replace("~", "~0").replace("/", "~1")


def read(collector: Collector, data: bytes, options: ExtractOptions) -> None:
    text = decode_text(data)
    try:
        value = json.loads(text, parse_constant=_no_constant)
    except RecursionError as exc:
        raise AttachmentError("too_deep") from exc
    except ValueError as exc:
        raise AttachmentError("broken_file", {"reason": "json_syntax"}) from exc
    del text

    def dump(item: Any) -> str:
        return json.dumps(_clip(item, 1, collector), ensure_ascii=False, indent=2)

    if isinstance(value, dict) and value:
        for key, item in value.items():
            if not collector.add_text(dump({key: item}), json_pointer=_pointer(key)):
                return
    elif isinstance(value, list) and value:
        for index, item in enumerate(value):
            if not collector.add_text(dump(item), json_pointer=_pointer(index)):
                return
    else:
        collector.add_text(dump(value), json_pointer="")
