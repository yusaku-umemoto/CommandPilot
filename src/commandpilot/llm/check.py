"""``commandpilot-cli llm check``：LLM につながるかを、短い固定のクエリ1回で確認する。

REQ-04 で、接続のパーツを直接呼ぶのをやめ、関所の llm check 用の入口（llm/gateway/connection_check.py）を呼ぶ形にした。
このファイルは、llm-profiles.json と llm-usage.toml を読み、関所の結果を CLI 用の結果（CheckResult）にするだけ。
接続のパーツ（llm/clients）は import しない（ADR-0004）。

- 送る文は固定の1行（CONNECTION_CHECK_PROMPT。保存先は関所の入口）。1回だけ送り、送り直さない。応答の中身は見ずに捨てる
- 選んだプロファイル（--profile、無ければ active）は「ユーザーが明示して選んだ」扱い
- PC 全体の回数（1分・1時間・1日）に数える。上限に来ていれば送らない。月の上限額・単価は見ない。作業記録は書かない
- 結果に入れるのは、プロファイルの id・名前・形式・モデル、理由の種類、状態コード、待つ秒、上限の種類と数だけ。
  キー・接続先・応答の中身・API のエラーの文は入れない
- custom-http-json のときは「料金を数えません」の通知を付ける（標準エラーに出すのは呼ぶ側）

終了コードの意味: つながった=0／送ったが失敗=1／送らなかった（プロファイルやキーが無い・上限に来た など）=2。
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime

from commandpilot.llm import cli_locate
from commandpilot.llm.gateway import UserChoice, check_connection, cost_notice, endpoint_of
from commandpilot.llm.gateway.connect import (  # noqa: F401 - build_client は写したテストが今までの場所から読む
    ClientFactory,
    ProfileInfo,
    build_client,
    custom_rule_problem,
    keylike_header_rule,
    keylike_name_rule,
    ready_problem,
    wire_rule_problem,
)
from commandpilot.llm.gateway.connection_check import CONNECTION_CHECK_PROMPT  # noqa: F401 - 今までの名前でも読めるように
from commandpilot.llm.gateway.reasons import (  # noqa: F401 - 理由の名前は今までどおりここからも読める
    API_ERROR,
    BAD_RESPONSE,
    CLIENT_UNAVAILABLE,
    CLI_LOGIN,
    CONNECTION_ERROR,
    EMPTY_ANSWER,
    FAILED_REASONS,
    KEY_INVALID,
    KEY_MISSING,
    KEY_VAULT_UNAVAILABLE,
    LIMIT_REACHED,
    MODEL_MISSING,
    NOT_SENT_REASONS,
    OK,
    PROFILE_NOT_FOUND,
    PROFILES_INVALID,
    PROFILES_MISSING,
    SETTING_INVALID,
    USAGE_FILE_BROKEN,
    USAGE_SETTINGS_INVALID,
)
from commandpilot.llm.gateway.reason_texts import CLI_LOGIN_TEXT, CLIENT_UNAVAILABLE_TEXT, reason_sentence  # noqa: F401 - 文は今までどおりここからも読める
from commandpilot.llm.limits_view import ProfileLimitsView, describe_limits, remember_check_result
from commandpilot.settings import llm_keys
from commandpilot.settings.llm_profile_editor import Checks
from commandpilot.settings.llm_profiles import (
    CLI_FORMATS,
    CUSTOM_HTTP_JSON,
    LlmProfile,
    LlmProfilesError,
    default_base_url,
    load_profiles,
    profiles_path,
)
from commandpilot.settings.llm_usage import LlmUsageError, load_llm_usage, usage_settings_path
from commandpilot.settings.paths import Locations
from commandpilot.settings.secret_index import SecretIndex

EXIT_CONNECTED = 0
EXIT_FAILED = 1
EXIT_NOT_SENT = 2


@dataclass(frozen=True)
class CheckResult:
    ok: bool
    sent: bool
    reason: str
    profile: ProfileInfo | None = None
    status_code: int | None = None
    retry_after: int | None = None
    detail: str | None = None  # 標準エラーの通知用（設定の誤りの場所と欄の名前だけ。値は入らない）。JSON には出さない
    limit: str | None = None  # 上限に来たとき：どの上限か（reasons.LIMIT_*）
    limit_value: float | None = None  # 上限の値
    limit_current: float | None = None  # 今の数
    cost_notice: str | None = None  # 料金を数えない接続（custom-http-json）の通知。JSON には出さない
    tokens_reported: bool | None = None  # つながったとき：応答にトークン数があったか（応答の文は持たない）
    remembered: bool | None = None  # つながったとき：確認した結果を llm-usage.toml に覚えられたか（None は覚えようとしていない）
    limits: ProfileLimitsView | None = None  # このプロファイルの上限の表示（選べる縛り方・単価・読める量など。REQ-62）
    notes: tuple[str, ...] = ()  # 確認の結果に添える通知（覚えられなかった・縛り方を選び直してください）。JSON には出さない

    @property
    def exit_code(self) -> int:
        if self.ok:
            return EXIT_CONNECTED
        return EXIT_FAILED if self.sent else EXIT_NOT_SENT


def _not_sent(reason: str, profile: ProfileInfo | None = None, *, detail: str | None = None) -> CheckResult:
    return CheckResult(False, False, reason, profile, detail=detail)


def run_llm_check(
    locations: Locations,
    profile_id: str | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    key_loader=None,
    clock: Callable[[], float] = time.time,
    client_factory: ClientFactory | None = None,
    read_server_context: Callable[[str | None], int | None] | None = None,
) -> CheckResult:
    """llm-profiles.json を読み、指定のプロファイル（無ければ active）で接続を確認する。

    つながったときは、応答にトークン数があったか（と、ローカルのサーバーが返す読める量）を、そのプロファイルの表（llm-usage.toml）に覚える。
    """
    try:
        profiles = load_profiles(profiles_path(locations))
    except LlmProfilesError as exc:
        return CheckResult(False, False, PROFILES_INVALID, None, detail=str(exc))
    if profiles is None:
        return _not_sent(PROFILES_MISSING)
    profile = profiles.active_profile if profile_id is None else profiles.get(profile_id)
    if profile is None:
        return _not_sent(PROFILE_NOT_FOUND)
    notice = cost_notice(profile)
    try:
        settings = load_llm_usage(usage_settings_path(locations))
    except LlmUsageError as exc:
        return CheckResult(
            False,
            False,
            USAGE_SETTINGS_INVALID,
            ProfileInfo(profile.id, profile.name, profile.api_format, profile.model),
            detail=str(exc),
            cost_notice=notice,
        )

    outcome = check_connection(
        profile,
        permission=UserChoice(profile.id),  # ユーザーが明示して選んだ（--profile、または今使う設定）
        data_dir=locations.data_dir,
        settings=settings,
        environ=environ if environ is not None else os.environ,
        key_loader=key_loader,
        index=SecretIndex.beside(profiles_path(locations)),
        clock=clock,
        client_factory=client_factory,
        read_server_context=read_server_context,
    )
    limit = outcome.limit

    # つながったときだけ、確認した結果（トークン数が返ったか・サーバーから分かった読める量）を覚える。応答の文は残さない
    remembered: bool | None = None
    notes: list[str] = []
    if outcome.ok and outcome.tokens_reported is not None:
        remembered = remember_check_result(
            locations,
            profile.id,
            tokens_reported=outcome.tokens_reported,
            server_context=outcome.server_context_tokens,
            queried=outcome.server_context_queried,
        )
        if not remembered:
            notes.append(REMEMBER_FAILED_NOTE)
        else:
            try:
                settings = load_llm_usage(usage_settings_path(locations))
            except LlmUsageError:
                pass
    view = _view_of(locations, profile, settings)
    if view is not None and view.problem is not None and outcome.ok:
        notes.append(RESELECT_NOTE)
    return CheckResult(
        outcome.ok,
        outcome.sent,
        outcome.reason,
        outcome.profile,
        status_code=outcome.status_code,
        retry_after=outcome.retry_after,
        detail=outcome.detail,
        limit=None if limit is None else limit.limit,
        limit_value=None if limit is None else limit.value,
        limit_current=None if limit is None else limit.current,
        cost_notice=notice,
        tokens_reported=outcome.tokens_reported if outcome.ok else None,
        remembered=remembered,
        limits=view,
        notes=tuple(notes),
    )


REMEMBER_FAILED_NOTE = "確認した結果（トークン数を取得できるか）を保存できませんでした（llm-usage.toml に書き込めませんでした）"
RESELECT_NOTE = "選択中の上限の種類は現在使用できません。設定ダイアログの AI タブで選び直してください（自動では変更していません）"


def _view_of(locations: Locations, profile: LlmProfile, settings) -> ProfileLimitsView | None:  # noqa: ANN001
    try:
        return describe_limits(locations, profile, settings)
    except Exception:  # noqa: BLE001 - 上限の表示を作れなくても、接続の確認の結果は返す
        return None


# --- 画面の「AI 接続テスト」（REQ-57 A-4。設定の窓の「AI」タブ）---
# 中身は上の run_llm_check と同じ関所の入口（固定の1行を1回だけ送る・再試行しない・PC 全体の回数に数える・応答の中身は捨てる・
# 作業記録は書かない・ユーザーが明示して選んだプロファイルとして扱う）。ここに足すのは、送る前の確認の中身と、結果の行の文だけ。

CONNECTION_CHECK_TITLE = "AI 接続テスト"
CHECK_SENDING = "送信中…"
CHECK_DECLINED = "送信しませんでした"
CHECK_SEND = "送信する"
CHECK_DONT_SEND = "送信しない"


def profile_checks() -> Checks:
    """画面の「保存」の確認と、プロファイルの書き出し・取り込みに差し込む検査（接続のパーツの検査をそのまま使う）。"""
    return Checks(
        wire=wire_rule_problem,
        custom=custom_rule_problem,
        keylike_name=keylike_name_rule,
        keylike_header=keylike_header_rule,
    )


@dataclass(frozen=True)
class CheckPlan:
    """送る前の確認。送れるなら ``confirm`` に確認の文（複数行）、送らないなら ``refused`` に理由の文。キーの値は入らない。"""

    profile_id: str
    profile_name: str = ""
    confirm: str = ""
    refused: str | None = None


def _key_source(profile: LlmProfile, platform: str | None) -> str:
    """キーの読み元の名前（値は出さない）。読み元は OS の認証情報ストアの1つだけ（ADR-0005 決定5）。"""
    if profile.api_format in CLI_FORMATS:
        return "使用しません（CLI のログイン）"
    custom = profile.custom
    if profile.api_format == CUSTOM_HTTP_JSON and custom is not None and custom.auth == "none":
        return "使用しません（認証なし）"
    return llm_keys.store_name(platform)


def _destination(profile: LlmProfile) -> str:
    if profile.api_format in CLI_FORMATS or profile.api_format == CUSTOM_HTTP_JSON:
        return endpoint_of(profile)
    if profile.base_url:
        return profile.base_url
    default = default_base_url(profile.api_format)
    return f"既定（{default}）" if default else ""


def confirm_lines(profile: LlmProfile, *, platform: str | None = None) -> list[str]:
    """送る前の確認に出す行（接続先・モデル・送る文・キーの読み元・料金がかかることがある・1回だけ送ること）。"""
    model = profile.model or ("CLI の既定のモデル" if profile.api_format in CLI_FORMATS else "（未設定）")
    return [
        f"{CONNECTION_CHECK_TITLE}: 次の内容で LLM に短い文を送信します",
        f"接続先: {_destination(profile)}",
        f"モデル: {model}",
        f"送る文: {CONNECTION_CHECK_PROMPT}",
        f"キーの読み元: {_key_source(profile, platform)}（キーの値は表示しません）",
        "ごく少額ですが料金がかかることがあります",
        "1回だけ送信し、自動の再試行はしません。結果は保存しません",
    ]


def _placeholder(profile: LlmProfile) -> bool:
    url = profile.base_url or ""
    return "<" in url or ">" in url


def prepare_check(
    locations: Locations,
    profile_id: str,
    *,
    key_loader=None,
    platform: str | None = None,
) -> CheckPlan:
    """送る前の準備。プロファイルを読み直し、送れるか（モデル・送り方の決まり・キー）を確認して、確認の文を作る。

    送れないときは ``refused`` に理由の文（送信していません）を返す。何も送らず、回数にも数えない。
    """
    try:
        profiles = load_profiles(profiles_path(locations))
    except LlmProfilesError as exc:
        return CheckPlan(profile_id, refused=f"設定を読み込めません:{exc}。送信していません")
    if profiles is None:
        return CheckPlan(profile_id, refused=reason_text(PROFILES_MISSING, False))
    profile = profiles.get(profile_id)
    if profile is None:
        return CheckPlan(profile_id, refused=reason_text(PROFILE_NOT_FOUND, False))
    if _placeholder(profile):
        return CheckPlan(profile_id, profile.name, refused="エンドポイントの <リソース名> を書き換えてください。送信していません")
    problem = ready_problem(profile, key_loader=key_loader, index=SecretIndex.beside(profiles_path(locations)))
    if problem is not None:
        return CheckPlan(profile_id, profile.name, refused=reason_text(problem, profile.api_format in CLI_FORMATS, cli_display_name(profile.api_format)))
    return CheckPlan(profile_id, profile.name, confirm="\n".join(confirm_lines(profile, platform=platform)))


_REASON_TEXT = {
    PROFILES_MISSING: "LLM プロファイルがまだありません。送信していません",
    PROFILES_INVALID: "LLM プロファイルのファイルを読み込めません。送信していません",
    PROFILE_NOT_FOUND: "そのプロファイルがありません。送信していません",
    MODEL_MISSING: "モデルが設定されていません。送信していません。このプロファイルの「モデル」にモデル名を入れて「保存」を押してください",
    KEY_MISSING: "API キーがありません。送信していません。「OS の認証情報ストアに保存」でキーを保存してください",
    KEY_VAULT_UNAVAILABLE: "OS の認証情報ストアを利用できません。送信していません",
    KEY_INVALID: "API キーの形式が不正で送信できません（改行・空白などが含まれています）。送信していません。キーを入力し直してください",
    SETTING_INVALID: "送信ポリシーに違反しています（エンドポイント・パラメーター名・カスタム定義などを確認してください）。送信していません",
    CLIENT_UNAVAILABLE: "openai または CLI（Claude Code・Codex）が見つかりません。送信していません",
    USAGE_SETTINGS_INVALID: "llm-usage.toml を読み込めません（上限の設定を読み込めないため送信しませんでした）",
    USAGE_FILE_BROKEN: "呼び出し回数を記録するファイル（llm-usage.json）が破損しているか使用できません。送信していません",
    LIMIT_REACHED: "呼び出し回数の上限に来ました。送信していません",
    "limit_kind_unavailable": "選んだ上限の種類は使用できません（AI タブで選び直してください）。送信していません",
    BAD_RESPONSE: "レスポンスの形式が不正です。エンドポイントと API の形式を確認してください",
    EMPTY_ANSWER: "レスポンスが空でした。モデル名とエンドポイントを確認してください",
    CLI_LOGIN: CLI_LOGIN_TEXT,
}
_CLI_NOT_FOUND = "{name} が見つかりません。設定の AI タブの『CLI のパス』に場所を入れ、［確認］を押してください。送信していません"
_CLI_DEFAULT_NAME = "CLI（Claude Code・Codex）"
_CLI_TIMEOUT = "CLI がタイムアウトまでに終了しなかったため、停止しました"
_CLI_LOGIN = "{name} のログインが無いか、切れています。ターミナルで、Claude Code は `claude auth login`、Codex は `codex login` を実行してログインし直してください"
_CLI_ERROR = "CLI がエラーで終了したか、レスポンスが空でした。モデル名（Claude Code なら sonnet など）と CLI のログインを確認してください"


def human_detail(detail: str) -> str:
    """レポートの「理由」に出る文。理由の名前（client_unavailable・schema_mismatch など）のままなら、人の言葉にする。それ以外の文はそのまま。"""
    return reason_sentence(detail)


def cli_display_name(api_format: str | None) -> str:
    """CLI の形式の表示名（Claude Code CLI・Codex CLI）。知らない形式は両方を並べた名前。"""
    return cli_locate.DISPLAY_NAMES.get(api_format or "", _CLI_DEFAULT_NAME)


def reason_text(reason: str, cli: bool = False, cli_name: str | None = None) -> str:
    """理由の名前を、結果の行の文にする（値は入れない）。cli は CLI の形式か（CLI 向けの文にする）。cli_name は CLI の名前（無ければ両方を並べる）。"""
    if cli:
        if reason == CLIENT_UNAVAILABLE:
            return _CLI_NOT_FOUND.format(name=cli_name or _CLI_DEFAULT_NAME)
        if reason == CONNECTION_ERROR:
            return _CLI_TIMEOUT
        if reason == CLI_LOGIN:
            return _CLI_LOGIN.format(name=cli_name or _CLI_DEFAULT_NAME)
        if reason in (API_ERROR, BAD_RESPONSE, EMPTY_ANSWER):
            return _CLI_ERROR
    return _REASON_TEXT.get(reason, f"送信できませんでした（{reason}）")


def result_text(result: CheckResult, *, cli: bool = False, cli_name: str | None = None) -> str:
    """結果の文（キー・接続先・応答の中身は入れない）。成功は短く、失敗は何が起きたかと次にすること。"""
    if result.ok:
        return "接続できました"
    if result.reason == CONNECTION_ERROR:
        return "エンドポイントに接続できませんでした。ネットワークと、このプロファイルの「エンドポイント」を確認してください" if not cli else reason_text(CONNECTION_ERROR, True)
    if result.reason == API_ERROR:
        if cli:
            return reason_text(API_ERROR, True)
        code = result.status_code
        if code in (401, 403):
            return "キーが受け付けられませんでした。キーが正しいか、そのキーにこのモデルを使う権限があるかを確認してください"
        if code == 404:
            return "モデルまたはエンドポイントが見つかりませんでした（404）。「モデル」と「エンドポイント」を確認してください"
        if code == 429:
            return "呼び出し回数の上限か、支払いの上限に達しています（429）。しばらく待つか、契約と支払いの状態を確認してください"
        where = f"（状態コード {code}）" if code is not None else ""
        return f"エンドポイントがエラーを返しました{where}。しばらく待ってから、もう一度試してください"
    return reason_text(result.reason, cli, cli_name)


def result_line(result: CheckResult, now: datetime, *, cli: bool = False, cli_name: str | None = None) -> str:
    """結果の行：成功は「つながりました（HH:MM）」、失敗は理由の文に時刻を添える。"""
    return f"{result_text(result, cli=cli, cli_name=cli_name)}（{now.strftime('%H:%M')}）"
