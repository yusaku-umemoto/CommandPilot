"""REQ-306 / ADR-0215: ログの行の頭(時刻・ホスト名・プロセス名・`+ `・プロンプト)の後ろにある秘密の形も伏せる。

今の判定で「そのまま送る」になった行だけ、頭を外して判定し直す。行の途中の `<名前>=<値>` の秘密の値も伏せる。
値の終わりがはっきりしない形は、行ごと(改行を含む値なら値ごと)送らない。
値はすべて架空(`EXAMPLEONLY…`)。ホスト名は web01 など、アドレスは 192.0.2.0/24 だけ。失敗の文には値を出さない
(値が残ったかどうかは `assert` の外で真偽にしてから確かめる)。窓は開かない。AI は呼ばない。
"""

import ast
from pathlib import Path

import pytest

from driftpilot.llm_analyzer import mask_patterns
from driftpilot.llm_analyzer.mask_patterns import (
    LOG_LINE_RULES,
    LOG_PREFIXES,
    MASK_PATTERNS,
    masking_fingerprint,
    validate_log_prefixes,
)
from driftpilot.llm_analyzer.masking import (
    _KV_SECRET_PARTS,
    LineJudgement,
    Masker,
    SymbolTable,
    ancestors_by_indent,
)

V = "EXAMPLEONLYvalue1"
V2 = "EXAMPLEONLYvalue2"
OLD_FINGERPRINT = "d372b3d93024a09a"

SRC = Path(__file__).resolve().parent.parent / "src" / "driftpilot" / "llm_analyzer"
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def judge(line: str, ancestors: tuple[str, ...] = ()) -> LineJudgement:
    return Masker().judge(line, ancestors)


def base(line: str, ancestors: tuple[str, ...] = ()) -> LineJudgement:
    """ログの行の段より前の、今までの判定。"""
    return Masker()._judge_base(line, ancestors, SymbolTable())


def leaked(result: LineJudgement, *values: str) -> bool:
    """送る文・記録の形・ID のどこかに値が残ったか(失敗の文に値を出さないため、真偽だけを返す)。"""
    return any(value in repr(result) for value in values)


# ---------------------------------------------------------------- 1. 相談の4つの形

CONSULT_CASES = [
    (f"Nov 15 10:00:01 web01 app[123]: Authorization: Bearer {V}", "Nov 15 10:00:01 web01 app[123]: "),
    (f"Nov  5 10:00:01 web01 app[123]: Authorization: Bearer {V}", "Nov  5 10:00:01 web01 app[123]: "),
    (f"2026-11-15T10:00:01 web01 docker[9]: DB_PASSWORD={V}", "2026-11-15T10:00:01 web01 docker[9]: "),
    (f"+ mysql -uroot -p{V}", "+ "),
    (f"++ mysql -uroot -p{V}", "++ "),
    (f"$ export API_KEY={V}", "$ "),
]


@pytest.mark.parametrize(("line", "head"), CONSULT_CASES)
def test_consultation_forms_are_masked_and_head_is_kept(line, head):
    assert base(line).decision == "plain"  # 今は「そのまま送る」だった形
    result = judge(line)
    kept = result.text is not None and result.text.startswith(head)
    symbol = result.text is not None and "<secret:1>" in result.text
    assert result.decision == "mask"
    assert kept
    assert symbol
    assert not leaked(result, V)


def test_indented_log_line_keeps_indent_and_head():
    line = f"    Nov 15 10:00:01 web01 app[123]: Authorization: Bearer {V}"
    result = judge(line)
    kept = result.text is not None and result.text.startswith("    Nov 15 10:00:01 web01 app[123]: ")
    assert result.decision == "mask"
    assert kept
    assert not leaked(result, V)


# ---------------------------------------------------------------- 2. ADR-0208 の4つの形(syslog の頭の後ろ)

SYSLOG = "Nov 15 10:00:01 web01 app[123]: "
ADR0208_CASES = [
    f"{SYSLOG}root:$6$EXAMPLEONLYsalt${V}:19000:0:99999:7:::",
    f"{SYSLOG}Authorization: Bearer {V}",
    f"{SYSLOG}DB_PASSWORD={V}",
    f"{SYSLOG}export API_KEY={V}",
    f"{SYSLOG}mysql -uroot -p{V}",
    f"{SYSLOG}mysql -uroot -h 192.0.2.10 --password={V}",
    f"{SYSLOG}--password={V}",
]


