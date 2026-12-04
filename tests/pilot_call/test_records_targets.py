"""作業記録の「残すかどうか」の判定（tasks/archive.py）と、端末ログの組の確かめ（terminal/logs/pairs.py）。REQ-61、ADR-0034 決定2・3。値はすべて架空。

事前の質問への回答（決定者 2026-11-21）：作業記録は「安全側」（終わりの記録が無ければ種類を問わず残す・閉じていない送れたか不明は残す・読めなければ残す）、
端末ログは「組で確かめる」（②の1行目の接続の記録の ``raw_log`` が組の①の名前と合うものだけ）。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from commandpilot.tasks import archive
from commandpilot.tasks.unfinished import build, collect_sent, has_delivery_unknown
from commandpilot.terminal.logs import pairs
from tests.pilot_call.records_helpers import (
    TASK_FINISHED,
    Env,
    env,  # noqa: F401 - fixture
)


# --- 作業記録の残す判定 ---


def keep(env: Env, task_id: str, *kinds: str, **kwargs) -> str | None:
    return archive.keep_code(env.task(task_id, *kinds, **kwargs))


def test_a_finished_task_may_be_deleted(env: Env):
    assert keep(env, TASK_FINISHED, "task_finished") is None


def test_a_closed_task_may_be_deleted_even_with_delivery_unknown(env: Env):
    extra = {"command_sending": {"commands": ["x"]}, "send_unknown": {"command": "x"}}
    assert keep(env, TASK_FINISHED, "command_sending", "send_unknown", "task_closed", extra=extra) is None


def test_a_finished_task_with_delivery_unknown_that_is_not_closed_is_kept(env: Env):
    extra = {"command_sending": {"commands": ["x"]}, "send_unknown": {"command": "x"}}
    assert keep(env, TASK_FINISHED, "command_sending", "send_unknown", "task_finished", extra=extra) == "delivery_unknown"


def test_sending_without_sent_or_stopped_counts_as_delivery_unknown(env: Env):
    assert keep(env, TASK_FINISHED, "command_sending", "task_finished", extra={"command_sending": {"commands": ["conf t"]}}) == "delivery_unknown"
    extra = {"command_sending": {"commands": ["conf t"]}, "command_sent": {"command": "conf t"}}
    assert keep(env, TASK_FINISHED, "command_sending", "command_sent", "task_finished", extra=extra) is None
    assert keep(env, TASK_FINISHED, "command_sending", "gate_stopped", "task_finished", extra=extra) is None


def test_a_task_without_an_end_record_is_unfinished_whatever_the_kind(env: Env):
    assert keep(env, TASK_FINISHED, "memo_added") == "unfinished_task"
    assert keep(env, TASK_FINISHED, "llm_called", first={"type": "part_called"}) == "unfinished_task"  # 部品を試した記録
    assert keep(env, TASK_FINISHED, first={"device": None, "files": ["a.log"]}) == "unfinished_task"  # ログの調査
    assert keep(env, TASK_FINISHED, first={"caller": {"product": "X"}}) == "unfinished_task"  # 他のソフトから呼ばれた作業


def test_a_pilot_call_finished_row_counts_as_an_end(env: Env):
    assert keep(env, TASK_FINISHED, "pilot_call_finished", first={"type": "pilot_call_received"}) is None


def test_delivery_unknown_comes_before_unfinished(env: Env):
    extra = {"command_sending": {"commands": ["x"]}}
    assert keep(env, TASK_FINISHED, "command_sending", extra=extra) == "delivery_unknown"


@pytest.mark.parametrize("content", [b"not json\n", b'{"type":"task_finished"}\n[1]\n', b"\xff\xfe\n", b'{"type":"task_finished"}\n{broken\n'])
def test_an_unreadable_record_is_kept(env: Env, content: bytes):
    assert archive.keep_code(env.raw_task(f"{TASK_FINISHED}.jsonl", content)) == "unreadable_record"


def test_a_record_that_cannot_be_opened_is_kept(env: Env):
    path = env.task(TASK_FINISHED, "task_finished")
    os.chmod(path, 0)
    try:
        if os.access(path, os.R_OK):
            pytest.skip("権限を外しても読める環境")
        assert archive.keep_code(path) == "unreadable_record"
    finally:
        os.chmod(path, 0o600)


def test_a_type_that_is_not_text_does_not_crash_the_judgement(env: Env):
    assert archive.keep_code(env.raw_task(f"{TASK_FINISHED}.jsonl", b'{"type":["task_finished"]}\n{"type":{"a":1}}\n')) == "unfinished_task"


def test_an_empty_record_is_unfinished(env: Env):
    assert archive.keep_code(env.raw_task(f"{TASK_FINISHED}.jsonl", b"")) == "unfinished_task"


def test_the_delivery_unknown_count_is_the_one_the_restart_screen_uses():
    rows = [{"type": "request_received", "device": "core1"}, {"type": "command_sending", "commands": ["a", "b"]},
            {"type": "command_sent", "command": "a"}]
    sent, memo = collect_sent(rows)
    assert [item.state for item in sent] == ["sent", "sending_only"] and memo == []
    assert has_delivery_unknown(rows) is True
    task = build("T20261121-093000-a1b2", rows)
    assert task is not None and [(item.command, item.state) for item in task.sent] == [(item.command, item.state) for item in sent]
    assert has_delivery_unknown([{"type": "command_sent", "command": "a"}]) is False


# --- 作業記録の対象の名前 ---


def test_task_file_names(env: Env):
    for name, expected in (("T20261121-093000-a1b2.jsonl", True), ("T20261121-093000-a1b2 (2).jsonl", True), ("T20261121-093000-a1b2 (12).jsonl", True),
                           ("T20261121-093000-A1B2.jsonl", False), ("T20261121-093000-a1b.jsonl", False), ("T20261121-093000-a1b2.lock", False),
                           ("T20261121-093000-a1b2.jsonl.bak", False), ("t20261121-093000-a1b2.jsonl", False), ("notes.jsonl", False),
                           ("T20261121-093000-a1b2 (x).jsonl", False), ("T20261121-093000-a1b2 (2) .jsonl", False)):
        assert archive.is_task_file_name(name) is expected, name


def test_list_task_files_skips_links_folders_and_other_names(env: Env):
    real = env.task(TASK_FINISHED, "task_finished")
    env.tasks.joinpath("T20261121-093001-b2c3.jsonl").symlink_to(real)
    (env.tasks / "T20261121-093002-c3d4.jsonl").mkdir()
    (env.tasks / "T20261121-093003-d4e5.lock").write_bytes(b"")
    (env.tasks / "sub").mkdir()
    (env.tasks / "sub" / "T20261121-093004-e5f6.jsonl").write_text("{}\n", encoding="utf-8")
    assert [path.name for path in archive.list_task_files(env.data)] == [real.name]
    assert archive.list_task_files(env.tmp / "missing") == []


# --- 端末ログの組 ---


def test_a_confirmed_pair_is_found_and_listed_raw_first(env: Env):
    raw, events = env.pair("20261121-093000_core1_ssh")
    (found,) = pairs.find_pairs(env.logs)
    assert found.stem == "20261121-093000_core1_ssh" and found.raw == raw and found.events == events
    assert found.files() == (raw, events)  # 消す順は①が先、②が後


def test_any_name_format_is_found_when_the_first_line_confirms_it(env: Env):
    """利用者が名前の規則を変えていても、②の1行目で確かめられれば対象（既定の形だけで決めない）。"""
    env.pair("core1-ssh-session-A")
    env.pair("2026年11月21日 機器")
    stems = sorted(pair.stem for pair in pairs.find_pairs(env.logs))
    assert stems == ["2026年11月21日 機器", "core1-ssh-session-A"]


def test_a_raw_log_without_a_confirmed_events_file_is_not_a_target(env: Env):
    (env.logs).mkdir(parents=True)
    (env.logs / "mine.log").write_text("x\n", encoding="utf-8")
    (env.logs / "20261121-093000_core1_ssh.log").write_text("x\n", encoding="utf-8")  # 名前は既定の形だが、組の②が無い
    assert pairs.find_pairs(env.logs) == []


def test_an_events_file_alone_is_a_target_when_confirmed(env: Env):
    raw, events = env.pair("20261121-093000_core1_ssh")
    raw.unlink()
    (found,) = pairs.find_pairs(env.logs)
    assert found.raw is None and found.files() == (events,)


@pytest.mark.parametrize("first", [b'{"kind":"connect","raw_log":"another.log"}', b'{"kind":"send","raw_log":"20261121-093000_core1_ssh.log"}',
                                   b'{"kind":"connect"}', b'{"kind":"connect","raw_log":5}', b'{"kind":"connect","raw_log":""}',
                                   b"not json", b"[]", b"", b'{"kind":"connect","raw_log":"sub/20261121-093000_core1_ssh.log"}',
                                   b'{"kind":"connect","raw_log":"20261121-093000_core1_ssh.LOG"}'])
def test_an_events_file_whose_first_line_does_not_match_is_not_a_target(env: Env, first: bytes):
    env.logs.mkdir(parents=True)
    (env.logs / "20261121-093000_core1_ssh.events.jsonl").write_bytes(first + b"\n")
    (env.logs / "20261121-093000_core1_ssh.log").write_text("x\n", encoding="utf-8")
    assert pairs.find_pairs(env.logs) == []


def test_a_numbered_pair_from_import_is_accepted_with_the_original_raw_name(env: Env):
    env.pair("20261121-093000_core1_ssh (2)")  # ②の1行目は元の名前の①を指す
    (found,) = pairs.find_pairs(env.logs)
    assert found.stem == "20261121-093000_core1_ssh (2)" and found.raw is not None


def test_the_first_line_may_not_be_longer_than_64kib(env: Env):
    env.logs.mkdir(parents=True)
    line = json.dumps({"kind": "connect", "raw_log": "a.log", "pad": "x" * (64 * 1024)})
    (env.logs / "a.events.jsonl").write_text(line + "\n", encoding="utf-8")
    (env.logs / "a.log").write_text("x\n", encoding="utf-8")
    assert pairs.find_pairs(env.logs) == []


def test_pairs_ignore_links_folders_and_files_in_sub_folders(env: Env):
    raw, events = env.pair("20261121-093000_core1_ssh")
    other = env.tmp / "other"
    other.mkdir()
    real_raw, real_events = env.pair("20261121-100000_x_ssh", other)
    (env.logs / "20261121-100000_x_ssh.events.jsonl").symlink_to(real_events)  # リンクは入れない
    (env.logs / "sub").mkdir()
    env.pair("20261121-110000_y_ssh", env.logs / "sub")  # 下のフォルダは見ない
    assert [pair.stem for pair in pairs.find_pairs(env.logs)] == ["20261121-093000_core1_ssh"]
    assert pairs.find_pairs(env.tmp / "missing") == []
    assert raw.exists() and real_raw.exists()


def test_the_real_writer_produces_a_confirmed_pair(tmp_path: Path):
    """CommandPilot の端末ログの書き手が作った組が、そのまま確かめを通る（書き手の作り方が変わっても外れない）。名前の規則を変えても同じ。"""
    from commandpilot.terminal.logs.writer import ConnectionInfo, TerminalLogWriter
    from tests.terminal.logs.helpers import FakeControl

    for number, name_format in enumerate(("%Y%m%d-%H%M%S_{device}_{kind}", "自分の規則-{host}")):
        directory = tmp_path / f"logs{number}"
        writer = TerminalLogWriter(directory, ConnectionInfo("core1", "ssh", "192.0.2.10", 22, "utf-8"), FakeControl(),
                                   name_format=name_format)
        writer.begin()
        writer.disconnect("user")
        found = pairs.find_pairs(directory)
        assert len(found) == 1 and found[0].raw is not None and found[0].raw.exists(), name_format
