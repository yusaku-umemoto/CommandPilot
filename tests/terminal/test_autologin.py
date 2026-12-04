"""自動ログインの判断の部品（terminal/autologin.py。REQ-23）。画面にも時計にも触れない。時計は偽物で進める。値はすべて架空。"""

from __future__ import annotations

import pytest

from commandpilot.settings.devices.model import login_pattern_regex
from commandpilot.terminal.autologin import (
    BUILTIN_PASSWORD_PATTERNS,
    BUILTIN_USERNAME_PATTERNS,
    MESSAGE_NO_CUE,
    MESSAGE_NO_PASSWORD,
    MESSAGE_NO_USERNAME,
    MESSAGE_REPEATED,
    NOTICE_NO_CUE,
    NOTICE_NO_PASSWORD,
    NOTICE_NO_PASSWORD_CUE,
    NOTICE_NO_USERNAME,
    NOTICE_REPEATED,
    AutoLogin,
    classify_line,
    compile_cues,
    cue_regex,
)


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def make(clock: Clock | None = None, **options) -> tuple[AutoLogin, Clock]:
    clock = clock or Clock()
    options.setdefault("can_send_username", True)
    options.setdefault("can_send_password", True)
    return AutoLogin(clock=clock, **options), clock


def send_of(action) -> str:
    assert action is not None and action.kind == "send", action
    return action.what


# ---- ふつうの順番 ----


def test_login_then_password_are_sent_in_that_order():
    login, _clock = make()
    assert send_of(login.observe("switch01 login: ", 1)) == "username"
    assert login.observe("switch01 login: ", 1) is None  # 送った直後（改行が届くまで）は数えない
    assert send_of(login.observe("Password: ", 2)) == "password"
    assert login.sent_username and login.sent_password


@pytest.mark.parametrize("line", ["login:", "LOGIN:", "Login :", "login: ", "login:   ", "Username:", "User Name:", "user name:", "User:",
                                  "Username：", "ユーザー名:", "ログイン:"])
def test_username_cues_are_found_regardless_of_trailing_space_case_and_full_width_colon(line: str):
    login, _clock = make()
    assert send_of(login.observe(line, 1)) == "username"


@pytest.mark.parametrize("line", ["Password:", "password: ", "PASSWORD:", "Password :", "パスワード:", "パスワード：", "Password：",
                                  "secret:", "Enter passphrase:", "key:"])
def test_password_cues_are_found_regardless_of_trailing_space_case_and_full_width_colon(line: str):
    login, _clock = make()
    assert send_of(login.observe(line, 1)) == "password"


def test_a_password_cue_without_a_username_cue_is_enough():
    login, _clock = make()
    assert send_of(login.observe("Password:", 1)) == "password"


# ---- 文の途中・バナー ----


@pytest.mark.parametrize("line", [
    "Welcome. Enter your Password: to continue",
    "Please type the Password: then press Enter",
    "Last login: Mon Nov 16 10:00:00 2026",
    "Do not share your Password: it is secret!",
    "Superuser: root",
    "switch01#",
    "",
])
def test_a_line_that_does_not_end_in_a_cue_is_not_answered(line: str):
    login, _clock = make()
    assert login.observe(line, 1) is None
    assert not login.sent_username and not login.sent_password


def test_it_waits_until_the_last_line_ends_in_a_cue():
    login, _clock = make()
    assert login.observe("Banner: your Password: is stored", 1) is None
    assert login.observe("Banner: your Password: is stored", 2) is None
    assert send_of(login.observe("login:", 3)) == "username"


def test_the_classification_looks_at_passwords_first():
    username = compile_cues(BUILTIN_USERNAME_PATTERNS, ())
    password = compile_cues(BUILTIN_PASSWORD_PATTERNS, ())
    assert classify_line("Password:", username, password) == "password"
    assert classify_line("login:", username, password) == "username"
    assert classify_line("hello", username, password) is None


# ---- 15秒 ----


def test_no_cue_for_15_seconds_sends_nothing_and_tells_the_human():
    login, clock = make()
    assert login.observe("some banner text", 1) is None
    clock.advance(14.9)
    assert login.tick() is None and not login.finished
    clock.advance(0.2)
    action = login.tick()
    assert action is not None and action.kind == "notify" and action.code == NOTICE_NO_CUE
    assert action.message == "ログインプロンプトが見つかりませんでした。手動で入力してください" == MESSAGE_NO_CUE
    assert login.finished and not login.sent_username and not login.sent_password
    assert login.tick() is None and login.observe("login:", 5) is None  # 終わった後は何もしない


def test_observe_also_notices_the_time():
    login, clock = make()
    clock.advance(15.0)
    action = login.observe("not a cue", 1)
    assert action is not None and action.code == NOTICE_NO_CUE


def test_a_human_enter_before_any_cue_counts_the_time_again():
    login, clock = make()
    clock.advance(10)
    login.human_enter()
    clock.advance(10)  # 最初から数えると20秒。数え直したので10秒
    assert login.tick() is None
    clock.advance(5.1)
    assert login.tick() is not None


def test_a_human_enter_after_a_cue_was_found_does_not_extend_the_wait():
    login, clock = make()
    send_of(login.observe("login:", 1))
    clock.advance(10)
    login.human_enter()
    clock.advance(5.1)
    action = login.tick()
    assert action is not None and action.code == NOTICE_NO_PASSWORD_CUE


