"""REQ-375 / ADR-0247: 割れた秘密の行のかたまりを、次の行が新しい記録の始まりなら作らない。sshd の決まった形と、パス・ファイル名の中の語を送ってよいにする。

- 決定1: 次の行が新しい記録の始まり(ログの時刻・`ls -l`・`ps aux`・`ps -ef`・ネットワーク機器のログの時刻)なら、かたまり(A〜D・ADR-0222 の広げ)を作らない
- 決定2: sshd の決まった形(`ps` の `sshd: <利用者> [priv]`・`Failed password …`・`Accepted … ssh2`)は表の pass(MSK-173〜175)で送る
- 決定3: 秘密語の出現が、パスの語(パスに使う文字だけでできた `/` を含む語)かファイル名の形の語の中だけなら、ゲートで数えない
- 本当の折り返し(長い行の折り返し・秘密語で終わる行の次の行の値)は、今までどおりかたまりにして送らない
- `tests/fixtures` の全部の行で、今「伏せる」の行は「そのまま送る」に変わらない(今の判定の控え `current_judgement.json` と比べる)
- 長い語(`/` を多く含む base64 など)の判定が、行の長さの 2 乗に比例して遅くならない

値はすべて架空(`EXAMPLEONLY…`・利用者 `labuser`・`admin`・ホスト名 `host1`・アドレスは 192.0.2.0/24・198.51.100.0/24・203.0.113.0/24・2001:db8::/32・
鍵の指紋は架空の文字)。失敗の文には値を出さない: 行の全文も、判定の結果(`LineJudgement`。送る文を含む)も、`assert` にも `assert` の中の関数の
引数にも渡さず、件数か真偽を `assert` の外で計算してから確かめる。値を含む行で parametrize するテストは、`ids=` で中身の無い名前を付ける。
窓は開かない。AI は呼ばない。
"""

import hashlib
import json
import re
import time
from collections import Counter
from pathlib import Path

import pytest

from driftpilot.llm_analyzer import mask_patterns, masking
from driftpilot.llm_analyzer.mask_patterns import (
    LOG_LINE_RULES,
    MASK_PATTERNS,
    SECRET_WORDS,
    masking_fingerprint,
    validate,
)
from driftpilot.llm_analyzer.masking import (
    LineJudgement,
    Masker,
    ancestors_by_indent,
    block_index,
    first_secret_word,
    wrapped_secret_groups,
)
from driftpilot.llm_analyzer.payload import build_after_text

V = "EXAMPLEONLYvalue1"
V2 = "EXAMPLEONLYvalue2"
NEW_FINGERPRINT = "3bc1c0537251faaa"  # REQ-318 の時点は c7dcebaca38ec8b7。パスの語の式の直し(長い語で遅くならない形)を含む

FIXTURES = Path(__file__).resolve().parent / "fixtures"
DIR = FIXTURES / "req375_linux_lines"
CONTROL = DIR / "current_judgement.json"
WORDS = frozenset(SECRET_WORDS)


def case_ids(items: list, prefix: str = "case") -> list[str]:
    """値を含む行で parametrize するときの、中身の無いテストの名前。"""
    return [f"{prefix}{index}" for index in range(len(items))]


def judge(line: str, ancestors: tuple[str, ...] = ()) -> LineJudgement:
    return Masker().judge(line, ancestors)


def decision_of(line: str) -> str:
    return judge(line).decision


def groups(lines: list[str]) -> list[tuple[int, int]]:
    masker = Masker()
    return wrapped_secret_groups(lines, masker.secret_words, masker.is_pass)


def groups_are(lines: list[str], expected: list[tuple[int, int]]) -> bool:
    """かたまりの範囲が期待と同じか(行の中身を失敗の文に出さないため、真偽だけを返す)。"""
    return groups(lines) == expected


def leaked(result: object, *values: str) -> bool:
    """送る文・記録の形・ID のどこかに値が残ったか(失敗の文に値を出さないため、真偽だけを返す)。"""
    text = repr(result)
    return any(value in text for value in values)


def sent_as_is(line: str) -> bool:
    """行がそのまま(1 字も変えずに)送られるか。"""
    result = judge(line)
    return result.decision in ("plain", "pass") and result.text == line


# ---------------------------------------------------------------- 1. ADR-0247 の背景の 14 行

