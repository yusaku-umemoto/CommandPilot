"""人が打った「実行された1行」の組み立て（REQ-92。flows/human_lines.py）。操作記録の「送った」の並びから、改行まで順につなぐ。値はすべて架空。"""

from __future__ import annotations

import json

import pytest

from commandpilot.flows import human_lines as hl


def events(*rows: tuple[str, str]) -> str:
    """(送った人, 文字) の並びを、操作記録の行にする。送った人が ``password`` なら、パスワードの入力の行。"""
    out = []
    for by, text in rows:
        if by == "password":
            out.append({"kind": "password_input", "by": "human"})
        elif by == "login":
            out.append({"kind": "login_send", "what": "password", "by": "auto"})
        else:
            out.append({"kind": "send", "by": by, "text": text})
    return "\n".join(json.dumps(row) for row in out)


def kinds(result: hl.Assembled) -> list[tuple[str, str]]:
    return [(line.kind, line.command) for line in result.lines]


def test_the_split_sends_are_joined_until_the_newline():
    result = hl.assemble(events(("human", "cat /etc/"), ("human", "shadow\r")))
    assert kinds(result) == [("plain", "cat /etc/shadow")] and not result.pending


def test_backspace_is_applied_after_joining():
    result = hl.assemble(events(("human", "cat /etc/shadoo"), ("human", "\x7fw\r")))
    assert kinds(result) == [("plain", "cat /etc/shadow")]


def test_keys_that_do_not_decide_the_line_are_echo_lines_with_what_can_be_checked():
    result = hl.assemble(events(("human", "cat /etc/sh\t\r"), ("human", "\x1b[A\r"), ("human", "ls \x1b[D\x1b[Dx\r"), ("human", "\x12shad\r")))
    assert [line.kind for line in result.lines] == ["echo"] * 4
    expects = [(line.expect.kind, line.expect.text) for line in result.lines]
    assert expects == [("prefix", "cat /etc/sh"), ("none", ""), ("exact", "lxs"), ("none", "")]


@pytest.mark.parametrize(
    "keys,expected",
    [
        ("abc", ("exact", "abc")),
        ("abd\x7fc", ("exact", "abc")),
        ("ac\x1b[Db", ("exact", "abc")),
        ("bc\x1b[Ha", ("exact", "abc")),
        ("ab\x1b[Hc\x1b[F", ("exact", "cab")),
        ("abcd\x1b[D\x1b[3~", ("exact", "abc")),
        ("bc\x01a", ("exact", "abc")),
        ("ac\x02b\x06", ("exact", "abc")),
        ("ab\x05c", ("exact", "abc")),
        ("ab\x1bOHc", ("exact", "cab")),
        ("abc\t", ("prefix", "abc")),
        ("ab\x1b[D\tc", ("prefix", "a")),
        ("\x1b[A", ("none", "")),
        ("\x1b[1;5C", ("none", "")),
        ("ab\x12", ("none", "")),
        ("ab\x0b", ("none", "")),
    ],
)
def test_the_expected_echo_of_the_line_editing_keys(keys, expected):
    result = hl.expected_echo(keys)
    assert (result.kind, result.text) == expected


def test_a_cancelled_line_is_not_a_command_and_a_password_drops_the_pending_text():
    result = hl.assemble(events(("human", "cat /etc/shadow\x03"), ("human", "ab"), ("password", ""), ("human", "uname\r")))
    assert kinds(result) == [("password", ""), ("plain", "uname")]
    assert not result.pending


def test_the_typed_password_never_appears():
    result = hl.assemble(events(("human", "su -\r"), ("password", ""), ("human", "id\r")))
    assert kinds(result) == [("plain", "su -"), ("password", ""), ("plain", "id")]
    assert "hunter2" not in repr(result)


def test_paste_and_registered_lines_are_joined_in_order_and_split_by_the_newlines():
    result = hl.assemble(events(("paste", "a\r\nb\r\n"), ("registered", "uname -a\r"), ("human", "id\n")))
    assert kinds(result) == [("plain", "a"), ("plain", "b"), ("plain", "uname -a"), ("plain", "id")]


