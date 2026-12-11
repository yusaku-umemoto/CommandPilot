"""プロファイルごとの上限（上限の種類・上限の値・コンテキスト長・単価）の表示と保存（REQ-62）。

設定の窓の AI タブ・``llm check``・``config show`` が同じ内容を出すための、画面にも CLI にも依らない処理（core）。
画面と CLI は、ここが返す辞書（``to_json``）を描くだけ。

- ``describe_limits``：1つのプロファイルの、トークン数が返るか・単価・選べる上限の種類（選べない理由つき）・今の上限の種類・上限の値・
  コンテキスト長・1回の入力の上限・今月の使用量（そのプロファイルと PC 全体）
- ``save_limits``：上限の種類・上限の値・コンテキスト長・このモデルの単価・為替を、llm-usage.toml に1回で書く。
  選べない上限の種類は、ここでも断る（画面の口・ファイルの読み込み・CLI のどこから来ても通らない）
- 読み込みのとき（ファイルに選べない上限の種類が書いてあるとき）は ``problem`` に理由の文を出す。コマンドや画面は失敗にしない
- ``unsettled_report``・``settle_unsettled``・``release_unsettled``：前のプロセスが残した「送信中」の記録（精算されていない呼び出し）を
  見せて、人の確認で精算する口（2026-12-09）。残った記録は自動では外さない（usage.py）。外す口は、ここと関所の中だけ
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from commandpilot.llm.gateway.usage import UnsettledCall, UsageFileError, UsageStore, usage_file_path
from commandpilot.settings import llm_limits as ll
from commandpilot.settings.llm_profiles import LlmProfile
from commandpilot.settings.llm_usage import (
    LIMIT_CALLS,
    LIMIT_KINDS,
    LIMIT_TOKENS,
    LIMIT_YEN,
    LlmUsageError,
    LlmUsageSettings,
    Price,
    edit_price,
    edit_profile,
    edit_yen_per_usd,
    update_llm_usage,
    usage_settings_path,
)
from commandpilot.settings.paths import Locations

SOURCE_TEXT = {
    ll.SOURCE_CHECKED: "確認した結果",
    ll.SOURCE_INFERRED: "形式から推した",
    ll.SOURCE_USER: "手動で入力した値",
    ll.SOURCE_SERVER: "サーバーから分かった値",
    ll.SOURCE_TABLE: "製品の表",
    ll.SOURCE_LOCAL: "ローカルの LLM（単価 0）",
}
PROBLEM_UNAVAILABLE = "選んだ上限の種類は使用できません"


class LimitsError(Exception):
    """上限の保存の誤り。``message`` は人が読む文（値は入れない）、``location`` は欄の名前。"""

    def __init__(self, message: str, location: str | None = None) -> None:
        self.message = message
        self.location = location
        super().__init__(message if location is None else f"[{location}] {message}")


@dataclass(frozen=True)
class KindChoice:
    kind: str
    label: str
    available: bool
    reason: str | None  # 選べない理由の文（選べるときは None）


@dataclass(frozen=True)
class PriceView:
    input_yen_per_million: float
    output_yen_per_million: float
    source: str  # ll.SOURCE_USER / SOURCE_TABLE / SOURCE_LOCAL
    model: str | None


@dataclass(frozen=True)
class UsageNumbers:
    calls: int
    tokens: int
    cost_yen: float


@dataclass(frozen=True)
class ProfileLimitsView:
    profile_id: str
    profile_name: str
    api_format: str
    model: str | None
    local: bool
    tokens_reported: bool
    tokens_source: str  # ll.SOURCE_CHECKED / SOURCE_INFERRED
    price: PriceView | None
    choices: tuple[KindChoice, ...]
    kind: str  # 今使う上限の種類
    kind_written: bool  # 人が書いたか（偽なら既定）
    limit_value: float | int | None  # 今の上限の種類の月の上限
    written_monthly_yen: float | None
    written_monthly_tokens: int | None
    written_monthly_calls: int | None
    context_tokens: int | None  # 今使うコンテキスト長
    context_source: str | None
    context_written: int | None  # 人が書いたコンテキスト長
    max_input_chars: int
    head_chars: int
    tail_chars: int
    problem: str | None  # 選んだ上限の種類が使えないときの文
    yen_per_usd: float
    profile_usage: UsageNumbers
    pc_usage: UsageNumbers
    profile_usage_line: str

    def to_json(self) -> dict[str, Any]:
        """画面・CLI の --json に出す辞書（キー・接続先は入らない）。"""
        return {
            "profile_id": self.profile_id,
            "profile_name": self.profile_name,
            "api_format": self.api_format,
            "model": self.model,
            "local_llm": self.local,
            "tokens": {
                "reported": self.tokens_reported,
                "source": self.tokens_source,
                "source_text": SOURCE_TEXT[self.tokens_source],
                "text": tokens_reported_text(self.tokens_reported, self.tokens_source),
            },
            "price": None
            if self.price is None
            else {
                "input_yen_per_million": self.price.input_yen_per_million,
                "output_yen_per_million": self.price.output_yen_per_million,
                "source": self.price.source,
                "source_text": SOURCE_TEXT[self.price.source],
                "model": self.price.model,
            },
            "price_text": price_text(self.price),
            "choices": [
                {"kind": c.kind, "label": c.label, "available": c.available, "reason": c.reason} for c in self.choices
            ],
            "limit_kind": self.kind,
            "limit_kind_label": ll.KIND_NAMES[self.kind],
            "limit_kind_written": self.kind_written,
            "limit_value": self.limit_value,
            "written": {
                LIMIT_YEN: self.written_monthly_yen,
                LIMIT_TOKENS: self.written_monthly_tokens,
                LIMIT_CALLS: self.written_monthly_calls,
            },
            "context": {
                "tokens": self.context_tokens,
                "source": self.context_source,
                "source_text": None if self.context_source is None else SOURCE_TEXT[self.context_source],
                "written": self.context_written,
                "max_input_chars": self.max_input_chars,
                "head_chars": self.head_chars,
                "tail_chars": self.tail_chars,
                "text": context_text(self.context_tokens, self.context_source, self.max_input_chars),
            },
            "problem": self.problem,
            "yen_per_usd": self.yen_per_usd,
            "usage": {
                "profile": {
                    "calls": self.profile_usage.calls,
                    "tokens": self.profile_usage.tokens,
                    "cost_yen": self.profile_usage.cost_yen,
                },
                "pc": {"calls": self.pc_usage.calls, "tokens": self.pc_usage.tokens, "cost_yen": self.pc_usage.cost_yen},
                "line": self.profile_usage_line,
                "pc_line": pc_usage_line(self.pc_usage),
            },
        }


def tokens_reported_text(reported: bool, source: str) -> str:
    return f"トークン数：{'返る' if reported else '取得できない'}（{SOURCE_TEXT[source]}）"


def price_text(price: PriceView | None) -> str:
    if price is None:
        return "単価：不明"
    name = f"{price.model}・" if price.model else ""
    return (
        f"単価：設定あり（{name}{SOURCE_TEXT[price.source]}。入力 {price.input_yen_per_million:,.0f}円・"
        f"出力 {price.output_yen_per_million:,.0f}円／100万トークン）"
    )


def context_text(tokens: int | None, source: str | None, max_chars: int) -> str:
    if tokens is None or source is None:
        return f"コンテキスト長：分からない（1回の入力の上限は今までどおり {max_chars:,}文字）"
    return f"コンテキスト長：{ll.tokens_text(tokens)}トークン（{SOURCE_TEXT[source]}）・1回の入力の上限 {max_chars:,}文字"


def pc_usage_line(usage: UsageNumbers) -> str:
    return f"PC 全体：今月 {usage.calls:,}回・{ll.tokens_text(usage.tokens)}トークン・{ll.yen_text(usage.cost_yen)}円"


def _numbers(store: UsageStore, profile_id: str | None) -> UsageNumbers:
    try:
        totals = store.month_totals(profile_id=profile_id)
    except UsageFileError:
        return UsageNumbers(0, 0, 0.0)  # 数えるファイルが読めないときは、表示だけ 0 にする（送る側は止まる）
    return UsageNumbers(totals.calls, totals.input_tokens + totals.output_tokens, totals.cost_yen)


def describe_limits(locations: Locations, profile: LlmProfile, settings: LlmUsageSettings) -> ProfileLimitsView:
    """プロファイル1件の上限の表示（送らない・キーは読まない）。"""
    setting = settings.profile_limit(profile.id)
    resolved = ll.resolve_limit(profile, settings)
    reported, source = ll.tokens_reported(profile, setting)
    price = ll.effective_price(profile, settings)
    context = ll.resolve_context(profile, settings)
    store = UsageStore(usage_file_path(locations.data_dir))
    profile_numbers = _numbers(store, profile.id)
    problem = None
    if resolved.problem is not None:
        problem = f"{PROBLEM_UNAVAILABLE}（{ll.KIND_NAMES[resolved.kind]}：{resolved.problem_text}）"
    choices = tuple(
        KindChoice(kind, ll.KIND_NAMES[kind], resolved.available[kind] is None, resolved.available[kind])
        for kind in LIMIT_KINDS
    )
    return ProfileLimitsView(
        profile_id=profile.id,
        profile_name=profile.name,
        api_format=profile.api_format,
        model=profile.model,
        local=ll.is_local_llm(profile),
        tokens_reported=reported,
        tokens_source=source,
        price=None
        if price is None
        else PriceView(price.price.input_yen_per_million, price.price.output_yen_per_million, price.source, price.model),
        choices=choices,
        kind=resolved.kind,
        kind_written=resolved.written,
        limit_value=resolved.value,
        written_monthly_yen=setting.monthly_yen,
        written_monthly_tokens=setting.monthly_tokens,
        written_monthly_calls=setting.monthly_calls,
        context_tokens=context.tokens,
        context_source=context.source,
        context_written=setting.context_tokens,
        max_input_chars=context.limits.max_chars,
        head_chars=context.limits.head_chars,
        tail_chars=context.limits.tail_chars,
        problem=problem,
        yen_per_usd=settings.yen_per_usd,
        profile_usage=profile_numbers,
        pc_usage=_numbers(store, None),
        profile_usage_line=ll.usage_line(
            resolved.kind, resolved.value, profile_numbers.calls, profile_numbers.tokens, profile_numbers.cost_yen, reported
        ),
    )


def limits_report(locations: Locations) -> dict[str, Any]:
    """全プロファイルの上限の表示（``config show`` 用）。ファイルが読めないときは ``problem`` に1行の文を入れ、失敗にはしない。

    ``{"profiles": [...], "yen_per_usd": 為替, "pc": {PC 全体の今月}, "pc_line": 文, "problem": 文か None}``
    """
    from commandpilot.settings.llm_profiles import LlmProfilesError, load_profiles, profiles_path
    from commandpilot.settings.llm_usage import load_llm_usage

    report: dict[str, Any] = {"profiles": [], "yen_per_usd": None, "pc": None, "pc_line": None, "problem": None}
    problems: list[str] = []
    try:
        settings = load_llm_usage(usage_settings_path(locations))
    except LlmUsageError as exc:
        return {**report, "problem": f"llm-usage.toml を読み込めません：{exc}"}
    report["yen_per_usd"] = settings.yen_per_usd
    pc = _numbers(UsageStore(usage_file_path(locations.data_dir)), None)
    report["pc"] = {"calls": pc.calls, "tokens": pc.tokens, "cost_yen": pc.cost_yen}
    report["pc_line"] = pc_usage_line(pc)
    try:
        profiles = load_profiles(profiles_path(locations))
    except LlmProfilesError as exc:
        problems.append(f"llm-profiles.json を読み込めません：{exc}")
        profiles = None
    for profile in () if profiles is None else profiles.profiles:
        view = describe_limits(locations, profile, settings)
        report["profiles"].append(view.to_json())
        if view.problem:
            problems.append(f"{profile.name}：{view.problem}")
    report["problem"] = "／".join(problems) if problems else None
    return report


def _optional_number(value: Any, location: str, *, integer: bool, minimum: float) -> float | int | None:
    """画面から来た欄の値（空・None は「書かない」）。数でなければ LimitsError。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise LimitsError("数値を入力してください", location)
    try:
        number = float(value.replace(",", "")) if isinstance(value, str) else float(value)
    except (ValueError, OverflowError):
        raise LimitsError("数値を入力してください", location) from None
    if number != number or number in (float("inf"), float("-inf")):
        raise LimitsError("数値を入力してください", location)
    if integer and number != int(number):
        raise LimitsError("整数を入力してください", location)
    if number < minimum:
        raise LimitsError(f"{minimum:g}以上の値を入力してください", location)
    return int(number) if integer else number