def test_background_lines_only_the_four_plain_sentences_are_omitted():
    lines = (DIR / "background_14_lines.txt").read_text(encoding="utf-8").splitlines()
    masker = Masker()
    result = build_after_text(before_lines=[], after_lines=lines, masker=masker)
    blocks = block_index(lines, masker)
    ancestors = ancestors_by_indent(lines, masker)
    omitted = [
        i
        for i, (line, anc) in enumerate(zip(lines, ancestors, strict=True))
        if i in blocks or masker.judge_alone(line, anc).text is None
    ]
    omitted_lines = [lines[i] for i in omitted]
    four = len(lines) == 14 and result.omitted == 4 and len(omitted) == 4
    expected = ("cache key miss", "plain HTTP", "auth token refresh", "snmp 161/udp")
    each = all(sum(1 for line in omitted_lines if word in line) == 1 for word in expected)
    sent_lines = result.body.splitlines()
    next_sent = all(i + 1 < len(lines) and (i + 1) not in omitted and lines[i + 1] in sent_lines for i in omitted)
    assert four
    assert each
    assert next_sent


# ---------------------------------------------------------------- 2. 次の行が新しい記録の始まりなら、かたまりにならない

ROWS = {
    "D-sentence": "2026-11-19 09:00:00 INFO cache key miss for item 42",
    "C-ends-with-secret-word": "snmp-server community",
    "D-short": "cache key miss",
}
FOLLOWERS = {
    "LP-01": "Nov 19 10:00:02 host1 app[1]: started",
    "LP-02": "2026-11-19 10:00:02 INFO started",
    "LP-03": "[2026-11-19 10:00:02,123] started",
    "LP-12": "2026/11/19 10:00:02 [error] 12#12: *3 started",
    "LP-13": "[Wed Nov 19 10:00:02.123456 2026] [core:error] [pid 1] started",
    "LP-15": "<34>1 2026-11-19T10:00:02Z host1 app 123 ID47 - started",
    "ls-l": "-rw-r--r-- 1 root root 220 Nov 19 10:00 notes.txt",
    "ps-aux": "root 1 0.0 0.1 167000 11000 ? Ss 09:00 0:01 /sbin/init",
    "ps-ef": "root 1301 1 0 10:00 ? 00:00:00 /sbin/init",
    "network-star": "*Nov 19 10:00:01.123: %SYS-5-CONFIG_I: Configured",
    "network-number": "000123: Nov 19 10:00:01: %SYS-5-CONFIG_I: Configured",
    "network-dot": ".Nov 19 10:00:01 UTC: %SYS-5-CONFIG_I: Configured",
    "indented": "  2026-11-19 10:00:02 INFO started",
}


@pytest.mark.parametrize("follower", list(FOLLOWERS))
@pytest.mark.parametrize("row", list(ROWS))
def test_a_new_record_after_a_secret_row_makes_no_group(row, follower):
    lines = [ROWS[row], FOLLOWERS[follower]]
    found = groups(lines)
    index = block_index(lines)
    no_group = found == []
    no_block = index == {}
    assert no_group
    assert no_block


@pytest.mark.parametrize("row", list(ROWS))
def test_a_continuation_that_is_not_a_record_start_still_makes_the_group(row):
    # 比べる元: 時刻などで始まらない次の行は、今までどおり続きとしてつながる(上のテストが意味を持つことの確かめ)
    same = groups_are([ROWS[row], "Xk9Qz2 started"], [(0, 1)])
    assert same


def test_the_chain_stops_before_a_new_record():
    # ADR-0222 の広げ: 最後の行にも秘密語があっても、その次が新しい記録の始まりなら広げない
    stops = groups_are(["snmp-server community", "Xk9Qz2 cache key miss", "2026-11-19 10:00:02 INFO started"], [(0, 1)])
    extends = groups_are(["snmp-server community", "Xk9Qz2 cache key miss", "Yk8Pw1 continued"], [(0, 2)])
    assert stops
    assert extends


def test_long_lines_stop_before_a_new_record():
    # A: 折り返しのファイルでも、続く長い行の途中で新しい記録の始まりが来たら、その行の手前で止める
    width = 60
    head = "enable secret 5 " + "A" * (width - 16)
    with_record = [head, "B" * width, "C" * width, "-rw-r--r-- 1 root root 220 Nov 19 10:00 notes.txt", "D" * width]
    stops = groups_are(with_record, [(0, 2)])
    true_wrap = groups_are([head, "B" * width, "C" * width, "D" * width, "E" * 20], [(0, 4)])
    assert stops
    assert true_wrap


