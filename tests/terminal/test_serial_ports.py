"""シリアルのポートの並べ方（REQ-82 件31。terminal/serial_ports.py）：USB シリアル → それ以外 → シリアルではない口。同じ組の中の順は保つ。"""

from __future__ import annotations

import pytest

from commandpilot.terminal import serial_ports
from commandpilot.terminal.link import serial_device
from commandpilot.terminal.serial_ports import GROUP_NOT_SERIAL, GROUP_OTHER, GROUP_USB, order_ports, port_group


class _P:
    def __init__(self, device, vid=None, pid=None, serial_number=None, description="n/a"):
        self.device, self.vid, self.pid = device, vid, pid
        self.serial_number, self.description = serial_number, description


@pytest.mark.parametrize("device", [
    "/dev/cu.usbserial-1410", "/dev/cu.usbmodem14101", "/dev/cu.SLAB_USBtoUART", "/dev/cu.wchusbserial1420",
    "/dev/ttyUSB0", "/dev/ttyACM0", "/dev/cu.USBSERIAL-X",  # 大文字・小文字は見ない
])
def test_a_port_with_a_usb_serial_name_is_usb(device):
    assert port_group(_P(device)) == GROUP_USB


def test_a_port_with_vid_and_pid_is_usb_even_with_a_plain_name():
    assert port_group(_P("COM5", 0x0403, 0x6001)) == GROUP_USB


@pytest.mark.parametrize("device", ["/dev/cu.Bluetooth-Incoming-Port", "/dev/cu.debug-console", "/dev/cu.wlan-debug", "/dev/tty.BLUETOOTH-x"])
def test_a_port_that_is_not_a_serial_device_is_not_serial(device):
    assert port_group(_P(device)) == GROUP_NOT_SERIAL


@pytest.mark.parametrize("device", ["COM1", "/dev/ttyS0", "/dev/cu.something"])
def test_any_other_port_is_other(device):
    assert port_group(_P(device)) == GROUP_OTHER


def test_the_order_is_usb_then_other_then_not_serial_and_keeps_the_order_inside_a_group():
    ports = [_P("/dev/cu.Bluetooth-Incoming-Port"), _P("COM1"), _P("/dev/cu.usbserial-2"), _P("/dev/cu.debug-console"),
             _P("COM2"), _P("/dev/cu.usbmodem-1"), _P("COM7", 0x0403, 0x6001)]
    assert [p.device for p in order_ports(ports)] == [
        "/dev/cu.usbserial-2", "/dev/cu.usbmodem-1", "COM7",  # usb（渡された順）
        "COM1", "COM2",  # other
        "/dev/cu.Bluetooth-Incoming-Port", "/dev/cu.debug-console"]  # not_serial
    assert [p.device for p in ports][0] == "/dev/cu.Bluetooth-Incoming-Port"  # 渡した一覧は変えない


def test_the_cli_listing_keeps_its_plain_device_order(monkeypatch):
    """CLI の ``serial ports`` が使う一覧（link/serial_device.py）は、ポート名の順のまま（画面だけが並べ替える）。"""
    ports = [_P("/dev/cu.usbserial-2"), _P("/dev/cu.Bluetooth-Incoming-Port"), _P("COM1")]
    monkeypatch.setattr(serial_device, "_comports", lambda: list(ports))
    assert [p.device for p in serial_device.list_serial_ports()] == sorted(p.device for p in ports)
    assert serial_ports.GROUP_USB == "usb"
