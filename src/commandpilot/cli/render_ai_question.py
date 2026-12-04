"""AI の質問（REQ-73。ADR-0038）の文の形（端末と、結果の文で同じ形を使う）。

問いの文・選択肢は LLM が作った文なので、出す前に見えない文字・見え方がだまされる文字を直す（``safety/gate/texts.safe``。承認の画面と同じ処理）。選択肢には番号を付け、おすすめには「（おすすめ）」を付け、
最後に「その他（自由に書く）」を必ず付ける（AI の答えには入れない。表示する側が付ける。``parts/ask_user.OTHER_LABEL``）。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from commandpilot.flows.human import ASK_BEFORE, AskedQuestion
from commandpilot.parts.ask_user import OTHER_LABEL, RECOMMENDED_MARK
from commandpilot.safety.gate.texts import safe

PHASE_TEXT = {ASK_BEFORE: "調べる前", "during": "調べている途中"}


def question_lines(questions: Sequence[AskedQuestion], indent: str = "  ", start: int = 1) -> list[str]:
    """問いと番号つきの選択肢の行（「その他（自由に書く）」を含む）。start は最初の問いの番号。"""
    lines: list[str] = []
    for number, question in enumerate(questions, start=start):
        lines.append(f"{indent}問い{number}：{safe(question.text)}")
        for index, choice in enumerate(question.choices, start=1):
            mark = RECOMMENDED_MARK if question.recommended == index else ""
            lines.append(f"{indent}  {index}. {safe(choice)}{mark}")
        lines.append(f"{indent}  {len(question.choices) + 1}. {OTHER_LABEL}")
    return lines


def waiting_lines(phase: str, questions: Sequence[AskedQuestion]) -> list[str]:
    """答えを得られずに止まったときの、標準エラーの行（問いの中身つき。人が読むための情報）。"""
    return [f"AI が質問しましたが、答えを得られませんでした（{PHASE_TEXT.get(phase, phase)}）。問い：", *question_lines(questions)]


def question_json(questions: Sequence[AskedQuestion], mask: Callable[[str], str] = lambda text: text) -> list[dict[str, Any]]:
    """結果の JSON に入れる問い（文・選択肢・おすすめ。おすすめが無ければ null）。mask は文に伏せ字を当てる関数。人が読むための情報で、答える口ではない。"""
    return [
        {"text": mask(item.text), "choices": [mask(choice) for choice in item.choices], "recommended": item.recommended} for item in questions
    ]


__all__ = ["PHASE_TEXT", "question_json", "question_lines", "waiting_lines"]
