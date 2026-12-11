"""画面の「AI に頼む欄」（REQ-45）のテストの共通の道具。偽の端末（機器）・偽の LLM・偽の画面への知らせを1つにまとめる。

値はすべて架空（アドレスは 192.0.2.0/24）。本物の機器・LLM・外のネットワークには触れない。
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from pathlib import Path
from collections.abc import Callable
from typing import Any

from commandpilot.gui.ai_pane import AiHooks, AiPanes
from commandpilot.llm.gateway.fake import FakeClient, write_fake_profiles
from commandpilot.safety.gate.waiting import WaitSettings
from commandpilot.safety.protected.guard import ProtectedPaths
from commandpilot.settings.config import ApprovalStage, Comfort, Config, Safety
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import Folder
from commandpilot.settings.paths import Locations, audit_log_path
from tests.flows.investigate_support import PROMPT, Brain, make_devices
from tests.protected_support import World
from tests.safety.gate.fake_device import FakeDevice
from tests.safety.gate.run_support import FAST_STALL
from tests.terminal.fakes import wait_until
from tests.test_cli_flow_investigate import devices_with, write_usage

BASE_SCRIPTS = {
    "hostname": {"output": "web01\r\n"},
    "uname -a": {"output": "Linux web01 6.1.0 x86_64\r\n"},
    "cat /etc/os-release": {"output": 'NAME="Fake Linux"\r\n'},
    "uptime": {"output": " 09:00:00 up 3 days\r\n"},
    "ip -brief addr": {"output": "eth0 UP 192.0.2.11/24\r\n"},
    "df -h": {"output": "Filesystem Size Used\r\n/dev/sda1 40G 18G\r\n"},
    "free -m": {"output": "Mem: 2000 800\r\n"},
}
OTHER_PROFILE = "b" * 32


class StepClock:
    """人に聞く口の時計の代わり（REQ-46：窓を出してから 1 秒は答えにならない）。呼ぶたびに 1 秒進むので、すぐ答えても 1 秒たっている。

    時刻を決めて確かめるときは、``auto`` を偽にして ``now`` を直接動かす。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.now = 0.0
        self.auto = True

    def __call__(self) -> float:
        with self._lock:
            if self.auto:
                self.now += 1.0
            return self.now


@dataclass
class FakeTarget:
    """画面のタブ1つの代わり（``ai_pane.Target`` の形）。"""

    gen: int
    opened: Any
    device_name: str = "core1"
    in_device_list: bool = True
    closed: bool = False
    label: str = "192.0.2.11:22"
    serial_port: str = ""  # REQ-80：接続欄から直接つないだシリアルのポートと速さ（機器一覧から開いたタブ・SSH・Telnet は空と 0）
    serial_baud: int = 0


