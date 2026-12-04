"""REQ-291 / ADR-0208: 伏せる表に Linux の出力の秘密の形を足す。

`/etc/shadow` のハッシュ・`Authorization` のヘッダー・`.env` の `*_KEY=` など・`mysql -p<値>` と `--password=<値>`。
値はすべて架空(`EXAMPLEONLY…`)。アドレスは RFC 5737 だけ。失敗の文には値を出さない(id と判定だけ。値が残ったかどうかは
`assert` の外で真偽にしてから確かめる)。窓は開かない。AI は呼ばない。
"""

import re
from dataclasses import asdict

import pytest

from driftpilot.diff_engine import compare_raw
from driftpilot.llm_analyzer import mask_patterns
from driftpilot.llm_analyzer.mask_patterns import (
    GATE_HEADS,
    MASK_PATTERNS,
    SECRET_WORDS,
    masking_fingerprint,
    validate,
    validate_gate_heads,
)
from driftpilot.llm_analyzer.masking import Masker, gate_head
from driftpilot.llm_analyzer.payload import build_payload
from tests.test_llm_split_secrets import groups

V = "EXAMPLEONLY"

ADDED_ROWS = [f"MSK-{n}" for n in range(167, 173)]
ADDED_HEADS = [f"GH-{n}" for n in range(15, 20)]

