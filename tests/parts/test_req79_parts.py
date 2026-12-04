"""部品 intake（版 5）・next_step（版 9）：乗り込める機器の一覧と、依頼の機器（REQ-79）。偽の LLM だけを使う（本物の LLM・外のネットワークには接続しない）。値は架空。

見る：一覧は名前・機種・ホストの区切りで届く（無ければ区切りを付けない）／名前とホストは値として関所の伏せ字を通る／「調べる機器の名前」を整える（空白・制御文字・長さ）／
欄の無い古い答えも読める／ログ向けの答えの型には欄が無い／次の一手の「乗り込み」の区切りが、今の1行の後ろに依頼の機器・一覧・「ほかに N 台」を続ける／版が上がり、版の記録が合っている。
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from commandpilot.llm.gateway.fake import fixed_response
from commandpilot.parts.loader import load_part_by_name
from commandpilot.parts.lock import check_lock
from commandpilot.parts.runtime import PartDone
from commandpilot.parts.spec import PRODUCT_PARTS_DIR, PartPlaces
from tests.flows.helpers import blocks_of
from tests.parts import test_intake as intake_tests
from tests.parts import test_next_step as next_tests

PRODUCT = PartPlaces()
DEVICES = [
    {"name": "Ubuntu", "platform": "Linux", "host": "192.0.2.30"},
    {"name": "core-rtr1", "platform": "Cisco IOS", "host": "192.0.2.40"},
    {"name": "Console1", "platform": "Linux", "host": "シリアル"},
]
HOP_IN = "機器一覧にある別の機器へ1段だけ乗り込めます。今いる機器：C1000"


def intake_input(**more) -> dict:
    return {**intake_tests.input_of(targets=("C1000",), text="Ubuntu へ SSH して調べてください。"), **more}


def next_input(**more) -> dict:
    return next_tests.input_of(hop=HOP_IN, **more)


# --- 依頼の整理（版 5） ---


def test_the_intake_gets_the_list_as_a_block_of_names_platforms_and_hosts(tmp_path: Path):
    _result, client, _ = intake_tests.run_with(tmp_path, fixed_response(intake_tests.reply(["条件。"])), intake_input(hop_devices=DEVICES, hop_devices_omitted=3))
    sources = blocks_of(client.prompts[0])
    assert list(sources) == ["利用者の文", "対象", "乗り込める機器"]
    assert sources["乗り込める機器"] == (
        "名前（機種・ホスト）\n- Ubuntu（Linux・192.0.2.30）\n- core-rtr1（Cisco IOS・192.0.2.40）\n- Console1（Linux・シリアル）\nほかに 3 台"
    )


def test_the_intake_has_no_block_without_the_list(tmp_path: Path):
    _result, client, _ = intake_tests.run_with(tmp_path, fixed_response(intake_tests.reply(["条件。"])), intake_input())
    assert "乗り込める機器" not in blocks_of(client.prompts[0])


def test_the_names_and_hosts_in_the_list_are_values_the_gateway_masks_one_by_one(tmp_path: Path):
    secret = "password=abc12345xyz"
    devices = [{"name": secret, "platform": "Linux", "host": "192.0.2.50"}]
    _result, client, _ = intake_tests.run_with(tmp_path, fixed_response(intake_tests.reply(["条件。"])), intake_input(hop_devices=devices))
    assert "abc12345xyz" not in client.prompts[0]


def test_the_target_device_is_returned_cleaned(tmp_path: Path):
    answer = {**intake_tests.reply(["条件。"]), "target_device": "  Ubuntu  "}
    result, _client, _ = intake_tests.run_with(tmp_path, fixed_response(answer), intake_input(hop_devices=DEVICES))
    assert isinstance(result, PartDone) and result.output.target_device == "Ubuntu"


def test_a_bad_target_device_becomes_empty(tmp_path: Path):
    for number, bad in enumerate(("Ubu\nntu", "x" * 201, "Ubu\x00ntu", "   ")):
        answer = {**intake_tests.reply(["条件。"]), "target_device": bad}
        result, _client, _ = intake_tests.run_with(tmp_path / str(number), fixed_response(answer), intake_input(hop_devices=DEVICES))
        assert isinstance(result, PartDone) and result.output.target_device == ""


def test_an_old_answer_without_the_target_device_is_read_as_empty(tmp_path: Path):
    old = intake_tests.reply(["条件。"])
    assert "target_device" not in old
    result, _client, _ = intake_tests.run_with(tmp_path, fixed_response(old), intake_input())
    assert isinstance(result, PartDone) and result.output.target_device == "" and result.output.conditions[0].id == "C1"


def test_the_device_reply_types_have_the_target_device_field_and_the_log_ones_do_not(tmp_path: Path):
    for can_ask in (True, False):
        _r, _c, requests = intake_tests.run_with(tmp_path / f"d{can_ask}", fixed_response(intake_tests.reply(["条件。"])), {**intake_input(), "can_ask": can_ask})
        assert "target_device" in requests[0].reply_model.model_fields
        _r, _c, requests = intake_tests.run_with(
            tmp_path / f"s{can_ask}", fixed_response(intake_tests.reply(["条件。"])), {**intake_input(), "can_ask": can_ask, "can_search": True}
        )
        assert "target_device" in requests[0].reply_model.model_fields
        logs = {"user_text": "502 を調べてください。", "target_kind": "log", "targets": ["a.log"], "can_ask": can_ask}
        _r, _c, requests = intake_tests.run_with(tmp_path / f"l{can_ask}", fixed_response(intake_tests.reply(["条件。"])), logs)
        assert "target_device" not in requests[0].reply_model.model_fields


def test_the_intake_instruction_explains_the_list_and_the_target_device():
    instruction = load_part_by_name(PRODUCT, "intake").spec.instruction
    assert "「乗り込める機器」" in instruction and "target_device" in instruction and "空の文字" in instruction


# --- 次の一手（版 9） ---


def test_the_hop_block_continues_the_one_line_with_the_target_the_list_and_the_omitted_count(tmp_path: Path):
    value = next_input(hop_devices=DEVICES, hop_devices_omitted=2, target_device="Ubuntu")
    _result, client, _ = next_tests.run_with(tmp_path, fixed_response(next_tests.plan("ssh Ubuntu")), value)
    block = blocks_of(client.prompts[0])["乗り込み"]
    assert block == (
        f"{HOP_IN}\n依頼の機器：Ubuntu\n乗り込める機器：名前（機種・ホスト）\n"
        "- Ubuntu（Linux・192.0.2.30）\n- core-rtr1（Cisco IOS・192.0.2.40）\n- Console1（Linux・シリアル）\nほかに 2 台"
    )


def test_the_hop_block_is_the_same_as_before_without_the_list_and_the_target(tmp_path: Path):
    _result, client, _ = next_tests.run_with(tmp_path, fixed_response(next_tests.plan("ls")), next_input())
    assert blocks_of(client.prompts[0])["乗り込み"] == HOP_IN


def test_the_target_alone_and_the_list_alone_are_shown(tmp_path: Path):
    _r, client, _ = next_tests.run_with(tmp_path / "a", fixed_response(next_tests.plan("ls")), next_input(target_device="Ubuntu"))
    assert blocks_of(client.prompts[0])["乗り込み"] == f"{HOP_IN}\n依頼の機器：Ubuntu"
    _r, client, _ = next_tests.run_with(tmp_path / "b", fixed_response(next_tests.plan("ls")), next_input(hop_devices=DEVICES[:1]))
    assert blocks_of(client.prompts[0])["乗り込み"] == f"{HOP_IN}\n乗り込める機器：名前（機種・ホスト）\n- Ubuntu（Linux・192.0.2.30）"


def test_no_hop_block_without_the_code_text_even_with_a_list(tmp_path: Path):
    _r, client, _ = next_tests.run_with(tmp_path, fixed_response(next_tests.plan("ls")), next_tests.input_of(hop_devices=DEVICES))
    assert "乗り込み" not in blocks_of(client.prompts[0])


def test_the_list_values_in_the_next_step_are_masked(tmp_path: Path):
    devices = [{"name": "password=abc12345xyz", "platform": "Linux", "host": "192.0.2.50"}]
    _r, client, _ = next_tests.run_with(tmp_path, fixed_response(next_tests.plan("ls")), next_input(hop_devices=devices, target_device="password=abc12345xyz"))
    assert "abc12345xyz" not in client.prompts[0]


def test_the_next_step_instruction_explains_the_requested_device_and_the_names_of_the_list():
    instruction = load_part_by_name(PRODUCT, "next_step").spec.instruction
    assert "「依頼の機器：<名前>」" in instruction and "ssh <一覧の名前>" in instruction and "telnet <一覧の名前>" in instruction
    assert "一覧の名前を選択肢にして" in instruction


def test_the_next_step_proposes_ssh_to_the_requested_device(tmp_path: Path):
    value = next_input(hop_devices=DEVICES, target_device="Ubuntu")
    result, _client, _ = next_tests.run_with(tmp_path, fixed_response(next_tests.plan("ssh Ubuntu")), value)
    assert isinstance(result, PartDone) and [item.command for item in result.output.commands] == ["ssh Ubuntu"]


# --- 版の記録 ---


def test_the_versions_are_raised_and_the_lock_matches():
    lock = tomllib.loads((PRODUCT_PARTS_DIR / "versions.lock").read_text(encoding="utf-8"))
    intake = tomllib.loads((PRODUCT_PARTS_DIR / "intake" / "part.toml").read_text(encoding="utf-8"))
    step = tomllib.loads((PRODUCT_PARTS_DIR / "next_step" / "part.toml").read_text(encoding="utf-8"))
    assert intake["version"] == 8 and step["version"] == 12
    assert "8" in lock["parts"]["intake"] and "12" in lock["parts"]["next_step"]
    assert lock["parts"]["intake"]["4"]["prompt_sha256"] == "bdc35e158e1fb061e988999291a2fec3e1618913fc6576b5ded38ceb45657e0e"  # 前の版の記録は変わらない
    assert check_lock(PRODUCT) == []
