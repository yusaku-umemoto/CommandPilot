"""「画面への知らせ」のスレッド（まとめ方・事件の前に出力・送る役は1本・失敗で止まらない）と、受け取り口を呼ぶ式（REQ-19）。"""

from __future__ import annotations

import json
import threading
import time

import pytest

from commandpilot.gui.notifier import MAX_CHARS, RECEIVER, ScreenNotifier, encode_event, receive_script
from tests.terminal.fakes import wait_until


class Sink:
    """送る関数（`evaluate_js` の代わり）。式を順に覚え、どのスレッドから呼ばれたかも覚える。"""

    def __init__(self) -> None:
        self.scripts: list[str] = []
        self.threads: set[str] = set()
        self.times: list[float] = []

    def __call__(self, script: str) -> None:
        self.scripts.append(script)
        self.threads.add(threading.current_thread().name)
        self.times.append(time.monotonic())

    @property
    def events(self) -> list[dict]:
        prefix = RECEIVER + "("
        return [json.loads(s[len(prefix):-1]) for s in self.scripts]


@pytest.fixture
def make():
    made: list[ScreenNotifier] = []

    def factory(send, **kwargs) -> ScreenNotifier:
        notifier = ScreenNotifier(send, **kwargs)
        notifier.start()
        made.append(notifier)
        return notifier

    yield factory
    for notifier in made:
        notifier.stop()


# ---- まとめ方 ----


def test_small_chunks_within_the_interval_are_joined_into_one_notice(make):
    sink = Sink()
    notifier = make(sink, flush_seconds=0.2)
    for part in ("a", "b", "c", "日本語"):
        notifier.output(part, 3)
    assert wait_until(lambda: len(sink.scripts) >= 1)
    assert sink.events == [{"type": "output", "text": "abc日本語", "chars": 6, "gen": 3, "end": 6}]


def test_each_output_notice_carries_the_cumulative_received_character_number_per_connection(make):
    """REQ-45：「端末のこの位置へ」のため、出力の知らせに、受け取った文字の通し番号（end。始まりは end - chars）を付ける。接続ごとに数える。"""
    sink = Sink()
    notifier = make(sink, flush_seconds=0.001)
    notifier.output("abc", 1)
    assert wait_until(lambda: len(sink.scripts) >= 1)
    notifier.output("日本語", 1)
    notifier.output("xy", 2)
    assert wait_until(lambda: len(sink.scripts) >= 3)
    ends = [(e["gen"], e["end"], e["chars"]) for e in sink.events]
    assert ends == [(1, 3, 3), (1, 6, 3), (2, 2, 2)]  # 接続 1 は 3 → 6、接続 2 は別に数える


def test_a_long_text_split_into_parts_has_a_chained_end_for_each_part(make):
    sink = Sink()
    notifier = make(sink, flush_seconds=0.05, max_chars=4)
    notifier.output("abcdefghij", 5)
    assert wait_until(lambda: len(sink.scripts) >= 3)
    parts = [(e["end"] - e["chars"], e["end"]) for e in sink.events]
    assert parts == [(0, 4), (4, 8), (8, 10)]


def test_the_wait_starts_from_the_first_character_and_is_about_sixteen_milliseconds(make):
    sink = Sink()
    notifier = make(sink)  # 既定の 16 ミリ秒
    start = time.monotonic()
    notifier.output("x", 1)
    assert wait_until(lambda: sink.scripts)
    assert time.monotonic() - start < 1.0  # 待ち続けない
    assert sink.times[0] - start >= 0.010  # すぐには送らず、少しためる


def test_sixty_five_thousand_five_hundred_thirty_six_chars_are_sent_without_waiting(make):
    sink = Sink()
    notifier = make(sink, flush_seconds=30.0)  # 時間では送られない
    notifier.output("a" * (MAX_CHARS - 1), 1)
    time.sleep(0.05)
    assert sink.scripts == []
    notifier.output("b", 1)  # 6万5536文字に届いた
    assert wait_until(lambda: sink.scripts, 2.0)
    assert [e["chars"] for e in sink.events] == [MAX_CHARS]
    assert MAX_CHARS == 65536


def test_a_single_huge_chunk_is_split_so_that_no_notice_exceeds_the_limit(make):
    sink = Sink()
    notifier = make(sink, flush_seconds=30.0)
    notifier.output("z" * (MAX_CHARS * 2 + 5), 1)
    assert wait_until(lambda: len(sink.scripts) >= 2)
    notifier.event({"type": "closed"})  # たまっている端を出させる
    assert wait_until(lambda: len(sink.scripts) == 4)
    chars = [e["chars"] for e in sink.events if e["type"] == "output"]
    assert chars == [MAX_CHARS, MAX_CHARS, 5] and all(c <= MAX_CHARS for c in chars)


