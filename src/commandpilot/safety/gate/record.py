"""ゲートが作業記録に書く出来事の口（ADR-0022 決定1。REQ-42）。

ゲートは、作業記録（``tasks/record.py``）も流れ（``flows/``）も import しない（ADR-0004）。代わりに、**書く口と作業の ID だけ**を持つ型（``RecordSink``）を受け取る。
今の作業記録（``TaskRecord``）が、そのまま当てはまる（``append(種類, 欄の辞書)`` と ``task_id``）。

出来事の種類の名前は、この1か所に置く（欄名は今の作業記録の口に合わせて ``type``。ADR-0022 の例にある ``kind`` ではない）。書く順番（試験が見る）：
提案 → 判定 → 承認を求めた → 承認された／断られた → 送ります → 送った → 出力を受けた。

秘密を書かない決まり：
- コマンドの文は、伏せ字を通してから書く（``Events.masked``）
- 出力は、LLM に渡してよいときだけ、伏せ字を通して書く。許可の無いフォルダの機器・秘密ファイルの印・パスワードの画面では、書かない（端末ログの位置だけ）
- 端末ログの位置は、ファイル名と「受け取った文字の通し番号」（ADR-0022 の例は行の番号）

書けなかったら、送る前の出来事では送らずに止める（``Events.put`` が偽を返す）。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Final, Protocol

from commandpilot.safety.masking import mask_text

# 出来事の種類（作業記録の ``type`` の値）
PROPOSED: Final = "command_proposed"  # コマンドを提案した
JUDGED: Final = "gate_judged"  # 送信ゲートの判定（分類・印・理由）
APPROVAL_ASKED: Final = "approval_asked"  # 承認を求めた
APPROVAL_GRANTED: Final = "approval_granted"  # 承認された
APPROVAL_DECLINED: Final = "approval_declined"  # 断られた
SENDING: Final = "command_sending"  # 送ります（機器へ書く直前）
SENT: Final = "command_sent"  # 送った（端末ログの位置）
SEND_UNKNOWN: Final = "send_unknown"  # 送れたか不明
OUTPUT: Final = "output_received"  # 出力を受けた（端末ログの位置。出力そのものは伏せ字の後で、LLM に渡してよいときだけ）
HUMAN_ASKED: Final = "human_asked"  # 人に聞いた
HUMAN_ANSWERED: Final = "human_answered"  # 人が答えた
STOPPED: Final = "gate_stopped"  # 止まった（理由）
PAGER_ANSWERED: Final = "pager_answered"  # ページャに答えた回数
REPLY_SENT: Final = "reply_sent"  # 確認の質問に答えた
PRECHECK_REDONE: Final = "precheck_redone"  # 事前確認をやり直した知らせ（作業の ID・機器・時刻）
AI_SHELL_STARTED: Final = "ai_shell_started"  # REQ-63：AI 用のシェルの立ち上げの文を送った（送信ゲートの出来事ではない。AI の手の数・送った数に数えない）
AI_SHELL_CHECKED: Final = "ai_shell_checked"  # REQ-63：確かめの文の結果
AI_SHELL_LEFT: Final = "ai_shell_left"  # REQ-63：AI 用のシェルの外へ出た（半自動を止めた）
AI_SHELL_EXIT: Final = "ai_shell_exit"  # REQ-63：作業の終わりに exit を送った（送れなかった・送らなかったときも理由を書く）
STANDING_READ_USED: Final = "standing_read_used"  # REQ-63：「常に承認」に当たって、承認なしで送った（フォルダ・当たった先頭の語の並び・コマンド）
READ_JUDGED: Final = "read_judged"  # 判定役（LLM）が、一覧に当たらない行を判定した（ADR-0030。答え・理由・モデル・一覧に足す候補）

# REQ-65：ほかの機器への乗り込み（送信ゲートの出来事ではない。ログインと戻りは固定の口から送る。パスワードは書かない）
HOP_LOGIN: Final = "hop_login"  # ログインの口で送ったもの（送ったものの名前 username・password と、送った人 auto・human）
HOP_ENTERED: Final = "hop_entered"  # 乗り込めた（元・先・プロンプト・接続先の確かめの結果）
HOP_FAILED: Final = "hop_failed"  # 乗り込みに失敗した（理由）
HOP_LEFT: Final = "hop_left"  # 戻った（元・先・戻れたか）
HOP_EXIT: Final = "hop_exit"  # 戻るための固定の文を送った
HOP_ROUTE: Final = "hop_route"  # 道を選んだ（経路の種類 tab・in_session、踏み台、使い回し、経路 A を飛ばした理由・失敗の理由。REQ-67）

EVENT_KINDS: Final = (
    PROPOSED,
    JUDGED,
    APPROVAL_ASKED,
    APPROVAL_GRANTED,
    APPROVAL_DECLINED,
    SENDING,
    SENT,
    SEND_UNKNOWN,
    OUTPUT,
    HUMAN_ASKED,
    HUMAN_ANSWERED,
    STOPPED,
    PAGER_ANSWERED,
    REPLY_SENT,
    PRECHECK_REDONE,
    READ_JUDGED,
    AI_SHELL_STARTED,
    AI_SHELL_CHECKED,
    AI_SHELL_LEFT,
    AI_SHELL_EXIT,
    STANDING_READ_USED,
    HOP_LOGIN,
    HOP_ENTERED,
    HOP_FAILED,
    HOP_LEFT,
    HOP_EXIT,
    HOP_ROUTE,
)


class RecordSink(Protocol):
    """作業記録の口の型（``tasks.record.TaskRecord`` がそのまま当てはまる）。"""

    @property
    def task_id(self) -> str: ...

    def append(self, kind: str, fields: dict[str, Any]) -> dict[str, Any]: ...


class AuditSink(Protocol):
    """監査ログの口の型（``safety.audit.AuditLog`` がそのまま当てはまる）。コマンドの文は渡さない（ハッシュと分類だけ。決定者の回答）。"""

    def record(self, kind: str, *, task_id: str | None = None, **fields: Any) -> object: ...


class Events:
    """作業記録へ書く係。伏せ字を通す・書けないときは偽を返す（例外で送る処理を壊さない）。"""

    def __init__(self, sink: RecordSink | None, *, known_secrets: Iterable[str] = ()) -> None:
        self._sink = sink
        self._secrets = tuple(known_secrets)

    @property
    def available(self) -> bool:
        return self._sink is not None

    @property
    def task_id(self) -> str:
        return self._sink.task_id if self._sink is not None else ""

    def masked(self, text: str) -> str:
        """伏せ字を通した文字（コマンドの文・出力を書く前に必ず通す）。"""
        return mask_text(text, self._secrets).text

    def put(self, event: str, /, **fields: Any) -> bool:
        """1つの出来事を書く。書けたら真。口が無い・書けなかったら偽。"""
        if self._sink is None:
            return False
        try:
            self._sink.append(event, dict(fields))
        except Exception:
            return False
        return True


__all__ = ["EVENT_KINDS", "AuditSink", "Events", "RecordSink"]
