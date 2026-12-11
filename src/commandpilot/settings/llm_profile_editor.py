"""設定の窓の「AI」タブの「LLM のプロファイル」欄の決まり（REQ-57 A-1〜A-3。画面の core）。

DriftPilot の設定の「AI プロファイル」タブ（``third_party_src/driftpilot-3eaf224/``）の形・文言・確認の決まりに合わせて、
CommandPilot の構成で書いた（コードは写していない。表と文言を合わせた）。画面は要求を作って結果を描くだけにして、
処理はここに集める（ADR-0004）。

持つもの：
- 形式ごとに出す欄の表（``FORMAT_FIELDS``）・ひな形の10個（``PROFILE_TEMPLATES``）・形式の名前・認証と thinking の選択肢
- 画面の入力欄の文字（``ProfileWireText``）と、プロファイルの値への変換（欄ごとの確認。誤りの文は欄の名前だけで、値は入れない）
- 一覧の行・右の欄の初期値（``profiles_view``。読むだけで、ファイルを作らない）
- 操作：保存・別のプロファイルとして保存・新規作成・複製・削除・既定にする・キーのOS の認証情報ストアへの入れる／消す
- プロファイルの書き出し・取り込みは ``llm_profile_bundle.py``（REQ-91。ここの ``Checks`` を使う）
- 3択の確認が要るか・保存していない変更があるか・削除を断る理由・``http://`` の警告

**書くのはボタンを押したときだけ。** ファイルが無いときは、見せるだけの「既定（まだ保存していません）」を1件出し、最初の保存で
id ``default``・名前「既定」を作る（DriftPilot の create_first と同じ）。

DriftPilot にあって作らないもの：custom の定義の書き出し・読み込み・環境変数のキー（env_suffix の欄と読み元の行）・
config.toml の平文のキーの移し替え。``env_suffix`` はファイルにあれば残すだけ（画面に出さない）。

送り方の決まり（予約された名前・キーらしい名前・custom の定義）は、接続のパーツの検査（``llm/clients``）が持つ。settings は接続のパーツを
import できないので（ADR-0004）、検査は ``Checks`` として外から差し込む（``llm/check.py`` が作る）。
"""

from __future__ import annotations

import itertools
import json
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any, Final

from commandpilot.settings import llm_keys
from commandpilot.settings.llm_keys import KeyDisplay
from commandpilot.settings.secret_index import SecretIndex
from commandpilot.settings.llm_profiles import (
    ANTHROPIC_MESSAGES,
    API_FORMATS,
    AUTH_API_KEY,
    AUTH_BEARER,
    AUTH_HEADERS,
    CHAT_COMPLETIONS,
    CLAUDE_CODE_CLI,
    CLI_EFFORTS,
    CLI_FORMATS,
    CODEX_CLI,
    CUSTOM_HTTP_JSON,
    DEFAULT_PROFILE_ID,
    DEFAULT_PROFILE_NAME,
    RESPONSES,
    THINKING_OFF,
    THINKING_VALUES,
    CustomSetting,
    LlmProfile,
    LlmProfiles,
    LlmProfilesError,
    ThinkingParamSetting,
    WireSetting,
    default_base_url,
    is_limit,
)
from commandpilot.settings import llm_profiles

CUSTOM_AUTHS: Final = ("bearer", "api-key", "x-api-key", "none")  # 接続のパーツ（custom_http.CUSTOM_AUTHS）と同じ。同じであることはテストが確認する

# --- 表（DriftPilot の messages.py・settings_model.py と同じ中身）---

PROFILES_TITLE = "LLM のプロファイル"
PROFILE_UNSAVED_DEFAULT = "既定（まだ保存していません）"
PROFILE_MARK_IN_USE = "既定"
PROFILE_MARK_NO_KEY = "キー未設定"
PROFILE_ALREADY_IN_USE = "既定です"
PROFILE_EDIT_TITLE = "選んだプロファイル"
PROFILE_KEY_BOX = "このプロファイルの API キー"
PROFILE_DISCARD_CHANGES = "保存していない変更があります。変更を捨てて、別のプロファイルを選びますか？"
PROFILE_SAVE_FIRST = "保存していない変更があります。先に「保存」を押してください"
PROFILE_SAVE_AS_NEW = "新しいプロファイルとして保存"
PROFILE_OVERWRITE = "書き換える"
CLI_LOGIN_NOTE = "この形式は CLI のログインを使います。キーは使いません"
CODEX_CONFIG_NOTE = "ユーザーの ~/.codex/config.toml は読み込みません。送信先は Codex CLI のログイン時の既定です"
STORAGE_NOTE = "LLM のプロファイルは、保存モードにかかわらず設定フォルダの llm-profiles.json に保存します（API キーは OS の認証情報ストア）"

API_FORMAT_SHORT: Final = {
    CHAT_COMPLETIONS: "OpenAI 互換",
    RESPONSES: "OpenAI Responses",
    ANTHROPIC_MESSAGES: "Claude",
    CUSTOM_HTTP_JSON: "カスタム HTTP JSON",
    CODEX_CLI: "Codex CLI",
    CLAUDE_CODE_CLI: "Claude Code CLI",
}
API_FORMAT_CHOICE: Final = {
    CHAT_COMPLETIONS: "OpenAI 互換",
    RESPONSES: "OpenAI Responses",
    ANTHROPIC_MESSAGES: "Claude（Anthropic Messages）",
    CUSTOM_HTTP_JSON: "カスタム HTTP JSON",
    CODEX_CLI: "Codex CLI",
    CLAUDE_CODE_CLI: "Claude Code CLI",
}
AUTH_HEADER_CHOICE: Final = {"bearer": "Authorization: Bearer", "api-key": "api-key（Azure OpenAI）"}
THINKING_CHOICE: Final = {"off": "OFF", "on": "ON"}
CUSTOM_AUTH_CHOICE: Final = {
    "bearer": "Authorization: Bearer",
    "api-key": "api-key",
    "x-api-key": "x-api-key",
    "none": "なし（キーを送信しない）",
}
PROFILE_TEMPLATE_LABEL: Final = {
    "openai": "OpenAI",
    "openai-responses": "OpenAI Responses",
    "azure-openai": "Azure OpenAI",
    "anthropic": "Claude（Anthropic）",
    "qwen": "Qwen",
    "deepseek": "DeepSeek",
    "local": "ローカル AI",
    "codex-cli": "Codex CLI",
    "claude-code-cli": "Claude Code CLI",
    "custom": "独自 API",
}
AZURE_BASE_URL_EXAMPLE: Final = "https://<リソース名>.openai.azure.com/openai/v1"
CLI_EFFORT_DEFAULT_LABEL: Final = "既定（指定を付けない）"