# 値の欄は `{v}`。(行, 期待する送る文, 表の ID)。期待する送る文の `<secret:1>` は、その行だけを判定したときの番号
MASK_CASES = [
    # --- §2 /etc/shadow(欄2の全体を伏せる。ロックの形も) ---
    ("root:$6${v}salt${v}hash:19000:0:99999:7:::", "root:<secret:1>:19000:0:99999:7:::", "MSK-167"),
    ("root:$y${v}salt${v}hash:19000:0:99999:7:::", "root:<secret:1>:19000:0:99999:7:::", "MSK-167"),
    ("admin:$2b${v}salt{v}hash:19000::99999:7:::", "admin:<secret:1>:19000::99999:7:::", "MSK-167"),
    ("root:!$6${v}salt${v}hash:19000:0:99999:7:::", "root:<secret:1>:19000:0:99999:7:::", "MSK-167"),
    ("svc:$5${v}salt${v}hash::0:99999:7:::", "svc:<secret:1>::0:99999:7:::", "MSK-167"),
    ("svc:$1${v}salt${v}hash:19000:0:99999:7:::", "svc:<secret:1>:19000:0:99999:7:::", "MSK-167"),
    ("svc:$gy${v}salt${v}hash:19000:0:99999:7:::", "svc:<secret:1>:19000:0:99999:7:::", "MSK-167"),
    # --- §3 Authorization(1語目を残して残りを伏せる。1語ならその語) ---
    ("Authorization: Bearer {v}token", "Authorization: Bearer <secret:1>", "MSK-168"),
    ("authorization: Basic {v}base64", "authorization: Basic <secret:1>", "MSK-168"),
    ("PROXY-AUTHORIZATION: Digest {v}x", "PROXY-AUTHORIZATION: Digest <secret:1>", "MSK-168"),
    ("Authorization: Digest username=ops realm=lab {v}", "Authorization: Digest <secret:1>", "MSK-168"),
    ("Authorization: {v}onlyvalue", "Authorization: <secret:1>", "MSK-168"),
    ("Proxy-Authorization: {v}onlyvalue", "Proxy-Authorization: <secret:1>", "MSK-168"),
    ("  Authorization:   Bearer   {v}token", "  Authorization: Bearer <secret:1>", "MSK-168"),
    # --- §4 .env ---
    ("API_KEY={v}key", "API_KEY=<secret:1>", "MSK-169"),
    ("DB_PASSWORD={v}pw", "DB_PASSWORD=<secret:1>", "MSK-169"),
    ("GITHUB_TOKEN={v}token", "GITHUB_TOKEN=<secret:1>", "MSK-169"),
    ("APP_SECRET={v}s", "APP_SECRET=<secret:1>", "MSK-169"),
    ("export AWS_SECRET_ACCESS_KEY={v}k", "export AWS_SECRET_ACCESS_KEY=<secret:1>", "MSK-169"),
    ('API_KEY="{v}quoted"', 'API_KEY="<secret:1>"', "MSK-169"),
    ("API_KEY='{v}quoted'", "API_KEY='<secret:1>'", "MSK-169"),
    ('API_KEY="{v} with space"', 'API_KEY="<secret:1>"', "MSK-169"),
    ("API_KEY = {v}spaced", "API_KEY = <secret:1>", "MSK-169"),
    ("api_key={v}lower", "api_key=<secret:1>", "MSK-169"),
    ("DB_PASS={v}p", "DB_PASS=<secret:1>", "MSK-169"),
    ("ADMIN_PWD={v}p", "ADMIN_PWD=<secret:1>", "MSK-169"),
    ("DB_PASSWD={v}p", "DB_PASSWD=<secret:1>", "MSK-169"),
    ("CLOUD_CREDENTIALS={v}c", "CLOUD_CREDENTIALS=<secret:1>", "MSK-169"),
    ("CLOUD_CREDENTIAL={v}c", "CLOUD_CREDENTIAL=<secret:1>", "MSK-169"),
    ("_KEY={v}k", "_KEY=<secret:1>", "MSK-169"),
    ("API_TOKEN={v}t", "API_TOKEN=<secret:1>", "MSK-169"),
    ("TOKEN={v}t", "TOKEN=<secret:1>", "MSK-169"),
    # --- §5 mysql の -p<値> ---
    ("mysql -uadmin -p{v}pw -h 192.0.2.10", "mysql -uadmin -p<secret:1> -h 192.0.2.10", "MSK-171"),
    ("/usr/bin/mysql -p{v}pw", "/usr/bin/mysql -p<secret:1>", "MSK-171"),
    ("mysqldump -uroot -p{v}pw appdb", "mysqldump -uroot -p<secret:1> appdb", "MSK-171"),
    ("mysqladmin -p{v}pw status", "mysqladmin -p<secret:1> status", "MSK-171"),
    ("mariadb -h 192.0.2.10 -p{v}pw", "mariadb -h 192.0.2.10 -p<secret:1>", "MSK-171"),
    # --- §5 --password=<値> ---
    ("mysqladmin --user=admin --password={v}pw status", "mysqladmin --user=admin --password=<secret:1> status", "MSK-172"),
    ("mysql --password={v}pw", "mysql --password=<secret:1>", "MSK-172"),
    ("cmd --passwd={v}pw", "cmd --passwd=<secret:1>", "MSK-172"),
    ('cmd --password="{v}pw"', 'cmd --password="<secret:1>"', "MSK-172"),
    ("cmd --password='{v}pw' --verbose", "cmd --password='<secret:1>' --verbose", "MSK-172"),
    # 空白を含む引用符の値は、引用符の中全部を伏せる(後半を残さない)
    ('mysql -p"{v}_A {v}_B" -h 192.0.2.10', 'mysql -p"<secret:1>" -h 192.0.2.10', "MSK-171"),
    ("mysql -p'{v}_A {v}_B'", "mysql -p'<secret:1>'", "MSK-171"),
    ('mysql --password="{v}_A {v}_B"', 'mysql --password="<secret:1>"', "MSK-172"),
    ("mysql --password='{v}_A {v}_B' status", "mysql --password='<secret:1>' status", "MSK-172"),
    ('cmd --password="{v} with space" run', 'cmd --password="<secret:1>" run', "MSK-172"),
]

MASK_IDS = [f"{row[2]}-{i}" for i, row in enumerate(MASK_CASES)]


def leaked(text: str | None, *values: str) -> bool:
    """送る文に値(の目印)が残ったか。真偽だけ返す(値を失敗の文に出さない)。"""
    return text is not None and any(value in text for value in values)


def strings_of(obj: object) -> list[str]:
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [s for value in obj.values() for s in strings_of(value)]
    if isinstance(obj, (list, tuple)):
        return [s for value in obj for s in strings_of(value)]
    return []


# --- 1. 各形で値が <secret:N> になり、値が送る文に入らない ---


@pytest.mark.parametrize(("template", "expected", "pattern_id"), MASK_CASES, ids=MASK_IDS)
def test_each_form_is_masked_and_the_value_is_not_sent(template, expected, pattern_id):
    line = template.format(v=V)
    judged = Masker().judge(line)
    decision_ok = judged.decision == "mask" and judged.pattern_id == pattern_id
    assert decision_ok, f"{pattern_id}: 判定が違う ({judged.decision}, {judged.pattern_id})"
    text_ok = judged.text == expected
    assert text_ok, f"{pattern_id}: 送る文が期待どおりでない"
    kept = leaked(judged.text, V)
    assert not kept, f"{pattern_id}: 値が送る文に残った"


