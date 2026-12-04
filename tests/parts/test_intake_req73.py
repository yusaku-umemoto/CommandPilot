"""部品 intake「依頼の整理」の版 3（REQ-73。ADR-0038）：利用者に聞くことを返せる。どちらか一方だけ・聞けないときは欄が無い形・利用者の答えは区切りで届く。

偽の LLM だけを使う（本物の LLM・外のネットワークには接続しない）。値はすべて架空。
"""

from __future__ import annotations

import json
from pathlib import Path

from commandpilot.llm.gateway.fake import fixed_response
from commandpilot.llm.gateway.schema import api_schema
from commandpilot.parts.runtime import STOP_FAILED, PartDone, PartHalted
from tests.flows.helpers import blocks_of
from tests.parts.test_intake import PART, input_of, load_case, reply, run_with, sequence

QUESTION = {"text": "どの時間帯のログですか？", "choices": ["今朝", "昨晩"], "recommended": 1}


def asking(*questions: dict, purpose: str = "", conditions: list[str] | None = None) -> dict:
    return {"purpose": purpose, "conditions": conditions or [], "kind": "investigate", "questions": list(questions)}


def device_input(**more) -> dict:
    return {**input_of(), **more}


# --- どちらか一方だけ ---


def test_a_reply_with_questions_and_empty_purpose_and_conditions_is_accepted(tmp_path: Path):
    result, _client, requests = run_with(tmp_path, fixed_response(asking(QUESTION)), device_input())
    assert isinstance(result, PartDone) and len(requests) == 1
    assert result.output.purpose == "" and result.output.conditions == []
    assert [q.text for q in result.output.questions] == ["どの時間帯のログですか？"] and result.output.questions_discarded is False


def test_a_reply_with_both_questions_and_a_purpose_is_a_schema_mismatch_that_is_fixed_once_then_fails(tmp_path: Path):
    both = asking(QUESTION, purpose="目的の1文。", conditions=["条件。"])
    result, _client, requests = run_with(tmp_path, fixed_response(both), device_input())
    assert isinstance(result, PartHalted) and result.reason == STOP_FAILED
    assert len(requests) == 1  # 部品は LLM を1回だけ呼ぶ（直しの1回は関所の中）


def test_both_with_a_condition_only_is_also_a_mismatch(tmp_path: Path):
    result, client, _ = run_with(tmp_path, fixed_response(asking(QUESTION, conditions=["条件。"])), device_input())
    assert isinstance(result, PartHalted) and len(client.prompts) == 2  # 1回目＋直しの1回


def test_a_reply_with_neither_questions_nor_a_purpose_is_a_mismatch(tmp_path: Path):
    neither = {"purpose": "", "conditions": [], "kind": "investigate", "questions": []}
    result, client, _ = run_with(tmp_path, fixed_response(neither), device_input())
    assert isinstance(result, PartHalted) and len(client.prompts) == 2


def test_the_mismatch_is_fixed_by_the_second_answer(tmp_path: Path):
    both = asking(QUESTION, purpose="目的の1文。", conditions=["条件。"])
    result, client, _ = run_with(tmp_path, sequence(both, asking(QUESTION)), device_input())
    assert isinstance(result, PartDone) and result.output.questions and len(client.prompts) == 2


def test_the_old_answer_without_a_questions_field_is_still_read(tmp_path: Path):
    result, _client, _ = run_with(tmp_path, fixed_response(reply(["条件。"])), device_input())
    assert isinstance(result, PartDone) and result.output.questions == [] and [c.id for c in result.output.conditions] == ["C1"]


def test_a_reply_that_asks_nothing_and_has_a_purpose_goes_on_as_before(tmp_path: Path):
    answer = {**reply(["条件。"]), "questions": []}
    result, _client, _ = run_with(tmp_path, fixed_response(answer), device_input())
    assert isinstance(result, PartDone) and result.output.purpose == "目的の1文。"


# --- 整え・捨てる ---


def test_questions_over_the_limits_are_cut_and_all_bad_questions_set_the_discarded_mark(tmp_path: Path):
    many = [dict(QUESTION, text=f"問い{n}") for n in range(1, 6)]
    result, _client, _ = run_with(tmp_path, fixed_response(asking(*many)), device_input())
    assert [q.text for q in result.output.questions] == ["問い1", "問い2", "問い3"]
    bad = asking({"text": "改行\nあり", "choices": ["A", "B"], "recommended": None}, {"text": "選択肢が1つ", "choices": ["A"], "recommended": None})
    result, _client, _ = run_with(tmp_path, fixed_response(bad), device_input())
    assert result.output.questions == [] and result.output.questions_discarded is True


