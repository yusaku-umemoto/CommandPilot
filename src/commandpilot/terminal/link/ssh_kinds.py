"""paramiko の例外を、種類の名前で言い当てる（REQ-67。CommandPilot が書いた。写し元に無い）。

paramiko を import してよいのは terminal/link/ だけ（ADR-0004 決定2）なので、接続の失敗の見分け（`terminal/reach.py`）と
つなげなかった理由の文（`terminal/connect_text.py`）が paramiko の例外の型を見るための口を、ここに置く。
1つの例外だけを見る（鎖をたどるのは呼ぶ側）。
"""

from __future__ import annotations

from typing import Final

import paramiko
from paramiko.ssh_exception import BadHostKeyException, ChannelException, IncompatiblePeer, NoValidConnectionsError

HOST_KEY_CHANGED: Final = "host_key_changed"
HOST_KEY_UNKNOWN: Final = "host_key_unknown"
AUTH: Final = "auth"
KEX: Final = "kex"
BANNER: Final = "banner"
FORWARD_PROHIBITED: Final = "forward_prohibited"  # 踏み台が転送を断った（administratively prohibited）
FORWARD_CONNECT_FAILED: Final = "forward_connect_failed"  # 踏み台からの転送が Connect failed で返った
CHANNEL_TIMEOUT: Final = "channel_timeout"  # 踏み台の転送が時間内に開かない（Timeout opening channel）

# ssh の転送（direct-tcpip）の失敗の番号（RFC 4254 の 5.1）
_ADMINISTRATIVELY_PROHIBITED: Final = 1
_CONNECT_FAILED: Final = 2


def ssh_kind(exc: BaseException) -> str | None:
    """この1つの例外が、上の種類のどれに当たるか。当たらなければ None。"""
    if isinstance(exc, BadHostKeyException):
        return HOST_KEY_CHANGED
    if isinstance(exc, paramiko.AuthenticationException):
        return AUTH
    if isinstance(exc, IncompatiblePeer):
        return KEX
    if isinstance(exc, ChannelException):
        if exc.code == _ADMINISTRATIVELY_PROHIBITED:
            return FORWARD_PROHIBITED
        if exc.code == _CONNECT_FAILED:
            return FORWARD_CONNECT_FAILED
        return None
    if isinstance(exc, paramiko.SSHException):
        text = str(exc)
        if "not found in known_hosts" in text:
            return HOST_KEY_UNKNOWN
        if "Error reading SSH protocol banner" in text:
            return BANNER
        if "Timeout opening channel" in text:
            return CHANNEL_TIMEOUT
    return None


def no_valid_connection_errors(exc: BaseException) -> tuple[BaseException, ...] | None:
    """paramiko の `NoValidConnectionsError`（アドレスごとの失敗を持つ）なら、その失敗の並び。違えば None。"""
    if isinstance(exc, NoValidConnectionsError):
        return tuple(exc.errors.values())
    return None