@pytest.mark.parametrize(("template", "expected", "pattern_id"), MASK_CASES, ids=MASK_IDS)
def test_each_form_is_masked_when_it_is_under_a_parent_line(template, expected, pattern_id):
    """場所の条件は `*`。親の行があっても当たる。"""
    judged = Masker().judge(template.format(v=V), ("some parent",))
    ok = judged.decision == "mask" and judged.pattern_id == pattern_id and judged.text == expected
    assert ok, pattern_id


def test_each_added_form_is_checked_at_least_twice():
    counts: dict[str, int] = {}
    for _, _, pattern_id in MASK_CASES:
        counts[pattern_id] = counts.get(pattern_id, 0) + 1
    assert all(counts[pattern_id] >= 2 for pattern_id in ("MSK-167", "MSK-168", "MSK-169", "MSK-171", "MSK-172"))


@pytest.mark.parametrize(
    ("line", "pattern_id"),
    [('API_KEY=""', "MSK-170"), ("DB_TOKEN=''", "MSK-170"), ("export APP_SECRET=''", "MSK-170")],
)
def test_an_empty_quoted_env_value_is_sent_as_it_is(line, pattern_id):
    judged = Masker().judge(line)
    ok = judged.decision == "pass" and judged.pattern_id == pattern_id and judged.text == line
    assert ok, pattern_id


def test_an_env_line_without_a_value_is_plain():
    for line in ("API_KEY=", "DB_TOKEN= ", "export APP_SECRET="):
        judged = Masker().judge(line)
        ok = judged.decision == "plain" and judged.text == line
        assert ok, "値の無い行は送る"


# --- 設定の比較の道(build_payload)に1行ずつ入れる ---


def config_with(line: str) -> str:
    return f"hostname r1\n!\n{line}\n!\ninterface GigabitEthernet1/0/1\n ip address 192.0.2.1 255.255.255.0\n!\nend\n"


def payload_leaks(payload, *values: str) -> tuple[bool, bool]:
    """(送る文に値があるか, 送らなかった記録に値があるか)。値そのものは返さない。"""
    in_body = any(value in payload.body for value in values)
    in_record = any(
        value in s for shape in payload.unsent.shapes for s in strings_of(asdict(shape)) for value in values
    )
    return in_body, in_record


def run_payload(before: str, after: str):
    raw = compare_raw(before, after, kind="config")
    return build_payload(
        structured=None,
        raw=raw,
        show=None,
        before_lines=before.splitlines(),
        after_lines=after.splitlines(),
        masker=Masker(),
        max_diffs=500,
    )


PAYLOAD_TEMPLATES = [
    "root:$6${v}salt${v}hash:19000:0:99999:7:::",
    "Authorization: Bearer {v}token",
    "API_KEY={v}key",
    'DB_TOKEN="{v}quoted"',
    "export APP_SECRET={v}s",
    "mysql -uadmin -p{v}pw -h 192.0.2.10",
    "mysqladmin --user=admin --password={v}pw status",
]


@pytest.mark.parametrize("template", PAYLOAD_TEMPLATES, ids=[t.split()[0][:12] for t in PAYLOAD_TEMPLATES])
def test_the_compare_path_sends_no_value_and_keeps_none_in_the_record(template):
    value_a, value_b = f"{V}Aa1", f"{V}Bb2"
    before = config_with(template.format(v=value_a))
    after = config_with(template.format(v=value_b))
    payload = run_payload(before, after)
    assert payload is not None and payload.source == "raw", template.split()[0]
    in_body, in_record = payload_leaks(payload, V)
    assert not in_body, f"{template.split()[0]}: 値が送る文に残った"
    assert not in_record, f"{template.split()[0]}: 値が記録に残った"
    masked = "<secret:" in payload.body
    assert masked, f"{template.split()[0]}: 伏せた記号が送る文に出ていない"


# --- 2. 当てない形は今のまま ---


@pytest.mark.parametrize(
    "line",
    [
        "daemon:*:19000:0:99999:7:::",
        "root:x:0:0:root:/root:/bin/bash",
        "nobody:!:19000:0:99999:7:::",
        "locked:!!:19000:0:99999:7:::",
        "empty::19000:0:99999:7:::",
        "KEYBOARD_LAYOUT=jp",
        "MYKEY=example",
        "DB_HOST=192.0.2.10",
        "DEBUG=true",
        "mysql -p -h 192.0.2.10",
        "mysql -h 192.0.2.10 -p",
        "mysql -u admin -p mydb",
        "mysqlcheck -pEXAMPLEONLYother",
        "Authorization:",
        "Authorization: ",
        "authorization-mode simple",
    ],
)
def test_forms_that_are_not_matched_stay_as_they_are(line):
    judged = Masker().judge(line)
    ok = judged.decision == "plain" and judged.text == line and judged.pattern_id is None
    assert ok, f"{line.split()[0]}: 今のまま送るはずが変わった"


