"""127.0.0.1 で待つ、何度でもつなげる偽の SSH サーバー（REQ-17 のテスト用。paramiko のサーバーの口 `ServerInterface`）。

`tests/terminal/fake_ssh_server.py`（1回だけつなぐ。REQ-13）は変えず、こちらは次のことができる。

- 認証の方式（`none`・`password`・`publickey`・`keyboard-interactive`）と、受け入れる鍵・パスワード・答えを選べる
- keyboard-interactive で質問を出す（何回かに分けて出せる）
- ホスト鍵を差し替えられる（`replace_host_key`。次の接続から効く）
- `direct-tcpip` を受けて、次のサーバー（127.0.0.1）へ中継できる（踏み台の役）
- 試した認証の順（`auth_log`）・中継の先（`forwards`）・開いた端末（`pty_requests`）・届いた打鍵（`received`）を記録する

鍵・ユーザー名・パスワードは架空の値（鍵はテストの中で作る）。外のネットワークには出ない。
"""

from __future__ import annotations

import io
import socket
import threading
import time
from collections.abc import Sequence
from pathlib import Path

import paramiko
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

USERNAME = "testuser"
PASSWORD = "Fake-Pass1"
PASSPHRASE = "Fake-Phrase9"
ANSWER_ONE = "Fake-Answer-One"
ANSWER_TWO = "Fake-Answer-Two"

KEY_KINDS = ("ed25519", "ecdsa", "rsa")


def _text(value: object) -> str:
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)


def _private_key(kind: str):
    if kind == "ed25519":
        return ed25519.Ed25519PrivateKey.generate()
    if kind == "ecdsa":
        return ec.generate_private_key(ec.SECP256R1())
    if kind == "rsa":
        return rsa.generate_private_key(public_exponent=65537, key_size=2048)
    raise ValueError(kind)


def make_key(kind: str, path: Path | None = None, passphrase: str | None = None) -> paramiko.PKey:
    """鍵を作って paramiko の鍵（秘密鍵つき）を返す。`path` を渡すと、OpenSSH の形式の秘密鍵をそこへ書く（`passphrase` で暗号化）。"""
    private = _private_key(kind)
    plain = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                  serialization.NoEncryption())
    if path is not None:
        data = plain
        if passphrase:
            data = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                         serialization.BestAvailableEncryption(passphrase.encode("utf-8")))
        path.write_bytes(data)
        path.chmod(0o600)
    key_class = {"ed25519": paramiko.Ed25519Key, "ecdsa": paramiko.ECDSAKey, "rsa": paramiko.RSAKey}[kind]
    return key_class.from_private_key(io.StringIO(plain.decode("ascii")))


