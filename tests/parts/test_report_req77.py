"""部品 report「報告の作成」の版 5（REQ-77）：完了の条件ごとの「根拠にした事実の番号」と「分かった値の要点」・わからなかったことの上限 5 件・
古い形の答え・指示文の書き方の一覧。IP アドレスだけを聞く依頼の例（case05）。

偽の LLM だけを使う（本物の LLM・外のネットワークには接続しない）。値はすべて架空。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.llm.gateway.fake import fixed_response
from commandpilot.llm.gateway.schema import api_schema
from commandpilot.parts.loader import load_part_by_name
from commandpilot.parts.runtime import STOP_BAD_NUMBER, STOP_FAILED, PartDone, PartHalted
from tests.parts.test_report import CASE_NAMES, PART, PRODUCT, case_pair, run_with


def done(tmp_path: Path, answer: dict, input_data: dict):
    result, client, requests = run_with(tmp_path, fixed_response(answer), input_data)
    return result, client, requests


def test_the_version_is_7_and_the_condition_answers_carry_fact_numbers_and_a_value(tmp_path: Path):
    assert load_part_by_name(PRODUCT, PART).spec.version == 7
    input_data, answer = case_pair(CASE_NAMES[1])
    result, _client, requests = done(tmp_path, answer, input_data)
    assert isinstance(result, PartDone)
    first, second, third = result.output.condition_results
    assert (first.id, first.satisfied, first.fact_ids, first.value) == ("C1", True, ["F1"], "11月14日に 3 回（02:14・09:40・17:03）")
    assert (second.satisfied, second.fact_ids, second.value) == (False, [], "")
    assert (third.fact_ids, third.value) == (["F2"], "CRC 1,842 件")
    schema = api_schema(requests[0].reply_model)
    answer_schema = next(iter(schema["$defs"].values()))
    assert answer_schema["required"] == ["number", "satisfied", "fact_numbers", "value"]  # API へ渡す型では、全部の欄が必須になる
    assert answer_schema["properties"]["fact_numbers"]["items"]["type"] == "integer"


def test_a_condition_fact_number_is_turned_into_the_id_of_the_memo_with_omitted_facts(tmp_path: Path):
    input_data, answer = case_pair(CASE_NAMES[2])  # F3・F4・F6 が残り、番号は 1〜3
    result, _client, _ = done(tmp_path, answer, input_data)
    assert isinstance(result, PartDone)
    assert [item.fact_ids for item in result.output.condition_results] == [["F3"], ["F4", "F6"], []]


@pytest.mark.parametrize("numbers", [[99], [0], [-1], [1, 99]])
def test_a_condition_fact_number_outside_the_memo_stops_with_the_number_error(tmp_path: Path, numbers: list[int]):
    input_data, answer = case_pair(CASE_NAMES[0])
    answer["condition_results"][0]["fact_numbers"] = numbers
    result, _client, _ = done(tmp_path, answer, input_data)
    assert isinstance(result, PartHalted) and result.reason == STOP_BAD_NUMBER


def test_a_boolean_in_a_condition_fact_number_is_not_taken_as_a_number(tmp_path: Path):
    input_data, answer = case_pair(CASE_NAMES[0])
    answer["condition_results"][0]["fact_numbers"] = [True]
    result, _client, _ = done(tmp_path, answer, input_data)
    assert isinstance(result, PartHalted) and result.reason == STOP_FAILED  # 型の不一致（1回直させても同じ）


def test_a_value_over_120_characters_is_cut_by_the_code_without_asking_again(tmp_path: Path):
    input_data, answer = case_pair(CASE_NAMES[0])
    answer["condition_results"][0]["value"] = "あ" * 300
    result, client, _ = done(tmp_path, answer, input_data)
    assert isinstance(result, PartDone) and len(client.prompts) == 1  # 呼び出しは増やさない
    value = result.output.condition_results[0].value
    assert len(value) == 120 and value.endswith("…")


def test_six_unknowns_are_fixed_once_and_stay_six_so_the_work_fails(tmp_path: Path):
    input_data, answer = case_pair(CASE_NAMES[0])
    answer["unknowns"] = [f"分からない点 {n}" for n in range(1, 7)]
    result, client, _ = done(tmp_path, answer, input_data)
    assert isinstance(result, PartHalted) and result.reason == STOP_FAILED and len(client.prompts) == 2  # 関所が1回だけ直させる


def test_five_unknowns_are_accepted(tmp_path: Path):
    input_data, answer = case_pair(CASE_NAMES[0])
    answer["unknowns"] = [f"分からない点 {n}" for n in range(1, 6)]
    result, client, _ = done(tmp_path, answer, input_data)
    assert isinstance(result, PartDone) and len(result.output.unknowns) == 5 and len(client.prompts) == 1


def test_an_old_shaped_answer_without_the_two_new_fields_is_accepted_with_empty_defaults(tmp_path: Path):
    input_data, answer = case_pair(CASE_NAMES[0])
    answer["condition_results"] = [{"number": item["number"], "satisfied": item["satisfied"]} for item in answer["condition_results"]]
    result, _client, _ = done(tmp_path, answer, input_data)
    assert isinstance(result, PartDone)
    assert [(item.satisfied, item.fact_ids, item.value) for item in result.output.condition_results] == [(True, [], ""), (True, [], "")]


def test_the_ip_address_case_has_one_condition_with_the_value(tmp_path: Path):
    input_data, answer = case_pair("case05_ip_address_only")
    assert len(input_data["conditions"]) == 1
    result, _client, _ = done(tmp_path, answer, input_data)
    assert isinstance(result, PartDone)
    (only,) = result.output.condition_results
    assert only.value == "192.0.2.50/24（eth0）" and only.fact_ids == ["F1"]
    assert result.output.next_steps == [] and result.output.unknowns == []


def test_the_instruction_lists_the_allowed_writing_and_the_points_of_the_new_version():
    instruction = load_part_by_name(PRODUCT, PART).spec.instruction
    assert "2〜4行" in instruction  # 結論
    assert "分かった値の要点" in instruction and "根拠にした調査メモの事実の番号" in instruction
    assert "本当に分からない点だけ" in instruction and "5件まで" in instruction
    assert "組にした行を作ったりしない" in instruction  # 「コマンド：完了条件」の形の行を作らせない
    for word in ("太字", "箇条書き", "番号つき", "表", "コードの囲み", "行内のコード", "見出し"):
        assert word in instruction
    assert "HTML・リンク・画像は書かないでください" in instruction
    assert "{" not in instruction and "```" not in instruction  # 型の定義も、囲みの記号そのものも書かない（言葉で説明する）
