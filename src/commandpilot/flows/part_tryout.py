"""部品を1つ動かす・採点する・一覧にする（REQ-05。``commandpilot-cli part run`` / ``part eval`` / ``part list`` の中身）。

部品（parts）・関所（llm/gateway）・作業記録（tasks）・伏せ字（safety/masking）をまとめて使うので、流れの層に置く
（部品のフォルダは作業記録と伏せ字を import できない。ADR-0004）。CLI は依頼を作って結果を描くだけ。

part run
    ``--input`` のファイル（部品の入力の型の JSON。ケースのファイルを渡したら、その ``input`` を使う）で部品を1回動かす。
    ``--dry-run``：伏せ字を当てた後に送る中身を出すだけ（データのフォルダに何も書かない。キーも読まない）。
    本物に送るには ``--profile`` と ``--confirm`` の両方が要る（ADR-0006 決定4。片方だけ・どちらも無ければ送らずに 2）。
    両方あれば、そのプロファイルを「利用者が明示して選んだ」ものとして扱い、本物のデータのフォルダの関所を使う
    （PC 全体の回数と月の上限に数える。新しい作業の ID で作業記録を作る）。出力の文字には伏せ字を当ててから出す。

part eval
    ``cases/`` を流して決め手で採点する。既定は偽の LLM（関所の下に差し込み、使い捨ての一時フォルダで動かして終わったら消す。
    PC 全体の回数にも本物の作業記録にも触れない）。``--profile`` と ``--confirm`` の両方があれば本物で流す
    （この採点の1回を1つの作業とし、作業記録を1つ作る）。最初にケースを全部読み、誤りが1件でもあれば何も流さずに 2。

part list
    部品ごとに、名前・版・断片の版・モデルの種類。読めない部品は理由付きで出す。

終了コード
    part run：0 答えた／1 送ったが使える答えにならなかった／2 受け付けなかった・送らなかった（上限・長すぎるを含む）
    part eval：0 全部合格／1 不合格がある／2 受け付けなかった・送らなかった／4 上限で未実施が残った（2 → 4 → 1 の順に優先）
    part list：0／読めない部品があれば 1

versions.lock と合わないときも止めずに動かす（指示文を直しながら試せるように）。代わりに警告を出し、結果に
``lock_matches=false`` を載せる。合わないまま残るのを防ぐのはテストの役目。
"""

from __future__ import annotations

import json
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from commandpilot.llm.gateway import (
    Failed,
    FieldError,
    Gateway,
    GatewayResult,
    LimitReached,
    NotSent,
    Preview,
    ProfileInfo,
    UserChoice,
    preview_request,
    reasons,
)
from commandpilot.llm.gateway.connect import ClientFactory, info_of, traits_of
from commandpilot.llm.gateway.fake import FAKE_PROFILE_ID, FakeClient, fake_gateway
from commandpilot.parts import cases as cases_mod
from commandpilot.parts import lock as lock_mod
from commandpilot.parts.cases import Case, CaseError
from commandpilot.parts.loader import LoadedPart, PartEntry, discover_parts, load_part_by_name, run_part
from commandpilot.parts.runtime import (
    STOP_BAD_NUMBER,
    STOP_DRY_RUN,
    STOP_FAILED,
    STOP_LIMIT,
    STOP_NOT_SENT,
    PartDone,
    PartHalted,
)
from commandpilot.parts.spec import PartError, PartPlaces, PartSpec
from commandpilot.safety.masking import mask_text
from commandpilot.settings.llm_limits import DEFAULT_INPUT_LIMITS, input_limits_from_settings_file
from commandpilot.settings.llm_profiles import LlmProfilesError, load_profiles, profiles_path
from commandpilot.settings.llm_usage import LlmUsageError, load_llm_usage, usage_settings_path
from commandpilot.settings.paths import Locations
from commandpilot.tasks.record import TaskRecord, TaskRecordError, new_task_id

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_REJECTED = 2
EXIT_INCOMPLETE = 4

