"""設定の書き出し・取り込みの共通部分（REQ-32）：置き場所・誤り・手元の設定の読み方・ファイルの書き方。

画面と CLI は、同じこの部品（exporting.py・importing.py）を使う。秘密（パスワード・合言葉）は、受け取ったら使うだけで覚えず、
誤りの文・結果・監査ログに入れない。
"""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from commandpilot.safety.protected.guard import ProtectedPaths
from commandpilot.safety.transfer.errors import TransferError
from commandpilot.safety.transfer.filewrite import write_new_file  # noqa: F401  （書く処理は別のファイル。ホスト鍵の記録を書く口の見張りの試験のため）
from commandpilot.settings.credentials.book import CredentialsFileError, load_credentials
from commandpilot.settings.credentials.errors import CredentialError, KeyringUnavailable
from commandpilot.settings.credentials.naming import credential_username
from commandpilot.settings.credentials.store import SecretStore
from commandpilot.settings.devices.store import DevicesFileError, devices_path, load_devices
from commandpilot.settings.paths import Locations, audit_log_path, known_hosts_path
from commandpilot.settings.storage import memory
from commandpilot.settings.registered.store import RegisteredFileError, commands_path, load_commands
from commandpilot.settings.transfer import bundle as bundles
from commandpilot.settings.transfer.cpconf import EXTENSION, MAX_FILE_BYTES, CpconfError
from commandpilot.terminal.known_hosts import KnownHostsError, load_known_hosts, to_data

BACKUP_DIR_NAME: Final = "backup"


@dataclass(frozen=True)
class TransferPaths:
    """設定の書き出し・取り込みが読み書きする場所。"""

    config_file: Path
    devices_file: Path
    credentials_file: Path
    commands_file: Path
    known_hosts_file: Path
    audit_file: Path
    backup_dir: Path

    @classmethod
    def from_locations(cls, locations: Locations) -> TransferPaths:
        from commandpilot.settings.credentials.book import credentials_path

        return cls(locations.config_file, devices_path(locations), credentials_path(locations), commands_path(locations),
                   known_hosts_path(locations), audit_log_path(locations), locations.settings_dir / BACKUP_DIR_NAME)

    @property
    def protected(self) -> ProtectedPaths:
        return ProtectedPaths(self.config_file, self.devices_file, self.audit_file)

    def digests(self) -> tuple[str, ...]:
        """取り込みの計画を作ったときと今で、設定のファイルが変わっていないかを見る印（中身の SHA-256。無ければ空）。"""
        return tuple(_digest(path) for path in (self.config_file, self.devices_file, self.credentials_file,
                                                self.commands_file, self.known_hosts_file))


def _digest(path: Path) -> str:
    if memory.is_placed(path):  # モード②③（REQ-33）：メモリの置き場所
        return memory.digest(path)
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return ""
    except OSError as exc:
        raise TransferError("config_error", f"{path.name}: 読めません（{exc.strerror or type(exc).__name__}）") from None


def with_extension(path: Path) -> Path:
    """拡張子が .cpconf でなければ足す。"""
    return path if path.name.lower().endswith(EXTENSION) else path.with_name(path.name + EXTENSION)


def read_limited(path: Path) -> bytes:
    """ファイルを読む（大きすぎるものは読まない）。読めなければ ``TransferError``（code は ``read_error``）。

    通常のファイルだけを読む。名前付きパイプ（FIFO）・デバイスなどを渡されても待ち続けないよう、開く前と開いた後（すり替え対策）の両方で確かめ、
    待たずに開く（``O_NONBLOCK``。通常のファイルには効かない。Windows には無いので付けない）。"""
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            raise CpconfError("read_error", f"{path.name}: 通常のファイルではありません")
        if path.stat().st_size > MAX_FILE_BYTES:
            raise CpconfError("too_large", f"ファイルが大きすぎます（{MAX_FILE_BYTES // (1024 * 1024)}MiB まで）")
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise CpconfError("read_error", f"{path.name}: 通常のファイルではありません")
            raw = handle.read(MAX_FILE_BYTES + 1)
    except CpconfError as exc:
        raise TransferError(exc.code, exc.message) from None
    except FileNotFoundError:
        raise TransferError("read_error", f"{path.name}: ファイルがありません") from None
    except OSError as exc:
        raise TransferError("read_error", f"{path.name}: 読めません（{exc.strerror or type(exc).__name__}）") from None
    if len(raw) > MAX_FILE_BYTES:
        raise TransferError("too_large", f"ファイルが大きすぎます（{MAX_FILE_BYTES // (1024 * 1024)}MiB まで）")
    return raw


def current_bundle(paths: TransferPaths, kinds: Iterable[str], store: SecretStore | None = None) -> tuple[bundles.Bundle, int]:
    """今の手元の設定から、入れる種類だけの中身を作る。パスワードを入れるときは保管庫から読む（``store`` が必要）。

    返すのは（中身, 保管庫に無かった秘密の数。ログインのパスワードと、特権のパスワードがあるはずの資格情報の分だけ数える）。
    読めないファイルがあれば ``TransferError``（code は ``config_error``）。保管庫が使えなければ code ``keyring_unavailable``
    （パスワードを黙って抜かない）。
    """
    try:
        ordered = bundles.normalize_kinds(kinds)
    except bundles.BundleError as exc:
        raise TransferError("invalid_input", exc.message) from None
    try:
        devices = load_devices(paths.devices_file) if bundles.KIND_DEVICES in ordered else None
        credentials = (load_credentials(paths.credentials_file)
                       if bundles.KIND_CREDENTIALS in ordered else None)
        commands = load_commands(paths.commands_file) if bundles.KIND_COMMANDS in ordered else None
        host_keys = (to_data(load_known_hosts(paths.known_hosts_file)) if bundles.KIND_HOST_KEYS in ordered else None)
    except (DevicesFileError, CredentialsFileError, RegisteredFileError, KnownHostsError) as exc:
        raise TransferError("config_error", f"ローカルの設定ファイルが読めないので、エクスポートできません：{exc}") from None
    passwords: bundles.Passwords | None = None
    missing = 0
    if bundles.KIND_PASSWORDS in ordered:
        if store is None:
            raise TransferError("keyring_unavailable", "パスワードを含めるには、OS の認証情報ストアが要ります")
        passwords = {}
        try:
            for item in credentials or ():
                entry = {kind: store.get(credential_username(item.name, kind)) for kind in bundles.SECRET_TYPES}
                passwords[item.name] = entry
                if item.auth == "password" and entry["login"] is None:
                    missing += 1
                if item.has_enable and entry["enable"] is None:
                    missing += 1
        except (KeyringUnavailable, CredentialError):
            raise TransferError(
                "keyring_unavailable",
                "OS の認証情報ストアが使えないので、パスワードを含められません。何もエクスポートしていません") from None
    return bundles.Bundle(ordered, devices, credentials, passwords, host_keys, commands), missing
