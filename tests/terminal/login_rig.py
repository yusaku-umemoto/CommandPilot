"""ログインの見張りのテストの共通の道具（REQ-23）：端末を開いて、事件と端末ログを調べやすくする。値はすべて架空。"""

from __future__ import annotations

import json
from pathlib import Path

from commandpilot.terminal.login_watch import LoginSpec
from commandpilot.terminal.open_terminal import LogSettings, OpenedTerminal, open_terminal
from commandpilot.terminal.sendport import KIND_AUTOLOGIN, KIND_PRIVILEGED
from commandpilot.terminal.session import SerialTarget, TelnetTarget
from tests.terminal.fakes import EventLog, wait_until
from tests.terminal.fake_login_server import FakeLoginServer

USERNAME = "admin"
PASSWORD = "Fake-Pw-9z!"  # 架空のパスワード。どのログ・知らせ・例外の文にも入ってはいけない
ENABLE_PASSWORD = "Fake-En-4q#"  # 架空の特権のパスワード
FAST = {"poll_seconds": 0.01, "wait_seconds": 5.0, "repeat_seconds": 0.3}


class LoginRig:
    """開いた端末 1 本と、事件の記録。`kind` は telnet か serial（socket:// の偽のシリアル）。"""

    def __init__(self, tmp_path: Path, server: FakeLoginServer, spec: LoginSpec, *, kind: str = "telnet",
                 login_options: dict | None = None, release: bool = True) -> None:
        self.server = server
        self.events = EventLog()
        self.directory = tmp_path / "logs"
        options = dict(FAST)
        options.update(login_options or {})
        target = (TelnetTarget("127.0.0.1", server.port) if kind == "telnet"
                  else SerialTarget(f"socket://127.0.0.1:{server.port}", 9600))
        self.opened: OpenedTerminal = open_terminal(
            target, log_settings=LogSettings(self.directory), login=spec, login_options=options,
            poll_seconds=0.002, attach=lambda session: session.add_event_handler(self.events))
        if release:
            server.release()  # 開いて始めた後に最初の文を出させる（socket:// は開く最後に受信を捨てるため）

    @property
    def session(self):
        return self.opened.session

    @property
    def watch(self):
        assert self.opened.login_watch is not None
        return self.opened.login_watch

    def notices(self, reason: str | None = None):
        return self.events.of(KIND_AUTOLOGIN, reason)

    def asks(self):
        return self.events.of(KIND_PRIVILEGED, "ask")

    def closes(self):
        return self.events.of(KIND_PRIVILEGED, "close")

    def lines_sent(self) -> list[bytes]:
        return self.server.received_lines()

    def wait_lines(self, count: int, timeout: float = 3.0) -> bool:
        return wait_until(lambda: len(self.server.received_lines()) >= count, timeout)

    def finish_logs(self) -> None:
        """端末ログの書き手が列を書き終えるまで待つ。"""
        self.session.close()
        self.opened.close()

    def raw_text(self) -> str:
        """生ログの全文（書き手の列を先に書き終えさせてから読む）。"""
        self.opened.log.wait_idle()
        path = self.opened.raw_log_path
        assert path is not None
        return path.read_text(encoding="utf-8", errors="replace")

    def events_text(self) -> str:
        path = self.opened.events_log_path
        assert path is not None
        return path.read_text(encoding="utf-8")

    def event_records(self) -> list[dict]:
        return [json.loads(line) for line in self.events_text().splitlines()]

    def all_event_messages(self) -> str:
        return "\n".join(f"{e.kind}|{e.reason}|{e.message}" for e in self.events.events)

    def close(self) -> None:
        self.opened.close()
