"""部品 app_action 版7（REQ-104）：LLM に求める答えの型を小さくした。操作1つは、``{"op": 名前, "values": [{"key": 欄の名前, "value": 文字}, …]}``。

- 版6と同じ結果になること：版6のままのコードで 68 件の case を流した出力（``tests/fixtures/app_action_v6/outputs.json``）と、版7の出力が全件同じ
- 断ること：欄の名前が一覧に無い・その操作が持てない欄・数の欄に数でない文字・番号の並びに数でない文字・値が文字でない・同じ欄が2回・決まった言葉の欄に知らない言葉・古い平らな形
  （答えの型の確かめと、部品を通して1回直させた後の失敗の両方）
- 受けること：空の文字の番号の並び・空白入りの番号の並び・待つ秒数の小数
- 欄の名前の一覧と欄の種類の分け方が、操作の型（``AppAction``）の欄と合っていること

偽の LLM だけを使う。値はすべて架空（アドレスは 192.0.2.0/24）。
"""

from __future__ import annotations

import json
import types
from pathlib import Path
from typing import Annotated, Any, Literal, Union, get_args, get_origin

import pytest
from pydantic import ValidationError

from commandpilot.llm.gateway.fake import fixed_response
from commandpilot.llm.gateway.schema import api_schema, check_reply
from commandpilot.parts import app_ops
from commandpilot.parts.app_ops import (
    FIELD_NAMES,
    INTEGER_FIELDS,
    NUMBER_FIELDS,
    NUMBER_LIST_FIELDS,
    OPS,
    AppAction,
    ReplyAction,
    read_value,
)
from commandpilot.parts.loader import load_part_by_name
from commandpilot.parts.runtime import STOP_BAD_NUMBER, STOP_FAILED, PartDone, PartHalted
from commandpilot.parts.spec import PRODUCT_PARTS_DIR
from tests.parts.test_app_action import CASES_DIR, PART, PRODUCT, input_of, reply, run_with

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "app_action_v6"
V6_OUTPUTS = json.loads((FIXTURES / "outputs.json").read_text(encoding="utf-8"))
SECRET = "SECRET-value-xyz"


def pair(key: str, value: Any) -> dict[str, Any]:
    return {"key": key, "value": value}


def raw(op: str, *pairs: dict[str, Any]) -> dict[str, Any]:
    return {"op": op, "values": list(pairs)}


def reply_model():
    return load_part_by_name(PRODUCT, PART).run.__globals__["AppActionReply"]


# --- 版6と同じ結果 ---


def test_the_fixture_of_version_six_covers_every_case():
    assert set(V6_OUTPUTS) == {path.stem for path in CASES_DIR.glob("*.json")} and len(V6_OUTPUTS) == 68


@pytest.mark.parametrize("path", sorted(CASES_DIR.glob("*.json")), ids=lambda p: p.stem)
def test_version_seven_gives_the_same_output_as_version_six_for_every_case(path: Path, tmp_path: Path):
    data = json.loads(path.read_text("utf-8"))
    result, _client = run_with(tmp_path, fixed_response(data["fake_response"]), data["input"])
    assert isinstance(result, PartDone), path.stem
    assert result.output.model_dump(mode="json") == V6_OUTPUTS[path.stem]  # 種類・操作・値・調査の文・理由・問いのすべて


def test_every_case_answer_uses_the_new_shape_and_no_flat_field():
    for path in CASES_DIR.glob("*.json"):
        for item in json.loads(path.read_text("utf-8"))["fake_response"]["actions"]:
            assert set(item) == {"op", "values"}, path.stem
            assert all(set(one) == {"key", "value"} and isinstance(one["value"], str) for one in item["values"]), path.stem


# --- 断ること ---

