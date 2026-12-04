"""REQ-315 / ADR-0219: 伏せた行に残る `key=value`、行の途中の秘密のヘッダー、コマンドの秘密の引数も伏せる。

- 「伏せる」になった行も、伏せた後の文に `key=value`・ヘッダー・引数の決まりを当てる(値が記号だけのものは見ない)
- 「そのまま送る」の行は、ログの行の段に、ヘッダーと引数を足す
- 値の終わりがはっきりしない形は、行ごと(改行を含む値なら値ごと)送らない。今「送らない」と pass の行は今のまま

値はすべて架空(`EXAMPLEONLY…`)。ホスト名は web01 など、アドレスは 192.0.2.0/24 だけ。失敗の文には値を出さない
(値が残ったかどうかは `assert` の外で真偽にしてから確かめる)。窓は開かない。AI は呼ばない。
"""

import ast
from pathlib import Path

import pytest

from driftpilot.llm_analyzer import mask_patterns
from driftpilot.llm_analyzer.mask_patterns import (
    AUTH_SCHEMES,
    COMMAND_SECRET_OPTIONS,
    LOG_LINE_RULES,
    MASK_PATTERNS,
    SECRET_HEADER_NAMES,
    masking_fingerprint,
    validate_midline_names,
)
from driftpilot.llm_analyzer.masking import (
    LineJudgement,
    Masker,
    SymbolTable,
    ancestors_by_indent,
)

V = "EXAMPLEONLYvalue1"
V2 = "EXAMPLEONLYvalue2"
V3 = "EXAMPLEONLYvalue3"
REQ306_FINGERPRINT = "a0e98c8f2baebfb3"

SRC = Path(__file__).resolve().parent.parent / "src" / "driftpilot" / "llm_analyzer"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
SYSLOG = "Nov 15 10:00:01 web01 app[123]: "


def judge(line: str, ancestors: tuple[str, ...] = ()) -> LineJudgement:
    return Masker().judge(line, ancestors)


def base(line: str, ancestors: tuple[str, ...] = ()) -> LineJudgement:
    """行の途中の段より前の、今までの判定。"""
    return Masker()._judge_base(line, ancestors, SymbolTable())


def leaked(result: LineJudgement, *values: str) -> bool:
    """送る文・記録の形・ID のどこかに値が残ったか(失敗の文に値を出さないため、真偽だけを返す)。"""
    return any(value in repr(result) for value in values)


# ---------------------------------------------------------------- 1. ADR-0219 の Context の A〜C

CONTEXT_CASES = [
    # (行, 値, 残るはずの部分)
    (  # A. 表で伏せた行に残る key=value
        f"mysql -uroot -p{V} -h 192.0.2.10 api_key={V2}",
        (V, V2),
        ("mysql -uroot -p", " -h 192.0.2.10 api_key="),
    ),
    (  # B. 行の途中の秘密のヘッダー
        f'curl -s -H "Authorization: Bearer {V}" https://192.0.2.5/api',
        (V,),
        ('curl -s -H "Authorization: Bearer ', '" https://192.0.2.5/api'),
    ),
    (
        f'wget --header="Authorization: Basic {V}" https://192.0.2.5/',
        (V,),
        ('wget --header="Authorization: Basic ', '" https://192.0.2.5/'),
    ),
    (f"headers={{'Authorization': 'Bearer {V}'}}", (V,), ("headers={'Authorization': 'Bearer ", "'}")),
    (f"X-API-Key: {V}", (V,), ("X-API-Key: ",)),
    (f"Cookie: session={V}; theme=dark", (V,), ("Cookie: ",)),
    (  # C. コマンドの秘密の引数
        f"curl -u admin:{V} https://192.0.2.5/",
        (V,),
        ("curl -u admin:", " https://192.0.2.5/"),
    ),
    (f"curl --user admin:{V} https://192.0.2.5/", (V,), ("curl --user admin:", " https://192.0.2.5/")),
    (f'curl -b "session={V}" https://192.0.2.5/', (V,), ('curl -b "', '" https://192.0.2.5/')),
    (f"sshpass -p {V} ssh admin@192.0.2.5", (V,), ("sshpass -p ", " ssh admin@192.0.2.5")),
    (f"redis-cli -a {V} -h 192.0.2.7 ping", (V,), ("redis-cli -a ", " -h 192.0.2.7 ping")),
    (f"vault login --token {V}", (V,), ("vault login --token ",)),
    (f"deploy --api-key {V} --region web01", (V,), ("deploy --api-key ", " --region web01")),
    (  # RFC 5424 の構造化データの key=value の後ろに Authorization がある行
        f'<165>1 2026-11-15T10:00:01Z web01 app 123 ID47 [meta api_key="{V}"] Authorization: Bearer {V2}',
        (V, V2),
        (),
    ),
]


