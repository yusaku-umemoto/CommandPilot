"""LLM の上限の種類・単価・コンテキスト長を決める（REQ-62）。設定の層に置くので、関所・画面・CLI・実験室のどこからも使える。

決めること（プロファイル1件ごと）：

- ローカルの LLM か（接続先のホストが 127.0.0.1 か localhost）
- 応答にトークン数が返るか（接続の確認で確認した結果 → 無ければ形式から推す）
- 単価（人が書いた [prices] → ローカルの LLM は 0 → 製品の中の表×為替）
- 選べる上限の種類（費用・トークン・回数・上限なし）と、選べない理由
- 使う上限の種類と、月の上限の値（書いてなければ、費用 → トークン → 回数の順で最初に選べるもの）
- コンテキスト長（人の値 → サーバーから分かった値 → 製品の中の表 → 無し）と、1回の入力の上限

モデルの表の値は目安（ドル／100万トークン）。**実装したときに各社の公式の料金表で照合できていない**（外のネットワークに出られなかった）。
依頼書にあるコンテキスト長（Haiku 5.5 は 1M・Haiku 4.5 は 200K・GPT-4o mini は 128K）以外は、公開されている値の記憶に基づく。
Claude 5.5 系・Fable 5.1 の単価は確認できなかったので空（None）にしてある（人が設定の窓で単価を入れるまで、費用は選べない）。
単価は人が設定の窓で直せる（直した値は llm-usage.toml の [prices."モデル名"] に書く。表より優先）。公式の値と違うと分かったら、この表を直す。
"""

from __future__ import annotations

import math
import re
import urllib.parse
from dataclasses import dataclass

from commandpilot.settings.llm_profiles import (
    ANTHROPIC_MESSAGES,
    CHAT_COMPLETIONS,
    CUSTOM_HTTP_JSON,
    RESPONSES,
    LlmProfile,
)
from commandpilot.settings.llm_usage import (
    DEFAULT_MONTHLY_CALLS,
    DEFAULT_YEN_PER_USD,
    DEFAULT_MONTHLY_TOKENS,
    LIMIT_CALLS,
    LIMIT_KINDS,
    LIMIT_NONE,
    LIMIT_TOKENS,
    LIMIT_YEN,
    LlmUsageError,
    LlmUsageSettings,
    Price,
    ProfileLimit,
    load_llm_usage,
    usage_settings_path,
)
from commandpilot.settings.paths import Locations

# 送らない理由（reasons の名前と同じ文字。関所の reasons.py は設定の層から import できないので、ここに同じ文字を置く）
REASON_PRICE_MISSING = "price_missing"
REASON_LIMIT_KIND_UNAVAILABLE = "limit_kind_unavailable"

# 1回の入力の上限の既定（コンテキスト長が分からないとき。ADR-0019 決定5）
DEFAULT_MAX_INPUT_CHARS = 60_000
DEFAULT_HEAD_CHARS = 4_000
DEFAULT_TAIL_CHARS = 8_000

# 出どころの名前
SOURCE_USER = "user"  # 人が書いた
SOURCE_SERVER = "server"  # 接続先のサーバーから分かった
SOURCE_TABLE = "table"  # 製品の中の表
SOURCE_LOCAL = "local"  # ローカルの LLM（単価 0）
SOURCE_CHECKED = "checked"  # 接続の確認で確認した
SOURCE_INFERRED = "inferred"  # 形式から推した
SOURCE_DEFAULT = "default"  # 既定

_API_FORMATS_WITH_TOKENS = frozenset({CHAT_COMPLETIONS, RESPONSES, ANTHROPIC_MESSAGES})
_LOCAL_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})  # http を許す手元の送り先（llm/clients/http_json.py の LOOPBACK_HOSTS と同じ）

KIND_NAMES = {
    LIMIT_YEN: "費用",
    LIMIT_TOKENS: "トークン数",
    LIMIT_CALLS: "呼び出し回数",
    LIMIT_NONE: "上限なし",
}

REASON_TEXT_NO_TOKENS = "トークン数が応答に含まれないため"
REASON_TEXT_LOCAL = "ローカルの LLM は単価が 0 のため"
REASON_TEXT_NO_PRICE = "単価が不明のため"


@dataclass(frozen=True)
class ModelInfo:
    """製品の中の表の1件。単価はドル／100万トークン（入力・出力）、コンテキスト長はトークン。分からない値は None。"""

    input_usd_per_million: float | None
    output_usd_per_million: float | None
    context_tokens: int | None


