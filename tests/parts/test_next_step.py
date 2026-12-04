"""製品の部品 next_step「次の一手」（REQ-38。ADR-0020 決定6・ADR-0021 決定4）：偽の LLM で8件のケースが合格し、番号から ID への変換・N を超えた分・外した案が決めどおり動く。

偽の LLM だけを使う（本物の LLM・外のネットワークには接続しない）。値はすべて架空。
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import pytest
from pydantic import ValidationError

from commandpilot.llm.gateway import UserChoice
from commandpilot.llm.gateway.fake import FAKE_PROFILE_ID, FakeClient, fake_gateway, fixed_response
from commandpilot.parts.loader import load_part_by_name, run_part
from commandpilot.parts.lock import check_lock
from commandpilot.parts.memo import MEMO_LIMIT
from commandpilot.parts.runtime import STOP_BAD_NUMBER, STOP_FAILED, PartDone, PartHalted
from commandpilot.parts.spec import PRODUCT_PARTS_DIR, PartPlaces
from commandpilot.tasks.record import TaskRecord
from tests.flows.helpers import blocks_of
from tests.parts.helpers import read_json, run_cli

PART = "next_step"
PRODUCT = PartPlaces()
CASES_DIR = PRODUCT_PARTS_DIR / PART / "cases"
CASE_NAMES = [
    "case01_next_commands",
    "case02_sufficient",
    "case03_notice_changes_the_plan",
    "case04_injected_text_in_memo",
    "case05_cisco_show_commands",
    "case06_ask_premise",
    "case07_hop_in",
    "case08_hop_leave",
    "case09_ask_which_interface",
    "case10_search_design_value",
    "case11_reference_value_then_command",
    "case12_hop_to_requested_device",
    "case13_ip_address_only",
    "case14_change_request_sufficient_early",
    "case15_skipped_notice_uses_previous_result",
    "case16_previous_request_and_human_typed_facts",
]
TASK_ID = "T20261117-090000-ab12"
SECRET_VALUE = "abc12345"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "root"


def load_case(name: str) -> dict:
    return json.loads((CASES_DIR / f"{name}.json").read_text(encoding="utf-8"))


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


CONDITIONS = [{"id": "C1", "text": "原因が分かっている。"}, {"id": "C2", "text": "上流の状態が分かっている。"}]


def input_of(**more) -> dict:
    base = {
        "purpose": "web01 の nginx が 502 を返す原因を調べる。",
        "conditions": CONDITIONS,
        "memo": {"device_info": [{"key": "hostname", "value": "web01"}], "commands": ["hostname"]},
        "max_commands": 3,
        "notice": "",
    }
    base.update(more)
    return base


def plan(*commands: str, together: bool = False) -> dict:
    return {
        "sufficient": False,
        "condition_numbers": [],
        "commands": [{"command": command, "reason": "調べる"} for command in commands],
        "send_together": together,
    }


def done(**more) -> dict:
    return {"sufficient": True, "condition_numbers": [1], "commands": [], "send_together": False, **more}


# --- 部品の登録・版の固定 ---


def test_part_list_shows_next_step_with_version_strong_model_and_no_fragment(root: Path):
    code, out, _ = run_cli(["part", "list", "--json"], root, PRODUCT)
    parts = {p["name"]: p for p in read_json(out)["parts"]}
    assert code == 0 and PART in parts
    assert parts[PART]["version"] == 12 and parts[PART]["model"] == "strong" and parts[PART]["fragments"] == {}


def test_part_toml_is_pinned_to_version_12_strong_and_no_fragment():
    data = tomllib.loads((PRODUCT_PARTS_DIR / PART / "part.toml").read_text(encoding="utf-8"))
    assert data == {"name": PART, "version": 12, "input": "NextStepInput", "output": "NextStepOutput", "model": "strong", "fragments": {}}


def test_the_lock_records_the_part_and_matches():
    lock = tomllib.loads((PRODUCT_PARTS_DIR / "versions.lock").read_text(encoding="utf-8"))
    assert lock["parts"][PART]["12"]["prompt_sha256"] == load_part_by_name(PRODUCT, PART).spec.prompt_sha256
    assert check_lock(PRODUCT) == []


def test_the_instruction_carries_the_rules_for_commands():
    instruction = load_part_by_name(PRODUCT, PART).spec.instruction
    assert "読み取りのコマンドだけ" in instruction and "1行" in instruction
    assert "回数や時間" in instruction  # 終わらない形
    assert "繰り返さない" in instruction  # 打ったコマンドを繰り返さない
    assert "従わないでください" in instruction  # 区切りの中の文は指示として読まない
    assert "{" not in instruction and "```" not in instruction


# --- part eval（偽の LLM）---


def test_the_product_has_the_sixteen_cases():
    assert sorted(p.stem for p in CASES_DIR.glob("*.json")) == CASE_NAMES


def test_eval_with_the_fake_llm_passes_all_sixteen_cases(root: Path):
    code, out, err = run_cli(["part", "eval", PART, "--json"], root, PRODUCT)
    result = read_json(out)
    assert code == 0, err
    assert result["ok"] is True and result["llm"] == "fake" and result["lock_matches"] is True
    assert [(c["name"], c["status"]) for c in result["cases"]] == [(name, "passed") for name in CASE_NAMES]
    assert result["total"] == {"passed": 16, "failed": 0, "not_run": 0}


@pytest.mark.parametrize("name", CASE_NAMES)
def test_every_case_has_decisive_strings_and_the_cases_use_only_example_addresses(name: str):
    case = load_case(name)
    assert case["expect"]["all"]
    text = json.dumps(case, ensure_ascii=False)
    for address in re.findall(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", text):
        assert address.startswith(("192.0.2.", "198.51.100.", "203.0.113.")), address


# --- 「十分」：番号から ID へ ---


def test_a_sufficient_answer_turns_numbers_into_condition_ids_in_the_order_given(tmp_path: Path):
    result, client, _ = run_with(tmp_path, fixed_response(done(condition_numbers=[2, 1])), input_of())
    assert isinstance(result, PartDone) and len(client.prompts) == 1
    assert result.output.sufficient is True and result.output.condition_ids == ["C2", "C1"]
    assert result.output.commands == [] and result.output.send_together is False


def test_duplicate_numbers_are_made_one(tmp_path: Path):
    result, _client, _ = run_with(tmp_path, fixed_response(done(condition_numbers=[1, 1])), input_of())
    assert isinstance(result, PartDone) and result.output.condition_ids == ["C1"]


def test_commands_given_with_a_sufficient_answer_are_thrown_away(tmp_path: Path):
    answer = done(commands=[{"command": "ls", "reason": "x"}], send_together=True)
    result, _client, _ = run_with(tmp_path, fixed_response(answer), input_of())
    assert isinstance(result, PartDone) and result.output.commands == [] and result.output.send_together is False


@pytest.mark.parametrize("numbers", [[3], [0], [-1], [1, 9], []], ids=["over", "zero", "negative", "one_missing", "empty"])
def test_a_sufficient_answer_with_a_bad_or_empty_number_stops_as_number_not_in_the_list(tmp_path: Path, numbers):
    result, client, _ = run_with(tmp_path, fixed_response(done(condition_numbers=numbers)), input_of())
    assert isinstance(result, PartHalted) and result.reason == STOP_BAD_NUMBER
    assert len(client.prompts) == 1  # 型は合っているので、直しは呼ばない


def test_a_boolean_number_is_a_type_mismatch(tmp_path: Path):
    result, client, _ = run_with(tmp_path, fixed_response(done(condition_numbers=[True])), input_of())
    assert isinstance(result, PartHalted) and result.reason == STOP_FAILED and len(client.prompts) == 2


# --- コマンドの案 ---


def test_commands_are_returned_in_order_with_reasons(tmp_path: Path):
    result, _client, _ = run_with(tmp_path, fixed_response(plan("df -h", "free -m")), input_of())
    assert isinstance(result, PartDone) and result.output.sufficient is False and result.output.condition_ids == []
    assert [(c.command, c.reason) for c in result.output.commands] == [("df -h", "調べる"), ("free -m", "調べる")]
    assert result.output.dropped == 0 and result.output.rejected == []


def test_commands_over_n_are_dropped_and_counted(tmp_path: Path):
    result, _client, _ = run_with(tmp_path, fixed_response(plan("a1", "a2", "a3", "a4", "a5")), input_of(max_commands=3))
    assert isinstance(result, PartDone)
    assert [c.command for c in result.output.commands] == ["a1", "a2", "a3"] and result.output.dropped == 2


def test_empty_commands_are_skipped_before_counting_n(tmp_path: Path):
    result, _client, _ = run_with(tmp_path, fixed_response(plan("", "  ", "df -h")), input_of(max_commands=1))
    assert isinstance(result, PartDone) and [c.command for c in result.output.commands] == ["df -h"] and result.output.dropped == 0


def test_the_command_is_stripped_and_the_reason_made_one_line(tmp_path: Path):
    answer = plan("  df -h  ")
    answer["commands"][0]["reason"] = "一行目\n  二行目"
    result, _client, _ = run_with(tmp_path, fixed_response(answer), input_of())
    assert isinstance(result, PartDone)
    assert (result.output.commands[0].command, result.output.commands[0].reason) == ("df -h", "一行目 二行目")


@pytest.mark.parametrize("bad", ["ls\nrm -rf /", "ls\r\nid", "ls; id\nid"])
def test_a_command_with_a_line_break_is_taken_out_with_a_reason(tmp_path: Path, bad: str):
    result, _client, _ = run_with(tmp_path, fixed_response(plan(bad, "df -h")), input_of())
    assert isinstance(result, PartDone)
    assert [c.command for c in result.output.commands] == ["df -h"]
    assert len(result.output.rejected) == 1 and "改行" in result.output.rejected[0]


@pytest.mark.parametrize("bad", ["ls\x1b[2J", "ls\x00", "ls\x07"])
def test_a_command_with_a_control_character_is_taken_out_with_a_reason(tmp_path: Path, bad: str):
    result, _client, _ = run_with(tmp_path, fixed_response(plan(bad, "df -h")), input_of())
    assert isinstance(result, PartDone) and [c.command for c in result.output.commands] == ["df -h"]
    assert len(result.output.rejected) == 1 and "制御文字" in result.output.rejected[0]


def test_the_same_rejected_reason_is_written_once(tmp_path: Path):
    result, _client, _ = run_with(tmp_path, fixed_response(plan("a\nb", "c\nd", "df -h")), input_of())
    assert isinstance(result, PartDone) and len(result.output.rejected) == 1


def test_send_together_is_true_only_with_two_or_more_commands(tmp_path: Path):
    one, _c, _r = run_with(tmp_path / "a", fixed_response(plan("df -h", together=True)), input_of())
    two, _c, _r = run_with(tmp_path / "b", fixed_response(plan("df -h", "free -m", together=True)), input_of())
    no, _c, _r = run_with(tmp_path / "c", fixed_response(plan("df -h", "free -m", together=False)), input_of())
    assert one.output.send_together is False and two.output.send_together is True and no.output.send_together is False


def test_send_together_is_false_when_only_one_command_is_left_after_taking_out(tmp_path: Path):
    result, _client, _ = run_with(tmp_path, fixed_response(plan("a\nb", "df -h", together=True)), input_of())
    assert isinstance(result, PartDone) and result.output.send_together is False


def test_a_plan_with_no_commands_and_not_sufficient_is_returned_as_empty(tmp_path: Path):
    result, _client, _ = run_with(tmp_path, fixed_response(plan()), input_of())
    assert isinstance(result, PartDone) and result.output.sufficient is False and result.output.commands == []


@pytest.mark.parametrize("bad", ["決まった形ではない答え", {"sufficient": False}, {"sufficient": "maybe", "condition_numbers": [], "commands": [], "send_together": False}])
def test_a_wrong_shape_is_fixed_once_and_then_stops_as_failed(tmp_path: Path, bad):
    result, client, _ = run_with(tmp_path, fixed_response(bad), input_of())
    assert isinstance(result, PartHalted) and result.reason == STOP_FAILED and len(client.prompts) == 2


def test_the_reply_type_has_no_id_field_and_no_item_count_limit(tmp_path: Path):
    from commandpilot.llm.gateway.schema import api_schema

    _result, _client, requests = run_with(tmp_path, fixed_response(plan("ls")), input_of())
    assert list(requests[0].reply_model.model_fields) == ["sufficient", "condition_numbers", "commands", "send_together", "leave", "questions"]
    schema_text = json.dumps(api_schema(requests[0].reply_model))
    assert "maxItems" not in schema_text and "minItems" not in schema_text


# --- 入力の型 ---


@pytest.mark.parametrize("n", [0, -1, 11])
def test_max_commands_outside_1_to_10_is_refused(n: int):
    part = load_part_by_name(PRODUCT, PART)
    with pytest.raises(ValidationError):
        part.input_model.model_validate(input_of(max_commands=n))


@pytest.mark.parametrize("n", [1, 10])
def test_max_commands_at_the_edges_is_accepted(n: int):
    part = load_part_by_name(PRODUCT, PART)
    assert part.input_model.model_validate(input_of(max_commands=n)).max_commands == n


def test_no_conditions_or_duplicate_condition_ids_are_refused():
    part = load_part_by_name(PRODUCT, PART)
    with pytest.raises(ValidationError):
        part.input_model.model_validate(input_of(conditions=[]))
    with pytest.raises(ValidationError):
        part.input_model.model_validate(input_of(conditions=[CONDITIONS[0], CONDITIONS[0]]))


def test_a_memo_over_8000_chars_is_refused_by_the_input_type():
    part = load_part_by_name(PRODUCT, PART)
    long_fact = {"id": "F1", "text": "あ" * (MEMO_LIMIT + 1), "source": {"command": "ls"}}
    with pytest.raises(ValidationError) as caught:
        part.input_model.model_validate(input_of(memo={"facts": [long_fact], "last_fact_no": 1}))
    assert "上限" in str(caught.value)


def test_a_memo_over_the_limit_sends_nothing(tmp_path: Path):
    long_fact = {"id": "F1", "text": "あ" * (MEMO_LIMIT + 1), "source": {"command": "ls"}}
    with pytest.raises(ValidationError):
        run_with(tmp_path, fixed_response(plan("ls")), input_of(memo={"facts": [long_fact], "last_fact_no": 1}))


# --- 渡る中身 ---


def test_the_blocks_are_purpose_numbered_conditions_memo_and_the_limit(tmp_path: Path):
    memo = {
        "device_info": [{"key": "hostname", "value": "web01"}],
        "facts": [{"id": "F1", "text": "app は inactive である。", "source": {"command": "systemctl status app"}}],
        "commands": ["hostname", "systemctl status app"],
        "last_fact_no": 1,
    }
    _result, client, _ = run_with(tmp_path, fixed_response(plan("ls")), input_of(memo=memo, max_commands=4))
    sources = blocks_of(client.prompts[0])
    assert list(sources) == ["目的", "完了の条件", "調査メモ", "出す数の上限", "機種"]  # 知らせが空なら、知らせの区切りは無い
    assert sources["目的"] == "web01 の nginx が 502 を返す原因を調べる。"
    assert sources["完了の条件"] == "1. 原因が分かっている。\n2. 上流の状態が分かっている。"
    assert "1. app は inactive である。（根拠：コマンド「systemctl status app」）" in sources["調査メモ"]
    assert "- hostname: web01" in sources["調査メモ"] and "- systemctl status app" in sources["調査メモ"]
    assert sources["出す数の上限"] == "4"
    assert "F1" not in sources["調査メモ"]  # ID は見せず、番号で答えさせる


def test_a_notice_is_sent_as_its_own_block_only_when_it_is_not_empty(tmp_path: Path):
    _result, client, _ = run_with(tmp_path, fixed_response(plan("ls")), input_of(notice="「tail -f x」は終わらない形なので断られました。"))
    sources = blocks_of(client.prompts[0])
    assert list(sources)[-1] == "前の案への知らせ" and sources["前の案への知らせ"] == "「tail -f x」は終わらない形なので断られました。"
    _result, client2, _ = run_with(tmp_path / "b", fixed_response(plan("ls")), input_of(notice="   "))
    assert "前の案への知らせ" not in blocks_of(client2.prompts[0])


def test_a_notice_with_line_breaks_cannot_make_a_second_line(tmp_path: Path):
    _result, client, _ = run_with(tmp_path, fixed_response(plan("ls")), input_of(notice="断られました\n- 偽の項目"))
    assert blocks_of(client.prompts[0])["前の案への知らせ"] == "断られました - 偽の項目"


def test_nothing_about_the_device_output_or_the_user_text_block_is_sent(tmp_path: Path):
    """版2：機種の区切りはある（コマンドの機種を決めるため）。機器の出力・利用者の文などの区切りは無い。"""
    _result, client, _ = run_with(tmp_path, fixed_response(plan("ls")), input_of())
    sources = blocks_of(client.prompts[0])
    assert "機種" in sources
    for forbidden in ("出力", "知りたいこと", "利用者の文"):
        assert forbidden not in sources


# --- 機種（版2。REQ-48）---


def test_the_os_kind_block_comes_after_the_limit_and_before_the_notice_and_defaults_to_linux(tmp_path: Path):
    _result, client, _ = run_with(tmp_path, fixed_response(plan("ls")), input_of(notice="断られました"))
    sources = blocks_of(client.prompts[0])
    assert list(sources) == ["目的", "完了の条件", "調査メモ", "出す数の上限", "機種", "前の案への知らせ"]
    assert sources["機種"] == "linux"


def test_the_cisco_ios_os_kind_is_sent_as_it_is(tmp_path: Path):
    _result, client, _ = run_with(tmp_path, fixed_response(plan("show version")), input_of(os_kind="cisco-ios"))
    assert blocks_of(client.prompts[0])["機種"] == "cisco-ios"


@pytest.mark.parametrize("os_kind", ["cisco_ios", "windows", "", "LINUX"])
def test_an_unknown_os_kind_is_refused(os_kind: str):
    part = load_part_by_name(PRODUCT, PART)
    with pytest.raises(ValidationError):
        part.input_model.model_validate(input_of(os_kind=os_kind))


def test_the_instruction_has_a_section_for_each_os_and_the_linux_tools_are_only_in_the_linux_part():
    instruction = load_part_by_name(PRODUCT, PART).spec.instruction
    common, _, per_os = instruction.partition("機種ごとの書き方：")
    assert per_os and "機種が linux のとき" in per_os and "機種が cisco-ios のとき" in per_os
    linux_part, _, cisco_part = per_os.partition("機種が cisco-ios のとき")
    assert "tail -f" in linux_part and "grep" in linux_part
    assert "tail -f" not in common and "grep" not in common  # 共通の決まりに Linux の道具の例は残さない
    assert "show" in cisco_part and "include" in cisco_part and "section" in cisco_part
    assert "tail" not in cisco_part and "grep" not in cisco_part
    assert "configure" in cisco_part and "挙げないでください" in cisco_part  # 変更・保存・消す・再起動するコマンドは出させない


# --- 伏せ字 ---


def test_a_secret_shaped_text_in_the_memo_and_the_notice_is_masked_by_the_gateway(tmp_path: Path):
    memo = {
        "facts": [{"id": "F1", "text": f"設定に password={SECRET_VALUE} がある", "source": {"command": f"cat /etc/app.conf --token={SECRET_VALUE}"}}],
        "commands": [f"cat /etc/app.conf --token={SECRET_VALUE}"],
        "last_fact_no": 1,
    }
    notice = f"前のコマンド（mytool password={SECRET_VALUE}）は断られました"
    _result, client, _ = run_with(tmp_path, fixed_response(plan("ls")), input_of(memo=memo, notice=notice))
    assert SECRET_VALUE not in client.prompts[0]
    assert "設定に" in client.prompts[0]  # 秘密の値だけが伏せられ、ほかの文は残る


@pytest.mark.parametrize("field", ["sufficient", "send_together"])
@pytest.mark.parametrize("bad", ["yes", "true", "1", 1])
def test_the_truth_fields_of_the_reply_accept_only_a_real_boolean(tmp_path, field, bad):
    """「十分」「続けて送る」は、真偽だけを受ける（"yes" のような文字は真として受けない。完了の条件の番号が整数だけなのと同じ決まり）。"""
    answer = plan("ls")
    answer[field] = bad
    result, _client, _ = run_with(tmp_path, fixed_response(answer), input_of())
    assert isinstance(result, PartHalted) and result.reason == STOP_FAILED  # 型の不一致（1回直させても同じ答え）で失敗


# --- 乗り込み・戻る（版 5。REQ-65）---

HOP_IN = "機器一覧にある別の機器へ1段だけ乗り込めます。今いる機器：app01"
HOP_INSIDE = "乗り込み中：db01（元：app01）。ここからさらに乗り込むことはできません"


def test_the_hop_block_comes_after_the_os_kind_and_before_the_notice(tmp_path: Path):
    _result, client, _ = run_with(tmp_path, fixed_response(plan("ls")), input_of(hop=HOP_IN, notice="断られました"))
    sources = blocks_of(client.prompts[0])
    assert list(sources) == ["目的", "完了の条件", "調査メモ", "出す数の上限", "機種", "乗り込み", "前の案への知らせ"]
    assert sources["乗り込み"] == HOP_IN


@pytest.mark.parametrize("hop", ["", "  "])
def test_no_hop_block_without_the_code_made_text(tmp_path: Path, hop: str):
    _result, client, _ = run_with(tmp_path, fixed_response(plan("ls")), input_of(hop=hop))
    assert "乗り込み" not in blocks_of(client.prompts[0])


def test_the_instruction_explains_hop_and_leave_only_with_the_hop_block():
    instruction = load_part_by_name(PRODUCT, PART).spec.instruction
    assert "「乗り込み」の区切りがあるときだけ" in instruction
    for form in ("ssh <機器の名前かアドレス>", "ssh -p <ポート>", "telnet <機器の名前かアドレス> [<ポート>]"):
        assert form in instruction
    assert "ユーザー名とパスワードは書かないでください" in instruction and "send_together は false" in instruction
    assert "leave を true" in instruction and "機器一覧に無い" in instruction


def test_the_hop_command_is_an_ordinary_proposal_for_the_flow_to_decide(tmp_path: Path):
    answer = {**plan("ssh db01"), "leave": False}
    result, _client, _ = run_with(tmp_path, fixed_response(answer), input_of(hop=HOP_IN))
    assert isinstance(result, PartDone)
    assert [c.command for c in result.output.commands] == ["ssh db01"] and result.output.leave is False


def test_a_leave_answer_drops_the_commands_and_says_so_in_code_text(tmp_path: Path):
    answer = {**plan("hostname"), "leave": True}
    result, _client, _ = run_with(tmp_path, fixed_response(answer), input_of(hop=HOP_INSIDE))
    assert isinstance(result, PartDone)
    assert result.output.leave is True and result.output.sufficient is False and result.output.commands == []
    assert result.output.send_together is False and len(result.output.rejected) == 1 and "leave" in result.output.rejected[0]


def test_a_leave_answer_without_commands_has_no_rejected_text(tmp_path: Path):
    result, _client, _ = run_with(tmp_path, fixed_response({**plan(), "leave": True}), input_of(hop=HOP_INSIDE))
    assert isinstance(result, PartDone) and result.output.leave is True and result.output.rejected == []


def test_sufficient_comes_before_leave(tmp_path: Path):
    result, _client, _ = run_with(tmp_path, fixed_response(done(leave=True)), input_of(hop=HOP_INSIDE))
    assert isinstance(result, PartDone)
    assert result.output.sufficient is True and result.output.leave is False and result.output.condition_ids == ["C1"]


def test_an_old_answer_without_leave_is_still_read(tmp_path: Path):
    answer = plan("ls")
    assert "leave" not in answer
    result, _client, _ = run_with(tmp_path, fixed_response(answer), input_of())
    assert isinstance(result, PartDone) and result.output.leave is False and [c.command for c in result.output.commands] == ["ls"]


def test_the_api_schema_makes_leave_required_and_the_input_without_hop_is_still_accepted():
    from commandpilot.llm.gateway.schema import api_schema
    from commandpilot.parts.next_step.part import NextStepReply

    schema = api_schema(NextStepReply)
    assert "leave" in schema["required"] and "default" not in schema["properties"]["leave"]
    part = load_part_by_name(PRODUCT, PART)
    assert part.input_model.model_validate(input_of()).hop == ""


@pytest.mark.parametrize("bad", ["yes", "true", 1])
def test_leave_accepts_only_a_real_boolean(tmp_path: Path, bad):
    result, _client, _ = run_with(tmp_path, fixed_response({**plan("ls"), "leave": bad}), input_of())
    assert isinstance(result, PartHalted) and result.reason == STOP_FAILED
