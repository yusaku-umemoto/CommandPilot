"""送ってよいかの確認の入口（ADR-0018 決定1、ADR-0017）。許可の出どころは2種類。

- ``UserChoice``：利用者が明示して選んだ（そのプロファイルの ID を持つ）
- ``FolderGrant``：機器のフォルダの許可（機器の名前とプロファイルの ID を持つ）

フォルダの許可を確かめる処理（``FolderPermission``）は外から差し込む形にする。機器一覧・フォルダはまだ無いので、
差し込みが無い間は、フォルダの許可は必ず断る（後の機器一覧の依頼書でつなぐ）。
許可の出どころが無い（None）ときも断る。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from commandpilot.llm.gateway import reasons


@dataclass(frozen=True)
class UserChoice:
    """利用者が明示して選んだプロファイル。"""

    profile_id: str


@dataclass(frozen=True)
class FolderGrant:
    """機器のフォルダが許したプロファイル。許しているかは FolderPermission で確かめる。"""

    device: str
    profile_id: str
    # REQ-65：乗り込んだ先など、調査メモに出力が入った別の機器。足した機器のフォルダも全部が許しているときだけ送ってよい（厳しい側）
    also: tuple[str, ...] = ()


PermissionSource = UserChoice | FolderGrant | None


class FolderPermission(Protocol):
    """機器のフォルダがこのプロファイルへの送信を許しているか（後の依頼書で実体をつなぐ）。"""

    def allows(self, device: str, profile_id: str) -> bool: ...


def check_permission(
    source: PermissionSource, profile_id: str, folder_permission: FolderPermission | None
) -> str | None:
    """送ってよければ None、だめなら理由（reasons の名前）を返す。"""
    if source is None:
        return reasons.NO_PERMISSION
    if source.profile_id != profile_id:
        return reasons.PROFILE_MISMATCH
    if isinstance(source, UserChoice):
        return None
    if folder_permission is None:
        return reasons.FOLDER_PERMISSION_UNAVAILABLE
    try:
        allowed = folder_permission.allows(source.device, source.profile_id)
        for other in source.also:  # 足した機器（乗り込み先など）も、全部が許していること
            allowed = allowed is True and folder_permission.allows(other, source.profile_id) is True
    except Exception:  # noqa: BLE001 - 確かめられないときは許可しない
        return reasons.FOLDER_PERMISSION_UNAVAILABLE
    return None if allowed is True else reasons.FOLDER_NOT_ALLOWED
