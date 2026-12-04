"""入力待ちの分類（ADR-0011 決定1 の②・ADR-0012 決定2。REQ-35）：分類の順・取り違えない形・続きの入力・代替画面の数え方。"""

from __future__ import annotations

import pytest

from commandpilot.terminal.completion import (
    CONFIRM,
    CONTINUATION,
    FULLSCREEN,
    PAGER,
    PASSWORD,
    Waiting,
    classify_last_line,
)
from commandpilot.terminal.completion.alt_screen import AltScreenTracker

ESC = "\x1b"


@pytest.mark.parametrize(
    "line",
    ["Password:", "Password: ", "[sudo] password for user:", "Enter passphrase for key '/home/user/.ssh/id_ed25519':",
     "admin@192.0.2.10's password:"],
)
def test_passwords(line):
    assert classify_last_line(line) == Waiting(PASSWORD)


@pytest.mark.parametrize(
    "line",
    ["Proceed with reload? [confirm]", "Do you want to continue? [Y/n]", "Continue? [y/N] ", "Really? [y/n]",
     "Are you sure you want to continue connecting (yes/no)?", "Are you sure (yes/no/[fingerprint])? ",
     "Overwrite (yes/no):", "Destination filename [startup-config]?", "Address or name of remote host [192.0.2.10]?"],
)
def test_confirmations(line):
    assert classify_last_line(line) == Waiting(CONFIRM)


@pytest.mark.parametrize(
    ("line", "answer"),
    [(" --More-- ", " "), ("--More--", " "), ("-- More --", " "), ("--More-- (50%)", " "), ("-- more --", " "),
     ("(END)", "q"), ("(END) ", "q"), ("lines 1-23/58 (END)", "q")],
)
def test_pagers(line, answer):
    assert classify_last_line(line) == Waiting(PAGER, answer)


def test_the_colon_of_less_is_a_pager_only_in_the_alternate_screen():
    assert classify_last_line(":", in_alt_screen=True) == Waiting(PAGER, "q")
    assert classify_last_line(":") is None  # 代替画面でない行頭の : はページャにしない
    assert classify_last_line("title: notes") is None


def test_a_confirmation_is_never_taken_for_a_pager():
    """reload の [confirm] をページャと取り違えない（代替画面の中でも）。"""
    for alt in (False, True):
        assert classify_last_line("Proceed with reload? [confirm]", in_alt_screen=alt) == Waiting(CONFIRM)


def test_a_line_that_looks_like_a_password_and_a_confirmation_is_a_password():
    line = "Enter passphrase for key '/home/user/.ssh/id_rsa' (yes/no)? "
    assert classify_last_line(line) == Waiting(PASSWORD)
    both = "Password: [y/N]"
    assert classify_last_line(both + "Password:") == Waiting(PASSWORD)


def test_the_order_is_password_then_confirmation_then_pager_then_continuation_then_fullscreen():
    # パスワード > 確認の質問 > ページャ
    assert classify_last_line("--More-- Password:") == Waiting(PASSWORD)
    assert classify_last_line("--More-- [confirm]") == Waiting(CONFIRM)
    # ページャ > 続きの入力・全画面
    assert classify_last_line("(END)", in_alt_screen=True) == Waiting(PAGER, "q")
    assert classify_last_line(">", in_alt_screen=True) == Waiting(CONTINUATION)
    assert classify_last_line("anything", in_alt_screen=True) == Waiting(FULLSCREEN)
    assert classify_last_line("anything") is None


@pytest.mark.parametrize(
    "line",
    ["> ", ">", "quote>", "quote> ", "dquote> ", "bquote>", "cmdsubst>", "heredoc>", "pipe>", "cmdand>", "cmdor>",
     "for>", "while>", "if>", "then>", "else>", "elif>", "subsh>", "cursh>", "case>", "cmdsubst quote>",
     "for dquote>"],
)
def test_continuations(line):
    assert classify_last_line(line) == Waiting(CONTINUATION)


