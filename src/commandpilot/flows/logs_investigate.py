"""ログだけの調査（REQ-09。``commandpilot-cli logs investigate`` の中身。ADR-0026）。

流れ：ログを読む（tools/logs）→ 依頼の整理（intake）→ 区切りごとに出力の読み取り（read_output）、事実を調査メモに足す →
報告の作成（report）。次の一手は使わない。**機器には何も送らず、接続もしない**（このファイルは端末も送信ゲートも import しない）。
LLM へ送るのは関所（llm/gateway）を通したものだけで、許可は「利用者が明示して選んだプロファイル」（ADR-0017 決定3）。

受け付け（LLM に何も送らずに終了コード 2）
    --device を付けた（機器一覧がまだ無い）／--ask が空／送るのに --profile と --confirm の両方が無い（--dry-run は可）／
    ログが読めない・区切りが1つも無い・文字コードの名前の誤り／プロファイルが無い・読めない／llm-usage.toml が読めない／
    依頼の整理の中身が長すぎる・秘密が残る（dry-run も同じ）

読む区切りの数の上限は 25（``MAX_READ_SEGMENTS``。決定者の回答）。超えたらつないだ順の末尾から 25 個を読み（エラーの出やすい末尾側を優先）、
読まなかった区切りは「わからなかったこと」に、ファイルごとの行の範囲で書く。

ログの読み込み（REQ-29）は流し読み（tools/logs/stream.py）：大きさで断らず、ファイルを頭から読んで、区切りの上限（25 個）に入る分だけを手元に持つ。
メモリはファイルの大きさで増えない。1つの区切りが 100 万文字（``MAX_SEGMENT_CHARS``）を超えるときは、手元に持たず、LLM にも送らない。
「わからなかったこと」にファイル名・行の範囲・「大きすぎて読まなかった」理由を書き、終了コードは 4。区切りがすべて大きすぎるときは、何も送らずに 2。
ほかの入口から機器ごとに呼べるように、``run_investigate`` は、止める合図（``should_stop``。
真になったら、今の LLM の呼び出しが終わったところで止めて 130・理由 interrupted）と、進み具合の知らせ（``progress``）を受け取る。
依頼（``InvestigateRequest``）には、作業の情報（``context_text``・``context_name``）と呼び出し元の記録（``origin``）を足せる。

終了コード（重なったら 130 → 2 → 1 → 3 → 4 → 0 の順）
    130 Ctrl+C（作業記録に「作業を終えた（中断）」を書いてから、KeyboardInterrupt を呼ぶ側へ戻す）
    2   受け付けなかった（上の一覧）
    1   報告を出さずに終えた：依頼の整理が使える答えにならなかった／途中で接続できない（接続・API のエラー・キーが無い・
        使用量のファイルが壊れた・精算が済んでいない など）／読めた区切りが 0／作業記録を書けない
    3   人の判断が要る（報告は出す）：関所の上限で止めた／報告の作成が接続以外の理由で失敗し、コードが調査メモから報告を作った
    4   一部が未実施のまま終わった（LLM が報告を作れた）：読む区切りの上限で読まなかった区切りがある／区切り1つの読み取りに失敗して
        飛ばした／事実1件が長すぎて調査メモに入らなかった
    0   区切りを全部読み、LLM が報告を作った

上限に来たとき（ADR-0019 決定3）
    人がいなければ聞かずに「やめて報告する」。報告は LLM を使わず、コードが調査メモから決まった形で作る（LLM の関所が断るので作れない）。
    人がいるとき、1分・1時間・1日の上限なら「続ける（枠が空くまで待つ）／やめて報告する」を聞く。「続ける」なら、1分は5秒ごと・
    1時間と1日は30秒ごとに関所へ呼び直し、枠が空いたらそのまま続ける。呼び直しは送信ではない（関所は上限で断るとき何も送らず記録も書かない）。
    待つ間は「最長であと N 秒」を1秒ごとに知らせる（関所は次に空く時刻を教えないので、上限の窓の長さを最長として数える）。
    1作業ごと・月額の上限と、型の直しの途中の上限（1回目は送ってあり、呼び直すと二重に送るため）は、待っても続けられない。

作業記録（ADR-0022 決定1。書く文は伏せ字を通した後のもの。ログの生の中身は書かない）
    request_received → (part_called → part_answered は関所が書く) → memo_added → … → report_issued → task_finished。
    人に聞いたときだけ human_asked・human_answered が入る。

AI の質問（REQ-73。ADR-0038。flows/ai_questions.py）：依頼の整理が、目的と完了の条件を作る代わりに利用者へ選択肢つきで聞けて（調べる前の1か所。次の一手は無い）、
答えを受けて依頼の整理をやり直す（3回まで）。答えは「利用者の答え」の区切りで報告の作成にも渡る。答えを得られなかったとき（人がいない・読めない答え）は、
ログは読まず、コードが報告を作って終了コード3（理由 ai_question）で終え、問いの中身を結果に入れる。作業記録には human_asked・human_answered（種類 ai_question）・
ai_question_skipped を書く。
"""

from __future__ import annotations

import bisect
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from commandpilot.flows import progress as pg
from commandpilot.flows.ai_questions import STOPPED_NO_ANSWER_TEXT, UNANSWERED_BEFORE, AiQuestioner, Unanswered
from commandpilot.flows.human import ASK_BEFORE, AskedQuestion, HumanPort, LimitQuestion, NoHuman
from commandpilot.llm.gateway import (
    Failed,
    Gateway,
    GatewayResult,
    LimitReached,
    NotSent,
    Preview,
    ProfileInfo,
    UserChoice,
    preview_request,
    reasons,
    task_totals,
)
from commandpilot.llm.gateway.connect import ClientFactory, info_of, traits_of
from commandpilot.parts.loader import LoadedPart, load_part_by_name, run_part
from commandpilot.parts.memo import (
    FactSource,
    InvestigationMemo,
    MemoError,
    MemoLimitExceeded,
    add_fact,
)
from commandpilot.parts.runtime import (
    STOP_BAD_NUMBER,
    STOP_DRY_RUN,
    STOP_LIMIT,
    PartHalted,
)
from commandpilot.parts.spec import PartError, PartPlaces
from commandpilot.safety.masking import mask_text
from commandpilot.settings.llm_limits import DEFAULT_INPUT_LIMITS, input_limits_from_settings_file
from commandpilot.settings.llm_profiles import LlmProfilesError, load_profiles, profiles_path
from commandpilot.settings.llm_usage import LlmUsageError, load_llm_usage, usage_settings_path
from commandpilot.settings.paths import Locations
from commandpilot.tasks.record import TaskRecord, TaskRecordError, new_task_id
from commandpilot.tools.logs import (
    MAX_SEGMENT_CHARS,
    LogReadError,
    ScanStopped,
    Segment,
    SkippedRange,
    scan_logs,
)
from commandpilot.tools.logs.stream import ScannedLogs
from commandpilot.flows.log_secrets import JudgeError, load_judge

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_REJECTED = 2
EXIT_NEEDS_HUMAN = 3
EXIT_INCOMPLETE = 4
EXIT_INTERRUPTED = 130

