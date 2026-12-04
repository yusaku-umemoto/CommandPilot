"""AI が ssh X・telnet X を出したときの、道の選び方の口（REQ-67。ADR-0036）。

送信ゲートは、承認を取った後（承認が要らないときは判定の後）、機器へ送る前に、ここの ``HopRouter`` を1回だけ呼ぶ。
道を選ぶ実体は流れ側（``flows/hop_route.py``）にある。ゲートは flows を import しない（型だけをここに置く）。

``HopRouter`` の口は2つ（どちらにも、承認の答えを渡す引数・送る文字列の引数は無い）
- ``describe``：承認の画面に出す、経路 A の中身（直接・踏み台の並び・使わない理由）
- ``choose``：道を選んで開く。答えは ``RouteChoice`` の3つ（新しいタブで開けた・今の機器から乗り込む・止める）
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final, Protocol

from commandpilot.safety.gate.hop_form import HopPlan

ROUTE_TAB: Final = "tab"  # 登録の経路で新しく開いた（画面では新しいタブ。CLI ではタブの無い新しい接続）
ROUTE_IN_SESSION: Final = "in_session"  # 今の機器から乗り込む（REQ-65）

SKIP_SERIAL: Final = "serial"  # X が PC からの接続先を持たない（シリアルなど）
SKIP_REMEMBERED: Final = "remembered"  # この作業の中で、経路 A ではもう届かなかった
SKIP_NO_OPEN: Final = "no_open"  # 呼び出しが新しい接続を開けない
SKIP_HUMAN: Final = "human_chose"  # 人が AI の欄で「ほかの機器へは、今の機器から乗り込む」を選んだ（REQ-79。ADR-0036 の 2026-11-28 の注記）
CHOSEN_BY_HUMAN: Final = "human"

# 承認の画面に出す決まった文（ADR-0036 決定3）
ROUTE_ORDER_TEXT: Final = "まず登録の経路（直接／踏み台を通る）で新しいタブを開きます。届かなければ、今の機器から乗り込みます"
HOSTKEY_NOTE_TEXT: Final = "乗り込みでは、行き先のホストキーを CommandPilot が確認できません"
ROUTE_ORDER_HUMAN_TEXT: Final = "今の機器から乗り込みます（ホストキーは CommandPilot では確かめられません）"  # 人が経路 B を選んだとき（REQ-79）
ROUTE_A_HUMAN_TEXT: Final = "使わない（人が『今の機器から乗り込む』を選んだため）"
OPTION_LABELS: Final = {"vrf": "VRF", "source": "送り元"}

ACTION_OPENED: Final = "opened"
ACTION_IN_SESSION: Final = "in_session"
ACTION_STOP: Final = "stop"


@dataclass(frozen=True)
class RouteInfo:
    """作業記録の ``hop_route`` と AI の欄・承認の後の結果に出す、道の中身。"""

    kind: str  # ROUTE_TAB・ROUTE_IN_SESSION
    jump_hosts: tuple[str, ...] = ()  # 経路 A の踏み台（機器名）
    reused: bool = False  # 開いていたものを使い回した
    skipped: str = ""  # 経路 A を飛ばした理由（SKIP_*）
    failure: str = ""  # 経路 A が「届かない」で失敗した理由の名前（切り替えたとき）
    failure_text: str = ""
    chosen_by: str = ""  # 人が経路 B を選んだとき CHOSEN_BY_HUMAN（REQ-79）。それ以外は空

    def fields(self) -> dict[str, Any]:
        fields: dict[str, Any] = {
            "route": self.kind, "jump_hosts": list(self.jump_hosts), "reused": self.reused,
            "skipped": self.skipped or None, "route_failure": self.failure or None,
        }
        if self.chosen_by:  # 人が選んだ道は、作業記録に残す（REQ-79）。選んでいない作業の記録の形は変えない
            fields["chosen_by"] = self.chosen_by
        return fields


@dataclass(frozen=True)
class RouteView:
    """承認の画面に出す、経路 A の中身（``HopView`` に入る）。``plan_a``：直接／踏み台の並び（X まで）／使わない（理由つき）の文。"""

    plan_a: str
    jump_hosts: tuple[str, ...] = ()
    skipped: str = ""
    try_open: bool = True  # 承認の後に、経路 A を試すか
    route_order: str = ""  # あれば、承認の画面の「選ぶ順」の文の代わりに出す（人が経路 B を選んだとき。REQ-79。このときホストキーの文は、重なるので出さない）


@dataclass(frozen=True)
class RouteChoice:
    """道を選んだ結果。``opened`` は流れ側が作ったもの（ゲートは中身を見ない）。止めるときの ``detail`` は人に見せる理由。"""

    action: str
    info: RouteInfo
    opened: Any = None
    detail: str = ""
    reason: str = ""  # 止めるときの、失敗の理由の名前（作業記録用）


class HopRouter(Protocol):
    def describe(self, plan: HopPlan) -> RouteView: ...

    def choose(self, plan: HopPlan) -> RouteChoice: ...


__all__ = [
    "ACTION_IN_SESSION",
    "ACTION_OPENED",
    "ACTION_STOP",
    "CHOSEN_BY_HUMAN",
    "HOSTKEY_NOTE_TEXT",
    "OPTION_LABELS",
    "ROUTE_A_HUMAN_TEXT",
    "ROUTE_IN_SESSION",
    "ROUTE_ORDER_HUMAN_TEXT",
    "ROUTE_ORDER_TEXT",
    "ROUTE_TAB",
    "SKIP_HUMAN",
    "SKIP_NO_OPEN",
    "SKIP_REMEMBERED",
    "SKIP_SERIAL",
    "HopRouter",
    "RouteChoice",
    "RouteInfo",
    "RouteView",
]
