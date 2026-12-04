"""伏せる判定(DriftPilot の test_llm_masking.py から写した。REQ-03、ADR-0003)。ゲート → 表 → 送らない、の3段と、伏せる表。

値はすべて架空(`VALUE-…` の目印)。目印が送る内容や記録に残らないことを確かめる。
写さなかったもの(DriftPilot にしかない部品を使う18件。vendor.toml に一覧): 比較機能を通す3件・項目の分類を使う6件・
表の文書生成とコマンドの4件・網羅の測定とコーパスの3件・DriftPilot の文書を読む1件・設定読みを見る1件。
"""

import re
from pathlib import Path

import pytest

from commandpilot.safety.masking.mask_patterns import (
    MASK_PATTERNS,
    SECRET_WORDS,
    MaskPattern,
    compiled,
    masking_fingerprint,
    validate,
)
from commandpilot.safety.masking.masking import (
    Masker,
    SymbolTable,
    ancestors_by_indent,
    block_index,
    normalize_words,
    pem_blocks,
    scope_matches,
)

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "commandpilot" / "safety" / "masking"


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

    monkeypatch.setattr("commandpilot.safety.masking.masking.compiled", spy)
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
        if path.name == "fold.py":
            continue  # 写し元では別のフォルダ(coverage_report)にあり、もともとこの検査の外。行の形を畳む語の規則で、伏せる判定ではない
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


# --- 基準1(構造化差分の項目) ---

# 名前がこれらを含む IR の項目は、伏せる・行として判定する・伏せない(理由付き)のどれかに分類されていること
SECRET_LIKE = ("secret", "key", "password", "passw", "communit", "hash", "auth", "psk", "token", "priv", "cred")
