"""settings/llm-usage.toml：LLM の呼び出し回数の上限・プロファイルごとの縛り方と月の上限・モデルごとの単価（REQ-04・REQ-62、ADR-0019 決定1・2）。

``llm-profiles.json`` とは別のファイル（そちらに欄を足さないため）。

- ファイルが無ければ既定値（上限は下の値、単価・プロファイルの表は無し）
- 知らない項目・型の違い・1未満の回数・負の金額は ``LlmUsageError``。エラーには場所を付ける（値は入れない）
- ``schema_version`` は文字の "1"。新しい表（pricing・profiles）は書かなくてもよい（今のファイルはそのまま読める）
- 人が手で書いてもよい。画面（設定の窓の AI タブ）と接続の確認からも書き直せる（``update_llm_usage`` など）。
  書き直すと、手で書いたコメントは消える（ファイルの先頭に毎回その注記を入れる）

::

    schema_version = "1"

    [limits]
    per_minute = 5      # PC 全体：直前の1分（書いたときだけ効く。既定は無し）
    per_hour = 30       # PC 全体：直前の1時間（同上）
    per_day = 200       # PC 全体：直前の1日（同上）
    per_task = 100      # 1作業ごと（既定 100）
    monthly_yen = 3000  # 「費用」で縛るプロファイルが自分の値を持たないときの月の上限額（円）

    [pricing]
    yen_per_usd = 150   # 為替（製品の中の単価の表のドルを円にする。全部のプロファイルに効く）

    [prices."モデル名"]
    input_yen_per_million = 100   # 入力 100万トークンあたりの円
    output_yen_per_million = 400  # 出力 100万トークンあたりの円

    [profiles."<プロファイルの id>"]
    limit_kind = "yen"        # yen（費用）・tokens（トークン）・calls（回数）・none（縛らない）
    monthly_yen = 3000        # 月の上限（円）
    monthly_tokens = 20000000 # 月の上限（入力＋出力のトークン）
    monthly_calls = 3000      # 月の上限（呼び出しの回数）
    context_tokens = 200000   # 人が決めた「読める量」（トークン）
    tokens_reported = true    # 接続の確認で書く：応答にトークン数があったか
    server_context_tokens = 8192  # 接続の確認で書く：サーバーから分かった読める量
    local_llm = true          # 人が付ける「PC 内の LLM」の印（REQ-72。既定は外部扱い。資料の既定が原文になる）。保護された設定

local_llm は安全を下げる向きの設定（資料を、既定で伏せずに送る）なので、**保護された設定**として、設定の窓の AI タブ（と CLI の
config set llm_profile_local）から、確認と監査ログを経てだけ書ける。上限などを書く道（edit_profile・save_profile_fields・
設定の窓の「保存」）は local_llm を断る。手で書き換えた値は、画面で確かめるまで効かない（safety/protected/）。

為替の自動取得はしない（設定の1つの値）。
"""

from __future__ import annotations

import json
import os
import tempfile
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any

from commandpilot.settings import file_lock
from commandpilot.settings.llm_profiles import is_profile_id
from commandpilot.settings.paths import Locations

SCHEMA_VERSION = "1"
USAGE_SETTINGS_NAME = "llm-usage.toml"

DEFAULT_PER_TASK = 100
DEFAULT_MONTHLY_YEN = 3000
DEFAULT_MONTHLY_TOKENS = 20_000_000  # トークンで縛るときの月の既定（Claude の判断。REQ-62）
DEFAULT_MONTHLY_CALLS = 3000  # 回数で縛るときの月の既定（同上）
DEFAULT_YEN_PER_USD = 150.0  # 為替の既定（同上。人が設定の窓で直せる）

# 縛り方（REQ-62）
LIMIT_YEN = "yen"
LIMIT_TOKENS = "tokens"
LIMIT_CALLS = "calls"
LIMIT_NONE = "none"
LIMIT_KINDS = (LIMIT_YEN, LIMIT_TOKENS, LIMIT_CALLS, LIMIT_NONE)

WRITTEN_NOTE = "# 画面や接続の確認から書き直すと、手で書いたコメントは消えます"

