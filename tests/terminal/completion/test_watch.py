"""1つのコマンドを見張る部品（ADR-0011 決定1〜5。REQ-35）：止まったとみなす時間・長く止まっている・打ち切らない・終わったあと。"""

from __future__ import annotations

import pytest

from commandpilot.terminal.completion import (
    FINISHED,
    PROMPT_CHANGED,
    SHELL_CHANGED,
    UNKNOWN,
    WAITING,
    CommandWatch,
    prepare_command,
)
from commandpilot.terminal.completion import defaults
from commandpilot.terminal.completion.prompt import learn_prompt

ESC = "\x1b"
BASH = learn_prompt("user@web01:~$")
IOS = learn_prompt("core-sw01#")


def signal(marker_id: str, code: int) -> str:
    return f"{ESC}]7701;commandpilot-end;{marker_id};{code}\x07"


def marked(command: str = "true", marker_id: str = "1a2b3c4d", **options) -> CommandWatch:
    prepared = prepare_command(command, id_factory=lambda: marker_id)
    return CommandWatch(prepared, state=BASH, started_at=0.0, **options)


def plain(command: str = "show version", state=IOS, **options) -> CommandWatch:
    return CommandWatch(prepare_command(command, use_marker=False), state=state, started_at=0.0, **options)


# ---- 止まったとみなす時間（既定は1秒、シリアルは3秒）

def test_nothing_is_judged_before_the_stall_time():
    watch = plain()
    watch.receive("show version\r\nPassword:", 10.0)
    assert watch.check(10.0) is None
    assert watch.check(10.0 + defaults.STALL_SECONDS - 0.01) is None
    verdict = watch.check(10.0 + defaults.STALL_SECONDS)
    assert verdict is not None and verdict.kind == WAITING and verdict.waiting == "password"


def test_before_any_text_the_clock_starts_at_the_start_time():
    watch = plain()
    assert watch.check(defaults.STALL_SECONDS - 0.01) is None
    verdict = watch.check(defaults.STALL_SECONDS)
    assert verdict is not None and verdict.kind == UNKNOWN


def test_serial_waits_longer_by_default():
    watch = plain(link="serial")
    watch.receive("show version\r\nPassword:", 0.0)
    assert watch.check(defaults.STALL_SECONDS) is None
    assert watch.check(defaults.STALL_SECONDS_SERIAL - 0.01) is None
    assert watch.check(defaults.STALL_SECONDS_SERIAL).waiting == "password"
    assert defaults.STALL_SECONDS == 1.0 and defaults.STALL_SECONDS_SERIAL == 3.0


@pytest.mark.parametrize("link", ["ssh", "telnet"])
def test_ssh_and_telnet_use_the_short_stall_time(link):
    watch = plain(link=link)
    watch.receive("x\r\nPassword:", 0.0)
    assert watch.check(defaults.STALL_SECONDS).waiting == "password"


def test_the_stall_time_can_be_changed():
    watch = plain(stall_seconds=5.0)
    watch.receive("x\r\nPassword:", 0.0)
    assert watch.check(4.9) is None and watch.check(5.0) is not None


def test_bad_arguments_are_refused():
    with pytest.raises(ValueError):
        plain(link="carrier-pigeon")
    with pytest.raises(ValueError):
        plain(actor="robot")
    with pytest.raises(TypeError):
        plain(planned_renames="core-sw02")


# ---- 長く止まっている・打ち切らない

def test_a_long_stop_gets_the_mark_at_thirty_seconds():
    watch = plain()
    watch.receive("x\r\nPassword:", 0.0)
    short = watch.check(defaults.LONG_STALL_SECONDS - 0.01)
    assert short.long_stall is False
    long = watch.check(defaults.LONG_STALL_SECONDS)
    assert long.long_stall is True and long.waiting == "password" and long.idle_seconds == defaults.LONG_STALL_SECONDS
    assert defaults.LONG_STALL_SECONDS == 30.0


def test_the_long_stop_time_can_be_changed():
    watch = plain(long_stall_seconds=5.0)
    watch.receive("x\r\nPassword:", 0.0)
    assert watch.check(4.9).long_stall is False and watch.check(5.0).long_stall is True


def test_the_long_stop_mark_goes_on_every_kind_of_verdict():
    unknown = plain()
    unknown.receive("x\r\nsomething else", 0.0)
    assert unknown.check(100.0).kind == UNKNOWN and unknown.check(100.0).long_stall is True
    unclear = marked()
    unclear.receive("true\r\n", 0.0)
    unclear.receive("\r\nuser@web01:~$ ", 0.1)
    assert unclear.check(100.0).long_stall is True
    changed = marked("sudo -u app bash", "aaaa0000")
    changed.receive("x\r\napp@web01:~$ ", 0.0)
    verdict = changed.check(100.0)
    assert verdict.kind == SHELL_CHANGED and verdict.long_stall is True


def test_it_is_never_given_up_however_long_it_stays_stopped():
    watch = plain()
    watch.receive("x\r\nPassword:", 0.0)
    for seconds in (1, 30, 600, 86400, 10**7):
        verdict = watch.check(float(seconds))
        assert verdict is not None and verdict.kind == WAITING and verdict.waiting == "password"
        assert not watch.done
    got = watch.receive("\r\ncore-sw01#", 10**7 + 1.0)  # あとで出力が続けば、普通に終わる
    assert got.verdict.kind == FINISHED


