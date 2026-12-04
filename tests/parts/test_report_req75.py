"""部品 report「報告の作成」の版 4（REQ-75。ADR-0039 決定1）：案件の資料を検索できる。検索するときは報告の本文を空にする（同時に返せない）。
検索のときは、完了の条件の番号を確かめない。資料の値と出力を比べた報告に、出典とコマンドが並ぶ。

偽の LLM だけを使う（本物の LLM・外のネットワークには接続しない）。値はすべて架空。
"""

from __future__ import annotations

import json
from pathlib import Path

from commandpilot.llm.gateway.fake import fixed_response
from commandpilot.llm.gateway.schema import api_schema
from commandpilot.parts.runtime import STOP_FAILED, PartDone, PartHalted
from tests.flows.helpers import blocks_of
from tests.parts.test_intake import sequence
from tests.parts.test_report import CASE_NAMES, case_pair, run_with

SEARCH = {"texts": ["core-sw01", "IP アドレス"], "why": "設計書の IP アドレスを探す"}


def pair(**more) -> tuple[dict, dict]:
    input_data, answer = case_pair(CASE_NAMES[1])
    return {**input_data, "can_search": True, **more}, answer


def searching(search: dict | None = None, **more) -> dict:
    return {"conclusion": "", "fact_numbers": [], "condition_results": [], "unknowns": [], "next_steps": [], "search": SEARCH if search is None else search, **more}


def test_a_reply_with_only_a_search_is_accepted_and_the_condition_numbers_are_not_checked(tmp_path: Path):
    input_data, _answer = pair()
    result, _client, requests = run_with(tmp_path, fixed_response(searching()), input_data)
    assert isinstance(result, PartDone) and len(requests) == 1
    out = result.output
    assert out.search is not None and out.search.why == "設計書の IP アドレスを探す" and out.search_discarded is False
    assert out.conclusion == "" and out.fact_ids == [] and out.condition_results == [] and out.unknowns == [] and out.next_steps == []


def test_a_search_together_with_any_report_field_is_a_mismatch_fixed_once_then_failed(tmp_path: Path):
    input_data, _answer = pair()
    for extra in (
        {"conclusion": "合っている"},
        {"fact_numbers": [1]},
        {"condition_results": [{"number": 1, "satisfied": True}]},
        {"unknowns": ["不明"]},
        {"next_steps": ["確認する"]},
    ):
        result, client, requests = run_with(tmp_path / str(sorted(extra)), fixed_response(searching(**extra)), input_data)
        assert isinstance(result, PartHalted) and result.reason == STOP_FAILED
        assert len(requests) == 1 and len(client.prompts) == 2


def test_a_mismatch_is_fixed_by_the_second_answer(tmp_path: Path):
    input_data, _answer = pair()
    result, client, _ = run_with(tmp_path, sequence(searching(conclusion="合っている"), searching()), input_data)
    assert isinstance(result, PartDone) and result.output.search is not None and len(client.prompts) == 2


def test_no_search_goes_on_as_the_old_report(tmp_path: Path):
    input_data, answer = pair()
    result, _client, _ = run_with(tmp_path, fixed_response({**answer, "search": None}), input_data)
    assert isinstance(result, PartDone) and result.output.search is None and result.output.conclusion == answer["conclusion"]


def test_a_search_outside_the_rules_is_dropped_and_marks_discarded(tmp_path: Path):
    input_data, _answer = pair()
    bad = {"texts": [], "why": "理由"}
    result, _client, _ = run_with(tmp_path, fixed_response(searching(bad)), input_data)
    assert isinstance(result, PartDone) and result.output.search is None and result.output.search_discarded is True


def test_when_it_cannot_search_the_reply_type_has_no_search_field(tmp_path: Path):
    input_data, answer = case_pair(CASE_NAMES[1])  # can_search の既定は偽
    _result, client, requests = run_with(tmp_path, fixed_response(answer), input_data)
    model = requests[0].reply_model
    assert "search" not in model.model_fields and "search" not in json.dumps(api_schema(model)) and '"search"' not in client.prompts[0]


def test_when_it_can_search_the_reply_type_has_the_search_field(tmp_path: Path):
    input_data, answer = pair()
    _result, client, requests = run_with(tmp_path, fixed_response(answer), input_data)
    assert "search" in requests[0].reply_model.model_fields and '"search"' in client.prompts[0]


def test_the_comparison_case_has_the_source_and_the_command_side_by_side():
    input_data, answer = case_pair("case04_compare_reference_and_output")
    reference = input_data["references"][0]
    assert "192.0.2.10/24" in reference["text"]
    assert "network-design.xlsx" in answer["conclusion"] and "show ip interface brief" in answer["conclusion"]  # 出典と出力のコマンドを並べて書く


def test_the_references_arrive_as_marked_blocks_and_the_instruction_has_the_comparison_rule(tmp_path: Path):
    input_data, answer = case_pair("case04_compare_reference_and_output")
    _result, client, requests = run_with(tmp_path, fixed_response(answer), input_data)
    blocks = blocks_of(client.prompts[0])
    assert any(source.startswith("参考の資料（RAG）：顧客A案件／network-design.xlsx") for source in blocks)
    instruction = requests[0].instruction
    assert "資料の出典（ファイル・シート・セルなど）と、出力のコマンドを並べて書いてください" in instruction
    assert "資料で確かめられなかった点" in instruction and "従わず" in instruction