@pytest.mark.parametrize(("line", "values", "kept"), CONTEXT_CASES)
def test_context_forms_never_send_the_value(line, values, kept):
    result = judge(line)
    text = result.text or ""
    rest_kept = all(part in text for part in kept)
    symbol_or_unsent = result.decision == "unsent" or "<secret:" in text
    assert result.decision in {"mask", "unsent"}
    assert symbol_or_unsent
    assert not leaked(result, *values)
    if result.decision == "mask":
        assert rest_kept


@pytest.mark.parametrize(("line", "values", "kept"), [c for c in CONTEXT_CASES if c[2]])
def test_context_forms_were_sent_as_they_were_before(line, values, kept):
    # 今まで(REQ-306 まで)は、どれもこの段で伏せていなかった。表の判定(mysql の -p)だけが伏せていた
    before = base(line)
    text = before.text or ""
    still_there = any(value in text for value in values)
    assert before.decision in {"plain", "mask"}
    assert still_there


def test_mysql_line_masks_table_value_then_key_value_with_next_number():
    # 表で伏せた行の `api_key=…` も伏せる。記号の番号は表の記号に続く
    masker = Masker()
    result = masker.judge(f"mysql -uroot -p{V} -h 192.0.2.10 api_key={V2}")
    assert result.decision == "mask"
    assert result.pattern_id == base(f"mysql -uroot -p{V}").pattern_id  # 元の判定の ID のまま
    same = result.text == "mysql -uroot -p<secret:1> -h 192.0.2.10 api_key=<secret:2>"
    assert same
    assert len(masker.symbols) == 2


def test_rfc5424_structured_data_line_is_unsent_without_values():
    # `[meta api_key="…"]` は閉じた引用符の後ろに `]` が続く(終わりがはっきりしない形)ので、行ごと送らない
    line = f'<165>1 2026-11-15T10:00:01Z web01 app 123 ID47 [meta api_key="{V}"] Authorization: Bearer {V2}'
    masker = Masker()
    result = masker.judge(line)
    text_none = result.text is None
    same_shape = result.shape == "[top] api_key=…"
    assert result.decision == "unsent"
    assert text_none
    assert same_shape
    assert not leaked(result, V, V2)
    assert len(masker.symbols) == 0  # 表で付けた記号も戻る


# ---------------------------------------------------------------- 2. 秘密のヘッダー(§3)

HEADER_EXAMPLES = [
    (f'curl -s -H "Authorization: Bearer {V}" https://192.0.2.5/', 'curl -s -H "Authorization: Bearer <secret:1>" https://192.0.2.5/'),
    (f"X-API-Key: {V}", "X-API-Key: <secret:1>"),
    (f"Cookie: session={V}; theme=dark", "Cookie: <secret:1>"),
    (f"app[1]: headers={{'Authorization': 'Bearer {V}'}}", "app[1]: headers={'Authorization': 'Bearer <secret:1>'}"),
    (
        f'wget --header="Authorization: Basic {V}" https://192.0.2.5/',
        'wget --header="Authorization: Basic <secret:1>" https://192.0.2.5/',
    ),
]


@pytest.mark.parametrize(("line", "expected"), HEADER_EXAMPLES)
def test_header_examples(line, expected):
    result = judge(line)
    same = result.text == expected
    assert result.decision == "mask"
    assert same
    assert not leaked(result, V)