def test_a_password_option_without_a_value_stays_as_it_is():
    for line in ("cmd --password= extra", "cmd --password", "cmd --passwd"):
        judged = Masker().judge(line)
        ok = judged.decision == "plain" and judged.text == line
        # `--password` だけの行は秘密語 password のかたまりではないので送る(今のまま)
        assert ok, line


def test_the_authorization_colon_only_line_is_the_same_as_before():
    """`Authorization:` だけの行は、足す前と同じ判定(送る)。"""
    plain = Masker().judge("Authorization:")
    without_new_rows = Masker(patterns=[p for p in MASK_PATTERNS if p.id not in ADDED_ROWS]).judge("Authorization:")
    assert (plain.decision, plain.text) == (without_new_rows.decision, without_new_rows.text)


# --- 3. 同じ値は同じ番号、違う値は違う番号 ---


def test_the_same_value_gets_the_same_number_across_forms():
    masker = Masker()
    env = masker.judge(f"DB_PASSWORD={V}same")
    mysql = masker.judge(f"mysql -uadmin -p{V}same -h 192.0.2.10")
    header = masker.judge(f"Authorization: Bearer {V}same")
    long_option = masker.judge(f"mysqladmin --password={V}same status")
    other = masker.judge(f"API_KEY={V}other")
    assert env.text == "DB_PASSWORD=<secret:1>"
    assert mysql.text == "mysql -uadmin -p<secret:1> -h 192.0.2.10"
    assert header.text == "Authorization: Bearer <secret:1>"
    assert long_option.text == "mysqladmin --password=<secret:1> status"
    assert other.text == "API_KEY=<secret:2>"
    assert len(masker.symbols) == 2


def test_a_quoted_value_and_an_unquoted_value_have_the_same_number_when_the_value_is_the_same():
    masker = Masker()
    quoted = masker.judge(f'API_KEY="{V}same"')
    bare = masker.judge(f"APP_TOKEN={V}same")
    assert quoted.text == 'API_KEY="<secret:1>"'
    assert bare.text == "APP_TOKEN=<secret:1>"


@pytest.mark.parametrize(
    "template",
    [
        'API_KEY="{a}  {b}"',
        "API_KEY='{a}  {b}'",
        "API_KEY={a}  {b}",
        'mysql -p"{a}  {b}" -h 192.0.2.10',
        "mysql -p'{a}  {b}'",
        'mysql --password="{a}  {b}" status',
        "Authorization: Bearer {a}  {b}",
    ],
)
def test_values_that_differ_only_in_inner_spaces_get_different_numbers(template):
    """記号の番号は空白を詰める前の値で決める(空白の数・タブだけが違う値を同じ記号にしない。ADR-0018 決定3)。"""
    one = template.replace("  ", " ").format(a=f"{V}_A", b=f"{V}_B")
    two = template.format(a=f"{V}_A", b=f"{V}_B")
    tab = template.replace("  ", "\t").format(a=f"{V}_A", b=f"{V}_B")
    masker = Masker()
    judged = [masker.judge(line) for line in (one, two, tab)]
    assert all(j.decision == "mask" for j in judged)
    numbers = [re.search(r"<secret:(\d+)>", j.text).group(1) for j in judged]
    assert len(set(numbers)) == 3, "空白だけが違う値が同じ番号になった"
    assert len(masker.symbols) == 3
    # 同じ行をもう一度判定すれば同じ番号(違う値だけを区別する)
    again = masker.judge(two)
    assert again.text == judged[1].text
    assert len(masker.symbols) == 3
    assert not any(leaked(j.text, V) for j in judged)


def test_the_same_value_with_the_same_spaces_keeps_the_same_number_across_forms():
    masker = Masker()
    env = masker.judge(f'API_KEY="{V}_A  {V}_B"')
    mysql = masker.judge(f'mysql -p"{V}_A  {V}_B"')
    long_option = masker.judge(f"cmd --password='{V}_A  {V}_B'")
    assert [env.text, mysql.text, long_option.text] == [
        'API_KEY="<secret:1>"',
        'mysql -p"<secret:1>"',
        "cmd --password='<secret:1>'",
    ]


