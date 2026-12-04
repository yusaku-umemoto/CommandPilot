"""2>/dev/null・2>&1 を読み取りのまま許す（ADR-0014 注記。REQ-41）。許すのはこの2つの形（2> /dev/null の空白を含む）だけ。

許さない形（ほかのリダイレクト・引用符やブレースを使った形）が読み取りにならないことは test_bypass.py の表で確かめる。値はすべて架空。
"""

from __future__ import annotations

import pytest

from tests.safety.classify.support import D, NEVER, R, SECRET, U, run

READ_WITH_STDERR = [
    "ls /x 2>/dev/null",
    "ls /x 2> /dev/null",
    "ls /x 2>\t/dev/null",
    "systemctl status x 2>&1 | head",
    "journalctl -u x -n 50 --no-pager 2>&1 | grep err",
    "find /var/log -name '*.gz' 2>/dev/null",
    # 行のどこにあってもよい
    "2>/dev/null ls /x",
    "ls 2>/dev/null /x",
    # パイプの右の段にあってもよい
    "dmesg | grep x 2>/dev/null",
    "dmesg 2>&1 | grep x 2>/dev/null",
    # つないだ行の各部分にあってもよい
    "ls /x 2>/dev/null && ls /y 2>&1",
    "ls /x 2>/dev/null; ls /y 2>&1",
]


@pytest.mark.parametrize("line", READ_WITH_STDERR)
def test_stderr_to_dev_null_or_into_stdout_stays_a_read(line):
    result = run(line)
    assert result.category is R, [r.text for r in result.reasons]
    assert result.marks == (), result.marks


@pytest.mark.parametrize("line", ["ls /x 2>/dev/null", "ls /x 2> /dev/null", "ls /x 2>&1"])
def test_the_reason_says_the_redirect_was_not_counted(line):
    result = run(line)
    reasons = [r for r in result.reasons if "記号に数えません" in r.text]
    assert len(reasons) == 1 and reasons[0].source == "パーツ"
    assert "2>" in reasons[0].text


@pytest.mark.parametrize(
    "line",
    [
        "cat /etc/shadow 2>/dev/null",
        "rm -rf /x 2>/dev/null",
        "tail -f x 2>&1",
        "cat /etc/shadow 2> /dev/null",
        "cat /etc/shadow 2>&1 | head",
        "tail -f x 2>/dev/null | grep err",
    ],
)
def test_the_category_and_marks_are_the_same_as_without_the_redirect(line):
    plain = line.replace(" 2> /dev/null", "").replace(" 2>/dev/null", "").replace(" 2>&1", "")
    assert plain != line
    with_redirect, without = run(line), run(plain)
    assert (with_redirect.category, with_redirect.marks) == (without.category, without.marks), line


def test_the_named_examples_keep_their_category_and_marks():
    shadow = run("cat /etc/shadow 2>/dev/null")
    assert shadow.category is R and shadow.marks == (SECRET,)
    assert run("rm -rf /x 2>/dev/null").category is D
    follow = run("tail -f x 2>&1")
    assert follow.category is R and follow.marks == (NEVER,)
    assert follow.never_ends_examples == run("tail -f x").never_ends_examples


def test_a_line_of_only_the_allowed_redirect_is_unknown_like_a_line_with_no_command():
    for line in ("2>/dev/null", "2>&1", "2>/dev/null 2>&1"):
        result = run(line)
        assert result.category is U, line
        assert any("記号に数えません" in r.text for r in result.reasons), line


def test_an_allowed_redirect_next_to_a_danger_or_a_change_does_not_hide_it():
    assert run("ls 2>/dev/null; reboot").category is D
    assert run("ls /x 2>/dev/null | tee /tmp/x").category.value != "read"
