"""製品の部品 report「報告の作成」（REQ-08）：偽の LLM で3件のケースが合格し、根拠の番号の確かめ・番号から ID への直し・次に人がすることの上限が決めどおり動く。

偽の LLM・127.0.0.1 だけを使う（本物の LLM・外のネットワークには接続しない）。値はすべて架空。
"""

from __future__ import annotations

import copy
import json
import re
import shutil
from pathlib import Path

import pytest

from commandpilot.llm.gateway import UserChoice
from commandpilot.llm.gateway.fake import FAKE_PROFILE_ID, FakeClient, fake_gateway, fixed_response
from commandpilot.llm.gateway.schema import api_schema
from commandpilot.parts.loader import load_part_by_name, run_part
from commandpilot.parts.memo import MEMO_LIMIT, InvestigationMemo, render_memo
from commandpilot.parts.runtime import STOP_BAD_NUMBER, STOP_FAILED, PartDone, PartHalted
from commandpilot.parts.spec import PRODUCT_FRAGMENTS_DIR, PRODUCT_PARTS_DIR, PartPlaces
from commandpilot.tasks.record import TaskRecord
from tests.parts.helpers import read_json, run_cli

PART = "report"
PRODUCT = PartPlaces()
CASES_DIR = PRODUCT_PARTS_DIR / PART / "cases"
CASE_NAMES = ["case01_log_all_met", "case02_device_not_met", "case03_omitted_memo", "case04_compare_reference_and_output", "case05_ip_address_only", "case06_change_request_squid", "case07_previous_request_and_human_typed_facts"]
TASK_ID = "T20261115-093012-a1b2"
EXAMPLE_ADDRESS_PREFIXES = ("192.0.2.", "198.51.100.", "203.0.113.")
NUMBER_ERROR = "番号が一覧に無い"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "root"


def load_case(name: str) -> dict:
    return json.loads((CASES_DIR / f"{name}.json").read_text(encoding="utf-8"))


def copy_product(tmp_path: Path) -> PartPlaces:
    ignore = shutil.ignore_patterns("__pycache__")
    parts = tmp_path / "copy" / "parts"
    fragments = tmp_path / "copy" / "fragments"
    shutil.copytree(PRODUCT_PARTS_DIR, parts, ignore=ignore)
    shutil.copytree(PRODUCT_FRAGMENTS_DIR, fragments, ignore=ignore)
    return PartPlaces(parts, fragments, parts / "versions.lock")


def edit_case(places: PartPlaces, name: str, change) -> None:
    path = places.parts_dir / PART / "cases" / f"{name}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def sequence(*responses):
    texts = [r if isinstance(r, str) else json.dumps(r, ensure_ascii=False) for r in responses]
    calls = []

    def respond(_prompt: str) -> str:
        calls.append(1)
        return texts[min(len(calls), len(texts)) - 1]

    return respond


def run_with(tmp_path: Path, respond, input_data: dict):
    """部品を偽の LLM で1回動かす。(結果, 偽の接続, 関所が受け取った依頼の一覧)。"""
    part = load_part_by_name(PRODUCT, PART)
    client = FakeClient(respond)
    gateway = fake_gateway(tmp_path, client)
    task = TaskRecord(tmp_path / "data", TASK_ID)
    requests = []

    def send(request):
        requests.append(request)
        return gateway.ask(request, profile_id=FAKE_PROFILE_ID, permission=UserChoice(FAKE_PROFILE_ID), task=task)

    result = run_part(part, part.input_model.model_validate(input_data), send)
    return result, client, requests


def case_pair(name: str) -> tuple[dict, dict]:
    """(入力, LLM の答え)。書き換えて使えるよう、写しを返す。"""
    case = load_case(name)
    return copy.deepcopy(case["input"]), copy.deepcopy(case["fake_response"])


def fact_ids_of(input_data: dict) -> list[str]:
    return [f["id"] for f in input_data["memo"]["facts"]]


# --- 部品の登録 ---


