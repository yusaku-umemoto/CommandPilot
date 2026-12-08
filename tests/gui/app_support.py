"""AI の欄から頼むアプリの操作（REQ-96）の試験の共通の道具。偽の画面への口（``AppHost``）・架空の機器一覧（東京・大阪・検証）・偽の LLM の答え。

機器一覧：東京（本社に core-sw01・core-sw02、支社に ap-tokyo-01）・大阪（fw-osaka-01）は、プロファイル default の LLM を許可している。検証（lab-sw01）は許可していない。
値はすべて架空（アドレスは 192.0.2.0/24・198.51.100.0/24）。本物の機器・LLM・外のネットワークには触れない。
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from commandpilot.flows.app_action import TabInfo
from commandpilot.gui.app_actions import AppHost
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import load_devices
from tests.flows.investigate_support import Brain
from tests.gui.ai_support import AiRig, make_ai_rig
from tests.parts.app_action_wire import wire
from tests.safety.gate.support import make_device
from tests.terminal.fakes import wait_until

LOG_DIR = "/tmp/cp-logs"  # 偽のログの置き場所（書かない。文字だけ）


def app_device_list(profile: str = "default") -> DeviceList:
    allow = model.LlmPermission(model.LIST_MODE, (profile,))
    tokyo = Folder("東京", children=[Folder("本社"), Folder("支社")], llm_profiles=allow)
    osaka = Folder("大阪", llm_profiles=allow)
    lab = Folder("検証", llm_profiles=model.PERMISSION_NONE)
    return DeviceList(
        roots=[tokyo, osaka, lab],
        devices=[
            make_device("core-sw01", ("東京", "本社"), host="192.0.2.11", platform="cisco-ios", username="admin-user-1"),
            make_device("core-sw02", ("東京", "本社"), host="192.0.2.12", platform="cisco-ios", username="admin-user-2", jump_hosts=("core-sw01",)),
            make_device("ap-tokyo-01", ("東京", "支社"), host="192.0.2.21", port=2222, username="ap-user"),
            make_device("fw-osaka-01", ("大阪",), host="198.51.100.31", username="fw-user"),
            make_device("lab-sw01", ("検証",), host="192.0.2.91", platform="cisco-ios", username="lab-user"),
        ],
    )


def act(op: str, **values: Any) -> dict[str, Any]:
    """LLM が返す操作1つ（部品 app_action 版7：欄の名前と値の組の並び。REQ-104）。今までの書き方（欄=値）から作る。"""
    return wire(op, **values)


def reply(kind: str = "actions", actions=(), questions=(), text: str = "", reason: str = "") -> dict[str, Any]:
    return {"kind": kind, "actions": list(actions), "questions": list(questions), "investigate_text": text, "reason": reason}


class FakeAppHost:
    """画面と同じ処理への口（``AppHost``）の偽物。呼ばれた口と引数を ``calls`` に残す。ログの口の答えは、``results`` に口の名前 → 答え（一覧なら順に）で決められる。"""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.lock = threading.Lock()
        self.tab_infos: list[TabInfo] = []
        self.calls: list[tuple[str, tuple]] = []
        self.results: dict[str, Any] = {}
        self.log_state: dict[int, str] = {}
        self.blocked_map: dict[int, str] = {}
        self.devices_unreadable = False

    def record(self, name: str, *args: Any) -> None:
        with self.lock:
            self.calls.append((name, args))

    def named(self, name: str) -> list[tuple]:
        with self.lock:
            return [args for call, args in self.calls if call == name]

    def _result(self, name: str, default: dict[str, Any]) -> dict[str, Any]:
        value = self.results.get(name)
        if isinstance(value, list):
            return value.pop(0) if value else default
        return value if isinstance(value, dict) else default

    def tabs(self) -> list[TabInfo]:
        return list(self.tab_infos)

    def devices(self) -> list[Device] | None:
        if self.devices_unreadable:
            return None
        return list(load_devices(self.root / "devices.json").devices)

    def log_pause(self, gen: int) -> dict[str, Any]:
        self.record("log_pause", gen)
        result = self._result("log_pause", {"ok": True, "log": {"state": "paused"}})
        if result.get("ok"):
            self.log_state[gen] = "paused"
        return result

    def log_resume(self, gen: int) -> dict[str, Any]:
        self.record("log_resume", gen)
        result = self._result("log_resume", {"ok": True, "log": {"state": "recording"}})
        if result.get("ok"):
            self.log_state[gen] = "recording"
        return result

    def log_switch_defaults(self, gen: int) -> dict[str, Any]:
        self.record("log_switch_defaults", gen)
        if self.log_state.get(gen, "recording") != "paused":
            return {"ok": False, "code": "log_not_paused", "message": "記録中はログファイルを切り替えられません。先にログを一時停止してください"}
        return self._result("log_switch_defaults", {"ok": True, "name": "20261205-090000_core-sw01_ssh", "directory": LOG_DIR})

    def log_switch(self, gen: int, name: str, directory: str) -> dict[str, Any]:
        self.record("log_switch", gen, name, directory)
        result = self._result("log_switch", {"ok": True, "log": {"state": "recording", "raw_log": f"{name}.log", "directory": directory}})
        if result.get("ok"):
            self.log_state[gen] = "recording"
        return result

    def open_log_file(self, gen: int) -> dict[str, Any]:
        self.record("open_log_file", gen)
        return self._result("open_log_file", {"ok": True})

    def open_log_folder(self, gen: int) -> dict[str, Any]:
        self.record("open_log_folder", gen)
        return self._result("open_log_folder", {"ok": True})

    def blocked(self, gen: int, origin: int) -> str:
        self.record("blocked", gen, origin)
        return self.blocked_map.get(gen, "")

    def as_host(self) -> AppHost:
        return AppHost(tabs=self.tabs, devices=self.devices, log_pause=self.log_pause, log_resume=self.log_resume, log_switch_defaults=self.log_switch_defaults,
                       log_switch=self.log_switch, open_log_file=self.open_log_file, open_log_folder=self.open_log_folder, blocked=self.blocked)


@dataclass
class AppRig:
    ai: AiRig
    host: FakeAppHost
    connect_results: dict[str, list[dict[str, Any]]] = field(default_factory=dict)  # 機器名 → 接続の呼び出しの結果（順に。無ければ開けた）
    next_gen: list[int] = field(default_factory=lambda: [100])
    opened: list[str] = field(default_factory=list)  # 画面が開く（接続の呼び出しを始める）ことになった機器名の並び

    @property
    def panes(self):  # noqa: ANN201
        return self.ai.panes

    @property
    def events(self):  # noqa: ANN201
        return self.ai.events

    @property
    def brain(self) -> Brain:
        return self.ai.brain

    def part_calls(self) -> int:
        return sum(1 for part in self.brain.parts() if part == "app_action")

    def lines(self, gen: int) -> list[str]:
        return [e["text"] for e in self.events.of("ai_app_line", gen)]

    def finished(self, gen: int, timeout: float = 10.0) -> dict:
        return self.events.wait("ai_app_finished", gen=gen, timeout=timeout)[-1]

    def pick(self, gen: int, timeout: float = 10.0) -> dict:
        """接続の一覧のカード（承認とは別の種類の問い）が出るのを待つ。"""
        asks = [e for e in self.events.wait("ai_ask", gen=gen, timeout=timeout) if e.get("kind") == "connect_pick"]
        assert asks, self.events.types()
        return asks[-1]

    def task_rows(self) -> list[dict]:
        import json

        rows: list[dict] = []
        for path in self.ai.task_files():
            rows.extend(json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip())
        return rows

    def audit_rows(self) -> list[dict]:
        from commandpilot.safety.audit import AuditLog  # noqa: F401
        import json

        path = self.ai.root / "data" / "audit" / "audit.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]

    def app_audit(self) -> list[dict]:
        return [row for row in self.audit_rows() if row["kind"] == "ai_app_action"]

    def close(self) -> None:
        self.ai.close()


def make_app_rig(tmp_path: Path, *, answer: Callable[[str], Any] | dict | None = None, profile_ids: tuple[str, ...] = ("default",), start_thread: bool = True,
                 brain: Brain | None = None) -> AppRig:
    """アプリの操作を使える AiPanes・偽の画面への口・偽の LLM（``answer`` は部品 app_action の答え。決めなければ「調査の依頼」）を作る。
    画面の代わりに、``ai_app_do`` の接続・再接続・もう1つ開くへ、決めた結果を答える（``AppRig.connect_results``。無ければ開けた）。"""
    root = tmp_path / "root"
    host = FakeAppHost(root)
    brain = brain if brain is not None else Brain()
    if answer is not None:
        brain.respond["app_action"] = answer if callable(answer) else (lambda _prompt, value=answer: value)
    ai = make_ai_rig(tmp_path, brain=brain, profile_ids=profile_ids, start_thread=start_thread, device_list=app_device_list(), app_host=host.as_host())
    rig = AppRig(ai, host)

    def react(event: dict) -> None:
        if event.get("type") != "ai_app_do" or event.get("op") not in ("connect", "reconnect", "open_again"):
            return
        name = event.get("name") or next((tab.device for tab in host.tab_infos if tab.gen == event.get("gen")), "")
        rig.opened.append(name)
        queue = rig.connect_results.get(name)
        result = queue.pop(0) if queue else None
        if result is None:
            rig.next_gen[0] += 1
            result = {"ok": True, "generation": rig.next_gen[0]}
            host.tab_infos.append(TabInfo(rig.next_gen[0], name, "recording", True))
        if event.get("id"):
            ai.panes.app.connect_result(event["id"], result)

    ai.events.reactions.append(react)
    return rig


def wait_for(condition: Callable[[], bool], timeout: float = 10.0) -> bool:
    return wait_until(condition, timeout)


def device_numbers(prompt: str) -> dict[str, int]:
    """AI に渡した「機器の一覧」の、機器名 → 番号（偽の LLM の答えが、渡した一覧の番号で選ぶため）。"""
    import re

    from tests.flows.helpers import blocks_of

    block = blocks_of(prompt).get("機器の一覧", "")
    return {match.group(2): int(match.group(1)) for match in re.finditer(r"^(\d+)\. (.+?)（", block, re.MULTILINE)}


def tab_numbers(prompt: str) -> dict[str, int]:
    """AI に渡した「タブの一覧」の、機器名 → 番号。"""
    import re

    from tests.flows.helpers import blocks_of

    block = blocks_of(prompt).get("タブの一覧", "")
    return {match.group(2): int(match.group(1)) for match in re.finditer(r"^(\d+)\. (.+?)（", block, re.MULTILINE)}