def test_the_number_does_not_depend_on_the_spaces_around_the_value():
    """値の外側の空白(字下げ・語の間の重なり)は番号を変えない。"""
    masker = Masker()
    plain = masker.judge(f"mysql -p{V} -h 192.0.2.10")
    spaced = masker.judge(f"   mysql   -p{V}    -h   192.0.2.10")
    assert plain.text == spaced.text.lstrip() == f"mysql -p<secret:1> -h 192.0.2.10"
    assert len(masker.symbols) == 1


# --- 4. ネットワークの config の判定が変わらない ---

# 既存の表(MSK-01〜166)の例の行と、今の表のテストの代表の行。値は架空
NETWORK_LINES = [
    ("username admin privilege 15 secret sha512 FAKEVALUE", ()),
    ("enable secret 9 FAKEVALUE", ()),
    ("snmp-server community FAKEVALUE RO", ()),
    ("snmp-server host 192.0.2.1 traps version 2c FAKEVALUE", ()),
    ("snmp-server host 192.0.2.1 traps version 2c encrypted FAKEVALUE", ()),
    ("snmp-agent ip host 192.0.2.1 FAKEVALUE version 2", ()),
    ("vrrp 1 authentication FAKEVALUE", ()),
    ("ip rip authentication text FAKEVALUE", ()),
    ("ospf authentication-mode simple plain FAKEVALUE", ()),
    ("neighbor 192.0.2.1 password 7 FAKEVALUE", ("router bgp 65000",)),
    ("password 7 FAKEVALUE", ("line vty 0 4",)),
    ("key-string 7 FAKEVALUE", ("key chain KC1",)),
    ("set password ENC FAKEVALUE", ("config system admin", 'edit "admin"')),
    ("ntp authentication-key 1 md5 7 FAKEVALUE", ()),
    ("snmp-server enable traps snmp link-down", ()),
    ("password minimum length 8", ("management security",)),
    ("description uplink to core", ()),
    ("ip address 192.0.2.1 255.255.255.0", ("interface Ethernet1",)),
    ("password encryption-key common", ("management security",)),
    ("crypto isakmp key FAKEVALUE address 192.0.2.50", ()),
    ("ssh server algorithms cipher aes256-ctr aes128-ctr", ()),
    ("neighbor 192.0.2.1 send-community both", ("router bgp 65000",)),
    ("token abc", ("parameter-map type x",)),
    ("authentication text FAKEVALUE", ("interface vlan1",)),
]


def test_the_network_config_lines_are_judged_as_before():
    old_patterns = [p for p in MASK_PATTERNS if p.id not in ADDED_ROWS]
    old_heads = tuple((hid, regex) for hid, regex in GATE_HEADS if hid not in ADDED_HEADS)
    assert len(old_patterns) == len(MASK_PATTERNS) - 6 and len(old_heads) == len(GATE_HEADS) - 5
    rows = [(p.example.replace("<値>", "FAKEVALUE"), () if p.scope in ("top", "*") else (f"{p.scope} X",)) for p in MASK_PATTERNS]
    for line, ancestors in [*NETWORK_LINES, *rows]:
        now = Masker().judge(line, ancestors)
        before = _judge_without_added(line, ancestors, old_patterns, old_heads)
        same = (now.decision, now.text, now.pattern_id, now.shape) == before
        added = line in {p.example.replace("<値>", "FAKEVALUE") for p in MASK_PATTERNS if p.id in ADDED_ROWS}
        # 足した行の例だけは変わってよい(新しく伏せる)。ほかは全部同じ
        assert same or added, f"{line.split()[0]}: 判定が変わった"


def _judge_without_added(line, ancestors, old_patterns, old_heads):
    """足した6行と GH-15〜19 を除いた表・入口で判定する(masking の入口の一覧も差し替える)。"""
    from driftpilot.llm_analyzer import masking

    saved = masking._GATE_HEADS
    kept = {hid for hid, _ in old_heads}
    masking._GATE_HEADS = tuple(item for item in saved if item[0] in kept)
    try:
        judged = Masker(patterns=old_patterns).judge(line, ancestors)
    finally:
        masking._GATE_HEADS = saved
    return judged.decision, judged.text, judged.pattern_id, judged.shape


