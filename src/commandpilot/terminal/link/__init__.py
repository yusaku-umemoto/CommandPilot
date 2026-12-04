"""SSH・Telnet・シリアルの接続の部品（ConvoyPilot の `core/drivers/link/` から写した。vendor.toml）。

paramiko・pyserial を読み込むのは、このフォルダーだけ（ADR-0004 決定2。依存の向きのテストが見張る）。
接続の管理（`LinkConnection`）とセッションは写していない（ADR-0003 決定3）。
"""

from commandpilot.terminal.link import hostkey
from commandpilot.terminal.link.channel import LinkChannel
from commandpilot.terminal.link.errors import LinkClosed, classify_serial_open_error, map_establish_error
from commandpilot.terminal.link.hostkey import (
    BANNER_TIMEOUT,
    CONNECT_TIMEOUT,
    LEGACY_KEX,
    LEGACY_KEY,
    KexCapturingTransport,
    LegacyKexTransport,
    fetch_ssh_host_key,
    host_key_info_from_pkey,
    pkey_from_host_key_info,
)
from commandpilot.terminal.link.serial_device import (
    SerialPortInfo,
    SerialPortListError,
    list_serial_ports,
    resolve_serial_device,
    usb_device_present,
)
from commandpilot.terminal.link.serial_link import SerialLink, SerialSettings
from commandpilot.terminal.link.ssh import SshHop, SshLink, transport_class
from commandpilot.terminal.link.ssh_auth import (
    METHOD_KEYBOARD_INTERACTIVE,
    METHOD_PASSWORD,
    METHOD_PUBLICKEY,
    AuthFailed,
    Question,
    SshAuth,
)
from commandpilot.terminal.link.telnet import TelnetLink, TelnetNegotiation

__all__ = [
    "BANNER_TIMEOUT",
    "CONNECT_TIMEOUT",
    "LEGACY_KEX",
    "LEGACY_KEY",
    "METHOD_KEYBOARD_INTERACTIVE",
    "METHOD_PASSWORD",
    "METHOD_PUBLICKEY",
    "AuthFailed",
    "KexCapturingTransport",
    "LegacyKexTransport",
    "LinkChannel",
    "LinkClosed",
    "Question",
    "SerialLink",
    "SerialPortInfo",
    "SerialPortListError",
    "SerialSettings",
    "SshAuth",
    "SshHop",
    "SshLink",
    "TelnetLink",
    "TelnetNegotiation",
    "classify_serial_open_error",
    "fetch_ssh_host_key",
    "host_key_info_from_pkey",
    "hostkey",
    "list_serial_ports",
    "map_establish_error",
    "pkey_from_host_key_info",
    "resolve_serial_device",
    "transport_class",
    "usb_device_present",
]
