"""部品 app_action 版7（REQ-104）の偽の LLM の答えを作る補助。

LLM に求める操作1つの形は ``{"op": 名前, "values": [{"key": 欄の名前, "value": 文字}, …]}``。試験は、今までの書き方 ``(op, 欄=値…)`` で書いてきたので、
その書き方から新しい形を作る（``wire``）。case の答えの見本から、今の平らな形（``{"op": …, "tab": 2}``）に戻して読む関数（``flat``）も置く。
値の書き換えは機械的なだけにして、型で落ちる値（真偽値など）は変えずに渡す（部品の側の確かめで落ちることを試験する）。
"""

from __future__ import annotations

from typing import Any


def _text(value: Any) -> Any:
    """今までの書き方の値を、新しい形の文字にする。整数・小数は数字の文字、番号の並びはカンマ区切り。文字はそのまま。それ以外（真偽値など）は変えない。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, tuple)) and all(isinstance(item, int) and not isinstance(item, bool) for item in value):
        return ",".join(str(item) for item in value)
    return value


def wire(op: str, **values: Any) -> dict[str, Any]:
    """今までの書き方（欄=値。None は欄を入れない）から、LLM が返す操作1つの形を作る。"""
    return {"op": op, "values": [{"key": key, "value": _text(value)} for key, value in values.items() if value is not None]}


def wire_flat(action: dict[str, Any]) -> dict[str, Any]:
    """今の平らな操作（``{"op": …, 欄: 値}``）から、LLM が返す形を作る。"""
    return wire(action["op"], **{key: value for key, value in action.items() if key != "op"})


def flat(action: dict[str, Any]) -> dict[str, Any]:
    """LLM が返す形から、今の平らな形に戻す（case の見本の読み取り用。数・番号の並びも元の型に戻す）。"""
    out: dict[str, Any] = {"op": action["op"]}
    for pair in action["values"]:
        key, value = pair["key"], pair["value"]
        if key in INTEGER_KEYS:
            out[key] = int(value)
        elif key == "wait_seconds":
            out[key] = float(value) if "." in value else int(value)
        elif key == "devices":
            out[key] = [int(item) for item in value.split(",")] if value.strip() else []
        else:
            out[key] = value
    return out


INTEGER_KEYS = ("tab", "port", "folder", "to_folder", "font_size")
