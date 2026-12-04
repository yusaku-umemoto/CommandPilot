"""終わりの目印（ADR-0011 決定2・3。REQ-35）：付ける文字・合図の見つけ方・付けない場合。"""

from __future__ import annotations

import re

import pytest

from commandpilot.terminal.completion import MarkerScanner, new_marker_id, prepare, skip_reason
from commandpilot.terminal.completion import marker as marker_module

ESC = "\x1b"
BEL = "\x07"


def signal(marker_id: str, code: int, end: str = BEL) -> str:
    return f"{ESC}]7701;commandpilot-end;{marker_id};{code}{end}"


def fixed(marker_id: str = "1a2b3c4d"):
    return lambda: marker_id


# ---- 付ける文字

def test_the_sent_text_has_the_decided_form():
    got = prepare("systemctl status nginx", id_factory=fixed("1a2b3c4d"))
    assert got.text == "systemctl status nginx ; printf '\\033]7701;commandpilot-end;1a2b3c4d;%d\\007' $?"
    assert got.marker_id == "1a2b3c4d" and got.skip_reason is None and got.shell_change is False
    assert "\n" not in got.text  # Enter を含まない（送るのは呼ぶ側）


def test_the_number_is_made_for_each_send_and_is_eight_hex_digits():
    numbers = {prepare("true").marker_id for _ in range(50)}
    assert len(numbers) == 50
    for number in numbers:
        assert re.fullmatch(r"[0-9a-f]{8}", number)
    assert re.fullmatch(r"[0-9a-f]{8}", new_marker_id())


def test_the_id_factory_is_called_once_per_send_and_only_when_a_marker_is_added():
    calls = []

    def factory():
        calls.append(1)
        return "aaaaaaaa"

    prepare("true", id_factory=factory)
    prepare("sudo -i", id_factory=factory)
    prepare("echo a # b", id_factory=factory)
    assert len(calls) == 1


def test_surrounding_whitespace_and_a_trailing_newline_are_not_sent_twice():
    assert prepare("  true \n", id_factory=fixed()).text.startswith("true ; printf")


# ---- 付けない場合（依頼書の6つ。ほかに付けると壊れる形）

@pytest.mark.parametrize(
    ("command", "options", "reason"),
    [
        ("true", {"use_marker": False}, marker_module.SKIP_DISABLED),  # 機器ごとに「目印を使わない」
        ("true", {"shell": "fish"}, marker_module.SKIP_SHELL),  # シェルの種類が対象外
        ("true", {"shell": None}, marker_module.SKIP_SHELL),  # 分からないときは付けない
        ("true", {"shell": "powershell"}, marker_module.SKIP_SHELL),
        ("sudo -i", {}, marker_module.SKIP_SHELL_CHANGE),  # シェルが変わるコマンド
        ("ls -l  # 一覧", {}, marker_module.SKIP_COMMENT),  # 行末にコメント
        ("ls -l #", {}, marker_module.SKIP_COMMENT),
        ("echo a;# x", {}, marker_module.SKIP_COMMENT),
        ("ls -l \\", {}, marker_module.SKIP_BACKSLASH),  # 行末が \
        ("sleep 100 &", {}, marker_module.SKIP_BACKGROUND),  # 行末が &
        ("a && b &&", {}, marker_module.SKIP_BACKGROUND),
        ("cat <<EOF", {}, marker_module.SKIP_HEREDOC),  # ヒアドキュメント
        ("cat << 'EOF'", {}, marker_module.SKIP_HEREDOC),
        ("", {}, marker_module.SKIP_EMPTY),  # 付けると壊れる形
        ("   ", {}, marker_module.SKIP_EMPTY),
        ("echo a\necho b", {}, marker_module.SKIP_MULTILINE),
        ('echo "abc', {}, marker_module.SKIP_UNCLOSED_QUOTE),
        ("echo 'abc", {}, marker_module.SKIP_UNCLOSED_QUOTE),
        ("ls |", {}, marker_module.SKIP_SEPARATOR),
        ("ls ;", {}, marker_module.SKIP_SEPARATOR),
    ],
)
def test_the_marker_is_not_added(command, options, reason):
    assert skip_reason(command, **options) == reason
    got = prepare(command, **options)
    assert got.marker_id is None and got.skip_reason == reason
    assert got.text == command.strip()  # 付けないときは、送る文字は元のまま
    assert "commandpilot-end" not in got.text


@pytest.mark.parametrize("shell", ["bash", "zsh", "sh", "busybox", "BusyBox", "BASH", " zsh "])
def test_the_four_shell_kinds_get_a_marker(shell):
    assert skip_reason("true", shell=shell) is None


def test_the_default_shell_is_bash():
    assert skip_reason("true") is None


def test_a_hash_inside_a_word_or_a_quote_is_not_a_comment():
    """標準の語分け（shlex）は a#b の途中の # もコメントとして扱い、bash と違う。自前で、語の頭の # だけを見る。"""
    for command in ("echo a#b", "echo 'a # b'", 'echo "a # b"', "echo $#", "echo ${#PATH}", "git log --oneline #5-not"):
        expected = marker_module.SKIP_COMMENT if command.endswith("#5-not") else None
        assert skip_reason(command) == expected, command
    assert skip_reason("echo a#b") is None
    assert skip_reason("echo \\# not a comment") is None


