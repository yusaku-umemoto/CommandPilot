"""PartsPilot-rag の案件の識別子（REQ-75。PartsPilot-rag 0.2.7 の features：case_id・allowed_cases）：一覧の case_id・warnings の読み取り、識別子で検索するときの依頼
（params.case_id と params.allowed_cases の両方）、古い PartsPilot（features なし）は名前、断られたとき（case_not_allowed・case_id_duplicate・input_not_found）の符号。
偽の PartsPilot の CLI だけを使う。値はすべて架空。
"""

from __future__ import annotations

import pytest

from commandpilot.pilot_call.rag import (
    CODE_BAD_INPUT,
    CODE_BAD_OUTPUT,
    CODE_CASE_ID_DUPLICATE,
    CODE_CASE_NOT_ALLOWED,
    CODE_INPUT_NOT_FOUND,
    ERROR_CODES,
    RagError,
    parse_cases,
    parse_hits,
    valid_case_id,
)
from tests.pilot_call.rag_support import CASE, CASE_B, PLAIN, fast_service, hit_row, make_cli, requests_of

ID_A, ID_B = "a1" * 16, "b2" * 16


def scenario(**more) -> dict:
    base = {
        "features": ["case_id", "allowed_cases"],
        "cases": [
            {"case": CASE, "indexed": True, "case_id": ID_A, "warnings": []},
            {"case": CASE_B, "indexed": True, "case_id": ID_B, "warnings": []},
        ],
        "hits": {CASE: [hit_row("net.xlsx", PLAIN)], CASE_B: [hit_row("b.xlsx", "B の本文")]},
    }
    base.update(more)
    return base


def test_a_valid_case_id_is_32_lowercase_letters_and_digits():
    assert valid_case_id("a" * 32) and valid_case_id("0123456789abcdef" * 2)
    for bad in ("", "a" * 31, "a" * 33, "A" * 32, "a" * 31 + "-", None, 12, "あ" * 32):
        assert not valid_case_id(bad)


def test_the_case_list_reads_case_id_and_warning_codes():
    data = {"cases": [
        {"case": "甲", "indexed": True, "case_id": ID_A, "warnings": ["case_id_duplicate"]},
        {"case": "乙", "indexed": False, "case_id": None, "warnings": [{"code": "case_id_invalid"}]},
        {"case": "丙", "indexed": True, "case_id": "短い", "warnings": "壊れている"},
        {"case": "丁", "indexed": True},
    ]}
    rows = parse_cases(data).rows
    assert [row.case_id for row in rows] == [ID_A, None, None, None]  # 識別子の形でないものは無いものとして扱う
    assert rows[0].warnings == ("case_id_duplicate",) and rows[0].duplicate_id is True
    assert rows[1].warnings == ("case_id_invalid",) and rows[1].duplicate_id is False
    assert rows[2].warnings == () and rows[3].warnings == ()


def test_capabilities_features_tell_whether_the_ids_can_be_used(tmp_path):
    with_features = fast_service(make_cli(tmp_path / "new", scenario()))
    assert with_features.supports_case_id() is True
    old = fast_service(make_cli(tmp_path / "old", scenario(features=None)))
    assert old.supports_case_id() is False  # features の無い古い PartsPilot は、名前で呼ぶ
    only_one = fast_service(make_cli(tmp_path / "one", scenario(features={"rag-status": ["case_id", "allowed_cases"], "rag-query": ["case_id"]})))
    assert only_one.supports_case_id() is False  # 一覧と検索の両方で、両方の機能が要る


def test_a_query_by_id_passes_case_id_and_allowed_cases_and_no_name(tmp_path):
    cli = make_cli(tmp_path, scenario())
    result = fast_service(cli).query(CASE, ["コア"], case_id=ID_A, allowed_cases=[ID_A, ID_B])
    assert [hit.case for hit in result.hits] == [CASE]
    params = requests_of(cli)[-1]["params"]
    assert params["case_id"] == ID_A and params["allowed_cases"] == [ID_A, ID_B] and "case" not in params
    assert params["text"] == ["コア"] and params["limit"] == 8


