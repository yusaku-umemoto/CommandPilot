"""端末ログの書き手：人が一時停止する・再開する・ファイルを切り替える（REQ-31。ADR-0008 決定2 の注記）。

時計は偽物。止めている間は①②のどちらにも書かない。再開すると、止めていた時間が②に1行残る。切り替えは止めている間だけで、
古い②の最後に log_switched、新しい②の頭に continued_from つきの接続の行と log_paused が書かれる。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.terminal.logs.writer import (
    STATE_FAILED,
    STATE_PAUSED,
    STATE_RECORDING,
    LogSwitchError,
)
from commandpilot.terminal.sendport import AI, KEYS, PASTE, REGISTERED, TerminalEvent, KIND_HOLD
from tests.terminal.logs.helpers import FlakyOpener, Rig, read_events


def of_kind(rig: Rig, kind: str) -> list[dict]:
    return [record for record in rig.events() if record["kind"] == kind]


def sizes(rig: Rig) -> tuple[int, int]:
    return rig.writer.raw_path.stat().st_size, rig.writer.events_path.stat().st_size


def test_the_state_is_recording_paused_or_failed(tmp_path: Path):
    rig = Rig(tmp_path)
    assert rig.writer.state == STATE_RECORDING and rig.writer.paused is False
    assert rig.writer.pause() is True
    assert rig.writer.state == STATE_PAUSED and rig.writer.paused is True
    assert rig.writer.pause() is False  # もう止めている
    assert rig.writer.resume() is True and rig.writer.state == STATE_RECORDING
    assert rig.writer.resume() is False  # 止めていない


def test_nothing_is_written_to_either_file_while_paused(tmp_path: Path):
    rig = Rig(tmp_path, timestamps=False)
    rig.writer.receive("before\r\n", 0)
    rig.writer.pause()
    before = sizes(rig)
    rig.writer.receive("secret output\r\n", 8)
    rig.writer.sent(KEYS, "ls\r")
    rig.writer.sent(PASTE, "pasted\r")
    rig.writer.sent(REGISTERED, "registered\r")
    rig.writer.sent(AI, "show version\r")
    rig.writer.event(TerminalEvent(KIND_HOLD, "on", "止めた"))
    rig.clock.advance(10)
    rig.mono.advance(100)
    rig.writer.tick()
    assert sizes(rig) == before  # 生ログも注釈付きログも増えない
    assert rig.raw_text() == "before\r\n"
    assert rig.kinds() == ["connect"]


def test_resume_leaves_one_line_with_the_time_that_was_stopped(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.clock.advance(5)
    rig.writer.pause()
    rig.clock.advance(65)
    rig.writer.resume()
    paused = of_kind(rig, "log_paused")
    assert len(paused) == 1
    line = paused[0]
    assert line["start"] == "2026-11-15T10:23:50.123+09:00" and line["end"] == "2026-11-15T10:24:55.123+09:00"
    assert line["reason"] == "人が止めた" and line["at"] == line["end"]


def test_output_received_while_paused_is_counted_but_not_written_and_writing_continues_after_resume(tmp_path: Path):
    rig = Rig(tmp_path, timestamps=False)
    rig.writer.receive("one\r\n", 0)
    rig.writer.pause()
    rig.writer.receive("lost\r\n", 5)
    assert rig.writer.received_chars == 11  # 通し番号は数え続ける
    rig.writer.resume()
    rig.writer.receive("two\r\n", 11)
    assert rig.raw_text() == "one\r\ntwo\r\n"
    assert rig.writer.failed is False  # 通し番号に隙間があっても、書けないときの扱いにはならない


def test_pausing_flushes_the_keystrokes_in_progress_first(tmp_path: Path):
    rig = Rig(tmp_path)
    for char in "show ver":
        rig.writer.sent(KEYS, char)
    assert of_kind(rig, "send") == []
    rig.writer.pause()
    sends = of_kind(rig, "send")
    assert [s["text"] for s in sends] == ["show ver"]  # 止める前の分は残る


def test_pausing_during_a_password_prompt_writes_one_password_line_and_ends_that_state(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.receive("Password: ", 0)
    rig.writer.sent(KEYS, "s")
    rig.writer.sent(KEYS, "e")  # パスワードの入力中（中身は書かない）
    rig.writer.pause()
    assert [r["kind"] for r in rig.events()] == ["connect", "password_input"]
    rig.writer.resume()
    rig.writer.sent(KEYS, "ls\r")  # 再開後の入力は、パスワードの入力中の扱いにならない
    sends = of_kind(rig, "send")
    assert [(s["by"], s["text"]) for s in sends] == [("human", "ls\r")]
    assert "se" not in rig.raw_text()


def test_the_periodic_retry_is_not_tried_while_paused_and_a_failed_state_can_be_paused(tmp_path: Path):
    opener = FlakyOpener()
    rig = Rig(tmp_path, opener=opener, retry_seconds=5.0)
    opener.fail_writes = True
    rig.writer.sent(PASTE, "x\r")
    assert rig.writer.state == STATE_FAILED
    assert rig.writer.pause() is True and rig.writer.state == STATE_PAUSED  # 書けない状態でも止められる
    opener.plug_in()
    opened_before = len(opener.opened)
    rig.mono.advance(60)
    rig.writer.tick()
    assert len(opener.opened) == opened_before  # 止めている間は、書き直しを試さない
    assert rig.control.held is True
    rig.writer.resume()
    rig.mono.advance(1)
    rig.writer.tick()
    assert rig.writer.state == STATE_RECORDING and rig.control.held is False  # 再開すると、書き直しで書けるようになる
    assert len(of_kind(rig, "log_gap")) == 1


# ---- 切り替え ----


def test_switching_while_recording_is_refused_and_nothing_changes(tmp_path: Path):
    rig = Rig(tmp_path)
    old = rig.writer.raw_path
    with pytest.raises(LogSwitchError) as caught:
        rig.writer.switch("new-name", tmp_path / "other")
    assert "一時停止" in caught.value.message
    assert rig.writer.raw_path == old and not (tmp_path / "other").exists()
    assert rig.writer.state == STATE_RECORDING


def test_switching_while_paused_continues_in_new_files_and_leaves_the_old_ones_closed(tmp_path: Path):
    rig = Rig(tmp_path, timestamps=False)
    rig.writer.receive("old output\r\n", 0)
    rig.writer.sent(KEYS, "ls\r")
    old_raw, old_events = rig.writer.raw_path, rig.writer.events_path
    rig.clock.advance(30)
    rig.writer.pause()
    rig.clock.advance(30)
    other = tmp_path / "elsewhere"
    paths = rig.writer.switch("My Session", other)
    assert paths.raw == other / "My_Session.log" and paths.events == other / "My_Session.events.jsonl"
    assert rig.writer.raw_path == paths.raw and rig.writer.events_path == paths.events
    assert rig.writer.directory == other and rig.writer.state == STATE_RECORDING and rig.writer.paused is False
    # 続きは新しい名前に書かれる（生ログ・注釈付きログの両方）
    rig.writer.receive("new output\r\n", 12)
    rig.writer.sent(KEYS, "pwd\r")
    assert paths.raw.read_bytes().decode("utf-8") == "new output\r\n"
    new_events = read_events(paths.events)
    assert [r["kind"] for r in new_events] == ["connect", "log_paused", "send"]
    assert new_events[0]["continued_from"] == old_raw.name and new_events[0]["raw_log"] == "My_Session.log"
    assert new_events[1]["reason"] == "人が止めた" and new_events[1]["start"] < new_events[1]["end"]
    assert new_events[2]["text"] == "pwd\r"
    # 古いファイルは閉じて残る：最後の行が log_switched で、新しいファイルを指す。古い①は古い出力のまま
    old_records = read_events(old_events)
    assert [r["kind"] for r in old_records] == ["connect", "send", "log_switched"]
    assert old_records[-1]["raw_log"] == "My_Session.log"
    assert old_raw.read_bytes().decode("utf-8") == "old output\r\n"
    assert "continued_from" not in old_records[0]


def test_the_same_name_gets_a_number_and_an_existing_file_is_never_overwritten(tmp_path: Path):
    rig = Rig(tmp_path)
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "name.log").write_text("keep me", "utf-8")
    rig.writer.pause()
    paths = rig.writer.switch("name", other)
    assert paths.raw.name == "name_2.log" and paths.events.name == "name_2.events.jsonl"
    assert (other / "name.log").read_text("utf-8") == "keep me"
    rig.writer.pause()
    again = rig.writer.switch("name.log", other)  # 末尾の .log は取る
    assert again.raw.name == "name_3.log"


@pytest.mark.parametrize("bad", ["", "   ", ".", "..", "CON", "nul.txt", "com1", "LPT9"])
def test_a_name_that_cannot_be_used_is_refused_and_stays_paused(tmp_path: Path, bad: str):
    rig = Rig(tmp_path)
    old = rig.writer.raw_path
    rig.writer.pause()
    with pytest.raises(LogSwitchError):
        rig.writer.switch(bad, tmp_path / "x")
    assert rig.writer.state == STATE_PAUSED and rig.writer.raw_path == old


def test_a_switch_that_cannot_create_the_files_stays_paused_and_keeps_the_old_files_open(tmp_path: Path):
    opener = FlakyOpener()
    rig = Rig(tmp_path, opener=opener)
    old_raw, old_events = rig.writer.raw_path, rig.writer.events_path
    rig.writer.pause()
    opener.fail_open = True
    with pytest.raises(LogSwitchError) as caught:
        rig.writer.switch("new", tmp_path / "usb")
    assert "停止したまま" in caught.value.message
    opener.plug_in()
    assert rig.writer.state == STATE_PAUSED and rig.writer.raw_path == old_raw and rig.writer.events_path == old_events
    assert [r["kind"] for r in read_events(old_events)] == ["connect"]  # log_switched は書いていない
    rig.writer.resume()  # 古いファイルは開いたままなので、そのまま続きを書ける
    rig.writer.sent(PASTE, "x\r")
    assert [r["kind"] for r in rig.events()] == ["connect", "log_paused", "send"]


def test_switching_from_a_failed_state_writes_the_gap_in_the_new_file_and_lifts_the_hold(tmp_path: Path):
    opener = FlakyOpener()
    rig = Rig(tmp_path, opener=opener)
    opener.fail_writes = True
    rig.writer.sent(PASTE, "x\r")
    assert rig.writer.state == STATE_FAILED and rig.control.held is True
    rig.writer.pause()
    opener.plug_in()
    paths = rig.writer.switch("recovered", tmp_path / "good")
    assert rig.writer.state == STATE_RECORDING and rig.control.held is False
    kinds = [r["kind"] for r in read_events(paths.events)]
    assert kinds == ["connect", "log_gap", "log_paused"]
    assert "recovered" in rig.control.reasons()  # 「書けるようになった」を知らせる


def test_disconnecting_while_paused_writes_the_paused_time_and_the_disconnect_then_closes(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.clock.advance(1)
    rig.writer.pause()
    rig.clock.advance(20)
    rig.writer.disconnect("disconnected", "切れた")
    kinds = rig.kinds()
    assert kinds[-2:] == ["log_paused", "disconnect"]
    paused = of_kind(rig, "log_paused")[0]
    assert paused["start"] == "2026-11-15T10:23:46.123+09:00" and paused["end"] == "2026-11-15T10:24:06.123+09:00"
    assert rig.writer.closed is True
