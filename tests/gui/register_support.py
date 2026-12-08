"""AI の欄の機器一覧の一括登録（REQ-97）の試験の共通の道具。ブリッジ（``Api``）・偽の LLM・偽の画面への知らせを1つにまとめ、画面の人の操作（添付・頼む・問いへの答え）を代わりに行う。

値はすべて架空（アドレスは 192.0.2.0/24・198.51.100.0/24・203.0.113.0/24）。本物の機器・LLM・外のネットワークには触れない。
"""

from __future__ import annotations

import base64
import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from commandpilot.gui.bridge import Api
from commandpilot.llm.gateway.fake import FAKE_IMAGE_API_FORMAT, _FakeKeyring, write_fake_profiles
from commandpilot.settings.devices.model import DeviceList
from commandpilot.settings.devices.store import load_devices
from tests.flows.investigate_support import Brain, device_list_reply
from tests.gui.ai_support import make_ai_rig
from tests.gui.app_support import app_device_list, act, reply
from tests.gui.helpers import Rig, wait_for
from tests.gui.test_bridge_ai import FakeOpened
from tests.safety.gate.fake_device import FakeDevice

CSV_TEMPLATE = "name,host,kind,folder,platform\nsw-a1,192.0.2.101,ssh,東京/新館,cisco-ios\nsrv-a2,192.0.2.102,ssh,東京/新館,linux\n"
CSV_OTHER = "装置名,管理IP,機種,パスワード\nsw-b1,198.51.100.11,IOS,hunter2-secret\nsrv-b2,198.51.100.12,Linux,pw-zzz-top\n"
SECRETS = ("hunter2-secret", "pw-zzz-top")


def b64(text: str | bytes) -> str:
    return base64.b64encode(text.encode("utf-8") if isinstance(text, str) else text).decode("ascii")


def table_reading(*, columns: list[dict], folder: str = "東京/新館", platform_values: list[dict] | None = None, **more: Any) -> dict:
    """部品 device_list の「表の読み方」（名前・ホストの列と、機種の読み替え。フォルダは1つに決める）。"""
    base = {
        "sheet": 1, "header_row": 1, "columns": columns, "fill_down_columns": [], "kind_values": [], "kind_default": "ssh",
        "platform_values": platform_values if platform_values is not None else [{"value": "IOS", "to": "cisco-ios"}, {"value": "Linux", "to": "linux"}],
        "platform_default": "", "folder_plan": {"mode": "fixed", "fixed": folder, "columns": [], "ranges": []}, "skip_rows": [], "skip_values": [],
    }
    base.update(more)
    return base


OTHER_READING = table_reading(columns=[{"role": "name", "column": 1}, {"role": "host", "column": 2}, {"role": "platform", "column": 3}])


