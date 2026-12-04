"""設定の覚え方（REQ-33）のテストの共通の道具。値はすべて架空。keyring はメモリ（conftest の memory_keyring）。

``Rig`` は、②③を試す1台のパソコン：空の ``Home``・切り替えられる保管庫・監査ログ・暗号の弱い設定（テストを速くする）。
``make_file`` は、別のパソコンの設定を書き出した ``.cpconf`` を作る（②の「前回のファイル」にする）。
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

from commandpilot.safety.storage.session import StorageSession
from commandpilot.settings.config import STORAGE_FILE, STORAGE_PERSISTENT
from commandpilot.settings.storage.memory_secrets import SwitchableSecretStore
from commandpilot.safety.transfer.exporting import export_config
from commandpilot.settings.transfer import bundle as bundles
from tests.transfer_support import FAST_KDF, NOW, PASSPHRASE, Home

SERVICES = ("Google", "Dropbox", "OneDrive", "iCloud", "Box", "SharePoint")


def make_file(root: Path, name: str = "last.cpconf", *, kinds: Iterable[str] = bundles.DEFAULT_KINDS, passphrase: str | None = PASSPHRASE,
              confirm: bool = True) -> Path:
    """別のパソコン（``root/src``）の設定を書き出したファイルを作る。"""
    source = Home(root / "src").fill(confirm=confirm)
    return export_config(source.paths, root / name, tuple(kinds), passphrase, audit=source.audit("gui"), store=source.store, now=NOW,
                         kdf=FAST_KDF).path


class Rig:
    """②③を試す1台のパソコン。``me`` は空の Home（設定のフォルダは ``root/me/settings``）。"""

    def __init__(self, root: Path, *, mode: str = STORAGE_FILE, last_file: Path | str = "", entrance: str = "gui") -> None:
        self.root = root
        self.me = Home(root / "me")
        self.secrets = SwitchableSecretStore(self.me.store.service)  # OS の保管庫は、このパソコンの Home が使うものと同じ
        self.paths = self.me.paths
        self.audit = self.me.audit(entrance)
        self.session = StorageSession(self.paths, self.audit, self.secrets, mode=mode, last_file=str(last_file), kdf=FAST_KDF,
                                      now=lambda: NOW)
        self.events = 0
        self.session.on_change = self._count

    def _count(self) -> None:
        self.events += 1

    def begin(self) -> Rig:
        self.session.begin()
        return self

    # ---- 見る ----
    def local_files(self) -> list[str]:
        """手元の設定フォルダ・データのフォルダにできたファイル（監査ログと config.toml は除く）。"""
        found = []
        for base in (self.root / "me",):
            for path in sorted(base.rglob("*")):
                if path.is_file() and path.name not in ("audit.jsonl", "config.toml") and "audit" not in path.parts:
                    found.append(str(path.relative_to(base)))
        return found

    def audit_entries(self) -> list[dict]:
        path = self.paths.audit_file
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]

    def audit_kinds(self) -> list[str]:
        return [entry["kind"] for entry in self.audit_entries()]

    def os_secret_names(self) -> list[str]:
        """OS の保管庫（このパソコンの service）に入っている機器のパスワードの項目名。"""
        from commandpilot.settings.credentials.naming import credential_username

        names = []
        for name in ("lab-cred", "key-cred"):
            for kind in ("login", "enable", "ssh_key_passphrase"):
                username = credential_username(name, kind)
                if self.secrets.os_store.get(username) is not None:
                    names.append(username)
        return names


def persistent_session(rig_root: Path) -> Rig:
    return Rig(rig_root, mode=STORAGE_PERSISTENT)