@dataclass(frozen=True)
class LimitsRequest:
    """画面から来る「上限を保存」の中身。空欄（None・空の文字）は「書かない（既定・自動）」。"""

    limit_kind: str | None  # yen・tokens・calls・none。None は「自動」
    limit_value: Any = None  # 上限の種類に合う月の上限（空欄は既定）
    context_tokens: Any = None  # 人が決めるコンテキスト長（空欄は自動）
    price_input: Any = None  # このモデルの単価：入力（円／100万トークン）
    price_output: Any = None  # 同：出力
    yen_per_usd: Any = None  # 為替（空欄は既定）

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> LimitsRequest:
        unknown = set(data) - {f.name for f in dataclasses.fields(cls)}
        if unknown:
            raise LimitsError("不明な項目です", sorted(unknown)[0])
        kind = data.get("limit_kind")
        if kind is not None and (not isinstance(kind, str) or kind not in (*LIMIT_KINDS, "")):
            raise LimitsError("上限の種類は費用・トークン数・呼び出し回数・上限なしのどれかです", "limit_kind")
        return cls(
            limit_kind=kind or None,
            limit_value=data.get("limit_value"),
            context_tokens=data.get("context_tokens"),
            price_input=data.get("price_input"),
            price_output=data.get("price_output"),
            yen_per_usd=data.get("yen_per_usd"),
        )


