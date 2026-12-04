"""プロンプトの照合（ADR-0003 決定4〜6・決定11、ADR-0022 決定2・決定4）。

規則の値は `ENGINE_RULES` から作る（承認のハッシュと実際の動きをずらさないため）。機種ごとにプロンプトの形を
登録する口は作らない（方針14）。大元の覚え直し・プロンプト待ちは REQ-15 がこれらを使って行う。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from commandpilot.terminal.completion.rules_spec import ENGINE_RULES
from commandpilot.terminal.completion.types import HostnameCandidate, PromptMatch, PromptState
from commandpilot.terminal.completion.words import command_matches, split_words

DEFAULT_TERMINATORS: Final = frozenset(ENGINE_RULES["prompt"]["default_terminators"])
LEARNABLE_TERMINATORS: Final = frozenset(ENGINE_RULES["prompt"]["learnable_terminators"])
MIN_TRUNCATED_BASE: Final = int(ENGINE_RULES["prompt"]["min_truncated_base"])
LOGIN_QUESTION_SUFFIXES: Final = tuple(ENGINE_RULES["login_question"]["suffixes"])
_HOSTNAME_CHARSET: Final = re.compile(ENGINE_RULES["hostname_candidate"]["charset"])
_ALNUM: Final = re.compile(r"[A-Za-z0-9]")
_CONTROL: Final = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def is_login_question(line: str) -> bool:
    """ログインの質問か（ADR-0022 決定4。大文字小文字を区別しない）。"""
    return line.rstrip(" \t").casefold().endswith(LOGIN_QUESTION_SUFFIXES)


def base_shape_ok(base: str) -> bool:
    """大元の候補の形（ADR-0022 決定2）。間の1つずつの空白だけを認め、タブと制御文字を含まない。"""
    return (bool(base) and not base.startswith(" ") and not base.endswith(" ") and "  " not in base
            and _CONTROL.search(base) is None)


def _mode_ok(mode: str) -> bool:
    return bool(mode) and not any(ch.isspace() or ch in "()" for ch in mode)


def split_prompt_line(line: str) -> tuple[str, str | None, str] | None:
    """末尾の空白を除いた行を `(大元の部分, モード部分, 終わりの文字)` に分ける。1文字以下の行は `None`。"""
    s = line.rstrip(" \t")
    if len(s) <= 1:
        return None
    terminator = s[-1]
    body = s[:-1]
    if body.endswith(")"):
        open_at = body.rfind("(")
        if open_at >= 0:
            mode = body[open_at + 1:-1]
            if _mode_ok(mode):
                return body[:open_at], mode, terminator
    return body, None, terminator


def learn_prompt(line: str) -> PromptState | None:
    """最初のプロンプトから大元と終わりの文字を覚える（決定4）。覚えられる終わりの文字は `#`・`$`・`%`・`>`。"""
    if is_login_question(line):
        return None
    parts = split_prompt_line(line)
    if parts is None:
        return None
    base, mode, terminator = parts
    if terminator not in LEARNABLE_TERMINATORS or not base_shape_ok(base):
        return None
    return PromptState(base=base, terminators=DEFAULT_TERMINATORS | {terminator}, privilege=terminator, mode=mode)


def _truncated_of(part: str, full: str, min_len: int) -> bool:
    """`part` が `full` の先頭からの真の接頭辞で、長さ `min_len` 以上か。"""
    return len(full) >= min_len and len(part) >= min_len and len(part) < len(full) and full.startswith(part)


def match_prompt(line: str, state: PromptState, *, min_truncated_base: int = MIN_TRUNCATED_BASE) -> PromptMatch | None:
    """いつものプロンプトか（決定5 の表）。切り詰めはモード部分つきの行だけに認める。"""
    if state.base is None:
        return None
    parts = split_prompt_line(line)
    if parts is None:
        return None
    base, mode, terminator = parts
    if terminator not in state.terminators:
        return None
    if base == state.base:
        return PromptMatch(privilege=terminator, mode=mode, truncated=False)
    if mode is not None and _truncated_of(base, state.base, min_truncated_base):
        return PromptMatch(privilege=terminator, mode=mode, truncated=True)
    return None


def hostname_candidate(line: str, state: PromptState, *,
                       min_truncated_base: int = MIN_TRUNCATED_BASE) -> HostnameCandidate | None:
    """ホスト名の変更の候補（決定5 の1・2）。接頭辞の除外はモード部分つきの行だけに効かせる。"""
    if state.base is None:
        return None
    if match_prompt(line, state, min_truncated_base=min_truncated_base) is not None:
        return None
    parts = split_prompt_line(line)
    if parts is None:
        return None
    base, mode, terminator = parts
    if terminator not in state.terminators:
        return None
    if _HOSTNAME_CHARSET.fullmatch(base) is None or _ALNUM.search(base) is None:
        return None
    excluded = mode is not None and (state.base.startswith(base) or base.startswith(state.base))
    return HostnameCandidate(base=base, mode=mode, privilege=terminator, prefix_excluded=excluded)


def planned_rename_target(sent_lines: Sequence[str], hostname_commands: Sequence[str]) -> str | None:
    """その工程で送った計画の行のうち、`hostnameCommand` のどれか＋新しい名前の2語の行の2語目（複数あれば最後のもの）。"""
    if isinstance(hostname_commands, str):
        raise TypeError("hostname_commands は文字列の並びにします")
    target: str | None = None
    for line in sent_lines:
        words = split_words(line)
        if len(words) == 2 and any(command_matches(words[:1], command) for command in hostname_commands):
            target = words[1]
    return target


def accepts_planned_rename(candidate: HostnameCandidate, target: str, *,
                           min_truncated_base: int = MIN_TRUNCATED_BASE) -> bool:
    """候補が計画にある改名の名前か。切り詰めはモード部分つきの候補だけに認める（決定5 の3）。"""
    if candidate.base == target:
        return True
    return candidate.mode is not None and _truncated_of(candidate.base, target, min_truncated_base)

