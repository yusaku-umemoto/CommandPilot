"""`sshd -T`・`-t`・`-G` は読み取り、起動する形などは変更（決定者の決定 2026-11-19。REQ-54）。値はすべて架空。"""

from __future__ import annotations

import pytest

from tests.safety.classify.support import C, R, SECRET, U, run


@pytest.mark.parametrize(
    "line",
    [
        "sshd -T",
        "sshd -t",
        "sshd -G",
        "sshd -T -C user=deploy-bot,host=host1,addr=192.0.2.10",
        "sshd -T -f /etc/ssh/sshd_config",
        "sshd -t -f /etc/ssh/sshd_config",
        "sshd -T -C user=labuser -f /etc/ssh/sshd_config",
    ],
)
def test_sshd_show_or_check_is_read(line: str) -> None:
    assert run(line).category == R


@pytest.mark.parametrize(
    "line",
    [
        "sshd",
        "sshd -D",
        "sshd -d",
        "sshd -p 2222",
        "sshd -T -E /tmp/sshd.log",
        "sshd -T -o Port=2222",
        "sshd -T -h /tmp/key",
        "sshd -C user=labuser",
        "sshd -T extra",
        "sshd -dT",
        "sshd -t -q",
        "sshd -T -f /etc/ssh/sshd_config extra",
        "sshd -T; sshd -D",
        "sshd -ft",
        "sshd -fT",
        "sshd -fG",
        "/usr/sbin/sshd -ft -f /etc/ssh/sshd_config",
        "sudo /usr/sbin/sshd -fT -f /etc/ssh/sshd_config",
        "sshd -CT",
        "sshd -Tf /etc/ssh/sshd_config",
    ],
)
def test_sshd_other_forms_are_change_not_unknown(line: str) -> None:
    assert run(line).category == C


def test_sshd_with_secret_file_gets_secret_mark() -> None:
    result = run("sshd -t -f /etc/shadow")
    assert result.category == R
    assert SECRET in result.marks


def test_redirect_makes_it_not_read() -> None:
    assert run("sshd -T > /tmp/x").category != R


def test_pipe_and_sudo_are_handled_like_other_reads() -> None:
    assert run("sshd -T | grep -i allowusers").category == R
    assert run("sudo sshd -T").category == R


def test_path_forms_follow_existing_rules() -> None:
    assert run("/usr/sbin/sshd -T").category == R
    assert run("/usr/sbin/sshd").category == C
    assert run("/usr/local/sbin/sshd -T").category == U