@pytest.mark.parametrize("line", ADR0208_CASES)
def test_adr0208_forms_behind_syslog_head_are_masked(line):
    result = judge(line)
    kept = result.text is not None and result.text.startswith(SYSLOG)
    assert result.decision == "mask"
    assert kept
    assert not leaked(result, V)


# ---------------------------------------------------------------- 3. 頭の形の一覧

HEADS = {
    "nginx": "2026/11/15 10:00:01 [error] 12#12: *3 ",
    "nginx-no-conn": "2026/11/15 10:00:01 [error] 12#12: ",
    "apache": "[Sun Nov 15 10:00:01.123456 2026] [core:error] [pid 1234] [client 192.0.2.1:5000] ",
    "apache-no-fraction": "[Sun Nov  5 10:00:01 2026] [core:error] [pid 1234] ",
    "docker-compose": "web01  | ",
    "docker-compose-with-time": "web-1 | 2026-11-15T10:00:01Z ",
    "kubectl": "2026-11-15T10:00:01.123456789Z stdout F ",
    "container-partial": "2026-11-15T10:00:01Z stderr P ",
    "rfc5424": "<34>1 2026-11-15T10:00:01Z web01 app 123 ID47 - ",
    "rfc5424-structured": '<165>1 2026-11-15T10:00:01.003+09:00 web01 app 123 ID47 [exampleSDID@32473 iut="3"][meta a="b"] ',
    "journalctl-short-iso": "2026-11-15T10:00:01+0900 web01 app[123]: ",
    "journalctl-short-iso-colon": "2026-11-15T10:00:01+09:00 web01 app[123]: ",
    "journalctl-short-precise": "Nov 15 10:00:01.123456 web01 app[123]: ",
    "syslog-no-pid": "Nov 15 10:00:01 web01 app: ",
    "iso-space": "2026-11-15 10:00:01,123 web01 app[1]: ",
    "bracket-time": "[2026-11-15 10:00:01,123] ",
    "bracket-time-level": "[2026-11-15 10:00:01,123] ERROR ",
    "iso-level": "2026-11-15T10:00:01Z ERROR ",
    "iso-level-colon": "2026-11-15T10:00:01Z warning: ",
    "syslog-host-level": "Nov 15 10:00:01 web01 app[1]: ERROR ",
    "iso-level-critical": "2026-11-15 10:00:01 CRITICAL ",
    "process-only": "app[123]: ",
    "prompt-user": "user@web01:~/work$ ",
    "prompt-root": "root@web01:/etc# ",
    "prompt-bracket": "[user@web01 work]$ ",
    "prompt-greater": "> ",
    "prompt-hash": "# ",
}


@pytest.mark.parametrize("name", sorted(HEADS))
def test_each_head_form_lets_authorization_be_masked(name):
    head = HEADS[name]
    line = f"{head}Authorization: Bearer {V}"
    assert base(line).decision == "plain"
    result = judge(line)
    kept = result.text is not None and result.text.startswith(head)
    assert result.decision == "mask"
    assert kept
    assert not leaked(result, V)


def test_repeated_same_form_is_removed():
    line = f"+++ $ Nov 15 10:00:01 Nov 15 10:00:02 web01 app[1]: Authorization: Bearer {V}"
    result = judge(line)
    assert result.decision == "mask"
    assert not leaked(result, V)


def test_level_word_without_time_is_not_a_head():
    # 時刻の後ろではないレベルの語は頭として外さない(外した残りの判定では伏せない)。
    # REQ-315(ADR-0219)で、行の途中の `Authorization:` を伏せるため、結果は伏せるになる(頭の語は元のまま残り、表の ID は付かない)
    line = f"ERROR Authorization: Bearer {V}"
    assert base(line).decision == "plain"
    result = judge(line)
    assert result.decision == "mask"
    same = result.text == "ERROR Authorization: Bearer <secret:1>"
    assert same
    assert result.pattern_id is None
    assert not leaked(result, V)


