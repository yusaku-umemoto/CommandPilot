"""keyring の読み書き（ADR-0013 決定1）。

backend は keyring のその時の設定に任せる（テストは conftest でメモリの backend に差し替える）。
値はキャッシュしない。例外の文には keyring の username と失敗した例外のクラス名だけを入れる。
"""

from __future__ import annotations

from typing import Final

import keyring
import keyring.errors

from commandpilot.settings.credentials.errors import KeyringUnavailable
from commandpilot.settings.credentials.naming import keyring_service

# パスワードなしの資格情報として keyring に入れる印（ADR-0047 決定11、REQ-39）。
# OS ごとの空の文字列の扱いを確かめていないので、空は入れずにこの印を入れ、読むときに空へ戻す
EMPTY_PASSWORD_MARK: Final = "<commandpilot:empty-password>"


class SecretStore:
    def __init__(self, service: str | None = None) -> None:
        self.service: str = keyring_service() if service is None else service

    def __repr__(self) -> str:
        return f"SecretStore(service={self.service!r})"

    def get(self, username: str) -> str | None:
        """無ければ `None`。パスワードなしの印は `""` に戻す。"""
        try:
            value = keyring.get_password(self.service, username)
        except keyring.errors.KeyringError as e:
            raise KeyringUnavailable(username, type(e).__name__) from None
        return "" if value == EMPTY_PASSWORD_MARK else value

    def set(self, username: str, value: str) -> None:
        try:
            keyring.set_password(self.service, username, value)
        except keyring.errors.KeyringError as e:
            raise KeyringUnavailable(username, type(e).__name__) from None

    def set_empty(self, username: str) -> None:
        """パスワードなしとして保存する（keyring には印を入れる）。"""
        self.set(username, EMPTY_PASSWORD_MARK)

    def delete(self, username: str) -> bool:
        """消したら `True`、もともと無ければ `False`。"""
        try:
            keyring.delete_password(self.service, username)
        except keyring.errors.PasswordDeleteError:
            return False
        except keyring.errors.KeyringError as e:
            raise KeyringUnavailable(username, type(e).__name__) from None
        return True
