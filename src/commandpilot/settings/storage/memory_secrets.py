"""メモリだけの保管庫と、OS の保管庫と入れ替えられる保管庫（モード②③。REQ-33。ADR-0028 決定5）。

- ``MemorySecretStore``：値をメモリにだけ持つ保管庫（同じ使い方：読む・書く・空・消す）。OS の保管庫には何も入れない。repr に値を出さない。
  書かれた・消されたときは、メモリの置き場所の書き込みの知らせ（``memory.notify``）を出す（②の書き戻しが、パスワードを入れる種類のときに使う）
- ``SwitchableSecretStore``：中身を OS の保管庫とメモリの保管庫で入れ替えられる保管庫。画面は、これを資格情報の処理と書き出し・取り込みの両方へ渡す。
  AI の API キーは別の部品（settings/llm_keys.py）が OS の保管庫から読むので、どのモードでも変わらない
  ``index=`` を渡すと、OS の保管庫の側だけが控え（settings/secret_index.py。REQ-69）つきになる。メモリの保管庫には控えを付けない
  （メモリのモードは OS の確認が出ず、控えを書くと再起動の後に嘘の「保存済み」が残るため）

OS の保管庫（settings/credentials/store.py）は、ConvoyPilot（UnisonPilot）から写した部品なので、直さず、settings/credentials/ の外（ここ）へ足した。
"""

from __future__ import annotations

import threading
from typing import Final

from commandpilot.settings.credentials.store import EMPTY_PASSWORD_MARK, SecretStore
from commandpilot.settings.secret_index import SecretIndex
from commandpilot.settings.storage import memory
from commandpilot.settings.storage.indexed_secrets import MISSING, SAVED, UNKNOWN, IndexedSecretStore

# メモリの置き場所の書き込みの知らせに使う名前（保管庫の中身が変わったとき）
SECRETS_KEY: Final = "secrets"


class MemorySecretStore(SecretStore):
    """値をメモリにだけ持つ保管庫。"""

    def __init__(self, service: str | None = None) -> None:
        super().__init__(service)
        self._items: dict[str, str] = {}
        self._lock = threading.Lock()

    def __repr__(self) -> str:
        with self._lock:
            return f"MemorySecretStore(items={len(self._items)})"

    def get(self, username: str) -> str | None:
        with self._lock:
            value = self._items.get(username)
        return "" if value == EMPTY_PASSWORD_MARK else value

    def set(self, username: str, value: str) -> None:
        with self._lock:
            self._items[username] = value
        memory.notify(SECRETS_KEY)

    def delete(self, username: str) -> bool:
        with self._lock:
            found = self._items.pop(username, None) is not None
        if found:
            memory.notify(SECRETS_KEY)
        return found

    def count(self) -> int:
        with self._lock:
            return len(self._items)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


class SwitchableSecretStore(SecretStore):
    """中身を OS の保管庫とメモリの保管庫で入れ替えられる保管庫。"""

    def __init__(self, service: str | None = None, index: SecretIndex | None = None) -> None:
        super().__init__(service)
        self._os: SecretStore = IndexedSecretStore(service, index) if index is not None else SecretStore(service)
        self._index = index
        self._memory: MemorySecretStore | None = None

    def __repr__(self) -> str:
        return f"SwitchableSecretStore(mode={'memory' if self._memory is not None else 'os'})"

    @property
    def os_store(self) -> SecretStore:
        return self._os

    @property
    def index(self) -> SecretIndex | None:
        """OS の保管庫の側の控え（渡されていなければ None）。"""
        return self._index

    @property
    def memory_store(self) -> MemorySecretStore | None:
        return self._memory

    @property
    def uses_memory(self) -> bool:
        return self._memory is not None

    def use_memory(self, store: MemorySecretStore | None = None) -> MemorySecretStore:
        self._memory = store if store is not None else MemorySecretStore(self.service)
        return self._memory

    def use_os(self) -> None:
        self._memory = None

    def _current(self) -> SecretStore:
        return self._memory if self._memory is not None else self._os

    def get(self, username: str) -> str | None:
        return self._current().get(username)

    def set(self, username: str, value: str) -> None:
        self._current().set(username, value)

    def set_empty(self, username: str) -> None:
        self._current().set_empty(username)

    def delete(self, username: str) -> bool:
        return self._current().delete(username)


def stored_state(store: SecretStore, username: str) -> str:
    """表示のための状態（saved・missing・unknown）。**OS の保管庫は読まない**（控えだけを見る。控えの無い保管庫は unknown）。
    メモリの保管庫は、メモリを読む（OS の確認は出ない）。"""
    if isinstance(store, SwitchableSecretStore):
        if store.memory_store is not None:
            return stored_state(store.memory_store, username)
        return stored_state(store.os_store, username)
    if isinstance(store, MemorySecretStore):
        return SAVED if store.get(username) is not None else MISSING
    if isinstance(store, IndexedSecretStore):
        return store.state(username)
    return UNKNOWN


def mark_missing(store: SecretStore, username: str) -> None:
    """「未設定」を控えに書く（鍵は読まない。控えの無い保管庫・メモリの保管庫では何もしない）。"""
    if isinstance(store, SwitchableSecretStore):
        if store.memory_store is None:
            mark_missing(store.os_store, username)
    elif isinstance(store, IndexedSecretStore):
        store.mark_missing(username)


def mark_saved(store: SecretStore, username: str) -> None:
    """「保存済み」を控えに書く（鍵は読まない。控えの無い保管庫・メモリの保管庫では何もしない）。"""
    if isinstance(store, SwitchableSecretStore):
        if store.memory_store is None:
            mark_saved(store.os_store, username)
    elif isinstance(store, IndexedSecretStore):
        store.mark_saved(username)
