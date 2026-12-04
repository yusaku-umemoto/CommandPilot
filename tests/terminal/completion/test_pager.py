"""ページャへの答え・回数・つないだ出力（ADR-0012 決定1・3・6。REQ-35）。"""

from __future__ import annotations

import pytest

from commandpilot.terminal.completion import CommandWatch, PagerCounter, build_output, prepare_command
from commandpilot.terminal.completion import defaults
from commandpilot.terminal.completion.pager import auto_answer_default
from commandpilot.terminal.completion.prompt import learn_prompt

STATE = learn_prompt("core-sw01#")
MORE = " --More-- "
ERASE = "\x08" * 10 + " " * 10 + "\x08" * 10


def make(**options) -> CommandWatch:
    return CommandWatch(prepare_command("show running-config", use_marker=False), state=STATE, started_at=0.0, **options)


def run_pages(watch: CommandWatch, pages: int, start: float = 0.0):
    """pages 枚のページを流し、ページャで止まるたびに確かめる。返すのは (答えの並び, 時刻, 最後の判定)。"""
    now = start
    answers: list[str] = []
    verdict = None
    watch.receive("show running-config\r\n", now := now + 0.1)
    for number in range(pages):
        text = f"line {number}-1\r\nline {number}-2\r\n{MORE}"
        watch.receive(text if number == 0 else ERASE + text, now := now + 0.1)
        verdict = watch.check(now + 1.2)
        now += 1.2
        if verdict is not None and verdict.answer is not None:
            answers.append(verdict.answer)
    return answers, now, verdict


# ---- 答えは Space と q だけ

def test_only_space_and_q_are_ever_returned():
    counter = PagerCounter(auto_answer=True, page_limit=5)
    seen = {counter.stopped(" ") for _ in range(10)} | {counter.stopped("q")}
    assert seen <= {" ", "q"}
    for bad in ("y", "\n", "yes", "", "Q", "\x03", "x"):
        with pytest.raises(ValueError):
            PagerCounter(auto_answer=True).stopped(bad)


def test_space_for_more_and_q_for_end_and_the_colon():
    for line, answer in ((" --More-- ", " "), ("-- More --", " "), ("(END)", "q")):
        watch = make()
        watch.receive("show running-config\r\nline\r\n" + line, 0.1)
        assert watch.check(1.5).answer == answer, line
    watch = make(in_alt_screen=True)
    watch.receive("show running-config\r\nline\r\n:", 0.1)
    assert watch.check(1.5).answer == "q"


def test_nothing_but_space_or_q_comes_out_of_a_whole_run_even_with_odd_displays():
    watch = make(extra_pagers=["Press any key"])
    answers, _, _ = run_pages(watch, 3)
    assert answers == [" ", " ", " "]
    watch2 = make(extra_pagers=["Press any key"])
    watch2.receive("x\r\nPress any key to continue", 0.1)
    assert watch2.check(2.0).answer == " "


# ---- 自動の答えのオン・オフ

def test_the_default_of_the_automatic_answer_is_on_for_ai_and_off_for_a_human():
    assert auto_answer_default("ai") is True and auto_answer_default("human") is False
    assert defaults.AUTO_ANSWER_BY_ACTOR == {"ai": True, "human": False}


def test_a_human_gets_no_answer_but_the_page_is_counted():
    watch = make(actor="human")
    answers, _, verdict = run_pages(watch, 2)
    assert answers == [] and verdict.answer is None and verdict.waiting == "pager"
    assert watch.pager_stats.pages == 2 and watch.pager_stats.spaces == 0


def test_the_automatic_answer_can_be_turned_on_for_a_human_and_off_for_ai():
    answers, _, _ = run_pages(make(actor="human", auto_answer=True), 2)
    assert answers == [" ", " "]
    answers, _, _ = run_pages(make(actor="ai", auto_answer=False), 2)
    assert answers == []


def test_on_or_off_the_order_of_judging_is_the_same_and_confirmation_gets_no_answer():
    for auto in (True, False):
        watch = make(auto_answer=auto)
        watch.receive("reload\r\nProceed with reload? [confirm]", 0.1)
        verdict = watch.check(1.5)
        assert verdict.waiting == "confirm" and verdict.answer is None
        watch = make(auto_answer=auto)
        watch.receive("enable\r\nPassword:", 0.1)
        verdict = watch.check(1.5)
        assert verdict.waiting == "password" and verdict.answer is None


# ---- 上限・回数

def test_the_limit_returns_q_and_marks_the_output_as_cut():
    watch = make(page_limit=2)
    answers, _, _ = run_pages(watch, 2)
    assert answers == [" ", "q"]
    assert watch.pager_stats.truncated is True
    assert (watch.pager_stats.pages, watch.pager_stats.spaces, watch.pager_stats.quits) == (2, 1, 1)


def test_below_the_limit_nothing_is_cut():
    watch = make(page_limit=3)
    run_pages(watch, 2)
    assert watch.pager_stats.truncated is False and watch.pager_stats.quits == 0


def test_a_limit_of_one_quits_at_the_first_page():
    watch = make(page_limit=1)
    answers, _, _ = run_pages(watch, 1)
    assert answers == ["q"] and watch.pager_stats.truncated is True


