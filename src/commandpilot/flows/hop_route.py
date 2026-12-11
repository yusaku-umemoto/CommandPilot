"""AI が ssh X・telnet X を出したときの、道の選び方（REQ-67。ADR-0036 決定1・2）。

承認を取った後（承認が要らないときは判定の後）、機器へ送る前に、送信ゲートがここを1回だけ呼ぶ（``choose``）。

順番
1. X の認証情報の秘密を、伏せ字の一覧に足す（``on_dest``。REQ-66 と同じ）。読めないとき（``HopSecretsUnavailable``）は、何も送らずに止める。
2. X のタブがもう開いていて使い回せるなら、それを使う。
3. 次のときは経路 A を飛ばして、経路 B（今の機器から乗り込む。REQ-65）にする：X が PC からの接続先を持たない（シリアル）・この作業の中で
   経路 A ではもう届かなかった・呼び出しが新しい接続を開けない。
4. 経路 A：X の登録どおりに新しく開く（踏み台があれば踏み台だけを通る。接続先は ``open_new`` が登録から作る）。TCP の接続の待ちは段ごとに5秒。
5. 結果で分ける：開けた＝新しいタブ（CLI ではタブの無い接続）。「届かない」＝覚えて経路 B へ1回だけ。ほかの失敗＝止める（経路 B へ進まない）。

「届かない」は、この部品1つ（＝作業1つ）の間だけ覚える。アプリ全体では覚えない。

REQ-79：
- 人が AI の欄で「ほかの機器へは、今の機器から乗り込む」を選んだとき（in_session_only）は、使い回しも新しいタブも試さず、いつも経路 B にする
  （飛ばした理由 human_chose・chosen_by=human を作業記録の hop_route に残す）。届かない・失敗したときは、今の乗り込みの失敗の扱いで止まる（経路 A へは移らない）。
- 端末ログが一時停止中のタブは使い回さない（ADR-0036 決定1 の「使い回せるなら」の条件に「端末ログが動いている」を足す。support.has_paused）。
  使い回せるタブが無く、行き先に一時停止中のタブがあるときは、新しいタブを開く。新しいタブを開けないとき（開く口が無い・シリアル・この作業ですでに届かなかった・
  開くのに失敗した）は、**乗り込む前に**「<機器> のタブの端末ログが一時停止中です。再開してから続けてください」と止める（今の機器へは何も送らない。理由 tab_log_paused）。
"""

from __future__ import annotations

from collections.abc import Callable

from commandpilot.flows.hop_support import REACH_FIRST_TIMEOUT_SECONDS, HopSecretsUnavailable, HopSupport, OpenFailure, OpenRequest
from commandpilot.safety.gate.hop_form import HopPlan
from commandpilot.safety.gate.hop_route import (
    ACTION_IN_SESSION,
    ACTION_OPENED,
    ACTION_STOP,
    ROUTE_IN_SESSION,
    ROUTE_TAB,
    CHOSEN_BY_HUMAN,
    ROUTE_A_HUMAN_TEXT,
    ROUTE_ORDER_HUMAN_TEXT,
    SKIP_HUMAN,
    SKIP_NO_OPEN,
    SKIP_REMEMBERED,
    SKIP_SERIAL,
    RouteChoice,
    RouteInfo,
    RouteView,
)
from commandpilot.settings.devices.model import Device, DeviceList

KIND_SERIAL = "serial"
REASON_TAB_LOG_PAUSED = "tab_log_paused"  # 行き先のタブの端末ログが一時停止中で、新しいタブも開けない（REQ-79）
REASON_SECRETS_UNAVAILABLE = "hop_secrets_unavailable"  # 行き先の認証情報の秘密を読めず、伏せ字の一覧を作れない（乗り込む前に止める）


def secrets_unavailable_text(device: str) -> str:
    return f"{device} の認証情報のパスワードを読み取れないため（マスクの対象を用意できません）、乗り込む前に停止しました。認証情報の保存先を確認してください"

_SKIP_TEXTS = {
    SKIP_SERIAL: "シリアルの機器は PC からの接続先がないため",
    SKIP_REMEMBERED: "この作業の中で、登録の経路では届かなかったため",
    SKIP_NO_OPEN: "この呼び出しは新しい接続を開けないため",
    SKIP_HUMAN: "人が『今の機器から乗り込む』を選んだため",
}


def tab_log_paused_text(device: str) -> str:
    return f"{device} のタブの端末ログが一時停止中です。再開してから続けてください"


def skip_text(code: str) -> str:
    return _SKIP_TEXTS.get(code, code)