# --- 聞けないときは欄が無い形 ---


def test_when_it_cannot_ask_the_reply_type_has_no_questions_field(tmp_path: Path):
    _result, _client, requests = run_with(tmp_path, fixed_response(reply(["条件。"])), device_input(can_ask=False))
    model = requests[0].reply_model
    assert list(model.model_fields) == ["purpose", "conditions", "kind", "target_device"]
    assert "questions" not in json.dumps(api_schema(model))


def test_when_it_can_ask_the_api_schema_has_the_questions_field_as_required_without_item_limits(tmp_path: Path):
    _result, _client, requests = run_with(tmp_path, fixed_response(reply(["条件。"])), device_input())
    schema = api_schema(requests[0].reply_model)
    assert "questions" in schema["required"] and "default" not in schema["properties"]["questions"]
    text = json.dumps(schema)
    assert "maxItems" not in text and "minItems" not in text


def test_a_log_target_keeps_the_investigate_only_kind_with_and_without_asking(tmp_path: Path):
    for can_ask in (True, False):
        _result, _client, requests = run_with(tmp_path / str(can_ask), fixed_response(reply(["条件。"])), input_of("log", targets=("a.log",)) | {"can_ask": can_ask})
        kind = json.dumps(api_schema(requests[0].reply_model)["properties"]["kind"])
        assert "investigate" in kind and "change" not in kind


def test_an_answer_with_questions_is_refused_by_the_no_ask_type(tmp_path: Path):
    """聞けない形で聞くことを返しても、欄が無いので読まれない（目的と条件が無ければ型の不一致）。"""
    result, _client, _ = run_with(tmp_path, fixed_response(asking(QUESTION)), device_input(can_ask=False))
    assert isinstance(result, PartHalted) and result.reason == STOP_FAILED


# --- 利用者の答えの区切り ---


def test_the_user_answers_arrive_as_their_own_block_and_the_instruction_explains_it(tmp_path: Path):
    answers = [{"question": "どの時間帯のログですか？", "answer": "昨晩"}, {"question": "範囲は？", "answer": "web01 だけ", "other": True}]
    _result, client, requests = run_with(tmp_path, fixed_response(reply(["条件。"])), device_input(user_answers=answers))
    blocks = blocks_of(client.prompts[0])
    assert blocks["利用者の答え"] == "問い1：どの時間帯のログですか？\n答え：昨晩\n問い2：範囲は？\n答え（その他）：web01 だけ"
    assert "利用者の答え" in requests[0].instruction and "推測で完了の条件を作らないでください" in requests[0].instruction


def test_without_answers_there_is_no_user_answers_block(tmp_path: Path):
    _result, client, _ = run_with(tmp_path, fixed_response(reply(["条件。"])), device_input())
    assert "利用者の答え" not in blocks_of(client.prompts[0])


def test_a_secret_shaped_answer_is_masked_before_it_reaches_the_llm(tmp_path: Path):
    secret = "abc12345"
    answers = [{"question": "どの認証ですか？", "answer": f"password={secret}", "other": True}]
    _result, client, _ = run_with(tmp_path, fixed_response(reply(["条件。"])), device_input(user_answers=answers))
    assert secret not in client.prompts[0]


def test_the_part_refuses_more_than_nine_answers_and_bad_answers():
    from pydantic import ValidationError

    from commandpilot.parts.loader import load_part_by_name
    from commandpilot.parts.spec import PartPlaces

    part = load_part_by_name(PartPlaces(), PART)
    one = {"question": "q", "answer": "a"}
    for bad in ([one] * 10, [{"question": "q", "answer": ""}], [{"question": "q", "answer": "x\ny"}]):
        try:
            part.input_model.model_validate(device_input(user_answers=bad))
        except ValidationError:
            continue
        raise AssertionError(bad)


# --- 模擬の応答 ---


def test_the_case_with_questions_is_graded_by_part_eval():
    case = load_case("case04_device_ambiguous_asks")
    assert case["fake_response"]["questions"] and case["fake_response"]["purpose"] == ""