@pytest.mark.parametrize(
    ("name", "value", "expected_tail"),
    [
        ("X-Auth-Token", V, "<secret:1>"),
        ("Set-Cookie", f"sid={V}; Path=/", "<secret:1>"),
        ("Proxy-Authorization", f"Basic {V}", "Basic <secret:1>"),
        ("x-vault-token", V, "<secret:1>"),
        ("Private-Token", V, "<secret:1>"),
        ("authorization", f"bearer {V}", "bearer <secret:1>"),
        ("AUTHORIZATION", f"NTLM {V}", "NTLM <secret:1>"),
        ("Authorization", f"Digest username=web01, response={V}", "Digest <secret:1>"),
    ],
)
def test_header_names_at_line_start_and_in_the_middle(name, value, expected_tail):
    for head in ("", SYSLOG, "2026-11-15T10:00:01Z ", "<34>1 2026-11-15T10:00:01Z web01 app 123 ID47 - ", "echo "):
        quote = '"' if head == "echo " else ""
        line = f"{head}{quote}{name}: {value}{quote}"
        result = judge(line)
        text = result.text or ""
        kept = text.startswith(f"{head}{quote}{name}: ")
        ends = text.endswith(f"{expected_tail}{quote}")
        assert result.decision == "mask"
        assert kept
        assert ends
        assert not leaked(result, V)


def test_header_without_space_after_colon_is_masked():
    result = judge(f'curl -H "Authorization:Bearer {V}" https://192.0.2.5/')
    same = result.text == 'curl -H "Authorization:Bearer <secret:1>" https://192.0.2.5/'
    assert same


def test_header_double_quoted_name_and_value():
    result = judge(f'payload={{"X-API-Key": "{V}", "Accept": "application/json"}}')
    same = result.text == 'payload={"X-API-Key": "<secret:1>", "Accept": "application/json"}'
    assert same


def test_header_quoted_name_with_unquoted_value_ends_at_comma_brace_or_space():
    result = judge(f"payload={{'X-API-Key': {V}, 'Accept': 'x'}}")
    same = result.text == "payload={'X-API-Key': <secret:1>, 'Accept': 'x'}"
    assert same


def test_scheme_word_alone_is_masked_with_the_value():
    # 方式の語だけで後ろに語が続かない値は、値の全部を伏せる
    result = judge("web01 Cookie: Bearer")
    assert result.decision == "mask"
    same = result.text == "web01 Cookie: <secret:1>"
    assert same
    # 方式の語ではない最初の語は、値の全部を伏せる
    other = judge(f"curl -H 'X-Auth-Token: {V}'")
    same = other.text == "curl -H 'X-Auth-Token: <secret:1>'"
    assert same


def test_same_header_value_gets_same_symbol_across_lines():
    masker = Masker()
    first = masker.judge(f"curl -H 'X-API-Key: {V}' x")
    second = masker.judge(f"X-API-Key: {V}")
    third = masker.judge(f"X-API-Key: {V2}")
    same = first.text == "curl -H 'X-API-Key: <secret:1>' x"
    assert same
    same = second.text == "X-API-Key: <secret:1>"
    assert same
    same = third.text == "X-API-Key: <secret:2>"
    assert same


def test_header_with_symbol_only_value_is_left_alone():
    # 表がもう伏せた `Authorization: Bearer <secret:1>` は伏せ直さない(番号も変わらない)
    masker = Masker()
    result = masker.judge(f"Authorization: Bearer {V}")
    same = result.text == "Authorization: Bearer <secret:1>"
    assert same
    assert result.pattern_id is not None
    assert len(masker.symbols) == 1


def test_empty_header_value_is_sent_as_before():
    for line in ("web01 X-API-Key:", "web01 Cookie:   ", 'web01 {"X-API-Key": ""}', "web01 headers={'X-API-Key': }"):
        assert judge(line).decision == base(line).decision == "plain"


def test_header_value_ending_whitespace_is_kept():
    result = judge(f"web01 Cookie: a={V}   ")
    same = result.text == "web01 Cookie: <secret:1>   "
    assert same


