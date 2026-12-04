"""伏せる判定(REQ-16 / ADR-0019)のテスト。ゲート → 表 → 送らない、の3段と、伏せる表・生成文書・基準1。

値はすべて架空(`VALUE-…` の目印)。目印が送る内容や記録に残らないことを確かめる。
"""

import ast
import json
import re
from pathlib import Path

import pytest

from driftpilot.cli import main
from driftpilot.core import CompareRequest, SideInput, run_compare
from driftpilot.llm_analyzer import LlmRequest, fields
from driftpilot.llm_analyzer.mask_coverage import measure, resolve_paths
from driftpilot.llm_analyzer.mask_docs import GENERATE_COMMAND, render_json, render_markdown
from driftpilot.llm_analyzer.mask_patterns import (
    MASK_PATTERNS,
    SECRET_WORDS,
    MaskPattern,
    compiled,
    masking_fingerprint,
    validate,
)
from driftpilot.llm_analyzer.masking import (
    Masker,
    SymbolTable,
    ancestors_by_indent,
    block_index,
    normalize_words,
    pem_blocks,
    scope_matches,
)

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "notes" / "masking-patterns.md"
NOTES = ROOT / "docs" / "notes" / "req-16-llm.md"
CORPUS = ROOT / "corpus" / "distribution"
SRC = ROOT / "src" / "driftpilot" / "llm_analyzer"


def judge(line: str, *ancestors: str):
    return Masker().judge(line, ancestors)


# --- 1段目: 秘密語ゲート ---


@pytest.mark.parametrize(
    ("line", "ancestors"),
    [
        (" switchport mode access", ("interface GigabitEthernet1/0/1",)),
        (" switchport access vlan 10", ("interface GigabitEthernet1/0/1",)),
        (" description uplink to core-sw1", ("interface GigabitEthernet1/0/1",)),
        (" ip address 192.0.2.1 255.255.255.0", ("interface Vlan10",)),
        (" spanning-tree portfast", ("interface GigabitEthernet1/0/1",)),
        ("hostname core-sw1", ()),
        ("   neighbor EVPN-OVERLAY-PEERS send-community", ("router bgp 65000",)),
        ("   match extcommunity ECL-EVPN-SOO", ("route-map RM permit 10",)),
        ("ip extcommunity-list ECL-EVPN-SOO permit soo 192.0.2.1:1", ()),
    ],
)
def test_lines_without_secret_words_are_sent_as_is(line, ancestors):
    judged = judge(line, *ancestors)
    assert judged.decision == "plain" and judged.text == line


def test_gate_does_not_look_up_the_table_for_plain_lines(monkeypatch):
    """ゲートを通らない行は、表を一度も引かない。"""
    calls = []
    real = compiled

    def spy(regex):
        calls.append(regex)
        return real(regex)

    monkeypatch.setattr("driftpilot.llm_analyzer.masking.compiled", spy)
    for line in (" switchport mode access", " description to-auth-server", "ip address 192.0.2.1 255.255.255.0"):
        judge(line, "interface Gi1")
    assert calls == []


def test_gate_is_a_whole_token_match_not_a_substring():
    masker = Masker()
    assert not masker.gated("neighbor X send-community")
    assert not masker.gated("ip ospf authentication message-digest")  # authentication は秘密語ではない
    assert not masker.gated("set client-secret-name VALUE-1")  # 語の一部(client-secret)は当たらない(ADR-0145)
    assert masker.gated("snmp-server community VALUE-1 RO")
    assert masker.gated("snmp-server Community VALUE-1 RO")  # 大文字・小文字は区別しない(ADR-0143)


def test_no_shape_based_masking():
    """形が「鍵らしい」ことを根拠に伏せない(ADR-0019 決定1)。秘密語の無い行は、ハッシュの形でもそのまま送る。"""
    for line in (
        "some-feature $6$VALUEVALUEVALUE",
        "token-file 0123456789ABCDEF0123456789ABCDEF",
        # `blob` は REQ-278 で秘密語になった(F5 の sys dynad key)。値の形で伏せないことは、秘密語でない語で確かめる
        "payload-data AbCdEfGh0123456789AbCdEfGh0123456789==",
    ):
        assert judge(line).decision == "plain" and judge(line).text == line


def test_masking_code_has_no_shape_rules():
    """伏せる処理の中に、ハッシュ・16進・base64 の形の正規表現を置かない。"""
    shape = re.compile(r"\\\$\\d|\[0-9A-Fa-f\]\{|\[A-Za-z0-9\+/=\]")
    for path in SRC.glob("*.py"):
        if path.name == "mask_patterns.py":
            continue  # 表の書式は行頭からの形で、値の形ではない(下の別のテストで見る)
        assert not shape.search(path.read_text(encoding="utf-8")), path.name
    for p in MASK_PATTERNS:
        assert not shape.search(p.match), p.id


# --- 2段目: 伏せる表 ---

