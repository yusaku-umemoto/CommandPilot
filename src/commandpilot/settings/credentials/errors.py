"""資格情報の例外（ADR-0013。REQ-18 の「この REQ で決めること」1）。

すべて `CredentialError` の子。例外の文・`repr`・属性に秘密の値を入れない。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

CREDENTIAL_UNAVAILABLE_REASONS: Final = ("not_bound", "not_stored", "keyring_error")
SECRET_UNAVAILABLE_REASONS: Final = (
    "position_not_allowed",
    "not_bound_to_device",
    "ref_invalid",
    "not_stored",
    "keyring_error",
    # 閉めた入力（REQ-61）が別の機器のもの・開けない・値の検査に通らない
    "sealed_invalid",
)


class CredentialError(Exception):
    pass


class SecretValueRejected(CredentialError):
    """保存する値・一時の秘密が値の検査に通らない。`errors` は検査のコードだけ。"""

    def __init__(self, errors: Iterable[str]) -> None:
        self.errors: tuple[str, ...] = tuple(errors)
        super().__init__(f"秘密の値が検査に通らない（{'、'.join(self.errors)}）")


class CredentialNotFound(CredentialError):
    """参照名の索引に行がない。"""

    def __init__(self, ref: str, credential_type: str | None = None) -> None:
        self.ref = ref
        self.credential_type = credential_type
        where = ref if credential_type is None else f"{ref}（{credential_type}）"
        super().__init__(f"資格情報の参照名が索引にない: {where}")


class CredentialUnavailable(CredentialError):
    """`CredentialProvider` が値やユーザー名を返せない。"""

    def __init__(self, credential_type: str, ref: str, reason: str) -> None:
        if reason not in CREDENTIAL_UNAVAILABLE_REASONS:
            raise ValueError(f"CredentialUnavailable の reason が列挙の外: {reason!r}")
        self.credential_type = credential_type
        self.ref = ref
        self.reason = reason
        super().__init__(f"資格情報を使えない（種別 {credential_type}、参照名 {ref!r}、理由 {reason}）")


class SecretUnavailable(CredentialError):
    """送る直前の秘密の展開ができない。"""

    def __init__(self, ref: str, secret_type: str, reason: str) -> None:
        if reason not in SECRET_UNAVAILABLE_REASONS:
            raise ValueError(f"SecretUnavailable の reason が列挙の外: {reason!r}")
        self.ref = ref
        self.secret_type = secret_type
        self.reason = reason
        super().__init__(f"秘密を展開できない（参照名 {ref!r}、種別 {secret_type}、理由 {reason}）")


class KeyringUnavailable(CredentialError):
    """keyring の読み書きの失敗。`username` は keyring の項目の名前（値ではない）。"""

    def __init__(self, username: str, cause: str = "") -> None:
        self.username = username
        detail = f"（{cause}）" if cause else ""
        super().__init__(f"OS の資格情報の保管を読み書きできない: {username}{detail}")


class EntranceNotAllowed(CredentialError):
    """保存・削除の入口が `gui`・`cli` でない（ADR-0013 決定10）。"""

    def __init__(self, entrance: str) -> None:
        self.entrance = entrance
        super().__init__(f"資格情報の保存・削除は GUI と CLI からだけ行える（入口 {entrance}）")
