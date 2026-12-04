"""部品が LLM を呼ぶ口と、部品の結果（ADR-0020 決定1、ADR-0018）。

部品は ``part.py`` の ``run(llm, 入力)`` の中で、渡された口（``LlmPort``）を **1回だけ** 使う。口は、組み立てた指示文・
部品の名前と版・断片の版を詰めた依頼を作り、関所（llm/gateway）へ渡す。部品は関所以外の道を持たない。
口の先（関所・プロファイル・作業記録・許可）は、呼ぶ側（流れの層）が ``send`` として差し込む。

結果は2つのうちのどちらか。

- ``PartDone``：出力の型の値と、関所の答え
- ``PartHalted``：止まった理由。送らなかった・上限に来た・失敗した・中身を見るだけ（dry-run）・番号が一覧に無い

部品は、答えが使えないときに例外 ``PartStopped`` を出して止める（口が出す）。枠がそれを ``PartHalted`` にする。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from pydantic import BaseModel

from commandpilot.llm.gateway import (
    Answered,
    DataBlock,
    Failed,
    GatewayRequest,
    GatewayResult,
    LimitReached,
    NotSent,
    Preview,
)
from commandpilot.parts.spec import PartSpec

STOP_NOT_SENT = "not_sent"  # 送らなかった（関所が断った。理由は result の reason）
STOP_LIMIT = "limit_reached"  # 上限に来て送らなかった
STOP_FAILED = "failed"  # 送ったが使える答えにならなかった（型に合わない・切れた・API のエラー）
STOP_DRY_RUN = "dry_run"  # 中身を見るだけ（送っていない）
STOP_BAD_NUMBER = "number_not_in_list"  # LLM の答えの番号が一覧に無い

Sender = Callable[[GatewayRequest], GatewayResult | Preview]


class PartStopped(Exception):
    """部品が先へ進めずに止まる。reason は STOP_*。detail は人が読む短い文（LLM の答えの中身は入れない）。"""

    def __init__(
        self,
        reason: str,
        *,
        detail: str | None = None,
        result: GatewayResult | None = None,
        preview: Preview | None = None,
    ) -> None:
        super().__init__(reason)
        self.reason = reason
        self.detail = detail
        self.result = result
        self.preview = preview


@dataclass(frozen=True)
class PartDone:
    """できた。output は出力の型の値、answered は関所の答え（呼び出しの回数・トークン・料金など）。"""

    output: BaseModel
    answered: Answered
    known_secrets: tuple[str, ...] = ()  # 部品が関所へ渡した既知の秘密の語（出力に伏せ字を当てるために呼ぶ側が使う）


@dataclass(frozen=True)
class PartHalted:
    """止まった。result は関所の結果（送らなかった・上限・失敗のとき）、preview は dry-run のとき。

    answered は、関所が答えを返した後で止まったとき（番号が一覧に無いなど）の、関所の答え（回数・トークン・料金）。
    """

    reason: str
    detail: str | None = None
    result: GatewayResult | None = None
    preview: Preview | None = None
    answered: Answered | None = None
    known_secrets: tuple[str, ...] = ()


PartResult = PartDone | PartHalted


class LlmPort:
    """部品専用の LLM の口。1回の実行で1回だけ ``ask`` できる。"""

    def __init__(self, spec: PartSpec, send: Sender) -> None:
        self._spec = spec
        self._send = send
        self._asked = False
        self.answered: Answered | None = None
        self.known_secrets: tuple[str, ...] = ()

    def ask[T: BaseModel](
        self,
        reply_model: type[T],
        data: Sequence[DataBlock] = (),
        *,
        known_secrets: Sequence[str] = (),
    ) -> T:
        """指示文（断片＋prompt.md）と、信用しないデータの並びを関所へ渡し、型に合った答えを返す。

        送らなかった・上限・失敗・dry-run のときは ``PartStopped`` を出す（部品はそれを受けずに外へ出してよい）。
        """
        if self._asked:
            raise RuntimeError("部品は LLM を1回だけ呼びます")
        self._asked = True
        self.known_secrets = tuple(known_secrets)
        request = GatewayRequest(
            part_name=self._spec.name,
            part_version=str(self._spec.version),
            fragment_version=self._spec.fragment_label,
            instruction=self._spec.instruction,
            data=tuple(data),
            reply_model=reply_model,
            known_secrets=tuple(known_secrets),
            role=self._spec.model,
        )
        result = self._send(request)
        if isinstance(result, Preview):
            raise PartStopped(STOP_DRY_RUN, preview=result)
        if isinstance(result, Answered):
            self.answered = result
            value = result.value
            assert isinstance(value, reply_model)
            return value
        if isinstance(result, NotSent):
            raise PartStopped(STOP_NOT_SENT, result=result)
        if isinstance(result, LimitReached):
            raise PartStopped(STOP_LIMIT, result=result)
        assert isinstance(result, Failed)
        raise PartStopped(STOP_FAILED, result=result)
