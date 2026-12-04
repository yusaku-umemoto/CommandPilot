"""REQ-317 / ADR-0221: シェルの区切り記号の直後のコマンドと、記号の直後のハッシュも伏せる。

- コマンドの語は、語の中の最後の区切りの記号(`|`・`;`・`&`・`(`・`` ` ``・`"`・`'`・`=`)までを外して見る(決定 1)
  (`RESULT=$(curl -u …)`・`echo x|curl -u …`・`echo ok;redis-cli -a …`)
- パスワードのハッシュの前の文字は、英数字と `_` でなければよい(行の頭も含む。決定 2)(`<hash>$6$…</hash>`・`x admin:!$6$…`)
- 値の取り方は今のまま(`(redis-cli -a <値>)` の閉じかっこは値に含まれる)。今「送らない」と pass の行は今のまま

値はすべて架空(`EXAMPLEONLY…`・`$6$EXAMPLEsalt$EXAMPLEONLYhash`)。アドレスは 192.0.2.0/24 だけ。失敗の文には値を出さない
(値が残ったかどうかは `assert` の外で真偽にしてから確かめる)。窓は開かない。AI は呼ばない。
"""

import ast
import re
from pathlib import Path

import pytest

from driftpilot.llm_analyzer import mask_patterns
from driftpilot.llm_analyzer.mask_patterns import (
    CRYPT_HASH,
    LOG_LINE_RULES,
    MASK_PATTERNS,
    masking_fingerprint,
    validate_crypt_hash,
)
from driftpilot.llm_analyzer.masking import (
    LineJudgement,
    Masker,
    SymbolTable,
    ancestors_by_indent,
)

V = "EXAMPLEONLYvalue1"
V2 = "EXAMPLEONLYvalue2"
REQ316_FINGERPRINT = "e5956227eccaccf2"

H6 = "$6$EXAMPLEsalt$EXAMPLEONLYhash"
HASH_PARTS = ("EXAMPLEONLYhash", "EXAMPLEsalt")

SRC = Path(__file__).resolve().parent.parent / "src" / "driftpilot" / "llm_analyzer"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
ROOT = Path(__file__).resolve().parent.parent


def judge(line: str, ancestors: tuple[str, ...] = ()) -> LineJudgement:
    return Masker().judge(line, ancestors)


def base(line: str, ancestors: tuple[str, ...] = ()) -> LineJudgement:
    """行の途中の段より前の、今までの判定。"""
    return Masker()._judge_base(line, ancestors, SymbolTable())


def leaked(result: LineJudgement, *values: str) -> bool:
    """送る文・記録の形・ID のどこかに値が残ったか(失敗の文に値を出さないため、真偽だけを返す)。"""
    return any(value in repr(result) for value in values)


# ---------------------------------------------------------------- 1. ADR-0221 の Context の形と §2・§3 の例

CONTEXT_CASES = [
    # (行, 値, 残るはずの部分)
    (
        f"RESULT=$(curl -u admin:{V} https://192.0.2.5/)",
        (V,),
        ("RESULT=$(curl -u admin:", " https://192.0.2.5/)"),
    ),
    (f"echo x|curl -u admin:{V} https://192.0.2.5/", (V,), ("echo x|curl -u admin:", " https://192.0.2.5/")),
    (f"echo ok;redis-cli -a {V} ping", (V,), ("echo ok;redis-cli -a ", " ping")),
    (f"<hash>{H6}</hash>", HASH_PARTS, ("<hash>", "</hash>")),
    (f"x admin:!{H6}", HASH_PARTS, ("x admin:!",)),
    (f'"curl -u admin:{V} https://192.0.2.5/', (V,), ('"curl -u admin:', " https://192.0.2.5/")),
    (f"/usr/bin/curl -u admin:{V} https://192.0.2.5/", (V,), ("/usr/bin/curl -u admin:", " https://192.0.2.5/")),
    (f"a&&sshpass -p {V} ssh admin@192.0.2.5", (V,), ("a&&sshpass -p ", " ssh admin@192.0.2.5")),
]


