"""1手を実行した結果（ADR-0013 決定3、ADR-0021 決定2。REQ-42）。

結果の種類は11（どれも、理由・説明・次にできることを持てる）：
- 送る前に止まった（``STOPPED``）：1回目の判定の結果（``gate``）をそのまま持つ。機器へは何も送っていない
- 終わった・想定どおり（``FINISHED``）／終わった・想定外（``UNEXPECTED``。終了コードの検査が外れた）
- N 秒待った（``WAITED``）：終わりは確かめていない
- 人に渡した（``HANDED_OVER``）：入力待ち（パスワード・確認の質問・ページャなど）か、長く止まって人が操作すると答えた
- 変わった（``CHANGED``）：プロンプト・シェル・接続先（``change`` に種類）。残りの手を捨てて考え直させるのは流れ
- 送れたか不明（``SEND_UNKNOWN``）：送り直さない。人の答えを持つ
- 中止された（``ABORTED``）：人の中止・Ctrl+C・手動への切り替え。続きは送らない
- 長く止まって止めた（``STALLED``）
- 送れなかった（``NOT_SENT``）：端末ログの止め・閉じた・AI の番を失った（送信の口が1文字も書かなかった）
- 終わりが確かめられなかった（``UNCERTAIN``）：終わりの合図が無いまま元のプロンプトに戻った。成功にせず、すぐ止める（Claude の判断で足した種類）

止まる種類（終了コードの表への入り口。cli/exit_codes.py）：送れたか不明 → 送れたか不明（1）、承認待ち → 承認待ち（5）、終わった（想定外を含む）・N 秒待った → なし、
それ以外 → 人の判断が要る（3）。

``output`` は、つないだ出力（**伏せ字の前**）。LLM の関所に渡すのは REQ-38 で、そこで機器のフォルダの許可と伏せ字を当てる。``llm`` が「渡してよいか」の印。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from commandpilot.safety.gate.hop_form import HopPlan
from commandpilot.safety.gate.hop_route import RouteInfo
from commandpilot.safety.gate.llm_flag import LlmFlag
from commandpilot.safety.gate.port import StopKind
from commandpilot.safety.gate.reasons import StopReason
from commandpilot.safety.gate.result import GateResult, GateStatus
from commandpilot.safety.gate.target import TargetCheck


class RunStatus(Enum):
    STOPPED = "stopped"
    FINISHED = "finished"
    UNEXPECTED = "unexpected"
    WAITED = "waited"
    HANDED_OVER = "handed_over"
    CHANGED = "changed"
    SEND_UNKNOWN = "send_unknown"
    ABORTED = "aborted"
    STALLED = "stalled"
    NOT_SENT = "not_sent"
    UNCERTAIN = "uncertain"  # 終わりが確かめられなかった（終わりの合図が無いまま元のプロンプトに戻った）。成功にしない
    HOP_OPENED = "hop_opened"  # 新しいタブ（登録の経路）で行き先を開いた（REQ-67）。今の機器には何も送っていない。ログインと確かめは開く口が済ませている
    HOP_SENT = "hop_sent"  # 乗り込みのコマンドを送った（REQ-65）。プロンプトは待たない。ログインと確かめは乗り込みの部品（hop.py）がする


# 変わったものの種類（``RunResult.change``）
CHANGE_PROMPT = "prompt"
CHANGE_SHELL = "shell"
CHANGE_TARGET = "target"

# 送信の口の札（terminal/sendport.py の SENT・DROPPED・UNKNOWN と同じ値）
TICKET_SENT = "sent"
TICKET_DROPPED = "dropped"
TICKET_UNKNOWN = "unknown"


@dataclass(frozen=True)
class LineOutcome:
    """送った1行の結果。``ticket`` は送信の口の札（送れなかった行は ``dropped``、送ろうとしなかった行は None）。"""

    raw: str
    text: str  # 実際に送った文字（目印つき）
    marker_id: str | None
    skip_reason: str | None
    ticket: str | None = None
    exit_code: int | None = None
    exit_status: str | None = None  # exit_check の expected・unexpected・no_verdict
    exit_text: str = ""
    log_before: int | None = None  # 送る前の、受け取った文字の通し番号
    log_after: int | None = None  # 終わりを決めたときの通し番号

    def to_dict(self) -> dict[str, object]:
        return {
            "raw": self.raw,
            "text": self.text,
            "marker_id": self.marker_id,
            "skip_reason": self.skip_reason,
            "ticket": self.ticket,
            "exit_code": self.exit_code,
            "exit_status": self.exit_status,
            "exit_text": self.exit_text,
            "log_before": self.log_before,
            "log_after": self.log_after,
        }


@dataclass(frozen=True)
class PagerCount:
    """ページャの回数（作業記録に残す）。"""

    pages: int = 0
    spaces: int = 0
    quits: int = 0
    truncated: bool = False

    def to_dict(self) -> dict[str, object]:
        return {"pages": self.pages, "spaces": self.spaces, "quits": self.quits, "truncated": self.truncated}


@dataclass(frozen=True)
class RunResult:
    status: RunStatus
    device: str
    gate: GateResult | None = None  # 1回目の判定の結果（送る前に止まったときは、止まった理由を持つ）
    stop: StopReason | None = None
    stop_detail: str = ""
    lines: tuple[LineOutcome, ...] = ()
    output: str = ""  # つないだ出力（伏せ字の前）
    pager: PagerCount = field(default_factory=PagerCount)
    llm: LlmFlag | None = None
    change: str | None = None  # CHANGE_*
    scene: str | None = None  # 送れたか不明の場面（port.SEND_UNKNOWN_SCENES）
    human_answer: str | None = None  # 送れたか不明への人の答え（sent・not_sent・unsure・no_answer）
    target_after: TargetCheck | None = None  # 送った後の接続先の確認
    waiting: str | None = None  # 人に渡した入力待ちの種類（password・confirm・pager・continuation・fullscreen・stall）
    reply_sent: bool = False  # 確認の質問に答えた
    awaiting_approval: bool = False  # 確認の質問への答えの承認を聞けなかった
    notes: tuple[str, ...] = ()
    task_id: str = ""
    hop: HopPlan | None = None  # 乗り込みのコマンドを送ったとき（HOP_SENT）・新しいタブで開けたとき（HOP_OPENED）の中身。行き先の機器名つき
    route: RouteInfo | None = None  # 道を選んだときの中身（経路の種類・踏み台・経路 A の失敗の理由。REQ-67）
    opened: object | None = None  # HOP_OPENED のとき：流れ側が作った、開けたもの（ゲートは中身を見ない）

    @property
    def sent_any(self) -> bool:
        """1行でも機器へ送ったか（送れたか不明の行を含む）。"""
        return any(line.ticket in (TICKET_SENT, TICKET_UNKNOWN) for line in self.lines)

    @property
    def stop_kind(self) -> StopKind | None:
        """止まった種類（終了コードの表への入り口）。止まっていない（終わった・N 秒待った）ときは None。"""
        if self.status is RunStatus.SEND_UNKNOWN:
            return StopKind.SEND_UNKNOWN
        if self.status in (RunStatus.FINISHED, RunStatus.UNEXPECTED, RunStatus.WAITED, RunStatus.HOP_SENT, RunStatus.HOP_OPENED):
            return None
        if self.awaiting_approval or (self.gate is not None and self.status is RunStatus.STOPPED and self.gate.status is GateStatus.AWAITING_APPROVAL):
            return StopKind.AWAITING_APPROVAL
        return StopKind.NEEDS_HUMAN

    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status.value,
            "device": self.device,
            "gate": self.gate.to_dict() if self.gate is not None else None,
            "stop": self.stop.to_dict() if self.stop is not None else None,
            "stop_detail": self.stop_detail,
            "stop_kind": self.stop_kind.value if self.stop_kind is not None else None,
            "lines": [line.to_dict() for line in self.lines],
            "output": self.output,
            "pager": self.pager.to_dict(),
            "llm": self.llm.to_dict() if self.llm is not None else None,
            "change": self.change,
            "scene": self.scene,
            "human_answer": self.human_answer,
            "target_after": self.target_after.to_dict() if self.target_after is not None else None,
            "waiting": self.waiting,
            "reply_sent": self.reply_sent,
            "notes": list(self.notes),
            "task_id": self.task_id,
            "hop": {"source": self.hop.source, "dest": self.hop.dest, "text": self.hop.text} if self.hop is not None else None,
            "route": self.route.fields() if self.route is not None else None,
        }
