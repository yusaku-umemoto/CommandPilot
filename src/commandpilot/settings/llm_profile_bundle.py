"""LLM のプロファイルを、ファイルに書き出す・取り込む（ADR-0044・REQ-91。DriftPilot の ADR-0082・REQ-119 と同じ決まり）。

コードは DriftPilot から写さず、決まりだけを合わせて CommandPilot の構成で書いた（``llm_profile_editor.py`` と同じ作り方）。
settings は接続のパーツ（``llm/clients``）を import できないので（ADR-0004）、「キーらしい名前」の判定などは ``Checks`` として外から差し込む。

ファイルの形（JSON・UTF-8・改行 LF）::

    {"format": "driftpilot-profiles", "version": 1,
     "connections": [{"name", "api_format", "model", "base_url", "auth_header", "wire", "custom", "timeout_seconds"}],
     "prompts": []}

- ``id``・``active``・``cli_path``・``env_suffix``・``cli_effort``・API キーは書かない（書いてあれば取り込みは断る）
- ``format`` の値は、DriftPilot と互いに読むためにそのまま使う（画面には出さない）。``prompts`` は DriftPilot の指示文で、
  書き出すときは空、取り込むときは形だけ確かめて数え、取り込まない
- 書き出し：読むのは保存してある ``llm-profiles.json`` だけ（保管庫・環境変数は読まない）。キーらしいものがあれば書き出さずに断る
- 取り込み：大きさ → UTF-8 → JSON → 入れ子の深さ → 欄の名前 → キーらしいもの → 今のプロファイルを読むときの決まり →
  ファイルの中の名前の重なり、の順に確かめ、1つでも違えば全部断って何も書かない。確認の後は、ファイルを読み直して
  ハッシュと決めた名前が同じときだけ足す
- 断る文には、場所・欄・理由の種類だけを出す。ファイルの中の値も、ファイルにある知らない欄の名前も入れない
"""

from __future__ import annotations

import hashlib
import itertools
import json
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from commandpilot.settings.llm_profile_editor import API_FORMAT_SHORT, Checks, http_warning
from commandpilot.settings.llm_profiles import (
    CLI_FORMATS,
    CUSTOM_FIELDS,
    CUSTOM_HTTP_JSON,
    DEFAULT_PROFILE_NAME,
    LlmProfile,
    LlmProfiles,
    LlmProfilesError,
    add_imported_profiles,
    default_base_url,
    load_profiles,
    profiles_locked,
    profile_from_item,
    write_json_file,
    wire_json,
)

FORMAT = "driftpilot-profiles"
VERSION = 1
MAX_BYTES = 5 * 1024 * 1024
MAX_DEPTH = 64  # 入れ子の深さの上限
SHOWN_CHARS = 300  # 確認の一覧に出す1つの値の最大の文字数

TOP_FIELDS = ("format", "version", "connections", "prompts")
CONNECTION_FIELDS = ("name", "api_format", "model", "base_url", "auth_header", "wire", "custom", "timeout_seconds")
CONNECTION_REQUIRED = ("name", "api_format", "model")
WIRE_FIELDS = ("max_output_tokens", "wire_names", "thinking", "thinking_param", "query")
PROMPT_FIELDS = ("name", "template")

DEFAULT_EXPORT_NAME = "commandpilot-llm-profiles.json"

# --- 文言（値と、ファイルにある知らない欄の名前は入れない）---

