"""SSH のリンク（ADR-0058 決定2）。paramiko を直接使う。

開くときの値は、REQ-55 より前に使っていた接続のライブラリと同じにする。見知らぬホスト鍵は断り（`RejectPolicy`）、
システムの known_hosts は読まない。受け入れたホスト鍵は一時のファイルを作らず、`SSHClient` のメモリの上の鍵の表に
入れて照合させる（ADR-0013 決定12）。開いた後に自分から端末のデータを書かない（ADR-0047 決定1。トランスポートの
キープアライブは端末のデータではない。ADR-0003 決定17）。パスワードは `connect` に渡したら持たない。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Final

import paramiko

from commandpilot.terminal.link.errors import LinkClosed, map_establish_error
from commandpilot.terminal.link.hostkey import (
    BANNER_TIMEOUT,
    CONNECT_TIMEOUT,
    KexCapturingTransport,
    LegacyKexTransport,
)
from commandpilot.terminal.link.ssh_auth import AuthFailed, SshAuth
from commandpilot.terminal.errors import LoginFailed, NotSupported, TerminalError

SSH_TERM: Final = "vt100"
SSH_WIDTH: Final = 511
SSH_HEIGHT: Final = 1000
SSH_SEND_TIMEOUT: Final = 20  # チャネルの送るときのタイムアウト（秒）
INTERACTIVE_SEND_TIMEOUT: Final = 120.0  # 対話の端末の送るときのタイムアウト（秒。CommandPilot の足し。2026-12-09。機器の受けが詰まっただけで切断にしない）
SSH_KEEPALIVE_SECONDS: Final = 30  # トランスポートのキープアライブ（ADR-0003 決定17）
AUTH_TIMEOUT_SECONDS: Final = 120  # 認証の待ち時間（REQ-20。写し元は paramiko の既定の 30 秒。人が答えるのを待てるように延ばした）
RECV_SIZE: Final = 65535
DEFAULT_PORT: Final = 22
FORWARD_SOURCE: Final = ("127.0.0.1", 0)  # direct-tcpip の「どこから」（機器へ知らせる値。実際の接続元ではない。REQ-17）

_READ_ERRORS = (OSError, EOFError, paramiko.SSHException)


def transport_class(legacy: bool) -> type[KexCapturingTransport]:
    """真なら古い方式も受け付ける `LegacyKexTransport`（ADR-0047 決定10）、偽なら `KexCapturingTransport`。"""
    return LegacyKexTransport if legacy else KexCapturingTransport


def known_host_name(host: str, port: int) -> str:
    """paramiko の `SSHClient.connect` が照合に使う鍵の表の名前（ポートが22なら `host`、ほかは `[host]:port`）。"""
    return host if port == DEFAULT_PORT else f"[{host}]:{port}"


class SshLink:
    """開いた SSH の端末。`channel` は paramiko のチャネル。"""

    def __init__(self, client: paramiko.SSHClient, channel: paramiko.Channel, upstream: Sequence[SshHop] = ()) -> None:
        self._client = client
        self._channel = channel
        self._upstream = tuple(upstream)  # 踏み台の接続（最初の段から順に。閉じるときは逆順。REQ-17）
        self._closed = False
        self._ended = False  # 切断を見た（届いた分を返した後は LinkClosed）

    def __repr__(self) -> str:
        return f"SshLink(closed={self._closed!r})"

    @classmethod
    def open(cls, host: str, port: int, *, username: str, password: str = "", accepted_key: paramiko.PKey,
             legacy: bool, term: str = SSH_TERM, width: int = SSH_WIDTH, height: int = SSH_HEIGHT,
             keepalive_seconds: int = SSH_KEEPALIVE_SECONDS, sock: Any = None, auth: SshAuth | None = None,
             upstream: Sequence[SshHop] = (), connect_timeout: float = CONNECT_TIMEOUT,
             send_timeout: float = SSH_SEND_TIMEOUT) -> SshLink:
        """接続・認証・端末を開くまで。失敗は `map_establish_error` で写した例外を投げる。

        `term`・`width`・`height` は端末の種類と大きさ。既定は定数のまま（自動の送受信向けの vt100・511×1000）。
        対話の端末として開く側が `xterm-256color` と窓の大きさを渡す。

        REQ-17 の足し（引数を省いたときの動きは写し元のまま）：`keepalive_seconds` はトランスポートのキープアライブの
        秒（0 は付けない）、`sock` は前の段の `SshHop.forward` が返したチャネル（無ければ TCP で開く）、`auth` は
        認証の口（無ければ `password` で paramiko の認証）、`upstream` は踏み台の接続（閉じるときに逆順で閉じる。
        開くのに失敗したときに閉じるのは呼ぶ側）。

        2026-12-09 の足し：`send_timeout` は送るときのタイムアウト（秒。省くと写し元の SSH_SEND_TIMEOUT）。対話の端末は長くして渡す。
        """
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
        client.get_host_keys().add(known_host_name(host, port), accepted_key.get_name(), accepted_key)
        made: list[KexCapturingTransport] = []

        # paramiko から渡るキーワード引数（5.x は disabled_algorithms）はそのまま渡す
        def transport_factory(sock: Any, **kwargs: Any) -> KexCapturingTransport:
            transport = transport_class(legacy)(sock, **kwargs)
            transport.auth_timeout = AUTH_TIMEOUT_SECONDS  # REQ-20（connect の auth_timeout=None の行は写し元のまま）
            made.append(transport)
            return transport

        options: dict[str, Any] = {} if auth is None else {"auth_strategy": auth}  # 認証の順番は auth が決める
        try:
            client.connect(
                hostname=host, port=port, username=username, password=password if auth is None else None,
                look_for_keys=False, allow_agent=False, key_filename=None, pkey=None, passphrase=None,
                disabled_algorithms=None, timeout=connect_timeout, auth_timeout=None,
                banner_timeout=BANNER_TIMEOUT, sock=sock, transport_factory=transport_factory, **options,
            )
            channel = client.invoke_shell(term=term, width=width, height=height)
            channel.settimeout(SSH_SEND_TIMEOUT)
            if send_timeout != SSH_SEND_TIMEOUT:  # 2026-12-09 の足し：対話の端末は長い待ちを渡す
                channel.settimeout(send_timeout)
            transport = client.get_transport()
            if transport is None:
                raise paramiko.SSHException("トランスポートがない")
            if keepalive_seconds > 0:
                transport.set_keepalive(keepalive_seconds)
        except Exception as exc:
            offered = made[0].offered_kex if made else ()
            try:
                client.close()
            except Exception:
                pass
            _close_quietly(sock)
            raise _establish_error(exc, offered) from (None if isinstance(exc, AuthFailed) else exc)
        return cls(client, channel, upstream)

    @property
    def channel(self) -> paramiko.Channel:
        return self._channel

    def recv(self) -> bytes:
        """今届いている分を待たずに全部返す。切れたら、届いた分を返した後で `LinkClosed`。"""
        if self._closed or self._ended:
            raise LinkClosed("接続が切れた")
        chunks: list[bytes] = []
        try:
            while self._channel.recv_ready():
                data = self._channel.recv(RECV_SIZE)
                if not data:
                    self._ended = True
                    break
                chunks.append(data)
        except _READ_ERRORS:
            self._ended = True
        data = b"".join(chunks)
        if data:
            return data
        if self._ended or not self.is_alive():
            self._ended = True
            raise LinkClosed("接続が切れた")
        return b""

    def send(self, data: bytes) -> None:
        if self._closed:
            raise LinkClosed("リンクは閉じている")
        self._channel.sendall(data)

    def resize(self, width: int, height: int) -> None:
        """窓の大きさ（桁・行）を機器へ知らせる。閉じている・切断を見たときは何もしない。

        知らせる途中の読み書きの失敗・SSH の失敗は外へ投げない（切れたことは次の `recv` で分かる）。
        """
        if self._closed or self._ended:
            return
        try:
            self._channel.resize_pty(width=width, height=height)
        except _READ_ERRORS:
            pass

    def send_break(self) -> None:
        raise NotSupported("SSH ではブレーク信号を送れない")

    def is_alive(self) -> bool:
        """書かずに判定する。チャネルが閉じておらず、EOF を受けておらず、トランスポートが生きているとき真。"""
        if self._closed or self._ended:
            return False
        try:
            transport = self._channel.get_transport()
            return (not self._channel.closed and not self._channel.eof_received
                    and transport is not None and transport.is_active())
        except Exception:
            return False

    def close(self) -> None:
        """何も書かずに閉じる。何度呼んでもよく、例外を投げない。"""
        if self._closed:
            return
        self._closed = True
        for closer in (self._channel, self._client, *reversed(self._upstream)):  # 機器 → 踏み台の逆順
            try:
                closer.close()
            except Exception:
                pass


# ---------------------------------------------------------------- 以下は CommandPilot の足し（REQ-17。踏み台の段）


def _close_quietly(closer: Any) -> None:
    if closer is None:
        return
    try:
        closer.close()
    except Exception:
        pass


def _establish_error(exc: BaseException, offered: tuple[str, ...]) -> TerminalError:
    """接続とログインの例外を写す。認証が全部断られたときは、試した方式だけを文に入れる。"""
    if isinstance(exc, AuthFailed):
        return LoginFailed(exc.describe())
    return map_establish_error(exc, offered_kex=offered)


class SshHop:
    """踏み台の1段。ホスト鍵の照合・認証・キープアライブだけを行い、端末は開かない。次の段へのチャネルを `forward` で開く。

    手順は `SshLink.open` と同じ。開く処理を共通の部品に分ける作り直しはせず、同じ手順をここに別に書いた
    （`SshLink.open` 自体も REQ-17 で引数・接続の呼び方・キープアライブ・例外の写し方を直している）。
    """

    def __init__(self, client: paramiko.SSHClient) -> None:
        self._client = client
        self._closed = False

    def __repr__(self) -> str:
        return f"SshHop(closed={self._closed!r})"

    @classmethod
    def open(cls, host: str, port: int, *, username: str, accepted_key: paramiko.PKey, legacy: bool,
             keepalive_seconds: int = SSH_KEEPALIVE_SECONDS, sock: Any = None, auth: SshAuth | None = None,
             connect_timeout: float = CONNECT_TIMEOUT) -> SshHop:
        """接続・認証・キープアライブまで。`sock` は前の段の `forward` が返したチャネル。失敗は `SshLink.open` と同じ例外。"""
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
        client.get_host_keys().add(known_host_name(host, port), accepted_key.get_name(), accepted_key)
        made: list[KexCapturingTransport] = []

        def transport_factory(raw: Any, **kwargs: Any) -> KexCapturingTransport:
            transport = transport_class(legacy)(raw, **kwargs)
            transport.auth_timeout = AUTH_TIMEOUT_SECONDS  # REQ-20
            made.append(transport)
            return transport

        options: dict[str, Any] = {} if auth is None else {"auth_strategy": auth}
        try:
            client.connect(
                hostname=host, port=port, username=username, password=None,
                look_for_keys=False, allow_agent=False, key_filename=None, pkey=None, passphrase=None,
                disabled_algorithms=None, timeout=connect_timeout, auth_timeout=None,
                banner_timeout=BANNER_TIMEOUT, sock=sock, transport_factory=transport_factory, **options,
            )
            transport = client.get_transport()
            if transport is None:
                raise paramiko.SSHException("トランスポートがない")
            if keepalive_seconds > 0:
                transport.set_keepalive(keepalive_seconds)
        except Exception as exc:
            offered = made[0].offered_kex if made else ()
            _close_quietly(client)
            _close_quietly(sock)
            raise _establish_error(exc, offered) from (None if isinstance(exc, AuthFailed) else exc)
        return cls(client)

    def forward(self, host: str, port: int, *, connect_timeout: float = CONNECT_TIMEOUT) -> paramiko.Channel:
        """この段から `host:port` への `direct-tcpip` のチャネルを開く（次の段の接続の土台）。開けなければ `Unreachable`。"""
        try:
            transport = self._client.get_transport()
            if transport is None:
                raise paramiko.SSHException("トランスポートがない")
            return transport.open_channel("direct-tcpip", (host, port), FORWARD_SOURCE, timeout=connect_timeout)
        except Exception as exc:
            raise map_establish_error(exc, offered_kex=()) from exc

    def is_alive(self) -> bool:
        transport = self._client.get_transport()
        return not self._closed and transport is not None and transport.is_active()

    def close(self) -> None:
        """何度呼んでもよく、例外を投げない。前の段は閉じない（閉じるのは、段を持っている `SshLink` か、開いた側）。"""
        if self._closed:
            return
        self._closed = True
        _close_quietly(self._client)