MIN_REPEAT = 1
MAX_REPEAT = 20

# 結果の理由（reasons の名前に加えて、この処理が決めるもの）
REASON_OK = "ok"
REASON_DRY_RUN = "dry_run"
REASON_PART_ERROR = "part_error"  # 部品が見つからない・決まりに合わない
REASON_BAD_INPUT = "bad_input"  # --input が読めない・型に合わない
REASON_NEEDS_CONFIRM = "needs_profile_and_confirm"  # --profile と --confirm の片方だけ・どちらも無い
REASON_BAD_CASES = "bad_cases"  # ケースの誤り
REASON_BAD_REPEAT = "bad_repeat"  # --repeat が範囲外
REASON_TASK_RECORD = "task_record_error"  # 作業記録が書けない
REASON_FAILED_CASES = "failed_cases"  # eval：不合格がある
REASON_INCOMPLETE = "incomplete"  # eval：上限で未実施が残った

EXAMPLE_NOTE = "CLI の LLM と custom-http-json ではこの後に例が1つ足されます"
NEEDS_CONFIRM_TEXT = "送るには --profile と --confirm が要ります。中身だけ見るなら --dry-run"
LLM_FAKE = "fake"

PASSED = "passed"
FAILED = "failed"
NOT_RUN = "not_run"


# --- 結果の型 ---


@dataclass(frozen=True)
class PartRef:
    """結果に載せる部品の情報（名前・版・断片の版・モデルの種類）。"""

    name: str
    version: int
    fragments: dict[str, str]
    model: str


def part_ref(spec: PartSpec) -> PartRef:
    return PartRef(spec.name, spec.version, spec.fragment_map, spec.model)


@dataclass(frozen=True)
class RunOutcome:
    """part run の結果。sent は、LLM に送ったか（None は不明）。"""

    exit_code: int
    reason: str
    sent: bool | None
    dry_run: bool = False
    part: PartRef | None = None
    profile: ProfileInfo | None = None
    output: dict[str, Any] | None = None  # 伏せ字を当てた後の出力
    task_id: str | None = None
    calls: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_yen: float | None = None
    usage_recorded: bool = True
    lock_matches: bool | None = None
    lock_problems: tuple[str, ...] = ()
    detail: str | None = None  # 標準エラーの知らせ用。場所・理由だけで、入力や応答の中身は入れない
    notices: tuple[str, ...] = ()  # 標準エラーの知らせ（料金を数えない接続など）
    limit: LimitReached | None = None
    fields: tuple[FieldError, ...] = ()
    status_code: int | None = None
    retry_after: int | None = None
    preview: Preview | None = None
    example_note: str | None = None

    @property
    def ok(self) -> bool:
        return self.exit_code == EXIT_OK


@dataclass(frozen=True)
class CaseResult:
    """eval のケース1件。runs は流した回数、passed_runs は合格した回数。"""

    name: str
    status: str  # passed / failed / not_run
    runs: int = 0
    passed_runs: int = 0
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class EvalOutcome:
    exit_code: int
    reason: str
    llm: str | None = None  # fake か profile（本物で流したとき）
    repeat: int = 1
    part: PartRef | None = None
    profile: ProfileInfo | None = None
    cases: tuple[CaseResult, ...] = ()
    task_id: str | None = None
    calls: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_yen: float | None = None
    lock_matches: bool | None = None
    lock_problems: tuple[str, ...] = ()
    detail: str | None = None
    notices: tuple[str, ...] = ()
    limit: LimitReached | None = None

    @property
    def ok(self) -> bool:
        return self.exit_code == EXIT_OK

    @property
    def passed(self) -> int:
        return sum(1 for c in self.cases if c.status == PASSED)

    @property
    def failed(self) -> int:
        return sum(1 for c in self.cases if c.status == FAILED)

    @property
    def not_run(self) -> int:
        return sum(1 for c in self.cases if c.status == NOT_RUN)