def test_the_added_rows_are_the_only_new_examples_that_change():
    changed = []
    old_patterns = [p for p in MASK_PATTERNS if p.id not in ADDED_ROWS]
    old_heads = tuple((hid, regex) for hid, regex in GATE_HEADS if hid not in ADDED_HEADS)
    for p in MASK_PATTERNS:
        line = p.example.replace("<値>", "FAKEVALUE")
        ancestors = () if p.scope in ("top", "*") else (f"{p.scope} X",)
        now = Masker().judge(line, ancestors)
        before = _judge_without_added(line, ancestors, old_patterns, old_heads)
        if (now.decision, now.text, now.pattern_id, now.shape) != before:
            changed.append(p.id)
    assert changed == [f"MSK-{n}" for n in (167, 168, 169, 170, 171, 172)] or set(changed) <= set(ADDED_ROWS)
    assert not any(pid not in ADDED_ROWS for pid in changed)


# --- 5. 指紋・件数・ゲート ---


def test_the_fingerprint_changes_and_the_counts_are_as_expected():
    now = masking_fingerprint()
    without = masking_fingerprint(tuple(p for p in MASK_PATTERNS if p.id not in ADDED_ROWS))
    assert now.digest != without.digest
    assert (now.count, without.count) == (175, 169)  # REQ-375 で MSK-173〜175 を足した(172・166 から直した)
    assert [hid for hid, _ in GATE_HEADS] == [f"GH-{n:02d}" for n in range(1, 32)]  # GH-31 は REQ-348
    assert [p.id for p in MASK_PATTERNS][-9:-3] == ADDED_ROWS  # 後ろに REQ-375 の MSK-173〜175 が続く
    assert sum(p.kind == "mask" for p in MASK_PATTERNS) == 107
    assert sum(p.kind == "pass" for p in MASK_PATTERNS) == 68  # REQ-375 で pass を 3 行足した


def test_the_fingerprint_changes_when_a_gate_head_is_removed():
    original = mask_patterns.GATE_HEADS
    base = masking_fingerprint()
    try:
        mask_patterns.GATE_HEADS = tuple(item for item in original if item[0] != "GH-17")
        changed = masking_fingerprint()
    finally:
        mask_patterns.GATE_HEADS = original
    assert changed.digest != base.digest


def test_the_english_notes_cover_the_added_rows():
    for pattern_id in ADDED_ROWS:
        assert pattern_id in mask_patterns.MASK_NOTES_EN
    assert len({p.id for p in MASK_PATTERNS if p.note}) == 82  # REQ-375 で備考のある 3 行を足した


# --- 6. 送らないままの行(今「送らない」の行は送らない) ---


@pytest.mark.parametrize(
    "template",
    [
        "PASSWORD={v}",
        "SECRET={v}",
        "key={v}",
        "export PASSWORD={v}",
        "API_KEY={v} secret",
        "DB_PASSWORD={v} sha256",
        "Authorization: Bearer {v} key",
        "mysql -p{v} password",
        "mysql -p{v} community",
        "root:$6${v}salt:19000:0:99999:7::: password",
        "root:$6$key:19000:0:99999:7:::",
        "root:$6${v}:19000:0:99999:7:::</value>",
    ],
)
def test_lines_that_are_not_sent_today_are_still_not_sent(template):
    line = template.format(v=V)
    judged = Masker().judge(line)
    not_sent = judged.decision == "unsent" and judged.text is None
    assert not_sent, f"{template.split()[0]}: 送らないはずが変わった"
    # 記録の形も、足す前の表・入口で判定した形と同じ(足したことで記録の形を変えない。秘密語より前の語を残す今の形のまま)
    old_patterns = [p for p in MASK_PATTERNS if p.id not in ADDED_ROWS]
    old_heads = tuple((hid, regex) for hid, regex in GATE_HEADS if hid not in ADDED_HEADS)
    before = _judge_without_added(line, (), old_patterns, old_heads)
    same = (judged.decision, judged.text, judged.pattern_id, judged.shape) == before
    assert same, f"{template.split()[0]}: 記録の形が足す前と変わった"


def test_the_record_of_a_not_sent_password_line_is_the_same_as_before():
    line = f"PASSWORD={V}"
    now = Masker().judge(line)
    without = Masker(patterns=[p for p in MASK_PATTERNS if p.id not in ADDED_ROWS])
    before = without.judge(line)
    assert now.shape == before.shape == "[top] password …"
    assert (now.decision, now.text) == (before.decision, before.text) == ("unsent", None)


