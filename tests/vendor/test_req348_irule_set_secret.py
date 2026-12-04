"""DriftPilot（38a81d7）の tests/test_req348_irule_set_secret.py からの写し（REQ-348・ADR-0235：F5 の iRule の Tcl の `set <変数> <値>` の秘密を送らない。行の頭の形 GH-31）。

写したのは、行の判定と表の検査だけ。比較の道・送信文の組み立て・CLI を通すものは除いた（CommandPilot に無いため）。import 先だけを書き換えた。
失敗の文に値を出さないよう、行は assert に直接渡さず、真偽か件数を assert の外で計算する。
"""

import pytest

from commandpilot.safety.masking.mask_patterns import (
    GATE_HEAD_SCOPES,
    GATE_HEADS,
    MASK_PATTERNS,
    validate,
    validate_gate_heads,
)
from commandpilot.safety.masking.masking import Masker, gate_head

SECRET_NAMES = ("token", "secret", "password", "passwd", "pwd", "apikey", "passphrase")

# 送らない行（GH-31 に当たる）。値を含む行は引数にせず、番号で引く
UNSENT_LINES: list[str] = [
    'set api_token "EXAMPLEONLY1"',
    'set secret_key "EXAMPLEONLY1"',
    'set token "EXAMPLEONLY1"',
    "set db_passwd EXAMPLEONLY1",
    "set API_TOKEN {EXAMPLEONLY1}",
    '    set api_token "EXAMPLEONLY1"',
    '\tset api_token "EXAMPLEONLY1"',
    'set token ""',
    'set my_pwd "EXAMPLEONLY1"',
    "set x_apikey_v2 EXAMPLEONLY1",
    "set the_passphrase EXAMPLEONLY1",
]

# 今のまま（GH-31 に当たらない）: (行, 判定, 表の ID, 送る文字列)。今の版で測った値
SAME_LINES: list[tuple[str, str, str | None, str | None]] = [
    ("set aws_secret_key_value [tmsh::get_field_value $o \"x\"]", "plain", None,
     "set aws_secret_key_value [tmsh::get_field_value $o \"x\"]"),
    ("set seq_token 0", "plain", None, "set seq_token 0"),
    ('set user_key "EXAMPLEONLY1"', "plain", None, 'set user_key "EXAMPLEONLY1"'),
    ('set tmm_auth_sid "x"', "plain", None, 'set tmm_auth_sid "x"'),
    ('set api_tokens "x"', "plain", None, 'set api_tokens "x"'),
    ("set token", "plain", None, "set token"),
    ("set token 12345", "plain", None, "set token 12345"),
    ("set token $other", "plain", None, "set token $other"),
]


def _leaks(text: str | None) -> bool:
    return text is not None and "EXAMPLEONLY" in text


# --- 1. 当たる例・当たらない例 ---


@pytest.mark.parametrize("index", range(len(UNSENT_LINES)), ids=[f"unsent{n:02d}" for n in range(len(UNSENT_LINES))])
def test_the_secret_set_lines_are_unsent(index: int) -> None:
    line = UNSENT_LINES[index]
    judged = Masker().judge_alone(line)
    is_unsent = judged.decision == "unsent"
    no_text = judged.text is None
    leaked = _leaks(judged.text) or _leaks(judged.shape)
    head = gate_head(line)
    assert is_unsent
    assert no_text
    assert not leaked
    assert head == "GH-31"


def test_the_bracket_value_form_is_still_unsent_by_the_word_gate() -> None:
    # 値がコマンド置換の行は GH-31 に当たらない。語 password を含む行は、今も秘密語のゲートで送らない
    line = "set apm_password [HTTP::password]"
    judged = Masker().judge_alone(line)
    is_unsent = judged.decision == "unsent"
    head = gate_head(line)
    assert is_unsent
    assert head is None


@pytest.mark.parametrize("index", range(len(SAME_LINES)), ids=[f"same{n:02d}" for n in range(len(SAME_LINES))])
def test_the_lines_that_stay_as_before(index: int) -> None:
    line, decision, pattern_id, text = SAME_LINES[index]
    judged = Masker().judge_alone(line)
    same = (judged.decision, judged.pattern_id, judged.text) == (decision, pattern_id, text)
    head = gate_head(line)
    assert same
    assert head is None


def test_each_secret_name_alone_and_as_a_part_matches() -> None:
    hits = []
    for name in SECRET_NAMES:
        for variable in (name, name.upper(), f"a_{name}", f"{name}_b", f"a_{name}_b"):
            hits.append(gate_head(f"set {variable} EXAMPLEONLY1") == "GH-31" or Masker().gated(f"set {variable} x"))
    missed_count = len([hit for hit in hits if not hit])
    assert missed_count == 0
    # 部分が語として完全に一致しないものは当たらない
    near = [gate_head(f"set {v} EXAMPLEONLY1") for v in ("tokens", "my_tokenx", "xsecret", "pwds_a", "apikeys")]
    near_hit_count = len([head for head in near if head is not None])
    assert near_hit_count == 0


def test_set_password_with_a_value_is_still_masked() -> None:
    line = 'set password "EXAMPLEONLY1"'
    judged = Masker().judge_alone(line)
    leaked = _leaks(judged.text)
    head = gate_head(line)
    assert judged.decision == "mask"
    assert judged.pattern_id == "MSK-74"
    assert not leaked
    assert head is None  # 秘密語を含む行は _guarded で外れる


# --- 4. ほかの機種の set ---

# (行, 判定, 表の ID, 送る文字列)。今の版で測った値
OTHER_VENDOR_CASES: list[tuple[str, str, str | None, str]] = [
    ("set password ENC EXAMPLEONLY1", "mask", "MSK-73", "set password ENC <secret:1>"),
    ("set hostname gw-test1", "plain", None, "set hostname gw-test1"),
    ("set system host-name r1", "plain", None, "set system host-name r1"),
]


@pytest.mark.parametrize("index", range(len(OTHER_VENDOR_CASES)), ids=["fortigate", "gaia", "junos"])
def test_the_set_lines_of_other_vendors_are_as_before(index: int) -> None:
    line, decision, pattern_id, text = OTHER_VENDOR_CASES[index]
    judged = Masker().judge_alone(line)
    same = (judged.decision, judged.pattern_id, judged.text) == (decision, pattern_id, text)
    leaked = _leaks(judged.text)
    head = gate_head(line)
    assert same
    assert not leaked
    assert head is None


# --- 5. 表 ---


def test_the_tables_are_valid_and_gh31_is_at_the_end_without_scope() -> None:
    validate()
    validate_gate_heads()
    ids = [head_id for head_id, _ in GATE_HEADS]
    assert ids[-1] == "GH-31"
    assert ids.count("GH-31") == 1
    assert "GH-31" not in GATE_HEAD_SCOPES
    assert len(MASK_PATTERNS) == 175  # 表に mask・pass の行は足さない。REQ-375 で MSK-173〜175 を足した