EXPORT_TITLE = "プロファイルを書き出す"
IMPORT_TITLE = "プロファイルを取り込む"
EXPORT_NO_KEY = "API キーは入りません"
EXPORT_CHANGED_MARK = "内容が変わりました。もう一度確認してください"
EXPORT_NOTHING = "書き出すプロファイルがありません（まだ保存していません）"
IMPORT_NOTHING = "取り込むプロファイルがありません"
IMPORT_WARNING = "接続先に心当たりがあるときだけ取り込んでください。入れた API キーと機器の出力が、この接続先に送られます"
IMPORT_ALL_FOLDERS_NOTE = "そのフォルダでは、取り込んだプロファイルも（API キーを入れると）使えます"
IMPORT_ALL_FOLDERS_UNKNOWN_NOTE = "フォルダごとの許可を読めませんでした。「すべてのプロファイル」を許したフォルダでは、取り込んだプロファイルも（API キーを入れると）使えます"
IMPORT_CHANGED = "確認した後にファイルか今のプロファイルが変わったので、取り込んでいません。もう一度［取り込む…］を押してください"
EXPORT_INSIDE_SETTINGS = "設定のフォルダの中には書き出せません。別のフォルダを選んでください"
KEY_LIKE_SHORT = {
    "name": "キーらしい名前の欄があります",
    "value": "キーらしい値（sk- で始まる・Bearer を含む）があります",
    "header": "認証らしい名前の見出しがあります",
}


def export_confirm_body(count: int) -> str:
    return f"{count} 件のプロファイルを書き出します。{EXPORT_NO_KEY}"


def export_done(count: int) -> str:
    return f"{count} 件を書き出しました（API キーは入っていません）"


def import_confirm_head(count: int) -> str:
    return f"次の {count} 件を足します（API キーなし）"


def import_prompts_note(count: int) -> str:
    return f"DriftPilot の指示文 {count} 件は取り込みません"


def import_done(count: int) -> str:
    return f"{count} 件を取り込みました。API キー（CLI の形式は CLI の場所）を入れると使えます"


def imported_profile_name(name: str, n: int) -> str:
    """名前が重なったときの足し方。1回目は「<名前> （取り込み）」、2回目からは「<名前> （取り込み 2）」…。"""
    return f"{name} （取り込み）" if n == 1 else f"{name} （取り込み {n}）"


class BundleError(Exception):
    """書き出し・取り込みを断る理由。文は場所・欄・理由の種類だけで、ファイルの中の値は入れない。"""


class BundleChanged(BundleError):
    """確かめた後に、ファイルか今のプロファイル（決めた名前）が変わった。"""


@dataclass(frozen=True)
class Bundle:
    """確かめ済みの中身。接続の id は ""（足すときに作る）。digest はファイルのバイト列の sha256。"""

    connections: tuple[LlmProfile, ...]
    prompt_count: int
    digest: str


@dataclass(frozen=True)
class ExportPlan:
    """書き出す中身。text は書くとおりの文字、digest はその sha256、count は接続の件数。"""

    data: dict[str, Any]
    text: str
    digest: str
    count: int


@dataclass(frozen=True)
class ImportRow:
    """確認の一覧の1行。値は画面に出すための文字（見た目をごまかせない形にしてある）。"""

    name: str
    api_format: str
    model: str
    destination: str
    warning: str | None


# --- 画面に出す文字 ---

_SHOWN_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


def _plain_char(ch: str) -> bool:
    category = unicodedata.category(ch)
    if category in _SHOWN_CATEGORIES:
        return False
    return category != "Zs" or ch == " "


def visible_text(value: str, limit: int = SHOWN_CHARS) -> str:
    """値を、見た目をごまかせない形にする。制御・書式（向きを変える文字・幅の無い文字など）・行や段落の区切り・
    ふつうの空白以外の空白を「⟨U+XXXX⟩」と書いて見せる。長すぎる値は ``limit`` 文字で切り「…（全 N 文字）」を付ける。"""
    total = len(value)
    cut = value[:limit]
    shown = "".join(ch if _plain_char(ch) else f"⟨U+{ord(ch):04X}⟩" for ch in cut)
    return shown if total <= limit else f"{shown}…（全 {total} 文字）"


# --- 共通 ---


def _name_key(name: str) -> str:
    return name.strip().casefold()