FORMAT_CHOICES: list[tuple[str, str]] = [(f, API_FORMAT_CHOICE[f]) for f in API_FORMATS]
AUTH_CHOICES: list[tuple[str, str]] = [(v, AUTH_HEADER_CHOICE[v]) for v in AUTH_HEADERS]
THINKING_CHOICES: list[tuple[str, str]] = [(v, THINKING_CHOICE[v]) for v in THINKING_VALUES]
CUSTOM_AUTH_CHOICES: list[tuple[str, str]] = [(v, CUSTOM_AUTH_CHOICE[v]) for v in CUSTOM_AUTHS]

# 形式ごとに出す欄（画面はこの表どおりに出し入れするだけ。DriftPilot の FORMAT_FIELDS と同じ。
# DriftPilot の custom_file（定義の書き出し・読み込み）は CommandPilot では作らないので、表に入れない）。
# 「api_key」はキーの枠の全体。CLI の2形式は接続先・送り方の欄・キーの枠を出さず、CLI の場所・時間の上限・Thinking の深さと、
# 枠のあった場所に CLI のログインの注記（cli_login_note）を出す
_OPENAI_FIELDS = ("base_url", "auth_header", "max_output_tokens", "max_tokens_name", "thinking", "query", "api_key")
CUSTOM_TEXT_FIELDS = ("custom_url", "custom_auth", "custom_headers", "custom_body", "answer_path")
CLI_TEXT_FIELDS = ("cli_path", "timeout_seconds", "cli_effort")
FORMAT_FIELDS: Final[dict[str, tuple[str, ...]]] = {
    CHAT_COMPLETIONS: _OPENAI_FIELDS,
    RESPONSES: _OPENAI_FIELDS,
    ANTHROPIC_MESSAGES: ("base_url", "max_output_tokens", "thinking", "api_key"),
    CUSTOM_HTTP_JSON: (*CUSTOM_TEXT_FIELDS, "max_output_tokens", "api_key"),
    CODEX_CLI: (*CLI_TEXT_FIELDS, "codex_note", "cli_login_note"),
    CLAUDE_CODE_CLI: (*CLI_TEXT_FIELDS, "cli_login_note"),
}


@dataclass(frozen=True)
class ProfileTemplate:
    """プロファイルのひな形。足すときに展開した値を保存する（後から個々の値を変えられる）。"""

    api_format: str
    base_url: str | None
    auth_header: str = AUTH_BEARER
    wire: WireSetting = WireSetting()


PROFILE_TEMPLATES: Final[dict[str, ProfileTemplate]] = {
    "openai": ProfileTemplate(CHAT_COMPLETIONS, "https://api.openai.com/v1"),
    "openai-responses": ProfileTemplate(RESPONSES, "https://api.openai.com/v1"),
    "azure-openai": ProfileTemplate(CHAT_COMPLETIONS, AZURE_BASE_URL_EXAMPLE, AUTH_API_KEY),
    "anthropic": ProfileTemplate(ANTHROPIC_MESSAGES, "https://api.anthropic.com"),
    "qwen": ProfileTemplate(
        CHAT_COMPLETIONS,
        "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
        wire=WireSetting(max_tokens_name="max_tokens", thinking_param=ThinkingParamSetting("enable_thinking", True, False)),
    ),
    "deepseek": ProfileTemplate(
        CHAT_COMPLETIONS,
        "https://api.deepseek.com",
        wire=WireSetting(
            max_tokens_name="max_tokens",
            thinking_param=ThinkingParamSetting("thinking", {"type": "enabled"}, {"type": "disabled"}),
        ),
    ),
    "local": ProfileTemplate(CHAT_COMPLETIONS, "http://localhost:11434/v1"),
    "codex-cli": ProfileTemplate(CODEX_CLI, None),
    "claude-code-cli": ProfileTemplate(CLAUDE_CODE_CLI, None),
    "custom": ProfileTemplate(CHAT_COMPLETIONS, None),  # 名前も「新しいプロファイル」のまま
}
DEFAULT_TEMPLATE: Final = "custom"
TEMPLATE_CHOICES: list[tuple[str, str]] = [(key, PROFILE_TEMPLATE_LABEL[key]) for key in PROFILE_TEMPLATES]

# 送り方の欄の名前（誤りの文に使う。値は入れない）
FIELD_MAX_TOKENS = "最大出力トークン数"
FIELD_MAX_TOKENS_NAME = "最大トークンのパラメーター名"
FIELD_THINKING_NAME = "パラメーター名"
FIELD_THINKING_ON = "ON の値（JSON）"
FIELD_THINKING_OFF = "OFF の値（JSON）"
FIELD_QUERY = "クエリパラメーター"
FIELD_BASE_URL = "エンドポイント"
FIELD_TIMEOUT = "タイムアウト（秒）"
FIELD_CUSTOM_URL = "リクエスト URL"
FIELD_CUSTOM_HEADERS = "固定ヘッダー"
FIELD_CUSTOM_BODY = "リクエストボディ"
FIELD_ANSWER_PATH = "レスポンスの取得パス"
FIELD_AUTH = "認証"
_NOT_SAVED = "保存していません"


# --- 文言（DriftPilot の messages.py に合わせる。値は入れない）---


def profile_name_empty() -> str:
    return f"名前を入れてください。{_NOT_SAVED}"


def profile_name_taken(name: str) -> str:
    return f"「{name}」という名前のプロファイルは既にあります（大文字・小文字は区別しません）。{_NOT_SAVED}"


def profile_saved(name: str) -> str:
    return f"プロファイル「{name}」を保存しました"


def profile_added(name: str) -> str:
    return f"プロファイル「{name}」を追加しました。名前・形式・モデルを入れて「保存」を押してください"


def profile_duplicated(name: str) -> str:
    return f"プロファイル「{name}」を作りました。API キーは写していません"


def profile_deleted(name: str) -> str:
    return f"プロファイル「{name}」を削除しました"


def profile_now_in_use(name: str) -> str:
    return f"「{name}」を既定にしました"


def profile_delete_confirm(name: str, store: str) -> str:
    return f"プロファイル「{name}」を削除しますか？\n{store}に保存した、このプロファイルの API キーも削除します"


def profile_overwrite_confirm(name: str) -> str:
    return f"「{name}」を書き換えますか？"


