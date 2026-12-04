"""DriftPilot（6035d41。38a81d7 で表の検査を直した）の tests/test_req335_huawei_masking.py からの写し（REQ-335・ADR-0230：Huawei VRP の平文の鍵の形を送らない）。

写したのは、行の判定（1. 送らない行・2. 今のまま）と表の検査（4. のうち文書を見ないもの）だけ。比較の道・送信文の組み立て・
架空の config のファイル・DriftPilot の文書を見るものは除いた（CommandPilot に無いため）。import 先だけを書き換えた。
失敗の文に値を出さないよう、行は assert に直接渡さず、真偽か件数を assert の外で計算する。
"""

import pytest

from commandpilot.safety.masking.mask_patterns import (
    GATE_HEAD_SCOPES,
    GATE_HEADS,
    MASK_PATTERNS,
    SECRET_WORDS,
    validate,
    validate_gate_heads,
)
from commandpilot.safety.masking.masking import Masker, gate_head

E_TRUNK = ("e-trunk 1",)

# 送らない行: (行, 祖先, 当たる行の頭の形 / 語で止まる行は None)
UNSENT_CASES: list[tuple[str, tuple[str, ...], str | None]] = [
    ("ntp-service authentication-keyid 1 authentication-mode hmac-sha256 plain EXAMPLEONLY1", (), None),
    ("authentication-mode hmac-sha256 key-id 1 plain EXAMPLEONLY2", (), None),
    ("authentication-mode sha1 1 plain EXAMPLEONLY3", (), None),
    ("isis authentication-mode hmac-sha256 key-id 1 plain EXAMPLEONLY4", (), None),
    ("area-authentication-mode hmac-sha256 key-id 1 plain EXAMPLEONLY5", (), None),
    ("ospf authentication-mode hmac-sha256 1 plain EXAMPLEONLY6", (), None),
    ("bfd authentication-mode simple 1 plain EXAMPLEONLY7", (), None),
    ("mpls rsvp-te authentication plain EXAMPLEONLY8", (), None),
    ("mpls ldp md5-password plain 192.0.2.1 EXAMPLEONLY9", (), None),
    ("md5-password plain 192.0.2.1 EXAMPLEONLY10", (), None),
    ("sa authentication-hex outbound esp plain EXAMPLEONLY11", (), None),
    ("area-authentication-mode simple EXAMPLEONLY12", (), "GH-27"),
    ("domain-authentication-mode simple EXAMPLEONLY13", (), "GH-27"),
    ("domain-authentication-mode simple plain EXAMPLEONLY14", (), "GH-27"),
    ("security-key simple EXAMPLEONLY15", E_TRUNK, "GH-28"),
    ("snmp-agent target-host trap-paramsname trap_params v2c securityname EXAMPLEONLY16", (), "GH-29"),
    ("snmp-agent target-host trap-paramsname trap_params v1 securityname EXAMPLEONLY17", (), "GH-29"),
    ("snmp-agent target-host trap address udp-domain 192.0.2.1 params securityname EXAMPLEONLY18 v2c", (), "GH-29"),
    ("snmp-agent target-host trap address udp-domain 192.0.2.1 params securityname EXAMPLEONLY19", (), "GH-29"),
    ("snmp-agent usm-user v3 nms authentication-mode sha EXAMPLEONLY20", (), "GH-30"),
    ("snmp-agent usm-user v3 nms group g authentication-mode sha EXAMPLEONLY21", (), "GH-30"),
    ("snmp-agent usm-user v3 nms privacy-mode des56 EXAMPLEONLY22", (), "GH-30"),
]


def _leaks(text: str | None) -> bool:
    return text is not None and "EXAMPLEONLY" in text


# --- 1. 送らない行 ---


