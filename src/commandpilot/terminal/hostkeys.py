"""ホスト鍵の小道具（ConvoyPilot から写した。vendor.toml）。

写したもの：`core/credentials/host_keys.py` の `sha256_fingerprint`・`host_key_target` と、
`core/drivers/base.py` の `HostKeyInfo`。ホスト鍵の記録の保存（データベース）は写さない（REQ-17）。
paramiko は読まない（標準の base64・hashlib だけ）。
"""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass


def sha256_fingerprint(key_blob: bytes) -> str:
    """OpenSSH と同じ表記（`SHA256:` ＋末尾の `=` のない base64）。`key_blob` は公開鍵の SSH の形のバイト列。"""
    return "SHA256:" + base64.b64encode(hashlib.sha256(key_blob).digest()).decode("ascii").rstrip("=")


def host_key_target(host: str, port: int) -> str:
    """`<ホスト>:<ポート>`。IPv6 のアドレスは `[<アドレス>]:<ポート>`。"""
    if not isinstance(host, str) or not host:
        raise ValueError("ホストは空でない文字列で渡す")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError(f"ポートは 1〜65535 の整数: {port!r}")
    if ":" in host and not host.startswith("["):
        return f"[{host}]:{port}"
    return f"{host}:{port}"


@dataclass(frozen=True)
class HostKeyInfo:
    """`fingerprint` は `SHA256:` ＋末尾の `=` のない base64。"""

    key_type: str
    key_base64: str
    fingerprint: str
