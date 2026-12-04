"""LLM へ送ってよい機器の範囲（REQ-65。ADR-0017）。

ふつうは、調べている機器 1 台のフォルダの許可だけを見る。AI が別の機器へ乗り込むと、その機器の出力が調査メモに入りうる。
乗り込んだ後は、調査メモに出力が入った機器（乗り込み元と、乗り込んだ先）の **フォルダ全部が許しているプロファイルにだけ** 送る（厳しい側。Claude の判断）。
この範囲を1つのものにして、関所へ渡す許可（``FolderGrant``）・役割ごとのプロファイルの選び方・判定役の口が、同じものを見る。
"""

from __future__ import annotations

from commandpilot.llm.gateway import FolderGrant


class LlmScope:
    """主の機器と、乗り込んだ先の機器の名前の並び。増えるだけで、減らさない（調査メモに出力が入ったあとは、戻っても許可の範囲は広いまま）。"""

    def __init__(self, device: str) -> None:
        self.device = device
        self._also: list[str] = []

    def add(self, name: str) -> None:
        if name and name != self.device and name not in self._also:
            self._also.append(name)

    @property
    def also(self) -> tuple[str, ...]:
        return tuple(self._also)

    def grant(self, profile_id: str) -> FolderGrant:
        return FolderGrant(self.device, profile_id, also=self.also)


__all__ = ["LlmScope"]
