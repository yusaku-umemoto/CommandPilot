"""設定の窓の「AI」タブ：LLM のプロファイルの登録と、役割ごとのプロファイル（REQ-57）。窓ごとの状態と、画面の口の中身。

要求を作って結果を描くだけにして、処理は core に任せる（ADR-0004）：
- プロファイルの読み書き・確かめ・文言：``settings/llm_profile_editor.py``（llm-profiles.json は ``settings/llm_profiles.py``）
- キーの保管庫：``settings/llm_keys.py``（OS の保管庫の1つだけ。**キーの値は画面へ返さない**。ここにも属性に持たない）
- 接続テスト：``llm/check.py`` が作る確認の中身と、関所の入口（固定の1行を1回だけ送る・再試行しない・PC 全体の回数に数える・作業記録は書かない）
- 役割ごとのプロファイル：config.toml の ``[llm]``（``settings/config.py``）。部品の一覧は part.toml から（``flows/role_profiles.py``）

窓ごとの状態として持つのは、確かめ待ちの操作（種類・対象・札）と、接続テストの動いている印だけ。**確かめの答えは、待っている操作と対象・札が合うときだけ
受け付ける**（画面の側から確かめを飛ばして書かせない）。書くのはボタンを押したときだけで、窓を開いただけではファイルを作らない。
プロファイルは、覚え方のモード（①②③）にかかわらず、いつも設定のフォルダの llm-profiles.json に読み書きする
（決定者の回答 2026-11-21。キーは入らない。②③のときだけ「AI」タブにその旨の1行を出す）。役割の設定は config.toml のほかの項目と同じ。

返り値は JSON にできる dict。画面の操作は ``{"ok": true, "message": 文, "message_ok": 真偽, "confirm": 確かめ, "view": 欄の全部, ...}`` の形
（``view`` が無いときは、入れた値をそのまま残す）。道具の誤用（型が違うなど）は ``{"ok": false, "code", "message"}``。
"""

from __future__ import annotations

import os
import secrets
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from commandpilot.flows import role_profiles
from commandpilot.llm import check as llm_check
from commandpilot.llm import cli_locate
from commandpilot.llm.cli_env import cli_env
from commandpilot.llm.limits_view import LimitsError, LimitsRequest, describe_limits, save_limits
from commandpilot.safety.protected import describe, operations
from commandpilot.safety.protected import values as protected_values
from commandpilot.safety.protected.guard import ProtectedPaths
from commandpilot.settings import llm_keys
from commandpilot.settings import llm_limits as ll
from commandpilot.settings import llm_profile_bundle as bundle
from commandpilot.settings import llm_profile_editor as ed
from commandpilot.settings.config import STORAGE_PERSISTENT, ConfigError, load_config, save_llm_roles
from commandpilot.settings.llm_profiles import (
    CLI_FORMATS,
    LlmProfilesError,
    load_profiles,
    profiles_path,
)
from commandpilot.settings.devices.store import DevicesFileError, devices_path, load_devices
from commandpilot.settings.llm_usage import LlmUsageError, load_llm_usage, usage_settings_path
from commandpilot.settings.paths import Locations, audit_log_path
from commandpilot.settings.secret_index import SecretIndex

# 「機密情報を送付可能な LLM」の印（REQ-72。保護された設定。REQ-75 で名前を「PC 内の LLM」から変えた。保存の値 local_llm・意味は同じ）：付けたプロファイルだけが送り先のとき、資料を伏せずに送る
LOCAL_TITLE: Final = "送り先の種類（資料の送信）"
LOCAL_LABEL: Final = "機密情報を送付可能な LLM"
LOCAL_NEED_SAVE: Final = "プロファイルを保存すると、設定できます"
LOCAL_NOTE: Final = "付けたプロファイルだけが送り先のとき、資料（添付・案件資料の検索）を伏せずに送ります。安全を下げる設定なので、変えるときは確認の画面が出ます。"
LOCAL_PENDING: Final = "設定ファイルでは「機密情報を送付可能な LLM」になっていますが、画面で確認するまで適用されません。今は、そうでない LLM として扱っています"

KIND_DISCARD: Final = "discard"  # 別のプロファイルを選ぶ前の「変更を捨てますか」
KIND_OVERWRITE: Final = "overwrite"  # 3択（保存）
KIND_ADD: Final = "add"  # 3択（新規作成の前）
KIND_DUPLICATE: Final = "duplicate"  # 3択（複製の前）
KIND_DELETE: Final = "delete"
KIND_KEY_REPLACE: Final = "key_replace"
KIND_KEY_DELETE: Final = "key_delete"
KIND_CHECK: Final = "check"
KIND_EXPORT: Final = "export"  # 3択（書き出しの前）
KIND_IMPORT: Final = "import"  # 3択（取り込みの前）
KIND_EXPORT_CONFIRM: Final = "export_confirm"  # 書き出しの確認（件数と「API キーは入りません」）
KIND_IMPORT_CONFIRM: Final = "import_confirm"  # 取り込みの確認（足す名前・形式・モデル・接続先の一覧）

ANSWER_YES: Final = "yes"
ANSWER_NO: Final = "no"
ANSWER_NEW: Final = "new"
ANSWER_OVERWRITE: Final = "overwrite"
ANSWER_CANCEL: Final = "cancel"
ANSWER_SEND: Final = "send"
ANSWER_DONT_SEND: Final = "dont_send"
ANSWER_EXPORT: Final = "export"
ANSWER_IMPORT: Final = "import"

EXPORT_BUTTON: Final = "書き出す…"
IMPORT_BUTTON: Final = "取り込む"
CANCEL_BUTTON: Final = "やめる"

_ANSWERS = {
    KIND_DISCARD: (ANSWER_YES, ANSWER_NO),
    KIND_OVERWRITE: (ANSWER_NEW, ANSWER_OVERWRITE, ANSWER_CANCEL),
    KIND_ADD: (ANSWER_NEW, ANSWER_OVERWRITE, ANSWER_CANCEL),
    KIND_DUPLICATE: (ANSWER_NEW, ANSWER_OVERWRITE, ANSWER_CANCEL),
    KIND_DELETE: (ANSWER_YES, ANSWER_NO),
    KIND_KEY_REPLACE: (ANSWER_NO,),  # 「はい」は答えではなく、画面が札つきで key_save をもう一度呼ぶ（キーは Python に持たない）
    KIND_KEY_DELETE: (ANSWER_YES, ANSWER_NO),
    KIND_CHECK: (ANSWER_SEND, ANSWER_DONT_SEND),
    KIND_EXPORT: (ANSWER_NEW, ANSWER_OVERWRITE, ANSWER_CANCEL),
    KIND_IMPORT: (ANSWER_NEW, ANSWER_OVERWRITE, ANSWER_CANCEL),
    KIND_EXPORT_CONFIRM: (ANSWER_EXPORT, ANSWER_CANCEL),
    KIND_IMPORT_CONFIRM: (ANSWER_IMPORT, ANSWER_CANCEL),
}