class HopRoute:
    """道を選ぶ部品（``safety.gate.hop_route.HopRouter`` を満たす）。作業1つに1つ作る。"""

    def __init__(
        self,
        support: HopSupport,
        devices: DeviceList,
        *,
        origin: Callable[[], str],
        on_dest: Callable[[Device], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
        on_wait: Callable[[str], None] | None = None,
        timeout: float = REACH_FIRST_TIMEOUT_SECONDS,
        in_session_only: bool = False,
    ) -> None:
        self._support = support
        self._devices = devices
        self._origin = origin
        self._on_dest = on_dest
        self._should_cancel = should_cancel
        self._on_wait = on_wait
        self._timeout = timeout
        self._in_session_only = in_session_only  # 人が「今の機器から乗り込む」を選んだ（REQ-79）
        self._remembered: set[str] = set()  # この作業の間だけ覚える「経路 A では届かない」機器の名前

    # ---- 読む口 ----

    def remembered(self, name: str) -> bool:
        return name in self._remembered

    def _dest(self, plan: HopPlan) -> Device | None:
        return self._devices.find_device(plan.dest)

    def _skip_reason(self, dest: Device) -> str:
        if dest.kind == KIND_SERIAL:
            return SKIP_SERIAL
        if dest.name in self._remembered:
            return SKIP_REMEMBERED
        if self._support.open_new is None:
            return SKIP_NO_OPEN
        return ""

    def jump_names(self, dest: Device) -> tuple[str, ...]:
        return tuple(dest.jump_hosts)

    # ---- 承認の画面 ----

    def describe(self, plan: HopPlan) -> RouteView:
        dest = self._dest(plan)
        if dest is None:
            return RouteView("使わない（行き先が機器一覧にありません）", skipped=SKIP_NO_OPEN, try_open=False)
        if self._in_session_only:
            return RouteView(ROUTE_A_HUMAN_TEXT, skipped=SKIP_HUMAN, try_open=False, route_order=ROUTE_ORDER_HUMAN_TEXT)
        skipped = self._skip_reason(dest)
        if skipped:
            return RouteView(f"使わない（{skip_text(skipped)}）", skipped=skipped, try_open=False)
        jumps = self.jump_names(dest)
        if jumps:
            return RouteView(f"踏み台 {' → '.join(jumps)} → {dest.name}", jump_hosts=jumps)
        return RouteView(f"直接（PC から {dest.name}）")

    # ---- 端末ログが一時停止中のタブ（REQ-79） ----

    def _has_paused(self, dest: Device) -> bool:
        check = self._support.has_paused
        if check is None:
            return False
        try:
            return bool(check(dest))
        except Exception:  # noqa: BLE001 - 調べられないときは「一時停止中のタブがある」側（使い回さない。新しいタブを開けなければ、乗り込む前に止める）
            return True

    def _paused_stop(self, dest: Device) -> RouteChoice:
        text = tab_log_paused_text(dest.name)
        return RouteChoice(
            ACTION_STOP, RouteInfo(ROUTE_TAB, jump_hosts=self.jump_names(dest), failure=REASON_TAB_LOG_PAUSED, failure_text=text),
            detail=text, reason=REASON_TAB_LOG_PAUSED,
        )

    # ---- 道を選ぶ ----

    def choose(self, plan: HopPlan) -> RouteChoice:
        dest = self._dest(plan)
        if dest is None:  # ゲートが決めた行き先が消えた：今の機器から乗り込む（ゲートの確かめは済んでいる）
            return RouteChoice(ACTION_IN_SESSION, RouteInfo(ROUTE_IN_SESSION, skipped=SKIP_NO_OPEN))
        if self._on_dest is not None:
            try:
                self._on_dest(dest)
            except HopSecretsUnavailable:  # 伏せ字の一覧を作れない：何も送らず、新しいタブも開かずに止める
                text = secrets_unavailable_text(dest.name)
                return RouteChoice(
                    ACTION_STOP, RouteInfo(ROUTE_IN_SESSION, failure=REASON_SECRETS_UNAVAILABLE, failure_text=text),
                    detail=text, reason=REASON_SECRETS_UNAVAILABLE,
                )
        support = self._support
        if self._in_session_only:  # 人が選んだ：使い回しも新しいタブも試さず、今の機器から乗り込む（届かなければ今の失敗の扱いで止まる。経路 A へは移らない）
            return RouteChoice(ACTION_IN_SESSION, RouteInfo(ROUTE_IN_SESSION, skipped=SKIP_HUMAN, chosen_by=CHOSEN_BY_HUMAN))
        if support.find_open is not None:
            found = support.find_open(dest)
            if found is not None:
                return RouteChoice(ACTION_OPENED, RouteInfo(ROUTE_TAB, jump_hosts=tuple(found.jump_hosts), reused=True), opened=found)
        paused = self._has_paused(dest)  # 端末ログが一時停止中のタブがある：使い回さず、新しいタブを開く。開けないなら、乗り込む前に止める（REQ-79）
        skipped = self._skip_reason(dest)
        if skipped:
            if paused:
                return self._paused_stop(dest)
            return RouteChoice(ACTION_IN_SESSION, RouteInfo(ROUTE_IN_SESSION, skipped=skipped))
        assert support.open_new is not None
        request = OpenRequest(self._origin(), timeout=self._timeout, should_cancel=self._should_cancel, on_wait=self._on_wait)
        result = support.open_new(dest, request)
        if isinstance(result, OpenFailure):
            if result.unreachable:
                self._remembered.add(dest.name)
                if paused:
                    return self._paused_stop(dest)
                return RouteChoice(
                    ACTION_IN_SESSION,
                    RouteInfo(ROUTE_IN_SESSION, jump_hosts=self.jump_names(dest), failure=result.reason, failure_text=result.text),
                )
            if paused:
                return self._paused_stop(dest)
            return RouteChoice(
                ACTION_STOP, RouteInfo(ROUTE_TAB, jump_hosts=self.jump_names(dest), failure=result.reason, failure_text=result.text),
                detail=result.text, reason=result.reason,
            )
        return RouteChoice(ACTION_OPENED, RouteInfo(ROUTE_TAB, jump_hosts=tuple(result.jump_hosts) or self.jump_names(dest)), opened=result)


__all__ = ["REASON_SECRETS_UNAVAILABLE", "REASON_TAB_LOG_PAUSED", "HopRoute", "secrets_unavailable_text", "skip_text", "tab_log_paused_text"]