def profile_delete_in_use() -> str:
    return "既定のプロファイルは削除できません。先に別のプロファイルを選んで［既定にする］を押してください"


def profile_delete_last() -> str:
    return "最後のプロファイルは削除できません"


def profile_delete_key_failed(name: str, reason: str) -> str:
    return f"プロファイル「{name}」は削除しましたが、API キーをOS の認証情報ストアから削除できませんでした（{reason}）"


def profile_unreadable(error: str) -> str:
    return f"設定を読めません: {error}"


def profile_not_found() -> str:
    return "そのプロファイルがありません（削除されたか、ファイルが書き換えられた可能性があります）。一覧を読み直してください"


def key_target_unknown(error: str) -> str:
    return f"設定を読み込めないため、どのプロファイルの API キーか決められません。OS の認証情報ストアには保存・削除していません（{error}）"


def key_delete_confirm(store: str) -> str:
    return f"{store}に保存した、このプロファイルの API キーを削除しますか？"


def new_profile_name(n: int) -> str:
    return "新しいプロファイル" if n == 1 else f"新しいプロファイル {n}"


def template_profile_name(label: str, n: int) -> str:
    return label if n == 1 else f"{label} {n}"


def copy_profile_name(name: str, n: int) -> str:
    return f"{name} のコピー" if n == 1 else f"{name} のコピー {n}"


def base_url_default_hint(url: str) -> str:
    return f"既定（{url}）"


def base_url_has_extras() -> str:
    return f"{FIELD_BASE_URL}に ? と # は書けません。{FIELD_QUERY}の欄に書いてください。{_NOT_SAVED}"


def model_invalid(problem: str) -> str:
    return f"モデル{problem}。{_NOT_SAVED}"


def base_url_has_spaces() -> str:
    return f"{FIELD_BASE_URL}に空白・タブ・改行・制御文字は書けません。{_NOT_SAVED}"


def base_url_has_credentials() -> str:
    return f"{FIELD_BASE_URL}にユーザー名やパスワードは書けません（キーはOS の認証情報ストアに保存してください）。{_NOT_SAVED}"


def wire_max_tokens_invalid() -> str:
    return f"{FIELD_MAX_TOKENS}は 1 以上の整数にしてください（空欄の場合は送信しません）。{_NOT_SAVED}"


def wire_json_invalid(label: str) -> str:
    return f"thinking の「{label}」を JSON として読めません。{_NOT_SAVED}"


_WIRE_FIELD_LABEL = {
    "wire_names": FIELD_MAX_TOKENS_NAME,
    "thinking_param": f"thinking の{FIELD_THINKING_NAME}",
    "query": f"{FIELD_QUERY}のキー",
}


def wire_reserved(field: str) -> str:
    return f"{_WIRE_FIELD_LABEL[field]}に、予約された名前（model・messages など）は使えません。{_NOT_SAVED}"


def wire_keylike(field: str) -> str:
    return f"{_WIRE_FIELD_LABEL[field]}に、キーらしい名前は書けません。キーはOS の認証情報ストアに保存してください。{_NOT_SAVED}"


def query_line_invalid(number: int) -> str:
    return f"{FIELD_QUERY}の {number} 行目が キー=値 の形ではありません。{_NOT_SAVED}"


def query_key_empty(number: int) -> str:
    return f"{FIELD_QUERY}の {number} 行目のキーが空です。{_NOT_SAVED}"


def query_key_repeated(number: int) -> str:
    return f"{FIELD_QUERY}の {number} 行目のキーは、前の行と同じです。{_NOT_SAVED}"


def cli_timeout_invalid() -> str:
    return f"{FIELD_TIMEOUT}は 1 以上の整数にしてください（空なら既定です）。{_NOT_SAVED}"


def cli_effort_invalid() -> str:
    return f"Thinking（深さ）の値が、この形式で使えるものではありません。{_NOT_SAVED}"


_CUSTOM_PROBLEM_MESSAGE = {
    ("url", "empty"): f"{FIELD_CUSTOM_URL} を入れてください",
    ("url", "fragment"): f"{FIELD_CUSTOM_URL} に # は書けません",
    ("url", "invalid"): f"{FIELD_CUSTOM_URL} に空白や ASCII でない文字は書けません",
    ("url", "scheme"): f"{FIELD_CUSTOM_URL} は https にしてください（http は localhost だけ）",
    ("url", "keylike"): f"{FIELD_CUSTOM_URL} のクエリに、キーらしい名前は書けません。キーはOS の認証情報ストアに保存してください",
    ("auth", "choice"): f"{FIELD_AUTH}の選択が違います",
    ("headers", "line"): "が 名前: 値 の形ではありません",
    ("headers", "name_empty"): "の名前が空です",
    ("headers", "name"): "の名前に使えない文字があります",
    ("headers", "value"): "の値に、改行や ASCII でない文字は書けません",
    ("headers", "repeated"): "の名前は、前の行と同じです（大文字・小文字は区別しません）",
    ("headers", "keylike"): "に、キーらしい名前は書けません。キーは認証を選んでOS の認証情報ストアに保存してください",
    ("headers", "own"): "の名前は CommandPilot が付けるので書けません（Content-Type など）",
    ("body", "json"): f"{FIELD_CUSTOM_BODY}を JSON として読めません",
    ("body", "object"): f"{FIELD_CUSTOM_BODY}は JSON のオブジェクト（{{ }} で囲んだもの）にしてください",
    ("body", "unknown_mark"): (
        f"{FIELD_CUSTOM_BODY}に不明な置換変数があります（{{{{model}}}}・{{{{prompt}}}}・{{{{max_output_tokens}}}} だけ使えます）"
    ),
    ("body", "no_prompt"): f"{FIELD_CUSTOM_BODY}に {{{{prompt}}}} がありません",
    ("answer_path", "empty"): f"{FIELD_ANSWER_PATH}を入れてください",
    ("answer_path", "shape"): f"{FIELD_ANSWER_PATH}は choices.0.message.content の形にしてください",
}


def custom_field_invalid(field: str, kind: str, line: int | None = None) -> str:
    """定義の欄で保存できないときの文（どの欄か・何行目かだけ。値は入れない）。"""
    text = _CUSTOM_PROBLEM_MESSAGE.get((field, kind))
    if field == "headers":
        where = f"{FIELD_CUSTOM_HEADERS}の {line} 行目" if line is not None else FIELD_CUSTOM_HEADERS
        text = where + (text or "の形が違います")
    return f"{text or '定義の形が違います'}。{_NOT_SAVED}"