class _Interface(paramiko.ServerInterface):
    def __init__(self, host: FakeSshHost) -> None:
        self._host = host
        self._round = 0
        self._none_seen = False  # この接続で `none` を受けたか（接続ごとに覚える）
        self.destinations: dict[int, tuple[str, int]] = {}
        self.upstreams: dict[int, socket.socket] = {}  # 行き先へのつなぎ（チャネルを開くときに作る）
        self.shell_opened = threading.Event()

    # ---- 認証

    def get_allowed_auths(self, username: str) -> str:
        return ",".join(self._host.methods)

    def check_auth_none(self, username: str) -> int:
        self._host.auth_log.append("none")
        self._none_seen = True
        return paramiko.AUTH_SUCCESSFUL if self._host.allow_none else paramiko.AUTH_FAILED

    def _dead_after_none(self) -> bool:
        """`reject_after_none` のとき、この接続で `none` を受けた後は、どの認証も失敗にする（Cisco IOSv の真似）。"""
        return self._host.reject_after_none and self._none_seen

    def check_auth_password(self, username: str, password: str) -> int:
        self._host.auth_log.append("password")
        if "password" not in self._host.methods:
            return paramiko.AUTH_FAILED  # 出していない方式は断る（届いたことは記録に残る）
        if self._dead_after_none():
            return paramiko.AUTH_FAILED
        if username == self._host.username and password == self._host.password:
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def check_auth_publickey(self, username: str, key: paramiko.PKey) -> int:
        self._host.auth_log.append("publickey")
        if "publickey" not in self._host.methods:
            return paramiko.AUTH_FAILED
        if self._dead_after_none():
            return paramiko.AUTH_FAILED
        if username == self._host.username and any(key.asbytes() == k.asbytes() for k in self._host.authorized_keys):
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def check_auth_interactive(self, username: str, submethods: str):
        self._host.auth_log.append("keyboard-interactive")
        if "keyboard-interactive" not in self._host.methods:
            return paramiko.AUTH_FAILED  # 出していない方式は断る（paramiko は一覧を確かめずに呼ぶ。質問の一覧が空でも落とさない）
        if self._dead_after_none():
            return paramiko.AUTH_FAILED
        self._round = 0
        return self._query()

    def _query(self) -> paramiko.InteractiveQuery:
        questions = self._host.questions[self._round]
        query = paramiko.InteractiveQuery("認証", "答えてください")
        for text, echo in questions:
            query.add_prompt(text, echo)
        return query

    def check_auth_interactive_response(self, responses: Sequence[str]):
        self._host.kbd_responses.append(list(responses))
        self._round += 1
        if self._round < len(self._host.questions):
            return self._query()
        expected = self._host.answers
        if list(responses) == list(expected):
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    # ---- チャネル

    def check_channel_request(self, kind: str, chanid: int) -> int:
        return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_direct_tcpip_request(self, chanid: int, origin, destination) -> int:
        if not self._host.relay:
            return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
        # 本物の sshd と同じく、行き先へつなげなければ、チャネルを開く段階で Connect failed（コード 2）を返す（REQ-67）
        try:
            upstream = socket.create_connection((destination[0], destination[1]), timeout=5)
            self.upstreams[chanid] = upstream
            self._host._upstreams.append(upstream)
        except OSError:
            return paramiko.OPEN_FAILED_CONNECT_FAILED
        self._host.forwards.append((destination[0], destination[1]))
        self.destinations[chanid] = (destination[0], destination[1])
        return paramiko.OPEN_SUCCEEDED

    def check_channel_pty_request(self, channel, term, width, height, pixelwidth, pixelheight, modes) -> bool:
        self._host.pty_requests.append((_text(term), width, height))
        return True

    def check_channel_shell_request(self, channel) -> bool:
        self.shell_opened.set()
        return True

    def check_channel_window_change_request(self, channel, width, height, pixelwidth, pixelheight) -> bool:
        return True

    def check_global_request(self, kind: str, msg) -> bool:
        self._host.global_requests.append(kind)  # キープアライブ（keepalive@lag.net）はここに届く
        return False