RECORD_STARTS = [
    "Nov 19 10:00:01 host1 sshd[1]: x",
    "Nov  9 10:00:01.123 host1 x",
    "2026-11-19T10:00:01Z x",
    "[2026-11-19 10:00:01] x",
    "2026/11/19 10:00:01 [error] 1#1: x",
    "*Nov 19 10:00:01.123: %SYS-5-X: x",
    "000123: Nov 19 10:00:01: %SYS-5-X: x",
    "000123: *Nov 19 10:00:01.123 UTC: %SYS-5-X: x",
    "-rw------- 1 root root 1 Nov 19 10:00 f",
    "drwxr-xr-x. 2 root root 1 Nov 19 10:00 d",
    "lrwxrwxrwx@ 1 root root 1 Nov 19 10:00 l",
    "root 1 0.0 0.1 1 1 ? Ss 09:00 0:01 x",
    "root 1301 1 0 10:00 ? 00:00:00 x",
    "root 1301 1 0 Nov18 ? 00:00:00 x",
    "   root 1301 1 0 2026 ? 00:00:00 x",
]
NOT_RECORD_STARTS = [
    "",
    "   ",
    V,
    "QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo=",
    "ip route 0.0.0.0 0.0.0.0 192.0.2.1",
    "-rw-r--r--x 1 root root 1 Nov 19 10:00 f",
    "-rwxrwx 1 root root",
    "Nov 19 10 host1 x",
    "Nov 19 10:00:01x",
    "root 1 abc 0.1 x",
    "enable secret 5 " + "A" * 40,
]


@pytest.mark.parametrize("line", RECORD_STARTS, ids=case_ids(RECORD_STARTS, "start"))
def test_record_start_forms_are_recognised(line):
    found = masking._starts_new_record(line)
    assert found is True


@pytest.mark.parametrize("line", NOT_RECORD_STARTS, ids=case_ids(NOT_RECORD_STARTS, "other"))
def test_other_lines_are_not_record_starts(line):
    found = masking._starts_new_record(line)
    assert found is False


# ---------------------------------------------------------------- 3. ★ 本当の折り返しは今と同じ

def test_real_wraps_are_the_same_as_before():
    # 長い行の折り返し(REQ-137・198・222 の形)
    text = (
        'config system admin\n    edit "a"\n'
        "        set password ENC EXAMPLEONLYnotarealvalue0123456789abcdef\n"
        "ghijklmnopqrstuvwxyz==\n"
        "    next\nend\n"
    )
    first = groups_are(text.splitlines(), [(2, 3)])
    head = "        set password ENC EXAMPLEONLYnotarealvalue0123456789abcdef"
    text = f'config system admin\n    edit "a"\n{head}\n{"X" * len(head)}\nghijklmnopq==\n    next\nend\n'
    second = groups_are(text.splitlines(), [(2, 4)])
    width = 50
    lines = ["a" * width, "b" * width, "set password ENC " + "Q" * (width - 17), "ip route 0.0.0.0 0.0.0.0 192.0.2.1"]
    wrapped_file = groups_are(lines, [(2, 3)])
    # B: 2 行をつなぐと秘密語が現れる
    joined = groups_are(
        ["hostname sw", "username operator-account privilege 15 passwo", "rd 0 plainvalue123456xyz", "!"], [(1, 2)]
    )
    assert first
    assert second
    assert wrapped_file
    assert joined


def test_a_secret_word_at_the_end_and_a_value_on_the_next_line_is_still_a_group():
    # C: 秘密語で終わる行の次の行に値
    with_value = groups_are(["hostname sw", "snmp-server community", f"{V} RO", "!"], [(1, 2)])
    only_value = groups_are(["snmp-server community", V], [(0, 1)])
    lowercase = groups_are(["hostname sw", "enable password 0", "lowercasevalue extra", "!"], [(1, 2)])
    # 値の続きが base64 の切れ端でも、新しい記録の始まりにはならない
    base64_piece = groups_are(["snmp-server community", "QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo="], [(0, 1)])
    assert with_value
    assert only_value
    assert lowercase
    assert base64_piece


def test_the_chain_of_adr_0222_is_the_same_as_before():
    lines = [f"login user user2 {V}", f"snmpv2c community read-only {V2}", "EXAMPLEONLYcontinued"]
    chained = groups_are(lines, [(0, 2)])
    after_dns = groups_are(["dns server 192.0.2.53", *lines[1:]], [(1, 2)])
    assert chained
    assert after_dns


def test_the_values_of_real_wraps_are_not_sent():
    lines = ["hostname sw", "snmp-server community", f"{V} RO", "!"]
    result = build_after_text(before_lines=[], after_lines=lines, masker=Masker())
    has_value = leaked(result, V)
    omitted = result.omitted
    assert has_value is False
    assert omitted == 2


