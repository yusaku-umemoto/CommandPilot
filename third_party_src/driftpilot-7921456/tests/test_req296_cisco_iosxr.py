"""REQ-296 / ADR-0211 決定 1〜6: Cisco IOS-XR の閉じの語・開き直した塊・`ipv4` の行・伏せる穴 3 つ。

架空の config は `tests/fixtures/req296_iosxr/`。アドレスは RFC 5737 と 2001:db8::/32 だけ。鍵・コミュニティの値は
`EXAMPLEONLY<n>`。値が出てはいけない検査は、真偽を assert の外で計算し、失敗の文に値を出さない。窓は開かない。AI は呼ばない。
"""

from pathlib import Path

import pytest

from driftpilot.config_parser import parse_config, top_level_merged_lines
from driftpilot.config_parser.iosxr import prepare_iosxr
from driftpilot.diff_engine import SafetyWarning, compare_configs
from driftpilot.diff_engine.types import DuplicateLineError
from driftpilot.llm_analyzer.mask_patterns import GATE_HEAD_SCOPES, GATE_HEADS, validate_gate_heads
from driftpilot.llm_analyzer.masking import Masker, gate_head
from driftpilot.llm_analyzer.payload import build_payload
from driftpilot import messages, messages_en

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "req296_iosxr"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


MINIMAL = _read("minimal.txt")
CLOSING = _read("closing.txt")
UNINDENTED = _read("unindented_body.txt")
MERGE = _read("merge.txt")
IPV4 = _read("ipv4.txt")
IOS_DUPLICATE = _read("ios_duplicate.txt")
SECRETS = _read("secrets.txt")
MIXED = _read("mixed.txt")


def _unparsed(text: str) -> list[tuple[str, ...]]:
    return parse_config(text)["unparsed"]


def _sent_text(before: str, after: str, include_after_text: bool) -> str:
    payload = build_payload(
        structured=compare_configs(before, after),
        raw=None,
        show=None,
        before_lines=before.splitlines(),
        after_lines=after.splitlines(),
        masker=Masker(),
        max_diffs=500,
        include_after_text=include_after_text,
    )
    assert payload is not None
    return payload.body + ("\n" + payload.after_text.body if include_after_text else "")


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


@pytest.mark.parametrize("include_after_text", [False, True])
def test_the_xr_holes_leave_no_value_in_the_sent_text(include_after_text: bool) -> None:
    text = _sent_text(MINIMAL, SECRETS, include_after_text)
    leaked = "EXAMPLEONLY" in text
    assert not leaked


# --- 2. 閉じの語(§3) ---


def test_closing_words_are_removed_and_the_config_is_read() -> None:
    ir = parse_config(CLOSING)
    unparsed = ir["unparsed"]
    closers = [path for path in unparsed if path[-1] in ("end-policy", "end-set")]
    assert closers == []
    assert ("route-policy RP-IN", "if destination in PS-1 then", "pass") in unparsed
    assert ("route-policy RP-IN2", "if destination in PS-2 then", "drop") in unparsed
    assert ("prefix-set PS-1", "192.0.2.0/24,") in unparsed
    assert ("extcommunity-set rt RT-2", "64500:2") in unparsed


def test_a_changed_body_line_shows_at_its_position() -> None:
    changed = CLOSING.replace("    pass", "    drop", 1)
    result = compare_configs(CLOSING, changed)
    names = {(d["op"], d["name"]) for d in result.diffs}
    assert ("removed", "route-policy RP-IN > if destination in PS-1 then > pass") in names
    assert ("added", "route-policy RP-IN > if destination in PS-1 then > drop") in names
    assert result.warnings == [] or all(w.kind != "duplicate_line" for w in result.warnings)


# --- 3. 本文に字下げの無い塊(§3) ---


