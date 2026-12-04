"""②（注釈付きログ）の1行の形（REQ-15。ADR-0008 決定1）。"""

from __future__ import annotations

import json
from datetime import datetime

import pytest

from commandpilot.terminal.logs import records
from tests.terminal.logs.helpers import JST, START


def test_time_has_a_time_zone_and_milliseconds():
    assert records.iso_time(START) == "2026-11-15T10:23:45.123+09:00"
    assert records.utc_offset_text(START) == "+09:00"


def test_a_time_without_a_time_zone_is_refused():
    with pytest.raises(ValueError):
        records.iso_time(datetime(2026, 11, 15, 10, 23, 45))


def test_connect_has_the_connection_fields():
    record = records.connect(START, device_name="core-sw01", kind="ssh", host="192.0.2.10", port=22,
                             encoding="utf-8", raw_file="x.log")
    assert record == {
        "at": "2026-11-15T10:23:45.123+09:00", "kind": "connect", "device_name": "core-sw01", "method": "ssh",
        "host": "192.0.2.10", "port": 22, "encoding": "utf-8", "raw_log": "x.log", "timezone": "+09:00",
    }


def test_send_names_who_sent_it():
    for by in ("human", "ai", "registered", "paste"):
        assert records.send(START, by, "ls\r")["by"] == by
    with pytest.raises(ValueError):
        records.send(START, "robot", "x")


def test_an_ai_send_has_empty_task_and_step_fields_and_others_do_not():
    ai = records.send(START, "ai", "show version")
    assert ai["task"] is None and ai["step"] is None
    assert "task" not in records.send(START, "human", "x")
    assert "task" not in records.send(START, "paste", "x")


def test_a_human_send_can_carry_the_first_keystroke_time():
    later = START.replace(second=50)
    record = records.send(later, "human", "ls\r", first_at=START)
    assert record["first_at"] == "2026-11-15T10:23:45.123+09:00"
    assert record["at"] == "2026-11-15T10:23:50.123+09:00"


def test_password_input_has_only_the_note():
    record = records.password_input(START)
    assert record == {"at": "2026-11-15T10:23:45.123+09:00", "kind": "password_input", "by": "human",
                      "note": "パスワードを入力（記録しない）"}
    assert "text" not in record


def test_login_send_has_only_what_was_sent_who_decided_and_the_note():
    """REQ-23：自動ログイン・特権のパスワードの送信。何を送ったかと誰の判断かだけ。秘密の文字の欄は無い。"""
    username = records.login_send(START, "username")
    assert username == {"at": "2026-11-15T10:23:45.123+09:00", "kind": "login_send", "what": "username", "by": "auto",
                        "note": "ユーザー名を送った（自動ログイン）"}
    assert records.login_send(START, "password")["note"] == "パスワードを送った（自動ログイン）"
    enable = records.login_send(START, "enable")
    assert enable["by"] == "human" and enable["note"] == "enable パスワードを送信した（ユーザーが選択）"
    assert all("text" not in record for record in (username, enable))
    with pytest.raises(ValueError):
        records.login_send(START, "hunter2")  # 名前でないものは受けない


def test_pager_answer_and_end_marker_have_their_fields_only():
    pager = records.pager_answer(START, " ", "ai")
    assert set(pager) == {"at", "kind", "by", "answer", "task", "step"} and pager["kind"] == "pager_answer"
    marker = records.end_marker(START, "marker-1")
    assert set(marker) == {"at", "kind", "marker", "task", "step"} and marker["kind"] == "end_marker"


def test_log_gap_has_the_start_and_the_end():
    end = START.replace(second=59)
    record = records.log_gap(end, START, end, "x")
    assert (record["kind"], record["start"], record["end"]) == ("log_gap", "2026-11-15T10:23:45.123+09:00",
                                                                "2026-11-15T10:23:59.123+09:00")


def test_disconnect_and_notice_shapes():
    assert records.disconnect(START, "user", "閉じた")["reason"] == "user"
    notice = records.notice(START, "hold", "on", "止めた")
    assert (notice["kind"], notice["event"], notice["reason"], notice["message"]) == ("notice", "hold", "on", "止めた")


def test_dump_is_one_utf8_json_line_with_japanese_kept():
    data = records.dump(records.send(START, "human", "日本語\r"))
    assert data.endswith(b"\n") and data.count(b"\n") == 1
    assert "日本語".encode() in data
    assert json.loads(data)["text"] == "日本語\r"


def test_dump_escapes_line_breaks_inside_a_value():
    data = records.dump(records.send(START, "paste", "a\nb\r\nc"))
    assert data.count(b"\n") == 1


def test_time_zone_follows_the_clock_value():
    other = datetime(2026, 7, 1, 0, 0, 0, tzinfo=JST).astimezone(__import__("datetime").timezone.utc)
    assert records.utc_offset_text(other) == "+00:00"


def test_a_registered_send_record_has_the_name_and_other_senders_do_not():
    from datetime import datetime, timedelta, timezone

    from commandpilot.terminal.logs import records

    at = datetime(2026, 11, 16, 10, 0, 0, tzinfo=timezone(timedelta(hours=9)))
    named = records.send(at, records.BY_REGISTERED, "show version\r", name="版を見る")
    assert named["name"] == "版を見る" and named["by"] == "registered" and named["text"] == "show version\r"
    assert "name" not in records.send(at, records.BY_REGISTERED, "x\r")
    assert "name" not in records.send(at, records.BY_HUMAN, "x\r", name="無視される")
    assert "name" not in records.send(at, records.BY_PASTE, "x\r")
