"""シリアルのポート（REQ-82 件31。gui/bridge.py・gui/device_request.py）：ポートの並びと組・開けないときの案内・「この接続だけ」の差し替え・接続の結果の serial。

ポートの一覧は pyserial の部分を偽物に差し替える（実機を使わない）。機器は偽の端末（FakeDevice）。値はすべて架空。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from commandpilot.gui.device_request import PARAM_DEVICE_NAME, PARAM_SERIAL_OVERRIDE, request_from_device
from commandpilot.gui.form import FormError
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import save_devices
from commandpilot.terminal.errors import Unreachable
from commandpilot.terminal.link import serial_device
from commandpilot.terminal.session import SerialTarget, TelnetTarget
from tests.gui.helpers import Rig
from tests.safety.gate.fake_device import FakeDevice


class _P:
    def __init__(self, device, vid=None, pid=None, serial_number=None, description="n/a"):
        self.device, self.vid, self.pid = device, vid, pid
        self.serial_number, self.description = serial_number, description


BLUETOOTH = _P("/dev/cu.Bluetooth-Incoming-Port")
USB1 = _P("/dev/cu.usbserial-1410", 0x0403, 0x6001, "EXAMPLE01", "USB Serial")
USB2 = _P("/dev/cu.usbmodem14101", 0x2341, 0x0043, None, "USB Modem")


def listing(monkeypatch, ports):
    monkeypatch.setattr(serial_device, "_comports", lambda: list(ports))


def device(name: str, kind: str, host: str, port: int) -> Device:
    return Device(name=name, host=host, kind=kind, port=port, folder=("検証",), username=None, encoding="utf-8", hostname=None)


def write_list(tmp_path: Path, devices: list[Device]) -> Path:
    path = tmp_path / "settings" / "devices.json"
    save_devices(path, DeviceList(roots=[Folder("検証")], devices=devices))
    return path


@pytest.fixture
def rig(tmp_path):
    made: list[Rig] = []

    def make(**options) -> Rig:
        r = Rig(tmp_path, **options)
        made.append(r)
        return r

    yield make
    for r in made:
        r.close()


# ---- ポートの並びと組 ----


def test_device_detail_lists_usb_serial_first_and_the_non_serial_port_last_with_groups(rig, tmp_path, monkeypatch):
    listing(monkeypatch, [BLUETOOTH, USB2, _P("COM1"), USB1])  # pyserial は名前順に近い形で返す
    r = rig(devices_file=write_list(tmp_path, [device("console", "serial", "COM3", 9600)]))
    ports = r.api.device_detail("")["serial_ports"]
    assert [p["device"] for p in ports] == ["/dev/cu.usbmodem14101", "/dev/cu.usbserial-1410", "COM1", "/dev/cu.Bluetooth-Incoming-Port"]
    assert [p["group"] for p in ports] == ["usb", "usb", "other", "not_serial"]
    assert ports[1]["value"] == "usb:0403:6001:EXAMPLE01"  # 機器一覧に書く形は今までどおり


# ---- 開けないときの案内 ----


def failing_opener(reason: str, message: str = "シリアルポートを開けない（SerialException）"):
    def opener(target, **kwargs):  # noqa: ANN001, ANN003, ANN202
        raise Unreachable(reason, message)

    return opener


def serial_params(port: str = "/dev/cu.usbserial-1410", baud: str = "9600", **extra) -> dict:
    return {"kind": "serial", "device": port, "baudrate": baud, "columns": 80, "rows": 24, "tab": "t1", **extra}


@pytest.mark.parametrize("reason", ["connect_failed", "serial_device_not_found", "serial_device_ambiguous", "com_port_busy"])
def test_an_unopened_serial_port_gets_the_other_candidates_and_the_retry_mark(rig, monkeypatch, reason):
    listing(monkeypatch, [BLUETOOTH, USB1, USB2])
    r = rig(opener=failing_opener(reason))
    result = r.api.connect(serial_params())
    assert result["ok"] is False and result["serial_retry"] is True
    message = result["message"]
    assert "ほかの候補のポート：" in message and "/dev/cu.usbmodem14101: USB Modem" in message
    assert "［ポートを変えて再接続…］" in message
    assert message.index("/dev/cu.usbmodem14101") < message.index("Bluetooth-Incoming-Port")  # 並びは USB が先


def test_the_tried_port_is_left_out_of_the_candidates(rig, monkeypatch):
    listing(monkeypatch, [USB1, USB2])
    r = rig(opener=failing_opener("connect_failed"))
    candidates = r.api.connect(serial_params())["message"].split("ほかの候補のポート：", 1)[1]
    assert "usbserial-1410" not in candidates and "usbmodem14101" in candidates


def test_no_other_port_says_so(rig, monkeypatch):
    listing(monkeypatch, [USB1])
    r = rig(opener=failing_opener("connect_failed"))
    result = r.api.connect(serial_params())
    assert "ほかに接続されているシリアルポートは見つかりません" in result["message"] and result["serial_retry"] is True


def test_a_telnet_failure_gets_no_serial_hint(rig, monkeypatch):
    listing(monkeypatch, [USB1, USB2])
    r = rig(opener=failing_opener("connect_failed", "つながりませんでした"))
    result = r.api.connect({"kind": "telnet", "host": "192.0.2.10", "port": "23", "columns": 80, "rows": 24, "tab": "t1"})
    assert result["ok"] is False and "serial_retry" not in result and "ほかの候補" not in result["message"]


def test_other_serial_failures_do_not_get_the_hint(rig, monkeypatch):
    listing(monkeypatch, [USB1, USB2])
    r = rig(opener=failing_opener("permission_denied", "権限がありません"))
    result = r.api.connect(serial_params())
    assert result["ok"] is False and "serial_retry" not in result and "ほかの候補" not in result["message"]


# ---- 接続の結果の serial ----


def fake_opener(opened_targets: list):
    def opener(target, *, attach=None, device_name="", **kwargs):  # noqa: ANN001, ANN003, ANN202
        opened_targets.append(target)
        fake = FakeDevice(prompt="R1# ")
        fake.gate_link.close()
        fake.session._serial_port = "/dev/cu.usbserial-1410" if isinstance(target, SerialTarget) else None
        if attach is not None:
            attach(fake.session)
        kind = "serial" if isinstance(target, SerialTarget) else "telnet"
        return SimpleNamespace(session=fake.session, screen=fake.screen, log=fake.log, device=fake,
                               info=SimpleNamespace(kind=kind, device_name=device_name or "", host="x"),
                               raw_log_path=Path("/tmp/log.raw.log"), events_log_path=None, login_watch=None, close=lambda: None)

    return opener


def test_the_result_of_a_serial_connection_has_the_serial_part_and_a_telnet_one_does_not(rig):
    targets: list = []
    r = rig(opener=fake_opener(targets))
    serial = r.api.connect(serial_params("usb:0403:6001:EXAMPLE01", "115200"))
    assert serial["ok"] is True and serial["kind"] == "serial"
    assert serial["serial"] == {"device": "usb:0403:6001:EXAMPLE01", "port": "/dev/cu.usbserial-1410", "baudrate": 115200}
    telnet = r.api.connect({"kind": "telnet", "host": "192.0.2.10", "port": "23", "columns": 80, "rows": 24, "tab": "t2"})
    assert telnet["ok"] is True and "serial" not in telnet


# ---- 「この接続だけ」の差し替え（serial_override） ----


def test_the_override_changes_only_the_port_and_the_baud_of_a_serial_device(tmp_path):
    path = write_list(tmp_path, [device("console", "serial", "COM3", 9600)])
    plain = request_from_device({PARAM_DEVICE_NAME: "console"}, path)
    assert plain.target == SerialTarget(device="COM3", baudrate=9600)
    changed = request_from_device({PARAM_DEVICE_NAME: "console", PARAM_SERIAL_OVERRIDE: {"device": "port:COM9", "baudrate": 115200}}, path)
    assert changed.target == SerialTarget(device="port:COM9", baudrate=115200)
    assert (changed.name, changed.device_name, changed.in_device_list) == (plain.name, plain.device_name, plain.in_device_list)  # 名前・記録・承認はその機器のまま
    assert (changed.marks, changed.must_approve_off) == (plain.marks, plain.must_approve_off)
    as_text = request_from_device({PARAM_DEVICE_NAME: "console", PARAM_SERIAL_OVERRIDE: {"device": "COM4", "baudrate": "19200"}}, path)
    assert as_text.target == SerialTarget(device="COM4", baudrate=19200)


def test_the_override_is_refused_for_a_device_that_is_not_serial(tmp_path):
    path = write_list(tmp_path, [device("sw", "telnet", "192.0.2.10", 23)])
    with pytest.raises(FormError, match="シリアルの機器ではないため、ポートを変更できません"):
        request_from_device({PARAM_DEVICE_NAME: "sw", PARAM_SERIAL_OVERRIDE: {"device": "COM3", "baudrate": 9600}}, path)


@pytest.mark.parametrize("override", [{"device": "", "baudrate": 9600}, {"device": "COM3", "baudrate": 0}, {"device": "COM3", "baudrate": "fast"},
                                      {"device": "a b", "baudrate": 9600}, "COM3", None])
def test_a_wrong_override_is_refused_with_the_same_checks_as_the_device_list(tmp_path, override):
    path = write_list(tmp_path, [device("console", "serial", "COM3", 9600)])
    with pytest.raises(FormError):
        request_from_device({PARAM_DEVICE_NAME: "console", PARAM_SERIAL_OVERRIDE: override}, path)


def test_connect_with_the_override_opens_the_chosen_port_and_a_non_serial_device_is_invalid_input(rig, tmp_path):
    path = write_list(tmp_path, [device("console", "serial", "COM3", 9600), device("sw", "telnet", "192.0.2.10", 23)])
    targets: list = []
    r = rig(opener=fake_opener(targets), devices_file=path)
    ok = r.api.connect({PARAM_DEVICE_NAME: "console", PARAM_SERIAL_OVERRIDE: {"device": "COM9", "baudrate": 57600}, "columns": 80, "rows": 24, "tab": "t1"})
    assert ok["ok"] is True and targets[-1] == SerialTarget(device="COM9", baudrate=57600)
    assert ok["serial"]["device"] == "COM9" and ok["serial"]["baudrate"] == 57600
    refused = r.api.connect({PARAM_DEVICE_NAME: "sw", PARAM_SERIAL_OVERRIDE: {"device": "COM9", "baudrate": 9600}, "columns": 80, "rows": 24, "tab": "t2"})
    assert refused["ok"] is False and refused["code"] == "invalid_input" and "ポートを変更できません" in refused["message"]
    assert not any(isinstance(t, TelnetTarget) for t in targets)  # 断ったので、つないでいない


def test_the_device_list_is_not_changed_by_the_override(rig, tmp_path):
    path = write_list(tmp_path, [device("console", "serial", "COM3", 9600)])
    before = path.read_text("utf-8")
    r = rig(opener=fake_opener([]), devices_file=path)
    r.api.connect({PARAM_DEVICE_NAME: "console", PARAM_SERIAL_OVERRIDE: {"device": "COM9", "baudrate": 57600}, "columns": 80, "rows": 24, "tab": "t1"})
    assert path.read_text("utf-8") == before
