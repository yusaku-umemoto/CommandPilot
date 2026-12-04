"""行の区切り（ADR-0014 決定1・2。REQ-36）：記号・引用符・置き換えの入れ子・パイプ・つないだ行・リダイレクト。"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify.lexer import parse


def words(line: str) -> list[list[list[str]]]:
    """部分 → 段 → 語。"""
    return [[[w.text for w in stage.words] for stage in pipeline.stages] for pipeline in parse(line).pipelines]


# ---- 引用符と語 ----


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("ls -la /etc", [["ls", "-la", "/etc"]]),
        ("awk '$3 > 5' f", [["awk", "$3 > 5", "f"]]),
        ('echo "a b" c', [["echo", "a b", "c"]]),
        ("echo 'a > b'", [["echo", "a > b"]]),
        ('echo "a; b && c || d | e & f"', [["echo", "a; b && c || d | e & f"]]),
        ("echo a\\ b", [["echo", "a b"]]),
        ("echo \\; \\| \\&", [["echo", ";", "|", "&"]]),
        ('echo "a\\"b"', [["echo", 'a"b']]),
        ("echo 'a\"b'", [["echo", 'a"b']]),
        ("echo ''", [["echo", ""]]),
        ('echo ""x', [["echo", "x"]]),
        ("echo a'b'\"c\"", [["echo", "abc"]]),
        ("find . -name '*.gz'", [["find", ".", "-name", "*.gz"]]),
        ("echo \\$HOME", [["echo", "$HOME"]]),
        ("find / -exec rm {} \\;", [["find", "/", "-exec", "rm", "{}", ";"]]),
        ("echo\tx", [["echo", "x"]]),
        ("  ls  ", [["ls"]]),
    ],
)
def test_words_follow_the_posix_quoting_rules(line, expected):
    parsed = parse(line)
    assert parsed.problems == ()
    assert [[w.text for w in stage.words] for stage in parsed.pipelines[0].stages] == expected


def test_symbols_inside_quotes_are_not_symbols():
    for line in ("echo 'a > b'", 'echo "a > b"', "echo '$(id)'", "echo '`id`'", "echo 'a;b'", "grep '|' f", "echo '>'"):
        parsed = parse(line)
        assert len(parsed.pipelines) == 1 and len(parsed.pipelines[0].stages) == 1, line
        assert parsed.pipelines[0].stages[0].redirects == () and parsed.substitutions == (), line
        assert parsed.problems == (), line


# ---- つないだ行・パイプ ----


def test_semicolon_and_or_and_background_split_the_parts():
    assert words("a; b") == [[["a"]], [["b"]]]
    assert words("a && b || c") == [[["a"]], [["b"]], [["c"]]]
    assert words("a & b") == [[["a"]], [["b"]]]
    assert parse("a & b").background is True
    assert parse("a && b").background is False
    assert words("a;") == [[["a"]]]


def test_a_pipe_splits_the_stages_of_one_part():
    assert words("a | b | c") == [[["a"], ["b"], ["c"]]]
    assert words("a | b; c | d") == [[["a"], ["b"]], [["c"], ["d"]]]
    assert words("a |& b") == [[["a"], ["b"]]]
    assert words("a || b") == [[["a"]], [["b"]]]


@pytest.mark.parametrize("line", ["a | | b", "| a", "a |"])
def test_an_empty_stage_of_a_pipe_is_a_problem(line):
    assert parse(line).problems


# ---- リダイレクト ----


def redirects(line: str):
    return [(r.op, r.target.text if r.target else None, r.writes) for stage in parse(line).pipelines[0].stages for r in stage.redirects]


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("cat a > b", [(">", "b", True)]),
        ("cat a >b", [(">", "b", True)]),
        ("cat a >> b", [(">>", "b", True)]),
        ("cat a >| b", [(">|", "b", True)]),
        ("cat a 2> b", [("2>", "b", True)]),
        ("cat a 2>/dev/null", [("2>", "/dev/null", True)]),
        ("cat a 2>&1", [("2>&", "1", True)]),
        ("cat a &> b", [("&>", "b", True)]),
        ("cat a &>> b", [("&>>", "b", True)]),
        ("cat a > 'b c'", [(">", "b c", True)]),
        ("cat < b", [("<", "b", False)]),
        ("cat <b", [("<", "b", False)]),
        ("cat 3< b", [("3<", "b", False)]),
    ],
)
def test_redirects_are_taken_out_with_their_target(line, expected):
    assert redirects(line) == expected
    assert [w.text for w in parse(line).pipelines[0].stages[0].words][:1] == ["cat"]


def test_a_number_that_is_not_followed_by_a_redirect_is_a_word():
    assert words("echo 2 > x") == [[["echo", "2"]]]
    assert redirects("echo 2 > x") == [(">", "x", True)]
    assert words("sleep 2") == [[["sleep", "2"]]]


def raw_redirects(line: str):
    return [(r.op, r.raw_target, r.spaced) for stage in parse(line).pipelines[0].stages for r in stage.redirects]


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("cat a 2>/dev/null", [("2>", "/dev/null", False)]),
        ("cat a 2> /dev/null", [("2>", "/dev/null", True)]),
        ("cat a 2>\t/dev/null", [("2>", "/dev/null", True)]),
        ("cat a 2>&1", [("2>&", "1", False)]),
        ("cat a 2>& 1", [("2>&", "1", True)]),
        ('cat a 2>"/dev/null"', [("2>", '"/dev/null"', False)]),
        ("cat a 2>/dev/\\null", [("2>", "/dev/\\null", False)]),
        ("cat a 2>/dev/null{,x}", [("2>", "/dev/null{,x}", False)]),
        ("cat a 2>/dev/null; ls", [("2>", "/dev/null", False)]),
        ("cat a 2>/dev/null | head", [("2>", "/dev/null", False)]),
    ],
)
def test_a_redirect_keeps_the_target_as_written_and_whether_there_was_a_space(line, expected):
    assert raw_redirects(line) == expected


def test_the_text_of_the_target_is_still_the_unquoted_one():
    assert redirects('cat a 2>"/dev/null"') == [("2>", "/dev/null", True)]
    assert redirects("cat a 2>/dev/\\null") == [("2>", "/dev/null", True)]


def test_a_redirect_without_a_target_is_a_problem():
    assert parse("cat >").problems
    assert parse("cat > ;").problems


# ---- 置き換え（入れ子） ----


def test_command_substitution_and_backticks_are_found_even_inside_double_quotes():
    assert parse("ls $(id)").substitutions == ("id",)
    assert parse("ls `id`").substitutions == ("id",)
    assert parse('ls "$(id)"').substitutions == ("id",)
    assert parse('ls "`id`"').substitutions == ("id",)
    assert parse("ls $(a $(b))").substitutions == ("a $(b)",)
    assert parse('ls $(echo ")")').substitutions == ('echo ")"',)
    assert parse("ls $(echo 'a)')").substitutions == ("echo 'a)'",)
    assert parse("ls $(echo \"$(id)\")").substitutions == ('echo "$(id)"',)
    assert parse("ls a`id`b").substitutions == ("id",)


def test_a_word_with_a_substitution_is_marked_as_an_expansion_and_keeps_its_text():
    word = parse("ls $(id)").pipelines[0].stages[0].words[1]
    assert word.has_expansion and word.text == "$(id)"


def test_dollar_variables_are_expansions_but_a_dollar_in_single_quotes_is_not():
    stage = parse("echo $HOME '$HOME' \"$HOME\" \\$HOME ${HOME} a$").pipelines[0].stages[0]
    flags = [w.has_expansion for w in stage.words[1:]]
    assert flags == [True, False, True, False, True, False]


def test_wildcards_are_found_only_outside_quotes():
    stage = parse("ls *.log '*.log' \"?\" a[1]").pipelines[0].stages[0]
    assert [w.has_glob for w in stage.words[1:]] == [True, False, False, True]


@pytest.mark.parametrize("line", ["ls $(id", "ls `id", "ls ${HOME"])
def test_unclosed_substitutions_stop_the_split(line):
    parsed = parse(line)
    assert parsed.aborted and parsed.problems


# ---- ブレース展開 ----


def test_brace_expansion_makes_several_words_outside_quotes_only():
    assert words("rm {-r,-f} /") == [[["rm", "-r", "-f", "/"]]]
    assert words("cat /etc/{shadow,passwd}") == [[["cat", "/etc/shadow", "/etc/passwd"]]]
    assert words("ls f{1..3}") == [[["ls", "f1", "f2", "f3"]]]
    assert words("ls {a..c}") == [[["ls", "a", "b", "c"]]]
    assert words("ls '{a,b}'") == [[["ls", "{a,b}"]]]
    assert words("ls {a}") == [[["ls", "{a}"]]]
    assert words("ls {}") == [[["ls", "{}"]]]
    assert words("ls x{a,b}y{c,d}") == [[["ls", "xayc", "xayd", "xbyc", "xbyd"]]]


@pytest.mark.parametrize(
    "line",
    ["ls {1..100000}", "ls {1..64}{a,b}", "ls {a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}", "rm {-r,/tmp/a{1..64}}", "ls {1..1000}"],
)
def test_a_brace_expansion_over_the_limit_is_a_problem_and_the_word_is_kept_whole(line):
    parsed = parse(line)
    assert any("ブレース展開が大きすぎます" in problem for problem in parsed.problems), line
    assert not parsed.aborted
    assert len(words(line)[0][0]) == 2  # 展開せずに、1語のまま持つ（呼ぶ側は「わからない」にする）


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("ls {1..10..3}", ["1", "4", "7", "10"]),
        ("ls {10..1..-3}", ["10", "7", "4", "1"]),
        ("ls {10..1..3}", ["10", "7", "4", "1"]),
        ("ls {a..e..2}", ["a", "c", "e"]),
        ("ls {e..a..2}", ["e", "c", "a"]),
        ("ls {1..5..0}", ["1", "2", "3", "4", "5"]),
        ("ls {-1..-1..1}", ["-1"]),
        ("ls {1..1000..100}", [str(n) for n in range(1, 1001, 100)]),
        ("kill -9 {-1..-1..1}", None),
    ],
)
def test_a_brace_range_with_a_step_is_expanded(line, expected):
    assert parse(line).problems == ()
    expanded = words(line)[0][0]
    if expected is None:
        assert expanded == ["kill", "-9", "-1"]
    else:
        assert expanded == ["ls", *expected]


@pytest.mark.parametrize("line", ["ls {1..5..x}", "ls {1..5..}", "ls {abc..def}", "ls {a..}", "ls {1..a}", "echo {..}", "ls {1..1000..1}"])
def test_a_range_that_cannot_be_expanded_is_a_problem_not_a_literal(line):
    parsed = parse(line)
    assert parsed.problems and not parsed.aborted, line
    assert len(words(line)[0][0]) == 2  # 展開せずに、1語のまま持つ


def test_things_that_only_look_like_ranges_are_left_alone():
    for line in ("ls {a,b..c}", "ls {}", "ls {a}", "find . -exec echo {} \\;", "docker inspect --format {{.Id}} x", "ls {a.b}"):
        assert parse(line).problems == (), line


def test_a_brace_expansion_at_the_limit_is_expanded_without_a_problem():
    parsed = parse("ls {1..64}")
    assert parsed.problems == () and len(words("ls {1..64}")[0][0]) == 65


# ---- わからない理由 ----


@pytest.mark.parametrize(
    "line",
    [
        "cat <(id)",
        "tee >(cat)",
        "cat <<EOF",
        "cat <<< x",
        "cat <> f",
        "cat $'\\x41'",
        "!!",
        "echo !x",
        "echo \"!x\"",
        "^a^b",
        "ls # x",
        "ls (a)",
        "(ls)",
        "case x in a) ls;; esac",
    ],
)
def test_forms_that_cannot_be_decided_are_problems(line):
    assert parse(line).problems, line


@pytest.mark.parametrize("line", ["ls\nrm x", "ls\rrm", "ls\x00x", "ls\x1bx", "ls\x7fx"])
def test_newlines_and_control_characters_are_a_problem(line):
    parsed = parse(line)
    assert parsed.aborted and parsed.problems


@pytest.mark.parametrize("line", ['ls "abc', "ls 'abc", "ls abc\\", 'echo "a\\"'])
def test_unclosed_quotes_and_a_trailing_backslash_cannot_be_split(line):
    parsed = parse(line)
    assert parsed.aborted and parsed.problems
    assert parsed.loose_words


@pytest.mark.parametrize(
    "line",
    ["find . ! -name x", "echo a!", "echo \"hi!\"", "echo 'a!b'", "echo a\\!b", "grep -v x f", "echo x=!", "ls a#b", "echo '#'"],
)
def test_harmless_uses_of_the_exclamation_mark_and_the_hash_are_not_problems(line):
    assert parse(line).problems == (), line


def test_an_empty_line_has_no_parts_and_no_problems():
    parsed = parse("   ")
    assert parsed.pipelines == () and parsed.problems == ()
