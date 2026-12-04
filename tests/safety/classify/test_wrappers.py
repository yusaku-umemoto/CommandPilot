"""前に付くもの：sudo・timeout・env・nice・ionice・stdbuf・「名前=値」（ADR-0014 決定2。決定者の決定2。REQ-36）。"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify.lexer import parse
from commandpilot.safety.classify.wrappers import MAX_DEPTH, unwrap
from tests.safety.classify.support import C, D, NEVER, R, U, run


def _words(line: str):
    return parse(line).pipelines[0].stages[0].words


# ---- sudo ----


@pytest.mark.parametrize(
    ("line", "category"),
    [
        ("sudo cat /var/log/messages", R),
        ("sudo -n ss -tlnp", R),
        ("sudo --non-interactive ss -tlnp", R),
        ("sudo -n -- ss -tlnp", R),
        ("sudo -- ss -tlnp", R),
        ("sudo systemctl restart x", C),
        ("sudo -n systemctl restart x", C),
        ("sudo rm -rf /var", D),
        ("sudo -n rm -rf /var", D),
        ("sudo foo", U),
        ("sudo sudo cat f", R),
    ],
)
def test_sudo_without_options_and_sudo_n_are_classified_by_the_command_after_it(line, category):
    assert run(line).category is category, [r.text for r in run(line).reasons]


@pytest.mark.parametrize("line", ["sudo -u x cmd", "sudo -u root cat f", "sudo -E cat f", "sudo -l", "sudo -H cat f", "sudo --user=x cat f", "sudo -nu x cat f", "sudo", "sudo -n"])
def test_sudo_with_other_options_or_nothing_is_unknown_and_the_shell_is_not_changed(line):
    result = run(line)
    assert result.category is U
    assert result.shell_changes is False


@pytest.mark.parametrize("line", ["sudo -i", "sudo -s", "sudo su", "sudo su -", "sudo --login", "sudo --shell", "sudo -n su", "sudo /usr/bin/su", "sudo -i ls"])
def test_sudo_that_changes_the_shell_is_unknown_and_says_so(line):
    result = run(line)
    assert result.category is U
    assert result.shell_changes is True
    assert any("シェルが変わる" in reason.text for reason in result.reasons)


def test_a_normal_line_does_not_change_the_shell():
    assert run("sudo cat f").shell_changes is False
    assert run("ls").shell_changes is False


def test_sudo_keeps_the_marks_of_the_command_after_it():
    assert NEVER in run("sudo tail -f x").marks
    assert run("sudo -n cat /etc/shadow").marks


def test_even_when_sudo_cannot_be_unwrapped_the_marks_of_the_words_are_not_missed():
    result = run("sudo -u x tail -f x")
    assert result.category is U and NEVER in result.marks


# ---- timeout ----


@pytest.mark.parametrize(
    ("line", "category"),
    [
        ("timeout 5 rm -rf /", D),
        ("timeout 10 ping 192.0.2.1", R),
        ("timeout -s KILL 5 cat f", R),
        ("timeout --signal=KILL 5 cat f", R),
        ("timeout -k 2 5 cat f", R),
        ("timeout --kill-after=2 5 cat f", R),
        ("timeout --preserve-status 5 cat f", R),
        ("timeout --foreground -v 5 cat f", R),
        ("timeout 1.5 cat f", R),
        ("timeout 2m cat f", R),
        ("timeout 5 systemctl restart x", C),
        ("timeout -- 5 cat f", R),
    ],
)
def test_timeout_is_classified_by_the_command_after_it(line, category):
    assert run(line).category is category, [r.text for r in run(line).reasons]


@pytest.mark.parametrize("line", ["timeout", "timeout 5", "timeout abc cat f", "timeout -x 5 cat f", "timeout -s"])
def test_a_broken_timeout_is_unknown(line):
    assert run(line).category is U


def test_timeout_removes_the_never_ends_mark_only_for_a_real_time():
    assert NEVER not in run("timeout 10 tail -f x").marks
    assert NEVER not in run("timeout 0.5 tail -f x").marks
    assert NEVER in run("timeout 0 tail -f x").marks
    assert NEVER in run("timeout 0.0s tail -f x").marks
    assert NEVER in run("tail -f x").marks


# ---- env・nice・ionice・stdbuf・名前=値 ----


@pytest.mark.parametrize(
    ("line", "category"),
    [
        ("env", R),
        ("env -i", R),
        ("env FOO=1", R),
        ("env rm -rf /", D),
        ("env FOO=1 cat f", U),
        ("env -i FOO=1 cat f", U),
        ("env -u FOO cat f", U),
        ("env -- cat f", U),
        ("env FOO=1 systemctl restart x", U),
        ("nice cat f", U),
        ("nice -n 10 cat f", U),
        ("nice -n10 cat f", U),
        ("nice -10 cat f", U),
        ("nice --adjustment=5 cat f", U),
        ("nice", R),
        ("nice -n 5 rm -rf /", D),
        ("ionice cat f", U),
        ("ionice -c 3 cat f", U),
        ("ionice -c3 -n 7 cat f", U),
        ("ionice -t cat f", U),
        ("ionice", R),
        ("stdbuf -oL cat f", U),
        ("stdbuf -o L cat f", U),
        ("stdbuf --output=L cat f", U),
        ("stdbuf -i0 -o0 -e0 cat f", U),
        ("stdbuf -oL rm -rf /", D),
        ("LANG=C ls", R),
        ("LANG=C LC_ALL=C ls", R),
        ("FOO=1 rm -rf /", D),
        ("sudo env FOO=1 cat f", U),
        ("nice sudo -n cat f", U),
        ("timeout 5 nice -n 5 env FOO=1 cat f", U),
    ],
)
def test_env_nice_ionice_stdbuf_and_assignments_are_classified_by_the_command_after_them(line, category):
    assert run(line).category is category, [r.text for r in run(line).reasons]


@pytest.mark.parametrize(
    "line",
    [
        "env -S 'ls -l'",
        "env -C /tmp ls",
        "ionice -p 123",
        "ionice -c",
        "stdbuf -x cat f",
        "nice -x cat f",
        "stdbuf",
        "FOO=1",
        "PATH=/tmp ls",
        "LD_PRELOAD=x ls",
        "LD_LIBRARY_PATH=/tmp ls",
        "BASH_ENV=x ls",
        "ENV=x ls",
        "env PATH=/tmp ls",
        "env LD_PRELOAD=x ls",
        "DYLD_INSERT_LIBRARIES=x ls",
        "IFS=x ls",
    ],
)
def test_forms_that_change_how_the_command_runs_are_unknown(line):
    assert run(line).category is U, [r.text for r in run(line).reasons]


def test_nesting_up_to_eight_levels_is_unwrapped_and_deeper_is_unknown():
    deep_ok = "nice " * (MAX_DEPTH) + "cat f"
    deep_ng = "nice " * (MAX_DEPTH + 1) + "cat f"
    assert unwrap(_words(deep_ok)).unknown is None
    assert unwrap(_words(deep_ng)).unknown is not None
    assert run(deep_ok).category is U  # nice は中身の見えない実行の前置き（下限が「わからない」。REQ-38）
    assert run(deep_ng).category is U


def test_every_unwrapped_step_leaves_a_reason():
    result = run("sudo -n timeout 5 env FOO=1 nice -n 5 cat f")
    texts = [reason.text for reason in result.reasons if reason.section == "前に付くもの"]
    assert len(texts) == 4
    assert any("sudo" in text for text in texts) and any("timeout" in text for text in texts)
    assert any("env" in text for text in texts) and any("nice" in text for text in texts)


def test_a_wrapper_with_a_path_is_still_a_wrapper():
    assert run("/usr/bin/env cat f").category is U  # env は中身の見えない実行の前置き（REQ-38）
    assert run("/usr/bin/sudo -n rm -rf /").category is D
