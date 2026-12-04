"""ホスト鍵の記録 `known_hosts.json` を読む（REQ-17。ADR-0013 決定1・ADR-0005 決定2）。読むだけで、書かない。

置き場所はデータのフォルダの直下（`settings/paths.py` の `known_hosts_path`。端末の部品は設定を読まず、パスを受け取る）。
OS の known_hosts は読まない。書くのは「人が受け入れる口」（`host_key_accept.py`）だけ。

形（知らない欄・足りない欄・型の違いは場所つきのエラー。エラーの文に値は入れない）::

    {"schema_version": "1",
     "hosts": {"192.0.2.10:22": {"key_type": "ssh-ed25519", "key_base64": "AAAA...",
                                  "fingerprint": "SHA256:...", "accepted_at": "2026-11-16T09:00:00+09:00",
                                  "device": "core1"}}}

1つの `ホスト:ポート`（`host_key_target`）に1つの鍵。`device` は機器名（機器一覧を通さずにつないだときは null）。
読むときに、base64 が正しいこと・鍵の中の種類が `key_type` と同じこと・指紋が鍵から計算した値と同じことを確かめる。
ファイルが無ければ「記録なし」。壊れているときは `KnownHostsError`（空として読み進めない）。
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import struct
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from commandpilot.settings.storage import memory
from commandpilot.terminal.hostkeys import HostKeyInfo, sha256_fingerprint

KNOWN_HOSTS_NAME: Final = "known_hosts.json"
SCHEMA_VERSION: Final = "1"

_TOP_KEYS: Final = {"schema_version", "hosts"}
_HOST_KEYS: Final = {"key_type", "key_base64", "fingerprint", "accepted_at", "device"}
_FINGERPRINT: Final = re.compile(r"SHA256:[A-Za-z0-9+/]{43}")


class KnownHostsError(Exception):
    """known_hosts.json が読めない・書けない・形が違う。文は場所だけで、ファイルの中の値は入れない。"""


@dataclass(frozen=True)
class KnownHost:
    """記録1件。`accepted_at` はタイムゾーン付き。"""

    target: str  # host_key_target の形（ホスト:ポート）
    key_type: str
    key_base64: str
    fingerprint: str
    accepted_at: datetime
    device: str | None

    def info(self) -> HostKeyInfo:
        return HostKeyInfo(key_type=self.key_type, key_base64=self.key_base64, fingerprint=self.fingerprint)


@dataclass(frozen=True)
class KnownHosts:
    """記録の全部。`target` は `ホスト:ポート`。"""

    hosts: dict[str, KnownHost]

    def get(self, target: str) -> KnownHost | None:
        return self.hosts.get(target)


def _fail(path: Path, where: str, message: str) -> KnownHostsError:
    return KnownHostsError(f"{path}: {where} {message}")


def load_known_hosts(path: Path) -> KnownHosts:
    """記録を読む。ファイルが無ければ空。読めない・形が違うときは `KnownHostsError`。"""
    if memory.is_placed(path):  # モード②③（REQ-33）：メモリの置き場所
        raw = memory.read(path)
        if raw is None:
            return KnownHosts({})
    else:
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            return KnownHosts({})
        except OSError as exc:
            raise KnownHostsError(f"{path}: 読めません（{exc.strerror or type(exc).__name__}）") from None
    try:
        data = json.loads(raw.decode("utf-8"))
    except UnicodeDecodeError:
        raise KnownHostsError(f"{path}: UTF-8 の文字ではありません") from None
    except ValueError:
        raise KnownHostsError(f"{path}: JSON として読めません") from None
    return _from_data(data, path)


def known_hosts_from_data(data: Any, label: str) -> KnownHosts:
    """記録の中身（``to_data`` と同じ形の辞書）を、ファイルの読み込みと同じ確かめで読む（設定の書き出しファイルの中身。REQ-32）。
    誤りの文の場所には ``label`` を使う。"""
    return _from_data(data, Path(label))


def _from_data(data: Any, path: Path) -> KnownHosts:
    if not isinstance(data, dict):
        raise KnownHostsError(f"{path}: 一番外は表（JSON のオブジェクト）にしてください")
    for key in data:
        if key not in _TOP_KEYS:
            raise _fail(path, key, "は知らない欄です")
    version = data.get("schema_version")
    if not isinstance(version, str) or version != SCHEMA_VERSION:
        raise KnownHostsError(f'{path}: schema_version は文字の "{SCHEMA_VERSION}" にしてください')
    if "hosts" not in data:
        raise _fail(path, "hosts", "がありません")
    hosts = data["hosts"]
    if not isinstance(hosts, dict):
        raise _fail(path, "hosts", "は表（JSON のオブジェクト）にしてください")
    result: dict[str, KnownHost] = {}
    for target, item in hosts.items():
        result[target] = _host(target, item, path)
    return KnownHosts(result)


def _host(target: str, item: Any, path: Path) -> KnownHost:
    where = f'hosts["{target}"]'
    if not target or target != target.strip() or any(ord(c) < 0x20 or ord(c) == 0x7F for c in target):
        raise _fail(path, "hosts", "の見出し（ホスト:ポート）の形が違います")
    if not isinstance(item, dict):
        raise _fail(path, where, "は表（JSON のオブジェクト）にしてください")
    for key in item:
        if key not in _HOST_KEYS:
            raise _fail(path, f"{where}.{key}", "は知らない欄です")
    for key in sorted(_HOST_KEYS - set(item)):
        raise _fail(path, f"{where}.{key}", "がありません")
    for key in ("key_type", "key_base64", "fingerprint", "accepted_at"):
        if not isinstance(item[key], str) or not item[key]:
            raise _fail(path, f"{where}.{key}", "は空でない文字にしてください")
    device = item["device"]
    if device is not None and not isinstance(device, str):
        raise _fail(path, f"{where}.device", "は文字か null にしてください")
    key_type, key_base64, fingerprint = item["key_type"], item["key_base64"], item["fingerprint"]
    blob = _decode_key(key_base64)
    if blob is None:
        raise _fail(path, f"{where}.key_base64", "は正しい base64 ではありません")
    if _blob_type(blob) != key_type:
        raise _fail(path, f"{where}.key_base64", "の SSH ホストキーの種類が key_type と一致しません")
    if _FINGERPRINT.fullmatch(fingerprint) is None:
        raise _fail(path, f"{where}.fingerprint", "は SHA256:… の形にしてください")
    if sha256_fingerprint(blob) != fingerprint:
        raise _fail(path, f"{where}.fingerprint", "が SSH ホストキーから計算した値と一致しません")
    return KnownHost(target=target, key_type=key_type, key_base64=key_base64, fingerprint=fingerprint,
                     accepted_at=_parse_time(item["accepted_at"], path, f"{where}.accepted_at"), device=device)


def _decode_key(text: str) -> bytes | None:
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        return None


def _blob_type(blob: bytes) -> str | None:
    """鍵の SSH の形のバイト列の先頭にある種類の名前（読めなければ None）。"""
    if len(blob) < 4:
        return None
    (length,) = struct.unpack(">I", blob[:4])
    name = blob[4:4 + length]
    if len(name) != length:
        return None
    try:
        return name.decode("ascii")
    except UnicodeDecodeError:
        return None


def _parse_time(text: str, path: Path, where: str) -> datetime:
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise _fail(path, where, "は日時（ISO 8601）にしてください") from None
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise _fail(path, where, "にタイムゾーンがありません")
    return moment


def host_to_data(host: KnownHost) -> dict[str, Any]:
    """記録1件のファイルの中身（辞書）。"""
    return {
        "key_type": host.key_type,
        "key_base64": host.key_base64,
        "fingerprint": host.fingerprint,
        "accepted_at": host.accepted_at.isoformat(),
        "device": host.device,
    }


def to_data(known: KnownHosts) -> dict[str, Any]:
    """known_hosts.json の中身（辞書）。"""
    return {"schema_version": SCHEMA_VERSION, "hosts": {t: host_to_data(h) for t, h in known.hosts.items()}}
