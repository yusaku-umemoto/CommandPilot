"""作業の記録の退避の4つの操作のテストの共通の道具（REQ-61）。値はすべて架空。

データのフォルダ・出力先は一時フォルダ（``COMMANDPILOT_DATA`` で指す）。ごみ箱・Windows の OS の口・プロセスが動いているかの確かめは偽物に差し替える。
"""

from __future__ import annotations

import hashlib
import json
import zipfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import pytest

from commandpilot.cli import pilot_call_cmd
from commandpilot.safety.audit import AuditLog
from commandpilot.tasks.trash import TrashSystem
from tests.pilot_call.helpers import lines_of, run_cli

CALLER = {"product": "PartsPilot", "version": "0.5.0", "correlation_id": "PP-20261121-0001"}
TASK_FINISHED = "T20261121-093000-a1b2"
TASK_UNKNOWN = "T20261121-093100-b2c3"
TASK_UNKNOWN_CLOSED = "T20261121-093200-c3d4"
TASK_UNFINISHED = "T20261121-093300-d4e5"
TASK_PILOT = "T20261121-093400-e5f6"
TASK_BROKEN = "T20261121-093500-f6a7"
TASK_SENDING_ONLY = "T20261121-093600-a7b8"

ZIP_NAME = "CommandPilot.zip"