def test_part_list_shows_report_with_version_strong_model_and_the_evidence_fragment(root: Path):
    code, out, _ = run_cli(["part", "list", "--json"], root, PRODUCT)
    parts = {p["name"]: p for p in read_json(out)["parts"]}
    assert code == 0 and PART in parts
    assert parts[PART]["version"] == 7 and parts[PART]["model"] == "strong"
    assert parts[PART]["fragments"] == {"evidence_rule": "v1"}


def test_the_product_has_the_seven_cases():
    assert sorted(p.stem for p in CASES_DIR.glob("*.json")) == CASE_NAMES


# --- part eval（偽の LLM）---


def test_eval_with_the_fake_llm_passes_all_seven_cases_and_the_lock_matches(root: Path):
    code, out, err = run_cli(["part", "eval", PART, "--json"], root, PRODUCT)
    result = read_json(out)
    assert code == 0, err
    assert result["ok"] is True and result["llm"] == "fake" and result["lock_matches"] is True
    assert [(c["name"], c["status"]) for c in result["cases"]] == [(name, "passed") for name in CASE_NAMES]
    assert result["total"] == {"passed": 7, "failed": 0, "not_run": 0}
    assert not root.exists()


@pytest.mark.parametrize("name", CASE_NAMES)
def test_the_numbers_in_every_case_answer_really_exist_in_the_memo_and_the_conditions(name: str):
    input_data, answer = case_pair(name)
    facts = render_memo(InvestigationMemo.model_validate(input_data["memo"])).fact_ids
    assert answer["fact_numbers"] and all(isinstance(n, int) and 1 <= n <= len(facts) for n in answer["fact_numbers"])
    wanted = list(range(1, len(input_data["conditions"]) + 1))
    assert sorted(r["number"] for r in answer["condition_results"]) == wanted  # 全部について、重ならずに答える


@pytest.mark.parametrize("name", CASE_NAMES)
def test_every_case_has_decisive_strings_and_the_output_ids_belong_to_the_input_memo(name: str, tmp_path: Path):
    case = load_case(name)
    assert set(case["input"]) <= {"purpose", "conditions", "memo", "references", "can_search"} and {"purpose", "conditions", "memo"} <= set(case["input"])
    assert case["expect"]["all"], "決め手の文字列がありません"
    result, _client, _ = run_with(tmp_path, fixed_response(case["fake_response"]), case["input"])
    assert isinstance(result, PartDone)
    output = result.output.model_dump(mode="json")
    assert set(output["fact_ids"]) <= set(fact_ids_of(case["input"]))
    assert [c["id"] for c in output["condition_results"]] == [c["id"] for c in case["input"]["conditions"]]
    assert all(text in json.dumps(output, ensure_ascii=False) for text in case["expect"]["all"])


def test_the_cases_cover_a_log_only_memo_a_device_memo_with_unmet_conditions_and_a_memo_with_omissions():
    log_input, log_answer = case_pair(CASE_NAMES[0])
    assert all("file" in f["source"] for f in log_input["memo"]["facts"])  # 根拠はファイル名と行の範囲
    assert all(r["satisfied"] for r in log_answer["condition_results"])
    device_input, device_answer = case_pair(CASE_NAMES[1])
    assert all("command" in f["source"] for f in device_input["memo"]["facts"])  # 根拠はコマンド
    assert any(not r["satisfied"] for r in device_answer["condition_results"]) and device_answer["unknowns"]
    omitted_input, omitted_answer = case_pair(CASE_NAMES[2])
    memo = omitted_input["memo"]
    assert memo["omitted_commands"] > 0 and memo["omitted_fact_ids"] and memo["hypotheses"]
    assert fact_ids_of(omitted_input)[0] != "F1"  # 番号と ID がずれる
    assert any(r["satisfied"] for r in omitted_answer["condition_results"])