# --- 7. ゲートには当たるが表に当たらない行は送らず、記録に値を残さない ---


@pytest.mark.parametrize(
    ("template", "head_id"),
    [
        ("mysql -pA{v} --password=B{v}", "GH-18"),
        ("mysql -pA{v} -pB{v}", "GH-18"),
        ('API_KEY="{v}" extra', "GH-17"),
        ("API_KEY='{v}' extra", "GH-17"),
        ('cmd --password=""', "GH-19"),
        ("cmd --password=''", "GH-19"),
        ("cmd --password=a{v} --passwd=b{v}", "GH-19"),
        # 値の終わりを安全に決められない形(エスケープ・語の途中の引用符・引用符の後ろの文字): 後半を残さないよう行ごと送らない
        ('mysql --password="{v}_A\\" {v}_B"', "GH-19"),
        ("mysql --password='{v}_A\\' {v}_B'", "GH-19"),
        ("cmd --password={v}_A\\ {v}_B", "GH-19"),
        ('cmd --password={v}_A"x {v}_B"', "GH-19"),
        ('cmd --password="{v}_A {v}_B"x', "GH-19"),
        ('mysql -p"{v}_A\\" {v}_B"', "GH-18"),
        ("mysql -p'{v}_A\\' {v}_B'", "GH-18"),
        ("mysql -p{v}_A\\ {v}_B", "GH-18"),
        ('mysql -p{v}_A"x {v}_B"', "GH-18"),
        ('mysql -p"{v}_A {v}_B"x', "GH-18"),
        ('API_KEY="{v}_A\\" {v}_B"', "GH-17"),
        # コマンド置換・変数の展開を含む値(式の中の空白や引用符で値の終わりを決められない): 行ごと送らない
        ("mysql --password=$(printf {v}_A)", "GH-19"),
        ("mysql --password=`printf {v}_A`", "GH-19"),
        ('mysql --password="$(printf {v}_A {v}_B)"', "GH-19"),
        ('mysql --password="`printf {v}_A`"', "GH-19"),
        ("cmd --password=${{{v}_A}} run", "GH-19"),
        ("mysql -p$(printf {v}_A)", "GH-18"),
        ("mysql -p`printf {v}_A`", "GH-18"),
        ('mysql -p"$(printf " {v}_A {v}_B")"', "GH-18"),
        ('mysql -p"$(printf {v}_A)"', "GH-18"),
        ("mysql -p$PW_{v}", "GH-18"),
        # ゲートには当たらず今は送っている行のうち、秘密語が `<>` の中だけ・語の途中の3接頭辞の行は、送らない側に倒れる
        ("Authorization: Bearer <key> {v}", "GH-16"),
        ("API_KEY=a$9${v}", "GH-17"),
        ("API_KEY=<password>{v}", "GH-17"),
    ],
)
def test_a_line_that_hits_the_head_but_not_the_table_is_not_sent(template, head_id):
    line = template.format(v=V)
    judged = Masker().judge(line)
    expected_shape = f"[top] {head_id} …"
    ok = judged.decision == "unsent" and judged.text is None and judged.shape == expected_shape
    assert ok, f"{head_id}: 送らない形になっていない"
    kept = leaked(judged.shape, V)
    assert not kept, f"{head_id}: 記録に値が残った"


# --- 入口(ゲートの形) ---


@pytest.mark.parametrize(
    ("line", "head_id"),
    [
        (f"root:$6${V}:19000:0:99999:7:::", "GH-15"),
        (f"root:!$y${V}:19000:0:99999:7:::", "GH-15"),
        (f"Authorization: Bearer {V}", "GH-16"),
        (f"export API_KEY={V}", "GH-17"),
        (f"/usr/bin/mysql -uadmin -p{V}", "GH-18"),
        (f"curl --passwd={V}", "GH-19"),
    ],
)
def test_the_gate_heads_find_the_added_forms(line, head_id):
    assert gate_head(line) == head_id


@pytest.mark.parametrize(
    "line",
    [
        "daemon:*:19000:0:99999:7:::",
        "root:x:0:0:root:/root:/bin/bash",
        "KEYBOARD_LAYOUT=jp",
        "mysql -p -h 192.0.2.10",
        "Authorization:",
        "PASSWORD=EXAMPLEONLYx",
    ],
)
def test_the_gate_heads_do_not_find_the_other_forms(line):
    assert gate_head(line) is None


# --- レビューの指摘: 引用符の中の空白・エスケープで値の後半が送る文に残らない ---

