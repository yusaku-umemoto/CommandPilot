"""保護された設定を変える（REQ-25。ADR-0005 決定4）。**config.toml と devices.json の保護された値を書き換える口は、ここだけ。**

呼べるのは、画面（gui）・設定の取り込みの中核（safety/transfer/importing.py）・保護された設定の中核（safety/protected/operations.py。REQ-34）だけ。
CLI・flows・parts・tools・pilot_call は import しない（tests/test_protected_rules.py が見張る）。CLI は、中核を呼ぶ2ファイル
（cli/settings_cmd.py・cli/devices_edit_cmd.py）が、人が TTY で確かめたあとにだけ書く（確かめた印が要る。safety/protected/confirmed.py）。
変える口を CLI の引数・環境変数・依頼のファイルにつなげない。

流れ：

1. ``plan_change``：変更の前と後の「効いている値」を、すべての機器・フォルダ・全体で比べる。1つでも下がれば「下げる変更」
   （基準は今効いている値。手での書き換えを確かめる前の値）。何も書かない。
2. 下げる変更なら、画面が確認の画面（例と警告つき）を出し、人が「変更する」を押したら ``apply_plan``。
   上げる変更（安全側）は、確認なしですぐ ``apply_plan``（依頼書の Claude の判断）
3. ``apply_plan``：計画のときのファイルと今のファイルが違えば断る → **先に監査ログへ** ``protected_setting_changed``
   （場所・名前・前の値＝保存した値・後の値）→ そのあとでファイルを書く。監査ログに書けなければ、ファイルは書かない。
   ファイルを書けなかったときは、次の起動で「手での書き換え」として見つかり、安全なほうで動く

機器一覧の画面での直し（REQ-28）も、この道を通る（``plan_devices_edit``）。直す処理は settings/devices/editing.py、監査ログに残す中身は
placement.py（どちらも計算だけ）。機器のフォルダを移す・前に無かった聞く形を足すときは、必ず確認の窓を通る（``plan_change`` の機器の移動も同じ。
元に戻す変更を除く）。記録が1件も無い直し（ホストを直すだけなど）は、監査ログの場所が無くても書ける。devices.json を書く画面の口
（登録コマンドのフォルダの保存・資格情報の名前の変更）も、同じ鍵（``DEVICES_WRITE_LOCK``）の中で書く。

手での書き換えを確かめるときも、この道を通る：「この値を使う」（``adopt_changes``）は見つけた値への変更として扱い
（下げる値なら確認の画面）、記録だけを書く。「元に戻す」（``revert_changes``）は、保存した値をファイルへ書き戻して記録する。
"""

from __future__ import annotations

import copy
import hashlib
import json
import secrets
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Final

from commandpilot.safety.audit import AuditError, AuditLog
from commandpilot.safety.classify import RuleFormatError, load_rules
from commandpilot.safety.classify.loader import SUPPORTED_OS
from commandpilot.safety.classify.overrides import OverrideFormatError, RuleOverride, from_canonical, list_refs
from commandpilot.safety.protected.rules_file import read_file as read_overrides_file
from commandpilot.safety.protected.rules_file import write_file as write_overrides_file
from commandpilot.safety.protected import detect, guard, placement, rule_changes, values
from commandpilot.safety.protected.describe import Lowering
from commandpilot.safety.protected.guard import Eff, Effective, ProtectedPaths
from commandpilot.safety.protected.history import SavedState, read_saved
from commandpilot.safety.protected.values import Value
from commandpilot.settings.config import CONFIG_FILE_LOCK, ApprovalStage, Config, ConfigError, save_config
from commandpilot.settings.devices import editing, model
from commandpilot.settings.devices.model import INHERIT, NO_PERMISSION, DeviceList, FieldError, LoginPrompts
from commandpilot.settings.devices.store import DevicesFileError, save_devices
from commandpilot.settings import file_lock, rag_cases
from commandpilot.settings.credentials.naming import ref_key
from commandpilot.settings.llm_profiles import is_profile_id
from commandpilot.settings.llm_usage import LlmUsageError, save_local_llm
from commandpilot.settings.storage import memory

_APPLY_LOCK = CONFIG_FILE_LOCK  # config.toml を書く鍵は settings/config.py に1つ（[storage] の保存も同じ鍵。REQ-33）
# config.toml を書く口が順番に書くための鍵（REQ-27：表示とキーの保存も、この鍵の中で書く。安全の設定の確認を出したあとに
# config.toml が変わったら、``apply_plan`` が今までどおり「変わりました」と断る）
CONFIG_WRITE_LOCK = _APPLY_LOCK
# devices.json を書く画面の口（登録コマンドのフォルダの保存・資格情報の名前の変更で機器の参照を書き換える）も、この鍵の中で書く（REQ-28）。
# 片方の保存がもう片方を上書きしないため
DEVICES_WRITE_LOCK = _APPLY_LOCK
_MISSING = object()


class ChangeError(Exception):
    """変更を受け付けられない・書けない。``code`` は理由の種類、文は利用者向け（値は入れない）。"""

    def __init__(self, code: str, message: str, errors: Mapping[str, str] | None = None, **extra: Any) -> None:
        self.code = code
        self.message = message
        self.errors: dict[str, str] = dict(errors or {})  # 機器の欄ごとの誤りの理由（REQ-28）
        self.extra: dict[str, Any] = extra  # 画面へ添える値（踏み台に使っている機器・中身の数など）
        super().__init__(message)


@dataclass(frozen=True)
class SettingChange:
    """変更1件。``before`` を渡すと、監査ログの「前の値」にそれを使う（元に戻すとき。普通は保存した値）。"""

    place: str
    setting: str
    value: Value
    before: object = _MISSING


@dataclass(frozen=True)
class PlannedItem:
    place: str
    setting: str
    before: Value
    after: Value

    def as_dict(self) -> dict[str, object]:
        return {"place": self.place, "setting": self.setting, "before": self.before, "after": self.after}


@dataclass(frozen=True)
class MovedDevice:
    """移す機器1台：移す前に今効いている値と、移した後に効く値（確認の窓に並べて見せる）。"""

    device: str
    old_folder: str
    new_folder: str
    before: Eff
    after: Eff


@dataclass(frozen=True)
class TargetChange:
    """設定の取り込みで、資格情報がひも付く今の機器の接続先が変わる1台（確認の窓に前後を出す）。
    ``rows`` は（欄の名前, 前, 後）の並び。手元の保管庫のパスワードが、新しい接続先へ送られうる。"""

    device: str
    credential: str
    rows: tuple[tuple[str, str, str], ...]