MAX_READ_SEGMENTS = 25  # 出力の読み取りを呼ぶ区切りの数の上限（決定者の回答。関所の1作業30回に、依頼の整理・報告・型の直しの余裕を残す）

PART_INTAKE = "intake"
PART_READ_OUTPUT = "read_output"
PART_REPORT = "report"

# 結果の理由（reasons の名前に加えて、この流れが決めるもの）
REASON_OK = "ok"
REASON_INCOMPLETE = "incomplete"  # 一部が未実施（4）
REASON_LIMIT = reasons.LIMIT_REACHED  # 上限で止めた（3）
REASON_REPORT_FAILED = "report_failed"  # 報告の作成に失敗し、コードが報告を作った（3）
REASON_DEVICE_UNSUPPORTED = "device_not_supported"
REASON_BAD_ASK = "bad_ask"
REASON_NEEDS_CONFIRM = "needs_profile_and_confirm"
REASON_LOG_ERROR = "log_error"
REASON_NO_SEGMENTS = "no_segments"
REASON_PART_ERROR = "part_error"
REASON_TASK_RECORD = "task_record_error"
REASON_INTAKE_FAILED = "intake_failed"  # 依頼の整理が使える答えにならなかった
REASON_NO_SEGMENT_READ = "no_segment_read"  # 読めた区切りが 0
REASON_RULES = "rules_error"  # コマンドの分類の一覧（組み込み）が読めない（REQ-92。送信ゲートと同じく受け付けない）
USER_RULES_DIR_NAME = "user-rules"
REASON_SEGMENTS_TOO_LARGE = "segments_too_large"  # 区切りがすべて大きすぎて読めない
REASON_INTERRUPTED = "interrupted"  # 止める合図で止めた（130）
REASON_AI_QUESTION = "ai_question"  # AI が聞いたが、答えを得られなかった（人がいない・読めない答え。REQ-73）。人の判断が要る（3）

# 作業記録の止まった理由（task_finished の stop_reason）
STOP_OK = "completed"
STOP_INCOMPLETE = "incomplete"
STOP_LIMIT_REACHED = "limit"
STOP_REPORT_FAILED = "report_failed"
STOP_FAILED_RUN = "failed"
STOP_AI_QUESTION = "ai_question"
STOP_INTERRUPTED = "interrupted"

SAMPLE_MARK = "見本：実際は前の答えが入る"
SAMPLE_CONDITION = "（実際は依頼の整理の答えが入る）"
EXAMPLE_NOTE = "CLI の LLM と custom-http-json ではこの後に例が1つ足されます"
NEEDS_CONFIRM_TEXT = "送るには --profile と --confirm の両方が要ります。中身だけ見るなら --dry-run"
DEVICE_TEXT = "--device は使えません（このコマンドはログだけを調べ、機器には接続しません）。--device を外し、--profile と --confirm を付けてください"
NEXT_STEP_RETRY = "続きを調べ直す"

# 待てる上限と、(上限の窓の長さ（秒）、関所へ呼び直す間隔（秒）)
_WAIT_WINDOWS: dict[str, tuple[int, int]] = {
    reasons.LIMIT_PER_MINUTE: (60, 5),
    reasons.LIMIT_PER_HOUR: (3600, 30),
    reasons.LIMIT_PER_DAY: (86400, 30),
}
_LIMIT_LABELS = {
    reasons.LIMIT_PER_MINUTE: "1分あたりの呼び出し回数",
    reasons.LIMIT_PER_HOUR: "1時間あたりの呼び出し回数",
    reasons.LIMIT_PER_DAY: "1日あたりの呼び出し回数",
    reasons.LIMIT_PER_TASK: "1作業あたりの呼び出し回数",
    reasons.LIMIT_MONTHLY_YEN: "月の上限額（円）",
    reasons.LIMIT_MONTHLY_TOKENS: "月のトークンの上限（入力＋出力）",
    reasons.LIMIT_MONTHLY_CALLS: "月の呼び出しの回数の上限",
}
_SKIP_REASON_TEXT = {
    reasons.SCHEMA_MISMATCH: "LLM の答えが決められた形に合わなかった",
    reasons.BAD_RESPONSE: "LLM の答えの形が違った",
    reasons.TRUNCATED: "LLM の答えが長さの上限で切れた",
    reasons.TOO_LONG: "長すぎて送れなかった",
    reasons.SECRET_REMAINS: "伏せ字の後にも秘密が残るので送れなかった",
    STOP_BAD_NUMBER: "LLM の答えの番号が一覧に無かった",
}
_SKIPPABLE_NOT_SENT = frozenset({reasons.TOO_LONG, reasons.SECRET_REMAINS})
_SKIPPABLE_FAILED = frozenset({reasons.SCHEMA_MISMATCH, reasons.BAD_RESPONSE, reasons.TRUNCATED})


# --- 結果の型 ---


@dataclass(frozen=True)
class InvestigateRequest:
    """調べる依頼。device は今は使えない（付いていれば 2 で断る）。

    context_text・context_name は、呼ぶ側が渡す「作業の情報」。信用しないデータで、
    依頼の整理の「利用者の文」のデータの区切りの中に入れる（伏せ字は関所が当てる）。作業記録には名前と文字数だけを書く。
    origin は呼び出し元の記録用の欄（入口・呼んだソフトなど）で、最初の記録（request_received）にそのまま足す。
    """

    logs: tuple[Path, ...]
    ask: str
    device: str | None = None
    profile_id: str | None = None
    confirm: bool = False
    encoding: str | None = None
    dry_run: bool = False
    context_text: str | None = None
    context_name: str | None = None
    origin: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class EvidenceItem:
    """根拠：ログのファイル名と行の範囲、事実の文。path は渡されたパス（同じ名前のファイルを見分ける）。"""

    fact_id: str
    file: str
    line_start: int
    line_end: int
    statement: str
    path: str = ""


@dataclass(frozen=True)
class CriterionResult:
    id: str
    text: str
    satisfied: bool