# 依頼書の「コーパスで確認済みの mask の形」すべて
MASK_CASES = [
    ("username admin privilege 15 secret 9 VALUE-1", ()),
    ("username admin privilege 15 role network-admin secret sha512 VALUE-1", ()),
    ("username admin secret VALUE-1", ()),
    ("enable secret 5 VALUE-1", ()),
    ("enable secret VALUE-1", ()),
    ("boot secret sha512 VALUE-1", ()),
    ("username admin ssh-key ssh-rsa VALUE-1 admin@host", ()),
    ("username admin ssh-key secondary ssh-ed25519 VALUE-1", ()),
    ("key-hash ssh-rsa VALUE-1", ("ip ssh pubkey-chain", "username admin")),
    ("neighbor 192.0.2.2 password 7 VALUE-1", ("router bgp 65000",)),
    ("neighbor PEERS password VALUE-1", ("router bgp 65000", "vrf TENANT")),
    ("snmp-server community VALUE-1 RO", ()),
    ("snmp-server community VALUE-1 RW 10", ()),
    ("snmp-server user admin network-admin auth md5 VALUE-1 priv VALUE-2 localizedkey", ()),
    ("snmp-server user admin network-admin auth sha VALUE-1 priv aes-128 VALUE-2", ()),
    ("snmp-server engineID local VALUE-1", ()),
    ("ip ospf message-digest-key 1 md5 7 VALUE-1", ("interface GigabitEthernet0/1",)),
    ("ip ospf message-digest-key 1 sha512 7 VALUE-1", ("interface Ethernet1",)),
    ("ip ospf authentication-key 7 VALUE-1", ("interface Vlan10",)),
    ("radius-server host 192.0.2.3 key 7 VALUE-1", ()),
    ("tacacs-server host 192.0.2.3 vrf MGMT key 7 VALUE-1", ()),
    ("radius-server key 7 VALUE-1", ()),
    ("isis authentication key 7 VALUE-1", ("interface Ethernet1",)),
    ("isis authentication key-id 2 algorithm sha-512 rfc-5310 key 7 VALUE-1", ("interface Ethernet1",)),
    ("isis authentication key-id 2 algorithm sha-1 key 0 VALUE-1 level-2", ("interface Ethernet1",)),
    ("shared-key 7 VALUE-1", ("ip security", "profile P1")),
    ("key-string 7 VALUE-1", ("key chain KC1", "key 1")),
    ("key-string VALUE-1", ("key chain KC1", "key 1")),
    ("remote 0 ap 0 ike shared key text VALUE-1 encrypted", ()),
    ("set password ENC VALUE-1", ("config system admin", 'edit "admin"')),
    ("set passwd ENC VALUE-1", ("config user local", 'edit "guest"')),
    ("set psksecret ENC VALUE-1", ("config vpn ipsec phase1-interface", 'edit "vpn1"')),
    ("set psksecret VALUE-1", ()),
    ("set private-key ENC VALUE-1", ()),
    ("set api-key VALUE-1", ()),
    ('encrypted-password "VALUE-1"; ## SECRET-DATA', ("system {", "root-authentication {")),
]


@pytest.mark.parametrize(("line", "ancestors"), MASK_CASES, ids=[c[0][:40] for c in MASK_CASES])
def test_listed_mask_shapes_are_masked(line, ancestors):
    judged = judge("  " + line, *ancestors)
    assert judged.decision == "mask", judged
    assert "VALUE" not in judged.text and "<secret:1>" in judged.text
    # 値以外の語はそのまま残る(何が伏せられたかが LLM に分かる)
    kept = [w for w in line.split() if "VALUE" not in w]
    assert all(w in judged.text for w in kept if w != '"VALUE-1";')
    assert judged.text.startswith("  ")  # 字下げも残す


PASS_CASES = [
    ("no enable password", ()),
    ("isis authentication mode md5", ("interface Ethernet1",)),
    ("set community 1:2 additive", ("route-map RM permit 10",)),
    ("set community no-advertise additive", ("route-map RM permit 10",)),
    ("match community LIST-1", ("route-map RM permit 10",)),
    ("private-vlan community primary vlan 10", ("vlan 120",)),
    ("password encryption-key common", ("management security",)),
    ("key controller", ("ip security",)),
    ("certificate eAPI.crt key eAPI.key", ("management security", "ssl profile P1")),
    ("description auth server uplink", ("interface Ethernet1",)),
]


@pytest.mark.parametrize(("line", "ancestors"), PASS_CASES, ids=[c[0] for c in PASS_CASES])
def test_listed_pass_shapes_are_sent_unchanged(line, ancestors):
    judged = judge(line, *ancestors)
    assert judged.decision == "pass" and judged.text == line


def test_community_is_masked_only_in_the_snmp_shape():
    """依頼書のテスト: snmp-server community は伏せ、BGP の community と VLAN の種別は伏せない。"""
    assert "public" not in judge("snmp-server community public RO").text
    assert judge("private-vlan community primary vlan 10", "vlan 120").text == "private-vlan community primary vlan 10"
    assert judge("set community no-advertise additive", "route-map RM permit 10").text == "set community no-advertise additive"
    assert judge("match community CL-NAME", "route-map RM permit 10").text == "match community CL-NAME"


