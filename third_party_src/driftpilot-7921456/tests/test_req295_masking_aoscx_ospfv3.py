"""REQ-295 / ADR-0210 決定10: AOS-CX の秘密の語と、OSPFv3 の IPsec の鍵の行を判定に回す。

秘密語に `secret-key`・`clearpass-password`・`ciphertext`・`plaintext` を足し、行の頭の形に GH-20・GH-21 を足した。
表に mask の行は足さない(当たった行は送らない)。値はすべて架空(`EXAMPLEONLY…`)。アドレスは RFC 5737 だけ。
失敗の文に値を出さない(真偽は `assert` の外で計算する)。窓は開かない。AI は呼ばない。
"""

import pytest

from driftpilot.core import CompareRequest, SideInput, run_compare
from driftpilot.llm_analyzer import LlmRequest, mask_patterns
from driftpilot.llm_analyzer.mask_patterns import (
    GATE_HEADS,
    MASK_PATTERNS,
    SECRET_WORDS,
    masking_fingerprint,
    validate,
    validate_gate_heads,
)
from driftpilot.llm_analyzer.masking import Masker, gate_head

NEW_WORDS = ["secret-key", "clearpass-password", "ciphertext", "plaintext"]
REQ291_FINGERPRINT = "84e61d9ee3345cd4"

# (行, 祖先, 頭の形の ID。頭の形に当たらない行は None, 値の目印)
UNSENT_CASES = [
    ("radius dyn-authorization client 192.0.2.30 time-window 300 secret-key plaintext EXAMPLEONLY1", (), None, ["EXAMPLEONLY1"]),
    ("radius dyn-authorization client 192.0.2.30 secret-key ciphertext EXAMPLEONLY2 vrf mgmt", (), None, ["EXAMPLEONLY2"]),
    (
        "radius-server host 192.0.2.10 clearpass-username cpuser clearpass-password ciphertext EXAMPLEONLY3",
        (),
        None,
        ["EXAMPLEONLY3"],
    ),
    ("ipv6 ospfv3 authentication ipsec spi 256 sha1 ciphertext EXAMPLEONLY4", ("interface 1/1/1",), "GH-20", ["EXAMPLEONLY4"]),
    ("ipv6 ospf authentication ipsec spi 256 sha1 EXAMPLEONLY5", ("interface GigabitEthernet0/1",), "GH-20", ["EXAMPLEONLY5"]),
    (
        "ipv6 ospf encryption ipsec spi 300 esp aes-cbc 128 EXAMPLEONLY6 sha1 EXAMPLEONLY7",
        (),
        "GH-20",
        ["EXAMPLEONLY6", "EXAMPLEONLY7"],
    ),
    ("ospfv3 1 authentication ipsec spi 256 sha1 EXAMPLEONLY8", (), "GH-20", ["EXAMPLEONLY8"]),
    ("area 0 authentication ipsec spi 256 sha1 ciphertext EXAMPLEONLY9", ("router ospfv3 1",), "GH-21", ["EXAMPLEONLY9"]),
    (
        "area 1 virtual-link 192.0.2.2 encryption ipsec spi 300 esp null sha1 EXAMPLEONLY10",
        (),
        "GH-21",
        ["EXAMPLEONLY10"],
    ),
]
UNSENT_IDS = [case[0].split()[0] + "-" + str(n) for n, case in enumerate(UNSENT_CASES, 1)]


def has_value(text: str | None, values: list[str]) -> bool:
    """値の目印が残ったか。真偽だけ返す(値を失敗の文に出さない)。"""
    return text is not None and any(value in text for value in values)


# --- 1. 送らない側になる ---


@pytest.mark.parametrize("line, ancestors, head, values", UNSENT_CASES, ids=UNSENT_IDS)
def test_the_lines_are_not_sent_and_keep_no_value(line, ancestors, head, values):
    judged = Masker().judge(line, ancestors)
    unsent = judged.decision == "unsent" and judged.text is None
    leaked_text = has_value(judged.text, values)
    leaked_shape = has_value(judged.shape, values)
    assert unsent and not leaked_text and not leaked_shape


@pytest.mark.parametrize("line, ancestors, head, values", UNSENT_CASES, ids=UNSENT_IDS)
def test_the_head_form_is_found_only_for_the_ipsec_lines(line, ancestors, head, values):
    found = gate_head(line, ancestors)
    same = found == head
    assert same, "行の頭の形の ID が期待と違う"