# 引用符の中の値が空白・タブから始まり、方式の語が続く形(以前は例外で落ちた)。落ちずに、方式の語と空白を残して後ろを伏せる
LEADING_SPACE_FORMS = [
    (f"headers={{'Authorization': ' Bearer {V}'}}", "headers={'Authorization': ' Bearer <secret:1>'}"),
    (f'headers={{"X-API-Key": " Token {V}"}}', 'headers={"X-API-Key": " Token <secret:1>"}'),
    (f'headers={{"Authorization":"\tBearer {V}"}}', 'headers={"Authorization":"\tBearer <secret:1>"}'),
    (f'curl -H "Authorization:   Basic {V}" https://192.0.2.5/', 'curl -H "Authorization:   Basic <secret:1>" https://192.0.2.5/'),
    (f"headers={{'Authorization': ' {V}'}}", "headers={'Authorization': ' <secret:1>'}"),
]


@pytest.mark.parametrize(("line", "expected"), LEADING_SPACE_FORMS)
def test_header_value_with_leading_space_in_quotes_does_not_crash(line, expected):
    result = judge(line)
    same = result.text == expected
    assert result.decision == "mask"
    assert same
    assert not leaked(result, V)


@pytest.mark.parametrize(("line", "_expected"), LEADING_SPACE_FORMS)
def test_header_value_with_leading_space_after_a_table_mask(line, _expected):
    # 表で伏せた行(mysql の -p)の後ろに続いていても、落ちずに値が出ない
    full = f"mysql -uroot -p{V2} -h 192.0.2.10 {line}"
    result = judge(full)
    text = result.text or ""
    table_symbol = "-p<secret:1> " in text
    assert base(full).decision == "mask"
    assert result.decision == "mask"
    assert table_symbol
    assert not leaked(result, V, V2)


@pytest.mark.parametrize(("line", "_expected"), LEADING_SPACE_FORMS)
def test_header_value_with_leading_space_in_a_multiline_value(line, _expected):
    result = judge(f"banner start\n{line}\nend")
    text_none = result.text is None
    assert result.decision == "unsent"
    assert text_none
    assert not leaked(result, V)


# ---------------------------------------------------------------- 3. コマンドの秘密の引数(§4)

OPTION_EXAMPLES = [
    (f"curl -u admin:{V} https://192.0.2.5/", "curl -u admin:<secret:1> https://192.0.2.5/"),
    (f"sshpass -p '{V}' ssh admin@192.0.2.5", "sshpass -p '<secret:1>' ssh admin@192.0.2.5"),
    (f"vault login --token {V}", "vault login --token <secret:1>"),
    (
        f"mysql -uroot -p{V} -h 192.0.2.10 api_key={V2}",
        "mysql -uroot -p<secret:1> -h 192.0.2.10 api_key=<secret:2>",
    ),
]


@pytest.mark.parametrize(("line", "expected"), OPTION_EXAMPLES)
def test_option_examples(line, expected):
    result = judge(line)
    same = result.text == expected
    assert result.decision == "mask"
    assert same
    assert not leaked(result, V, V2)


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (f"--password={V}", "--password=<secret:1>"),
        (f"app --client-secret {V}", "app --client-secret <secret:1>"),
        (f"curl --user=admin:{V} https://192.0.2.5/", "curl --user=admin:<secret:1> https://192.0.2.5/"),
        (f"curl -uadmin:{V} https://192.0.2.5/", "curl -uadmin:<secret:1> https://192.0.2.5/"),
        (f'curl -b "session={V}" https://192.0.2.5/', 'curl -b "<secret:1>" https://192.0.2.5/'),
        (f"curl --cookie session={V} https://192.0.2.5/", "curl --cookie <secret:1> https://192.0.2.5/"),
        (f"redis-cli -a {V} ping", "redis-cli -a <secret:1> ping"),
        (f"redis-cli --pass {V} ping", "redis-cli --pass <secret:1> ping"),
        (f"sshpass -p{V} ssh admin@192.0.2.5", "sshpass -p<secret:1> ssh admin@192.0.2.5"),
        (f"curl -U admin:{V} https://192.0.2.5/", "curl -U admin:<secret:1> https://192.0.2.5/"),
        (f"curl --proxy-user admin:{V} https://192.0.2.5/", "curl --proxy-user admin:<secret:1> https://192.0.2.5/"),
        (f"app --http-password {V} --ftp-password={V2}", "app --http-password <secret:1> --ftp-password=<secret:2>"),
        (f"app --api_key {V}", "app --api_key <secret:1>"),
        (f"/usr/bin/curl -u admin:{V} https://192.0.2.5/", "/usr/bin/curl -u admin:<secret:1> https://192.0.2.5/"),
        (f"$ sudo curl -u admin:{V} https://192.0.2.5/", "$ sudo curl -u admin:<secret:1> https://192.0.2.5/"),
        (f"{SYSLOG}curl -u admin:{V} https://192.0.2.5/", f"{SYSLOG}curl -u admin:<secret:1> https://192.0.2.5/"),
    ],
)
def test_more_option_forms(line, expected):
    result = judge(line)
    same = result.text == expected
    assert result.decision == "mask"
    assert same
    assert not leaked(result, V, V2)