class RegWorld:
    """ブリッジ（偽の画面・偽の LLM・架空の機器一覧）。接続していないタブの欄は ``pane()`` で振ってもらう。"""

    def __init__(self, tmp_path: Path, *, brain: Brain | None = None, device_list: DeviceList | None = None, image_profile: bool = False,
                 commands: bool = False) -> None:
        """image_profile が真なら、偽のプロファイルを画像を送れる形式（anthropic-messages。偽の接続を差し込むのでどこへも送らない）にする（REQ-102）。
        既定は CLI の形式（画像を送れない）。"""
        self.brain = brain if brain is not None else Brain()
        self.brain.respond.setdefault("app_action", lambda prompt: reply("actions", [act("register_devices")]))  # 見分けの部品は、初めは「一括登録」と答える
        self.ai = make_ai_rig(tmp_path, brain=self.brain, device_list=device_list if device_list is not None else app_device_list())
        if image_profile:
            write_fake_profiles(self.ai.root / "llm-profiles.json", FAKE_IMAGE_API_FORMAT)
            self.ai.hooks.key_loader = lambda: _FakeKeyring
        self.devices: list[FakeDevice] = []

        def opener(target, *, attach=None, **kw):  # noqa: ANN001, ANN003, ANN202
            device = FakeDevice(prompt="core-sw01# ", kind="telnet")
            device.gate_link.close()
            self.devices.append(device)
            if attach is not None:
                attach(device.session)
            return FakeOpened(session=device.session, screen=device.screen, log=device.log, device=device,
                              info=SimpleNamespace(kind="telnet", device_name="core-sw01", host="192.0.2.11"),
                              raw_log_path=Path("/tmp/log-core-sw01.raw.log"), events_log_path=None, login_watch=None, close=lambda: None)

        # REQ-99：commands が真なら、登録コマンドの保存先（commands.toml）を渡す（AI の欄の登録コマンドの追加・編集の試験用。既定は渡さない）
        extra: dict[str, Any] = {"commands_file": self.ai.root / "commands.toml"} if commands else {}
        self.commands_file = self.ai.root / "commands.toml"
        self.rig = Rig(tmp_path, opener=opener, devices_file=self.ai.root / "devices.json", config_file=self.ai.root / "config.toml",
                       audit_file=self.ai.root / "data" / "audit" / "audit.jsonl", locations=self.ai.locations, ai_hooks=self.ai.hooks,
                       credentials_file=self.ai.root / "credentials.json", **extra)
        self.api: Api = self.rig.api
        self.api._ai._notify = self.rig.api._notifier.event
        self.devices_file = self.ai.root / "devices.json"
        self.audit_file = self.ai.root / "data" / "audit" / "audit.jsonl"

    # ---- 画面の人の操作の代わり
    def pane(self) -> int:
        result = self.api.ai_app_options(0)
        assert result["ok"] is True, result
        return int(result["pane"])

    def connect(self, name: str = "core-sw01") -> int:
        """接続中のタブを1つ作る（偽の端末）。"""
        result = self.api.connect({"device_name": name, "columns": 80, "rows": 24, "tab": "t1"})
        assert result["ok"] is True, result
        return int(result["generation"])

    def attach(self, gen: int, name: str, content: str | bytes) -> dict:
        result = self.api.ai_attach_file(gen, name, b64(content))
        assert result["ok"] is True and result["results"][0]["ok"] is True, result
        return result

    def start(self, pane: int, ask: str) -> dict:
        return self.api.ai_app_start(pane, ask, "default")

    def asks(self, gen: int, kind: str | None = None) -> list[dict]:
        found = [e for e in self.rig.screen.of("ai_ask") if e.get("gen") == gen]
        return [e for e in found if kind is None or e.get("kind") == kind]

    def wait_ask(self, gen: int, kind: str, count: int = 1, timeout: float = 10.0) -> dict:
        assert wait_for(lambda: len(self.asks(gen, kind)) >= count, timeout), (kind, [e["type"] for e in self.rig.screen.events][-15:])
        return self.asks(gen, kind)[count - 1]

    def answer(self, gen: int, ask: dict, value: Any, binding: str | None = None) -> dict:
        return self.api.ai_answer(gen, ask["id"], value, binding)

    def send_ok(self, gen: int, ask: dict) -> dict:
        return self.answer(gen, ask, ask["send_value"], ask["binding"])

    def reselect(self, gen: int, ask: dict, excluded: list[list[int]]) -> dict:
        """送る前の確認で、送る列を選び直す（外す列の［シート, 列］の並び。REQ-102）。"""
        return self.answer(gen, ask, {"action": "columns", "excluded": excluded})

    def register(self, gen: int, ask: dict, rows: list[int] | None = None) -> dict:
        chosen = rows if rows is not None else [row["index"] for row in ask["rows"] if not row["flagged"]]
        return self.answer(gen, ask, {"action": "register", "rows": chosen})

    def finished(self, gen: int, count: int = 1) -> list[dict]:
        assert wait_for(lambda: len([e for e in self.rig.screen.of("ai_app_finished") if e.get("gen") == gen]) >= count, 10.0), \
            [e["type"] for e in self.rig.screen.events][-15:]
        return [e for e in self.rig.screen.of("ai_app_finished") if e.get("gen") == gen]

    def lines(self, gen: int) -> list[str]:
        return [e["text"] for e in self.rig.screen.of("ai_app_line") if e.get("gen") == gen]

    def registered(self, gen: int) -> list[dict]:
        return [e for e in self.rig.screen.of("ai_app_registered") if e.get("gen") == gen]

    # ---- 結果
    def device_list(self) -> DeviceList:
        return load_devices(self.devices_file)

    def device_names(self) -> list[str]:
        return sorted(device.name for device in self.device_list().devices)

    def audit_rows(self) -> list[dict]:
        if not self.audit_file.exists():
            return []
        rows = [json.loads(line) for line in self.audit_file.read_text("utf-8").splitlines() if line.strip()]
        return [{"kind": row["kind"], **row.get("payload", {})} for row in rows]

    def task_text(self) -> str:
        return "\n".join(path.read_text("utf-8") for path in self.ai.task_files())

    def script_list(self, respond: Callable[[str], Any]) -> None:
        self.brain.respond["device_list"] = respond

    def close(self) -> None:
        self.rig.close()
        self.ai.close()
        for device in self.devices:
            device.close()


__all__ = ["CSV_OTHER", "CSV_TEMPLATE", "OTHER_READING", "SECRETS", "RegWorld", "act", "b64", "device_list_reply", "reply", "table_reading"]
