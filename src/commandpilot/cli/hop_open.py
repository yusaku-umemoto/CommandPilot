"""CLI（``flow run investigate`` など）で、AI が登録の経路（経路 A）で別の機器を開く口（REQ-67。ADR-0036）。

画面ではタブを作るところを、CLI では「タブの無い新しい接続」（``tools/open_device.py``）として開く。流れは同じ（``flows/hop_route.py``）。

- TCP の接続の待ちは段ごとに5秒（``OpenRequest.timeout``）。パスワードを聞く関数は、最初の接続と同じもの。
- 知らないホストキー・違うホストキーは「止める」（人が ``hostkeys accept``・``replace`` を実行してからやり直す。この口では受け入れない）。
- 開いた接続は、戻った後も閉じず、同じ作業の中で X へもう一度行くときに使い回す。作業の終わりに、呼び出し側が ``close_all`` でまとめて閉じる。
  端末ログが一時停止中の接続は使い回さない（REQ-79。``has_paused`` が「一時停止中のものがある」と答える）。
- pilot-call は乗り込みの道具を渡さないので、これを使わない。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from commandpilot.flows.hop_support import OpenedDevice, OpenFailure, OpenRequest
from commandpilot.safety.gate.link import LOG_PAUSED, GateLink
from commandpilot.settings.devices.model import Device, DeviceList
from commandpilot.terminal import reach
from commandpilot.tools import open_device as opening


@dataclass
class CliOpened:
    """経路 A で開けた接続（``OpenedDevice`` を満たす）。タブは無い。"""

    link: GateLink
    opened: Any
    device_name: str
    jump_hosts: tuple[str, ...] = ()
    reused: bool = False
    owner: "CliHopOpening | None" = None

    def lost(self) -> bool:
        return bool(self.link.is_closed)

    def give_back(self) -> None:
        """戻った：接続は残す（同じ作業の中で、もう一度使い回す）。"""

    def close(self) -> None:
        """名前が合わなかったとき：新しく開いた接続を閉じる（使い回したものは閉じない）。"""
        if self.reused:
            return
        if self.owner is not None:
            self.owner.forget(self.device_name)
        self.opened.close()

    def notice_stuck(self, text: str) -> None:
        """CLI には帯が無い。"""


class CliHopOpening:
    """CLI の ``HopSupport.find_open``・``open_new`` の実体。作業1つに1つ作る。"""

    def __init__(
        self,
        devices: DeviceList,
        *,
        opener: Callable[..., Any] | None = None,
        open_args: dict[str, Any],
    ) -> None:
        self._devices = devices
        self._opener = opener or opening.open_device
        self._args = open_args  # log_settings・known_hosts・book・ask_secret など（最初の接続と同じもの）
        self._open: dict[str, CliOpened] = {}

    def forget(self, name: str) -> None:
        self._open.pop(name, None)

    def find_open(self, device: Device) -> CliOpened | None:
        found = self._open.get(device.name)
        if found is None:
            return None
        if found.lost():
            self._open.pop(device.name, None)
            return None
        if self._paused(found):  # 端末ログが一時停止中：使い回さない（REQ-79）
            return None
        return CliOpened(found.link, found.opened, found.device_name, found.jump_hosts, reused=True, owner=self)

    @staticmethod
    def _paused(found: CliOpened) -> bool:
        try:
            return found.link.log_problem() == LOG_PAUSED
        except Exception:  # noqa: BLE001 - 調べられないときは「一時停止中ではない」として今までどおり
            return False

    def has_paused(self, device: Device) -> bool:
        """X の開いている接続が、端末ログが一時停止中か（REQ-79）。"""
        found = self._open.get(device.name)
        return found is not None and not found.lost() and self._paused(found)

    def open_new(self, device: Device, request: OpenRequest) -> CliOpened | OpenFailure:
        try:
            opened = self._opener(self._devices, device, connect_timeout=request.timeout, **self._args)
        except opening.OpenDeviceError as exc:
            seen = exc.reach if exc.reach is not None else reach.make_reach(reach.OTHER)
            return OpenFailure(seen.reason, exc.message, seen.unreachable)
        jumps = tuple(device.jump_hosts)
        cli = CliOpened(opened.link, opened, device.name, jumps, reused=False, owner=self)
        self._open[device.name] = cli
        return cli

    def close_all(self) -> None:
        """作業の終わりに、開いた接続をまとめて閉じる。"""
        for cli in list(self._open.values()):
            try:
                cli.opened.close()
            except Exception:  # noqa: BLE001 - 閉じる処理の失敗は、ほかの接続を閉じるのを妨げない
                pass
        self._open.clear()


__all__ = ["CliHopOpening", "CliOpened", "OpenedDevice"]
