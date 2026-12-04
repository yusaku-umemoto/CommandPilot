"""部品のケース（``cases/<名前>.json``）と採点（ADR-0020 決定1、ADR-0024 決定3 の考え方）。採点は決まった規則だけ。

ケースの形（知らない項目は誤り）::

    {
      "input": { … 部品の入力の型の JSON … },
      "fake_response": { … 偽の LLM が返す答え。文字ならそのまま、辞書・一覧なら JSON の文字にする … },
      "expect": { "all": ["文字列", …] },        # 「全部」か { "any": [...] }（どれか1つ）。どちらか1つだけ
      "check_evidence": true                      # 省略すると false
    }

採点の規則：

- 決め手（expect）：部品の出力の中の文字（どの深さにあっても、値だけ）を集め、指定の文字列が文字どおり入っているかを見る。
  ``all`` は全部の文字列、``any`` はどれか1つ
- 根拠（check_evidence）：出力の中の ``evidence`` という名前の欄（どの深さでも。文字1つか文字の一覧。例 ``facts[].evidence``）を
  全部集める。どれも空でなく、入力の中の文字のどれかに文字どおり入っていること。比べる相手は、入力の文字そのものと、
  それに伏せ字を当てたもの（本物の LLM は伏せ字の後の文を見ているため）
- 根拠を確かめる指定があるのに、出力の型に ``evidence`` の欄が無いのは、ケースの誤り（流す前に断る）

この採点の規則は、流れの層が伏せ字（``mask``）を渡して使う。このファイルは伏せ字の処理を知らない（部品は safety を import しない）。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel

EVIDENCE_FIELD = "evidence"
EXPECT_ALL = "all"
EXPECT_ANY = "any"
_CASE_KEYS = ("input", "fake_response", "expect", "check_evidence")


class CaseError(Exception):
    """ケースの誤り（形・入力の型・根拠の欄）。文は場所と理由だけ（入力の値は入れない）。"""


@dataclass(frozen=True)
class Expect:
    """決め手。mode は all（全部）か any（どれか）、strings は探す文字列。"""

    mode: str
    strings: tuple[str, ...]


@dataclass(frozen=True)
class Case:
    name: str
    input: dict[str, Any]
    fake_response: Any
    expect: Expect | None
    check_evidence: bool


@dataclass(frozen=True)
class Verdict:
    """1回の採点の結果。passed が偽なら、理由が1つ以上ある。"""

    passed: bool
    reasons: tuple[str, ...] = ()


def parse_case(name: str, data: Any) -> Case:
    """ケースの JSON を読んで形を確かめる。誤りは ``CaseError``。"""
    if not isinstance(data, dict):
        raise CaseError(f"{name}: ケースは JSON のオブジェクトで書いてください")
    for key in data:
        if key not in _CASE_KEYS:
            raise CaseError(f"{name}: 知らない項目です: {key}")
    if not isinstance(data.get("input"), dict):
        raise CaseError(f"{name}: input は部品の入力の型の JSON（オブジェクト）で書いてください")
    if "fake_response" not in data:
        raise CaseError(f"{name}: fake_response がありません")
    expect = _parse_expect(name, data.get("expect"))
    check = data.get("check_evidence", False)
    if not isinstance(check, bool):
        raise CaseError(f"{name}: check_evidence は true か false で書いてください")
    if expect is None and not check:
        raise CaseError(f"{name}: 採点の決め手（expect か check_evidence）がありません")
    return Case(name, data["input"], data["fake_response"], expect, check)


def _parse_expect(name: str, value: Any) -> Expect | None:
    if value is None:
        return None
    if not isinstance(value, dict) or len(value) != 1 or next(iter(value)) not in (EXPECT_ALL, EXPECT_ANY):
        raise CaseError(f"{name}: expect は {{\"all\": [文字列…]}} か {{\"any\": [文字列…]}} のどちらか1つだけで書いてください")
    mode, strings = next(iter(value.items()))
    if not isinstance(strings, list) or not strings or not all(isinstance(s, str) and s for s in strings):
        raise CaseError(f"{name}: expect の文字列は、空でない文字の一覧（1件以上）で書いてください")
    return Expect(mode, tuple(strings))


def load_cases(cases_dir: Path) -> tuple[list[Case], list[str]]:
    """cases/ の *.json を名前順に全部読む。(ケース, 誤りの文の一覧)。"""
    cases: list[Case] = []
    errors: list[str] = []
    if not cases_dir.is_dir():
        return cases, ["cases/ がありません"]
    for path in sorted(cases_dir.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            errors.append(f"{path.stem}: JSON として読めません")
            continue
        try:
            cases.append(parse_case(path.stem, data))
        except CaseError as exc:
            errors.append(str(exc))
    if not cases and not errors:
        errors.append("cases/ にケースがありません")
    return cases, errors


# --- 型に evidence の欄があるか ---


def model_has_evidence_field(model: type[BaseModel]) -> bool:
    """出力の型のどこかに ``evidence`` という名前の欄があるか（深さは問わない）。"""
    return _schema_has_field(model.model_json_schema())


def _schema_has_field(node: Any) -> bool:
    if isinstance(node, dict):
        properties = node.get("properties")
        if isinstance(properties, dict) and EVIDENCE_FIELD in properties:
            return True
        return any(_schema_has_field(value) for value in node.values())
    if isinstance(node, list):
        return any(_schema_has_field(item) for item in node)
    return False


# --- 採点 ---


def collect_strings(value: Any) -> list[str]:
    """値の中の文字（どの深さでも。辞書は値だけ）を全部集める。"""
    found: list[str] = []
    stack: list[Any] = [value]
    while stack:
        node = stack.pop()
        if isinstance(node, str):
            found.append(node)
        elif isinstance(node, dict):
            stack.extend(node.values())
        elif isinstance(node, list | tuple):
            stack.extend(node)
    return found


def collect_evidence(value: Any, path: str = "") -> list[tuple[str, Any]]:
    """値の中の ``evidence`` という名前の欄（どの深さでも）を、(場所, 中身) の並びで集める。場所は ``facts[0].evidence`` の形。"""
    found: list[tuple[str, Any]] = []
    if isinstance(value, dict):
        for key, item in value.items():
            where = f"{path}.{key}" if path else str(key)
            if key == EVIDENCE_FIELD:
                found.append((where, item))
            else:
                found.extend(collect_evidence(item, where))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(collect_evidence(item, f"{path}[{index}]"))
    return found


def score_output(case: Case, output: Any, mask: Callable[[str], str]) -> Verdict:
    """部品の出力（``model_dump(mode="json")`` の値）をケースの規則で採点する。mask は文に伏せ字を当てる関数。"""
    reasons: list[str] = []
    if case.expect is not None:
        texts = collect_strings(output)
        present = [s for s in case.expect.strings if any(s in text for text in texts)]
        if case.expect.mode == EXPECT_ALL:
            missing = [s for s in case.expect.strings if s not in present]
            if missing:
                reasons.append(f"決め手が出力にありません（全部）: {', '.join(repr(s) for s in missing)}")
        elif not present:
            reasons.append(f"決め手がどれも出力にありません（どれか）: {', '.join(repr(s) for s in case.expect.strings)}")
    if case.check_evidence:
        reasons.extend(_evidence_problems(case, output, mask))
    return Verdict(not reasons, tuple(reasons))


def _evidence_problems(case: Case, output: Any, mask: Callable[[str], str]) -> list[str]:
    inputs = collect_strings(case.input)
    haystacks = inputs + [mask(text) for text in inputs]  # 入力そのものと、伏せ字を当てたもの
    problems: list[str] = []
    for where, item in collect_evidence(output):
        quotes = [item] if isinstance(item, str) else item
        if not isinstance(quotes, list) or not quotes or not all(isinstance(q, str) for q in quotes):
            problems.append(f"{where}: 根拠が文字（または文字の一覧）になっていません、または空です")
            continue
        for quote in quotes:
            if not quote.strip():
                problems.append(f"{where}: 根拠が空です")
            elif not any(quote in text for text in haystacks):
                problems.append(f"{where}: 根拠の文が入力に文字どおりありません")
    return problems
