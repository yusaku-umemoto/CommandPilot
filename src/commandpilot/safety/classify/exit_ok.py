"""終了コード1を想定どおりとするコマンドか（ADR-0013 決定2。REQ-37）。

Linux の終了コードは0以外を「想定外」とするが、``grep``（見つからない）・``diff``（違いがある）・``test``・``[``（偽）・``cmp``（違いがある）は
終了コード1で結果を知らせる。この関数は、**行が1本のパイプだけで**（``;``・``&&``・``||``・``&`` が無い）、**最後のコマンドが
一覧（``Rules.exit_code_one_ok``）に当たるとき**だけ「想定どおり」とする。最後のコマンドの前に付く ``sudo``・``env``・``timeout`` などは、
分類と同じ読み方で外して見る。読めない行（語に分けられない・``$( )`` を含む・コマンド名に展開がある・決まったフォルダ以外のパスのコマンド）は想定外。

つないだ行（``grep x f && ls``）は、終了コードがどのコマンドのものか決められないので想定外にする。
"""

from __future__ import annotations

from commandpilot.safety.classify.checks import CheckContext
from commandpilot.safety.classify.classifier import TRUSTED_DIRS
from commandpilot.safety.classify.lexer import parse
from commandpilot.safety.classify.loader import Rules
from commandpilot.safety.classify.matcher import entry_matches
from commandpilot.safety.classify.wrappers import command_name, unwrap


def exit_one_is_expected(line: str, *, rules: Rules) -> bool:
    """行の終了コード1を、想定どおりとしてよいか。"""
    parsed = parse(line)
    if parsed.aborted or parsed.problems or parsed.background or parsed.substitutions:
        return False
    if len(parsed.pipelines) != 1 or not parsed.pipelines[0].stages:
        return False
    last = parsed.pipelines[0].stages[-1]
    if not last.words:
        return False
    unwrapped = unwrap(last.words)
    if unwrapped.unknown is not None or unwrapped.bare is not None or not unwrapped.words:
        return False
    head = unwrapped.words[0]
    # ``[`` は、字句の読みではワイルドカードの印が付くが、``test`` と同じコマンドの名前（``[ -f x ]``）
    if (head.has_glob and head.text != "[") or head.has_expansion or "{" in head.text:
        return False
    if "/" in head.text and head.text.rsplit("/", 1)[0] not in TRUSTED_DIRS:
        return False
    name = command_name(head.text)
    args = tuple(word.text for word in unwrapped.words[1:])
    context = CheckContext(danger_targets=())
    return any(entry_matches(entry, name, args, context) for entry in rules.exit_code_one_ok)
