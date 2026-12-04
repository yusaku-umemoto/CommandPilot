"""部品 next_step「次の一手」の版 10（REQ-77）：完了の条件を確かめるのに要らないコマンド（uptime・df・free など）は挙げない。
理由・問いの文は画面で飾らずに出すので、書き方を使わず短い文で書く。「IP アドレスを調べて」の例（case13）で、コマンドは `ip -brief addr` だけ。

偽の LLM だけを使う（本物の LLM・外のネットワークには接続しない）。値はすべて架空。
"""

from __future__ import annotations

from pathlib import Path

from commandpilot.llm.gateway.fake import fixed_response
from commandpilot.parts.loader import load_part_by_name
from commandpilot.parts.runtime import PartDone
from tests.parts.test_next_step import PART, PRODUCT, load_case, run_with


def test_the_version_is_12_and_the_instruction_tells_it_to_ask_only_for_commands_the_conditions_need():
    part = load_part_by_name(PRODUCT, PART)
    instruction = part.spec.instruction
    assert part.spec.version == 12
    assert "完了の条件」を確かめるのに要るものだけ" in instruction
    assert "`uptime`・`df`・`free`" in instruction and "基本情報" in instruction
    assert "画面では飾らずにそのまま出ます" in instruction and "太字" in instruction  # 理由・問いの文は、書き方を使わず短い文で


def test_the_ip_address_case_asks_for_the_ip_command_only(tmp_path: Path):
    case = load_case("case13_ip_address_only")
    assert len(case["input"]["conditions"]) == 1  # 完了の条件は IP の1件だけ
    result, _client, _requests = run_with(tmp_path, fixed_response(case["fake_response"]), case["input"])
    assert isinstance(result, PartDone)
    commands = [item.command for item in result.output.commands]
    assert commands == ["ip -brief addr"]
    assert not {"uptime", "df -h", "free -m"} & set(commands)  # 関係の薄いコマンドは出ない
