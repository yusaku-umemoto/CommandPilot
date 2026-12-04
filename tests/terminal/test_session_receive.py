"""端末のセッションの受信：文字コード・分配・受け手の失敗・切断・シリアルの改行・大きさの変更（REQ-13）。"""

from __future__ import annotations

import pytest

from commandpilot.terminal.decode import codec_name
from commandpilot.terminal.sendport import KIND_CLOSED, KIND_RECEIVER_FAILED
from commandpilot.terminal.session import RECEIVER_KINDS
from tests.terminal.fakes import Collector, make_session, wait_until


@pytest.fixture
def sessions():
    made = []

    def make(*args, **kwargs):
        result = make_session(*args, **kwargs)
        made.append(result[0])
        return result

    yield make
    for session in made:
        session.close()


# ---- 文字コード ----


@pytest.mark.parametrize("encoding", ["utf-8", "shift_jis", "euc-jp"])
def test_japanese_split_inside_a_character_comes_out_whole(sessions, encoding: str):
    text = "機器の設定を確認する\r\n"
    data = text.encode(codec_name(encoding))
    chunks = [data[i:i + 1] for i in range(len(data))]
    session, _link, _events = sessions(chunks, encoding=encoding, start=False)
    log = Collector()
    session.add_receiver("log", log)
    session.start()
    assert wait_until(lambda: log.text == text), log.text


def test_unreadable_bytes_become_replacement_characters_and_reading_goes_on(sessions):
    session, _link, _events = sessions([b"ab\xff", b"cd", "語".encode()], start=False)
    log = Collector()
    session.add_receiver("log", log)
    session.start()
    assert wait_until(lambda: log.text == "ab�cd語"), log.text


def test_unfinished_character_is_flushed_when_the_connection_ends(sessions):
    link_chunks = [b"ok\xe3\x81"]
    session, link, _events = sessions(link_chunks, start=False)
    log = Collector()
    session.add_receiver("log", log)
    session.start()
    link.end()
    assert wait_until(lambda: log.text == "ok�"), log.text


# ---- 分配 ----


def test_six_receivers_get_the_same_chunks_in_the_same_order(sessions):
    shared: list = []
    session, _link, _events = sessions([b"one", b"two", b"three"], start=False)
    receivers = {kind: Collector(kind, shared) for kind in RECEIVER_KINDS}
    for kind in ("copy", "ai", "watch", "screen_model", "log", "screen"):  # 登録の順は渡す順と関係ない（watch は REQ-23、ai は REQ-42）
        session.add_receiver(kind, receivers[kind])
    session.start()
    assert wait_until(lambda: len(shared) == 18)
    assert RECEIVER_KINDS[-2:] == ("ai", "copy") and RECEIVER_KINDS.index("ai") > RECEIVER_KINDS.index("watch")  # 見えない画面とログインの見張りの後
    expected = [(kind, text) for text in ("one", "two", "three") for kind in RECEIVER_KINDS]
    assert shared == expected


def test_a_failing_receiver_does_not_stop_the_others_and_is_reported_once(sessions):
    session, _link, events = sessions([b"a", b"b", b"c"], start=False)
    log, model = Collector(), Collector()
    calls = []

    def broken(text: str) -> None:
        calls.append(text)
        raise RuntimeError("secret device output")

    session.add_receiver("screen", broken)
    session.add_receiver("log", log)
    session.add_receiver("screen_model", model)
    session.start()
    assert wait_until(lambda: log.text == "abc" and model.text == "abc")
    assert calls == ["a", "b", "c"]
    assert wait_until(lambda: events.count(KIND_RECEIVER_FAILED) == 1)
    failed = events.of(KIND_RECEIVER_FAILED)[0]
    assert failed.reason == "screen"
    assert "RuntimeError" in failed.message and "secret" not in failed.message
    assert session.undrawn == 0  # 失敗した分は未描画に足さない


def test_a_receiver_that_recovers_is_reported_again_on_the_next_failure(sessions):
    session, _link, events = sessions([b"1", b"2", b"3"], start=False)
    seen = []

    def flaky(text: str) -> None:
        seen.append(text)
        if text != "2":
            raise ValueError("x")

    session.add_receiver("copy", flaky)
    session.start()
    assert wait_until(lambda: seen == ["1", "2", "3"])
    assert wait_until(lambda: events.count(KIND_RECEIVER_FAILED) == 2)


def test_removed_receiver_gets_nothing_more(sessions):
    session, link, _events = sessions(start=False)
    first, second = Collector(), Collector()
    session.add_receiver("log", first)
    session.add_receiver("copy", second)
    session.start()
    link.feed(b"a")
    assert wait_until(lambda: first.text == "a" and second.text == "a")
    session.remove_receiver("log")
    session.remove_receiver("log")  # 登録がなくてもよい
    link.feed(b"b")
    assert wait_until(lambda: second.text == "ab")
    assert first.text == "a"