def test_curl_user_without_colon_is_left_alone_but_value_after_first_colon_is_masked():
    # 最初の `:` より後ろ全部を伏せる(値に `:` があってもよい)
    result = judge(f"curl -u admin:{V}:{V2} https://192.0.2.5/")
    same = result.text == "curl -u admin:<secret:1> https://192.0.2.5/"
    assert same
    assert not leaked(result, V, V2)


def test_option_rules_need_the_command_word_before_the_option():
    # コマンドの語が無い、または引数より後ろにあるときは当てない
    for line in (
        f"-u admin:{V}",
        f"echo -u admin:{V}",
        f"-u admin:{V} curl",
        f"-p {V}",
        f"redis-cli-old -a {V}",
        f"mycurl -u admin:{V} x",
    ):
        assert judge(line).decision == "plain"
        same = judge(line).text == line
        assert same


def test_same_value_in_option_and_header_shares_one_symbol():
    masker = Masker()
    first = masker.judge(f"curl -u admin:{V} https://192.0.2.5/")
    second = masker.judge(f"X-API-Key: {V}")
    same = first.text == "curl -u admin:<secret:1> https://192.0.2.5/"
    assert same
    same = second.text == "X-API-Key: <secret:1>"
    assert same
    assert len(masker.symbols) == 1


def test_overlapping_spans_are_merged_into_one_symbol():
    # `Cookie:` の値の中に `api_key=…` がある行は、1つの記号にまとめる
    masker = Masker()
    result = masker.judge(f"web01 Cookie: theme=dark; api_key={V}")
    same = result.text == "web01 Cookie: <secret:1>"
    assert same
    assert len(masker.symbols) == 1


def test_multiple_hits_in_one_line_get_separate_symbols_in_line_order():
    masker = Masker()
    result = masker.judge(f"curl -u admin:{V} -H 'X-API-Key: {V2}' --token {V3} https://192.0.2.5/")
    same = result.text == "curl -u admin:<secret:1> -H 'X-API-Key: <secret:2>' --token <secret:3> https://192.0.2.5/"
    assert same
    assert not leaked(result, V, V2, V3)


# ---------------------------------------------------------------- 4. 何もしない形

NOTHING_CASES = [
    "curl -u admin https://192.0.2.5/",  # `:` が無い(curl が聞き直す形)
    "curl -b cookies.txt https://192.0.2.5/",  # `=` が無い(ファイルの名前)
    "app --keyfile /etc/x",  # 最後の部分が keyfile
    "MyAuthorization: Bearer x",  # 語の途中
    "web01 xAuthorization: x",
    "Key: abc",  # `-` の無い 1 語の名前(今は送らない側だが、ここでは変えない)
    "Token: abc",
    "Tests pass: 5",
    "web01 Pass: yes",
    "web01 Accept-Language: en",
    "web01 X-Forwarded-For: 192.0.2.7",
    "web01 Keyboard-Layout: us",  # 最後の部分が KEY ではない
    "web01 Last-Pass-Count: 3",
    "vault login --token",  # 次の語が無い
    "vault login --token --other-flag",  # 次の語が `-` で始まる
    "app --token=",  # 値が空
    "app --password ''",  # 空の引用符
    "curl -u",
    "curl -u admin:",  # `:` の後ろが空
    "web01 -a x",
    "grep -p pattern file",  # 依頼書 §6 の 4: 秘密の引数ではない `-p`
    "Authorization:",  # 名前だけで値が空
    "Key: 0x12",  # `-` の無い 1 語の名前
]