def profile_row_title(name: str, *, in_use: bool) -> str:
    return ("▶ " if in_use else "   ") + name


def profile_row_detail(format_label: str, *, in_use: bool, has_key: bool) -> str:
    marks = ([PROFILE_MARK_IN_USE] if in_use else []) + ([] if has_key else [PROFILE_MARK_NO_KEY])
    return " · ".join([format_label, *marks])


def profile_row_line(name: str, format_label: str, *, in_use: bool, has_key: bool) -> str:
    marks = ([PROFILE_MARK_IN_USE] if in_use else []) + ([] if has_key else [PROFILE_MARK_NO_KEY])
    head = "▶ " if in_use else "   "
    return f"{head}{name}（{format_label}）" + "".join(f" · {m}" for m in marks)


# --- http:// の警告（ADR-0017 決定4）---

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
HTTP_WARNING = "http:// の接続先です。通信は暗号化されません"
HTTP_REMOTE_NOTE = "このバージョンでは、localhost 以外の http:// には送信しません（接続テストは「送信ポリシー違反」になります）"


def _http_host(url: str) -> str | None:
    text = url.strip()
    if not text.lower().startswith("http://"):
        return None
    try:
        return (urllib.parse.urlsplit(text).hostname or "").lower()
    except ValueError:
        return ""


def http_warning(api_format: str, base_url: str, custom_url: str = "") -> str | None:
    """接続先（custom は送り先の URL）が ``http://`` のときの警告。CLI の形式は接続先を使わないので出さない。"""
    if api_format in CLI_FORMATS:
        return None
    host = _http_host(custom_url if api_format == CUSTOM_HTTP_JSON else base_url)
    if host is None:
        return None
    return HTTP_WARNING if host in _LOOPBACK_HOSTS else f"{HTTP_WARNING}。{HTTP_REMOTE_NOTE}"


# --- 画面の入力欄の文字 ---


def _lines(text: str) -> str:
    """比べるための複数行の欄（前後の空白と空の行は比べない）。"""
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


def json_text(value: Any, indent: int | None = None) -> str:
    return json.dumps(value, ensure_ascii=False, indent=indent)


def _reject_constant(name: str) -> Any:
    raise ValueError(name)