def test_apache_head_needs_time_shape_first():
    # 時刻の形で始まらない角かっこの並びは頭として外さない。REQ-315(ADR-0219)で行の途中の `Authorization:` は伏せるため、
    # 結果は伏せる(頭は元のまま残り、表の ID は付かない)
    line = f"[core:error] [pid 1234] Authorization: Bearer {V}"
    result = judge(line)
    assert result.decision == "mask"
    same = result.text == "[core:error] [pid 1234] Authorization: Bearer <secret:1>"
    assert same
    assert result.pattern_id is None
    assert not leaked(result, V)


def test_log_prefixes_table_is_valid_and_ordered():
    validate_log_prefixes()
    ids = [prefix_id for prefix_id, _, _ in LOG_PREFIXES]
    assert ids == [f"LP-{n:02d}" for n in range(1, 16)]
    kinds = {kind for _, _, kind in LOG_PREFIXES}
    assert kinds == {"time", "after_time", "any"}
    # レベルの語は、ホスト名とプロセス名より前
    assert ids.index("LP-05") < ids.index("LP-06")


def test_validate_log_prefixes_rejects_bad_tables():
    with pytest.raises(ValueError):
        validate_log_prefixes((("LP-1", r"x ", "any"),))
    with pytest.raises(ValueError):
        validate_log_prefixes((("LP-01", r"x ", "any"), ("LP-01", r"y ", "any")))
    with pytest.raises(ValueError):
        validate_log_prefixes((("LP-01", r"(x", "any"),))
    with pytest.raises(ValueError):
        validate_log_prefixes((("LP-01", r"x ", "sometimes"),))
    with pytest.raises(ValueError):
        validate_log_prefixes((("LP-01", r"x*", "any"),))


# ---------------------------------------------------------------- 4. logfmt の行の途中の key=value

LOGFMT_HEAD = 'time=2026-11-15T10:00:01Z level=info msg="login" '


def test_logfmt_api_key_value_is_masked_other_words_stay():
    line = f"{LOGFMT_HEAD}api_key={V} user=alice"
    assert base(line).decision == "plain"
    result = judge(line)
    expected = f'{LOGFMT_HEAD}api_key=<secret:1> user=alice'
    same = result.text == expected
    assert result.decision == "mask"
    assert same
    assert result.pattern_id is None
    assert not leaked(result, V)


def test_logfmt_quoted_value_with_spaces_is_masked_inside_quotes():
    line = f'{LOGFMT_HEAD}client_token="{V} two words" x=1'
    result = judge(line)
    expected = f'{LOGFMT_HEAD}client_token="<secret:1>" x=1'
    same = result.text == expected
    assert result.decision == "mask"
    assert same
    assert not leaked(result, V, "two words")


def test_logfmt_single_quoted_value_is_masked_inside_quotes():
    result = judge(f"x client_secret='{V} two words' y")
    same = result.text == "x client_secret='<secret:1>' y"
    assert result.decision == "mask"
    assert same
    assert not leaked(result, V, "two words")


def test_non_secret_names_are_not_masked():
    for line in ("level=info", "user=alice", "monkey_name=bob", "keyboard=us", "passport=ok", f"{LOGFMT_HEAD}user=alice"):
        assert judge(line).decision == "plain"


@pytest.mark.parametrize(
    "name",
    ["key", "KEY", "api_key", "api-key", "api.key", "auth_token", "DB_PASSWORD", "db_passwd", "x_pass", "x_pwd", "app_secret",
     "aws_credential", "aws.credentials", "X-Api-Key"],
)
def test_secret_name_parts_are_masked(name):
    # 名前が秘密語そのもの(`key`)は、今の判定で送らない側になる。どちらでも値は送る文に出ない
    result = judge(f"web01 {name}={V} end")
    assert result.decision in {"mask", "unsent"}
    assert not leaked(result, V)


def test_key_value_secret_parts_are_fixed():
    # 決まりを変えたら mask_patterns.LOG_LINE_RULES の版も上げる(上げ忘れに気づけるよう、両方を固定する)
    assert _KV_SECRET_PARTS == frozenset(
        {"key", "token", "password", "passwd", "pass", "pwd", "secret", "credential", "credentials"}
    )
    # REQ-315(ADR-0219)で v2 に、REQ-316(ADR-0220)でハッシュ・コマンドの語・ヘッダーの形を足したため v3 に上げた
    # REQ-317(ADR-0221)でコマンドの語・ハッシュの前の文字の決まりを広げたため v4 に上げた
    assert LOG_LINE_RULES == "log-line-v5"