@dataclass(frozen=True)
class ChangePlan:
    token: str
    items: tuple[PlannedItem, ...]
    lowerings: tuple[Lowering, ...]
    new_config: Config
    new_devices: DeviceList
    config_changed: bool
    devices_changed: bool
    digest: tuple[str, str]  # 計画のときの config.toml・devices.json の中身の印
    # REQ-28：機器一覧の画面の直し。書く記録（置き場所・名前の引き継ぎ・聞く形など。``items`` のあとに順に書く）、移す機器、
    # 足す・変える聞く形、何が起きたかの記述
    records: tuple[placement.AuditRecord, ...] = ()
    moves: tuple[MovedDevice, ...] = ()
    prompt_adds: tuple[editing.PromptChange, ...] = ()
    # REQ-34：フォルダの聞く形の変更（効く形の前と後。足す形が無いものも入る。CLI の確認が全部見せる）
    folder_prompt_changes: tuple[editing.PromptChange, ...] = ()
    edit: editing.EditChange | None = field(default=None, compare=False)
    # REQ-30：フォルダを別のフォルダの中へ移す（移すフォルダ自身の、前のパスと後のパス。中が空でも必ず確認が要る）と、中の機器の数
    folder_moves: tuple[tuple[str, str, int], ...] = ()
    # REQ-98：AI から頼まれた、中身ごとのフォルダの削除・その戻しで、フォルダの保護された設定が消える・戻る（画面・CLI の直しは作らない。あれば確認の窓が要る）
    folder_settings: tuple[editing.FolderSettingsChange, ...] = ()
    # REQ-32：設定の取り込み。保護された設定が1つでも変わる（上がるだけでも）ときは、必ず確認を通す
    import_confirm: bool = False
    # 設定の取り込みで、資格情報がひも付く今の機器の接続先（ホスト・ポート・接続の種類・踏み台・資格情報の参照）が変わる機器。
    # 手元のパスワードが新しい接続先へ送られうるので、あれば必ず確認を通す（import_confirm に含める）
    target_changes: tuple[TargetChange, ...] = ()
    # 機器一覧の取り込みで、新しく足す機器が保存済みの認証情報を使うもの（行き先は取り込むファイルの値）。保存したパスワードが、ファイルの用意した接続先へ送られうるので、
    # あれば必ず確認を通す（needs_confirm に含める）。``plan_devices_edit`` の ``credential_check`` が真を返した機器だけが入る
    credential_adds: tuple[TargetChange, ...] = ()
    # 計画のときの「保存した値」（監査ログから読んだ値。下げる向きの判定の基準）の印。``apply_plan`` が、今の監査ログから読んだ値の印と比べる
    # （空なら比べない）。監査ログの末尾そのものは、確認を出している間にも承認などの記録で進むので、印にしない
    saved_digest: str = ""
    # REQ-72：llm-usage.toml へ書く「PC 内の LLM」の印（プロファイルの id と値。ファイルの値が変わるものだけ）と、計画のときのファイルの印
    usage_changes: tuple[tuple[str, bool], ...] = ()
    usage_digest: str = ""
    # REQ-84：user-rules/overrides.json へ書く機種ごとの上書き（ファイルの値が変わる機種だけ。常に全部を書き直す）と、計画のときのファイルの印、
    # 監査ログ（rule_override_changed）に書く、場所ごとの変更の行
    rules_changes: tuple[tuple[str, tuple[RuleOverride, ...]], ...] = ()
    rules_digest: str = ""
    rule_rows: tuple[tuple[str, tuple[dict[str, Any], ...]], ...] = ()

    @property
    def needs_confirm(self) -> bool:
        """確認の窓が要るか：効く値が下がる、機器のフォルダを移す（安全側に変わる移動も。依頼書「移す前に見せて確かめる」）、
        フォルダを移す（効く設定が変わらないときも。決定者の回答 2026-11-16）、前に無かった聞く形を足す、
        設定の取り込みで保護された設定が変わる（REQ-32）。"""
        return bool(self.lowerings or self.moves or self.prompt_adds or self.folder_moves or self.import_confirm or self.folder_settings
                    or self.credential_adds)


@dataclass(frozen=True)
class Applied:
    items: int
    config_written: bool
    devices_written: bool


def move_device_change(device_name: str, folder_path: str) -> SettingChange:
    """機器のフォルダの移動（保護された設定の変更）。機器の追加・直す・消す画面（REQ-28）が、確認と記録にこの仕組みを使う。"""
    return SettingChange(values.device_place(device_name), values.D_FOLDER, folder_path)


# ---- 値の確かめ ----
def _bad(message: str) -> ChangeError:
    return ChangeError("invalid_input", message)


