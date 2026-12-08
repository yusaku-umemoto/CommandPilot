"""使用中の印のファイル（tasks/in_use.py と、画面の書き直し・消し方。REQ-61、ADR-0034 決定5）。値はすべて架空。

名前と形：``<データのフォルダ>/in-use/<プロセスの番号>.json``、``{"schema": "commandpilot.in-use", "schema_version": "1", "pid", "started_at", "files"}``。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from commandpilot.tasks import in_use
from commandpilot.tasks.archive import archive_name, task_arcname
from commandpilot.tasks.in_use import InUseMarker, marker_path, process_alive, read_in_use
from tests.gui.test_bridge_ai import World, world  # noqa: F401 - fixture
from tests.flows.investigate_support import Brain, plan, sufficient

FIXED = datetime(2026, 11, 21, 9, 30, 0, tzinfo=timezone(timedelta(hours=9)))


def marker(tmp_path: Path, pid: int = 4242) -> InUseMarker:
    return InUseMarker(tmp_path / "data", pid=pid, now=lambda: FIXED)


# --- 印のファイルそのもの ---


def test_the_marker_has_the_decided_name_and_shape(tmp_path: Path):
    item = marker(tmp_path)
    assert item.update(["data/tasks/T20261121-093000-a1b2.jsonl", "data/logs/x.log", "logs/y.log"]) is True
    path = tmp_path / "data" / "in-use" / "4242.json"
    assert item.path == path == marker_path(tmp_path / "data", 4242)
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "schema": "commandpilot.in-use", "schema_version": "1", "pid": 4242, "started_at": "2026-11-21T09:30:00+09:00",
        "files": ["data/logs/x.log", "data/tasks/T20261121-093000-a1b2.jsonl", "logs/y.log"],
    }


def test_each_process_has_its_own_marker_file(tmp_path: Path):
    marker(tmp_path, 1).update(["data/logs/a.log"])
    marker(tmp_path, 2).update(["data/logs/b.log"])
    assert sorted(path.name for path in (tmp_path / "data" / "in-use").iterdir()) == ["1.json", "2.json"]
    assert read_in_use(tmp_path / "data", alive=lambda pid: True) == {"data/logs/a.log", "data/logs/b.log"}


def test_rewriting_replaces_the_file_through_a_temporary_file_in_the_same_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    item = marker(tmp_path)
    item.update(["data/logs/a.log"])
    replaced: list[tuple[str, str]] = []
    real = os.replace

    def spy(source, target):
        replaced.append((str(source), str(target)))
        assert Path(source).parent == Path(target).parent  # 同じフォルダの一時ファイルから置き換える
        assert Path(source).exists() and Path(source).name != Path(target).name
        return real(source, target)

    monkeypatch.setattr("commandpilot.tasks.in_use.os.replace", spy)
    item.update(["data/logs/a.log", "data/logs/b.log"])
    assert len(replaced) == 1 and replaced[0][1] == str(item.path)
    assert sorted(path.name for path in item.path.parent.iterdir()) == ["4242.json"]  # 一時ファイルは残らない
    assert json.loads(item.path.read_text(encoding="utf-8"))["files"] == ["data/logs/a.log", "data/logs/b.log"]


def test_a_failed_write_returns_false_and_leaves_no_temporary_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    item = marker(tmp_path)
    item.update(["data/logs/a.log"])
    before = item.path.read_bytes()

    def broken(source, target):
        raise PermissionError(13, "denied")

    monkeypatch.setattr("commandpilot.tasks.in_use.os.replace", broken)
    assert item.update(["data/logs/z.log"]) is False  # 書けなくても、画面は止めない（偽を返すだけ）
    assert item.path.read_bytes() == before
    assert sorted(path.name for path in item.path.parent.iterdir()) == ["4242.json"]


def test_remove_deletes_the_marker_and_is_harmless_when_missing(tmp_path: Path):
    item = marker(tmp_path)
    item.update(["data/logs/a.log"])
    item.remove()
    assert not item.path.exists()
    item.remove()


def test_only_running_processes_count_and_old_markers_are_not_deleted(tmp_path: Path):
    marker(tmp_path, 10).update(["data/logs/running.log"])
    marker(tmp_path, 11).update(["data/logs/dead.log"])
    assert read_in_use(tmp_path / "data", alive=lambda pid: pid == 10) == {"data/logs/running.log"}
    assert (tmp_path / "data" / "in-use" / "11.json").exists()  # 古い印は無視するだけで、消さない


@pytest.mark.parametrize("content", ["not json", "[]", json.dumps({"schema": "other", "pid": 5, "files": ["x"]}),
                                     json.dumps({"schema": "commandpilot.in-use", "pid": "5", "files": ["x"]}),
                                     json.dumps({"schema": "commandpilot.in-use", "pid": True, "files": ["x"]}),
                                     json.dumps({"schema": "commandpilot.in-use", "pid": 5, "files": "x"})])
def test_broken_markers_are_ignored(tmp_path: Path, content: str):
    path = tmp_path / "data" / "in-use" / "5.json"
    path.parent.mkdir(parents=True)
    path.write_text(content, encoding="utf-8")
    assert read_in_use(tmp_path / "data", alive=lambda pid: True) == frozenset()
    assert path.exists()


def test_other_files_in_the_marker_folder_are_ignored(tmp_path: Path):
    folder = tmp_path / "data" / "in-use"
    folder.mkdir(parents=True)
    (folder / "notes.json").write_text(json.dumps({"schema": "commandpilot.in-use", "pid": 5, "files": ["x"]}), encoding="utf-8")
    (folder / ".5-abc.tmp").write_text("x", encoding="utf-8")
    assert read_in_use(tmp_path / "data", alive=lambda pid: True) == frozenset()


def test_a_missing_marker_folder_means_nothing_is_in_use(tmp_path: Path):
    assert read_in_use(tmp_path / "data") == frozenset()


def test_process_alive_for_this_process_and_a_gone_one():
    assert process_alive(os.getpid()) is True
    assert process_alive(0) is False and process_alive(-1) is False and process_alive(True) is False  # type: ignore[arg-type]
    import subprocess
    import sys

    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()  # 終わって回収された子の番号は、動いていない
    assert process_alive(child.pid) is False


def test_process_alive_treats_a_permission_error_as_running(monkeypatch: pytest.MonkeyPatch):
    def refuse(pid: int, signal: int) -> None:
        raise PermissionError(1, "not permitted")

    monkeypatch.setattr(in_use.os, "kill", refuse)
    assert process_alive(1234) is True


def test_archive_names_use_data_inside_and_logs_outside(tmp_path: Path):
    data = tmp_path / "data"
    assert archive_name(data / "logs" / "a.log", data) == "data/logs/a.log"
    assert archive_name(data / "my" / "logs" / "a.log", data) == "data/my/logs/a.log"
    assert archive_name(tmp_path / "elsewhere" / "a.log", data) == "logs/a.log"
    assert task_arcname("T20261121-093000-a1b2.jsonl") == "data/tasks/T20261121-093000-a1b2.jsonl"


# --- 画面（ブリッジ）が置く・書き直す・消す ---


def files_of(w) -> list[str]:
    path = marker_path(w.ai.locations.data_dir, os.getpid())
    assert path.exists(), "印のファイルが無い"
    return json.loads(path.read_text(encoding="utf-8"))["files"]


def test_the_bridge_places_the_marker_when_the_window_opens_and_removes_it_on_shutdown(world):
    w = world()
    path = marker_path(w.ai.locations.data_dir, os.getpid())
    assert not path.exists()
    w.api._start_in_use()
    assert path.exists() and json.loads(path.read_text(encoding="utf-8"))["files"] == []
    w.api._shutdown()
    assert not path.exists()
    w.api._refresh_in_use()  # 閉じた後の遅れた知らせが、印を書き直さない
    assert not path.exists()


def test_a_connection_adds_its_terminal_log_and_closing_it_removes_the_name(world):
    w = world()
    gen = w.connect()
    assert files_of(w) == [archive_name(Path("/tmp/log-core1.raw.log"), w.ai.locations.data_dir)]
    w.api.disconnect(gen)
    assert files_of(w) == []


def test_switching_the_log_file_rewrites_the_marker(world, monkeypatch: pytest.MonkeyPatch):
    w = world()
    gen = w.connect()
    opened = w.api._live_of(gen).opened
    new_raw = w.ai.locations.data_dir / "logs" / "switched.log"
    opened.raw_log_path = new_raw
    opened.log = type("Log", (), {"state": "paused", "directory": new_raw.parent,
                                  "switch_files": lambda self, name, directory, **settings: None})()
    opened.log_view = None
    monkeypatch.setattr(type(w.api), "_log_view", staticmethod(lambda opened: {}))
    result = w.api.log_switch(gen, "switched", str(new_raw.parent))
    assert result["ok"] is True
    assert files_of(w) == ["data/logs/switched.log"]


def test_an_ai_task_is_in_the_marker_until_the_tab_is_closed(world):
    w = world(brain=Brain(plans=[plan("ls /var/log"), sufficient()]))
    gen = w.connect()
    w.device_of(gen).script("ls /var/log", output="nginx\r\n")
    started = w.api.ai_start(gen, "nginx を調べてください")
    assert started["ok"] is True
    task_file = task_arcname(f"{started['task_id']}.jsonl")
    assert task_file in files_of(w)
    w.wait_event("ai_finished")
    assert task_file in files_of(w)  # 動いていなくても、タブを閉じるまでは載せる（安全側）
    w.api.disconnect(gen)
    assert task_file not in files_of(w)


def test_the_name_stays_while_another_tab_still_writes_it_and_a_failed_ai_start_adds_nothing(world):
    w = world()
    first = w.connect()
    second = w.connect()  # この偽の端末は、どのタブも同じログの名前を返す
    name = archive_name(Path("/tmp/log-core1.raw.log"), w.ai.locations.data_dir)
    assert files_of(w) == [name]
    assert w.api.ai_start(99, "x")["ok"] is False
    assert files_of(w) == [name]
    w.api.disconnect(first)
    assert files_of(w) == [name]
    w.api.disconnect(second)
    assert files_of(w) == []


def test_without_locations_no_marker_is_placed(tmp_path: Path):
    from tests.gui.helpers import Rig

    rig = Rig(tmp_path)
    try:
        rig.api._start_in_use()
        rig.api._refresh_in_use()
        assert not list(tmp_path.rglob("in-use"))
    finally:
        rig.close()