@dataclass(frozen=True)
class PartListItem:
    name: str
    version: int | None = None
    fragments: dict[str, str] | None = None
    model: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class ListOutcome:
    exit_code: int
    parts: tuple[PartListItem, ...]

    @property
    def ok(self) -> bool:
        return self.exit_code == EXIT_OK


# --- 共通の補助 ---


def _masker(secrets: tuple[str, ...] = ()) -> Callable[[str], str]:
    """文に伏せ字を当てる関数。secrets は部品が関所へ渡した既知の秘密の語（出力にも同じ語を伏せるため）。"""
    return lambda text: mask_text(text, secrets).text


def _mask_value(value: Any, mask: Callable[[str], str]) -> Any:
    """出力の中の文字（値だけ。欄の名前は変えない）に伏せ字を当てる。"""
    if isinstance(value, str):
        return mask(value)
    if isinstance(value, dict):
        return {key: _mask_value(item, mask) for key, item in value.items()}
    if isinstance(value, list):
        return [_mask_value(item, mask) for item in value]
    return value


def _sent_calls(task: TaskRecord) -> int:
    """作業記録から数える、LLM へ送った回数（停止の理由とは別の履歴）。CLI が見つからず送れなかった分は数えない。"""
    try:
        records = task.read()
    except TaskRecordError:
        return 0
    count = 0
    for record in records:
        if record.get("type") != "part_answered":
            continue
        failure = record.get("failure")
        if isinstance(failure, dict) and failure.get("kind") == reasons.CLIENT_UNAVAILABLE:
            continue
        count += 1
    return count


def _lock_state(places: PartPlaces) -> tuple[bool, tuple[str, ...]]:
    problems = lock_mod.check_lock(places)
    return not problems, tuple(str(p) for p in problems)


def _lock_notice(problems: tuple[str, ...]) -> tuple[str, ...]:
    if not problems:
        return ()
    shown = "\n".join(f"  {line}" for line in problems)
    return (f"警告: versions.lock と合いません（動かしますが、テストは落ちます）\n{shown}",)


class _InputError(Exception):
    pass


def _validation_lines(exc: ValidationError) -> str:
    """入力の誤りの場所と理由（pydantic の定型の文だけ。入力の値は入れない）。"""
    lines = []
    for item in exc.errors(include_url=False, include_context=False, include_input=False)[:20]:
        where = ".".join(str(part) for part in item["loc"]) or "(全体)"
        lines.append(f"{where}: {item['msg']}")
    return "\n".join(lines)


def _validate_input(part: LoadedPart, data: Any) -> BaseModel:
    try:
        return part.input_model.model_validate(data)
    except ValidationError as exc:
        raise _InputError(_validation_lines(exc)) from None


def _read_input_file(part: LoadedPart, path: Path) -> BaseModel:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise _InputError("--input のファイルがありません") from None
    except (OSError, UnicodeDecodeError, ValueError):
        raise _InputError("--input のファイルが JSON として読めません") from None
    if isinstance(data, dict) and "input" in data and ({"fake_response", "expect"} & data.keys()):
        data = data["input"]  # ケースのファイルを渡したときは、その input を使う
    return _validate_input(part, data)


def _rejected_run(reason: str, detail: str | None = None, **more: Any) -> RunOutcome:
    return RunOutcome(EXIT_REJECTED, reason, False, detail=detail, **more)


def _task_id_of(task: TaskRecord) -> str | None:
    return task.task_id if task.path.exists() else None


def _profile_of(result: GatewayResult | None) -> ProfileInfo | None:
    return getattr(result, "profile", None)


# --- part list ---


def list_parts(places: PartPlaces) -> ListOutcome:
    items: list[PartListItem] = []
    for entry in discover_parts(places):
        items.append(_list_item(entry))
    unreadable = any(item.error is not None for item in items)
    return ListOutcome(EXIT_FAILED if unreadable else EXIT_OK, tuple(items))