def _normalize(place: str, setting: str, value: Value) -> Value:
    """変更の値を確かめて、書ける形にそろえる。"""
    if place == values.CONFIG_PLACE:
        if setting == values.S_APPROVAL_STAGE:
            try:
                return ApprovalStage(value).value  # type: ignore[arg-type]
            except ValueError:
                raise _bad("承認モードは manual・semi_auto・auto のいずれかを指定してください") from None
        if setting == values.S_AUTO_ACCEPT:
            if not isinstance(value, bool):
                raise _bad("true か false で渡してください")
            return value
        if setting == values.S_LLM_DEFAULT:  # REQ-70：全体の既定。「引き継ぐ」は無い
            if isinstance(value, str) and value in (NO_PERMISSION, model.ALL_MODE):
                return value
            if isinstance(value, list):
                try:
                    return list(model.check_profile_ids(value))
                except FieldError as exc:
                    raise _bad(str(exc)) from None
            raise _bad('全体の既定の LLM プロファイルは "none"・"all"・ID の並びのどれかにしてください')
        raise _bad("知らない設定の名前です")
    if place.startswith(values.FOLDER_PREFIX):
        if setting == values.F_LLM:
            if isinstance(value, str) and value in (INHERIT, NO_PERMISSION, model.ALL_MODE):
                return value
            if isinstance(value, list):
                try:
                    return list(model.check_profile_ids(value))
                except FieldError as exc:
                    raise _bad(str(exc)) from None
            raise _bad('使ってよい LLM プロファイルは "inherit"・"none"・"all"・ID の並びのどれかにしてください')
        if setting == values.F_RAG_CASES:  # REQ-75：RAG で検索する案件（"inherit"・"none"・案件の値＝識別子か名前の並び）
            if isinstance(value, str) and value in (INHERIT, NO_PERMISSION):
                return value
            if isinstance(value, list):
                try:
                    return list(rag_cases.check_case_names(value))
                except ValueError as exc:
                    raise _bad(str(exc)) from None
            raise _bad('RAG で検索する案件は "inherit"・"none"・案件の値（識別子か名前）の並びのどれかにしてください')
        if setting == values.F_ALWAYS_APPROVE:  # REQ-63：1件ずつ決まった形の JSON 文字列にした並び（"inherit" は空の並び）
            if isinstance(value, str) and value == INHERIT:
                return []
            if isinstance(value, list):
                try:
                    return model.always_approve_texts(model.always_approve_from_texts(value))
                except FieldError as exc:
                    raise _bad(str(exc)) from None
            raise _bad("内部エラー：要求の形式が正しくありません（コード：always_approve）")
        if setting in (values.F_AUTO_ACCEPT, values.F_AI_SHELL_ENV, values.F_AI_SHELL_RC) or values.must_item(setting) in model.MUST_APPROVE_ITEMS:
            if value is True or value is False or (isinstance(value, str) and value == INHERIT):
                return value
            raise _bad('"inherit"・true・false のどれかにしてください')
        raise _bad("知らない設定の名前です")
    if place.startswith(values.LLM_PROFILE_PREFIX):  # REQ-72：プロファイルごとの「PC 内の LLM」の印
        profile_id = values.parse_llm_profile_place(place)
        if profile_id is None or not is_profile_id(profile_id) or setting != values.P_LOCAL:
            raise _bad("知らない設定の名前です")
        if not isinstance(value, bool):
            raise _bad("true か false で渡してください")
        return value
    if place.startswith(values.RULES_PREFIX):  # REQ-84：コマンドの分類の上書き。値は、上書きを1件ずつ決まった形の JSON 文字列にした並び
        os_kind = values.parse_rules_place(place)
        if os_kind is None or os_kind not in SUPPORTED_OS or setting != values.R_OVERRIDES:
            raise _bad("知らない設定の名前です")
        if not isinstance(value, list) or not all(isinstance(text, str) for text in value):
            raise _bad("上書きは、決まった形の文字の並びで渡してください")
        found: dict[str, RuleOverride] = {}
        for text in value:
            try:
                item = from_canonical(text)
            except OverrideFormatError as exc:
                raise _bad(f"上書きの形が違います：{exc}") from None
            if item.os != os_kind:
                raise _bad("上書きの機種が、場所の機種と違います")
            if item.ident in found:
                raise _bad("同じ項目への上書きが2つあります")
            found[item.ident] = item
        return values.overrides_value(list(found.values()))
    if place.startswith(values.DEVICE_PREFIX):
        if setting != values.D_FOLDER:
            raise _bad("知らない設定の名前です")
        if not isinstance(value, str):
            raise _bad("フォルダのパスは文字で渡してください")
        try:
            return model.folder_text(model.parse_folder_path(value))
        except FieldError as exc:
            raise _bad(str(exc)) from None
    raise _bad("知らない場所です")


def _apply_one(config: Config, devices: DeviceList, place: str, setting: str, value: Value) -> Config:
    """``devices`` はその場で直す（呼び出し側が写しを渡す）。直した config を返す。"""
    if place == values.CONFIG_PLACE:
        field_name = setting.removeprefix("safety.")
        new_value: Any = value
        if setting == values.S_APPROVAL_STAGE:
            new_value = ApprovalStage(value)
        elif setting == values.S_LLM_DEFAULT:
            new_value = values.llm_default_from_value(value)
        return replace(config, safety=replace(config.safety, **{field_name: new_value}))
    if place.startswith(values.FOLDER_PREFIX):
        path = values.parse_folder_place(place)
        folder = devices.folder(path) if path is not None else None
        if folder is None:
            raise ChangeError("not_found", "そのフォルダがありません")
        if setting == values.F_LLM:
            folder.llm_profiles = values.llm_from_value(value) if value != INHERIT else model.PERMISSION_INHERIT
        elif setting == values.F_AUTO_ACCEPT:
            folder.host_key_auto_accept = value  # type: ignore[assignment]
        elif setting == values.F_RAG_CASES:
            folder.rag_cases = rag_cases.cases_from_value(value)  # "inherit" は読めない値と同じ「引き継ぐ」
        elif setting == values.F_ALWAYS_APPROVE:
            folder.always_approve = values.always_from_value(value)
        elif setting == values.F_AI_SHELL_ENV:
            folder.ai_shell_inherit_env = value  # type: ignore[assignment]
        elif setting == values.F_AI_SHELL_RC:
            folder.ai_shell_load_rc = value  # type: ignore[assignment]
        else:
            folder.must_approve = {**folder.must_approve, str(values.must_item(setting)): value}  # type: ignore[dict-item]
        return config
    if place.startswith(values.LLM_PROFILE_PREFIX):
        return config  # llm-usage.toml へ書く値は、plan_change が別に集める（usage_changes）
    if place.startswith(values.RULES_PREFIX):
        return config  # user-rules/overrides.json へ書く値は、plan_change が別に集める（rules_changes）
    name = values.parse_device_place(place)
    index = next((i for i, d in enumerate(devices.devices) if model.name_key(d.name) == model.name_key(name or "")), None)
    if index is None:
        raise ChangeError("not_found", "その機器が機器一覧にありません")
    path = model.parse_folder_path(str(value))
    if devices.chain(path) is None:
        raise ChangeError("not_found", "そのフォルダがありません")
    devices.devices[index] = replace(devices.devices[index], folder=path)
    return config


def _file_value(config: Config, devices: DeviceList, place: str, setting: str, llm_local: Mapping[str, bool] | None = None,
                rules: Mapping[str, tuple[RuleOverride, ...]] | None = None) -> Value:
    for item in values.file_values(config, devices, llm_local, rules):
        if item.key == values.key_of(place, setting):
            return item.value
    if place.startswith(values.LLM_PROFILE_PREFIX):
        return False  # llm-usage.toml に書いていないプロファイルは外部扱い
    if place.startswith(values.RULES_PREFIX):
        return []  # user-rules/overrides.json に書いていない機種は、上書きなし
    return None


def _digest(path: Path | None) -> str:
    if path is None:
        return ""
    if memory.is_placed(path):  # モード②③（REQ-33）：メモリの置き場所
        return memory.digest(path)
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return ""
    except OSError as exc:
        raise ChangeError("config_error", f"{path}: 読めません（{exc.strerror or type(exc).__name__}）") from None


def _load(paths: ProtectedPaths) -> Effective:
    try:
        return guard.load_effective(paths)
    except (ConfigError, DevicesFileError) as exc:
        raise ChangeError("config_error", f"設定ファイルが読めないので変えられません：{exc}") from None


def saved_digest(saved: SavedState) -> str:
    """「保存した値」（監査ログから読んだ値と、読めなかったときの理由）の印。計画のときと書くときで、下げる向きの判定の基準が変わっていないかを見る。"""
    rows = sorted([place, setting, value] for (place, setting), value in saved.recorded.items())
    text = json.dumps({"recorded": rows, "problem": saved.problem}, ensure_ascii=False, sort_keys=True, default=repr)
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


