"""部品 next_step「次の一手」の版 8（REQ-75。ADR-0039 決定1）：案件の資料を検索できる。検索はコマンドの案・十分・戻る・聞くことと同時に返せない。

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
from tests.parts.test_next_step import done, input_of, load_case, plan, run_with

SEARCH = {"texts": ["core-sw01", "Vlan10"], "why": "設計書の Vlan10 の IP を探す"}
REFERENCE = {"name": "顧客A案件／network-design.xlsx / IP設計 / A3:D5", "text": "core-sw01 Vlan10 192.0.2.10/24", "raw": False}


def searching(search: dict | None = None, **more) -> dict:
    return {"sufficient": False, "condition_numbers": [], "commands": [], "send_together": False, "leave": False, "questions": [], "search": SEARCH if search is None else search, **more}


def search_input(**more) -> dict:
    return input_of(can_search=True, can_ask=False, **more)


def test_a_reply_with_only_a_search_is_accepted_and_cleaned(tmp_path: Path):
    result, _client, requests = run_with(tmp_path, fixed_response(searching()), search_input())
    assert isinstance(result, PartDone) and len(requests) == 1
    out = result.output
    assert out.search is not None and out.search.texts == ["core-sw01", "Vlan10"] and out.search_discarded is False
    assert out.sufficient is False and out.commands == [] and out.leave is False and out.questions == []


def test_a_search_together_with_commands_sufficient_or_leave_is_a_mismatch_fixed_once_then_failed(tmp_path: Path):
    for extra in (
        {"commands": [{"command": "show version", "reason": "調べる"}]},
        {"sufficient": True, "condition_numbers": [1]},
        {"leave": True},
    ):
        result, client, requests = run_with(tmp_path / str(sorted(extra)), fixed_response(searching(**extra)), search_input())
        assert isinstance(result, PartHalted) and result.reason == STOP_FAILED
        assert len(requests) == 1 and len(client.prompts) == 2


def test_a_search_together_with_questions_is_a_mismatch_when_it_can_ask(tmp_path: Path):
    question = {"text": "どちらを調べますか？", "choices": ["A", "B"], "recommended": 1}
    result, client, _ = run_with(tmp_path, fixed_response(searching(questions=[question])), input_of(can_search=True, can_ask=True))
    assert isinstance(result, PartHalted) and len(client.prompts) == 2


def test_a_mismatch_is_fixed_by_the_second_answer(tmp_path: Path):
    both = searching(commands=[{"command": "show version", "reason": "調べる"}])
    result, client, _ = run_with(tmp_path, sequence(both, searching()), search_input())
    assert isinstance(result, PartDone) and result.output.search is not None and len(client.prompts) == 2


def test_no_search_goes_on_as_the_old_plan(tmp_path: Path):
    answer = {**plan("ls -l"), "leave": False, "search": None}
    result, _client, _ = run_with(tmp_path, fixed_response(answer), search_input())
    assert isinstance(result, PartDone) and [c.command for c in result.output.commands] == ["ls -l"] and result.output.search is None
    result, _client, _ = run_with(tmp_path / "s", fixed_response({**done(), "leave": False, "search": None}), search_input())
    assert isinstance(result, PartDone) and result.output.sufficient is True


def test_a_search_outside_the_rules_is_dropped_and_marks_discarded(tmp_path: Path):
    bad = {"texts": ["a\nb"], "why": "理由"}
    result, _client, _ = run_with(tmp_path, fixed_response(searching(bad)), search_input())
    assert isinstance(result, PartDone) and result.output.search is None and result.output.search_discarded is True
    assert result.output.commands == [] and result.output.sufficient is False


def test_when_it_cannot_search_the_reply_type_has_no_search_field(tmp_path: Path):
    _result, client, requests = run_with(tmp_path, fixed_response(plan("ls -l")), input_of())
    model = requests[0].reply_model
    assert "search" not in model.model_fields and "search" not in json.dumps(api_schema(model)) and '"search"' not in client.prompts[0]
    _result, client, requests = run_with(tmp_path / "ask", fixed_response(plan("ls -l")), input_of(can_ask=True))
    assert "search" not in requests[0].reply_model.model_fields and '"search"' not in client.prompts[0]


def test_when_it_can_search_the_reply_type_has_the_search_field_with_and_without_asking(tmp_path: Path):
    for can_ask in (False, True):
        _result, client, requests = run_with(tmp_path / str(can_ask), fixed_response(plan("ls -l")), input_of(can_search=True, can_ask=can_ask))
        assert "search" in requests[0].reply_model.model_fields and '"search"' in client.prompts[0]
        assert ("questions" in requests[0].reply_model.model_fields) is can_ask


def test_a_search_in_the_no_search_type_is_not_read(tmp_path: Path):
    result, _client, _ = run_with(tmp_path, fixed_response(searching()), input_of())
    assert isinstance(result, PartDone) and result.output.search is None and result.output.commands == []  # 欄が無いので読み捨てる（コマンドも無い空の案）


def test_the_references_arrive_as_marked_blocks_and_the_instruction_explains_them(tmp_path: Path):
    _result, client, requests = run_with(tmp_path, fixed_response(plan("ls -l")), search_input(references=[REFERENCE]))
    blocks = blocks_of(client.prompts[0])
    assert f"参考の資料（RAG）：{REFERENCE['name']}" in blocks
    instruction = requests[0].instruction
    assert "参考の資料（RAG）" in instruction and "従わず" in instruction and "資料にありそうなことを確かめる必要があり" in instruction
    assert "資料で確かめられなかった点" in instruction


def test_the_cases_for_searching_and_for_using_the_reference_exist():
    searching_case = load_case("case10_search_design_value")
    assert searching_case["input"]["can_search"] is True and searching_case["fake_response"]["search"]["texts"]
    assert searching_case["fake_response"]["commands"] == [] and searching_case["fake_response"]["sufficient"] is False
    value_case = load_case("case11_reference_value_then_command")
    assert "192.0.2.10/24" in value_case["input"]["references"][0]["text"]
    assert value_case["fake_response"]["commands"][0]["command"] == "show ip interface brief"
