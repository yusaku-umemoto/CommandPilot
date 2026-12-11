"""読めない行の中の危険（決定者 2026-12-09）。

語に分けられない行や、前に付く変数で何が動くか決められない行は「分類不明」になる。そのままだと、承認モードが自動で「分類不明」の承認を切っていると、
中の ``rm -rf /`` などが OK なしで送られる。記号で粗く区切った部分のどこかが危険なら、行を危険にする。
"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify.classifier import ROUGH_SECTION
from tests.safety.classify.support import D, R, U, run

DANGER_LINES = [
    "rm -rf / ; echo ${x",  # ${ が閉じていない
    "echo 'rm -rf /",  # 引用符が閉じていない
    "rm -rf /; echo `x",  # バッククォートが閉じていない
    "cat ${x:-<(reboot)}",  # プロセス置換
    "echo 'rm' -rf /tmp/a ; echo ${",  # 引用符でつないだ語
    "r\\m -rf / ; echo ${x",  # \ でつないだ語
    "reboot\x01",  # 制御文字
    "PAGER='sh -c reboot' journalctl -u sshd",  # 前に付く変数で別のコマンドが動く
    "LD_PRELOAD=/tmp/x.so shutdown -h now",
    "PATH=/tmp:/usr/bin mkfs.ext4 /dev/sda1",
]

STILL_UNKNOWN = [
    "echo hi; echo ${x",  # 危険な部分が無い
    "cat /etc/hostname ${",
    "rm /tmp/a ; echo ${x",  # rm だけ（-r が無い）は一覧の条件で危険にならない
    "PAGER='less -R' systemctl status sshd",
    "LD_PRELOAD=/tmp/x.so cat /etc/hostname",
    "echo \"${x:-'}\"; echo hi",
]


@pytest.mark.parametrize("line", DANGER_LINES)
def test_unreadable_line_with_a_dangerous_part_is_danger(line):
    result = run(line)
    assert result.category is D, line
    assert any(reason.section == ROUGH_SECTION for reason in result.reasons), line


@pytest.mark.parametrize("line", STILL_UNKNOWN)
def test_unreadable_line_without_a_dangerous_part_stays_unknown(line):
    result = run(line)
    assert result.category is U, line
    assert not any(reason.section == ROUGH_SECTION for reason in result.reasons), line


def test_readable_lines_are_not_touched():
    # 読める行は今までどおり（粗く区切る決まりは通らない）
    assert run("echo rm -rf /").category is R
    assert run("cat /etc/hostname").category is R
    assert not any(reason.section == ROUGH_SECTION for reason in run("rm -rf /").reasons)


def test_rough_parts_use_the_list_conditions():
    # 粗く区切った部分も、ふつうの決まりで分類する（一覧の条件がそのまま効く。rm は -r が付けば危険）
    assert run("rm -r /tmp/a ; echo ${x").category is D