EVENT_CHECK_DONE: Final = "llm_check_done"
ROLES_SAVED: Final = "役割ごとの設定を保存しました"
ROLES_NOTE: Final = "機器に関係しない処理（ログファイル名の作成など）では、役割ごとの設定を使わず、AI パネルで選択したプロファイルを使います"
MAIN_OPTION: Final = "AI パネルで選択したプロファイル（既定）"
PART_DEFAULT_OPTION: Final = "役割ごとの設定に従う（既定）"
MISSING_PROFILE: Final = "（見つかりません）"
CHECK_NEED_SAVE: Final = ed.PROFILE_SAVE_FIRST
KEY_CLI_NOTE: Final = ed.CLI_LOGIN_NOTE

_ROLE_TEXT: Final = {"fast": "大量・単純な処理", "strong": "推論が必要な処理"}

LIMITS_TITLE: Final = "上限（このプロファイルの上限の種類と、1回の入力の上限）"
LIMITS_NEED_SAVE: Final = "上限は、プロファイルを保存してから選択できます（先に［保存］を押してください）"
LIMITS_SAVED: Final = "上限を保存しました（次回の調査から適用されます）"
FX_NOTE: Final = "為替レートはすべてのプロファイルに適用されます（製品内の単価表のドル価格を円に換算します）。為替レートの自動取得は行いません"


MAX_CLI_PATH_CHARS = 1024


def _with_tilde(text: str) -> str:
    """ホームフォルダで始まる場所は ~ に直して見せる（長い道を縮める）。"""
    home = str(Path.home())
    return "~" + text[len(home):] if text == home or text.startswith(home + os.sep) else text


def _failure(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "code": code, "message": message}


@dataclass
class _Pending:
    kind: str
    target: str  # 対象のプロファイルの id
    token: str
    body: str = ""  # 見せた確かめの文（接続テストは、答えるときに作り直した文と比べる）
    template: str = ""  # 新規作成のひな形
    # 書き出し・取り込みの確認が待つもの。ファイルの場所は Python の中だけに持ち、画面へも画面からも渡さない（REQ-91）
    source: Path | None = None  # 取り込むファイルの場所（OS の窓で選んだもの）
    digest: str = ""  # 確認したときの、取り込むファイル（取り込み）・書き出す中身（書き出し）のハッシュ
    names: tuple[str, ...] = ()  # 取り込みで足すと決めた名前


