"""保護された値を「場所・名前 → 値」の表にする（REQ-25）。監査ログの ``protected_setting_changed`` の「場所」「名前」と同じ形。

- ``config.toml``：名前は ``safety.approval_stage``・``safety.host_key_auto_accept``・``safety.llm_profiles_default``（REQ-70。全体の既定の
  LLM プロファイル。値はフォルダの LLM の許可と同じ ``"none"``・``"all"``・ID の並び。``"inherit"`` は無い）（``safety.target_check_mode`` は設定ファイルの項目としては残るが、
  効いていないので公開の前に画面・CLI から隠した。ここには入れない。REQ-68）
- ``folder:東京/本社``：名前は ``llm_profiles``・``must_approve.unknown`` など4つ・``host_key_auto_accept``・``rag_cases``（REQ-75。RAG で検索する案件。値は ``"inherit"``・``"none"``・案件の名前の並び）
- ``device:core1``：名前は ``folder``（機器が入っているフォルダのパス）。機器名は大文字・小文字を区別しない
- ``rules:<機種>``（REQ-84）：名前は ``overrides``。コマンドの分類の上書き（user-rules/overrides.json）を、1件ずつ決まった形の JSON 文字列にした並び。記録が無ければ空の並び（上書きなし）
- ``llm-profile:<プロファイルの id>``（REQ-72）：名前は ``local_llm``（真偽。「PC 内の LLM」の印。置き場所は llm-usage.toml の
  ``[profiles."<id>"]``。``llm-profiles.json`` には欄を足さない）。既定は偽（外部扱い）。真にするのは下げる向き（資料の既定が原文になる）

値は監査ログに書ける形（文字・真偽・文字の並び・無し）。フォルダの値は ``"inherit"``（親を引き継ぐ）・真偽。LLM の許可は
``"inherit"``・``"none"``（許可なし）・``"all"``（すべてのプロファイル。REQ-70）・プロファイルの ID の並び。機器の置き場所は、無ければ ``None``。
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from commandpilot.safety.classify.overrides import OverrideFormatError, RuleOverride, from_canonical
from commandpilot.settings.config import ApprovalStage, Config, Safety
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import (
    INHERIT,
    LIST_MODE,
    MUST_APPROVE_ITEMS,
    NO_PERMISSION,
    PERMISSION_ALL,
    DeviceList,
    LlmPermission,
)
from commandpilot.settings.rag_cases import cases_value

Value = str | bool | int | None | list[str]
Key = tuple[str, str]  # (正規にした場所, 名前)

CONFIG_PLACE: Final = "config.toml"
FOLDER_PREFIX: Final = "folder:"
DEVICE_PREFIX: Final = "device:"
LLM_PROFILE_PREFIX: Final = "llm-profile:"  # REQ-72：プロファイルごとの設定（llm-usage.toml）
P_LOCAL: Final = "local_llm"  # 「PC 内の LLM」の印

RULES_PREFIX: Final = "rules:"  # REQ-84：コマンドの分類の上書き（user-rules/overrides.json）。場所は rules:<機種>、名前は overrides
R_OVERRIDES: Final = "overrides"  # 値は、上書きを1件ずつ決まった形の JSON 文字列にした並び（常に許可と同じ持ち方）

S_APPROVAL_STAGE: Final = "safety.approval_stage"
S_AUTO_ACCEPT: Final = "safety.host_key_auto_accept"
S_LLM_DEFAULT: Final = "safety.llm_profiles_default"  # REQ-70：全体の既定の LLM プロファイル
CONFIG_SETTINGS: Final = (S_APPROVAL_STAGE, S_AUTO_ACCEPT, S_LLM_DEFAULT)

F_LLM: Final = "llm_profiles"
F_MUST_PREFIX: Final = "must_approve."
F_AUTO_ACCEPT: Final = "host_key_auto_accept"
# REQ-63：常に承認（値は ``AlwaysApprove.to_text()`` の文字の並び。記録の無い値・何も覚えていない値は空の並び）・AI のシェルの2つの設定（引き継ぐ・真偽）
F_ALWAYS_APPROVE: Final = "always_approve"
F_AI_SHELL_ENV: Final = "ai_shell_inherit_env"
F_AI_SHELL_RC: Final = "ai_shell_load_rc"
# REQ-75：RAG で検索する案件（値は ``"inherit"``・``"none"``・案件の名前の並び。記録の無い値は「引き継ぐ」＝いちばん上まで引き継ぐなら「なし」）
F_RAG_CASES: Final = "rag_cases"
FOLDER_SETTINGS: Final = (F_LLM, *(f"{F_MUST_PREFIX}{item}" for item in MUST_APPROVE_ITEMS), F_AUTO_ACCEPT,
                          F_ALWAYS_APPROVE, F_AI_SHELL_ENV, F_AI_SHELL_RC, F_RAG_CASES)
D_FOLDER: Final = "folder"

DEFAULT_SAFETY: Final = Safety()  # 組み込みの初期値（半自動・自動許可なし）


def folder_place(path: Sequence[str]) -> str:
    return f"{FOLDER_PREFIX}{model.folder_text(path)}"


def device_place(name: str) -> str:
    return f"{DEVICE_PREFIX}{name}"


def parse_folder_place(place: str) -> tuple[str, ...] | None:
    if not place.startswith(FOLDER_PREFIX):
        return None
    try:
        return model.parse_folder_path(place[len(FOLDER_PREFIX):])
    except model.FieldError:
        return None


def llm_profile_place(profile_id: str) -> str:
    return f"{LLM_PROFILE_PREFIX}{profile_id}"


def parse_llm_profile_place(place: str) -> str | None:
    if not place.startswith(LLM_PROFILE_PREFIX):
        return None
    profile_id = place[len(LLM_PROFILE_PREFIX):]
    return profile_id if profile_id.strip() else None


def rules_place(os_kind: str) -> str:
    return f"{RULES_PREFIX}{os_kind}"


def parse_rules_place(place: str) -> str | None:
    """``rules:<機種>`` の機種（無ければ None）。"""
    if not place.startswith(RULES_PREFIX):
        return None
    os_kind = place[len(RULES_PREFIX):]
    return os_kind if os_kind.strip() else None


def overrides_value(items: Sequence[RuleOverride]) -> list[str]:
    """上書きの並びの、監査ログに書く値（1件ずつ決まった形の JSON 文字列。項目の識別子の順にそろえる）。"""
    return [item.canonical() for item in sorted(items, key=lambda item: (item.ident, item.new))]


def overrides_from_value(value: object, os_kind: str | None = None) -> tuple[RuleOverride, ...]:
    """保存した値から上書きの並びを作る。読めない値・形の違う件・同じ項目への2件目は捨てる（何も上書きしていない扱い＝厳しい側）。"""
    if not isinstance(value, list):
        return ()
    found: list[RuleOverride] = []
    seen: set[tuple[str, str]] = set()
    for text in value:
        try:
            item = from_canonical(text)
        except (OverrideFormatError, TypeError):
            continue
        if os_kind is not None and item.os != os_kind:
            continue
        key = (item.os, item.ident)
        if key not in seen:
            seen.add(key)
            found.append(item)
    return tuple(found)


def parse_device_place(place: str) -> str | None:
    if not place.startswith(DEVICE_PREFIX):
        return None
    name = place[len(DEVICE_PREFIX):]
    return name if name.strip() else None


def place_key(place: str) -> str:
    """比べるための場所の形（機器名は大文字・小文字を区別しない）。"""
    name = parse_device_place(place)
    return f"{DEVICE_PREFIX}{model.name_key(name)}" if name is not None else place


def key_of(place: str, setting: str) -> Key:
    return (place_key(place), setting)


def llm_value(permission: LlmPermission) -> Value:
    if permission.mode == LIST_MODE:
        return list(permission.profile_ids)
    return permission.mode


def llm_from_value(value: object) -> LlmPermission:
    """保存した値から許可を作る。読めない値は「引き継ぐ」（初期値）。"""
    if isinstance(value, str) and value == NO_PERMISSION:
        return model.PERMISSION_NONE
    if isinstance(value, str) and value == model.ALL_MODE:
        return PERMISSION_ALL
    if isinstance(value, list) and value and all(isinstance(item, str) for item in value):
        try:
            return LlmPermission(LIST_MODE, model.check_profile_ids(value))
        except model.FieldError:
            return model.PERMISSION_INHERIT
    return model.PERMISSION_INHERIT


def llm_default_from_value(value: object) -> LlmPermission:
    """保存した値から全体の既定の許可を作る。読めない値・"inherit" は許可なし（厳しい側。全体の既定に「引き継ぐ」は無い）。"""
    permission = llm_from_value(value)
    return model.PERMISSION_NONE if permission.mode == INHERIT else permission


def tri_from_value(value: object) -> bool | str:
    """フォルダの真偽の値（引き継ぐ・オン・オフ）。読めない値は「引き継ぐ」。"""
    if value is True or value is False:
        return value
    return INHERIT


def always_value(entries: Sequence[model.AlwaysApprove]) -> Value:
    """フォルダの常に承認の、監査ログに書く値（1件ずつ決まった形の JSON 文字列にした並び）。"""
    return model.always_approve_texts(entries)


def always_from_value(value: object) -> tuple[model.AlwaysApprove, ...]:
    """保存した値から常に承認の並びを作る。読めない値・形の違う件は捨てる（何も覚えていない扱い＝厳しい側）。"""
    if not isinstance(value, list):
        return ()
    found: list[model.AlwaysApprove] = []
    for item in value:
        try:
            entry = model.AlwaysApprove.from_text(item)
        except model.FieldError:
            continue
        if entry not in found:
            found.append(entry)
    return tuple(found[: model.MAX_ALWAYS_APPROVE])


def neutral_value(setting: str) -> Value:
    """フォルダの値を「何も決めていない」に戻すときの値。常に承認は空の並び、ほかは ``"inherit"``。"""
    return [] if setting == F_ALWAYS_APPROVE else INHERIT


def is_neutral(setting: str, value: object) -> bool:
    if setting == F_ALWAYS_APPROVE:
        return (isinstance(value, list) and not value) or (isinstance(value, str) and value == INHERIT)
    return isinstance(value, str) and value == INHERIT


def must_item(setting: str) -> str | None:
    return setting[len(F_MUST_PREFIX):] if setting.startswith(F_MUST_PREFIX) else None


@dataclass(frozen=True)
class FileValue:
    """ファイルにある保護された値1件。``place`` は表示の形（機器名は書かれたまま）。"""

    place: str
    setting: str
    value: Value

    @property
    def key(self) -> Key:
        return key_of(self.place, self.setting)


def config_values(safety: Safety) -> dict[str, Value]:
    return {
        S_APPROVAL_STAGE: safety.approval_stage.value,
        S_AUTO_ACCEPT: safety.host_key_auto_accept,
        S_LLM_DEFAULT: llm_value(safety.llm_profiles_default),
    }


def folder_values(folder: model.Folder) -> dict[str, Value]:
    values: dict[str, Value] = {F_LLM: llm_value(folder.llm_profiles)}
    for item in MUST_APPROVE_ITEMS:
        values[f"{F_MUST_PREFIX}{item}"] = folder.must_approve[item]
    values[F_AUTO_ACCEPT] = folder.host_key_auto_accept
    values[F_ALWAYS_APPROVE] = always_value(folder.always_approve)
    values[F_AI_SHELL_ENV] = folder.ai_shell_inherit_env
    values[F_AI_SHELL_RC] = folder.ai_shell_load_rc
    values[F_RAG_CASES] = cases_value(folder.rag_cases)
    return values


def file_values(config: Config, devices: DeviceList, llm_local: Mapping[str, bool] | None = None,
                rule_overrides: Mapping[str, Sequence[RuleOverride]] | None = None) -> list[FileValue]:
    """ファイル（config.toml・devices.json・llm-usage.toml・user-rules/overrides.json）にある保護された値をすべて。llm_local はプロファイルの id → 「PC 内」の印
    （llm-usage.toml に書いてあるプロファイルだけ。書いていなければ外部扱い）。rule_overrides は機種 → 分類の上書き（REQ-84。ファイルにある機種だけ）。"""
    found = [FileValue(CONFIG_PLACE, name, value) for name, value in config_values(config.safety).items()]
    found.extend(FileValue(llm_profile_place(pid), P_LOCAL, flag) for pid, flag in (llm_local or {}).items())
    found.extend(FileValue(rules_place(os_kind), R_OVERRIDES, overrides_value(items)) for os_kind, items in (rule_overrides or {}).items())
    for path in devices.folder_paths():
        folder = devices.folder(path)
        assert folder is not None
        place = folder_place(path)
        found.extend(FileValue(place, name, value) for name, value in folder_values(folder).items())
    found.extend(FileValue(device_place(d.name), D_FOLDER, model.folder_text(d.folder)) for d in devices.devices)
    return found


def default_value(place: str, setting: str) -> Value:
    """組み込みの初期値（画面で保存した記録が無いときの「保存した値」）。"""
    if place == CONFIG_PLACE:
        return config_values(DEFAULT_SAFETY).get(setting)
    if place.startswith(FOLDER_PREFIX):
        return neutral_value(setting)
    if place.startswith(LLM_PROFILE_PREFIX):
        return False  # 「PC 内の LLM」の印は、記録が無ければ外部扱い（厳しい側）
    if place.startswith(RULES_PREFIX):
        return []  # 分類の上書きは、記録が無ければ何も上書きしていない（同梱の分類のまま。厳しい側）
    return None  # 機器の置き場所は無し


def stage_of(value: object) -> ApprovalStage:
    try:
        return ApprovalStage(value)  # type: ignore[arg-type]
    except ValueError:
        return DEFAULT_SAFETY.approval_stage


def iter_subtree(devices: DeviceList, path: tuple[str, ...]) -> Iterator[tuple[str, ...]]:
    """そのフォルダと、その下のすべてのフォルダのパス。"""
    for candidate in devices.folder_paths():
        if candidate[: len(path)] == path:
            yield candidate