@pytest.mark.parametrize(("line", "values", "kept"), CONTEXT_CASES)
def test_context_forms_never_send_the_value(line, values, kept):
    result = judge(line)
    text = result.text or ""
    rest_kept = all(part in text for part in kept)
    has_symbol = "<secret:" in text
    assert result.decision == "mask"
    assert has_symbol
    assert rest_kept
    assert not leaked(result, *values)


@pytest.mark.parametrize(("line", "values", "kept"), CONTEXT_CASES)
def test_context_forms_were_not_hidden_before(line, values, kept):
    # 表の判定(行の途中の段より前)だけでは、これらの形はまだ送る側にある。新しい決まりが要ることの確認
    before = base(line)
    text = before.text or ""
    still_there = any(value in text for value in values)
    assert before.decision in {"plain", "mask"}
    assert still_there


EXACT_CASES = [
    (
        f"RESULT=$(curl -u admin:{V} https://192.0.2.5/)",
        "RESULT=$(curl -u admin:<secret:1> https://192.0.2.5/)",
    ),
    (f"echo x|curl -u admin:{V} https://192.0.2.5/", "echo x|curl -u admin:<secret:1> https://192.0.2.5/"),
    (f"echo ok;redis-cli -a {V} ping", "echo ok;redis-cli -a <secret:1> ping"),
    (f"<hash>{H6}</hash>", "<hash><secret:1></hash>"),
    (f"x admin:!{H6}", "x admin:!<secret:1>"),
    (f'"curl -u admin:{V} https://192.0.2.5/', '"curl -u admin:<secret:1> https://192.0.2.5/'),
    (
        f"/usr/bin/curl -u admin:{V} https://192.0.2.5/",
        "/usr/bin/curl -u admin:<secret:1> https://192.0.2.5/",
    ),
    (f"a&&sshpass -p {V} ssh admin@192.0.2.5", "a&&sshpass -p <secret:1> ssh admin@192.0.2.5"),
]


@pytest.mark.parametrize(("line", "expected"), EXACT_CASES)
def test_request_examples_are_sent_as_written_in_the_request(line, expected):
    result = judge(line)
    same = result.text == expected
    assert result.decision == "mask"
    assert same
    assert not leaked(result, V, "EXAMPLEONLYhash", "EXAMPLEsalt")


# ---------------------------------------------------------------- 2. そのほかの形

def test_backquote_command_hides_the_value_and_keeps_the_command():
    line = f"`curl -u admin:{V} https://192.0.2.5/`"
    result = judge(line)
    text = result.text or ""
    kept = text.startswith("`curl -u admin:<secret:1>")
    assert result.decision == "mask"
    assert kept
    assert not leaked(result, V)


def test_parenthesis_command_hides_the_value_and_keeps_the_marks():
    line = f"(redis-cli -a {V})"
    result = judge(line)
    text = result.text or ""
    # 値の取り方は今のまま。閉じかっこは値に含まれるので、残ることは求めない
    kept = text.startswith("(redis-cli -a <secret:1>")
    assert result.decision == "mask"
    assert kept
    assert not leaked(result, V)


def test_word_without_command_arguments_does_nothing():
    line = "x=curl"
    result = judge(line)
    same = result.text == line
    assert result.decision == "plain"
    assert same


@pytest.mark.parametrize(
    "line",
    [
        f"x=curl -u admin:{V}",
        f"a|b -u admin:{V}",
    ],
)
def test_command_word_after_the_last_separator_is_what_counts(line):
    # `x=curl -u …` は語 `x=curl` のコマンドが curl になる。`a|b` は curl でも sshpass でもないので何もしない
    result = judge(line)
    if line.startswith("x=curl"):
        assert result.decision == "mask"
        assert not leaked(result, V)
    else:
        same = result.text == line
        assert result.decision == "plain"
        assert same


# ---------------------------------------------------------------- 3. 当たらない形は今のまま