def test_registering_the_same_kind_twice_is_value_error_and_unknown_kind_too(sessions):
    session, _link, _events = sessions(start=False)
    session.add_receiver("log", Collector())
    with pytest.raises(ValueError):
        session.add_receiver("log", Collector())
    with pytest.raises(ValueError):
        session.add_receiver("tab", Collector())
    session.remove_receiver("log")
    session.add_receiver("log", Collector())  # 外した後は登録できる


def test_start_twice_is_runtime_error(sessions):
    session, _link, _events = sessions()
    with pytest.raises(RuntimeError):
        session.start()


def test_event_handler_that_raises_does_not_stop_other_handlers(sessions):
    session, link, events = sessions(start=False)

    def bad(_event) -> None:
        raise RuntimeError("x")

    session.add_event_handler(bad)
    session.start()
    link.end()
    assert wait_until(lambda: events.count(KIND_CLOSED) == 1)


# ---- 切断・閉じる ----


def test_disconnect_is_reported_once_and_close_afterwards_adds_nothing(sessions):
    session, link, events = sessions([b"bye"], start=False)
    log = Collector()
    session.add_receiver("log", log)
    session.start()
    link.end()
    assert wait_until(lambda: events.count(KIND_CLOSED, "disconnected") == 1)
    assert log.text == "bye"
    session.close()
    assert events.count(KIND_CLOSED) == 1


def test_close_reports_user_once_writes_nothing_and_can_be_called_many_times(sessions):
    session, link, events = sessions()
    session.close()
    session.close()
    session.close()
    assert events.count(KIND_CLOSED, "user") == 1
    assert events.count(KIND_CLOSED) == 1
    assert link.send_attempts == 0
    assert link.close_count == 1


def test_close_before_start_is_fine(sessions):
    session, link, events = sessions(start=False)
    session.close()
    session.close()
    assert link.send_attempts == 0
    assert link.close_count == 1


# ---- シリアルの受信の改行 ----


def test_serial_adds_cr_in_front_of_lf_by_default_even_across_chunks(sessions):
    session, _link, _events = sessions([b"a\nb\r", b"\nc\n"], kind="serial", start=False)
    log = Collector()
    session.add_receiver("log", log)
    assert session.serial_crlf is True
    session.start()
    assert wait_until(lambda: log.text == "a\r\nb\r\nc\r\n"), log.text


def test_serial_can_turn_it_off_per_connection(sessions):
    session, _link, _events = sessions([b"a\nb\r\nc\n"], kind="serial", serial_crlf=False, start=False)
    log = Collector()
    session.add_receiver("log", log)
    assert session.serial_crlf is False
    session.start()
    assert wait_until(lambda: log.text == "a\nb\r\nc\n"), log.text


def test_serial_setting_can_be_switched_while_running(sessions):
    session, link, _events = sessions(kind="serial", start=False)
    log = Collector()
    session.add_receiver("log", log)
    session.start()
    link.feed(b"a\n")
    assert wait_until(lambda: log.text == "a\r\n")
    session.set_serial_crlf(False)
    link.feed(b"b\n")
    assert wait_until(lambda: log.text == "a\r\nb\n"), log.text


@pytest.mark.parametrize("kind", ["ssh", "telnet"])
def test_ssh_and_telnet_have_no_such_setting(sessions, kind: str):
    for value in (True, False):
        with pytest.raises(ValueError):
            sessions(kind=kind, serial_crlf=value, start=False)
    session, link, _events = sessions([b"a\nb\n"], kind=kind, start=False)
    assert session.serial_crlf is False
    with pytest.raises(ValueError):
        session.set_serial_crlf(True)
    log = Collector()
    session.add_receiver("log", log)
    session.start()
    assert wait_until(lambda: log.text == "a\nb\n"), log.text  # 変換しない


# ---- 大きさの変更 ----


def test_ssh_resize_reaches_the_link(sessions):
    session, link, _events = sessions(kind="ssh", start=False)
    session.resize(132, 43)
    assert link.resizes == [(132, 43)]
    assert session.size == (132, 43)


def test_telnet_resize_reaches_the_link(sessions):
    """Telnet は接続の部品へ伝える（NAWS を送るかどうかは接続の部品が決める。REQ-14）。"""
    session, link, _events = sessions(kind="telnet", start=False)
    session.resize(100, 30)
    assert session.size == (100, 30)
    assert link.resizes == [(100, 30)]
    assert link.send_attempts == 0


def test_serial_resize_only_remembers_the_size(sessions):
    session, link, _events = sessions(kind="serial", start=False)
    session.resize(100, 30)
    assert session.size == (100, 30)
    assert link.resizes == []
    assert link.send_attempts == 0


@pytest.mark.parametrize("columns, rows", [(0, 24), (80, 0), (-1, 5)])
def test_resize_below_one_is_value_error(sessions, columns: int, rows: int):
    session, link, _events = sessions(kind="ssh", start=False)
    with pytest.raises(ValueError):
        session.resize(columns, rows)
    assert link.resizes == []
    assert session.size == (80, 24)