def test_a_human_enter_after_the_password_was_sent_ends_the_watch_quietly():
    """ログイン後に人が enable などを打って出た Password: を、パスワードが違うおそれと間違えない（人が引き取った）。"""
    login, _clock = make()
    send_of(login.observe("login:", 1))
    send_of(login.observe("Password:", 2))
    assert not login.finished
    login.human_enter()
    assert login.finished
    assert login.observe("Password:", 5) is None and login.tick() is None  # 知らせも送信もしない


def test_a_human_enter_after_only_the_username_was_sent_keeps_watching():
    login, _clock = make()
    send_of(login.observe("login:", 1))
    login.human_enter()
    assert not login.finished
    assert send_of(login.observe("Password:", 2)) == "password"


def test_wait_and_repeat_seconds_can_be_changed():
    login, clock = make(wait_seconds=1.0, repeat_seconds=2.0)
    clock.advance(1.1)
    assert login.tick().code == NOTICE_NO_CUE
    login, clock = make(wait_seconds=1.0, repeat_seconds=2.0)
    send_of(login.observe("Password:", 1))
    clock.advance(1.5)
    assert login.tick() is None
    clock.advance(1.0)
    assert login.tick() is None and login.finished  # 静かに終わる


# ---- 2回目は送らない ----


def test_the_same_username_cue_twice_sends_only_once_and_tells():
    login, _clock = make()
    send_of(login.observe("login:", 1))
    action = login.observe("login:", 2)  # 改行が届いて、また同じ形
    assert action.kind == "notify" and action.code == NOTICE_REPEATED and action.message == MESSAGE_REPEATED
    assert "パスワードが違う可能性" in action.message
    assert login.finished and login.observe("login:", 3) is None


def test_a_cue_after_the_password_was_sent_is_a_repeat():
    login, _clock = make()
    send_of(login.observe("login:", 1))
    send_of(login.observe("Password:", 2))
    action = login.observe("Password:", 3)
    assert action.code == NOTICE_REPEATED
    login, _clock = make()
    send_of(login.observe("Password:", 1))
    assert login.observe("login:", 2).code == NOTICE_REPEATED  # パスワードを送った後のユーザー名の形も同じ


def test_the_cue_left_on_the_screen_right_after_sending_is_not_counted_as_the_second():
    login, _clock = make()
    send_of(login.observe("login:", 1))
    for _ in range(5):  # 送った直後の画面にまだ前の合図が残っている。改行が届かない間は数えない
        assert login.observe("login:", 1) is None
    assert not login.finished
    assert send_of(login.observe("Password:", 2)) == "password"


def test_after_the_password_is_sent_quiet_for_the_watch_time_ends_silently():
    login, clock = make()
    send_of(login.observe("login:", 1))
    send_of(login.observe("Password:", 2))
    clock.advance(15.1)
    assert login.tick() is None and login.finished


def test_after_the_username_a_missing_password_cue_is_told_after_the_wait():
    login, clock = make()
    send_of(login.observe("login:", 1))
    clock.advance(15.1)
    assert login.tick().code == NOTICE_NO_PASSWORD_CUE


# ---- 足した形 ----


def test_extra_patterns_are_added_to_the_builtin_ones():
    login, _clock = make(username_patterns=(r"Kennung\s*>",), password_patterns=(r"Kennwort\s*>",))
    assert send_of(login.observe("Kennung>", 1)) == "username"
    assert send_of(login.observe("kennwort> ", 2)) == "password"  # 大文字小文字は区別しない・末尾の空白は許す
    other, _clock = make(username_patterns=(r"Kennung\s*>",))
    assert send_of(other.observe("login:", 1)) == "username"  # 最初から持つ形は消えない


def test_an_extra_pattern_does_not_match_in_the_middle_of_a_line():
    login, _clock = make(password_patterns=(r"Kennwort\s*>",))
    assert login.observe("Kennwort> bitte warten", 1) is None


def test_an_unreadable_extra_pattern_is_refused_without_its_text():
    with pytest.raises(ValueError) as caught:
        compile_cues((), ("[unclosed",))
    assert "unclosed" not in str(caught.value)


# ---- 送れないとき ----


def test_no_username_stops_at_the_username_cue_with_a_reason():
    login, _clock = make(can_send_username=False)
    action = login.observe("login:", 1)
    assert action.kind == "notify" and action.code == NOTICE_NO_USERNAME and action.message == MESSAGE_NO_USERNAME
    assert login.finished and not login.sent_username


def test_no_password_stops_at_the_password_cue_with_a_reason():
    login, _clock = make(can_send_password=False)
    send_of(login.observe("login:", 1))
    action = login.observe("Password:", 2)
    assert action.code == NOTICE_NO_PASSWORD and action.message == MESSAGE_NO_PASSWORD
    assert login.finished and not login.sent_password


def test_stop_ends_the_machine():
    login, _clock = make()
    login.stop()
    assert login.finished and login.observe("login:", 1) is None and login.tick() is None


# ---- 設定の部品と同じ作り ----


@pytest.mark.parametrize("pattern", [r"Kennwort\s*>", r"login", r"pass(word)?:", r"[A-Z]+>"])
@pytest.mark.parametrize("text", ["Kennwort>", "kennwort>  ", "x Kennwort> y", "login", "Login: ", "PASS:", "ABC>", "abc>", "", " "])
def test_the_settings_regex_and_the_terminal_regex_are_built_the_same_way(pattern: str, text: str):
    ours = cue_regex(pattern)
    theirs = login_pattern_regex(pattern)
    assert ours.pattern == theirs.pattern and ours.flags == theirs.flags
    assert (ours.search(text) is None) == (theirs.search(text) is None)