@pytest.mark.parametrize("name", CASE_NAMES)
def test_the_cases_use_only_example_addresses_and_host_names(name: str):
    text = json.dumps(load_case(name), ensure_ascii=False)
    for address in re.findall(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", text):
        assert address.startswith(EXAMPLE_ADDRESS_PREFIXES), address
    for host in re.findall(r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)+\b", text.lower()):
        if not host.endswith((".log", ".json", ".xlsx")):
            assert host.endswith("example.com") or re.fullmatch(r"\d+(\.\d+)+", host), host


# --- 根拠の番号が実在しない答えは不合格 ---


@pytest.mark.parametrize("numbers", [[99], [0], [-1], [1, 99]])
def test_eval_fails_when_a_fact_number_is_not_in_the_memo(root: Path, tmp_path: Path, numbers: list[int]):
    places = copy_product(tmp_path)
    edit_case(places, CASE_NAMES[0], lambda d: d["fake_response"].update(fact_numbers=numbers))
    code, out, _ = run_cli(["part", "eval", PART, "--json"], root, places)
    result = read_json(out)
    by_name = {c["name"]: c for c in result["cases"]}
    assert code == 1 and result["ok"] is False and result["reason"] == "failed_cases"
    assert by_name[CASE_NAMES[0]]["status"] == "failed" and NUMBER_ERROR in by_name[CASE_NAMES[0]]["reasons"][0]
    assert all(by_name[name]["status"] == "passed" for name in CASE_NAMES[1:])
    assert result["total"] == {"passed": 6, "failed": 1, "not_run": 0}


def test_running_the_part_directly_gives_the_same_stop_for_a_fact_number_that_does_not_exist(tmp_path: Path):
    input_data, answer = case_pair(CASE_NAMES[0])
    answer["fact_numbers"] = [len(input_data["memo"]["facts"]) + 1]
    result, client, _ = run_with(tmp_path, fixed_response(answer), input_data)
    assert isinstance(result, PartHalted) and result.reason == STOP_BAD_NUMBER
    assert "番号" in (result.detail or "") and "1〜3" in (result.detail or "")
    assert len(client.prompts) == 1  # 型は合っているので、直させない


def test_the_number_of_a_fact_that_was_omitted_is_not_in_the_list_either(tmp_path: Path):
    """省いた後は番号が詰まる。省く前の番号（F6 に当たる 6）は、一覧に無い。"""
    input_data, answer = case_pair(CASE_NAMES[2])
    answer["fact_numbers"] = [6]
    result, _client, _ = run_with(tmp_path, fixed_response(answer), input_data)
    assert isinstance(result, PartHalted) and result.reason == STOP_BAD_NUMBER


def test_a_fact_number_that_is_not_a_number_is_a_type_mismatch_and_fixed_once(tmp_path: Path):
    input_data, answer = case_pair(CASE_NAMES[0])
    bad = {**answer, "fact_numbers": ["F1"]}
    result, client, _ = run_with(tmp_path, fixed_response(bad), input_data)
    assert isinstance(result, PartHalted) and result.reason == STOP_FAILED and len(client.prompts) == 2


@pytest.mark.parametrize("bad", [True, False, 1.0, "1"], ids=["true", "false", "float", "string"])
def test_a_fact_number_that_is_a_boolean_or_not_an_integer_is_not_taken_as_a_number(tmp_path: Path, bad: object):
    """true が 1 番（F1）として受け付けられてはいけない。型の確かめで断り、関所が1回だけ直させる。"""
    input_data, answer = case_pair(CASE_NAMES[0])
    result, client, _ = run_with(tmp_path, fixed_response({**answer, "fact_numbers": [bad]}), input_data)
    assert isinstance(result, PartHalted) and result.reason == STOP_FAILED and len(client.prompts) == 2


def test_a_condition_number_that_is_a_boolean_is_not_taken_as_c1(tmp_path: Path):
    input_data, answer = case_pair(CASE_NAMES[0])
    results = [{"number": True, "satisfied": True}, {"number": 2, "satisfied": True}]
    result, client, _ = run_with(tmp_path, fixed_response({**answer, "condition_results": results}), input_data)
    assert isinstance(result, PartHalted) and result.reason == STOP_FAILED and len(client.prompts) == 2


def test_a_boolean_number_is_fixed_once_and_the_fixed_answer_is_accepted(tmp_path: Path):
    input_data, answer = case_pair(CASE_NAMES[0])
    bad = {**answer, "fact_numbers": [True], "condition_results": [{"number": True, "satisfied": True}, {"number": 2, "satisfied": True}]}
    result, client, _ = run_with(tmp_path, sequence(bad, answer), input_data)
    assert isinstance(result, PartDone) and result.answered.calls == 2 and len(client.prompts) == 2
    assert result.output.fact_ids == ["F1", "F2", "F3"]  # 直した後の答えの番号どおり


def test_eval_fails_when_the_answer_uses_a_boolean_as_a_number(root: Path, tmp_path: Path):
    places = copy_product(tmp_path)
    edit_case(places, CASE_NAMES[0], lambda d: d["fake_response"].update(fact_numbers=[True]))
    edit_case(places, CASE_NAMES[1], lambda d: d["fake_response"]["condition_results"][0].update(number=True))
    code, out, _ = run_cli(["part", "eval", PART, "--json"], root, places)
    by_name = {c["name"]: c for c in read_json(out)["cases"]}
    assert code == 1 and by_name[CASE_NAMES[0]]["status"] == "failed" and by_name[CASE_NAMES[1]]["status"] == "failed"
    assert by_name[CASE_NAMES[2]]["status"] == "passed"


def test_the_schema_given_to_the_api_still_asks_for_integers(tmp_path: Path):
    input_data, answer = case_pair(CASE_NAMES[0])
    _result, _client, requests = run_with(tmp_path, fixed_response(answer), input_data)
    schema = api_schema(requests[0].reply_model)
    assert schema["properties"]["fact_numbers"]["items"]["type"] == "integer"
    assert next(iter(schema["$defs"].values()))["properties"]["number"]["type"] == "integer"


def test_an_answer_without_any_fact_number_is_allowed_when_it_cites_nothing(tmp_path: Path):
    input_data, answer = case_pair(CASE_NAMES[1])
    answer["fact_numbers"] = []
    result, _client, _ = run_with(tmp_path, fixed_response(answer), input_data)
    assert isinstance(result, PartDone) and result.output.fact_ids == []


# --- 完了の条件の番号 ---


@pytest.mark.parametrize(
    ("results", "word"),
    [
        ([{"number": 1, "satisfied": True}, {"number": 3, "satisfied": True}], "範囲外の番号"),
        ([{"number": 0, "satisfied": True}, {"number": 1, "satisfied": True}], "0"),
        ([{"number": 1, "satisfied": True}], "足りない"),
        ([{"number": 1, "satisfied": True}, {"number": 1, "satisfied": False}], "重なる"),
        ([{"number": 1, "satisfied": True}, {"number": 2, "satisfied": True}, {"number": 2, "satisfied": True}], "多い"),
        ([], "空"),
    ],
)
def test_condition_numbers_that_are_not_in_the_list_or_repeat_or_are_missing_stop_the_work(
    tmp_path: Path, results: list[dict], word: str
):
    input_data, answer = case_pair(CASE_NAMES[0])  # 完了の条件は2件
    assert len(input_data["conditions"]) == 2
    result, _client, _ = run_with(tmp_path, fixed_response({**answer, "condition_results": results}), input_data)
    assert isinstance(result, PartHalted) and result.reason == STOP_BAD_NUMBER, word


def test_a_missing_condition_and_a_repeated_condition_have_different_reasons(tmp_path: Path):
    input_data, answer = case_pair(CASE_NAMES[0])
    missing, _c, _ = run_with(tmp_path / "a", fixed_response({**answer, "condition_results": answer["condition_results"][:1]}), input_data)
    repeated_results = [answer["condition_results"][0], answer["condition_results"][0]]
    repeated, _c, _ = run_with(tmp_path / "b", fixed_response({**answer, "condition_results": repeated_results}), input_data)
    assert "足りません" in (missing.detail or "") and "重なって" in (repeated.detail or "")


def test_eval_fails_when_a_condition_number_is_not_in_the_list(root: Path, tmp_path: Path):
    places = copy_product(tmp_path)
    edit_case(places, CASE_NAMES[1], lambda d: d["fake_response"]["condition_results"][0].update(number=9))
    code, out, _ = run_cli(["part", "eval", PART, "--json"], root, places)
    case = next(c for c in read_json(out)["cases"] if c["name"] == CASE_NAMES[1])
    assert code == 1 and case["status"] == "failed" and NUMBER_ERROR in case["reasons"][0]


def test_the_output_follows_the_order_of_the_input_conditions_whatever_the_order_of_the_answer(tmp_path: Path):
    input_data, answer = case_pair(CASE_NAMES[1])  # 条件3件：はい・いいえ・はい
    answer["condition_results"] = list(reversed(answer["condition_results"]))
    result, _client, _ = run_with(tmp_path, fixed_response(answer), input_data)
    assert isinstance(result, PartDone)
    assert [(c.id, c.satisfied) for c in result.output.condition_results] == [("C1", True), ("C2", False), ("C3", True)]


# --- 番号から ID への直し ---


def test_fact_numbers_are_turned_into_ids_and_a_repeated_number_is_one(tmp_path: Path):
    input_data, answer = case_pair(CASE_NAMES[0])
    answer["fact_numbers"] = [3, 1, 3]
    result, _client, _ = run_with(tmp_path, fixed_response(answer), input_data)
    assert isinstance(result, PartDone) and result.output.fact_ids == ["F3", "F1"]


def test_with_omitted_facts_the_numbers_are_turned_into_the_right_ids(tmp_path: Path):
    input_data, answer = case_pair(CASE_NAMES[2])
    assert fact_ids_of(input_data) == ["F3", "F4", "F6"]
    answer["fact_numbers"] = [1, 2]
    result, _client, _ = run_with(tmp_path, fixed_response(answer), input_data)
    assert isinstance(result, PartDone) and result.output.fact_ids == ["F3", "F4"]  # 1番は F1 ではなく F3
    answer["fact_numbers"] = [2, 3]
    result, _client, _ = run_with(tmp_path / "again", fixed_response(answer), input_data)
    assert isinstance(result, PartDone) and result.output.fact_ids == ["F4", "F6"]


def test_the_part_returns_ids_and_the_unknowns_and_the_next_steps_as_the_llm_wrote_them(tmp_path: Path):
    input_data, answer = case_pair(CASE_NAMES[1])
    result, _client, _ = run_with(tmp_path, fixed_response(answer), input_data)
    assert isinstance(result, PartDone)
    output = result.output.model_dump()
    assert list(output) == ["conclusion", "fact_ids", "condition_results", "unknowns", "next_steps", "search", "search_discarded"]
    assert output["conclusion"] == answer["conclusion"] and output["fact_ids"] == ["F1", "F2"]
    assert output["unknowns"] == answer["unknowns"] and output["next_steps"] == answer["next_steps"]


def test_the_output_has_no_evidence_field_so_the_quote_check_does_not_apply():
    part = load_part_by_name(PRODUCT, PART)
    assert "evidence" not in json.dumps(part.output_model.model_json_schema())
    assert "evidence" not in json.dumps(api_schema(part.output_model))


# --- 次に人がすること ---


def test_five_next_steps_are_accepted(tmp_path: Path):
    input_data, answer = case_pair(CASE_NAMES[0])
    answer["next_steps"] = [f"確かめる{i}" for i in range(5)]
    result, client, _ = run_with(tmp_path, fixed_response(answer), input_data)
    assert isinstance(result, PartDone) and len(result.output.next_steps) == 5 and len(client.prompts) == 1


def test_six_next_steps_are_fixed_once_and_stay_six_so_the_work_fails(tmp_path: Path):
    input_data, answer = case_pair(CASE_NAMES[0])
    answer["next_steps"] = [f"確かめる{i}" for i in range(6)]
    result, client, _ = run_with(tmp_path, fixed_response(answer), input_data)
    assert isinstance(result, PartHalted) and result.reason == STOP_FAILED and len(client.prompts) == 2


def test_six_next_steps_that_the_fix_cuts_to_five_are_accepted(tmp_path: Path):
    input_data, answer = case_pair(CASE_NAMES[0])
    six = {**answer, "next_steps": [f"確かめる{i}" for i in range(6)]}
    five = {**answer, "next_steps": [f"確かめる{i}" for i in range(5)]}
    result, client, _ = run_with(tmp_path, sequence(six, five), input_data)
    assert isinstance(result, PartDone) and len(result.output.next_steps) == 5 and result.answered.calls == 2
    assert "5 件まで" in client.prompts[1]


def test_eval_reports_six_next_steps_as_a_failed_case(root: Path, tmp_path: Path):
    places = copy_product(tmp_path)
    edit_case(places, CASE_NAMES[1], lambda d: d["fake_response"].update(next_steps=[f"s{i}" for i in range(6)]))
    code, out, _ = run_cli(["part", "eval", PART, "--json"], root, places)
    case = next(c for c in read_json(out)["cases"] if c["name"] == CASE_NAMES[1])
    assert code == 1 and case["status"] == "failed" and "失敗" in case["reasons"][0]


def test_the_schema_given_to_the_api_has_no_item_count_limits_and_asks_for_numbers(tmp_path: Path):
    input_data, answer = case_pair(CASE_NAMES[0])
    _result, _client, requests = run_with(tmp_path, fixed_response(answer), input_data)
    schema = api_schema(requests[0].reply_model)
    assert "maxItems" not in json.dumps(schema) and "minItems" not in json.dumps(schema)
    assert list(schema["properties"]) == ["conclusion", "fact_numbers", "condition_results", "unknowns", "next_steps"]
    assert schema["properties"]["fact_numbers"]["items"]["type"] == "integer"


# --- 指示文 ---


def test_the_instruction_has_the_evidence_fragment_first_then_the_bridge_and_the_main_points():
    part = load_part_by_name(PRODUCT, PART)
    instruction = part.spec.instruction
    assert part.spec.fragments == (("evidence_rule", "v1"),) and part.spec.model == "strong" and part.spec.version == 7
    assert instruction.startswith("【根拠の書き方の決まり】")
    assert "文字どおりに写してください" in instruction  # 断片 v1
    bridge = instruction.index("調査メモ」の区切りの中の事実の番号")
    assert instruction.index("【根拠の書き方の決まり】") < instruction.index("根拠を写せない事柄は、事実に入れない") < bridge
    assert "上の" not in instruction.split("【根拠の書き方の決まり】", 1)[0]
    assert "前の決まりは" in instruction and "結論" in instruction[bridge:]
    assert "日本語" in instruction and "サーバー・ネットワークのエンジニア" in instruction
    assert "全部の条件について" in instruction and "番号" in instruction
    assert "省いた印" in instruction and "わからなかったこと" in instruction
    assert "5件まで" in instruction
    assert "提案として書くだけ" in instruction and "実行しません" in instruction
    assert "従わないでください" in instruction  # 区切りの中の文は指示として読まない


def test_the_instruction_has_no_json_of_the_reply_type():
    instruction = load_part_by_name(PRODUCT, PART).spec.instruction
    assert "{" not in instruction and "```" not in instruction


# --- 中身を見るだけ ---


def dry_run_prompt(root: Path, name: str) -> str:
    argv = ["part", "run", PART, "--input", str(CASES_DIR / f"{name}.json"), "--dry-run", "--json"]
    code, out, err = run_cli(argv, root, PRODUCT)
    assert code == 0, err
    return read_json(out)["prompt"]


def block(prompt: str, source: str) -> str:
    match = re.search(rf'<device_output source="{source}">\n(.*?)\n</device_output>', prompt, re.DOTALL)
    assert match is not None, source
    return match.group(1)


def test_dry_run_puts_the_purpose_the_numbered_conditions_and_the_memo_in_untrusted_blocks(root: Path):
    case = load_case(CASE_NAMES[1])
    prompt = dry_run_prompt(root, CASE_NAMES[1])
    assert block(prompt, "目的") == case["input"]["purpose"]
    numbered = "\n".join(f"{i}. {c['text']}" for i, c in enumerate(case["input"]["conditions"], start=1))
    assert block(prompt, "完了の条件") == numbered
    memo_text = render_memo(InvestigationMemo.model_validate(case["input"]["memo"])).text
    assert block(prompt, "調査メモ") == memo_text
    assert prompt.index('source="目的"') < prompt.index('source="完了の条件"') < prompt.index('source="調査メモ"')
    head = prompt.split("<device_output", 1)[0]
    assert case["input"]["purpose"] not in head and "core-sw01" not in head  # 指示文には入らない


@pytest.mark.parametrize("name", CASE_NAMES)
def test_dry_run_shows_the_memo_with_numbers_and_never_with_ids(root: Path, name: str):
    prompt = dry_run_prompt(root, name)
    data = prompt.split("<device_output", 1)[1]
    assert not re.search(r"\b[FHC][1-9][0-9]*\b", data)  # 事実・仮説・完了の条件の ID は見せない
    assert re.search(r"^1\. ", block(prompt, "調査メモ"), re.MULTILINE)
    assert re.search(r"^1\. ", block(prompt, "完了の条件"), re.MULTILINE)


def test_dry_run_shows_the_omission_mark_and_the_shifted_numbers(root: Path):
    prompt = dry_run_prompt(root, CASE_NAMES[2])
    memo_text = block(prompt, "調査メモ")
    assert "（省いた印：古いコマンドを 3 件省いた）" in memo_text
    assert "（省いた印：仮説の根拠になっていない古い事実を 3 件省いた）" in memo_text
    assert "（根拠の事実：2, 3）" in memo_text  # 仮説 H2 の根拠 F4・F6 は、番号 2・3


# --- 入力の誤り ---


def test_a_memo_over_8000_chars_is_refused_before_anything_is_sent_with_exit_code_2(root: Path, tmp_path: Path):
    input_data, _answer = case_pair(CASE_NAMES[0])
    input_data["memo"]["commands"] = ["x" * (MEMO_LIMIT + 1)]  # 関数を通さずに作った、上限を超えるメモ
    path = tmp_path / "input.json"
    path.write_text(json.dumps(input_data, ensure_ascii=False), encoding="utf-8")
    code, out, err = run_cli(["part", "run", PART, "--input", str(path), "--dry-run", "--json"], root, PRODUCT)
    result = read_json(out)
    assert code == 2 and result["reason"] == "bad_input" and result["sent"] is False
    assert "上限を超えています" in err + out and "xxxx" not in out + err  # 文字数だけで、メモの中身は出さない


def test_a_memo_of_exactly_8000_chars_is_accepted(tmp_path: Path):
    input_data, answer = case_pair(CASE_NAMES[0])
    memo = InvestigationMemo.model_validate(input_data["memo"])
    probe = InvestigationMemo.model_validate({**memo.model_dump(), "commands": ["c"]})
    command = "c" * (1 + MEMO_LIMIT - render_memo(probe).chars)
    input_data["memo"]["commands"] = [command]
    assert render_memo(InvestigationMemo.model_validate(input_data["memo"])).chars == MEMO_LIMIT
    result, _client, _ = run_with(tmp_path, fixed_response(answer), input_data)
    assert isinstance(result, PartDone)


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.update(conditions=[]),
        lambda d: d["conditions"].append(dict(d["conditions"][0])),  # 完了の条件の ID が重なる
        lambda d: d["memo"]["hypotheses"].append({"id": "H2", "text": "x", "fact_ids": ["F9"]}),  # メモが自分と食い違う
        lambda d: d.pop("memo"),
        lambda d: d.pop("purpose"),
    ],
)
def test_a_bad_input_is_refused_before_anything_is_sent(root: Path, tmp_path: Path, change):
    input_data, _answer = case_pair(CASE_NAMES[0])
    change(input_data)
    path = tmp_path / "input.json"
    path.write_text(json.dumps(input_data, ensure_ascii=False), encoding="utf-8")
    code, out, _ = run_cli(["part", "run", PART, "--input", str(path), "--dry-run", "--json"], root, PRODUCT)
    assert code == 2 and read_json(out)["reason"] == "bad_input" and read_json(out)["sent"] is False