def _list_item(entry: PartEntry) -> PartListItem:
    if entry.part is None:
        return PartListItem(entry.name, error=entry.error)
    spec = entry.part.spec
    return PartListItem(spec.name, spec.version, spec.fragment_map, spec.model)


# --- part run ---


def run_part_command(
    name: str,
    input_path: Path | None,
    *,
    profile_id: str | None,
    confirm: bool,
    dry_run: bool,
    locations: Locations,
    environ: Mapping[str, str] | None,
    places: PartPlaces | None = None,
    key_loader=None,
    client_factory: ClientFactory | None = None,
    clock: Callable[[], float] = time.time,
) -> RunOutcome:
    """部品を1つ動かす（または dry-run で送る中身だけ出す）。"""
    places = places or PartPlaces()
    try:
        part = load_part_by_name(places, name)
    except PartError as exc:
        return _rejected_run(REASON_PART_ERROR, str(exc))
    ref = part_ref(part.spec)
    lock_matches, lock_problems = _lock_state(places)
    notices = _lock_notice(lock_problems)
    common: dict[str, Any] = {
        "part": ref,
        "lock_matches": lock_matches,
        "lock_problems": lock_problems,
        "notices": notices,
    }

    if input_path is None:
        return _rejected_run(REASON_BAD_INPUT, "--input が要ります（部品の入力の型の JSON のファイル）", **common)
    try:
        value = _read_input_file(part, input_path)
    except _InputError as exc:
        return _rejected_run(REASON_BAD_INPUT, str(exc), **common)

    try:
        if dry_run:
            return _dry_run(part, value, profile_id, locations, common)
        if not (profile_id and confirm):
            return _rejected_run(REASON_NEEDS_CONFIRM, NEEDS_CONFIRM_TEXT, **common)
        return _send_run(
            part,
            value,
            profile_id,
            locations,
            environ,
            common,
            key_loader=key_loader,
            client_factory=client_factory,
            clock=clock,
        )
    except PartError as exc:  # 部品の run が決まりを破った（口を使わない・出力の型の値を返さない）
        return _rejected_run(REASON_PART_ERROR, str(exc), **common)


def _dry_run(
    part: LoadedPart,
    value: BaseModel,
    profile_id: str | None,
    locations: Locations,
    common: dict[str, Any],
) -> RunOutcome:
    """送らずに、伏せ字を当てた後に送る中身を組み立てる。読むのはプロファイルの設定だけ（キーは読まない）。何も書かない。"""
    typed_api = True  # プロファイルが無ければ API の形式（例を足さない）で出す
    profile_info: ProfileInfo | None = None
    example_note: str | None = EXAMPLE_NOTE
    input_limits = DEFAULT_INPUT_LIMITS
    if profile_id is not None:
        try:
            profiles = load_profiles(profiles_path(locations))
        except LlmProfilesError as exc:
            return _rejected_run(reasons.PROFILES_INVALID, str(exc), dry_run=True, **common)
        if profiles is None:
            return _rejected_run(reasons.PROFILES_MISSING, dry_run=True, **common)
        profile = profiles.get(profile_id)
        if profile is None:
            return _rejected_run(reasons.PROFILE_NOT_FOUND, dry_run=True, **common)
        typed_api = traits_of(profile.api_format).typed_api
        profile_info = info_of(profile)
        example_note = None
        input_limits = input_limits_from_settings_file(locations, profile)  # 本物の送信と同じ1回の入力の上限（REQ-62）

    result = run_part(part, value, lambda request: preview_request(request, typed_api=typed_api, limits=input_limits))
    if isinstance(result, PartHalted) and result.reason == STOP_DRY_RUN and result.preview is not None:
        return RunOutcome(
            EXIT_OK,
            REASON_DRY_RUN,
            False,
            dry_run=True,
            profile=profile_info,
            preview=result.preview,
            example_note=example_note,
            **common,
        )
    if isinstance(result, PartHalted) and isinstance(result.result, NotSent):  # 長すぎる・秘密が残る
        return RunOutcome(
            EXIT_REJECTED, result.result.reason, False, dry_run=True, profile=profile_info, **common
        )
    raise PartError("dry-run で送る中身を作れませんでした")  # 部品が口を使わずに終わった（部品の誤り）


