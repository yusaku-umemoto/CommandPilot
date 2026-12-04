"""127.0.0.1 で待つ小さな偽の SSH サーバー（テスト用。paramiko のサーバーの口 `ServerInterface` で作る）。

端末を開く要求（端末の種類・幅・高さ）と、窓の大きさの変更の知らせを記録する。鍵は作るたびに新しく作る。
ユーザー名・パスワードは架空の値。外のネットワークには出ない。
"""

from __future__ import annotations

import socket
import threading
import time

import paramiko

USERNAME = "testuser"
PASSWORD = "Fake-Pass1"


def _text(value: object) -> str:
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)


class _Interface(paramiko.ServerInterface):
    def __init__(self, server: FakeSshServer) -> None:
        self._server = server
        self.shell_opened = threading.Event()

    def get_allowed_auths(self, username: str) -> str:
        return "password"

    def check_auth_password(self, username: str, password: str) -> int:
        if username == USERNAME and password == PASSWORD:
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def check_channel_request(self, kind: str, chanid: int) -> int:
        return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_pty_request(self, channel, term, width, height, pixelwidth, pixelheight, modes) -> bool:
        self._server.pty_requests.append((_text(term), width, height))
        return True

    def check_channel_shell_request(self, channel) -> bool:
        self.shell_opened.set()
        return True

    def check_channel_window_change_request(self, channel, width, height, pixelwidth, pixelheight) -> bool:
        self._server.resizes.append((width, height))
        return True


class FakeSshServer:
    """1回につなぐ1つの接続を受ける。`pty_requests`・`resizes` は届いた順の記録。"""

    def __init__(self) -> None:
        self.host_key = paramiko.ECDSAKey.generate()
        self.pty_requests: list[tuple[str, int, int]] = []  # (端末の種類, 幅, 高さ)
        self.resizes: list[tuple[int, int]] = []  # (幅, 高さ)
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(1)
        self.port: int = self._listener.getsockname()[1]
        self._transport: paramiko.Transport | None = None
        self._channel: paramiko.Channel | None = None
        self._accepted = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        try:
            conn, _ = self._listener.accept()
        except OSError:
            return
        transport = paramiko.Transport(conn)
        transport.add_server_key(self.host_key)
        interface = _Interface(self)
        self._transport = transport
        try:
            transport.start_server(server=interface)
            channel = transport.accept(10)
            if channel is None:
                return
            interface.shell_opened.wait(10)
            self._channel = channel
        except (paramiko.SSHException, EOFError, OSError):
            return
        finally:
            self._accepted.set()

    def wait_channel(self, timeout: float = 10.0) -> paramiko.Channel:
        """端末が開くまで待ち、サーバー側のチャネルを返す。"""
        if not self._accepted.wait(timeout) or self._channel is None:
            raise AssertionError("偽の SSH サーバーに端末が開かれない")
        return self._channel

    def send(self, data: bytes) -> None:
        self.wait_channel().sendall(data)

    def disconnect(self) -> None:
        """サーバー側から切る。"""
        # 相手（テスト側）が先に閉じていると、閉じる知らせを書けずに EOFError になる。それは気にしない
        for closer in (self._channel, self._transport):
            if closer is None:
                continue
            try:
                closer.close()
            except (EOFError, OSError, paramiko.SSHException):
                pass

    def wait_for(self, condition, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        while not condition():
            if time.monotonic() > deadline:
                return False
            time.sleep(0.02)
        return True

    def close(self) -> None:
        self.disconnect()
        try:
            self._listener.close()
        except OSError:
            pass
        self._thread.join(timeout=5)
