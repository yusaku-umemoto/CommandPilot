"""登録コマンドを送る流れ（①プロンプトを見る・②N秒待って次へ・③続けて送る・中止・止まり方）。偽のセッション・偽の画面・偽の時計で確かめる（REQ-26）。"""

from __future__ import annotations

import pytest

from commandpilot.terminal.registered_run import (
    MESSAGE_UNKNOWN,
    MODE_CONTINUOUS,
    MODE_PROMPT,
    MODE_WAIT,
    REASON_ABORTED,
    REASON_DONE,
    REASON_DROPPED,
    REASON_PROMPT_TIMEOUT,
    REASON_REFUSED,
    REASON_SCREEN_BROKEN,
    REASON_START,
    REASON_UNKNOWN,
    RegisteredRun,
    RunSpec,
)
from commandpilot.terminal.screen import UNAVAILABLE_BEHIND, UNAVAILABLE_BROKEN, ScreenSnapshot, ScreenUnavailable
from commandpilot.terminal.sendport import DROPPED, KIND_REGISTERED, SENT, UNKNOWN, SendTicket

PROMPT = "R1# "


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.on_sleep = None

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        if self.on_sleep is not None:
            self.on_sleep(self)


class FakeSession:
    """送った行に対して、機器のふるまい（echo・出力・プロンプトの戻り）を時計に合わせて再現する偽のセッション。"""

    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.abort_count = 0
        self.is_ai_turn = False
        self.is_held = False
        self.is_closed = False
        self.has_unsent_typing = False
        self._chars = 0
        self._newlines = 0
        self.cursor_left = PROMPT
        self.right = ""
        self.alternate = False
        self.screen_state: object = None  # ScreenUnavailable を入れると、写しが読めない
        self.events: list = []
        self.sent: list[tuple[float, str, str]] = []  # (時刻, 名前, 行)
        self.delays: dict[str, float | None] = {}  # 行 → プロンプトが戻るまでの秒（None は戻らない）
        self.prompts_after: dict[str, str] = {}  # 行 → 戻ったときのカーソルの行（プロンプトの形が変わるコマンド）
        self.results: dict[str, tuple[str, str]] = {}  # 行 → (札の結果, 理由)
        self.unresolved = False
        self.withdrawn = False
        self._schedule: list[tuple[float, str, int, int, str | None]] = []
        self.withdraw_result = True
        self.echo = True  # 偽の機器が、送った行を echo（改行つき）で返すか

    # ---- 偽の機器

    def _advance(self) -> None:
        due = [e for e in self._schedule if e[0] <= self.clock.now]
        self._schedule = [e for e in self._schedule if e[0] > self.clock.now]
        for _at, _kind, chars, newlines, cursor in sorted(due, key=lambda e: e[0]):
            self._chars += chars
            self._newlines += newlines
            if cursor is not None:
                self.cursor_left = cursor

    @property
    def received_chars(self) -> int:
        self._advance()
        return self._chars

    @property
    def received_newlines(self) -> int:
        self._advance()
        return self._newlines

    def snapshot(self, _wait: float):
        self._advance()
        if self.screen_state is not None:
            return self.screen_state
        return ScreenSnapshot(80, 24, (self.cursor_left.rstrip() + self.right,), 0, len(self.cursor_left),
                              self.alternate, self.cursor_left)

    # ---- セッションの口

    def send_registered_line(self, name: str, line: str, abort_mark: int) -> SendTicket:
        ticket = SendTicket()
        if abort_mark != self.abort_count:
            ticket._resolve(DROPPED, "priority")
            return ticket
        if self.unresolved:
            return ticket
        if line in self.results:
            result, reason = self.results[line]
            ticket._resolve(result, reason)
            if result != SENT:
                return ticket
        else:
            ticket._resolve(SENT)
        now = self.clock.now
        self.sent.append((now, name, line))
        delay = self.delays.get(line, 1.0)
        if self.echo:
            self._schedule.append((now + 0.05, "echo", len(line) + 2, 1, ""))  # echo と改行。プロンプトの行はまだ空
        if delay is not None:
            self._schedule.append((now + delay, "prompt", len(PROMPT), 0, self.prompts_after.get(line, PROMPT)))
        return ticket

    def withdraw_registered(self, _ticket: SendTicket) -> bool:
        self.withdrawn = True
        return self.withdraw_result

    def emit_event(self, event) -> None:
        self.events.append(event)


