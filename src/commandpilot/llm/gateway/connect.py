"""プロファイル（llm-profiles.json の1件）から接続を作る処理と、形式ごとの扱いの表（REQ-04）。

REQ-02 で ``llm/check.py`` にあったものを、関所の内側へ移した（送り方の値への写し・custom の定義・キーが要るかの判断・
送り方の決まりの検査・接続の組み立て・保管庫からのキーの読み出し）。接続の部品（``llm/clients``）を import してよいのは
関所と部品自身だけ（ADR-0004）。

接続は再試行 0（送り直さない）で作る。1回の呼び出しは1回の送信として数える。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from commandpilot.llm import cli_locate
from commandpilot.llm.cli_env import cli_env
from commandpilot.llm.clients import (
    AnthropicMessagesClient,
    CliClient,
    CustomHttpJsonClient,
    LLMClientUnavailable,
    LLMConnectionError,
    LLMError,
    LLMLoginRequired,
    LLMResponseError,
    OpenAIApiKeyClient,
    OpenAICompatibleClient,
    OpenAIResponsesClient,
    ThinkingParam,
    TypedLLMClient,
    WireOptions,
)
from commandpilot.llm.clients.cli_client import CLI_EFFORT_TIMEOUT_SECONDS, DEFAULT_CLI_TIMEOUT_SECONDS
from commandpilot.llm.clients.custom_http import CUSTOM_AUTH_NONE, CustomHttpJson, custom_problem, is_keylike_header
from commandpilot.llm.clients.http_json import is_allowed_url, is_valid_key
from commandpilot.llm.clients.openai_client import DEFAULT_TIMEOUT_SECONDS
from commandpilot.llm.clients.wire import is_keylike, wire_problem
from commandpilot.llm.gateway import reasons
from commandpilot.settings import llm_keys
from commandpilot.settings.llm_profiles import (
    ANTHROPIC_MESSAGES,
    AUTH_BEARER,
    CHAT_COMPLETIONS,
    CLI_FORMATS,
    CUSTOM_HTTP_JSON,
    RESPONSES,
    CustomSetting,
    LlmProfile,
    WireSetting,
    default_base_url,
    has_unsafe_url_chars,
)
from commandpilot.settings.llm_limits import resolve_limit
from commandpilot.settings.llm_usage import LlmUsageSettings
from commandpilot.settings.secret_index import SecretIndex

CUSTOM_COST_NOTICE = "この接続は料金を数えません（回数の上限だけが効きます）"

ClientFactory = Callable[
    [LlmProfile, WireOptions, CustomHttpJson | None, str | None, Mapping[str, str] | None], TypedLLMClient
]


@dataclass(frozen=True)
class FormatTraits:
    """形式ごとの扱い。typed_api：型を渡す機能を使う（偽なら例と手元の検査）／counts_cost：料金を数える（偽なら回数だけ）／
    images：画像を送れる（REQ-72。API の3形式だけ。CLI の2形式と custom-http-json は送れない）。"""

    typed_api: bool
    counts_cost: bool
    images: bool = False


_API_TRAITS = FormatTraits(typed_api=True, counts_cost=True, images=True)
# CLI の2形式と custom-http-json は、型を渡さず・料金を数えない（custom は ADR-0018 決定3 の例外。完了報告で提案）
_EXAMPLE_TRAITS = FormatTraits(typed_api=False, counts_cost=False)
FORMAT_TRAITS: dict[str, FormatTraits] = {
    CHAT_COMPLETIONS: _API_TRAITS,
    RESPONSES: _API_TRAITS,
    ANTHROPIC_MESSAGES: _API_TRAITS,
    CUSTOM_HTTP_JSON: _EXAMPLE_TRAITS,
    **{fmt: _EXAMPLE_TRAITS for fmt in CLI_FORMATS},
}


def traits_of(api_format: str) -> FormatTraits:
    return FORMAT_TRAITS.get(api_format, _EXAMPLE_TRAITS)


@dataclass(frozen=True)
class ProfileInfo:
    """結果に載せるプロファイルの情報（キー・接続先は含めない）。"""

    id: str
    name: str
    api_format: str
    model: str | None


def info_of(profile: LlmProfile | None) -> ProfileInfo | None:
    if profile is None:
        return None
    return ProfileInfo(profile.id, profile.name, profile.api_format, profile.model)


def cost_notice(profile: LlmProfile | None) -> str | None:
    """料金を数えない接続（custom-http-json）を使うときの知らせ。ほかは None。"""
    if profile is not None and profile.api_format == CUSTOM_HTTP_JSON:
        return CUSTOM_COST_NOTICE
    return None


def wire_options(setting: WireSetting) -> WireOptions:
    param = setting.thinking_param
    return WireOptions(
        max_output_tokens=setting.max_output_tokens,
        max_tokens_name=setting.max_tokens_name,
        thinking=setting.thinking,
        thinking_param=None if param is None else ThinkingParam(param.name, param.on, param.off),
        query=setting.query,
    )


def custom_definition(profile: LlmProfile) -> CustomHttpJson | None:
    custom = profile.custom
    if custom is None:
        return None
    return CustomHttpJson(
        url=custom.url, auth=custom.auth, headers=custom.headers, body=custom.body, answer_path=custom.answer_path
    )


def needs_key(profile: LlmProfile, custom: CustomHttpJson | None) -> bool:
    """CLI の形式（CLI 自身のログインを使う）と、認証が none の custom ではキーを読まない。"""
    if profile.api_format in CLI_FORMATS:
        return False
    if profile.api_format == CUSTOM_HTTP_JSON:
        return custom is not None and custom.auth != CUSTOM_AUTH_NONE
    return True


# thinking の送る名前と置き換え先に使わせない名前（2026-12-09。接続の部品の予約された名前 RESERVED_NAMES に足す CommandPilot の決まり。
# 部品の wire.py は写し元のまま直さないので、ここで確かめる）。道具・検索・外部のサーバー・会話の引き継ぎ・料金を何倍にもする名前。
# 取り込んだプロファイルから、LLM に道具を持たせたり、費用を増やしたりしない
UNSAFE_PARAM_NAMES = frozenset(
    {
        "functions",
        "function_call",
        "parallel_tool_calls",
        "tool_resources",
        "tool_config",
        "web_search_options",
        "web_search",
        "plugins",
        "mcp_servers",
        "mcp",
        "container",
        "code_execution",
        "computer_use",
        "include",
        "previous_response_id",
        "conversation",
        "store",
        "background",
        "prompt",
        "betas",
        "n",
        "best_of",
        "service_tier",
        "modalities",
        "audio",
        "prediction",
        "metadata",
        "user",
    }
)


def _unsafe_param_problem(wire: WireOptions) -> tuple[str, str] | None:
    """置き換え先・thinking の送る名前が UNSAFE_PARAM_NAMES のどれかなら、wire_problem と同じ形 (欄, "reserved")。"""
    if wire.max_tokens_name is not None and wire.max_tokens_name.casefold() in UNSAFE_PARAM_NAMES:
        return "wire_names", "reserved"
    if wire.thinking_param is not None and wire.thinking_param.name.casefold() in UNSAFE_PARAM_NAMES:
        return "thinking_param", "reserved"
    return None


def setting_problem(profile: LlmProfile, wire: WireOptions, custom: CustomHttpJson | None) -> bool:
    """送り方の決まりに反しているか（接続の部品の検査と、CommandPilot が足した決まり）。

    足した決まり（2026-12-09）：thinking の送る名前・置き換え先に UNSAFE_PARAM_NAMES を使えない。接続先・送り先の URL に
    空白・タブ・改行・制御文字があれば断る（部品の is_allowed_url は、前後の空白とタブ・改行を黙って外して通すため）。
    """
    if profile.api_format in CLI_FORMATS:
        return False
    if wire_problem(wire) is not None or _unsafe_param_problem(wire) is not None:
        return True
    if profile.api_format == CUSTOM_HTTP_JSON:
        return custom is None or custom_problem(custom) is not None or has_unsafe_url_chars(custom.url)
    return profile.base_url is not None and (has_unsafe_url_chars(profile.base_url) or not is_allowed_url(profile.base_url))


def wire_rule_problem(setting: WireSetting) -> tuple[str, str] | None:
    """送り方の値が決まりに反している欄の名前と種類（接続の部品の検査と、UNSAFE_PARAM_NAMES。画面の「保存」の確かめ用）。無ければ None。"""
    wire = wire_options(setting)
    return wire_problem(wire) or _unsafe_param_problem(wire)


def custom_rule_problem(custom: CustomSetting) -> tuple[str, str, int | None] | None:
    """custom の定義が決まりに反している欄・種類・（固定の見出しの）番号。値は持たない。画面の「保存」の確かめ用。無ければ None。"""
    problem = custom_problem(
        CustomHttpJson(url=custom.url, auth=custom.auth, headers=custom.headers, body=custom.body, answer_path=custom.answer_path)
    )
    return None if problem is None else (problem.field, problem.kind, problem.index)


def keylike_name_rule(name: str) -> bool:
    """キーらしい名前か（接続の部品の規則をそのまま使う。プロファイルの書き出し・取り込みの確かめ用）。"""
    return is_keylike(name)


def keylike_header_rule(name: str) -> bool:
    """認証らしい名前の見出しか（接続の部品の規則をそのまま使う。プロファイルの書き出し・取り込みの確かめ用）。"""
    return is_keylike_header(name)


def build_client(
    profile: LlmProfile,
    wire: WireOptions,
    custom: CustomHttpJson | None,
    api_key: str | None,
    environ: Mapping[str, str] | None,
) -> TypedLLMClient:
    """プロファイルから接続の部品を作る。再試行は 0（送り直さない）。"""
    fmt = profile.api_format
    if fmt in CLI_FORMATS:
        timeout = profile.timeout_seconds
        if timeout is None:
            timeout = CLI_EFFORT_TIMEOUT_SECONDS if profile.cli_effort is not None else DEFAULT_CLI_TIMEOUT_SECONDS
        # 場所は「欄 → PATH → よくある入れ場所」の順に探す（Mac の .app は PATH が最小のため。REQ-81 件27）。
        # よくある入れ場所で見つけたときは、子の PATH の先頭にそのフォルダを足す（node で動く CLI が node を見つけるため）
        env = cli_env(environ)
        location = cli_locate.locate_cli(fmt, profile.cli_path, env)
        return CliClient(
            kind=fmt,
            env=cli_locate.with_common_dir(env, location),
            model=profile.model,
            cli_path=location.path or profile.cli_path,
            timeout_seconds=timeout,
            effort=profile.cli_effort,
        )
    assert profile.model is not None  # 呼ぶ前にモデル未設定を断ってある
    # 時間の上限（秒）。API の形式でも、プロファイルに書いてあれば使う（手元の LLM は長い出力の読み取りに 60 秒を超えることがある。
    # 実験室 L2 の EXP-0025。DriftPilot の形では CLI の2形式の欄で、ほかの形式では読まない）。無ければ今までどおり 60 秒
    api_timeout = float(profile.timeout_seconds) if profile.timeout_seconds is not None else DEFAULT_TIMEOUT_SECONDS
    if fmt == ANTHROPIC_MESSAGES:
        assert api_key is not None
        return AnthropicMessagesClient(
            model=profile.model, api_key=api_key, base_url=profile.base_url, max_retries=0, wire=wire, timeout=api_timeout
        )
    if fmt == CUSTOM_HTTP_JSON:
        assert custom is not None
        return CustomHttpJsonClient(
            model=profile.model, api_key=api_key, custom=custom, wire=wire, timeout=api_timeout, max_retries=0
        )
    assert api_key is not None
    if profile.auth_header == AUTH_BEARER:
        sdk_class = OpenAIResponsesClient if fmt == RESPONSES else OpenAICompatibleClient
        return sdk_class(model=profile.model, api_key=api_key, base_url=profile.base_url, max_retries=0, wire=wire, timeout=api_timeout)
    assert fmt in (CHAT_COMPLETIONS, RESPONSES)
    return OpenAIApiKeyClient(
        model=profile.model, api_key=api_key, base_url=profile.base_url, api_format=fmt, wire=wire, max_retries=0, timeout=api_timeout
    )


@dataclass(frozen=True)
class Connection:
    """送る準備ができた接続。"""

    client: TypedLLMClient
    profile: LlmProfile
    info: ProfileInfo
    traits: FormatTraits
    api_key: str | None  # 記録・結果には入れない（エラーの文の掃除などのためだけ）

    def __repr__(self) -> str:  # キーを表示しない
        return f"Connection(profile={self.info.id!r})"


@dataclass(frozen=True)
class Refused:
    """送らなかった理由（reasons の名前）。"""

    reason: str


@dataclass(frozen=True)
class Failure:
    """接続の部品の失敗を、結果にしたもの。sent が偽なら、送れていない。エラーの文は持たない（状態コードと待つ秒だけ）。"""

    reason: str
    sent: bool
    status_code: int | None = None
    retry_after: int | None = None


def classify_error(error: LLMError) -> Failure:
    """接続の部品の失敗を、理由・送れたか・状態コード・待つ秒にする。"""
    if isinstance(error, LLMClientUnavailable):  # 呼ぶ段階で CLI が消えていた、など。送れていない
        return Failure(reasons.CLIENT_UNAVAILABLE, False)
    if isinstance(error, LLMConnectionError):
        return Failure(reasons.CONNECTION_ERROR, True)
    if isinstance(error, LLMLoginRequired):
        return Failure(reasons.CLI_LOGIN, True)
    if isinstance(error, LLMResponseError):
        if error.status_code is not None:
            retry_after = error.api_error.retry_after if error.api_error is not None else None
            return Failure(reasons.API_ERROR, True, error.status_code, retry_after)
        return Failure(reasons.BAD_RESPONSE, True)
    return Failure(reasons.BAD_RESPONSE, True)


def _precheck(
    profile: LlmProfile, *, key_loader, settings: LlmUsageSettings | None, read_key: bool, index: SecretIndex | None = None
) -> tuple[WireOptions, CustomHttpJson | None, FormatTraits, str | None] | Refused:
    """送れる状態かの検査（接続は作らない）：モデル・送り方の決まり・単価・キー。``read_key`` が偽ならキーは読まない。
    キーを読むのは、そのプロファイルの1つだけ。``index`` を渡すと、読んだ結果で秘密でない控えを直す（REQ-69）。"""
    wire = wire_options(profile.wire)
    custom = custom_definition(profile)
    traits = traits_of(profile.api_format)
    if profile.api_format not in CLI_FORMATS and profile.model is None:
        return Refused(reasons.MODEL_MISSING)
    if setting_problem(profile, wire, custom):
        return Refused(reasons.SETTING_INVALID)
    if settings is not None:
        # 縛り方が選べないときは、キーを読む前に断る（費用を選んだのに単価が無い → price_missing、ほかは limit_kind_unavailable）
        problem = resolve_limit(profile, settings).problem
        if problem is not None:
            return Refused(problem)

    api_key: str | None = None
    if read_key and needs_key(profile, custom):
        # キーの入口は OS の資格情報保管の1つだけ（env_suffix があっても環境変数は読まない。ADR-0005 決定5）
        found = llm_keys.read_api_key(profile.id, loader=key_loader, index=index)
        if found.status == llm_keys.UNAVAILABLE:
            return Refused(reasons.KEY_VAULT_UNAVAILABLE)
        if found.key is None:
            return Refused(reasons.KEY_MISSING)
        if not is_valid_key(found.key):
            return Refused(reasons.KEY_INVALID)
        api_key = found.key
    return wire, custom, traits, api_key


def ready_problem(
    profile: LlmProfile,
    *,
    key_loader=None,
    settings: LlmUsageSettings | None = None,
    check_key: bool = True,
    index: SecretIndex | None = None,
) -> str | None:
    """送れない理由（reasons の名前）。送れるなら None。接続は作らない・送らない・回数に数えない。"""
    checked = _precheck(profile, key_loader=key_loader, settings=settings, read_key=check_key, index=index)
    return checked.reason if isinstance(checked, Refused) else None


_CLI_PROGRAM_NAME = {"codex-cli": "codex", "claude-code-cli": "claude"}


def endpoint_of(profile: LlmProfile) -> str:
    """プロファイルの接続先（作業記録・状態の帯に出す。キーは入らない）。

    custom-http-json は送り先の URL、CLI の2形式は CLI の場所（無ければ「PATH の <名前>」）、ほかは接続先（無ければ形式ごとの既定）。
    """
    fmt = profile.api_format
    if fmt == CUSTOM_HTTP_JSON:
        return profile.custom.url if profile.custom is not None else ""
    if fmt in CLI_FORMATS:
        return profile.cli_path or f"PATH の {_CLI_PROGRAM_NAME.get(fmt, fmt)}"
    return profile.base_url or default_base_url(fmt) or ""


def open_connection(
    profile: LlmProfile,
    *,
    environ: Mapping[str, str] | None,
    key_loader=None,
    client_factory: ClientFactory | None = None,
    settings: LlmUsageSettings | None = None,
    index: SecretIndex | None = None,
) -> Connection | Refused:
    """送れる状態か確かめて接続を作る。送れない理由があれば Refused（キーを読む前に断れるものは先に断る）。

    settings を渡したときだけ、料金を数える形式（API の3形式）の単価の設定を確かめる（llm check は渡さない）。
    """
    checked = _precheck(profile, key_loader=key_loader, settings=settings, read_key=True, index=index)
    if isinstance(checked, Refused):
        return checked
    wire, custom, traits, api_key = checked

    factory = client_factory if client_factory is not None else build_client
    try:
        client = factory(profile, wire, custom, api_key, environ)
    except LLMClientUnavailable:
        return Refused(reasons.CLIENT_UNAVAILABLE)
    except ValueError:  # 形式の名前・cli_effort が部品の決まりに合わない
        return Refused(reasons.SETTING_INVALID)
    return Connection(client, profile, info_of(profile), traits, api_key)