NOT_HIT = [
    f"a{H6}",
    f"_{H6}",
    "price: $6.00",
    "echo $HOME",
    f"grep -u x:{V} file",
    "grep -u x file",
    "x=curl",
    "echo a|b c",
]


@pytest.mark.parametrize("line", NOT_HIT)
def test_forms_that_do_not_hit_stay_plain(line):
    result = judge(line)
    same = result.text == line
    assert result.decision == "plain"
    assert same


@pytest.mark.parametrize("lead", ["a", "Z", "0", "_", "9"])
def test_hash_after_a_letter_digit_or_underscore_is_not_hit(lead):
    line = f"{lead}{H6}"
    result = judge(line)
    same = result.text == line
    assert result.decision == "plain"
    assert same


@pytest.mark.parametrize("lead", ["", " ", ":", '"', "'", "=", "(", "[", ",", ">", "!", "|", ";", "&", "`", "/", "@", "#"])
def test_hash_after_any_other_character_is_hidden(lead):
    result = judge(f"x {lead}{H6}")
    text = result.text or ""
    kept = text.startswith(f"x {lead}<secret:1>")
    assert result.decision == "mask"
    assert kept
    assert not leaked(result, *HASH_PARTS)


def test_hash_at_the_start_of_a_line_is_hidden():
    result = judge(H6)
    same = result.text == "<secret:1>"
    assert result.decision == "mask"
    assert same


def test_hash_regex_lead_is_not_the_old_listed_characters():
    old_lead = "(?:^|(?<=[\\s:\\\"'=(\\[,]))"
    still_old = old_lead in CRYPT_HASH
    new_lead = "(?<![A-Za-z0-9_])" in CRYPT_HASH
    assert not still_old
    assert new_lead
    hits_after_tag = re.compile(CRYPT_HASH).search(f"<hash>{H6}</hash>") is not None
    hits_after_letter = re.compile(CRYPT_HASH).search(f"a{H6}") is not None
    assert hits_after_tag
    assert not hits_after_letter
    validate_crypt_hash()


# ---------------------------------------------------------------- 4. 今「送らない」の行と pass の行は今のまま

UNSENT_LINES = [
    f"password={V} Authorization: Bearer {V2}",
    f'curl -H "Authorization: Bearer {V}',
    f'web01 api_key="{V}',
    f'web01 api_key="{V}"x',
]
PASS_LINES = ["snmpv3 usm user 1 user1 group grp1"]


@pytest.mark.parametrize("line", UNSENT_LINES)
def test_unsent_lines_are_judged_as_before(line):
    now = judge(line)
    before = base(line)
    text_none = now.text is None
    assert now.decision == "unsent"
    assert text_none
    assert not leaked(now, V, V2)
    if before.decision == "unsent":
        same = now == before
        assert same


@pytest.mark.parametrize("line", PASS_LINES)
def test_pass_lines_are_judged_as_before(line):
    before = base(line)
    assert before.decision == "pass"
    same = judge(line) == before
    assert same


def test_table_unsent_and_pass_results_are_unchanged_with_the_new_forms_appended():
    masker = Masker()
    changed = []
    for pattern in MASK_PATTERNS:
        text = pattern.example.replace("<値>", V)
        ancestors = () if pattern.scope in ("*", "top") else (pattern.scope,)
        for suffix in ("", f" echo x|curl -u admin:{V}", f" <hash>{H6}</hash>", f" x admin:!{H6}"):
            line = text + suffix
            before = Masker()._judge_base(line, ancestors, SymbolTable())
            if before.decision not in ("unsent", "pass"):
                continue
            if masker.judge_alone(line, ancestors) != before:
                changed.append(pattern.id)
    assert changed == []


def test_every_table_example_is_judged_as_before():
    changed = []
    count = 0
    for pattern in MASK_PATTERNS:
        text = pattern.example.replace("<値>", V)
        ancestors = () if pattern.scope in ("*", "top") else (pattern.scope,)
        count += 1
        if Masker().judge_alone(text, ancestors) != Masker()._judge_base(text, ancestors, SymbolTable()):
            changed.append(pattern.id)
    assert count == len(MASK_PATTERNS)
    assert changed == []