# ---- 計画 ----
def plan_change(paths: ProtectedPaths, changes: Sequence[SettingChange]) -> ChangePlan:
    """変更の計画を作る（何も書かない）。誤りは ``ChangeError``。"""
    if paths.config_file is None or paths.devices_file is None:
        raise ChangeError("invalid_input", "設定ファイルの場所が決まっていません")
    if not changes:
        raise _bad("変える設定がありません")
    pre = _load(paths)
    digest = (_digest(paths.config_file), _digest(paths.devices_file))
    new_config = pre.config
    new_devices = DeviceList(roots=copy.deepcopy(pre.devices.roots), devices=list(pre.devices.devices))
    new_local = dict(pre.llm_local_file)  # REQ-72：llm-usage.toml の「PC 内の LLM」の印（変えるものを重ねる）
    new_rules: dict[str, tuple[RuleOverride, ...]] = dict(pre.rules_file)  # REQ-84：user-rules/overrides.json の上書き（変えるものを重ねる）
    items: list[PlannedItem] = []
    recorded = dict(pre.saved.recorded)
    for change in changes:
        if not isinstance(change, SettingChange) or not isinstance(change.place, str) or not isinstance(change.setting, str):
            raise _bad("変更の形が違います")
        after = _normalize(change.place, change.setting, change.value)
        before = pre.saved.get(change.place, change.setting) if change.before is _MISSING else change.before
        current = _file_value(new_config, new_devices, change.place, change.setting, new_local, new_rules)
        local_id = values.parse_llm_profile_place(change.place)
        if local_id is not None:
            new_local[local_id] = bool(after)
        rules_os = values.parse_rules_place(change.place)
        if rules_os is not None:
            new_rules[rules_os] = values.overrides_from_value(after, rules_os)
        new_config = _apply_one(new_config, new_devices, change.place, change.setting, after)
        if (change.before is _MISSING and detect.same_value(before, after) and detect.same_value(current, after)):
            continue  # 何も変わらない
        items.append(PlannedItem(change.place, change.setting, before, after))  # type: ignore[arg-type]
        recorded[values.key_of(change.place, change.setting)] = after
    try:
        model.check_device_list(new_devices)
    except FieldError as exc:
        raise _bad(str(exc)) from None
    post_saved = SavedState(recorded=recorded, problem=pre.saved.problem, reported=dict(pre.saved.reported))
    post = guard.compute(new_config, new_devices, post_saved, new_local, new_rules)
    usage_changes = tuple(
        (pid, flag) for pid, flag in sorted(new_local.items()) if pre.llm_local_file.get(pid, False) is not flag
    )
    if usage_changes and paths.usage_file is None:
        raise ChangeError("invalid_input", "llm-usage.toml の場所が決まっていません")
    rules_changes = tuple(
        (os_kind, tuple(new_rules[os_kind])) for os_kind in sorted(new_rules)
        if values.overrides_value(new_rules[os_kind]) != values.overrides_value(pre.rules_file.get(os_kind, ()))
    )
    if rules_changes and paths.overrides_file is None:
        raise ChangeError("invalid_input", "user-rules/overrides.json の場所が決まっていません")
    if rules_changes and pre.rules_file_errors:
        raise ChangeError("config_error", "user-rules/overrides.json が読めないので、分類の上書きは変えられません："
                          + "；".join(error.text() for error in pre.rules_file_errors))
    rule_rows = tuple(
        (item.place, tuple(row.row() for row in rule_changes.diff(values.overrides_from_value(item.before), values.overrides_from_value(item.after))))
        for item in items if values.parse_rules_place(item.place) is not None
    )
    rule_lowerings = _rule_lowerings(paths, pre, post)
    # 機器のフォルダを移す変更は、必ず確認の窓を通す（REQ-28）。元に戻す（前の値を指定した変更）は、保存した値へ戻すだけなので除く
    pairs: list[tuple[str, str, tuple[str, ...], tuple[str, ...]]] = []
    for item in items:
        name = values.parse_device_place(item.place)
        source = next((c for c in changes if c.place == item.place and c.setting == item.setting), None)
        if name is None or item.setting != values.D_FOLDER or source is None or source.before is not _MISSING:
            continue
        old_device = pre.devices.find_device(name)
        if old_device is not None and isinstance(item.after, str):
            pairs.append((old_device.name, old_device.name, old_device.folder, model.parse_folder_path(item.after)))
    return ChangePlan(
        token=secrets.token_urlsafe(16),
        items=tuple(items),
        lowerings=(*_lowerings(pre, post), *rule_lowerings),
        new_config=new_config,
        new_devices=new_devices,
        config_changed=new_config != pre.config,
        devices_changed=new_devices != pre.devices,
        digest=digest,
        moves=_moves(pre, post, pairs),
        usage_changes=usage_changes,
        usage_digest=_digest(paths.usage_file) if usage_changes else "",
        rules_changes=rules_changes,
        rules_digest=_digest(paths.overrides_file) if rules_changes else "",
        rule_rows=rule_rows,
        saved_digest=saved_digest(pre.saved),
    )


def _rule_lowerings(paths: ProtectedPaths, pre: Effective, post: Effective) -> list[Lowering]:
    """分類の上書きで、今効いている分類が軽くなる行（REQ-84）。機種ごとに、変更の行・当たるコマンドの例をまとめる。"""
    result: list[Lowering] = []
    oses = sorted({*pre.rules_file, *post.rules_file, *(values.parse_rules_place(key[0]) or "" for key in post.saved.recorded
                                                         if key[1] == values.R_OVERRIDES), *(values.parse_rules_place(key[0]) or ""
                                                                                            for key in pre.saved.recorded if key[1] == values.R_OVERRIDES)} - {""})
    for os_kind in oses:
        rows = rule_changes.weakening(rule_changes.diff(pre.rule_overrides(os_kind), post.rule_overrides(os_kind)))
        if not rows:
            continue
        examples: dict[str, str] = {}
        if os_kind in SUPPORTED_OS:
            try:
                rules = load_rules(os_kind, user_rules_dir=paths.overrides_file.parent if paths.overrides_file is not None else None)
                examples = {ref.ident: ref.example for ref in list_refs(rules)}
            except (RuleFormatError, ModuleNotFoundError):
                examples = {}
        notes = tuple(f"{os_kind}：{row.text()}" for row in rows)
        shown = tuple(dict.fromkeys(f"{examples[row.override.ident]}" for row in rows if examples.get(row.override.ident)))
        result.append(Lowering(values.R_OVERRIDES, rule_notes=notes, rule_examples=shown))
    return result