REFUSED = [
    pytest.param(raw("switch_tab", pair("tab", "1"), pair("bogus", "x")), id="key_not_in_the_list"),
    pytest.param(raw("switch_tab", pair("tab", "1"), pair("query", "ap")), id="field_the_operation_does_not_have"),
    pytest.param(raw("switch_tab"), id="required_value_missing"),
    pytest.param(raw("switch_tab", pair("tab", "a")), id="tab_not_a_number"),
    pytest.param(raw("switch_tab", pair("tab", "１")), id="tab_full_width_digit"),
    pytest.param(raw("switch_tab", pair("tab", "1.5")), id="tab_decimal"),
    pytest.param(raw("switch_tab", pair("tab", "-1")), id="tab_negative"),
    pytest.param(raw("switch_tab", pair("tab", "+1")), id="tab_with_a_sign"),
    pytest.param(raw("switch_tab", pair("tab", "")), id="tab_empty"),
    pytest.param(raw("switch_tab", pair("tab", "0")), id="tab_zero_is_not_a_number_from_one"),
    pytest.param(raw("switch_tab", pair("tab", "9" * 40)), id="tab_far_too_long"),
    pytest.param(raw("connect", pair("devices", "1,a"), pair("count", "one")), id="devices_with_a_letter"),
    pytest.param(raw("connect", pair("devices", "1,,2"), pair("count", "one")), id="devices_with_an_empty_item"),
    pytest.param(raw("connect", pair("devices", "1,2,"), pair("count", "one")), id="devices_with_a_trailing_comma"),
    pytest.param(raw("connect", pair("devices", "１"), pair("count", "one")), id="devices_full_width_digit"),
    pytest.param(raw("connect", pair("devices", "0"), pair("count", "one")), id="devices_zero"),
    pytest.param(raw("connect", pair("devices", "1"), pair("count", "all")), id="count_unknown_word"),
    pytest.param(raw("connect", pair("devices", "1")), id="count_missing"),
    pytest.param(raw("edit_device", pair("devices", "1"), pair("count", "one"), pair("kind", "rsh")), id="kind_unknown_word"),
    pytest.param(raw("edit_device", pair("devices", "1"), pair("count", "one"), pair("port", "twenty")), id="port_not_a_number"),
    pytest.param(raw("edit_device", pair("devices", "1"), pair("count", "one")), id="edit_without_a_new_value"),
    pytest.param(raw("open_screen", pair("screen", "nowhere")), id="screen_unknown_word"),
    pytest.param(raw("set_display", pair("font_size", "big")), id="font_size_not_a_number"),
    pytest.param(raw("add_command", pair("new_name", "x"), pair("body", "show run"), pair("wait_seconds", "abc")), id="wait_seconds_not_a_number"),
    pytest.param(raw("add_command", pair("new_name", "x"), pair("body", "show run"), pair("wait_seconds", "-1")), id="wait_seconds_negative"),
    pytest.param(raw("add_command", pair("new_name", "x"), pair("body", "show run"), pair("wait_seconds", "1e3")), id="wait_seconds_exponent"),
    pytest.param(raw("add_command", pair("new_name", "x"), pair("body", "show run"), pair("wait_seconds", "0")), id="wait_seconds_zero"),
    pytest.param(raw("add_command", pair("new_name", "x"), pair("body", "show run"), pair("mode", "sometimes")), id="mode_unknown_word"),
    pytest.param(raw("switch_tab", pair("tab", 2)), id="value_is_a_number_not_a_text"),
    pytest.param(raw("switch_tab", pair("tab", True)), id="value_is_a_boolean"),
    pytest.param(raw("switch_tab", pair("tab", None)), id="value_is_null"),
    pytest.param(raw("connect", pair("devices", [1]), pair("count", "one")), id="value_is_a_list"),
    pytest.param(raw("switch_tab", pair("tab", "1"), pair("tab", "2")), id="same_field_twice"),
    pytest.param(raw("log_switch", pair("name", "a"), pair("name", "a")), id="same_text_field_twice"),
    pytest.param({"op": "switch_tab", "tab": 2}, id="old_flat_shape"),
    pytest.param({"op": "switch_tab", "tab": 2, "values": [pair("tab", "2")]}, id="flat_field_next_to_values"),
    pytest.param({"op": "switch_tab", "values": {"tab": "2"}}, id="values_is_not_a_list"),
    pytest.param(raw("disconnect"), id="operation_not_in_the_table"),
    pytest.param({"op": "switch_tab", "values": [{"key": "tab", "value": "2", "more": 1}]}, id="pair_with_another_field"),
    pytest.param({"op": "switch_tab", "values": [{"key": "tab"}]}, id="pair_without_a_value"),
]


@pytest.mark.parametrize("item", REFUSED)
def test_an_answer_that_does_not_fit_is_refused_by_the_type(item: dict):
    with pytest.raises(ValidationError):
        ReplyAction.model_validate(item)


@pytest.mark.parametrize("item", REFUSED)
def test_the_part_refuses_it_after_one_repair(tmp_path: Path, item: dict):
    result, client = run_with(tmp_path, fixed_response(reply(actions=[item])), input_of())
    assert isinstance(result, PartHalted) and result.reason == STOP_FAILED
    assert len(client.prompts) == 2  # 1回だけ直させた