# ---------------------------------------------------------------- 4. ★ 次の行が時刻で始まっても、その行に秘密語があれば送らない

SECRET_FOLLOWERS = [
    f"2026-11-19 10:00:02 INFO password={V} done",
    f"Nov 19 10:00:02 host1 app[1]: token={V}",
    f"2026-11-19 10:00:02 INFO key {V}",
    f"-rw------- 1 root root 1 Nov 19 10:00 password {V}",
]


@pytest.mark.parametrize("follower", SECRET_FOLLOWERS, ids=case_ids(SECRET_FOLLOWERS, "follower"))
def test_a_record_start_with_its_own_secret_is_not_sent(follower):
    lines = ["2026-11-19 10:00:01 INFO cache key miss for item 42", follower]
    no_group = groups(lines) == []
    result = judge(follower)
    decision = result.decision
    has_value = leaked(result, V)
    after = build_after_text(before_lines=[], after_lines=lines, masker=Masker())
    after_has_value = leaked(after, V)
    omitted = after.omitted
    assert no_group
    assert decision in ("mask", "unsent")
    assert has_value is False
    assert after_has_value is False
    assert omitted >= 1


# ---------------------------------------------------------------- 5. sshd の決まった形

PS_AUX = "root 1301 0.0 0.2 17100 10500 ? Ss 10:00 0:00 "
PS_EF = "root 1301 1 0 10:00 ? 00:00:00 "
FAILED = "Failed password for invalid user admin from 192.0.2.10 port 50000 ssh2"
ACCEPTED = "Accepted publickey for labuser from 192.0.2.11 port 50001 ssh2: ED25519 SHA256:EXAMPLEfingerprint0123"
SYSLOG = "Nov 19 10:00:01 host1 sshd[1234]: "

# (行, 表の行の ID, 秘密語のゲートに当たるか)。ゲートに当たる行は pass の行に当たって送られる。当たらない行(`[net]` など)は表を引かずに
# そのまま送られる(どちらも、行は 1 字も変わらず送られる)
SSHD_SENT = [
    ("sshd: labuser [priv]", "MSK-173", True),
    ("sshd: labuser [net]", "MSK-173", False),
    ("sshd: labuser [accepted]", "MSK-173", False),
    ("sshd: labuser [preauth]", "MSK-173", False),
    ("sshd-session: labuser [priv]", "MSK-173", True),
    (PS_AUX + "sshd: labuser [priv]", "MSK-173", True),
    (PS_EF + "sshd: admin [priv]", "MSK-173", True),
    (PS_EF.replace("10:00", "Nov18") + "sshd-session: admin [net]", "MSK-173", False),
    (FAILED, "MSK-174", True),
    ("Failed password for labuser from 198.51.100.7 port 22 ssh2", "MSK-174", True),
    ("Failed password for root from 2001:db8::5 port 40022 ssh2", "MSK-174", True),
    ("Accepted password for admin from 203.0.113.9 port 51000 ssh2", "MSK-175", True),
    ("Accepted keyboard-interactive/pam for admin from 2001:db8::1 port 51000 ssh2", "MSK-175", False),
    (ACCEPTED, "MSK-175", True),
    (SYSLOG + FAILED, "MSK-174", True),
    (SYSLOG + ACCEPTED, "MSK-175", True),
    ("2026-11-19T10:00:01+00:00 host1 sshd[1234]: " + FAILED, "MSK-174", True),
    (SYSLOG + "sshd: labuser [priv]", "MSK-173", True),
]
SSHD_GATED = [row for row in SSHD_SENT if row[2]]


@pytest.mark.parametrize(("line", "pattern_id", "gated"), SSHD_SENT, ids=case_ids(SSHD_SENT, "sshd"))
def test_the_sshd_forms_are_sent_as_they_are(line, pattern_id, gated):
    result = judge(line)
    same_text = result.text == line
    decision = result.decision
    found_id = result.pattern_id
    assert same_text
    if gated:
        assert decision == "pass"
        assert found_id == pattern_id
    else:
        assert decision in ("plain", "pass")


@pytest.mark.parametrize(("line", "pattern_id", "gated"), SSHD_GATED, ids=case_ids(SSHD_GATED, "gated"))
def test_the_gated_sshd_forms_were_not_sent_before(line, pattern_id, gated):
    # 表の行(MSK-173〜175)が無ければ、秘密語のゲートに当たった後で表のどの行にも当たらず、送らない
    old_table = [p for p in MASK_PATTERNS if p.id not in masking._SSHD_PASS_IDS]
    old_decision = Masker(patterns=old_table).judge(line).decision
    now_sent = sent_as_is(line)
    assert old_decision == "unsent"
    assert now_sent