def _need_checks(checks: Checks) -> None:
    if checks.keylike_name is None or checks.keylike_header is None:
        raise BundleError("キーらしいものを見分ける道具が差し込まれていないので、書き出し・取り込みはできません")


def _too_deep(where: str) -> BundleError:
    return BundleError(f"{where}: 入れ子が深すぎます")


def _depth_ok(data: Any, limit: int = MAX_DEPTH) -> bool:
    """入れ子の深さが limit 以下か（自分で再帰せず、積み上げて数える）。"""
    stack: list[tuple[Any, int]] = [(data, 1)]
    while stack:
        value, depth = stack.pop()
        if not isinstance(value, (dict, list)):
            continue
        if depth > limit:
            return False
        children = value.values() if isinstance(value, dict) else value
        stack.extend((child, depth + 1) for child in children)
    return True


def _key_reason(value: Any, checks: Checks) -> tuple[str, str] | None:
    """木の中のキーらしいものの（場所の続き, 種類）。種類は name・value・header。名前と値は返さない。"""
    assert checks.keylike_name is not None and checks.keylike_header is not None
    stack: list[tuple[Any, str]] = [(value, "")]
    while stack:
        node, place = stack.pop()
        if isinstance(node, dict):
            for key, child in node.items():
                if isinstance(key, str) and checks.keylike_name(key):
                    return place, "name"
                if place.endswith(".custom") and key == "headers" and isinstance(child, dict):
                    if any(isinstance(h, str) and checks.keylike_header(h) for h in child):
                        return f"{place}.headers", "header"
            for key, child in node.items():
                stack.append((child, f"{place}.{key}"))
        elif isinstance(node, list):
            for index, child in enumerate(node):
                stack.append((child, f"{place}[{index}]"))
        elif isinstance(node, str) and (node.startswith("sk-") or "Bearer " in node):
            return place, "value"
    return None


def check_keys(data: Any, where: str, checks: Checks) -> None:
    """キーらしいものがあれば BundleError（where・場所・理由の種類だけ。値と、ファイルにある欄の名前は入れない）。

    見るもの：キーらしい名前の欄・``sk-`` で始まる値か ``Bearer `` を含む値・custom の headers の認証らしい名前の見出し。
    """
    _need_checks(checks)
    if not _depth_ok(data):
        raise _too_deep(where)
    found = _key_reason(data, checks)
    if found is None:
        return
    place, kind = found
    # 場所は、ファイルにある欄の名前を出さないため、接続・指示文の番号までにする（例：connections[2]）
    where_in = _place_of(place)
    raise BundleError(f"{where}: {where_in or '一番外'}に{KEY_LIKE_SHORT[kind]}。キーは書き出し・取り込みの対象外です")


def _place_of(place: str) -> str:
    """場所の文字から、番号つきの接続・指示文の場所（connections[N]・prompts[N]。custom の中なら .custom）だけを取り出す。"""
    parts = place.lstrip(".").split(".")
    first = parts[0]
    if not (first.startswith("connections[") or first.startswith("prompts[")):
        return ""
    out = first
    # 欄の名前のうち、こちらが決めた名前だけを出す（接続の欄・custom）
    if len(parts) > 1 and parts[1].split("[")[0] in (*CONNECTION_FIELDS, *WIRE_FIELDS):
        out += "." + parts[1].split("[")[0]
    if len(parts) > 2 and parts[1] == "custom" and parts[2] == "headers":
        out += ".headers"
    return out


# --- 書き出し ---


