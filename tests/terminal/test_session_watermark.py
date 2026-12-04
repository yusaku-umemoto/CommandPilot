"""水位：画面が描き終えないと、上の水位で読みを止め、下の水位まで減ったら再開する（REQ-13、ADR-0010 決定2）。

小さな水位（上 100・下 20 文字）で試す。
"""

from __future__ import annotations

import time

import pytest

from commandpilot.terminal.sendport import KIND_PAUSED, KIND_RESUMED
from commandpilot.terminal.session import check_water
from tests.terminal.fakes import Collector, make_session, wait_until

CHUNK = b"x" * 30
HIGH, LOW = 100, 20


@pytest.fixture
def paused():
    """30 文字の塊を10個（計300文字）流し、画面が描かないまま読みが止まった状態。"""
    session, link, events = make_session([CHUNK] * 10, high_water=HIGH, low_water=LOW, start=False)
    screen, log, model, copy = Collector(), Collector(), Collector(), Collector()
    session.add_receiver("screen", screen)
    session.add_receiver("log", log)
    session.add_receiver("screen_model", model)
    session.add_receiver("copy", copy)
    session.start()
    assert wait_until(lambda: events.count(KIND_PAUSED) == 1)
    yield session, link, events, screen, log, model, copy
    session.close()


def test_reading_stops_above_the_high_water_mark(paused):
    session, link, events, screen, log, model, copy = paused
    assert session.undrawn == 120  # 4つ目の塊で上の水位（100）を超えた
    assert link.remaining == 6  # 残りの塊は接続から読んでいない
    time.sleep(0.03)
    assert link.remaining == 6
    assert events.count(KIND_PAUSED) == 1


def test_log_receivers_get_everything_up_to_the_stop(paused):
    session, link, events, screen, log, model, copy = paused
    for receiver in (screen, log, model, copy):
        assert len(receiver.text) == 120


def test_reading_resumes_when_the_screen_has_drawn_down_to_the_low_water_mark(paused):
    session, link, events, screen, log, model, copy = paused
    session.display_done(99)  # 未描画 21 > 下の水位 20 → まだ止まったまま
    time.sleep(0.03)
    assert events.count(KIND_RESUMED) == 0
    assert link.remaining == 6
    session.display_done(1)  # 20 → 再開
    assert wait_until(lambda: events.count(KIND_RESUMED) >= 1)
    assert wait_until(lambda: len(log.text) > 120)


def test_everything_arrives_when_the_screen_keeps_drawing(paused):
    session, link, events, screen, log, model, copy = paused

    def draw_all() -> bool:
        session.display_done(1000)
        return len(log.text) == 300

    assert wait_until(draw_all)
    assert len(screen.text) == len(model.text) == len(copy.text) == 300
    assert events.count(KIND_PAUSED) >= 1


def test_display_done_never_goes_below_zero(paused):
    session, *_ = paused
    session.display_done(10_000)
    assert session.undrawn == 0


def test_ctrl_c_is_sent_while_reading_is_stopped(paused):
    session, link, events, screen, log, model, copy = paused
    session.send_ctrl_c()
    assert wait_until(lambda: link.sent_bytes == b"\x03")
    assert link.remaining == 6  # 読みはまだ止まっている


def test_removing_the_screen_receiver_resumes_reading(paused):
    session, link, events, screen, log, model, copy = paused
    session.remove_receiver("screen")
    assert wait_until(lambda: len(log.text) == 300)
    assert session.undrawn == 0
    assert wait_until(lambda: events.count(KIND_RESUMED) == 1)


def test_close_while_stopped_ends_the_reader_without_resuming(paused):
    session, link, events, screen, log, model, copy = paused
    session.close()
    assert events.count(KIND_RESUMED) == 0
    assert link.remaining == 6


def test_without_a_screen_receiver_reading_is_never_stopped():
    session, link, events = make_session([CHUNK] * 10, high_water=HIGH, low_water=LOW, start=False)
    log = Collector()
    session.add_receiver("log", log)
    session.start()
    try:
        assert wait_until(lambda: len(log.text) == 300)
        assert events.count(KIND_PAUSED) == 0
    finally:
        session.close()


def test_failed_screen_receiver_does_not_leave_reading_stopped():
    session, link, events = make_session([CHUNK] * 10, high_water=HIGH, low_water=LOW, start=False)
    log = Collector()

    def broken(_text: str) -> None:
        raise RuntimeError("x")

    session.add_receiver("screen", broken)
    session.add_receiver("log", log)
    session.start()
    try:
        assert wait_until(lambda: len(log.text) == 300)
        assert events.count(KIND_PAUSED) == 0
    finally:
        session.close()


@pytest.mark.parametrize("high, low", [(0, 0), (10, 0), (0, -1), (10, 10), (10, 20), (True, 1), (10.5, 1)])
def test_bad_water_marks_are_value_error(high, low):
    with pytest.raises(ValueError):
        check_water(high, low)
    with pytest.raises(ValueError):
        make_session(high_water=high, low_water=low, start=False)


def test_default_water_marks_are_4mb_and_1mb():
    from commandpilot.terminal.session import HIGH_WATER, LOW_WATER

    assert (HIGH_WATER, LOW_WATER) == (4 * 1024 * 1024, 1 * 1024 * 1024)
    check_water(HIGH_WATER, LOW_WATER)
