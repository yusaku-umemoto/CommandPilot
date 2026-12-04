"""機器一覧の `serial_device` を開く直前に OS のポート名に直す部品（REQ-63・ADR-0040 決定5・ADR-0017 決定2）。

一覧は `serial_device._comports` を差し替える（本物の `comports()` は呼ばない）。値はすべて架空。
"""

import pytest
from serial.tools.list_ports_common import ListPortInfo

from commandpilot.terminal.link import serial_device
from commandpilot.terminal.link.serial_device import PORT_URL_MESSAGE, resolve_serial_device
from commandpilot.terminal.errors import Unreachable

USB_SERIAL = "usb:0403:6001:EXAMPLE01"


def port(device, *, vid=None, pid=None, serial_number=None):
    info = ListPortInfo(device, skip_link_detection=True)
    info.vid, info.pid, info.serial_number = vid, pid, serial_number
    return info


def ftdi(device, serial_number):
    return port(device, vid=0x0403, pid=0x6001, serial_number=serial_number)


BLUETOOTH = port("/dev/cu.Bluetooth-Incoming-Port")
NO_SERIAL = port("/dev/cu.usbserial-110", vid=0x0403, pid=0x6001)


@pytest.fixture
def no_listing(monkeypatch):
    def must_not_list():
        raise AssertionError("一覧を引かない")

    monkeypatch.setattr(serial_device, "_comports", must_not_list)


@pytest.fixture
def listing(monkeypatch):
    def use(ports):
        monkeypatch.setattr(serial_device, "_comports", lambda: list(ports))

    return use


def reason_and_message(value):
    with pytest.raises(Unreachable) as caught:
        resolve_serial_device(value)
    return caught.value.reason, caught.value.message


# ---- port:


@pytest.mark.parametrize(("value", "expected"), [
    ("port:/dev/cu.usbserial-EXAMPLE01", "/dev/cu.usbserial-EXAMPLE01"),
    ("port:COM3", "COM3"),
])
def test_port_strips_prefix(no_listing, value, expected):
    assert resolve_serial_device(value) == expected


@pytest.mark.parametrize("value", ["port:socket://127.0.0.1:1", "port:rfc2217://192.0.2.1:7000"])
def test_port_url_is_rejected(no_listing, value):
    assert reason_and_message(value) == ("connect_failed", PORT_URL_MESSAGE)


# ---- 接頭辞のない値（台帳の検査がこれを止める。テストの socket:// のため）


@pytest.mark.parametrize("value", ["socket://127.0.0.1:1", "/dev/cu.TEST-none-0", "COM9"])
def test_value_without_prefix_is_kept(no_listing, value):
    assert resolve_serial_device(value) == value


# ---- usb:


def test_usb_picks_the_single_match(listing):
    listing([
        BLUETOOTH,
        NO_SERIAL,
        port("/dev/cu.usbserial-OTHERVID", vid=0x067B, pid=0x6001, serial_number="EXAMPLE01"),
        port("/dev/cu.usbserial-OTHERPID", vid=0x0403, pid=0x6015, serial_number="EXAMPLE01"),
        ftdi("/dev/cu.usbserial-EXAMPLE02", "EXAMPLE02"),
        ftdi("/dev/cu.usbserial-EXAMPLE01", "EXAMPLE01"),
    ])
    assert resolve_serial_device(USB_SERIAL) == "/dev/cu.usbserial-EXAMPLE01"


def test_usb_serial_number_ignores_case(listing):
    listing([ftdi("/dev/cu.usbserial-EXAMPLE01", "EXAMPLE01")])
    assert resolve_serial_device("usb:0403:6001:example01") == "/dev/cu.usbserial-EXAMPLE01"


def test_usb_vid_pid_compare_as_numbers(listing):
    listing([port("/dev/cu.usbserial-EXAMPLE01", vid=0x0A0B, pid=0xFF0C, serial_number="EXAMPLE01")])
    assert resolve_serial_device("usb:0A0B:FF0C:EXAMPLE01") == "/dev/cu.usbserial-EXAMPLE01"


def test_usb_not_found_lists_connected_converters(listing):
    listing([ftdi("/dev/cu.usbserial-EXAMPLE02", "EXAMPLE02"), BLUETOOTH, NO_SERIAL])
    assert reason_and_message(USB_SERIAL) == (
        "serial_device_not_found",
        "usb:0403:6001:EXAMPLE01 の USB シリアルの変換器が見つかりません。今つながっている変換器: "
        "port:/dev/cu.usbserial-110（シリアル番号がないため usb: では指せません。port: を使ってください）、"
        "usb:0403:6001:EXAMPLE02（/dev/cu.usbserial-EXAMPLE02）",
    )


def test_usb_not_found_with_nothing_connected(listing):
    listing([])
    reason, message = reason_and_message(USB_SERIAL)
    assert reason == "serial_device_not_found"
    assert message.endswith("今つながっている変換器: （ありません）")


def test_usb_not_found_lists_unusable_serial_number_as_port(listing):
    """一覧のシリアル番号が usb: の形に書けない文字を含めば、port: の形で案内する。"""
    listing([ftdi("/dev/cu.usbserial-X", "BAD NUMBER")])
    _, message = reason_and_message(USB_SERIAL)
    assert message.endswith(
        "port:/dev/cu.usbserial-X（シリアル番号がないため usb: では指せません。port: を使ってください）")


def test_usb_ambiguous_does_not_guess(listing):
    listing([ftdi("/dev/cu.usbserial-EXAMPLE01B", "EXAMPLE01"), ftdi("/dev/cu.usbserial-EXAMPLE01A", "EXAMPLE01")])
    reason, message = reason_and_message(USB_SERIAL)
    assert reason == "serial_device_ambiguous"
    assert message == (
        "usb:0403:6001:EXAMPLE01 に当たる USB シリアルの変換器が 2 個あります"
        "（/dev/cu.usbserial-EXAMPLE01A、/dev/cu.usbserial-EXAMPLE01B）。推測では選びません。"
        "機器一覧の serial_device を port:<ポート名> にしてください"
    )
    assert "port:<ポート名>" in message


def test_usb_malformed_value_does_not_list(no_listing):
    assert reason_and_message("usb:0403:6001") == (
        "connect_failed", "serial_device の形が違います: usb:0403:6001")


@pytest.mark.parametrize("error", [OSError, ImportError])
def test_usb_listing_failure(monkeypatch, error):
    def failing():
        raise error("テストの指定で読めない")

    monkeypatch.setattr(serial_device, "_comports", failing)
    assert reason_and_message(USB_SERIAL) == (
        "connect_failed", f"USB シリアルの一覧を読めません（{error.__name__}）")