def test_every_fixture_config_line_is_judged_as_before():
    files = sorted(FIXTURES.rglob("*.txt"))
    assert files
    changed: list[str] = []
    total = 0
    for path in files:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        masker = Masker()
        ancestors = ancestors_by_indent(lines, masker)
        for number, (line, anc) in enumerate(zip(lines, ancestors, strict=True), start=1):
            total += 1
            if masker.judge_alone(line, anc) != masker._judge_base(line, anc, SymbolTable()):
                changed.append(f"{path.name}:{number}")
    assert total > 1000
    assert changed == []


def test_representative_network_lines_are_judged_as_before():
    lines = [
        "enable secret 5 EXAMPLEONLYhash",
        "username admin privilege 15 secret 9 EXAMPLEONLYhash",
        "snmp-server community EXAMPLEONLYcommunity RO",
        "interface GigabitEthernet0/1",
        " description uplink to web01",
        " ip address 192.0.2.1 255.255.255.0",
        "router bgp 65000",
        " neighbor 192.0.2.2 password 7 EXAMPLEONLYhash",
        "tacacs-server host 192.0.2.3 key EXAMPLEONLYkey",
        "crypto isakmp key EXAMPLEONLYkey address 192.0.2.4",
        "ntp authentication-key 1 md5 EXAMPLEONLYkey",
        "enable secret 5 $1$EXAMPLEsa$EXAMPLEONLYhash",
        "username admin secret 5 $1$EXAMPLEsa$EXAMPLEONLYhash",
    ]
    changed = [
        number
        for number, line in enumerate(lines)
        if Masker().judge_alone(line) != Masker()._judge_base(line, (), SymbolTable())
    ]
    assert changed == []


# ---------------------------------------------------------------- 5. import と指紋

def _imports(path: Path) -> tuple[set[str], dict[str, set[str]]]:
    modules: set[str] = set()
    names: dict[str, set[str]] = {}
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0
            module = node.module or ""
            modules.add(module)
            names.setdefault(module, set()).update(alias.name for alias in node.names)
    return modules, names


def test_masking_imports_are_unchanged():
    modules, names = _imports(SRC / "masking.py")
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


def test_mask_patterns_imports_are_unchanged():
    modules, names = _imports(SRC / "mask_patterns.py")
    assert modules == {
        "hashlib",
        "json",
        "re",
        "dataclasses",
        "functools",
        "typing",
        "driftpilot",
        "driftpilot.segmentation.pairing",
    }
    assert names["driftpilot"] == {"i18n"}
    assert names["driftpilot.segmentation.pairing"] == {"command_key"}


def test_fingerprint_changes_and_log_line_rules_is_v4():
    fp = masking_fingerprint()
    assert fp.digest != REQ316_FINGERPRINT
    assert fp.count == len(MASK_PATTERNS) == 175  # REQ-375 で MSK-173〜175(sshd の pass)を追加
    assert LOG_LINE_RULES == "log-line-v5"


def test_fingerprint_follows_the_rules_version_and_the_hash_form(monkeypatch):
    before = masking_fingerprint().digest
    monkeypatch.setattr(mask_patterns, "LOG_LINE_RULES", "log-line-v6")
    by_version = masking_fingerprint().digest
    monkeypatch.undo()
    monkeypatch.setattr(mask_patterns, "CRYPT_HASH", CRYPT_HASH + "|x")
    by_form = masking_fingerprint().digest
    monkeypatch.undo()
    assert by_version != before
    assert by_form != before
    assert by_version != by_form
    assert masking_fingerprint().digest == before


def test_generated_document_has_the_new_fingerprint():
    doc = (ROOT / "docs" / "notes" / "masking-patterns.md").read_text(encoding="utf-8")
    assert masking_fingerprint().digest in doc
    assert REQ316_FINGERPRINT not in doc