def test_an_unindented_body_is_indented_by_one() -> None:
    unparsed = _unparsed(UNINDENTED)
    assert ("route-policy RP-OUT", "if destination in PS-1 then", "set local-preference 200") in unparsed
    assert ("route-policy RP-OUT", "endif") in unparsed
    assert ("route-policy RP-OUT2", "if destination in PS-1 then", "set local-preference 300") in unparsed
    assert ("route-policy RP-OUT2", "endif") in unparsed
    top = [path for path in unparsed if len(path) == 1]
    assert ("endif",) not in top
    assert ("end-policy",) not in top


def test_an_unindented_policy_map_is_one_block() -> None:
    ir = parse_config(UNINDENTED)
    policy = ir["qos"]["policy_maps"]
    prep = prepare_iosxr(UNINDENTED)
    lines = prep.text.splitlines()
    start = lines.index("policy-map PM-1")
    assert lines[start : start + 3] == ["policy-map PM-1", " class CM-1", "  police rate 10 mbps"]
    assert "end-policy-map" not in prep.text
    assert "PM-1" in policy


def test_an_indented_body_is_left_as_it_is() -> None:
    prep = prepare_iosxr(CLOSING)
    lines = prep.text.splitlines()
    start = lines.index("route-policy RP-IN")
    assert lines[start : start + 4] == [
        "route-policy RP-IN",
        "  if destination in PS-1 then",
        "    pass",
        "  endif",
    ]


# --- 4. 塊にしない形(§3) ---


def test_an_unclosed_heading_is_not_a_block() -> None:
    text = "route-policy RP-X\npass\nprefix-set PS-2\n  192.0.2.0/24\nend-set\n"
    prep = prepare_iosxr(text)
    # route-policy は塊でないので、本文は字下げされず、最上位の行のまま残る
    assert prep.text.splitlines() == ["route-policy RP-X", "pass", "prefix-set PS-2", "  192.0.2.0/24"]
    assert ("pass",) in _unparsed(text)
    assert ("prefix-set PS-2", "192.0.2.0/24") in _unparsed(text)


def test_a_policy_map_closed_by_an_indented_word_is_unchanged() -> None:
    text = "hostname xr-test1\npolicy-map PM-2\n class CM-2\n  police rate 5 mbps\n end-policy-map\n"
    prep = prepare_iosxr(text)
    assert prep.text == text
    assert not prep.iosxr
    assert "PM-2" in parse_config(text)["qos"]["policy_maps"]


def test_a_closing_word_is_not_a_heading() -> None:
    # 見出しが無いまま `end-set` が 2 つ続いても、対にならず、そのまま
    text = "end-set\nend-set\n"
    assert prepare_iosxr(text).text == text


def test_another_heading_before_the_closing_word_cancels_the_pair() -> None:
    text = "route-policy RP-A\n  pass\nroute-policy RP-B\n  drop\nend-policy\n"
    prep = prepare_iosxr(text)
    # RP-A は塊でなく、RP-B は塊。閉じの語は 1 つだけ消える
    assert prep.text.splitlines() == ["route-policy RP-A", "  pass", "route-policy RP-B", "  drop"]


# --- 5. XR の見立て・まとめ・知らせ(§4・§5) ---


def test_reopened_blocks_are_merged_and_read() -> None:
    ir = parse_config(MERGE)
    gi = ir["interfaces"]["GigabitEthernet0/0/0/0"]
    assert str(gi["ip_address"]) == "192.0.2.1/24"
    assert gi["description"] == "uplink"
    assert gi["ip_options"] == ["ipv4 mtu 9000"]
    assert top_level_merged_lines(MERGE) == (12, 15)


def test_the_merge_is_reported_with_line_numbers_only() -> None:
    result = compare_configs(MINIMAL, MERGE)
    merged = [w for w in result.warnings if w.kind == "top_level_merged"]
    assert len(merged) == 1
    warning = merged[0]
    assert warning.side == "after"
    assert warning.category is None
    assert warning.detail == {"lines": [12, 15], "count": 2}
    for text in (messages.warning_message(warning), messages_en.warning_message(warning)):
        leaked = any(word in text for word in ("GigabitEthernet", "exec-timeout", "192.0.2"))
        assert not leaked
    assert "12・15 行目" in messages.warning_message(warning)
    assert "2 か所" in messages.warning_message(warning)