def _connection_json(profile: LlmProfile) -> dict[str, Any]:
    """1件の接続。base_url・auth_header・wire は必ず書き、custom・timeout_seconds は値があるときだけ書く。
    id・active・cli_path・env_suffix・cli_effort・キーは書かない。"""
    item: dict[str, Any] = {
        "name": profile.name,
        "api_format": profile.api_format,
        "model": profile.model or "",
        "base_url": profile.base_url,
        "auth_header": profile.auth_header,
        "wire": wire_json(profile.wire),
    }
    if profile.custom is not None:
        custom = profile.custom
        item["custom"] = {
            "url": custom.url,
            "auth": custom.auth,
            "headers": dict(custom.headers),
            "body": custom.body,
            "answer_path": custom.answer_path,
        }
    if profile.timeout_seconds is not None:
        item["timeout_seconds"] = profile.timeout_seconds
    return item


def bundle_data(llm_path: Path, checks: Checks) -> dict[str, Any]:
    """書き出す中身。保存してある llm-profiles.json だけを読む（保管庫・環境変数は読まない。保存していない編集は入らない）。

    ファイルが無いか読めないとき、キーらしいものがあるときは BundleError。
    """
    _need_checks(checks)
    try:
        profiles = load_profiles(llm_path)
    except LlmProfilesError as exc:
        raise BundleError(str(exc)) from None
    if profiles is None or not profiles.profiles:
        raise BundleError(EXPORT_NOTHING)
    data = {
        "format": FORMAT,
        "version": VERSION,
        "connections": [_connection_json(p) for p in profiles.profiles],
        "prompts": [],
    }
    check_keys(data, "書き出し", checks)
    return data


def prepare_export(llm_path: Path, checks: Checks) -> ExportPlan:
    """書き出す中身と、そのハッシュ・件数を作る（まだ書かない）。"""
    data = bundle_data(llm_path, checks)
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return ExportPlan(data, text, digest, len(data["connections"]))


def _inside(target: Path, folder: Path) -> bool:
    try:
        return target.resolve().is_relative_to(folder.resolve())
    except (OSError, RuntimeError):
        return True  # 調べられないときは安全な側（書かない）


def export_bundle(target: Path, llm_path: Path, checks: Checks, *, digest: str | None = None) -> int:
    """全部のプロファイルを target に書き、件数を返す。一時ファイルに書いて置き換える（失敗したら元のファイルを残す）。

    ``digest`` を渡したときは、中身が確認のときと同じときだけ書く（違えば BundleChanged）。
    書き先が設定のフォルダ（llm-profiles.json のあるフォルダ）の中なら断る。
    """
    plan = prepare_export(llm_path, checks)
    if digest is not None and plan.digest != digest:
        raise BundleChanged(EXPORT_CHANGED_MARK)
    if _inside(target, llm_path.parent):
        raise BundleError(EXPORT_INSIDE_SETTINGS)
    try:
        write_json_file(target, plan.data)
    except LlmProfilesError as exc:
        raise BundleError(str(exc)) from None
    return plan.count


# --- 取り込み ---


def _read_bytes(path: Path) -> bytes:
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_BYTES + 1)
    except OSError as exc:
        raise BundleError(f"{path.name}: 読めません（{exc.strerror or type(exc).__name__}）") from None
    if len(raw) > MAX_BYTES:
        raise BundleError(f"{path.name}: 大きすぎます（上限は {MAX_BYTES // (1024 * 1024)} MiB）")
    return raw


def _constant(_name: str) -> Any:
    raise ValueError("定数は使えません")


