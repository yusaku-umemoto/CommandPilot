"""部品 report「報告の作成」の版 3（REQ-73。ADR-0038 決定1）：報告は聞かない。利用者の答えは区切りで届く。

偽の LLM だけを使う（本物の LLM・外のネットワークには接続しない）。値はすべて架空。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from commandpilot.llm.gateway.fake import fixed_response
from commandpilot.llm.gateway.schema import api_schema
from commandpilot.parts.loader import load_part_by_name
from commandpilot.parts.runtime import PartDone
from commandpilot.parts.spec import PartPlaces
from tests.flows.helpers import blocks_of
from tests.parts.test_report import CASE_NAMES, PART, case_pair, run_with

ANSWERS = [{"question": "どの時間帯ですか？", "answer": "昨晩"}, {"question": "範囲は？", "answer": "web01 だけ", "other": True}]


def pair(**more) -> tuple[dict, dict]:
    input_data, answer = case_pair(CASE_NAMES[0])
    return {**input_data, **more}, answer


def test_the_report_has_no_questions_field_in_its_reply_type(tmp_path: Path):
    input_data, answer = pair()
    _result, _client, requests = run_with(tmp_path, fixed_response(answer), input_data)
    model = requests[0].reply_model
    assert "questions" not in model.model_fields and "questions" not in json.dumps(api_schema(model))


def test_the_user_answers_arrive_as_their_own_block(tmp_path: Path):
    input_data, answer = pair(user_answers=ANSWERS)
    result, client, requests = run_with(tmp_path, fixed_response(answer), input_data)
    assert isinstance(result, PartDone)
    assert blocks_of(client.prompts[0])["利用者の答え"] == "問い1：どの時間帯ですか？\n答え：昨晩\n問い2：範囲は？\n答え（その他）：web01 だけ"
    instruction = requests[0].instruction
    assert "利用者の答え" in instruction and "わからなかったこと" in instruction


def test_without_answers_there_is_no_block(tmp_path: Path):
    input_data, answer = pair()
    _result, client, _ = run_with(tmp_path, fixed_response(answer), input_data)
    assert "利用者の答え" not in blocks_of(client.prompts[0])


def test_a_secret_shaped_answer_is_masked(tmp_path: Path):
    secret = "abc12345"
    input_data, answer = pair(user_answers=[{"question": "どの認証ですか？", "answer": f"password={secret}", "other": True}])
    _result, client, _ = run_with(tmp_path, fixed_response(answer), input_data)
    assert secret not in client.prompts[0]


def test_the_input_refuses_ten_answers():
    part = load_part_by_name(PartPlaces(), PART)
    input_data, _answer = pair(user_answers=[{"question": "q", "answer": "a"}] * 10)
    with pytest.raises(ValidationError):
        part.input_model.model_validate(input_data)
