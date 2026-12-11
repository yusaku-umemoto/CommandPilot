"""端末ログのテスト用の偽のもの（時計・送信の止めの口・書き込みが失敗する置き場所）。値はすべて架空。"""

from __future__ import annotations

import errno
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from commandpilot.terminal.logs.naming import open_log_file
from commandpilot.terminal.logs.writer import ConnectionInfo, TerminalLogWriter
from commandpilot.terminal.sendport import TerminalEvent

JST = timezone(timedelta(hours=9))
START = datetime(2026, 11, 15, 10, 23, 45, 123000, tzinfo=JST)  # 2026-11-15 は日曜
INFO = ConnectionInfo("core-sw01", "ssh", "192.0.2.10", 22, "utf-8")
BIG = 10**12


class FakeClock:
    """手元の時刻（タイムゾーン付き）。"""

    def __init__(self, start: datetime = START) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


class FakeMono:
    """経過時間の時計。"""

    def __init__(self) -> None:
        self.value = 1000.0

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds


class FakeControl:
    """送信の止めの口と知らせの口。止め・外し・事件を覚える。"""

    def __init__(self) -> None:
        self.holds: dict[int, str] = {}
        self.calls: list[str] = []
        self.events: list[TerminalEvent] = []
        self._next = 1

    def hold(self, reason: str) -> int:
        token = self._next
        self._next += 1
        self.holds[token] = reason
        self.calls.append("hold")
        return token

    def release(self, token: int) -> bool:
        self.calls.append("release")
        return self.holds.pop(token, None) is not None

    def emit(self, event: TerminalEvent) -> None:
        self.calls.append(f"emit:{event.reason}")
        self.events.append(event)

    @property
    def held(self) -> bool:
        return bool(self.holds)

    def reasons(self, kind: str = "terminal_log") -> list[str]:
        return [e.reason for e in self.events if e.kind == kind]


class _FlakyFile:
    def __init__(self, handle, owner: FlakyOpener, name: str = "") -> None:
        self._handle = handle
        self._owner = owner
        self._name = name

    def write(self, data) -> int:
        owner = self._owner
        if owner.partial_bytes is not None and owner.target in (None, self._name):
            # ディスクがいっぱいになった瞬間：書けた分だけ書いて返し、次の書き込みから失敗する
            count = min(owner.partial_bytes, len(data))
            owner.partial_bytes = None
            owner.fail_writes = True
            return self._handle.write(bytes(memoryview(data)[:count]))
        if owner.fail_writes:
            raise OSError(errno.ENOSPC, "No space left on device")
        return self._handle.write(data)

    def truncate(self, size: int) -> int:
        if self._owner.fail_writes:
            raise OSError(errno.EIO, "Input/output error")
        return self._handle.truncate(size)

    def seek(self, *args) -> int:
        return self._handle.seek(*args)

    def close(self) -> None:
        self._handle.close()


class FlakyOpener:
    """書き込みや開くことが失敗する偽の置き場所（USB メモリを抜いた・ディスクがいっぱい）。"""

    def __init__(self) -> None:
        self.fail_writes = False
        self.fail_open = False
        self.opened: list[tuple[str, str]] = []
        self.partial_bytes: int | None = None  # 次の書き込みを、この長さだけ書いて止める（その後は失敗する）
        self.target: str | None = None  # partial_bytes を効かせるファイルの種類。"events"・"raw"（None はどちらでも）

    def __call__(self, path: Path, mode: str):
        if self.fail_open:
            raise OSError(errno.EIO, "Input/output error")
        self.opened.append((path.name, mode))
        name = "events" if path.name.endswith(".jsonl") else "raw"
        return _FlakyFile(open_log_file(path, mode), self, name)

    def pull_out(self) -> None:
        self.fail_writes = True
        self.fail_open = True

    def plug_in(self) -> None:
        self.fail_writes = False
        self.fail_open = False


def track_writers(monkeypatch) -> list[TerminalLogWriter]:
    """テスト中に作られた端末ログの書き手を覚える（作り方はどこで呼んでも同じ）。``close_writers`` が閉じる。

    書き手はファイルを開いたままにするので、閉じ忘れた書き手は ResourceWarning になる。テストごとに閉じ忘れを直さずに済むよう、
    ``__init__`` を包んで作られた書き手を一覧に入れる（tests/conftest.py の autouse の fixture が呼ぶ）。
    """
    created: list[TerminalLogWriter] = []
    original = TerminalLogWriter.__init__

    def init(self, *args, **kwargs) -> None:
        original(self, *args, **kwargs)
        created.append(self)

    monkeypatch.setattr(TerminalLogWriter, "__init__", init)
    return created


def close_writers(writers: list[TerminalLogWriter]) -> None:
    """まだ閉じていない書き手のファイルを閉じる（切断の記録は書かない。テストが終わった後の後始末）。"""
    for writer in writers:
        try:
            writer._close_handles()
        except Exception:
            pass
    writers.clear()


class Rig:
    """書き手 1 つと、偽の時計・止めの口。"""

    def __init__(self, tmp_path: Path, **options) -> None:
        self.clock = FakeClock()
        self.mono = FakeMono()
        self.control = FakeControl()
        self.directory = tmp_path / "logs"
        options.setdefault("free_space", lambda _directory: BIG)
        self.writer = TerminalLogWriter(self.directory, options.pop("info", INFO), self.control, clock=self.clock,
                                        monotonic=self.mono, **options)
        self.writer.begin()

    def raw_bytes(self) -> bytes:
        path = self.writer.raw_path
        assert path is not None
        return path.read_bytes()

    def raw_text(self) -> str:
        return self.raw_bytes().decode("utf-8")

    def events(self) -> list[dict]:
        return read_events(self.writer.events_path)

    def kinds(self) -> list[str]:
        return [record["kind"] for record in self.events()]


def read_events(path: Path | None) -> list[dict]:
    assert path is not None
    text = path.read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]
