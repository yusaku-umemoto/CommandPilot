"""関所に渡す「フォルダの許可の確かめ」（ADR-0017 決定2、ADR-0018 決定1。REQ-38）。

関所（``llm/gateway``）は、機器のフォルダの許可（``FolderGrant``：機器の名前とプロファイルの ID）を、外から差し込まれたこの確かめで引く
（関所は機器一覧も保護された設定も知らない）。引く先は**保護された設定の「今効いている値」**（``safety/protected``）：ファイルの値と、最後に画面で保存した値の
安全なほう（LLM の許可は両方で許しているプロファイルだけ）。手で下げた値は、画面で確かめるまで効かない。

機器が一覧に無い・許可の一覧にプロファイルが無いときは、許さない（確かめられないときも許さない）。
"""

from __future__ import annotations

from collections.abc import Sequence

from commandpilot.safety.protected.guard import Effective


class ProtectedFolderPermission:
    """機器のフォルダが、このプロファイルへの送信を許しているか（``llm.gateway.FolderPermission`` の形）。"""

    def __init__(self, protected: Effective) -> None:
        self._protected = protected

    def allows(self, device: str, profile_id: str) -> bool:
        found = self._protected.devices.find_device(device)
        if found is None:
            return False
        return self._protected.device(found).allows_llm(profile_id)  # 「すべてのプロファイル」（REQ-70）はあとから追加したものも許す


def allowed_profiles(protected: Effective, device: str, available: Sequence[str] = ()) -> tuple[str, ...]:
    """機器のフォルダが許している LLM のプロファイルの ID（今効いている値。機器が無ければ空）。
    「すべてのプロファイル」（REQ-70）のときは、今あるプロファイルの ID（``available``。読み込んだプロファイルの一覧の ID）すべて。"""
    found = protected.devices.find_device(device)
    if found is None:
        return ()
    safety = protected.device(found)
    if safety.llm_all:
        return tuple(available)
    return tuple(safety.llm_profiles)


__all__ = ["ProtectedFolderPermission", "allowed_profiles"]
