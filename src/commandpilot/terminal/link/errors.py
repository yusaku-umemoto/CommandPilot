"""接続層の例外と、paramiko・pyserial・ソケットの例外を行送信エンジンの例外に写す決まり（ADR-0003 決定2・
ADR-0022 決定1・ADR-0058）。

メッセージには paramiko の文をそのまま入れない（`IncompatiblePeer` の文と方式の名前だけは入れる）。
秘密の値は入れない（ADR-0013 決定7）。paramiko は中で例外を包むこともあるので、例外の鎖（`__cause__`・
`__context__`）をたどって読む。
"""

from __future__ import annotations

import errno
import sys
from collections.abc import Iterator

import paramiko
from paramiko.ssh_exception import BadHostKeyException, IncompatiblePeer

from commandpilot.terminal.hostkeys import sha256_fingerprint
from commandpilot.terminal.errors import TerminalError, HostKeyMismatch, LoginFailed, Unreachable

_BUSY_ERRNOS = frozenset({errno.EBUSY, errno.EAGAIN, errno.EWOULDBLOCK})
_NOT_IN_KNOWN_HOSTS = "not found in known_hosts"


class LinkClosed(Exception):
    """リンク（SSH・Telnet・シリアルの生の接続）が切れた。チャネルが `ChannelClosed` に写す。"""


def exception_chain(exc: BaseException) -> Iterator[BaseException]:
    """`exc` と、その `__cause__`・`__context__` をたどった例外。輪になっていても止まる。"""
    seen: set[int] = set()
    work = [exc]
    while work:
        current = work.pop(0)
        if id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        for linked in (current.__cause__, current.__context__):
            if linked is not None:
                work.append(linked)


def map_establish_error(exc: BaseException, *, offered_kex: tuple[str, ...]) -> TerminalError:
    """接続とログインの例外を写す（上から順に最初に当たったもの）。"""
    if isinstance(exc, paramiko.AuthenticationException):
        return LoginFailed("認証に失敗した")
    chain = list(exception_chain(exc))
    for linked in chain:
        if isinstance(linked, BadHostKeyException):
            return HostKeyMismatch(
                "SSH のホスト鍵が記録と違う",
                expected_fingerprint=sha256_fingerprint(linked.expected_key.asbytes()),
                actual_fingerprint=sha256_fingerprint(linked.key.asbytes()),
            )
    for linked in chain:
        if isinstance(linked, paramiko.SSHException) and _NOT_IN_KNOWN_HOSTS in str(linked):
            return HostKeyMismatch("SSH のホスト鍵が記録にない")
    peers = [linked for linked in chain if isinstance(linked, IncompatiblePeer)]
    for peer in peers:
        if "kex" in str(peer):
            offered = tuple(offered_kex)
            return Unreachable(
                "connect_failed",
                f"SSH の鍵交換の方式が合わない（機器が出した方式：{', '.join(offered)}）",
                offered_kex=offered,
            )
    for peer in peers:
        # 鍵の型だけが合わない（古い機器が ssh-rsa しか出さないなど）ときも、理由と次の手の文のために方式を渡す
        if "host key" in str(peer):
            return Unreachable("connect_failed", f"SSH の方式が合わない（{peer}）", offered_kex=tuple(offered_kex))
    if peers:
        return Unreachable("connect_failed", f"SSH の方式が合わない（{peers[0]}）")
    return Unreachable("connect_failed", f"接続できない（{type(exc).__name__}）")


def classify_serial_open_error(exc: BaseException, *, platform: str = sys.platform) -> str:
    """シリアルのポートを開けなかった理由（`com_port_busy`／`connect_failed`。ADR-0003 決定2・7.15節）。"""
    if getattr(exc, "errno", None) in _BUSY_ERRNOS:
        return "com_port_busy"
    text = str(exc)
    if platform == "win32" and ("PermissionError(13" in text or "Access is denied" in text):
        return "com_port_busy"
    return "connect_failed"
