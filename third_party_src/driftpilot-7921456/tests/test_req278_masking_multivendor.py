"""REQ-278 / ADR-0198 決定 1・2・3: ほかの機種(ヤマハ・NEC・Huawei・Gaia・F5・Junos・Aruba など)の秘密語・行の頭の形・伏せる表の行。

書式を確かめた形(docs/notes/masking-holes-2026-11.md の「確」)の値だけを伏せ、ほかの語は送る。確かめていない形(「未」)は
判定に回って表に当たらず、送らない側に落ちる。語を足したことで判定に回る無害な行(暗号の名前の一覧など)は pass で今までどおり送る。
値はすべて架空(`Zq7EXAMPLE…`)。アドレスは RFC 5737 の 192.0.2.x。失敗の文には値を出さない。窓は開かない。AI は呼ばない。
"""

from collections import Counter
from pathlib import Path

import pytest

from driftpilot.llm_analyzer import mask_docs, masking
from driftpilot.llm_analyzer.mask_coverage import MaskCoverage
from driftpilot.llm_analyzer.mask_coverage import measure_text as coverage_measure_text
from driftpilot.llm_analyzer.mask_patterns import (
    GATE_HEADS,
    MASK_PATTERNS,
    SECRET_WORDS,
    validate,
    validate_forms,
    validate_gate_heads,
)
from driftpilot.llm_analyzer.masking import (
    Masker,
    ancestors_by_indent,
    block_index,
    gate_head,
    pem_blocks,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
MARK = "<値>"
VALUE = "Zq7EXAMPLEv1"

NEW_WORDS = (
    "privacy-key hello-authentication-key preauthentication-secret plain-text-password-value simple-password "
    "local-password SECRET-DATA community-name snmp-community password-hash expert-password-hash grub2-password-hash "
    "bind-pw auth-password-encrypted privacy-password-encrypted cookie-encryption-passphrase encrypt-cookie-secret "
    "secret-password manualkey pin-code puk smtp-auth wpa-psk encrypted-key encrypted-secret shared-secret auth-code "
    "license-key preshared-key string-key cipher authtype blob"
).split()
ADDENDUM_WORDS = (
    "authentication-password privacy-password plain-text-password default-chap-secret default-password "
    "auth-password priv-password service-passphrase"
).split()
NEW_HEAD_IDS = {f"GH-{n:02d}" for n in range(7, 14)}
NEW_ROW_IDS = [f"MSK-{n}" for n in range(110, 165)]

NONE: tuple[str, ...] = ()
MONITOR = ("ltm monitor module-score MOD1",)
DYNAD = ("sys dynad key KEY1",)
LTM_CIPHER = ("ltm cipher rule RULE1",)
MGMT_SSH = ("management ssh",)
MAC_SEC = ("mac security",)
MGMT_SEC = ("management security",)
SSL_PROFILE = ("management security", "ssl profile PROFILE1")
LTE = ("config system lte-modem",)

# --- §4 の mask の例(`<値>` が伏せる位置)。(行, 祖先, 表の ID, Junos の形か) ---
# Junos の形(MSK-77 と同じ)は、`"` ごと値の語として伏せる(`"<値>"` → `<secret:N>`)。ほかの `"` の形は `"` の中だけを伏せる
MASK_CASES = [
    ("usbmem authentication password-file pw.txt plain <値>", NONE, "MSK-164", False),
    ("add mcvr vrid 10 priority 100 priority-delta 10 authtype simple <値> hello-interval 1", NONE, "MSK-110", False),
    ("set mcvr vrid 10 authtype simple <値>", NONE, "MSK-111", False),
    ('set ospf interface eth0 authtype simple "<値>"', NONE, "MSK-112", False),
    ("set user admin password-hash <値>", NONE, "MSK-114", False),
    ("set expert-password-hash <値>", NONE, "MSK-115", False),
    ("set grub2-password-hash <値>", NONE, "MSK-116", False),
    ("snmp-agent usm-user v3 U1 authentication-mode sha cipher <値>", NONE, "MSK-118", False),
    ("snmp-agent usm-user v3 U1 privacy-mode aes128 cipher <値>", NONE, "MSK-119", False),
    ("authentication secret-password 0 user1 <値>", NONE, "MSK-121", False),
    ("web-auth username user1 secret-password <値>", NONE, "MSK-122", False),
    ("http-server cross-site secret-password <値>", NONE, "MSK-123", False),
    ("tunnel v6pv user user1 secret-password <値>", NONE, "MSK-124", False),
    ("ipsec manualkey TUN1 key-type char esp-des <値> esp-md5 <値>", NONE, "MSK-125", False),
    ("mobile pin-code plain <値>", NONE, "MSK-126", False),
    ("mobile puk <値> <値>", NONE, "MSK-127", False),
    ("mobile pin-auth enable <値>", NONE, "MSK-128", False),
    ("login user user1 encrypted <値>", NONE, "MSK-129", False),
    ("login user user1 <値>", NONE, "MSK-130", False),
    ("snmpv3 usm user 1 user1 group grp1 sha <値> aes128-cfb <値>", NONE, "MSK-131", False),
    ("mail server smtp 1 mail.example.com port=587 smtp-auth user1 <値> cram-md5 smtps", NONE, "MSK-133", False),
    ("mail server pop 1 mail.example.com apop user1 <値>", NONE, "MSK-134", False),
    ("ipsec ike xauth myname 192.0.2.1 user1 <値>", NONE, "MSK-135", False),
    ("ipsec ike eap myname 192.0.2.1 user1 <値>", NONE, "MSK-136", False),
    ('radius-server host 192.0.2.1 encrypted-key "<値>"', NONE, "MSK-137", False),
    ('tacacs-server host 192.0.2.2 encrypted-key "<値>"', NONE, "MSK-138", False),
    ('aaa port-access supplicant 1 identity "user1" encrypted-secret "<値>"', NONE, "MSK-139", False),
    ('encrypted-key "<値>"', NONE, "MSK-140", False),
    ("auth-password-encrypted <値>", NONE, "MSK-141", False),
    ("privacy-password-encrypted <値>", NONE, "MSK-142", False),
    ("bind-pw <値>", NONE, "MSK-143", False),
    ("cookie-encryption-passphrase <値>", NONE, "MSK-144", False),
    ("encrypt-cookie-secret <値>", NONE, "MSK-145", False),
    ('community-name "<値>"; ## SECRET-DATA', NONE, "MSK-146", True),
    ("community-name <値>", NONE, "MSK-147", False),
    ("snmp-community <値>", MONITOR, "MSK-148", False),
    ("blob <値>", DYNAD, "MSK-149", False),
    ('privacy-key "<値>"; ## SECRET-DATA', NONE, "MSK-151", True),
    ('hello-authentication-key "<値>"; ## SECRET-DATA', NONE, "MSK-152", True),
    ('plain-text-password-value "<値>"; ## SECRET-DATA', NONE, "MSK-153", True),
    ('simple-password "<値>"; ## SECRET-DATA', NONE, "MSK-154", True),
    ('ssh-dsa "<値>"; ## SECRET-DATA', NONE, "MSK-155", True),
]

# 同じ行の別の綴り(表の行が書式の違いを受け止める)
MASK_VARIANTS = [
    ("add mcvr vrid 10 authtype simple <値>", NONE, "MSK-110", False),
    ("add mcvr vrid 10 priority 100 authtype simple <値> hello-interval 1", NONE, "MSK-110", False),
    ("authentication secret-password 1 user1 <値>", NONE, "MSK-121", False),
    ("authentication secret-password 0 user1 <値>", ("ppp profile PPP1",), "MSK-121", False),
    ("snmp-agent usm-user v3 U1 authentication-mode sha2-256 cipher <値>", NONE, "MSK-118", False),
    ("ipsec manualkey TUN1 esp-3des <値>", NONE, "MSK-125", False),
    ("ipsec manualkey TUN1 esp-md5 <値>", NONE, "MSK-125", False),
    ("ipsec manualkey TUN1 key-type char ah-md5 <値>", NONE, "MSK-125", False),
    ("snmpv3 usm user 1 user1 md5 <値>", NONE, "MSK-131", False),
    ("snmpv3 usm user 2 user2 sha <値> des-cbc <値>", NONE, "MSK-131", False),
    ("mail server smtp 1 mail.example.com smtp-auth user1 <値>", NONE, "MSK-133", False),
    ("mail server pop 1 mail.example.com pop3 user1 <値>", NONE, "MSK-134", False),
    ('radius-server encrypted-key "<値>"', NONE, "MSK-137", False),
    ("community-name <値>;", NONE, "MSK-146", False),
    ("privacy-key <値>;", NONE, "MSK-151", False),
]


def fill(template: str, whole_token: bool) -> tuple[str, str]:
    """`<値>` ごとに別の架空の値を入れた行と、送るはずの文(`<secret:1>`、`<secret:2>` …)を返す。"""
    line, expected = template, template
    marker = f'"{MARK}"' if whole_token else MARK
    for number in range(1, template.count(MARK) + 1):
        value = f"Zq7EXAMPLEv{number}"
        line = line.replace(marker, f'"{value}"' if whole_token else value, 1)
        expected = expected.replace(marker, f"<secret:{number}>", 1)
    return line, expected


# --- 1. mask の例 ---


@pytest.mark.parametrize(
    ("template", "ancestors", "row_id", "whole_token"),
    MASK_CASES + MASK_VARIANTS,
    ids=[c[0] for c in MASK_CASES + MASK_VARIANTS],
)
def test_mask_examples_mask_only_the_value_position(template, ancestors, row_id, whole_token):
    line, expected = fill(template, whole_token)
    judged = Masker().judge(line, ancestors)
    assert judged.decision == "mask" and judged.pattern_id == row_id, template
    assert judged.text == expected, template  # ほかの語は残る
    assert "Zq7EXAMPLE" not in judged.text


def test_every_new_mask_row_is_covered_by_an_example_and_its_example_is_in_the_cases():
    new_mask = {p.id for p in MASK_PATTERNS if p.id in NEW_ROW_IDS and p.kind == "mask"}
    assert len(new_mask) == 42
    assert {row_id for _, _, row_id, _ in MASK_CASES} == new_mask
    assert {p.id for p in MASK_PATTERNS if p.id in NEW_ROW_IDS} == set(NEW_ROW_IDS)
    ids = [p.id for p in MASK_PATTERNS]
    assert ids.index("MSK-110") > ids.index("MSK-80")  # 今までの行より後ろ(今までの判定を変えない)
    assert ids[ids.index("MSK-110") : ids.index("MSK-110") + 55] == NEW_ROW_IDS


def test_the_table_examples_of_the_new_rows_are_the_cases_templates():
    examples = {p.id: p.example for p in MASK_PATTERNS if p.kind == "mask" and p.id in NEW_ROW_IDS}
    for template, _, row_id, _ in MASK_CASES:
        assert examples[row_id] == template, row_id


def test_the_same_value_gets_the_same_symbol_in_one_line_and_other_values_other_symbols():
    masker = Masker()
    same = masker.judge(f"mobile puk {VALUE} {VALUE}")
    other = masker.judge("mobile puk Zq7EXAMPLEv2 Zq7EXAMPLEv3")
    assert same.text == "mobile puk <secret:1> <secret:1>"
    assert other.text == "mobile puk <secret:2> <secret:3>"


def test_the_yamaha_value_star_of_a_real_device_is_masked_too():
    judged = Masker().judge("login user user1 *")
    assert (judged.decision, judged.pattern_id, judged.text) == ("mask", "MSK-130", "login user user1 <secret:1>")


def test_the_junos_public_key_line_masks_everything_inside_the_quotes():
    line = 'ssh-dsa "ssh-dss Zq7EXAMPLEkey user1@host.example"; ## SECRET-DATA'
    judged = Masker().judge(line, ("system", "login", "user admin", "authentication"))
    assert (judged.decision, judged.pattern_id) == ("mask", "MSK-155")
    # 行頭の語(ssh-dsa)と行の終わりの印は送り、種類も注釈も含む `"` の中は全部伏せる
    assert judged.text == "ssh-dsa <secret:1>; ## SECRET-DATA"
    assert "Zq7EXAMPLEkey" not in judged.text and "user1@host.example" not in judged.text
    for kind in ("ssh-ecdsa", "ecdsa-sha2-nistp256-key", "public-key"):
        other = Masker().judge(f'{kind} "{VALUE}"; ## SECRET-DATA')
        assert other.decision == "mask" and other.text == f"{kind} <secret:1>; ## SECRET-DATA"


# --- 2. pass の例 ---

PASS_CASES = [
    ("set mcvr vrid 10 authtype none", NONE, "MSK-113"),
    ("add mcvr vrid 10 priority 100 authtype none hello-interval 1", NONE, "MSK-113"),
    ("add mcvr vrid 10 authtype none", NONE, "MSK-113"),
    ("set ospf interface eth0 authtype none", NONE, "MSK-113"),
    ("set ssh server cipher aes256-ctr on", NONE, "MSK-117"),
    ("set ssh server cipher aes128-ctr off", NONE, "MSK-117"),
    ("ssh server cipher aes256_gcm aes128_gcm", NONE, "MSK-120"),
    ("ssh client cipher aes256_ctr aes128_ctr", NONE, "MSK-120"),
    ("snmpv3 usm user 1 user1 group grp1", NONE, "MSK-132"),
    ("snmpv3 usm user 1 user1", NONE, "MSK-132"),
    ("cipher DEFAULT:!SSLV3", LTM_CIPHER, "MSK-150"),
    ("cipher aes256-ctr aes128-ctr", MGMT_SSH, "MSK-156"),
    ("cipher aes256-gcm-xpn", MAC_SEC, "MSK-157"),
    ("session shared-secret profile Secret1", MGMT_SEC, "MSK-158"),
    ("set authtype pap", LTE, "MSK-159"),
    ("set authtype none", LTE, "MSK-159"),
    ("set authtype chap", LTE, "MSK-159"),
    ("config vpn ipsec manualkey", NONE, "MSK-160"),
    ("config switch-controller snmp-community", NONE, "MSK-160"),
    ("ssh server algorithms cipher aes256-ctr aes128-ctr", NONE, "MSK-161"),
    ("ssh client algorithms cipher aes128-ctr", NONE, "MSK-161"),
    ("ssh server enable cipher aes256-ctr", NONE, "MSK-161"),
    ("ssl cipher tlsv1.2 custom AES256-SHA", NONE, "MSK-162"),
    ("ssh cipher encryption high", NONE, "MSK-162"),
    ("ssh cipher integrity medium", NONE, "MSK-162"),
    ("cipher v1.3 TLS_AES_256_GCM_SHA384", SSL_PROFILE, "MSK-163"),
    ("cipher v1.0 SHA256:ECDHE-RSA-AES256-SHA384", SSL_PROFILE, "MSK-163"),
]


@pytest.mark.parametrize(("line", "ancestors", "row_id"), PASS_CASES, ids=[c[0] for c in PASS_CASES])
def test_harmless_lines_with_the_new_words_are_sent_as_they_are(line, ancestors, row_id):
    judged = Masker().judge(line, ancestors)
    assert (judged.decision, judged.pattern_id, judged.text) == ("pass", row_id, line)


def test_every_new_pass_row_is_covered_and_the_examples_are_the_cases_lines():
    new_pass = {p.id for p in MASK_PATTERNS if p.id in NEW_ROW_IDS and p.kind == "pass"}
    assert len(new_pass) == 13
    assert {row_id for _, _, row_id in PASS_CASES} == new_pass
    examples = {p.id: p.example for p in MASK_PATTERNS if p.id in new_pass}
    lines = {(row_id, line) for line, _, row_id in PASS_CASES}
    assert all((row_id, example) in lines for row_id, example in examples.items())


@pytest.mark.parametrize("line", ["ssh server cipher aes256_gcm aes128_gcm", "ssh client cipher aes256_ctr"])
def test_huawei_cipher_lists_are_sent_wherever_they_are(line):
    assert Masker().judge(line, ("ssh server",)).decision == "pass"
    assert Masker().judge(line).decision == "pass"


def test_the_yamaha_login_user_with_only_a_name_is_sent_as_it_is():
    judged = Masker().judge("login user user1")
    assert (judged.decision, judged.pattern_id, judged.text) == ("plain", None, "login user user1")
    assert gate_head("login user user1") is None  # 頭の形(GH-07)に当たらない
    assert gate_head("login user user1 *") == "GH-07"


# --- 3. 「未」の形と、確かめていない綴りは送らない ---

V = VALUE
UNSENT_CASES = [
    # H-08 Huawei の通知先の暗号文
    f"snmp-agent target-host trap address udp-domain 192.0.2.1 params securityname cipher {V} v2c",
    # H-09 Huawei の OSPF・VRRP の認証
    f"authentication-mode hmac-sha256 key-id 1 cipher {V}",
    # H-10 Huawei のそのほかの認証
    f"area-authentication-mode hmac-sha256 key-id 1 cipher {V}",
    f"authentication-mode sha1 1 cipher {V}",
    f"sa string-key outbound esp cipher {V}",
    f"ntp-service authentication-keyid 1 authentication-mode hmac-sha256 cipher {V}",
    f"mpls rsvp-te authentication cipher {V}",
    # H-20 ヤマハ NVR700W の無線 LAN
    f"wlan security wlan1 wpa-psk ascii {V}",
    # H-36・H-39 Junos
    f'preauthentication-secret "{V}";',
    f'local-password "{V}";',
    # H-42 PAN-OS の XML のタグ(名前が秘密語のタグを判定する)
    f"<shared-secret>{V}</shared-secret>",
    f"<auth-code>{V}</auth-code>",
    f"<license-key>{V}</license-key>",
    # H-43 Si-R
    f"ike preshared-key add 192.0.2.1 text {V}",
    # ADR-0198 の追記の 8 語(1 語に 1 行)
    f'set snmp v3 usm local-engine user U1 authentication-sha authentication-password "{V}"',
    f'set snmp v3 usm local-engine user U1 privacy-aes128 privacy-password "{V}"',
    f'set system root-authentication plain-text-password "{V}"',
    f'set access profile P1 default-chap-secret "{V}"',
    f'set access profile P1 default-password "{V}"',
    f"set deviceconfig system snmp-setting access-setting version v3 users U1 auth-password {V}",
    f"set deviceconfig system snmp-setting access-setting version v3 users U1 priv-password {V}",
    f"set deviceconfig system service-passphrase {V}",
    # H-08〜H-10 の同形の別の綴り(確かめた語の外)
    f"snmp-agent usm-user v3 U1 privacy-mode aes256 cipher {V}",
    f"snmp-agent usm-user v3 U1 authentication-mode md5 cipher {V}",
    # NEC の確かめていない鍵の種類
    f"ipsec manualkey TUN1 esp-aes {V}",
    f"ipsec manualkey TUN1 esp-des {V} esp-sha1 {V}",
    # 認証なしの形に値の付いた行
    f"set mcvr vrid 10 authtype none {V}",
    f"set ospf interface eth0 authtype md5 secret {V}",
    # 場所の条件に合わない
    f"blob {V}",
    f"snmp-community {V}",
    f"cipher {V}",
    # 名前だけで終わる encrypted
    "login user user1 encrypted",
    # ヤマハの snmpv3 の確かめていない後続
    f"snmpv3 usm user 1 user1 sha {V} unknown {V}",
    # ヤマハのメールの確かめていない後続
    f"mail server pop 1 mail.example.com pop3 user1 {V} extra",
    # 今までの行(MSK-102)の確かめていない version
    f"snmp-agent ip host 192.0.2.1 {V} version 9",
]


@pytest.mark.parametrize("line", UNSENT_CASES, ids=[c[:60] for c in UNSENT_CASES])
def test_unconfirmed_forms_are_not_sent_and_the_record_has_no_value(line):
    judged = Masker().judge(line)
    assert judged.decision == "unsent" and judged.text is None, line
    assert judged.shape and "Zq7EXAMPLE" not in judged.shape
    assert judged.pattern_id is None


def test_the_xml_tags_are_judged_by_the_tag_name():
    assert Masker().gated("<shared-secret>x</shared-secret>")
    assert Masker().gated("<license-key>x</license-key>")
    assert not Masker().gated("<server>x</server>")


@pytest.mark.parametrize("word", [*NEW_WORDS, *ADDENDUM_WORDS])
def test_every_new_word_also_gates_an_xml_tag(word):
    line = f"<{word}>{VALUE}</{word}>"
    judged = Masker().judge(line)
    assert Masker().gated(line)
    assert judged.decision == "unsent" and judged.text is None
    assert VALUE not in judged.shape


@pytest.mark.parametrize("word", ADDENDUM_WORDS)
def test_each_addendum_word_sends_a_line_with_it_to_the_judgement(word):
    line = f"set example item U1 {word} {VALUE}"
    assert Masker().gated(line)
    assert Masker().judge(line).decision == "unsent"


def test_the_usbmem_password_file_line_masks_only_the_plain_value():
    line = f"usbmem authentication password-file pw.txt plain {VALUE}"
    judged = Masker().judge(line)
    assert (judged.decision, judged.pattern_id, judged.text) == (
        "mask", "MSK-164", "usbmem authentication password-file pw.txt plain <secret:1>"
    )
    assert "password-file" not in SECRET_WORDS


@pytest.mark.parametrize("tail", [
    f"password-file pw.txt encrypted {VALUE}",
    f"password-file pw.txt plain {VALUE} unknown {VALUE}",
    "password-file pw.txt plain",
    "password-file plain",
    f"username user1 password-file pw.txt plain {VALUE}",
    f"unknown {VALUE} password-file pw.txt plain {VALUE}",
])
def test_usbmem_unknown_forms_and_missing_values_are_not_sent(tail):
    judged = Masker().judge("usbmem authentication " + tail)
    assert (judged.decision, judged.pattern_id, judged.text, judged.shape) == (
        "unsent", None, None, "[top] GH-13 …"
    )


@pytest.mark.parametrize(
    ("line", "head_id"),
    [
        (f"login user user1 {VALUE}", "GH-07"),
        (f"snmpv3 usm user 1 user1 sha {VALUE}", "GH-08"),
        (f"mail server pop 1 mail.example.com pop3 user1 {VALUE}", "GH-09"),
        (f"ipsec ike xauth myname 192.0.2.1 user1 {VALUE}", "GH-10"),
        (f"ipsec ike eap myname 192.0.2.1 user1 {VALUE}", "GH-10"),
        (f"mobile pin-auth enable {VALUE}", "GH-11"),
        (f"usbmem authentication password-file pw.txt plain {VALUE}", "GH-13"),
    ],
)
def test_the_new_heads_send_a_line_with_no_secret_word_to_the_judgement(line, head_id):
    has_plain = "plain" in line.split()  # REQ-335 で語 plain が秘密語になった(`… plain <値>` の GH-13 の行だけ秘密語がある)
    assert bool(Masker().gated(line)) == has_plain  # plain を含む行以外は秘密語が無い
    assert gate_head(line) == head_id
    assert Masker().judge(line).decision != "plain"


def test_a_head_without_a_row_records_only_the_head_id():
    judged = Masker().judge(f"ike preshared-key add 192.0.2.1 text {VALUE}")
    assert judged.decision == "unsent" and judged.shape == "[top] GH-12 …"


# --- 4. fixtures の判定が、この依頼の前から「送らない」に変わっていない ---


def _judge_all(text: str, masker: Masker) -> list[str]:
    """`mask-coverage` と同じ手順(かたまり・PEM も含む)で、空行を除く各行の判定を返す。"""
    lines = text.splitlines()
    ancestors = ancestors_by_indent(lines, masker)
    blocks = block_index(lines, masker)
    pem = {index for start, end in pem_blocks(lines) for index in range(start, end + 1)}
    decisions: list[str] = []
    for index, line in enumerate(lines):
        if index in pem or index in blocks:
            decisions.append("unsent")
            continue
        if not line.strip():
            continue
        decisions.append(masker.judge(line, ancestors[index]).decision)
    return decisions


def _fixture_texts(*, without_req300: bool = False) -> list[tuple[str, str]]:
    texts = []
    for path in sorted(FIXTURES.rglob("*")):
        if not path.is_file():
            continue
        if without_req300 and ("req300_yamaha" in path.parts or "req349_f5" in path.parts):
            # REQ-300 の fixtures は、送らない行(`login user …` など。依頼書 §8-8)を意図して含む(tests/test_req300_yamaha.py が確かめる)
            # REQ-349 の fixtures も、送らない行(`auth-password …` など)を意図して含む(tests/test_req349_f5.py が、送らない側になり送る文に値が出ないことを確かめる)
            continue
        try:
            texts.append((str(path.relative_to(FIXTURES)), path.read_text(encoding="utf-8")))
        except (UnicodeDecodeError, OSError):
            continue
    return texts


def test_no_fixture_line_changes_to_unsent_by_this_request(monkeypatch):
    texts = _fixture_texts(without_req300=True)
    assert texts
    after = Masker()
    after_decisions = {name: _judge_all(text, after) for name, text in texts}
    # 依頼の前: 語は今回の 41 語を除き、表は MSK-110〜164 を除き、頭の形は GH-07〜13 を除く
    before = Masker(
        secret_words=(*SECRET_WORDS[: SECRET_WORDS.index("privacy-key")], "plain"),  # plain は REQ-335 の語。比べるのは REQ-278 の変更だけ
        patterns=[p for p in MASK_PATTERNS if p.id not in NEW_ROW_IDS],
    )
    monkeypatch.setattr(masking, "_GATE_HEADS", tuple(h for h in masking._GATE_HEADS if h[0] not in NEW_HEAD_IDS))
    before_decisions = {name: _judge_all(text, before) for name, text in texts}
    changed = []
    for name, decisions in after_decisions.items():
        assert len(decisions) == len(before_decisions[name]), name
        changed += [
            (name, index)
            for index, (old, new) in enumerate(zip(before_decisions[name], decisions, strict=True))
            if new == "unsent" and old != "unsent"
        ]
    assert not changed, f"送らないに変わった行: {len(changed)} 行(ファイルと位置: {changed[:5]})"
    totals = Counter(d for decisions in after_decisions.values() for d in decisions)
    assert totals["unsent"] <= Counter(d for decisions in before_decisions.values() for d in decisions)["unsent"]


def test_the_judging_loop_above_is_the_same_as_the_mask_coverage_measurement():
    texts = _fixture_texts()
    masker = Masker()
    report = MaskCoverage()
    mine: Counter[str] = Counter()
    for _, text in texts:
        coverage_measure_text(text, report, masker)
        mine.update(_judge_all(text, Masker()))
    assert {k: v for k, v in mine.items() if v} == {k: v for k, v in report.counts.items() if v}


def test_no_fixture_line_is_in_a_new_head_or_has_a_new_head_only_word_form():
    hits = []
    for name, text in _fixture_texts(without_req300=True):
        for line in text.splitlines():
            if gate_head(line) in NEW_HEAD_IDS:
                hits.append((name, " ".join(line.split())[:30]))
    assert hits == []  # 新しい頭の形に当たる fixtures の行は無い(当たれば送らない側に変わる)


# --- 5. 表と頭の形の検査 ---


def test_validate_passes_for_the_current_table_words_heads_and_forms():
    validate()
    validate_forms()
    validate_gate_heads()
    assert len(MASK_PATTERNS) == 175  # REQ-375 で MSK-173〜175(sshd の pass)を追加
    assert sum(p.kind == "mask" for p in MASK_PATTERNS) == 107
    assert sum(p.kind == "pass" for p in MASK_PATTERNS) == 68  # REQ-375 で pass を 3 行足した
    assert [head_id for head_id, _ in GATE_HEADS] == [f"GH-{n:02d}" for n in range(1, 32)]  # GH-31 は REQ-348


def test_validate_fails_without_the_new_heads_because_the_examples_have_no_secret_word():
    old_heads = tuple(h for h in GATE_HEADS if h[0] not in NEW_HEAD_IDS)
    with pytest.raises(ValueError):
        validate(gate_heads=old_heads)


def test_the_new_heads_are_the_listed_forms_and_every_scope_is_anywhere():
    heads = dict(GATE_HEADS)
    assert heads["GH-07"] == r"login user \S+ "
    assert heads["GH-08"] == "snmpv3 usm user "
    assert heads["GH-09"] == r"mail server pop \d+ "
    assert heads["GH-10"] == "ipsec ike (?:xauth|eap) myname "
    assert heads["GH-11"] == "mobile pin-auth enable "
    assert heads["GH-12"] == "ike preshared-key add "
    assert heads["GH-13"] == "usbmem authentication "
    from driftpilot.llm_analyzer.mask_patterns import GATE_HEAD_SCOPES

    assert not NEW_HEAD_IDS & set(GATE_HEAD_SCOPES)


def test_the_new_secret_words_are_at_the_end_in_the_requests_order():
    assert list(SECRET_WORDS[SECRET_WORDS.index(NEW_WORDS[0]) : SECRET_WORDS.index(NEW_WORDS[0]) + len(NEW_WORDS) + len(ADDENDUM_WORDS)]) == [*NEW_WORDS, *ADDENDUM_WORDS]
    assert len(SECRET_WORDS) == 104  # REQ-295 が AOS-CX の 4 語を足し(99 → 103)、REQ-335 が plain を足した(→ 104)
    assert len(NEW_WORDS) == 33 and len(ADDENDUM_WORDS) == 8
    forbidden = {"authentication", "value", "event", "trap", "simple", "encrypted", "send-community", "password-file"}
    assert not forbidden & set(SECRET_WORDS)


def test_send_community_and_the_other_words_not_added_still_go_to_the_judgement_as_before():
    for line in ("neighbor 192.0.2.1 send-community", "aaa authentication login default local", "set value x"):
        assert Masker().judge(line).decision == "plain", line


# --- 6. 文書 ---


def test_the_masking_patterns_doc_matches_the_command_output():
    text = (ROOT / "docs" / "notes" / "masking-patterns.md").read_text(encoding="utf-8")
    assert text == mask_docs.render_markdown()
    for head_id in sorted(NEW_HEAD_IDS):
        assert f"`{head_id}`" in text
    for row_id in ("MSK-110", "MSK-164"):
        assert f"`{row_id}`" in text
    for word in (*NEW_WORDS, *ADDENDUM_WORDS):
        assert f"`{word}`" in text


# --- レビューの指摘: 暗号の一覧の pass は、秘密語や未確認の末尾の付いた行を通さない ---

# (表の ID, 通常の行の頭の部分, 祖先)。頭の部分の後ろに、秘密語と架空の値を付けた行を作る
CIPHER_PASS_ROWS = [
    ("MSK-120", "ssh server cipher aes256_gcm", NONE),
    ("MSK-120", "ssh client cipher aes256_ctr", NONE),
    ("MSK-150", "cipher DEFAULT:!SSLV3", LTM_CIPHER),
    ("MSK-156", "cipher aes256-ctr", MGMT_SSH),
    ("MSK-161", "ssh server algorithms cipher aes256-ctr", NONE),
    ("MSK-162", "ssl cipher tlsv1.2 custom AES256-SHA", NONE),
    ("MSK-162", "ssh cipher encryption high", NONE),
    ("MSK-163", "cipher v1.3 TLS_AES_256_GCM_SHA384", SSL_PROFILE),
]
CIPHER_IDS = [f"{r[0]} {r[1]}" for r in CIPHER_PASS_ROWS]
TRAILING_SECRET_WORDS = [
    "password", "secret", "key", "community", "md5", "sha256", "snmp", "passphrase", "SECRET-DATA", "Password:", "auth",
]


@pytest.mark.parametrize("word", TRAILING_SECRET_WORDS)
@pytest.mark.parametrize(("row_id", "head", "ancestors"), CIPHER_PASS_ROWS, ids=CIPHER_IDS)
def test_a_cipher_list_followed_by_a_secret_word_and_a_value_is_not_sent(row_id, head, ancestors, word):
    assert Masker().judge(head, ancestors).pattern_id == row_id  # 通常の行はそのまま送る
    line = f"{head} {word} {VALUE}"
    judged = Masker().judge(line, ancestors)
    assert judged.decision == "unsent" and judged.text is None, line
    assert judged.pattern_id is None
    assert judged.shape and "Zq7EXAMPLE" not in judged.shape


@pytest.mark.parametrize(("row_id", "head", "ancestors"), CIPHER_PASS_ROWS, ids=CIPHER_IDS)
def test_the_secret_word_in_the_middle_of_a_cipher_list_is_not_sent_either(row_id, head, ancestors):
    first, _, rest = head.rpartition(" ")
    line = f"{first} {rest} password {VALUE} {rest}"
    judged = Masker().judge(line, ancestors)
    assert judged.decision == "unsent" and judged.text is None, line


def test_the_gaia_cipher_on_off_line_does_not_pass_a_secret_word_as_the_name():
    assert Masker().judge("set ssh server cipher aes256-ctr on").decision == "pass"
    for line in (f"set ssh server cipher password {VALUE} on", f"set ssh server cipher secret on {VALUE}"):
        assert Masker().judge(line).decision == "unsent"


def test_the_mac_security_cipher_row_takes_one_name_that_is_not_a_secret_word():
    assert Masker().judge("cipher aes256-gcm-xpn", MAC_SEC).decision == "pass"
    assert Masker().judge("cipher password", MAC_SEC).decision == "unsent"
    assert Masker().judge(f"cipher aes256-gcm-xpn {VALUE}", MAC_SEC).decision == "unsent"


@pytest.mark.parametrize("name", ["SHA256:ECDHE-RSA-AES256-SHA384", "ECDHE+AES:!MD5", "hmac-sha256", "TLS_AES_256_GCM_SHA384"])
def test_algorithm_names_that_contain_md5_or_sha256_as_a_part_are_still_sent(name):
    assert Masker().judge(f"cipher v1.0 {name}", SSL_PROFILE).decision == "pass"


@pytest.mark.parametrize("word", ["md5", "sha256", "sha512", "SHA256"])
def test_the_word_md5_or_sha256_alone_in_a_list_is_not_passed(word):
    assert Masker().judge(f"cipher v1.0 {word} {VALUE}", SSL_PROFILE).decision == "unsent"
    assert Masker().judge(f"ssh server cipher aes256_gcm {word} {VALUE}").decision == "unsent"


def test_the_text_that_is_sent_has_no_value_for_the_cipher_lines_with_a_secret_tail():
    from driftpilot.llm_analyzer.payload import build_after_text

    after = [
        "management ssh",
        "   cipher aes256-ctr password Zq7EXAMPLEv1",
        "   cipher aes256-ctr aes128-ctr",
        "ssh server cipher aes256_gcm password Zq7EXAMPLEv2",
        "ssh server cipher aes256_gcm aes128_gcm",
        "ssh cipher encryption high secret Zq7EXAMPLEv3",
        "ssl cipher tlsv1.2 key Zq7EXAMPLEv4",
        "management security",
        "   ssl profile P1",
        "      cipher v1.3 TLS_AES_256_GCM_SHA384 shared-secret Zq7EXAMPLEv5",
        "      cipher v1.3 TLS_AES_256_GCM_SHA384",
    ]
    result = build_after_text(before_lines=[], after_lines=after, masker=Masker())
    assert "Zq7EXAMPLE" not in result.body
    # 通常の暗号の一覧の行は今までどおり送る
    assert "cipher aes256-ctr aes128-ctr" in result.body
    assert "ssh server cipher aes256_gcm aes128_gcm" in result.body
    assert "cipher v1.3 TLS_AES_256_GCM_SHA384" in result.body