def test_scope_decides_the_shape():
    """同じ行でも、親が違えば表の行は当たらない(送らない側に倒れる)。"""
    assert judge("key-string 7 VALUE-1", "key chain KC1", "key 1").decision == "mask"
    assert judge("key-string 7 VALUE-1").decision == "unsent"
    assert judge("neighbor X password 7 VALUE-1").decision == "unsent"
    assert scope_matches("top", ()) and not scope_matches("top", ("interface Gi1",))
    assert scope_matches("*", ("a",)) and scope_matches("router bgp", ("router bgp 65000", "vrf A"))
    assert not scope_matches("router bgp", ("router bgpx 1",))


LINE_HEADINGS = ("line vty 0 4", "line con 0", "line console 0", "line vty", "line aux 0", "line 1 16")
LINE_PASSWORDS = ("password 7 VALUE-1", "password 0 VALUE-1", "password VALUE-1")


@pytest.mark.parametrize("heading", LINE_HEADINGS)
@pytest.mark.parametrize("line", LINE_PASSWORDS)
def test_line_scope_password_is_masked_by_msk10(heading, line):
    """REQ-23 A-3: line の下の password は字下げされた行で、top の行には当たらない。line の行(MSK-10)で伏せる。"""
    judged = judge(" " + line, heading)
    assert (judged.decision, judged.pattern_id) == ("mask", "MSK-10"), judged
    assert "VALUE" not in judged.text and "<secret:1>" in judged.text


@pytest.mark.parametrize("ancestors", [(), ("interface GigabitEthernet1/0/1",)])
@pytest.mark.parametrize("line", LINE_PASSWORDS)
def test_password_outside_line_is_not_sent(ancestors, line):
    judged = judge(line, *ancestors)
    assert judged.decision == "unsent" and judged.text is None


def test_line_structured_diff_does_not_send_the_password():
    """lines の構造化差分には has_password の真偽だけが出て、値は出ない(REQ-23 A-2)。"""
    before = "line vty 0 4\n login\n"
    after = "line vty 0 4\n password 7 VALUE-LINE\n login\n transport input ssh\nline vty 5 15\n password 0 VALUE-LINE2\n"
    llm = run_compare(
        CompareRequest(SideInput(before, "before.txt"), SideInput(after, "after.txt"), mode="structured"),
        llm=LlmRequest(dry_run=True),
    ).llm
    assert llm.source == "structured"
    assert "has_password" in llm.payload
    assert "VALUE" not in llm.payload


def test_route_detail_attached_to_route_diff_is_judged_as_a_line():
    """足した経路の差分に添えた名前も、vendor_specific と同じく行として判定する(ADR-0072、REQ-94)。"""
    assert fields.line_ancestors("static_routes.*.vendor_specific.cisco.name") == ()
    assert fields.line_ancestors("static_routes.*.vendor_specific.arista_eos.name") == ()
    before = "ip route 203.0.113.0/24 192.0.2.1\n"

    def llm_for(name: str):
        after = before + f"ip route 198.51.100.0/24 192.0.2.2 name {name}\n"
        return run_compare(
            CompareRequest(SideInput(before, "before.txt"), SideInput(after, "after.txt"), mode="structured"),
            llm=LlmRequest(dry_run=True),
        ).llm

    plain = llm_for("EXAMPLE-B")
    assert plain.sent_diffs == 1 and "EXAMPLE-B" in plain.payload
    # 秘密語を含む名前の経路は、その経路の差分ごと送らない
    gated = llm_for("secret")
    assert gated.sent_diffs == 0 and gated.unsent.lines == 1
    assert gated.payload is None or "198.51.100.0" not in gated.payload


def test_repeated_spaces_do_not_break_the_shape():
    judged = judge("username admin password 5 VALUE-1  role network-admin")
    assert judged.decision == "mask" and "VALUE" not in judged.text


def test_first_matching_row_wins():
    """表の並びが優先順位。ENC の行は平文の行より先に当たり、ENC の次を伏せる。"""
    judged = judge("set password ENC VALUE-1")
    assert judged.pattern_id == "MSK-73" and judged.text == "set password ENC <secret:1>"


# --- 記号 ---


def test_same_value_gets_the_same_symbol_and_different_values_differ():
    masker = Masker()
    a = masker.judge("enable secret 9 $9$AAA").text
    b = masker.judge("enable secret 9 $9$BBB").text
    a2 = masker.judge("username x secret 9 $9$AAA").text
    assert a == "enable secret 9 <secret:1>"
    assert b == "enable secret 9 <secret:2>"
    assert a2.endswith("<secret:1>")
    assert "***" not in a + b


def test_symbol_table_does_not_show_values():
    table = SymbolTable()
    table.symbol("VALUE-1")
    assert "VALUE" not in repr(table) and len(table) == 1


