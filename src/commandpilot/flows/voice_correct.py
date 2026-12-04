"""音声入力の「LLM で文脈を踏まえて直す」の流れ（ADR-0032 決定3。REQ-59）。

PartsPilot の音声入力が作った LLM への依頼（``llm_request``。OpenAI 形式の ``messages``）を、CommandPilot の関所（ADR-0018）に通して送り、返事の文を返す。
指示文・文脈の切り出し・返事の確かめは部品が行う。ここでするのは、送ってよいかの確かめと、関所への受け渡しと、作業記録だけ。

- **送り先は、その AI の欄（タブの機器）の主のプロファイルだけ**：許可の出どころは機器のフォルダの許可（``FolderGrant``）。音声入力は機器に結び付かない補助の流れ
  なので、役割ごとのプロファイル（``[llm]``）は当てない（ADR-0017 決定2・REQ-57）。機器のフォルダにそのプロファイルの許可が無い・タブに機器が結び付いていない
  （その場の接続）・プロファイルが決まっていないときは、直さない（``Declined``）
- 関所の「普通の文の入口」（``Gateway.ask_text``）を通る：伏せ字・送り先の許可の確かめ・長さの確認・上限・作業記録は、いつもどおり当たる
- 上限（ADR-0019）に来たときは、人には聞かない（補助の機能が確認の画面を出して入力を止めないため）。「上限に来たので直していません」を返す
- 作業記録：その AI の作業が動いていれば、その作業の記録に書く。動いていなければ、小さな作業を1つ作る（最初に ``voice_correct_started``、関所の2行、最後に
  ``task_finished``）。小さな作業は ``request_received`` を使わないので、「終わっていない作業」の一覧には出ない

部品から来た文は信用しないデータ。ここでは中の文を読み解かない（役割と文の形の確かめと、関所への受け渡しだけ）。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from commandpilot.flows import investigate_setup as setup
from commandpilot.flows.folder_permission import ProtectedFolderPermission
from commandpilot.flows.serial_direct import DirectSerial
from commandpilot.llm.gateway import (
    FolderGrant,
    Gateway,
    LimitReached,
    NotSent,
    TaskLog,
    TextAnswered,
    TextRequest,
    reasons,
)
from commandpilot.llm.gateway.reason_texts import reason_sentence
from commandpilot.settings.llm_usage import LlmUsageError, load_llm_usage, usage_settings_path
from commandpilot.settings.paths import Locations
from commandpilot.tasks.record import TaskRecord, TaskRecordError, new_task_id

PART_NAME: Final = "partspilot-voice"
PART_VERSION: Final = "voice"  # 部品の版は、起動のときに分かった版を呼ぶ側が渡す（分からなければこの値）
PURPOSE: Final = "voice-correct"
ENTRANCE: Final = "gui"
ALLOWED_ROLES: Final = ("system", "user", "assistant")

LIMIT_MESSAGE: Final = "上限に来たので直していません"
FOLDER_MESSAGE: Final = "このフォルダは LLM を使えないので直していません"
PROFILE_UNDECIDED_MESSAGE: Final = "使う LLM のプロファイルが決まっていないので直していません"
BAD_REQUEST_MESSAGE: Final = "パーツからの依頼の形式が決まりに合わないため補正していません"

KIND_OK: Final = "ok"
KIND_LIMIT: Final = "limit"
KIND_NOT_SENT: Final = "not_sent"
KIND_FAILED: Final = "failed"
KIND_BAD_REQUEST: Final = "bad_request"
KIND_RECORD: Final = "record"

_FOLDER_REASONS: Final = frozenset(
    {reasons.NO_PERMISSION, reasons.PROFILE_MISMATCH, reasons.FOLDER_PERMISSION_UNAVAILABLE, reasons.FOLDER_NOT_ALLOWED}
)


@dataclass(frozen=True)
class VoiceEnv:
    """時計・接続・作業の ID の作り方（テスト用の差し替え）。"""

    clock: Callable[[], float] = time.time
    environ: Mapping[str, str] | None = None
    key_loader: Any = None
    client_factory: Any = None
    new_task_id: Callable[[], str] = new_task_id


@dataclass(frozen=True)
class Eligible:
    """直してよい（送り先が決まっている）。gateway は、機器のフォルダの許可を引く口を差し込んだ関所。"""

    device: str
    profile_id: str
    profile_name: str
    gateway: Gateway


@dataclass(frozen=True)
class Declined:
    """直さない。message は人に見せる理由の文。何も送っていない。"""

    reason: str
    message: str


@dataclass(frozen=True)
class Correction:
    """直しの結果。ok のとき content が返事の文（伏せ字の後）。ok でないとき error が理由の文（部品の ``llm_response`` の ``error`` に入れる）。"""

    ok: bool
    kind: str
    content: str | None = None
    error: str | None = None


def check(
    locations: Locations, device_name: str, profile_id: str | None, env: VoiceEnv | None = None, direct: DirectSerial | None = None
) -> Eligible | Declined:
    """この AI の欄（機器とその主のプロファイル）で、LLM で直してよいかを確かめる。送らない・回数に数えない・作業記録を書かない。

    機器が結び付いていない（空）・機器のフォルダにプロファイルの許可が無い・プロファイルが決まっていない・送れない状態のときは ``Declined``。
    役割ごとのプロファイル（``[llm]``）は見ない。

    direct（REQ-80）：接続欄から直接つないだシリアルのタブ。渡すと、機器の名前は使わず、「シリアル」フォルダの許可で決める（AI の欄全体が、このフォルダの決まりで動くようにするため）。
    """
    values = env if env is not None else VoiceEnv()
    if not device_name and direct is None:
        return Declined("no_device", FOLDER_MESSAGE)  # その場の接続は、許可が無いのと同じに扱う
    found = setup.options(locations, device_name, direct)
    if isinstance(found, setup.NotPrepared):
        if found.reason in (setup.REASON_NO_PERMISSION, setup.REASON_UNKNOWN_DEVICE, reasons.PROFILE_NOT_FOUND):
            return Declined("folder", FOLDER_MESSAGE)
        return Declined(found.reason, f"LLM の設定を読めないので直していません（{found.message}）")
    ids = [choice.id for choice in found.choices]
    chosen = profile_id if isinstance(profile_id, str) and profile_id else None
    if chosen is None:
        if len(ids) != 1:
            return Declined("profile_undecided", PROFILE_UNDECIDED_MESSAGE)
        chosen = ids[0]
    elif chosen not in ids:
        return Declined("folder", FOLDER_MESSAGE)
    name = next(choice.name for choice in found.choices if choice.id == chosen)
    try:
        usage = load_llm_usage(usage_settings_path(locations))
    except LlmUsageError as exc:
        return Declined(reasons.USAGE_SETTINGS_INVALID, f"LLM の使用量の設定を読めないので直していません（{exc}）")
    gateway = Gateway(
        profiles_file=setup.profiles_path(locations), data_dir=locations.data_dir, settings=usage, clock=values.clock,
        environ=values.environ, key_loader=values.key_loader, client_factory=values.client_factory,
        folder_permission=ProtectedFolderPermission(found.effective),
    )
    problem = gateway.can_send(chosen, FolderGrant(found.device.name, chosen))
    if problem is not None:
        if problem in _FOLDER_REASONS:
            return Declined("folder", FOLDER_MESSAGE)
        return Declined(problem, f"LLM に送れない状態なので直していません（{problem}）")
    return Eligible(found.device.name, chosen, name, gateway)


def _valid_messages(value: object) -> tuple[tuple[str, str], ...] | None:
    if not isinstance(value, list) or not value:
        return None
    result: list[tuple[str, str]] = []
    for item in value:
        if not isinstance(item, dict):
            return None
        role, content = item.get("role"), item.get("content")
        if role not in ALLOWED_ROLES or not isinstance(content, str):
            return None
        result.append((role, content))
    return tuple(result)


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def correct(
    eligible: Eligible,
    request: Mapping[str, Any],
    *,
    locations: Locations,
    task: TaskLog | None = None,
    env: VoiceEnv | None = None,
    part_version: str = PART_VERSION,
) -> Correction:
    """部品から来た ``llm_request`` を関所に通して送り、返事の文を返す（人には聞かない）。

    ``task`` はその AI の作業が動いているときの作業記録（その記録に書く）。無ければ小さな作業を1つ作る。
    ``purpose`` が ``voice-correct`` でない・``messages`` の形が違うときは、送らずに ``bad_request``。
    """
    values = env if env is not None else VoiceEnv()
    messages = _valid_messages(request.get("messages"))
    prompt_version = request.get("prompt_version")
    if request.get("purpose") != PURPOSE or messages is None or not isinstance(prompt_version, str) or not prompt_version:
        return Correction(False, KIND_BAD_REQUEST, error=BAD_REQUEST_MESSAGE)

    own: TaskRecord | None = None
    log: TaskLog
    if task is None:
        try:
            own = TaskRecord(locations.data_dir, values.new_task_id(), clock=values.clock)
            own.append(
                "voice_correct_started",
                {"entrance": ENTRANCE, "device": eligible.device, "purpose": PURPOSE, "prompt_version": prompt_version,
                 "profile": {"id": eligible.profile_id, "name": eligible.profile_name}},
            )
        except (TaskRecordError, OSError) as exc:
            return Correction(False, KIND_RECORD, error=f"作業記録を書けないので直していません（{type(exc).__name__}）")
        log = own
    else:
        log = task

    text_request = TextRequest(
        part_name=PART_NAME, part_version=part_version, purpose=PURPOSE, prompt_version=prompt_version, messages=messages,
        temperature=_number(request.get("temperature")), max_tokens=_count(request.get("max_tokens")),
    )
    try:
        result = eligible.gateway.ask_text(
            text_request, profile_id=eligible.profile_id, permission=FolderGrant(eligible.device, eligible.profile_id), task=log
        )
    except (TaskRecordError, OSError) as exc:
        result = None
        outcome = Correction(False, KIND_RECORD, error=f"作業記録を書けないので直していません（{type(exc).__name__}）")
    if result is not None:
        outcome = _outcome_of(result)
    if own is not None:
        try:
            own.append(
                "task_finished",
                {"exit_code": 0 if outcome.ok else 1, "stop_reason": None if outcome.ok else outcome.kind, "calls": _calls(own)},
            )
        except (TaskRecordError, OSError):
            pass
    return outcome


def _calls(task: TaskLog) -> int:
    try:
        return sum(1 for row in task.read() if row.get("type") == "part_called")
    except (TaskRecordError, OSError):
        return 0


def _outcome_of(result: object) -> Correction:
    if isinstance(result, TextAnswered):
        return Correction(True, KIND_OK, content=result.text)
    if isinstance(result, LimitReached):
        return Correction(False, KIND_LIMIT, error=LIMIT_MESSAGE)
    if isinstance(result, NotSent):
        if result.reason in _FOLDER_REASONS:
            return Correction(False, KIND_NOT_SENT, error=FOLDER_MESSAGE)
        return Correction(False, KIND_NOT_SENT, error=f"LLM へ送らなかったので直していません（{reason_sentence(result.reason)}）")
    reason = getattr(result, "reason", "failed")
    return Correction(False, KIND_FAILED, error=f"LLM の返事を使えなかったので直していません（{reason_sentence(reason)}）")


__all__ = [
    "BAD_REQUEST_MESSAGE",
    "FOLDER_MESSAGE",
    "LIMIT_MESSAGE",
    "PROFILE_UNDECIDED_MESSAGE",
    "Correction",
    "Declined",
    "Eligible",
    "VoiceEnv",
    "check",
    "correct",
]
