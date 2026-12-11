"""画面を開かない、つなぎの部品のテストの共通の道具。偽の「画面への知らせ」（`window.evaluate_js` の代わり）と部品の組み立て。"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from pathlib import Path

from commandpilot.gui.bridge import Api
from commandpilot.gui.notifier import RECEIVER, ScreenNotifier
from commandpilot.safety.audit import AuditLog
from commandpilot.safety.protected import guard, values
from commandpilot.safety.protected.detect import same_value
from commandpilot.terminal.open_terminal import LogSettings


class FakeScreen:
    """画面の受け取り口を呼ぶ式を集める。`events` は式から JSON を読み戻した知らせの列。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.scripts: list[str] = []
        self.drawer: Callable[[dict], None] | None = None  # 2026-12-09：問いの知らせが来たら、並べる前に描き終えた合図を返す（画面の代わり）

    def __call__(self, script: str) -> None:
        if self.drawer is not None and '"type":"ai_ask"' in script:
            self.drawer(json.loads(script[len(RECEIVER) + 1:-1]))
        with self._lock:
            self.scripts.append(script)

    @property
    def events(self) -> list[dict]:
        prefix = RECEIVER + "("
        with self._lock:
            return [json.loads(s[len(prefix):-1]) for s in self.scripts]

    def of(self, kind: str) -> list[dict]:
        return [e for e in self.events if e["type"] == kind]

    def output_text(self) -> str:
        return "".join(e["text"] for e in self.of("output"))


class Rig:
    """Api・知らせのスレッド・偽の画面・置き場所をひとまとめにしたもの。"""

    def __init__(self, tmp_path: Path, **api_options) -> None:
        self.screen = FakeScreen()
        self.notifier = ScreenNotifier(self.screen, flush_seconds=0.005)
        self.notifier.start()
        self.known_hosts = tmp_path / "data" / "known_hosts.json"
        self.log_directory = tmp_path / "data" / "logs"
        self.audit_file = tmp_path / "data" / "audit" / "audit.jsonl"
        api_options.setdefault("audit_file", self.audit_file)
        self.config_file = tmp_path / "settings" / "config.toml"  # 無ければ既定値（REQ-25。設定の窓のテストが書く）
        api_options.setdefault("config_file", self.config_file)
        self.opened_folders: list[Path] = []
        api_options.setdefault("folder_opener", self.opened_folders.append)
        self.opened_files: list[Path] = []  # REQ-85：「ログを表示」で開いたファイル
        api_options.setdefault("file_opener", self.opened_files.append)
        self.api = Api(known_hosts=self.known_hosts, log_settings=LogSettings(self.log_directory),
                       notifier=self.notifier, **api_options)
        self.screen.drawer = lambda event: self.api.ai_drawn(event["gen"], event["id"])

    def close(self) -> None:
        self.api._shutdown()

    @property
    def gen(self) -> int:
        """今開いている端末のうち、いちばん新しい番号（開いていなければ 0）。"""
        opened = self.api._opened
        return max(opened) if opened else 0

    @property
    def session(self):
        opened = self.api._opened
        return opened[max(opened)].session if opened else None

    def session_of(self, gen: int):
        opened = self.api._opened.get(gen)
        return opened.session if opened is not None else None


def telnet_params(port: int, **extra) -> dict:
    return {"kind": "telnet", "host": "127.0.0.1", "port": str(port), "columns": 80, "rows": 24, **extra}


def wait_for(condition: Callable[[], object], timeout: float = 3.0) -> bool:
    from tests.terminal.fakes import wait_until

    return wait_until(condition, timeout)


def audit_file_of(tmp_path: Path) -> Path:
    """Rig が使う監査ログの場所。"""
    return tmp_path / "data" / "audit" / "audit.jsonl"


def confirm_file_values(tmp_path: Path, devices_file: Path | None = None, config_file: Path | None = None,
                        audit_file: Path | None = None) -> int:
    """「画面で確かめた記録」を足す小道具（REQ-25）：いまの設定ファイル（config.toml・devices.json）の保護された値を、すべて
    「最後に画面で保存した値」として監査ログに書く。記録が無いと、効く値は組み込みの初期値になる（手で下げた値は画面で確かめるまで効かない）
    ので、緩い値（必ず承認オフ・自動許可オンなど）を devices.json に書いて確かめるテストは、書いたあとにこれを呼ぶ。書いた行の数を返す。"""
    devices_file = devices_file if devices_file is not None else tmp_path / "settings" / "devices.json"
    config_file = config_file if config_file is not None else tmp_path / "settings" / "config.toml"
    audit_file = audit_file if audit_file is not None else audit_file_of(tmp_path)  # 窓を開くテスト（REQ-30）は、起動と同じ場所を渡す
    effective = guard.load_effective(guard.ProtectedPaths(config_file, devices_file, audit_file))
    log = AuditLog(audit_file, entrance="gui")
    written = 0
    for item in values.file_values(effective.config, effective.devices):
        saved = effective.saved.get(item.place, item.setting)
        if same_value(saved, item.value):
            continue
        device = values.parse_device_place(item.place)
        if device is not None:
            log.record("device_placed", device=device, folder=str(item.value), source="screen")
        else:
            log.record("protected_setting_changed", place=item.place, setting=item.setting, before=saved, after=item.value)
        written += 1
    return written