# よく使うモデルの表（目安。値は各社の公開の料金表による。確認できなかった値は None）
MODEL_TABLE: dict[str, ModelInfo] = {
    # Anthropic
    "claude-opus-5-5": ModelInfo(None, None, None),
    "claude-sonnet-5-5": ModelInfo(None, None, None),
    "claude-haiku-5-5": ModelInfo(None, None, 1_000_000),  # コンテキスト長は依頼書の値
    "claude-fable-5-1": ModelInfo(None, None, None),
    "claude-haiku-4-5": ModelInfo(1.0, 5.0, 200_000),
    "claude-sonnet-4-5": ModelInfo(3.0, 15.0, 200_000),
    # OpenAI
    "gpt-4o": ModelInfo(2.5, 10.0, 128_000),
    "gpt-4o-mini": ModelInfo(0.15, 0.6, 128_000),
    "gpt-4.1": ModelInfo(2.0, 8.0, 1_000_000),
    "gpt-4.1-mini": ModelInfo(0.4, 1.6, 1_000_000),
    "gpt-4.1-nano": ModelInfo(0.1, 0.4, 1_000_000),
    "gpt-5": ModelInfo(1.25, 10.0, 400_000),
    "gpt-5-mini": ModelInfo(0.25, 2.0, 400_000),
    "gpt-5-nano": ModelInfo(0.05, 0.4, 400_000),
}

# 完全に同じか、後ろに日付（-20251001・-2025-10-01）が付いた名前だけを同じとみなす
_DATE_SUFFIX = re.compile(r"-(?:\d{8}|\d{4}-\d{2}-\d{2})")


def table_info(model: str | None) -> ModelInfo | None:
    """製品の中の表から、モデルの情報を探す。表に無ければ None（似た名前は同じとみなさない）。"""
    if not model:
        return None
    if model in MODEL_TABLE:
        return MODEL_TABLE[model]
    for name, info in MODEL_TABLE.items():
        if model.startswith(name) and _DATE_SUFFIX.fullmatch(model[len(name) :]):
            return info
    return None


def _host_of(url: str | None) -> str | None:
    if not url:
        return None
    try:
        return urllib.parse.urlsplit(url).hostname
    except ValueError:
        return None


def is_local_llm(profile: LlmProfile) -> bool:
    """ローカルの LLM か（接続先、custom-http-json なら送り先の URL のホストが 127.0.0.1・::1・localhost）。"""
    url = profile.custom.url if profile.api_format == CUSTOM_HTTP_JSON and profile.custom is not None else profile.base_url
    host = _host_of(url)
    return host is not None and host.lower() in _LOCAL_HOSTS


def tokens_reported(profile: LlmProfile, setting: ProfileLimit) -> tuple[bool, str]:
    """応答にトークン数が返るか。(返るか, 出どころ)。確認した結果があればそれ、無ければ形式から推す。"""
    if setting.tokens_reported is not None:
        return setting.tokens_reported, SOURCE_CHECKED
    return profile.api_format in _API_FORMATS_WITH_TOKENS, SOURCE_INFERRED


@dataclass(frozen=True)
class PriceInfo:
    price: Price
    source: str  # SOURCE_USER / SOURCE_LOCAL / SOURCE_TABLE
    model: str | None


def table_price(model: str | None, yen_per_usd: float) -> Price | None:
    info = table_info(model)
    if info is None or info.input_usd_per_million is None or info.output_usd_per_million is None:
        return None
    return Price(info.input_usd_per_million * yen_per_usd, info.output_usd_per_million * yen_per_usd)


def effective_price(profile: LlmProfile, settings: LlmUsageSettings) -> PriceInfo | None:
    """単価（円／100万トークン）。人が書いた [prices] → ローカルの LLM は 0 → 製品の表×為替。どれも無ければ None。"""
    written = settings.price_of(profile.model)
    if written is not None:
        return PriceInfo(written, SOURCE_USER, profile.model)
    if is_local_llm(profile):
        return PriceInfo(Price(0.0, 0.0), SOURCE_LOCAL, profile.model)
    found = table_price(profile.model, settings.yen_per_usd)
    if found is not None:
        return PriceInfo(found, SOURCE_TABLE, profile.model)
    return None


