"""経路 A（登録の経路で新しく開いた接続）の、確かめ・戻りの出来事の部品（REQ-67。ADR-0036 決定4）。

``safety/gate/hop.py`` の ``HopSession``（経路 B：今の機器から乗り込む。ログインと戻りは固定の文で送る）と同じ口を持つ。流れから見て、どちらも同じに使える。
経路 A は、接続そのものが開く口（画面ではタブ、CLI ではタブの無い接続）で済んでいるので、ここは次のことだけをする。

- ``enter``：プロンプトの名前を X の登録の名前と比べる。合わなければ、新しい接続を閉じて失敗にする（使い回したものは閉じない）。
- ``leave``：返す口を呼ぶ（AI の番と「AI が使用中」の帯を返す）。**新しい接続には何も送らない（exit も送らない）。タブとつながりは残す**。
- 作業記録に ``hop_entered``・``hop_failed``・``hop_left`` を、経路の種類・踏み台・経路 A の失敗の理由つきで書く。
- 端末ログに、元の接続には「AI が新しいタブで X を開きました」、新しい接続には「AI が開いた（元のタブ Y）」を残す。
"""

from __future__ import annotations

from collections.abc import Callable

from commandpilot.flows.hop_support import OpenedDevice
from commandpilot.safety.gate import record, target
from commandpilot.safety.gate.hop import FAIL_TARGET, HopEntered, HopFailed, HopLeft, HopStatus
from commandpilot.safety.gate.hop_form import HopPlan
from commandpilot.safety.gate.hop_route import RouteInfo
from commandpilot.safety.gate.link import GateLink

_FAIL_TARGET_TEXT = "行き先のプロンプトのホスト名が、機器一覧の登録と合いませんでした"


class TabEntry:
    """経路 A で開いた1つの接続に1つ作る。"""

    def __init__(
        self,
        opened: OpenedDevice,
        *,
        plan: HopPlan,
        source_link: GateLink,
        dest_os: str,
        dest_hostname: str | None,
        route: RouteInfo,
        record_sink: record.RecordSink | None = None,
        known_secrets: tuple[str, ...] = (),
        on_status: Callable[[HopStatus], None] | None = None,
    ) -> None:
        self._opened = opened
        self._plan = plan
        self._source_link = source_link
        self._dest_os = dest_os
        self._dest_hostname = dest_hostname
        self._route = route
        self._events = record.Events(record_sink, known_secrets=known_secrets)
        self._on_status = on_status
        self._entered = False
        self._left = False

    @property
    def source(self) -> str:
        return self._plan.source

    @property
    def dest(self) -> str:
        return self._plan.dest

    @property
    def entered(self) -> bool:
        return self._entered and not self._left

    @property
    def opened(self) -> OpenedDevice:
        return self._opened

    def _fields(self) -> dict[str, object]:
        return self._route.fields()

    def enter(self) -> HopEntered | HopFailed:
        """プロンプトの名前を、X の登録の名前と比べる。合わなければ閉じて失敗。未登録なら警告だけ（接続先の確かめの結果に出る）。"""
        link = self._opened.link
        state = link.prompt
        found = target.check_target(state, self._dest_hostname, self._dest_os)
        if found.status == target.MISMATCH:
            self._events.put(
                record.HOP_ENTERED, source=self.source, dest=self.dest, prompt=state.base, target=found.status, prompt_host=found.prompt_host,
                registered_host=found.registered_host, accepted=False, **self._fields(),
            )
            try:
                self._opened.close()  # 新しく開いたものは閉じる（使い回したものは、開く口が閉じない）
            except Exception:  # noqa: BLE001 - 閉じる処理の失敗は、失敗の報告を妨げない
                pass
            self._events.put(record.HOP_FAILED, source=self.source, dest=self.dest, reason=FAIL_TARGET, back=True, detail=None, **self._fields())
            self._status(HopStatus("failed", self.source, self.dest, f"{self.dest} へ乗り込めませんでした：{_FAIL_TARGET_TEXT}"))
            return HopFailed(
                FAIL_TARGET, _FAIL_TARGET_TEXT, back=True,
                notes=(f"プロンプトのホスト名: {found.prompt_host or '（読めません）'} / 機器一覧: {found.registered_host or '（未登録）'}",),
            )
        self._entered = True
        self._events.put(
            record.HOP_ENTERED, source=self.source, dest=self.dest, prompt=state.base, target=found.status, prompt_host=found.prompt_host,
            registered_host=found.registered_host, accepted=True, **self._fields(),
        )
        self._source_link.notice_hop("hop_enter", f"AI が新しいタブで {self.dest} を開きました")
        link.notice_hop("hop_enter", f"AI が開いた（元のタブ {self.source}）")
        self._status(HopStatus("entered", self.source, self.dest, f"乗り込み中：{self.dest}（元：{self.source}・新しいタブ）"))
        return HopEntered(self.source, self.dest, state, found)

    def leave(self, reason: str = "") -> HopLeft:
        """AI の番と帯を返す（タブとつながりは残す）。新しい接続へは何も送らない。``reason`` は作業記録に残す補足（AI 用のシェルを抜けられなかったとき）。"""
        if not self.entered:
            return HopLeft(True)
        self._left = True
        try:
            self._opened.give_back()
        except Exception:  # noqa: BLE001 - 返す処理の失敗で、元に戻ることは止めない（元の機器はそのまま）
            pass
        self._events.put(record.HOP_LEFT, source=self.source, dest=self.dest, ok=True, reason=reason or None, detail=None, sent=False, **self._fields())
        self._source_link.notice_hop("hop_leave", f"戻り：{self.source}")
        self._status(HopStatus("left", self.source, self.dest, f"{self.source} に戻りました"))
        return HopLeft(True)

    def lost(self) -> HopLeft:
        """見失った（人がタブを閉じた・つながりが切れた）：何も送らずに元へ戻る。作業記録に理由を書く。"""
        if self._left:
            return HopLeft(True)
        self._left = True
        try:
            self._opened.give_back()
        except Exception:  # noqa: BLE001
            pass
        self._events.put(record.HOP_LEFT, source=self.source, dest=self.dest, ok=True, reason="lost", detail=None, sent=False, **self._fields())
        self._source_link.notice_hop("hop_failed", f"{self.dest} を見失いました（AI が開いたタブが閉じられたか、接続が切れました）")
        return HopLeft(True, reason="lost")

    def _status(self, status: HopStatus) -> None:
        if self._on_status is None:
            return
        try:
            self._on_status(status)
        except Exception:  # noqa: BLE001 - 知らせの失敗で、乗り込みを止めない
            pass


__all__ = ["TabEntry"]