def _send_run(
    part: LoadedPart,
    value: BaseModel,
    profile_id: str,
    locations: Locations,
    environ: Mapping[str, str] | None,
    common: dict[str, Any],
    *,
    key_loader,
    client_factory: ClientFactory | None,
    clock: Callable[[], float],
) -> RunOutcome:
    try:
        settings = load_llm_usage(usage_settings_path(locations))
    except LlmUsageError as exc:
        return _rejected_run(reasons.USAGE_SETTINGS_INVALID, str(exc), **common)
    gateway = Gateway(
        profiles_file=profiles_path(locations),
        data_dir=locations.data_dir,
        settings=settings,
        clock=clock,
        environ=environ,
        key_loader=key_loader,
        client_factory=client_factory,
    )
    notices = list(common["notices"])
    start = gateway.start_notice(profile_id)
    if start is not None:
        notices.append(start)
    common = {**common, "notices": tuple(notices)}

    try:
        task = TaskRecord(locations.data_dir, new_task_id(), clock=clock)
    except TaskRecordError as exc:  # 作業の ID の形（起きないはず）
        return _rejected_run(REASON_TASK_RECORD, str(exc), **common)

    def send(request):
        return gateway.ask(request, profile_id=profile_id, permission=UserChoice(profile_id), task=task)

    try:
        result = run_part(part, value, send)
    except (TaskRecordError, OSError) as exc:  # 作業記録を書けない。送ったかは不明（成功として扱わない）
        return RunOutcome(
            EXIT_FAILED,
            REASON_TASK_RECORD,
            None,
            detail=f"作業記録を書けませんでした（{type(exc).__name__}）",
            task_id=_task_id_of(task),
            **common,
        )
    except PartError as exc:  # 部品の run が決まりを破った。送った後なら、送ったことと作業の ID を残す
        sent_calls = _sent_calls(task)
        return RunOutcome(
            EXIT_FAILED if sent_calls else EXIT_REJECTED,
            REASON_PART_ERROR,
            sent_calls > 0,
            detail=str(exc),
            task_id=_task_id_of(task),
            calls=sent_calls,
            **common,
        )
    return _run_outcome(result, task, common)


