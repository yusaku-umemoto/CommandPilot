"""ブリッジの AI の口と「シリアル」フォルダ（REQ-80。gui/bridge.py）：直接つないだシリアルのタブだけがポートと速さを持つ・機種の引数・フォルダの断り。

機器は偽の端末（FakeDevice）、LLM は偽の接続、画面は偽の「画面への知らせ」だけを使う（窓は開かない）。値はすべて架空（アドレスは 192.0.2.0/24）。
"""

from __future__ import annotations

import inspect
from pathlib import Path
from types import SimpleNamespace

import pytest

from commandpilot.gui.bridge import Api
from tests.flows.investigate_support import Brain, sufficient
from tests.gui.ai_support import make_ai_rig
from tests.gui.helpers import Rig, wait_for
from tests.safety.gate.fake_device import FakeDevice

CISCO = {
    "terminal length 0": {"output": ""},
    "show version": {"output": "Cisco IOS Software, Version 15.9(3)M\r\n"},
}


class World:
    def __init__(self, tmp_path: Path, *, brain: Brain | None = None) -> None:
        self.ai = make_ai_rig(tmp_path, brain=brain, serial_folder=("default",))
        self.devices: list[FakeDevice] = []

        def opener(target, *, attach=None, device_name="", **kw):  # noqa: ANN001, ANN003, ANN202
            device = FakeDevice(prompt="R1# ", kind=type(target).__name__.removesuffix("Target").lower())
            device.gate_link.close()
            for command, kwargs in CISCO.items():
                device.script(command, **kwargs)
            self.devices.append(device)
            if attach is not None:
                attach(device.session)
            return SimpleNamespace(session=device.session, screen=device.screen, log=device.log, device=device,
                                   info=SimpleNamespace(kind="serial", device_name=device_name or "", host="COM3"),
                                   raw_log_path=Path("/tmp/log.raw.log"), events_log_path=None, login_watch=None, close=lambda: None)

        self.rig = Rig(tmp_path, opener=opener, devices_file=self.ai.root / "devices.json", config_file=self.ai.root / "config.toml",
                       audit_file=self.ai.root / "data" / "audit" / "audit.jsonl", locations=self.ai.locations, ai_hooks=self.ai.hooks)
        self.api: Api = self.rig.api
        self.api._ai._notify = self.rig.api._notifier.event

    def connect_serial(self, port: str = "COM3", baud: str = "115200", tab: str = "t1") -> int:
        result = self.api.connect({"kind": "serial", "device": port, "baudrate": baud, "columns": 80, "rows": 24, "tab": tab})
        assert result["ok"] is True, result
        return result["generation"]

    def connect_telnet(self, tab: str = "t2") -> int:
        result = self.api.connect({"kind": "telnet", "host": "192.0.2.11", "port": "23", "columns": 80, "rows": 24, "tab": tab})
        assert result["ok"] is True, result
        return result["generation"]

    def close(self) -> None:
        self.rig.close()
        self.ai.close()
        for device in self.devices:
            device.close()


@pytest.fixture
def world(tmp_path):
    made: list[World] = []

    def make(**options):
        item = World(tmp_path / f"w{len(made)}", **options)
        made.append(item)
        return item

    yield make
    for item in made:
        item.close()


def test_only_a_directly_connected_serial_tab_carries_the_port_and_the_baud(world):
    w = world()
    serial_gen, telnet_gen = w.connect_serial("COM7", "115200"), w.connect_telnet()
    serial_live, telnet_live = w.api._live_of(serial_gen), w.api._live_of(telnet_gen)
    assert (serial_live.serial_port, serial_live.serial_baud, serial_live.in_device_list) == ("COM7", 115200, False)
    assert (telnet_live.serial_port, telnet_live.serial_baud) == ("", 0)  # SSH・Telnet は持たない
    assert w.api.ai_options(telnet_gen)["code"] == "not_from_device_list"  # 今のまま（機器一覧から接続した機器で使用できます）
    found = w.api.ai_options(serial_gen)
    assert found["ok"] is True and found["serial"]["port"] == "COM7" and found["serial"]["baud"] == 115200
    assert found["serial"]["platform_guess"] == "cisco-ios" and found["serial"]["prompt_name"] == "R1"


def test_a_tab_opened_from_the_device_list_does_not_carry_the_serial_info(world, tmp_path):
    from commandpilot.settings.devices.model import DeviceList, Folder
    from commandpilot.settings.devices.store import save_devices
    from tests.protected_support import make_device

    w = world()
    devices = DeviceList(roots=[Folder("シリアル"), Folder("本番")], devices=[make_device("console", ("本番",), kind="serial", host="COM3", port=9600)])
    save_devices(w.ai.root / "devices.json", devices)
    result = w.api.connect({"device_name": "console", "columns": 80, "rows": 24, "tab": "t3"})
    assert result["ok"] is True, result
    live = w.api._live_of(result["generation"])
    assert live.in_device_list is True and (live.serial_port, live.serial_baud) == ("", 0)


def test_the_start_and_the_preview_take_the_platform_as_the_last_optional_argument():
    for name in ("ai_start", "ai_attach_preview"):
        parameters = inspect.signature(getattr(Api, name)).parameters
        assert list(parameters)[-1] == "platform" and parameters["platform"].default is None


def test_start_without_a_platform_is_refused_and_with_one_it_runs(world):
    w = world(brain=Brain(plans=[sufficient(1, 2)]))
    gen = w.connect_serial()
    refused = w.api.ai_start(gen, "R1 の状態を調べてください")
    assert refused["ok"] is False and refused["code"] == "platform_required"
    assert w.rig.screen.of("ai_started") == []
    started = w.api.ai_start(gen, "R1 の状態を調べてください", None, None, False, True, False, "cisco-ios")
    assert started["ok"] is True, started
    assert wait_for(lambda: len(w.rig.screen.of("ai_finished")) >= 1, 15)
    assert w.rig.screen.of("ai_started")[0]["device"].startswith("R1（シリアル COM3）")


# ---- 「シリアル」フォルダの断り（画面の口。CLI と同じ中核） ----


def test_the_screen_doors_refuse_to_rename_remove_or_move_the_serial_folder(world):
    w = world()
    assert w.api.folder_rename("シリアル", "別")["code"] == "serial_folder_fixed"
    assert w.api.folder_remove("シリアル")["code"] == "serial_folder_fixed"
    assert w.api.folder_move("シリアル", "")["code"] == "serial_folder_fixed"
    tree = [folder["name"] for folder in w.api.device_tree()["folders"]]
    assert "シリアル" in tree
    assert w.api.folder_add("シリアル", "予備")["ok"] is True  # 下にフォルダを作るのはできる