def test_the_merge_warning_comes_before_the_duplicate_warning() -> None:
    text = MERGE + "interface GigabitEthernet0/0/0/0\n ipv4 mtu 9000\n"
    result = compare_configs(MINIMAL, text)
    kinds = [w.kind for w in result.warnings]
    assert "top_level_merged" in kinds and "duplicate_line" in kinds
    assert kinds.index("top_level_merged") < kinds.index("duplicate_line")


def test_no_warning_when_nothing_is_merged() -> None:
    result = compare_configs(MINIMAL, CLOSING)
    assert all(w.kind != "top_level_merged" for w in result.warnings)


# --- 6. 見立てない config は今のまま ---


def test_an_ios_config_with_a_reopened_block_still_stops() -> None:
    with pytest.raises(DuplicateLineError):
        compare_configs(MINIMAL, IOS_DUPLICATE)
    assert top_level_merged_lines(IOS_DUPLICATE) == ()


def test_a_config_without_xr_marks_is_returned_as_it_is() -> None:
    text = "hostname sw1\ninterface Vlan10\n ip address 192.0.2.1 255.255.255.0\n"
    prep = prepare_iosxr(text)
    assert prep.text is text
    assert not prep.iosxr and prep.merged_lines == ()


# --- 7. 見立ての手がかり ---


@pytest.mark.parametrize(
    ("text", "lines"),
    [
        ("!! IOS XR Configuration 7.9.1\nhostname xr-test1\nline default exec-timeout 0 0\nline default exec-timeout 0 0\n", (4,)),
        ("interface Bundle-Ether10\n no shutdown\ninterface Bundle-Ether10\n mtu 9000\n", (3,)),
        ("interface MgmtEth0/RP0/CPU0/0\n no shutdown\ninterface MgmtEth0/RP0/CPU0/0\n mtu 9000\n", (3,)),
        ("interface preconfigure Bundle-Ether20\n no shutdown\ninterface preconfigure Bundle-Ether20\n", (3,)),
        ("interface GigabitEthernet0/0/0/9\n no shutdown\ninterface GigabitEthernet0/0/0/9\n mtu 9000\n", ()),
        ("hostname xr-test1\nhostname xr-test1\n", ()),
        # 閉じの語の行を消しても、行番号はもとの本文のまま
        ("prefix-set PS-1\n  192.0.2.0/24\nend-set\nhostname xr-test1\nhostname xr-test1\n", (5,)),
    ],
    ids=["banner", "bundle", "mgmt", "preconfigure", "plain-interface", "plain-hostname", "closing-word"],
)
def test_each_xr_mark_turns_the_merge_on(text: str, lines: tuple[int, ...]) -> None:
    assert top_level_merged_lines(text) == lines
    parse_config(text) if lines else None


def test_a_name_with_a_cpu_location_is_an_xr_mark() -> None:
    text = "interface TenGigE0/1/CPU0/4\n no shutdown\ninterface TenGigE0/1/CPU0/4\n mtu 9000\n"
    assert top_level_merged_lines(text) == (3,)


def test_merged_children_keep_their_order() -> None:
    text = "interface MgmtEth0/RP0/CPU0/0\n ipv4 mtu 1500\n!\ninterface MgmtEth0/RP0/CPU0/0\n ipv4 point-to-point\n"
    prep = prepare_iosxr(text)
    assert prep.text.splitlines()[0] == "interface MgmtEth0/RP0/CPU0/0"
    assert prep.text.splitlines()[1:3] == [" ipv4 mtu 1500", "!"]
    assert prep.text.splitlines()[3] == " ipv4 point-to-point"
    assert prep.text.endswith("\n") and prep.merged_lines == (4,)