def save_limits(
    locations: Locations, profile: LlmProfile, settings: LlmUsageSettings, request: LimitsRequest
) -> LlmUsageSettings:
    """上限の種類・上限の値・コンテキスト長・このモデルの単価・為替を、llm-usage.toml に1回で書く。書いた後の設定を返す。

    選べない上限の種類（トークン数が取得できないのに費用・トークン、ローカルの LLM で費用、単価が分からないのに費用）は ``LimitsError``。
    確認は書く前に、書いた後の設定で行う。人が書いた項目と値は残る（コメントは残らない）。
    """
    kind = request.limit_kind
    value: float | int | None = None
    if kind == LIMIT_YEN:
        value = _optional_number(request.limit_value, "limit_value", integer=False, minimum=0)
    elif kind in (LIMIT_TOKENS, LIMIT_CALLS):
        value = _optional_number(request.limit_value, "limit_value", integer=True, minimum=1)
    context = _optional_number(request.context_tokens, "context_tokens", integer=True, minimum=1)
    price_in = _optional_number(request.price_input, "price_input", integer=False, minimum=0)
    price_out = _optional_number(request.price_output, "price_output", integer=False, minimum=0)
    rate = _optional_number(request.yen_per_usd, "yen_per_usd", integer=False, minimum=0)
    if rate is not None and rate <= 0:
        raise LimitsError("0より大きい数値を入力してください", "yen_per_usd")
    if (price_in is None) != (price_out is None):
        raise LimitsError("単価は入力と出力の両方を入力してください（両方空欄にすると、単価を削除します）", "price_input")
    if profile.model is None and price_in is not None:
        raise LimitsError("モデルが未設定なので、単価を設定できません", "price_input")
    if price_in is not None and ll.is_local_llm(profile):
        raise LimitsError("ローカルの LLM は単価が 0 のため、単価を設定できません", "price_input")

    # 書いた後の設定で、選べる上限の種類かを確認する
    prices = dict(settings.prices)
    if profile.model is not None and not ll.is_local_llm(profile):
        if price_in is None:
            prices.pop(profile.model, None)
        else:
            assert price_out is not None
            prices[profile.model] = Price(float(price_in), float(price_out))
    candidate_limit = dataclasses.replace(settings.profile_limit(profile.id), limit_kind=kind)
    candidate = dataclasses.replace(
        settings,
        prices=prices,
        yen_per_usd=float(rate) if rate is not None else ll.DEFAULT_YEN_PER_USD,
        profiles={**settings.profiles, profile.id: candidate_limit},
    )
    if kind is not None:
        reason = ll.available_kinds(profile, candidate)[kind]
        if reason is not None:
            raise LimitsError(f"{ll.KIND_NAMES[kind]}は選べません（{reason}）", "limit_kind")

    fields: dict[str, Any] = {"limit_kind": kind, "context_tokens": context}
    if kind == LIMIT_YEN:
        fields["monthly_yen"] = None if value is None else float(value)
    elif kind == LIMIT_TOKENS:
        fields["monthly_tokens"] = value
    elif kind == LIMIT_CALLS:
        fields["monthly_calls"] = value

    def edit(data: dict[str, Any]) -> None:
        edit_profile(data, profile.id, fields)
        if profile.model is not None and not ll.is_local_llm(profile):
            edit_price(data, profile.model, None if price_in is None else Price(float(price_in), float(price_out or 0)))
        edit_yen_per_usd(data, None if rate is None else float(rate))

    try:
        return update_llm_usage(usage_settings_path(locations), edit)
    except LlmUsageError as exc:
        raise LimitsError(str(exc)) from None


