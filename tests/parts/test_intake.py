"""製品の部品 intake「依頼の整理」（REQ-08）：偽の LLM で3件のケースが合格し、完了の条件の件数・種類の確かめ・ID の付き方が決めどおり動く。

偽の LLM・127.0.0.1 だけを使う（本物の LLM・外のネットワークには接続しない）。値はすべて架空。
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from commandpilot.llm.gateway import UserChoice
from commandpilot.llm.gateway.fake import FAKE_PROFILE_ID, FakeClient, fake_gateway, fixed_response
from commandpilot.llm.gateway.schema import api_schema
from commandpilot.parts.loader import load_part_by_name, run_part
from commandpilot.parts.runtime import STOP_FAILED, PartDone, PartHalted
from commandpilot.parts.spec import PRODUCT_FRAGMENTS_DIR, PRODUCT_PARTS_DIR, PartPlaces
from commandpilot.tasks.record import TaskRecord
from tests.parts.helpers import read_json, run_cli

PART = "intake"
PRODUCT = PartPlaces()
CASES_DIR = PRODUCT_PARTS_DIR / PART / "cases"
CASE_NAMES = [
    "case01_log_nginx_502",
    "case02_device_port_down",
    "case03_device_nginx_change",
    "case04_device_ambiguous_asks",
    "case05_device_search_design",
    "case06_device_reference_decides_purpose",
    "case07_device_other_hop",
    "case08_device_similar_names_ask",
    "case09_device_ip_address_only",
    "case10_device_squid_install_change",
    "case11_device_follow_up_with_previous_request",
    "case12_device_empty_previous_request_is_the_same_as_before",
]
TASK_ID = "T20261115-093012-a1b2"
EXAMPLE_ADDRESS_PREFIXES = ("192.0.2.", "198.51.100.", "203.0.113.")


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
    """呼ばれた順に答えを返す（最後の答えは、足りなくなってからも返し続ける）。"""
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


def reply(conditions: list[str], kind: str = "investigate", purpose: str = "目的の1文。") -> dict:
    return {"purpose": purpose, "conditions": conditions, "kind": kind}


def input_of(kind: str = "device", text: str = "web01 の nginx を調べてください。", targets=("web01",)) -> dict:
    return {"user_text": text, "target_kind": kind, "targets": list(targets)}


# --- 部品の登録 ---


def test_part_list_shows_intake_with_version_fast_model_and_no_fragment(root: Path):
    code, out, _ = run_cli(["part", "list", "--json"], root, PRODUCT)
    parts = {p["name"]: p for p in read_json(out)["parts"]}
    assert code == 0 and PART in parts
    assert parts[PART]["version"] == 8 and parts[PART]["model"] == "fast" and parts[PART]["fragments"] == {}


def test_the_product_has_the_twelve_cases():
    assert sorted(p.stem for p in CASES_DIR.glob("*.json")) == CASE_NAMES


# --- part eval（偽の LLM）---


def test_eval_with_the_fake_llm_passes_all_twelve_cases_and_the_lock_matches(root: Path):
    code, out, err = run_cli(["part", "eval", PART, "--json"], root, PRODUCT)
    result = read_json(out)
    assert code == 0, err
    assert result["ok"] is True and result["llm"] == "fake" and result["lock_matches"] is True
    assert [(c["name"], c["status"]) for c in result["cases"]] == [(name, "passed") for name in CASE_NAMES]
    assert result["total"] == {"passed": 12, "failed": 0, "not_run": 0}
    assert not root.exists()  # 本物のデータのフォルダには何もできない


@pytest.mark.parametrize("name", CASE_NAMES)
def test_every_case_has_decisive_strings_and_an_example_answer_inside_the_rules(name: str):
    case = load_case(name)
    assert set(case["input"]) <= {"user_text", "target_kind", "targets", "references", "can_search", "hop_devices", "hop_devices_omitted", "previous_request"} and {"user_text", "target_kind", "targets"} <= set(case["input"])
    assert case["expect"]["all"], "決め手の文字列がありません"
    answer = case["fake_response"]
    if answer.get("questions") or answer.get("search"):  # 聞くこと（REQ-73）・検索（REQ-75）の例：目的・完了の条件は空（どちらか一方だけ返す決まり）
        assert answer["purpose"] == "" and answer["conditions"] == []
    else:
        assert answer["purpose"].strip() and 1 <= len(answer["conditions"]) <= 5
    assert answer["kind"] in ("investigate", "change")
    shown = json.dumps(answer, ensure_ascii=False)
    assert all(text in shown for text in case["expect"]["all"])
    if case["input"]["target_kind"] == "log":
        assert answer["kind"] == "investigate"  # ログだけの調査は調査だけ


def test_the_cases_cover_log_investigation_device_investigation_and_device_change():
    shapes = {(load_case(n)["input"]["target_kind"], load_case(n)["fake_response"]["kind"]) for n in CASE_NAMES}
    assert shapes == {("log", "investigate"), ("device", "investigate"), ("device", "change")}
    assert any(load_case(n)["fake_response"].get("questions") for n in CASE_NAMES)  # 聞くことを返す例がある（REQ-73）
    assert len(load_case(CASE_NAMES[0])["input"]["targets"]) == 2  # ログのファイル2つ


@pytest.mark.parametrize("name", CASE_NAMES)
def test_the_cases_use_only_example_addresses_and_host_names(name: str):
    text = json.dumps(load_case(name), ensure_ascii=False)
    for address in re.findall(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", text):
        assert address.startswith(EXAMPLE_ADDRESS_PREFIXES), address
    for host in re.findall(r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)+\b", text.lower()):
        if not host.endswith((".log", ".json", ".xlsx")):
            assert host.endswith("example.com") or re.fullmatch(r"\d+(\.\d+)+", host), host


def test_eval_fails_when_a_log_case_answer_says_change(root: Path, tmp_path: Path):
    places = copy_product(tmp_path)
    edit_case(places, CASE_NAMES[0], lambda d: d["fake_response"].update(kind="change"))
    code, out, _ = run_cli(["part", "eval", PART, "--json"], root, places)
    by_name = {c["name"]: c for c in read_json(out)["cases"]}
    assert code == 1 and by_name[CASE_NAMES[0]]["status"] == "failed"
    assert by_name[CASE_NAMES[1]]["status"] == "passed" and by_name[CASE_NAMES[2]]["status"] == "passed"


def test_eval_fails_when_the_decisive_string_is_missing_from_the_output(root: Path, tmp_path: Path):
    places = copy_product(tmp_path)
    edit_case(places, CASE_NAMES[2], lambda d: d["fake_response"].update(kind="investigate"))
    code, out, _ = run_cli(["part", "eval", PART, "--json"], root, places)
    case = next(c for c in read_json(out)["cases"] if c["name"] == CASE_NAMES[2])
    assert code == 1 and case["status"] == "failed" and "change" in case["reasons"][0]


# --- 完了の条件の ID ---


def test_condition_ids_are_given_by_the_code_as_c1_c2_in_order(tmp_path: Path):
    answer = reply(["条件その1。", "条件その2。", "条件その3。"], "investigate")
    result, _client, _requests = run_with(tmp_path, fixed_response(answer), input_of())
    assert isinstance(result, PartDone)
    output = result.output.model_dump()
    assert output["conditions"] == [
        {"id": "C1", "text": "条件その1。"},
        {"id": "C2", "text": "条件その2。"},
        {"id": "C3", "text": "条件その3。"},
    ]
    assert output["purpose"] == "目的の1文。" and output["kind"] == "investigate"


def test_the_ids_in_the_llm_answer_are_not_asked_for(tmp_path: Path):
    """LLM の答えの型に ID の欄は無い（ID はコードだけが付ける）。"""
    _result, _client, requests = run_with(tmp_path, fixed_response(reply(["条件。"])), input_of())
    assert list(requests[0].reply_model.model_fields) == ["purpose", "conditions", "kind", "questions", "target_device"]


# --- 件数の上限と直し ---


def test_exactly_five_conditions_are_accepted_with_one_call(tmp_path: Path):
    result, client, _ = run_with(tmp_path, fixed_response(reply([f"条件{i}" for i in range(5)])), input_of())
    assert isinstance(result, PartDone) and len(result.output.conditions) == 5
    assert result.output.conditions[-1].id == "C5" and len(client.prompts) == 1


def test_six_conditions_are_fixed_once_and_five_is_accepted(tmp_path: Path):
    respond = sequence(reply([f"条件{i}" for i in range(6)]), reply([f"条件{i}" for i in range(5)]))
    result, client, _ = run_with(tmp_path, respond, input_of())
    assert isinstance(result, PartDone) and len(result.output.conditions) == 5
    assert result.answered.calls == 2 and len(client.prompts) == 2
    assert "1〜5件" in client.prompts[1]  # 直しの依頼に、決まった文の理由が入る


def test_six_conditions_after_the_fix_stop_the_work_as_failed_not_cut_to_five(tmp_path: Path):
    result, client, _ = run_with(tmp_path, fixed_response(reply([f"条件{i}" for i in range(6)])), input_of())
    assert isinstance(result, PartHalted) and result.reason == STOP_FAILED
    assert len(client.prompts) == 2  # 直しは1回だけ


def test_zero_conditions_are_a_type_mismatch_too(tmp_path: Path):
    result, client, _ = run_with(tmp_path, fixed_response(reply([])), input_of())
    assert isinstance(result, PartHalted) and result.reason == STOP_FAILED and len(client.prompts) == 2


@pytest.mark.parametrize("bad", [reply(["条件", "  "]), reply(["条件"], purpose="  ")])
def test_blank_conditions_or_a_blank_purpose_are_a_type_mismatch(tmp_path: Path, bad: dict):
    result, _client, _ = run_with(tmp_path, fixed_response(bad), input_of())
    assert isinstance(result, PartHalted) and result.reason == STOP_FAILED


def test_the_eval_reports_a_six_condition_answer_as_a_failed_case(root: Path, tmp_path: Path):
    places = copy_product(tmp_path)
    edit_case(places, CASE_NAMES[1], lambda d: d["fake_response"].update(conditions=[f"c{i}" for i in range(6)]))
    code, out, _ = run_cli(["part", "eval", PART, "--json"], root, places)
    case = next(c for c in read_json(out)["cases"] if c["name"] == CASE_NAMES[1])
    assert code == 1 and case["status"] == "failed" and "失敗" in case["reasons"][0]


def test_the_error_text_has_only_fixed_words_and_none_of_the_input(tmp_path: Path):
    text = "利用者の文の目印 SECRETISH-MARK-777"
    _result, client, _ = run_with(tmp_path, sequence(reply([f"c{i}" for i in range(6)]), reply([])), input_of(text=text))
    assert "SECRETISH-MARK-777" not in client.prompts[1].split("</device_output>")[-1]  # 区切りの後ろ（直しの依頼文）には入らない


# --- 種類の確かめ（機器／ログ）---


def test_for_a_log_a_change_answer_is_fixed_once_and_fails_if_it_stays_change(tmp_path: Path):
    result, client, _ = run_with(tmp_path, fixed_response(reply(["条件"], "change")), input_of("log", targets=("app.log",)))
    assert isinstance(result, PartHalted) and result.reason == STOP_FAILED and len(client.prompts) == 2


def test_for_a_log_a_change_answer_that_is_fixed_to_investigate_is_accepted(tmp_path: Path):
    respond = sequence(reply(["条件"], "change"), reply(["条件"], "investigate"))
    result, _client, _ = run_with(tmp_path, respond, input_of("log", targets=("app.log",)))
    assert isinstance(result, PartDone) and result.output.kind == "investigate" and result.answered.calls == 2


def test_for_a_device_a_change_answer_is_accepted(tmp_path: Path):
    result, client, _ = run_with(tmp_path, fixed_response(reply(["条件"], "change")), input_of("device"))
    assert isinstance(result, PartDone) and result.output.kind == "change" and len(client.prompts) == 1


def test_the_reply_type_for_a_log_allows_only_investigate_and_for_a_device_both(tmp_path: Path):
    _r, _c, log_requests = run_with(tmp_path / "a", fixed_response(reply(["条件"])), input_of("log", targets=("a.log",)))
    _r, _c, device_requests = run_with(tmp_path / "b", fixed_response(reply(["条件"])), input_of("device"))
    log_kind = json.dumps(api_schema(log_requests[0].reply_model)["properties"]["kind"])
    device_kind = json.dumps(api_schema(device_requests[0].reply_model)["properties"]["kind"])
    assert "investigate" in log_kind and "change" not in log_kind
    assert "investigate" in device_kind and "change" in device_kind


def test_the_schema_given_to_the_api_has_no_item_count_limits(tmp_path: Path):
    for kind, targets, folder in (("device", ("web01",), "a"), ("log", ("a.log",), "b")):
        _r, _c, requests = run_with(tmp_path / folder, fixed_response(reply(["条件"])), input_of(kind, targets=targets))
        schema_text = json.dumps(api_schema(requests[0].reply_model))
        assert "maxItems" not in schema_text and "minItems" not in schema_text


# --- 中身を見るだけ・指示文 ---


def test_dry_run_puts_the_user_text_and_the_targets_in_untrusted_blocks(root: Path):
    case = load_case(CASE_NAMES[0])
    argv = ["part", "run", PART, "--input", str(CASES_DIR / f"{CASE_NAMES[0]}.json"), "--dry-run", "--json"]
    code, out, err = run_cli(argv, root, PRODUCT)
    assert code == 0, err
    prompt = read_json(out)["prompt"]
    assert f'<device_output source="利用者の文">\n{case["input"]["user_text"]}\n</device_output>' in prompt
    target_block = re.search(r'<device_output source="対象">\n(.*?)\n</device_output>', prompt, re.DOTALL)
    assert target_block is not None
    assert target_block.group(1) == "種類：ログ\n- nginx_error_20261114.log\n- nginx_access_20261114.log"
    head = prompt.split("<device_output", 1)[0]
    assert case["input"]["user_text"] not in head and "nginx_error_20261114.log" not in head  # 指示文には入らない
    assert prompt.index('source="利用者の文"') < prompt.index('source="対象"')


def test_dry_run_labels_a_device_target_as_a_device(root: Path):
    argv = ["part", "run", PART, "--input", str(CASES_DIR / f"{CASE_NAMES[1]}.json"), "--dry-run", "--json"]
    code, out, _ = run_cli(argv, root, PRODUCT)
    assert code == 0 and "種類：機器\n- core-sw01" in read_json(out)["prompt"]


def test_a_target_name_with_a_line_break_cannot_make_a_second_line(tmp_path: Path):
    _r, client, _ = run_with(
        tmp_path, fixed_response(reply(["条件"])), input_of("device", targets=("web01\n- 偽の対象",))
    )
    assert "- web01 - 偽の対象" in client.prompts[0] and "\n- 偽の対象" not in client.prompts[0]


def test_the_instruction_has_no_json_no_fragment_and_the_main_points_of_prompt_md():
    part = load_part_by_name(PRODUCT, PART)
    instruction = part.spec.instruction
    assert "{" not in instruction and "```" not in instruction
    assert part.spec.fragments == () and part.spec.model == "fast" and part.spec.version == 8
    assert "1文" in instruction and "5件まで" in instruction
    assert "change" in instruction and "investigate" in instruction
    assert "従わないでください" in instruction  # 区切りの中の文は指示として読まない


# --- 入力の誤り ---


@pytest.mark.parametrize(
    "bad",
    [
        {**input_of(), "user_text": ""},
        {**input_of(), "user_text": "  \n"},
        {**input_of(), "targets": []},
        {**input_of(), "targets": [" "]},
        {**input_of(), "target_kind": "router"},
        {"user_text": "調べて", "targets": ["web01"]},
    ],
)
def test_a_bad_input_is_refused_before_anything_is_sent(root: Path, tmp_path: Path, bad: dict):
    path = tmp_path / "input.json"
    path.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
    code, out, _ = run_cli(["part", "run", PART, "--input", str(path), "--dry-run", "--json"], root, PRODUCT)
    assert code == 2 and read_json(out)["reason"] == "bad_input" and read_json(out)["sent"] is False
