"""paramiko の中の名前と版の固定（REQ-19・REQ-55。ADR-0019 決定3・ADR-0010 決定12・ADR-0058）。

ConvoyPilot の tests/drivers/connection/test_compat.py から、写した部品だけで動く4件を写した。
"""

import importlib.metadata
import inspect

import paramiko
from paramiko.kex_group14 import KexGroup14SHA256
from paramiko.rsakey import RSAKey

from commandpilot.terminal.link.hostkey import (
    LEGACY_KEX,
    LEGACY_KEY,
    KexCapturingTransport,
    LegacyKexTransport,
    _KexGroup14SHA1,
    _LegacyRSAKey,
)


def test_paramiko_names():
    assert callable(paramiko.Transport._really_parse_kex_init)
    assert callable(paramiko.PKey.from_type_string)
    assert "transport_factory" in inspect.signature(paramiko.SSHClient.connect).parameters


def test_paramiko_version_is_pinned():
    """`legacy_ssh` は paramiko の中の名前に頼るので版を固定する（ADR-0047 決定10。REQ-40）。"""
    assert importlib.metadata.version("paramiko") == "5.1.0"


def test_paramiko_names_for_legacy_ssh():
    for name in ("_preferred_kex", "_preferred_keys", "_kex_info", "_key_info"):
        assert hasattr(paramiko.Transport, name), name
    # 普通の接続の並びは変わらない（古い方式は LegacyKexTransport にだけ足す）
    assert LEGACY_KEX not in paramiko.Transport._preferred_kex
    assert LEGACY_KEY not in paramiko.Transport._preferred_keys
    assert LEGACY_KEX not in paramiko.Transport._kex_info
    assert KexCapturingTransport._preferred_kex == paramiko.Transport._preferred_kex
    assert KexCapturingTransport._preferred_keys == paramiko.Transport._preferred_keys
    assert hasattr(KexGroup14SHA256, "hash_algo")
    assert isinstance(RSAKey.HASHES, dict)
    assert LEGACY_KEY not in RSAKey.HASHES


def test_legacy_transport_puts_old_methods_last():
    assert LegacyKexTransport._preferred_kex[-1] == LEGACY_KEX
    assert LegacyKexTransport._preferred_keys[-1] == LEGACY_KEY
    assert LegacyKexTransport._preferred_kex[:-1] == paramiko.Transport._preferred_kex
    assert LegacyKexTransport._preferred_keys[:-1] == paramiko.Transport._preferred_keys
    assert "diffie-hellman-group1-sha1" not in LegacyKexTransport._preferred_kex
    assert LegacyKexTransport._kex_info[LEGACY_KEX] is _KexGroup14SHA1
    assert LegacyKexTransport._key_info[LEGACY_KEY] is _LegacyRSAKey
