"""タブとウィンドウの題の文を作る（REQ-20。ADR-0007 決定1、ADR-0015 決定4、ADR-0010 決定5）。

形：``<名前> - <方式>``。そのセッションが AI の番の間は `` [AI 操作中]`` を、効いている必ず承認にオフがあれば
`` [必ず承認オフ：危険・外への送信]`` を足す。名前は機器一覧からなら機器名、その場で打つ接続ならホスト（シリアルはポートの指定）。

下げた設定の印（REQ-25。ADR-0005 決定4）：``承認：自動``・``必ず承認オフ：…``・``鍵の自動許可``（効く値がオンのとき）・
``鍵を自動で許可``（その接続で実際に自動で許可したとき）を、それぞれ `` […]`` で足す。LLM の許可は出さない。
端末の枠の帯にも、同じ印を並べて出す（``lowered_text``）。
文は画面へ渡す前に制御文字を除く（ウィンドウの題は OS の窓の題になるため）。
"""

from __future__ import annotations

import re
from typing import Final

APP_TITLE: Final = "CommandPilot"
AI_MARK: Final = " [AI 実行中]"
AI_OPENED_MARK: Final = " [AI が開いた]"  # REQ-67：AI が登録の経路で新しく開いたタブ。AI が戻った後も残す（記録として見られ、人が続きを打てる）
APPROVE_OFF_HEAD: Final = "承認必須を無効："
STAGE_AUTO_MARK: Final = "承認モード：自動"
AUTO_ACCEPT_MARK: Final = "ホストキー自動受け入れ：オン"
AUTO_ACCEPTED_MARK: Final = "ホストキーを自動で受け入れ済み"
AI_SHELL_ENV_MARK: Final = "環境変数を継承"  # REQ-63：AI のシェルに利用者の環境変数を引き継ぐ設定がオン（下げた設定）
AI_SHELL_RC_MARK: Final = "シェル設定を読み込み"  # REQ-63：AI のシェルで利用者のシェルの設定を読み込む設定がオン（下げた設定）
ALWAYS_APPROVE_HEAD: Final = "許可リスト："  # REQ-63：覚えた「常に承認」が効いている（「常に承認：N件」）
RULE_OVERRIDE_HEAD: Final = "分類の上書き："  # REQ-84：効いている分類の上書き（「分類の上書き：N 件」。軽くする上書きを含む下げた設定）
METHOD_LABELS: Final = {"ssh": "SSH", "telnet": "Telnet", "serial": "シリアル"}

_CONTROL: Final = re.compile("[\\x00-\\x1f\\x7f-\\x9f\\u2028\\u2029]")


def clean(text: str) -> str:
    """制御文字（改行・タブ・エスケープなど）と行の区切りの文字を除く。"""
    return _CONTROL.sub("", text)


def approve_off_text(items: tuple[str, ...]) -> str:
    """``必ず承認オフ：危険・外への送信``。オフの項目が無ければ空の文字。"""
    return f"{APPROVE_OFF_HEAD}{'・'.join(items)}" if items else ""


def always_approve_text(count: int) -> str:
    """許可リスト：3 件。0件なら空の文字。"""
    return f"{ALWAYS_APPROVE_HEAD}{count} 件" if count > 0 else ""


def lowered_marks(*, stage_auto: bool = False, approve_off: tuple[str, ...] = (), auto_accept: bool = False,
                  auto_accepted: bool = False, ai_shell_env: bool = False, ai_shell_rc: bool = False,
                  always_count: int = 0, rule_override_count: int = 0) -> tuple[str, ...]:
    """下げた設定の印の並び（題と枠に出す順）。何も下がっていなければ空。"""
    marks: list[str] = []
    if stage_auto:
        marks.append(STAGE_AUTO_MARK)
    if approve_off:
        marks.append(approve_off_text(approve_off))
    if auto_accept:
        marks.append(AUTO_ACCEPT_MARK)
    if auto_accepted:
        marks.append(AUTO_ACCEPTED_MARK)
    if ai_shell_env:
        marks.append(AI_SHELL_ENV_MARK)
    if ai_shell_rc:
        marks.append(AI_SHELL_RC_MARK)
    if always_count > 0:
        marks.append(always_approve_text(always_count))
    if rule_override_count > 0:
        marks.append(f"{RULE_OVERRIDE_HEAD}{rule_override_count} 件")
    return tuple(marks)


def lowered_text(marks: tuple[str, ...]) -> str:
    """枠の帯に出す1行（印を全角の空白で並べる）。無ければ空の文字。"""
    return "　".join(clean(mark) for mark in marks)


def _is_port_name(name: str) -> bool:
    """シリアルのポートの指定（COM3・/dev/cu.…・port:…・usb:…）か。機器一覧の登録名なら偽。"""
    text = name.strip()
    return text.startswith(("usb:", "port:", "/dev/", "socket://")) or re.fullmatch(r"COM\d+", text, re.IGNORECASE) is not None


def make_title(name: str, kind: str, *, ai_turn: bool = False, approve_off: tuple[str, ...] = (),
               marks: tuple[str, ...] = (), ai_opened: bool = False) -> str:
    """タブの題。``kind`` は ssh・telnet・serial。``marks`` は下げた設定の印（``lowered_marks``）。"""
    if kind == "serial" and _is_port_name(name):
        title = METHOD_LABELS["serial"]  # その場で打ったシリアルの接続は、ポートの指定が長いので「シリアル」だけにする（2026-11-20）
    else:
        title = f"{clean(name)} - {METHOD_LABELS.get(kind, kind)}"
    if ai_turn:
        title += AI_MARK
    if ai_opened:
        title += AI_OPENED_MARK
    if approve_off:
        title += f" [{approve_off_text(approve_off)}]"
    for mark in marks:
        title += f" [{clean(mark)}]"
    return title


def window_title(tab_title: object) -> str:
    """ウィンドウの題（今のタブの題。制御文字を除く）。無い・空・文字でないときは ``CommandPilot``。"""
    if not isinstance(tab_title, str):
        return APP_TITLE
    return clean(tab_title).strip() or APP_TITLE