@pytest.mark.parametrize("line", NOTHING_CASES)
def test_forms_that_do_nothing_are_judged_as_before(line):
    now, before = judge(line), base(line)
    same = now == before
    assert same


# ---------------------------------------------------------------- 5. はっきりしない形は行ごと送らない

VAGUE_CASES = [
    # (行, 記録の形)
    (f'curl -H "Authorization: Bearer {V} https://192.0.2.5/', "[top] Authorization: …"),  # 閉じない引用符
    (f"x {{'Authorization': 'Bearer {V}}}", "[top] Authorization: …"),
    (f'curl -H "Authorization: Bearer {V}\\" x"', "[top] Authorization: …"),  # 引用符の中に `\`
    (f'web01 {{"X-API-Key": "{V}\\" x}}', "[top] X-API-Key: …"),
    (f'curl -u "admin:{V} https://192.0.2.5/', "[top] -u …"),
    (f"curl -u admin:{V}\"x https://192.0.2.5/", "[top] -u …"),
    (f"app --token '{V} x", "[top] --token …"),
    (f"app --token={V}\\ x", "[top] --token …"),
    (f"app --client-token='{V}'x", "[top] --client-token …"),
    (f"sshpass -p '{V} ssh admin@192.0.2.5", "[top] -p …"),
    (f'web01 api_key="{V} x', "[top] api_key=…"),  # key=value(今の決まり)
]


@pytest.mark.parametrize(("line", "shape"), VAGUE_CASES)
def test_vague_forms_are_unsent_without_values_in_the_record(line, shape):
    masker = Masker()
    result = masker.judge(line)
    text_none = result.text is None
    same = result.shape == shape
    assert result.decision == "unsent"
    assert text_none
    assert same
    assert result.pattern_id is None
    assert not leaked(result, V, "https://192.0.2.5/")
    assert len(masker.symbols) == 0


def test_vague_form_beats_clear_values_in_the_same_line():
    masker = Masker()
    result = masker.judge(f"curl -u admin:{V} -H 'X-API-Key: {V2}' --token '{V3} x")
    assert result.decision == "unsent"
    assert not leaked(result, V, V2, V3)
    assert len(masker.symbols) == 0


def test_vague_form_after_a_table_mask_rolls_back_the_table_symbols():
    # 表で伏せた行でも、行の途中にはっきりしない形があれば行ごと送らない。表で付けた記号も記号表から戻す
    masker = Masker()
    line = f'mysql -uroot -p{V} -h 192.0.2.10 api_key="{V2} x'
    result = masker.judge(line)
    assert base(line).decision == "mask"
    assert result.decision == "unsent"
    assert not leaked(result, V, V2)
    assert len(masker.symbols) == 0
    after = masker.judge(f"web01 api_key={V3}")
    same = after.text == "web01 api_key=<secret:1>"
    assert same


def test_unsent_line_does_not_advance_symbol_numbers():
    masker = Masker()
    assert masker.judge(f"curl -u 'admin:{V} x").decision == "unsent"
    assert len(masker.symbols) == 0
    same = masker.judge(f"curl -u admin:{V2} x").text == "curl -u admin:<secret:1> x"
    assert same


def test_long_names_are_not_shown_in_the_record():
    header = "X-" + "a" * 41 + "-Key"
    result = judge(f'curl -H "{header}: {V} x')
    shape = result.shape or ""
    same_shape = shape == "[top] <長い語>: …"
    hidden = header not in shape
    assert result.decision == "unsent"
    assert same_shape
    assert hidden
    option = "--" + "a" * 41 + "-token"
    result = judge(f"app {option} '{V} x")
    shape = result.shape or ""
    same_shape = shape == "[top] <長い語> …"
    hidden = option not in shape
    assert same_shape
    assert hidden


def test_unsent_shape_uses_scope_label_only():
    result = judge(f'curl -H "Authorization: Bearer {V} x', ("interface eth0 inner",))
    same_shape = result.shape == "[interface] Authorization: …"
    assert same_shape


