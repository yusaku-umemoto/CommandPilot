"""送信ゲートのテストの共通の部品（REQ-42）：偽の端末と、ゲート一式を作る道具。"""

from __future__ import annotations

import pytest

from tests.safety.gate.fake_device import FakeDevice
from tests.safety.gate.run_support import make_run_gate


@pytest.fixture
def make_device_world(tmp_path):
    """``make(**options)`` で偽の端末とゲート一式（``World``）を作る。終わると全部閉じる。"""
    devices: list[FakeDevice] = []

    def make(*, prompt: str = "core-sw01# ", kind: str = "telnet", with_log: bool = True, **options):
        device = FakeDevice(prompt=prompt, kind=kind, with_log=with_log)
        devices.append(device)
        return make_run_gate(device, tmp_path, **options)

    yield make
    for device in devices:
        device.close()
