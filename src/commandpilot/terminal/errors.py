"""端末（接続）の例外（ConvoyPilot の `core/engine/errors.py` から、接続に要るものだけを写した。vendor.toml）。

すべて `TerminalError` の子。メッセージと属性に秘密の値を入れない。
写さなかったもの：送信・ロック・秘密の値の例外（`UnplannedSend`・`SecretValueInvalid`・`LockLost`）。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

# `usb:` の serial_device を直せないときの理由
SERIAL_DEVICE_REASONS: Final = ("serial_device_not_found", "serial_device_ambiguous")
UNREACHABLE_REASONS: Final = frozenset({"connect_failed", "com_port_busy", *SERIAL_DEVICE_REASONS})


class TerminalError(Exception):
    pass


class Unreachable(TerminalError):
    """TCP 接続・シリアルポートを開けない。`offered_kex` は SSH の鍵交換が合わないときに機器が出した方式。

    `serial_device_not_found`・`serial_device_ambiguous` は、機器一覧の `usb:` の serial_device に当たる変換器が
    ない・2つ以上あるとき。
    """

    def __init__(self, reason: str, message: str = "", *, offered_kex: Iterable[str] = ()) -> None:
        if reason not in UNREACHABLE_REASONS:
            raise ValueError(f"Unreachable の reason が列挙の外です: {reason!r}")
        super().__init__(message or reason)
        self.reason = reason
        self.message = message
        self.offered_kex: tuple[str, ...] = tuple(offered_kex)


# LoginFailed.kind の値。auth：認証で断られた・資格情報を読めない。timeout：ログインの時間の上限を超えた。
# disconnected：ログインの途中で切れた
LOGIN_FAILED_KINDS = ("auth", "timeout", "disconnected")


class LoginFailed(TerminalError):
    def __init__(self, message: str = "", *, kind: str = "auth") -> None:
        if kind not in LOGIN_FAILED_KINDS:
            raise ValueError(f"LoginFailed の kind が列挙の外: {kind!r}")
        super().__init__(message)
        self.message = message
        self.kind = kind


class HostKeyMismatch(TerminalError):
    def __init__(self, message: str = "", *, expected_fingerprint: str | None = None,
                 actual_fingerprint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.expected_fingerprint = expected_fingerprint
        self.actual_fingerprint = actual_fingerprint


class ChannelClosed(TerminalError):
    def __init__(self, message: str = "") -> None:
        super().__init__(message)
        self.message = message


class NotSupported(TerminalError):
    def __init__(self, message: str = "") -> None:
        super().__init__(message)
        self.message = message