def _moves(pre: Effective, post: Effective, pairs: Sequence[tuple[str, str, tuple[str, ...], tuple[str, ...]]]) -> tuple[MovedDevice, ...]:
    """移す機器ごとの、今効いている値と移した後に効く値。``pairs`` は（元の名前, 移した後の名前, 今のファイルのフォルダ, 移す先）。
    「元」のフォルダには、保存した置き場所（画面で最後に確かめた置き場所。監査ログの「前の値」と同じ）が文字であればそれを出し、
    無いときだけ今のファイルのフォルダを出す（手で移された機器でも、確認の窓の上の行と移動の表が食い違わないように）。"""
    result: list[MovedDevice] = []
    for old_name, new_name, old_folder, new_folder in pairs:
        old, new = pre.devices.find_device(old_name), post.devices.find_device(new_name)
        if old is None or new is None:
            continue
        saved = pre.saved.get(values.device_place(old.name), values.D_FOLDER)
        shown = saved if isinstance(saved, str) and saved.strip() else model.folder_text(old_folder)
        result.append(MovedDevice(new.name, shown, model.folder_text(new_folder),
                                  pre.device_effs(old)[2], post.device_effs(new)[2]))
    return tuple(result)


def _lowerings(pre: Effective, post: Effective, device_map: Mapping[str, str] | None = None,
               folder_map: Mapping[tuple[str, ...], tuple[str, ...]] | None = None) -> list[Lowering]:
    """``device_map`` は（移した後の名前を見る形 → 前の名前）、``folder_map`` は（新しいパス → 古いパス）。名前を変えた機器・フォルダを、前の値と比べるため。"""
    result: list[Lowering] = []
    global_lowered = guard.lowered_global(pre.effective_global, post.effective_global)
    device_dims: dict[str, list[str]] = {}
    added: dict[str, list[str]] = {}
    added_always: list[str] = []  # REQ-63：新しく承認なしで送られるようになる常に承認（決まった形の JSON 文字列）

    def note_always(before: Eff, after: Eff) -> None:
        known = {source.entry for source in before.always_approve}
        for source in after.always_approve:
            text = source.entry.to_text()
            if source.entry not in known and text not in added_always:
                added_always.append(text)

    all_added: list[bool] = []  # REQ-70：「すべてのプロファイル」が新しく効くところがあるか（空でなければ真）

    def note_llm(before: Eff, after: Eff) -> None:
        bucket = added.setdefault(values.F_LLM, [])
        bucket.extend(p for p in after.llm_profiles if p not in before.llm_profiles and p not in bucket)
        if after.llm_all and not before.llm_all and not all_added:
            all_added.append(True)

    def note_cases(before: Eff, after: Eff) -> None:  # REQ-75：新しく結ばれる案件の名前（重ねない）
        bucket = added.setdefault(values.F_RAG_CASES, [])
        bucket.extend(name for name in after.rag_cases if name not in before.rag_cases and name not in bucket)

    for device in post.devices.devices:
        old = pre.devices.find_device((device_map or {}).get(model.name_key(device.name), device.name))
        if old is None:
            continue
        before = pre.device_effs(old)[2]
        after = post.device_effs(device)[2]
        for dim in guard.lowered_dimensions(before, after):
            device_dims.setdefault(dim, []).append(device.name)
            if dim == values.F_RAG_CASES:
                note_cases(before, after)
            if dim == values.F_LLM:
                note_llm(before, after)
            if dim == values.F_ALWAYS_APPROVE:
                note_always(before, after)
    folder_dims: dict[str, list[str]] = {}
    for path in post.devices.folder_paths():
        view_before, view_after = pre.folder_view((folder_map or {}).get(path, path)), post.folder_view(path)
        if view_before is None or view_after is None:
            continue
        for dim in guard.lowered_dimensions(view_before.effective, view_after.effective):
            folder_dims.setdefault(dim, []).append(model.folder_text(path))
            if dim == values.F_RAG_CASES:
                note_cases(view_before.effective, view_after.effective)
            if dim == values.F_LLM:
                note_llm(view_before.effective, view_after.effective)
            if dim == values.F_ALWAYS_APPROVE:
                note_always(view_before.effective, view_after.effective)
    for setting in global_lowered:
        if setting == values.S_APPROVAL_STAGE:
            result.append(Lowering(setting, stage_from=pre.effective_global.approval_stage.value,
                                   stage_to=post.effective_global.approval_stage.value))
        elif setting == values.S_AUTO_ACCEPT:  # 全体の自動許可：影響する機器・フォルダもここにまとめる
            result.append(Lowering(setting, tuple(device_dims.pop(values.F_AUTO_ACCEPT, [])),
                                   tuple(folder_dims.pop(values.F_AUTO_ACCEPT, []))))
        elif setting == values.S_LLM_DEFAULT:
            # 全体の既定：継承で影響を受ける機器・フォルダもここにまとめる（フォルダごとの項目には出さない）
            result.append(Lowering(setting, tuple(device_dims.pop(values.F_LLM, [])), tuple(folder_dims.pop(values.F_LLM, [])),
                                   tuple(added.get(values.F_LLM, [])), all_profiles=bool(all_added),
                                   global_default=True))
        else:
            result.append(Lowering(setting))
    for dim in values.FOLDER_SETTINGS:
        if dim in device_dims or dim in folder_dims:
            result.append(Lowering(dim, tuple(device_dims.get(dim, [])), tuple(folder_dims.get(dim, [])),
                                   tuple(added.get(dim, [])) if dim != values.F_RAG_CASES else (),
                                   added_always=tuple(added_always) if dim == values.F_ALWAYS_APPROVE else (),
                                   added_cases=tuple(added.get(dim, [])) if dim == values.F_RAG_CASES else (),
                                   all_profiles=dim == values.F_LLM and bool(all_added)))
    newly_local = guard.lowered_local(pre, post)  # REQ-72：新しく「PC 内の LLM」として効くプロファイル（資料の既定が原文になる）
    if newly_local:
        result.append(Lowering(values.P_LOCAL, added_profiles=tuple(newly_local)))
    return result


