"""判定役の中身（ADR-0030 決定2。REQ-38）：部品 ``read_judge`` を、関所を通して呼ぶ。送信ゲートの差し込み口（``safety/gate/read_judge.py``）の実体。

ゲートは LLM・部品を import しない（ADR-0004）ので、この中身は流れの側で作って、ゲートに渡す。

- 受け取るのは、コマンドの文（1行）と機種だけ。部品の入力もこの2つだけ（機器の出力・会話・依頼の文・調査メモは渡さない）
- 関所の許可は、機器のフォルダの許可（``FolderGrant``：機器の名前とプロファイル）。許可が無ければ、関所が送らない（→「わからない」）
- 作業記録は、流れと同じ作業のもの（関所が ``part_called``・``part_answered`` を書く）
- 送らなかった・上限・失敗・決まった形でない答え・入力が合わない、は全部「わからない」にして、失敗の種類を付ける。**上限に来ても人には聞かない**
- 使ったモデルは、プロファイルの情報から（関所の答えにある）。部品の版は部品の名前と版を結果に付ける
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace

from pydantic import ValidationError

from commandpilot.llm.gateway import (
    Failed,
    FolderGrant,
    Gateway,
    GatewayResult,
    LimitReached,
    NotSent,
    TaskLog,
)
from commandpilot.flows.llm_scope import LlmScope
from commandpilot.flows.role_profiles import RoleRouter
from commandpilot.parts.loader import LoadedPart, run_part
from commandpilot.parts.runtime import PartDone, PartHalted
from commandpilot.safety.gate.read_judge import (
    FAIL_BAD_ANSWER,
    FAIL_BAD_INPUT,
    FAIL_FAILED,
    FAIL_LIMIT,
    FAIL_NOT_SENT,
    VERDICTS,
    ReadJudgment,
)

PART_NAME = "read_judge"


class GatewayReadJudge:
    """関所を通して判定役の部品を呼ぶ。``safety.gate.read_judge.ReadJudge`` の形。"""

    def __init__(
        self, part: LoadedPart, gateway: Gateway, *, device: str, profile_id: str, task: TaskLog, router: RoleRouter | None = None,
        scope: LlmScope | None = None, secrets: Callable[[], Sequence[str]] | None = None,
    ) -> None:
        self._secrets = secrets  # 今の伏せ字の一覧を返す関数（REQ-66）。渡したときは、判定役の依頼の既知の秘密に足す。無ければ、今までと同じ
        self._scope = scope  # 乗り込んだ先の機器も許可を見る（REQ-65）。無ければ、今までと同じ（機器1台）
        self._part = part
        self._gateway = gateway
        self._device = device
        self._profile_id = profile_id
        self._router = router  # 渡したときは、判定を呼ぶたびに役割の設定で使うプロファイルを決める（REQ-57）
        self._task = task
        self._model = ""

    def judge(self, command: str, os_kind: str) -> ReadJudgment:
        version = str(self._part.spec.version)
        self._model = ""
        try:
            value = self._part.input_model(command=command, os_kind=os_kind)
        except ValidationError:
            return ReadJudgment.failed(FAIL_BAD_INPUT, "コマンドが1行でない・空、または機種が使えません", part_version=version)
        result = run_part(self._part, value, self._send)
        if isinstance(result, PartDone):
            verdict = getattr(result.output, "verdict", None)
            if verdict not in VERDICTS:
                return ReadJudgment.failed(FAIL_BAD_ANSWER, model=self._model, part_version=version)
            return ReadJudgment(verdict, str(getattr(result.output, "reason", "")), model=self._model, part_version=version)
        assert isinstance(result, PartHalted)
        failure = FAIL_FAILED
        if isinstance(result.result, NotSent):
            failure = FAIL_NOT_SENT
        elif isinstance(result.result, LimitReached):
            failure = FAIL_LIMIT  # 人には聞かない
        elif isinstance(result.result, Failed):
            failure = FAIL_FAILED
        return ReadJudgment.failed(failure, result.result.reason if isinstance(result.result, NotSent | Failed) else "", model=self._model,
                                   part_version=version)

    def _send(self, request) -> GatewayResult:  # noqa: ANN001
        profile_id = self._router.route(request) if self._router is not None else self._profile_id
        grant = self._scope.grant(profile_id) if self._scope is not None else FolderGrant(self._device, profile_id)
        if self._secrets is not None and hasattr(request, "known_secrets"):
            extra = tuple(secret for secret in self._secrets() if secret)
            if extra:
                request = replace(request, known_secrets=tuple(dict.fromkeys((*request.known_secrets, *extra))))
        result = self._gateway.ask(request, profile_id=profile_id, permission=grant, task=self._task)
        profile = getattr(result, "profile", None)
        if profile is not None:
            self._model = profile.model or profile.name or ""
        return result


__all__ = ["PART_NAME", "GatewayReadJudge"]