def parse_json_text(text: str) -> tuple[bool, Any]:
    """画面の欄の JSON の文字を値にする（NaN などは断る）。（読めたか, 値）。"""
    try:
        return True, json.loads(text, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return False, None


@dataclass(frozen=True)
class ProfileWireText:
    """送り方・custom の定義・CLI の欄の文字（画面の入力欄のまま）。プロファイルの値への変換は ``parse_*``。"""

    auth_header: str = AUTH_BEARER
    max_output_tokens: str = ""
    max_tokens_name: str = ""
    thinking: str = THINKING_OFF
    thinking_name: str = ""
    thinking_on: str = ""
    thinking_off: str = ""
    query: str = ""
    custom_url: str = ""
    custom_auth: str = AUTH_BEARER
    custom_headers: str = ""
    custom_body: str = ""
    answer_path: str = ""
    cli_path: str = ""
    timeout_seconds: str = ""
    cli_effort: str = ""

    def normalized(self) -> tuple[str, ...]:
        """比べるための形（前後の空白と、クエリの値・固定の見出しの空の行は比べない）。"""
        return (
            self.auth_header,
            self.max_output_tokens.strip(),
            self.max_tokens_name.strip(),
            self.thinking,
            self.thinking_name.strip(),
            self.thinking_on.strip(),
            self.thinking_off.strip(),
            _lines(self.query),
            self.custom_url.strip(),
            self.custom_auth,
            _lines(self.custom_headers),
            self.custom_body.strip(),
            self.answer_path.strip(),
            self.cli_path.strip(),
            self.timeout_seconds.strip(),
            self.cli_effort.strip(),
        )

    def values(self) -> dict[str, str]:
        return {name: getattr(self, name) for name in WIRE_TEXT_FIELDS}


WIRE_TEXT_FIELDS: Final[tuple[str, ...]] = tuple(f.name for f in fields(ProfileWireText))


def wire_text_from(values: Any) -> ProfileWireText:
    """画面から来た表を ``ProfileWireText`` にする（知らない名前は読み飛ばし、文字でない値は空にする）。"""
    if not isinstance(values, dict):
        return ProfileWireText()
    base = ProfileWireText()
    picked = {name: values[name] for name in WIRE_TEXT_FIELDS if isinstance(values.get(name), str)}
    return ProfileWireText(**{name: picked.get(name, getattr(base, name)) for name in WIRE_TEXT_FIELDS})


def _custom_texts(custom: CustomSetting | None) -> dict[str, str]:
    if custom is None:
        return {}
    return {
        "custom_url": custom.url,
        "custom_auth": custom.auth,
        "custom_headers": "\n".join(f"{name}: {value}" for name, value in custom.headers),
        "custom_body": json_text(custom.body, indent=2),
        "answer_path": custom.answer_path,
    }


def wire_text(profile: LlmProfile) -> ProfileWireText:
    """プロファイルの値を欄の文字にする。JSON の値は JSON の文字、クエリの値は1行に1つの キー=値。"""
    wire = profile.wire
    param = wire.thinking_param
    return ProfileWireText(
        **_custom_texts(profile.custom),
        auth_header=profile.auth_header,
        max_output_tokens="" if wire.max_output_tokens is None else str(wire.max_output_tokens),
        max_tokens_name=wire.max_tokens_name or "",
        thinking=wire.thinking,
        thinking_name="" if param is None else param.name,
        thinking_on="" if param is None else json_text(param.on),
        thinking_off="" if param is None else json_text(param.off),
        query="\n".join(f"{key}={value}" for key, value in wire.query),
        cli_path=profile.cli_path or "",
        timeout_seconds="" if profile.timeout_seconds is None else str(profile.timeout_seconds),
        cli_effort=profile.cli_effort or "",
    )


def _parse_limit(text: str) -> int | None:
    value = text.strip()
    if not value.isascii() or not value.isdecimal():
        return None
    number = int(value)
    return number if is_limit(number) else None


def _parse_query(text: str) -> tuple[tuple[str, str], ...] | str:
    pairs: list[tuple[str, str]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        item = line.strip()
        if not item:
            continue
        if "=" not in item:
            return query_line_invalid(number)
        key, value = (part.strip() for part in item.split("=", 1))
        if not key:
            return query_key_empty(number)
        if any(key == seen for seen, _ in pairs):
            return query_key_repeated(number)
        pairs.append((key, value))
    return tuple(pairs)


WireProblem = Callable[[WireSetting], "tuple[str, str] | None"]
CustomProblemOf = Callable[[CustomSetting], "tuple[str, str, int | None] | None"]


@dataclass(frozen=True)
class Checks:
    """送り方・custom の定義の決まりの検査（接続のパーツが持つ。``llm/check.py`` が差し込む）。差し込まなければ検査しない。

    ``keylike_name``・``keylike_header`` は、プロファイルの書き出し・取り込み（REQ-91）が使う「キーらしい名前」「認証らしい見出し」の
    判定。差し込まれていなければ、書き出し・取り込みは判定を飛ばさずに断る。
    """

    wire: WireProblem | None = None
    custom: CustomProblemOf | None = None
    keylike_name: Callable[[str], bool] | None = None
    keylike_header: Callable[[str], bool] | None = None


NO_CHECKS: Final = Checks()


def parse_wire_text(text: ProfileWireText, checks: Checks = NO_CHECKS) -> tuple[str, WireSetting] | str:
    """欄の文字を（認証の見出し, 送り方の値）にする。保存できないときは理由の文（どの欄かだけ。値は入れない）。

    送る上限は空なら送らない。送る名前が空なら thinking の送り方は無し（ON の値・OFF の値は読まない）。
    """
    tokens_text = text.max_output_tokens.strip()
    tokens = _parse_limit(tokens_text) if tokens_text else None
    if tokens_text and tokens is None:
        return wire_max_tokens_invalid()
    if text.thinking not in THINKING_VALUES:
        return f"thinking の選択が違います。{_NOT_SAVED}"
    if text.auth_header not in AUTH_HEADERS:
        return f"{FIELD_AUTH}の選択が違います。{_NOT_SAVED}"
    param = None
    if name := text.thinking_name.strip():
        values = []
        for label, value_text in ((FIELD_THINKING_ON, text.thinking_on), (FIELD_THINKING_OFF, text.thinking_off)):
            ok, value = parse_json_text(value_text.strip())
            if not ok:
                return wire_json_invalid(label)
            values.append(value)
        param = ThinkingParamSetting(name, values[0], values[1])
    query = _parse_query(text.query)
    if isinstance(query, str):
        return query
    wire = WireSetting(
        max_output_tokens=tokens,
        max_tokens_name=text.max_tokens_name.strip() or None,
        thinking=text.thinking,
        thinking_param=param,
        query=query,
    )
    problem = checks.wire(wire) if checks.wire is not None else None
    if problem is not None:
        field, kind = problem
        return wire_reserved(field) if kind == "reserved" else wire_keylike(field)
    return text.auth_header, wire


def parse_custom_text(text: ProfileWireText, checks: Checks = NO_CHECKS) -> CustomSetting | str:
    """定義の欄の文字を定義にする。保存できないときは理由の文（どの欄か・何行目かだけ。値は入れない）。

    固定の見出しは1行に 名前: 値（最初の : で分ける。前後の空白と空の行は無視）。本文は JSON（NaN などは断る）。
    """
    headers: list[tuple[str, str]] = []
    numbers: list[int] = []
    for number, line in enumerate(text.custom_headers.splitlines(), start=1):
        item = line.strip()
        if not item:
            continue
        if ":" not in item:
            return custom_field_invalid("headers", "line", number)
        name, value = (part.strip() for part in item.split(":", 1))
        headers.append((name, value))
        numbers.append(number)
    ok, body = parse_json_text(text.custom_body.strip())
    if not ok:
        return custom_field_invalid("body", "json")
    if text.custom_auth not in CUSTOM_AUTHS:
        return custom_field_invalid("auth", "choice")
    custom = CustomSetting(
        url=text.custom_url.strip(), auth=text.custom_auth, headers=tuple(headers), body=body, answer_path=text.answer_path.strip()
    )
    if not isinstance(body, dict):
        return custom_field_invalid("body", "object")
    problem = checks.custom(custom) if checks.custom is not None else None
    if problem is not None:
        field, kind, index = problem
        line = numbers[index] if index is not None and index < len(numbers) else None
        return custom_field_invalid(field, kind, line)
    return custom


def parse_cli_text(text: ProfileWireText) -> tuple[str | None, int | None] | str:
    """CLI の欄の文字を（CLI の場所, 時間の上限の秒）にする。空はどちらも None（PATH から探す・既定の秒）。"""
    timeout_text = text.timeout_seconds.strip()
    timeout = _parse_limit(timeout_text) if timeout_text else None
    if timeout_text and timeout is None:
        return cli_timeout_invalid()
    return text.cli_path.strip() or None, timeout


def parse_cli_effort_text(text: ProfileWireText, api_format: str) -> tuple[str | None] | str:
    """Thinking の深さの欄の文字を（値,）にする。空は（None,）。CLI でない形式では使わないので（None,）。"""
    if api_format not in CLI_FORMATS:
        return (None,)
    value = text.cli_effort.strip()
    if not value:
        return (None,)
    if value not in CLI_EFFORTS.get(api_format, ()):
        return cli_effort_invalid()
    return (value,)


def cli_effort_choices() -> dict[str, list[dict[str, str]]]:
    """形式ごとの Thinking の深さの選択肢（先頭は空の値の「既定（指定を付けない）」）。"""
    return {
        api_format: [{"value": "", "label": CLI_EFFORT_DEFAULT_LABEL}, *({"value": v, "label": v} for v in values)]
        for api_format, values in CLI_EFFORTS.items()
    }


# --- 一覧と右の欄の初期値 ---


@dataclass(frozen=True)
class ProfileRow:
    """一覧の1行。in_use は既定の印、selected は選んでいるもの（別々に見分ける）。キーは有無だけ。"""

    id: str
    name: str
    format_label: str
    in_use: bool
    has_key: bool
    selected: bool
    line: str
    title: str
    detail: str


@dataclass(frozen=True)
class ProfileEditor:
    """右の欄の初期値。model・base_url は入力欄の文字（未設定・既定は空）。saved はファイルにあるか。"""

    id: str
    name: str
    api_format: str
    model: str
    base_url: str
    base_url_hint: str
    saved: bool
    in_use: bool
    wire: ProfileWireText = ProfileWireText()


@dataclass(frozen=True)
class ProfileInput:
    """画面に入っている値（保存していないものを含む）。"""

    name: str
    api_format: str
    model: str
    base_url: str
    wire: ProfileWireText = ProfileWireText()


@dataclass(frozen=True)
class ProfilesView:
    """「LLM のプロファイル」欄に出す値。読むだけで作る。キーの値は持たない（状態の文だけ）。"""

    error: str | None
    profiles: tuple[ProfileRow, ...]
    profiles_saved: bool
    active_id: str | None
    selected_id: str | None
    editor: ProfileEditor | None
    key: KeyDisplay | None
    key_note: str
    store_name: str


def _has_key(profile: LlmProfile, loader: Callable[[], Any] | None, index: SecretIndex) -> bool:
    """一覧の「キー未設定」の印を出さないか。控えが「未設定」のときだけ印を出す（保存済みか分からないときは出さない。
    キーは読まない。REQ-69）。"""
    if profile.api_format in CLI_FORMATS:
        return True  # CLI の形式はキーを使わないので「キー未設定」の印を出さない
    return llm_keys.key_display(profile.id, index=index, loader=loader).status != "missing"


def _unsaved_profile() -> LlmProfile:
    return LlmProfile(DEFAULT_PROFILE_ID, DEFAULT_PROFILE_NAME, CHAT_COMPLETIONS)


def profiles_view(
    path: Path,
    *,
    selected: str | None = None,
    key_loader: Callable[[], Any] | None = None,
    platform: str | None = None,
) -> ProfilesView:
    """llm-profiles.json を読み、画面に出す値を作る。読むだけで、ファイルを作らない・書かない。

    selected は一覧で選んでいるプロファイルの id（省いたとき・一覧に無いときは既定のもの）。
    ファイルが無いときは「既定（まだ保存していません）」を1件だけ出す（最初の保存で作る）。
    """
    store = llm_keys.store_name(platform)
    index = SecretIndex.beside(path)  # 表示は控えだけを使い、キーは読まない（REQ-69）
    try:
        loaded = llm_profiles.load_profiles(path)
    except LlmProfilesError as exc:
        return ProfilesView(str(exc), (), False, None, None, None, None, "", store)
    saved = loaded is not None
    items = list(loaded.profiles) if loaded is not None else [_unsaved_profile()]
    active_id = loaded.active if loaded is not None else DEFAULT_PROFILE_ID
    ids = {p.id for p in items}
    selected_id = selected if selected in ids else active_id
    rows: list[ProfileRow] = []
    for p in items:
        has_key = _has_key(p, key_loader, index)
        shown = p.name if saved else PROFILE_UNSAVED_DEFAULT
        label = API_FORMAT_SHORT[p.api_format]
        in_use = p.id == active_id
        rows.append(
            ProfileRow(
                id=p.id,
                name=shown,
                format_label=label,
                in_use=in_use,
                has_key=has_key,
                selected=p.id == selected_id,
                line=profile_row_line(shown, label, in_use=in_use, has_key=has_key),
                title=profile_row_title(shown, in_use=in_use),
                detail=profile_row_detail(label, in_use=in_use, has_key=has_key),
            )
        )
    profile = next(p for p in items if p.id == selected_id)
    editor = ProfileEditor(
        id=profile.id,
        name=profile.name,
        api_format=profile.api_format,
        model=profile.model or "",
        base_url=profile.base_url or "",
        base_url_hint=base_url_hint(profile.api_format),
        saved=saved,
        in_use=selected_id == active_id,
        wire=wire_text(profile),
    )
    return ProfilesView(
        error=None,
        profiles=tuple(rows),
        profiles_saved=saved,
        active_id=active_id,
        selected_id=selected_id,
        editor=editor,
        key=llm_keys.key_display(profile.id, index=index, loader=key_loader),
        key_note=llm_keys.store_note(profile.id, platform),
        store_name=store,
    )


def base_url_hint(api_format: str) -> str:
    """接続先の空欄に薄く出す「既定（<形式ごとの既定の URL>）」。既定の接続先が無い形式（custom・CLI）は空。"""
    url = default_base_url(api_format)
    return base_url_default_hint(url) if url is not None else ""


# --- 変更・確認の判断 ---


def editor_changed(editor: ProfileEditor | None, typed: ProfileInput) -> bool:
    """右の欄に、保存していない変更があるか（前後の空白は比べない）。ファイルが無い見せかけの1件は、変更なしとして扱う。"""
    if editor is None:
        return False
    if (typed.name.strip(), typed.api_format, typed.model.strip(), typed.base_url.strip()) != (
        editor.name,
        editor.api_format,
        editor.model,
        editor.base_url,
    ):
        return True
    return typed.wire.normalized() != editor.wire.normalized()


def overwrite_needs_confirm(editor: ProfileEditor | None, typed: ProfileInput) -> bool:
    """「保存」の前に3択の確認が要るか。保存済みのプロファイルで、名前・形式・接続する先が変わったとき。

    接続する先は形式ごとに決める欄：custom-http-json は送り先の URL、CLI の2形式は CLI の場所、ほかは接続先。
    前後の空白は比べない。名前は大文字・小文字の違いだけでも変更とみなす。ファイルがまだ無いときは要らない。
    """
    if editor is None or not editor.saved:
        return False
    if typed.name.strip() != editor.name or typed.api_format != editor.api_format:
        return True
    if typed.api_format == CUSTOM_HTTP_JSON:
        return typed.wire.custom_url.strip() != editor.wire.custom_url.strip()
    if typed.api_format in CLI_FORMATS:
        return typed.wire.cli_path.strip() != editor.wire.cli_path.strip()
    return typed.base_url.strip() != editor.base_url


def delete_refusal(view: ProfilesView, profile_id: str) -> str | None:
    """「削除…」で確認を出す前に見る。消せないとき（最後の1つ・既定）は理由の文。消せるなら None。"""
    if view.error is not None:
        return profile_unreadable(view.error)
    if not view.profiles_saved or len(view.profiles) <= 1:
        return profile_delete_last()
    if profile_id == view.active_id:
        return profile_delete_in_use()
    return None


def format_fields_of(api_format: str) -> tuple[str, ...]:
    return FORMAT_FIELDS.get(api_format, FORMAT_FIELDS[CHAT_COMPLETIONS])


def key_box_shown(api_format: str) -> bool:
    """キーの欄を出すか。CLI の形式は出さず、「この形式は CLI のログインを使います」を出す。"""
    return "api_key" in format_fields_of(api_format)


# --- 入力の確認と、書く操作 ---


@dataclass(frozen=True)
class ProfileAction:
    """操作の結果。message はユーザーに見せる文（値は入れない）。select_id は操作の後に選ぶもの。"""

    ok: bool
    message: str
    select_id: str | None = None


def _has_url_extras(url: str) -> bool:
    return "?" in url or "#" in url


def _has_url_credentials(url: str) -> bool:
    try:
        return "@" in urllib.parse.urlsplit(url).netloc
    except ValueError:
        return False


def parse_input(inp: ProfileInput, checks: Checks = NO_CHECKS) -> dict[str, Any] | str:
    """「保存」の欄の確認（ファイルを読まずにできる分）。書く値か、保存できない理由の文。"""
    if not inp.name.strip():
        return profile_name_empty()
    if inp.api_format not in API_FORMATS:
        return f"API の形式の選択が違います。{_NOT_SAVED}"
    if (problem := llm_profiles.model_problem(inp.api_format, inp.model.strip())) is not None:
        return model_invalid(problem)
    url = inp.base_url.strip()
    if llm_profiles.has_unsafe_url_chars(url):
        return base_url_has_spaces()
    if _has_url_extras(url):
        return base_url_has_extras()
    if _has_url_credentials(url):
        return base_url_has_credentials()
    parsed = parse_wire_text(inp.wire, checks)
    if isinstance(parsed, str):
        return parsed
    effort = parse_cli_effort_text(inp.wire, inp.api_format)
    if isinstance(effort, str):
        return effort
    send: dict[str, Any] = {"auth_header": parsed[0], "wire": parsed[1], "cli_effort": effort[0]}
    if inp.api_format == CUSTOM_HTTP_JSON:
        custom = parse_custom_text(inp.wire, checks)
        if isinstance(custom, str):
            return custom
        send["custom"] = custom
    if inp.api_format in CLI_FORMATS:
        cli = parse_cli_text(inp.wire)
        if isinstance(cli, str):
            return cli
        send["cli_path"], send["timeout_seconds"] = cli
    return send


def _find(profiles: LlmProfiles | None, name: str) -> LlmProfile | None:
    key = name.strip().casefold()
    return next((p for p in profiles.profiles if p.name.strip().casefold() == key), None) if profiles is not None else None


def _free_name(profiles: LlmProfiles, make: Callable[[int], str]) -> str:
    return next(make(n) for n in itertools.count(1) if _find(profiles, make(n)) is None)


def input_problem(path: Path, profile_id: str, inp: ProfileInput, checks: Checks = NO_CHECKS) -> str | None:
    """「保存」で断る理由（ファイルには書かない）。保存できる形なら None（3択の確認を出す前に、入力の誤りを先に通知する）。"""
    send = parse_input(inp, checks)
    if isinstance(send, str):
        return send
    try:
        current = llm_profiles.load_profiles(path)
    except LlmProfilesError as exc:
        return str(exc)
    other = _find(current, inp.name.strip())
    if other is not None and other.id != profile_id:
        return profile_name_taken(inp.name.strip())
    return None


def _model_value(model: str) -> str | None:
    return model.strip() or None


def save_selected(path: Path, profile_id: str, inp: ProfileInput, checks: Checks = NO_CHECKS) -> ProfileAction:
    """「保存」。空の名前と重なる名前は、何も書かずに断る。空のモデルは未設定、空の接続先は既定。

    custom の定義は形式が custom-http-json のときだけ、CLI の欄は CLI の形式のときだけ書く（ほかの形式ではファイルのまま残す）。
    """
    send = parse_input(inp, checks)
    if isinstance(send, str):
        return ProfileAction(False, send, profile_id)
    name = inp.name.strip()
    try:
        with llm_profiles.profiles_locked(path):
            current = llm_profiles.load_profiles(path)
            other = _find(current, name)
            if other is not None and other.id != profile_id:
                return ProfileAction(False, profile_name_taken(name), profile_id)
            if current is None and profile_id != DEFAULT_PROFILE_ID:
                return ProfileAction(False, profile_not_found(), profile_id)
            if current is not None and current.get(profile_id) is None:
                return ProfileAction(False, profile_not_found(), profile_id)
            llm_profiles.ensure_saved(path)
            profile = llm_profiles.update_profile(
                path,
                profile_id,
                name=name,
                api_format=inp.api_format,
                model=_model_value(inp.model),
                base_url=inp.base_url.strip() or None,
                **send,
            )
    except LlmProfilesError as exc:
        return ProfileAction(False, str(exc), profile_id)
    return ProfileAction(True, profile_saved(profile.name), profile.id)


def _note_new_profile_has_no_key(path: Path, profile: LlmProfile) -> None:
    """足した・複製した新しいプロファイル（id は新しく作る）に、キーがあるはずは無い。キーは読まずに、控えへ「未設定」を書く（REQ-69。
    「分からない」は、この版より前に保存した鍵があるかもしれないとき＝既定の default だけ）。CLI の形式はキーを使わないので書かない。"""
    if profile.api_format not in CLI_FORMATS:
        SecretIndex.beside(path).record_missing(llm_keys.service_name(profile.id), llm_keys.USERNAME)


def note_new_profile_has_no_key(path: Path, profile: LlmProfile) -> None:
    """取り込んだ新しいプロファイル（REQ-91）の控えに「未設定」を書く（新規作成・複製と同じ。キーは読まず、OS の保管庫に触らない）。"""
    _note_new_profile_has_no_key(path, profile)


def save_as_new(path: Path, source_id: str, inp: ProfileInput, checks: Checks = NO_CHECKS) -> ProfileAction:
    """3択の「新しいプロファイルとして保存」。入れた値だけで、新しい id のプロファイルを足す。

    元のプロファイル（source_id）とそのキーは変えない。キーは写さない（OS の認証情報ストアに触らない）。
    名前が元のプロファイルと同じときは「<名前> のコピー」（重なれば番号を付ける）。ほかのプロファイルと重なるときは断る。
    """
    send = parse_input(inp, checks)
    if isinstance(send, str):
        return ProfileAction(False, send, source_id)
    name = inp.name.strip()
    try:
        with llm_profiles.profiles_locked(path):
            current = llm_profiles.load_profiles(path)
            if current is None and source_id != DEFAULT_PROFILE_ID:
                return ProfileAction(False, profile_not_found(), source_id)
            profiles = llm_profiles.ensure_saved(path)
            other = _find(profiles, name)
            if other is not None and other.id != source_id:
                return ProfileAction(False, profile_name_taken(name), source_id)
            if other is not None:
                typed = name
                name = _free_name(profiles, lambda n: copy_profile_name(typed, n))
            profile = llm_profiles.add_profile(
                path,
                name=name,
                api_format=inp.api_format,
                model=_model_value(inp.model),
                base_url=inp.base_url.strip() or None,
                **send,
            )
    except LlmProfilesError as exc:
        return ProfileAction(False, str(exc), source_id)
    _note_new_profile_has_no_key(path, profile)
    return ProfileAction(True, profile_saved(profile.name), profile.id)


def add_new_profile(path: Path, template: str = DEFAULT_TEMPLATE) -> ProfileAction:
    """「新規作成」。選んだひな形の値を展開して、モデル未設定の1件を足す。知らないひな形は断る。

    名前はひな形の表示名（重なれば番号を付ける）。「独自 API」（既定）だけは「新しいプロファイル」「新しいプロファイル N」。
    """
    chosen = PROFILE_TEMPLATES.get(template)
    if chosen is None:
        return ProfileAction(False, "ひな形の種類が違います")
    if template == DEFAULT_TEMPLATE:
        make_name: Callable[[int], str] = new_profile_name
    else:
        label = PROFILE_TEMPLATE_LABEL[template]

        def make_name(n: int) -> str:
            return template_profile_name(label, n)

    try:
        with llm_profiles.profiles_locked(path):
            profiles = llm_profiles.ensure_saved(path)
            profile = llm_profiles.add_profile(
                path,
                name=_free_name(profiles, make_name),
                api_format=chosen.api_format,
                base_url=chosen.base_url,
                auth_header=chosen.auth_header,
                wire=chosen.wire,
            )
    except LlmProfilesError as exc:
        return ProfileAction(False, str(exc))
    _note_new_profile_has_no_key(path, profile)
    return ProfileAction(True, profile_added(profile.name), profile.id)


def duplicate_selected(path: Path, profile_id: str) -> ProfileAction:
    """「複製」。「<名前> のコピー」で形式・モデル・接続先などを写す。キーと env_suffix は写さない。"""
    try:
        with llm_profiles.profiles_locked(path):
            current = llm_profiles.load_profiles(path)
            if current is None and profile_id != DEFAULT_PROFILE_ID:
                return ProfileAction(False, profile_not_found(), profile_id)
            profiles = llm_profiles.ensure_saved(path)
            source = profiles.get(profile_id)
            if source is None:
                return ProfileAction(False, profile_not_found(), profile_id)
            name = _free_name(profiles, lambda n: copy_profile_name(source.name, n))
            profile = llm_profiles.duplicate_profile(path, profile_id, name=name)
    except LlmProfilesError as exc:
        return ProfileAction(False, str(exc), profile_id)
    _note_new_profile_has_no_key(path, profile)  # キーは写さない
    return ProfileAction(True, profile_duplicated(profile.name), profile.id)


def delete_selected(
    path: Path,
    profile_id: str,
    *,
    key_loader: Callable[[], Any] | None = None,
    platform: str | None = None,
) -> ProfileAction:
    """「削除」（確認の後）。プロファイルを消し、そのキーもOS の認証情報ストアから消す。キーを消せなかったときは、その理由を添える。"""
    try:
        with llm_profiles.profiles_locked(path):
            profiles = llm_profiles.load_profiles(path)
            if profiles is None or len(profiles.profiles) == 1:
                return ProfileAction(False, profile_delete_last(), profile_id)
            target = profiles.get(profile_id)
            if target is None:
                return ProfileAction(False, profile_not_found(), profile_id)
            if profile_id == profiles.active:
                return ProfileAction(False, profile_delete_in_use(), profile_id)
            llm_profiles.delete_profile(path, profile_id)
    except LlmProfilesError as exc:
        return ProfileAction(False, str(exc), profile_id)
    index = SecretIndex.beside(path)
    result = llm_keys.delete_api_key(profile_id, loader=key_loader, platform=platform, index=index)
    if not result.ok:
        return ProfileAction(False, profile_delete_key_failed(target.name, result.message), profiles.active)
    index.forget(llm_keys.service_name(profile_id), llm_keys.USERNAME)  # プロファイルごと消すので、控えの項目も残さない
    return ProfileAction(True, profile_deleted(target.name), profiles.active)


def use_selected(path: Path, profile_id: str) -> ProfileAction:
    """［既定にする］。もう既定のものなら「既定です」と言うだけで書かない（保存の値 active は変えない）。"""
    try:
        with llm_profiles.profiles_locked(path):
            profiles = llm_profiles.load_profiles(path)
            if profiles is None:
                if profile_id != DEFAULT_PROFILE_ID:
                    return ProfileAction(False, profile_not_found(), profile_id)
                return ProfileAction(True, PROFILE_ALREADY_IN_USE, profile_id)
            target = profiles.get(profile_id)
            if target is None:
                return ProfileAction(False, profile_not_found(), profile_id)
            if profile_id == profiles.active:
                return ProfileAction(True, PROFILE_ALREADY_IN_USE, profile_id)
            llm_profiles.set_active(path, profile_id)
    except LlmProfilesError as exc:
        return ProfileAction(False, str(exc), profile_id)
    return ProfileAction(True, profile_now_in_use(target.name), profile_id)


# --- キー（OS の認証情報ストアだけに書く。llm-profiles.json は書かない）---


def key_replace_confirm(path: Path, profile_id: str, *, key_loader: Callable[[], Any] | None = None) -> str | None:
    """「OS の認証情報ストアに保存」の前に見る。そのプロファイルにもうキーがあれば、置き換えの確認の文（末尾4文字だけ入れる）。無ければ None。
    控えだけを見る（キーは読まない。REQ-69）。保存済みか分からないときは、「保存されている場合は置き換えます」の確認の文。"""
    display = llm_keys.key_display(profile_id, index=SecretIndex.beside(path), loader=key_loader)
    if not (display.saved or display.unknown):
        return None
    name = PROFILE_UNSAVED_DEFAULT
    try:
        found = llm_profiles.load_profiles(path)
    except LlmProfilesError:
        found = None
    if found is not None:
        profile = found.get(profile_id)
        name = profile.name if profile is not None else name
    else:
        name = DEFAULT_PROFILE_NAME
    return llm_keys.replace_confirm_text(name, display)


def profile_exists(path: Path, profile_id: str) -> bool:
    """キーを入れる・消す相手のプロファイルがあるか（ファイルが無いときは見せかけの ``default`` だけ）。"""
    try:
        found = llm_profiles.load_profiles(path)
    except LlmProfilesError:
        return False
    if found is None:
        return profile_id == DEFAULT_PROFILE_ID
    return found.get(profile_id) is not None
