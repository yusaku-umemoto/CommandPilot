"""控えつきの OS の保管庫（REQ-69）。

写した ``SecretStore``（settings/credentials/store.py）は直さず、継承して控え（settings/secret_index.py）を足す。
- 書く（空のパスワードの印を含む）→ 書けたら「保存済み」（末尾は書かない）
- 消す → 項目を消す（名前をファイルに残さない。呼ぶ側が「未設定」を残したいときは ``mark_missing`` を呼ぶ）
- 読む（使うとき）→ 値があれば「保存済み」、無ければ「未設定」に直す（状態が変わったときだけ書く）
- 保管庫が使えない誤りのときは、控えに触れない

控えを読む口（``state``）は鍵を読まない。
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from commandpilot.settings.credentials.store import SecretStore
from commandpilot.settings.secret_index import SecretIndex

SAVED: Final = "saved"
MISSING: Final = "missing"
UNKNOWN: Final = "unknown"


def indexed_store(credentials_file: Path) -> IndexedSecretStore:
    """OS の保管庫（控えつき）。控えは credentials.toml と同じフォルダの secret-index.json。"""
    return IndexedSecretStore(index=SecretIndex.beside(credentials_file))


class IndexedSecretStore(SecretStore):
    def __init__(self, service: str | None = None, index: SecretIndex | None = None) -> None:
        super().__init__(service)
        self._index = index

    def __repr__(self) -> str:
        return f"IndexedSecretStore(service={self.service!r})"

    @property
    def index(self) -> SecretIndex | None:
        return self._index

    def get(self, username: str) -> str | None:
        value = super().get(username)  # 保管庫が使えなければここで例外（控えには触れない）
        if self._index is not None:
            self._index.sync(self.service, username, saved=value is not None)
        return value

    def set(self, username: str, value: str) -> None:
        super().set(username, value)
        if self._index is not None:
            self._index.record_saved(self.service, username)

    def delete(self, username: str) -> bool:
        found = super().delete(username)
        if self._index is not None:
            self._index.forget(self.service, username)
        return found

    def state(self, username: str) -> str:
        """控えだけから見た状態（saved・missing・unknown）。鍵は読まない。"""
        if self._index is None:
            return UNKNOWN
        entry = self._index.lookup(self.service, username)
        if entry is None:
            return UNKNOWN
        return SAVED if entry.saved else MISSING

    def mark_saved(self, username: str) -> None:
        """「保存済み」を控えに書く（鍵は読まない。末尾は書かない）。フォルダがまだ無くて書けなかった保存の分を、後から書くのに使う。"""
        if self._index is not None:
            self._index.record_saved(self.service, username)

    def mark_missing(self, username: str) -> None:
        """「未設定」を控えに書く（鍵は読まない）。"""
        if self._index is not None:
            self._index.record_missing(self.service, username)
