"""送信ゲートに足した決まり（REQ-63）：別名・関数・環境を汚すもの・まっさらな sh から出るものは、どれも「わからない」で、判定役（LLM）に回さず人の承認にする。値は架空。"""

from __future__ import annotations

import pytest

from commandpilot.safety.audit import AuditLog  # noqa: F401 - 他のゲートのテストと同じ読み込みの形
from commandpilot.safety.classify import Category, load_rules
from commandpilot.safety.gate.gate import SendGate
from commandpilot.settings.config import ApprovalStage
from tests.safety.gate.support import FakeClock, FakeHuman, counter_ids, default_rules, make_world, screen, step
from tests.safety.gate.test_read_judge_gate import FakeJudge

NEW_RULES = [
    # 別名・関数を作るもの
    "alias ll='ls -l'", "alias", "foo() { ls; }", "foo(){ ls; }", "function foo { ls; }", "hash -p /tmp/ls ls", "enable -n test", "trap 'ls' EXIT",
    # まっさらな sh から出るもの
    "exit", "exit 0", "logout", "exec ls", "exec bash", "sh", "bash", "zsh", "dash", "ksh", "fish", "csh", "tcsh", "ash", "mksh", "bash -i", "sh -s",
    "dash -x", "ksh -x", "mksh -x", "ash -x", "fish --no-config", "csh -f", "tcsh -f", "timeout 600 bash -x", "timeout 5 zsh -f", "timeout 5 sh -e",
    "su", "su -", "sudo -i", "sudo -s", "sudo su", "script", "script /tmp/log", "tmux", "screen", "ssh other", "telnet other", "chroot /mnt",
    # 環境を汚すもの
    "PATH=/tmp:$PATH", "export PATH=/tmp", "export PATH", "export ENV=/tmp/x", "export BASH_ENV=/tmp/x", "export IFS=x", "export LD_PRELOAD=/tmp/x.so",
    "export LD_LIBRARY_PATH=/tmp", "declare -x PATH=/tmp", "typeset PATH=/tmp", "readonly PATH=/tmp", "IFS=, ls", "LD_PRELOAD=/tmp/x.so ls",
]


def make_gate(judge, *, stage=ApprovalStage.SEMI_AUTO, rules=None):
    human = FakeHuman()
    protected, config = make_world(stage=stage)
    gate = SendGate(
        rules=rules if rules is not None else default_rules(), protected=protected, config=config, human=human, clock=FakeClock(),
        id_factory=counter_ids(), task_id="task-1", read_judge=judge,
    )
    return gate, human


@pytest.mark.parametrize("command", NEW_RULES)
@pytest.mark.parametrize("stage", [ApprovalStage.SEMI_AUTO, ApprovalStage.AUTO])
def test_every_new_rule_is_unknown_never_goes_to_the_judge_and_needs_an_approval(command, stage):
    judge = FakeJudge()  # 何でも「読み取り」と答える判定役。回れば、承認なしで通ってしまう
    gate, _ = make_gate(judge, stage=stage)
    result = gate.evaluate(step(command), screen("core-sw01#"))
    assert judge.calls == [], command
    assert result.lines[0].category in (Category.UNKNOWN, Category.DANGER), command
    assert result.lines[0].llm_judgment is None
    assert result.approval is not None and result.approval.required, command


def test_the_shell_change_commands_of_adr_0011_carry_a_reason():
    judge = FakeJudge()
    gate, _ = make_gate(judge)
    result = gate.evaluate(step("python3 --version"), screen("core-sw01#"))
    assert judge.calls == [] and result.lines[0].category is Category.UNKNOWN
    assert any(reason.section == "シェルが変わるコマンド" for reason in result.lines[0].reasons)


def test_a_user_addition_to_the_shell_change_list_is_judged_the_same_way():
    from dataclasses import replace

    judge = FakeJudge()
    human = FakeHuman()
    protected, config = make_world()
    config = replace(config, comfort=replace(config.comfort, shell_change_extra_commands=("mytool login",)))
    gate = SendGate(rules=default_rules(), protected=protected, config=config, human=human, clock=FakeClock(), id_factory=counter_ids(), read_judge=judge)
    result = gate.evaluate(step("mytool login --now"), screen("core-sw01#"))
    assert result.lines[0].category is Category.UNKNOWN and judge.calls == []


def test_the_existing_rules_keep_their_classification():
    judge = FakeJudge()
    gate, human = make_gate(judge)
    for command in ("ls -l /var/log", "cat /etc/hostname", "uname -a", "df -h"):
        result = gate.evaluate(step(command), screen("core-sw01#"))
        assert result.ready and result.lines[0].category is Category.READ and human.approvals_asked == 0, command
    assert judge.calls == []
    for command in ("./check.sh", "source ~/.bashrc", "eval ls", "bash -c 'ls'", "/opt/tool/run"):
        result = gate.evaluate(step(command), screen("core-sw01#"))
        assert result.lines[0].category is Category.UNKNOWN, command


def test_cisco_exit_is_not_changed_by_the_shell_change_rule():
    rules = load_rules("cisco-ios")
    judge = FakeJudge()
    gate, _ = make_gate(judge, rules=rules)
    before = gate.evaluate(step("show version"), screen("R1#"))
    assert before.lines[0].category is Category.READ
    for command in ("exit", "end"):
        result = gate.evaluate(step(command), screen("R1#"))
        assert not any(reason.section == "シェルが変わるコマンド" for reason in result.lines[0].reasons), command