SSHD_NOT_SENT = [
    f"{FAILED} password: {V}",
    f"{FAILED} extra",
    f"{ACCEPTED} key {V}",
    f"{ACCEPTED} extra",
    "Accepted publickey for admin from 192.0.2.10 port 22 ssh2: ED25519 SHA256:EXAMPLE== extra",
    "Failed password for invalid user admin from host1 port 50000 ssh2",
    "Accepted password for admin from 192.0.2.10 port 22 ssh3",
    "foo sshd: labuser [priv]",
    f"sshd: labuser [priv] password {V}",
    "root 1301 sshd: labuser [priv]",
    f"{PS_AUX}x sshd: labuser [priv]",
    f"Nov 19 10:00:01 password sshd[1234]: {FAILED}",
    f"{SYSLOG}{FAILED} password: {V}",
    f"{SYSLOG}sshd: labuser [priv] extra",
]


@pytest.mark.parametrize("line", SSHD_NOT_SENT, ids=case_ids(SSHD_NOT_SENT, "extra"))
def test_the_sshd_forms_with_anything_extra_are_not_sent(line):
    result = judge(line)
    decision = result.decision
    has_value = leaked(result, V)
    assert decision == "unsent"
    assert has_value is False


def test_the_sshd_lines_are_found_in_a_log_with_other_lines_in_between():
    lines = [
        SYSLOG + FAILED,
        "Nov 19 10:00:02 host1 sshd[1234]: pam_unix(sshd:auth): authentication failure; logname= uid=0 rhost=192.0.2.10",
        SYSLOG + ACCEPTED,
    ]
    verdicts = [judge(line).decision for line in lines]
    no_group = groups(lines) == []
    assert verdicts == ["pass", "unsent", "pass"]
    assert no_group


def test_the_added_pass_rows_are_the_last_three_and_the_log_head_rematch_uses_only_them():
    table = {p.id: p for p in MASK_PATTERNS}
    last_three = [p.id for p in MASK_PATTERNS][-3:] == ["MSK-173", "MSK-174", "MSK-175"]
    ids_fixed = masking._SSHD_PASS_IDS == ("MSK-173", "MSK-174", "MSK-175")
    all_pass = all(table[pid].kind == "pass" and table[pid].scope == "*" for pid in masking._SSHD_PASS_IDS)
    # ほかの表の行は、ログの頭が付いた形に当て直さない(例: `Authorization:` の mask の行)
    other_row = judge("Nov 19 10:00:01 host1 app[1]: Authorization: Bearer " + V)
    other_has_value = leaked(other_row, V)
    # 当て直しの対象は pass の行だけで、表に無ければ当たらない
    only_first = Masker(patterns=[table["MSK-173"]])
    failed_decision = only_first.judge(SYSLOG + FAILED).decision
    priv_decision = only_first.judge(SYSLOG + "sshd: labuser [priv]").decision
    mask_only_decision = Masker(patterns=[table["MSK-168"]]).judge(SYSLOG + FAILED).decision
    assert last_three
    assert ids_fixed
    assert all_pass
    assert other_has_value is False
    assert failed_decision == "unsent"
    assert priv_decision == "pass"
    assert mask_only_decision == "unsent"


# ---------------------------------------------------------------- 6. パス・ファイル名の中の語

PLAIN_PATH_LINES = [
    "tail -n 200 /var/log/auth.log",
    "-rw------- 1 root root 1704 Nov 19 10:00 server.key",
    "/etc/app/secret/config.yaml",
    "cat /etc/app/secret/config.yaml",
    "drwxr-xr-x 2 root root 4096 Nov 19 09:55 /etc/ssl/private/key.pem",
    "-rw-r--r-- 1 root root 1180 Nov 19 10:00 auth.pem",
    "-rw------- 1 labuser labuser 64 Nov 19 09:56 password.txt",
    "3f2a1b4 (HEAD -> main) update config/secret/app.yaml",
]


@pytest.mark.parametrize("line", PLAIN_PATH_LINES, ids=case_ids(PLAIN_PATH_LINES, "path"))
def test_secret_words_only_inside_path_or_file_name_words_are_sent(line):
    counted_before = first_secret_word(line, WORDS) is not None  # 今までの数え方なら秘密語に当たる
    counted_now = first_secret_word(line, WORDS, skip_paths=True) is not None
    sent = sent_as_is(line)
    assert counted_before
    assert counted_now is False
    assert sent


