"""端末ログの書き手：②の件・人の打鍵のまとめ・パスワード・書けないとき・空き・ページャ・切断（REQ-15）。

時計と経過時間は偽物で、決まった時刻にする。書き手は1つのスレッドから呼ぶ作りなので、ここでは直接呼ぶ。
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest

from commandpilot.terminal.logs.writer import ConnectionInfo, TerminalLogWriter
from commandpilot.terminal.sendport import (
    AI,
    KEYS,
    KIND_AI_TURN,
    KIND_CLOSED,
    KIND_HOLD,
    KIND_INPUT_DROPPED,
    KIND_PAUSED,
    KIND_RECEIVER_FAILED,
    KIND_RESUMED,
    KIND_TERMINAL_LOG,
    PASTE,
    REGISTERED,
    TerminalEvent,
)
from tests.terminal.logs.helpers import BIG, INFO, JST, START, FlakyOpener, Rig

MB = 1024 * 1024


def of_kind(rig: Rig, kind: str) -> list[dict]:
    return [record for record in rig.events() if record["kind"] == kind]


def type_keys(rig: Rig, text: str) -> None:
    for char in text:
        rig.writer.sent(KEYS, char)


# ---- ②の最初の行と時刻 ----


def test_the_first_line_is_the_connection_with_all_its_fields(tmp_path: Path):
    rig = Rig(tmp_path)
    first = rig.events()[0]
    assert first == {
        "at": "2026-11-15T10:23:45.123+09:00", "kind": "connect", "device_name": "core-sw01", "method": "ssh",
        "host": "192.0.2.10", "port": 22, "encoding": "utf-8", "raw_log": "20261115-102345_core-sw01_ssh.log",
        "timezone": "+09:00",
    }
    assert len(rig.events()) == 1


def test_a_serial_connection_has_the_port_name_as_host_and_no_port(tmp_path: Path):
    rig = Rig(tmp_path, info=ConnectionInfo("", "serial", "COM3", None, "shift_jis"))
    first = rig.events()[0]
    assert (first["method"], first["host"], first["port"], first["encoding"]) == ("serial", "COM3", None, "shift_jis")
    assert rig.writer.raw_path.name == "20261115-102345_COM3_serial.log"


def test_every_time_in_the_events_file_has_a_time_zone(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.sent(PASTE, "x\r")
    rig.clock.advance(1.5)
    rig.writer.sent(AI, "show version")
    rig.writer.disconnect("user", "閉じた")
    for record in rig.events():
        assert record["at"].endswith("+09:00") and "T" in record["at"] and len(record["at"]) == 29


# ---- send の誰が送ったか ----


def test_send_records_who_sent_it(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.sent(KEYS, "ls\r")
    rig.writer.sent(PASTE, "pasted\r")
    rig.writer.sent(REGISTERED, "registered\r")
    rig.writer.sent(AI, "show version\r")
    sends = of_kind(rig, "send")
    assert [(s["by"], s["text"]) for s in sends] == [
        ("human", "ls\r"), ("paste", "pasted\r"), ("registered", "registered\r"), ("ai", "show version\r")]


def test_an_ai_send_has_the_task_and_step_fields_left_empty(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.sent(AI, "show version\r")
    ai = of_kind(rig, "send")[0]
    assert "task" in ai and "step" in ai and ai["task"] is None and ai["step"] is None


def test_an_unknown_source_is_ignored(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.sent("robot", "x\r")
    rig.writer.sent(KEYS, "")
    assert rig.kinds() == ["connect"]


def test_a_paste_is_one_record_per_line(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.sent(PASTE, "line one\rline two\r")
    rig.writer.sent(PASTE, "last")
    assert [s["text"] for s in of_kind(rig, "send")] == ["line one\r", "line two\r", "last"]


# ---- 人の打鍵のまとめ方 ----


def test_human_keystrokes_are_one_record_until_enter(tmp_path: Path):
    rig = Rig(tmp_path)
    type_keys(rig, "show ver")
    assert of_kind(rig, "send") == []  # まだ書かない
    type_keys(rig, "sion\r")
    sends = of_kind(rig, "send")
    assert [s["text"] for s in sends] == ["show version\r"] and sends[0]["by"] == "human"


def test_the_record_carries_the_time_of_the_first_keystroke(tmp_path: Path):
    rig = Rig(tmp_path)
    type_keys(rig, "a")
    rig.clock.advance(0.5)
    rig.mono.advance(0.5)
    type_keys(rig, "b\r")
    record = of_kind(rig, "send")[0]
    assert record["first_at"] == "2026-11-15T10:23:45.123+09:00"
    assert record["at"] == "2026-11-15T10:23:45.623+09:00"


def test_ctrl_c_ends_a_record_and_is_part_of_it(tmp_path: Path):
    rig = Rig(tmp_path)
    type_keys(rig, "abc")
    rig.writer.sent(KEYS, "\x03")
    type_keys(rig, "next\r")
    assert [s["text"] for s in of_kind(rig, "send")] == ["abc\x03", "next\r"]


def test_a_gap_of_two_seconds_ends_a_record_when_the_next_key_comes(tmp_path: Path):
    rig = Rig(tmp_path)
    type_keys(rig, "ab")
    rig.mono.advance(1.9)
    type_keys(rig, "c")
    assert of_kind(rig, "send") == []  # 2秒は空いていない
    rig.mono.advance(2.0)
    type_keys(rig, "d\r")
    assert [s["text"] for s in of_kind(rig, "send")] == ["abc", "d\r"]


def test_a_gap_of_two_seconds_ends_a_record_on_the_next_tick_too(tmp_path: Path):
    rig = Rig(tmp_path)
    type_keys(rig, "ab")
    rig.mono.advance(1.0)
    rig.writer.tick()
    assert of_kind(rig, "send") == []
    rig.mono.advance(1.0)
    rig.writer.tick()
    assert [s["text"] for s in of_kind(rig, "send")] == ["ab"]
    rig.writer.tick()
    assert len(of_kind(rig, "send")) == 1  # 二重に書かない


def test_a_keystroke_text_with_enter_inside_splits_at_each_enter(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.sent(KEYS, "ls\rpwd\rcd")
    rig.writer.sent(KEYS, "\r\n")
    assert [s["text"] for s in of_kind(rig, "send")] == ["ls\r", "pwd\r", "cd\r\n"]


def test_a_crlf_enter_is_one_record_ending(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.sent(KEYS, "ls\r\n")
    assert [s["text"] for s in of_kind(rig, "send")] == ["ls\r\n"]


def test_a_paste_in_the_middle_of_typing_ends_the_typing_record_first(tmp_path: Path):
    rig = Rig(tmp_path)
    type_keys(rig, "ab")
    rig.writer.sent(PASTE, "pasted\r")
    sends = of_kind(rig, "send")
    assert [(s["by"], s["text"]) for s in sends] == [("human", "ab"), ("paste", "pasted\r")]


def test_an_ai_send_after_typing_ends_the_typing_record_first(tmp_path: Path):
    rig = Rig(tmp_path)
    type_keys(rig, "ab")
    rig.writer.sent(AI, "show\r")
    assert [(s["by"], s["text"]) for s in of_kind(rig, "send")] == [("human", "ab"), ("ai", "show\r")]


def test_the_order_of_records_follows_the_time_order(tmp_path: Path):
    rig = Rig(tmp_path)
    type_keys(rig, "x")
    rig.clock.advance(1)
    rig.writer.event(TerminalEvent(KIND_HOLD, "on", "止めた"))
    rig.clock.advance(1)
    rig.writer.sent(PASTE, "p\r")
    times = [record["at"] for record in rig.events()]
    assert times == sorted(times)
    assert rig.kinds() == ["connect", "send", "notice", "send"]


# ---- パスワード ----


@pytest.mark.parametrize("prompt", [
    "Password: ",
    "Password:",
    "login: admin\r\nPassword: ",
    "[sudo] password for admin: ",
    "Enter passphrase for key '/home/admin/.ssh/id_ed25519': ",
    "admin@192.0.2.10's password: ",
    "\x1b[1mPASSWORD:\x1b[0m ",
])
def test_what_is_typed_after_a_password_prompt_is_not_recorded(tmp_path: Path, prompt: str):
    rig = Rig(tmp_path)
    rig.writer.receive(prompt, 0)
    type_keys(rig, "S3cretPassw0rd")
    rig.writer.sent(KEYS, "\r")
    records = rig.events()
    assert [r["kind"] for r in records] == ["connect", "password_input"]
    assert records[1]["note"] == "パスワードを入力（記録しない）" and records[1]["by"] == "human"
    assert "S3cretPassw0rd" not in rig.writer.events_path.read_text(encoding="utf-8")


def test_the_password_text_is_not_in_the_events_file_at_all(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.receive("Password: ", 0)
    rig.writer.sent(KEYS, "hunter2xyz\r")
    assert "hunter2xyz" not in rig.writer.events_path.read_text(encoding="utf-8")
    assert [r["kind"] for r in rig.events()] == ["connect", "password_input"]


def test_an_ordinary_prompt_before_typing_records_the_keys(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.receive("router# ", 0)
    type_keys(rig, "show clock\r")
    assert [(r["kind"], r.get("text")) for r in rig.events()[1:]] == [("send", "show clock\r")]
    rig.writer.receive("show clock\r\n10:23:45\r\nadmin@host:~$ ", 8)
    type_keys(rig, "ls\r")
    assert [r.get("text") for r in of_kind(rig, "send")] == ["show clock\r", "ls\r"]


def test_after_the_password_enter_the_following_typing_is_recorded(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.receive("Password: ", 0)
    rig.writer.sent(KEYS, "secret\r")
    type_keys(rig, "enable\r")  # 機器から新しい文字が届く前でも、同じパスワードの行で二度は入らない
    rig.writer.receive("\r\nrouter#", 10)
    type_keys(rig, "show clock\r")
    assert [(r["kind"], r.get("text")) for r in rig.events()[1:]] == [
        ("password_input", None), ("send", "enable\r"), ("send", "show clock\r")]


def test_password_then_a_command_in_the_same_text_records_the_command(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.receive("Password: ", 0)
    rig.writer.sent(KEYS, "secret\rshow clock\r")
    assert [(r["kind"], r.get("text")) for r in rig.events()[1:]] == [
        ("password_input", None), ("send", "show clock\r")]


def test_a_second_password_prompt_is_hidden_again(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.receive("Password: ", 0)
    rig.writer.sent(KEYS, "first\r")
    rig.writer.receive("\r\nPassword: ", 10)
    rig.writer.sent(KEYS, "second\r")
    text = rig.writer.events_path.read_text(encoding="utf-8")
    assert "first" not in text and "second" not in text
    assert rig.kinds() == ["connect", "password_input", "password_input"]


@pytest.mark.parametrize("source, by", [(PASTE, "paste"), (REGISTERED, "registered")])
def test_a_paste_or_a_registered_command_after_a_password_prompt_is_not_recorded_either(tmp_path: Path, source: str, by: str):
    rig = Rig(tmp_path)
    rig.writer.receive("[sudo] password for admin: ", 0)
    rig.writer.sent(source, "S3cret\r")
    records = rig.events()
    assert [r["kind"] for r in records] == ["connect", "password_input"]
    assert records[1]["by"] == by
    assert "S3cret" not in rig.writer.events_path.read_text(encoding="utf-8")


def test_a_paste_of_a_password_and_commands_hides_only_the_first_line(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.receive("Password: ", 0)
    rig.writer.sent(PASTE, "S3cret\r")
    rig.writer.sent(PASTE, "ls\r")
    rig.writer.sent(PASTE, "pwd")
    assert [(r["kind"], r.get("text")) for r in rig.events()[1:]] == [
        ("password_input", None), ("send", "ls\r"), ("send", "pwd")]


def test_an_ai_send_is_not_treated_as_a_password(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.receive("Password: ", 0)
    rig.writer.sent(AI, "show version\r")
    assert [(r["kind"], r.get("text")) for r in rig.events()[1:]] == [("send", "show version\r")]


def test_a_password_prompt_added_by_the_user_hides_the_typing(tmp_path: Path):
    rig = Rig(tmp_path, password_prompts=("Kennwort",))
    rig.writer.receive("Bitte Kennwort eingeben: ", 0)
    rig.writer.sent(KEYS, "geheim\r")
    assert rig.kinds() == ["connect", "password_input"]
    assert "geheim" not in rig.writer.events_path.read_text(encoding="utf-8")


def test_an_added_shape_with_a_trailing_space_hides_the_typing(tmp_path: Path):
    rig = Rig(tmp_path, password_prompts=("Kennwort: ",))
    rig.writer.receive("Bitte Kennwort: ", 0)
    rig.writer.sent(KEYS, "geheim\r")
    assert rig.kinds() == ["connect", "password_input"]
    assert "geheim" not in rig.writer.events_path.read_text(encoding="utf-8")


def test_added_shapes_do_not_remove_the_fixed_ones(tmp_path: Path):
    rig = Rig(tmp_path, password_prompts=("Kennwort",))
    rig.writer.receive("Password: ", 0)
    rig.writer.sent(KEYS, "geheim\r")
    assert rig.kinds() == ["connect", "password_input"]


def test_ctrl_c_while_typing_a_password_leaves_a_password_input_and_the_ctrl_c(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.receive("Password: ", 0)
    type_keys(rig, "abc")
    rig.writer.sent(KEYS, "\x03")
    assert [(r["kind"], r.get("text")) for r in rig.events()[1:]] == [("password_input", None), ("send", "\x03")]
    type_keys(rig, "ls\r")  # もうパスワードの入力中ではない
    assert of_kind(rig, "send")[-1]["text"] == "ls\r"


def test_ctrl_c_at_a_password_prompt_with_nothing_typed_leaves_only_the_ctrl_c(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.receive("Password: ", 0)
    rig.writer.sent(KEYS, "\x03")
    assert [(r["kind"], r.get("text")) for r in rig.events()[1:]] == [("send", "\x03")]


def test_disconnecting_while_typing_a_password_leaves_a_password_input(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.receive("Password: ", 0)
    type_keys(rig, "abc")
    rig.writer.disconnect("disconnected", "切れた")
    assert rig.kinds() == ["connect", "password_input", "disconnect"]
    assert "abc" not in rig.writer.events_path.read_text(encoding="utf-8")


def test_typing_that_was_waiting_is_written_before_the_password_input(tmp_path: Path):
    rig = Rig(tmp_path)
    type_keys(rig, "us")
    rig.writer.receive("Password: ", 0)
    type_keys(rig, "secret")
    rig.writer.sent(KEYS, "\r")
    assert [(r["kind"], r.get("text")) for r in rig.events()[1:]] == [("send", "us"), ("password_input", None)]


def test_the_judgement_uses_the_last_line_after_the_escape_sequences_are_removed(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.receive("Password:", 0)
    rig.writer.receive("\x1b[0m ", 9)  # エスケープ列が後ろに付いても、最後の行は同じ
    rig.writer.sent(KEYS, "secret\r")
    assert rig.kinds() == ["connect", "password_input"]


def test_a_password_word_in_the_middle_of_an_output_line_is_not_a_prompt(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.receive("username admin password: 7 0822455D0A16\r\nrouter# ", 0)
    type_keys(rig, "x\r")
    assert [r.get("text") for r in of_kind(rig, "send")] == ["x\r"]


# ---- 書けないとき（ADR-0008 の合格条件：送信を止める。人の打鍵は止めない） ----


def test_when_the_events_file_cannot_be_written_sending_is_held_and_a_notice_is_given(tmp_path: Path):
    opener = FlakyOpener()
    rig = Rig(tmp_path, opener=opener)
    assert not rig.control.held
    opener.pull_out()
    rig.writer.sent(PASTE, "x\r")
    assert rig.writer.failed
    assert rig.control.held
    assert rig.control.reasons() == ["write_failed"]
    assert rig.control.calls[:2] == ["hold", "emit:write_failed"]  # 先に止めて、それから知らせる
    message = rig.control.events[0].message
    assert "端末ログに書き込めなくなりました" in message and "保存先" in message and "切断" in message


def test_when_the_raw_file_cannot_be_written_sending_is_held_too(tmp_path: Path):
    opener = FlakyOpener()
    rig = Rig(tmp_path, opener=opener)
    opener.fail_writes = True
    rig.writer.receive("output\r\n", 0)
    assert rig.writer.failed and rig.control.held
    assert rig.control.reasons() == ["write_failed"]


def test_keystrokes_are_not_stopped_and_nothing_more_is_written_while_it_cannot_write(tmp_path: Path):
    opener = FlakyOpener()
    rig = Rig(tmp_path, opener=opener)
    opener.pull_out()
    rig.writer.receive("lost\r\n", 0)
    rig.writer.sent(KEYS, "ls\r")  # 書き手は人の打鍵を止めない（機器への送信は送信の口の仕事）。記録は捨てる
    rig.writer.sent(PASTE, "p\r")
    rig.writer.sent(AI, "show\r")
    assert rig.control.reasons() == ["write_failed"]  # 知らせは1回だけ
    assert rig.control.calls.count("hold") == 1
    assert rig.raw_text() == ""
    assert rig.kinds() == ["connect"]


def test_typing_that_was_waiting_when_it_failed_is_dropped_not_written_later(tmp_path: Path):
    opener = FlakyOpener()
    rig = Rig(tmp_path, opener=opener)
    type_keys(rig, "ab")  # まとめかけ
    opener.pull_out()
    rig.writer.receive("x", 0)  # 書けなくなる
    type_keys(rig, "cd")  # 書けない間の打鍵の記録は捨てる
    opener.plug_in()
    rig.mono.advance(5)
    rig.writer.tick()
    rig.mono.advance(5)
    rig.writer.tick()
    assert not rig.writer.failed
    assert rig.kinds() == ["connect", "log_gap"]


def test_a_line_cut_short_by_a_full_disk_does_not_break_the_events_file_after_recovery(tmp_path: Path):
    """ディスクがいっぱいになった瞬間、②の1行が途中まで書かれて止まる。回復後も、各行は JSON として読める。"""
    opener = FlakyOpener()
    opener.target = "events"
    rig = Rig(tmp_path, opener=opener)
    rig.writer.sent(PASTE, "before\r")
    opener.partial_bytes = 10  # 次の1行は10バイトだけ書けて、その後は失敗する
    rig.writer.sent(PASTE, "cut short\r")
    assert rig.writer.failed
    assert not rig.writer.events_path.read_bytes().endswith(b"\n")  # 途中の行が残っている
    opener.plug_in()
    rig.mono.advance(5)
    rig.writer.tick()
    assert not rig.writer.failed
    rig.writer.sent(PASTE, "after\r")
    lines = rig.writer.events_path.read_bytes().split(b"\n")
    assert lines[-1] == b""
    records = [json.loads(line) for line in lines[:-1]]  # すべて JSON として読める
    assert [r["kind"] for r in records] == ["connect", "send", "log_gap", "send"]
    assert [r["text"] for r in records if r["kind"] == "send"] == ["before\r", "after\r"]


def test_a_cut_short_line_without_any_newline_is_dropped_whole(tmp_path: Path):
    opener = FlakyOpener()
    opener.target = "events"
    rig = Rig(tmp_path, opener=opener)
    rig.writer.events_path.write_bytes(b"")  # 1行も無い状態から、最初の行が途中で止まった形にする
    opener.partial_bytes = 7
    rig.writer.sent(AI, "show version\r")
    assert rig.writer.failed
    partial = rig.writer.events_path.read_bytes()
    assert len(partial) == 7 and b"\n" not in partial
    opener.plug_in()
    rig.mono.advance(5)
    rig.writer.tick()
    records = [json.loads(line) for line in rig.writer.events_path.read_bytes().splitlines()]
    assert [r["kind"] for r in records] == ["log_gap"]


def test_the_writer_tries_again_every_five_seconds(tmp_path: Path):
    opener = FlakyOpener()
    rig = Rig(tmp_path, opener=opener)
    opener.pull_out()
    rig.writer.receive("a", 0)
    opened_before = len(opener.opened)
    rig.mono.advance(4.9)
    rig.writer.tick()
    assert rig.writer.failed
    opener.plug_in()
    rig.mono.advance(0.05)
    rig.writer.tick()
    assert rig.writer.failed and len(opener.opened) == opened_before  # まだ5秒たっていない
    rig.mono.advance(0.1)
    rig.writer.tick()
    assert not rig.writer.failed


def test_when_it_can_write_again_a_log_gap_is_written_and_the_hold_is_released(tmp_path: Path):
    opener = FlakyOpener()
    rig = Rig(tmp_path, opener=opener)
    rig.writer.receive("before\r\n", 0)
    opener.pull_out()
    rig.clock.advance(10)
    rig.writer.receive("during\r\n", 8)  # 書けなくなる
    rig.writer.sent(PASTE, "lost\r")
    rig.clock.advance(20)
    rig.mono.advance(5)
    rig.writer.tick()  # まだ抜けたまま
    assert rig.writer.failed and rig.control.held
    opener.plug_in()
    rig.clock.advance(5)
    rig.mono.advance(5)
    rig.writer.tick()
    assert not rig.writer.failed and not rig.control.held
    assert rig.control.reasons() == ["write_failed", "recovered"]
    gaps = of_kind(rig, "log_gap")
    assert len(gaps) == 1
    assert gaps[0]["start"] == "2026-11-15T10:23:55.123+09:00"
    assert gaps[0]["end"] == gaps[0]["at"] == "2026-11-15T10:24:20.123+09:00"
    rig.writer.receive("after\r\n", 15)
    rig.writer.sent(PASTE, "kept\r")
    text = rig.raw_text()
    assert "before" in text and "after" in text
    assert "during" not in text  # 書けなかった間の文字は後で書かない
    assert [r["text"] for r in of_kind(rig, "send")] == ["kept\r"]
    assert rig.kinds() == ["connect", "log_gap", "send"]


def test_if_the_retry_fails_it_stays_held_and_does_not_announce_again(tmp_path: Path):
    opener = FlakyOpener()
    rig = Rig(tmp_path, opener=opener)
    opener.pull_out()
    rig.writer.receive("a", 0)
    for _ in range(3):
        rig.mono.advance(5)
        rig.writer.tick()
    assert rig.writer.failed and rig.control.held
    assert rig.control.reasons() == ["write_failed"]
    assert rig.control.calls.count("hold") == 1


def test_a_retry_that_opens_but_cannot_write_the_gap_stays_failed(tmp_path: Path):
    opener = FlakyOpener()
    rig = Rig(tmp_path, opener=opener)
    opener.pull_out()
    rig.writer.receive("a", 0)
    opener.fail_open = False  # 開けるが、書けない
    rig.mono.advance(5)
    rig.writer.tick()
    assert rig.writer.failed and rig.control.held
    opener.plug_in()
    rig.mono.advance(5)
    rig.writer.tick()
    assert not rig.writer.failed
    assert rig.control.reasons() == ["write_failed", "recovered"]


def test_a_retry_does_not_create_the_folder_again(tmp_path: Path):
    """置き場所（USB メモリなど）が消えたとき、本体のディスクに同じ名前のフォルダを作って書いてしまわない。"""
    import shutil

    opener = FlakyOpener()
    rig = Rig(tmp_path, opener=opener)
    rig.writer.receive("a", 0)
    opener.fail_writes = True
    rig.writer.receive("b", 1)
    assert rig.writer.failed
    shutil.rmtree(rig.directory)  # 置き場所ごと消えた
    opener.plug_in()
    rig.mono.advance(5)
    rig.writer.tick()
    assert rig.writer.failed and not rig.directory.exists()


def test_a_file_that_was_deleted_is_not_created_again_by_the_retry(tmp_path: Path):
    opener = FlakyOpener()
    rig = Rig(tmp_path, opener=opener)
    opener.fail_writes = True
    rig.writer.receive("a", 0)
    assert rig.writer.failed
    rig.writer.raw_path.unlink()
    rig.writer.events_path.unlink()
    opener.plug_in()
    rig.mono.advance(5)
    rig.writer.tick()
    assert rig.writer.failed
    assert not rig.writer.raw_path.exists() and not rig.writer.events_path.exists()


def test_a_disconnect_while_it_cannot_write_tries_once_more_to_leave_the_disconnect(tmp_path: Path):
    opener = FlakyOpener()
    rig = Rig(tmp_path, opener=opener)
    opener.pull_out()
    rig.writer.receive("a", 0)
    opener.plug_in()  # 5秒はたっていないが、切断のときに1回試す
    rig.writer.disconnect("disconnected", "切れた")
    assert rig.kinds() == ["connect", "log_gap", "disconnect"]
    assert not rig.control.held


def test_a_disconnect_while_it_still_cannot_write_releases_the_hold_and_closes(tmp_path: Path):
    opener = FlakyOpener()
    rig = Rig(tmp_path, opener=opener)
    opener.pull_out()
    rig.writer.receive("a", 0)
    rig.writer.disconnect("user", "閉じた")
    assert rig.writer.closed and not rig.control.held


# ---- 始めるときに作れない ----


def test_when_the_files_cannot_be_made_at_the_start_sending_is_held_and_it_retries(tmp_path: Path):
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")  # この下にはフォルダを作れない
    rig = Rig.__new__(Rig)
    from tests.terminal.logs.helpers import FakeClock, FakeControl, FakeMono

    rig.clock, rig.mono, rig.control = FakeClock(), FakeMono(), FakeControl()
    rig.directory = blocker / "logs"
    rig.writer = TerminalLogWriter(rig.directory, INFO, rig.control, clock=rig.clock, monotonic=rig.mono,
                                   free_space=lambda _d: BIG)
    rig.writer.begin()
    assert rig.writer.failed and rig.control.held
    assert rig.control.reasons() == ["write_failed"]
    assert rig.writer.raw_path is None
    rig.writer.receive("lost\r\n", 0)
    rig.writer.sent(PASTE, "lost\r")
    # 置き場所を直す → 作り直せて、connect の後に log_gap が書かれる
    blocker.unlink()
    rig.clock.advance(7)
    rig.mono.advance(5)
    rig.writer.tick()
    assert not rig.writer.failed and not rig.control.held
    records = rig.events()
    assert [r["kind"] for r in records] == ["connect", "log_gap"]
    assert records[0]["at"] == "2026-11-15T10:23:45.123+09:00"  # 接続した時刻のまま
    assert records[1]["start"] == "2026-11-15T10:23:45.123+09:00"
    assert records[1]["end"] == "2026-11-15T10:23:52.123+09:00"
    assert rig.control.reasons() == ["write_failed", "recovered"]
    rig.writer.receive("after", 6)
    assert "lost" not in rig.raw_text() and "after" in rig.raw_text()


# ---- 空きの警告 ----


def test_a_warning_is_given_at_the_start_when_free_space_is_below_500mb(tmp_path: Path):
    rig = Rig(tmp_path, free_space=lambda _d: 499 * MB)
    assert rig.control.reasons() == ["low_space"]
    assert "499 MB" in rig.control.events[0].message and "500 MB" in rig.control.events[0].message
    assert of_kind(rig, "notice")[0]["reason"] == "low_space"
    assert not rig.control.held  # 警告だけ。送信は止めない


def test_no_warning_at_500mb_or_more(tmp_path: Path):
    rig = Rig(tmp_path, free_space=lambda _d: 500 * MB)
    assert rig.control.reasons() == []
    rig.mono.advance(61)
    rig.writer.tick()
    assert rig.control.reasons() == []


def test_free_space_is_checked_again_every_sixty_seconds(tmp_path: Path):
    free = [BIG]
    rig = Rig(tmp_path, free_space=lambda _d: free[0])
    rig.mono.advance(59)
    free[0] = 100 * MB
    rig.writer.tick()
    assert rig.control.reasons() == []  # まだ60秒たっていない
    rig.mono.advance(1.5)
    rig.writer.tick()
    assert rig.control.reasons() == ["low_space"]
    rig.mono.advance(30)
    rig.writer.tick()
    assert rig.control.reasons() == ["low_space"]
    rig.mono.advance(31)
    rig.writer.tick()
    assert rig.control.reasons() == ["low_space", "low_space"]  # 切っている間は60秒ごとに出し続ける
    free[0] = BIG
    rig.mono.advance(61)
    rig.writer.tick()
    assert rig.control.reasons() == ["low_space", "low_space"]


def test_the_free_space_is_measured_on_the_log_folder(tmp_path: Path):
    seen: list[Path] = []

    def free(directory: Path) -> int:
        seen.append(directory)
        return BIG

    rig = Rig(tmp_path, free_space=free)
    assert seen == [rig.directory]


def test_when_free_space_cannot_be_read_there_is_no_warning(tmp_path: Path):
    def broken(_directory: Path) -> int:
        raise OSError("cannot stat")

    rig = Rig(tmp_path, free_space=broken)
    rig.mono.advance(61)
    rig.writer.tick()
    assert rig.control.reasons() == []
    assert not rig.writer.failed


# ---- 知らせの事件を notice に写す ----


@pytest.mark.parametrize("kind", [KIND_HOLD, KIND_INPUT_DROPPED, KIND_AI_TURN, KIND_RECEIVER_FAILED, KIND_PAUSED, KIND_RESUMED])
def test_these_events_are_copied_to_notice(tmp_path: Path, kind: str):
    rig = Rig(tmp_path)
    rig.writer.event(TerminalEvent(kind, "reason-x", "説明の文"))
    notice = of_kind(rig, "notice")[0]
    assert (notice["event"], notice["reason"], notice["message"]) == (kind, "reason-x", "説明の文")


@pytest.mark.parametrize("kind", [KIND_CLOSED, KIND_TERMINAL_LOG, "unknown"])
def test_other_events_are_not_copied(tmp_path: Path, kind: str):
    rig = Rig(tmp_path)
    rig.writer.event(TerminalEvent(kind, "x", "y"))
    assert rig.kinds() == ["connect"]


# ---- ページャの表示を①から除く ----


def pager_scenario(rig: Rig) -> tuple[int, int]:
    rig.writer.receive("show log\r\n", 0)
    rig.writer.receive("line 1\r\nline 2\r\n", 10)
    start = rig.writer.received_chars
    rig.writer.receive(" --More-- ", start)
    return start, rig.writer.received_chars


def test_with_the_option_off_the_pager_text_stays_in_the_raw_log(tmp_path: Path):
    rig = Rig(tmp_path, timestamps=False)
    start, end = pager_scenario(rig)
    assert rig.writer.omit_pager(start, end) is False
    assert rig.raw_text().endswith("line 2\r\n --More-- ")
    assert [e for e in rig.control.events if e.reason == "pager_kept"] == []
    assert rig.kinds() == ["connect"]


def test_with_the_option_on_the_range_is_removed_from_the_raw_log_but_the_events_remain(tmp_path: Path):
    rig = Rig(tmp_path, timestamps=False, omit_pager=True, plain=False)  # 切り詰めて消すのは、プレーンテキストを切ったとき
    rig.writer.sent(KEYS, "show log\r")
    start, end = pager_scenario(rig)
    rig.writer.sent(AI, " ")  # ページャへの答え（②には残る）
    assert rig.writer.omit_pager(start, end) is True
    assert rig.raw_text() == "show log\r\nline 1\r\nline 2\r\n"
    assert [(r["kind"], r.get("text")) for r in rig.events()[1:]] == [
        ("send", "show log\r"), ("send", " "), ("notice", None)]
    assert of_kind(rig, "notice")[0]["reason"] == "pager_omitted"
    rig.writer.receive("line 3\r\n", end)
    assert rig.raw_text().endswith("line 2\r\nline 3\r\n")


def test_with_stamps_the_removed_line_loses_its_stamp_too(tmp_path: Path):
    rig = Rig(tmp_path, omit_pager=True, plain=False)
    start, end = pager_scenario(rig)
    assert rig.writer.omit_pager(start + 0, end) is True
    lines = rig.raw_text().splitlines()
    assert lines[-1].endswith("line 2") and "More" not in rig.raw_text()
    assert rig.raw_text().endswith("line 2\r\n")


def test_a_range_that_is_not_at_the_end_of_the_raw_log_is_kept_and_reported(tmp_path: Path):
    rig = Rig(tmp_path, timestamps=False, omit_pager=True)
    start, end = pager_scenario(rig)
    rig.writer.receive("\r\n", end)  # この後にも文字が書かれた
    before = rig.raw_text()
    assert rig.writer.omit_pager(start, end) is False
    assert rig.raw_text() == before
    kept = [e for e in rig.control.events if e.reason == "pager_kept"]
    assert len(kept) == 1 and kept[0].kind == KIND_TERMINAL_LOG
    assert of_kind(rig, "notice")[0]["reason"] == "pager_kept"


def test_a_range_while_it_cannot_write_does_nothing(tmp_path: Path):
    opener = FlakyOpener()
    rig = Rig(tmp_path, timestamps=False, omit_pager=True, opener=opener)
    start, end = pager_scenario(rig)
    opener.pull_out()
    rig.writer.receive("x", end)
    assert rig.writer.omit_pager(start, end) is False
    assert rig.control.reasons() == ["write_failed"]


def test_a_failure_while_cutting_the_raw_log_is_a_write_failure(tmp_path: Path):
    opener = FlakyOpener()
    rig = Rig(tmp_path, timestamps=False, omit_pager=True, opener=opener)
    start, end = pager_scenario(rig)
    opener.fail_writes = True
    assert rig.writer.omit_pager(start, end) is False
    assert rig.writer.failed and rig.control.held


# ---- 切断・閉じる ----


def test_disconnect_writes_the_pending_typing_and_the_disconnect_and_closes_the_files(tmp_path: Path):
    rig = Rig(tmp_path)
    type_keys(rig, "sho")
    rig.writer.disconnect("disconnected", "接続が切れた")
    records = rig.events()
    assert [(r["kind"], r.get("text")) for r in records[1:]] == [("send", "sho"), ("disconnect", None)]
    assert records[-1]["reason"] == "disconnected" and records[-1]["message"] == "接続が切れた"
    assert rig.writer.closed


def test_closing_many_times_is_safe_and_writes_nothing_more(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.disconnect("user", "閉じた")
    size = rig.writer.events_path.stat().st_size
    rig.writer.disconnect("user", "again")
    rig.writer.receive("late", 0)
    rig.writer.sent(KEYS, "late\r")
    rig.writer.event(TerminalEvent(KIND_HOLD, "on", "x"))
    rig.writer.tick()
    assert rig.writer.events_path.stat().st_size == size
    assert rig.raw_text() == ""
    assert rig.kinds() == ["connect", "disconnect"]


def test_received_chars_counts_every_character_including_dropped_ones(tmp_path: Path):
    opener = FlakyOpener()
    rig = Rig(tmp_path, opener=opener)
    rig.writer.receive("abc", 0)
    opener.pull_out()
    rig.writer.receive("defg", 3)
    assert rig.writer.received_chars == 7


def test_a_gap_in_the_numbers_means_text_was_dropped_and_is_a_write_failure(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.receive("abc", 0)
    rig.writer.receive("xyz", 10)  # 3〜9 は届かなかった
    assert rig.writer.failed and rig.control.held


def test_overflow_is_a_write_failure(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.overflow()
    assert rig.writer.failed and rig.control.held
    assert rig.control.reasons() == ["write_failed"]


def test_an_unexpected_failure_is_a_write_failure_and_names_only_the_exception_type(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.unexpected_error(ValueError("secret inside the error"))
    assert rig.writer.failed and rig.control.held
    assert "ValueError" in rig.control.events[0].message
    assert "secret inside" not in rig.control.events[0].message


def test_every_line_of_the_events_file_is_json(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.sent(PASTE, "日本語\r")
    rig.writer.sent(AI, "a\nb")
    rig.writer.disconnect("user", "")
    for line in rig.writer.events_path.read_text(encoding="utf-8").splitlines():
        assert isinstance(json.loads(line), dict)
    assert rig.writer.events_path.read_text(encoding="utf-8").count("\n") == 4


def test_the_timestamps_in_the_raw_log_use_the_clock_at_each_chunk(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.receive("a\r\n", 0)
    rig.clock.advance(timedelta(minutes=1).total_seconds())
    rig.writer.receive("b\r\n", 3)
    lines = rig.raw_text().splitlines()
    assert lines[0].startswith("[Sun Nov 15 10:23:45.123 2026] a")
    assert lines[1].startswith("[Sun Nov 15 10:24:45.123 2026] b")
    assert JST is not None