def test_a_query_by_name_passes_only_the_name_for_an_old_partspilot(tmp_path):
    cli = make_cli(tmp_path, scenario(features=None))
    fast_service(cli).query(CASE, ["コア"])
    params = requests_of(cli)[-1]["params"]
    assert params["case"] == CASE and "case_id" not in params and "allowed_cases" not in params


def test_a_case_not_in_allowed_cases_is_refused_before_a_child_is_started(tmp_path):
    cli = make_cli(tmp_path, scenario())
    with pytest.raises(RagError) as info:
        fast_service(cli).query(CASE, ["x"], case_id=ID_A, allowed_cases=[ID_B])
    assert info.value.code == CODE_BAD_INPUT and requests_of(cli) == []
    for bad in ({"case_id": "壊れた識別子", "allowed_cases": ["壊れた識別子"]}, {"case_id": ID_A, "allowed_cases": [ID_A, "壊れた"]}, {"case_id": ID_A, "allowed_cases": None}):
        with pytest.raises(RagError) as info:
            fast_service(cli).query(CASE, ["x"], **bad)
        assert info.value.code == CODE_BAD_INPUT
    assert requests_of(cli) == []


def test_allowed_cases_has_at_most_100_ids_and_drops_repeats(tmp_path):
    cli = make_cli(tmp_path, scenario())
    many = [f"{n:032x}" for n in range(101)]
    with pytest.raises(RagError) as info:
        fast_service(cli).query(CASE, ["x"], case_id=many[0], allowed_cases=many)
    assert info.value.code == CODE_BAD_INPUT
    fast_service(cli).query(CASE, ["x"], case_id=ID_A, allowed_cases=[ID_A, ID_A])
    assert requests_of(cli)[-1]["params"]["allowed_cases"] == [ID_A]


@pytest.mark.parametrize("code", [CODE_CASE_NOT_ALLOWED, CODE_CASE_ID_DUPLICATE, CODE_INPUT_NOT_FOUND])
def test_the_new_error_codes_from_partspilot_are_passed_on(tmp_path, code):
    cli = make_cli(tmp_path, scenario(mode={"rag-query": f"error:{code}"}))
    with pytest.raises(RagError) as info:
        fast_service(cli).query(CASE, ["x"], case_id=ID_A, allowed_cases=[ID_A])
    assert info.value.code == code and code in ERROR_CODES


def test_the_fake_partspilot_itself_refuses_a_case_outside_allowed_cases(tmp_path):
    """偽の CLI の確かめ（本物の PartsPilot の決まり：allowed_cases に無い案件は case_not_allowed）。"""
    cli = make_cli(tmp_path, scenario())
    service = fast_service(cli)
    service._call("rag-query", {"case_id": ID_A, "allowed_cases": [ID_A], "text": ["x"], "limit": 8}, 5.0)
    with pytest.raises(RagError) as info:
        service._call("rag-query", {"case_id": ID_A, "allowed_cases": [ID_B], "text": ["x"], "limit": 8}, 5.0)
    assert info.value.code == CODE_CASE_NOT_ALLOWED


def test_the_result_must_be_for_the_asked_case_id():
    row = {"source": {"file": "a.xlsx"}, "display": "本文"}
    assert len(parse_hits({"case": "名前が変わった", "case_id": ID_A, "results": [row]}, "元の名前", ID_A)) == 1  # 識別子が同じなら、名前が変わっていてもよい
    with pytest.raises(RagError) as info:
        parse_hits({"case": CASE, "case_id": ID_B, "results": [row]}, CASE, ID_A)
    assert info.value.code == CODE_BAD_OUTPUT
    assert len(parse_hits({"case": CASE, "results": [row]}, CASE, ID_A)) == 1  # 結果に識別子が無いときは、名前で確かめる
    with pytest.raises(RagError):
        parse_hits({"case": "別の案件", "results": [row]}, CASE, ID_A)