def test_two_positions_in_one_line_are_masked_separately():
    judged = judge("snmp-server user u g auth md5 VALUE-1 priv VALUE-2")
    assert judged.text == "snmp-server user u g auth md5 <secret:1> priv <secret:2>"


# --- 3段目: 送らない ---


def test_secret_line_not_in_the_table_is_not_sent_and_keeps_only_the_shape():
    judged = judge(" ppp chap password 0 VALUE-1", "interface Serial0")
    assert judged.decision == "unsent" and judged.text is None
    assert judged.shape == "[interface] ppp chap password …"
    assert "VALUE" not in judged.shape


def test_unsent_shape_folds_words_before_the_secret_word():
    judged = judge("client 192.0.2.9 vrf MGMT key 7 VALUE-1")
    assert judged.shape == "[top] client <ipv4> vrf MGMT key …"
    long = judge("word " * 20 + "password VALUE-1")
    assert long.decision == "unsent" and long.shape.split().count("word") == 8 and "VALUE" not in long.shape


# --- PEM ブロック ---


def test_pem_blocks_include_both_ends_and_run_to_the_end_without_a_terminator():
    lines = ["a", 'set private-key "-----BEGIN PRIVATE KEY-----', "MIIB", '-----END PRIVATE KEY-----"', "b", "-----BEGIN CERTIFICATE-----", "MIIC"]
    assert pem_blocks(lines) == [(1, 3), (5, 6)]
    assert set(block_index(lines)) == {1, 2, 3, 5, 6}


def test_pem_body_does_not_break_the_parents_of_later_lines():
    lines = [
        "config vpn certificate local",
        '    edit "CERT1"',
        '        set private-key "-----BEGIN ENCRYPTED PRIVATE KEY-----',
        "MIIFHzBJBgkqhkiG9w0BBQ0wPDAbBgkqhkiG9w0BBQwwDgQI",
        '-----END ENCRYPTED PRIVATE KEY-----"',
        "        set password ENC VALUE-1",
    ]
    assert ancestors_by_indent(lines)[5] == ("config vpn certificate local", 'edit "CERT1"')


# --- 秘密語 ---


def test_secret_words_are_the_adr_list_plus_three():
    adr = (
        "secret password passwd passphrase community key key-string key-hash shared-key psksecret ENC auth priv "
        "authentication-key message-digest-key engineID ssh-rsa ssh-ed25519 pre-shared-key private-key md5 sha256 sha512"
    ).split()
    adr_0140 = (
        "phash bind-password authpwd privpwd secure-proxy-password agent-user-override-key passcode uninstall-password "
        "snmp-community-string vm-auth-key authkey ldap-login-password radius-common-pw policy-server-secret storage-key"
    ).split()
    adr_0145 = ["client-secret", "psk", "access-key"]
    adr_0198 = ["hello-password", "lsp-password"]  # REQ-277
    adr_0198_multivendor = (  # REQ-278(ヤマハ・NEC・Huawei・Gaia・F5・Junos・Aruba など)
        "privacy-key hello-authentication-key preauthentication-secret plain-text-password-value simple-password "
        "local-password SECRET-DATA community-name snmp-community password-hash expert-password-hash grub2-password-hash "
        "bind-pw auth-password-encrypted privacy-password-encrypted cookie-encryption-passphrase encrypt-cookie-secret "
        "secret-password manualkey pin-code puk smtp-auth wpa-psk encrypted-key encrypted-secret shared-secret auth-code "
        "license-key preshared-key string-key cipher authtype blob"
    ).split()
    adr_0198_addendum = (  # ADR-0198 の追記(Junos・PAN-OS の set の形。2026-11-14)
        "authentication-password privacy-password plain-text-password default-chap-secret default-password "
        "auth-password priv-password service-passphrase"
    ).split()
    adr_0199 = ("auth-pwd priv-pwd login-passwd md5-key sso-psk otp-secret sae-password server-key "
                "master-key preshared-key-encrypted customization-key monitoring-key").split()
    adr_0210 = ["secret-key", "clearpass-password", "ciphertext", "plaintext"]  # REQ-295(AOS-CX)
    adr_0230 = ["plain"]  # REQ-335(Huawei VRP)
    assert list(SECRET_WORDS) == [
        *adr, "encrypted-password", "api-key", "snmp", *adr_0140, *adr_0145, *adr_0198,
        *adr_0198_multivendor, *adr_0198_addendum, *adr_0199, *adr_0210, *adr_0230,
    ]


def test_extra_secret_words_can_only_be_added():
    words = normalize_words(["client-token", "secret"])
    assert words[: len(SECRET_WORDS)] == SECRET_WORDS and words[-1] == "client-token" and words.count("secret") == 1
    assert Masker(secret_words=words).judge("set client-token VALUE-1").decision == "unsent"
    for bad in ("", "two words", " x"):
        with pytest.raises(ValueError):
            normalize_words([bad])


# --- REQ-20: 富士通の2形と、秘密語 snmp で表を引くようになった行 ---