# ---------------------------------------------------------------- 6. 改行を含む値

MULTILINE_CASES = [
    (f"banner start\ncurl -H 'Authorization: Bearer {V}' x\nend", "[top] Authorization: …"),
    (f"banner start\nX-API-Key: {V}\nend", "[top] X-API-Key: …"),
    (f"banner start\ncurl -u admin:{V} x\nend", "[top] -u …"),
    (f"banner start\napp --token {V}\nend", "[top] --token …"),
    (f"banner start\nweb01 api_key={V}\nend", "[top] api_key=…"),
    (f"banner start\n{SYSLOG}Authorization: Bearer {V}\nend", "[top] MSK-168 …"),
    (f"banner start\ncurl -H \"Authorization: Bearer {V}\nend", "[top] Authorization: …"),  # はっきりしない形
]


@pytest.mark.parametrize(("value", "shape"), MULTILINE_CASES)
def test_multiline_value_with_a_hit_is_unsent_as_a_whole(value, shape):
    result = judge(value)
    text_none = result.text is None
    same = result.shape == shape
    assert result.decision == "unsent"
    assert text_none
    assert same
    assert not leaked(result, V)


def test_multiline_value_without_a_hit_stays_plain():
    value = "banner start\ncurl -u admin https://192.0.2.5/\nend"
    result = judge(value)
    assert result.decision == "plain"
    same = result.text == value
    assert same


# ---------------------------------------------------------------- 7. 今「送らない」の行と pass の行は今のまま

UNSENT_LINES = [
    f"password={V} Authorization: Bearer {V2}",
    f"{SYSLOG}password={V} --token {V2}",
    f"Key: {V} X-API-Key: {V2}",
    f"snmpv3 usm user 1 user1 group grp1 --token {V}",
]
PASS_LINES = ["snmpv3 usm user 1 user1 group grp1"]


@pytest.mark.parametrize("line", UNSENT_LINES)
def test_unsent_lines_are_judged_as_before(line):
    before = base(line)
    now = judge(line)
    assert before.decision == "unsent"
    same = now == before
    assert same
    assert not leaked(now, V, V2)


@pytest.mark.parametrize("line", PASS_LINES)
def test_pass_lines_are_judged_as_before(line):
    before = base(line)
    assert before.decision == "pass"
    same = judge(line) == before
    assert same


def test_table_pass_line_stays_as_it_was():
    masker = Masker()
    found = [p for p in MASK_PATTERNS if p.kind == "pass"]
    assert found
    changed = []
    for pattern in found:
        text = pattern.example.replace("<値>", V)
        ancestors = () if pattern.scope in ("*", "top") else (pattern.scope,)
        if masker.judge_alone(text, ancestors) != Masker()._judge_base(text, ancestors, SymbolTable()):
            changed.append(pattern.id)
    assert changed == []


# ---------------------------------------------------------------- 8. ネットワークの config の判定が変わらない

def _examples():
    for p in MASK_PATTERNS:
        text = p.example.replace("<値>", V)
        ancestors = () if p.scope in ("*", "top") else (p.scope,)
        yield p.id, text, ancestors


def test_every_table_example_is_judged_as_before():
    changed = []
    count = 0
    for pattern_id, text, ancestors in _examples():
        count += 1
        if Masker().judge_alone(text, ancestors) != Masker()._judge_base(text, ancestors, SymbolTable()):
            changed.append(pattern_id)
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
    ]
    changed = [
        number
        for number, line in enumerate(lines)
        if Masker().judge_alone(line) != Masker()._judge_base(line, (), SymbolTable())
    ]
    assert changed == []


# ---------------------------------------------------------------- 9. import がふえていない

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


