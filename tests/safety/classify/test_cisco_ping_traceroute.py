"""Cisco IOS の ping・traceroute は、宛先つきの形だけ読み取り（決定者の決定 2026-11-20。実験室 L2 の EXP-0022）。値はすべて架空。"""

from __future__ import annotations

import pytest

from tests.safety.classify.support import C, R, U, run_cisco


@pytest.mark.parametrize(
    "line",
    [
        "ping 192.0.2.12",
        "ping 192.0.2.12 source Vlan10 repeat 5",
        "ping 192.0.2.12 source 192.0.2.11 repeat 3 size 1500 df-bit",
        "ping core1.example.net",
        "traceroute 192.0.2.12",
        "traceroute 192.0.2.12 source 192.0.2.11 probe 1",
        "traceroute 192.0.2.12 numeric timeout 2",
        "PING 192.0.2.12",
        "ping 192.0.2.12 | include Success",
    ],
)
def test_ping_and_traceroute_with_a_target_are_read(line: str) -> None:
    result = run_cisco(line)
    assert result.category is R and result.marks == (), line


@pytest.mark.parametrize(
    "line",
    [
        "ping",  # 宛先を対話で聞く拡張モード
        "traceroute",
        "ping ip",  # プロトコルを選ぶと、宛先を対話で聞く
        "ping ipv6",
        "ping vrf MGMT 192.0.2.12",  # VRF つきは今は判定役へ
        "traceroute vrf MGMT 192.0.2.12",
        "pi 192.0.2.12",  # 縮めた形は当てない
        "trace 192.0.2.12",
    ],
)
def test_other_forms_stay_unknown_for_the_judge(line: str) -> None:
    result = run_cisco(line)
    assert result.category is U and result.judge_eligible, line


def test_in_config_mode_it_is_a_change_as_every_line_is() -> None:
    assert run_cisco("ping 192.0.2.12", "config").category is C


def test_a_redirect_to_a_file_is_not_read() -> None:
    assert run_cisco("ping 192.0.2.12 | redirect flash:x").category is not R
