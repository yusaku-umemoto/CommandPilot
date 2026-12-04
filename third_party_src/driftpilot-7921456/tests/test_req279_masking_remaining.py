"""REQ-279: 架空の値で追加入口・場所・送信本文と記録の非残存を確認する。"""

from dataclasses import replace
from pathlib import Path

import pytest

from driftpilot.llm_analyzer import mask_docs, masking, payload
from driftpilot.llm_analyzer.mask_patterns import (
    SECRET_WORDS, MASK_PATTERNS, GATE_HEADS, SECRET_VALUE_PREFIXES, XML_SECRET_NAMES,
    validate, validate_forms, validate_gate_heads, masking_fingerprint,
)
from driftpilot.llm_analyzer.masking import Masker, ancestors_by_indent, block_index
from driftpilot.llm_analyzer.mask_coverage import MaskCoverage, measure_text

VALUE = "Zq7EXAMPLE"
WORDS = ("auth-pwd priv-pwd login-passwd md5-key sso-psk otp-secret sae-password server-key "
         "master-key preshared-key-encrypted customization-key monitoring-key").split()
ROOT = Path(__file__).resolve().parents[1]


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


@pytest.mark.parametrize("side", ["before", "after"])
@pytest.mark.parametrize("as_list", [False, True])
@pytest.mark.parametrize("prefix", ["$M$", "$9$", "%^%#"])
def test_show_values_use_the_same_gate(side, as_list, prefix):
    value = prefix + VALUE
    diff = {"op": "changed", "key": "row1", "fields": {}, "before": {}, "after": {}}
    diff[side] = {"item": ["ordinary", value] if as_list else value}
    assert payload._show_gate(diff, Masker()) is not None
    rec = payload._Recorder()
    assert payload._show_body([diff], Masker(), rec) == ([], 0)
    assert VALUE not in str(rec.result())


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


def test_payload_full_text_and_line_diffs_exclude_values():
    from driftpilot.diff_engine import compare_raw
    after = ["hostname example", f"set auth-pwd {VALUE}", f"value $M${VALUE}",
             f"master-key {VALUE}", f"<value>{VALUE}</value>", "config switch-controller snmp-community",
             "    edit 1", f"        set name {VALUE}"]
    raw = compare_raw("hostname example\n", "\n".join(after), kind="config")
    result = payload.build_payload(structured=None, raw=raw, show=None,
                                   before_lines=["hostname example"], after_lines=after,
                                   masker=Masker(), max_diffs=100, include_after_text=True)
    assert result is not None and VALUE not in str(result)
    full = payload.build_after_text(before_lines=[], after_lines=after, masker=Masker())
    assert VALUE not in str(full) and "<secret:" in full.body


def _decisions(text, masker):
    lines = text.splitlines()
    ancestors = ancestors_by_indent(lines, masker)
    blocks = block_index(lines, masker)
    return ["unsent" if i in blocks else None if not line.strip() else masker.judge(line, ancestors[i]).decision
            for i, line in enumerate(lines)]


def test_fixtures_do_not_gain_unsent_lines(monkeypatch):
    texts = {}
    for path in sorted((ROOT / "tests/fixtures").rglob("*")):
        if not path.is_file():
            continue
        try:
            texts[str(path.relative_to(ROOT))] = path.read_text(encoding="utf-8")
        except (UnicodeError, OSError):
            continue
    assert texts
    after = {name: _decisions(text, Masker()) for name, text in texts.items()}
    # 変更前の全入口を再現する。PEM・折り返しの判定も同じ手順で比較する。
    old_patterns = [replace(p, match=r"set (?:password|passwd|psksecret|private-key|api-key) (?P<secret>\S+)")
                    if p.id == "MSK-74" else p for p in MASK_PATTERNS if p.id not in {"MSK-165", "MSK-166"}]
    monkeypatch.setattr(masking, "SECRET_VALUE_PREFIXES", ())
    monkeypatch.setattr(masking, "XML_SECRET_NAMES", frozenset())
    monkeypatch.setattr(masking, "_GATE_HEADS", tuple(h for h in masking._GATE_HEADS if h[0] != "GH-14"))
    monkeypatch.setattr(masking, "_FORMS", tuple(h for h in masking._FORMS if h[0] not in {"UNS-17", "UNS-18", "UNS-19"}))
    monkeypatch.setattr(masking, "_HEADS", tuple(h for h in masking._HEADS if h[0] not in {"UNS-17", "UNS-18", "UNS-19"}))
    before = Masker(secret_words=(*SECRET_WORDS[:-13], "plain"), patterns=old_patterns)
    changed = [(name, i + 1) for name, text in texts.items()
               for i, (old, new) in enumerate(zip(_decisions(text, before), after[name], strict=True))
               if new == "unsent" and old not in (None, "unsent")]
    assert changed == []


def test_coverage_loop_and_generated_document():
    from collections import Counter
    text = f"value $M${VALUE}\n{VALUE}continued\nhostname example\n\n-----BEGIN PRIVATE KEY-----\n{VALUE}\n-----END PRIVATE KEY-----"
    report = MaskCoverage()
    measure_text(text, report, Masker())
    assert Counter(d for d in _decisions(text, Masker()) if d) == report.counts
    validate()
    validate_forms()
    validate_gate_heads()
    assert masking_fingerprint().count == 175  # REQ-375 で MSK-173〜175 を足した
    assert (ROOT / "docs/notes/masking-patterns.md").read_text() == mask_docs.render_markdown()