@dataclass(frozen=True)
class Report:
    """調査の報告。made_by は llm か code（上限・失敗のときはコードが調査メモから作る）。"""

    conclusion: str
    evidence: tuple[EvidenceItem, ...]
    criteria_results: tuple[CriterionResult, ...]
    unknowns: tuple[str, ...]
    next_steps: tuple[str, ...]
    task_id: str
    made_by: str
    stopped_by_limit: bool = False
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class SegmentRange:
    """区切りの範囲（ファイルの呼び名と行の範囲、まとめた区切りの数）。"""

    file: str
    line_start: int
    line_end: int
    count: int = 1


@dataclass(frozen=True)
class PreviewItem:
    """dry-run で出す、部品1つ分の送る中身（伏せ字を当てた後）。sample が真なら見本（前の答えが入る前の形）。"""

    part: str
    title: str
    prompt: str
    reply_schema: dict[str, Any] | None
    example_included: bool
    truncated_data: tuple[tuple[str, int], ...]
    sample: bool
    segment: SegmentRange | None = None
    note: str | None = None  # 長すぎて見本を作れなかったとき、その旨


@dataclass(frozen=True)
class DryRunInfo:
    items: tuple[PreviewItem, ...]
    unread: tuple[SegmentRange, ...]
    example_note: str | None = None
    excluded: tuple[SegmentRange, ...] = ()  # 秘密ファイルを読むコマンドの区切り（送らない）
    oversized: tuple[SegmentRange, ...] = ()  # 大きすぎて持たない区切り（送らない）


@dataclass(frozen=True)
class InvestigateOutcome:
    exit_code: int
    reason: str
    report: Report | None = None
    detail: str | None = None  # 標準エラーの知らせ用。場所・理由だけで、ログや応答の中身は入れない
    dry_run: DryRunInfo | None = None
    task_id: str | None = None
    profile: ProfileInfo | None = None
    warnings: tuple[str, ...] = ()
    notices: tuple[str, ...] = ()
    calls: int = 0
    waited_seconds: int = 0
    limit: LimitReached | None = None
    ai_questions: tuple[AskedQuestion, ...] = ()  # REQ-73：答えを待っていた AI の問い（伏せ字の後。答えを得られずに止まったときだけ。人が読むための情報）

    @property
    def ok(self) -> bool:
        return self.exit_code == EXIT_OK


# --- 共通の補助 ---


def _mask(text: str) -> str:
    return mask_text(text, ()).text