class LlmSettings:
    """設定の窓の「AI」タブの状態（窓ごとに1つ）。"""

    def __init__(
        self,
        locations: Locations | None,
        *,
        event: Callable[[dict[str, Any]], None] | None = None,
        hooks: Any = None,
        cli_chooser: Callable[[str], str | None] | None = None,
        profiles_file_chooser: Callable[[str], str | None] | None = None,
        storage_mode: Callable[[], str] | None = None,
        now: Callable[[], datetime] = datetime.now,
    ) -> None:
        self._locations = locations
        self._event = event
        self._hooks = hooks  # AiHooks（key_loader・client_factory・environ・clock・start_thread の差し替え。テスト用）
        self._cli_chooser = cli_chooser
        self._profiles_file_chooser = profiles_file_chooser  # "save"・"open" を渡すと OS の窓でファイルを選ぶ（書き出し・取り込み。REQ-91）
        self._storage_mode = storage_mode
        self._now = now
        self._lock = threading.RLock()
        self._pending: _Pending | None = None
        self._checking = False
        self._fresh_ids: set[str] = set()  # ［新規作成］で作って、まだ一度も［保存］していないプロファイルの番号（REQ-81 件18）

    # ---------------------------------------------------------------- 共通

    @property
    def _path(self):  # noqa: ANN202
        assert self._locations is not None
        return profiles_path(self._locations)

    def _no_settings(self) -> dict[str, Any] | None:
        if self._locations is None:
            return _failure("no_settings", "設定フォルダが決まっていません")
        return None

    def _key_loader(self) -> Any:
        return getattr(self._hooks, "key_loader", None)

    def _platform(self) -> str | None:
        return None

    def _checks(self) -> ed.Checks:
        return llm_check.profile_checks()

    def _typed(self, value: Any) -> ed.ProfileInput | None:
        """画面の入力欄の値（保存していないものを含む）を読む。型が違えば None。"""
        if not isinstance(value, dict):
            return None
        fields = ("name", "api_format", "model", "base_url")
        if not all(isinstance(value.get(name), str) for name in fields):
            return None
        return ed.ProfileInput(
            name=value["name"], api_format=value["api_format"], model=value["model"], base_url=value["base_url"],
            wire=ed.wire_text_from(value.get("wire")),
        )

    def _make_pending(self, kind: str, target: str, body: str = "", template: str = "") -> _Pending:
        self._pending = _Pending(kind, target, secrets.token_hex(8), body, template)
        return self._pending

    def _confirm(
        self,
        pending: _Pending,
        body: str,
        *,
        title: str = ed.PROFILES_TITLE,
        rows: list[dict[str, Any]] | None = None,
        foot: list[str] | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        """確かめを返す（何も書かない）。既定のボタンは安全なほう。``rows``・``foot`` は取り込みの確認の一覧と注意書き（文字として描く）。"""
        choices: list[dict[str, str]]
        if pending.kind in (KIND_OVERWRITE, KIND_ADD, KIND_DUPLICATE, KIND_EXPORT, KIND_IMPORT):
            choices = [
                {"value": ANSWER_NEW, "label": ed.PROFILE_SAVE_AS_NEW},
                {"value": ANSWER_OVERWRITE, "label": ed.PROFILE_OVERWRITE},
                {"value": ANSWER_CANCEL, "label": "キャンセル"},
            ]
            focus = ANSWER_NEW  # 最初のフォーカスは1つ目
        elif pending.kind == KIND_CHECK:
            choices = [{"value": ANSWER_SEND, "label": llm_check.CHECK_SEND}, {"value": ANSWER_DONT_SEND, "label": llm_check.CHECK_DONT_SEND}]
            focus = ANSWER_DONT_SEND
        elif pending.kind == KIND_EXPORT_CONFIRM:
            choices = [{"value": ANSWER_EXPORT, "label": EXPORT_BUTTON}, {"value": ANSWER_CANCEL, "label": CANCEL_BUTTON}]
            focus = ANSWER_EXPORT
        elif pending.kind == KIND_IMPORT_CONFIRM:
            choices = [{"value": ANSWER_IMPORT, "label": IMPORT_BUTTON}, {"value": ANSWER_CANCEL, "label": CANCEL_BUTTON}]
            focus = ANSWER_CANCEL  # 最初のフォーカスは［やめる］
        else:
            choices = [{"value": ANSWER_YES, "label": "はい"}, {"value": ANSWER_NO, "label": "いいえ"}]
            focus = ANSWER_NO
        confirm: dict[str, Any] = {"kind": pending.kind, "token": pending.token, "title": title, "body": body, "choices": choices, "focus": focus}
        if rows is not None:
            confirm["rows"] = rows
        if foot is not None:
            confirm["foot"] = foot
        return {"ok": True, "confirm": confirm, **extra}

    def _done(self, message: str, *, ok: bool = True, view: dict[str, Any] | None = None, **extra: Any) -> dict[str, Any]:
        result: dict[str, Any] = {"ok": True, "message": message, "message_ok": ok, **extra}
        if view is not None:
            result["view"] = view
        return result

    # ---------------------------------------------------------------- 欄の全部

    def _storage_note(self) -> str:
        if self._storage_mode is None:
            return ""
        try:
            return ed.STORAGE_NOTE if self._storage_mode() != STORAGE_PERSISTENT else ""
        except Exception:  # noqa: BLE001
            return ""

    def view(self, selected: str | None = None) -> dict[str, Any]:
        """「LLM のプロファイル」欄と「役割ごとのプロファイル」欄に出す値（読むだけ。ファイルを作らない・書かない）。"""
        assert self._locations is not None
        shown = ed.profiles_view(self._path, selected=selected, key_loader=self._key_loader(), platform=self._platform())
        editor = shown.editor
        fmt = editor.api_format if editor is not None else ""
        key_shown = bool(fmt) and ed.key_box_shown(fmt)
        return {
            "error": shown.error,
            "profiles": [asdict(row) for row in shown.profiles],
            "profiles_saved": shown.profiles_saved,
            "active_id": shown.active_id,
            "selected_id": shown.selected_id,
            "editor": None if editor is None else {**{k: v for k, v in asdict(editor).items() if k != "wire"}, "wire": editor.wire.values()},
            "key": None if shown.key is None else {"status": shown.key.status, "text": shown.key.text, "saved": shown.key.saved},
            "key_shown": key_shown,
            "key_note": shown.key_note,
            "store_name": shown.store_name,
            "storage_note": self._storage_note(),
            "format_fields": {name: list(values) for name, values in ed.FORMAT_FIELDS.items()},
            "base_url_hints": {name: ed.base_url_hint(name) for name in ed.FORMAT_FIELDS},
            "choices": {
                "format": [{"value": v, "label": label} for v, label in ed.FORMAT_CHOICES],
                "auth": [{"value": v, "label": label} for v, label in ed.AUTH_CHOICES],
                "thinking": [{"value": v, "label": label} for v, label in ed.THINKING_CHOICES],
                "custom_auth": [{"value": v, "label": label} for v, label in ed.CUSTOM_AUTH_CHOICES],
                "template": [{"value": v, "label": label} for v, label in ed.TEMPLATE_CHOICES],
                "cli_effort": ed.cli_effort_choices(),
            },
            "default_template": ed.DEFAULT_TEMPLATE,
            "cli_login_note": ed.CLI_LOGIN_NOTE,
            "codex_note": ed.CODEX_CONFIG_NOTE,
            "http_warning": ed.HTTP_WARNING,
            "http_remote_note": ed.HTTP_REMOTE_NOTE,
            "roles": self._roles_view(shown),
            "limits": self._limits_view(shown),
            "local": self._local_view(shown),
        }

    # ---------------------------------------------------------------- 「PC 内の LLM」の印（REQ-72）

    def _local_view(self, shown: ed.ProfilesView) -> dict[str, Any]:
        """選んだプロファイルの「PC 内の LLM」の印の区切り。変えるのは保護された設定の道（protected_plan → 確認 → protected_apply。
        ここでは読むだけ）。まだ保存していないプロファイルは押せない。"""
        base: dict[str, Any] = {
            "editable": False, "profile_id": None, "effective": False, "pending": False, "note": LOCAL_NEED_SAVE,
            "title": LOCAL_TITLE, "label": LOCAL_LABEL, "help": LOCAL_NOTE, "warning": describe.LOCAL_LLM_WARNING,
            "pending_text": LOCAL_PENDING, "place": None, "setting": None,
        }
        assert self._locations is not None
        if shown.error is not None or shown.selected_id is None or not shown.profiles_saved:
            return base
        locations = self._locations
        paths = ProtectedPaths(locations.config_file, devices_path(locations), audit_log_path(locations))
        state = operations.llm_local_state(paths, [shown.selected_id])[shown.selected_id]
        place = protected_values.llm_profile_place(shown.selected_id)
        return {**base, "editable": True, "profile_id": shown.selected_id, "effective": state["effective"],
                "pending": state["pending"], "note": "", "place": place, "setting": protected_values.P_LOCAL}

    # ---------------------------------------------------------------- 上限（縛り方・上限の値・読める量・単価。REQ-62）

    def _limits_view(self, shown: ed.ProfilesView) -> dict[str, Any]:
        """選んだプロファイルの「上限」の区切りに出す値。処理は ``llm/limits_view.py``（CLI の llm check・config show と同じ中身）。

        まだ保存していないプロファイルは、理由を出して押せなくする（``editable`` が偽）。読むだけで書かない。
        """
        base: dict[str, Any] = {
            "editable": False, "note": "", "profile": None, "kind_names": dict(ll.KIND_NAMES),
            "title": LIMITS_TITLE, "fx_note": FX_NOTE, "fx_default": ll.DEFAULT_YEN_PER_USD,
        }
        assert self._locations is not None
        if shown.error is not None or shown.selected_id is None:
            return {**base, "note": LIMITS_NEED_SAVE}
        if not shown.profiles_saved:
            return {**base, "note": LIMITS_NEED_SAVE}
        try:
            loaded = load_profiles(self._path)
            profile = None if loaded is None else loaded.get(shown.selected_id)
            settings = load_llm_usage(usage_settings_path(self._locations))
        except (LlmProfilesError, LlmUsageError) as exc:
            return {**base, "note": f"上限の設定を読み込めません：{exc}"}
        if profile is None:
            return {**base, "note": LIMITS_NEED_SAVE}
        return {**base, "editable": True, "profile": describe_limits(self._locations, profile, settings).to_json()}

    def limits_save(self, current_id: Any, request: Any) -> dict[str, Any]:
        """「上限を保存」：縛り方・上限の値・読める量・このモデルの単価・為替を、llm-usage.toml に1回で書く（1つの口）。

        選べない縛り方は、core（``save_limits``）が断る。画面は要求を作って結果を描くだけ。
        """
        if (bad := self._no_settings()) is not None:
            return bad
        assert self._locations is not None
        if not isinstance(current_id, str) or not isinstance(request, dict):
            return _failure("invalid_input", "上限の指定を読み取れません")
        with self._lock:
            try:
                loaded = load_profiles(self._path)
            except LlmProfilesError as exc:
                return self._done(ed.profile_unreadable(str(exc)), ok=False)
            profile = None if loaded is None else loaded.get(current_id)
            if profile is None:
                return self._done(LIMITS_NEED_SAVE, ok=False)
            try:
                settings = load_llm_usage(usage_settings_path(self._locations))
                save_limits(self._locations, profile, settings, LimitsRequest.from_mapping(request))
            except LimitsError as exc:
                return self._done(f"上限を保存できません：{exc.message}", ok=False, limits_location=exc.location)
            except LlmUsageError as exc:
                return self._done(f"上限を保存できません：{exc}", ok=False)
            return self._done(LIMITS_SAVED, view=self.view(current_id), keep_edits=True)  # 入れかけのプロファイルの欄は残す

    # ---------------------------------------------------------------- 役割ごとのプロファイル

    def _roles_view(self, shown: ed.ProfilesView) -> dict[str, Any]:
        assert self._locations is not None
        parts = role_profiles.device_parts()
        try:
            config = load_config(self._locations.config_file)
        except ConfigError as exc:
            return {"error": f"設定ファイルを読み込めません: {exc}", "rows": [], "parts": [], "choices": [], "warnings": [], "note": ROLES_NOTE}
        try:
            loaded = load_profiles(self._path)
        except LlmProfilesError:
            loaded = None
        choices = [{"id": p.id, "name": p.name} for p in loaded.profiles] if loaded is not None else []
        known = {item["id"] for item in choices}
        effective = role_profiles.known_roles(config.llm)

        def describe(role: str) -> str:
            labels = "・".join(info.label for info in parts if info.role == role)
            return f"{role}（{_ROLE_TEXT[role]}：{labels}）" if labels else f"{role}（{_ROLE_TEXT[role]}）"

        rows = []
        for role in role_profiles.ROLES:
            value = config.llm.of_role(role)
            rows.append({"role": role, "label": describe(role), "value": value, "missing": bool(value) and value not in known})
        by_part = dict(config.llm.part_profiles)
        part_rows = []
        for info in parts:
            value = by_part.get(info.name, "")
            part_rows.append({"name": info.name, "label": info.label, "role": info.role, "value": value, "missing": bool(value) and value not in known})
        return {
            "error": "", "rows": rows, "parts": part_rows, "choices": choices, "main_option": MAIN_OPTION,
            "part_default_option": PART_DEFAULT_OPTION, "missing_label": MISSING_PROFILE, "note": ROLES_NOTE,
            "warnings": list(effective.warnings), "has_profiles": shown.profiles_saved,
        }

    def roles_save(self, roles: Any) -> dict[str, Any]:
        """「役割の設定を保存」。config.toml の ``[llm]`` だけを書く（保護された設定ではない。消えたプロファイルの id でも誤りにしない）。"""
        if (bad := self._no_settings()) is not None:
            return bad
        assert self._locations is not None
        if not isinstance(roles, dict):
            return _failure("invalid_input", "内部エラー：要求の形式が正しくありません（コード：roles）")
        fast, strong, parts = roles.get("fast", ""), roles.get("strong", ""), roles.get("parts", {})
        if not isinstance(fast, str) or not isinstance(strong, str) or not isinstance(parts, dict):
            return _failure("invalid_input", "内部エラー：要求の形式が正しくありません（コード：roles）")
        known = {info.name for info in role_profiles.device_parts()}
        clean: dict[str, str] = {}
        for name, value in parts.items():
            if not isinstance(name, str) or name not in known or not isinstance(value, str):
                return _failure("invalid_input", "内部エラー：要求の形式が正しくありません（コード：parts）")
            clean[name] = value
        try:
            with self._lock:
                save_llm_roles(self._locations.config_file, fast, strong, clean)
        except ConfigError as exc:
            return _failure("config_error", f"保存できません：{exc}")
        except OSError as exc:
            return _failure("write_error", f"設定ファイルに書き込めませんでした（{exc.strerror or type(exc).__name__}）")
        return self._done(ROLES_SAVED, view=self.view())

    # ---------------------------------------------------------------- プロファイルの操作

    def _dirty(self, current_id: str, typed: ed.ProfileInput) -> bool:
        """右の欄に、保存していない変更があるか（今のファイルの値と比べる）。"""
        shown = ed.profiles_view(self._path, selected=current_id)
        editor = shown.editor
        if shown.error is not None or editor is None or editor.id != current_id:
            return False
        return ed.editor_changed(editor, typed)

    def _editor_of(self, current_id: str) -> ed.ProfileEditor | None:
        shown = ed.profiles_view(self._path, selected=current_id)
        if shown.error is not None or shown.editor is None or shown.editor.id != current_id:
            return None
        return shown.editor

    def _unreadable(self) -> dict[str, Any] | None:
        shown = ed.profiles_view(self._path)
        if shown.error is not None:
            return self._done(ed.profile_unreadable(shown.error), ok=False)
        return None

    def select(self, current_id: Any, typed_value: Any, target_id: Any) -> dict[str, Any]:
        """別のプロファイルを選ぶ。保存していない変更があるときは、書かずに「変更を捨てて選びますか」を返す。"""
        if (bad := self._no_settings()) is not None:
            return bad
        typed = self._typed(typed_value)
        if not isinstance(current_id, str) or not isinstance(target_id, str) or typed is None:
            return _failure("invalid_input", "プロファイルの指定を読み取れません")
        with self._lock:
            if self._dirty(current_id, typed):
                pending = self._make_pending(KIND_DISCARD, target_id)
                return self._confirm(pending, ed.PROFILE_DISCARD_CHANGES)
            self._pending = None
            return {"ok": True, "view": self.view(target_id)}

    def save(self, current_id: Any, typed_value: Any) -> dict[str, Any]:
        """「保存」。名前・形式・つなぐ先が変わるときは、書かずに3択の確かめを返す（入力の誤りは先に知らせる）。"""
        if (bad := self._no_settings()) is not None:
            return bad
        typed = self._typed(typed_value)
        if not isinstance(current_id, str) or typed is None:
            return _failure("invalid_input", "プロファイルの指定を読み取れません")
        with self._lock:
            if (stop := self._unreadable()) is not None:
                return stop
            editor = self._editor_of(current_id)
            if editor is None:
                return self._done(ed.profile_not_found(), ok=False)
            if current_id not in self._fresh_ids and ed.overwrite_needs_confirm(editor, typed):
                problem = ed.input_problem(self._path, current_id, typed, self._checks())
                if problem is not None:
                    return self._done(problem, ok=False)
                pending = self._make_pending(KIND_OVERWRITE, current_id)
                return self._confirm(pending, ed.profile_overwrite_confirm(editor.name))
            action = ed.save_selected(self._path, current_id, typed, self._checks())
            if action.ok:
                self._fresh_ids.discard(current_id)  # 初めての保存はこれで済み。この後に名前などを変えたときは、今までどおり3択を出す
            return self._saved(action)

    def _saved(self, action: ed.ProfileAction) -> dict[str, Any]:
        if not action.ok:
            return self._done(action.message, ok=False)  # 入れた値は残す（直して押し直せる）
        self._pending = None
        return self._done(action.message, view=self.view(action.select_id), clear_key=False)

    def _unsaved_choices(self, kind: str, current_id: str, typed: ed.ProfileInput, template: str = "") -> dict[str, Any] | None:
        """保存していない変更があれば、「新規作成」「複製」の前に3択の確かめ（入力の誤りは先に知らせる）。"""
        editor = self._editor_of(current_id)
        if editor is None or not ed.editor_changed(editor, typed):
            return None
        problem = ed.input_problem(self._path, current_id, typed, self._checks())
        if problem is not None:
            return self._done(problem, ok=False)
        pending = self._make_pending(kind, current_id, template=template)
        return self._confirm(pending, ed.profile_overwrite_confirm(editor.name))

    def add(self, current_id: Any, typed_value: Any, template: Any) -> dict[str, Any]:
        """「新規作成」。選んだひな形の値で1件足す。保存していない変更があるときは、先に3択の確かめ。"""
        if (bad := self._no_settings()) is not None:
            return bad
        typed = self._typed(typed_value)
        if not isinstance(current_id, str) or typed is None or not isinstance(template, str) or template not in ed.PROFILE_TEMPLATES:
            return _failure("invalid_input", "新規作成の指定を読み取れません")
        with self._lock:
            if (stop := self._unreadable() or self._unsaved_choices(KIND_ADD, current_id, typed, template)) is not None:
                return stop
            return self._added(ed.add_new_profile(self._path, template))

    def _added(self, action: ed.ProfileAction) -> dict[str, Any]:
        """新規作成の結果。作れたら、画面は「名前」の欄に移る。"""
        if not action.ok:
            return self._done(action.message, ok=False)
        self._pending = None
        if action.select_id is not None:
            self._fresh_ids.add(action.select_id)  # 新規作成したプロファイルの編集として、初めての保存では「書き換えますか」を聞かない
        return self._done(action.message, view=self.view(action.select_id), focus="name")

    def duplicate(self, current_id: Any, typed_value: Any) -> dict[str, Any]:
        """「複製」。「<名前> のコピー」で写す（キーは写さない）。保存していない変更があるときは、先に3択の確かめ。"""
        if (bad := self._no_settings()) is not None:
            return bad
        typed = self._typed(typed_value)
        if not isinstance(current_id, str) or typed is None:
            return _failure("invalid_input", "プロファイルの指定を読み取れません")
        with self._lock:
            if (stop := self._unreadable() or self._unsaved_choices(KIND_DUPLICATE, current_id, typed)) is not None:
                return stop
            return self._saved(ed.duplicate_selected(self._path, current_id))

    def delete(self, current_id: Any) -> dict[str, Any]:
        """「削除…」。使用中・最後の1つは断る。消せるときは、保管庫のキーも消す旨の確かめを返す。"""
        if (bad := self._no_settings()) is not None:
            return bad
        if not isinstance(current_id, str):
            return _failure("invalid_input", "プロファイルの指定を読み取れません")
        with self._lock:
            shown = ed.profiles_view(self._path, selected=current_id)
            if shown.error is not None:
                return self._done(ed.profile_unreadable(shown.error), ok=False)
            refusal = ed.delete_refusal(shown, current_id)
            if refusal is not None:
                return self._done(refusal, ok=False)
            editor = shown.editor
            assert editor is not None and editor.id == current_id
            pending = self._make_pending(KIND_DELETE, current_id)
            return self._confirm(pending, ed.profile_delete_confirm(editor.name, shown.store_name))

    def use(self, current_id: Any, typed_value: Any) -> dict[str, Any]:
        """「このプロファイルを使う」（使用中のものなら「使用中です」で書かない）。保存していない変更があるときは断る。"""
        if (bad := self._no_settings()) is not None:
            return bad
        typed = self._typed(typed_value)
        if not isinstance(current_id, str) or typed is None:
            return _failure("invalid_input", "プロファイルの指定を読み取れません")
        with self._lock:
            if (stop := self._unreadable()) is not None:
                return stop
            if self._dirty(current_id, typed):
                return self._done(ed.PROFILE_SAVE_FIRST, ok=False, refused=True)
            return self._saved(ed.use_selected(self._path, current_id))

    # ---------------------------------------------------------------- キー

    def key_save(self, profile_id: Any, key: Any, token: Any = None) -> dict[str, Any]:
        """「保管庫に保存」。もうキーがあるときは、1回目は入れずに置き換えの確かめを返し、2回目（札つき）でだけ入れる。

        **キーは引数の中だけで扱い、返り値・知らせ・属性に入れない。** 入れた後・断ったあとは、画面が入力欄を空にする（``clear_key``）。
        """
        if (bad := self._no_settings()) is not None:
            return bad
        if not isinstance(profile_id, str) or not isinstance(key, str):
            return _failure("invalid_input", "内部エラー：要求の形式が正しくありません（コード：profile, key）")
        with self._lock:
            if not ed.profile_exists(self._path, profile_id):
                return self._done(ed.profile_not_found(), ok=False, clear_key=True)
            if self._is_cli(profile_id):
                return self._done(ed.CLI_LOGIN_NOTE, ok=False, clear_key=True)
            problem = llm_keys.validate_key(key)
            if problem is not None:
                return self._done(problem, ok=False, clear_key=True)
            pending = self._pending
            confirmed = (
                isinstance(token, str) and pending is not None and pending.kind == KIND_KEY_REPLACE
                and pending.target == profile_id and secrets.compare_digest(pending.token, token)
            )
            if not confirmed:
                text = ed.key_replace_confirm(self._path, profile_id, key_loader=self._key_loader())
                if text is not None:
                    return self._confirm(self._make_pending(KIND_KEY_REPLACE, profile_id), text)
            self._pending = None
            result = llm_keys.save_api_key(
                profile_id, key, loader=self._key_loader(), platform=self._platform(), index=SecretIndex.beside(self._path))
            return self._done(result.message, ok=result.ok, clear_key=True, view=self.view(profile_id), keep_edits=True)

    def key_delete(self, profile_id: Any) -> dict[str, Any]:
        """「削除…」（キー）。確かめを返す。答えの「はい」で保管庫から消す。"""
        if (bad := self._no_settings()) is not None:
            return bad
        if not isinstance(profile_id, str):
            return _failure("invalid_input", "内部エラー：要求の形式が正しくありません（コード：profile）")
        with self._lock:
            if not ed.profile_exists(self._path, profile_id):
                return self._done(ed.profile_not_found(), ok=False, clear_key=True)
            if self._is_cli(profile_id):
                return self._done(ed.CLI_LOGIN_NOTE, ok=False, clear_key=True)
            pending = self._make_pending(KIND_KEY_DELETE, profile_id)
            return self._confirm(pending, ed.key_delete_confirm(llm_keys.store_name(self._platform())), title="API キーの削除", clear_key=True)

    def key_check(self, profile_id: Any) -> dict[str, Any]:
        """「確かめる」（REQ-69）。**そのプロファイルのキー1つだけ**を OS の認証情報ストアから読み、控えを直して、状態を知らせる。
        キーの値は返さない（「保存済み …末尾4文字」「未設定」だけ）。人が押したときだけ読む（開く・選ぶでは読まない）。"""
        if (bad := self._no_settings()) is not None:
            return bad
        if not isinstance(profile_id, str):
            return _failure("invalid_input", "内部エラー：要求の形式が正しくありません（コード：profile）")
        with self._lock:
            if not ed.profile_exists(self._path, profile_id):
                return self._done(ed.profile_not_found(), ok=False)
            if self._is_cli(profile_id):
                return self._done(ed.CLI_LOGIN_NOTE, ok=False)
            display = llm_keys.check_api_key(profile_id, index=SecretIndex.beside(self._path), loader=self._key_loader())
            if display.status == "unavailable":
                return self._done(f"API キーを確認できませんでした：{display.text}", ok=False, view=self.view(profile_id), keep_edits=True)
            return self._done(f"API キーを確認しました：{display.text}", view=self.view(profile_id), keep_edits=True)

    def _is_cli(self, profile_id: str) -> bool:
        try:
            found = load_profiles(self._path)
        except LlmProfilesError:
            return False
        profile = found.get(profile_id) if found is not None else None
        return profile is not None and profile.api_format in CLI_FORMATS

    def _cli_name(self, profile_id: str) -> str | None:
        """CLI の形式なら、その CLI の表示名（Claude Code CLI など）。ほかは None。"""
        try:
            found = load_profiles(self._path)
        except LlmProfilesError:
            return None
        profile = found.get(profile_id) if found is not None else None
        if profile is None or profile.api_format not in CLI_FORMATS:
            return None
        return llm_check.cli_display_name(profile.api_format)

    # ---------------------------------------------------------------- 接続テスト

    def check(self, current_id: Any, typed_value: Any) -> dict[str, Any]:
        """「AI 接続テスト」。保存していない変更があるときは断る。送る前に、接続先・モデル・送る文・キーの読み元を見せて確かめる。"""
        if (bad := self._no_settings()) is not None:
            return bad
        typed = self._typed(typed_value)
        if not isinstance(current_id, str) or typed is None:
            return _failure("invalid_input", "プロファイルの指定を読み取れません")
        with self._lock:
            if self._checking:
                return self._done("接続テストの結果を待っています", ok=False, refused=True)
            shown = ed.profiles_view(self._path, selected=current_id)
            if shown.error is not None:
                return self._done(ed.profile_unreadable(shown.error), ok=False)
            if not shown.profiles_saved or self._dirty(current_id, typed):
                return self._done(CHECK_NEED_SAVE, ok=False, refused=True)
            plan = self._plan(current_id)
            if plan.refused is not None:
                return self._check_line(plan.refused, ok=False, stamp=True)
            pending = self._make_pending(KIND_CHECK, current_id, body=plan.confirm)
            return self._confirm(pending, plan.confirm, title=llm_check.CONNECTION_CHECK_TITLE)

    def _plan(self, profile_id: str) -> llm_check.CheckPlan:
        assert self._locations is not None
        return llm_check.prepare_check(self._locations, profile_id, key_loader=self._key_loader(), platform=self._platform())

    def _check_line(self, text: str, *, ok: bool, stamp: bool = False) -> dict[str, Any]:
        line = f"{text}（{self._now().strftime('%H:%M')}）" if stamp else text
        return {"ok": True, "check_line": line, "check_ok": ok}

    def _answer_check(self, pending: _Pending, choice: str) -> dict[str, Any]:
        if choice == ANSWER_DONT_SEND:
            self._pending = None
            return self._check_line(llm_check.CHECK_DECLINED, ok=False)
        # 答えるときに、中身を組み立て直す。見せた確認の文と違えば、送らずに聞き直す
        plan = self._plan(pending.target)
        if plan.refused is not None:
            self._pending = None
            return self._check_line(plan.refused, ok=False, stamp=True)
        if plan.confirm != pending.body:
            fresh = self._make_pending(KIND_CHECK, pending.target, body=plan.confirm)
            return self._confirm(fresh, plan.confirm, title=llm_check.CONNECTION_CHECK_TITLE, changed=True)
        self._pending = None
        self._checking = True
        profile_id = pending.target
        cli = self._is_cli(profile_id)
        if getattr(self._hooks, "start_thread", True):
            threading.Thread(target=self._run_check, args=(profile_id, cli), name="llm-check", daemon=True).start()
            return {"ok": True, "check_line": llm_check.CHECK_SENDING, "check_ok": None, "sending": True}
        line = self._run_check(profile_id, cli)  # テストでは呼んだスレッドで最後まで動かす
        return {"ok": True, "check_line": line, "check_ok": None, "sending": False}

    def _run_check(self, profile_id: str, cli: bool) -> str:
        """固定の1行を1回だけ送る（関所の入口。再試行しない・回数に数える・作業記録は書かない）。結果は画面の知らせで返す。"""
        assert self._locations is not None
        try:
            hooks = self._hooks
            kwargs: dict[str, Any] = {}
            if hooks is not None:
                kwargs = {"environ": hooks.environ, "key_loader": hooks.key_loader, "client_factory": hooks.client_factory}
                if hooks.clock is not None:
                    kwargs["clock"] = hooks.clock
            result = llm_check.run_llm_check(self._locations, profile_id, **kwargs)
            line = llm_check.result_line(result, self._now(), cli=cli, cli_name=self._cli_name(profile_id) if cli else None)
            ok = result.ok
        except Exception as exc:  # noqa: BLE001 - 想定外の例外は、型名だけを添える
            line = f"接続テストを完了できませんでした（{type(exc).__name__}）（{self._now().strftime('%H:%M')}）"
            ok = False
        finally:
            with self._lock:
                self._checking = False
        if self._event is not None:
            try:
                self._event({"type": EVENT_CHECK_DONE, "profile_id": profile_id, "line": line, "ok": ok})
            except Exception:  # noqa: BLE001
                pass
        return line

    # ---------------------------------------------------------------- 確かめの答え

    def answer(self, token: Any, choice: Any, typed_value: Any = None) -> dict[str, Any]:
        """確かめの答え。**待っている確かめの札と答えが合うときだけ**行う（合わなければ何もしない）。"""
        if (bad := self._no_settings()) is not None:
            return bad
        if not isinstance(token, str) or not isinstance(choice, str):
            return _failure("invalid_input", "確認への回答を読み取れません")
        with self._lock:
            pending = self._pending
            if pending is None or not secrets.compare_digest(pending.token, token) or choice not in _ANSWERS.get(pending.kind, ()):
                return _failure("not_waiting", "回答を待っている確認がありません（古い確認、または選択できない回答です）")
            typed = self._typed(typed_value) if typed_value is not None else None
            if pending.kind == KIND_CHECK:
                return self._answer_check(pending, choice)
            self._pending = None
            if pending.kind == KIND_DISCARD:
                if choice == ANSWER_NO:
                    return {"ok": True}
                return {"ok": True, "view": self.view(pending.target)}
            if pending.kind == KIND_DELETE:
                if choice == ANSWER_NO:
                    return {"ok": True}
                action = ed.delete_selected(self._path, pending.target, key_loader=self._key_loader(), platform=self._platform())
                if action.select_id is not None and action.select_id != pending.target:
                    # ファイルからは消えている（キーを保管庫から消せなかったときも、一覧は読み直す）
                    return self._done(action.message, ok=action.ok, view=self.view(action.select_id))
                return self._done(action.message, ok=False)
            if pending.kind == KIND_KEY_DELETE:
                if choice == ANSWER_NO:
                    return {"ok": True, "clear_key": True}
                result = llm_keys.delete_api_key(
                    pending.target, loader=self._key_loader(), platform=self._platform(), index=SecretIndex.beside(self._path))
                return self._done(result.message, ok=result.ok, clear_key=True, view=self.view(pending.target), keep_edits=True)
            if pending.kind == KIND_KEY_REPLACE:
                # 置き換えない（「いいえ」）。「はい」は答えではなく、画面が札つきで ``key_save`` をもう一度呼ぶ（キーは Python に持たない）
                return {"ok": True, "clear_key": True}
            if pending.kind == KIND_EXPORT_CONFIRM:
                return self._answer_export(pending, choice)
            if pending.kind == KIND_IMPORT_CONFIRM:
                return self._answer_import(pending, choice)
            return self._answer_three(pending, choice, typed)

    def _answer_three(self, pending: _Pending, choice: str, typed: ed.ProfileInput | None) -> dict[str, Any]:
        """3択の確かめ（保存・新規作成・複製）の答え。読み直して、選んでいるプロファイルが同じときだけ行う。"""
        if choice == ANSWER_CANCEL:
            return {"ok": True}  # 何も書かない。入れた値は欄に残る
        if typed is None:
            return _failure("invalid_input", "入力した値を読み取れません")
        editor = self._editor_of(pending.target)
        if editor is None:
            return {"ok": True}
        if choice == ANSWER_NEW:
            # 新しい id で作って選ぶ（元のプロファイルとキーは変えない）。新規作成・複製は重ねない
            return self._saved(ed.save_as_new(self._path, pending.target, typed, self._checks()))
        saved = ed.save_selected(self._path, pending.target, typed, self._checks())
        if pending.kind == KIND_OVERWRITE or not saved.ok:
            return self._saved(saved)
        if pending.kind in (KIND_EXPORT, KIND_IMPORT):
            # 書き換えてから、書き出し・取り込みの次の段へ（一覧は読み直して渡す）
            self._fresh_ids.discard(pending.target)
            target = saved.select_id or pending.target
            if pending.kind == KIND_EXPORT:
                return self._export_confirm(target, view=self.view(target))
            return self._import_choose(target, view=self.view(target))
        # 書き換えてから、新規作成・複製をする
        if pending.kind == KIND_ADD:
            return self._added(ed.add_new_profile(self._path, pending.template or ed.DEFAULT_TEMPLATE))
        return self._saved(ed.duplicate_selected(self._path, saved.select_id or pending.target))

    # ---------------------------------------------------------------- 書き出し・取り込み（REQ-91）

    def _choose_file(self, mode: str) -> tuple[Path | None, dict[str, Any] | None]:
        """OS の窓でファイルを選ぶ（場所は Python の中だけに持つ）。（選んだ場所, 断りの返事）。選ばずに閉じたら（None, None）。"""
        if self._profiles_file_chooser is None:
            return None, _failure("not_supported", "この画面ではファイル選択ダイアログを開けません")
        try:
            chosen = self._profiles_file_chooser(mode)
        except Exception as exc:  # noqa: BLE001 - 窓が開けなかっただけ
            return None, _failure("not_supported", f"ファイル選択ダイアログを開けませんでした（{type(exc).__name__}）")
        if not isinstance(chosen, str) or not chosen:
            return None, None
        return Path(chosen), None

    def export_(self, current_id: Any, typed_value: Any) -> dict[str, Any]:
        """「書き出す…」。窓が使えなければ断る。保存していない変更があるときは3択の確かめ、無ければ件数と「API キーは入りません」の確かめを返す。"""
        if (bad := self._no_settings()) is not None:
            return bad
        typed = self._typed(typed_value)
        if not isinstance(current_id, str) or typed is None:
            return _failure("invalid_input", "プロファイルの指定を読み取れません")
        if self._profiles_file_chooser is None:
            return _failure("not_supported", "この画面ではファイル選択ダイアログを開けません")
        with self._lock:
            if (stop := self._unreadable() or self._unsaved_choices(KIND_EXPORT, current_id, typed)) is not None:
                return stop
            return self._export_confirm(current_id)

    def _export_confirm(self, current_id: str, *, changed: bool = False, **extra: Any) -> dict[str, Any]:
        """書き出しの確かめ（何も書かない）。件数と「API キーは入りません」を見せる。"""
        try:
            plan = bundle.prepare_export(self._path, self._checks())
        except bundle.BundleError as exc:
            self._pending = None
            return self._done(str(exc), ok=False)
        pending = self._make_pending(KIND_EXPORT_CONFIRM, current_id)
        pending.digest = plan.digest
        body = bundle.export_confirm_body(plan.count)
        return self._confirm(pending, body, title=bundle.EXPORT_TITLE, changed=changed, **extra)

    def import_(self, current_id: Any, typed_value: Any) -> dict[str, Any]:
        """「取り込む…」。窓が使えなければ断る。保存していない変更があるときは3択の確かめ、無ければ OS の開く窓でファイルを選んで確かめを返す。"""
        if (bad := self._no_settings()) is not None:
            return bad
        typed = self._typed(typed_value)
        if not isinstance(current_id, str) or typed is None:
            return _failure("invalid_input", "プロファイルの指定を読み取れません")
        if self._profiles_file_chooser is None:
            return _failure("not_supported", "この画面ではファイル選択ダイアログを開けません")
        with self._lock:
            if (stop := self._unreadable() or self._unsaved_choices(KIND_IMPORT, current_id, typed)) is not None:
                return stop
            return self._import_choose(current_id)

    def _all_folders_note(self) -> str | None:
        """「すべてのプロファイル」を許したフォルダか全体の既定があるときだけ出す1行。読むだけで書かない。読めないときは安全な側（1行を出す）。
        保存した値だけを見て「効いている値」までは見ないので、多めに出ることがある。"""
        assert self._locations is not None
        try:
            config = load_config(self._locations.config_file)
            devices = load_devices(devices_path(self._locations))
        except (ConfigError, DevicesFileError, OSError):
            return bundle.IMPORT_ALL_FOLDERS_UNKNOWN_NOTE
        if config.safety.llm_profiles_default.is_all:
            return bundle.IMPORT_ALL_FOLDERS_NOTE
        for folder_path in devices.folder_paths():
            folder = devices.folder(folder_path)
            if folder is not None and folder.llm_profiles.is_all:
                return bundle.IMPORT_ALL_FOLDERS_NOTE
        return None

    def _import_choose(self, current_id: str, **extra: Any) -> dict[str, Any]:
        """OS の開く窓でファイルを選び、確かめて、足す名前・接続先の一覧の確かめを返す（何も書かない）。"""
        source, refusal = self._choose_file("open")
        if refusal is not None:
            return refusal
        if source is None:
            return {"ok": True, **extra}  # 選ばなかった：何もしない
        try:
            found = bundle.read_bundle(source, self._checks())
            names = bundle.plan_names(found, bundle.current_profiles(self._path))
        except bundle.BundleError as exc:
            self._pending = None
            return self._done(str(exc), ok=False, **extra)
        pending = self._make_pending(KIND_IMPORT_CONFIRM, current_id)
        pending.source, pending.digest, pending.names = source, found.digest, names
        rows = [
            {"name": row.name, "format": row.api_format, "model": row.model, "destination": row.destination, "warning": row.warning}
            for row in bundle.import_rows(found, names)
        ]
        foot = [bundle.IMPORT_WARNING]
        if found.prompt_count:
            foot.append(bundle.import_prompts_note(found.prompt_count))
        if (note := self._all_folders_note()) is not None:
            foot.append(note)
        return self._confirm(pending, bundle.import_confirm_head(len(names)), title=bundle.IMPORT_TITLE, rows=rows, foot=foot, **extra)

    def _answer_export(self, pending: _Pending, choice: str) -> dict[str, Any]:
        """書き出しの確認の答え。中身を作り直し、確認のときと違えば確認をもう一度出す。同じなら OS の保存の窓で選んで書く。"""
        if choice == ANSWER_CANCEL:
            return {"ok": True}
        try:
            fresh = bundle.prepare_export(self._path, self._checks())
        except bundle.BundleError as exc:
            return self._done(str(exc), ok=False)
        if fresh.digest != pending.digest:
            return self._export_confirm(pending.target, changed=True)
        target, refusal = self._choose_file("save")
        if refusal is not None:
            return refusal
        if target is None:
            return {"ok": True}  # 選ばなかった：何もしない
        try:
            count = bundle.export_bundle(target, self._path, self._checks(), digest=pending.digest)
        except bundle.BundleChanged:
            return self._export_confirm(pending.target, changed=True)
        except bundle.BundleError as exc:
            return self._done(str(exc), ok=False)
        return self._done(bundle.export_done(count))

    def _answer_import(self, pending: _Pending, choice: str) -> dict[str, Any]:
        """取り込みの確認の答え。ファイルを読み直し、確認したときとハッシュ・名前が同じときだけ足す。"""
        if choice == ANSWER_CANCEL or pending.source is None:
            return {"ok": True}
        try:
            added = bundle.import_bundle(pending.source, pending.digest, pending.names, self._path, self._checks())
        except bundle.BundleChanged:
            return self._done(bundle.IMPORT_CHANGED, ok=False)
        except bundle.BundleError as exc:
            return self._done(str(exc), ok=False)
        for profile in added:
            try:
                ed.note_new_profile_has_no_key(self._path, profile)  # 控えに「未設定」を書く（OS の保管庫には触らない）
            except Exception:  # noqa: BLE001 - 控えが書けなくても、足したプロファイルはそのまま使える
                pass
        return self._done(bundle.import_done(len(added)), view=self.view(added[0].id if added else None))

    # ---------------------------------------------------------------- CLI の場所

    def cli_check(self, api_format: Any, cli_path: Any = "") -> dict[str, Any]:
        """CLI のパスの「確認」（REQ-81 件14・27）。欄が空なら PATH とよくある入れ場所から、入っていればその場所だけで CLI を探し、
        「<場所> --version」を1回だけ動かして版が取れるかを見る。何も書かない・API キーを使わない・LLM へ送らない。
        結果は cli_ok（動くか）と cli_line（人の言葉の1行）で返す。"""
        if not isinstance(api_format, str) or api_format not in CLI_FORMATS:
            return _failure("not_cli", "CLI の形式（Claude Code CLI・Codex CLI）のプロファイルだけ確認できます")
        typed = cli_path.strip() if isinstance(cli_path, str) else ""
        if len(typed) > MAX_CLI_PATH_CHARS or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in typed):
            return {"ok": True, "cli_ok": False, "cli_line": "CLI のパスに使えない文字が入っています。入れ直すか、［参照…］で選んでください"}
        name = llm_check.cli_display_name(api_format)
        env = cli_env(getattr(self._hooks, "environ", None))
        location = cli_locate.locate_cli(api_format, typed or None, env)
        if location.path is None:
            if typed:
                line = f"入れた場所に {name} が見つかりません（{typed}）。場所を確認するか、［参照…］で選び直してください"
            else:
                where = "・".join(_with_tilde(item) for item in location.searched)
                line = f"{name} が見つかりません（{where} を探しました）。CLI の場所を入れるか、［参照…］で選んでください"
            return {"ok": True, "cli_ok": False, "cli_line": line}
        found = cli_locate.cli_version(location.path, cli_locate.with_common_dir(env, location))
        where = _with_tilde(location.path)
        if found.version is None:
            return {"ok": True, "cli_ok": False, "cli_line": f"{name} は見つかりましたが、版を取得できませんでした（{found.problem}）：{where}"}
        how = {cli_locate.SOURCE_PATH: "（PATH にあります）", cli_locate.SOURCE_COMMON: "（PATH には無く、よくある入れ場所で見つけました。CLI のパスに入れておくと確実です）"}.get(location.source or "", "")
        return {"ok": True, "cli_ok": True, "cli_line": f"使えます：{where}（版：{found.version}）{how}"}

    def choose_cli(self, current: Any = "") -> dict[str, Any]:
        """CLI の場所を選ぶ窓（OS のファイルの窓）を開く。選んだ場所を ``path`` に返す（欄に入れるだけで、ファイルには書かない）。"""
        if self._cli_chooser is None:
            return _failure("not_supported", "この画面ではファイル選択ダイアログを開けません。パスを入力してください")
        try:
            chosen = self._cli_chooser(current if isinstance(current, str) else "")
        except Exception as exc:  # noqa: BLE001 - 窓が開けなかっただけ
            return _failure("not_supported", f"ファイル選択ダイアログを開けませんでした（{type(exc).__name__}）")
        return {"ok": True, "path": chosen if isinstance(chosen, str) and chosen else None}
