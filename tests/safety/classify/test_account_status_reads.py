"""`passwd -S`・`chage -l`・`namei` は読み取り（決定者の決定 2026-11-19。REQ-53）。ほかのオプションが付けば変更のまま。値はすべて架空。"""

from __future__ import annotations

import pytest

from tests.safety.classify.support import C, R, SECRET, run


@pytest.mark.parametrize(
    "line",
    [
        "passwd -S labuser",
        "passwd --status labuser",
        "passwd -S",
        "chage -l labuser",
        "chage --list labuser",
        "namei /etc/app/app.conf",
        "namei -l /srv/web/public",
        "namei -lm /var/log/app",
    ],
)
def test_account_status_and_namei_are_read(line: str) -> None:
    assert run(line).category == R


@pytest.mark.parametrize(
    "line",
    [
        "passwd",
        "passwd labuser",
        "passwd -d labuser",
        "passwd -S -d labuser",
        "passwd -l labuser",
        "passwd -S -a",
        "chage labuser",
        "chage -M 90 labuser",
        "chage -l -M 90 labuser",
        "chage -l",
        "passwd -Sa",
        "chage -li labuser",
        "passwd --stat labuser",
        "chage --li labuser",
        "passwd -S a b",
        "chage -l a b",
    ],
)
def test_other_forms_stay_change_not_unknown(line: str) -> None:
    assert run(line).category == C


def test_namei_on_secret_file_gets_secret_mark() -> None:
    result = run("namei -l /etc/shadow")
    assert result.category == R
    assert SECRET in result.marks


def test_redirect_makes_it_not_read() -> None:
    assert run("chage -l labuser > /tmp/x").category != R


def test_pipe_and_sudo_are_handled_like_other_reads() -> None:
    assert run("passwd -S labuser | grep P").category == R
    assert run("sudo passwd -S labuser").category == R