def test_chars_counts_python_characters_not_javascript_units(make):
    sink = Sink()
    notifier = make(sink, flush_seconds=0.05)
    notifier.output("😀😀a", 1)  # JavaScript では5と数える。Python では3
    assert wait_until(lambda: sink.scripts)
    assert sink.events[0]["chars"] == 3


def test_a_new_connection_number_is_not_mixed_into_the_previous_notice(make):
    sink = Sink()
    notifier = make(sink, flush_seconds=0.3)
    notifier.output("old", 1)
    notifier.output("new", 2)
    assert wait_until(lambda: len(sink.scripts) >= 2)
    assert [(e["gen"], e["text"]) for e in sink.events] == [(1, "old"), (2, "new")]


# ---- 事件の前に出力 ----


def test_output_is_sent_before_the_event_that_follows_it(make):
    sink = Sink()
    notifier = make(sink, flush_seconds=30.0)
    notifier.output("last output", 1)
    notifier.event({"type": "closed", "reason": "disconnected"})
    assert wait_until(lambda: len(sink.scripts) == 2)
    assert [e["type"] for e in sink.events] == ["output", "closed"]


# ---- 送る役は1本・失敗しても止まらない ----


def test_one_thread_sends_everything(make):
    def alive() -> int:
        return [t.name for t in threading.enumerate()].count("screen-notifier")

    before = alive()  # ほかのテストが残したスレッドは数えない
    sink = Sink()
    notifier = make(sink, flush_seconds=0.01)

    def feed(tag: str) -> None:
        for i in range(30):
            notifier.output(f"{tag}{i}", 1)
            notifier.event({"type": "notice", "n": i})

    threads = [threading.Thread(target=feed, args=(tag,)) for tag in "ab"]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert wait_until(lambda: sum(e["type"] == "notice" for e in sink.events) == 60)
    assert sink.threads == {"screen-notifier"}
    assert alive() == before + 1  # 送る役のスレッドは、知らせを出す側が何本あっても1本


def test_a_failing_send_does_not_stop_the_thread(make):
    seen: list[str] = []

    def send(script: str) -> None:
        seen.append(script)
        if len(seen) == 1:
            raise RuntimeError("窓が閉じた")

    notifier = make(send)
    notifier.event({"type": "notice", "n": 1})
    notifier.event({"type": "notice", "n": 2})
    assert wait_until(lambda: len(seen) == 2)
    assert notifier.thread is not None and notifier.thread.is_alive()


def test_stop_sends_what_is_left_and_is_idempotent():
    sink = Sink()
    notifier = ScreenNotifier(sink, flush_seconds=30.0)
    notifier.start()
    notifier.output("rest", 1)
    notifier.stop()
    notifier.stop()
    assert [e["text"] for e in sink.events] == ["rest"]
    notifier.output("after", 1)  # 止めた後は受けない
    assert len(sink.scripts) == 1


def test_start_twice_is_refused_and_bad_arguments_too():
    notifier = ScreenNotifier(lambda s: None)
    notifier.start()
    try:
        with pytest.raises(RuntimeError):
            notifier.start()
    finally:
        notifier.stop()
    with pytest.raises(ValueError):
        ScreenNotifier(lambda s: None, flush_seconds=0)
    with pytest.raises(ValueError):
        ScreenNotifier(lambda s: None, max_chars=0)


# ---- 受け取り口を呼ぶ式 ----

NASTY = [
    "</script><script>alert(1)</script>",
    'He said "hi" and \'bye\'',
    "line1\nline2\r\nline3",
    "sep\u2028and\u2029here",
    "emoji 😀 \U0001f468‍\U0001f469 日本語",
    "back\\slash \\u0041 \\",
    "<!-- --> & &amp; ]]>",
    "nul\x00ctl\x1b[31m\x7f",
]


@pytest.mark.parametrize("text", NASTY)
def test_the_receive_expression_survives_dangerous_text(text):
    event = {"type": "output", "text": text, "chars": len(text), "gen": 1}
    script = receive_script(event)
    assert script.startswith("window.commandpilot.receive(") and script.endswith(")")
    payload = script[len("window.commandpilot.receive("):-1]
    assert json.loads(payload) == event  # 読み戻すと元と同じ
    for bad in ("\n", "\r", "\u2028", "\u2029", "<", ">", "&"):
        assert bad not in payload  # 生の改行・行の区切り・< > & が無い
    assert payload.isascii()
    assert "</script" not in script.lower()


def test_the_receive_expression_is_a_single_call_with_balanced_quotes():
    text = '");alert(1);("'
    script = receive_script({"type": "output", "text": text})
    payload = script[len("window.commandpilot.receive("):-1]
    assert json.loads(payload)["text"] == text
    assert script.count("window.commandpilot.receive(") == 1


def test_event_needs_a_string_type():
    with pytest.raises(ValueError):
        encode_event({"text": "x"})
    with pytest.raises(ValueError):
        receive_script({"type": 1})