class Env:
    """一時フォルダの中のデータのフォルダと設定。"""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp = tmp_path
        self.root = tmp_path / "root"
        self.data = self.root / "data"
        self.tasks = self.data / "tasks"
        self.logs = self.data / "logs"
        self.audit = self.data / "audit" / "audit.jsonl"
        self.out = tmp_path / "out"
        self.out.mkdir()
        self.root.mkdir()

    # --- 作る ---

    def set_log_dir(self, directory: Path) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        text = f'schema_version = "1"\n[comfort]\nterminal_log_dir = {json.dumps(str(directory))}\n'
        self.root.joinpath("config.toml").write_text(text, encoding="utf-8")
        return directory

    def task(self, task_id: str, *kinds: str, extra: dict[str, dict[str, Any]] | None = None, first: dict[str, Any] | None = None) -> Path:
        """作業記録を書く。kinds は出来事の種類の並び（最初の行の前に request_received を足す）。"""
        extra = extra or {}
        rows: list[dict[str, Any]] = [{"seq": 1, "at": "2026-11-21T09:30:00+09:00", "type": "request_received", "device": "core1", **(first or {})}]
        for number, kind in enumerate(kinds, start=2):
            rows.append({"seq": number, "at": "2026-11-21T09:31:00+09:00", "type": kind, **extra.get(kind, {})})
        return self.raw_task(f"{task_id}.jsonl", "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode("utf-8"))

    def raw_task(self, name: str, content: bytes) -> Path:
        self.tasks.mkdir(parents=True, exist_ok=True)
        path = self.tasks / name
        path.write_bytes(content)
        return path

    def pair(self, stem: str, directory: Path | None = None, *, raw_text: str = "架空の端末の出力\n", plain: bool = False) -> tuple[Path, Path]:
        """端末ログの組（①生ログ・②出来事の記録）。②の1行目は接続の記録で、組の①の名前が入る。"""
        directory = directory or self.logs
        directory.mkdir(parents=True, exist_ok=True)
        base = stem.rsplit(" (", 1)[0] if stem.endswith(")") and " (" in stem else stem
        connect = {"at": "2026-11-21T09:30:00.000+09:00", "kind": "connect", "device_name": "core1", "method": "ssh",
                   "host": "192.0.2.10", "port": 22, "encoding": "utf-8", "raw_log": f"{base}.log", "timezone": "+09:00"}
        send = {"at": "2026-11-21T09:30:05.000+09:00", "kind": "send", "by": "human", "text": "show version"}
        raw = directory / f"{stem}.log"
        events = directory / f"{stem}.events.jsonl"
        raw.write_text(raw_text, encoding="utf-8")
        events.write_text(json.dumps(connect) + "\n" + json.dumps(send) + "\n", encoding="utf-8")
        return raw, events

    def audit_lines(self, count: int = 2) -> Path:
        log = AuditLog(self.audit, entrance="gui")
        for number in range(count):
            log.record("folder_moved", old_path=f"東京/本社{number}", new_path=f"大阪/本社{number}")
        return self.audit

    def standard(self) -> dict[str, Path]:
        """よくある一式：消せる作業記録・各種の残す作業記録・端末ログの組・組でない .log・利用者のファイル・監査ログ。"""
        paths: dict[str, Path] = {}
        paths["finished"] = self.task(TASK_FINISHED, "task_finished")
        paths["unknown"] = self.task(TASK_UNKNOWN, "command_sending", "send_unknown", "task_finished",
                                     extra={"command_sending": {"commands": ["show run"]}, "send_unknown": {"command": "show run", "scene": "x"}})
        paths["unknown_closed"] = self.task(TASK_UNKNOWN_CLOSED, "command_sending", "send_unknown", "task_closed",
                                            extra={"command_sending": {"commands": ["show run"]}, "send_unknown": {"command": "show run", "scene": "x"}})
        paths["unfinished"] = self.task(TASK_UNFINISHED, "memo_added")
        paths["pilot"] = self.task(TASK_PILOT, "pilot_call_finished", first={"type": "pilot_call_received"})
        paths["sending_only"] = self.task(TASK_SENDING_ONLY, "command_sending", "task_finished",
                                          extra={"command_sending": {"commands": ["conf t"]}})
        paths["broken"] = self.raw_task(f"{TASK_BROKEN}.jsonl", b"not json\n")
        paths["raw"], paths["events"] = self.pair("20261121-093000_core1_ssh")
        self.logs.joinpath("user-notes.log").write_text("利用者の別のログ\n", encoding="utf-8")
        paths["stray"] = self.logs / "user-notes.log"
        paths["stray_text"] = self.logs / "memo.txt"
        paths["stray_text"].write_text("利用者のメモ\n", encoding="utf-8")
        paths["audit"] = self.audit_lines()
        return paths

    def untouchables(self) -> dict[str, Path]:
        """設定のフォルダ・known_hosts・llm-usage・保管庫の代わりの一式（どの操作もさわらない）。"""
        files = {
            "config": self.root / "settings-note.toml",
            "devices": self.root / "devices.json",
            "profiles": self.root / "llm-profiles.json",
            "backup": self.root / "backup" / "config-1.cpconf",
            "known_hosts": self.data / "known_hosts.json",
            "llm_usage": self.data / "llm-usage.json",
        }
        for name, path in files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f'{{"架空": "{name}"}}', encoding="utf-8")
        return files

    # --- 見る ---

    def snapshot(self, base: Path | None = None, *, skip: Iterable[str] = ()) -> dict[str, tuple[bytes, int]]:
        """フォルダの全ファイルの（相対の名前 → 中身・更新時刻）。skip は先頭が一致する相対の名前を除く。"""
        base = base or self.tmp
        result: dict[str, tuple[bytes, int]] = {}
        for path in sorted(base.rglob("*")):
            if path.is_file() and not path.is_symlink():
                name = path.relative_to(base).as_posix()
                if any(name.startswith(prefix) for prefix in skip):
                    continue
                result[name] = (path.read_bytes(), path.stat().st_mtime_ns)
        return result

    def request(self, operation: str, **fields: Any) -> dict[str, Any]:
        params = fields.pop("params", None)
        document: dict[str, Any] = {
            "schema": "pilot.call-request",
            "schema_version": "1",
            "operation": operation,
            "caller": dict(CALLER),
            "llm": "off",
        }
        if params is not None:
            document["params"] = params
        document.update(fields)
        return document

    def call(self, operation: str, document: dict[str, Any] | None = None, **fields: Any) -> tuple[int, list[dict[str, Any]], str, str]:
        """pilot-call の操作を CLI から呼ぶ。(終了コード、標準出力の行、標準エラー、標準出力の全文)。"""
        document = document if document is not None else self.request(operation, **fields)
        request_file = self.tmp / f"request-{operation}.json"
        request_file.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
        code, out, err = run_cli(["pilot-call", operation, "--request", str(request_file)], self.root)
        return code, lines_of(out), err, out

    def export(self, output: Path | None = None, **params: Any) -> tuple[int, list[dict[str, Any]], str, str]:
        output = output or self.out
        return self.call("records-export", self.request("records-export", output_dir=str(output), params=params or None))

    def delete(self, method: str = "delete", manifest: Path | None = None, **params: Any) -> tuple[int, list[dict[str, Any]], str, str]:
        body: dict[str, Any] = {"method": method, **params}
        if manifest is not None:
            body["manifest"] = str(manifest)
        return self.call("records-delete", self.request("records-delete", params=body))

    def import_zip(self, part: Path) -> tuple[int, list[dict[str, Any]], str, str]:
        return self.call("records-import", self.request("records-import", inputs=[{"role": "part", "path": str(part)}]))

    def audit_rows(self) -> list[dict[str, Any]]:
        if not self.audit.exists():
            return []
        return [json.loads(line) for line in self.audit.read_text(encoding="utf-8").splitlines()]

    def records_rows(self) -> list[dict[str, Any]]:
        return [row for row in self.audit_rows() if row["kind"] == "records_operation"]


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


