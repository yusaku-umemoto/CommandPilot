"""バグ調査（2026-12-09）：複数行の貼り付けの途中で AI の番が始まったときの、送りかけの行の扱い。

人が複数行を貼り付けている途中（行の途中まで機器へ送った所）で AI の番が始まると、ADR-0010 の決まりで残りが捨てられ、
半端な行が機器の入力行に残っていた。その後 AI がコマンドを送ると、半端な行の続きにつながって意図しないコマンドになりえた。

決定（決定者 2026-12-09）：行の途中なら、その行の終わりまで AI の番を待たせる。貼り付けの残りの行は今までどおり捨てる。
待つ上限（`PASTE_LINE_WAIT_SECONDS`）を過ぎたとき・改行の無い最後の行の途中だったときは、送りかけの行が残ったとして AI の送信を断る。
判断は Python の送信の口（`terminal/sendport.py`）でする。画面は開かない。接続は偽のリンク・偽の端末。値はすべて架空。
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from commandpilot.safety.gate import reasons
from commandpilot.safety.gate.run_result import RunStatus
from commandpilot.terminal import sendport
from commandpilot.terminal.sendport import DROPPED, KIND_INPUT_DROPPED, SENT
from tests.safety.gate.fake_device import FakeDevice
from tests.safety.gate.run_support import make_run_gate
from tests.safety.gate.support import step
from tests.terminal.fakes import make_session, wait_until


@pytest.fixture
def make():
    made = []

    def factory(*args, **kwargs):
        result = make_session(*args, **kwargs)
        made.append(result[0])
        return result

    yield factory
    for session in made:
        session.close()


@pytest.fixture
def device_world(tmp_path: Path):
    devices: list[FakeDevice] = []

    def build(**options):
        device = FakeDevice()
        devices.append(device)
        return make_run_gate(device, tmp_path, **options)

    yield build
    for device in devices:
        device.close()


# ---- 送信の口：行の終わりまで待つ ----


def test_the_ai_turn_waits_until_the_pasted_line_ends_and_the_rest_is_dropped(make):
    session, link, events = make()
    session.send_paste("show clock\nshow users\nshow ip route\n", char_delay_ms=20)
    assert wait_until(lambda: len(link.sent_bytes) >= 3)  # 1行目の途中
    token = session.begin_ai_turn()
    # 番を取って戻った時点で、1行目は改行まで送り終えている（半端な行は残っていない）
    assert link.sent_bytes == b"show clock\r"
    assert session.has_unsent_typing is False
    ticket = session.send_ai(token, "show version\r")
    assert ticket.wait(2) == SENT
    assert wait_until(lambda: link.sent_bytes == b"show clock\rshow version\r"), link.sent_bytes
    time.sleep(0.1)
    assert link.sent_bytes == b"show clock\rshow version\r"  # 2行目・3行目は送らない（ADR-0010 のまま）
    assert events.count(KIND_INPUT_DROPPED, "ai_turn") == 1
    assert events.count(KIND_INPUT_DROPPED, sendport.DROP_PASTE_LINE) == 0
    session.end_ai_turn(token)


def test_the_rest_of_the_paste_is_not_sent_even_when_the_turn_ends_right_after(make):
    session, link, _events = make()
    session.send_paste("aaaa\nbbbb\ncccc", char_delay_ms=15)
    assert wait_until(lambda: len(link.sent_bytes) >= 2)
    token = session.begin_ai_turn()
    assert session.end_ai_turn(token) is True  # すぐ人に戻っても
    time.sleep(0.15)
    assert link.sent_bytes == b"aaaa\r"  # 残りの行は送らない


def test_a_line_that_does_not_end_in_time_stops_the_ai_send_and_says_why(make, monkeypatch):
    monkeypatch.setattr(sendport, "PASTE_LINE_WAIT_SECONDS", 0.2, raising=False)
    session, link, events = make()
    session.send_paste("show clock\nshow users\n", char_delay_ms=1000)  # 1文字に1秒：上限までに行は終わらない
    assert wait_until(lambda: len(link.sent_bytes) >= 1)
    started = time.monotonic()
    token = session.begin_ai_turn()
    assert time.monotonic() - started < 1.5  # 上限で戻る（行の終わりまで待ち続けない）
    assert session.has_unsent_typing is True  # 送りかけの行が入力行に残っている
    ticket = session.send_ai(token, "show version\r")
    assert (ticket.result, ticket.reason) == (DROPPED, "paste_line")
    time.sleep(0.05)
    assert b"show version" not in link.sent_bytes and b"\r" not in link.sent_bytes
    notes = events.of(KIND_INPUT_DROPPED, "paste_line")
    assert notes and "送りかけの行が残っている" in notes[0].message
    assert all("show" not in note.message for note in notes)  # 知らせの文に、送ろうとした文字は入れない


def test_a_last_line_without_a_newline_stops_the_ai_until_the_human_clears_the_line(make):
    session, link, _events = make()
    session.send_paste("x" * 200, char_delay_ms=5)  # 改行の無い1行：行の終わり（改行）は来ない
    assert wait_until(lambda: len(link.sent_bytes) >= 3)
    token = session.begin_ai_turn()
    assert session.has_unsent_typing is True
    assert session.send_ai(token, "ls\r").result == DROPPED
    assert session.switch_to_manual() is True
    session.send_keys("\x15")  # 人が Ctrl+U で行を消す
    assert session.has_unsent_typing is False
    assert wait_until(lambda: link.sent_bytes.endswith(b"\x15"))  # 機器へ届いてから次の番を取る
    token = session.begin_ai_turn()
    assert session.send_ai(token, "ls\r").wait(2) == SENT
    assert wait_until(lambda: link.sent_bytes.endswith(b"\x15ls\r"))


def test_ctrl_c_clears_the_left_line_but_a_stop_without_ctrl_c_keeps_it(make):
    session, link, _events = make()
    session.send_paste("abcdefgh\nijkl\n", char_delay_ms=10)
    assert wait_until(lambda: len(link.sent_bytes) >= 2)
    session.abort(False)  # 「次を送らない」：貼り付けを行の途中で止める
    assert session.has_unsent_typing is True
    session.send_ctrl_c()  # Ctrl+C で入力行は消える
    assert session.has_unsent_typing is False


# ---- 送信ゲートを通した1手：半端な行の続きに AI のコマンドをつなげない ----


def test_an_ai_step_during_a_paste_starts_after_the_pasted_line(device_world):
    w = device_world()
    w.device.script("ls /var/log", output="a.log\r\n")
    w.device.session.send_paste("ls /tmp\nls /etc\n", char_delay_ms=20)
    assert wait_until(lambda: len(w.device.link.sent_bytes) >= 2)  # 1行目の途中
    result = w.run(step("ls /var/log"))
    lines = w.device.link.lines
    assert lines[0] == "ls /tmp"  # 貼り付けの1行目は、改行まで送ってから
    assert all(not line.startswith("ls /tmpls") and not line.startswith("lsls") for line in lines)
    assert "ls /etc" not in lines  # 2行目は捨てる
    if result.status is RunStatus.FINISHED:  # 画面がまだ前の行の出力を受けている間なら、ゲートは送らずに人に渡す（どちらでもつながらない）
        assert lines[1].startswith("ls /var/log ; printf ")


def test_an_ai_step_is_refused_when_the_pasted_line_does_not_end_in_time(device_world, monkeypatch):
    monkeypatch.setattr(sendport, "PASTE_LINE_WAIT_SECONDS", 0.2, raising=False)
    w = device_world()
    w.device.session.send_paste("ls /tmp\nls /etc\n", char_delay_ms=1000)
    assert wait_until(lambda: len(w.device.link.sent_bytes) >= 1)
    result = w.run(step("ls /var/log"))
    assert result.status is RunStatus.STOPPED and result.stop.code == reasons.UNSENT_TYPING
    assert w.device.link.lines == []  # 機器はまだ1行も受け取っていない（半端な行の続きに何も送っていない）
    assert b"ls /var/log" not in w.device.link.sent_bytes