def test_the_reasons_for_refusing_never_hold_the_value_the_model_returned():
    for item in (raw("switch_tab", pair("tab", SECRET)), raw("connect", pair("devices", f"1,{SECRET}"), pair("count", "one")),
                 raw("edit_device", pair("devices", "1"), pair("count", "one"), pair("kind", SECRET)), raw("switch_tab", pair(SECRET, "1")),
                 raw("log_switch", pair("name", SECRET), pair("query", SECRET))):
        text = json.dumps({"kind": "actions", "actions": [item], "questions": [], "investigate_text": "", "reason": ""})
        value, errors = check_reply(reply_model(), text)
        assert value is None and errors
        assert all(SECRET not in message for error in errors for message in error.as_pair())


def test_the_reason_for_a_number_that_is_not_a_number_is_the_fixed_sentence():
    with pytest.raises(ValidationError) as caught:
        ReplyAction.model_validate(raw("switch_tab", pair("tab", "a")))
    assert app_ops.MSG_NOT_NUMBER in str(caught.value)
    with pytest.raises(ValidationError) as caught:
        ReplyAction.model_validate(raw("switch_tab", pair("tab", "1"), pair("tab", "2")))
    assert app_ops.MSG_DUPLICATE_FIELD in str(caught.value)


def test_the_checks_of_the_operation_type_still_apply_to_every_value_that_was_read():
    """読んだ後の値は、今の操作の型に通す。今までの決まり（要らない欄・必要な値・番号は1から・制御文字・編集で変える値・フォルダは1つ）は、そのまま効く。"""
    for item in (raw("switch_tab", pair("tab", "0")), raw("log_pause", pair("name", "x")), raw("filter_devices", pair("query", "a\nb")),
                 raw("filter_devices", pair("query", "   ")), raw("move_devices", pair("devices", "1"), pair("count", "one")),
                 raw("move_devices", pair("devices", "1"), pair("count", "one"), pair("folder", "1"), pair("folder_name", "x")),
                 raw("duplicate_device", pair("devices", "1,2"), pair("new_name", "x")),
                 raw("open_screen", pair("screen", "credentials"), pair("folder", "1")), raw("add_command", pair("new_name", "x"), pair("body", "a\x00b")),
                 raw("set_display", pair("font_size", "16"), pair("color_scheme", "red"))):
        with pytest.raises(ValidationError):
            ReplyAction.model_validate(item)


# --- 受けること ---


def test_an_empty_text_is_an_empty_list_of_devices_and_a_missing_pair_is_none():
    action = ReplyAction.model_validate(raw("connect", pair("devices", ""), pair("count", "one"))).action
    assert action.devices == [] and action.tab is None  # 接続の候補が一覧に無い：今の「空の一覧」
    action = ReplyAction.model_validate(raw("connect", pair("count", "many"))).action
    assert action.devices is None  # 組が無い：今の null


@pytest.mark.parametrize(("text", "numbers"), [("1", [1]), ("1,3", [1, 3]), ("1, 3", [1, 3]), (" 2 , 4 ", [2, 4]), ("   ", [])])
def test_a_list_of_device_numbers_is_read_with_or_without_spaces(text: str, numbers: list[int]):
    assert ReplyAction.model_validate(raw("connect", pair("devices", text), pair("count", "many"))).action.devices == numbers


def test_the_waiting_seconds_take_a_whole_number_or_one_decimal_point():
    for text, expected in (("1.5", 1.5), ("5", 5), (" 30 ", 30), ("0.25", 0.25)):
        action = ReplyAction.model_validate(raw("add_command", pair("new_name", "x"), pair("body", "show run"), pair("wait_seconds", text))).action
        assert action.wait_seconds == expected


def test_a_number_may_have_spaces_around_it_and_text_fields_are_left_as_written():
    action = ReplyAction.model_validate(raw("switch_tab", pair("tab", " 2 "))).action
    assert action.tab == 2 and isinstance(action.tab, int)
    body = "show run\n show version"
    action = ReplyAction.model_validate(raw("add_command", pair("new_name", "確認 コマンド"), pair("body", body), pair("mode", "wait"))).action
    assert action.body == body and action.new_name == "確認 コマンド" and action.mode == "wait"  # 文字は、そのまま操作の型に渡す


def test_an_operation_without_any_pair_is_accepted_when_it_needs_no_value():
    for op in ("log_pause", "log_resume", "log_switch", "register_devices", "undo_registration", "usage_question", "move_folder", "delete_folder"):
        if op in ("move_folder", "delete_folder"):
            continue  # フォルダは番号か名前のどちらか1つが要る
        assert ReplyAction.model_validate(raw(op)).action.op == op


def test_every_operation_of_the_table_can_be_written_in_the_new_shape():
    seen = {item["op"] for path in CASES_DIR.glob("*.json") for item in json.loads(path.read_text("utf-8"))["fake_response"]["actions"]}
    assert seen == set(OPS)


