"""再起動の後に見せる「終わっていない作業」の組み立てと、記録を閉じる処理（REQ-45。tasks/unfinished.py）。値はすべて架空。

- 終わっていない作業は、作業記録（data/tasks）から毎回計算する（状態を別に保存しない）
- 送れたか不明なものは目立つ欄に入る。「送ります」だけで記録が終わっている行も、送れたか不明に入る（安全側）
- 終えた作業・閉じた作業・ログの調査・他のソフトから呼ばれた作業は出ない。読めないファイルも1件として出る
- 閉じるのは、追記だけ（前の行は変わらない）。続きから動かす口は無い
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

from commandpilot.tasks import unfinished
from commandpilot.tasks.record import TaskRecord, TaskRecordError

TASK = "T20261117-090000-ab12"


def write(data_dir: Path, task_id: str, *rows: tuple[str, dict]) -> TaskRecord:
    task = TaskRecord(data_dir, task_id)
    for kind, fields in rows:
        task.append(kind, fields)
    return task


REQUEST = ("request_received", {"ask": "web01 の nginx を調べて", "device": "core1", "profile_id": "default", "entrance": "gui"})


def test_an_unfinished_device_investigation_is_listed_with_the_ask_the_device_the_times_and_the_sent_commands(tmp_path):
    write(
        tmp_path, TASK, REQUEST,
        ("command_sending", {"device": "core1", "commands": ["hostname"], "mode": "prompt", "texts": ["hostname"]}),
        ("command_sent", {"device": "core1", "command": "hostname", "marker_id": "ab"}),
        ("memo_added", {"fact_id": "F1", "statement": "ホスト名は web01"}),
    )
    (item,) = unfinished.find_unfinished(tmp_path)
    assert item.task_id == TASK and item.device == "core1" and item.ask == "web01 の nginx を調べて" and item.entrance == "gui"
    assert item.started_at and item.last_at and item.readable is True
    assert [(s.command, s.state) for s in item.sent] == [("hostname", unfinished.SENT)]
    assert item.memo == ("ホスト名は web01",)
    assert item.has_unknown is False and item.unknown_items == ()


def test_a_send_unknown_event_goes_in_the_unknown_column(tmp_path):
    write(
        tmp_path, TASK, REQUEST,
        ("command_sending", {"device": "core1", "commands": ["df -h"]}),
        ("send_unknown", {"device": "core1", "scene": "ticket_unknown", "command": "df -h"}),
        ("gate_stopped", {"device": "core1", "reason": "send_unknown"}),
    )
    (item,) = unfinished.find_unfinished(tmp_path)
    assert item.has_unknown is True
    assert [(s.command, s.state, s.scene) for s in item.unknown_items] == [("df -h", unfinished.UNKNOWN, "ticket_unknown")]


def test_a_sending_row_with_no_sent_or_stopped_after_it_counts_as_unknown(tmp_path):
    write(tmp_path, TASK, REQUEST, ("command_sending", {"device": "core1", "commands": ["systemctl restart nginx"]}))
    (item,) = unfinished.find_unfinished(tmp_path)
    assert item.has_unknown is True
    assert [(s.command, s.state) for s in item.unknown_items] == [("systemctl restart nginx", unfinished.SENDING_ONLY)]


def test_a_sending_row_followed_by_a_stop_is_not_unknown_and_a_batch_counts_each_line(tmp_path):
    write(
        tmp_path, TASK, REQUEST,
        ("command_sending", {"device": "core1", "commands": ["a1", "a2"], "mode": "batch"}),
        ("command_sent", {"device": "core1", "command": "a1"}),
        ("gate_stopped", {"device": "core1", "reason": "aborted"}),
    )
    (item,) = unfinished.find_unfinished(tmp_path)
    assert item.has_unknown is False  # 止まったと書いてある（送っていない行は、不明にはしない）
    other = "T20261117-090100-cd34"
    write(
        tmp_path, other, REQUEST,
        ("command_sending", {"device": "core1", "commands": ["b1", "b2"], "mode": "batch"}),
        ("command_sent", {"device": "core1", "command": "b1"}),
    )
    found = {task.task_id: task for task in unfinished.find_unfinished(tmp_path)}
    assert [(s.command, s.state) for s in found[other].unknown_items] == [("b2", unfinished.SENDING_ONLY)]
    assert [s.command for s in found[other].sent if s.state == unfinished.SENT] == ["b1"]


def test_a_sent_reply_clears_the_reply_row(tmp_path):
    write(
        tmp_path, TASK, REQUEST,
        ("command_sending", {"device": "core1", "reply": "y", "subject": "reply"}),
        ("reply_sent", {"device": "core1", "reply": "y"}),
    )
    (item,) = unfinished.find_unfinished(tmp_path)
    assert item.has_unknown is False


def test_finished_closed_log_and_other_software_tasks_are_not_listed(tmp_path):
    write(tmp_path, "T20261117-090001-aaaa", REQUEST, ("task_finished", {"exit_code": 0}))
    write(tmp_path, "T20261117-090002-bbbb", REQUEST, ("task_closed", {"source": "gui", "choice": "close"}))
    write(tmp_path, "T20261117-090003-cccc", ("request_received", {"ask": "ログ", "profile_id": "default", "files": [{"name": "a.log"}]}))
    write(
        tmp_path, "T20261117-090004-dddd",
        ("request_received", {"ask": "他のソフト", "device": "core1", "profile_id": "default", "caller": {"product": "UnisonPilot"}}),
    )
    write(tmp_path, "T20261117-090005-eeee", ("part_called", {"part": "intake"}))  # 最初の記録が無い（機器の調査ではない）
    write(tmp_path, TASK, REQUEST)
    assert [task.task_id for task in unfinished.find_unfinished(tmp_path)] == [TASK]


def test_an_unreadable_file_is_listed_as_one_unreadable_item_not_skipped(tmp_path):
    folder = tmp_path / "tasks"
    folder.mkdir()
    (folder / "T20261117-090006-ffff.jsonl").write_text("これは JSON ではありません\n", encoding="utf-8")
    write(tmp_path, TASK, REQUEST)
    items = unfinished.find_unfinished(tmp_path)
    bad = [item for item in items if not item.readable]
    assert len(bad) == 1 and bad[0].task_id == "T20261117-090006-ffff" and "読めません" in bad[0].problem
    assert [item.task_id for item in items if item.readable] == [TASK]


def test_other_files_in_the_folder_are_ignored(tmp_path):
    write(tmp_path, TASK, REQUEST)
    (tmp_path / "tasks" / "memo.jsonl").write_text("x", encoding="utf-8")
    (tmp_path / "tasks" / f"{TASK}.lock").write_text("", encoding="utf-8")
    assert [task.task_id for task in unfinished.find_unfinished(tmp_path)] == [TASK]


def test_no_tasks_folder_means_nothing_to_show(tmp_path):
    assert unfinished.find_unfinished(tmp_path / "none") == ()


def test_closing_only_appends_one_line_and_leaves_the_earlier_lines_unchanged(tmp_path):
    task = write(tmp_path, TASK, REQUEST, ("command_sending", {"device": "core1", "commands": ["ls"]}))
    before = task.path.read_bytes()
    unfinished.close_task(tmp_path, TASK, choice=unfinished.CHOICE_CLOSE)
    after = task.path.read_bytes()
    assert after.startswith(before) and len(after) > len(before)  # 追記だけ
    row = json.loads(after[len(before):].decode("utf-8"))
    assert row["type"] == "task_closed" and row["source"] == "gui" and row["choice"] == "close" and row["seq"] == 3
    assert unfinished.find_unfinished(tmp_path) == ()  # 閉じたら、もう出ない（記録から計算する）


def test_a_new_request_choice_is_also_written_as_a_closing_line(tmp_path):
    task = write(tmp_path, TASK, REQUEST)
    unfinished.close_task(tmp_path, TASK, choice=unfinished.CHOICE_NEW_REQUEST)
    assert task.read()[-1]["choice"] == "new_request"


def test_closing_refuses_a_task_that_is_not_unfinished_a_bad_choice_and_a_bad_id(tmp_path):
    write(tmp_path, TASK, REQUEST, ("task_finished", {"exit_code": 0}))
    with pytest.raises(TaskRecordError):
        unfinished.close_task(tmp_path, TASK)
    other = "T20261117-090100-cd34"
    write(tmp_path, other, REQUEST)
    with pytest.raises(TaskRecordError):
        unfinished.close_task(tmp_path, other, choice="resume")
    with pytest.raises(TaskRecordError):
        unfinished.close_task(tmp_path, "../x")
    unfinished.close_task(tmp_path, other)
    with pytest.raises(TaskRecordError):
        unfinished.close_task(tmp_path, other)  # 2回は閉じない


def test_a_closing_that_cannot_be_written_raises_and_leaves_the_record(tmp_path, monkeypatch):
    task = write(tmp_path, TASK, REQUEST)
    before = task.path.read_bytes()

    def broken(self, kind, fields):  # noqa: ANN001, ANN202
        raise OSError("書けない")

    monkeypatch.setattr(TaskRecord, "append", broken)
    with pytest.raises(TaskRecordError):
        unfinished.close_task(tmp_path, TASK)
    assert task.path.read_bytes() == before  # 記録はそのまま
    assert [item.task_id for item in unfinished.find_unfinished(tmp_path)] == [TASK]


def test_there_is_no_door_that_resumes_or_runs_a_task(tmp_path):
    names = [name for name, value in inspect.getmembers(unfinished)
             if inspect.isfunction(value) and value.__module__ == unfinished.__name__ and not name.startswith("_")]
    # 組み立てる・閉じる・見つける・送ったものを数える（REQ-61：退避の判定が同じ数え方を使う読むだけの口）だけ。続きから動かす口は無い
    assert sorted(names) == ["build", "close_task", "collect_sent", "find_unfinished", "has_delivery_unknown"]
    imports = [line for line in inspect.getsource(unfinished).splitlines() if line.startswith(("import ", "from "))]
    for line in imports:  # 流れ・ゲート・端末・画面・LLM を import しない（記録を読んで、追記するだけ）
        for forbidden in ("flows", "safety.gate", "terminal", "gui", "cli", "llm", "tools"):
            assert forbidden not in line, line


def test_a_long_list_keeps_every_unknown_item_and_cuts_only_the_sure_ones(tmp_path):
    rows = [REQUEST]
    for number in range(unfinished.MAX_ITEMS + 20):
        rows.append(("command_sent", {"device": "core1", "command": f"echo {number}"}))
    rows.append(("send_unknown", {"device": "core1", "scene": "ticket_unknown", "command": "reboot"}))
    write(tmp_path, TASK, *rows)
    (item,) = unfinished.find_unfinished(tmp_path)
    assert item.omitted == 20
    assert [s.command for s in item.unknown_items] == ["reboot"]
