"""覚えたプロンプトの追い方（ADR-0011 決定4。REQ-35）。

最初のプロンプトから「大元＋モード部分＋終わりの文字」を覚え、モードの変化は登録なしで追う。ホスト名が変わった候補は
「計画にある改名」のときだけ覚え直し、それ以外は「プロンプトが変わった（人に確かめる）」と返す。
プロンプトの形の照合は、ConvoyPilot から写した ``prompt.py`` を使う。

照合は**伏せ字の前の写し**で行う（ADR-0017：伏せ字を当てた写しでは、ホスト名が伏せられて当たらなくなる）。
写しは、受け取った文字からエスケープ列を除き、CR と BS を上書きとして当て、割り込みの syslog の行を除いたもの。
伏せ字の部品は読み込まない。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final

from commandpilot.terminal.completion import defaults
from commandpilot.terminal.completion.prompt import (
    accepts_planned_rename,
    hostname_candidate,
    learn_prompt,
    match_prompt,
)
from commandpilot.terminal.completion.types import HostnameCandidate, PromptState
from commandpilot.terminal.normalize import last_line, matching_copy, strip_trailing_interrupts

DEFAULT_INTERRUPT: Final = re.compile(defaults.INTERRUPT_PATTERN)

PROMPT: Final = "prompt"  # いつものプロンプト
RENAMED: Final = "renamed"  # 計画にある改名（覚え直した）
CHANGED: Final = "changed"  # プロンプトが変わった（計画にない。人に確かめる）
NOT_PROMPT: Final = "not_prompt"


def reception_copy(raw: str, interrupt_pattern: re.Pattern[str] | None = DEFAULT_INTERRUPT) -> str:
    """照合の写し（伏せ字の前）。末尾の割り込みの syslog の行は除く。"""
    copy, _ = strip_trailing_interrupts(matching_copy(raw), interrupt_pattern)
    return copy


def last_prompt_line(raw: str, interrupt_pattern: re.Pattern[str] | None = DEFAULT_INTERRUPT) -> str:
    """受け取った文字（伏せ字の前）の、照合の写しの最後の行。"""
    return last_line(reception_copy(raw, interrupt_pattern))


def compile_interrupt(pattern: str | re.Pattern[str] | None) -> re.Pattern[str] | None:
    if pattern is None or isinstance(pattern, re.Pattern):
        return pattern
    return re.compile(pattern)


@dataclass(frozen=True)
class PromptVerdict:
    kind: str
    state: PromptState
    candidate: HostnameCandidate | None = None


def renamed_state(state: PromptState, candidate: HostnameCandidate, target: str) -> PromptState:
    """計画にある改名を受けて、大元を新しい名前にした状態（切り詰めた形で来たときも、計画の名前の全体を覚える）。"""
    base = candidate.base if candidate.base == target else target
    return PromptState(
        base=base,
        terminators=state.terminators | {candidate.privilege},
        privilege=candidate.privilege,
        mode=candidate.mode,
    )


MAX_REPEATED_PROMPTS: Final = 8  # 同じ行に並んだプロンプトを読む数の上限（REQ-83）


def _split_repeated(rest: str, state: PromptState, found: list[str]) -> bool:
    """``rest`` を、覚えたプロンプトそのものの並び（間は空白）に分けられるか。分けた部分を ``found`` に入れる。"""
    if len(found) >= MAX_REPEATED_PROMPTS:
        return False
    for cut in range(2, len(rest) + 1):
        if rest[cut - 1] not in state.terminators or (cut < len(rest) and not rest[cut].isspace()):
            continue
        head = rest[:cut]
        matched = match_prompt(head, state)
        if matched is None or matched.truncated:
            continue
        tail = rest[cut:].lstrip(" \t")
        found.append(head)
        if not tail or _split_repeated(tail, state, found):
            return True
        found.pop()
    return False


def repeated_prompt_tail(line: str, state: PromptState) -> str | None:
    """行が「覚えたプロンプトそのもの」の2つ以上の並び（間は空白だけ。上限 ``MAX_REPEATED_PROMPTS``）なら、最後の1つ。

    先に打った行を、シェルが読む前に端末が出す（エコー）ため、何も出さない最後のコマンドの後は
    「プロンプト プロンプト」が同じ行に並ぶ（REQ-83）。どれもが切り詰めなしで完全に合うときだけ。
    「プロンプト 何か」や、ほかのプロンプトの混じった行は認めない。
    """
    if state.base is None:
        return None
    rest = line.strip(" \t")
    found: list[str] = []
    if not rest or not _split_repeated(rest, state, found) or len(found) < 2:
        return None
    return found[-1]


def is_prompt_line(line: str, state: PromptState) -> bool:
    """いつものプロンプトの行か（1つ、または並んだもの）。"""
    return state.base is not None and (
        match_prompt(line, state) is not None or repeated_prompt_tail(line, state) is not None
    )


def judge_last_line(line: str, state: PromptState, planned_renames: Iterable[str] = ()) -> PromptVerdict:
    """最後の行を、覚えたプロンプトと照らす。まだ覚えていない（大元が無い）ときは ``NOT_PROMPT``。

    同じ行にプロンプトが並んだだけの形（REQ-83）は、最後の1つで照らす。
    """
    matched = match_prompt(line, state)
    if matched is None:
        tail = repeated_prompt_tail(line, state)
        if tail is not None:
            matched = match_prompt(tail, state)
    if matched is not None:
        return PromptVerdict(PROMPT, state.observed(matched))
    candidate = hostname_candidate(line, state)
    if candidate is None:
        return PromptVerdict(NOT_PROMPT, state)
    for target in planned_renames:
        if accepts_planned_rename(candidate, target):
            return PromptVerdict(RENAMED, renamed_state(state, candidate, target), candidate)
    return PromptVerdict(CHANGED, state, candidate)


def learn_new_prompt(line: str) -> PromptState | None:
    """新しいシェルのプロンプトを覚える（シェルが変わったとき）。

    ``prompt.py`` で覚えられる形に、次の2つを足して断る（機器の質問や進み具合の表示を、プロンプトと取り違えないため）：
    大元の最後が終わりの文字（``Enter choice 1-3 >>`` など）、``%`` の直前が数字（``Progress: 45%`` など）。
    """
    learned = learn_prompt(line)
    if learned is None or learned.base is None:
        return None
    if learned.base[-1] in "#$%>":
        return None
    if learned.privilege == "%" and learned.base[-1].isdigit():
        return None
    return learned