QUOTE_TEMPLATES = [
    'mysql -p"{v}_A {v}_B" -h 192.0.2.10',
    "mysql -p'{v}_A {v}_B'",
    'mysql --password="{v}_A {v}_B"',
    'mysql --password="{v}_A\\" {v}_B"',
    "mysql --password='{v}_A\\' {v}_B'",
    'mysql -p"{v}_A\\" {v}_B"',
    "cmd --password={v}_A\\ {v}_B",
    # コマンド置換・変数の展開
    "mysql --password=$(printf {v}_A)",
    "mysql --password=`printf {v}_A`",
    'mysql --password="$(printf {v}_A {v}_B)"',
    "mysql -p$(printf {v}_A)",
    "mysql -p`printf {v}_A`",
    'mysql -p"$(printf " {v}_A {v}_B")"',
    "API_KEY=$(printf {v}_A {v}_B)",
]


@pytest.mark.parametrize("template", QUOTE_TEMPLATES, ids=[f"q{i}" for i in range(len(QUOTE_TEMPLATES))])
def test_no_part_of_a_quoted_or_escaped_value_is_in_the_diff_the_whole_text_or_the_record(template):
    before = config_with(template.format(v=f"{V}1"))
    after = config_with(template.format(v=f"{V}2"))
    raw = compare_raw(before, after, kind="config")
    payload = build_payload(
        structured=None,
        raw=raw,
        show=None,
        before_lines=before.splitlines(),
        after_lines=after.splitlines(),
        masker=Masker(),
        max_diffs=500,
        include_after_text=True,
    )
    assert payload is not None
    whole = payload.after_text.body if payload.after_text is not None else ""
    in_body, in_record = payload_leaks(payload, V)
    in_whole = V in whole
    assert not in_body, "値の断片が差分の送る文に残った"
    assert not in_whole, "値の断片が変更後の全文に残った"
    assert not in_record, "値の断片が記録に残った"


# --- 8. かたまりの判定は変えない(複数行の出力ではかたまりごと送らないことがある) ---


SHADOW_TEXT = (
    f"root:$6${V}salt${V}hash:19000:0:99999:7:::\n"
    "daemon:*:19000:0:99999:7:::\n"
    f"admin:$y${V}salt${V}hash:19000:0:99999:7:::\n"
    "bin:*:19000:0:99999:7:::\n"
)
ENV_TEXT = f"API_KEY={V}a\nDB_HOST=192.0.2.10\nDB_PASSWORD={V}b\nDEBUG=true\n"
HEADER_TEXT = f"GET /api HTTP/1.1\nHost: example.test\nAuthorization: Bearer {V}token\nAccept: */*\n"


def test_the_wrapped_group_judgement_is_unchanged_for_the_added_forms():
    # 続く行が新しい設定の行に見えない出力は、2行ずつのかたまりになり、かたまりごと送らない
    assert groups(SHADOW_TEXT) == [(0, 1), (2, 3)]
    assert groups(ENV_TEXT) == [(0, 1), (2, 3)]
    assert groups(HEADER_TEXT) == [(2, 3)]


@pytest.mark.parametrize("text", [SHADOW_TEXT, ENV_TEXT, HEADER_TEXT], ids=["shadow", "env", "header"])
def test_the_compare_path_keeps_the_value_out_when_the_lines_form_a_group(text):
    before = f"hostname r1\n!\n{text}!\nend\n"
    after = before.replace(V, f"{V}Z")
    payload = run_payload(before, after)
    assert payload is not None
    in_body, in_record = payload_leaks(payload, V, V.lower())
    assert not in_body, "値が送る文に残った"
    assert not in_record, "値が記録に残った"
    assert payload.unsent.lines >= 1, "かたまりの行が送らない側に数えられていない"


# --- 9. validate ---


def test_validate_and_validate_gate_heads_pass():
    validate()
    validate(MASK_PATTERNS, SECRET_WORDS, GATE_HEADS)
    validate_gate_heads()


def test_every_added_row_and_head_exists_with_a_note_and_a_source():
    ids = {p.id: p for p in MASK_PATTERNS}
    for pattern_id in ADDED_ROWS:
        assert pattern_id in ids and ids[pattern_id].note and ids[pattern_id].source.startswith("Linux")
    heads = dict(GATE_HEADS)
    assert all(head_id in heads for head_id in ADDED_HEADS)
    assert re.compile(heads["GH-15"]).match("root:$6$x:1")
