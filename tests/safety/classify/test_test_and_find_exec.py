"""test と、中身を出さない読むだけのコマンドを後ろに付けた find -exec は読み取り（決定者の決定 2026-11-20。実験室 EXP-0030）。値はすべて架空。"""

from __future__ import annotations

import pytest

from tests.safety.classify.support import R, SECRET, run


@pytest.mark.parametrize(
    "line",
    [
        "test -e /etc/app/app.conf",
        "test -r /srv/web/key.pem && echo readable || echo no",
        "find /etc/cron.d -type f -exec ls -la {} \\;",
        "find /var/log -name '*.log' -exec stat {} +",
        "find /srv -type f -execdir md5sum {} \\;",
        "find /var/lib/app -exec du -sh {} \\; -exec file {} \\;",
    ],
)
def test_read_forms(line: str) -> None:
    assert run(line).category == R, line


@pytest.mark.parametrize(
    "line",
    [
        "find /etc -name shadow -exec cat {} \\;",  # 中身を出すコマンドは、見つけたファイルが秘密か分からないので外す
        "find /var/log -exec tail -n 50 {} \\;",
        "find /etc -exec grep -l root {} +",
        "find /tmp -exec rm {} \\;",
        "find . -exec sh -c 'ls {}' \\;",
        "find . -ok ls {} \\;",
        "find . -exec ls {} \\; -delete",
        "find . -exec ls {} \\; -fprint /tmp/out",
        "find . -exec ls {} \\; -exec rm {} \\;",
        "find . -exec ls",  # 終わりの印が無い
        "find . -exec ls '{};echo' \\;",
    ],
)
def test_other_forms_are_not_read(line: str) -> None:
    assert run(line).category != R, line


def test_a_redirect_still_makes_it_not_read() -> None:
    assert run("find . -exec ls {} \\; > /tmp/x").category != R


def test_test_on_a_secret_file_gets_the_mark() -> None:
    result = run("test -e /etc/shadow")
    assert result.category == R and SECRET in result.marks
