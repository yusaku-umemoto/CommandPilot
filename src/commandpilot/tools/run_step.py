"""1手を実行（ADR-0021 決定2、ADR-0013、ADR-0004 決定2。REQ-42）。AI が機器へ送る1手を、必ず送信ゲートに通す共通の道具。

流れ：AI の番を取る → ゲートで判定して送る（終わりを待つ） → **必ず返す**（途中で例外が出ても返す）。
送り方は3つ（``Step.mode``）：プロンプトを見る（ふつう）・N 秒待って次へ・続けて送る（まとまり）。どれもゲートの ``run`` を通る。

**承認済みを渡す引数は無い**（ゲート・つなぎ・1手の中身・管理の経路だけ。ADR-0006・0015）。承認の答えは、ゲートが「人に聞く口」から受けたものだけ。
**Break・DTR・RTS を送る口は無い**（ADR-0013 決定1）。AI の番の合言葉は、つなぎ（``GateLink``）の中だけにあり、この道具も持たない。

人が途中で手動に切り替えていたときは、返す処理（``give_back_turn``）は何もしない（人の操作を邪魔しない）。
番が取れない（もう AI の番・接続が閉じている）ときは、ゲートが理由つきで断る（何も送らない）。
"""

from __future__ import annotations

from commandpilot.safety.classify import UNKNOWN_MANAGEMENT, ManagementPath
from commandpilot.safety.gate.gate import SendGate
from commandpilot.safety.gate.link import GateLink
from commandpilot.safety.gate.run_result import RunResult
from commandpilot.safety.gate.step import Step


def run_step(gate: SendGate, link: GateLink, step: Step, *, management: ManagementPath = UNKNOWN_MANAGEMENT) -> RunResult:
    """1手を実行して、結果を返す。AI の番は、結果を返す前に必ず返す。"""
    link.take_turn()  # 取れなければ、ゲートが理由つきで断る
    try:
        return gate.run(step, link, management=management)
    finally:
        link.give_back_turn()