def _run_outcome(result: PartDone | PartHalted, task: TaskRecord, common: dict[str, Any]) -> RunOutcome:
    task_id = _task_id_of(task)
    if isinstance(result, PartDone):
        answered = result.answered
        output = _mask_value(result.output.model_dump(mode="json"), _masker(result.known_secrets))
        return RunOutcome(
            EXIT_OK,
            REASON_OK,
            True,
            profile=answered.profile,
            output=output,
            task_id=task_id,
            calls=answered.calls,
            input_tokens=answered.input_tokens,
            output_tokens=answered.output_tokens,
            cost_yen=answered.cost_yen,
            usage_recorded=answered.usage_recorded,
            **common,
        )
    stats: dict[str, Any] = {"task_id": task_id}
    if result.answered is not None:
        a = result.answered
        stats.update(
            calls=a.calls,
            input_tokens=a.input_tokens,
            output_tokens=a.output_tokens,
            cost_yen=a.cost_yen,
            usage_recorded=a.usage_recorded,
        )
    gateway_result = result.result
    # 送った履歴は、止まった理由とは別に作業記録から数える（型の直しの途中で止まったときも、1回目は送ってある）
    sent_calls = _sent_calls(task)
    sent = sent_calls > 0
    exit_code = EXIT_FAILED if sent else EXIT_REJECTED  # 送ったが使える答えにならなかったなら 1、送っていなければ 2
    if "calls" not in stats:
        stats["calls"] = sent_calls
    if result.reason == STOP_NOT_SENT and isinstance(gateway_result, NotSent):
        return RunOutcome(
            exit_code,
            gateway_result.reason,
            sent,
            profile=gateway_result.profile,
            detail=gateway_result.detail,
            **stats,
            **common,
        )
    if result.reason == STOP_LIMIT and isinstance(gateway_result, LimitReached):
        return RunOutcome(
            exit_code,
            reasons.LIMIT_REACHED,
            sent,
            profile=gateway_result.profile,
            limit=gateway_result,
            fields=gateway_result.first_misfit,
            **stats,
            **common,
        )
    if result.reason == STOP_FAILED and isinstance(gateway_result, Failed):
        stats["calls"] = gateway_result.calls
        return RunOutcome(
            EXIT_FAILED,
            gateway_result.reason,
            True,
            profile=gateway_result.profile,
            fields=gateway_result.fields,
            status_code=gateway_result.status_code,
            retry_after=gateway_result.retry_after,
            **stats,
            **common,
        )
    if result.reason == STOP_BAD_NUMBER:
        return RunOutcome(
            EXIT_FAILED,
            STOP_BAD_NUMBER,
            True,
            profile=result.answered.profile if result.answered else None,
            detail=_masker(result.known_secrets)(result.detail) if result.detail else None,  # 秘密語を番号として返されても残さない
            **stats,
            **common,
        )
    raise PartError(f"部品が想定外の理由で止まりました: {result.reason}")


# --- part eval ---


def eval_part_command(
    name: str,
    *,
    profile_id: str | None,
    confirm: bool,
    repeat: int,
    locations: Locations,
    environ: Mapping[str, str] | None,
    places: PartPlaces | None = None,
    key_loader=None,
    client_factory: ClientFactory | None = None,
    clock: Callable[[], float] = time.time,
) -> EvalOutcome:
    """cases/ を流して採点する。既定は偽の LLM。--profile と --confirm の両方があれば本物。"""
    places = places or PartPlaces()
    try:
        part = load_part_by_name(places, name)
    except PartError as exc:
        return EvalOutcome(EXIT_REJECTED, REASON_PART_ERROR, repeat=repeat, detail=str(exc))
    ref = part_ref(part.spec)
    lock_matches, lock_problems = _lock_state(places)
    base: dict[str, Any] = {
        "part": ref,
        "repeat": repeat,
        "lock_matches": lock_matches,
        "lock_problems": lock_problems,
        "notices": _lock_notice(lock_problems),
    }

    if not MIN_REPEAT <= repeat <= MAX_REPEAT:
        return EvalOutcome(EXIT_REJECTED, REASON_BAD_REPEAT, detail=f"--repeat は {MIN_REPEAT}〜{MAX_REPEAT} で指定してください", **base)
    if bool(profile_id) != confirm:  # 片方だけ
        return EvalOutcome(EXIT_REJECTED, REASON_NEEDS_CONFIRM, detail=NEEDS_CONFIRM_TEXT.replace("中身だけ見るなら --dry-run", "偽の LLM で流すなら、どちらも付けません"), **base)
    real = bool(profile_id and confirm)

    cases, case_errors = _load_validated_cases(part)
    if case_errors:
        return EvalOutcome(EXIT_REJECTED, REASON_BAD_CASES, detail="\n".join(case_errors), **base)

    if not real:
        with tempfile.TemporaryDirectory(prefix="commandpilot-fake-llm-") as tmp:
            root = Path(tmp)
            current_response: list[Any] = [None]
            client = FakeClient(_respond_with(current_response))
            gateway = fake_gateway(root, client, clock=clock)
            task = TaskRecord(root / "data", new_task_id(), clock=clock)
            return _eval_cases(
                part, cases, gateway, FAKE_PROFILE_ID, task, current_response, llm=LLM_FAKE, keep_task_id=False, base=base
            )

    assert profile_id is not None
    try:
        settings = load_llm_usage(usage_settings_path(locations))
    except LlmUsageError as exc:
        return EvalOutcome(EXIT_REJECTED, reasons.USAGE_SETTINGS_INVALID, detail=str(exc), **base)
    gateway = Gateway(
        profiles_file=profiles_path(locations),
        data_dir=locations.data_dir,
        settings=settings,
        clock=clock,
        environ=environ,
        key_loader=key_loader,
        client_factory=client_factory,
    )
    notices = list(base["notices"])
    start = gateway.start_notice(profile_id)
    if start is not None:
        notices.append(start)
    base = {**base, "notices": tuple(notices)}
    task = TaskRecord(locations.data_dir, new_task_id(), clock=clock)
    return _eval_cases(part, cases, gateway, profile_id, task, [None], llm="profile", keep_task_id=True, base=base)