def spec(*lines: str, mode: str = MODE_PROMPT, **kw) -> RunSpec:
    return RunSpec("版", lines or ("show version",), mode, **kw)


def make(session: FakeSession, run_spec: RunSpec, clock: FakeClock, **kw) -> RegisteredRun:
    return RegisteredRun(session, session, run_spec, clock=clock, sleep=clock.sleep, **kw)


@pytest.fixture
def rig():
    clock = FakeClock()
    return clock, FakeSession(clock)


def times(session: FakeSession) -> list[float]:
    return [round(t - 1000.0, 3) for t, _n, _l in session.sent]


def lines_sent(session: FakeSession) -> list[str]:
    return [line for _t, _n, line in session.sent]


# ---- ① プロンプトを見る ----


def test_prompt_mode_sends_the_next_line_each_time_the_prompt_comes_back(rig):
    clock, session = rig
    session.delays = {"show version": 2.0, "show clock": 3.0}
    outcome = make(session, spec("show version", "show clock", "show users"), clock).run()
    assert outcome.status == REASON_DONE and outcome.sent == 3 and outcome.ok
    assert lines_sent(session) == ["show version", "show clock", "show users"]
    t = times(session)
    # 次の行は、プロンプトが戻って（2秒・3秒）、出力が 0.5 秒止まってから
    assert 2.5 <= t[1] - t[0] < 2.7 and 3.5 <= t[2] - t[1] < 3.7
    assert all(name == "版" for _t, name, _l in session.sent)


def test_a_cursor_line_equal_to_the_prompt_is_not_back_until_a_newline_arrived_after_sending(rig):
    """カーソルの行が最初からプロンプトと同じでも、改行が届かなければ「戻った」としない（echo の前に次を送らない）。"""
    clock, session = rig
    session.echo = False
    outcome = make(session, spec("a", "b", prompt_timeout_seconds=3), clock).run()
    assert outcome.status == REASON_PROMPT_TIMEOUT and lines_sent(session) == ["a"]


def test_a_prompt_that_does_not_come_back_stops_after_the_time_and_the_rest_is_not_sent(rig):
    clock, session = rig
    session.delays = {"show clock": None}
    run = make(session, spec("show version", "show clock", "a", "b", "c", prompt_timeout_seconds=30), clock)
    outcome = run.run()
    assert outcome.status == REASON_PROMPT_TIMEOUT and outcome.sent == 2
    assert lines_sent(session) == ["show version", "show clock"]
    assert clock.now - 1000.0 >= 30
    assert "30秒" in outcome.message and "残り3行を送信せずに停止しました" in outcome.message
    assert "「1行ずつ送信（指定秒数待つ）」か「連続して送信」" in outcome.message
    assert session.events[-1].kind == KIND_REGISTERED and session.events[-1].reason == REASON_PROMPT_TIMEOUT


def test_the_timeout_is_the_one_in_the_spec(rig):
    clock, session = rig
    session.delays = {"a": None}
    outcome = make(session, spec("a", "b", prompt_timeout_seconds=5), clock).run()
    assert outcome.status == REASON_PROMPT_TIMEOUT
    assert 5 <= clock.now - 1000.0 < 6 and "5秒" in outcome.message


def test_a_command_that_changes_the_prompt_does_not_come_back_and_stops(rig):
    clock, session = rig
    session.prompts_after = {"configure terminal": "R1(config)# "}
    outcome = make(session, spec("configure terminal", "hostname x", prompt_timeout_seconds=10), clock).run()
    assert outcome.status == REASON_PROMPT_TIMEOUT
    assert lines_sent(session) == ["configure terminal"]


def test_a_timeout_on_the_last_line_says_all_lines_were_already_sent(rig):
    clock, session = rig
    session.delays = {"b": None}
    outcome = make(session, spec("a", "b", prompt_timeout_seconds=5), clock).run()
    assert outcome.status == REASON_PROMPT_TIMEOUT and "全部の行は送信済みです" in outcome.message


def test_text_to_the_right_of_the_cursor_does_not_count_as_back(rig):
    clock, session = rig
    session.delays = {"a": 0.2}
    original_advance = session._advance

    def advance_with_leftover() -> None:
        original_advance()
        if session.sent:
            session.right = "x"  # 送ったあと、カーソルの右に文字が残る

    session._advance = advance_with_leftover  # type: ignore[method-assign]
    outcome = make(session, spec("a", "b", prompt_timeout_seconds=5), clock).run()
    assert outcome.status == REASON_PROMPT_TIMEOUT and lines_sent(session) == ["a"]