# テスト関数の引数は失敗時に pytest が表示するので、値を含む行は引数にせず、番号で引く
@pytest.mark.parametrize("index", range(len(UNSENT_CASES)), ids=[f"case{n:02d}" for n in range(len(UNSENT_CASES))])
def test_the_huawei_plain_key_lines_are_unsent(index: int) -> None:
    line, ancestors, head = UNSENT_CASES[index]
    judged = Masker().judge(line, ancestors)
    alone = Masker().judge_alone(line, ancestors)
    not_plain = judged.decision != "plain"
    no_text = judged.text is None
    leaked = _leaks(judged.text) or _leaks(judged.shape)
    same_alone = (alone.decision, alone.text) == (judged.decision, judged.text)
    found = gate_head(line, ancestors)
    head_ok = found == head if head is not None else True
    assert not_plain
    assert no_text
    assert not leaked
    assert same_alone
    assert head_ok
    if head is None:
        gated = Masker().gated(line)
        assert gated  # 語 plain で止まる(頭の形は要らない)


# --- 2. 今のまま ---

# (行, 判定, 表の ID, 送る文字列, 頭の形)。今の版で測った値。値は `<secret:1>` に伏せて送る
SAME_CASES: list[tuple[str, str, str | None, str, str | None]] = [
    (
        "snmp-agent target-host trap address udp-domain 192.0.2.1 source Vlanif10 params securityname nmsuser v3 privacy",
        "plain", None,
        "snmp-agent target-host trap address udp-domain 192.0.2.1 source Vlanif10 params securityname nmsuser v3 privacy",
        None,
    ),
    (
        "snmp-agent usm-user v3 nms authentication-mode sha",
        "plain", None, "snmp-agent usm-user v3 nms authentication-mode sha", None,
    ),
    (
        "snmp-agent usm-user v3 nms privacy-mode aes128",
        "plain", None, "snmp-agent usm-user v3 nms privacy-mode aes128", None,
    ),
    (
        "snmp-agent usm-user v3 U1 authentication-mode sha cipher EXAMPLEONLY23",
        "mask", "MSK-118", "snmp-agent usm-user v3 U1 authentication-mode sha cipher <secret:1>", "GH-30",
    ),
    (
        "ospf authentication-mode simple plain EXAMPLEONLY24",
        "mask", "MSK-166", "ospf authentication-mode simple plain <secret:1>", "GH-14",
    ),
    ("ospf authentication-mode keychain KC1", "plain", None, "ospf authentication-mode keychain KC1", None),
    ("peer 192.0.2.1 keychain KC1", "plain", None, "peer 192.0.2.1 keychain KC1", None),
    ("vpn-instance-capability simple", "plain", None, "vpn-instance-capability simple", None),
    ("ssh server cipher aes256_ctr", "pass", "MSK-120", "ssh server cipher aes256_ctr", None),
]


# テスト関数の引数は失敗時に pytest が表示するので、値を含む行は引数にせず、番号で引く
@pytest.mark.parametrize("index", range(len(SAME_CASES)), ids=[f"same{n:02d}" for n in range(len(SAME_CASES))])
def test_the_lines_that_stay_as_before(index: int) -> None:
    line, decision, pattern_id, text, head = SAME_CASES[index]
    judged = Masker().judge_alone(line)
    same = (judged.decision, judged.pattern_id, judged.text) == (decision, pattern_id, text)
    leaked = _leaks(judged.text)
    head_ok = gate_head(line) == head
    assert same
    assert not leaked
    assert head_ok


# --- 4. 表と文書 ---


def test_the_tables_are_valid_and_the_new_heads_are_at_the_end() -> None:
    validate()
    validate_gate_heads()
    ids = [head_id for head_id, _ in GATE_HEADS]
    start = ids.index("GH-27")
    assert ids[start:start + 4] == ["GH-27", "GH-28", "GH-29", "GH-30"]  # GH-31 は REQ-348 が後ろに足した
    scoped = [head_id for head_id in ids[start:start + 4] if head_id in GATE_HEAD_SCOPES]
    assert scoped == []
    assert len(MASK_PATTERNS) == 175  # 表に mask・pass の行は足さない。REQ-375 で MSK-173〜175 を足した
    assert SECRET_WORDS[-1] == "plain"
    assert len(SECRET_WORDS) == 104


def test_hyphenated_words_with_plain_stay_other_words() -> None:
    gated = Masker().gated("service plain-text-banner on")
    plain_word = "plain-text-banner" in SECRET_WORDS
    assert not gated
    assert not plain_word