class Events:
    """偽の「画面への知らせ」。送られた知らせを順に集める。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.items: list[dict] = []
        self.reactions: list[Callable[[dict], None]] = []  # REQ-96：知らせが来たときに呼ぶ（画面の代わりに、ai_app_do へ答える）
        self.drawer: Callable[[dict], None] | None = None  # 2026-12-09：問いが来たら、並べる前に描き終えた合図を返す（画面の代わり）

    def __call__(self, event: dict) -> None:
        if event["type"] == "ai_ask" and self.drawer is not None:
            self.drawer(event)
        with self._lock:
            self.items.append(event)
        for reaction in list(self.reactions):
            reaction(event)

    def of(self, kind: str, gen: int | None = None) -> list[dict]:
        with self._lock:
            return [e for e in self.items if e["type"] == kind and (gen is None or e.get("gen") == gen)]

    def types(self) -> list[str]:
        with self._lock:
            return [e["type"] for e in self.items]

    def wait(self, kind: str, *, gen: int | None = None, count: int = 1, timeout: float = 10.0) -> list[dict]:
        assert wait_until(lambda: len(self.of(kind, gen)) >= count, timeout), (kind, self.types())
        return self.of(kind, gen)


@dataclass
class AiRig:
    root: Path
    locations: Locations
    brain: Brain
    client: FakeClient
    events: Events
    panes: AiPanes
    devices: list[FakeDevice] = field(default_factory=list)
    hooks: AiHooks = field(default_factory=AiHooks)

    def new_device(self, scripts: dict[str, dict] | None = None, gen: int = 1) -> tuple[FakeDevice, FakeTarget]:
        device = FakeDevice(prompt=PROMPT, kind="telnet")
        device.gate_link.close()  # 画面が作る GateLink が、AI の受け手になる
        for command, kwargs in {**BASE_SCRIPTS, **(scripts or {})}.items():
            device.script(command, **kwargs)
        self.devices.append(device)
        return device, FakeTarget(gen, device)

    def new_serial_device(self, scripts: dict[str, dict] | None = None, gen: int = 1, *, prompt: str = PROMPT, port: str = "COM3",
                          baud: int = 9600) -> tuple[FakeDevice, FakeTarget]:
        """接続欄から直接つないだシリアルのタブ（REQ-80。機器一覧の機器ではない。ポートと速さを持つ）。"""
        device = FakeDevice(prompt=prompt, kind="serial")
        device.gate_link.close()
        for command, kwargs in {**BASE_SCRIPTS, **(scripts or {})}.items():
            device.script(command, **kwargs)
        self.devices.append(device)
        return device, FakeTarget(gen, device, device_name="", in_device_list=False, label=f"{port}（{baud}bps）", serial_port=port, serial_baud=baud)

    def task_files(self) -> list[Path]:
        return sorted((self.locations.data_dir / "tasks").glob("T*.jsonl"))

    def close(self) -> None:
        self.panes.cancel_all()
        for pane in self.panes.panes().values():
            pane.join(5)
        for device in self.devices:
            device.close()


def make_ai_rig(
    tmp_path: Path,
    *,
    profile_ids: tuple[str, ...] | None = ("default",),
    brain: Brain | None = None,
    stage: ApprovalStage = ApprovalStage.SEMI_AUTO,
    llm_profiles: bool = True,
    start_thread: bool = True,
    serial_folder: object = "absent",
    serial_edit: Callable[[Folder], None] | None = None,
    device_list: model.DeviceList | None = None,  # REQ-96：機器一覧を決める（既定は devices_with）
    app_host: Any = None,  # REQ-96：アプリの操作の口（AppHost）。渡すと、AiPanes がアプリの操作を使える
) -> AiRig:
    root = tmp_path / "root"
    root.mkdir(parents=True, exist_ok=True)
    world = World(tmp_path)
    world.settings_dir = root
    world.config_file = root / "config.toml"
    world.devices_file = root / "devices.json"
    world.audit_file = root / "data" / "audit" / "audit.jsonl"
    world.paths = ProtectedPaths(world.config_file, world.devices_file, world.audit_file)
    world.write_config(Config(safety=Safety(approval_stage=stage), comfort=Comfort(stall_seconds=FAST_STALL, stall_seconds_serial=FAST_STALL)))
    devices = device_list if device_list is not None else devices_with(profile_ids)
    if serial_folder != "absent":  # REQ-80：「シリアル」フォルダを足す。serial_folder は、LLM を許すプロファイルの並び（None なら許可なし。"inherit" なら引き継ぐ）。既定は足さない（今までの試験のまま）
        permission = (model.PERMISSION_INHERIT if serial_folder == "inherit" else model.PERMISSION_NONE if serial_folder is None
                      else model.LlmPermission(model.LIST_MODE, tuple(serial_folder)))
        serial = Folder("シリアル", llm_profiles=permission)
        if serial_edit is not None:
            serial_edit(serial)
        devices.roots.append(serial)
    world.write_devices(devices)
    world.confirm_everything()
    if llm_profiles:
        write_fake_profiles(root / "llm-profiles.json")
        if profile_ids is not None and len(profile_ids) > 1:  # 許可した2つめも、設定に持つ
            path = root / "llm-profiles.json"
            data = json.loads(path.read_text("utf-8"))
            data["profiles"].append({**data["profiles"][0], "id": profile_ids[1], "name": "2つ目の偽の LLM"})
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    write_usage(root)
    locations = Locations(settings_dir=root, config_file=world.config_file, data_dir=root / "data")
    brain = brain if brain is not None else Brain()
    client = FakeClient(brain)
    hooks = AiHooks(
        client_factory=lambda profile, wire, custom, api_key, environ: client, waiting=WaitSettings(poll_seconds=0.01, long_stall_seconds=0.4, snapshot_seconds=2.0),
        start_thread=start_thread, ask_clock=StepClock(),
    )
    events = Events()
    panes = AiPanes(events, locations, audit_log_path(locations), hooks, app_host=app_host)
    events.drawer = lambda event: panes.drawn(event["gen"], event["id"])
    return AiRig(root, locations, brain, client, events, panes, hooks=hooks)