def test_the_default_limit_is_five_hundred_and_can_be_changed():
    assert defaults.PAGER_PAGE_LIMIT == 500
    counter = PagerCounter(auto_answer=True)
    answers = [counter.stopped(" ") for _ in range(500)]
    assert answers[:499] == [" "] * 499 and answers[499] == "q"
    assert counter.stats.truncated is True and counter.stats.pages == 500


def test_an_end_that_is_already_q_is_not_marked_as_cut():
    counter = PagerCounter(auto_answer=True, page_limit=1)
    assert counter.stopped("q") == "q"
    assert counter.stats.truncated is False


def test_a_bad_limit_is_refused():
    for limit in (0, -1):
        with pytest.raises(ValueError):
            PagerCounter(auto_answer=True, page_limit=limit)


def test_the_counts_are_in_the_result():
    watch = make()
    watch.receive("show running-config\r\nline a\r\n" + MORE, 0.1)
    first = watch.check(1.5)
    assert (first.pager.pages, first.pager.spaces, first.pager.quits) == (1, 1, 0)
    got = watch.receive(ERASE + "line b\r\ncore-sw01#", 1.6)
    assert got.verdict.kind == "finished" and (got.verdict.pager.pages, got.verdict.pager.spaces) == (1, 1)


# ---- 同じ画面に2回答えない

def test_the_same_screen_is_not_answered_twice():
    watch = make()
    watch.receive("show running-config\r\nline a\r\n" + MORE, 0.1)
    assert watch.check(1.5).answer == " "
    assert watch.check(2.5) is None  # 答えたあと、新しい文字が届くまで次の答えを出さない
    assert watch.check(10.0) is None
    assert watch.pager_stats.spaces == 1 and watch.pager_stats.pages == 1


def test_if_it_stays_stopped_for_long_it_is_reported_as_a_long_stop_without_a_new_answer():
    watch = make()
    watch.receive("show running-config\r\nline a\r\n" + MORE, 0.1)
    assert watch.check(1.5).answer == " "
    verdict = watch.check(0.1 + defaults.LONG_STALL_SECONDS)
    assert verdict is not None and verdict.waiting == "pager" and verdict.answer is None and verdict.long_stall is True
    assert watch.pager_stats.spaces == 1  # 打ち切らず、答えも重ねない


def test_new_text_makes_the_next_stop_a_new_page():
    watch = make()
    watch.receive("show running-config\r\nline a\r\n" + MORE, 0.1)
    watch.check(1.5)
    watch.receive(ERASE + "line b\r\n" + MORE, 1.6)
    assert watch.check(3.0).answer == " " and watch.pager_stats.pages == 2


def test_a_pager_without_automatic_answer_is_reported_each_time_without_counting_twice():
    watch = make(auto_answer=False)
    watch.receive("show running-config\r\nline a\r\n" + MORE, 0.1)
    for now in (1.5, 2.5, 5.0):
        assert watch.check(now).waiting == "pager"
    assert watch.pager_stats.pages == 1


# ---- つないだ出力

def test_the_joined_output_has_no_pager_display_and_no_erasing():
    watch = make()
    watch.receive("show running-config\r\nBuilding configuration...\r\nline a1\r\n" + MORE, 0.1)
    watch.check(1.5)
    watch.receive(ERASE + "line b1\r\nline b2\r\n" + MORE, 1.6)
    watch.check(3.0)
    got = watch.receive(ERASE + "line c1\r\ncore-sw01#", 3.1)
    output = got.verdict.output
    assert output == "Building configuration...\nline a1\nline b1\nline b2\nline c1"
    assert "More" not in output and "\x08" not in output and "core-sw01#" not in output


def test_build_output_drops_the_echo_lines_the_last_prompt_and_the_pager_lines():
    received = "show run\nline 1\n --More--\nline 2\n(END)\n:\ncore-sw01#"
    got = build_output(received, sent="show run", prompt_lines=["core-sw01#"], had_pager=True)
    assert got == "line 1\nline 2"


def test_the_echo_can_be_folded_over_several_lines():
    sent = "grep -c error /var/log/app.log ; printf 'x' $?"
    received = "grep -c error /var/log/\napp.log ; printf 'x' $?\n12\n"
    assert build_output(received, sent=sent) == "12"


def test_a_missing_echo_is_not_dropped_by_mistake():
    assert build_output("12\n34\n", sent="show version") == "12\n34"


def test_pager_looking_lines_stay_when_no_pager_was_seen():
    assert build_output("a\n:\nb", sent="x", had_pager=False) == "a\n:\nb"


def test_syslog_lines_stay_in_the_joined_output():
    watch = make()
    line = "%LINK-3-UPDOWN: Interface GigabitEthernet1/0/2, changed state to down"
    watch.receive("show running-config\r\nline a\r\n" + MORE, 0.1)
    watch.check(1.5)
    got = watch.receive(f"{ERASE}{line}\r\nline b\r\ncore-sw01#", 1.6)
    assert line in got.verdict.output and "line b" in got.verdict.output


def test_the_answer_is_only_a_result_nothing_is_sent():
    """部品は端末にも送信の経路にも触れない。返すのは「返すべき文字」だけ。"""
    watch = make()
    watch.receive("show running-config\r\nline a\r\n" + MORE, 0.1)
    verdict = watch.check(1.5)
    assert verdict.answer == " " and isinstance(verdict.answer, str)
    assert not hasattr(watch, "send") and not hasattr(watch, "write")
