"""REQ-318 / ADR-0222: 割れた秘密の行のかたまりの最後の行にも秘密語があれば、そこから続けて見て広げる。

`wrapped_secret_groups` は、かたまり (i, j) ができたとき、行 j が秘密の行ならもう一度行 j から A〜D の順で見る。
かたまり (j, k) ができれば (i, k) に広げ、行 k で同じことを繰り返す。できなければ (i, j) で決める。
返す範囲は重ならない。かたまりの形(A〜D)・幅の決まり・`_looks_like_fresh_line`・PEM・伏せる表・指紋は変えない。

値はすべて架空(`EXAMPLEONLY…`)。アドレスは 192.0.2.0/24 だけ。失敗の文には値を出さない
(送る文・行・行の並びは `assert` に渡さず、真偽か件数を `assert` の外で計算する)。窓は開かない。AI は呼ばない。
"""

import ast
from pathlib import Path

import pytest

from driftpilot.diff_engine import compare_configs, compare_raw
from driftpilot.llm_analyzer.mask_patterns import LOG_LINE_RULES, MASK_PATTERNS, masking_fingerprint
from driftpilot.llm_analyzer.masking import Masker, block_index, wrapped_secret_groups
from driftpilot.llm_analyzer.payload import build_payload

V4 = "EXAMPLEONLY4"
V6 = "EXAMPLEONLY6"
V8 = "EXAMPLEONLY8"
V9 = "EXAMPLEONLY9"
CONT = "EXAMPLEONLYCONT1"
VALUES = (V4, V6, V8, V9, CONT)

LOGIN = f"login user user2 {V4}"
SNMP_RO = f"snmpv2c community read-only {V6}"
SNMP_RW = f"snmpv2c community read-write {V8}"
SNMP_X = f"snmpv2c community read-only {V9}"
DNS = "dns server 192.0.2.53"

FINGERPRINT = "3bc1c0537251faaa"  # REQ-375 で MSK-173〜175・_NO_SECRET・_NO_GATE・版 v5 が変わったため直した(以前は c7dcebaca38ec8b7)
SRC = Path(__file__).resolve().parent.parent / "src" / "driftpilot" / "llm_analyzer"


def groups(lines: list[str]) -> list[tuple[int, int]]:
    masker = Masker()
    return wrapped_secret_groups(lines, masker.secret_words, masker.is_pass)


def leaked(payload: object) -> bool:
    """送る文・記録の形のどこかに値が残ったか(失敗の文に値を出さないため、真偽だけを返す)。"""
    text = repr(payload)
    return any(value in text for value in VALUES)


# ---------------------------------------------------------------- 1. §2 の 1 つ目の例

def test_request_example_chains_into_one_group_and_the_tail_is_in_the_index():
    lines = [LOGIN, SNMP_RO, CONT]
    assert groups(lines) == [(0, 2)]
    index = block_index(lines)
    assert index == {0: 0, 1: 0, 2: 0}


@pytest.mark.parametrize("platform", [None, "fujitsu_sir", "yamaha"])
def test_request_example_sends_no_value_on_either_diff_path(platform):
    before = [DNS]
    after = [LOGIN, SNMP_RO, CONT]
    before_text, after_text = "\n".join(before) + "\n", "\n".join(after) + "\n"

    structured = compare_configs(before_text, after_text, platform=platform)
    payload = build_payload(
        structured=structured, raw=None, show=None, before_lines=before, after_lines=after, masker=Masker(), max_diffs=50
    )
    assert payload is not None
    structured_leak = leaked(payload)

    raw = compare_raw(before_text, after_text, kind="config")
    raw_payload = build_payload(
        structured=None, raw=raw, show=None, before_lines=before, after_lines=after, masker=Masker(), max_diffs=50
    )
    assert raw_payload is not None
    raw_leak = leaked(raw_payload)

    assert not structured_leak
    assert not raw_leak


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


@pytest.mark.parametrize("platform", [None, "fujitsu_sir", "yamaha"])
def test_short_lines_chained_repeatedly_send_no_value_on_either_diff_path(platform):
    before = [DNS]
    after = [SHORT_LOGIN, SHORT_1, SHORT_2, SHORT_3, CONT]
    before_text, after_text = "\n".join(before) + "\n", "\n".join(after) + "\n"

    structured = compare_configs(before_text, after_text, platform=platform)
    payload = build_payload(
        structured=structured, raw=None, show=None, before_lines=before, after_lines=after, masker=Masker(), max_diffs=50
    )
    assert payload is not None
    structured_leak = leaked(payload)

    raw = compare_raw(before_text, after_text, kind="config")
    raw_payload = build_payload(
        structured=None, raw=raw, show=None, before_lines=before, after_lines=after, masker=Masker(), max_diffs=50
    )
    assert raw_payload is not None
    raw_leak = leaked(raw_payload)

    assert not structured_leak
    assert not raw_leak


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

def test_masking_imports_are_unchanged():
    modules: set[str] = set()
    names: dict[str, set[str]] = {}
    for node in ast.walk(ast.parse((SRC / "masking.py").read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0
            module = node.module or ""
            modules.add(module)
            names.setdefault(module, set()).update(alias.name for alias in node.names)
    assert modules == {
        "re",
        "unicodedata",
        "collections.abc",
        "dataclasses",
        "functools",
        "typing",
        "driftpilot.coverage_report.fold",
        "driftpilot.llm_analyzer.mask_patterns",
    }
    assert names["driftpilot.llm_analyzer.mask_patterns"] == {
        "AUTH_SCHEMES",
        "COMMAND_SECRET_OPTIONS",
        "CRYPT_HASH",
        "GATE_HEAD_SCOPES",
        "GATE_HEADS",
        "LOG_PREFIXES",
        "MASK_PATTERNS",
        "SECRET_HEADER_NAMES",
        "SECRET_WORDS",
        "SECRET_VALUE_PREFIXES",
        "XML_SECRET_NAMES",
        "UNSENT_FORM_HEADS",
        "UNSENT_FORM_SCOPES",
        "UNSENT_FORMS",
        "MaskPattern",
        "compiled",
    }
    assert names["driftpilot.coverage_report.fold"] == {"fold_word"}


def test_fingerprint_and_log_line_rules_are_unchanged():
    fp = masking_fingerprint()
    assert fp.digest == FINGERPRINT
    assert fp.count == len(MASK_PATTERNS) == 175  # REQ-375 で MSK-173〜175(sshd の pass)を追加
    assert LOG_LINE_RULES == "log-line-v5"
