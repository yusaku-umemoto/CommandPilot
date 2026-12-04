"""DriftPilot（5f29506）の tests/test_req296_cisco_iosxr.py からの写し（伏せ字の部分だけ）。
REQ-296 / ADR-0211: Cisco IOS-XR の伏せる穴 3 つ（GH-22〜24）。

写さなかったテスト：config の読み取り・比較・送信文の組み立て（DriftPilot の config_parser・diff_engine・payload）と、
架空の config のファイル（tests/fixtures/req296_iosxr/）を使うもの。値は `EXAMPLEONLY<n>`。AI は呼ばない。
"""

import pytest

from commandpilot.safety.masking.mask_patterns import GATE_HEAD_SCOPES, GATE_HEADS, validate_gate_heads
from commandpilot.safety.masking.masking import Masker, gate_head


# --- 1. 伏せる穴(§2) ---

HOLE_CASES = [
    ("host 192.0.2.14 traps version 2c encrypted EXAMPLEONLY1", ("snmp-server vrf MGMT",), "GH-22"),
    ("host 192.0.2.15 traps EXAMPLEONLY2 udp-port 1062", ("snmp-server vrf MGMT",), "GH-22"),
    (
        "text-authentication EXAMPLEONLY3",
        ("router vrrp", "interface GigabitEthernet0/0/0/2", "address-family ipv4", "vrrp 1"),
        "GH-23",
    ),
    ("vrrp 1 text-authentication EXAMPLEONLY4", ("interface GigabitEthernet0/0/0/2",), "GH-23"),
    ("snmp-server community-map EXAMPLEONLY5 context CTX1", (), "GH-24"),
    ("snmp mib community-map EXAMPLEONLY6 context CTX1", (), "GH-24"),
]


@pytest.mark.parametrize(("line", "ancestors", "head"), HOLE_CASES, ids=[c[2] + "-" + str(n) for n, c in enumerate(HOLE_CASES)])
def test_the_xr_holes_are_not_sent(line: str, ancestors: tuple[str, ...], head: str) -> None:
    judged = Masker().judge(line, ancestors)
    unsent = judged.decision != "plain" and judged.text is None
    leaked = "EXAMPLEONLY" in (judged.text or "") or "EXAMPLEONLY" in (judged.shape or "")
    found = gate_head(line, ancestors)
    assert unsent and not leaked
    assert found == head


def test_the_snmp_vrf_host_head_needs_the_scope() -> None:
    line = "host 192.0.2.14 traps version 2c encrypted EXAMPLEONLY1"
    inside = gate_head(line, ("snmp-server vrf MGMT",))
    outside = gate_head(line, ("router bgp 64500",))
    # 場所の条件を見ない形(かたまりの判定)では当たる
    unscoped = gate_head(line)
    assert inside == "GH-22"
    assert outside is None
    assert unscoped == "GH-22"
    assert GATE_HEAD_SCOPES["GH-22"] == "snmp-server vrf"


def test_the_v3_host_line_is_left_out_of_the_head() -> None:
    line = "host 192.0.2.16 traps version 3 priv user1"
    ancestors = ("snmp-server vrf MGMT",)
    found = gate_head(line, ancestors)
    # GH-22 が当たらないので、今の判定(場所を変えても同じ)のまま
    same = Masker().judge(line, ancestors).decision == Masker().judge(line, ("other",)).decision
    assert found is None
    assert same


def test_the_top_level_snmp_host_is_still_masked_and_sent() -> None:
    judged = Masker().judge("snmp-server host 192.0.2.13 traps version 2c EXAMPLEONLY7")
    masked = judged.decision == "mask" and judged.text is not None
    leaked = "EXAMPLEONLY" in (judged.text or "")
    assert masked
    assert not leaked


@pytest.mark.parametrize(
    ("line", "ancestors"),
    [("host 192.0.2.17", ("object network OBJ-1",)), ("host 192.0.2.18", ("object-group network OG-1",))],
)
def test_the_object_host_lines_do_not_match_a_head(line: str, ancestors: tuple[str, ...]) -> None:
    assert gate_head(line, ancestors) is None
    assert gate_head(line) is None


def test_the_new_heads_are_in_the_table_and_valid() -> None:
    validate_gate_heads(GATE_HEADS)
    ids = [head_id for head_id, _ in GATE_HEADS]
    # GH-25・26 は REQ-307 が後ろに足したので、GH-22〜24 がこの順で続いて並んでいることを確かめる
    start = ids.index("GH-22")
    assert ids[start : start + 3] == ["GH-22", "GH-23", "GH-24"]


def test_the_route_policy_community_line_stays_unsent() -> None:
    line = "set community (64500:100) additive"
    top = Masker().judge_alone(line)
    inside = Masker().judge_alone(line, ("route-policy RP-SET",))
    assert top.decision != "plain" and inside.decision != "plain"