def test_the_trailing_newline_follows_the_original() -> None:
    body = "prefix-set PS-1\n  192.0.2.0/24\nend-set\nhostname xr-test1"
    assert not prepare_iosxr(body).text.endswith("\n")
    assert prepare_iosxr(body + "\n").text.endswith("\n")


def test_the_warning_text_shows_ten_line_numbers_at_most() -> None:
    few = SafetyWarning("top_level_merged", "before", None, {"lines": [3, 5], "count": 2})
    many = SafetyWarning("top_level_merged", "after", None, {"lines": list(range(2, 14)), "count": 12})
    ja_few, ja_many = messages.warning_message(few), messages.warning_message(many)
    en_few, en_many = messages_en.warning_message(few), messages_en.warning_message(many)
    assert ja_few == "変更前の最上位で、同じ見出し・同じ行が 2 か所にありました（3・5 行目）。機器と同じく 1 つにまとめて比べました。"
    assert "（2・3・4・5・6・7・8・9・10・11ほか 行目）" in ja_many and "12 か所" in ja_many
    assert "12" not in ja_many.split("（")[1]
    assert "lines 3, 5" in en_few and "2 places" in en_few
    assert "2, 3, 4, 5, 6, 7, 8, 9, 10, 11, and others" in en_many and "12 places" in en_many
    assert "12, 13" not in en_many


# --- 8. ipv4 の行(§6) ---


def test_ipv4_address_lines_are_read_into_the_ip_fields() -> None:
    interfaces = parse_config(IPV4)["interfaces"]
    gi = interfaces["GigabitEthernet0/0/0/0"]
    assert str(gi["ip_address"]) == "192.0.2.1/24"
    assert [str(a) for a in gi["secondary_addresses"]] == ["192.0.2.129/25"]
    assert gi["ip_options"] == ["ipv4 mtu 9000", "ipv4 point-to-point", "ipv4 unreachables disable"]
    assert str(interfaces["GigabitEthernet0/0/0/2"]["ip_address"]) == "198.51.100.1/31"
    assert str(interfaces["Loopback0"]["ip_address"]) == "203.0.113.1/32"
    assert interfaces["GigabitEthernet0/0/0/1"]["address_mode"] == "unnumbered Loopback0"
    assert interfaces["MgmtEth0/RP0/CPU0/0"]["address_mode"] == "dhcp"


def test_ipv4_lines_with_other_words_are_not_read() -> None:
    unparsed = _unparsed(IPV4)
    base = "interface GigabitEthernet0/0/0/0"
    assert (base, "ipv4 address 192.0.2.5 255.255.255.0 route-tag 5") in unparsed
    assert (base, "ipv4 access-group ACL-1 ingress") in unparsed
    # 読めた行は未解釈に入らない
    assert (base, "ipv4 mtu 9000") not in unparsed
    assert (base, "ipv4 address 192.0.2.1 255.255.255.0") not in unparsed


def test_a_changed_address_shows_as_an_ip_address_difference() -> None:
    changed = IPV4.replace("192.0.2.1 255.255.255.0", "192.0.2.2 255.255.255.0", 1)
    result = compare_configs(IPV4, changed)
    ip_diffs = [d for d in result.diffs if d["category"] == "interfaces" and d["path"] == ("ip_address",)]
    assert ip_diffs


@pytest.mark.parametrize(
    ("line", "field"),
    [
        ("ipv4 address dhcp-client-options x", None),
        ("ipv4 address dhcp client-id", "address_mode"),
        ("ipv4 address 192.0.2.1/33", None),
        ("ipv4 address 192.0.2.1 255.255.255.0 secondary", "secondary_addresses"),
        ("no ipv4 redirects", "ip_options"),
        ("ipv4 verify unicast source reachable-via rx", "ip_options"),
        ("ipv4 flowspec disable", "ip_options"),
        ("ipv4 directed-broadcast", "ip_options"),
        ("ipv4 helper-address 192.0.2.50", None),
    ],
)
def test_ipv4_edge_forms(line: str, field: str | None) -> None:
    text = f"interface GigabitEthernet0/0/0/0\n {line}\n"
    ir = parse_config(text)
    unparsed = ("interface GigabitEthernet0/0/0/0", line) in ir["unparsed"]
    assert unparsed == (field is None)


