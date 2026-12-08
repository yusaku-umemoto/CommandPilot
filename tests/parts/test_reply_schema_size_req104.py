"""答えの型（LLM に渡す JSON の型）が大きくなりすぎないことの試験（REQ-104）。

部品 app_action 版6 は、操作1つに全部の値の欄（35 個）を並べ、それぞれを「値か null」にしていたため、Anthropic の API が「文法が大きすぎる」として全部の呼び出しを
400 で断った（実験室 EXP-0065）。偽の LLM の試験では気づけないので、答えの型を持つ全部の部品について、API に渡す型の大きさに上限を決めて見張る。

上限（Claude の判断。決定者に未確認）。動いていた型を目安にする：
- 型が2つ以上ある欄（「値か null」など）：8まで。app_action 版4（動いた）は7。公開の記事では Anthropic の目安は16（二次資料）。版6は31で断られた
- 欄の数の合計：45まで。device_list 版4（動いている）は42
- JSON にした字数：7,000字まで。device_list 版4（動いている）は6,392字
- 省ける欄：0（全部の欄が必須。OpenAI の strict の決まり）

型は、Anthropic の形（output_config）・OpenAI の chat-completions の形・responses の形のそれぞれに直した中の型で測る。
"""

from __future__ import annotations

import importlib
import inspect
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from commandpilot.llm.clients.reply import ReplyShape, anthropic_format, chat_format, responses_format
from commandpilot.llm.gateway.schema import api_schema
from commandpilot.parts.spec import PRODUCT_PARTS_DIR

MAX_UNION_FIELDS = 8
MAX_FIELDS = 45
MAX_SCHEMA_CHARS = 7_000

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "app_action_v6"

# 部品 → LLM に渡す答えの型を持つ部品の名前。部品を足したら、ここに書く（書き忘れると下の見張りが落ちる）。
# 名前が Reply で終わる型は、その部品のファイルから全部拾う。Reply の名前でない型（read_output は出力の型をそのまま渡す）は、EXTRA で足す。
PARTS = ("app_action", "device_list", "intake", "log_name_rule", "next_step", "read_judge", "read_output", "report", "usage_answer")
EXTRA_REPLY_MODELS = {"read_output": ("ReadOutputResult",)}


@dataclass(frozen=True)
class Size:
    union_fields: int  # 型が2つ以上ある欄（anyOf・oneOf・type の並び）
    fields: int  # 欄の数の合計
    chars: int  # JSON にした字数
    optional_fields: int  # 省ける欄（必須でない欄）の数


def _walk(node: Any, size: dict[str, int]) -> None:
    if isinstance(node, list):
        for item in node:
            _walk(item, size)
        return
    if not isinstance(node, dict):
        return
    if isinstance(node.get("anyOf"), list) or isinstance(node.get("oneOf"), list) or isinstance(node.get("type"), list):
        size["union"] += 1
    properties = node.get("properties")
    if isinstance(properties, dict):
        size["fields"] += len(properties)
        required = node.get("required", [])
        size["optional"] += len([name for name in properties if name not in required])
    for key, value in node.items():
        if key == "properties" and isinstance(value, dict):  # 欄の名前そのものは型ではない（中の型だけ見る）
            for sub in value.values():
                _walk(sub, size)
        else:
            _walk(value, size)


def measure(schema: dict[str, Any]) -> Size:
    size = {"union": 0, "fields": 0, "optional": 0}
    _walk(schema, size)
    chars = len(json.dumps(schema))  # 依頼書・計画の字数と同じ数え方（日本語は \uXXXX で数える）
    return Size(size["union"], size["fields"], chars, size["optional"])


def over_limits(size: Size) -> list[str]:
    problems = []
    if size.union_fields > MAX_UNION_FIELDS:
        problems.append(f"型が2つ以上ある欄が {size.union_fields}（上限 {MAX_UNION_FIELDS}）")
    if size.fields > MAX_FIELDS:
        problems.append(f"欄の数が {size.fields}（上限 {MAX_FIELDS}）")
    if size.chars > MAX_SCHEMA_CHARS:
        problems.append(f"字数が {size.chars}（上限 {MAX_SCHEMA_CHARS}）")
    if size.optional_fields:
        problems.append(f"省ける欄が {size.optional_fields}（全部の欄が必須でなければならない）")
    return problems