def _load_validated_cases(part: LoadedPart) -> tuple[list[Case], list[str]]:
    """ケースを全部読み、形・入力の型・根拠の欄を確かめる。誤りが1件でもあれば、呼ぶ側は何も流さない。"""
    cases, errors = cases_mod.load_cases(part.cases_dir)
    needs_evidence_field = not cases_mod.model_has_evidence_field(part.output_model)
    for case in cases:
        try:
            _validate_input(part, case.input)
        except _InputError as exc:
            errors.append(f"{case.name}: input が部品の入力の型に合いません\n{exc}")
        if case.check_evidence and needs_evidence_field:
            errors.append(f"{case.name}: 根拠を確かめる指定がありますが、出力の型に evidence の欄がありません")
    return cases, errors


def _eval_cases(
    part: LoadedPart,
    cases: list[Case],
    gateway: Gateway,
    profile_id: str,
    task: TaskRecord,
    current_response: list[Any],
    *,
    llm: str,
    keep_task_id: bool,
    base: dict[str, Any],
) -> EvalOutcome:
    """ケースを順に流す。current_response は偽の LLM が今のケースの答えを読む入れ物（本物のときは使われない）。"""

    def send(request):
        return gateway.ask(request, profile_id=profile_id, permission=UserChoice(profile_id), task=task)

    results: list[CaseResult] = []
    profile: ProfileInfo | None = None
    limit: LimitReached | None = None
    stop_reason: str | None = None  # not_sent で止めた理由
    stop_detail: str | None = None
    stopped = False

    for case in cases:
        if stopped:
            results.append(CaseResult(case.name, NOT_RUN))
            continue
        current_response[0] = case.fake_response
        value = _validate_input(part, case.input)
        runs = 0
        passed_runs = 0
        case_reasons: tuple[str, ...] = ()
        failed = False
        for _ in range(base["repeat"]):
            try:
                result = run_part(part, value, send)
            except (TaskRecordError, OSError) as exc:  # 作業記録が書けない：送れたか不明。成功として扱わない
                stopped = True
                stop_reason = REASON_TASK_RECORD
                stop_detail = f"作業記録を書けませんでした（{type(exc).__name__}）"
                break
            except PartError as exc:  # 部品の run が決まりを破った
                stopped = True
                stop_reason = REASON_PART_ERROR
                stop_detail = str(exc)
                break
            if isinstance(result, PartDone):
                profile = result.answered.profile or profile
                runs += 1
                verdict = cases_mod.score_output(case, result.output.model_dump(mode="json"), _masker(result.known_secrets))
                if verdict.passed:
                    passed_runs += 1
                    continue
                mask_reason = _masker(result.known_secrets)  # 決め手に秘密語を書いた場合も、理由に原文を残さない
                failed, case_reasons = True, tuple(mask_reason(reason) for reason in verdict.reasons)
                break
            profile = _profile_of(result.result) or profile
            sent_then_stopped = isinstance(result.result, NotSent) and result.result.calls > 0  # 直しの送信だけ送れなかった
            if result.reason in (STOP_FAILED, STOP_BAD_NUMBER) or sent_then_stopped:  # 不合格として次のケースへ
                runs += 1
                failed = True
                case_reasons = (_masker(result.known_secrets)(_halt_reason_text(result)),)
                break
            stopped = True  # 送らなかった・上限：そこで止める
            if isinstance(result.result, LimitReached):
                limit = result.result
                if limit.during_repair:  # 直しの途中で来た：1回目は送ってある
                    runs += 1
            elif isinstance(result.result, NotSent):
                stop_reason, stop_detail = result.result.reason, result.result.detail
            break
        if stopped:
            results.append(CaseResult(case.name, NOT_RUN, runs, passed_runs))
        elif failed:
            results.append(CaseResult(case.name, FAILED, runs, passed_runs, case_reasons))
        else:
            results.append(CaseResult(case.name, PASSED, runs, passed_runs))

    totals = gateway.task_totals(task)
    task_id = _task_id_of(task) if keep_task_id else None
    outcome = dict(
        llm=llm,
        profile=profile,
        cases=tuple(results),
        task_id=task_id,
        calls=totals.calls,
        input_tokens=totals.input_tokens if keep_task_id and totals.unknown_usage_calls < totals.calls else None,
        output_tokens=totals.output_tokens if keep_task_id and totals.unknown_usage_calls < totals.calls else None,
        cost_yen=totals.cost_yen if keep_task_id and totals.unknown_usage_calls < totals.calls else None,
        limit=limit,
        **base,
    )
    if stop_reason is not None:  # 送らなかった：2。作業記録の誤りは、送れたか不明なので 1。部品の誤りは、送った後なら 1
        sent_any = _sent_calls(task) > 0
        code = EXIT_FAILED if stop_reason == REASON_TASK_RECORD or (stop_reason == REASON_PART_ERROR and sent_any) else EXIT_REJECTED
        return EvalOutcome(code, stop_reason, detail=stop_detail, **outcome)
    not_run = sum(1 for r in results if r.status == NOT_RUN)
    failed_count = sum(1 for r in results if r.status == FAILED)
    if not_run:
        return EvalOutcome(EXIT_INCOMPLETE, REASON_INCOMPLETE, **outcome)
    if failed_count:
        return EvalOutcome(EXIT_FAILED, REASON_FAILED_CASES, **outcome)
    return EvalOutcome(EXIT_OK, REASON_OK, **outcome)


def _respond_with(current: list[Any]) -> Callable[[str], str]:
    """今のケースの fake_response を返す（文字はそのまま、それ以外は JSON の文字）。"""

    def respond(_prompt: str) -> str:
        value = current[0]
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)

    return respond


def _halt_reason_text(result: PartHalted) -> str:
    if result.reason == STOP_BAD_NUMBER:
        return f"番号が一覧に無い: {result.detail}" if result.detail else "番号が一覧に無い"
    failed = result.result
    if isinstance(failed, NotSent):  # 1回目は送ってあり、型の直しの送信だけ送れなかった
        return f"失敗: {failed.reason}（型の直しを送れませんでした）"
    if isinstance(failed, Failed):
        text = f"失敗: {failed.reason}"
        if failed.fields:
            text += "（" + "、".join(f"{f.location}: {f.reason}" for f in failed.fields[:5]) + "）"
        return text
    return f"失敗: {result.reason}"


__all__ = [
    "CaseResult",
    "EvalOutcome",
    "ListOutcome",
    "PartListItem",
    "PartRef",
    "RunOutcome",
    "eval_part_command",
    "list_parts",
    "run_part_command",
]
