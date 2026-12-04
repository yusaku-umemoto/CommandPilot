"""DriftPilot（e242d94。6035d41・38a81d7 で指紋の値を直した）の tests/test_req318_split_secret_groups_chain.py からの写し（比較の道・送信文の組み立て・写し元の import を見るものは除く）。
REQ-318 / ADR-0222: 割れた秘密の行のかたまりの最後の行にも秘密語があれば、そこから続けて見て広げる。

`wrapped_secret_groups` は、かたまり (i, j) ができたとき、行 j が秘密の行ならもう一度行 j から A〜D の順で見る。
かたまり (j, k) ができれば (i, k) に広げ、行 k で同じことを繰り返す。できなければ (i, j) で決める。
返す範囲は重ならない。かたまりの形(A〜D)・幅の決まり・`_looks_like_fresh_line`・PEM・伏せる表・指紋は変えない。

値はすべて架空(`EXAMPLEONLY…`)。アドレスは 192.0.2.0/24 だけ。失敗の文には値を出さない
(送る文・行・行の並びは `assert` に渡さず、真偽か件数を `assert` の外で計算する)。窓は開かない。AI は呼ばない。
"""


import pytest

from commandpilot.safety.masking.mask_patterns import LOG_LINE_RULES, MASK_PATTERNS, masking_fingerprint
from commandpilot.safety.masking.masking import Masker, block_index, wrapped_secret_groups

V4 = "EXAMPLEONLY4"
V6 = "EXAMPLEONLY6"
V8 = "EXAMPLEONLY8"
V9 = "EXAMPLEONLY9"
CONT = "EXAMPLEONLYCONT1"

LOGIN = f"login user user2 {V4}"
SNMP_RO = f"snmpv2c community read-only {V6}"
SNMP_RW = f"snmpv2c community read-write {V8}"
SNMP_X = f"snmpv2c community read-only {V9}"
DNS = "dns server 192.0.2.53"

FINGERPRINT = "3bc1c0537251faaa"  # REQ-375 で MSK-173〜175・_NO_SECRET・_NO_GATE・版 v5 が変わったため直した(以前は c7dcebaca38ec8b7)


def groups(lines: list[str]) -> list[tuple[int, int]]:
    masker = Masker()
    return wrapped_secret_groups(lines, masker.secret_words, masker.is_pass)


# ---------------------------------------------------------------- 1. §2 の 1 つ目の例

def test_request_example_chains_into_one_group_and_the_tail_is_in_the_index():
    lines = [LOGIN, SNMP_RO, CONT]
    assert groups(lines) == [(0, 2)]
    index = block_index(lines)
    assert index == {0: 0, 1: 0, 2: 0}


# ---------------------------------------------------------------- 2. 秘密の行が続く形

def test_three_secret_lines_and_a_tail_chain_into_one_group():
    """行が長いので、長い行の折り返しの決まり(A)が 2 行目から後ろをまとめて取る。1 回つなぐ形だけを確かめる。"""
    assert groups([LOGIN, SNMP_RO, SNMP_RW, CONT]) == [(0, 3)]


def test_four_secret_lines_and_a_tail_chain_into_one_group():
    """上と同じく、A のかたまりへ 1 回つなぐ形だけ。繰り返しは下の短い行のテストで確かめる。"""
    assert groups([LOGIN, SNMP_RO, SNMP_RW, SNMP_X, CONT]) == [(0, 4)]


# 一番長い行が 40 文字未満(A の折り返しが働かない)。D だけで 2 行ずつのかたまりができ、2 回以上つながないと範囲が決まらない
SHORT_LOGIN = f"login user u2 {V4}"
SHORT_1 = f"snmpv2c community {V6}"
SHORT_2 = f"snmpv2c community {V8}"
SHORT_3 = f"snmpv2c community {V9}"


