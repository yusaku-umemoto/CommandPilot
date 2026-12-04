"""終了コードの表（ADR-0006 決定3）。1か所の定義。ConvoyPilot と同じ意味。"""

from __future__ import annotations

from enum import IntEnum


class ExitCode(IntEnum):
    OK = 0  # 完了
    ANOMALY = 1  # 異常を見つけた（送れたか不明を含む）
    REJECTED = 2  # 受け付けなかった（引数・入力の誤り、TTY が要るのに無い など）
    NEEDS_HUMAN = 3  # 人の判断が要る
    INCOMPLETE = 4  # 未実施が残った
    AWAITING_APPROVAL = 5  # 承認待ちで止めた
    INTERRUPTED = 130  # Ctrl+C で止めた


# 送信ゲートの「止まる種類」（safety/gate/port.py の StopKind の値）→ 終了コード。ADR-0006 決定3 の表のとおり：
# 承認待ちは5、人の判断が要るは3、送れたか不明は「異常」の1（表に「送れたか不明を含む」とある）
_STOP_EXIT_CODES = {
    "awaiting_approval": ExitCode.AWAITING_APPROVAL,
    "needs_human": ExitCode.NEEDS_HUMAN,
    "send_unknown": ExitCode.ANOMALY,
}


def exit_code_for_stop(kind: object) -> ExitCode:
    """止まる種類（``StopKind``）を終了コードに直す。知らない種類は「人の判断が要る」（3）。"""
    return _STOP_EXIT_CODES.get(getattr(kind, "value", kind), ExitCode.NEEDS_HUMAN)  # type: ignore[arg-type]