def available_kinds(profile: LlmProfile, settings: LlmUsageSettings) -> dict[str, str | None]:
    """上限の種類ごとの「選べない理由の文」。選べるものは None。"""
    reported, _source = tokens_reported(profile, settings.profile_limit(profile.id))
    result: dict[str, str | None] = {}
    if not reported:
        yen_reason: str | None = REASON_TEXT_NO_TOKENS
    elif is_local_llm(profile):
        yen_reason = REASON_TEXT_LOCAL
    elif effective_price(profile, settings) is None:
        yen_reason = REASON_TEXT_NO_PRICE
    else:
        yen_reason = None
    result[LIMIT_YEN] = yen_reason
    result[LIMIT_TOKENS] = None if reported else REASON_TEXT_NO_TOKENS
    result[LIMIT_CALLS] = None
    result[LIMIT_NONE] = None
    return result


@dataclass(frozen=True)
class ResolvedLimit:
    """プロファイル1件の、使う上限の種類と月の上限。

    kind は使う上限の種類（選べない上限の種類が書いてあるときは、書いてある上限の種類のまま problem を付ける）。
    value は上限の種類に合う月の上限（上限なしは None）。problem は送れない理由の名前（無ければ None）。
    """

    kind: str
    value: float | int | None
    written: bool  # 上限の種類を人が書いたか（偽なら既定）
    available: dict[str, str | None]
    problem: str | None = None
    problem_text: str | None = None


def default_value(kind: str, setting: ProfileLimit, settings: LlmUsageSettings) -> float | int | None:
    """上限の種類に合う月の上限（書いてなければ既定）。上限なしは None。"""
    if kind == LIMIT_YEN:
        return setting.monthly_yen if setting.monthly_yen is not None else settings.limits.monthly_yen
    if kind == LIMIT_TOKENS:
        return setting.monthly_tokens if setting.monthly_tokens is not None else DEFAULT_MONTHLY_TOKENS
    if kind == LIMIT_CALLS:
        return setting.monthly_calls if setting.monthly_calls is not None else DEFAULT_MONTHLY_CALLS
    return None


def resolve_limit(profile: LlmProfile, settings: LlmUsageSettings) -> ResolvedLimit:
    """使う上限の種類を決める。書いてあればそれ（選べない上限の種類なら problem を付ける）。無ければ費用 → トークン → 回数の順。"""
    setting = settings.profile_limit(profile.id)
    available = available_kinds(profile, settings)
    kind = setting.limit_kind
    if kind is None:
        chosen = next(k for k in (LIMIT_YEN, LIMIT_TOKENS, LIMIT_CALLS) if available[k] is None)
        return ResolvedLimit(chosen, default_value(chosen, setting, settings), False, available)
    assert kind in LIMIT_KINDS
    value = default_value(kind, setting, settings)
    reason_text = available[kind]
    if reason_text is None:
        return ResolvedLimit(kind, value, True, available)
    reported, _source = tokens_reported(profile, setting)
    # 費用を選んだのに、トークン数は返り・ローカルの LLM でもなく、単価だけが無い → 今までの「単価が無い」
    only_price_missing = kind == LIMIT_YEN and reported and not is_local_llm(profile)
    problem = REASON_PRICE_MISSING if only_price_missing else REASON_LIMIT_KIND_UNAVAILABLE
    return ResolvedLimit(kind, value, True, available, problem, reason_text)


def tokens_text(count: int | float) -> str:
    """トークン数を日本語の単位で書く（1,200,000 → 「120万」、20,000,000 → 「2,000万」、150,000,000 → 「1.5億」、1,234 → 「1,234」）。

    端数は切り捨てる（上限に届いていない数が、上限と同じに見えないように）。
    """
    number = int(count)
    if number >= 100_000_000:
        tenths = number // 10_000_000  # 0.1億の単位で切り捨て
        return f"{tenths // 10:,}" + (f".{tenths % 10}" if tenths % 10 else "") + "億"
    if number >= 10_000:
        return f"{number // 10_000:,}万"
    return f"{number:,}"


def yen_text(amount: float, *, up: bool = False) -> str:
    """円の額を整数の円で書く（3桁ごとの「,」）。使った額は切り捨て、上限の額は切り上げ（up）：2,999.6円を「3,000円」と書かない。"""
    try:
        whole = math.ceil(amount) if up else math.floor(amount)
    except (OverflowError, ValueError):  # 有限でない額
        return "?"
    return f"{whole:,}"