def test_output_that_keeps_coming_is_not_back_yet(rig):
    clock, session = rig
    session.delays = {"a": 0.2}

    def keep_printing(_clock: FakeClock) -> None:
        session._chars += 1  # 出力が増え続ける

    clock.on_sleep = keep_printing
    outcome = make(session, spec("a", "b", prompt_timeout_seconds=3), clock).run()
    assert outcome.status == REASON_PROMPT_TIMEOUT and lines_sent(session) == ["a"]


# ---- ① 送る前の確かめ ----


@pytest.mark.parametrize("setup, word", [
    (lambda s: setattr(s, "alternate", True), "フルスクリーン"),
    (lambda s: setattr(s, "cursor_left", ""), "空"),
    (lambda s: setattr(s, "cursor_left", "   "), "空"),
    (lambda s: setattr(s, "right", "abc"), "右"),
    (lambda s: setattr(s, "cursor_left", "Password: "), "パスワード"),
    (lambda s: setattr(s, "has_unsent_typing", True), "入力途中"),
    (lambda s: setattr(s, "screen_state", ScreenUnavailable(UNAVAILABLE_BEHIND, 3)), "画面バッファ"),
])
def test_prompt_mode_refuses_before_sending_anything(rig, setup, word):
    clock, session = rig
    setup(session)
    outcome = make(session, spec("show version", "show clock"), clock).run()
    assert outcome.status == REASON_REFUSED and session.sent == [] and outcome.sent == 0
    assert word in outcome.message and "1行も送信しませんでした" in outcome.message
    assert session.events[-1].reason == REASON_REFUSED


def test_prompt_mode_with_a_broken_screen_refuses_and_says_so(rig):
    clock, session = rig
    session.screen_state = ScreenUnavailable(UNAVAILABLE_BROKEN, 0)
    outcome = make(session, spec("a"), clock).run()
    assert outcome.status == REASON_SCREEN_BROKEN and session.sent == []


def test_a_screen_that_breaks_while_waiting_stops_the_rest(rig):
    clock, session = rig
    session.delays = {"a": 5.0}
    clock.on_sleep = lambda c: setattr(session, "screen_state", ScreenUnavailable(UNAVAILABLE_BROKEN, 0)) if c.now - 1000 > 1 else None
    outcome = make(session, spec("a", "b"), clock).run()
    assert outcome.status == REASON_SCREEN_BROKEN and lines_sent(session) == ["a"]


def test_modes_two_and_three_do_not_need_the_screen_or_the_prompt(rig):
    clock, session = rig
    session.cursor_left = ""  # ①なら断られる状態
    session.screen_state = ScreenUnavailable(UNAVAILABLE_BROKEN, 0)
    assert make(session, spec("a", "b", mode=MODE_CONTINUOUS), clock).run().ok
    assert make(session, spec("c", mode=MODE_WAIT, wait_seconds=1), clock).run().ok
    assert lines_sent(session) == ["a", "b", "c"]


# ---- ② N秒待って次へ ----


def test_wait_mode_sends_every_n_seconds_and_does_not_wait_after_the_last_line(rig):
    clock, session = rig
    outcome = make(session, spec("a", "b", "c", mode=MODE_WAIT, wait_seconds=2.5), clock).run()
    assert outcome.ok and outcome.sent == 3
    assert times(session) == [0.0, 2.5, 5.0]
    assert 5.0 <= clock.now - 1000.0 < 5.1  # 最後の行のあとは待たない


def test_wait_mode_does_not_look_at_the_prompt(rig):
    clock, session = rig
    session.delays = {"a": None}  # プロンプトが戻らなくても、N秒たてば次を送る
    assert make(session, spec("a", "b", mode=MODE_WAIT, wait_seconds=1), clock).run().ok
    assert times(session) == [0.0, 1.0]


def test_wait_mode_needs_n_in_the_spec():
    with pytest.raises(ValueError):
        RunSpec("a", ("x",), MODE_WAIT)
    with pytest.raises(ValueError):
        RunSpec("a", ("x",), MODE_WAIT, wait_seconds=0)
    with pytest.raises(ValueError):
        RunSpec("a", (), MODE_PROMPT)
    with pytest.raises(ValueError):
        RunSpec("a", ("x",), "burst")