def test_extra_shell_change_commands_are_respected():
    assert skip_reason("kubectl debug node/x -it") is None
    assert skip_reason("kubectl debug node/x -it", extra_shell_change=["kubectl debug"]) == marker_module.SKIP_SHELL_CHANGE


# ---- 合図の見つけ方

def test_the_own_signal_gives_the_exit_code_and_is_removed_from_the_text():
    scanner = MarkerScanner("1a2b3c4d")
    got = scanner.feed(f"out\r\n{signal('1a2b3c4d', 3)}user@host:~$ ")
    assert got.exit_code == 3 and got.text == "out\r\nuser@host:~$ " and got.found_at == len("out\r\n")


@pytest.mark.parametrize("code", [0, 1, 2, 127, 255])
def test_exit_codes_are_read(code):
    got = MarkerScanner("1a2b3c4d").feed(signal("1a2b3c4d", code))
    assert got.exit_code == code and got.text == ""


@pytest.mark.parametrize("end", [BEL, ESC + "\\"])
def test_both_endings_of_the_signal_are_accepted(end):
    got = MarkerScanner("1a2b3c4d").feed("a" + signal("1a2b3c4d", 4, end) + "b")
    assert got.exit_code == 4 and got.text == "ab"


def test_a_signal_with_another_number_is_ignored_but_removed_from_the_text():
    scanner = MarkerScanner("1a2b3c4d")
    got = scanner.feed(f"a{signal('deadbeef', 9)}b")
    assert got.exit_code is None and got.found_at is None and got.text == "ab"
    later = scanner.feed(signal("1a2b3c4d", 0))
    assert later.exit_code == 0


def test_the_first_own_signal_wins():
    got = MarkerScanner("1a2b3c4d").feed(signal("1a2b3c4d", 1) + signal("1a2b3c4d", 2))
    assert got.exit_code == 1


def test_a_scanner_without_a_number_only_removes_signals():
    got = MarkerScanner(None).feed("x" + signal("1a2b3c4d", 0) + "y")
    assert got.exit_code is None and got.text == "xy"


def test_the_number_is_compared_ignoring_case():
    assert MarkerScanner("ABCDEF01").feed(signal("abcdef01", 0)).exit_code == 0


def test_a_signal_split_at_the_chunk_boundary_is_found():
    whole = f"out\r\n{signal('1a2b3c4d', 7)}user@host:~$ "
    for cut in range(1, len(whole)):
        scanner = MarkerScanner("1a2b3c4d")
        first = scanner.feed(whole[:cut])
        second = scanner.feed(whole[cut:])
        assert first.exit_code is None or second.exit_code is None
        assert (first.exit_code if first.exit_code is not None else second.exit_code) == 7, cut
        assert first.text + second.text == "out\r\nuser@host:~$ ", cut


def test_a_signal_cut_into_single_characters_is_found():
    whole = f"ab{signal('1a2b3c4d', 12)}cd"
    scanner = MarkerScanner("1a2b3c4d")
    results = [scanner.feed(char) for char in whole]
    assert [r.exit_code for r in results if r.exit_code is not None] == [12]
    assert "".join(r.text for r in results) + scanner.flush() == "abcd"


def test_the_held_text_is_returned_when_the_stream_ends():
    scanner = MarkerScanner("1a2b3c4d")
    first = scanner.feed("abc" + ESC + "]7701;commandp")
    assert first.text == "abc" and scanner.held == ESC + "]7701;commandp"
    assert scanner.flush() == ESC + "]7701;commandp" and scanner.held == ""
    assert scanner.flush() == ""


def test_other_escape_sequences_are_not_held_back():
    scanner = MarkerScanner("1a2b3c4d")
    assert scanner.feed("a\x1b[31mred\x1b[0m").text == "a\x1b[31mred\x1b[0m"
    assert scanner.held == ""
    assert scanner.feed("\x1b]0;title\x07").text == "\x1b]0;title\x07"


def test_held_text_that_turns_out_not_to_be_a_signal_is_released_with_the_next_chunk():
    scanner = MarkerScanner("1a2b3c4d")
    assert scanner.feed("a" + ESC + "]7701;comm").text == "a"
    assert scanner.feed("XYZ").text == ESC + "]7701;commXYZ"


def test_at_most_sixty_four_characters_are_held():
    scanner = MarkerScanner("1a2b3c4d")
    scanner.feed("x" * 200 + ESC + "]7701;commandpilot-end;1a2b3c4d;12")
    assert 0 < len(scanner.held) <= 64


def test_the_echo_of_the_command_is_not_taken_for_a_signal():
    """エコーの行の \\033 は文字の並び（バックスラッシュ・0・3・3）で、本物の ESC ではない。"""
    echo = prepare("true", id_factory=fixed("1a2b3c4d")).text
    assert "commandpilot-end" in echo
    got = MarkerScanner("1a2b3c4d").feed(echo + "\r\n")
    assert got.exit_code is None and got.text == echo + "\r\n"


def test_a_signal_with_too_many_digits_or_a_wrong_form_is_not_a_signal():
    scanner = MarkerScanner("1a2b3c4d")
    for text in (
        f"{ESC}]7701;commandpilot-end;1a2b3c4d;1234{BEL}",
        f"{ESC}]7701;commandpilot-end;1a2b3c4d;{BEL}",
        f"{ESC}]7701;commandpilot-end;1a2b3c4d;x{BEL}",
        f"{ESC}]7702;commandpilot-end;1a2b3c4d;0{BEL}",
    ):
        assert scanner.feed(text).exit_code is None
        scanner.flush()
