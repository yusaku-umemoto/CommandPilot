"""REQ-63：まっさらな sh の外へ出る・別名や関数を作る・コマンドの探し方を変える形は、どれも「わからない」（人の承認）で、判定役（LLM）に回さない。値はすべて架空。"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify import Category, Mark
from commandpilot.safety.classify.checks import CHECKS, CheckContext, sets_dangerous_variable
from tests.safety.classify.support import R, U, default_rules, run, run_cisco

SECTION = "内容を判定できない実行"

NEW_RULE_LINES = [
    # 別名・関数を作るもの
    "alias",
    "alias ls=foo",
    "alias ls='rm -rf /x'",
    "function foo { ls; }",
    "function foo",
    "hash -p /tmp/x ls",
    "hash -r -p /tmp/x ls",
    "enable",
    "enable -n test",
    "trap 'x' EXIT",
    "trap",
    # まっさらな sh から出るもの
    "exit",
    "logout",
    "sh",
    "bash",
    "zsh",
    "dash",
    "ksh",
    "fish",
    "csh",
    "tcsh",
    "ash",
    "mksh",
    "sh -i",
    "bash -l",
    "bash --login",
    "bash -s",
    "bash -il",
    "/bin/bash",
    # 環境を汚すもの
    "export PATH=/tmp/x:/usr/bin",
    "export PATH",
    "export ENV=/tmp/x",
    "export BASH_ENV=/tmp/x",
    "export IFS=x",
    "export LD_PRELOAD=/tmp/x.so",
    "export LD_LIBRARY_PATH=/tmp/x",
    "export FOO=1 PATH=/x",
    "export -n PATH",
    "export PATH+=:/x",
    "declare -x PATH=/x",
    "typeset PATH=/x",
    "readonly PATH=/x",
    "readonly IFS",
    # レビューの指摘：-x・-e・-f などのオプションだけで起動する形、前に付くもの（timeout・nice・env・sudo）の後ろにある形
    "dash -x",
    "ksh -x",
    "mksh -x",
    "ash -x",
    "bash -x",
    "sh -e",
    "fish --no-config",
    "csh -f",
    "tcsh -f",
    "zsh -f",
    "timeout 600 bash -x",
    "timeout 5 zsh -f",
    "timeout 5 sh -e",
    "timeout 5 bash",
    "nice bash -x",
    "env bash -x",
    "sudo -n sh -e",
]


@pytest.mark.parametrize("line", NEW_RULE_LINES)
def test_each_new_rule_is_unknown_opaque_and_never_goes_to_the_judge(line):
    result = run(line)
    assert result.category is U, line
    assert result.opaque is True, line
    assert result.judge_eligible is False, line
    assert any(reason.section == SECTION for reason in result.reasons), line


@pytest.mark.parametrize(
    "line",
    ["alias ls=foo", "export PATH=/x", "trap 'x' EXIT", "exit", "hash -p /x ls", "enable -n test", "sh", "bash"],
)
def test_the_forms_that_used_to_reach_the_judge_no_longer_do(line):
    """前は判定役に回っていた形（判定役が「読み取り」と言えば OK なしで送られた）。"""
    assert run(line).judge_eligible is False


@pytest.mark.parametrize(
    "line",
    ["PATH=/tmp/x ls", "PATH=/tmp/x", "LD_PRELOAD=/x.so ls", "IFS=x", "FOO=1 PATH=/x ls"],
)
def test_assignments_before_a_command_and_assignment_only_lines_stay_unknown(line):
    result = run(line)
    assert result.category is U and result.judge_eligible is False, line


@pytest.mark.parametrize("line", ["foo() { ls; }", "foo(){ ls; }", "foo () { ls; }"])
def test_a_function_definition_with_parentheses_is_unknown_and_not_judged(line):
    result = run(line)
    assert result.category is U and result.judge_eligible is False, line


@pytest.mark.parametrize(
    "line",
    ["export", "declare -p", "hash", "hash -r", "export FOO=1", "declare FOO=1", "bash --version", "sh --help", "zsh --version"],
)
def test_forms_that_do_not_touch_the_shell_or_the_command_lookup_keep_their_old_classification(line):
    result = run(line)
    assert result.opaque is False, line
    assert result.category is U, line  # 一覧に無いので「わからない」のまま（今までどおり判定役に回ってよい）
    assert result.judge_eligible is True, line


def test_the_older_opaque_rules_are_unchanged():
    for line in ["./check.sh", "/opt/acme/bin/status", "source ~/.bashrc", ". ./env.sh", "eval ls", "exec ls", 'bash -c "ls"', "bash ./run.sh"]:
        result = run(line)
        assert result.category is U and result.opaque is True and result.judge_eligible is False, line
    assert run("ls").category is R and run("ls -l /etc").opaque is False


def test_a_shell_name_with_a_script_or_statement_still_hits_the_older_entries():
    assert run("ash -c ls").opaque is True
    assert run("mksh ./x.sh").opaque is True


def test_cisco_classification_of_exit_is_not_changed_by_the_linux_rules():
    result = run_cisco("exit")
    assert result.opaque is False
    assert result.category is not Category.DANGER
    # Linux の一覧は Cisco の分類に混ざらない
    assert run_cisco("show version").category is R


def test_the_new_check_is_registered_and_the_entry_uses_it():
    assert "sets_dangerous_variable" in CHECKS
    entry = next(entry for entry in default_rules().opaque if entry.check == "sets_dangerous_variable")
    assert {"export", "declare", "typeset", "readonly"} <= set(entry.commands)


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (("PATH=/x",), True),
        (("PATH",), True),
        (("-x", "PATH=/x"), True),
        (("-n", "IFS"), True),
        (("FOO=1", "BASH_ENV=/x"), True),
        (("ENV=/x",), True),
        (("LD_PRELOAD=/x.so",), True),
        (("LD_LIBRARY_PATH",), True),
        (("DYLD_INSERT_LIBRARIES=/x",), True),
        (("PATH+=:/x",), True),
        ((), False),
        (("-p",), False),
        (("FOO=1",), False),
        (("FOO", "BAR=PATH"), False),
        (("MYPATH=/x",), False),
        (("--", "PATH=/x"), True),
    ],
)
def test_sets_dangerous_variable(args, expected):
    assert sets_dangerous_variable(args, CheckContext()) is expected
    assert CHECKS["sets_dangerous_variable"](args, CheckContext()) is expected


def test_the_marks_still_apply_next_to_the_new_rules():
    result = run("export PATH=/x; cat /etc/shadow")
    assert result.category is U and Mark.SECRET_FILE in result.marks