def test_fujitsu_snmp_manager_community_is_masked():
    """富士通は community という語を使わない。3番目の語(コミュニティ名)を伏せ、後ろは送る。"""
    judged = judge("snmp manager 0 192.0.2.80 VALUE-1 off disable")
    assert (judged.decision, judged.pattern_id) == ("mask", "MSK-85")
    assert judged.text == "snmp manager 0 192.0.2.80 <secret:1> off disable"


def test_fujitsu_password_set_encrypted_is_masked_and_sent():
    judged = judge("password admin set VALUE-2 encrypted")
    assert (judged.decision, judged.pattern_id) == ("mask", "MSK-86")
    assert judged.text == "password admin set <secret:1> encrypted"


# 秘密語 snmp を足して表を引くようになった無害な行。pass が無いと送らない側に落ちて解析から消える
SNMP_PASS_CASES = [
    ("snmp agent sysname SR-S", (), "MSK-87"),
    ("snmp agent address 192.0.2.1", (), "MSK-87"),
    ("snmp service on", (), "MSK-88"),
    ("snmp service off", (), "MSK-88"),
    ("snmp service disable", (), "MSK-88"),
    ("snmp trap coldstart enable", (), "MSK-89"),
    ("lan 0 snmp trap linkdown enable", (), "MSK-90"),
    ("remote 1 ap 0 snmp trap linkup disable", (), "MSK-90"),
    ("ether 1 2 snmp trap linkup enable", (), "MSK-90"),
    ("lan 0 ip nat appli snmp on", (), "MSK-91"),
    (" snmp trap link-status", ("interface GigabitEthernet1/0/1",), "MSK-92"),
    (" no snmp trap link-change", ("interface Ethernet1",), "MSK-92"),
    (" snmp trap mac-notification change added", ("interface GigabitEthernet1/0/1",), "MSK-92"),
    ("snmp mib notification-log globalageout 15", (), "MSK-93"),
    ("no snmp mib nhrp", (), "MSK-93"),
    ("snmp monitor response 2000", (), "MSK-93"),
    ("snmp-server enable traps snmp link-down link-up", (), "MSK-94"),
    ("config system snmp sysinfo", (), "MSK-95"),
    ("config wireless-controller snmp", (), "MSK-95"),
    ("        set allowaccess ping https ssh snmp http", ("config system interface", 'edit "port1"'), "MSK-96"),
    ("snmp {", (), "MSK-97"),
    ("set snmp view VIEW-1 oid .1 include", (), "MSK-98"),
]


@pytest.mark.parametrize(("line", "ancestors", "pattern_id"), SNMP_PASS_CASES, ids=[c[0].strip() for c in SNMP_PASS_CASES])
def test_harmless_snmp_lines_are_sent_unchanged(line, ancestors, pattern_id):
    judged = judge(line, *ancestors)
    assert (judged.decision, judged.pattern_id) == ("pass", pattern_id) and judged.text == line


@pytest.mark.parametrize(
    "line",
    [
        "snmp mib community-map VALUE-3 engineid VALUE-4",  # 同じ行頭に秘密を含む形があるため、snmp mib は語を列挙した
        "snmp agent engineid VALUE-3",
        "password admin set VALUE-4",  # encrypted の無い平文の形はコーパスに無い(表に書かない)
        "snmp trap link-status",  # interface の外では当たらない
    ],
)
def test_snmp_and_password_lines_not_in_the_table_are_not_sent(line):
    judged = judge(line)
    assert judged.decision == "unsent" and judged.text is None
    assert "VALUE" not in judged.shape


@pytest.mark.parametrize(
    ("line", "ancestors"),
    [
        ("snmp-server enable traps snmp community VALUE-5", ()),
        ("set allowaccess ping snmp password VALUE-5", ("config system interface", 'edit "port1"')),
        ("snmp trap VALUE-5 enable", ()),
        ("snmp manager 0 192.0.2.80 VALUE-5 off disable password VALUE-6", ()),
    ],
)
def test_unknown_tails_with_secret_words_and_values_are_not_sent(line, ancestors):
    """pass / mask の行の後ろを任意の語にしない(レビュー指摘)。列挙した語の外は送らない(ADR-0019 決定5)。"""
    judged = judge(line, *ancestors)
    assert judged.decision == "unsent" and judged.text is None
    assert "VALUE" not in judged.shape


# --- 表の形(ADR-0011 と同じ運用) ---


@pytest.mark.parametrize("pattern", MASK_PATTERNS, ids=lambda p: p.id)
def test_example_is_judged_by_its_own_row(pattern: MaskPattern):
    ancestors = () if pattern.scope in ("top", "*") else (f"{pattern.scope} X",)
    judged = Masker().judge(pattern.example, ancestors)
    assert (judged.decision, judged.pattern_id) == (pattern.kind, pattern.id)