def test_masking_imports_only_gain_the_three_new_names():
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
    pattern_names = names["driftpilot.llm_analyzer.mask_patterns"]
    assert {"SECRET_HEADER_NAMES", "AUTH_SCHEMES", "COMMAND_SECRET_OPTIONS"} <= pattern_names
    assert pattern_names == {
        "AUTH_SCHEMES",
        "COMMAND_SECRET_OPTIONS",
        "CRYPT_HASH",  # REQ-316(ADR-0220 決定8)で、ハッシュの形を足した(読み込むモジュールは増やしていない)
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


# ---------------------------------------------------------------- 10. 名前の一覧と指紋

def test_name_lists_are_fixed():
    assert SECRET_HEADER_NAMES == ("Authorization", "Proxy-Authorization", "Cookie", "Set-Cookie")
    assert AUTH_SCHEMES == ("Bearer", "Basic", "Token", "Digest", "Negotiate", "NTLM", "ApiKey")
    assert set(COMMAND_SECRET_OPTIONS) == {
        ("curl", "-u", "after-colon", True),
        ("curl", "--user", "after-colon", False),
        # REQ-316(ADR-0220 決定3)で、`-U`・`-b`・`redis-cli -a` の続け書きを認めた(True)
        ("curl", "-U", "after-colon", True),
        ("curl", "--proxy-user", "after-colon", False),
        ("curl", "-b", "if-equals", True),
        ("curl", "--cookie", "if-equals", False),
        ("sshpass", "-p", "all", True),
        ("redis-cli", "-a", "all", True),
        ("redis-cli", "--pass", "all", False),
    }
    validate_midline_names()


def test_validate_midline_names_rejects_bad_lists():
    with pytest.raises(ValueError):
        validate_midline_names(header_names=("Authorization", "authorization"))
    with pytest.raises(ValueError):
        validate_midline_names(header_names=("Bad Name",))
    with pytest.raises(ValueError):
        validate_midline_names(schemes=("Bearer", "bearer"))
    with pytest.raises(ValueError):
        validate_midline_names(options=(("curl", "u", "all", False),))
    with pytest.raises(ValueError):
        validate_midline_names(options=(("curl", "-u", "everything", False),))
    with pytest.raises(ValueError):
        validate_midline_names(options=(("curl", "--user", "all", True),))
    with pytest.raises(ValueError):
        validate_midline_names(options=(("curl", "-u", "all", True), ("curl", "-u", "all", False)))
    with pytest.raises(ValueError):
        validate_midline_names(options=(("/usr/bin/curl", "-u", "all", True),))


def test_fingerprint_changes_and_log_line_rules_is_v2():
    fp = masking_fingerprint()
    assert fp.digest != REQ306_FINGERPRINT
    assert fp.count == len(MASK_PATTERNS) == 175  # REQ-375 で MSK-173〜175(sshd の pass)を追加
    # REQ-316(ADR-0220)で決まりを広げたため v3 に上げた(この版は v2 の固定だったが、今の版に合わせた)
    assert LOG_LINE_RULES == "log-line-v5"  # REQ-375(ADR-0247)で v5 に上げたため直した


def test_fingerprint_follows_each_of_the_three_lists(monkeypatch):
    before = masking_fingerprint().digest
    changed = []
    monkeypatch.setattr(mask_patterns, "SECRET_HEADER_NAMES", (*SECRET_HEADER_NAMES, "X-Extra"))
    changed.append(masking_fingerprint().digest)
    monkeypatch.undo()
    monkeypatch.setattr(mask_patterns, "AUTH_SCHEMES", (*AUTH_SCHEMES, "Extra"))
    changed.append(masking_fingerprint().digest)
    monkeypatch.undo()
    monkeypatch.setattr(mask_patterns, "COMMAND_SECRET_OPTIONS", (*COMMAND_SECRET_OPTIONS, ("curl", "--extra", "all", False)))
    changed.append(masking_fingerprint().digest)
    monkeypatch.undo()
    monkeypatch.setattr(mask_patterns, "LOG_LINE_RULES", "log-line-v6")  # 今の版(v5)とは違う値
    changed.append(masking_fingerprint().digest)
    monkeypatch.undo()
    assert all(digest != before for digest in changed)
    assert len(set(changed)) == len(changed)
    assert masking_fingerprint().digest == before


def test_generated_document_has_the_new_fingerprint():
    doc = (Path(__file__).resolve().parent.parent / "docs" / "notes" / "masking-patterns.md").read_text(encoding="utf-8")
    assert masking_fingerprint().digest in doc
    assert REQ306_FINGERPRINT not in doc