# ---- 機器一覧の画面の直し（REQ-28）----
def plan_devices_edit(paths: ProtectedPaths, operate: Callable[[DeviceList], editing.EditResult],
                      source: str = placement.SOURCE_SCREEN, requested_by: str | None = None,
                      credential_check: Callable[[str], bool] | None = None) -> ChangePlan:
    """機器一覧を直す計画を作る（何も書かない）。流れは ``plan_change`` と同じ：今のファイルの印を取り、``operate``
    （settings/devices/editing.py の足す・直す・消す・複製・フォルダの操作）を今の機器一覧に当て、監査ログに書く記録を作り、
    保存した値に記録を重ねた「後」の効く値を計算する。誤りは ``ChangeError``（``errors`` に欄ごとの理由）。

    確認が要るのは、機器のフォルダを移すとき・前に無かった聞く形を足すとき・ほかの操作でも効く値が下がるとき。
    記録が要る操作は、監査ログに書けない（場所が無い・鎖が切れている・読めない）ときは断る。
    ``requested_by``（REQ-97）は、AI から頼まれた登録・戻しの印（``ai``）。置き場所の記録・保護された設定の変更の記録に、省ける欄として入る。
    ``credential_check`` は、機器の取り込みが渡す：認証情報の名前が保存済みなら真を返す。足す機器がそういう名前を使うときは、必ず確認を通す（``credential_adds``）。"""
    if paths.config_file is None or paths.devices_file is None:
        raise ChangeError("invalid_input", "設定ファイルの場所が決まっていません")
    pre = _load(paths)
    digest = (_digest(paths.config_file), _digest(paths.devices_file))
    try:
        result = operate(pre.devices)
    except editing.EditError as exc:
        raise ChangeError(exc.code, exc.message, exc.errors, **exc.extra) from None
    records = placement.build_records(pre, result.change, result.devices, source, requested_by)
    if records:
        if paths.audit_file is None:
            raise ChangeError("audit_unavailable", "監査ログの場所が決まっていないので変えていません")
        if pre.saved.problem:
            raise ChangeError("audit_error", f"監査ログに書けないので変えていません（{pre.saved.problem}）")
    try:
        model.check_device_list(result.devices)
    except FieldError as exc:
        raise _bad(str(exc)) from None
    post_saved = SavedState(recorded=placement.overlay(pre.saved.recorded, records), problem=pre.saved.problem,
                            reported=dict(pre.saved.reported))
    post = guard.compute(pre.config, result.devices, post_saved)
    change = result.change
    credential_adds = _credential_adds(result.devices, change.added, credential_check)
    device_map = {model.name_key(new): old for old, new in change.renamed}
    folder_map = {new: old for old, new in (*change.folders_renamed, *change.folders_moved)}
    folder_moves = tuple((model.folder_text(old), model.folder_text(new), sum(1 for _ in change.moved))
                         for old, new in change.folders_moved[:1])
    pairs = [(next((old for old, new in change.renamed if model.name_key(new) == model.name_key(name)), name), name, source, target)
             for name, source, target in change.moved]
    # フォルダの聞く形（REQ-34）も、機器の聞く形と同じく「前に無かった形を足す」とき確認が要る（フォルダは「フォルダ 東京/本社」の名前で見せる）
    # 前と後は、そのフォルダで「効く形」（親から引き継ぐ形を含む）で比べて見せる。フォルダ自身の値（引き継ぐなら空）で比べると、実際に起きること
    # （親の広い形が効き始める・親の形が効かなくなる）が見えない。「足す形」の判定も効く形どうしで行う
    folder_prompt_changes = tuple(_folder_prompt_change(pre.devices, result.devices, path) for path, _before, _after in change.folder_prompts)
    return ChangePlan(
        token=secrets.token_urlsafe(16),
        items=(),
        lowerings=tuple(_lowerings(pre, post, device_map, folder_map)),
        new_config=pre.config,
        new_devices=result.devices,
        config_changed=False,
        devices_changed=result.devices != pre.devices,
        digest=digest,
        records=records,
        moves=_moves(pre, post, pairs),
        prompt_adds=tuple(item for item in (*change.prompts, *folder_prompt_changes) if any(placement.prompt_added(item))),
        edit=change,
        folder_moves=folder_moves,
        folder_prompt_changes=folder_prompt_changes,
        folder_settings=change.folder_settings,
        credential_adds=credential_adds,
        saved_digest=saved_digest(pre.saved),
    )


def _credential_adds(devices: DeviceList, added: Sequence[str], check: Callable[[str], bool] | None) -> tuple[TargetChange, ...]:
    """足す機器のうち、保存済みの認証情報を使うもの（行き先つき）。``check`` が無ければ見ない。"""
    if check is None:
        return ()
    found: list[TargetChange] = []
    for name in added:
        device = devices.find_device(name)
        if device is None or device.credential is None or not check(device.credential):
            continue
        place = f"{device.host}:{device.port}（{device.kind}）"
        if device.jump_hosts:
            place += f"、踏み台 {' → '.join(device.jump_hosts)}"
        found.append(TargetChange(device.name, device.credential, (("接続先", "（なし）", place),)))
    return tuple(found)


def _prompt_source(devices: DeviceList, path: Sequence[str]) -> str:
    """そのフォルダで効く聞く形が、どこの形か（このフォルダの形・上のフォルダから引き継ぐ・引き継ぐ形が無い）。"""
    chain = devices.chain(path) or []
    for index in range(len(chain) - 1, -1, -1):
        if chain[index].login_prompts is not None:
            if index == len(chain) - 1:
                return "このフォルダの形"
            return f"{model.folder_text(tuple(f.name for f in chain[: index + 1]))} から引き継ぐ形"
    return "引き継ぐ形はありません"


def _effective_folder_prompts(devices: DeviceList, path: Sequence[str]) -> LoginPrompts:
    chain = devices.chain(path)
    return model.effective_folder_login_prompts(chain) if chain else LoginPrompts()


def _folder_prompt_change(old: DeviceList, new: DeviceList, path: tuple[str, ...]) -> editing.PromptChange:
    """フォルダの聞く形の変更を、効く形（引き継ぎを計算した値）の前と後で表す。効く形が変わる機器の名前も添える。"""
    affected: list[str] = []
    for device in new.devices:
        before_device = old.find_device(device.name)
        if before_device is None:
            continue
        if _effective_folder_prompts(old, before_device.folder) != _effective_folder_prompts(new, device.folder):
            affected.append(device.name)
    return editing.PromptChange(
        f"フォルダ {model.folder_text(path)}", _effective_folder_prompts(old, path), _effective_folder_prompts(new, path),
        before_source=_prompt_source(old, path), after_source=_prompt_source(new, path), devices=tuple(affected))


# ---- 設定の取り込み（REQ-32）----
SOURCE_IMPORT: Final = "import"
F_LOGIN_USERNAME: Final = "login_prompts.username"
F_LOGIN_PASSWORD: Final = "login_prompts.password"


def _folder_prompt_value(prompts: LoginPrompts | None, part: str) -> Value:
    """フォルダの聞く形の、監査ログに書く値（引き継ぐなら "inherit"、自分の形なら形の並び）。"""
    if prompts is None:
        return INHERIT
    return list(prompts.username if part == "username" else prompts.password)