def _forms(schema: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """API に渡す3つの形に直し、それぞれの中の型を取り出す。"""
    shape = ReplyShape(schema)
    return {
        "anthropic": anthropic_format(shape)["format"]["schema"],
        "chat-completions": chat_format(shape)["json_schema"]["schema"],
        "responses": responses_format(shape)["format"]["schema"],
    }


def reply_models() -> dict[str, type[BaseModel]]:
    """部品が LLM に求める答えの型を全部（部品ごとの、名前が Reply で終わる型と、EXTRA の型）。キーは「部品.型の名前」。"""
    found: dict[str, type[BaseModel]] = {}
    for part in PARTS:
        module = importlib.import_module(f"commandpilot.parts.{part}.part")
        for name, value in vars(module).items():
            is_reply = name.endswith("Reply") and not name.startswith("_") or name in EXTRA_REPLY_MODELS.get(part, ())
            if is_reply and inspect.isclass(value) and issubclass(value, BaseModel) and value.__module__ == module.__name__:
                found[f"{part}.{name}"] = value
    return found


MODELS = reply_models()


def test_the_list_of_parts_is_the_part_folders():
    folders = {path.parent.name for path in PRODUCT_PARTS_DIR.glob("*/part.py")}
    assert set(PARTS) == folders  # 部品を足して、この試験に書き忘れると落ちる


def test_every_reply_type_of_every_part_is_measured():
    seen = {name.split(".")[0] for name in MODELS}
    assert seen == set(PARTS)  # どの部品も、答えの型が1つ以上ある
    # 部品のファイルにある「…Reply」の名前の型が、全部入っている（書き忘れ・名前の読み落としを防ぐ）
    for part in PARTS:
        module = importlib.import_module(f"commandpilot.parts.{part}.part")
        defined = {name for name, value in vars(module).items() if name.endswith("Reply") and inspect.isclass(value) and value.__module__ == module.__name__}
        measured = {name.split(".", 1)[1] for name in MODELS if name.startswith(f"{part}.")}
        assert {name for name in defined if not name.startswith("_")} <= measured, part
    for part, names in EXTRA_REPLY_MODELS.items():
        assert {f"{part}.{name}" for name in names} <= set(MODELS)


@pytest.mark.parametrize("name", sorted(MODELS))
def test_the_api_type_of_every_reply_stays_small_in_all_three_forms(name: str):
    for form, schema in _forms(api_schema(MODELS[name])).items():
        size = measure(schema)
        assert over_limits(size) == [], f"{name}（{form}）: {over_limits(size)}"


def test_app_action_is_far_below_the_limits_now():
    size = measure(api_schema(MODELS["app_action.AppActionReply"]))
    assert size.union_fields <= 2 and size.fields <= 15 and size.optional_fields == 0  # 版7：「値か null」は問いのおすすめ番号だけ。欄を足しても増えない


def test_the_limits_fail_the_type_of_version_six_and_the_wrong_part_is_named():
    schema = json.loads((FIXTURES / "reply_schema.json").read_text(encoding="utf-8"))  # 版6のままの答えの型（Anthropic に断られた形）
    size = measure(schema)
    assert size.union_fields == 31  # 実験室で測った値（EXP-0065 の前提。版6の型）
    problems = over_limits(size)
    assert problems and "型が2つ以上ある欄が 31" in problems[0]
    for form, wrapped in _forms(schema).items():
        assert over_limits(measure(wrapped)), form  # 3つの形のどれでも落ちる


def test_a_field_that_can_be_left_out_is_found():
    schema = {"type": "object", "properties": {"a": {"type": "string"}, "b": {"type": "string"}}, "required": ["a"]}
    assert measure(schema).optional_fields == 1 and over_limits(measure(schema))


def test_the_measurement_counts_unions_in_definitions_and_nested_objects():
    schema = {
        "type": "object",
        "properties": {"x": {"$ref": "#/$defs/Inner"}, "y": {"anyOf": [{"type": "string"}, {"type": "null"}]}},
        "required": ["x", "y"],
        "$defs": {"Inner": {"type": "object", "properties": {"z": {"type": ["string", "null"]}}, "required": ["z"]}},
    }
    size = measure(schema)
    assert size.union_fields == 2 and size.fields == 3 and size.optional_fields == 0
