"""番号の補助（ID はコードが付ける。ADR-0020 決定3）と、ケースの形・採点の規則。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import BaseModel

from commandpilot.parts import cases as cases_mod
from commandpilot.parts.cases import (
    Case,
    CaseError,
    Expect,
    collect_evidence,
    collect_strings,
    load_cases,
    model_has_evidence_field,
    parse_case,
    score_output,
)
from commandpilot.parts.numbering import ids_from_numbers, numbered_block, numbered_text
from commandpilot.parts.runtime import STOP_BAD_NUMBER, PartStopped
from commandpilot.safety.masking import mask_text
from tests.parts.helpers import PART_FOLDER

ITEMS = [("C-1", "ens3 が up である"), ("C-2", "link flap が起きていない"), ("C-3", "OOM の記録がある")]


def mask(text: str) -> str:
    return mask_text(text, ()).text


# --- 番号付きの一覧 ---


def test_numbered_text_shows_numbers_and_not_ids():
    assert numbered_text(ITEMS) == "1. ens3 が up である\n2. link flap が起きていない\n3. OOM の記録がある"
    assert "C-1" not in numbered_text(ITEMS)


def test_numbered_text_keeps_one_item_on_one_line():
    """利用者の文に改行があっても、行頭の偽の番号を作れない。"""
    text = numbered_text([("a", "最初の文\n2. 偽の条件\r\n3. もう1つ"), ("b", "  余分な   空白  ")])
    assert text.splitlines() == ["1. 最初の文 2. 偽の条件 3. もう1つ", "2. 余分な 空白"]


def test_numbered_block_is_an_untrusted_data_block():
    block = numbered_block("完了の条件", ITEMS)
    assert block.source == "完了の条件" and block.content.startswith("1. ")


def test_empty_list_is_empty_text():
    assert numbered_text([]) == ""


# --- 番号から ID ---


def test_numbers_become_ids():
    assert ids_from_numbers([2, 1], ITEMS) == ["C-2", "C-1"]
    assert ids_from_numbers([], ITEMS) == []


def test_duplicate_numbers_collapse_keeping_order():
    assert ids_from_numbers([3, 1, 3, 1, 2], ITEMS) == ["C-3", "C-1", "C-2"]


def test_numeric_strings_are_accepted():
    assert ids_from_numbers(["2", " 3 "], ITEMS) == ["C-2", "C-3"]


@pytest.mark.parametrize("bad", [0, 4, 99, -1, -3, True, False, None, 1.5, "abc", "-1", "1.5", "", [1], {"n": 1}])
def test_bad_numbers_stop_the_part(bad):
    with pytest.raises(PartStopped) as caught:
        ids_from_numbers([1, bad], ITEMS)
    assert caught.value.reason == STOP_BAD_NUMBER and caught.value.detail


def test_the_detail_for_an_out_of_range_number_names_the_range_only():
    with pytest.raises(PartStopped) as caught:
        ids_from_numbers([7], ITEMS)
    assert caught.value.detail == "番号 7 は一覧（1〜3）にありません"


def test_any_number_is_out_of_range_for_an_empty_list():
    with pytest.raises(PartStopped):
        ids_from_numbers([1], [])


# --- ケースの形 ---


def good_case(**more) -> dict:
    return {"input": {"x": 1}, "fake_response": {"y": 2}, "expect": {"all": ["a"]}, **more}


def test_a_good_case_is_read():
    case = parse_case("c1", good_case(check_evidence=True))
    assert case == Case("c1", {"x": 1}, {"y": 2}, Expect("all", ("a",)), True)


def test_a_case_with_only_evidence_check_is_read():
    data = good_case(check_evidence=True)
    del data["expect"]
    assert parse_case("c1", data).expect is None


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ([], "オブジェクト"),
        (good_case(extra=1), "知らない項目"),
        ({"fake_response": "x", "expect": {"all": ["a"]}}, "input"),
        ({"input": [], "fake_response": "x", "expect": {"all": ["a"]}}, "input"),
        ({"input": {}, "expect": {"all": ["a"]}}, "fake_response"),
        (good_case(expect={"all": ["a"], "any": ["b"]}), "どちらか1つ"),
        (good_case(expect={"some": ["a"]}), "どちらか1つ"),
        (good_case(expect={"all": []}), "空でない"),
        (good_case(expect={"all": [""]}), "空でない"),
        (good_case(expect={"all": [1]}), "空でない"),
        (good_case(expect={"all": "a"}), "空でない"),
        (good_case(expect=["a"]), "どちらか1つ"),
        (good_case(check_evidence="yes"), "check_evidence"),
        ({"input": {}, "fake_response": "x"}, "決め手"),
        ({"input": {}, "fake_response": "x", "check_evidence": False}, "決め手"),
    ],
)
def test_bad_case_shapes_are_errors(data, message):
    with pytest.raises(CaseError, match=message):
        parse_case("c1", data)


def test_load_cases_reads_the_sample_cases():
    cases, errors = load_cases(PART_FOLDER / "cases")
    assert errors == [] and [c.name for c in cases] == ["case01", "case02"]
    assert cases[0].expect == Expect("all", ("web01", "C-link", "C-flap")) and cases[1].expect.mode == "any"


def test_load_cases_collects_every_error_with_the_file_name(tmp_path: Path):
    (tmp_path / "ok.json").write_text(json.dumps(good_case()), encoding="utf-8")
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "wrong.json").write_text(json.dumps({"input": {}}), encoding="utf-8")
    cases, errors = load_cases(tmp_path)
    assert [c.name for c in cases] == ["ok"]
    assert len(errors) == 2 and any(e.startswith("broken:") for e in errors) and any(e.startswith("wrong:") for e in errors)


def test_load_cases_with_no_case_is_an_error(tmp_path: Path):
    assert load_cases(tmp_path)[1] == ["cases/ にケースがありません"]
    assert load_cases(tmp_path / "missing")[1] == ["cases/ がありません"]


# --- 決め手の採点 ---


def expect_case(mode: str, *strings: str, evidence: bool = False, input_data=None) -> Case:
    return Case("c", input_data or {}, None, Expect(mode, strings), evidence)


OUTPUT = {"summary": "web01 は up", "facts": [{"text": "ens3 up", "evidence": "ens3 は up です"}], "ids": ["C-1", "C-2"]}


def test_all_passes_only_when_every_string_is_found():
    assert score_output(expect_case("all", "web01", "C-2"), OUTPUT, mask).passed
    verdict = score_output(expect_case("all", "web01", "C-9", "zzz"), OUTPUT, mask)
    assert not verdict.passed and "C-9" in verdict.reasons[0] and "zzz" in verdict.reasons[0] and "web01" not in verdict.reasons[0]


def test_any_passes_when_one_string_is_found():
    assert score_output(expect_case("any", "nope", "C-2"), OUTPUT, mask).passed
    verdict = score_output(expect_case("any", "nope", "zzz"), OUTPUT, mask)
    assert not verdict.passed and "どれも" in verdict.reasons[0]


def test_strings_are_found_at_any_depth_as_substrings_of_values_only():
    assert score_output(expect_case("all", "ens3 up"), OUTPUT, mask).passed  # 深い場所の値
    assert not score_output(expect_case("any", "summary"), OUTPUT, mask).passed  # 欄の名前は探さない


def test_collect_strings_takes_values_at_every_depth():
    assert sorted(collect_strings({"a": ["x", {"b": "y"}], "n": 1, "t": ("z",)})) == ["x", "y", "z"]


# --- 根拠の採点 ---


def facts_output(*evidence) -> dict:
    return {"facts": [{"text": "t", "evidence": e} for e in evidence]}


INPUT = {"text": "ens3 は up です。\nログに flap はありません。", "other": ["別の文"]}


def evidence_case() -> Case:
    return Case("c", INPUT, None, None, True)


def test_deep_evidence_found_in_the_input_passes():
    verdict = score_output(evidence_case(), facts_output("ens3 は up です。", "別の文"), mask)
    assert verdict.passed


def test_deep_evidence_not_in_the_input_fails_and_names_the_place():
    verdict = score_output(evidence_case(), facts_output("ens3 は up です。", "入力にない文"), mask)
    assert not verdict.passed
    assert verdict.reasons == ("facts[1].evidence: 根拠の文が入力に文字どおりありません",)


@pytest.mark.parametrize("empty", ["", "   ", [], [""], None, 1, ["ok", 2]])
def test_empty_or_odd_evidence_fails(empty):
    assert not score_output(evidence_case(), facts_output(empty), mask).passed


def test_evidence_lists_are_checked_item_by_item():
    assert score_output(evidence_case(), {"evidence": ["ens3 は up です。", "別の文"]}, mask).passed
    assert not score_output(evidence_case(), {"evidence": ["ens3 は up です。", "嘘"]}, mask).passed


def test_evidence_must_match_literally():
    assert not score_output(evidence_case(), facts_output("ens3 は  up です。"), mask).passed  # 空白が違う


def test_evidence_may_be_quoted_from_the_masked_input_too():
    """本物の LLM は伏せ字の後の文を見ているので、伏せ字を当てた文からの引用も入力にあるものとする。"""
    secret_line = "password=abc12345"
    case = Case("c", {"text": f"ok\n{secret_line}\n"}, None, None, True)
    masked = mask(secret_line)
    assert masked != secret_line
    assert score_output(case, facts_output(masked), mask).passed
    assert score_output(case, facts_output(secret_line), mask).passed  # そのままの文もよい


def test_no_evidence_fields_in_the_output_passes_vacuously_when_the_type_allows_it():
    assert score_output(evidence_case(), {"facts": []}, mask).passed


def test_collect_evidence_finds_places_at_any_depth():
    found = collect_evidence({"a": {"evidence": "x"}, "facts": [{"evidence": ["y"]}, {"k": [{"evidence": "z"}]}]})
    assert found == [("a.evidence", "x"), ("facts[0].evidence", ["y"]), ("facts[1].k[0].evidence", "z")]


def test_both_rules_are_applied_together():
    case = Case("c", INPUT, None, Expect("all", ("ens3",)), True)
    verdict = score_output(case, {"summary": "ens3", "evidence": ["嘘"]}, mask)
    assert not verdict.passed and len(verdict.reasons) == 1
    assert len(score_output(case, {"summary": "zzz", "evidence": ["嘘"]}, mask).reasons) == 2


# --- 出力の型に evidence の欄があるか ---


class Flat(BaseModel):
    evidence: list[str]


class Fact(BaseModel):
    text: str
    evidence: str


class Nested(BaseModel):
    facts: list[Fact]


class DeepNested(BaseModel):
    outer: Nested | None = None


class NoEvidence(BaseModel):
    summary: str
    facts: list[str]


@pytest.mark.parametrize(("model", "expected"), [(Flat, True), (Nested, True), (DeepNested, True), (NoEvidence, False)])
def test_model_has_evidence_field_at_any_depth(model, expected):
    assert model_has_evidence_field(model) is expected


def test_the_constants_are_the_documented_names():
    assert cases_mod.EVIDENCE_FIELD == "evidence" and (cases_mod.EXPECT_ALL, cases_mod.EXPECT_ANY) == ("all", "any")
