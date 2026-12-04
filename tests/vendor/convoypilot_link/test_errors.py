"""例外の写し方（REQ-19 の 5・REQ-55。ADR-0003 決定2・ADR-0022 決定1・ADR-0058）。

paramiko の例外をそのまま渡す形と、paramiko が中で例外を包んだ形（元の例外は `__context__` に残る）の両方で確かめる。
"""

import errno

import paramiko
import pytest
import serial
from paramiko.ssh_exception import BadHostKeyException, IncompatiblePeer, NoValidConnectionsError

from commandpilot.terminal.hostkeys import sha256_fingerprint
from commandpilot.terminal.link.errors import classify_serial_open_error, map_establish_error
from commandpilot.terminal.errors import HostKeyMismatch, LoginFailed, Unreachable

OFFERED = ("diffie-hellman-group14-sha1", "diffie-hellman-group1-sha1")


def wrapped(inner: BaseException) -> paramiko.SSHException:
    """paramiko が中の例外を except の中で包んだ形（元の例外は __context__ に残る）。"""
    try:
        try:
            raise inner
        except paramiko.SSHException:
            raise paramiko.SSHException("Error reading SSH protocol banner")
    except paramiko.SSHException as exc:
        return exc


def as_given(inner: BaseException) -> BaseException:
    return inner


FORMS = pytest.mark.parametrize("form", [as_given, wrapped], ids=["as_given", "wrapped"])


@pytest.mark.parametrize("exc", [paramiko.AuthenticationException("Authentication failed."),
                                 paramiko.BadAuthenticationType("Bad authentication type", ["publickey"])])
def test_authentication_failure(exc):
    mapped = map_establish_error(exc, offered_kex=())
    assert isinstance(mapped, LoginFailed)
    assert mapped.message == "認証に失敗した"


@FORMS
def test_bad_host_key(form):
    got, expected = paramiko.ECDSAKey.generate(), paramiko.ECDSAKey.generate()
    mapped = map_establish_error(form(BadHostKeyException("127.0.0.1", got, expected)), offered_kex=())
    assert isinstance(mapped, HostKeyMismatch)
    assert mapped.expected_fingerprint == sha256_fingerprint(expected.asbytes())
    assert mapped.actual_fingerprint == sha256_fingerprint(got.asbytes())


@FORMS
def test_incompatible_kex(form):
    peer = IncompatiblePeer("Incompatible ssh peer (no acceptable kex algorithm)")
    mapped = map_establish_error(form(peer), offered_kex=OFFERED)
    assert isinstance(mapped, Unreachable)
    assert mapped.reason == "connect_failed"
    assert mapped.offered_kex == OFFERED
    assert "SSH の鍵交換の方式が合わない" in str(mapped)
    assert "diffie-hellman-group1-sha1" in str(mapped)


@FORMS
@pytest.mark.parametrize("text", [
    "Incompatible ssh peer (no acceptable host key)",
    "Incompatible ssh peer (can't match requested host key type)",
])
def test_incompatible_host_key_type_keeps_offered_kex(form, text):
    """鍵の型だけが合わない場合も、理由と次の手の文のために方式を持つ（REQ-40）。"""
    mapped = map_establish_error(form(IncompatiblePeer(text)), offered_kex=OFFERED)
    assert isinstance(mapped, Unreachable)
    assert mapped.reason == "connect_failed"
    assert mapped.offered_kex == OFFERED
    assert "SSH の方式が合わない" in str(mapped)


@FORMS
def test_other_incompatible_peer(form):
    peer = IncompatiblePeer("Incompatible ssh server (no acceptable ciphers)")
    mapped = map_establish_error(form(peer), offered_kex=OFFERED)
    assert isinstance(mapped, Unreachable)
    assert mapped.offered_kex == ()
    assert "no acceptable ciphers" in str(mapped)


@FORMS
def test_missing_from_known_hosts(form):
    mapped = map_establish_error(form(paramiko.SSHException("Server '[127.0.0.1]:2222' not found in known_hosts")),
                                 offered_kex=())
    assert isinstance(mapped, HostKeyMismatch)
    assert mapped.message == "SSH のホスト鍵が記録にない"
    assert mapped.expected_fingerprint is None and mapped.actual_fingerprint is None


@pytest.mark.parametrize("exc", [
    ConnectionRefusedError(61, "Connection refused"),
    NoValidConnectionsError({("127.0.0.1", 22): ConnectionRefusedError(61, "Connection refused")}),
    TimeoutError("timed out"),
    paramiko.SSHException("Error reading SSH protocol banner"),
    EOFError(),
    ValueError("oops"),
])
def test_everything_else_is_connect_failed(exc):
    """写しの型の名前は元の型（paramiko・ソケットの例外）の名前。"""
    mapped = map_establish_error(exc, offered_kex=())
    assert isinstance(mapped, Unreachable)
    assert mapped.reason == "connect_failed"
    assert str(mapped).endswith(f"接続できない（{type(exc).__name__}）")
    assert "oops" not in str(mapped)
    assert "banner" not in str(mapped)


def test_serial_open_errors():
    assert classify_serial_open_error(serial.SerialException(16, "could not open port /dev/cu.test")) \
        == "com_port_busy"
    assert classify_serial_open_error(serial.SerialException(errno.EAGAIN, "Resource temporarily unavailable")) \
        == "com_port_busy"
    windows = serial.SerialException("could not open port 'COM9': PermissionError(13, 'Access is denied.', None, 5)")
    assert classify_serial_open_error(windows, platform="win32") == "com_port_busy"
    assert classify_serial_open_error(serial.SerialException(2, "could not open port /dev/cu.none")) \
        == "connect_failed"
