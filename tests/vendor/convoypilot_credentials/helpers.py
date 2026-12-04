"""テスト用のメモリの keyring。本物の OS の資格情報の保管を使わない。

ConvoyPilot（2e09088）の tests/support/keyring.py の MemoryKeyring を写し、失敗させる口（fail_on・fail_on_ops）と
呼び出しの記録（calls）を足した（足した点は vendor.toml に書いた。写し元の fail_next と items はそのまま）。
tests/conftest.py が、すべてのテストでこれに差し替える。
"""

from __future__ import annotations

import keyring.backend
import keyring.errors


class MemoryKeyring(keyring.backend.KeyringBackend):
    """`items` は `(service, username)` → 値。`fail_next` に例外のクラスを入れると、次の1回の呼び出しで投げる。
    `fail_on` に username の集合を入れると、その項目への呼び出しはいつも失敗する（`fail_on_ops` で操作を絞れる）。"""

    priority = 1  # type: ignore[assignment]

    def __init__(self) -> None:
        super().__init__()
        self.items: dict[tuple[str, str], str] = {}
        self.fail_next: type[Exception] | None = None
        self.fail_on: set[str] = set()
        self.fail_on_ops: set[str] = {"get", "set", "delete"}
        self.calls: list[tuple[str, str, str]] = []  # (操作, service, username)。値は入れない

    def _maybe_fail(self, op: str, username: str) -> None:
        if self.fail_next is not None:
            exc, self.fail_next = self.fail_next, None
            raise exc("テストで起こした失敗")
        if username in self.fail_on and op in self.fail_on_ops:
            raise keyring.errors.KeyringError("テストで起こした失敗")

    def get_password(self, service: str, username: str) -> str | None:
        self.calls.append(("get", service, username))
        self._maybe_fail("get", username)
        return self.items.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.calls.append(("set", service, username))
        self._maybe_fail("set", username)
        self.items[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.calls.append(("delete", service, username))
        self._maybe_fail("delete", username)
        try:
            del self.items[(service, username)]
        except KeyError:
            raise keyring.errors.PasswordDeleteError("項目がない") from None