# ---- ③ 続けて送る ----


def test_continuous_mode_sends_all_lines_with_the_interval(rig):
    clock, session = rig
    outcome = make(session, spec("a", "b", "c", mode=MODE_CONTINUOUS, line_interval_ms=200), clock).run()
    assert outcome.ok and times(session) == [0.0, 0.2, 0.4]


def test_continuous_mode_without_an_interval_sends_without_waiting(rig):
    clock, session = rig
    outcome = make(session, spec("a", "b", "c", mode=MODE_CONTINUOUS), clock).run()
    assert outcome.ok and times(session) == [0.0, 0.0, 0.0]


def test_continuous_mode_does_not_wait_for_the_prompt(rig):
    clock, session = rig
    session.delays = {"a": None, "b": None}
    assert make(session, spec("a", "b", "c", mode=MODE_CONTINUOUS, line_interval_ms=100), clock).run().ok


# ---- 中止 ----


def test_an_abort_while_waiting_for_the_prompt_stops_before_the_next_line(rig):
    clock, session = rig
    session.delays = {"a": 10.0}

    def abort_at_two(c: FakeClock) -> None:
        if c.now - 1000 >= 2 and session.abort_count == 0:
            session.abort_count += 1

    clock.on_sleep = abort_at_two
    outcome = make(session, spec("a", "b", "c"), clock).run()
    assert outcome.status == REASON_ABORTED and lines_sent(session) == ["a"] and outcome.sent == 1
    assert "中止" in outcome.message and "残り2行" in outcome.message
    assert clock.now - 1000 < 3


@pytest.mark.parametrize("mode, extra", [(MODE_WAIT, {"wait_seconds": 5}), (MODE_CONTINUOUS, {"line_interval_ms": 5000})])
def test_an_abort_in_modes_two_and_three_stops_after_the_current_line(rig, mode, extra):
    clock, session = rig

    def abort_at_one(c: FakeClock) -> None:
        if c.now - 1000 >= 1 and session.abort_count == 0:
            session.abort_count += 1

    clock.on_sleep = abort_at_one
    outcome = make(session, spec("a", "b", "c", mode=mode, **extra), clock).run()
    assert outcome.status == REASON_ABORTED and lines_sent(session) == ["a"]
    assert clock.now - 1000 < 2  # 待ちの途中で止まる（N 秒を待ち切らない）
    assert session.events[-1].reason == REASON_ABORTED


def test_an_abort_before_the_first_line_sends_nothing(rig):
    clock, session = rig
    run = make(session, spec("a", mode=MODE_CONTINUOUS), clock)
    session.abort_count = 5
    # 始める前の回数（mark）を取ったあとの中止だけを見る。取ったあとに起きたものは止める
    run._mark = session.abort_count
    session.abort_count += 1
    outcome = run._execute()
    assert outcome.status == REASON_ABORTED and session.sent == []


def test_an_abort_that_races_with_the_next_line_is_dropped_by_the_port_and_stops(rig):
    """中止と次の行の受け付けが同時に起きても、送信の口が古い印の行を捨てて、流れは止まる。"""
    clock, session = rig
    run = make(session, spec("a", "b", mode=MODE_CONTINUOUS), clock)
    run._mark = session.abort_count
    original = session.send_registered_line
    state = {"n": 0}

    def racing(name, line, mark):
        state["n"] += 1
        if state["n"] == 2:
            session.abort_count += 1  # 2行目を頼む間際に中止が入る
        return original(name, line, mark)

    session.send_registered_line = racing  # type: ignore[method-assign]
    outcome = run._execute()
    assert outcome.status == REASON_ABORTED and lines_sent(session) == ["a"]


# ---- 捨てられた・結果不明 ----


@pytest.mark.parametrize("reason", ["ai_turn", "held", "closed", "encode"])
def test_a_dropped_line_stops_the_rest_and_is_not_resent(rig, reason):
    clock, session = rig
    session.results = {"b": (DROPPED, reason)}
    outcome = make(session, spec("a", "b", "c", mode=MODE_CONTINUOUS), clock).run()
    assert outcome.status in (REASON_DROPPED, "closed") and outcome.sent == 1
    assert lines_sent(session) == ["a"] and "残り2行" in outcome.message