STANDALONE_LINES = [
    "key server.key",
    "password /etc/x",
    "tail -n 200 /var/log/auth.log password",
    "snmp 161/udp",
    "cat /etc/app/secret/config.yaml community",
    "secret /etc/app/secret/config.yaml",
    "-rw------- 1 root root 1704 Nov 19 10:00 server.key key",
    "password",
]


@pytest.mark.parametrize("line", STANDALONE_LINES, ids=case_ids(STANDALONE_LINES, "standalone"))
def test_a_standalone_secret_word_in_the_same_line_is_still_not_sent(line):
    decision = decision_of(line)
    assert decision == "unsent"


def test_a_server_key_line_is_not_a_secret_line_for_the_groups():
    # 秘密語のある行の判定(has_secret)も同じ数え方: server.key の行は、次の行を巻き込まない
    plain_name = groups_are(["server.key", "Xk9Qz2 continued"], [])
    ls_line = groups_are(["-rw------- 1 root root 1704 Nov 19 10:00 server.key", "Xk9Qz2 continued"], [])
    standalone = groups_are(["key server.key", "Xk9Qz2 continued"], [(0, 1)])
    sentence = groups_are(["cache key miss", "Xk9Qz2 continued"], [(0, 1)])
    assert plain_name
    assert ls_line
    assert standalone
    assert sentence


def test_the_shape_of_an_unsent_line_ignores_words_inside_paths():
    # 形は、語の外の最初の秘密語(password)で終わる。パスの語の中の secret では止まらない
    result = Masker().judge("cat /etc/app/secret/config.yaml token password")
    decision = result.decision
    same_shape = result.shape == "[top] cat /etc/app/secret/config.yaml token password"
    assert decision == "unsent"
    assert same_shape


def test_secret_words_added_by_the_user_are_still_counted_inside_paths():
    # ADR-0247 の対象は初期の秘密語。利用者が足した語(名前・顧客名など)は、パス・ファイル名の語の中でも数える
    masker = Masker(secret_words=[*SECRET_WORDS, "acme"])
    in_path = masker.judge("cat /home/acme/server.log").decision
    hyphenated = masker.judge("acme-router.log").decision  # `-` は区切りにしないので語 acme-router は当たらない
    in_file_name = masker.judge("cat acme.log").decision
    initial_only = Masker().judge("cat /home/acme/server.log").decision
    words = frozenset(masker.secret_words)
    added_hit = first_secret_word("cat /home/acme/server.log", words, skip_paths=True)
    initial_hit = first_secret_word("cat /etc/secret/server.key", words, skip_paths=True)
    assert in_path == "unsent"
    assert hyphenated == "plain"
    assert in_file_name == "unsent"
    assert initial_only == "plain"
    assert added_hit == 1
    assert initial_hit is None


# ---------------------------------------------------------------- 7. 今までどおりの行(回答で指示された行)

STAY_UNSENT = [
    f'198.51.100.9 - - [19/Nov/2025:10:00:14 +0000] "GET /login?password={V} HTTP/1.1" 200 512',
    f'"GET /login?password={V} HTTP/1.1"',
    f"curl https://api.example.test/v1/items?key={V}",
    f'{{"password":"{V}/{V2}"}}',
    "'/var/log/auth.log'",
    "cat '/var/log/auth.log'",
    "/var/log/auth.log:12:started",
    "grep -rn password /etc/app",
    '"/etc/app/secret/config.yaml"',
]


@pytest.mark.parametrize("line", STAY_UNSENT, ids=case_ids(STAY_UNSENT, "unsent"))
def test_lines_that_are_not_only_a_path_word_stay_unsent(line):
    result = judge(line)
    decision = result.decision
    has_value = leaked(result, V, V2)
    assert decision == "unsent"
    assert has_value is False


MASKED_OR_UNSENT = [
    f"PASSWORD={V}/{V2}",
    f"password={V}/{V2}",
    f"mysql -p{V} /var/lib/secret/x.sql",
    f"mysql -uadmin -p{V} /var/lib/secret/x.sql",
]


@pytest.mark.parametrize("line", MASKED_OR_UNSENT, ids=case_ids(MASKED_OR_UNSENT, "value"))
def test_lines_with_a_value_next_to_a_path_are_masked_or_unsent(line):
    result = judge(line)
    decision = result.decision
    has_value = leaked(result, V, V2)
    assert decision in ("mask", "unsent")
    assert has_value is False


