"""LLM の接続のプロファイル（llm-profiles.json）を読む（ADR-0018 決定2・ADR-0005）。

形は DriftPilot の llm-profiles.json と同じ。欄は足さない。コードは DriftPilot から写さず、形だけを合わせて自分で書いた
（ADR-0003。DriftPilot の ``llm_profiles.py`` は形の参考）。置き場所は設定のフォルダの直下。

読む口（``load_profiles``）と、書く口（REQ-57。設定の窓の「AI」タブが使う。作る・直す・複製・消す・使用中にする）を持つ。
キーはこのファイルに入れない（OS の資格情報保管。``llm_keys.py``）。

書く口の決まり（DriftPilot の書き方に合わせた）：
- 書くたびにファイルを読み直してから直す。ファイル全体を生の JSON の表のまま扱うので、知らない欄（一番外・各プロファイルの中）は消さない。
  ``env_suffix``（画面に出さない欄）もファイルにあれば残す
- 同じフォルダの一時ファイルに書き、fsync してから置き換える。UTF-8・改行 ``\n``・字下げ 2。途中で落ちても元のファイルは残る
- 省ける欄は既定と違うときだけ書く。``model`` が未設定なら ``""``
- 書く前に、読むときと同じ決まりで全体を確かめる（名前・上限・接続先など）。誤りの文は場所と欄の名前だけ
- 読んで・直して・書くまでを、プロセスをまたぐロック（``profiles_locked``。settings/file_lock）で囲み、別の窓・CLI と同時に書かない
- 覚え方（REQ-33。②③）にかかわらず、いつも設定のフォルダのこのファイルに読み書きする（決定者の回答 2026-11-21。キーは入らない）

決まり（DriftPilot と同じ）:
- ``schema_version`` は 1。``profiles`` は1件以上。``active`` は ``profiles`` の中の id
- 形式は6つの名前だけ。id・名前（大文字小文字と前後の空白を無視）・env_suffix の重複は断る
- 接続先に ``?`` ``#``、利用者名・パスワードがあれば断る。``cli_effort`` は CLI の2形式の一覧の中だけ
- ``env_suffix``（DriftPilot ではキーを環境変数から読むための欄）は、形（英大文字・数字・``_`` の 1〜40 文字）だけ確かめて受け入れる。
  CommandPilot は環境変数からキーを読まない（キーの入口は OS の資格情報保管の1つだけ。ADR-0005 決定5）
- 知らない欄は読み飛ばす

送り方の細かい決まり（予約された名前・キーらしい名前・custom の定義）は、送る前に ``llm/check.py`` が接続の部品の検査で確かめる
（settings は接続の部品を import できない。ADR-0004）。ここでは欄の型と形だけを確かめる。

誤りの文は場所（ファイル・``profiles[番号]``・欄の名前）だけで、ファイルの中の値は入れない。
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import unicodedata
import urllib.parse
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from commandpilot.settings import file_lock
from commandpilot.settings.paths import Locations

PROFILES_NAME = "llm-profiles.json"
SCHEMA_VERSION = 1
DEFAULT_PROFILE_ID = "default"
DEFAULT_PROFILE_NAME = "既定"  # ファイルが無いときの最初の保存で作るプロファイルの名前（DriftPilot の create_first と同じ）

# 接続の部品（llm/clients）と同じ値。settings は clients を import できないので、同じ値をここに持つ。
# 同じであることは tests/test_llm_profiles.py が確かめる。
CHAT_COMPLETIONS = "chat-completions"
RESPONSES = "responses"
ANTHROPIC_MESSAGES = "anthropic-messages"
CUSTOM_HTTP_JSON = "custom-http-json"
CODEX_CLI = "codex-cli"
CLAUDE_CODE_CLI = "claude-code-cli"
API_FORMATS = (CHAT_COMPLETIONS, RESPONSES, ANTHROPIC_MESSAGES, CUSTOM_HTTP_JSON, CODEX_CLI, CLAUDE_CODE_CLI)
CLI_FORMATS = (CODEX_CLI, CLAUDE_CODE_CLI)
CLI_EFFORTS: dict[str, tuple[str, ...]] = {
    CLAUDE_CODE_CLI: ("low", "medium", "high", "xhigh", "max"),
    CODEX_CLI: ("low", "medium", "high"),
}
AUTH_BEARER = "bearer"
AUTH_API_KEY = "api-key"
AUTH_HEADERS = (AUTH_BEARER, AUTH_API_KEY)
THINKING_OFF = "off"
THINKING_ON = "on"
THINKING_VALUES = (THINKING_OFF, THINKING_ON)
MAX_OUTPUT_TOKENS = "max_output_tokens"  # wire_names で置き換えられる欄の名前
CUSTOM_FIELDS = ("url", "auth", "headers", "body", "answer_path")

_PROFILE_ID = re.compile(r"[0-9a-f]{32}")
# CLI の形式のモデルの名前に使える文字（2026-12-09）：英数字で始まり、英数字と . _ : / @ [ ] + - だけ（1〜200文字）。
# --model の値として CLI の引数に入る（Windows の .cmd は cmd.exe を通るので、引用符・& | < > ^ % ! や空白・制御文字を入れない。
# - で始まる値を CLI の指定と取り違えさせない）。sonnet・claude-sonnet-4-5[1m]・gpt-5-codex などが通る。
# API の形式（本文の JSON に入るだけ）は、制御文字・表示できない文字だけを断る
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@\[\]+\-]{0,199}")
_ENV_SUFFIX = re.compile(r"[A-Z0-9_]{1,40}")


class LlmProfilesError(Exception):
    """llm-profiles.json が読めない・形が違う。文は場所と欄の名前だけで、ファイルの中の値は入れない。"""


@dataclass(frozen=True)
class ThinkingParamSetting:
    """thinking を送る名前と、ON の値・OFF の値（任意の JSON の値）。"""

    name: str
    on: Any
    off: Any


@dataclass(frozen=True)
class WireSetting:
    """送り方の細かい値（既定値は何も足さない）。接続の部品の WireOptions に写すのは llm/check.py。"""

    max_output_tokens: int | None = None
    max_tokens_name: str | None = None
    thinking: str = THINKING_OFF
    thinking_param: ThinkingParamSetting | None = None
    query: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class CustomSetting:
    """custom-http-json の定義（欄の型だけ確かめたもの）。headers は (名前, 値) の並び（書いた順）。"""

    url: str
    auth: str
    headers: tuple[tuple[str, str], ...]
    body: dict[str, Any]
    answer_path: str


@dataclass(frozen=True)
class LlmProfile:
    """1つの接続の設定。model が None ならモデル未設定。base_url が None なら形式ごとの既定の接続先。

    env_suffix は形だけ確かめて持つ。CommandPilot はこの欄から環境変数を読まない。
    """

    id: str
    name: str
    api_format: str
    model: str | None = None
    base_url: str | None = None
    auth_header: str = AUTH_BEARER
    wire: WireSetting = WireSetting()
    custom: CustomSetting | None = None
    cli_path: str | None = None
    timeout_seconds: int | None = None
    env_suffix: str | None = None
    cli_effort: str | None = None


@dataclass(frozen=True)
class LlmProfiles:
    active: str
    profiles: tuple[LlmProfile, ...]

    def get(self, profile_id: str) -> LlmProfile | None:
        return next((p for p in self.profiles if p.id == profile_id), None)

    @property
    def active_profile(self) -> LlmProfile:
        profile = self.get(self.active)
        assert profile is not None  # 読むときに active が profiles の中にあると確かめてある
        return profile


def profiles_path(locations: Locations) -> Path:
    """llm-profiles.json の場所（設定のフォルダの直下。フォルダは作らない）。"""
    return locations.settings_dir / PROFILES_NAME


def is_profile_id(value: object) -> bool:
    """プロファイルの ID の形：``default``、または 32 文字の小文字の 16 進数。"""
    return isinstance(value, str) and (value == DEFAULT_PROFILE_ID or _PROFILE_ID.fullmatch(value) is not None)


def is_env_suffix(value: object) -> bool:
    """env_suffix の形：英大文字・数字・``_`` の 1〜40 文字（小文字は誤り）。"""
    return isinstance(value, str) and _ENV_SUFFIX.fullmatch(value) is not None


def is_limit(value: object) -> bool:
    """上限の値：1 以上の整数（真偽値は整数として扱わない）。"""
    return type(value) is int and value >= 1


def _name_key(name: str) -> str:
    return name.strip().casefold()


def _choices(values: tuple[str, ...]) -> str:
    return "・".join(values)


def is_safe_model(model: str) -> bool:
    """CLI の形式のモデルの名前に使える文字だけか（英数字で始まり、英数字と . _ : / @ [ ] + - だけ。1〜200文字）。"""
    return isinstance(model, str) and _MODEL.fullmatch(model) is not None


def model_problem(api_format: str, model: str) -> str | None:
    """モデルの名前（前後の空白を除いたもの。空はモデル未設定）が使えない理由の文。使えれば None。

    どの形式も、制御文字（NUL・改行など）と表示できない文字は断る。CLI の形式は is_safe_model の文字だけ。
    """
    if not model:
        return None
    if any(not ch.isprintable() for ch in model):
        return "に制御文字（改行など）は書けません"
    if api_format in CLI_FORMATS and not is_safe_model(model):
        return "は、CLI の形式では英数字で始まり、英数字と . _ : / @ [ ] + - だけの 200 文字までにしてください"
    return None


def has_unsafe_url_chars(url: str) -> bool:
    """接続先の URL に、空白（途中・前後）・タブ・改行・制御文字があるか（要求の行や見出しへ紛れ込ませない）。

    幅の無い空白（U+200B など）は断らない。取り込みの確かめの画面が ⟨U+200B⟩ と見える形で出す。
    """
    return any(ch.isspace() or unicodedata.category(ch) == "Cc" for ch in url)


def _has_url_credentials(base_url: str) -> bool:
    try:
        netloc = urllib.parse.urlsplit(base_url).netloc
    except ValueError:
        return False
    return "@" in netloc


def _wire_of(item: dict[str, Any], where: str) -> WireSetting:
    tokens = item.get("max_output_tokens")
    if tokens is not None and not is_limit(tokens):
        raise LlmProfilesError(f"{where}.max_output_tokens は 1 以上の整数にしてください")
    names = item.get("wire_names", {})
    if (
        not isinstance(names, dict)
        or set(names) - {MAX_OUTPUT_TOKENS}
        or not all(isinstance(v, str) and v.strip() for v in names.values())
    ):
        raise LlmProfilesError(f"{where}.wire_names は {MAX_OUTPUT_TOKENS} だけを持つ、空でない文字の表にしてください")
    thinking = item.get("thinking", THINKING_OFF)
    if thinking not in THINKING_VALUES:
        raise LlmProfilesError(f"{where}.thinking は {_choices(THINKING_VALUES)} のどちらかにしてください")
    param = item.get("thinking_param")
    if param is not None and (
        not isinstance(param, dict)
        or set(param) != {"name", "on", "off"}
        or not isinstance(param["name"], str)
        or not param["name"].strip()
    ):
        raise LlmProfilesError(f"{where}.thinking_param は name・on・off の3つを持つ表にしてください（name は空でない文字）")
    query = item.get("query", {})
    if not isinstance(query, dict) or not all(
        isinstance(k, str) and k.strip() and isinstance(v, str) for k, v in query.items()
    ):
        raise LlmProfilesError(f"{where}.query は、キーも値も文字の表にしてください")
    target = names.get(MAX_OUTPUT_TOKENS)
    return WireSetting(
        max_output_tokens=tokens,
        max_tokens_name=target.strip() if target is not None else None,
        thinking=thinking,
        thinking_param=None if param is None else ThinkingParamSetting(param["name"].strip(), param["on"], param["off"]),
        query=tuple((k.strip(), v) for k, v in query.items()),
    )


def _custom_of(raw: Any, where: str) -> CustomSetting:
    if not isinstance(raw, dict) or set(raw) != set(CUSTOM_FIELDS):
        raise LlmProfilesError(f"{where} は {', '.join(CUSTOM_FIELDS)} をちょうど持つ表にしてください")
    headers = raw["headers"]
    if not isinstance(headers, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in headers.items()):
        raise LlmProfilesError(f"{where}.headers は、名前も値も文字の表にしてください")
    for name in ("url", "auth", "answer_path"):
        if not isinstance(raw[name], str):
            raise LlmProfilesError(f"{where}.{name} は文字にしてください")
    if not isinstance(raw["body"], dict):
        raise LlmProfilesError(f"{where}.body は表（JSON のオブジェクト）にしてください")
    return CustomSetting(
        url=raw["url"], auth=raw["auth"], headers=tuple(headers.items()), body=raw["body"], answer_path=raw["answer_path"]
    )


def _profile(item: Any, index: int, path: Path) -> LlmProfile:
    where = f"{path}: profiles[{index}]"
    if not isinstance(item, dict):
        raise LlmProfilesError(f"{where} は表（JSON のオブジェクト）にしてください")
    if not is_profile_id(item.get("id")):
        raise LlmProfilesError(f"{where}.id は default か 32 文字の小文字の 16 進数にしてください")
    return replace(profile_from_item(item, where), id=item["id"])


def profile_from_item(item: dict[str, Any], where: str) -> LlmProfile:
    """1件の表を、読むときの決まりで確かめて ``LlmProfile`` にする（id の確かめは呼ぶ側。id は "" で返す）。

    ファイルを読むとき（``_profile``）と、書き出したファイルを取り込むとき（``llm_profile_bundle``）が同じ決まりを使う。
    """
    name = item.get("name")
    if not isinstance(name, str) or not name.strip():
        raise LlmProfilesError(f"{where}.name は空でない文字にしてください")
    api_format = item.get("api_format")
    if api_format not in API_FORMATS:
        raise LlmProfilesError(f"{where}.api_format は {_choices(API_FORMATS)} のどれかにしてください")
    model = item.get("model")
    if not isinstance(model, str):
        raise LlmProfilesError(f"{where}.model は文字にしてください（モデル未設定は空の文字）")
    if (problem := model_problem(api_format, model.strip())) is not None:
        raise LlmProfilesError(f"{where}.model {problem}")
    base_url = item.get("base_url")
    if base_url is not None and (not isinstance(base_url, str) or not base_url.strip()):
        raise LlmProfilesError(f"{where}.base_url は空でない文字か null にしてください")
    base_url = base_url.strip() if base_url is not None else None
    if base_url is not None and has_unsafe_url_chars(base_url):
        raise LlmProfilesError(f"{where}.base_url に空白・タブ・改行・制御文字は書けません")
    if base_url is not None and ("?" in base_url or "#" in base_url):
        raise LlmProfilesError(f"{where}.base_url に ? と # は書けません（問い合わせの値は query に書く）")
    if base_url is not None and _has_url_credentials(base_url):
        raise LlmProfilesError(f"{where}.base_url にユーザー名・パスワードは書けません")
    auth_header = item.get("auth_header", AUTH_BEARER)
    if auth_header not in AUTH_HEADERS:
        raise LlmProfilesError(f"{where}.auth_header は {_choices(AUTH_HEADERS)} のどちらかにしてください")
    wire = _wire_of(item, where)
    custom = _custom_of(item["custom"], f"{where}.custom") if "custom" in item else None
    if custom is None and api_format == CUSTOM_HTTP_JSON:
        raise LlmProfilesError(f"{where}.custom がありません（{CUSTOM_HTTP_JSON} には必要です）")
    cli_path = item.get("cli_path")
    if cli_path is not None and (not isinstance(cli_path, str) or not cli_path.strip()):
        raise LlmProfilesError(f"{where}.cli_path は空でない文字か null にしてください")
    timeout_seconds = item.get("timeout_seconds")
    if timeout_seconds is not None and not is_limit(timeout_seconds):
        raise LlmProfilesError(f"{where}.timeout_seconds は 1 以上の整数にしてください")
    cli_effort = item.get("cli_effort")
    if cli_effort is not None:
        efforts = CLI_EFFORTS.get(api_format)
        if efforts is None:
            raise LlmProfilesError(f"{where}.cli_effort は CLI の形式（{_choices(CLI_FORMATS)}）にだけ書けます")
        if not isinstance(cli_effort, str) or cli_effort not in efforts:
            raise LlmProfilesError(f"{where}.cli_effort は {_choices(efforts)} のどれかにしてください")
    env_suffix = item.get("env_suffix")
    if env_suffix is not None and not is_env_suffix(env_suffix):
        raise LlmProfilesError(f"{where}.env_suffix は英大文字・数字・_ の 1〜40 文字にしてください")
    return LlmProfile(
        id="",
        name=name.strip(),
        api_format=api_format,
        model=model.strip() or None,  # 空はモデル未設定
        base_url=base_url,
        auth_header=auth_header,
        wire=wire,
        custom=custom,
        cli_path=cli_path.strip() if cli_path is not None else None,
        timeout_seconds=timeout_seconds,
        env_suffix=env_suffix,
        cli_effort=cli_effort,
    )


def _check_unique(profiles: list[LlmProfile], path: Path) -> None:
    ids: set[str] = set()
    names: set[str] = set()
    suffixes: set[str] = set()
    for index, profile in enumerate(profiles):
        if profile.id in ids:
            raise LlmProfilesError(f"{path}: profiles[{index}].id が前の件と同じです")
        if _name_key(profile.name) in names:
            raise LlmProfilesError(f"{path}: profiles[{index}].name が前の件と同じです")
        if profile.env_suffix is not None and profile.env_suffix in suffixes:
            raise LlmProfilesError(f"{path}: profiles[{index}].env_suffix が前の件と同じです")
        ids.add(profile.id)
        names.add(_name_key(profile.name))
        if profile.env_suffix is not None:
            suffixes.add(profile.env_suffix)


_MISSING: Any = object()


def _read_json(path: Path) -> Any:
    """ファイルを JSON として読む。ファイルが無ければ ``_MISSING``。"""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return _MISSING
    except OSError as exc:
        raise LlmProfilesError(f"{path}: 読めません（{exc.strerror or type(exc).__name__}）") from None
    try:
        return json.loads(raw.decode("utf-8"))
    except UnicodeDecodeError:
        raise LlmProfilesError(f"{path}: UTF-8 の文字ではありません") from None
    except ValueError:
        raise LlmProfilesError(f"{path}: JSON として読めません") from None


def load_profiles(path: Path) -> LlmProfiles | None:
    """llm-profiles.json を読む。ファイルが無ければ None。読めない・形が違うときは LlmProfilesError（値は入れない）。"""
    data = _read_json(path)
    if data is _MISSING:
        return None
    return _parse(data, path)


def _parse(data: Any, path: Path) -> LlmProfiles:
    """JSON を読んだ値を、決まりに合わせて確かめて ``LlmProfiles`` にする（読むときも、書く前も同じ決まり）。"""
    if not isinstance(data, dict):
        raise LlmProfilesError(f"{path}: 一番外は表（JSON のオブジェクト）にしてください")
    version = data.get("schema_version")
    if type(version) is not int or version != SCHEMA_VERSION:
        raise LlmProfilesError(f"{path}: schema_version は {SCHEMA_VERSION} にしてください")
    items = data.get("profiles")
    if not isinstance(items, list) or not items:
        raise LlmProfilesError(f"{path}: profiles は1件以上の並びにしてください")
    profiles = [_profile(item, index, path) for index, item in enumerate(items)]
    _check_unique(profiles, path)
    active = data.get("active")
    if not isinstance(active, str) or active not in {p.id for p in profiles}:
        raise LlmProfilesError(f"{path}: active は profiles の中の id にしてください")
    return LlmProfiles(active=active, profiles=tuple(profiles))


# --- 書く口（REQ-57） ---



@contextmanager
def profiles_locked(path: Path) -> Iterator[None]:
    """プロファイルのファイルを「読んで・直して・書く」間、ほかのプロセス（別の窓・CLI）とほかのスレッドを入れない（settings/file_lock）。入れ子にしてよい。
    ロックを取れないときは、何も書かずに LlmProfilesError で断る。"""
    holder = file_lock.locked(path)
    try:
        holder.__enter__()
    except OSError:
        raise LlmProfilesError(f"{path}: ほかの CommandPilot が書き換えている途中です。少し待ってから、もう一度やり直してください") from None
    try:
        yield
    finally:
        holder.__exit__(None, None, None)

_UNSET: Any = object()

# 書くときにこちらが決める欄（この並びで書く。ここに無い欄は「知らない欄」として、ファイルにあれば残す）
_MANAGED_KEYS = (
    "id",
    "name",
    "api_format",
    "model",
    "base_url",
    "auth_header",
    "max_output_tokens",
    "wire_names",
    "thinking",
    "thinking_param",
    "query",
    "custom",
    "cli_path",
    "timeout_seconds",
    "env_suffix",
    "cli_effort",
)

# 形式ごとの既定の接続先（接続の部品の既定と同じ値。同じであることは tests/test_llm_profiles_write.py が確かめる）。
# 画面の「既定（<url>）」の薄い文字と、作業記録の接続先に使う。custom-http-json と CLI の2形式には無い
DEFAULT_BASE_URLS: dict[str, str] = {
    CHAT_COMPLETIONS: "https://api.openai.com/v1",
    RESPONSES: "https://api.openai.com/v1",
    ANTHROPIC_MESSAGES: "https://api.anthropic.com",
}


def default_base_url(api_format: str) -> str | None:
    return DEFAULT_BASE_URLS.get(api_format)


def wire_json(wire: WireSetting) -> dict[str, Any]:
    """送り方の値のうち、既定と違う欄だけの表。"""
    item: dict[str, Any] = {}
    if wire.max_output_tokens is not None:
        item["max_output_tokens"] = wire.max_output_tokens
    if wire.max_tokens_name is not None:
        item["wire_names"] = {MAX_OUTPUT_TOKENS: wire.max_tokens_name}
    if wire.thinking != THINKING_OFF:
        item["thinking"] = wire.thinking
    if wire.thinking_param is not None:
        param = wire.thinking_param
        item["thinking_param"] = {"name": param.name, "on": param.on, "off": param.off}
    if wire.query:
        item["query"] = dict(wire.query)
    return item


def _custom_json(custom: CustomSetting) -> dict[str, Any]:
    return {
        "url": custom.url,
        "auth": custom.auth,
        "headers": dict(custom.headers),
        "body": custom.body,
        "answer_path": custom.answer_path,
    }


def _item_json(profile: LlmProfile, extra: dict[str, Any]) -> dict[str, Any]:
    """1件の JSON。省ける欄は既定と違うときだけ書く。``extra`` は、ファイルにあった知らない欄（そのまま後ろに残す）。"""
    item: dict[str, Any] = {
        "id": profile.id,
        "name": profile.name.strip(),
        "api_format": profile.api_format,
        "model": (profile.model or "").strip(),
        "base_url": profile.base_url.strip() if profile.base_url is not None else None,
    }
    if profile.auth_header != AUTH_BEARER:
        item["auth_header"] = profile.auth_header
    item.update(wire_json(profile.wire))
    if profile.custom is not None:
        item["custom"] = _custom_json(profile.custom)
    if profile.cli_path is not None:
        item["cli_path"] = profile.cli_path.strip()
    if profile.timeout_seconds is not None:
        item["timeout_seconds"] = profile.timeout_seconds
    if profile.env_suffix is not None:
        item["env_suffix"] = profile.env_suffix
    if profile.cli_effort is not None:
        item["cli_effort"] = profile.cli_effort
    for key, value in extra.items():
        if key not in _MANAGED_KEYS:
            item[key] = value
    return item


def _unknown_fields(item: Any) -> dict[str, Any]:
    return {k: v for k, v in item.items() if k not in _MANAGED_KEYS} if isinstance(item, dict) else {}


def _write_json(path: Path, data: Any) -> None:
    """同じフォルダの一時ファイルに書いて fsync し、置き換える。失敗したら一時ファイルを消す（元のファイルは残る）。"""
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    tmp: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", newline="\n", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False
        ) as handle:
            tmp = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
        tmp = None
    except OSError as exc:
        raise LlmProfilesError(f"{path}: 書けません（{exc.strerror or type(exc).__name__}）") from None
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def _commit(path: Path, data: dict[str, Any]) -> LlmProfiles:
    """書く前に、読むときと同じ決まりで全体を確かめる。合えば書いて、書いた内容を返す。"""
    checked = _parse(data, path)
    _write_json(path, data)
    return checked


def _current(path: Path) -> tuple[dict[str, Any], LlmProfiles]:
    """ファイルを読み直す（生の表と、確かめた結果）。無ければ断る。"""
    data = _read_json(path)
    if data is _MISSING:
        raise LlmProfilesError(f"{path}: ファイルがありません")
    return data, _parse(data, path)


def _find_index(data: dict[str, Any], profile_id: str, path: Path) -> int:
    for index, item in enumerate(data["profiles"]):
        if item.get("id") == profile_id:
            return index
    raise LlmProfilesError(f"{path}: そのプロファイルがありません")


def create_first(path: Path) -> LlmProfiles:
    """ファイルが無いときの最初の保存。id ``default``・名前「既定」の1件を作り、使用中にする。ファイルがあれば断る。"""
    with profiles_locked(path):
        if path.exists():
            raise LlmProfilesError(f"{path}: ファイルが既にあります")
        first = LlmProfile(id=DEFAULT_PROFILE_ID, name=DEFAULT_PROFILE_NAME, api_format=CHAT_COMPLETIONS)
        data = {"schema_version": SCHEMA_VERSION, "active": first.id, "profiles": [_item_json(first, {})]}
        return _commit(path, data)


def ensure_saved(path: Path) -> LlmProfiles:
    """ファイルがあれば読む。無ければ最初の1件を作る（画面の「保存」「新規作成」「複製」の最初に使う）。"""
    with profiles_locked(path):
        found = load_profiles(path)
        return found if found is not None else create_first(path)


def add_profile(
    path: Path,
    *,
    name: str,
    api_format: str,
    model: str | None = None,
    base_url: str | None = None,
    auth_header: str = AUTH_BEARER,
    wire: WireSetting = WireSetting(),
    custom: CustomSetting | None = None,
    cli_path: str | None = None,
    timeout_seconds: int | None = None,
    cli_effort: str | None = None,
) -> LlmProfile:
    """プロファイルを足す。id は uuid4 の16進32文字（後から変えない）。"""
    with profiles_locked(path):
        data, _profiles = _current(path)
        profile = LlmProfile(
            id=uuid.uuid4().hex,
            name=name,
            api_format=api_format,
            model=model,
            base_url=base_url,
            auth_header=auth_header,
            wire=wire,
            custom=custom,
            cli_path=cli_path,
            timeout_seconds=timeout_seconds,
            cli_effort=cli_effort,
        )
        data["profiles"].append(_item_json(profile, {}))
        return _commit(path, data).profiles[-1]


def write_json_file(path: Path, data: Any) -> None:
    """JSON を、同じフォルダの一時ファイルに書いて fsync し、置き換える（UTF-8・LF・字下げ 2）。失敗すれば LlmProfilesError で、元のファイルは残る。

    プロファイルの書き出し（REQ-91）が、書き出し先のファイルに使う。
    """
    _write_json(path, data)


def add_imported_profiles(
    path: Path, profiles: tuple[LlmProfile, ...], *, create_first_if_missing: bool = True
) -> tuple[LlmProfile, ...]:
    """取り込んだプロファイルを足す（REQ-91）。各件に新しい id を振り、cli_path・env_suffix・cli_effort は付けない。

    既存の件と ``active`` は変えない。ファイルが無いときは、今の最初の保存と同じ1件目（id ``default``・名前「既定」・使用中）を
    同じ表に入れて、1回で書く（途中で断れば何も書かない）。確かめてから1回だけ書く。足した件を返す。
    """
    with profiles_locked(path):
        data = _read_json(path)
        if data is _MISSING:
            if not create_first_if_missing:
                raise LlmProfilesError(f"{path}: ファイルがありません")
            first = LlmProfile(id=DEFAULT_PROFILE_ID, name=DEFAULT_PROFILE_NAME, api_format=CHAT_COMPLETIONS)
            data = {"schema_version": SCHEMA_VERSION, "active": first.id, "profiles": [_item_json(first, {})]}
        else:
            _parse(data, path)
        added = tuple(
            replace(p, id=uuid.uuid4().hex, cli_path=None, env_suffix=None, cli_effort=None) for p in profiles
        )
        data["profiles"].extend(_item_json(p, {}) for p in added)
        checked = _commit(path, data)
        return checked.profiles[len(checked.profiles) - len(added) :]


def duplicate_profile(path: Path, profile_id: str, *, name: str) -> LlmProfile:
    """複製する。新しい id で、形式・モデル・接続先・送り方・定義・CLI の欄を写す。キーと env_suffix は写さない（保管庫には触らない）。"""
    with profiles_locked(path):
        data, profiles = _current(path)
        index = _find_index(data, profile_id, path)
        copy = replace(profiles.profiles[index], id=uuid.uuid4().hex, name=name, env_suffix=None)
        data["profiles"].append(_item_json(copy, _unknown_fields(data["profiles"][index])))
        return _commit(path, data).profiles[-1]


def update_profile(
    path: Path,
    profile_id: str,
    *,
    name: str = _UNSET,
    api_format: str = _UNSET,
    model: str | None = _UNSET,
    base_url: str | None = _UNSET,
    auth_header: str = _UNSET,
    wire: WireSetting = _UNSET,
    custom: CustomSetting | None = _UNSET,
    cli_path: str | None = _UNSET,
    timeout_seconds: int | None = _UNSET,
    cli_effort: str | None = _UNSET,
) -> LlmProfile:
    """渡した項目だけを変える。id は変えない。知らない欄と env_suffix は、ファイルにあればそのまま残す。"""
    with profiles_locked(path):
        data, profiles = _current(path)
        index = _find_index(data, profile_id, path)
        given = (
            ("name", name),
            ("api_format", api_format),
            ("model", model),
            ("base_url", base_url),
            ("auth_header", auth_header),
            ("wire", wire),
            ("custom", custom),
            ("cli_path", cli_path),
            ("timeout_seconds", timeout_seconds),
            ("cli_effort", cli_effort),
        )
        updated = replace(profiles.profiles[index], **{key: value for key, value in given if value is not _UNSET})
        data["profiles"][index] = _item_json(updated, _unknown_fields(data["profiles"][index]))
        return _commit(path, data).profiles[index]


def set_active(path: Path, profile_id: str) -> LlmProfiles:
    """使用中のプロファイルを切り替える（``active``）。"""
    with profiles_locked(path):
        data, _profiles = _current(path)
        _find_index(data, profile_id, path)
        data["active"] = profile_id
        return _commit(path, data)


def delete_profile(path: Path, profile_id: str) -> LlmProfiles:
    """プロファイルを消す（ファイルだけ。キーを消すのは呼ぶ側）。使用中と最後の1件は消せない。"""
    with profiles_locked(path):
        data, profiles = _current(path)
        index = _find_index(data, profile_id, path)
        if len(profiles.profiles) == 1:
            raise LlmProfilesError(f"{path}: 最後の1件は消せません")
        if profile_id == profiles.active:
            raise LlmProfilesError(f"{path}: 使用中のプロファイルは消せません")
        del data["profiles"][index]
        return _commit(path, data)