def _mask_value(value: Any) -> Any:
    """作業記録に書く値の中の文字（値だけ。欄の名前は変えない）に伏せ字を当てる。"""
    if isinstance(value, str):
        return _mask(value)
    if isinstance(value, dict):
        return {key: _mask_value(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_mask_value(item) for item in value]
    return value


def _skipped_ranges(skipped: Sequence[SkippedRange], labels: Mapping[int, str]) -> tuple[SegmentRange, ...]:
    """流し読みの「持たなかった区切り」の範囲を、ファイルの呼び名つきの範囲にする。"""
    return tuple(SegmentRange(labels[item.file_index], item.first_line, item.last_line, item.count) for item in skipped)


def range_text(item: SegmentRange) -> str:
    lines = f"{item.line_start}行目" if item.line_start == item.line_end else f"{item.line_start}〜{item.line_end}行目"
    return f"{item.file} {lines}"


def _group_ranges(segments: Sequence[Segment], labels: Mapping[int, str]) -> tuple[SegmentRange, ...]:
    """区切りを、ファイルごとに行の範囲へまとめる（つないだ順）。"""
    order: list[int] = []
    spans: dict[int, list[int]] = {}
    for segment in segments:
        if segment.file_index not in spans:
            order.append(segment.file_index)
            spans[segment.file_index] = [segment.first_line, segment.last_line, 0]
        span = spans[segment.file_index]
        span[0] = min(span[0], segment.first_line)
        span[1] = max(span[1], segment.last_line)
        span[2] += 1
    return tuple(SegmentRange(labels[index], spans[index][0], spans[index][1], spans[index][2]) for index in order)


def _ranges_text(ranges: Sequence[SegmentRange]) -> str:
    return "、".join(range_text(item) for item in ranges)


def _question(purpose: str, condition_texts: Sequence[str]) -> str:
    """出力の読み取りの「知りたいこと」：依頼の整理の答えの目的と完了の条件。

    値（目的・条件の1件ずつ）には、「目的：」「- 」を付ける前に伏せ字を当てる。付けた後では、行頭から探す伏せ字の規則が当たらず、
    LLM の答えに入った秘密が、次の読み取りへの送信文に残る。
    """
    lines = [f"目的：{_mask(purpose)}", "完了の条件："]
    lines.extend(f"- {_mask(text)}" for text in condition_texts)
    return "\n".join(lines)


def locate_quote(segment: Segment, quote: str) -> tuple[int, int, bool]:
    """引用の文が区切りのどの行にあるかを探す。(開始行, 終了行, 見つかったか)。

    空白の違い（連なり・改行）は無視する。コマンドの区切りでは、まずプロンプトの行より後ろ（出力）から探し、無ければプロンプトの行も含めて探す
    （出力の一部が、コマンドの文字と同じでも、出力の行を根拠にするため）。どちらにも無ければ区切り全体の行の範囲を返す
    （どちらでもログに実在する行番号）。
    """
    whole = (segment.first_line, segment.last_line, False)
    target = " ".join(quote.split())
    if not target:
        return whole
    candidates = [segment.lines[1:], segment.lines] if len(segment.lines) > 1 and segment.prompt is not None else [segment.lines]
    for lines in candidates:
        found = _find_in_lines(lines, target)
        if found is not None:
            return found[0], found[1], True
    return whole


def _find_in_lines(lines: Sequence[Any], target: str) -> tuple[int, int] | None:
    """行（空でない行を空白1つでつないだ文）の中から、文を探して行の範囲を返す。"""
    text = ""
    starts: list[int] = []
    line_numbers: list[int] = []
    for line in lines:
        normal = " ".join(line.text.split())
        if not normal:
            continue
        if text:
            text += " "
        starts.append(len(text))
        line_numbers.append(line.line_no)
        text += normal
    found = text.find(target)
    if found < 0:
        return None
    first = line_numbers[bisect.bisect_right(starts, found) - 1]
    last = line_numbers[bisect.bisect_right(starts, found + len(target) - 1) - 1]
    return first, last


def _input(plan: _Plan, part_name: str, **values: Any):
    """部品の入力の型の値を作る。型は読み込んだ部品のもの（part.py を二重に import しない）。"""
    return plan.parts[part_name].input_model(**values)


def _rejected(reason: str, detail: str | None = None, **more: Any) -> InvestigateOutcome:
    return InvestigateOutcome(EXIT_REJECTED, reason, detail=detail, **more)


def _halt_kind(halted: PartHalted) -> str:
    """止まった部品の扱い。limit＝上限／unusable＝答えが使えない（その区切りだけ飛ばせる）／fatal＝続けられない。"""
    if halted.reason == STOP_LIMIT:
        return "limit"
    if halted.reason == STOP_BAD_NUMBER:
        return "unusable"
    result = halted.result
    if isinstance(result, NotSent):
        return "unusable" if result.reason in _SKIPPABLE_NOT_SENT else "fatal"
    if isinstance(result, Failed):
        return "unusable" if result.reason in _SKIPPABLE_FAILED else "fatal"
    return "fatal"


def _halt_reason(halted: PartHalted) -> str:
    result = halted.result
    if isinstance(result, NotSent | Failed):
        return result.reason
    return halted.reason


# --- 入口 ---


def run_investigate(
    request: InvestigateRequest,
    *,
    locations: Locations,
    environ: Mapping[str, str] | None = None,
    human: HumanPort | None = None,
    places: PartPlaces | None = None,
    key_loader=None,
    client_factory: ClientFactory | None = None,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
    gateway: Gateway | None = None,
    should_stop: Callable[[], bool] | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> InvestigateOutcome:
    """ログだけを調べる。gateway は差し替え用（テストが偽の関所を渡す。渡したときはプロファイルと上限の設定を確かめない）。

    should_stop は止める合図（真になったら、今の LLM の呼び出しが終わったところで止めて 130。ログの流し読みの途中でも止める）。
    progress(読んだ数, 読む数) は、区切りを1つ読み終える（または飛ばす）たびに呼ぶ。
    """
    places = places or PartPlaces()
    port: HumanPort = human if human is not None else NoHuman()

    if request.device is not None:
        return _rejected(REASON_DEVICE_UNSUPPORTED, DEVICE_TEXT)
    if not request.ask.strip():
        return _rejected(REASON_BAD_ASK, "--ask に依頼の文を書いてください")
    if not request.dry_run and not (request.profile_id and request.confirm):
        return _rejected(REASON_NEEDS_CONFIRM, NEEDS_CONFIRM_TEXT)

    try:
        logs = scan_logs(request.logs, encoding=request.encoding, keep=MAX_READ_SEGMENTS, should_stop=should_stop)
    except ScanStopped:
        return InvestigateOutcome(EXIT_INTERRUPTED, REASON_INTERRUPTED)
    except LogReadError as exc:
        return _rejected(REASON_LOG_ERROR, str(exc))
    if logs.total_segments == 0:
        return _rejected(REASON_NO_SEGMENTS, "ログに読める行がありません", warnings=logs.warnings)
    if not logs.segments:  # 区切りはあるが、全部が大きすぎる
        return _rejected(
            REASON_SEGMENTS_TOO_LARGE,
            f"区切りがすべて大きすぎて読めません（{_ranges_text(_skipped_ranges(logs.oversized, logs.labels))}）",
            warnings=logs.warnings,
        )
    labels = logs.labels
    selected = logs.segments
    unread = _skipped_ranges(logs.unread, labels)
    oversized = _skipped_ranges(logs.oversized, labels)

    try:
        parts = {
            name: load_part_by_name(places, name) for name in (PART_INTAKE, PART_READ_OUTPUT, PART_REPORT)
        }
    except PartError as exc:
        return _rejected(REASON_PART_ERROR, str(exc), warnings=logs.warnings)

    # 秘密ファイルを読むコマンドの出力は、LLM に渡さない（ADR-0017 決定6。REQ-92）。承認は増やさず、調査も止めない。
    # 送信ゲートと同じ分類で、持っている機種の一覧を全部当てる（ログの機種は分からない）。利用者の足したルールも当てる。
    try:
        judge = load_judge(locations.settings_dir / USER_RULES_DIR_NAME)
    except JudgeError as exc:
        return _rejected(REASON_RULES, f"コマンドの分類の一覧を読めません：{exc}。何も送っていません", warnings=logs.warnings)
    if judge.warnings:  # 利用者のルールの誤り：そのファイルだけを使わず、組み込みの一覧は効かせたまま続ける（送信ゲートと同じ）
        logs = replace(logs, warnings=(*logs.warnings, *(f"利用者のルールを使っていません：{text}" for text in judge.warnings)))
    withheld = [s.command is not None and judge.withholds(s.command) for s in selected]
    sendable = tuple(s for s, held in zip(selected, withheld, strict=True) if not held)
    excluded = tuple(s for s, held in zip(selected, withheld, strict=True) if held)
    plan = _Plan(request, logs, labels, selected, unread, oversized, parts, sendable, excluded)
    try:
        if request.dry_run:
            return _dry_run(plan, locations)
        return _send_run(
            plan,
            locations,
            environ,
            port,
            key_loader=key_loader,
            client_factory=client_factory,
            clock=clock,
            sleep=sleep,
            gateway=gateway,
            should_stop=should_stop,
            progress=progress,
        )
    except PartError as exc:  # 部品が決まりを破った（口を使わない・出力の型の値を返さない）
        return InvestigateOutcome(EXIT_FAILED, REASON_PART_ERROR, detail=str(exc), warnings=logs.warnings)


@dataclass(frozen=True)
class _Plan:
    request: InvestigateRequest
    logs: ScannedLogs
    labels: dict[int, str]
    selected: Sequence[Segment]
    unread: Sequence[SegmentRange]  # 読む区切りの上限に入らず、読まない区切り（ファイルごとの範囲）
    oversized: Sequence[SegmentRange]  # 大きすぎて持たない区切り（ファイルごとの範囲。送らない）
    parts: dict[str, LoadedPart]
    sendable: Sequence[Segment]  # selected のうち、LLM に渡してよい区切り
    excluded: Sequence[Segment]  # selected のうち、秘密ファイルを読むコマンドの区切り（LLM に渡さない）

    @property
    def target_names(self) -> list[str]:
        return [self.labels[f.file_index] for f in self.logs.files]

    @property
    def paths(self) -> dict[str, str]:
        """ファイルの呼び名 → 渡されたパス（根拠に付ける）。"""
        return {f.label: str(f.path) for f in self.logs.files}

    @property
    def user_text(self) -> str:
        """依頼の整理の「利用者の文」。作業の情報があれば、決まった文の後ろに、データとして足す。"""
        request = self.request
        if request.context_text is None:
            return request.ask
        name = request.context_name or "context"
        return f"{request.ask}\n\n作業の情報（{name}）：\n{request.context_text}"

    @property
    def unread_total(self) -> int:
        return sum(item.count for item in self.unread)

    @property
    def oversized_total(self) -> int:
        return sum(item.count for item in self.oversized)


# --- dry-run ---


def _dry_run(plan: _Plan, locations: Locations) -> InvestigateOutcome:
    """送らずに、伏せ字を当てた後に送る中身を部品ごとに組み立てる。読むのはプロファイルの設定だけ（キーは読まない）。何も書かない。"""
    request = plan.request
    typed_api = True  # プロファイルが無ければ API の形式（例を足さない）で出す
    profile_info: ProfileInfo | None = None
    example_note: str | None = EXAMPLE_NOTE
    input_limits = DEFAULT_INPUT_LIMITS
    common: dict[str, Any] = {"warnings": plan.logs.warnings}
    if request.profile_id is not None:
        try:
            profiles = load_profiles(profiles_path(locations))
        except LlmProfilesError as exc:
            return _rejected(reasons.PROFILES_INVALID, str(exc), **common)
        if profiles is None:
            return _rejected(reasons.PROFILES_MISSING, **common)
        profile = profiles.get(request.profile_id)
        if profile is None:
            return _rejected(reasons.PROFILE_NOT_FOUND, **common)
        typed_api = traits_of(profile.api_format).typed_api
        profile_info = info_of(profile)
        example_note = None
        input_limits = input_limits_from_settings_file(locations, profile)  # 本物の送信と同じ1回の入力の上限（REQ-62）

    def preview(llm_request) -> Preview | NotSent:
        return preview_request(llm_request, typed_api=typed_api, limits=input_limits)

    def build(part_name: str, title: str, value, *, sample: bool, segment: SegmentRange | None) -> PreviewItem | NotSent:
        result = run_part(plan.parts[part_name], value, preview)
        if isinstance(result, PartHalted) and result.reason == STOP_DRY_RUN and result.preview is not None:
            shown = result.preview
            return PreviewItem(
                part_name,
                title,
                shown.prompt,
                shown.reply_schema,
                shown.example_included,
                tuple((item.source, item.omitted_lines) for item in shown.truncated_data),
                sample,
                segment,
            )
        if isinstance(result, PartHalted) and isinstance(result.result, NotSent):  # 長すぎる・秘密が残る
            return result.result
        raise PartError("dry-run で送る中身を作れませんでした")  # 部品が口を使わずに終わった（部品の誤り）

    items: list[PreviewItem] = []
    intake = build(
        PART_INTAKE,
        "依頼の整理",
        _input(plan, PART_INTAKE, user_text=plan.user_text, target_kind="log", targets=plan.target_names),
        sample=False,
        segment=None,
    )
    if isinstance(intake, NotSent):  # 依頼の文が長すぎる・秘密が残る。送れない依頼なので 2
        return _rejected(intake.reason, **common)
    items.append(intake)

    for segment in plan.sendable:
        where = SegmentRange(plan.labels[segment.file_index], segment.first_line, segment.last_line)
        value = _input(plan, PART_READ_OUTPUT, question=request.ask, command=segment.heading, output=segment.output)
        shown = build(PART_READ_OUTPUT, "出力の読み取り", value, sample=True, segment=where)
        if isinstance(shown, NotSent):  # 長すぎる区切りは、見本の代わりにその旨を出す（終了コードは 0 のまま）
            items.append(
                PreviewItem(PART_READ_OUTPUT, "出力の読み取り", "", None, False, (), True, where, note=f"送れません（{shown.reason}）")
            )
        else:
            items.append(shown)

    report_value = _input(
        plan,
        PART_REPORT,
        purpose=request.ask,
        conditions=[{"id": "C1", "text": SAMPLE_CONDITION}],
        memo=InvestigationMemo(),
    )
    shown = build(PART_REPORT, "報告の作成", report_value, sample=True, segment=None)
    if isinstance(shown, NotSent):
        items.append(PreviewItem(PART_REPORT, "報告の作成", "", None, False, (), True, None, note=f"送れません（{shown.reason}）"))
    else:
        items.append(shown)

    info = DryRunInfo(
        tuple(items),
        tuple(plan.unread),
        example_note,
        excluded=tuple(
            SegmentRange(plan.labels[s.file_index], s.first_line, s.last_line) for s in plan.excluded
        ),
        oversized=tuple(plan.oversized),
    )
    return InvestigateOutcome(EXIT_OK, "dry_run", dry_run=info, profile=profile_info, **common)


# --- 送るとき ---


def _send_run(
    plan: _Plan,
    locations: Locations,
    environ: Mapping[str, str] | None,
    human: HumanPort,
    *,
    key_loader,
    client_factory: ClientFactory | None,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
    gateway: Gateway | None,
    should_stop: Callable[[], bool] | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> InvestigateOutcome:
    request = plan.request
    assert request.profile_id is not None
    common: dict[str, Any] = {"warnings": plan.logs.warnings}
    notices: list[str] = []
    if gateway is None:
        # 送り始める前に確かめる（誤りは 2。LLM には何も送らない）
        try:
            profiles = load_profiles(profiles_path(locations))
        except LlmProfilesError as exc:
            return _rejected(reasons.PROFILES_INVALID, str(exc), **common)
        if profiles is None:
            return _rejected(reasons.PROFILES_MISSING, **common)
        if profiles.get(request.profile_id) is None:
            return _rejected(reasons.PROFILE_NOT_FOUND, **common)
        try:
            settings = load_llm_usage(usage_settings_path(locations))
        except LlmUsageError as exc:
            return _rejected(reasons.USAGE_SETTINGS_INVALID, str(exc), **common)
        gateway = Gateway(
            profiles_file=profiles_path(locations),
            data_dir=locations.data_dir,
            settings=settings,
            clock=clock,
            environ=environ,
            key_loader=key_loader,
            client_factory=client_factory,
        )
        start = gateway.start_notice(request.profile_id)
        if start is not None:
            notices.append(start)
    task = TaskRecord(locations.data_dir, new_task_id(), clock=clock)
    run = _Run(plan, gateway, task, human, clock, sleep, notices, should_stop=should_stop, progress=progress)
    return run.execute()


class _StopRequested(Exception):
    """止める合図が来た。次の LLM の呼び出しの前に出して、流れを抜ける（呼び出し中の LLM はそのまま終わるのを待つ）。"""


@dataclass
class _Run:
    """送る流れの1回分。調査メモ・読めなかった印・上限の状態など、途中の状態を持つ。"""

    plan: _Plan
    gateway: Gateway
    task: TaskRecord
    human: HumanPort
    clock: Callable[[], float]
    sleep: Callable[[float], None]
    notices: list[str]
    memo: InvestigationMemo = field(default_factory=InvestigationMemo)
    unknowns: list[str] = field(default_factory=list)
    incomplete: bool = False
    limit: LimitReached | None = None
    waited: float = 0.0
    read_ok: int = 0
    profile: ProfileInfo | None = None
    conditions: list[tuple[str, str]] = field(default_factory=list)  # (ID, 文)
    should_stop: Callable[[], bool] | None = None
    progress: Callable[[int, int], None] | None = None
    asker: AiQuestioner | None = None  # AI の質問の帳面と手順（REQ-73。作業1つに1つ。最初に使うときに作る）

    def _asker(self) -> AiQuestioner:
        if self.asker is None:
            self.asker = AiQuestioner(
                human=self.human, mask=_mask, record=self._record, notify=_ignore_progress, check_stop=self._check_stop
            )
        return self.asker

    def _check_stop(self) -> None:
        if self._stop_requested():
            raise _StopRequested

    def _stop_requested(self) -> bool:
        if self.should_stop is None:
            return False
        try:
            return bool(self.should_stop())
        except Exception:  # noqa: BLE001 - 確かめられないときは、止める側（中止の合図を見落として、呼び続けない）
            return True

    # --- 全体 ---

    def execute(self) -> InvestigateOutcome:
        try:
            return self._flow()
        except _StopRequested:
            self._finish_quietly(EXIT_INTERRUPTED, STOP_INTERRUPTED)
            return self._outcome(EXIT_INTERRUPTED, REASON_INTERRUPTED)
        except KeyboardInterrupt:
            self._finish_quietly(EXIT_INTERRUPTED, STOP_INTERRUPTED)
            raise
        except (TaskRecordError, OSError) as exc:  # 作業記録が書けない。送れたか不明なので、成功として扱わない
            self._finish_quietly(EXIT_FAILED, STOP_FAILED_RUN)
            return self._outcome(
                EXIT_FAILED, REASON_TASK_RECORD, detail=f"作業記録を書けませんでした（{type(exc).__name__}）"
            )

    def _flow(self) -> InvestigateOutcome:
        plan = self.plan
        request = plan.request
        segments = {"total": plan.logs.total_segments, "read": len(plan.selected), "unread": plan.unread_total}
        if plan.oversized:
            segments["oversized"] = plan.oversized_total
        extra: dict[str, Any] = dict(request.origin or {})
        if request.context_text is not None:  # 作業の情報の中身は書かない（名前と文字数だけ）
            extra["context"] = {"name": request.context_name, "chars": len(request.context_text)}
        self._record(
            "request_received",
            ask=request.ask,
            profile_id=request.profile_id,
            files=[
                {"name": plan.labels[f.file_index], "encoding": f.encoding, "lines": f.line_count}
                for f in plan.logs.files
            ],
            segments=segments,
            excluded_segments=len(plan.excluded),
            warnings=list(plan.logs.warnings),
            **extra,
        )
        if plan.excluded:
            self.incomplete = True
            self.unknowns.append(
                f"秘密ファイルを読むコマンドの出力（{len(plan.excluded)} 個）は、LLM に渡していません："
                f"{_ranges_text(_group_ranges(plan.excluded, plan.labels))}"
            )
        if plan.unread:
            self.incomplete = True
            self.unknowns.append(
                f"区切りが多いため、末尾側の {len(plan.selected)} 個だけを読みました。"
                f"読まなかった区切り（{plan.unread_total} 個）：{_ranges_text(plan.unread)}"
            )
        if plan.oversized:
            self.incomplete = True
            self.unknowns.append(
                f"大きすぎて（{MAX_SEGMENT_CHARS // 10_000}万文字を超えて）読まなかった区切り（{plan.oversized_total} 個）："
                f"{_ranges_text(plan.oversized)}"
            )

        # 依頼の整理
        intake = self._asker().run(
            ASK_BEFORE,
            lambda answers, can_ask: self._call(
                PART_INTAKE,
                _input(plan, PART_INTAKE, user_text=plan.user_text, target_kind="log", targets=plan.target_names, user_answers=answers, can_ask=can_ask),
            ),
        )
        if isinstance(intake, Unanswered):  # 聞いたが答えを得られなかった（REQ-73）。ログは読まず、コードが報告を作って 3 で終える
            self.unknowns.append(UNANSWERED_BEFORE.replace("調べて", "ログを読んで"))
            return self._finish_with_code_report(reasons_text=None, lead="AI が依頼について質問しましたが、答えを得られなかったため、ログを読まずに停止しました")
        if isinstance(intake, PartHalted):
            kind = _halt_kind(intake)
            if kind == "limit":
                self.unknowns.append("依頼の整理の前に上限に来たため、ログを読んでいません（完了の条件も作れていません）")
                return self._finish_with_code_report(reasons_text=None)
            reason = _halt_reason(intake)
            if isinstance(intake.result, NotSent) and reason in _SKIPPABLE_NOT_SENT:  # 依頼の文が送れない形。何も送っていない
                return self._fail(EXIT_REJECTED, reason, STOP_FAILED_RUN)
            return self._fail(EXIT_FAILED, REASON_INTAKE_FAILED if kind == "unusable" else reason, STOP_FAILED_RUN, detail=reason)
        self.conditions = [(c.id, c.text) for c in intake.output.conditions]
        purpose = intake.output.purpose
        question = _question(purpose, [text for _id, text in self.conditions])

        # 区切りごとの出力の読み取り
        for position, segment in enumerate(plan.sendable):
            done = self._read_segment(question, segment)
            if done is _STOPPED_BY_LIMIT:
                rest = plan.sendable[position:]
                self.unknowns.append(
                    f"上限で止めたため、読めなかった区切りがあります（{len(rest)} 個）："
                    f"{_ranges_text(_group_ranges(rest, plan.labels))}"
                )
                return self._finish_with_code_report(reasons_text=None)
            if isinstance(done, InvestigateOutcome):
                return done
            if self.progress is not None:
                self.progress(position + 1, len(plan.sendable))
        if self.read_ok == 0:
            return self._fail(EXIT_FAILED, REASON_NO_SEGMENT_READ, STOP_FAILED_RUN)

        # 報告の作成
        return self._make_report(purpose)

    # --- 部品を呼ぶ ---

    def _call(self, part_name: str, value):
        return run_part(self.plan.parts[part_name], value, self._send)

    def _send(self, llm_request) -> GatewayResult:
        """部品が使う「送る口」。上限に来たら聞き、待って呼び直すのはこの中で行う（部品は LLM を1回しか呼べないため）。"""
        profile_id = self.plan.request.profile_id
        assert profile_id is not None

        def ask() -> GatewayResult:
            self._check_stop()
            result = self.gateway.ask(
                llm_request, profile_id=profile_id, permission=UserChoice(profile_id), task=self.task
            )
            self.profile = getattr(result, "profile", None) or self.profile
            return result

        result = ask()
        while isinstance(result, LimitReached):
            self.limit = result
            if not self._wants_to_continue(result):
                return result
            result = self._wait_until_free(result, ask)
        self.limit = None  # 待った末に空いた：上限で止めたことにはならない
        return result

    def _wants_to_continue(self, limit: LimitReached) -> bool:
        """上限に来たとき、続けるか。人がいなければ聞かずに「やめて報告する」（偽）。"""
        if not self.human.interactive:
            return False
        window = _WAIT_WINDOWS.get(limit.limit)
        can_wait = window is not None and not limit.during_repair
        self._record(
            "human_asked",
            limit=limit.limit,
            value=limit.value,
            current=limit.current,
            can_wait=can_wait,
        )
        try:
            answer = bool(self.human.ask_limit(
                LimitQuestion(limit.limit, limit.value, limit.current, can_wait, window[0] if window else None)
            ))
        except Exception:  # noqa: BLE001 - 聞けなかったときは「やめて報告する」（機器の調査と同じ）
            answer = False
        self._check_stop()  # 問いの間に中止が来ていたら、「やめて報告する」ではなく中断で終える（機器の調査と同じ）
        answer = answer and can_wait
        self._record("human_answered", answer="continue" if answer else "stop")
        return answer

    def _wait_until_free(self, limit: LimitReached, ask: Callable[[], GatewayResult]) -> GatewayResult:
        """枠が空くまで待ち、関所へ呼び直す。空けば結果を返す。最長の時間を過ぎても空かない・待てない上限に変わったときは、上限の結果を返す。"""
        window, poll = _WAIT_WINDOWS[limit.limit]
        started = self.clock()
        try:
            while True:
                slept_from = self.clock()
                for _ in range(poll):
                    self._check_stop()  # 枠が空くのを待つ間も、1秒ごとに中止を見る（機器の調査と同じ）
                    remaining = max(0, window - int(self.clock() - started))
                    self.human.wait_notice(remaining)
                    self.sleep(1)
                self.waited += max(0.0, self.clock() - slept_from)
                result = ask()
                if not isinstance(result, LimitReached):
                    return result
                if result.limit != limit.limit or result.during_repair:
                    return result
                if self.clock() - started >= window:
                    return result
        finally:
            self.human.wait_done()

    # --- 区切りを読む ---

    def _read_segment(self, question: str, segment: Segment):
        """区切り1つを読む。続けるなら None、上限なら _STOPPED_BY_LIMIT、続けられないなら終了の結果を返す。"""
        plan = self.plan
        label = plan.labels[segment.file_index]
        value = _input(plan, PART_READ_OUTPUT, question=question, command=segment.heading, output=segment.output)
        result = self._call(PART_READ_OUTPUT, value)
        if isinstance(result, PartHalted):
            kind = _halt_kind(result)
            if kind == "limit":
                return _STOPPED_BY_LIMIT
            reason = _halt_reason(result)
            if kind == "fatal":
                return self._fail(EXIT_FAILED, reason, STOP_FAILED_RUN, detail=reason)
            where = range_text(SegmentRange(label, segment.first_line, segment.last_line))
            self.incomplete = True
            self.unknowns.append(f"{where}：読み取りに失敗したため飛ばしました（{_SKIP_REASON_TEXT.get(reason, reason)}）")
            return None
        self.read_ok += 1
        where = range_text(SegmentRange(label, segment.first_line, segment.last_line))
        for text in result.output.unknowns:  # この区切りの出力からはわからないこと（事実が20件を超えて省いた知らせも、ここに入る）
            if text.strip():
                note = f"{where}：{_mask(text)}"
                if note not in self.unknowns:
                    self.unknowns.append(note)
        for fact in result.output.facts:
            first, last, found = locate_quote(segment, fact.evidence)
            source = FactSource.of_log(label, first, last)
            try:
                # 事実1件だけで上限を超えるときは、足さない（メモの決まりは古い事実から省くので、そのまま足すと、
                # ほかの事実を全部省いた末に、この事実まで省いてしまう）。空のメモに足して確かめる
                probe, probe_id = add_fact(InvestigationMemo(), fact.statement, source)
                if probe_id in probe.omitted_fact_ids:
                    raise MemoLimitExceeded(len(fact.statement))
                self.memo, fact_id = add_fact(self.memo, fact.statement, source)
            except MemoLimitExceeded:
                where = range_text(SegmentRange(label, segment.first_line, segment.last_line))
                self.incomplete = True
                self.unknowns.append(f"{where}：事実が長すぎて調査メモに入らなかったため、載せていません")
                continue
            except MemoError:  # 事実の文が空
                continue
            self._record(
                "memo_added",
                fact_id=fact_id,
                statement=fact.statement,
                source={"file": label, "line_start": first, "line_end": last},
                quote_found=found,
            )
        return None

    # --- 報告 ---

    def _make_report(self, purpose: str) -> InvestigateOutcome:
        value = _input(
            self.plan,
            PART_REPORT,
            purpose=purpose,
            conditions=[{"id": item_id, "text": text} for item_id, text in self.conditions],
            memo=self.memo,
            user_answers=list(self._asker().answers),  # 利用者の答え（REQ-73。報告は聞かない。分からない点は「わからなかったこと」に書かせる）
        )
        result = self._call(PART_REPORT, value)
        if isinstance(result, PartHalted):
            kind = _halt_kind(result)
            if kind == "limit":
                return self._finish_with_code_report(reasons_text=None)
            if kind == "fatal":
                reason = _halt_reason(result)
                return self._fail(EXIT_FAILED, reason, STOP_FAILED_RUN, detail=reason)
            return self._finish_with_code_report(reasons_text=_SKIP_REASON_TEXT.get(_halt_reason(result)), failed=True)
        output = result.output
        facts = {fact.id: fact for fact in self.memo.facts}
        texts = dict(self.conditions)
        report = Report(
            conclusion=output.conclusion,
            evidence=tuple(_evidence(facts[fact_id], self.plan.paths) for fact_id in output.fact_ids if fact_id in facts),
            criteria_results=tuple(CriterionResult(item.id, texts.get(item.id, ""), item.satisfied) for item in output.condition_results),
            unknowns=(*output.unknowns, *self._all_unknowns()),
            next_steps=tuple(output.next_steps),
            task_id=self.task.task_id,
            made_by="llm",
            warnings=self.plan.logs.warnings,
        )
        if self.incomplete:
            return self._finish(report, EXIT_INCOMPLETE, REASON_INCOMPLETE, STOP_INCOMPLETE)
        return self._finish(report, EXIT_OK, REASON_OK, STOP_OK)

    def _all_unknowns(self) -> list[str]:
        unknowns = list(self.unknowns)
        if self.memo.omitted_fact_ids:
            unknowns.append(
                f"調査メモが上限を超えたため、古い事実 {len(self.memo.omitted_fact_ids)} 件を省いて報告を作りました"
            )
        unknowns.extend(_mask(text) for text in self._asker().unasked)  # 「聞けなかった点：…」（REQ-73。AI が書く報告にも、コードが作る報告にも入る）
        return unknowns

    def _finish_with_code_report(self, *, reasons_text: str | None, failed: bool = False, lead: str | None = None) -> InvestigateOutcome:
        """LLM を使わず、コードが調査メモから決まった形で報告を作る（上限で止めたとき・報告の作成が失敗したとき）。

        lead を渡したときは、AI の質問に答えを得られなかったとき（REQ-73）：その文を書き出しにして、理由 ai_question の 3 で終える。"""
        facts = list(self.memo.facts)
        lead_is_limit = lead is None and not failed  # 上限で止めたときだけ（AI の質問・報告の失敗では上限の印を付けない）
        # 事実は1件ずつ伏せ字を当ててから連結する（連結した後では、行頭から探す規則が当たらない）
        listing = "；".join(_mask(fact.text) for fact in facts) if facts else "ここまでに分かった事実はありません"
        if lead is not None:
            exit_code, reason, stop = EXIT_NEEDS_HUMAN, REASON_AI_QUESTION, STOP_AI_QUESTION
        elif failed:
            lead = "報告の作成に失敗したため、LLM を使わずに調査メモから作った報告です"
            if reasons_text:
                lead += f"（{reasons_text}）"
            exit_code, reason, stop = EXIT_NEEDS_HUMAN, REASON_REPORT_FAILED, STOP_REPORT_FAILED
        else:
            assert self.limit is not None
            lead = f"上限で止めた（{_limit_text(self.limit)}）"
            exit_code, reason, stop = EXIT_NEEDS_HUMAN, REASON_LIMIT, STOP_LIMIT_REACHED
        conclusion = f"{lead}。ここまでに分かった事実：{listing}" if facts else f"{lead}。ここまでに分かった事実はありません"
        report = Report(
            conclusion=conclusion,
            evidence=tuple(_evidence(fact, self.plan.paths) for fact in facts),
            criteria_results=tuple(CriterionResult(item_id, text, False) for item_id, text in self.conditions),
            unknowns=tuple(self._all_unknowns()),
            next_steps=(NEXT_STEP_RETRY,),
            task_id=self.task.task_id,
            made_by="code",
            stopped_by_limit=lead_is_limit,
            warnings=self.plan.logs.warnings,
        )
        return self._finish(report, exit_code, reason, stop, limit=self.limit if lead_is_limit else None)

    # --- 終わり ---

    def _finish(
        self, report: Report, exit_code: int, reason: str, stop: str, *, limit: LimitReached | None = None
    ) -> InvestigateOutcome:
        self._record(
            "report_issued",
            made_by=report.made_by,
            conclusion=report.conclusion,
            fact_ids=[item.fact_id for item in report.evidence],
            criteria_results=[{"id": item.id, "satisfied": item.satisfied} for item in report.criteria_results],
            unknowns_count=len(report.unknowns),
        )
        self._record_finished(exit_code, stop, reason)
        return self._outcome(exit_code, reason, report=report, limit=limit)

    def _fail(self, exit_code: int, reason: str, stop: str, *, detail: str | None = None) -> InvestigateOutcome:
        """報告を出さずに終える（理由は標準エラー）。作業記録には「作業を終えた」を書く。"""
        self._record_finished(exit_code, stop, reason)
        return self._outcome(exit_code, reason, detail=detail)

    def _outcome(self, exit_code: int, reason: str, **more: Any) -> InvestigateOutcome:
        notices = tuple(self.notices)
        waiting = self.asker.waiting if self.asker is not None else None  # 答えを待っていた AI の問い（REQ-73。結果に入れて、呼んだ側が読めるようにする）
        if waiting is not None:
            more = {"ai_questions": waiting.questions, **more}
        return InvestigateOutcome(
            exit_code,
            reason,
            task_id=self.task.task_id if self.task.path.exists() else None,
            profile=self.profile,
            warnings=self.plan.logs.warnings,
            notices=notices,
            calls=self._calls(),
            waited_seconds=round(self.waited),
            **more,
        )

    def _calls(self) -> int:
        try:
            return task_totals(self.task.read()).calls
        except (TaskRecordError, OSError):
            return 0

    def _record(self, kind: str, **fields: Any) -> None:
        self.task.append(kind, _mask_value(fields))

    def _record_finished(self, exit_code: int, stop: str, reason: str) -> None:
        self._record(
            "task_finished",
            exit_code=exit_code,
            stop_reason=stop,
            reason=reason,
            calls=self._calls(),
            waited_seconds=round(self.waited),
        )

    def _finish_quietly(self, exit_code: int, stop: str) -> None:
        """中断・記録の誤りで終わるとき。書けなくても、元の終わり方を優先する。"""
        try:
            self._record_finished(exit_code, stop, stop)
        except (TaskRecordError, OSError):
            pass


def _ignore_progress(item: pg.Progress) -> None:
    """ログだけの調査には、進み具合の知らせの口が無い（AI の質問の知らせは捨てる）。"""
    return None


_STOPPED_BY_LIMIT = object()  # _read_segment が「上限で止めた」を伝える印


def _evidence(fact, paths: Mapping[str, str]) -> EvidenceItem:
    source = fact.source
    assert source.file is not None and source.start_line is not None and source.end_line is not None
    return EvidenceItem(
        fact.id, source.file, source.start_line, source.end_line, _mask(fact.text), path=paths.get(source.file, "")
    )


def _number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def _limit_text(limit: LimitReached) -> str:
    name = _LIMIT_LABELS.get(limit.limit, limit.limit)
    return f"{name}：上限 {_number(limit.value)}・今 {_number(limit.current)}"


__all__ = [
    "EXIT_FAILED",
    "EXIT_INCOMPLETE",
    "EXIT_INTERRUPTED",
    "EXIT_NEEDS_HUMAN",
    "EXIT_OK",
    "EXIT_REJECTED",
    "MAX_READ_SEGMENTS",
    "REASON_INTERRUPTED",
    "REASON_SEGMENTS_TOO_LARGE",
    "CriterionResult",
    "DryRunInfo",
    "EvidenceItem",
    "InvestigateOutcome",
    "InvestigateRequest",
    "PreviewItem",
    "Report",
    "SegmentRange",
    "locate_quote",
    "range_text",
    "run_investigate",
]