def test_a_line_typed_before_the_turn_is_unverified_and_the_next_line_is_not():
    result = hl.assemble(events(("human", "shadow\r"), ("human", "uname\r")), pending_before=True)
    assert kinds(result) == [("unsure", ""), ("plain", "uname")]


def test_a_line_not_finished_at_the_end_is_an_unverified_last_line():
    result = hl.assemble(events(("human", "uname\r"), ("human", "cat /etc/sh")))
    assert kinds(result) == [("plain", "uname"), ("unsure", "")] and result.pending


def test_an_ai_send_in_the_middle_of_a_human_line_makes_the_line_unverified():
    result = hl.assemble(events(("human", "cat /etc/"), ("ai", "q"), ("human", "shadow\r"), ("human", "id\r")))
    assert kinds(result) == [("unsure", ""), ("plain", "id")]


def test_a_complete_ai_line_is_not_a_human_command():
    result = hl.assemble(events(("ai", "df -h\r"), ("human", "id\r")))
    assert kinds(result) == [("plain", "id")]


@pytest.mark.parametrize(
    "lines",
    [
        ["cat /etc/sha\\\r", "dow\r"],
        ['echo "a\r', 'b"\r'],
        ["ls |\r", "wc\r"],
        ["true &&\r", "id\r"],
        ["for f in 1; do\r", "id\r", "done\r"],
        ["if true; then\r", "id\r", "fi\r"],
        ["while false; do\r", "id\r", "done\r"],
        ["case x in\r", "x) id;;\r", "esac\r"],
        ["{\r", "id\r", "}\r"],
        ["f() {\r", "id\r", "}\r"],
        ["function f {\r", "id\r", "}\r"],
        ["echo `date\r", "`\r"],
        ["(\r", "id\r", ")\r"],
        ["cat <<EOF\r", "line\r", "EOF\r"],
        ["cat <<'EOF'\r", "line\r", "EOF\r"],
    ],
)
def test_a_line_with_a_continuation_is_one_unverified_line(lines):
    result = hl.assemble(events(*(("human", line) for line in lines)), pending_before=False)
    assert kinds(result) == [("unsure", "")] and not result.pending


@pytest.mark.parametrize("line", ["!!\r", "!cat\r", "^old^new\r", "sudo !!\r"])
def test_history_expansion_is_unverified(line):
    assert kinds(hl.assemble(events(("human", line)))) == [("unsure", "")]


@pytest.mark.parametrize("line", ["echo hi!\r", "echo a != b\r", "cat <<< hi\r", "echo 'a b'\r", 'echo "a b"\r'])
def test_ordinary_lines_stay_plain(line):
    assert [item.kind for item in hl.assemble(events(("human", line))).lines] == ["plain"]


@pytest.mark.parametrize("keys", ["\x0f", "ls\x0f\r", "\x18\x05"])
def test_keys_that_run_the_line_or_open_an_editor_are_unverified(keys):
    result = hl.assemble(events(("human", keys + "\r")))
    assert [line.kind for line in result.lines] == ["unsure"]


def test_a_broken_log_is_reported():
    rows = [{"kind": "log_paused", "start": "x", "end": "y"}]
    assert hl.assemble("\n".join(json.dumps(row) for row in rows)).broken


@pytest.mark.parametrize(
    "text,more",
    [
        ("echo hi", False),
        ("echo hi\\", True),
        ("echo hi\\\\", False),
        ("echo 'it", True),
        ('echo "a', True),
        ("echo a |", True),
        ("echo a ||", True),
        ("a &&", True),
        ("echo $(date)", False),
        ("echo $(date", True),
        ("for i in 1; do echo; done", False),
        ("if true; then echo; fi", False),
        ("echo if for while", False),
        ("echo ';'", False),
        ("f() {", True),
        ("function f {", True),
        ("f() { id; }", False),
        ("echo {a,b}", False),
        ("echo `date", True),
        ("echo `date`", False),
    ],
)
def test_the_shapes_that_need_more_lines(text, more):
    assert hl.needs_more(text) is more