def test_empty_values_are_sent_as_before():
    for line in ("web01 api_key=", 'web01 api_key=""', "web01 api_key=''", "web01 api_key= next"):
        assert judge(line).decision == "plain"


def test_key_value_must_start_at_a_word():
    # 語の頭ではない `=`(`--api_key=` や `a=b_key=…`)は見ない
    for line in (f"web01 a=b_key={V}", f"web01 x:api_key={V}"):
        assert judge(line).decision == "plain"


def test_multiple_secret_values_get_separate_symbols():
    result = judge(f"web01 api_key={V} auth_token={V2} again api_key={V}")
    same = result.text == "web01 api_key=<secret:1> auth_token=<secret:2> again api_key=<secret:1>"
    assert result.decision == "mask"
    assert same


# ---------------------------------------------------------------- 値の終わりがはっきりしない形(判断の記録の回答)

VAGUE_CASES = [
    f'web01 api_key="{V} def',  # 閉じない引用符
    f"web01 api_key='{V} def",
    f'web01 api_key="{V}"def',  # 閉じた後に文字が続く
    f"web01 api_key='{V}'def",
    f'web01 api_key="{V}\\" def"',  # 引用符の中に `\`
    f'web01 api_key="{V}\\\\x"',
    f'web01 api_key={V}"def',  # 引用符の無い値の途中に引用符
    f"web01 api_key={V}'def",
    f"web01 api_key={V}\\ def",  # 引用符の無い値の途中に `\`
    f'Nov 15 10:00:01 web01 app[1]: {LOGFMT_HEAD}api_key="{V} def',
]


@pytest.mark.parametrize("line", VAGUE_CASES)
def test_vague_value_is_unsent_without_value_in_shape(line):
    result = judge(line)
    text_none = result.text is None
    shape = result.shape or ""
    named = shape.endswith("api_key=…")
    assert result.decision == "unsent"
    assert text_none
    assert named
    assert not leaked(result, V, "def")


def test_vague_value_beats_clear_value_in_the_same_line():
    line = f'web01 api_key={V} auth_token="{V2} def'
    masker = Masker()
    result = masker.judge(line)
    assert result.decision == "unsent"
    assert not leaked(result, V, V2)
    assert len(masker.symbols) == 0  # 送らない行の値は記号表に入れない


def test_unsent_line_does_not_advance_symbol_numbers():
    masker = Masker()
    assert masker.judge(f'web01 api_key="{V} def').decision == "unsent"
    assert len(masker.symbols) == 0
    result = masker.judge(f"web01 api_key={V2}")
    assert result.text == "web01 api_key=<secret:1>"


def test_long_vague_name_is_not_shown():
    name = "x" * 41 + "_key"
    result = judge(f'web01 {name}="{V} def')
    shape = result.shape or ""
    assert result.decision == "unsent"
    assert shape.endswith("<長い語>=…")
    assert name not in shape


def test_unsent_shape_uses_scope_label_only():
    result = judge(f'web01 api_key="{V} def', ("interface eth0 inner",))
    assert result.shape == "[interface] api_key=…"


# ---------------------------------------------------------------- 改行を含む値

MULTILINE_CASES = [
    f"banner start\nNov 15 10:00:01 web01 app[1]: Authorization: Bearer {V}\nbanner end",  # 頭を外すと伏せる
    f"banner start\ntime=1 level=info api_key={V}\nbanner end",  # key=value
    f'banner start\nweb01 client_token="{V} two words"',
    f'banner start\nweb01 api_key="{V} def\nbanner end',  # はっきりしない
    f"banner start\n$ export API_KEY={V}",
]


@pytest.mark.parametrize("value", MULTILINE_CASES)
def test_multiline_value_with_a_hit_is_unsent_as_a_whole(value):
    assert base(value).decision == "plain"
    masker = Masker()
    result = masker.judge(value)
    text_none = result.text is None
    assert result.decision == "unsent"
    assert text_none
    assert not leaked(result, V, "two words", "def")
    assert len(masker.symbols) == 0