def test_examples_have_no_values():
    """例に値を書かない。伏せる位置は `<値>`。

    例外は MSK-167(`/etc/shadow`。REQ-291・ADR-0208)だけ。欄2の全体を伏せるため、伏せる位置が方式の印を含む
    `$<方式>$<値>` か `!$<方式>$<値>` の形になる。ほかの行の決まりは変えない。
    """
    shadow = re.compile(r"!?\$[a-z0-9]+\$<値>")
    for p in MASK_PATTERNS:
        if p.kind == "mask":
            m = compiled(p.match).fullmatch(" ".join(p.example.split()))
            values = [v for v in m.groupdict().values() if v is not None]
            if p.id == "MSK-167":
                assert all(shadow.fullmatch(v) for v in values), p.id
            else:
                assert all(v in ("<値>", '"<値>"') for v in values), p.id


def test_mask_rows_have_groups_and_pass_rows_have_none():
    for p in MASK_PATTERNS:
        assert bool(compiled(p.match).groupindex) == (p.kind == "mask"), p.id


def test_both_kinds_are_in_the_table():
    kinds = [p.kind for p in MASK_PATTERNS]
    assert kinds.count("mask") >= 16 and kinds.count("pass") >= 8


@pytest.mark.parametrize(
    "bad",
    [
        MaskPattern("MSK-1", "top", r"x (?P<secret>\S+)", "mask", "x <値> secret", "t"),
        MaskPattern("MSK-90", "top", r"secret \S+", "mask", "secret <値>", "t"),
        MaskPattern("MSK-90", "top", r"secret (?P<secret>\S+)", "pass", "secret <値>", "t"),
        MaskPattern("MSK-90", "top", r"secret (?P<secret>\S+)", "mask", "secret", "t"),
        MaskPattern("MSK-90", "top", r"x (?P<secret>\S+)", "mask", "x <値>", "t"),
        MaskPattern("MSK-90", "", r"secret (?P<secret>\S+)", "mask", "secret <値>", "t"),
    ],
    ids=["bad_id", "mask_without_group", "pass_with_group", "example_mismatch", "example_not_gated", "empty_scope"],
)
def test_validate_rejects_bad_rows(bad):
    with pytest.raises(ValueError):
        validate((bad,))


def test_validate_rejects_duplicate_ids():
    with pytest.raises(ValueError):
        validate((MASK_PATTERNS[0], MASK_PATTERNS[0]))


def test_fingerprint_follows_the_matching_columns_only():
    fp = masking_fingerprint()
    assert re.fullmatch(r"[0-9a-f]{16}", fp.digest) and fp.count == len(MASK_PATTERNS)
    first = MASK_PATTERNS[0]
    edited = (MaskPattern(first.id, first.scope, first.match, first.kind, "changed example", "x", "note"), *MASK_PATTERNS[1:])
    assert masking_fingerprint(edited) == fp
    widened = (MaskPattern(first.id, first.scope, first.match + "?", first.kind, first.example, first.source), *MASK_PATTERNS[1:])
    assert masking_fingerprint(widened) != fp


# --- 生成文書 ---


def test_generated_markdown_matches_the_committed_file():
    assert DOC.read_text(encoding="utf-8") == render_markdown(), (
        f"伏せる表と {DOC.relative_to(ROOT)} がずれています。再生成してください: {GENERATE_COMMAND}"
    )


def test_generated_markdown_lists_every_row_and_word_and_says_do_not_edit():
    text = render_markdown()
    assert text.startswith("<!-- 自動生成。手で編集しない。 -->") and GENERATE_COMMAND in text
    assert all(f"`{p.id}`" in text for p in MASK_PATTERNS)
    assert all(f"`{w}`" in text for w in SECRET_WORDS)
    assert masking_fingerprint().digest in text
    assert render_markdown() == text


def test_mask_patterns_json_lists_every_row():
    data = json.loads(render_json())
    assert [p["id"] for p in data["patterns"]] == [p.id for p in MASK_PATTERNS]
    assert data["fingerprint"] == masking_fingerprint().digest and data["secret_words"] == list(SECRET_WORDS)


