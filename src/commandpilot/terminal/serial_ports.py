"""シリアルのポートの並べ方（REQ-82 件31）。画面の選択欄（接続欄・機器の追加と編集・ポートを変えて再接続）が使う、1か所の決まり。

ポートを3つの組に分け、USB シリアル → それ以外 → シリアルではない口 の順に並べる。同じ組の中は、渡された順（ふつうはポート名の順）のまま。

- ``usb``：VID・PID がある、または名前に usbserial・usbmodem・SLAB_USBtoUART・wchusbserial・ttyUSB・ttyACM が入る（大文字・小文字は見ない）
- ``not_serial``：名前に Bluetooth・debug-console・wlan-debug が入る（Mac が見せる、シリアル機器ではない口）
- ``other``：それ以外（COM1 など）

写したファイル（link/serial_device.py）と、CLI の ``serial ports`` の並び（ポート名の順）は変えない。ここは画面のためだけの並べ替え。
"""

from __future__ import annotations

from typing import Final, Protocol, TypeVar

GROUP_USB: Final = "usb"
GROUP_OTHER: Final = "other"
GROUP_NOT_SERIAL: Final = "not_serial"

USB_NAME_MARKS: Final = ("usbserial", "usbmodem", "slab_usbtouart", "wchusbserial", "ttyusb", "ttyacm")
NOT_SERIAL_NAME_MARKS: Final = ("bluetooth", "debug-console", "wlan-debug")

_ORDER: Final = {GROUP_USB: 0, GROUP_OTHER: 1, GROUP_NOT_SERIAL: 2}


class _Port(Protocol):
    @property
    def device(self) -> str: ...
    @property
    def vid(self) -> int | None: ...
    @property
    def pid(self) -> int | None: ...


PortT = TypeVar("PortT", bound=_Port)


def port_group(port: _Port) -> str:
    """ポート1つの組（``usb``・``other``・``not_serial``）。名前の印より VID・PID を先に見る。"""
    name = str(port.device).lower()
    if port.vid is not None and port.pid is not None:
        return GROUP_USB
    if any(mark in name for mark in USB_NAME_MARKS):
        return GROUP_USB
    if any(mark in name for mark in NOT_SERIAL_NAME_MARKS):
        return GROUP_NOT_SERIAL
    return GROUP_OTHER


def order_ports(ports: list[PortT]) -> list[PortT]:
    """USB シリアル → それ以外 → シリアルではない口の順に並べる。同じ組の中の順は保つ（安定な並べ替え）。"""
    return sorted(ports, key=lambda port: _ORDER[port_group(port)])