_LIMIT_COUNT_KEYS = ("per_minute", "per_hour", "per_day", "per_task")
_LIMIT_KEYS = (*_LIMIT_COUNT_KEYS, "monthly_yen")
_PRICE_KEYS = ("input_yen_per_million", "output_yen_per_million")
_PRICING_KEYS = ("yen_per_usd",)
_PROFILE_KEYS = (
    "limit_kind",
    "monthly_yen",
    "monthly_tokens",
    "monthly_calls",
    "context_tokens",
    "tokens_reported",
    "server_context_tokens",
    "local_llm",
)
LOCAL_KEY = "local_llm"  # 保護された設定。上限などを書く口（edit_profile）は断る


class LlmUsageError(Exception):
    """llm-usage.toml の誤り。``location`` に場所（例: limits.per_minute）を持つ。値は入れない。"""

    def __init__(self, message: str, *, path: Path | None = None, location: str | None = None) -> None:
        self.path = path
        self.location = location
        self.message = message
        prefix = f"{path}: " if path is not None else ""
        where = f"[{location}] " if location else ""
        super().__init__(f"{prefix}{where}{message}")


@dataclass(frozen=True)
class Limits:
    """PC 全体の回数（書いたときだけ効く）・1作業の回数・「費用」の月の既定の上限額。"""

    per_minute: int | None = None
    per_hour: int | None = None
    per_day: int | None = None
    per_task: int = DEFAULT_PER_TASK
    monthly_yen: float = DEFAULT_MONTHLY_YEN


@dataclass(frozen=True)
class Price:
    """100万トークンあたりの円（入力と出力で別）。"""

    input_yen_per_million: float
    output_yen_per_million: float

    def cost_yen(self, input_tokens: int, output_tokens: int) -> float:
        return (input_tokens * self.input_yen_per_million + output_tokens * self.output_yen_per_million) / 1_000_000


@dataclass(frozen=True)
class ProfileLimit:
    """プロファイル1件の縛り方・上限・読める量・接続の確認の結果（llm-usage.toml の [profiles."<id>"]）。None は「書いていない」。"""

    limit_kind: str | None = None
    monthly_yen: float | None = None
    monthly_tokens: int | None = None
    monthly_calls: int | None = None
    context_tokens: int | None = None  # 人が決めた読める量
    tokens_reported: bool | None = None  # 接続の確認の結果：応答にトークン数があったか
    server_context_tokens: int | None = None  # 接続の確認の結果：サーバーから分かった読める量
    local_llm: bool | None = None  # 人が付けた「PC 内の LLM」の印（保護された設定。REQ-72）。ファイルの値（効く値は safety/protected が決める）


def _empty_prices() -> Mapping[str, Price]:
    return MappingProxyType({})


def _empty_profiles() -> Mapping[str, ProfileLimit]:
    return MappingProxyType({})


@dataclass(frozen=True)
class LlmUsageSettings:
    limits: Limits = field(default_factory=Limits)
    prices: Mapping[str, Price] = field(default_factory=_empty_prices)
    yen_per_usd: float = DEFAULT_YEN_PER_USD
    profiles: Mapping[str, ProfileLimit] = field(default_factory=_empty_profiles)

    def price_of(self, model: str | None) -> Price | None:
        """人が書いた単価（[prices]）。製品の中の表は ``settings/llm_limits.py`` が見る。"""
        return None if model is None else self.prices.get(model)

    def profile_limit(self, profile_id: str) -> ProfileLimit:
        return self.profiles.get(profile_id, ProfileLimit())

    def file_local_llm(self, profile_id: str) -> bool:
        """ファイルに書いてある「PC 内の LLM」の印（書いていなければ外部扱い＝偽）。**効く値ではない**：効く値は、最後に確かめて保存した値との
        安全なほう（safety.protected.guard.Effective.llm_local）。"""
        return self.profile_limit(profile_id).local_llm is True


def usage_settings_path(locations: Locations) -> Path:
    """llm-usage.toml の場所（設定のフォルダの直下。フォルダは作らない）。"""
    return locations.settings_dir / USAGE_SETTINGS_NAME


