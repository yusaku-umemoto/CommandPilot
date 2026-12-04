"""SSH の鍵交換の方式の控えと、ホスト鍵の取り出し・変換（ADR-0013 決定12・ADR-0022 決定1）。

`fetch_ssh_host_key` は鍵交換だけを行い、認証はしない。資格情報を受け取らない。
"""

from __future__ import annotations

import base64
import hashlib
import socket
from typing import Any, Final

import paramiko
from cryptography.hazmat.primitives import hashes
from paramiko.kex_group14 import KexGroup14SHA256
from paramiko.rsakey import RSAKey

from commandpilot.terminal.hostkeys import sha256_fingerprint
from commandpilot.terminal.hostkeys import HostKeyInfo
from commandpilot.terminal.link.errors import map_establish_error

# SSH・Telnet を開くときの時間の上限（ADR-0003 決定1「接続の確立にだけ時間の上限を使う」）。REQ-55 より前に使っていた
# 接続のライブラリの既定と同じ値（ADR-0058）
CONNECT_TIMEOUT = 10
BANNER_TIMEOUT = 15


class KexCapturingTransport(paramiko.Transport):
    """機器が出した鍵交換の方式を `offered_kex` に控える（届いた順）。"""

    offered_kex: tuple[str, ...] = ()

    def _really_parse_kex_init(self, m, ignore_first_byte=False):
        parsed = super()._really_parse_kex_init(m, ignore_first_byte)
        # 偽のときが機器から届いた KEXINIT（真のときは自分の KEXINIT の読み直し）。paramiko は後で同じ並びから
        # 方式でない印を取り除くので、写しを控える
        if not ignore_first_byte and not self.offered_kex:
            self.offered_kex = tuple(parsed["kex_algo_list"])
        return parsed


# 古い方式（ADR-0047 決定10）。`legacy_ssh` の機器にだけ受け付ける。paramiko の中の名前に頼るので、paramiko の版を
# 固定している（pyproject.toml。上げるときは tests/drivers/connection/test_compat.py を確かめ直す）
LEGACY_KEX: Final = "diffie-hellman-group14-sha1"
LEGACY_KEY: Final = "ssh-rsa"


class _KexGroup14SHA1(KexGroup14SHA256):
    name = LEGACY_KEX
    hash_algo = hashlib.sha1


class _LegacyRSAKey(RSAKey):
    HASHES = {**RSAKey.HASHES, LEGACY_KEY: hashes.SHA1}


class LegacyKexTransport(KexCapturingTransport):
    """`legacy_ssh` の機器にだけ使う。新しい方式を先に並べ、相手が古い方式しか出さないときだけ古い方式になる。"""

    _preferred_kex = (*KexCapturingTransport._preferred_kex, LEGACY_KEX)
    _preferred_keys = (*KexCapturingTransport._preferred_keys, LEGACY_KEY)
    _kex_info = {**KexCapturingTransport._kex_info, LEGACY_KEX: _KexGroup14SHA1}
    _key_info = {**KexCapturingTransport._key_info, LEGACY_KEY: _LegacyRSAKey}


def host_key_info_from_pkey(key: paramiko.PKey) -> HostKeyInfo:
    return HostKeyInfo(key_type=key.get_name(), key_base64=key.get_base64(),
                       fingerprint=sha256_fingerprint(key.asbytes()))


def pkey_from_host_key_info(info: HostKeyInfo) -> paramiko.PKey:
    """記録した鍵から paramiko の鍵を作る。記録が壊れている（形・型・指紋が合わない）ときは `ValueError`。"""
    try:
        blob = base64.b64decode(info.key_base64, validate=True)
        key = paramiko.PKey.from_type_string(info.key_type, blob)
    except Exception as exc:  # base64 の誤り・知らない鍵の型（UnknownKeyType）・鍵の中身の誤り
        raise ValueError(f"記録したホスト鍵を読めない（{type(exc).__name__}）") from exc
    if sha256_fingerprint(key.asbytes()) != info.fingerprint:
        raise ValueError("記録したホスト鍵の指紋が鍵と合わない")
    return key


def fetch_ssh_host_key(host: str, port: int, *, legacy: bool = False, sock: Any = None,
                       prefer_key_type: str | None = None, connect_timeout: float = CONNECT_TIMEOUT) -> HostKeyInfo:
    """鍵交換だけを行い、機器のホスト鍵を返す。`Unreachable` を投げる（鍵交換が合わなければ `offered_kex` を持つ）。

    `legacy` が真なら古い方式（`LEGACY_KEX`・`LEGACY_KEY`）も受け付ける（ADR-0047 決定10）。
    `sock`（REQ-17）は前の段の `direct-tcpip` のチャネル（踏み台の先のホスト鍵を取る）。渡したら TCP は開かず、
    終わりにそのチャネルを閉じる。
    `prefer_key_type`（REQ-34）は、記録した鍵の種類。鍵交換でこの種類を先に並べ、機器が複数の種類の鍵を持つとき、
    種類の違いを「違う鍵」と取り違えないようにする（今の SSH の開き方が、記録した鍵の種類で鍵交換するのと同じ考え方）。
    """
    try:
        sock = socket.create_connection((host, port), timeout=connect_timeout) if sock is None else sock
    except OSError as exc:
        raise map_establish_error(exc, offered_kex=()) from exc
    transport: KexCapturingTransport | None = None
    try:
        transport = LegacyKexTransport(sock) if legacy else KexCapturingTransport(sock)
        transport.banner_timeout = BANNER_TIMEOUT
        if prefer_key_type:
            options = transport.get_security_options()
            kinds = [kind for kind in options.key_types if kind != prefer_key_type]
            if prefer_key_type in options.key_types:
                options.key_types = [prefer_key_type, *kinds]
        transport.start_client(timeout=connect_timeout)
        return host_key_info_from_pkey(transport.get_remote_server_key())
    except Exception as exc:
        offered = transport.offered_kex if transport is not None else ()
        raise map_establish_error(exc, offered_kex=offered) from exc
    finally:
        if transport is not None:
            transport.close()
        sock.close()
