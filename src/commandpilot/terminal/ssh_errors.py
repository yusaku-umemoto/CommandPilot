"""SSH を開くときの例外（REQ-17）。どの段（踏み台 → 機器）で起きたかを持つ。

すべて `TerminalError` の子（今の `LoginFailed`・`Unreachable`・`HostKeyMismatch` の子なので、今の受け取り方のままで受けられる）。
文には指紋・段・機器名・場所だけを入れる。パスワード・パスフレーズ・答え・機器から来た文は入れない。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from commandpilot.terminal.errors import HostKeyMismatch, LoginFailed, Unreachable
from commandpilot.terminal.hostkeys import HostKeyInfo
from commandpilot.terminal.reach import Reach, classify_reach


@dataclass(frozen=True)
class StageInfo:
    """多段の1段。`index` は 1 から（最初の踏み台が 1、機器が最後）。1段だけ（踏み台なし）なら count は 1。"""

    index: int
    count: int
    device: str  # 機器名（無ければホスト:ポート）
    target: str  # ホスト:ポート（ホスト鍵の記録の見出し）

    @property
    def is_last(self) -> bool:
        return self.index == self.count

    def label(self) -> str:
        if self.count == 1:  # 踏み台なし：「1/1段目」は要らない（決定者が画面で見つけた 2026-12-08）
            return self.target if self.device in ("", self.target) else f"{self.device}（{self.target}）"
        return f"{self.index}/{self.count}段目（{self.device}・{self.target}）"

    def prefixed(self, message: str) -> str:
        """段の付いた文。踏み台なしは、どの機器かを画面が別に出している（「接続先：…」）ので、段を付けない。"""
        return message if self.count == 1 else f"{self.label()}：{message}"


class UnknownHostKey(HostKeyMismatch):
    """記録の無い機器のホスト鍵。つながずに（鍵交換だけで）取った鍵と指紋を持つ。人が受け入れる口を通してから開き直す。"""

    def __init__(self, stage: StageInfo, host_key: HostKeyInfo, device_name: str | None) -> None:
        self.stage = stage
        self.host_key = host_key
        self.device_name = device_name
        message = (f"{stage.label()}の SSH ホストキーは未登録です（フィンガープリント {host_key.fingerprint}）。"
                   "フィンガープリントを確認してから受け入れてください")
        super().__init__(message, expected_fingerprint=None, actual_fingerprint=host_key.fingerprint)

    @property
    def target(self) -> str:
        return self.stage.target

    @property
    def fingerprint(self) -> str:
        return self.host_key.fingerprint


class ChangedHostKey(HostKeyMismatch):
    """記録と違うホスト鍵。断る。記録の指紋と今の指紋の両方を持つ。

    今の鍵そのもの（host_key）と機器名（device_name）も持つ（REQ-25）。人が画面で指紋を確かめて「受け入れ直す」ときに、
    見せた指紋と差し替える鍵が必ず同じになるように、断るときに鍵交換だけ（認証なし）で取り直した鍵をそのまま持たせる。
    取り直せなかったときは host_key が None で、受け入れ直しは出さない。
    """

    def __init__(self, stage: StageInfo, *, expected_fingerprint: str, actual_fingerprint: str,
                 known_hosts: Path, host_key: HostKeyInfo | None = None, device_name: str | None = None,
                 expected_key_type: str | None = None) -> None:
        self.stage = stage
        self.known_hosts = known_hosts
        self.host_key = host_key
        self.device_name = device_name
        self.expected_key_type = expected_key_type
        message = (f"{stage.label()}の SSH ホストキーが登録済みのものと異なるため、接続を中止しました"
                   f"（登録済み {expected_fingerprint}・現在 {actual_fingerprint}）。"
                   "機器のホストキーが正当に変更された場合は、画面の［ホストキーを再登録］で、登録済みと現在のフィンガープリントを確認して再登録できます"
                   f"（登録先：{known_hosts} の \"{stage.target}\"）")
        super().__init__(message, expected_fingerprint=expected_fingerprint, actual_fingerprint=actual_fingerprint)

    @property
    def target(self) -> str:
        return self.stage.target


class StageLoginFailed(LoginFailed):
    """どの段で認証が断られたか（`stage`）を持つ `LoginFailed`。"""

    def __init__(self, stage: StageInfo, message: str, *, kind: str = "auth") -> None:
        self.stage = stage
        super().__init__(stage.prefixed(message), kind=kind)


class StageUnreachable(Unreachable):
    """どの段でつながらなかったか（`stage`）を持つ `Unreachable`。

    `reach` は、元の例外の鎖を見て分けた「届かないか」（REQ-67。`terminal/reach.py`）。段の例外を作るとき、元の鎖は捨てるので、
    ここに持たせる。作る側が渡さなければ、段の例外自身の理由から分ける。
    """

    def __init__(self, stage: StageInfo, reason: str, message: str = "", *, offered_kex=(), reach: Reach | None = None) -> None:
        self.stage = stage
        self.reach = reach if reach is not None else classify_reach(Unreachable(reason, message))
        super().__init__(reason, stage.prefixed(message or reason), offered_kex=offered_kex)