def remember_check_result(
    locations: Locations, profile_id: str, *, tokens_reported: bool, server_context: int | None, queried: bool
) -> bool:
    """接続の確認の結果（トークン数が返ったか・サーバーから分かったコンテキスト長）を、そのプロファイルの表に覚える。
    書けたら True。書けなかったら False（確認は成功のまま「覚えられませんでした」と通知する）。"""
    fields: dict[str, Any] = {"tokens_reported": tokens_reported}
    if queried:
        fields["server_context_tokens"] = server_context  # 返らなければ、覚えていた値を消す
    try:
        update_llm_usage(usage_settings_path(locations), lambda data: edit_profile(data, profile_id, fields))
    except (LlmUsageError, OSError):
        return False
    return True


__all__ = [
    "KindChoice",
    "LimitsError",
    "LimitsRequest",
    "PriceView",
    "ProfileLimitsView",
    "UsageNumbers",
    "context_text",
    "describe_limits",
    "limits_report",
    "pc_usage_line",
    "price_text",
    "remember_check_result",
    "save_limits",
    "tokens_reported_text",
]


# --- 精算されていない呼び出し（前のプロセスが残した「送信中」の記録） ---


def _store_of(locations: Locations) -> UsageStore:
    return UsageStore(usage_file_path(locations.data_dir))