def plan_import(paths: ProtectedPaths, new_devices: DeviceList) -> ChangePlan:
    """設定の取り込みで、機器一覧とフォルダの設定を ``new_devices``（書き出しファイルの中身）にする計画を作る（何も書かない）。

    ``plan_change``・``plan_devices_edit`` と同じ計画（``ChangePlan``）を返し、書くのは ``apply_plan``（監査ログに先に書いてから devices.json を書く）。
    ファイルの値と「最後に確認を通して保存した値」を比べ、違えば変更の項目にする：
    - フォルダごとの許可・必ず承認の4つ・ホスト鍵の自動許可・フォルダの聞く形：ファイルの値と保存した値が違えば、項目（監査ログの ``protected_setting_changed``）。
      ファイルに無いフォルダに残っていた記録は、「引き継ぐ」に戻す（同じパスのフォルダを作り直しても、古い許可が効かないように）
    - 機器：足す機器は置き場所の記録（``device_placed``。source は import）。保存した置き場所と違う機器は移動（確認の窓に前後を出す）。
      消える機器は置き場所の記録を「無し」に戻す。聞く形が変わる機器は、変更の記録
    - 保護された設定が1つでも変わる（上がるだけでも）・機器を移す・聞く形を足すときは、必ず確認が要る（``import_confirm``）
    記録が要るので、監査ログの場所が無い・鎖が切れているときは断る。
    """
    if paths.config_file is None or paths.devices_file is None:
        raise ChangeError("invalid_input", "設定ファイルの場所が決まっていません")
    if paths.audit_file is None:
        raise ChangeError("audit_unavailable", "監査ログの場所が決まっていないので、取り込めません")
    pre = _load(paths)
    if pre.saved.problem:
        raise ChangeError("audit_error", f"監査ログに書けないので取り込めません（{pre.saved.problem}）")
    digest = (_digest(paths.config_file), _digest(paths.devices_file))
    try:
        model.check_device_list(new_devices)
    except FieldError as exc:
        raise _bad(str(exc)) from None
    saved = pre.saved
    items: list[PlannedItem] = []

    # フォルダ：ファイルの値と保存した値
    new_paths = set(new_devices.folder_paths())
    for path in new_devices.folder_paths():
        folder = new_devices.folder(path)
        assert folder is not None
        place = values.folder_place(path)
        for setting, value in values.folder_values(folder).items():
            before = saved.get(place, setting)
            if not detect.same_value(before, value):
                items.append(PlannedItem(place, setting, before, value))
        old_folder = pre.devices.folder(path)
        for setting, part in ((F_LOGIN_USERNAME, 'username'), (F_LOGIN_PASSWORD, 'password')):
            before_list = _folder_prompt_value(old_folder.login_prompts if old_folder is not None else None, part)
            after_list = _folder_prompt_value(folder.login_prompts, part)
            if before_list != after_list:
                items.append(PlannedItem(place, setting, before_list, after_list))
    # ファイルに無いフォルダに残っている記録は「引き継ぐ」に戻す
    stale_places: dict[str, list[str]] = {}
    for (place, setting), value in saved.recorded.items():
        folder_path = values.parse_folder_place(place)
        if folder_path is None or folder_path in new_paths or setting not in values.FOLDER_SETTINGS:
            continue
        if not values.is_neutral(setting, value):
            stale_places.setdefault(place, []).append(setting)
    for place, settings in sorted(stale_places.items()):
        for setting in settings:
            items.append(PlannedItem(place, setting, saved.get(place, setting), values.neutral_value(setting)))

    # 機器
    old_by = {model.name_key(d.name): d for d in pre.devices.devices}
    new_by = {model.name_key(d.name): d for d in new_devices.devices}
    added = tuple(d.name for key, d in new_by.items() if key not in old_by)
    removed = tuple(d.name for key, d in old_by.items() if key not in new_by)
    moved: list[tuple[str, tuple[str, ...], tuple[str, ...]]] = []
    prompt_changes: list[editing.PromptChange] = []
    for key, device in new_by.items():
        old = old_by.get(key)
        if old is None:
            if device.login_prompts:
                prompt_changes.append(editing.PromptChange(device.name, LoginPrompts(), device.login_prompts))
            continue
        recorded = saved.get(values.device_place(device.name), values.D_FOLDER)
        if recorded != model.folder_text(device.folder):
            moved.append((device.name, old.folder, device.folder))
        if device.login_prompts != old.login_prompts:
            prompt_changes.append(editing.PromptChange(device.name, old.login_prompts, device.login_prompts))
    for key, old in old_by.items():
        if key not in new_by and old.login_prompts:
            prompt_changes.append(editing.PromptChange(old.name, old.login_prompts, LoginPrompts()))
    change_record = editing.EditChange(added=added, removed=removed, moved=tuple(moved), prompts=tuple(prompt_changes))
    built = placement.build_records(pre, change_record, new_devices)
    records: list[placement.AuditRecord] = [
        placement.AuditRecord(r.kind, {**r.payload, "source": SOURCE_IMPORT}) if r.kind == placement.KIND_PLACED else r
        for r in built]
    # 機器一覧にも取り込みにも無い（手で消した）機器の置き場所の記録は「無し」に戻す
    for (place, setting), value in saved.recorded.items():
        name = values.parse_device_place(place)
        if name is None or setting != values.D_FOLDER or value is None or model.name_key(name) in new_by:
            continue
        if model.name_key(name) in old_by:  # 消える機器は build_records が書いた
            continue
        records.append(placement.AuditRecord(placement.KIND_CHANGED, {"place": place, "setting": setting, "before": value,
                                                                      "after": None}))

    recorded_after = dict(saved.recorded)
    for item in items:
        recorded_after[values.key_of(item.place, item.setting)] = item.after
    post_saved = SavedState(recorded=placement.overlay(recorded_after, tuple(records)), problem=saved.problem,
                            reported=dict(saved.reported))
    post = guard.compute(pre.config, new_devices, post_saved)
    pairs = [(name, name, source, target) for name, source, target in moved]
    prompt_adds = tuple(item for item in prompt_changes if any(placement.prompt_added(item)))
    plan_moves = _moves(pre, post, pairs)
    lowerings = tuple(_lowerings(pre, post))
    target_changes = tuple(found for key, device in new_by.items()
                           if (found := _target_change(old_by.get(key), device)) is not None)
    return ChangePlan(
        token=secrets.token_urlsafe(16),
        items=tuple(items),
        lowerings=lowerings,
        new_config=pre.config,
        new_devices=new_devices,
        config_changed=False,
        devices_changed=new_devices != pre.devices,
        digest=digest,
        records=tuple(records),
        moves=plan_moves,
        prompt_adds=prompt_adds,
        import_confirm=bool(items or plan_moves or prompt_adds or lowerings or target_changes),
        target_changes=target_changes,
        saved_digest=saved_digest(pre.saved),
    )