def test_the_mysql_line_with_a_path_is_masked_by_the_table():
    result = judge(f"mysql -uadmin -p{V} /var/lib/secret/x.sql")
    decision = result.decision
    pattern_id = result.pattern_id
    expected_text = result.text == "mysql -uadmin -p<secret:1> /var/lib/secret/x.sql"
    has_value = leaked(result, V)
    assert decision == "mask"
    assert pattern_id == "MSK-171"
    assert expected_text
    assert has_value is False


# ---------------------------------------------------------------- 8. ★ tests/fixtures の全部の行(今の判定と比べる)

_CHAR = {"plain": "p", "mask": "m", "pass": "s", "unsent": "u"}


def classify(lines: list[str]) -> str:
    """行ごとに 1 文字: p=そのまま送る m=伏せる s=pass u=送らない g=割れた秘密の行のかたまりの中。"""
    masker = Masker()
    blocks = block_index(lines, masker)
    ancestors = ancestors_by_indent(lines, masker)
    return "".join(
        "g" if index in blocks else _CHAR[masker.judge_alone(line, anc).decision]
        for index, (line, anc) in enumerate(zip(lines, ancestors, strict=True))
    )


def fixture_change_reasons() -> Counter:
    """控え(実装の前に今のコードで作った行ごとの判定)と今の判定を比べた数。値は含まない。

    キー: files(比べたファイル)・lines(比べた行)・changed(判定が変わった行)・`<前>><後>`(変わり方)・
    group(次の行が新しい記録の始まりで、かたまりに入らなくなった行。決定1)・sshd(MSK-173〜175 に当たった行。決定2)・
    path(今の数え方なら秘密語に当たり、新しい数え方では当たらない行。決定3)・unexplained(どれにも当たらない行)。
    """
    control = json.loads(CONTROL.read_text(encoding="utf-8"))
    counts: Counter = Counter()
    for relative, info in control.items():
        path = FIXTURES / relative
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()[:16] != info["sha"]:
            counts["skipped_files"] += 1
            continue
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        now = classify(lines)
        masker = Masker()
        ancestors = ancestors_by_indent(lines, masker)
        counts["files"] += 1
        for index, (before, after) in enumerate(zip(info["lines"], now, strict=True)):
            counts["lines"] += 1
            if before == after:
                continue
            counts["changed"] += 1
            counts[f"{before}>{after}"] += 1
            if before not in "ug" or after not in "psm":
                continue
            line = lines[index]
            if before == "g":
                counts["group"] += 1
            elif masker.judge_alone(line, ancestors[index]).pattern_id in masking._SSHD_PASS_IDS:
                counts["sshd"] += 1
            elif first_secret_word(line, WORDS) is not None and first_secret_word(line, WORDS, skip_paths=True) is None:
                counts["path"] += 1
            else:
                counts["unexplained"] += 1
    return counts


def test_the_control_covers_the_fixtures_and_more_than_a_thousand_lines():
    counts = fixture_change_reasons()
    lines = counts["lines"]
    files = counts["files"]
    assert lines > 1000
    assert files > 100


def test_no_masked_line_becomes_sent_as_it_is():
    counts = fixture_change_reasons()
    to_sent = counts["m>p"] + counts["m>s"]
    assert to_sent == 0


def test_every_line_that_was_unsent_and_is_now_sent_has_one_of_the_three_reasons():
    counts = fixture_change_reasons()
    explained = counts["group"] + counts["sshd"] + counts["path"]
    moved = sum(counts[f"{before}>{after}"] for before in "ug" for after in "psm")
    unexplained = counts["unexplained"]
    to_unsent = counts["p>u"] + counts["s>u"] + counts["m>u"]
    to_group = counts["p>g"] + counts["s>g"] + counts["m>g"]
    assert unexplained == 0
    assert explained == moved
    # 決定1〜3 のどれも、新しく送らない側に動かすことはない(今そのまま送る行・pass の行がかたまりに入ることもない)
    assert to_unsent == 0
    assert to_group == 0


def test_the_linux_fixture_changes_are_the_three_reasons_only():
    counts = fixture_change_reasons()
    all_three = counts["group"] > 0 and counts["sshd"] > 0 and counts["path"] > 0
    assert all_three


# ---------------------------------------------------------------- 9. 指紋・版・写しの式