def result_of(lines: list[dict[str, Any]]) -> dict[str, Any]:
    assert lines[-1]["type"] == "result", lines
    return lines[-1]


def work_records(lines: list[dict[str, Any]]) -> dict[str, Any]:
    return result_of(lines)["summary"]["categories"]["work_records"]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_zip(path: Path) -> tuple[dict[str, Any], dict[str, bytes]]:
    """(manifest.json の中身、名前 → 中身)。"""
    with zipfile.ZipFile(path) as bundle:
        contents = {name: bundle.read(name) for name in bundle.namelist()}
    return json.loads(contents["manifest.json"]), contents


def write_zip(path: Path, files: dict[str, bytes], manifest: dict[str, Any] | None = None, *, symlinks: Iterable[str] = ()) -> Path:
    """テスト用の ZIP を作る。manifest を渡さなければ、files から作る（product は CommandPilot）。symlinks の名前はシンボリックリンクの属性を付ける。"""
    if manifest is None:
        manifest = {
            "schema": "pilot.records-part", "schema_version": "1", "product": "CommandPilot", "version": "0.1.0",
            "created_at": "2026-11-21T09:30:00+09:00",
            "files": [{"path": name, "category": "work_records", "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                      for name, data in files.items()],
        }
    with zipfile.ZipFile(path, "w") as bundle:
        bundle.writestr("manifest.json", json.dumps(manifest))
        for name, data in files.items():
            info = zipfile.ZipInfo(name)
            if name in symlinks:
                info.external_attr = (0o120777 << 16)
            bundle.writestr(info, data)
    return path


class FakeProcesses:
    """プロセスが動いているかの偽物。alive に入れた番号だけ動いている。"""

    def __init__(self, *alive: int) -> None:
        self.alive = set(alive)

    def __call__(self, pid: int) -> bool:
        return pid in self.alive


class FakeMac:
    def __init__(self, *, ok: bool = True, error_code: int | None = None, missing: bool = False) -> None:
        self.ok, self.error_code, self.missing, self.calls = ok, error_code, missing, []

    def trash(self, path: str) -> tuple[bool, int | None]:
        if self.missing:
            raise ImportError("Foundation")
        self.calls.append(path)
        if self.ok:
            Path(path).unlink()  # ごみ箱へ移った（元の場所からは無くなる）
        return self.ok, self.error_code


class FakeWindows:
    """Windows の OS の口の偽物。呼ばれた口と引数を覚える。"""

    def __init__(self, *, drive: int = 3, query: bool = True, code: int = 0, aborted: bool = False) -> None:
        self.drive, self.query, self.code, self.aborted = drive, query, code, aborted
        self.calls: list[tuple[str, Any]] = []

    def drive_type(self, root: str) -> int:
        self.calls.append(("drive_type", root))
        return self.drive

    def query_recycle_bin(self, root: str) -> bool:
        self.calls.append(("query", root))
        return self.query

    def file_operation(self, path: str, flags: int) -> tuple[int, bool]:
        self.calls.append(("operation", flags))
        if self.code == 0 and not self.aborted:
            Path(path).unlink()
        return self.code, self.aborted


def use_trash(monkeypatch: pytest.MonkeyPatch, system: TrashSystem | None) -> None:
    monkeypatch.setattr(pilot_call_cmd, "_trash_system", system)


def use_processes(monkeypatch: pytest.MonkeyPatch, processes: FakeProcesses) -> None:
    monkeypatch.setattr(pilot_call_cmd, "_alive", processes)