def _target_change(old: model.Device | None, new: model.Device) -> TargetChange | None:
    """今の機器（``old``）の接続先が、取り込みで変わるか。資格情報がひも付く機器（取り込んだ後に参照がある）だけを見る。
    手元の保管庫のパスワードは機器ではなく資格情報の名前に付くので、ホストだけを差し替えたファイルでも、手元のパスワードが新しい接続先へ送られる。"""
    if old is None or new.credential is None:
        return None
    rows: list[tuple[str, str, str]] = []

    def row(label: str, before: str, after: str, same: bool) -> None:
        if not same:
            rows.append((label, before or "（なし）", after or "（なし）"))

    row("ホスト", old.host, new.host, old.host.strip().casefold() == new.host.strip().casefold())
    row("ポート", str(old.port), str(new.port), old.port == new.port)
    row("接続の種類", old.kind, new.kind, old.kind == new.kind)
    row("踏み台", " → ".join(old.jump_hosts), " → ".join(new.jump_hosts),
        tuple(model.name_key(h) for h in old.jump_hosts) == tuple(model.name_key(h) for h in new.jump_hosts))
    row("認証情報", old.credential or "", new.credential,
        old.credential is not None and ref_key(old.credential) == ref_key(new.credential))
    if not rows:
        return None
    return TargetChange(new.name, new.credential, tuple(rows))


# ---- 書く ----
@contextmanager
def _other_processes_kept_out(config_file: Path) -> Iterator[None]:
    """「変わっていないかを確かめて・書く」間、ほかのプロセス（別の窓・CLI）の config.toml の保存を入れない（settings/file_lock）。
    ロックを取れないときは、何も書かずに断る。"""
    holder = file_lock.locked(config_file)
    try:
        holder.__enter__()
    except OSError:
        raise ChangeError("config_error", "設定ファイルを、ほかの CommandPilot が書き換えている途中です。少し待ってから、もう一度やり直してください") from None
    try:
        yield
    finally:
        holder.__exit__(None, None, None)


def apply_plan(paths: ProtectedPaths, plan: ChangePlan, audit: AuditLog | None) -> Applied:
    """計画を書く。計画のあとにファイルが変わっていれば断る。先に監査ログへ書き、書けなければファイルは書かない。
    記録が1件も無い変更（ホストを直すだけなど）は、監査ログの場所が無くても書ける。"""
    if paths.config_file is None or paths.devices_file is None:
        raise ChangeError("invalid_input", "設定ファイルの場所が決まっていません")
    if audit is None and (plan.items or plan.records):
        raise ChangeError("audit_unavailable", "監査ログの場所が決まっていないので、安全の設定は変えられません")
    with _APPLY_LOCK, _other_processes_kept_out(paths.config_file):
        if (_digest(paths.config_file), _digest(paths.devices_file)) != plan.digest or (
                plan.usage_changes and _digest(paths.usage_file) != plan.usage_digest) or (
                plan.rules_changes and _digest(paths.overrides_file) != plan.rules_digest):
            raise ChangeError("stale", "設定ファイルが、確認を出したあとに変わりました。もう一度やり直してください")
        # 下げる向きの判定の基準（監査ログから読んだ保存した値）が、計画のあとに変わっていないか（ほかの窓・CLI が保護された設定を変えた、鎖が切れたなど）
        if plan.saved_digest and saved_digest(read_saved(paths.audit_file)) != plan.saved_digest:
            raise ChangeError("stale", "安全の設定の記録（監査ログ）が、確認を出したあとに変わりました。もう一度やり直してください")
        assert audit is not None or not (plan.items or plan.records)
        rows_by_place = dict(plan.rule_rows)
        for item in plan.items:
            try:
                rules_os = values.parse_rules_place(item.place)
                if rules_os is not None:  # REQ-84：分類の上書きは、専用の種類（変更の行つき）で先に書く
                    audit.record("rule_override_changed", place=item.place, setting=item.setting,  # type: ignore[union-attr]
                                 before=item.before, after=item.after, os=rules_os, changes=list(rows_by_place.get(item.place, ())))
                else:
                    audit.record("protected_setting_changed", place=item.place, setting=item.setting,  # type: ignore[union-attr]
                                 before=item.before, after=item.after)
            except AuditError as exc:
                raise ChangeError("audit_error", f"{exc}。設定ファイルは書き換えていません") from None
        for record in plan.records:
            try:
                audit.record(record.kind, **record.payload)  # type: ignore[union-attr]
            except AuditError as exc:
                raise ChangeError("audit_error", f"監査ログに書けないので変えていません（{exc}）") from None
        config_written = devices_written = False
        try:
            if plan.config_changed:
                save_config(plan.new_config, paths.config_file)
                config_written = True
            if plan.devices_changed:
                save_devices(paths.devices_file, plan.new_devices)
                devices_written = True
            if plan.usage_changes:
                assert paths.usage_file is not None
                for profile_id, flag in plan.usage_changes:
                    save_local_llm(paths.usage_file, profile_id, flag)  # llm-usage.toml（自分のロックの中で書く）
                config_written = True
            if plan.rules_changes:
                assert paths.overrides_file is not None
                merged: dict[str, tuple[RuleOverride, ...]] = {**read_overrides_file(paths.overrides_file)[0]}
                merged.update(dict(plan.rules_changes))
                write_overrides_file(paths.overrides_file, merged)  # user-rules/overrides.json（一時ファイルに書いてから名前を付け替える）
                config_written = True
        except (OSError, DevicesFileError, ConfigError, LlmUsageError) as exc:
            raise ChangeError(
                "write_error",
                f"設定ファイルを書けませんでした（{exc}）。次回の起動時に、画面で確認するまで、安全側の値で動作します") from None
    return Applied(len(plan.items) + len(plan.records), config_written, devices_written)


# ---- 手での書き換えを確かめる ----
def _edit_of(paths: ProtectedPaths, place: str, setting: str) -> detect.ManualEdit:
    effective = _load(paths)
    for edit in detect.find_manual_edits(effective):
        if edit.place == place and edit.setting == setting:
            return edit
    raise ChangeError("not_found", "その手動での編集は、もう見つかりません（画面を開き直してください）")


def adopt_changes(paths: ProtectedPaths, picks: Sequence[tuple[str, str]]) -> list[SettingChange]:
    """「この値を使う」：見つけた値への変更（下げる値なら、確認の画面を通る）。"""
    return [SettingChange(place, setting, edit.found)
            for place, setting in picks
            for edit in (_edit_of(paths, place, setting),)]


def revert_changes(paths: ProtectedPaths, picks: Sequence[tuple[str, str]]) -> list[SettingChange]:
    """「元に戻す」：保存した値をファイルへ書き戻す。記録の「前の値」は見つけた値、「後の値」は保存した値。"""
    result: list[SettingChange] = []
    for place, setting in picks:
        edit = _edit_of(paths, place, setting)
        if edit.saved is None:
            raise ChangeError("invalid_input", "保存した保存先の記録がないため、元には戻せません。保存先を選び直してください")
        result.append(SettingChange(place, setting, edit.saved, before=edit.found))
    return result