@pytest.mark.parametrize(
    ("line", "field"),
    [
        ("ipv4 address dhcp", "address_mode"),
        ("ipv4 unnumbered Loopback0", "address_mode"),
        ("ipv4 address 192.0.2.129/25 secondary", "secondary_addresses"),
        ("ipv4 address 192.0.2.1/24", "ip_address"),
        ("ipv4 address 192.0.2.129 255.255.255.128 secondary", "secondary_addresses"),
        ("ipv4 address 192.0.2.1 255.255.255.0", "ip_address"),
    ],
    ids=["dhcp", "unnumbered", "prefix-secondary", "prefix", "secondary", "mask"],
)
def test_ipv4_lines_with_children_are_left_unparsed(line: str, field: str) -> None:
    heading = "interface GigabitEthernet0/0/0/0"
    with_child = f"{heading}\n {line}\n  child-option EXAMPLEONLY1\n"
    ir = parse_config(with_child)
    interface = ir["interfaces"]["GigabitEthernet0/0/0/0"]
    empty = [] if field == "secondary_addresses" else None
    left_unread = interface[field] == empty
    kept = (heading, line) in ir["unparsed"]
    assert left_unread
    assert kept
    # 子を持たない同じ行は、今のとおり読む
    alone = parse_config(f"{heading}\n {line}\n")["interfaces"]["GigabitEthernet0/0/0/0"]
    read = alone[field] != empty
    assert read


def test_ipv4_outside_an_interface_is_unchanged() -> None:
    text = "foo-block\n ipv4 address 192.0.2.1 255.255.255.0\n"
    ir = parse_config(text)
    assert ("foo-block", "ipv4 address 192.0.2.1 255.255.255.0") in ir["unparsed"]


# --- 9. 送る側に緩めないこと ---


def _fixture_positions(text: str) -> list[tuple[str, tuple[str, ...]]]:
    """前処理の前の位置(字下げで祖先をたどる)。行は空白を 1 つにまとめる。`!` と空の行は除く。"""
    out: list[tuple[str, tuple[str, ...]]] = []
    stack: list[tuple[int, str]] = []
    for raw in text.splitlines():
        body = " ".join(raw.split())
        if not body or body == "!":
            continue
        indent = len(raw) - len(raw.lstrip())
        while stack and stack[-1][0] >= indent:
            stack.pop()
        out.append((body, tuple(t for _, t in stack)))
        stack.append((indent, body))
    return out


@pytest.mark.parametrize("include_after_text", [False, True])
@pytest.mark.parametrize("before", [MINIMAL, "hostname xr-test1\nline default exec-timeout 0 0\n"], ids=["minimal", "near-empty"])
def test_the_mixed_config_leaks_no_secret_value(before: str, include_after_text: bool) -> None:
    text = _sent_text(before, MIXED, include_after_text)
    leaked = "EXAMPLEONLY" in text
    assert not leaked


@pytest.mark.parametrize("include_after_text", [False, True])
def test_no_line_judged_not_plain_before_preprocessing_is_sent(include_after_text: bool) -> None:
    text = _sent_text(MINIMAL, MIXED, include_after_text)
    masker = Masker()
    checked = 0
    for body, ancestors in _fixture_positions(MIXED):
        if masker.judge_alone(body, ancestors).decision == "plain":
            continue
        checked += 1
        appears = body in text.splitlines() or any(body in line for line in text.splitlines())
        assert not appears, "前処理の前の位置で送らない・伏せる行の内容が、送る文に出ています"
    assert checked >= 10


def test_the_route_policy_community_line_stays_unsent() -> None:
    line = "set community (64500:100) additive"
    top = Masker().judge_alone(line)
    inside = Masker().judge_alone(line, ("route-policy RP-SET",))
    assert top.decision != "plain" and inside.decision != "plain"
