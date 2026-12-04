"""機器一覧の `serial_device`（`port:`・`usb:`）を、開く直前に OS のポート名に直す（ADR-0040 決定5、ADR-0017 決定2）。

接続層が開くたびに呼ぶ（覚えておかない）。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Final

from commandpilot.terminal.errors import Unreachable

PORT_PREFIX: Final = "port:"
USB_PREFIX: Final = "usb:"

NOT_FOUND_MESSAGE: Final = "{value} の USB シリアルの変換器が見つかりません。今つながっている変換器: {found}"
NONE_CONNECTED: Final = "（ありません）"
AMBIGUOUS_MESSAGE: Final = (
    "{value} に当たる USB シリアルの変換器が {count} 個あります（{devices}）。推測では選びません。"
    "機器一覧の serial_device を port:<ポート名> にしてください"
)
PORT_URL_MESSAGE: Final = (
    "serial_device の port: には OS のポートの名前（COM3、/dev/cu.usbserial-… など）を書きます。URL は使えません"
)
NO_SERIAL_NUMBER_GUIDE: Final = "（シリアル番号がないため usb: では指せません。port: を使ってください）"


# usb:<VID 4桁の16進>:<PID 4桁の16進>:<シリアル番号>。シリアル番号は1文字以上で、ASCII の英数字と「.」「_」「-」だけ
# （決定者の回答）。ConvoyPilot の台帳の部品 `normalize_serial_device` は写しに無いので、同じ働きをここに小さく書いた
_USB_SPEC: Final = re.compile(r"usb:([0-9A-Fa-f]{4}):([0-9A-Fa-f]{4}):([A-Za-z0-9._-]+)")


def normalize_serial_device(value: str) -> str | None:
    """`usb:` 指定の形を確かめて揃える（VID・PID は小文字に、シリアル番号はそのまま）。形が違えば `None`。

    文字列の全体に当てる（末尾に改行があっても通さない）。`usb:` でない値は `None`。
    """
    match = _USB_SPEC.fullmatch(value)
    if match is None:
        return None
    vid, pid, number = match.groups()
    return f"{USB_PREFIX}{vid.lower()}:{pid.lower()}:{number}"


def _comports() -> list[Any]:
    """今つながっているシリアルのポートの一覧（pyserial）。テストはこの関数を差し替える。"""
    from serial.tools.list_ports import comports

    return list(comports())


def _ascii_lower(text: str) -> str:
    """A〜Z だけを小文字にする（`str.lower()` は ASCII の外の文字も変えるため）。"""
    return "".join(chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in text)


def resolve_serial_device(value: str) -> str:
    """開く名前を返す。直せなければ `Unreachable` を投げる。

    - `port:<名前>`：接頭辞を除いた名前。名前に `://` があれば断る（pyserial が URL の口として扱うため）。
    - `usb:<VID>:<PID>:<シリアル番号>`：今つながっている変換器から、VID・PID が等しく、シリアル番号が
      大文字・小文字を区別せずに等しいポートを引く。シリアル番号のないポートには当てない。
    - どちらでもない値：そのまま返す（台帳の検査がこれを止める。テストは `socket://` で開く）。
    """
    if value.startswith(PORT_PREFIX):
        name = value[len(PORT_PREFIX):]
        if "://" in name:
            raise Unreachable("connect_failed", PORT_URL_MESSAGE)
        return name
    if value.startswith(USB_PREFIX):
        return _resolve_usb(value)
    return value


def _resolve_usb(value: str) -> str:
    normalized = normalize_serial_device(value)
    if normalized is None:
        raise Unreachable("connect_failed", f"serial_device の形が違います: {value}")
    vid_text, pid_text, number = normalized[len(USB_PREFIX):].split(":")
    vid, pid = int(vid_text, 16), int(pid_text, 16)
    try:
        ports = _comports()
    except (OSError, ImportError) as exc:
        raise Unreachable("connect_failed", f"USB シリアルの一覧を読めません（{type(exc).__name__}）") from exc
    wanted = _ascii_lower(number)
    matched = [
        port for port in ports
        if port.vid == vid and port.pid == pid and port.serial_number is not None
        and _ascii_lower(port.serial_number) == wanted
    ]
    if len(matched) == 1:
        return matched[0].device
    if not matched:
        raise Unreachable("serial_device_not_found", not_found_message(value, ports))
    raise Unreachable("serial_device_ambiguous", ambiguous_message(value, matched))


def _by_device(ports: Iterable[Any]) -> list[Any]:
    return sorted(ports, key=lambda port: str(port.device))


def _listed_item(port: Any) -> str:
    serial_number = port.serial_number
    if serial_number is not None:
        spec = f"{USB_PREFIX}{port.vid:04x}:{port.pid:04x}:{serial_number}"
        if normalize_serial_device(spec) is not None:
            return f"{spec}（{port.device}）"
    return f"{PORT_PREFIX}{port.device}{NO_SERIAL_NUMBER_GUIDE}"


def not_found_message(value: str, ports: Iterable[Any]) -> str:
    """当たらないときの文。今つながっている USB の変換器（`vid`・`pid` があるもの）を `device` の順に添える。"""
    usb_ports = [port for port in ports if port.vid is not None and port.pid is not None]
    items = [_listed_item(port) for port in _by_device(usb_ports)]
    return NOT_FOUND_MESSAGE.format(value=value, found="、".join(items) if items else NONE_CONNECTED)


def ambiguous_message(value: str, matched: Iterable[Any]) -> str:
    """2つ以上当たったときの文。当たったポートの `device` を `device` の順に添える。"""
    ordered = _by_device(matched)
    return AMBIGUOUS_MESSAGE.format(value=value, count=len(ordered),
                                    devices="、".join(str(port.device) for port in ordered))


# ---- REQ-18 の足し（写し元に無い。ConvoyPilot へ返す候補。vendor.toml の serial_device.py の項） ----

NOT_USB_GUIDE: Final = "（USB の変換器ではないため usb: では指せません）"


class SerialPortListError(Exception):
    """今つながっているポートの一覧を読めなかった。"""


@dataclass(frozen=True)
class SerialPortInfo:
    """今つながっているシリアルのポート1つ。`spec` は機器一覧のホストに書ける指定、`guide` は案内の文（写し元の文と同じ形）。"""

    device: str
    description: str
    vid: int | None
    pid: int | None
    serial_number: str | None
    spec: str
    guide: str


def _read_ports() -> list[Any]:
    try:
        return _comports()
    except Exception as exc:  # pyserial の一覧の処理は OSError 以外（UnicodeDecodeError・ValueError など）も出しうる
        raise SerialPortListError(f"USB シリアルの一覧を読めません（{type(exc).__name__}）") from exc


def _port_info(port: Any) -> SerialPortInfo:
    device = str(port.device)
    vid, pid = port.vid, port.pid
    if vid is not None and pid is not None:
        guide = _listed_item(port)
        usable = port.serial_number is not None and guide.startswith(USB_PREFIX)
        spec = guide.split("（", 1)[0] if usable else f"{PORT_PREFIX}{device}"
    else:
        spec = f"{PORT_PREFIX}{device}"
        guide = f"{spec}{NOT_USB_GUIDE}"
    return SerialPortInfo(device=device, description=str(port.description or ""), vid=vid, pid=pid,
                          serial_number=port.serial_number, spec=spec, guide=guide)


def list_serial_ports() -> list[SerialPortInfo]:
    """今つながっているシリアルのポートを `device` の順に返す。ポートは開かず、何も送らない。読めなければ `SerialPortListError`。"""
    return [_port_info(port) for port in _by_device(_read_ports())]


def usb_device_present(value: str) -> bool | None:
    """`usb:` の指定が、今つながっているポートのどれかに当たるか。当たれば真、当たらなければ偽、
    指定の形が違う・一覧を読めなければ `None`（分からない）。"""
    normalized = normalize_serial_device(value)
    if normalized is None:
        return None
    vid_text, pid_text, number = normalized[len(USB_PREFIX):].split(":")
    try:
        ports = _read_ports()
    except SerialPortListError:
        return None
    vid, pid, wanted = int(vid_text, 16), int(pid_text, 16), _ascii_lower(number)
    return any(
        port.vid == vid and port.pid == pid and port.serial_number is not None
        and _ascii_lower(port.serial_number) == wanted
        for port in ports
    )