@pytest.mark.parametrize("line, ancestors, head, values", UNSENT_CASES, ids=UNSENT_IDS)
def test_the_record_shape_names_the_head_form_when_one_matches(line, ancestors, head, values):
    judged = Masker().judge(line, ancestors)
    if head is None:
        return
    # 頭の形に当たる行は、秘密語にも当たる行でも、記録の形が頭の形の ID だけになる
    shape = judged.shape or ""
    named = head in shape
    assert named


# --- 2. 今のまま伏せて送る ---


def test_the_mask_rows_still_mask_and_leak_no_value():
    vrrp = Masker().judge(
        "authentication text plaintext EXAMPLEONLY11", ("interface vlan 10", "vrrp 1 address-family ip")
    )
    snmp = Masker().judge("snmp-server host 192.0.2.12 traps version 2c EXAMPLEONLY12")
    # 判定の結果の物(値を含みうる)を assert に渡さない。真偽だけを計算してから確かめる
    vrrp_masked = vrrp.decision == "mask" and vrrp.pattern_id == "MSK-106"
    vrrp_leaked = has_value(vrrp.text, ["EXAMPLEONLY11"]) or has_value(vrrp.shape, ["EXAMPLEONLY11"])
    snmp_masked = snmp.decision == "mask" and snmp.pattern_id == "MSK-101"
    snmp_leaked = has_value(snmp.text, ["EXAMPLEONLY12"]) or has_value(snmp.shape, ["EXAMPLEONLY12"])
    del vrrp, snmp
    assert vrrp_masked
    assert not vrrp_leaked
    assert snmp_masked
    assert not snmp_leaked


# --- 3. 今のまま送る ---


@pytest.mark.parametrize(
    "line",
    [
        "radius dyn-authorization enable",
        "!export-password: default",
        "neighbor 192.0.2.20 send-community extended",
        "ipv6 ospfv3 area 0",
        "vlan access 10",
    ],
)
def test_harmless_lines_are_sent_as_they_are(line):
    judged = Masker().judge(line)
    same = judged.decision == "plain" and judged.text == line
    assert same


# --- 4. 指紋 ---


def test_the_fingerprint_differs_from_req291():
    changed = masking_fingerprint().digest != REQ291_FINGERPRINT
    assert changed


def test_the_fingerprint_changes_when_the_new_heads_are_removed():
    original = mask_patterns.GATE_HEADS
    base = masking_fingerprint()
    try:
        mask_patterns.GATE_HEADS = tuple(item for item in original if item[0] not in ("GH-20", "GH-21"))
        changed = masking_fingerprint()
    finally:
        mask_patterns.GATE_HEADS = original
    assert changed.digest != base.digest


def test_the_new_words_are_inside_the_regexes_that_feed_the_fingerprint():
    import re

    gh15 = dict(GATE_HEADS)["GH-15"]
    present = [re.escape(word) in gh15 for word in NEW_WORDS]
    assert all(present)


# --- 5. 構造化の差分の道でも値を送らない ---


def test_the_structured_dry_run_payload_has_no_value():
    before = "hostname example-sw\n"
    lines = [case[0] for case in UNSENT_CASES]
    after = before + "".join(f"{line}\n" for line in lines)
    llm = run_compare(
        CompareRequest(SideInput(before, "before.txt"), SideInput(after, "after.txt"), mode="structured"),
        llm=LlmRequest(dry_run=True),
    ).llm
    values = [v for case in UNSENT_CASES for v in case[3]]
    leaked = has_value(llm.payload, values)
    assert not leaked


# --- 6. 表の検査と語の並び ---


def test_the_tables_are_valid_and_the_words_and_heads_are_in_order():
    validate(MASK_PATTERNS)
    validate_gate_heads(GATE_HEADS)
    start = SECRET_WORDS.index(NEW_WORDS[0])  # REQ-335 が最後に plain を足したので、語 secret-key から 4 語を見る
    assert list(SECRET_WORDS[start : start + 4]) == NEW_WORDS
    head_ids = [head_id for head_id, _ in GATE_HEADS]
    # GH-22〜24 は REQ-296 が後ろに足したので、GH-20・21 が続いて並んでいることを確かめる
    assert head_ids[head_ids.index("GH-20") : head_ids.index("GH-21") + 1] == ["GH-20", "GH-21"]
    assert len(MASK_PATTERNS) == 175  # REQ-375 で MSK-173〜175(sshd の pass)を追加
    assert "GH-20" not in mask_patterns.GATE_HEAD_SCOPES and "GH-21" not in mask_patterns.GATE_HEAD_SCOPES
