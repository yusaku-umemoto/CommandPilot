"""答えの型（pydantic のモデル）の扱い（ADR-0018 決定3）。

- API の3形式へ渡す型（JSON Schema）をモデルから作る。全部のオブジェクトに「知らない欄を許さない」を付け、
  全部の欄を必須にし、既定値の記述を外す（OpenAI の strict の決まりに合わせるため）
- CLI の2形式と custom-http-json に足す短い例を、モデルから1つ作る
- 答えの文から JSON を取り出す（CLI の答えが ```json の囲み1つで包まれていたら外す）
- 答えをモデルで確かめ、合わなかった欄と理由の一覧を作る（理由は pydantic の定型の文だけで、入力の値は入れない）
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

_SCHEMA_MAP_KEYS = ("properties", "$defs", "definitions", "patternProperties")
_SCHEMA_LIST_KEYS = ("anyOf", "oneOf", "allOf", "prefixItems")
_SCHEMA_ONE_KEYS = ("items", "not", "if", "then", "else", "contains", "propertyNames")
_FENCE = re.compile(r"\A```[A-Za-z0-9_-]*[ \t]*\r?\n(.*?)\r?\n?```[ \t]*\Z", re.DOTALL)


@dataclass(frozen=True)
class FieldError:
    """合わなかった欄（場所は a.b.0.c の形）と理由。"""

    location: str
    reason: str

    def as_pair(self) -> tuple[str, str]:
        return self.location, self.reason


def _strict(node: Any) -> Any:
    """スキーマの1か所を strict の形にする（既定値を外し、オブジェクトは全部の欄を必須・知らない欄は不可）。"""
    if isinstance(node, list):
        return [_strict(item) for item in node]
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    for key, value in node.items():
        if key == "default":
            continue
        if key in _SCHEMA_MAP_KEYS and isinstance(value, dict):
            out[key] = {name: _strict(sub) for name, sub in value.items()}
        elif key in _SCHEMA_LIST_KEYS and isinstance(value, list):
            out[key] = [_strict(item) for item in value]
        elif key in _SCHEMA_ONE_KEYS:
            out[key] = _strict(value)
        else:
            out[key] = value
    properties = out.get("properties")
    if isinstance(properties, dict):
        out["additionalProperties"] = False
        out["required"] = list(properties)
    return out


def api_schema(model: type[BaseModel]) -> dict[str, Any]:
    """API の「型を渡す機能」に渡す JSON Schema。"""
    schema = _strict(model.model_json_schema())
    assert isinstance(schema, dict)
    return schema


def _resolve(node: Any, defs: dict[str, Any]) -> Any:
    if isinstance(node, dict) and isinstance(node.get("$ref"), str):
        name = node["$ref"].rsplit("/", 1)[-1]
        return defs.get(name, {})
    return node


def _example_of(node: Any, defs: dict[str, Any], depth: int = 0) -> Any:
    node = _resolve(node, defs)
    if depth > 8 or not isinstance(node, dict):
        return None
    if "const" in node:
        return node["const"]
    if isinstance(node.get("enum"), list) and node["enum"]:
        return node["enum"][0]
    for key in ("anyOf", "oneOf"):
        options = node.get(key)
        if isinstance(options, list) and options:
            chosen = next((o for o in options if _resolve(o, defs).get("type") != "null"), options[0])
            return _example_of(chosen, defs, depth + 1)
    if isinstance(node.get("allOf"), list) and node["allOf"]:
        return _example_of(node["allOf"][0], defs, depth + 1)
    kind = node.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), kind[0] if kind else None)
    if kind == "object" or "properties" in node:
        properties = node.get("properties", {})
        return {name: _example_of(sub, defs, depth + 1) for name, sub in properties.items()}
    if kind == "array":
        return [_example_of(node.get("items", {}), defs, depth + 1)]
    if kind == "string":
        return "文字列"
    if kind == "integer":
        return 0
    if kind == "number":
        return 0.0
    if kind == "boolean":
        return False
    return None


def example_json(model: type[BaseModel]) -> str:
    """モデルから作る短い例（JSON の文字。CLI の LLM と custom-http-json の指示文に足す）。"""
    schema = model.model_json_schema()
    defs = {**schema.get("$defs", {}), **schema.get("definitions", {})}
    return json.dumps(_example_of(schema, defs), ensure_ascii=False, indent=2)


def strip_fence(text: str) -> str:
    """答え全体がコードの囲み（```json … ```）1つで包まれていたら、中身を取り出す。そうでなければそのまま。"""
    match = _FENCE.match(text.strip())
    return match.group(1) if match else text


def check_reply(model: type[BaseModel], text: str) -> tuple[BaseModel | None, tuple[FieldError, ...]]:
    """答えの文（JSON）をモデルで確かめる。(合ったときの値, 合わなかった欄の一覧)。"""
    try:
        return model.model_validate_json(text), ()
    except ValidationError as exc:
        errors = tuple(
            FieldError(".".join(str(part) for part in item["loc"]) or "(全体)", str(item["msg"]))
            for item in exc.errors(include_url=False, include_context=False, include_input=False)
        )
        return None, errors or (FieldError("(全体)", "型に合いません"),)