# ---- 終わった後の文字は判定しない

def test_text_after_the_finish_is_not_judged_and_its_signals_are_only_removed():
    watch = marked()
    got = watch.receive(f"out\r\n{signal('1a2b3c4d', 0)}user@web01:~$ ", 0.1)
    assert got.verdict.kind == FINISHED and got.verdict.exit_code == 0 and watch.done
    again = watch.receive(f"x{signal('1a2b3c4d', 5)}y{signal('deadbeef', 6)}", 0.2)
    assert again.verdict is None and again.display == "xy"
    assert watch.check(100.0) is None


def test_after_a_shell_change_the_old_signal_is_ignored_even_with_its_own_number():
    watch = marked("sudo -u app bash", "1a2b3c4d")
    watch.receive("sudo -u app bash ; printf ...\r\napp@web01:~$ ", 0.1)
    verdict = watch.check(1.5)
    assert verdict.kind == SHELL_CHANGED and watch.done and watch.state.base == "app@web01:~"
    got = watch.receive(f"exit\r\n{signal('1a2b3c4d', 0)}user@web01:~$ ", 2.0)
    assert got.verdict is None and ESC + "]7701" not in got.display
    assert watch.check(10.0) is None


def test_after_prompt_changed_nothing_more_is_judged():
    watch = plain("hostname x", state=learn_prompt("core-sw01(config)#"))
    watch.receive("hostname x\r\nother-sw03(config)#", 0.1)
    assert watch.check(1.5).kind == PROMPT_CHANGED and watch.done
    assert watch.receive("\r\ncore-sw01(config)#", 2.0).verdict is None
    assert watch.check(10.0) is None


# ---- 目印を付けたのに合図が無い

def test_marker_sent_but_back_at_the_same_prompt_without_a_signal_is_unknown_not_success():
    watch = marked()
    watch.receive("true ; printf ...\r\n", 0.1)
    watch.receive("user@web01:~$ ", 0.2)
    verdict = watch.check(1.5)
    assert verdict.kind == UNKNOWN and verdict.reason == "no_marker_signal"
    assert verdict.exit_code is None and verdict.decided_by is None and not watch.done


def test_a_marker_command_is_never_finished_by_the_prompt_alone():
    watch = marked()
    got = watch.receive("true ; printf ...\r\nuser@web01:~$ ", 0.1)
    assert got.verdict is None


def test_the_own_signal_is_the_only_end_of_a_marker_command():
    watch = marked()
    got = watch.receive(signal("deadbeef", 0) + "user@web01:~$ ", 0.1)
    assert got.verdict is None and got.display == "user@web01:~$ "
    got = watch.receive(signal("1a2b3c4d", 2), 0.2)
    assert got.verdict.kind == FINISHED and got.verdict.exit_code == 2 and got.verdict.decided_by == "marker"


# ---- 目印を付けない場合の終わり

def test_a_prompt_without_any_newline_after_the_send_is_not_an_end():
    watch = plain()
    assert watch.receive("show version", 0.1).verdict is None  # エコーだけ（改行がまだ）


def test_the_prompt_decides_when_the_marker_is_not_used():
    watch = plain()
    watch.receive("show version\r\nCisco IOS\r\n", 0.1)
    got = watch.receive("core-sw01#", 0.2)
    assert got.verdict.kind == FINISHED and got.verdict.decided_by == "prompt" and got.verdict.exit_code is None
    assert got.verdict.output == "Cisco IOS"


def test_an_unknown_state_is_not_guessed_when_the_prompt_was_never_learned():
    from commandpilot.terminal.completion.types import INITIAL_PROMPT_STATE

    watch = plain(state=INITIAL_PROMPT_STATE)
    watch.receive("show version\r\ncore-sw01#", 0.1)
    verdict = watch.check(1.5)
    assert verdict.kind == UNKNOWN and verdict.reason == "prompt_not_learned"


# ---- そのほか

def test_the_start_state_in_the_alternate_screen_is_respected():
    watch = plain(in_alt_screen=True)
    watch.receive("q\r\nsomething", 0.0)
    assert watch.check(1.5).waiting == "fullscreen"


def test_the_alternate_screen_is_counted_from_what_is_received():
    watch = marked("vi /etc/hosts", "11112222")
    watch.receive(f"{ESC}[?10", 0.0)
    watch.receive("49hscreen text", 0.1)
    assert watch.check(1.5).waiting == "fullscreen"
    watch.receive(f"{ESC}[?1049l", 1.6)
    assert watch.check(3.0).kind == UNKNOWN


def test_the_display_text_has_the_signals_removed_and_the_held_part_comes_out_at_the_end():
    watch = marked()
    got = watch.receive("a" + ESC + "]7701;commandp", 0.1)
    assert got.display == "a" and watch.flush() == ESC + "]7701;commandp"


def test_the_prepared_command_is_returned_for_the_caller_to_send():
    prepared = prepare_command("sudo -i")
    assert prepared.marker_id is None and prepared.shell_change is True and prepared.skip_reason
    assert prepare_command("true").marker_id and prepare_command("true").text.startswith("true ; printf ")