def test_multiline_shape_shows_only_pattern_id_or_name():
    shape_id = judge(f"x\nNov 15 10:00:01 web01 app[1]: Authorization: Bearer {V}").shape
    shape_kv = judge(f"x\ntime=1 api_key={V}").shape
    shape_vague = judge(f'x\nweb01 api_key="{V} def').shape
    assert shape_id == "[top] MSK-168 …"
    assert shape_kv == "[top] api_key=…"
    assert shape_vague == "[top] api_key=…"


def test_multiline_value_without_a_hit_stays_plain():
    value = "banner start\nNov 15 10:00:01 web01 app[1]: started\nlevel=info user=alice"
    result = judge(value)
    assert result.decision == "plain"
    assert result.text == value


# ---------------------------------------------------------------- 5・6. 変わらない行

def test_non_secret_after_head_is_sent_as_before():
    for line in (
        "Nov 15 10:00:01 web01 app[1]: started",
        "2026-11-15T10:00:01Z stdout F listening on 192.0.2.1:8080",
        "$ ls -l",
        "+ echo done",
        "web01  | ready",
    ):
        result = judge(line)
        assert result.decision == "plain"
        assert result.text == line


def test_secret_word_line_after_head_stays_unsent_as_before():
    line = f"Nov 15 10:00:01 web01 sshd[1]: password={V}"
    now, before = judge(line), base(line)
    assert before.decision == "unsent"
    assert now == before
    assert not leaked(now, V)


def test_masked_and_unsent_lines_do_not_go_through_the_log_stage():
    # 頭の付いていない今の伏せる・送らない行は、判定も記号も変わらない(REQ-315 で伏せた行にも行の途中の決まりを当てるが、
    # これらの行は伏せた後に当たる形が無いため結果が変わらない)
    for line, decision in (
        (f"Authorization: Bearer {V}", "mask"),
        (f"DB_PASSWORD={V}", "mask"),
        (f"password={V}", "unsent"),
        (f"enable secret 5 {V}", "mask"),
    ):
        now, before = judge(line), base(line)
        assert before.decision in {decision, "unsent"}
        assert now == before


def test_rest_that_is_pass_is_sent_as_the_original_line():
    for line in ("$ snmpv3 usm user 1 user1 group grp1", '$ API_KEY=""'):
        assert base(line).decision == "plain"
        result = judge(line)
        assert result.decision == "plain"
        assert result.text == line


def test_rest_that_is_unsent_is_unsent():
    # 頭を外した残りが送らない側(行の頭の形に当たるが表に伏せる行が無い)なら、送らない
    line = f"$ ipv6 ospf authentication ipsec spi 256 md5 {V}"
    result = judge(line)
    assert result.decision == "unsent"
    assert not leaked(result, V)


# ---------------------------------------------------------------- 記号表

def test_same_value_gets_same_symbol_with_and_without_head():
    masker = Masker()
    plain_head = masker.judge(f"Authorization: Bearer {V}")
    with_head = masker.judge(f"Nov 15 10:00:01 web01 app[1]: Authorization: Bearer {V}")
    other = masker.judge(f"Nov 15 10:00:01 web01 app[1]: Authorization: Bearer {V2}")
    assert plain_head.text == "Authorization: Bearer <secret:1>"
    assert with_head.text == "Nov 15 10:00:01 web01 app[1]: Authorization: Bearer <secret:1>"
    assert other.text == "Nov 15 10:00:01 web01 app[1]: Authorization: Bearer <secret:2>"
    assert len(masker.symbols) == 2


def test_key_value_and_table_share_the_symbol_table():
    masker = Masker()
    first = masker.judge(f"$ export API_KEY={V}")
    second = masker.judge(f"web01 api_key={V}")
    assert first.text == "$ export API_KEY=<secret:1>"
    assert second.text == "web01 api_key=<secret:1>"


def test_judge_alone_and_is_pass_do_not_touch_the_symbol_table():
    masker = Masker()
    alone = masker.judge_alone(f"Nov 15 10:00:01 web01 app[1]: Authorization: Bearer {V}")
    again = masker.judge_alone(f"web01 api_key={V}")
    assert alone.text == "Nov 15 10:00:01 web01 app[1]: Authorization: Bearer <secret:1>"
    assert again.text == "web01 api_key=<secret:1>"
    assert masker.is_pass(f"$ export API_KEY={V}") is False
    assert len(masker.symbols) == 0