def test_short_lines_chain_repeatedly_over_three_secret_lines():
    lines = [SHORT_LOGIN, SHORT_1, SHORT_2, CONT]
    assert max(len(line) for line in lines) < 40
    assert groups(lines) == [(0, 3)]
    assert block_index(lines) == {0: 0, 1: 0, 2: 0, 3: 0}


def test_short_lines_chain_repeatedly_over_four_secret_lines():
    lines = [SHORT_LOGIN, SHORT_1, SHORT_2, SHORT_3, CONT]
    assert max(len(line) for line in lines) < 40
    assert groups(lines) == [(0, 4)]
    assert block_index(lines) == {0: 0, 1: 0, 2: 0, 3: 0, 4: 0}


def test_chain_does_not_overlap_the_group_after_it():
    lines = [LOGIN, SNMP_RO, CONT, "hostname sw", LOGIN, SNMP_RO, CONT]
    found = groups(lines)
    assert found == [(0, 2), (4, 6)]
    overlap = any(a[1] >= b[0] for a, b in zip(found, found[1:]))
    assert not overlap


# ---------------------------------------------------------------- 3. 今と同じ範囲になる形

def test_fresh_looking_line_after_the_first_line_does_not_chain():
    assert groups([LOGIN, "ip route default gateway 192.0.2.1"]) == []


def test_fresh_looking_line_after_the_chained_line_stays_as_before():
    assert groups([LOGIN, SNMP_RO, "ip route default gateway 192.0.2.1"]) == [(0, 1)]


def test_last_line_without_a_secret_word_does_not_chain():
    assert groups([LOGIN, CONT, DNS]) == [(0, 1)]


def test_request_second_example_is_the_same_as_before():
    assert groups([DNS, SNMP_RO, CONT]) == [(1, 2)]


# ---------------------------------------------------------------- 4. A・B・C のかたまりは変わらない

def test_a_ranges_are_unchanged():
    text = (
        'config system admin\n    edit "a"\n'
        "        set password ENC EXAMPLEONLYnotarealvalue0123456789abcdef\n"
        "ghijklmnopqrstuvwxyz==\n"
        "    next\nend\n"
    )
    assert groups(text.splitlines()) == [(2, 3)]
    head = "        set password ENC EXAMPLEONLYnotarealvalue0123456789abcdef"
    text = f'config system admin\n    edit "a"\n{head}\n{"X" * len(head)}\nghijklmnopq==\n    next\nend\n'
    assert groups(text.splitlines()) == [(2, 4)]


def test_a_in_a_wrapped_file_is_unchanged():
    width = 50
    lines = ["a" * width, "b" * width, "set password ENC " + "Q" * (width - 17), "ip route 0.0.0.0 0.0.0.0 192.0.2.1"]
    assert groups(lines) == [(2, 3)]
    assert groups(["a" * width, *lines[2:]]) == []


def test_b_range_is_unchanged():
    lines = ["hostname sw", "username operator-account privilege 15 passwo", "rd 0 plainvalue123456xyz", "!"]
    assert groups(lines) == [(1, 2)]


def test_c_ranges_are_unchanged():
    assert groups(["hostname sw", "snmp-server community", "examplevalue RO", "!"]) == [(1, 2)]
    assert groups(["hostname sw", "enable password 0", "lowercasevalue extra", "!"]) == [(1, 2)]


def test_d_range_is_unchanged():
    lines = [
        "lan 0 ip address 192.0.2.1/24 3",
        "remote 0 ap 0 ppp auth send user-a",
        "EXAMPLEvalue encrypted",
        "remote 0 ip route 0 default",
    ]
    assert groups(lines) == [(1, 2)]


# ---------------------------------------------------------------- 5. import・伏せる表・指紋


def test_fingerprint_and_log_line_rules_are_unchanged():
    fp = masking_fingerprint()
    assert fp.digest == FINGERPRINT
    assert fp.count == len(MASK_PATTERNS) == 175  # REQ-375 で MSK-173〜175(sshd の pass)を追加
    assert LOG_LINE_RULES == "log-line-v5"
