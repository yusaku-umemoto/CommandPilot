"""人に聞く・通知する文の共通のパーツ（CLI と画面で同じ文を使う。ADR-0021 決定3、ADR-0015 決定5。REQ-45）。

もとは ``cli/render_gate.py`` にあったもの（REQ-37）を、画面（``gui/ai_view.py``）も同じ見せ方にするためにここへ移した。**中身は変えていない**
（CLI の出力は1文字も変わらない。今のテストで確認する）。

- ``safe``：機器・LLM から来た文字の、見えない文字・見え方がだまされる文字を ``\\xNN``・``\\uNNNN`` にして出す
- ``SCENE_TEXTS``：「送信結果不明」の場面の文（``port.SEND_UNKNOWN_SCENES``）
- ``HANDOVER_TEXTS``：「人に操作を渡す」の場面の文（``port.HANDOVER_KINDS``）
- ``unit_text``：承認の単位の表示名

文を作るだけで、聞いたり読んだり描いたりしない。流れ・CLI・画面を import しない（ADR-0004）。
"""

from __future__ import annotations

import re
import unicodedata
from typing import Final

from commandpilot.safety.gate.port import (
    HANDOVER_CONFIRM,
    HANDOVER_CONTINUATION,
    HANDOVER_FULLSCREEN,
    HANDOVER_NOT_AT_PROMPT,
    HANDOVER_PAGER,
    HANDOVER_PASSWORD,
    HANDOVER_UNCLASSIFIED,
    HANDOVER_UNSENT_TYPING,
    SCENE_DISCONNECT_AFTER_SENT,
    SCENE_DISCONNECT_WHILE_AWAITING_APPROVAL,
    SCENE_DISCONNECT_WHILE_SENDING,
    SCENE_TICKET_UNKNOWN,
)

_UNSEEN: Final = re.compile(r"[^\x20-\x7e]")
# 人の目に見えない・見え方がだまされる文字の種類：制御（Cc）・書式（Cf。幅のない空白・文字の向きを変える文字など）・行区切り（Zl）・段落区切り（Zp）・
# 対になっていないサロゲート（Cs）・ASCII の空白以外の空白（Zs。全角空白・NBSP など。ふつうの空白と見分けがつかない）
_HIDDEN_CATEGORIES: Final = frozenset({"Cc", "Cf", "Zl", "Zp", "Cs", "Zs"})


def _escape(match: re.Match[str]) -> str:
    char = match.group()
    if unicodedata.category(char) not in _HIDDEN_CATEGORIES:
        return char
    code = ord(char)
    if code < 0x100:
        return f"\\x{code:02x}"
    return f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}"


def safe(text: str) -> str:
    """見えない文字・見え方がだまされる文字を、\\xNN・\\uNNNN にして出す（機器・LLM から来た文字が、承認の画面で別の見た目になるのを防ぐ）。

    対象は、制御文字（C0・C1・DEL）・書式の文字（U+200B・U+202E・U+2066〜2069 など）・行区切り（U+2028・U+2029）・
    対になっていないサロゲート・ASCII の空白以外の空白。ふつうの文字（日本語など）はそのまま出す。
    """
    return _UNSEEN.sub(_escape, text)


SCENE_TEXTS: Final = {
    SCENE_TICKET_UNKNOWN: "機器へ書き込めたかどうかが分かりませんでした",
    SCENE_DISCONNECT_WHILE_SENDING: "送信している途中で接続が切れました",
    SCENE_DISCONNECT_WHILE_AWAITING_APPROVAL: "承認を待っている間に接続が切れました（機器の自動ログアウトを含みます）",
    SCENE_DISCONNECT_AFTER_SENT: "コマンドを送信した後、終了を確認する前に接続が切れました（送信済みですが、結果は不明です）",
}

HANDOVER_TEXTS: Final = {
    HANDOVER_PASSWORD: "パスワードの入力を求められています。AI は送信しません。人が端末で入力してください（この画面の内容は LLM に送信しません）",
    HANDOVER_CONTINUATION: "続きの入力を求められています。人が端末で操作してください",
    HANDOVER_FULLSCREEN: "フルスクリーンアプリケーションの実行中です。AI のコマンドは届きません。人が端末で操作してください",
    HANDOVER_UNSENT_TYPING: "入力途中の文字列が残っています。人が端末で削除するか、入力を完了してください",
    HANDOVER_NOT_AT_PROMPT: "プロンプトに戻っていません。人が端末で状態を確認してください",
    HANDOVER_UNCLASSIFIED: "原因を特定できない停止です。端末で状態を確認してください",
    HANDOVER_CONFIRM: "機器が確認プロンプトを出しています。AI は応答を持っていないか、同じ確認プロンプトが再表示されたため、応答しません。人が端末で応答してください",
    HANDOVER_PAGER: "出力がページャで止まっています。AI はこれ以上応答しません。人が端末で操作してください",
}

SCENE_DEFAULT: Final = "送信できたかどうかが分かりません"
HANDOVER_DEFAULT: Final = "人に操作を引き継ぎます"


def unit_text(unit: str) -> str:
    return {"per_step": "ステップごと", "per_plan": "計画ごと"}.get(unit, unit)


# 承認の画面の判定の言葉（決定者 2026-12-09：「参照系・パターン」では分からない）。分類そのものは変えない。CLI と画面で同じ言葉
CATEGORY_PLAIN: Final = {"参照系": "読むだけ（参照系）", "変更": "設定を変える（変更）", "危険": "危険", "分類不明": "分類不明"}
DECISION_PLAIN: Final = {
    "llm": "LLM が判定しました",
    "allowlist": "許可リスト（「今後も許可」にしたもの）に当たりました",
    "pattern": "分類ルールの型に当たりました",
    "unmatched": "どの分類ルールにも当たりませんでした",
    "rule": "リダイレクト・パイプなどの決まりで決めました",
}


def category_plain(label: str) -> str:
    return CATEGORY_PLAIN.get(label, label)


def decision_plain(kind: str) -> str:
    return DECISION_PLAIN.get(kind, "")


__all__ = ["CATEGORY_PLAIN", "DECISION_PLAIN", "HANDOVER_DEFAULT", "HANDOVER_TEXTS", "SCENE_DEFAULT", "SCENE_TEXTS", "category_plain", "decision_plain",
           "safe", "unit_text"]