# --- 型の形と、欄の一覧・欄の種類の見張り ---


def test_the_type_of_the_part_holds_the_reply_action_and_the_json_type_has_op_and_key_lists_from_the_table():
    schema = api_schema(reply_model())
    defs = schema["$defs"]
    assert set(defs["ReplyAction"]["properties"]) == {"op", "values"} and set(defs["ValuePair"]["properties"]) == {"key", "value"}
    assert set(defs["ReplyAction"]["properties"]["op"]["enum"]) == set(OPS)
    assert set(defs["ValuePair"]["properties"]["key"]["enum"]) == set(FIELD_NAMES)
    assert defs["ValuePair"]["properties"]["value"]["type"] == "string"
    assert "maxItems" not in json.dumps(schema)


def test_the_list_of_field_names_is_the_fields_of_the_operation_type():
    assert set(get_args(app_ops.FieldName)) == set(FIELD_NAMES) == set(AppAction.model_fields) - {"op"}
    assert len(get_args(app_ops.FieldName)) == len(set(get_args(app_ops.FieldName))) == len(FIELD_NAMES)
    used = {field for spec in OPS.values() for field in spec.fields}
    assert used <= set(FIELD_NAMES)  # 表で使う欄は、全部、答えの型の一覧にある


def _kinds(annotation: Any) -> set[str]:
    origin = get_origin(annotation)
    if origin is Annotated:
        return _kinds(get_args(annotation)[0])
    if origin in (Union, types.UnionType):
        return set().union(*(_kinds(arg) for arg in get_args(annotation)))
    if origin is list:
        return {"list"} | set().union(*(_kinds(arg) for arg in get_args(annotation)))
    if origin is Literal:
        return {"str"}
    if annotation is type(None):
        return set()
    return {annotation.__name__}


def test_the_way_each_field_is_read_matches_the_type_of_the_field_in_the_operation_type():
    """欄を足したのに、読み方（数・番号の並び・文字）を書き忘れると落ちる。"""
    for field in FIELD_NAMES:
        kinds = _kinds(AppAction.model_fields[field].annotation)
        if field in INTEGER_FIELDS:
            assert kinds == {"int"}, field
        elif field in NUMBER_FIELDS:
            assert kinds == {"int", "float"}, field
        elif field in NUMBER_LIST_FIELDS:
            assert kinds == {"list", "int"}, field
        else:
            assert kinds == {"str"}, field  # 文字・決まった言葉の欄は、文字のまま操作の型に渡す
    assert not set(INTEGER_FIELDS) & set(NUMBER_FIELDS) and not set(NUMBER_LIST_FIELDS) & set(INTEGER_FIELDS + NUMBER_FIELDS)


def test_read_value_leaves_a_text_field_alone_and_reads_the_numbers():
    assert read_value("query", " ap ") == " ap "
    assert read_value("tab", "12") == 12 and read_value("wait_seconds", "2.5") == 2.5 and read_value("devices", "") == []
    for field, text in (("tab", "1.0"), ("devices", "1;2"), ("wait_seconds", ".5"), ("wait_seconds", "1."), ("font_size", "１６")):
        with pytest.raises(ValueError, match=app_ops.MSG_NOT_NUMBER):
            read_value(field, text)


# --- 番号の確かめは今のまま（読んだ後に、部品の中でコードが行う） ---


def test_a_number_outside_the_lists_still_stops_the_part_after_it_was_read(tmp_path: Path):
    for item in (raw("switch_tab", pair("tab", "2")), raw("connect", pair("devices", "1,3"), pair("count", "many")),
                 raw("delete_folder", pair("folder", "1"))):
        result, client = run_with(tmp_path, fixed_response(reply(actions=[item])), input_of())
        assert isinstance(result, PartHalted) and result.reason == STOP_BAD_NUMBER
        assert len(client.prompts) == 1  # 型には合っているので、直させない


# --- 指示文 ---


def test_the_prompt_describes_the_pairs_and_no_longer_asks_for_null_in_the_unused_fields():
    prompt = (PRODUCT_PARTS_DIR / PART / "prompt.md").read_text("utf-8")
    assert '"key"' in prompt and '"value"' in prompt and "values" in prompt and "半角の数字" in prompt
    # 「使わない欄は null」の言い方は残っていない（残るのは、問いの recommended の「無いときは null」と、「null を値にした組は作らない」の説明だけ）
    for old in ("ほかの欄は null", "ほかは null", "全部 null", "両方 null", "無ければ null", "null で、今の", "null（今のタブ", "空の一覧で返して", "devices は空の一覧"):
        assert old not in prompt, old
    assert prompt.count("null") == 2
