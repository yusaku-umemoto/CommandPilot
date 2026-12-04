"""REQ-348 / ADR-0235 決定 1: iRule（Tcl）の `set <変数> <値>` で、変数の名前に秘密の語が入り値が文字そのものの行を送らない。

行の頭の形 GH-31 を足した。表に mask・pass の行は足さないので、当たって表に無い行は送らない。
秘密語を含む行（`set password "<値>"`・FortiGate の `set password ENC …`）は `_guarded` で外し、今の判定のまま。
値は `EXAMPLEONLY<n>` だけ。config はテストの中で組み立てる（fixture は作らない）。
失敗の文に値を出さないよう、行・送る文は assert に直接渡さず、真偽か件数を assert の外で計算する。窓は開かない。AI は呼ばない。
"""

from pathlib import Path

import pytest

from driftpilot.cli import main
from driftpilot.core import CompareRequest, SideInput, run_compare
from driftpilot.diff_engine import compare_raw
from driftpilot.llm_analyzer import LlmRequest
from driftpilot.llm_analyzer.mask_patterns import (
    GATE_HEAD_SCOPES,
    GATE_HEADS,
    MASK_PATTERNS,
    validate,
    validate_gate_heads,
)
from driftpilot.llm_analyzer.masking import Masker, gate_head
from driftpilot.llm_analyzer.payload import build_payload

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


# --- 2. 単純比較の送る文 ---

IRULE = [
    "ltm rule /Common/r1 {",
    "when HTTP_REQUEST {",
    '    set api_token "{value}"',
    "}",
    "}",
]


def _irule(value: str) -> str:
    return "\n".join(line.replace("{value}", value) for line in IRULE) + "\n"


POOL_A = "ltm pool /Common/p1 {\n    description pool-a\n}\n"
POOL_B = "ltm pool /Common/p1 {\n    description pool-b\n}\n"


def _sent_texts(before: str, after: str) -> list[str | None]:
    """送る文を build_payload（raw・全文あり／なし）と run_compare（raw・dry_run）で作る。差分が全部送らない行なら None。"""
    texts: list[str | None] = []
    for include_after_text in (False, True):
        payload = build_payload(
            structured=None,
            raw=compare_raw(before, after, kind="config"),
            show=None,
            before_lines=before.splitlines(),
            after_lines=after.splitlines(),
            masker=Masker(),
            max_diffs=500,
            include_after_text=include_after_text,
        )
        if payload is None:
            texts.append(None)
            continue
        texts.append(payload.body + ("\n" + payload.after_text.body if payload.after_text is not None else ""))
    result = run_compare(
        CompareRequest(SideInput(before, "before.txt"), SideInput(after, "after.txt"), mode="raw"),
        llm=LlmRequest(dry_run=True),
    )
    texts.append(result.llm.payload if result.llm is not None else None)
    return texts


def test_the_sent_text_of_the_irule_has_no_value() -> None:
    before, after = _irule("EXAMPLEONLY1"), _irule("EXAMPLEONLY2")
    for a, b in ((before, after), (after, before)):
        texts = _sent_texts(a, b)
        leaked_count = len([t for t in texts if _leaks(t)])
        assert leaked_count == 0


def test_the_sent_text_with_a_harmless_difference_is_made_and_has_no_value() -> None:
    # 無害な行の差を足し、送る文が作られること（テストが空振りしないこと）と、値が出ないことを確かめる
    before, after = _irule("EXAMPLEONLY1") + POOL_A, _irule("EXAMPLEONLY2") + POOL_B
    texts = _sent_texts(before, after)
    leaked_count = len([t for t in texts if _leaks(t)])
    made = [t for t in texts if t]
    made_count = len(made)
    pool_count = len([t for t in made if "pool-b" in t])
    assert leaked_count == 0
    assert made_count > 0
    assert pool_count > 0


def _ai_part(out: str) -> str:
    """CLI の出力のうち、最後の見出し（`== … ==`。AI 解析の節。言語で名前が変わる）から後ろ（送る文・送らない行の形）。
    上の差分は手元の画面だけの表示で、送らない。見出しが無ければ空。"""
    starts = [i for i in range(len(out)) if out.startswith("== ", i) and (i == 0 or out[i - 1] == "\n")]
    return out[starts[-1]:] if starts else ""


def test_the_cli_raw_dry_run_has_no_value(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("APPDATA", str(home / "AppData"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    a.write_text(_irule("EXAMPLEONLY1"), encoding="utf-8")
    b.write_text(_irule("EXAMPLEONLY2"), encoding="utf-8")
    code = main(["compare", str(a), str(b), "--mode", "raw", "--llm-dry-run"])
    captured = capsys.readouterr()
    sent_part = _ai_part(captured.out)
    leaked = _leaks(sent_part) or _leaks(captured.err)
    has_part = len(sent_part) > 0 and "EXAMPLEONLY" in captured.out  # 手元の差分は出ているが、AI の節には出ない
    assert code in (0, 1)
    assert has_part
    assert not leaked

    # 無害な差を足すと、送る文（dry-run の出力）が作られる。値は出ない
    a.write_text(_irule("EXAMPLEONLY1") + POOL_A, encoding="utf-8")
    b.write_text(_irule("EXAMPLEONLY2") + POOL_B, encoding="utf-8")
    code = main(["compare", str(a), str(b), "--mode", "raw", "--llm-dry-run"])
    captured = capsys.readouterr()
    sent_part = _ai_part(captured.out)
    leaked = _leaks(sent_part) or _leaks(captured.err)
    made = "pool-b" in sent_part
    assert code in (0, 1)
    assert not leaked
    assert made


# --- 3. 表の行に当たる行は今のまま ---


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
