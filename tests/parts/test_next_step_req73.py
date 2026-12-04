"""部品 next_step「次の一手」の版 7（REQ-73。ADR-0038）：機器の出力を見て利用者に聞ける。聞くときは、コマンド・十分・戻るを同時に返せない。

偽の LLM だけを使う（本物の LLM・外のネットワークには接続しない）。値はすべて架空。
"""

from __future__ import annotations

import json
from pathlib import Path

from commandpilot.llm.gateway.fake import fixed_response
from commandpilot.llm.gateway.schema import api_schema
from commandpilot.parts.runtime import STOP_FAILED, PartDone, PartHalted
from tests.flows.helpers import blocks_of
from tests.parts.test_next_step import done, input_of, plan, run_with

QUESTION = {"text": "インターフェースが2つ落ちています。どちらを調べますか？", "choices": ["Gi1/0/3", "Gi1/0/12"], "recommended": 2}


def asking(*questions: dict, **more) -> dict:
    return {"sufficient": False, "condition_numbers": [], "commands": [], "send_together": False, "leave": False, "questions": list(questions), **more}


def test_a_reply_with_only_questions_is_accepted_and_cleaned(tmp_path: Path):
    result, _client, requests = run_with(tmp_path, fixed_response(asking(QUESTION)), input_of())
    assert isinstance(result, PartDone) and len(requests) == 1
    out = result.output
    assert [q.text for q in out.questions] == [QUESTION["text"]] and out.questions[0].recommended == 2
    assert out.sufficient is False and out.commands == [] and out.leave is False and out.questions_discarded is False


def test_questions_together_with_commands_sufficient_or_leave_are_a_mismatch_fixed_once_then_failed(tmp_path: Path):
    for extra in (
        {"commands": [{"command": "show version", "reason": "調べる"}]},
        {"sufficient": True, "condition_numbers": [1]},
        {"leave": True},
    ):
        result, client, requests = run_with(tmp_path / str(sorted(extra)), fixed_response(asking(QUESTION, **extra)), input_of())
        assert isinstance(result, PartHalted) and result.reason == STOP_FAILED
        assert len(requests) == 1 and len(client.prompts) == 2  # 部品は1回呼ぶ。直しの1回は関所の中


def test_a_mismatch_is_fixed_by_the_second_answer(tmp_path: Path):
    from tests.parts.test_intake import sequence

    both = asking(QUESTION, commands=[{"command": "show version", "reason": "調べる"}])
    result, client, _ = run_with(tmp_path, sequence(both, asking(QUESTION)), input_of())
    assert isinstance(result, PartDone) and result.output.questions and len(client.prompts) == 2


def test_empty_questions_go_on_as_the_old_plan(tmp_path: Path):
    answer = {**plan("ls -l"), "leave": False, "questions": []}
    result, _client, _ = run_with(tmp_path, fixed_response(answer), input_of())
    assert isinstance(result, PartDone) and [c.command for c in result.output.commands] == ["ls -l"] and result.output.questions == []


def test_the_old_answers_without_the_questions_field_are_still_read(tmp_path: Path):
    result, _client, _ = run_with(tmp_path, fixed_response(plan("ls -l")), input_of())
    assert isinstance(result, PartDone) and result.output.questions == []
    result, _client, _ = run_with(tmp_path / "s", fixed_response(done()), input_of())
    assert isinstance(result, PartDone) and result.output.sufficient is True


def test_all_bad_questions_set_the_discarded_mark_and_leave_no_command(tmp_path: Path):
    bad = asking({"text": "", "choices": ["A", "B"], "recommended": None})
    result, _client, _ = run_with(tmp_path, fixed_response(bad), input_of())
    assert isinstance(result, PartDone) and result.output.questions == [] and result.output.questions_discarded is True
    assert result.output.commands == [] and result.output.sufficient is False


def test_when_it_cannot_ask_the_reply_type_is_the_old_shape_without_questions(tmp_path: Path):
    _result, _client, requests = run_with(tmp_path, fixed_response(plan("ls")), input_of(can_ask=False))
    model = requests[0].reply_model
    assert list(model.model_fields) == ["sufficient", "condition_numbers", "commands", "send_together", "leave"]
    assert "questions" not in json.dumps(api_schema(model))


def test_when_it_can_ask_the_api_schema_has_required_questions_and_no_item_limits(tmp_path: Path):
    _result, _client, requests = run_with(tmp_path, fixed_response(plan("ls")), input_of())
    schema = api_schema(requests[0].reply_model)
    assert "questions" in schema["required"] and "default" not in schema["properties"]["questions"]
    text = json.dumps(schema)
    assert "maxItems" not in text and "minItems" not in text


def test_the_user_answers_arrive_as_their_own_block_and_the_instruction_explains_asking(tmp_path: Path):
    answers = [{"question": QUESTION["text"], "answer": "Gi1/0/12"}, {"question": "いつから？", "answer": "昨日の朝", "other": True}]
    _result, client, requests = run_with(tmp_path, fixed_response(plan("ls")), input_of(user_answers=answers))
    blocks = blocks_of(client.prompts[0])
    assert blocks["利用者の答え"] == f"問い1：{QUESTION['text']}\n答え：Gi1/0/12\n問い2：いつから？\n答え（その他）：昨日の朝"
    instruction = requests[0].instruction
    assert "利用者の意図で次の手が分かれるときだけ聞いてください" in instruction and "利用者の答え" in instruction


def test_a_secret_shaped_answer_is_masked_before_it_reaches_the_llm(tmp_path: Path):
    secret = "abc12345"
    answers = [{"question": "どの認証ですか？", "answer": f"token={secret}", "other": True}]
    _result, client, _ = run_with(tmp_path, fixed_response(plan("ls")), input_of(user_answers=answers))
    assert secret not in client.prompts[0]


def test_the_case_with_questions_is_in_the_product_cases():
    from tests.parts.test_next_step import load_case

    case = load_case("case09_ask_which_interface")
    assert case["fake_response"]["questions"] and case["fake_response"]["commands"] == []