class FakeSshHost:
    """何度でもつなげる偽のサーバー。

    `methods` は機器が出す認証の方式、`allow_none` が真なら `none` で入れる。`questions` は keyboard-interactive の質問
    （回ごとの [(文, 見せるか), …]）、`answers` は最後の回で受け入れる答え。`relay` が真なら `direct-tcpip` を中継する。
    `reject_after_none` が真なら、その接続で `none` を受けた後の認証（password・publickey・keyboard-interactive）を
    すべて失敗にする（REQ-55。`none` の後で接続を切る Cisco IOSv の真似。届いたことは `auth_log` に残る）。
    """

    def __init__(self, *, host_key: paramiko.PKey | None = None, methods: Sequence[str] = ("password",),
                 allow_none: bool = False, username: str = USERNAME, password: str = PASSWORD,
                 authorized_keys: Sequence[paramiko.PKey] = (),
                 questions: Sequence[Sequence[tuple[str, bool]]] = (), answers: Sequence[str] = (),
                 relay: bool = False, reject_after_none: bool = False) -> None:
        self.reject_after_none = reject_after_none
        self.host_key = host_key if host_key is not None else paramiko.ECDSAKey.generate()
        self.methods = tuple(methods)
        self.allow_none = allow_none
        self.username = username
        self.password = password
        self.authorized_keys = tuple(authorized_keys)
        self.questions = [list(round_) for round_ in questions]
        self.answers = tuple(answers)
        self.relay = relay
        self.auth_log: list[str] = []  # 試された方式（届いた順。none も入る）
        self.kbd_responses: list[list[str]] = []
        self.forwards: list[tuple[str, int]] = []  # 中継の先
        self.pty_requests: list[tuple[str, int, int]] = []
        self.global_requests: list[str] = []  # 届いたトランスポートの要求（キープアライブなど）
        self.received = bytearray()  # 端末（session）で届いた打鍵
        self.connections = 0
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(8)
        self.port: int = self._listener.getsockname()[1]
        self._lock = threading.Lock()
        self._transports: list[paramiko.Transport] = []
        self._channels: list[paramiko.Channel] = []
        self._upstreams: list[socket.socket] = []  # 踏み台で開いた上流のソケット（close で必ず閉じる）
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    # ---- テスト側の操作

    def replace_host_key(self, key: paramiko.PKey) -> None:
        """次の接続からホスト鍵を差し替える（機器の鍵を作り直した、を真似る）。"""
        self.host_key = key

    def wait_channel(self, timeout: float = 10.0) -> paramiko.Channel:
        """端末が開くまで待ち、サーバー側の端末のチャネルを返す。"""
        if not self.wait_for(lambda: bool(self._channels), timeout):
            raise AssertionError("偽の SSH サーバーに端末が開かれない")
        return self._channels[-1]

    def send(self, data: bytes) -> None:
        self.wait_channel().sendall(data)

    def wait_for(self, condition, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        while not condition():
            if time.monotonic() > deadline:
                return False
            time.sleep(0.02)
        return True

    def active_transports(self) -> int:
        """今つながっているサーバー側の接続の数。"""
        with self._lock:
            return sum(1 for t in self._transports if t.is_active())

    def close(self) -> None:
        self._stop.set()
        try:
            self._listener.close()
        except OSError:
            pass
        with self._lock:
            transports = list(self._transports)
        for transport in transports:
            try:
                transport.close()
            except Exception:
                pass
        self._thread.join(timeout=5)
        # 踏み台の上流のソケット（チャネルを開いたまま中継が始まらなかったものを含む）も閉じる
        for upstream in list(self._upstreams):
            try:
                upstream.close()
            except OSError:
                pass

    # ---- サーバーの中

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._listener.accept()
            except OSError:
                return
            self.connections += 1
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        transport = paramiko.Transport(conn)
        transport.add_server_key(self.host_key)
        interface = _Interface(self)
        with self._lock:
            self._transports.append(transport)
        try:
            transport.start_server(server=interface)
            while transport.is_active() and not self._stop.is_set():
                channel = transport.accept(0.2)
                if channel is None:
                    continue
                destination = interface.destinations.get(channel.get_id())
                if destination is not None:
                    upstream = interface.upstreams.pop(channel.get_id(), None)
                    threading.Thread(target=self._relay, args=(channel, destination, upstream), daemon=True).start()
                else:
                    interface.shell_opened.wait(5)
                    self._channels.append(channel)
                    threading.Thread(target=self._read_session, args=(channel,), daemon=True).start()
        except (paramiko.SSHException, EOFError, OSError):
            return

    def _read_session(self, channel: paramiko.Channel) -> None:
        try:
            while True:
                data = channel.recv(4096)
                if not data:
                    return
                self.received.extend(data)
        except (OSError, EOFError, paramiko.SSHException):
            return

    def _relay(self, channel: paramiko.Channel, destination: tuple[str, int], upstream: socket.socket | None = None) -> None:
        if upstream is None:
            try:
                upstream = socket.create_connection(destination, timeout=5)
            except OSError:
                channel.close()
                return
            self._upstreams.append(upstream)

        def to_upstream() -> None:
            try:
                while True:
                    data = channel.recv(65536)
                    if not data:
                        break
                    upstream.sendall(data)
            except (OSError, EOFError, paramiko.SSHException):
                pass
            finally:
                try:
                    upstream.shutdown(socket.SHUT_WR)
                except OSError:
                    pass

        def to_channel() -> None:
            try:
                while True:
                    data = upstream.recv(65536)
                    if not data:
                        break
                    channel.sendall(data)
            except (OSError, EOFError, paramiko.SSHException):
                pass
            finally:
                try:
                    channel.close()
                except Exception:
                    pass
                try:
                    upstream.close()
                except OSError:
                    pass

        threading.Thread(target=to_upstream, daemon=True).start()
        threading.Thread(target=to_channel, daemon=True).start()


def no_audit(record) -> None:
    """受け入れる口の audit 引数に渡す、何もしない関数（監査ログを見ないテスト用）。"""


def record_host_key(path: Path, host: FakeSshHost, *, device: str | None = None, host_name: str = "127.0.0.1") -> None:
    """人が受け入れる口を通して、サーバーのホスト鍵を記録のファイルに入れる（テストで「受け入れ済み」の状態を作る）。"""
    from commandpilot.terminal.host_key_accept import accept_host_key
    from commandpilot.terminal.hostkeys import host_key_target
    from commandpilot.terminal.link import host_key_info_from_pkey
    from commandpilot.terminal.ssh_errors import StageInfo, UnknownHostKey

    target = host_key_target(host_name, host.port)
    stage = StageInfo(1, 1, device or target, target)
    accept_host_key(path, UnknownHostKey(stage, host_key_info_from_pkey(host.host_key), device), audit=no_audit)
