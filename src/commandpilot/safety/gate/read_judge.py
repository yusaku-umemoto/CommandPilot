"""判定役の差し込み口の型（ADR-0030 決定2。REQ-38）。送信ゲートが、一覧に当たらない行を「読み取りか」判定させるための口。

ゲートは、LLM（関所）も部品も流れも import しない（ADR-0004）。代わりに、**判定役の口（``ReadJudge``）の型だけ**をここに置き、ゲートを作るときに
任意で受け取る。中身（関所を通して部品 ``read_judge`` を呼ぶもの）は流れの側（``flows/read_judge_port.py``）が作って渡す。

- 口が受け取るのは、**コマンドの文（1行）と機種（``linux``）だけ**。機器の出力・会話・依頼の文・調査メモは渡さない
- 答え（``ReadJudgment``）は、読み取り・変更・わからないのどれかと、短い理由。決まった形でない答え・時間切れ・誤り・上限・関所が断った、は
  全部「わからない」にして、``failure`` に失敗の種類を入れる（呼ぶ側が使い分けるためではなく、作業記録に残すため）
- 判定の結果を、ゲート・「1手を実行」・1手の中身・CLI の引数・依頼のファイルから渡す口は無い（試験が関数の形を調べて見張る）。
  ゲートが自分で口を呼ぶ（承認と同じく、外から「読み取り済み」を差し込めない。ADR-0015 決定5）
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Protocol

VERDICT_READ: Final = "read"
VERDICT_CHANGE: Final = "change"
VERDICT_UNKNOWN: Final = "unknown"
VERDICTS: Final = (VERDICT_READ, VERDICT_CHANGE, VERDICT_UNKNOWN)
VERDICT_LABELS: Final = {VERDICT_READ: "参照系", VERDICT_CHANGE: "変更", VERDICT_UNKNOWN: "わからない"}

# 失敗の種類（答えが「わからない」に固定された理由）
FAIL_NOT_SENT: Final = "not_sent"  # 関所が送らなかった（許可・長さ・秘密が残るなど）
FAIL_LIMIT: Final = "limit_reached"  # 呼び出しの上限
FAIL_FAILED: Final = "failed"  # 送ったが使える答えにならなかった（決まった形でない・時間切れ・API の誤り）
FAIL_BAD_ANSWER: Final = "bad_answer"  # 答えの値が3つのどれでもない
FAIL_EXCEPTION: Final = "exception"  # 口が例外を出した
FAIL_BAD_INPUT: Final = "bad_input"  # コマンドの文が1行でない・空（判定役に渡さない）


@dataclass(frozen=True)
class ReadJudgment:
    """判定役の答え。``failure`` があれば、答えは必ず「わからない」。"""

    verdict: str = VERDICT_UNKNOWN
    reason: str = ""
    model: str = ""
    part: str = "read_judge"
    part_version: str = ""
    failure: str | None = None

    def __post_init__(self) -> None:
        if self.verdict not in VERDICTS:
            raise ValueError(f"判定の答えは {'・'.join(VERDICTS)} のどれかです: {self.verdict!r}")
        if self.failure is not None and self.verdict != VERDICT_UNKNOWN:
            raise ValueError("失敗の種類があるときの答えは「わからない」だけです")

    @property
    def is_read(self) -> bool:
        return self.verdict == VERDICT_READ and self.failure is None

    @classmethod
    def failed(cls, failure: str, reason: str = "", *, model: str = "", part_version: str = "") -> ReadJudgment:
        return cls(VERDICT_UNKNOWN, reason, model=model, part_version=part_version, failure=failure)


class ReadJudge(Protocol):
    """判定役の口。コマンドの文（1行）と機種だけを受け取り、答えを返す。例外を出してもよい（ゲートが「わからない」にする）。"""

    def judge(self, command: str, os_kind: str) -> ReadJudgment: ...


__all__ = [
    "FAIL_BAD_ANSWER",
    "FAIL_BAD_INPUT",
    "FAIL_EXCEPTION",
    "FAIL_FAILED",
    "FAIL_LIMIT",
    "FAIL_NOT_SENT",
    "VERDICTS",
    "VERDICT_CHANGE",
    "VERDICT_LABELS",
    "VERDICT_READ",
    "VERDICT_UNKNOWN",
    "ReadJudge",
    "ReadJudgment",
]
