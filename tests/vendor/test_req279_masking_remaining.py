"""REQ-279: 架空の値で追加入口・場所・記録の非残存を確認する。
(DriftPilot の test_req279_masking_remaining.py から写した。REQ-03、ADR-0003。写さなかった4件は vendor.toml に一覧:
送信文の組み立て・比較を使う2件・DriftPilot の fixtures を読む1件・網羅の測定と表の文書を見る1件)
"""

import pytest

from commandpilot.safety.masking import masking
from commandpilot.safety.masking.mask_patterns import (
    GATE_HEADS,
    SECRET_VALUE_PREFIXES,
    SECRET_WORDS,
    XML_SECRET_NAMES,
)
from commandpilot.safety.masking.masking import Masker

VALUE = "Zq7EXAMPLE"
WORDS = ("auth-pwd priv-pwd login-passwd md5-key sso-psk otp-secret sae-password server-key "
         "master-key preshared-key-encrypted customization-key monitoring-key").split()


@pytest.mark.parametrize("word", WORDS[:7])
@pytest.mark.parametrize("enc", ["", "ENC "])
def test_fortios_values_only(word, enc):
    line = f"set {word} {enc}{VALUE}"
    result = Masker().judge(line)
    assert (result.decision, result.text, result.pattern_id) == (
        "mask", f"set {word} {enc}<secret:1>", "MSK-73" if enc else "MSK-74")


@pytest.mark.parametrize("kind", ["", "0 ", "7 "])
@pytest.mark.parametrize("ancestors", [
    ("aaa server radius dynamic-author",),
    ("aaa server radius dynamic-author", "client 192.0.2.1 vrf V1"),
])
def test_xr_scoped_key(kind, ancestors):
    result = Masker().judge(f"server-key {kind}{VALUE}", ancestors)
    assert (result.decision, result.text, result.pattern_id) == (
        "mask", f"server-key {kind}<secret:1>", "MSK-165")
    assert Masker().judge(f"server-key {kind}{VALUE}").decision == "unsent"


@pytest.mark.parametrize("head", ["", "ospf ", "isis ", "rip ", "vrrp vrid 10 "])
@pytest.mark.parametrize("kind", ["plain", "cipher"])
def test_huawei_values_only(head, kind):
    start = f"{head}authentication-mode simple "
    result = Masker().judge(f"{start}{kind} {VALUE}")
    assert (result.decision, result.text, result.pattern_id) == (
        "mask", f"{start}{kind} <secret:1>", "MSK-166")
    assert Masker().judge(start + VALUE).decision == "unsent"


@pytest.mark.parametrize("word", WORDS)
def test_unknown_words_and_xml_do_not_record_the_value(word):
    for line in (f"unknown {word} {VALUE}", f"<{word}>{VALUE}</{word}>"):
        result = Masker().judge(line)
        assert result.decision == "unsent" and result.text is None
        assert VALUE not in result.shape


@pytest.mark.parametrize(("scope", "head", "form_id"), [
    (("config switch-controller snmp-community", "edit 1"), "set name", "UNS-17"),
    (("config switch-controller managed-switch", "edit SW1", "config snmp-community", "edit 1"), "set name", "UNS-18"),
    (("ltm data-group internal DG1 {", "records {", "r1 {"), "data", "UNS-19"),
])
def test_contextual_forms(scope, head, form_id):
    result = Masker().judge(f"{head} {VALUE}", scope)
    assert (result.decision, result.pattern_id) == ("unsent", form_id)
    assert VALUE not in result.shape
    assert Masker().judge(f"{head} port1", ("config system interface",)).decision == "plain"
    assert Masker().judge(f"{head} port1").decision == "plain"
    assert masking.wrapped_secret_groups([head, VALUE], SECRET_WORDS, Masker().is_pass) == [(0, 1)]


@pytest.mark.parametrize("prefix", ["$M$", "$9$", "%^%#"])
@pytest.mark.parametrize("quote", ["", '"'])
def test_value_gate_and_records(prefix, quote):
    value = quote + prefix + VALUE + quote
    for line in (f"value {value}", value, f"{value} unknown password {VALUE}",
                 f"unknown password {value}", f"banner motd\nvalue {value}"):
        assert Masker().gated(line)
        result = Masker().judge(line)
        assert result.decision == "unsent" and result.text is None
        assert VALUE not in result.shape and prefix not in result.shape
    # 表の pass は追加入口より優先する。
    line = f"description value {value}"
    assert Masker().judge(line).decision == "pass"
    # 表の mask は維持し、同じ値には同じ記号を使う。
    masker = Masker()
    assert masker.judge(f"enable secret 9 {value}").text == "enable secret 9 <secret:1>"
    assert masker.judge(f"username u1 secret 9 {value}").text == "username u1 secret 9 <secret:1>"
    lines = [f"value {value}", "Zq7EXAMPLEcontinued", "hostname example"]
    assert masking.wrapped_secret_groups(lines, SECRET_WORDS, Masker().is_pass) == [(0, 1)]


@pytest.mark.parametrize("value", ["$1$Zq7EXAMPLE", "$6$Zq7EXAMPLE", "0123456789ABCDEF", "WnE3RVhBTVBMRQ==",
                                        "x$M$Zq7EXAMPLE", "x$9$Zq7EXAMPLE", "x%^%#Zq7EXAMPLE"])
def test_other_values_keep_their_behavior(value):
    assert Masker().judge(f"value {value}").decision == "plain"


def test_xml_only_name_and_lists():
    start = list(SECRET_WORDS).index(WORDS[0])  # REQ-295 が後ろに語を足したので、先頭の語の位置から数える
    assert list(SECRET_WORDS[start : start + len(WORDS)]) == list(WORDS)
    assert not {"value", "name", "data"} & set(SECRET_WORDS)
    assert SECRET_VALUE_PREFIXES == ("$M$", "$9$", "%^%#")
    assert XML_SECRET_NAMES == {"value"}
    assert dict(GATE_HEADS)["GH-14"] == r"(?:ospf |isis |rip |vrrp vrid \d+ )?authentication-mode simple "
    for line in (f"<value>{VALUE}</value>", f"<root><value>{VALUE}</value></root>"):
        result = Masker().judge(line)
        assert result.decision == "unsent" and VALUE not in result.shape
    for line in ("set value 10", "description value", "example <value>"):
        assert Masker().judge(line).decision == "plain"


@pytest.mark.parametrize("line", [
    f"set auth-pwd {VALUE} unknown {VALUE}",
    f"server-key 8 {VALUE}",
    f"server-key 7 {VALUE} unknown {VALUE}",
    f"authentication-mode simple plain {VALUE} unknown {VALUE}",
    f"authentication-mode simple unknown {VALUE}",
])
def test_unconfirmed_tails_are_not_sent(line):
    result = Masker().judge(line, ("aaa server radius dynamic-author",))
    assert result.decision == "unsent" and result.text is None and VALUE not in result.shape