def _check_names(data: Any, label: str) -> None:
    """欄の名前の範囲と、format・version。違えば BundleError（ファイルにある欄の名前は入れない）。"""
    allowed = "・".join(TOP_FIELDS)
    if not isinstance(data, dict) or set(data) != set(TOP_FIELDS):
        raise BundleError(f"{label}: 一番外の欄は {allowed} の4つだけにしてください（知らない欄は取り込めません）")
    if data["format"] != FORMAT:
        raise BundleError(f"{label}: このソフトのプロファイルのファイルではありません（format が違います）")
    if type(data["version"]) is not int or data["version"] != VERSION:
        raise BundleError(f"{label}: 対応していない版です（version は {VERSION} にしてください）")
    for name in ("connections", "prompts"):
        if not isinstance(data[name], list):
            raise BundleError(f"{label}: {name} は並び（JSON の配列）にしてください")
    for index, item in enumerate(data["connections"]):
        where = f"{label}: connections[{index}]"
        if not isinstance(item, dict):
            raise BundleError(f"{where} は表（JSON のオブジェクト）にしてください")
        if set(item) - set(CONNECTION_FIELDS):
            raise BundleError(f"{where} に、取り込めない欄があります（api_key・cli_path・env_suffix・id・active などは取り込めません）")
        if missing := [name for name in CONNECTION_REQUIRED if name not in item]:
            raise BundleError(f"{where} に、必要な欄がありません（{'・'.join(missing)}）")
        wire = item.get("wire", {})
        if not isinstance(wire, dict) or set(wire) - set(WIRE_FIELDS):
            raise BundleError(f"{where}.wire は {'・'.join(WIRE_FIELDS)} だけを持つ表にしてください")
        if "custom" in item and (not isinstance(item["custom"], dict) or set(item["custom"]) != set(CUSTOM_FIELDS)):
            raise BundleError(f"{where}.custom は {', '.join(CUSTOM_FIELDS)} をちょうど持つ表にしてください")
    for index, item in enumerate(data["prompts"]):
        if (
            not isinstance(item, dict)
            or set(item) != set(PROMPT_FIELDS)
            or not all(isinstance(item[name], str) for name in PROMPT_FIELDS)
        ):
            raise BundleError(f"{label}: prompts[{index}] は {'・'.join(PROMPT_FIELDS)} だけを持つ文字の表にしてください")


def _connection(item: dict[str, Any], where: str, checks: Checks) -> LlmProfile:
    """今のプロファイルを読むときの決まり（wire の表は llm-profiles.json と同じ平らな欄にして渡す）と、送り方・custom の決まりで確かめる。"""
    flat = {name: value for name, value in item.items() if name != "wire"}
    flat.update(item.get("wire", {}))
    try:
        profile = profile_from_item(flat, where)
    except LlmProfilesError as exc:
        raise BundleError(str(exc)) from None
    if checks.wire is not None and (problem := checks.wire(profile.wire)) is not None:
        raise BundleError(f"{where}.wire の {problem[0]} が、送り方の決まりに合いません（{problem[1]}）")
    if profile.custom is not None and checks.custom is not None and (problem := checks.custom(profile.custom)) is not None:
        raise BundleError(f"{where}.custom の {problem[0]} が、custom の決まりに合いません（{problem[1]}）")
    return profile


def read_bundle(path: Path, checks: Checks) -> Bundle:
    """ファイルを読んで確かめる。1つでも違えば BundleError（場所・欄・理由の種類だけ。値は入れない）。何も書かない。"""
    _need_checks(checks)
    label = path.name
    raw = _read_bytes(path)
    digest = hashlib.sha256(raw).hexdigest()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise BundleError(f"{label}: UTF-8 の文字ではありません") from None
    try:
        data = json.loads(text, parse_constant=_constant)
    except RecursionError:
        raise _too_deep(label) from None
    except ValueError:
        raise BundleError(f"{label}: JSON として読めません") from None
    if not _depth_ok(data):
        raise _too_deep(label)
    _check_names(data, label)
    check_keys(data, label, checks)
    connections = tuple(
        _connection(item, f"{label}: connections[{index}]", checks) for index, item in enumerate(data["connections"])
    )
    seen: set[str] = set()
    for index, profile in enumerate(connections):
        if _name_key(profile.name) in seen:
            raise BundleError(f"{label}: connections[{index}].name が前の件と同じです（大文字・小文字は区別しません）")
        seen.add(_name_key(profile.name))
    if not connections:
        raise BundleError(IMPORT_NOTHING)
    return Bundle(connections, len(data["prompts"]), digest)


