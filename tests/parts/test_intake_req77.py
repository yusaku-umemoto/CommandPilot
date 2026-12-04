"""部品 intake「依頼の整理」の版 6（REQ-77）：完了の条件は、依頼が聞いたことだけにする（依頼に無い基本情報を足さない）。
「IP アドレスを調べて」の例（case09）で、条件が IP の1件だけになる。

偽の LLM だけを使う（本物の LLM・外のネットワークには接続しない）。値はすべて架空。
"""

from __future__ import annotations

from pathlib import Path

from commandpilot.llm.gateway.fake import fixed_response
from commandpilot.parts.loader import load_part_by_name
from commandpilot.parts.runtime import PartDone
from tests.parts.test_intake import PART, PRODUCT, input_of, load_case, run_with


def test_the_version_is_8_and_the_instruction_says_to_keep_the_conditions_to_what_the_request_asked():
    part = load_part_by_name(PRODUCT, PART)
    instruction = part.spec.instruction
    assert part.spec.version == 8
    assert "聞いたことだけ" in instruction
    assert "基本情報" in instruction and "稼働時間" in instruction and "ディスク" in instruction  # 足さないものの例
    assert "IP アドレスを調べて" in instruction and "1件だけ" in instruction  # 例


def test_the_ip_address_case_has_one_condition_about_the_ip_address_only(tmp_path: Path):
    case = load_case("case09_device_ip_address_only")
    assert case["input"]["user_text"] == "web01 の IP アドレスを調べて"
    result, _client, _requests = run_with(tmp_path, fixed_response(case["fake_response"]), case["input"])
    assert isinstance(result, PartDone)
    assert [item.text for item in result.output.conditions] == ["web01 に設定されている IP アドレスがわかっている。"]
    text = " ".join(item.text for item in result.output.conditions)
    assert "稼働時間" not in text and "ディスク" not in text and "メモリ" not in text  # 依頼に無い基本情報の条件は足さない


def test_the_input_still_takes_the_plain_user_text(tmp_path: Path):
    assert input_of(text="IP アドレスを調べて")["user_text"] == "IP アドレスを調べて"
