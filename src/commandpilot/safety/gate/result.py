"""送信ゲートの結果（ADR-0013 決定3。REQ-37）。

結果の種類は5つ（送った・送れたか不明・想定外などは、実際に送る次の依頼で足す）：
- 送ってよい（``READY``）：送る文字（終わりの目印つき）を持つ。この依頼では、ここで止まり、機器へは何も送らない
- 断った（``REFUSED``）：送らない。人が OK しても送らない形（終わらない）や、人が断ったもの
- 人の判断が要る（``NEEDS_HUMAN``）：画面の状態・接続先・伏せ字の記号など。人に渡す
- 承認待ち（``AWAITING_APPROVAL``）：承認が要るが、聞ける人がいない
- 事前確認をやり直す（``RECONFIRM``）：承認から時間がたっている

止まるときは必ず、理由（名前・短い名前・説明・次にできること）を持つ。辞書の形（``to_dict``）にもできる（作業記録と CLI 用）。
結果に含まれる ``llm``（出力を LLM に渡してよいか）は、送ってよいときも止まったときも、分かる範囲で必ず付く。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from commandpilot.safety.classify import Classification, NeverEndsExample
from commandpilot.safety.gate.hop_form import HopPlan
from commandpilot.safety.gate.llm_flag import LlmFlag
from commandpilot.safety.gate.port import StopKind
from commandpilot.safety.gate.reasons import StopReason
from commandpilot.safety.gate.target import TargetCheck


class GateStatus(Enum):
    READY = "ready"
    REFUSED = "refused"
    NEEDS_HUMAN = "needs_human"
    AWAITING_APPROVAL = "awaiting_approval"
    RECONFIRM = "reconfirm"


ANSWERED_BY_HUMAN = "human"  # 人が OK した
ANSWERED_BY_LEDGER = "ledger"  # 同じ中身で、人が前に OK した承認が有効だった


@dataclass(frozen=True)
class SendLine:
    """送る1行。``text`` は終わりの目印を付けたもの（付けない場合は ``skip_reason`` に理由。REQ-35 の決まりのまま）。"""

    raw: str
    text: str
    marker_id: str | None
    skip_reason: str | None
    shell_change: bool

    def to_dict(self) -> dict[str, object]:
        return {"raw": self.raw, "text": self.text, "marker_id": self.marker_id, "skip_reason": self.skip_reason, "shell_change": self.shell_change}


@dataclass(frozen=True)
class ApprovalInfo:
    required: bool
    reasons: tuple[str, ...]  # OK が要る理由（人が読む文）
    reason_codes: tuple[str, ...]
    heavy_read: bool
    must_off: tuple[str, ...]
    stage: str
    unit_configured: str
    unit_effective: str
    unit_note: str
    answered_by: str | None = None  # ANSWERED_BY_HUMAN・ANSWERED_BY_LEDGER・None
    binding_hash: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "required": self.required,
            "reasons": list(self.reasons),
            "reason_codes": list(self.reason_codes),
            "heavy_read": self.heavy_read,
            "must_off": list(self.must_off),
            "stage": self.stage,
            "unit_configured": self.unit_configured,
            "unit_effective": self.unit_effective,
            "unit_note": self.unit_note,
            "answered_by": self.answered_by,
            "binding_hash": self.binding_hash,
        }


@dataclass(frozen=True)
class GateResult:
    status: GateStatus
    device: str
    hostname: str | None = None
    stop: StopReason | None = None
    stop_detail: str = ""
    lines: tuple[Classification, ...] = ()
    approval: ApprovalInfo | None = None
    target: TargetCheck | None = None
    llm: LlmFlag | None = None
    never_ends_examples: tuple[NeverEndsExample, ...] = ()
    notes: tuple[str, ...] = ()
    send: tuple[SendLine, ...] = ()
    batch: bool = False
    hop: HopPlan | None = None  # REQ-65：乗り込みの行のとき、その中身（行き先・足したユーザーなど）

    @property
    def ready(self) -> bool:
        return self.status is GateStatus.READY

    @property
    def stop_kind(self) -> StopKind | None:
        """止まった種類（終了コードの表への入り口）。送ってよいときは None。"""
        if self.status is GateStatus.READY:
            return None
        if self.status is GateStatus.AWAITING_APPROVAL:
            return StopKind.AWAITING_APPROVAL
        return StopKind.NEEDS_HUMAN

    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status.value,
            "device": self.device,
            "hostname": self.hostname,
            "stop": self.stop.to_dict() if self.stop is not None else None,
            "stop_detail": self.stop_detail,
            "stop_kind": self.stop_kind.value if self.stop_kind is not None else None,
            "lines": [line.to_dict() for line in self.lines],
            "approval": self.approval.to_dict() if self.approval is not None else None,
            "target": self.target.to_dict() if self.target is not None else None,
            "llm": self.llm.to_dict() if self.llm is not None else None,
            "never_ends_examples": [example.to_dict() for example in self.never_ends_examples],
            "notes": list(self.notes),
            "send": [line.to_dict() for line in self.send],
            "batch": self.batch,
            "hop": {
                "source": self.hop.source, "dest": self.hop.dest, "text": self.hop.text, "user_added": self.hop.user_added,
                "host_replaced": {"from": self.hop.host_replaced[0], "to": self.hop.host_replaced[1]} if self.hop.host_replaced is not None else None,
                "options_added": [{"option": option, "value": value} for option, value in self.hop.options_added],
                "options_skipped": [{"option": skip.option, "value": skip.value, "reason": skip.reason} for skip in self.hop.options_skipped],
            } if self.hop is not None else None,
        }


@dataclass(frozen=True)
class ReconfirmNotice:
    """「事前確認をやり直した」の知らせの結果。作業記録に書く中身（作業の ID・機器・時刻）を持つ（書く処理は次の依頼）。"""

    accepted: bool
    device: str
    at: datetime
    task_id: str
    reset_count: int = 0
    stop: StopReason | None = None  # 断ったときの理由

    def to_record(self) -> dict[str, object]:
        return {
            "task_id": self.task_id,
            "device": self.device,
            "at": self.at.isoformat(),
            "accepted": self.accepted,
            "reset_count": self.reset_count,
            "stop": self.stop.to_dict() if self.stop is not None else None,
        }