def test_gated_does_not_change():
    # show の差分の道は judge を通らずゲートだけを見る。ゲートの意味は変わらない
    masker = Masker()
    assert masker.gated(f"web01 api_key={V}") is False
    assert masker.gated("Authorization: Bearer x") is False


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
        masker = Masker()
        if masker.judge_alone(text, ancestors) != Masker()._judge_base(text, ancestors, SymbolTable()):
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


# ---------------------------------------------------------------- 8. import がふえていない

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


MASKING_MODULES = {
    "re",
    "unicodedata",
    "collections.abc",
    "dataclasses",
    "functools",
    "typing",
    "driftpilot.coverage_report.fold",
    "driftpilot.llm_analyzer.mask_patterns",
}
MASK_PATTERNS_MODULES = {
    "hashlib",
    "json",
    "re",
    "dataclasses",
    "functools",
    "typing",
    "driftpilot",  # `from driftpilot import i18n`
    "driftpilot.segmentation.pairing",  # 関数の中で読む(秘密の一覧のコマンドの照合)。今のまま
}
MASKING_FROM_PATTERNS = {
    "GATE_HEAD_SCOPES",
    "GATE_HEADS",
    "MASK_PATTERNS",
    "SECRET_WORDS",
    "SECRET_VALUE_PREFIXES",
    "XML_SECRET_NAMES",
    "UNSENT_FORM_HEADS",
    "UNSENT_FORM_SCOPES",
    "UNSENT_FORMS",
    "MaskPattern",
    "compiled",
}


def test_masking_imports_are_unchanged_except_log_prefixes():
    modules, names = _imports(SRC / "masking.py")
    assert modules == MASKING_MODULES
    # REQ-315(ADR-0219)で、ヘッダーの名前・方式の語・コマンドの秘密の引数の一覧の3つを足した(読み込むモジュールは増やしていない)
    # REQ-316(ADR-0220)で、ハッシュの形 CRYPT_HASH を足した(読み込むモジュールは増やしていない)
    added = {"LOG_PREFIXES", "SECRET_HEADER_NAMES", "AUTH_SCHEMES", "COMMAND_SECRET_OPTIONS", "CRYPT_HASH"}
    assert names["driftpilot.llm_analyzer.mask_patterns"] == MASKING_FROM_PATTERNS | added
    assert names["driftpilot.coverage_report.fold"] == {"fold_word"}


def test_mask_patterns_imports_are_unchanged():
    modules, names = _imports(SRC / "mask_patterns.py")
    assert modules == MASK_PATTERNS_MODULES
    assert names["driftpilot"] == {"i18n"}
    assert names["driftpilot.segmentation.pairing"] == {"command_key"}


# ---------------------------------------------------------------- 9. 指紋

def test_fingerprint_changes_and_count_stays():
    fp = masking_fingerprint()
    assert fp.digest != OLD_FINGERPRINT
    assert fp.count == len(MASK_PATTERNS) == 175  # REQ-375 で MSK-173〜175(sshd の pass)を追加


def test_fingerprint_follows_log_prefixes_and_rules_version(monkeypatch):
    before = masking_fingerprint().digest
    monkeypatch.setattr(mask_patterns, "LOG_PREFIXES", (*LOG_PREFIXES, ("LP-99", r"zz ", "any")))
    changed_prefixes = masking_fingerprint().digest
    monkeypatch.undo()
    monkeypatch.setattr(mask_patterns, "LOG_LINE_RULES", "log-line-v6")  # 今の版(v5)とは違う値
    changed_rules = masking_fingerprint().digest
    monkeypatch.undo()
    assert changed_prefixes != before
    assert changed_rules != before
    assert changed_prefixes != changed_rules
    assert masking_fingerprint().digest == before


def test_generated_document_has_the_new_fingerprint():
    doc = (Path(__file__).resolve().parent.parent / "docs" / "notes" / "masking-patterns.md").read_text(encoding="utf-8")
    assert masking_fingerprint().digest in doc
    assert OLD_FINGERPRINT not in doc