def test_cli_mask_patterns(capsys, tmp_path):
    assert main(["mask-patterns"]) == 0
    assert capsys.readouterr().out == render_markdown()
    assert main(["mask-patterns", "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["count"] == len(MASK_PATTERNS)
    out = tmp_path / "m.md"
    assert main(["mask-patterns", "--output", str(out)]) == 0
    assert out.read_text(encoding="utf-8") == render_markdown()


def test_req16_notes_record_every_row_and_secret_word():
    """完了条件: 伏せる表の全エントリと秘密語の一覧を docs/notes/req-16-llm.md に記録する。"""
    text = NOTES.read_text(encoding="utf-8")
    missing = [p.id for p in MASK_PATTERNS if f"`{p.id}`" not in text]
    assert not missing, f"req-16-llm.md に載っていない行: {missing}"
    assert all(f"`{w}`" in text for w in SECRET_WORDS)
    assert masking_fingerprint().digest in text


# --- 基準1(構造化差分の項目) ---

# 名前がこれらを含む IR の項目は、伏せる・行として判定する・伏せない(理由付き)のどれかに分類されていること
SECRET_LIKE = ("secret", "key", "password", "passw", "communit", "hash", "auth", "psk", "token", "priv", "cred")


def test_every_secret_like_ir_field_is_classified():
    """IR に項目が増えたときの伏せ漏れを防ぐ(REQ-16 Q2 の補足)。"""
    unclassified = []
    for path in fields.ir_field_paths():
        name = re.split(r"[.\[\]*]+", path.rstrip("[]*"))[-1].lower()
        if not any(word in name for word in SECRET_LIKE):
            continue
        if path in fields.MASKED_FIELDS or path in fields.LINE_FIELDS or path in fields.UNMASKED_FIELDS:
            continue
        unclassified.append(path)
    assert not unclassified, f"伏せる・伏せない(理由付き)のどちらにも分類されていない IR の項目: {unclassified}"


def test_classified_fields_exist_in_the_ir():
    known = set(fields.ir_field_paths())
    for table in (fields.MASKED_FIELDS, fields.UNMASKED_FIELDS):
        assert set(table) <= known, set(table) - known
    assert set(fields.LINE_FIELDS) - {"unparsed[]"} <= known | {"vendor_specific.*"}
    assert all(reason for reason in fields.UNMASKED_FIELDS.values())


def test_diff_paths_map_to_field_names():
    assert fields.diff_base("global", ("users", "admin", "secret")) == "global.users.*.secret"
    assert fields.diff_base("acls", ("entries", "10")) == "acls.*.entries[]"
    assert fields.diff_base("interfaces", ("switchport", "access_vlan")) == "interfaces.*.switchport.access_vlan"
    assert fields.diff_base("global", ("certificate_chains", "TP-1")) == "global.certificate_chains.*"
    assert fields.diff_base("bgp", ("neighbors", "192.0.2.3", "options")) == "bgp.neighbors.*.options"
    assert fields.diff_base("bgp", ("local_as",)) == "bgp.local_as"


def test_bgp_options_are_judged_as_lines_under_router_bgp():
    assert fields.line_ancestors("bgp.neighbors.*.options[]") == ("router bgp",)
    assert "bgp.neighbors.*.password_configured" in fields.UNMASKED_FIELDS


def test_line_options_are_judged_as_lines_under_line():
    """line の options は line の見出しを祖先にした行として判定する。access_class は ACL の名前なので一覧に無い(REQ-84)。"""
    assert fields.line_ancestors("lines.*.options[]") == ("line",)
    assert "lines.*.access_class[]" in fields.ir_field_paths()
    for table in (fields.MASKED_FIELDS, fields.LINE_FIELDS, fields.UNMASKED_FIELDS):
        assert not any(path.startswith("lines.*.access_class") for path in table)


def test_interface_hsrp_and_port_security_are_judged_as_lines_under_interface():
    """HSRP とポートの守りの行は interface を祖先にした行として判定する(REQ-79)。
    当てた ACL は ACL の名前なので一覧に無い(REQ-68)。"""
    assert fields.line_ancestors("interfaces.*.hsrp[]") == ("interface",)
    assert fields.line_ancestors("interfaces.*.port_security[]") == ("interface",)
    assert "interfaces.*.hsrp[]" not in fields.LINE_PREFIXES
    assert "interfaces.*.access_groups[]" in fields.ir_field_paths()
    for table in (fields.MASKED_FIELDS, fields.LINE_FIELDS, fields.UNMASKED_FIELDS):
        assert not any(path.startswith("interfaces.*.access_groups") for path in table)


def test_bgp_structured_diff_does_not_send_the_password():
    """bgp の構造化差分には password_configured の真偽だけが出て、値は出ない(REQ-46 §5)。"""
    before = "router bgp 65000\n neighbor 192.0.2.2 remote-as 65001\n"
    after = (
        before + " neighbor 192.0.2.2 send-community both\n"
        " neighbor 192.0.2.3 remote-as 65002\n neighbor 192.0.2.3 password 7 VALUE-BGP\n"
        " neighbor 192.0.2.3 ebgp-multihop 3\n"
    )
    llm = run_compare(
        CompareRequest(SideInput(before, "before.txt"), SideInput(after, "after.txt"), mode="structured"),
        llm=LlmRequest(dry_run=True),
    ).llm
    assert llm.source == "structured"
    assert "password_configured" in llm.payload
    assert "send-community both" in llm.payload and "ebgp-multihop 3" in llm.payload
    assert "VALUE" not in llm.payload


# --- 被覆の測定(送らなかった形の一覧を出す手段。ADR-0019 決定6) ---


def test_mask_coverage_counts_the_four_kinds(tmp_path):
    cfg = tmp_path / "a.txt"
    cfg.write_text(
        "hostname r1\nenable secret 9 VALUE-1\nno enable password\n"
        "interface Serial0\n ppp chap password 0 VALUE-2\n",
        encoding="utf-8",
    )
    report = measure(resolve_paths([str(tmp_path)]))
    assert dict(report.counts) == {"plain": 2, "mask": 1, "pass": 1, "unsent": 1}
    assert list(report.shapes) == [("interface", "ppp chap password …")]


def test_cli_mask_coverage_shows_no_values(capsys, tmp_path):
    cfg = tmp_path / "a.txt"
    cfg.write_text("interface Serial0\n ppp chap password 0 VALUE-2\n", encoding="utf-8")
    assert main(["mask-coverage", str(cfg)]) == 0
    out = capsys.readouterr().out
    assert "ppp chap password …" in out and "VALUE" not in out
    assert main(["mask-coverage", str(cfg), "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["counts"]["unsent"] == 1 and "VALUE" not in json.dumps(data)
    assert main(["mask-coverage", str(tmp_path / "missing")]) == 2
    capsys.readouterr()


# コーパスでの実測値(ADR-0019 Action Item 6)。表を変えたら mask-coverage で測り直し、ここと req-16-llm.md を直す。
# REQ-20(秘密語 snmp)で 229,593 / 1,721 / 1,358 / 764 から変わった(docs/notes/req-20-fujitsu-masking.md)
# REQ-184(割れた秘密の行のかたまりと形の一覧。ADR-0137)で 229,306 / 1,724 / 1,643 / 763 から変わった(docs/notes/req-16-llm.md)
# REQ-198(形の一覧の行もかたまりの判定に入れる)で 229,187 / 1,583 / 1,488 / 1,178 から変わった(docs/notes/req-16-llm.md)
# REQ-200(HSRP・VRRP の認証とセルラーのモデムの行を形の一覧に足す。ADR-0141)で 229,165 / 1,583 / 1,488 / 1,200 から変わった
# REQ-202(秘密語のゲートで記号の区切りと大文字・小文字の違いも見る。ADR-0143)で 229,153 / 1,583 / 1,488 / 1,212 から変わった
# REQ-203(秘密語に client-secret・psk・access-key を足す。ADR-0145)で 229,082 / 1,583 / 1,490 / 1,281 から変わった
# REQ-277(秘密語の無い秘密の行を行の頭の形で表に回す。ADR-0198)で 229,050 / 1,583 / 1,490 / 1,313 から変わった
# REQ-278(ほかの機種の秘密語・行の頭の形・表の行を足す。ADR-0198)で 229,032 / 1,601 / 1,490 / 1,313 から変わった。
# 「送らない」が 1 行減るのは、Arista の `cipher v1.0 SHA256:…`(暗号の名前の一覧。今までは語 sha256 で止まっていた)が pass で送られるため
# REQ-315(伏せた行の key=value・行の途中のヘッダー・コマンドの秘密の引数。ADR-0219)で 229,002 / 1,601 / 1,521 / 1,312 から変わった。
# 動いたのは plain から mask への 28 行だけ(FortiGate の terraform のひな形の ` LICENSE-TOKEN:<値> …`)
# REQ-318(割れた秘密の行のかたまりの最後の行にも秘密語があれば、そこから続けて見る。ADR-0222)で 228,974 / 1,629 / 1,521 / 1,312 から変わった。
# 動いたのは plain から unsent への 3 行だけ(Arista の 1 つのファイルの `isis authentication mode md5` →
# `isis authentication key <num> password` → 次の行。次の行は `spanning-tree guard none`・`!`・`ip address virtual <ipv4>` が 1 行ずつ)。
# 2 行目が「秘密語で終わる行は次の行まで」の決まりで次の行を取るため、1 行目からのかたまりがつながった。3 行は秘密の値ではない
# REQ-335(秘密語 plain と Huawei の行の頭の形 GH-27〜30。ADR-0230)で 228,971 / 1,629 / 1,521 / 1,315 から変わった。
# 動いたのは plain から unsent への 266 行だけ(FortiGate の通知メールのひな形の `Content-Type: text/plain; …` が 133 行と、
# そのすぐ次の `MIME-Version: 1.0` が 133 行。後者はかたまりの決まりで 2 行まとめて送らなくなる)。送らない側から送る側に変わる行は無い
CORPUS_COUNTS = {"plain": 228_705, "mask": 1_629, "pass": 1_521, "unsent": 1_581}
CORPUS_PEM = (36, 757)


@pytest.mark.skipif(not CORPUS.is_dir(), reason="corpus/distribution が無い(リポジトリに含めない)")
def test_corpus_counts_are_fixed():
    report = measure(resolve_paths([str(CORPUS)]))
    assert {c: report.counts[c] for c in CORPUS_COUNTS} == CORPUS_COUNTS
    assert (report.pem_blocks, report.pem_lines) == CORPUS_PEM


def test_core_and_analyzer_do_not_read_settings():
    """core と llm_analyzer は設定もキーも読まない(ADR-0015 決定5)。"""
    for folder in ("core", "llm_analyzer"):
        for path in (ROOT / "src" / "driftpilot" / folder).glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            names = [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
            names += [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
            assert not [n for n in names if n.startswith("driftpilot.llm_settings")], path
            text = path.read_text(encoding="utf-8")
            assert "DRIFTPILOT_LLM_API_KEY" not in text and "os.environ" not in text, path