@pytest.mark.parametrize(
    "line",
    ["user>", "core-sw01>", "Switch>", "mysql>", "r1>", "quotes>", "dquote >", "> ls", "quote> x", ">>", "Enter choice 1-3 >>"],
)
def test_a_device_prompt_is_not_a_continuation(line):
    assert classify_last_line(line) is None


def test_a_full_screen_app_is_answered_with_a_kind_and_no_answer():
    got = classify_last_line('"/etc/hosts" 1L, 15B', in_alt_screen=True)
    assert got == Waiting(FULLSCREEN) and got.answer is None


def test_extra_passwords_and_extra_pagers_are_used():
    assert classify_last_line("Kennwort:") is None
    assert classify_last_line("Kennwort:", extra_passwords=["Kennwort:"]) == Waiting(PASSWORD)
    assert classify_last_line("Press any key to continue") is None
    assert classify_last_line("Press any key to continue", extra_pagers=["Press any key"]) == Waiting(PAGER, " ")
    # 足したパスワードの形は、足したページャより先に当てる
    assert classify_last_line("Press any key", extra_passwords=["any key"], extra_pagers=["any key"]) == Waiting(PASSWORD)


def test_the_answer_of_an_added_pager_is_always_space():
    assert classify_last_line("[more]", extra_pagers=["[more]"]).answer == " "


# ---- 形は terminal/prompts.py の1か所にある

def test_the_shapes_live_in_prompts_py_only():
    from pathlib import Path

    folder = Path(__file__).resolve().parents[3] / "src" / "commandpilot" / "terminal" / "completion"
    for path in folder.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        if path.name in {"prompt.py", "classify.py"}:  # prompt.py は写し（login question の形）。classify.py は見本の行（断る検査用）
            continue
        assert "[confirm]" not in text and "(?i)password" not in text, path.name
    classify_text = (folder / "classify.py").read_text(encoding="utf-8")
    assert "re.compile" not in classify_text  # classify.py は形を持たず、prompts.py の判定を呼ぶだけ


# ---- 代替画面の数え方（画面の部品と同じ番号：?47・?1047・?1049）

@pytest.mark.parametrize("number", [47, 1047, 1049])
def test_alternate_screen_enter_and_leave(number):
    tracker = AltScreenTracker()
    assert tracker.feed(f"{ESC}[?{number}h") is True and tracker.inside
    assert tracker.feed(f"{ESC}[?{number}l") is False and not tracker.inside


def test_other_modes_are_not_counted():
    tracker = AltScreenTracker()
    assert tracker.feed(f"{ESC}[?1048h{ESC}[?25h{ESC}[?2004h{ESC}[?1h") is False
    assert tracker.feed(f"{ESC}[1049h") is False  # ? の無い形は別の設定


def test_a_list_of_numbers_is_read():
    tracker = AltScreenTracker()
    assert tracker.feed(f"{ESC}[?1049;25h") is True
    assert tracker.feed(f"{ESC}[?25;1049l") is False
    assert tracker.feed(f"{ESC}[?1;47h") is True


def test_a_sequence_split_at_the_chunk_boundary_is_counted():
    whole = f"abc{ESC}[?1049hdef"
    for cut in range(1, len(whole)):
        tracker = AltScreenTracker()
        tracker.feed(whole[:cut])
        assert tracker.feed(whole[cut:]) is True, cut


def test_the_start_state_is_given_by_the_caller():
    tracker = AltScreenTracker(inside=True)
    assert tracker.inside is True
    assert tracker.feed("text") is True
    assert tracker.feed(f"{ESC}[?1049l") is False


def test_the_last_one_in_a_chunk_wins():
    tracker = AltScreenTracker()
    assert tracker.feed(f"{ESC}[?1049h{ESC}[?1049l{ESC}[?1049h") is True
