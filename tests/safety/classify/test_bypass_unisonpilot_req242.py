"""Linux の分類のすり抜けを塞ぐ（``${…}`` の閉じ方・sed の置き換え・ページャなどの環境変数・``$"…"``）。

UnisonPilot（分類器を写している）が外部の点検で見つけて REQ-242（df15d4cc）で直した4つの穴を、写し元の CommandPilot でも直した（2026-12-09。
決定者の決定）。試験も UnisonPilot から写し、入口を CommandPilot の ``classify`` に合わせた。危ない行が「読み取り」に化けると、半自動でも承認なしで流れる。
一覧の中身は変えていないので、正しい行が今までの分類のままであることも確かめる。
"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify.checks import _VARIABLE_WORD, sed_script_is_safe, sets_dangerous_variable
from commandpilot.safety.classify.lexer import parse
from commandpilot.safety.classify.wrappers import is_dangerous_variable, unwrap
from tests.safety.classify.support import D, R, U, run


def _danger(line: str) -> bool:
    return run(line).category is D


def _words(line: str):
    return parse(line).pipelines[0].stages[0].words


def _texts(line: str) -> list[str]:
    return [word.text for word in _words(line)]


# ---- 1. 危険になる行 ----

DANGER_LINES = [
    # ${…} の閉じ方と、中の置き換え
    'A=${x:-"}"}; rm -rf /; B=${y:-"}"} cat /etc/hostname',
    "_u=${_u:-$(rm -rf /)} cat /etc/hostname",
    "ls ${_u:-$(rm -rf /)}",
    "ls ${x:-`rm -rf /`}",
    'echo "${x:-$(rm -rf /)}"',
    "echo \"${x:-'}\"; rm -rf /; echo \"'}\"",
    "ls ${a:-${b:-$(rm -rf /)}}",
    'ls ${x:-"$(rm -rf /)"}',
    # 引用符の外の ${…}・$( ) の中の $'…'（\' で単引用符そのものを入れられる）
    r"_u=${x:-$'\''}; rm -rf /; echo \'} cat /etc/hostname",
    r"cat ${x:-$'\''}; rm -rf /; echo \'}",
    r"cat ${x#$'\''}; reboot; echo \'}",
    r"ls $(echo $'\''); reboot; echo \')",
    # 二重引用符の中の ${…} にある ' は、読み方が決められないので語に分けず、粗く区切った語の危険な名前で止める
    "_u=\"${x:-'}\"'}\"; reboot; echo \\' cat /etc/hostname",
    "_u=\"${x#'}\"'}\"; reboot; echo \\' cat /etc/hostname",
    "_u=\"${x:-$'}\"'}\"; reboot; echo \\' cat /etc/hostname",
    # 引用符の外の ${…} の中のプロセス置換（中のコマンドが動く）
    "_u=${x:-<(reboot)} cat /etc/hostname",
    "cat ${x:-<(reboot)}",
    "cat ${x:->(reboot)}",
    # $"…"
    'cp /tmp/x /$"etc"/passwd',
    # ページャの変数（後ろの systemctl が危険の一覧にある名前なので、危険になる）
    "SYSTEMD_PAGER='sh -c reboot' systemctl status sshd",
    "PAGER='sh -c reboot' systemctl status sshd",
]


@pytest.mark.parametrize("line", DANGER_LINES)
def test_dangerous_line_is_danger(line):
    # 語に分けられない行などは、CommandPilot では「読めない行の中の危険」の決まり（決定者 2026-12-09）で危険になる
    assert _danger(line), line


# ---- 2. 読み取りではなくなる行（わからない） ----

UNKNOWN_LINES = [
    "sed 's/.*/reboot # [/e;#]/' /etc/hostname",
    "sed 's/.*/pwn # [/w /etc/cron.d/pwn;#]/' /etc/hostname",
    "PAGER='sh -c reboot' journalctl -u sshd",
    *[f"{name}=x cat /etc/hostname" for name in (
        "LESSOPEN", "LESSCLOSE", "GIT_EXTERNAL_DIFF", "GIT_SSH_COMMAND", "GIT_ASKPASS", "SSH_ASKPASS", "OPENSSL_CONF", "PYTHONPATH",
        "PERL5OPT", "RUBYOPT", "NODE_OPTIONS",
    )],
    *[f"{name}=less cat /etc/hostname" for name in ("PAGER", "SYSTEMD_PAGER", "SYSTEMD_LESS", "MANPAGER", "GIT_PAGER")],
    "PAGER=/bin/cat cat /etc/hostname",
    "PAGER=$x cat /etc/hostname",
    "env PAGER=less cat /etc/hostname",
    "env LESSOPEN=x cat /etc/hostname",
]


@pytest.mark.parametrize("line", UNKNOWN_LINES)
def test_line_is_not_a_read_and_asks(line):
    # 粗く区切ると危険な部分がある行（PAGER='sh -c reboot' …）は、CommandPilot では危険になる（決定者 2026-12-09）
    expected = D if line == "PAGER='sh -c reboot' journalctl -u sshd" else U
    assert run(line).category is expected, line


# ---- 3. 正しい行は変わらない ----

READ_LINES = [
    "sed 's/a/b/' f",
    "sed 's/[0-9]/x/g' f",
    "sed 's/a/[x]/' f",
    "sed 'y/abc/xyz/' f",
    r"sed 's/a\/b/c/' f",
    "PAGER=cat systemctl status sshd",
    "PAGER='cat' systemctl status sshd",
    "PAGER= systemctl status sshd",
    "SYSTEMD_PAGER= journalctl -u sshd",
    "SYSTEMD_PAGER=cat journalctl -u sshd",
    'cat $"x"',
]


@pytest.mark.parametrize("line", READ_LINES)
def test_correct_read_line_stays_read(line):
    assert run(line).category is R, line
    assert not _danger(line), line


@pytest.mark.parametrize("line", ["echo ${HOME}", 'echo "${x:-}"', "ls ${dir:-/tmp}"])
def test_plain_expansion_stays_unknown_and_not_danger(line):
    assert run(line).category is U, line
    assert not _danger(line), line


def test_export_of_a_plain_variable_is_classified_as_before():
    assert run("export PAGER=cat").category is run("export FOO=1").category
    assert run("export PAGER=").category is run("export FOO=1").category


# ---- 4. 字句の分け方 ----


def test_unclosed_brace_aborts():
    parsed = parse("echo ${x")
    assert parsed.aborted
    assert any("${ が閉じていません" in problem for problem in parsed.problems)


@pytest.mark.parametrize("line", ["echo ${a:-${b:-c}}", 'echo ${x:-"a}b"}', r"echo ${x:-\}}", "echo ${x:-'}'}", "echo ${x:-{}"])
def test_brace_closes_at_the_right_place(line):
    parsed = parse(line)
    assert not parsed.aborted
    assert parsed.problems == ()
    assert parsed.substitutions == ()
    assert len(_words(line)) == 2


def test_quoted_closing_brace_does_not_end_the_expansion():
    parsed = parse('A=${x:-"}"}; rm -rf /; B=${y:-"}"} cat /etc/hostname')
    assert len(parsed.pipelines) == 3


@pytest.mark.parametrize("line", ["_u=${_u:-$(rm -rf /)} cat /etc/hostname", "_u=${_u:-`rm -rf /`} cat /etc/hostname"])
def test_substitution_inside_brace_is_collected(line):
    assert parse(line).substitutions == ("rm -rf /",)


def test_substitution_inside_nested_brace_and_double_quotes_is_collected():
    assert parse("ls ${a:-${b:-$(id)}}").substitutions == ("id",)
    assert parse('ls ${a:-"$(id)"}').substitutions == ("id",)
    assert parse('echo "${a:-$(id)}"').substitutions == ("id",)


def test_single_quote_inside_double_quoted_brace_is_a_problem():
    parsed = parse("echo \"${x:-'}\"")
    assert parsed.problems
    assert not parse('echo "${x:-}"').problems


def test_single_quote_inside_double_quoted_brace_aborts():
    parsed = parse("echo \"${x:-'}\"")
    assert parsed.aborted
    assert not any("閉じていません" in problem for problem in parsed.problems)


@pytest.mark.parametrize("line", ["echo ${x:-<(id)}", "echo ${x:->(id)}"])
def test_process_substitution_inside_brace_aborts_with_its_reason(line):
    parsed = parse(line)
    assert parsed.aborted
    assert any("プロセス置換" in problem for problem in parsed.problems)
    assert not any("閉じていません" in problem for problem in parsed.problems)


def test_process_substitution_inside_double_quoted_brace_is_read_as_before():
    parsed = parse('echo "${x:-<(id)}"')
    assert not parsed.aborted
    assert parsed.problems == ()
    assert not _danger('echo "${x:-<(id)}"')


def test_ansi_quote_inside_brace_skips_escaped_single_quote():
    parsed = parse(r"echo ${x:-$'\''}; rm -rf /; echo \'}")
    assert not parsed.aborted
    assert len(parsed.pipelines) == 3
    assert "$'…' を含みます" in parsed.problems


def test_ansi_quote_inside_substitution_skips_escaped_single_quote():
    parsed = parse(r"ls $(echo $'\''); reboot; echo \')")
    assert parsed.substitutions == (r"echo $'\''",)
    assert len(parsed.pipelines) == 3


def test_unclosed_ansi_quote_inside_brace_aborts():
    assert parse("echo ${x:-$'a}").aborted


def test_dollar_double_quote_is_read_as_double_quote():
    assert _texts('cp /tmp/x /$"etc"/passwd') == ["cp", "/tmp/x", "/etc/passwd"]
    assert _texts('cat $"x"') == ["cat", "x"]


def test_dollar_double_quote_inside_double_quotes_stays_a_dollar():
    assert _texts('echo "a$"') == ["echo", "a$"]


def test_paren_end_follows_brace_inside_substitution():
    parsed = parse("ls $(echo ${x:-)})")
    assert parsed.substitutions == ("echo ${x:-)}",)
    assert not parsed.aborted


def test_paren_end_follows_brace_inside_double_quotes():
    parsed = parse('ls $(echo "${x:-)}")')
    assert parsed.substitutions == ('echo "${x:-)}"',)


# ---- 5. sed の判定 ----


@pytest.mark.parametrize(
    "script",
    ["s/.*/x # [/e;#]/", "s/.*/x # [/w /tmp/f;#]/", "s/a/[/e", "s/a/[/w f"],
)
def test_sed_replacement_bracket_does_not_hide_the_flags(script):
    assert not sed_script_is_safe((script, "f"), None)


@pytest.mark.parametrize("script", ["y/[/x/", r"y/a\/b/xyz/", "y/abc/[]]/", "s/a/[x]/", "s/[0-9]/x/g", "s/[/]/x/"])
def test_sed_y_and_replacement_find_their_delimiter(script):
    assert sed_script_is_safe((script, "f"), None)


# ---- 6. 変数の判定 ----


@pytest.mark.parametrize(
    ("name", "value", "expected"),
    [
        ("PAGER", "cat", False),
        ("PAGER", "", False),
        ("PAGER", None, True),
        ("PAGER", "less", True),
        ("PAGER", "/bin/cat", True),
        ("SYSTEMD_LESS", "FRSXMK", True),
        ("LESSOPEN", "x", True),
        ("LESSOPEN", "", True),
        ("PATH", "", True),
        ("LD_PRELOAD", "x", True),
        ("FOO", "1", False),
        ("FOO", None, False),
    ],
)
def test_is_dangerous_variable(name, value, expected):
    assert is_dangerous_variable(name, value) is expected


@pytest.mark.parametrize(
    "args",
    [
        ("PAGER=less",),
        ("PAGER",),
        ("PAGER+=x",),
        ("-x", "GIT_PAGER=sh -c x"),
        ("-x", "LESSOPEN=x"),
        ("-n", "PAGER"),
        ("FOO=1", "PAGER=less"),
        ("PATH=/tmp",),
    ],
)
def test_sets_dangerous_variable_true(args):
    assert sets_dangerous_variable(args, None)


@pytest.mark.parametrize("args", [("PAGER=cat",), ("PAGER=",), ("FOO=1",), (), ("-p",), ("FOO", "BAR=2")])
def test_sets_dangerous_variable_false(args):
    assert not sets_dangerous_variable(args, None)


def test_variable_word_pattern_still_rejects_other_shapes():
    assert _VARIABLE_WORD.match("PAGER:x") is None
    assert _VARIABLE_WORD.match("1PAGER=x") is None


@pytest.mark.parametrize("line", ["export PAGER=less", "export PAGER", "export LESSOPEN=x", "declare -x GIT_PAGER='sh -c x'"])
def test_export_of_a_dangerous_variable_is_opaque(line):
    assert run(line).opaque, line


def test_unwrap_env_with_a_pager_variable():
    bad = unwrap(_words("env PAGER=less cat /etc/hostname"))
    assert bad.unknown and "PAGER" in bad.unknown
    ok = unwrap(_words("env PAGER=cat cat /etc/hostname"))
    assert ok.unknown is None
    assert [word.text for word in ok.words] == ["cat", "/etc/hostname"]


def test_unwrap_leading_assignment_with_a_pager_variable():
    assert unwrap(_words("PAGER=less cat /etc/hostname")).unknown
    assert unwrap(_words("PAGER=cat cat /etc/hostname")).unknown is None