def usage_line(
    kind: str,
    limit_value: float | int | None,
    calls: int,
    tokens: int,
    cost_yen: float,
    tokens_known: bool = True,
) -> str:
    """上限の種類に合わせた今月の使用量の1行（状態の帯・設定の窓・config show で同じ文）。

    費用「今月 1,234円／3,000円」・トークン「今月 120万トークン／2,000万トークン」・回数「今月 42回／3,000回」・
    上限なし「上限なし（今月 42回・トークン不明）」。
    """
    if kind == LIMIT_YEN:
        cap = "" if limit_value is None else f"／{yen_text(limit_value, up=True)}円"
        return f"今月 {yen_text(cost_yen)}円{cap}"
    if kind == LIMIT_TOKENS:
        cap = "" if limit_value is None else f"／{tokens_text(limit_value)}トークン"
        return f"今月 {tokens_text(tokens)}トークン{cap}"
    if kind == LIMIT_CALLS:
        cap = "" if limit_value is None else f"／{int(limit_value):,}回"
        return f"今月 {calls:,}回{cap}"
    used = f"{tokens_text(tokens)}トークン" if tokens_known else "トークン不明"
    return f"上限なし（今月 {calls:,}回・{used}）"


@dataclass(frozen=True)
class InputLimits:
    """1回の入力の上限と、長い出力を切るときに残す先頭・末尾の長さ（文字）。"""

    max_chars: int = DEFAULT_MAX_INPUT_CHARS
    head_chars: int = DEFAULT_HEAD_CHARS
    tail_chars: int = DEFAULT_TAIL_CHARS

    @property
    def scale(self) -> float:
        """今の 60,000 文字に対する比（パーツが決めた「この長さを超えたら切る」値を同じ比で伸び縮みさせる）。"""
        return self.max_chars / DEFAULT_MAX_INPUT_CHARS


DEFAULT_INPUT_LIMITS = InputLimits()


def input_limits_for(context_tokens: int | None) -> InputLimits:
    """コンテキスト長（トークン）から、1回の入力の上限を決める。コンテキスト長の半分、1トークン＝1文字（安全側）。
    先頭・末尾は上限の 1/15 と 2/15（今の 60,000 に対する 4,000・8,000 と同じ比 1:2）。分からなければ今の値。"""
    if context_tokens is None:
        return DEFAULT_INPUT_LIMITS
    limit = max(1, context_tokens // 2)
    return InputLimits(limit, max(1, limit // 15), max(1, limit * 2 // 15))


@dataclass(frozen=True)
class ContextInfo:
    """コンテキスト長と出どころ、1回の入力の上限。"""

    tokens: int | None
    source: str | None  # SOURCE_USER / SOURCE_SERVER / SOURCE_TABLE / None
    limits: InputLimits


def resolve_context(profile: LlmProfile, settings: LlmUsageSettings) -> ContextInfo:
    """コンテキスト長：人の値 → サーバーから分かった値 → 製品の表 → 無し（今の 60,000 文字）。"""
    setting = settings.profile_limit(profile.id)
    tokens: int | None
    source: str | None
    if setting.context_tokens is not None:
        tokens, source = setting.context_tokens, SOURCE_USER
    elif setting.server_context_tokens is not None:
        tokens, source = setting.server_context_tokens, SOURCE_SERVER
    else:
        info = table_info(profile.model)
        if info is not None and info.context_tokens is not None:
            tokens, source = info.context_tokens, SOURCE_TABLE
        else:
            tokens, source = None, None
    return ContextInfo(tokens, source, input_limits_for(tokens))


def input_limits_of(profile: LlmProfile, settings: LlmUsageSettings) -> InputLimits:
    return resolve_context(profile, settings).limits


def input_limits_from_settings_file(locations: Locations, profile: LlmProfile) -> InputLimits:
    """llm-usage.toml を読んで、そのプロファイルの1回の入力の上限を返す（送らずに中身を見る ``--dry-run`` 用）。
    ファイルが読めないときは、今の 60,000 文字の値（読めない設定のせいで、中身を見られなくならないように）。"""
    try:
        settings = load_llm_usage(usage_settings_path(locations))
    except LlmUsageError:
        return DEFAULT_INPUT_LIMITS
    return input_limits_of(profile, settings)
