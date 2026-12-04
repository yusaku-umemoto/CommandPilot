"""REQ-316 / ADR-0220: 残る伏せる穴を塞ぐ。

- 行のどこにあってもパスワードのハッシュ(`$6$<salt>$<hash>` など)を伏せる(A)
- `sh -c "curl …"` のように、引用符などで始まるコマンドの語も見分ける(B)
- `curl -U<値>`・`curl -b<名前>=<値>`・`redis-cli -a<値>` の続け書きも伏せる(C)
- ヘッダーの、エスケープした引用符(D)・タプルの形(E)・引用符の無い値の方式の語(F)も伏せる
- 値の終わりがはっきりしない形は行ごと送らない。今「送らない」と pass の行は今のまま

値はすべて架空(`EXAMPLEONLY…`・`$6$EXAMPLEsalt$EXAMPLEONLYhash`)。アドレスは 192.0.2.0/24 だけ。失敗の文には値を出さない
(値が残ったかどうかは `assert` の外で真偽にしてから確かめる)。窓は開かない。AI は呼ばない。
"""

import ast
from pathlib import Path

import pytest

from driftpilot.llm_analyzer import mask_patterns
from driftpilot.llm_analyzer.mask_patterns import (
    AUTH_SCHEMES,
    COMMAND_SECRET_OPTIONS,
    CRYPT_HASH,
    CRYPT_HASH_SCHEMES,
    LOG_LINE_RULES,
    MASK_PATTERNS,
    SECRET_HEADER_NAMES,
    masking_fingerprint,
    validate_crypt_hash,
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
REQ315_FINGERPRINT = "61097cacee271ff0"

H6 = "$6$EXAMPLEsalt$EXAMPLEONLYhash"
HAPR = "$apr1$EXAMPLEsa$EXAMPLEONLYhash"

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


# ---------------------------------------------------------------- 1. ADR-0220 の Context の A〜F

CONTEXT_CASES = [
    # (行, 値, 残るはずの部分)
    # A. 知らない頭の付いたパスワードのハッシュ
    (f"1. admin:{H6}:19000:0:99999:7:::", (V, "EXAMPLEONLYhash", "EXAMPLEsalt"), ("1. admin:", ":19000:0:99999:7:::")),
    (f"  12  admin:{H6}:19000:0:99999:7:::", ("EXAMPLEONLYhash", "EXAMPLEsalt"), ("  12  admin:", ":19000:0:99999:7:::")),
    (f"user admin hash {H6}", ("EXAMPLEONLYhash", "EXAMPLEsalt"), ("user admin hash ",)),
    (f"htpasswd: admin:{HAPR}", ("EXAMPLEONLYhash", "EXAMPLEsa"), ("htpasswd: admin:",)),
    # B. 引用符の中のコマンド
    (
        f'sh -c "curl -u admin:{V} https://192.0.2.5/"',
        (V,),
        ('sh -c "curl -u admin:', ' https://192.0.2.5/"'),
    ),
    # C. 短い引数の続け書き
    (f"curl -Uproxy:{V} https://192.0.2.5/", (V,), ("curl -Uproxy:", " https://192.0.2.5/")),
    (f"curl -bsession={V} https://192.0.2.5/", (V,), ("curl -b", " https://192.0.2.5/")),
    (f"redis-cli -a{V} ping", (V,), ("redis-cli -a", " ping")),
    # D. JSON の中のエスケープした名前
    (f'{{\\"Authorization\\": \\"Bearer {V}\\"}}', (V,), ('{\\"Authorization\\": \\"Bearer ', '\\"}')),
    # E. タプルの形
    (f"headers=[('Authorization', 'Bearer {V}')]", (V,), ("headers=[('Authorization', 'Bearer ", "')]")),
    (f'["X-API-Key", "{V}"]', (V,), ('["X-API-Key", "', '"]')),
    # F. 引用符で囲んだ名前の後ろの、引用符の無い値
    (f'{{"Authorization": Bearer {V}}}', (V,), ('{"Authorization": Bearer ', "}")),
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


@pytest.mark.parametrize(("line", "values", "kept"), CONTEXT_CASES)
def test_context_forms_were_not_hidden_before(line, values, kept):
    # 表の判定(行の途中の段より前)だけでは、これらの形はまだ送る側にある(「そのまま送る」か、表で伏せた行に値が残る)。
    # REQ-315 のコードそのものとの比較ではなく、新しい段が必要なことの確認
    before = base(line)
    text = before.text or ""
    still_there = before.decision == "plain" and any(value in text for value in values)
    assert before.decision in {"plain", "mask"}
    assert still_there or before.decision == "mask"


EXACT_CASES = [
    (f"1. admin:{H6}:19000:0:99999:7:::", "1. admin:<secret:1>:19000:0:99999:7:::"),
    (f'sh -c "curl -u admin:{V} https://192.0.2.5/"', 'sh -c "curl -u admin:<secret:1> https://192.0.2.5/"'),
    (f"curl -Uproxy:{V} https://192.0.2.5/", "curl -Uproxy:<secret:1> https://192.0.2.5/"),
    (f"curl -bsession={V} https://192.0.2.5/", "curl -b<secret:1> https://192.0.2.5/"),
    (f"redis-cli -a{V} ping", "redis-cli -a<secret:1> ping"),
    (f'{{\\"Authorization\\": \\"Bearer {V}\\"}}', '{\\"Authorization\\": \\"Bearer <secret:1>\\"}'),
    (f"headers=[('Authorization', 'Bearer {V}')]", "headers=[('Authorization', 'Bearer <secret:1>')]"),
    (f'["X-API-Key", "{V}"]', '["X-API-Key", "<secret:1>"]'),
    (f'{{"Authorization": Bearer {V}}}', '{"Authorization": Bearer <secret:1>}'),
]


@pytest.mark.parametrize(("line", "expected"), EXACT_CASES)
def test_request_examples_are_sent_as_written_in_the_request(line, expected):
    result = judge(line)
    same = result.text == expected
    assert result.decision == "mask"
    assert same
    assert not leaked(result, V, "EXAMPLEONLYhash")


def test_same_value_gets_the_same_symbol_and_other_values_differ():
    masker = Masker()
    result = masker.judge(f"x {H6} y {H6} z $6$EXAMPLEsalt$EXAMPLEONLYother")
    same = result.text == "x <secret:1> y <secret:1> z <secret:2>"
    assert result.decision == "mask"
    assert same
    assert len(masker.symbols) == 2


# ---------------------------------------------------------------- 2. ハッシュ(決定 1)

HASHES = [
    "$1$EXAMPLEsa$EXAMPLEONLYhash",
    "$2y$10$EXAMPLEsaltEXAMPLEONLYhashvalue",
    "$2a$10$EXAMPLEsaltEXAMPLEONLYhashvalue",
    "$2b$10$EXAMPLEsaltEXAMPLEONLYhashvalue",
    "$2x$10$EXAMPLEsaltEXAMPLEONLYhashvalue",
    "$3$EXAMPLEsalt$EXAMPLEONLYhash",
    "$5$EXAMPLEsalt$EXAMPLEONLYhash",
    "$6$EXAMPLEsalt$EXAMPLEONLYhash",
    "$7$EXAMPLEsalt$EXAMPLEONLYhash",
    "$y$j9T$EXAMPLEsalt$EXAMPLEONLYhash",
    "$gy$j9T$EXAMPLEsalt$EXAMPLEONLYhash",
    "$apr1$EXAMPLEsa$EXAMPLEONLYhash",
    "$sha1$40000$EXAMPLEsalt$EXAMPLEONLYhash",
    "$argon2i$v=19$m=65536,t=3,p=4$EXAMPLEsalt$EXAMPLEONLYhash",
    "$argon2d$v=19$m=65536,t=3,p=4$EXAMPLEsalt$EXAMPLEONLYhash",
    "$argon2id$v=19$m=65536,t=3,p=4$EXAMPLEsalt$EXAMPLEONLYhash",
    "$scrypt$ln=16,r=8,p=1$EXAMPLEsalt$EXAMPLEONLYhash",
    "$pbkdf2$29000$EXAMPLEsalt$EXAMPLEONLYhash",
    "$pbkdf2-sha1$29000$EXAMPLEsalt$EXAMPLEONLYhash",
    "$pbkdf2-sha256$29000$EXAMPLEsalt$EXAMPLEONLYhash",
    "$pbkdf2-sha512$29000$EXAMPLEsalt$EXAMPLEONLYhash",
]


@pytest.mark.parametrize("hashed", HASHES)
def test_every_scheme_is_hidden_as_one_symbol_up_to_the_last_part(hashed):
    result = judge(f"user admin hash {hashed} end")
    same = result.text == "user admin hash <secret:1> end"
    assert result.decision == "mask"
    assert same
    assert not leaked(result, "EXAMPLEONLYhash", "EXAMPLEsalt", "EXAMPLEsa$")


@pytest.mark.parametrize(
    "line",
    [
        "user admin hash $9$EXAMPLEsalt$EXAMPLEONLYhash end",  # `$9$` は値の形の入口(ADR-0199 決定3)で、今も送らない
        "user admin hash $md5$EXAMPLEsalt$EXAMPLEONLYhash end",  # `md5` は秘密語で、表に無い行は今も送らない
        "user admin hash $md5$EXAMPLEsalt$EXAMPLEONLYhash",
    ],
)
def test_hashes_on_lines_that_were_already_unsent_stay_unsent(line):
    result = judge(line)
    before = base(line)
    same = result == before
    assert before.decision == "unsent"
    assert same
    assert not leaked(result, "EXAMPLEONLYhash", "EXAMPLEsalt")


@pytest.mark.parametrize("before", [" ", ":", '"', "'", "=", "(", "[", ","])
def test_hash_is_hidden_after_each_allowed_character(before):
    result = judge(f"cfg item{before}{H6} tail")
    same = result.text == f"cfg item{before}<secret:1> tail"
    assert result.decision == "mask"
    assert same


def test_hash_at_the_start_of_the_line_is_hidden():
    result = judge(f"{H6} tail")
    same = result.text == "<secret:1> tail"
    assert result.decision == "mask"
    assert same


def test_hash_after_a_syslog_head_is_hidden_and_the_head_is_kept():
    result = judge(f"{SYSLOG}user admin hash {H6}")
    same = result.text == f"{SYSLOG}user admin hash <secret:1>"
    assert result.decision == "mask"
    assert same


def test_hash_after_a_masked_table_row_is_hidden_with_the_next_number():
    masker = Masker()
    result = masker.judge(f"mysql -uroot -p{V} -h 192.0.2.10 note {H6}")
    same = result.text == "mysql -uroot -p<secret:1> -h 192.0.2.10 note <secret:2>"
    assert result.decision == "mask"
    assert result.pattern_id == base(f"mysql -uroot -p{V}").pattern_id
    assert same
    assert len(masker.symbols) == 2


def test_hash_in_a_key_value_is_one_symbol():
    result = judge(f"web01 password={H6} end")
    same = result.text == "web01 password=<secret:1> end"
    assert result.decision in {"mask", "unsent"}
    if result.decision == "mask":
        assert same
    assert not leaked(result, "EXAMPLEONLYhash")


def test_multiline_value_with_a_hash_line_is_unsent_as_a_whole():
    result = judge(f"banner start\nuser admin hash {H6}\nend")
    text_none = result.text is None
    same = result.shape == "[top] $6$…"
    assert result.decision == "unsent"
    assert text_none
    assert same
    assert not leaked(result, "EXAMPLEONLYhash", "EXAMPLEsalt")


@pytest.mark.parametrize(
    "line",
    [
        "x $1$2",
        "echo $HOME",
        "cost $5 per item",
        "price: $6.00",
        "a$6$EXAMPLEsalt$EXAMPLEONLYhash",
        "x $6$EXAMPLEsalt$short",
        "x $1$x$abcdefgh$ab",
        "x $0$EXAMPLEsalt$EXAMPLEONLYhash",  # `$0$` は方式の一覧に無い
        "x $6EXAMPLEsalt$EXAMPLEONLYhash",
    ],
)
def test_forms_that_are_not_hashes_are_sent_as_they_were(line):
    result = judge(line)
    same = result.text == line
    assert result.decision == "plain"
    assert same


def test_dollar_one_dollar_two_alone_is_sent_as_it_was():
    result = judge("$1$2")
    same = result.text == "$1$2"
    assert result.decision == "plain"
    assert same


# ---------------------------------------------------------------- 3. コマンドの引数(決定 2・3)

WRAPPED_CASES = [
    (f'sh -c "curl -u admin:{V} https://192.0.2.5/"', 'sh -c "curl -u admin:<secret:1> https://192.0.2.5/"'),
    (f"bash -c 'curl -u admin:{V} https://192.0.2.5/'", "bash -c 'curl -u admin:<secret:1> https://192.0.2.5/'"),
    (f"(curl -u admin:{V} https://192.0.2.5/)", "(curl -u admin:<secret:1> https://192.0.2.5/)"),
    (f"`curl -u admin:{V} https://192.0.2.5/`", "`curl -u admin:<secret:1> https://192.0.2.5/`"),
    (f"$(curl -u admin:{V} https://192.0.2.5/)", "$(curl -u admin:<secret:1> https://192.0.2.5/)"),
    (f'sh -c "/usr/bin/curl -u admin:{V} https://192.0.2.5/"', 'sh -c "/usr/bin/curl -u admin:<secret:1> https://192.0.2.5/"'),
    (f'x "$(curl -u admin:{V} https://192.0.2.5/)"', 'x "$(curl -u admin:<secret:1> https://192.0.2.5/)"'),
    (f'sh -c "sshpass -p {V} ssh admin@192.0.2.5"', 'sh -c "sshpass -p <secret:1> ssh admin@192.0.2.5"'),
    (f"bash -c 'sshpass -p {V} ssh admin@192.0.2.5'", "bash -c 'sshpass -p <secret:1> ssh admin@192.0.2.5'"),
    (f'sh -c "redis-cli -a {V} -h 192.0.2.7 ping"', 'sh -c "redis-cli -a <secret:1> -h 192.0.2.7 ping"'),
    (f"(redis-cli -a {V} -h 192.0.2.7 ping)", "(redis-cli -a <secret:1> -h 192.0.2.7 ping)"),
]


@pytest.mark.parametrize(("line", "expected"), WRAPPED_CASES)
def test_commands_inside_quotes_and_brackets_are_hidden(line, expected):
    result = judge(line)
    same = result.text == expected
    assert result.decision == "mask"
    assert same
    assert not leaked(result, V)


def test_value_with_a_closing_quote_stuck_to_it_is_unsent():
    # 判断の記録(2026-11-16): 値の後ろに閉じの引用符がくっつく形は、はっきりしない形として行ごと送らない
    result = judge(f'sh -c "curl -u admin:{V}"')
    text_none = result.text is None
    same = result.shape == "[top] -u …"
    assert result.decision == "unsent"
    assert text_none
    assert same
    assert not leaked(result, V)


def test_command_word_must_come_before_the_option():
    # コマンドの語が無ければ当てない
    result = judge(f'sh -c "tool -u admin:{V}"')
    same = result.text == f'sh -c "tool -u admin:{V}"'
    assert result.decision == "plain"
    assert same


# ---------------------------------------------------------------- 4. 続け書き(決定 3)

ATTACHED_CASES = [
    (f"curl -Uproxy:{V} https://192.0.2.5/", "curl -Uproxy:<secret:1> https://192.0.2.5/"),
    (f"curl -bsession={V} https://192.0.2.5/", "curl -b<secret:1> https://192.0.2.5/"),
    (f"redis-cli -a{V} ping", "redis-cli -a<secret:1> ping"),
    (f"sh -c \"curl -Uproxy:{V} https://192.0.2.5/\"", 'sh -c "curl -Uproxy:<secret:1> https://192.0.2.5/"'),
]


@pytest.mark.parametrize(("line", "expected"), ATTACHED_CASES)
def test_attached_values_are_hidden(line, expected):
    result = judge(line)
    same = result.text == expected
    assert result.decision == "mask"
    assert same
    assert not leaked(result, V)


@pytest.mark.parametrize(
    "line",
    [
        "curl -bcookies.txt https://192.0.2.5/",
        "curl -Uproxy https://192.0.2.5/",
        f"tool -a{V} ping",
    ],
)
def test_attached_forms_without_a_value_do_nothing(line):
    result = judge(line)
    same = result.text == line
    assert result.decision == "plain"
    assert same


def test_attached_options_are_allowed_in_the_list():
    attached = {(command, option) for command, option, _, allowed in COMMAND_SECRET_OPTIONS if allowed}
    assert {("curl", "-U"), ("curl", "-b"), ("redis-cli", "-a"), ("curl", "-u"), ("sshpass", "-p")} == attached


# ---------------------------------------------------------------- 5. ヘッダー(決定 4〜6)

HEADER_CASES = [
    (f'{{\\"Authorization\\": \\"Bearer {V}\\"}}', '{\\"Authorization\\": \\"Bearer <secret:1>\\"}'),
    (f'{{\\"X-API-Key\\":\\"{V}\\"}}', '{\\"X-API-Key\\":\\"<secret:1>\\"}'),
    (f"{{\\'Authorization\\': \\'Bearer {V}\\'}}", "{\\'Authorization\\': \\'Bearer <secret:1>\\'}"),
    (f"headers=[('Authorization', 'Bearer {V}')]", "headers=[('Authorization', 'Bearer <secret:1>')]"),
    (f'["X-API-Key", "{V}"]', '["X-API-Key", "<secret:1>"]'),
    (f"[('Authorization','Bearer {V}')]", "[('Authorization','Bearer <secret:1>')]"),
    (f'(\\"Cookie\\", \\"{V}\\")', '(\\"Cookie\\", \\"<secret:1>\\")'),
    (f'{{"Authorization": Bearer {V}}}', '{"Authorization": Bearer <secret:1>}'),
    (f"{{'Proxy-Authorization': Basic {V}, 'a': 1}}", "{'Proxy-Authorization': Basic <secret:1>, 'a': 1}"),
    (f"{{'Authorization': Bearer {V}, 'a': 1}}", "{'Authorization': Bearer <secret:1>, 'a': 1}"),
    (f'{{\\"Authorization\\": Bearer {V}}}', '{\\"Authorization\\": Bearer <secret:1>}'),
    (f'{{"Authorization": {V}}}', '{"Authorization": <secret:1>}'),
]


@pytest.mark.parametrize(("line", "expected"), HEADER_CASES)
def test_escaped_tuple_and_unquoted_headers_are_hidden(line, expected):
    result = judge(line)
    same = result.text == expected
    assert result.decision == "mask"
    assert same
    assert not leaked(result, V)


@pytest.mark.parametrize(
    "line",
    [
        f"[('Authorization', 'Bearer {V}",
        f'{{\\"Authorization\\": \\"Bearer {V}',
        f'["X-API-Key", "{V}',
        f"x = ('Cookie', 'a={V}",
    ],
)
def test_unclosed_header_values_are_unsent_as_a_whole(line):
    result = judge(line)
    text_none = result.text is None
    name = result.shape or ""
    shown = name.endswith(": …") and name.startswith("[top] ")
    assert result.decision == "unsent"
    assert text_none
    assert shown
    assert not leaked(result, V)


def test_unclosed_header_records_only_the_name():
    result = judge(f"[('Authorization', 'Bearer {V}")
    same = result.shape == "[top] Authorization: …"
    assert same


def test_escaped_name_without_closing_quote_stays_unsent():
    # 判断の記録(2026-11-16): 名前の前だけがエスケープした引用符で、名前の後ろに閉じる引用符が無い形には、§5 を当てず、今のまま送らない
    result = judge(f'msg=\\"Authorization: Bearer {V}\\"')
    text_none = result.text is None
    same = result.shape == "[top] Authorization: …"
    assert result.decision == "unsent"
    assert text_none
    assert same
    assert not leaked(result, V)


@pytest.mark.parametrize(
    "line",
    [
        f'{{\\"Content-Type\\": \\"{V}\\"}}',
        f"[('Content-Type', '{V}')]",
        f'["name", "{V}"]',
        '{"Authorization": Bearer <secret:1>}',
        "[('Authorization', '<secret:1>')]",
    ],
)
def test_other_names_and_symbol_only_values_are_left_alone(line):
    result = judge(line)
    same = result.text == line
    assert result.decision == "plain"
    assert same


def test_scheme_word_is_kept_and_header_name_is_kept():
    result = judge(f"headers=[('Authorization', 'Bearer {V}')]")
    text = result.text or ""
    has_name = "Authorization" in text
    kept_scheme = "Bearer <secret:1>" in text
    assert result.decision == "mask"
    assert has_name
    assert kept_scheme
    assert not leaked(result, V)


def test_header_inside_a_multiline_value_is_unsent_as_a_whole():
    result = judge(f"banner start\nheaders=[('Authorization', 'Bearer {V}')]\nend")
    text_none = result.text is None
    same = result.shape == "[top] Authorization: …"
    assert result.decision == "unsent"
    assert text_none
    assert same
    assert not leaked(result, V)


# ---------------------------------------------------------------- 6. 今「送らない」の行と pass の行は今のまま

# REQ-315 のテストにある、行の途中の段で送らないになる入力(今も同じ記録の形で送らない)
UNSENT_LINES = [
    (f"password={V} Authorization: Bearer {V2}", None),
    (f"{SYSLOG}password={V} --token {V2}", None),
    (f"Key: {V} X-API-Key: {V2}", None),
    (f"snmpv3 usm user 1 user1 group grp1 --token {V}", None),
    (f'curl -H "Authorization: Bearer {V}', "[top] Authorization: …"),
    (f'web01 api_key="{V}', "[top] api_key=…"),
    (f'web01 api_key="{V}"x', "[top] api_key=…"),
]
PASS_LINES = ["snmpv3 usm user 1 user1 group grp1"]


@pytest.mark.parametrize(("line", "shape"), UNSENT_LINES)
def test_unsent_lines_are_judged_as_before(line, shape):
    now = judge(line)
    before = base(line)
    text_none = now.text is None
    assert now.decision == "unsent"
    assert text_none
    assert not leaked(now, V, V2)
    if before.decision == "unsent":
        same = now == before
        assert same
    if shape is not None:
        same_shape = now.shape == shape
        assert same_shape


@pytest.mark.parametrize("line", PASS_LINES)
def test_pass_lines_are_judged_as_before(line):
    before = base(line)
    assert before.decision == "pass"
    same = judge(line) == before
    assert same


def test_table_unsent_and_pass_results_are_unchanged_for_hash_lines():
    # 表の判定で送らない・pass になる行に、ハッシュや新しい形を足しても、最後の判定は表の判定のまま
    masker = Masker()
    changed = []
    for pattern in MASK_PATTERNS:
        text = pattern.example.replace("<値>", V)
        ancestors = () if pattern.scope in ("*", "top") else (pattern.scope,)
        for suffix in ("", f" {H6}", f' sh -c "curl -u admin:{V}"'):
            line = text + suffix
            before = Masker()._judge_base(line, ancestors, SymbolTable())
            if before.decision not in ("unsent", "pass"):
                continue
            if masker.judge_alone(line, ancestors) != before:
                changed.append(pattern.id)
    assert changed == []


# ---------------------------------------------------------------- 7. ネットワークの config の判定が変わらない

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
        "enable secret 5 $1$EXAMPLEsa$EXAMPLEONLYhash",
        "username admin secret 5 $1$EXAMPLEsa$EXAMPLEONLYhash",
    ]
    changed = [
        number
        for number, line in enumerate(lines)
        if Masker().judge_alone(line) != Masker()._judge_base(line, (), SymbolTable())
    ]
    assert changed == []


# ---------------------------------------------------------------- 8. import と指紋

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


def test_masking_imports_only_gain_the_hash_pattern_name():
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
    # REQ-317(ADR-0221)で版を v4 に上げたため、版の確認を v4 に直した
    fp = masking_fingerprint()
    assert fp.digest != REQ315_FINGERPRINT
    assert fp.count == len(MASK_PATTERNS) == 175  # REQ-375 で MSK-173〜175(sshd の pass)を追加
    assert LOG_LINE_RULES == "log-line-v5"


def test_fingerprint_follows_the_scheme_list_the_hash_form_and_the_rules_version(monkeypatch):
    before = masking_fingerprint().digest
    changed = []
    monkeypatch.setattr(mask_patterns, "CRYPT_HASH_SCHEMES", (*CRYPT_HASH_SCHEMES, "extra"))
    changed.append(masking_fingerprint().digest)
    monkeypatch.undo()
    monkeypatch.setattr(mask_patterns, "CRYPT_HASH", CRYPT_HASH + "|x")
    changed.append(masking_fingerprint().digest)
    monkeypatch.undo()
    monkeypatch.setattr(mask_patterns, "LOG_LINE_RULES", "log-line-v6")  # 今の版(v5)とは違う値
    changed.append(masking_fingerprint().digest)
    monkeypatch.undo()
    monkeypatch.setattr(
        mask_patterns, "COMMAND_SECRET_OPTIONS", tuple((c, o, m, False) for c, o, m, _ in COMMAND_SECRET_OPTIONS)
    )
    changed.append(masking_fingerprint().digest)
    monkeypatch.undo()
    assert all(digest != before for digest in changed)
    assert len(set(changed)) == len(changed)
    assert masking_fingerprint().digest == before


def test_name_lists_are_fixed():
    assert SECRET_HEADER_NAMES == ("Authorization", "Proxy-Authorization", "Cookie", "Set-Cookie")
    assert AUTH_SCHEMES == ("Bearer", "Basic", "Token", "Digest", "Negotiate", "NTLM", "ApiKey")
    assert set(COMMAND_SECRET_OPTIONS) == {
        ("curl", "-u", "after-colon", True),
        ("curl", "--user", "after-colon", False),
        ("curl", "-U", "after-colon", True),
        ("curl", "--proxy-user", "after-colon", False),
        ("curl", "-b", "if-equals", True),
        ("curl", "--cookie", "if-equals", False),
        ("sshpass", "-p", "all", True),
        ("redis-cli", "-a", "all", True),
        ("redis-cli", "--pass", "all", False),
    }
    assert set(CRYPT_HASH_SCHEMES) == {
        "[1-9]",
        "2a",
        "2b",
        "2x",
        "2y",
        "y",
        "gy",
        "apr1",
        "md5",
        "sha1",
        "argon2i",
        "argon2d",
        "argon2id",
        "scrypt",
        "pbkdf2",
        "pbkdf2-sha1",
        "pbkdf2-sha256",
        "pbkdf2-sha512",
    }
    validate_midline_names()
    validate_crypt_hash()


def test_validate_crypt_hash_rejects_bad_lists_and_forms():
    with pytest.raises(ValueError):
        validate_crypt_hash(schemes=("6", "6"))
    with pytest.raises(ValueError):
        validate_crypt_hash(schemes=("a b",))
    with pytest.raises(ValueError):
        validate_crypt_hash(schemes=("",))
    with pytest.raises(ValueError):
        validate_crypt_hash(regex="(")
    with pytest.raises(ValueError):
        validate_crypt_hash(regex="x*")  # 空の文字列に当たる
    with pytest.raises(ValueError):
        validate_crypt_hash(regex="zzz")  # 例のハッシュに当たらない
    with pytest.raises(ValueError):
        validate_crypt_hash(regex=r"\$\d\$\S*")  # 短い形にも当たる
    with pytest.raises(ValueError):
        validate_crypt_hash(schemes=("7",))  # 例のハッシュ($6$)に当たらない


def test_generated_document_has_the_new_fingerprint():
    doc = (Path(__file__).resolve().parent.parent / "docs" / "notes" / "masking-patterns.md").read_text(encoding="utf-8")
    assert masking_fingerprint().digest in doc
    assert REQ315_FINGERPRINT not in doc
