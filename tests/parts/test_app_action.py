"""製品の部品 app_action「アプリの操作」（REQ-96。ADR-0046）：操作の一覧（``parts/app_ops.py``）の型と確かめ、部品に渡す文、cases、番号の範囲、版の固定。

偽の LLM だけを使う（本物の LLM・外のネットワークには接続しない）。値はすべて架空（アドレスは 192.0.2.0/24・198.51.100.0/24）。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from commandpilot.llm.gateway import UserChoice
from commandpilot.llm.gateway.fake import FAKE_PROFILE_ID, FakeClient, fake_gateway, fixed_response
from commandpilot.llm.gateway.schema import api_schema
from commandpilot.parts import app_ops
from commandpilot.parts.app_ops import MAX_ACTIONS, OPS, AppAction
from commandpilot.parts.loader import load_part_by_name, run_part
from commandpilot.parts.lock import check_lock
from commandpilot.parts.runtime import STOP_BAD_NUMBER, STOP_FAILED, PartDone, PartHalted
from commandpilot.parts.spec import PRODUCT_PARTS_DIR, PartPlaces
from commandpilot.tasks.record import TaskRecord
from tests.flows.helpers import blocks_of
from tests.parts.app_action_wire import flat, wire
from tests.parts.helpers import read_json, run_cli

PART = "app_action"
PRODUCT = PartPlaces()
CASES_DIR = PRODUCT_PARTS_DIR / PART / "cases"
TASK_ID = "T20261205-090000-a1b2"
EXAMPLE_ADDRESS_PREFIXES = ("192.0.2.", "198.51.100.", "203.0.113.")

DEVICES = [
    {"number": 1, "name": "core-sw01", "folder": "東京/本社", "platform": "Cisco IOS", "host": "192.0.2.11"},
    {"number": 2, "name": "core-sw02", "folder": "東京/本社", "platform": "Cisco IOS", "host": "192.0.2.12"},
]
TABS = [{"number": 1, "device": "core-sw01", "log_state": "recording"}]


def input_of(request: str = "core-sw01 につないで", **more) -> dict:
    data = {"request": request, "connected": True, "current_tab": 1, "tabs": TABS, "devices": DEVICES, "devices_omitted": 0}
    data.update(more)
    return data


def reply(kind: str = "actions", actions=(), questions=(), text: str = "", reason: str = "") -> dict:
    return {"kind": kind, "actions": list(actions), "questions": list(questions), "investigate_text": text, "reason": reason}


def action(op: str, **values) -> dict:
    """LLM が返す操作1つ（版7：欄の名前と値の組の並び）。今までの書き方（欄=値）から作る。"""
    return wire(op, **values)


def run_with(tmp_path: Path, respond, input_data: dict):
    """部品を偽の LLM で1回動かす。(結果, 偽の接続)。"""
    part = load_part_by_name(PRODUCT, PART)
    client = FakeClient(respond)
    gateway = fake_gateway(tmp_path, client)
    task = TaskRecord(tmp_path / "data", TASK_ID)

    def send(request):
        return gateway.ask(request, profile_id=FAKE_PROFILE_ID, permission=UserChoice(FAKE_PROFILE_ID), task=task)

    return run_part(part, part.input_model.model_validate(input_data), send), client


# --- 部品の登録・cases・版 ---


def test_the_part_is_a_fast_model_part_without_fragments(tmp_path: Path):
    code, out, _ = run_cli(["part", "list", "--json"], tmp_path / "root", PRODUCT)
    parts = {p["name"]: p for p in read_json(out)["parts"]}
    assert code == 0 and parts[PART]["version"] == 7 and parts[PART]["model"] == "fast" and parts[PART]["fragments"] == {}


def test_the_version_is_pinned_in_versions_lock():
    assert check_lock(PRODUCT) == []
    assert '[parts.app_action."5"]' in (PRODUCT_PARTS_DIR / "versions.lock").read_text(encoding="utf-8")


def test_every_case_passes_with_the_fake_llm_and_the_intake_version_is_unchanged(tmp_path: Path):
    code, out, err = run_cli(["part", "eval", PART, "--json"], tmp_path / "root", PRODUCT)
    result = read_json(out)
    assert code == 0, err
    assert result["ok"] is True and result["llm"] == "fake" and result["lock_matches"] is True
    assert result["total"]["failed"] == 0 and result["total"]["passed"] == len(list(CASES_DIR.glob("*.json"))) >= 14
    intake = next(p for p in read_json(run_cli(["part", "list", "--json"], tmp_path / "root", PRODUCT)[1])["parts"] if p["name"] == "intake")
    assert intake["version"] == 8  # 今の依頼の整理の版は変えない（指示文のハッシュは versions.lock が見張る）


def test_the_cases_cover_every_operation_and_the_four_kinds():
    ops: set[str] = set()
    kinds: set[str] = set()
    for path in CASES_DIR.glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        kinds.add(data["fake_response"]["kind"])
        ops.update(item["op"] for item in data["fake_response"]["actions"])
    assert ops == set(OPS)  # 9つの操作（と1つの切り替え）が全部入っている
    assert kinds == {"actions", "ask", "investigate", "cannot"}


def test_the_cases_cover_the_hard_requests():
    names = " ".join(p.stem for p in CASES_DIR.glob("*.json"))
    for word in ("one_requested_many_candidates", "connect_many_requested", "connect_no_candidate", "ambiguous", "investigation", "connect_and_investigate",
                 "open_screen_disconnect", "the_default_port_setting_does_not_exist", "instruction_inside_a_device_name", "not_connected"):
        assert word in names, word


@pytest.mark.parametrize("path", sorted(CASES_DIR.glob("*.json")), ids=lambda p: p.stem)
def test_the_cases_use_only_example_addresses(path: Path):
    for address in re.findall(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", path.read_text(encoding="utf-8")):
        assert address.startswith(EXAMPLE_ADDRESS_PREFIXES), address


# --- 操作の一覧の型 ---


def test_the_operation_table_has_the_nine_operations_with_their_categories():
    assert set(OPS) == {"switch_tab", "filter_devices", "log_pause", "log_resume", "log_switch", "log_show", "log_open_folder", "connect", "reconnect", "open_again",
                        "register_devices", "undo_registration",  # REQ-97：区分 C の2つを足した
                        "edit_device", "duplicate_device", "move_devices", "delete_devices", "add_folder", "rename_folder", "move_folder", "delete_folder",  # REQ-98：区分 C の8つを足した
                        "add_command", "edit_command", "set_display", "set_connect_defaults", "set_log_defaults", "open_screen", "usage_question"}  # REQ-99：区分 C の5つ・D・A を足した
    assert {name for name, spec in OPS.items() if spec.category == app_ops.CATEGORY_A} == {
        "switch_tab", "filter_devices", "log_pause", "log_resume", "log_switch", "log_show", "log_open_folder", "usage_question"}
    assert {name for name, spec in OPS.items() if spec.category == app_ops.CATEGORY_B} == {"connect", "reconnect", "open_again"}
    assert {name for name, spec in OPS.items() if spec.category == app_ops.CATEGORY_C} == {
        "register_devices", "undo_registration", "edit_device", "duplicate_device", "move_devices", "delete_devices", "add_folder", "rename_folder", "move_folder", "delete_folder",
        "add_command", "edit_command", "set_display", "set_connect_defaults", "set_log_defaults"}
    assert {name for name, spec in OPS.items() if spec.category == app_ops.CATEGORY_D} == {"open_screen"}
    assert MAX_ACTIONS == 5


def test_the_type_of_the_operation_name_is_the_table_so_a_new_row_is_all_that_is_added():
    names = api_schema(AppAction)["properties"]["op"]["enum"]
    assert set(names) == set(OPS)


def test_every_operation_has_a_line_for_the_conversation():
    for name in OPS:
        assert app_ops.line_of(name, device="core-sw01", query="ap", file="a.log")


@pytest.mark.parametrize("bad", [
    {"op": "disconnect"},                                     # 一覧に無い操作
    {"op": "switch_tab"},                                     # 必要な値が無い
    {"op": "switch_tab", "tab": "1"},                         # 型の違う値（文字の番号）
    {"op": "switch_tab", "tab": True},                        # 型の違う値（真偽値）
    {"op": "switch_tab", "tab": 0},                           # 番号は1から
    {"op": "switch_tab", "tab": 1, "query": "ap"},            # その操作に要らない欄
    {"op": "switch_tab", "tab": 1, "unknown": 1},             # 知らない欄
    {"op": "filter_devices", "query": "   "},                 # 空の言葉
    {"op": "filter_devices", "query": "a" * 101},             # 長すぎる言葉
    {"op": "log_switch", "name": "a\nb"},                     # 制御文字
    {"op": "connect", "devices": [1]},                        # 台数（count）が無い
    {"op": "connect", "devices": ["1"], "count": "one"},      # 型の違う番号
    {"op": "connect", "devices": [0], "count": "one"},        # 番号は1から
    {"op": "connect", "devices": [1], "count": "all"},        # one・many 以外
    {"op": "reconnect"},                                      # 必要な値が無い
])
def test_an_action_outside_the_table_or_with_wrong_values_is_not_accepted(bad: dict):
    with pytest.raises(ValidationError):
        AppAction.model_validate(bad)


@pytest.mark.parametrize("good", [
    {"op": "switch_tab", "tab": 2},
    {"op": "filter_devices", "query": "ap"},
    {"op": "log_pause"},
    {"op": "log_resume", "tab": 1},
    {"op": "log_switch"},
    {"op": "log_switch", "tab": 1, "name": "after_change", "directory": "/tmp/cp-logs"},
    {"op": "log_show", "tab": 1},
    {"op": "log_open_folder", "tab": 1},
    {"op": "connect", "devices": [], "count": "one"},
    {"op": "connect", "devices": [1, 2], "count": "many"},
    {"op": "reconnect", "tab": 1},
    {"op": "open_again", "tab": 1},
])
def test_every_operation_in_the_table_is_accepted_with_its_values(good: dict):
    assert AppAction.model_validate(good).op == good["op"]


def test_the_api_type_has_no_array_length_limit_and_lists_every_field():
    reply_model = load_part_by_name(PRODUCT, PART).run.__globals__["AppActionReply"]  # 部品が LLM に求める答えの型
    schema = api_schema(reply_model)
    assert "maxItems" not in json.dumps(schema)  # 件数の上限は、型の定義には書かない（API が受け付けないため）。受け取った後の確かめで見る
    assert set(schema["required"]) == {"kind", "actions", "questions", "investigate_text", "reason"}


# --- 部品に渡す文 ---


def test_the_part_sends_the_request_the_operations_the_tabs_and_the_devices_but_no_credentials(tmp_path: Path):
    result, client = run_with(tmp_path, fixed_response(reply(actions=[action("connect", devices=[1], count="one")])), input_of())
    assert isinstance(result, PartDone) and result.output.kind == "actions"
    sources = blocks_of(client.prompts[0])
    assert set(sources) == {"依頼の文", "操作の一覧", "タブの一覧", "機器の一覧"}
    assert sources["依頼の文"] == "core-sw01 につないで"
    assert "1. core-sw01（東京/本社・Cisco IOS・192.0.2.11）" in sources["機器の一覧"]
    assert "1. core-sw01（ログ：記録中）" in sources["タブの一覧"]
    assert "このタブは接続：している" in sources["タブの一覧"]
    for name in OPS:
        assert name in sources["操作の一覧"]
    for word in ("username", "ユーザー名", "password", "パスワード", "jump", "踏み台", "port", "ポート"):
        assert word not in sources["機器の一覧"] and word not in sources["タブの一覧"], word


def test_the_input_type_has_no_field_for_the_username_the_credentials_the_port_or_the_jump_hosts():
    part = load_part_by_name(PRODUCT, PART)
    fields = set(part.input_model.model_fields)
    assert fields == {"request", "connected", "current_tab", "tabs", "devices", "devices_omitted", "folders", "folders_omitted", "user_answers", "can_ask"}  # 版5（REQ-98）：フォルダの一覧を足した
    device_fields = set(type(part.input_model.model_validate(input_of()).devices[0]).model_fields)
    assert device_fields == {"number", "name", "folder", "platform", "host"}


def test_the_device_list_block_is_left_out_when_there_is_no_device_and_the_omitted_count_is_told(tmp_path: Path):
    _result, client = run_with(tmp_path, fixed_response(reply("investigate")), input_of(devices=[], tabs=[], current_tab=None))
    assert set(blocks_of(client.prompts[0])) == {"依頼の文", "操作の一覧", "タブの一覧"}
    _result, client = run_with(tmp_path, fixed_response(reply("investigate")), input_of(devices_omitted=37))
    assert "ほかに 37 台" in blocks_of(client.prompts[0])["機器の一覧"]


def test_the_masking_applies_to_the_request_and_to_each_device_value(tmp_path: Path):
    secret = "enable secret 5 $1$abcd$fakehashfakehashfake"
    devices = [{**DEVICES[0], "name": f"core-sw01 {secret}"}]
    _result, client = run_with(tmp_path, fixed_response(reply("investigate")), input_of(request=f"つないで {secret}", devices=devices))
    assert "$1$abcd$fakehashfakehashfake" not in client.prompts[0]


def test_the_answers_to_the_question_are_passed_as_their_own_block(tmp_path: Path):
    answers = [{"question": "どの機器につなぎますか", "answer": "core-sw02", "other": False}]
    _result, client = run_with(tmp_path, fixed_response(reply(actions=[action("connect", devices=[2], count="one")])), input_of("つないで", user_answers=answers))
    assert "core-sw02" in blocks_of(client.prompts[0])["利用者の答え"]


# --- 答えの確かめ ---


def test_the_operations_come_back_in_order_and_the_investigation_text_is_one_line(tmp_path: Path):
    answer = reply(actions=[action("connect", devices=[1], count="one"), action("log_pause", tab=1)], text="  ログの\n残り容量を\t調べてください ")
    result, _client = run_with(tmp_path, fixed_response(answer), input_of())
    assert isinstance(result, PartDone)
    assert [a.op for a in result.output.actions] == ["connect", "log_pause"]
    assert result.output.investigate_text == "ログの 残り容量を 調べてください"


def test_a_tab_number_or_a_device_number_outside_the_list_stops_the_part(tmp_path: Path):
    for bad in (action("switch_tab", tab=2), action("connect", devices=[3], count="one")):
        result, _client = run_with(tmp_path, fixed_response(reply(actions=[bad])), input_of())
        assert isinstance(result, PartHalted) and result.reason == STOP_BAD_NUMBER


def test_more_than_five_operations_are_refused_after_one_repair(tmp_path: Path):
    six = reply(actions=[action("log_pause")] * (MAX_ACTIONS + 1))
    result, client = run_with(tmp_path, fixed_response(six), input_of())
    assert isinstance(result, PartHalted) and result.reason == STOP_FAILED
    assert len(client.prompts) == 2  # 1回だけ直させた


@pytest.mark.parametrize("answer", [
    reply("actions"),                                                                  # 操作が無い
    reply(actions=[action("log_pause")], reason="理由"),                                # 操作と理由は同時に返せない
    reply("ask"),                                                                      # 聞くことが無い
    reply("cannot"),                                                                   # 理由が無い
    reply("cannot", text="調べてください", reason="x"),                                 # できないのに調査の文がある
    reply("cannot", actions=[action("log_pause")], reason="x"),                        # できないのに操作がある
])
def test_an_answer_that_mixes_the_kinds_does_not_fit_the_type(tmp_path: Path, answer: dict):
    result, _client = run_with(tmp_path, fixed_response(answer), input_of())
    assert isinstance(result, PartHalted) and result.reason == STOP_FAILED


def test_an_investigation_with_an_unneeded_text_is_taken_without_asking_again(tmp_path: Path):
    """Haiku は、調査の答えに使わない文を付けて返す（実験室 EXP-0055）。直させずに受け取り、文は捨てる。"""
    result, _client = run_with(tmp_path, fixed_response(reply("investigate", text="調べてください")), input_of())
    assert isinstance(result, PartDone) and result.output.kind == "investigate" and result.output.investigate_text == ""
    assert result.answered.calls == 1


def test_an_answer_that_cannot_ask_any_more_becomes_cannot_and_unusable_questions_too(tmp_path: Path):
    question = {"text": "どの機器につなぎますか", "choices": ["core-sw01", "core-sw02"], "recommended": None}
    result, _client = run_with(tmp_path, fixed_response(reply("ask", questions=[question])), input_of(can_ask=False))
    assert isinstance(result, PartDone) and result.output.kind == "cannot" and result.output.reason
    bad = {"text": "", "choices": ["a", "b"], "recommended": None}
    result, _client = run_with(tmp_path, fixed_response(reply("ask", questions=[bad])), input_of())
    assert isinstance(result, PartDone) and result.output.kind == "cannot"
    result, _client = run_with(tmp_path, fixed_response(reply("ask", questions=[question])), input_of())
    assert isinstance(result, PartDone) and result.output.kind == "ask" and result.output.questions[0].choices == ["core-sw01", "core-sw02"]


def test_the_part_calls_the_llm_once(tmp_path: Path):
    _result, client = run_with(tmp_path, fixed_response(reply("investigate")), input_of("ログの残り容量を調べて"))
    assert len(client.prompts) == 1


# --- REQ-98：フォルダの一覧・機器一覧の編集の操作 ---

FOLDERS = [{"number": 1, "path": "大阪"}, {"number": 2, "path": "東京"}, {"number": 3, "path": "東京/本社"}]


def test_the_folder_list_is_its_own_block_with_numbers_and_paths_only(tmp_path: Path):
    _result, client = run_with(tmp_path, fixed_response(reply("investigate")), input_of("旧拠点フォルダを消して", folders=FOLDERS))
    sources = blocks_of(client.prompts[0])
    assert set(sources) == {"依頼の文", "操作の一覧", "タブの一覧", "機器の一覧", "フォルダの一覧"}
    assert "1. 大阪" in sources["フォルダの一覧"] and "3. 東京/本社" in sources["フォルダの一覧"]
    for name in ("edit_device", "duplicate_device", "move_devices", "delete_devices", "add_folder", "rename_folder", "move_folder", "delete_folder"):
        assert name in sources["操作の一覧"]
    for word in ("パスワード", "password", "username", "メモ"):
        assert word not in sources["フォルダの一覧"]


def test_the_folder_block_is_left_out_when_there_is_no_folder_and_the_omitted_count_is_told(tmp_path: Path):
    _result, client = run_with(tmp_path, fixed_response(reply("investigate")), input_of())
    assert "フォルダの一覧" not in blocks_of(client.prompts[0])
    _result, client = run_with(tmp_path, fixed_response(reply("investigate")), input_of(folders=FOLDERS, folders_omitted=12))
    assert "ほかに 12" in blocks_of(client.prompts[0])["フォルダの一覧"]


def test_the_masking_applies_to_each_folder_path(tmp_path: Path):
    secret = "enable secret 5 $1$abcd$fakehashfakehashfake"
    _result, client = run_with(tmp_path, fixed_response(reply("investigate")), input_of(folders=[{"number": 1, "path": f"東京 {secret}"}]))
    assert "$1$abcd$fakehashfakehashfake" not in client.prompts[0]


@pytest.mark.parametrize("bad", [
    action("delete_folder", folder=4),
    action("move_folder", folder=1, to_folder=9),
    action("add_folder", new_name="予備", folder=4),
    action("move_devices", devices=[1], count="one", folder=4),
])
def test_a_folder_number_outside_the_list_stops_the_part(tmp_path: Path, bad: dict):
    result, _client = run_with(tmp_path, fixed_response(reply(actions=[bad])), input_of(folders=FOLDERS))
    assert isinstance(result, PartHalted) and result.reason == STOP_BAD_NUMBER


def test_a_folder_number_with_no_folder_list_stops_the_part_but_a_folder_name_does_not(tmp_path: Path):
    result, _client = run_with(tmp_path, fixed_response(reply(actions=[action("delete_folder", folder=1)])), input_of())
    assert isinstance(result, PartHalted) and result.reason == STOP_BAD_NUMBER
    result, _client = run_with(tmp_path, fixed_response(reply(actions=[action("delete_folder", folder_name="旧拠点")])), input_of())
    assert isinstance(result, PartDone) and result.output.actions[0].folder_name == "旧拠点"


def test_the_new_operations_come_back_through_the_part_with_their_values(tmp_path: Path):
    answer = reply(actions=[action("edit_device", devices=[1], count="one", host="192.0.2.21")])
    result, _client = run_with(tmp_path, fixed_response(answer), input_of("core-sw01 のホストを 192.0.2.21 に変えて", folders=FOLDERS))
    assert isinstance(result, PartDone) and result.output.actions[0].op == "edit_device" and result.output.actions[0].host == "192.0.2.21"
    # 編集なのに新しい値が無い答えは、型に合わない（1回直させた後、失敗）
    empty = reply(actions=[action("edit_device", devices=[1], count="one")])
    result, client = run_with(tmp_path, fixed_response(empty), input_of("core-sw01 を変えて", folders=FOLDERS))
    assert isinstance(result, PartHalted) and result.reason == STOP_FAILED and len(client.prompts) == 2


def test_every_new_operation_has_a_case_and_the_folder_cases_carry_a_folder_list():
    seen: dict[str, dict] = {}
    for path in CASES_DIR.glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        for item in data["fake_response"]["actions"]:
            seen.setdefault(item["op"], data)
    for name in ("edit_device", "duplicate_device", "move_devices", "delete_devices", "add_folder", "rename_folder", "move_folder", "delete_folder", "undo_registration"):
        assert name in seen, name
    for name in ("add_folder", "rename_folder", "move_folder", "delete_folder"):
        assert seen[name]["input"].get("folders"), name
    for path in CASES_DIR.glob("*.json"):  # 範囲外の番号を選ぶ case は無い（cases は偽の LLM でも全部通る）
        data = json.loads(path.read_text(encoding="utf-8"))
        folders = len(data["input"].get("folders", []))
        for item in map(flat, data["fake_response"]["actions"]):
            for field in ("folder", "to_folder"):
                if item.get(field) is not None:
                    assert 1 <= item[field] <= folders, path.stem


def test_the_cases_keep_the_investigation_requests_that_look_like_edits_as_investigations():
    for stem in ("interface", "vlan", "user_on_a_device", "moving_a_file"):
        matches = [p for p in CASES_DIR.glob("*.json") if stem in p.stem]
        assert matches, stem
        for path in matches:
            assert json.loads(path.read_text(encoding="utf-8"))["fake_response"]["kind"] == "investigate", path.stem