def plan_names(bundle: Bundle, profiles: LlmProfiles | None) -> tuple[str, ...]:
    """足すときの名前。既存の名前と、先に決めた名前を避ける（重なれば「<名前> （取り込み）」、さらに重なれば「（取り込み 2）」…）。

    llm-profiles.json がまだ無い（``profiles`` が None）ときは、先に1件目「既定」を作るので、「既定」があるものとして決める。
    """
    existing = [p.name for p in profiles.profiles] if profiles is not None else [DEFAULT_PROFILE_NAME]
    used = {_name_key(name) for name in existing}
    chosen: list[str] = []
    for profile in bundle.connections:
        fresh = profile.name
        if _name_key(fresh) in used:
            candidates = (imported_profile_name(profile.name, n) for n in itertools.count(1))
            fresh = next(c for c in candidates if _name_key(c) not in used)
        used.add(_name_key(fresh))
        chosen.append(fresh)
    return tuple(chosen)


def current_profiles(llm_path: Path) -> LlmProfiles | None:
    """今のプロファイル（無ければ None）。読めなければ BundleError。"""
    try:
        return load_profiles(llm_path)
    except LlmProfilesError as exc:
        raise BundleError(str(exc)) from None


@contextmanager
def _locked(llm_path: Path) -> Iterator[None]:
    """プロファイルのファイルの排他（取れないときは BundleError）。"""
    try:
        with profiles_locked(llm_path):
            yield
    except LlmProfilesError as exc:
        raise BundleError(str(exc)) from None


def import_bundle(
    source: Path, digest: str, names: tuple[str, ...], llm_path: Path, checks: Checks
) -> tuple[LlmProfile, ...]:
    """確かめの後に足す。ファイルを読み直し、ハッシュと決めた名前が確かめたときと同じときだけ足す（違えば BundleChanged）。

    足したプロファイルを返す。既存のプロファイル・使用中・フォルダの許可・保管庫は変えない。書くのは1回だけ。
    """
    with _locked(llm_path):
        bundle = read_bundle(source, checks)
        if bundle.digest != digest:
            raise BundleChanged(IMPORT_CHANGED)
        if plan_names(bundle, current_profiles(llm_path)) != names:
            raise BundleChanged(IMPORT_CHANGED)
        renamed = tuple(replace(p, name=n) for p, n in zip(bundle.connections, names, strict=True))
        try:
            return add_imported_profiles(llm_path, renamed, create_first_if_missing=True)
        except LlmProfilesError as exc:
            raise BundleError(str(exc)) from None


# --- 確認の一覧 ---


def destination_of(profile: LlmProfile) -> str:
    """接続先の見せ方。custom は URL、既定の接続先は「既定（<URL>）」、CLI は「手元の CLI」。"""
    if profile.api_format in CLI_FORMATS:
        return "手元の CLI"
    if profile.api_format == CUSTOM_HTTP_JSON:
        return visible_text(profile.custom.url if profile.custom is not None else "")
    if profile.base_url:
        return visible_text(profile.base_url)
    default = default_base_url(profile.api_format)
    return f"既定（{default}）" if default else "既定"


def import_rows(bundle: Bundle, names: tuple[str, ...]) -> tuple[ImportRow, ...]:
    """確認の一覧：足す名前・形式・モデル・接続先（http:// には警告）。値は見た目をごまかせない形にしてある。"""
    rows: list[ImportRow] = []
    for profile, name in zip(bundle.connections, names, strict=True):
        warning = http_warning(
            profile.api_format,
            profile.base_url or "",
            profile.custom.url if profile.custom is not None else "",
        )
        rows.append(
            ImportRow(
                name=visible_text(name),
                api_format=API_FORMAT_SHORT.get(profile.api_format, visible_text(profile.api_format)),
                model=visible_text(profile.model or "") or "（未設定）",
                destination=destination_of(profile),
                warning=warning,
            )
        )
    return tuple(rows)