def test_fingerprint_count_and_version():
    fp = masking_fingerprint()
    digest_ok = fp.digest == NEW_FINGERPRINT
    count_ok = fp.count == len(MASK_PATTERNS) == 175
    masks = sum(p.kind == "mask" for p in MASK_PATTERNS)
    passes = sum(p.kind == "pass" for p in MASK_PATTERNS)
    assert digest_ok
    assert count_ok
    assert masks == 107
    assert passes == 68
    assert LOG_LINE_RULES == "log-line-v5"
    validate()


def test_the_two_files_hold_the_same_path_word_expressions():
    # 2 つのファイルは互いに読まないため、式を写して持つ。同じ文字列であること
    same_path = masking._PATH_WORD_REGEX == mask_patterns._PATH_WORD
    same_file = masking._FILE_WORD_REGEX == mask_patterns._FILE_WORD
    assert same_path
    assert same_file


PATH_WORD_FORMS = [
    ("/var/log/auth.log", True),
    ("/etc/app/secret/config.yaml", True),
    ("config/secret/app.yaml", True),
    ("~/.ssh/id_rsa", True),
    ("a/b", True),
    ("/", True),
    ("server.key", True),
    ("server.crt", True),
    ("password.txt", True),
    ("site-token.cfg", True),
    ("a.b.toml", True),
    ("/login?password=x", False),
    ("password=x/y", False),
    ("'/var/log/auth.log'", False),
    ('"/etc/x"', False),
    ("/var/log/auth.log:12:x", False),
    ("(/etc/x)", False),
    ("<key>/x", False),
    ("a&b/c", False),
    ("key", False),
    ("server.key:", False),
    ("server.keyx", False),
    (".key", False),
]


@pytest.mark.parametrize(("word", "expected"), PATH_WORD_FORMS, ids=case_ids(PATH_WORD_FORMS, "word"))
def test_the_path_word_forms(word, expected):
    found = masking._is_path_word(word)
    assert found is expected


def test_the_not_path_word_guard_in_the_table_matches_the_gate():
    # 表の側の条件(_NO_SECRET・_NO_GATE)も、ゲートと同じく、パス・ファイル名の語の中だけの秘密語を数えない
    no_secret = re.compile(mask_patterns._NO_SECRET)
    no_gate = re.compile(mask_patterns._NO_GATE)
    allowed = ("cat /etc/app/secret/config.yaml", "-rw------- 1 root root 1 Nov 19 10:00 server.key", "x")
    refused = ("key server.key", "password /etc/x", f"password={V}", f"cat '/etc/secret/x' {V} key")
    allowed_ok = all(no_secret.match(line) is not None and no_gate.match(line) is not None for line in allowed)
    refused_ok = all(no_secret.match(line) is None and no_gate.match(line) is None for line in refused)
    assert allowed_ok
    assert refused_ok


# ---------------------------------------------------------------- 10. 長い語で遅くならない(行の長さの 2 乗にならない)

def test_the_path_word_expression_has_no_slash_in_its_first_part():
    # 前の部分に `/` が入ると、どの `/` を区切りにするかの組み合わせを全部試して、長い語で遅くなる。前の部分は `/` を含まない
    first_part = masking._PATH_WORD_REGEX.split("/", 1)[0]
    table_first_part = mask_patterns._PATH_WORD.split("/", 1)[0]
    assert "[A-Za-z0-9_.~@+-]*" == first_part
    assert first_part == table_first_part


# `/` を多く含む長い語の後ろに、パスに使わない文字(`=`)が続く行(base64 など)。時間の上限は、元の実装(長さに比例)の数十倍の余裕を持たせる
LONG_LINES = [
    "a/" * 53334 + "=",
    "key " + "a/" * 13334 + "=x",
    "x " + "a/" * 13334 + "=",
    "mysql -uadmin -pEXAMPLEONLYvalue1 " + "a/" * 5000 + "=",
    "cat /etc/app/secret/config.yaml " + "a/" * 13334 + "=",
]


@pytest.mark.parametrize("line", LONG_LINES, ids=case_ids(LONG_LINES, "long"))
def test_a_long_word_with_many_slashes_is_judged_quickly(line):
    masker = Masker()
    started = time.perf_counter()
    masker.judge(line)
    elapsed = time.perf_counter() - started
    within = elapsed < 1.0
    assert within


def test_many_long_lines_in_a_block_index_are_judged_quickly():
    lines = ["key " + "a/" * 5000 + "=x"] * 12
    started = time.perf_counter()
    block_index(lines)
    elapsed = time.perf_counter() - started
    within = elapsed < 1.0
    assert within