def test_an_ai_turn_drop_is_explained(rig):
    clock, session = rig
    session.results = {"a": (DROPPED, "ai_turn")}
    outcome = make(session, spec("a", "b", mode=MODE_CONTINUOUS), clock).run()
    assert outcome.status == REASON_DROPPED and "AI がコマンドを実行中" in outcome.message and session.sent == []


def test_an_unknown_line_stops_and_is_never_resent(rig):
    clock, session = rig
    session.results = {"b": (UNKNOWN, "write_failed")}
    outcome = make(session, spec("a", "b", "c", mode=MODE_CONTINUOUS), clock).run()
    assert outcome.status == REASON_UNKNOWN and outcome.sent == 1
    assert MESSAGE_UNKNOWN in outcome.message and "届いたか分かりません。自動では再送信しません" in outcome.message
    assert lines_sent(session) == ["a"]  # b の再送も c も無い
    assert outcome.ok is False


def test_a_ticket_that_never_answers_is_withdrawn_and_stops():
    import time

    clock = FakeClock()
    session = FakeSession(clock)
    session.unresolved = True
    run = RegisteredRun(session, session, spec("a", "b", mode=MODE_CONTINUOUS), send_wait_seconds=0.1, poll_seconds=0.01)
    outcome = run.run()
    assert outcome.status == REASON_DROPPED and session.withdrawn and session.sent == []
    assert time.monotonic() > 0


def test_a_ticket_that_cannot_be_withdrawn_because_it_started_is_read_again_and_unknown_if_still_open():
    clock = FakeClock()
    session = FakeSession(clock)
    session.unresolved = True
    session.withdraw_result = False  # もう書き始めている
    run = RegisteredRun(session, session, spec("a", "b", mode=MODE_CONTINUOUS), send_wait_seconds=0.05, poll_seconds=0.01)
    outcome = run.run()
    assert outcome.status == REASON_UNKNOWN and "自動では再送信しません" in outcome.message


# ---- 始める前の断り ----


@pytest.mark.parametrize("attr, word", [("is_ai_turn", "AI"), ("is_held", "止めて"), ("is_closed", "閉じ")])
def test_nothing_is_sent_when_the_port_would_refuse(rig, attr, word):
    clock, session = rig
    setattr(session, attr, True)
    outcome = make(session, spec("a", mode=MODE_CONTINUOUS), clock).run()
    assert outcome.status == REASON_REFUSED and session.sent == [] and word in outcome.message


# ---- 知らせ ----


def test_start_and_done_are_announced_with_the_registered_kind(rig):
    clock, session = rig
    make(session, spec("a", "b", mode=MODE_CONTINUOUS), clock).run()
    kinds = [(e.kind, e.reason) for e in session.events]
    assert kinds == [(KIND_REGISTERED, REASON_START), (KIND_REGISTERED, REASON_DONE)]
    assert "版" in session.events[0].message and "2行" in session.events[0].message and "連続して送信" in session.events[0].message


def test_the_notices_never_contain_the_sent_text(rig):
    clock, session = rig
    session.delays = {"enable secret HUNTER2": None}
    make(session, spec("enable secret HUNTER2", "b", prompt_timeout_seconds=2), clock).run()
    assert all("HUNTER2" not in e.message for e in session.events)


# ---- スレッドで動かす ----


def test_start_runs_it_in_its_own_thread_and_finished_turns_true():
    clock = FakeClock()
    session = FakeSession(clock)
    run = RegisteredRun(session, session, spec("a", "b", "c", mode=MODE_WAIT, wait_seconds=0.05), poll_seconds=0.01)
    assert run.finished is False
    run.start()
    assert run.wait(5) and run.finished
    assert run.outcome is not None and run.outcome.ok
    assert lines_sent(session) == ["a", "b", "c"]
    with pytest.raises(RuntimeError):
        run.start()


def test_an_abort_after_start_is_seen_even_before_the_thread_runs():
    clock = FakeClock()
    session = FakeSession(clock)
    run = RegisteredRun(session, session, spec("a", "b", mode=MODE_WAIT, wait_seconds=5), poll_seconds=0.01)
    run.start()  # 回数は start を呼んだスレッドで取る
    session.abort_count += 1
    assert run.wait(5)
    assert run.outcome is not None and run.outcome.status == REASON_ABORTED
    assert len(session.sent) <= 1
