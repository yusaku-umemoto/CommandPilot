"""確認した資料を、部品の依頼に足す前の確かめ（REQ-72 の機器つきの流れが使う。ログの調査・CLI からは資料を渡さない。REQ-75）。

足す前に、(1) その部品の送り先（プロファイル・モデル）が、確認の画面（CLI は端末の確認）で見せた一覧にあること、
(2) 最初に資料を載せる呼び出しの前に、監査ログ ``llm_attachments_sent`` を書けること、を確かめる。
どちらかが外れたら、資料を載せたものは送らない（``NotSent``）。作業記録には、止めた理由（``attachments_blocked``）を書く。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from commandpilot.flows.attachments.payload import ConfirmedAttachments, DestinationKey
from commandpilot.llm.gateway import Gateway, NotSent, reasons


@dataclass
class AttachmentSender:
    """作業1つに1つ。資料を載せた最初の呼び出しの前に、監査ログを1回だけ書く。"""

    attachments: ConfirmedAttachments | None
    gateway: Gateway
    audit: Any  # AuditLog（record(kind, **fields)）。None なら、資料があるときは送らない
    task_id: str
    record: Callable[..., None]  # 作業記録へ書く口（種類, **欄）
    audited: bool = False

    def apply(self, llm_request, profile_id: str):  # noqa: ANN001, ANN201
        """部品の依頼に資料の区切りと画像を足す（渡さない部品は、そのままの依頼を返す）。足せなければ NotSent。"""
        attachments = self.attachments
        if attachments is None or not attachments.documents and not attachments.images:
            return llm_request
        extended = attachments.apply(llm_request)
        if extended is llm_request:  # この部品には資料を渡さない
            return llm_request
        info = self.gateway.profile_info(profile_id)
        key = DestinationKey(llm_request.part_name, profile_id, (info.model or "") if info is not None else "")
        if not attachments.allows(key):
            self.record("attachments_blocked", part=llm_request.part_name, reason="destination_changed")
            return NotSent(reasons.ATTACHMENT_DESTINATION_CHANGED, profile=info)
        if not self.audited:
            try:
                if self.audit is None:
                    raise RuntimeError("no audit")
                self.audit.record(
                    "llm_attachments_sent", task_id=self.task_id, **attachments.record_view(),
                    destinations=[destination.as_dict() for destination in attachments.destinations],
                )
            except Exception:  # noqa: BLE001 - 監査ログに書けないときは、資料を載せたものを送らない（型の名前だけ残す）
                self.record("attachments_blocked", part=llm_request.part_name, reason="audit_unwritable")
                return NotSent(reasons.ATTACHMENT_AUDIT_FAILED, profile=info)
            self.audited = True
        return extended


__all__ = ["AttachmentSender"]