def _table(value: Any, location: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise LlmUsageError("表（テーブル）で書く必要があります", location=location)
    return value


def _check_keys(table: dict[str, Any], allowed: tuple[str, ...], prefix: str) -> None:
    for key in table:
        if key not in allowed:
            raise LlmUsageError("知らない項目です", location=f"{prefix}.{key}" if prefix else key)


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and value == value  # NaN を除く


def _count(table: dict[str, Any], key: str, default: int | None, prefix: str) -> int | None:
    if key not in table:
        return default
    value = table[key]
    where = f"{prefix}.{key}"
    if not isinstance(value, int) or isinstance(value, bool):
        raise LlmUsageError("整数で書く必要があります", location=where)
    if value < 1:
        raise LlmUsageError("1以上で書く必要があります", location=where)
    return value


def _amount(table: dict[str, Any], key: str, default: float | None, where: str) -> float:
    if key not in table:
        if default is None:
            raise LlmUsageError("項目がありません", location=where)
        return default
    value = table[key]
    if not _is_number(value):
        raise LlmUsageError("数で書く必要があります", location=where)
    if value < 0 or value == float("inf"):
        raise LlmUsageError("0以上の有限の数で書く必要があります", location=where)
    return float(value)


def _optional_amount(table: dict[str, Any], key: str, where: str) -> float | None:
    return _amount(table, key, None, where) if key in table else None


def _parse_profile(raw: Any, where: str) -> ProfileLimit:
    table = _table(raw, where)
    _check_keys(table, _PROFILE_KEYS, where)
    kind: str | None = None
    if "limit_kind" in table:
        kind = table["limit_kind"]
        if not isinstance(kind, str):
            raise LlmUsageError("文字で書く必要があります", location=f"{where}.limit_kind")
        if kind not in LIMIT_KINDS:
            raise LlmUsageError("yen・tokens・calls・none のどれかで書く必要があります", location=f"{where}.limit_kind")
    reported: bool | None = None
    if "tokens_reported" in table:
        reported = table["tokens_reported"]
        if not isinstance(reported, bool):
            raise LlmUsageError("true か false で書く必要があります", location=f"{where}.tokens_reported")
    local: bool | None = None
    if LOCAL_KEY in table:
        local = table[LOCAL_KEY]
        if not isinstance(local, bool):
            raise LlmUsageError("true か false で書く必要があります", location=f"{where}.{LOCAL_KEY}")
    return ProfileLimit(
        limit_kind=kind,
        monthly_yen=_optional_amount(table, "monthly_yen", f"{where}.monthly_yen"),
        monthly_tokens=_count(table, "monthly_tokens", None, where),
        monthly_calls=_count(table, "monthly_calls", None, where),
        context_tokens=_count(table, "context_tokens", None, where),
        tokens_reported=reported,
        server_context_tokens=_count(table, "server_context_tokens", None, where),
        local_llm=local,
    )


def parse_llm_usage(data: dict[str, Any]) -> LlmUsageSettings:
    """TOML を読んだ辞書から設定を作る。"""
    _check_keys(data, ("schema_version", "limits", "pricing", "prices", "profiles"), "")
    if "schema_version" not in data:
        raise LlmUsageError("schema_version がありません", location="schema_version")
    version = data["schema_version"]
    if not isinstance(version, str) or version != SCHEMA_VERSION:
        raise LlmUsageError(
            f'schema_version は文字の "{SCHEMA_VERSION}" である必要があります', location="schema_version"
        )

    defaults = Limits()
    limits_table = _table(data.get("limits", {}), "limits")
    _check_keys(limits_table, _LIMIT_KEYS, "limits")
    per_task = _count(limits_table, "per_task", defaults.per_task, "limits")
    assert per_task is not None
    limits = Limits(
        per_minute=_count(limits_table, "per_minute", defaults.per_minute, "limits"),
        per_hour=_count(limits_table, "per_hour", defaults.per_hour, "limits"),
        per_day=_count(limits_table, "per_day", defaults.per_day, "limits"),
        per_task=per_task,
        monthly_yen=_amount(limits_table, "monthly_yen", defaults.monthly_yen, "limits.monthly_yen"),
    )

    pricing_table = _table(data.get("pricing", {}), "pricing")
    _check_keys(pricing_table, _PRICING_KEYS, "pricing")
    yen_per_usd = _amount(pricing_table, "yen_per_usd", DEFAULT_YEN_PER_USD, "pricing.yen_per_usd")
    if yen_per_usd <= 0:
        raise LlmUsageError("0より大きい数で書く必要があります", location="pricing.yen_per_usd")

    prices: dict[str, Price] = {}
    for model, raw in _table(data.get("prices", {}), "prices").items():
        where = f"prices.{model}"
        table = _table(raw, where)
        _check_keys(table, _PRICE_KEYS, where)
        prices[model] = Price(
            input_yen_per_million=_amount(table, "input_yen_per_million", None, f"{where}.input_yen_per_million"),
            output_yen_per_million=_amount(table, "output_yen_per_million", None, f"{where}.output_yen_per_million"),
        )

    profiles: dict[str, ProfileLimit] = {}
    for profile_id, raw in _table(data.get("profiles", {}), "profiles").items():
        where = f"profiles.{profile_id}"
        if not is_profile_id(profile_id):
            raise LlmUsageError("表の名前はプロファイルの id（default か32桁の16進数）で書く必要があります", location=where)
        profiles[profile_id] = _parse_profile(raw, where)
    return LlmUsageSettings(limits, MappingProxyType(prices), yen_per_usd, MappingProxyType(profiles))


def _read_data(path: Path) -> dict[str, Any] | None:
    """ファイルを TOML の辞書にする。無ければ None。読めない・TOML でなければ ``LlmUsageError``。"""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise LlmUsageError(f"読めません（{exc.strerror or type(exc).__name__}）", path=path) from exc
    try:
        return tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise LlmUsageError("TOML として読めません", path=path) from exc


def load_llm_usage(path: Path) -> LlmUsageSettings:
    """llm-usage.toml を読む。無ければ既定値。読めない・形が違えば ``LlmUsageError``。"""
    data = _read_data(path)
    if data is None:
        return LlmUsageSettings()
    try:
        return parse_llm_usage(data)
    except LlmUsageError as exc:
        raise LlmUsageError(exc.message, path=path, location=exc.location) from None


# --- 書き出し（自前の短い書き出し。標準ライブラリには TOML を書く機能が無い） ---


def _toml_string(value: str) -> str:
    """TOML の基本の文字列（config.toml の書き出しと同じ方法）。"""
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        return _toml_string(value)
    raise TypeError(type(value).__name__)  # 検査を通った値だけが来る（ここへ来るのは作り込みの誤り）


def render_llm_usage(data: dict[str, Any]) -> str:
    """検査を通した辞書を TOML の文にする。先頭に、書き直すとコメントが消える旨の注記を毎回入れる。"""
    lines = [WRITTEN_NOTE, f"schema_version = {_toml_string(SCHEMA_VERSION)}"]

    def emit(header: str, table: Mapping[str, Any]) -> None:
        lines.append("")
        lines.append(header)
        for key, value in table.items():
            lines.append(f"{key} = {_toml_value(value)}")

    for name in ("limits", "pricing"):
        if name in data and data[name]:
            emit(f"[{name}]", data[name])
    for name in ("prices", "profiles"):
        for sub, table in data.get(name, {}).items():
            if table:
                emit(f"[{name}.{_toml_string(sub)}]", table)
    return "\n".join(lines) + "\n"


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def update_llm_usage(path: Path, edit: Callable[[dict[str, Any]], None]) -> LlmUsageSettings:
    """llm-usage.toml を読み直し、``edit`` が触った表だけを差し替えて書く。書いた後の設定を返す。

    - 別のプロセスと順番に書くため、隣のロック用ファイル（``llm-usage.toml.lock``）をロックする
    - 今のファイルが読めない・形が違うときは書かずに ``LlmUsageError``（直せない形を上書きしない）
    - 差し替えた後に、読み込みと同じ確かめ（``parse_llm_usage``）を通してから、一時ファイルへ書いて置き換える
    - 人が書いた項目と値はそのまま残す（既定の値を書き足さない）。コメントは残らない
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(f"{path.name}.lock")
    try:
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as exc:
        raise LlmUsageError(f"書けません（{exc.strerror or type(exc).__name__}）", path=path) from exc
    handle = os.fdopen(fd, "r+b")
    try:
        try:
            file_lock.lock(handle)
        except OSError as exc:
            raise LlmUsageError(f"ロックできません（{exc.strerror or type(exc).__name__}）", path=path) from exc
        try:
            data = _read_data(path)
            if data is None:
                data = {"schema_version": SCHEMA_VERSION}
            else:
                try:
                    parse_llm_usage(data)
                except LlmUsageError as exc:
                    raise LlmUsageError(exc.message, path=path, location=exc.location) from None
            edit(data)
            try:
                settings = parse_llm_usage(data)
            except LlmUsageError as exc:
                raise LlmUsageError(exc.message, path=path, location=exc.location) from None
            try:
                _atomic_write(path, render_llm_usage(data))
            except OSError as exc:
                raise LlmUsageError(f"書けません（{exc.strerror or type(exc).__name__}）", path=path) from exc
            return settings
        finally:
            file_lock.unlock(handle)
    finally:
        handle.close()


def _set_or_remove(table: dict[str, Any], key: str, value: Any) -> None:
    if value is None:
        table.pop(key, None)
    else:
        table[key] = value


def edit_profile(data: dict[str, Any], profile_id: str, fields: Mapping[str, Any]) -> None:
    """[profiles."<id>"] の項目を差し替える。値が None の項目は消す。全部消えたら表も消す。"""
    profiles = data.setdefault("profiles", {})
    if not isinstance(profiles, dict):
        raise LlmUsageError("表（テーブル）で書く必要があります", location="profiles")
    table = profiles.setdefault(profile_id, {})
    if not isinstance(table, dict):
        raise LlmUsageError("表（テーブル）で書く必要があります", location=f"profiles.{profile_id}")
    for key, value in fields.items():
        if key not in _PROFILE_KEYS:
            raise LlmUsageError("知らない項目です", location=f"profiles.{profile_id}.{key}")
        if key == LOCAL_KEY:  # 安全を下げる向きの設定は、保護された設定の道（確認・監査ログ）だけで書く
            raise LlmUsageError("保護された設定なので、ここでは変えられません（設定画面の AI タブか CLI の config set から変えます）",
                                location=f"profiles.{profile_id}.{key}")
        _set_or_remove(table, key, value)
    if not table:
        del profiles[profile_id]
    if not profiles:
        del data["profiles"]


def edit_local_llm(data: dict[str, Any], profile_id: str, value: bool) -> None:
    """[profiles."<id>"] の local_llm を書く（真なら true、偽なら項目を消して外部扱いに戻す）。

    **保護された設定の書き口**：呼んでよいのは safety/protected/change.py だけ（tests/test_protected_rules.py が見張る）。
    確認の画面・監査ログを経ない呼び出しは、安全を下げる設定を黙って書いてしまうので作らない。"""
    profiles = data.setdefault("profiles", {})
    if not isinstance(profiles, dict):
        raise LlmUsageError("表（テーブル）で書く必要があります", location="profiles")
    table = profiles.setdefault(profile_id, {})
    if not isinstance(table, dict):
        raise LlmUsageError("表（テーブル）で書く必要があります", location=f"profiles.{profile_id}")
    if value is True:
        table[LOCAL_KEY] = True
    else:
        table.pop(LOCAL_KEY, None)
    if not table:
        del profiles[profile_id]
    if not profiles:
        del data["profiles"]


def edit_price(data: dict[str, Any], model: str, price: Price | None) -> None:
    """[prices."モデル名"] を差し替える。None なら消す。"""
    prices = data.setdefault("prices", {})
    if not isinstance(prices, dict):
        raise LlmUsageError("表（テーブル）で書く必要があります", location="prices")
    if price is None:
        prices.pop(model, None)
    else:
        prices[model] = {
            "input_yen_per_million": price.input_yen_per_million,
            "output_yen_per_million": price.output_yen_per_million,
        }
    if not prices:
        del data["prices"]


def edit_yen_per_usd(data: dict[str, Any], value: float | None) -> None:
    """[pricing] の為替を差し替える。None なら消す（既定に戻る）。"""
    pricing = data.setdefault("pricing", {})
    if not isinstance(pricing, dict):
        raise LlmUsageError("表（テーブル）で書く必要があります", location="pricing")
    _set_or_remove(pricing, "yen_per_usd", value)
    if not pricing:
        del data["pricing"]


def save_profile_fields(path: Path, profile_id: str, fields: Mapping[str, Any]) -> LlmUsageSettings:
    """プロファイル1件の項目を書く（上限・接続の確認の結果）。"""
    return update_llm_usage(path, lambda data: edit_profile(data, profile_id, fields))


def save_price(path: Path, model: str, price: Price | None) -> LlmUsageSettings:
    """モデルの単価（[prices."モデル名"]）を書く。"""
    return update_llm_usage(path, lambda data: edit_price(data, model, price))


def save_yen_per_usd(path: Path, value: float | None) -> LlmUsageSettings:
    """為替を書く。"""
    return update_llm_usage(path, lambda data: edit_yen_per_usd(data, value))


def save_local_llm(path: Path, profile_id: str, value: bool) -> LlmUsageSettings:
    """「PC 内の LLM」の印を書く。**保護された設定の書き口**（edit_local_llm と同じ決まり。呼ぶのは safety/protected/change.py だけ）。"""
    return update_llm_usage(path, lambda data: edit_local_llm(data, profile_id, value))