def unsettled_report(locations: Locations) -> dict[str, Any]:
    """精算されていない「送信中」の記録の一覧（このプロセスで送信中のものは含まない）。送らない・数えない・直さない。

    ``{"calls": [{"usage_id": 印, "when": 予約した時刻（エポック秒）, "profile_id": id か None}, ...], "problem": 文か None}``。
    数えるファイルが読めないときは ``calls`` を空にして ``problem`` に1行の文を入れる（失敗にはしない）。
    別のプロセスがいま送っている最中の記録も並ぶ（記録からは見分けられない）ので、画面・コマンドは、
    ほかに CommandPilot が動いていないことを人に確かめてから精算させる。
    """
    try:
        calls: list[UnsettledCall] = _store_of(locations).unsettled_details()
    except UsageFileError as exc:
        return {"calls": [], "problem": f"{exc.path.name} を読み込めません：{exc.reason}"}
    return {
        "calls": [{"usage_id": c.usage_id, "when": c.when, "profile_id": c.profile_id} for c in calls],
        "problem": None,
    }


def settle_unsettled(
    locations: Locations,
    usage_id: str,
    *,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    cost_yen: float | None = None,
) -> None:
    """精算されていない呼び出し1件を、人の確認で精算する（送ったと分かった・送ったか分からないとき）。

    分かった使用量（接続先の管理画面などで確かめた料金・トークン）があれば渡す。何も渡さないときは「使用量が分からない」として、
    その月の上限の判定では上限に来たとみなす（安全側）。失敗は ``UsageFileError``（usage.py。``reason`` が人の読む文）。
    """
    _store_of(locations).resolve_inflight(
        usage_id, input_tokens=input_tokens, output_tokens=output_tokens, cost_yen=cost_yen
    )


def release_unsettled(locations: Locations, usage_id: str) -> None:
    """精算されていない呼び出し1件を、金額を足さずに外す（送られていなかったと人が確かめたときだけ）。失敗は ``UsageFileError``。"""
    _store_of(locations).release(usage_id)
