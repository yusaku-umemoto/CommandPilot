"""AI の欄から頼むアプリの操作を、画面の側で行う（REQ-96。ADR-0046 決定1・2・4・5）。見分けと解決は ``flows/app_action.py``（画面を知らない）、ここは「行う所」。

**行うときは、画面のボタンと同じ処理を通す**：ログの操作は、ブリッジの今の口（``log_pause``・``log_resume``・``log_switch_defaults``・``log_switch``・``open_log_file``・
``open_log_folder``。確かめも、断り方も同じ）をそのまま呼ぶ。タブの切り替え・機器一覧の絞り込み・接続・再接続・同じ機器をもう1つのタブで開くは、画面の JS が持つ処理なので、
知らせ ``ai_app_do``（頼みの番号・操作・確かめた通し番号か機器名）を画面へ送り、画面が今の関数（``activate``・``loadDevices``・``connectDevice``・``reconnectTab``・「同じ設定でもう1本」）で行う。
別の道は作らない。AI は機器へも画面へも直接触れない（操作の案を返すだけ）。

- **誰が操作を作るか**：利用者が入力欄に打った文だけ。機器の出力・添付・検索の結果・前の調査の答えは、この部品に渡さない（このモジュールに、それらを受け取る引数が無い）
- **接続（区分 B）**：決め方は ``flows/app_action.connect_plan``。チェックの一覧は、承認とは別の種類の問い（``connect_pick``。``AiAsker.ask_connect_pick``）で出す
  （答えは選んだ番号の並びか「やめる」だけ。承認の答え・照合値は使えず、この問いの答えは承認に使えない）。1台ごとに新しいタブを開き、つながらない機器があっても残りは続ける。
  結果は、接続の呼び出しに付いた頼みの印（``app_request``）で受ける（REQ-67 の ``ai_request`` と同じ作り。印は接続の設定には渡さない）。
  ホストキーの確認・認証の入力は、今までどおり各タブで人が行う（AI は答えない）。待っている間にタブが閉じる・つながらないときは、その理由を会話に出して次へ進む
- **ログの切り替え**：記録中なら止める → 名前（省くと今の形式）・保存先（省くと今の場所）で切り替える。途中で失敗したら、**止めたのがこの操作なら**、元のファイルで記録を再開する。
  再開もできなければ、記録が止まっていることをはっきり出す。保存先を付けるときは、その道が依頼の文（か AI の問いへの答え）に書かれているときだけ使う
  （``flows/app_settings.directory_in_request``。ログの既定の変更と同じ確かめ。外れたら、止める前に断る）。名前は部品の型が ``/``・``\\``・``..``・空白だけを断る
- **機器一覧の変更（区分 C。REQ-98）**：機器の編集・複製・移動・削除とフォルダの作成・名前変更・移動・削除は、``gui/app_edit.py``（確かめの表 ``edit_table`` → 人が［実行］を押してから、画面と同じ共通の流れ
  〔監査ログが先 → devices.json。``requested_by`` は ai〕で行う）。表を出す前・断ったときは何も書かず、「行う前」の監査ログも［実行］の中で書く。直前の変更（と登録）は ``RegistrationStore`` に1つだけ持ち、
  ［元に戻す］・「さっきの変更を戻して」は ``_undo`` が ``app_edit.run_undo``（変更）か ``app_register.run_undo``（登録）へ振り分ける。許可していないフォルダは、AI に名前を送らず、依頼の文の言葉で手元で探す
- **設定の変更（区分 C。REQ-99）**：登録コマンドの追加・編集、表示、接続の既定値、ログの既定は、``gui/app_settings.py``（同じ ``edit_table`` の表 → 人が［実行］を押してから、**画面の保存と同じ口**
  〔``commands_save``・``comfort_save``・``comfort_extra_save``〕で保存。AppHost の内部の口で、公開の口は増やさない）。設定を読み直して表のときと比べ、変わっていたら表を出し直す。**戻せない**（ADR-0046 決定2：
  戻すのは機器一覧の変更だけ）ので、表と保存後の知らせにそう書く。監査ログは ``ai_app_action``（操作の名前と設定の名前だけ。値は入れない）
- **画面を開く（区分 D）・使い方の質問（区分 A。REQ-99）**：``_open_screen`` は、決まった画面を開く知らせ（``ai_app_do`` の ``open_screen``）と、押す場所の文（``app_ops.SCREENS`` のコードの文。AI が作った文は使わない）を出すだけ。
  値は何も変えない。``_usage`` は ``gui/app_usage.py`` が guide の節をもとに答える（答えは文字だけで画面へ。答えから操作は作らない）
- **守り**：AI の作業中のタブ・別の AI が使用中のタブ・人の番のタブへの再接続と「もう1つ開く」は、理由を出して断る。中止は、操作と操作の間で見る
- **監査ログ**（``ai_app_action``。入口は gui だけ）：各操作を行う**前**と、人が一覧で選んだ**後**に書く。書けなければ、その操作は行わない。依頼の文には今の伏せ字を当てる。認証情報は入れない
- **作業記録**：依頼1つに1つ。必ず ``task_finished`` まで書く（``flows/app_action.Journal``）
- 会話に出す機器名・フォルダ名は ``ai_view.shown`` を通す（画面は textContent で入れる。HTML にしない）

動かすスレッドは、画面からの呼び出しとは別（``AiHooks.start_thread`` が偽ならテスト用に呼んだスレッドで最後まで）。動いている印は、今の ``AiPane.running``・``reserved`` を使う。
"""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from commandpilot.flows import app_action as flow
from commandpilot.flows import app_settings as settings_flow
from commandpilot.flows import device_edit as de
from commandpilot.flows import device_register as reg
from commandpilot.flows.folder_permission import ProtectedFolderPermission, allowed_profiles
from commandpilot.flows.human import ASK_BEFORE, AiQuestionSet, AskedQuestion
from commandpilot.gui import ai_view, app_edit, app_register, app_settings
from commandpilot.gui.ai_asker import AiAsker
from commandpilot.llm.gateway import FolderGrant, Gateway
from commandpilot.llm.gateway.permission import PermissionSource, UserChoice
from commandpilot.parts import app_ops
from commandpilot.parts.app_ops import AppAction
from commandpilot.safety.audit import AuditError, AuditLog
from commandpilot.safety.masking import mask_text
from commandpilot.safety.protected import guard
from commandpilot.safety.protected.guard import ProtectedPaths
from commandpilot.settings.config import ConfigError
from commandpilot.settings.devices.editing import NewDeviceDefaults
from commandpilot.settings.devices.model import Device, DeviceList, folder_text
from commandpilot.settings.devices.store import DevicesFileError, devices_path, load_devices
from commandpilot.settings.llm_profiles import LlmProfilesError, load_profiles, profiles_path
from commandpilot.settings.llm_usage import LlmUsageError, load_llm_usage, usage_settings_path
from commandpilot.settings.paths import Locations, audit_log_path
from commandpilot.tasks.record import TaskRecord, TaskRecordError

if TYPE_CHECKING:
    from commandpilot.gui.ai_pane import AiHooks, AiPane, AiPanes

Notify = Callable[[dict[str, Any]], None]

ENTRANCE: Final = "gui"

CODE_NO_SETTINGS: Final = "no_locations"
CODE_NO_PROFILE: Final = "profile_required"
CODE_BAD_PANE: Final = "no_tab"
CODE_RUNNING: Final = "already_running"

# 会話に出す文
TEXT_NOT_CONNECTED_INVESTIGATE: Final = "機器の調査は、接続してから頼めます。「コアスイッチに接続して」のように接続する機器を頼むか、機器に接続してからもう一度頼んでください"
TEXT_STOPPED: Final = "中止しました。残りの操作は行いません"
TEXT_LOG_STOPPED: Final = "記録が止まっています。元のファイルで再開できませんでした。ログの［再開］を押してください"
TEXT_AUDIT_FAILED: Final = "監査ログに書けないため、この操作は行いません"
TEXT_NO_CANDIDATE: Final = "接続する機器が見つかりませんでした。何も接続していません"
TEXT_NEAREST: Final = "近い名前の機器：{names}"
TEXT_PICK_CANCELLED: Final = "接続をやめました。何も接続していません"
TEXT_HOSTKEY_WAIT: Final = "{device}：ホストキーの確認待ちです。そのタブで人が確認してください（AI は答えません）"
TEXT_CONNECT_FAILED: Final = "{device} に接続できませんでした：{reason}"
TEXT_CONNECT_TIMEOUT: Final = "{device}：接続の結果を待てませんでした。そのタブで確認してください"
TEXT_AFTER_RECONNECT: Final = "再接続を始めたので、残りの操作は行いません"
TEXT_INVESTIGATE_HINT_ONE: Final = "続けて調べる文を入力欄に入れました。内容を確認して、［送信］を押してください（送信は人が行います）"
TEXT_INVESTIGATE_HINT_MANY: Final = "続けて調べる依頼は、どのタブで続けるかを選んで、そのタブの入力欄に書いてください（複数の機器へは、同時に調べません）：{text}"
TEXT_DEVICE_GONE: Final = "{device}：機器一覧から無くなったか、名前・フォルダが変わったため、つなぎません"
TEXT_PICK_TITLE: Final = "接続する機器を選んでください"
TEXT_UNDO_REQUEST: Final = "さっきの変更を戻す"  # ［元に戻す］のボタンの依頼の文（会話・作業記録・監査ログに書く）

CONNECT_WAIT_SECONDS: Final = 120.0  # 接続の結果（開けた・失敗・ホストキーの確認待ち）を待つ上限。認証の入力は人が行うので、少し長く待つ
POLL_SECONDS: Final = 0.2


def failure(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "code": code, "message": message, **extra}


@dataclass
class AppHost:
    """ブリッジ（``Api``）が渡す、画面と同じ処理への口。テストは偽物を渡す。ログの口は、ブリッジの同じ名前の口（画面のボタンと同じ処理。確かめ・断り方も同じ）。"""

    tabs: Callable[[], list[flow.TabInfo]]
    devices: Callable[[], list[Device] | None]  # 機器一覧を読み直す（読めなければ None）
    log_pause: Callable[[int], dict[str, Any]]
    log_resume: Callable[[int], dict[str, Any]]
    log_switch_defaults: Callable[[int], dict[str, Any]]
    log_switch: Callable[[int, str, str], dict[str, Any]]
    open_log_file: Callable[[int], dict[str, Any]]
    open_log_folder: Callable[[int], dict[str, Any]]
    blocked: Callable[[int, int], str]  # (対象のタブの通し番号, 頼んだ欄の番号) → 再接続・もう1つ開くを断る理由（行えるなら空）
    tab_known: Callable[[int], bool] = lambda gen: False
    # ---- 機器の一括登録・戻し（REQ-97）。登録は、画面の取り込みと同じ中身（``DeviceImport``）を AI 用に別に持ち（確認待ちがぶつからない。出どころは import・requested_by は ai）、
    # 戻しは機器一覧の直しの共通の流れ（監査ログが先 → devices.json）を requested_by ai で通る。どれも、渡されていなければ一括登録は使えない
    device_list: Callable[[], DeviceList | None] = lambda: None  # 機器一覧全体を読み直す（読めなければ None）
    defaults: Callable[[], Any] = lambda: NewDeviceDefaults()  # 新しい機器の最初の値（読めなければ、画面に返す失敗の dict）
    known_credentials: Callable[[], tuple[str, ...] | None] = lambda: None  # CommandPilot に登録された認証情報の名前（読めなければ None）
    devices_import: Callable[[], Any] = lambda: None  # AI 用の取り込みの口（``gui/device_import.DeviceImport``）
    edit_devices: Callable[[Callable[[DeviceList], Any]], dict[str, Any]] | None = None  # 機器一覧の直しの共通の流れ（requested_by は ai）
    after_confirm: Callable[[str, Callable[[dict[str, Any]], None]], None] = lambda token, callback: None  # 確認の窓で書けたときに呼ぶ処理を、確認の札に結ぶ
    # ---- 今ある機器・フォルダの編集・複製・移動・削除・フォルダの操作と、その戻し（REQ-98。内部の口。画面（JS）から呼べる口は増やさない）
    # preview_edit：共通の流れの計画づくりだけを行う（札は作らない・何も書かない）。確認の窓が出るか・LLM の許可・承認の決まりが変わる機器の名前・誤りの理由を返す
    preview_edit: Callable[[Callable[[DeviceList], Any]], dict[str, Any]] | None = None
    saved_lookup: Callable[[], Callable[[str, str], Any] | None] = lambda: None  # 最後に画面で保存した値を引く関数（場所, 名前 → 値）。読めなければ None
    # REQ-101：資格情報ストアの全部の秘密の値（読めなければ空）。一括登録の作業記録・監査ログ・LLM の答えの記録の伏せ字に使う（送る一覧の文には使わない）
    known_secrets: Callable[[], tuple[str, ...]] = lambda: ()
    # ---- 登録コマンド・表示・接続とログの既定値（REQ-99。内部の口。画面（JS）から呼べる口は増やさない）。
    # settings_state は、config.toml・commands.toml・devices.json を**読み直した**今の設定の写し（読めなければ None）。保存の3つは、画面の保存と同じ口（確かめも同じ）
    settings_state: Callable[[], Any] = lambda: None
    commands_save: Callable[[str, str | None, dict[str, Any]], dict[str, Any]] | None = None
    comfort_save: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    comfort_extra_save: Callable[[dict[str, Any]], dict[str, Any]] | None = None


@dataclass
class _Connect:
    """接続1台の結果待ち（頼みの印ごと）。"""

    request_id: str
    device: str
    event: threading.Event = field(default_factory=threading.Event)
    result: tuple[str, ...] | None = None  # ("opened", 通し番号) | ("failed", 理由) | ("hostkey",)
    done: bool = False


@dataclass
class _Run:
    """動いている依頼1つ。"""

    pane: AiPane
    gen: int  # 頼んだ欄の番号（接続中のタブなら接続の通し番号、接続していないタブなら欄の番号）
    ask: str
    connected: bool
    journal: flow.Journal
    audit: AuditLog
    gateway: Gateway | None  # 登録の戻しだけの依頼（LLM を使わない）では None
    profile_id: str
    permission: PermissionSource | None
    profile_name: str
    destination: str
    devices: list[Device]
    allowed: Callable[[Device], bool]
    lists: flow.PromptLists
    decision: flow.Decision
    task_id: str
    new_gens: list[int] = field(default_factory=list)  # この依頼でつながったタブの通し番号（順）
    stopped_reason: str = ""
    # REQ-97：mode は "decide"（見分けの部品で決める）・"register"（見分けを呼ばず、すぐ一括登録。貼り付けた一覧・今のひな形）・"undo"（［元に戻す］のボタン）。
    # source は渡された一覧（貼り付けた本文は、メモリの中だけ。作業記録・会話の知らせには入れない）、pasted_lines は貼り付けた行の数（REQ-105：画面は、自分が送った入力欄の文を吹き出しに出す。本体は本文を送り返さない。行の数は、画面がその文を使う目印）
    mode: str = "decide"
    source: reg.Source | reg.Refusal | None = None
    pasted_lines: int = 0
    secrets: tuple[str, ...] = ()  # REQ-101：資格情報ストアの値（一括登録の依頼のときだけ読む。記録・監査ログ・LLM の答えの記録の伏せ字用）
    folder_allowed: Callable[[tuple[str, ...]], bool] = field(default=lambda path: False)  # REQ-98：このフォルダは、使うプロファイルを許可しているか
    answers: tuple[str, ...] = ()  # この依頼で AI の問いに利用者が答えた文（選んだ選択肢・自由に書いた文）。編集・設定の新しい値を確かめるとき、依頼の文と同じに数える（決定者 2026-12-08）
    notice: str = ""  # REQ-99：mode が "notice" のとき、LLM に何も送らずに会話へ出す文（複数行の登録コマンドの頼みが一覧らしいとき）


class AppActionRunner:
    """AI の欄のアプリの操作の流れ（見分け → 解決 → 行う）。``AiPanes`` が1つ持つ。"""

    def __init__(self, panes: AiPanes, notify: Notify, locations: Locations | None, audit_file: Any, hooks: AiHooks, host: AppHost) -> None:
        self._panes = panes
        self._notify = notify
        self._locations = locations
        self._audit_file = audit_file
        self._hooks = hooks
        self._host = host
        self._lock = threading.Lock()
        self._connects: dict[str, _Connect] = {}
        self._registrations = app_register.RegistrationStore()  # 直前の AI からの登録（メモリの中だけ。アプリを終えると消える。戻せるのは1回だけ）

    @property
    def can_undo(self) -> bool:
        """戻せる登録があるか。"""
        return self._registrations.get() is not None

    # ---------------------------------------------------------------- 準備（接続していないタブ・接続中のタブ）

    def options(self) -> dict[str, Any]:
        """接続していないタブで選べるプロファイル（全部。既定は「今使う設定」）と、送り先の名前・接続先。何も送らない・数えない・キーは読まない。"""
        if self._locations is None:
            return failure(CODE_NO_SETTINGS, "設定フォルダが決まっていないため、AI アシスタントを開始できません")
        try:
            profiles = load_profiles(profiles_path(self._locations))
        except LlmProfilesError as exc:
            return failure("profiles_invalid", f"LLM のプロファイルを読めません：{ai_view.shown(str(exc), 300)}")
        if profiles is None or not profiles.profiles:
            return failure("profiles_missing", "LLM のプロファイルがありません。設定の「AI」タブで登録してください")
        gateway = self._gateway(None)
        choices = []
        for profile in profiles.profiles:
            summary = gateway.profile_summary(profile.id) if gateway is not None else None
            choices.append({"id": profile.id, "name": ai_view.shown(profile.name), "destination": ai_view.shown(summary[1]) if summary else ""})
        default_id = profiles.active if any(choice["id"] == profiles.active for choice in choices) else choices[0]["id"]
        return {"ok": True, "choices": choices, "default_id": default_id,
                "destination": next((choice["destination"] for choice in choices if choice["id"] == default_id), "")}

    def _gateway(self, folder_permission: Any) -> Gateway | None:
        if self._locations is None:
            return None
        hooks = self._hooks
        try:
            return Gateway(profiles_file=profiles_path(self._locations), data_dir=self._locations.data_dir, settings=load_llm_usage(usage_settings_path(self._locations)),
                           clock=hooks.clock, environ=hooks.environ, key_loader=hooks.key_loader, client_factory=hooks.client_factory,
                           folder_permission=folder_permission)
        except (LlmUsageError, OSError):
            return None

    def _prepare(self, *, pane: AiPane, gen: int, ask: str, connected: bool, device_name: str, profile_id: object) -> _Run | dict[str, Any]:
        """依頼の準備（設定・プロファイル・機器・関所・作業記録・監査ログ）。作れなければ失敗の答え（何も送っていない）。"""
        locations = self._locations
        if locations is None:
            return failure(CODE_NO_SETTINGS, "設定フォルダが決まっていないため、AI アシスタントを開始できません")
        try:
            devices = load_devices(devices_path(locations))
            effective = guard.load_effective(ProtectedPaths(locations.config_file, devices_path(locations), audit_log_path(locations)))
            profiles = load_profiles(profiles_path(locations))
        except (DevicesFileError, ConfigError, LlmProfilesError) as exc:
            return failure("settings_unreadable", f"設定を読めません：{ai_view.shown(str(exc), 300)}")
        if profiles is None or not profiles.profiles:
            return failure("profiles_missing", "LLM のプロファイルがありません。設定の「AI」タブで登録してください")
        permission = ProtectedFolderPermission(effective)
        chosen = profile_id if isinstance(profile_id, str) and profile_id else None
        if connected:  # 接続中のタブは、フォルダの許可のとおり（許しているプロファイルだけ）
            usable = [p for p in profiles.profiles if p.id in allowed_profiles(effective, device_name, tuple(q.id for q in profiles.profiles))]
            if not usable:
                return failure("folder_no_llm_permission", "フォルダが許可している LLM のプロファイルが、設定にありません")
            if chosen is None and len(usable) > 1:
                return failure(CODE_NO_PROFILE, "フォルダが複数のプロファイルを許可しています。使用するプロファイルを選択してください",
                               choices=[{"id": p.id, "name": ai_view.shown(p.name)} for p in usable])
            profile = next((p for p in usable if p.id == chosen), None) if chosen is not None else usable[0]
            if profile is None:
                return failure("profile_not_allowed", "そのプロファイルは、フォルダが許可していません")
            grant: PermissionSource = FolderGrant(device_name, profile.id)
        else:  # 接続していないタブは、人が選んだもの（初めは「今使う設定」）
            profile = profiles.get(chosen) if chosen is not None else profiles.active_profile
            if profile is None:
                return failure("profile_not_found", "そのプロファイルが LLM の設定にありません")
            grant = UserChoice(profile.id)
        gateway = self._gateway(permission)
        if gateway is None:
            return failure("usage_settings_invalid", "LLM の使用量の設定を読めません")
        if self._audit_file is None:
            return failure(CODE_NO_SETTINGS, "監査ログの保存先が決まっていないため、AI アシスタントを開始できません")
        try:
            task = TaskRecord(locations.data_dir, self._hooks.new_task_id(), clock=self._hooks.clock)
        except TaskRecordError as exc:
            return failure("task_record_error", f"作業記録を作れません（{ai_view.shown(str(exc), 200)}）")
        summary = gateway.profile_summary(profile.id)
        allowed = lambda device, pid=profile.id: permission.allows(device.name, pid)  # noqa: E731
        def folder_allowed(path: tuple[str, ...], pid: str = profile.id) -> bool:
            view = effective.folder_view(path)
            return view is not None and view.effective.allows_llm(pid)

        # REQ-98：フォルダの一覧（使うプロファイルを許可しているフォルダだけを AI に渡す）
        lists = flow.build_lists(ask, devices.devices, self._host.tabs(), gen if connected else None, allowed,
                                 folders=tuple(devices.folder_paths()), folder_allowed=folder_allowed)
        journal = flow.Journal(task)
        return _Run(
            pane=pane, gen=gen, ask=ask, connected=connected, journal=journal, audit=AuditLog(self._audit_file, entrance=ENTRANCE), gateway=gateway,
            profile_id=profile.id, permission=grant, profile_name=profile.name, destination=summary[1] if summary else "", devices=list(devices.devices),
            allowed=allowed, lists=lists, decision=flow.Decision(flow.STATUS_FAILED), task_id=task.task_id, folder_allowed=folder_allowed,
        )

    # ---------------------------------------------------------------- 入口

    def begin(self, *, pane: AiPane, gen: int, ask: str, connected: bool, device_name: str = "", profile_id: object = None,
              fallback: bool = False) -> dict[str, Any] | None:
        """依頼を受ける。見分けの部品を1回呼び、アプリの操作なら、別のスレッドで行い始める（答えは ``{"ok": True, "app": True, ...}``）。
        fallback が真（接続中のタブ）で、調査の依頼・部品の失敗・準備の失敗のときは None（呼んだ側が、今までどおり調査として始める）。
        接続していないタブでは、調査・失敗も会話に理由を出して答える。"""
        # REQ-97：貼り付けた一覧（登録の言葉があり、空でない行が3行以上）・添付した一覧は、依頼の文（登録の言葉・フォルダの言葉がある行）と一覧に分ける。
        # AI（見分けの部品）に渡す・作業記録・監査ログに書く依頼の文は、依頼の行だけ（一覧の本文は入れない）
        # REQ-100：一覧らしい入力は、登録の言葉が無くても、見分けの部品へ送らず一括登録の流れ（送る文を見せる確認つき）に入れる（接続中のタブは、操作らしい言葉があり区切りの行が2行以上のときだけ）
        pasted = flow.looks_like_pasted_list(ask, connected=connected)
        request_text, source, pasted_lines = ask, None, 0
        if pasted or len(pane.attachments) > 0:
            request_text, source = app_register.gather(pane, ask, pasted=pasted)
            if pasted:
                pasted_lines = sum(1 for line in reg.request_lines_of(ask)[1].splitlines() if line.strip())
        mode = "decide"
        if pasted or (isinstance(source, reg.Source) and source.template is not None and flow.looks_like_register_request(request_text)
                      and reg.only_register_request(request_text)):
            mode = "register"  # 見分けの部品を呼ばず、すぐ一括登録の流れへ（貼り付け：登録の言葉があり行が多い／今のひな形・台帳の見出しで頼みが「登録して」だけ）
        if pasted and flow.mentions_registered_command(ask):
            mode = "notice"  # REQ-99：複数行の登録コマンドの頼みが一覧らしく見えるとき。一括登録の確認にも見分けの部品にも送らず、「AI には送っていません」と答える（送らない向き）
        prepared = self._prepare(pane=pane, gen=gen, ask=request_text, connected=connected, device_name=device_name, profile_id=profile_id)
        if isinstance(prepared, dict):
            return None if fallback and prepared.get("code") not in (CODE_NO_PROFILE,) else prepared
        run = prepared
        run.mode, run.source, run.pasted_lines = mode, source, pasted_lines
        if mode == "register" or (isinstance(source, reg.Source) and len(pane.attachments) > 0):
            # REQ-101：一括登録かもしれない依頼は、作業記録・監査ログに、資格情報ストアの値も伏せた写しだけを書く（値は、ここで読む。一覧の送る文には使わない）
            run.secrets = self._host.known_secrets()
            run.journal = flow.Journal(run.journal.task, secrets=run.secrets)
        run.journal.request(request_text, connected=connected, device=device_name)
        if mode == "notice":
            run.notice = flow.TEXT_COMMAND_LIST_NOT_SENT
            run.decision = flow.Decision(flow.STATUS_ACTIONS)
        elif mode == "register":
            run.decision = flow.Decision(flow.STATUS_ACTIONS)
        else:
            assert run.gateway is not None and run.permission is not None
            try:
                decision = flow.decide(request=request_text, connected=connected, lists=run.lists, gateway=run.gateway, profile_id=run.profile_id,
                                       permission=run.permission, task=run.journal.task, places=self._hooks.places, journal=run.journal, known_secrets=run.secrets)
            except Exception as exc:  # noqa: BLE001 - 見分けの想定外の誤り。作業記録を終わりまで書き、何も行わずに理由（型の名前だけ）を返す（調査へも回さない）
                run.journal.finish("app_action_error", exit_code=1)
                return failure("app_failed", f"アプリの操作かどうかを判定できませんでした（{type(exc).__name__}）。何も行っていません")
            run.decision = decision
            if fallback and decision.status in (flow.STATUS_INVESTIGATE, flow.STATUS_FAILED):  # 接続中のタブ：今までどおり調査として扱う
                run.journal.decided(decision.status, (), detail=decision.text)
                run.journal.finish("app_action_to_investigation")
                return None
        # 一覧として使う添付は、読んでメモリに持った（run.source）ので、預かりから外す（次の依頼へ持ち越さない。調査へ回るときは、ここへ来ない）
        output = run.decision.output
        uses_list = isinstance(source, reg.Source) and len(pane.attachments) > 0 and (mode == "register" or run.decision.status == flow.STATUS_ASK or (
            run.decision.status == flow.STATUS_ACTIONS and output is not None and any(a.op == app_ops.REGISTER_DEVICES for a in output.actions)))
        if uses_list:
            pane.attachments.clear()
            pane.gate.cancel()
        # 判定を待つ間に、タブを閉じる・切断が来たか（AiPane.cancel が立てる「確かめの間に切れた」印。REQ-93）、［中止］を押されたか。印は消さず、何も行わずに終える。
        # 確かめと running を立てるのは同じ鍵の中（中止・手動の印は、始める前の確かめ reserve で消してある：ここで消すと、始めた直後の［中止］が消えるため）
        stopped = ""
        with pane._lock:  # noqa: SLF001 - 同じタブへ2つ目の依頼を通さない印（AiPane の中の鍵）
            if pane.cut:
                stopped = "closed"
            elif pane.stop_requested.is_set():
                stopped = "stop"
            else:
                self._start_marks(pane, run.task_id)
        if stopped:
            pane.stop_requested.set()
            pane.asker.cancel(stopped)
            run.journal.decided("cancelled", ())
            if stopped == "closed":
                run.journal.finish("app_action_cancelled")
                return failure("closed", "判定の間に、タブが閉じられたか、切断されました。何も行っていません")
            run.journal.finish("app_action_interrupted")
            return failure("stopped", "判定の間に中止しました。何も行っていません")
        if self._hooks.start_thread:
            thread = threading.Thread(target=self._run, args=(run,), name=f"ai-app-{gen}", daemon=True)
            pane.thread = thread
            thread.start()
        else:
            self._run(run)
        result: dict[str, Any] = {"ok": True, "app": True, "task_id": run.task_id, "profile": ai_view.shown(run.profile_name)}
        if uses_list:
            result["attachments_cleared"] = True  # 画面の添付の一覧も空にする
        return result

    def _reset_asker(self, pane: AiPane) -> None:
        pane.asker = AiAsker(self._notify, pane.gen, self._hooks.ask_clock)

    def _start_marks(self, pane: AiPane, task_id: str) -> None:
        """アプリの操作を始める印（呼ぶ側が欄の鍵を持つ）：問いの口を作り直し、前の調査の結果（止まった印・報告の文・［端末に入れる］のコマンド）を消してから running を立てる。"""
        from commandpilot.gui.ai_pane import WORK_APP  # ai_pane がこのモジュールを読むので、ここで読む

        self._reset_asker(pane)
        pane.clear_result()
        pane.kind = WORK_APP
        pane.task_id = task_id  # 使用中の印（作業記録の退避が、動いている記録を消さない）に載る
        pane.running = True

    # ---------------------------------------------------------------- 流れ

    def _send(self, run: _Run, event: dict[str, Any]) -> None:
        try:
            self._notify({**event, "gen": run.gen})
        except Exception:  # noqa: BLE001 - 画面への知らせの失敗で、流れを壊さない
            pass

    def _line(self, run: _Run, text: str, level: str = "info", op: str = "") -> None:
        self._send(run, {"type": "ai_app_line", "text": ai_view.shown(text, 600), "level": level, "op": op})

    def _run(self, run: _Run) -> None:
        pane = run.pane
        stop_reason = "app_action_done"
        exit_code = 0
        try:
            started = {"type": "ai_app_started", "ask": ai_view.shown_own(run.ask), "profile": ai_view.shown(run.profile_name),
                       "destination": ai_view.shown(run.destination), "task_id": run.task_id}
            if run.pasted_lines > 0:
                started["pasted_lines"] = run.pasted_lines  # 貼り付けた一覧の本文は、画面へ送らない（画面は、自分が送った入力欄の文を吹き出しに出す。REQ-105）
            self._send(run, started)
            stop_reason = self._execute(run)
        except BaseException as exc:  # noqa: BLE001 - 想定外の誤り。成功として扱わず、理由（型の名前だけ）を知らせる
            stop_reason, exit_code = "app_action_error", 1
            self._line(run, f"アプリの操作が想定外のエラーで止まりました（{type(exc).__name__}）。作業記録（作業 ID：{run.task_id}）を確認してください", "error")
        finally:
            # どの片付けが失敗しても、running を下ろして終わりの知らせを出す（画面が「実行中」のまま残らないように）。知らせは鍵の中で出す（次の依頼の始まりより先に届く）
            for step in (lambda: run.journal.finish(stop_reason, exit_code=exit_code), lambda: pane.asker.cancel("finished")):
                try:
                    step()
                except Exception:  # noqa: BLE001
                    pass
            with pane._lock:  # noqa: SLF001
                pane.running = False
                self._send(run, {"type": "ai_app_finished", "stopped": bool(run.stopped_reason), "task_id": run.task_id})
            pane.done()

    def _execute(self, run: _Run) -> str:
        if run.mode == "undo":  # ［元に戻す］のボタン（LLM を使わない）
            run.journal.decided("actions", (AppAction(op=app_ops.UNDO_REGISTRATION),))
            return self._finish_register(run, self._undo(run))
        if run.mode == "notice":  # REQ-99：何も送らず、理由を出して終わる
            run.journal.decided("cannot", (), detail=run.notice)
            self._line(run, run.notice, "warning")
            return "app_action_refused"
        if run.mode == "register":  # 貼り付けた一覧・今のひな形：見分けの部品を呼ばず、すぐ一括登録の流れへ
            run.journal.decided("actions", (AppAction(op=app_ops.REGISTER_DEVICES),))
            return self._finish_register(run, self._register(run))
        decision = run.decision
        if decision.status == flow.STATUS_ASK:
            decision = self._ask_and_decide(run, decision)
        if decision.status == flow.STATUS_CANNOT:
            run.journal.decided("cannot", (), detail=decision.text)
            self._line(run, decision.text or "この依頼は、アプリの操作として頼めません", "warning")
            return "app_action_cannot"
        if decision.status == flow.STATUS_INVESTIGATE:  # 接続していないタブだけ（接続中のタブは、前に調査へ戻している）
            run.journal.decided("investigate", ())
            self._line(run, TEXT_NOT_CONNECTED_INVESTIGATE, "warning")
            return "app_action_investigate_not_connected"
        if decision.status != flow.STATUS_ACTIONS:
            self._line(run, decision.text or "アプリの操作を決められませんでした", "error")
            return "app_action_failed"
        output = decision.output
        local = flow.local_candidates(run.ask, run.devices, run.allowed) if any(
            a.op == app_ops.CONNECT or a.op in flow.DEVICE_LIST_OPS for a in output.actions) else ()
        resolved = flow.resolve(output.actions, run.lists, current_gen=run.gen if run.connected else None, tabs_now=self._tab_now, local=local)
        run.journal.decided("actions", output.actions)
        if isinstance(resolved, flow.Refused):
            self._line(run, resolved.text, "warning")
            return "app_action_refused"
        for item in resolved:
            if run.pane.stop_requested.is_set():
                run.stopped_reason = "stop"
                self._line(run, TEXT_STOPPED, "warning")
                return "app_action_interrupted"
            if not self._act(run, item):
                break
        if output.investigate_text and not run.stopped_reason:
            self._investigate_hint(run, output.investigate_text)
        return "app_action_done"

    def _ask_and_decide(self, run: _Run, decision: flow.Decision) -> flow.Decision:
        """部品が聞いたこと（選択肢つきの問い）を人に出し、答えを付けて、もう1回だけ呼ぶ（もう聞かせない）。"""
        asked = tuple(AskedQuestion(item.text, tuple(item.choices), item.recommended) for item in decision.output.questions)
        run.journal.decided("ask", (), detail=" / ".join(item.text for item in decision.output.questions))
        answers = run.pane.asker.ask_ai_questions(AiQuestionSet(ASK_BEFORE, 1, asked), app=True)
        if answers is None:
            run.stopped_reason = "stop"
            return flow.Decision(flow.STATUS_CANNOT, text=TEXT_STOPPED)
        pairs: list[tuple[str, str, bool]] = []
        for question, answer in zip(asked, answers, strict=True):
            if answer.other is not None:
                pairs.append((question.text, answer.other, True))
            elif answer.choice is not None and 1 <= answer.choice <= len(question.choices):
                pairs.append((question.text, question.choices[answer.choice - 1], False))
        run.answers = tuple(answer for _, answer, _ in pairs)  # 問いの文（AI が書いた）は数えない。利用者の答えだけ
        second = flow.decide(request=run.ask, connected=run.connected, lists=run.lists, gateway=run.gateway, profile_id=run.profile_id, permission=run.permission,
                             task=run.journal.task, places=self._hooks.places, journal=run.journal, answers=pairs, can_ask=False, known_secrets=run.secrets)
        if second.status == flow.STATUS_INVESTIGATE and run.connected:
            return flow.Decision(flow.STATUS_CANNOT, text="アプリの操作としては頼めません。調査は、あらためて依頼してください")
        return second

    def _tab_now(self, gen: int) -> flow.TabInfo | None:
        return next((tab for tab in self._host.tabs() if tab.gen == gen), None)

    # ---------------------------------------------------------------- 1つの操作

    def _audit(self, run: _Run, action: AppAction, *, phase: str, outcome: str, devices: Sequence[str] = ()) -> bool:
        """監査ログに書く（書けなければ偽。その操作は行わない）。依頼の文には今の伏せ字をかける。"""
        return self._audit_raw(run, action.op, phase=phase, outcome=outcome, target=app_ops.target_text(action) or None, devices=devices)

    def _audit_raw(self, run: _Run, op: str, *, phase: str, outcome: str, target: str | None, devices: Sequence[str] = (),
                   excluded_columns: Sequence[str] = (), image: Mapping[str, Any] | None = None) -> bool:
        """監査ログに書く（書けなければ偽）。一括登録（REQ-97）は、送る前の確認の結果・登録の前・戻しの前も、ここで書く（依頼の文は貼り付けのとき依頼の行だけ）。
        REQ-102：外した列の名前と画像1枚の名前・バイト数・幅・高さ・SHA-256 は、あるときだけ足す（どれも資格情報ストアの値も含めて今の伏せ字をかけた後。値・画像の中身は書かない）。"""
        extra: dict[str, Any] = {}
        if excluded_columns:
            extra["excluded_columns"] = [mask_text(item, run.secrets).text for item in excluded_columns]
        if image is not None:
            extra["image"] = [{"name": mask_text(str(image.get("name", "")), run.secrets).text or "(名前なし)", "bytes": int(image.get("bytes", 0)),
                               "width": int(image.get("width", 0)), "height": int(image.get("height", 0)), "sha256": str(image.get("sha256", ""))}]
        try:
            run.audit.record("ai_app_action", task_id=run.task_id, phase=phase, request=mask_text(run.ask, run.secrets).text or "(空)", op=op,
                             category=app_ops.category_of(op), target=target, devices=list(devices), outcome=outcome, **extra)
        except (AuditError, OSError):
            self._line(run, TEXT_AUDIT_FAILED, "error", op)
            run.journal.result(op, False, TEXT_AUDIT_FAILED)
            return False
        return True

    def _act(self, run: _Run, item: flow.Resolved) -> bool:
        """操作1つを行う。続けてよければ真。"""
        action = item.action
        problem = flow.recheck_tab(item, self._tab_now)
        if problem is not None:
            self._line(run, problem, "warning", action.op)
            run.journal.result(action.op, False, problem)
            return True
        if app_edit.is_edit_op(action.op):  # REQ-98（区分 C）：確かめの表で人が［実行］を押してから、その中で「行う前」の記録を書く（押すまで何も書かない）
            return self._finish_register(run, app_edit.run_edit(self._register_context(run), item)) != app_register.STOP_INTERRUPTED
        if app_settings.is_settings_op(action.op):  # REQ-99（区分 C）：確かめの表で人が［実行］を押してから、その中で「行う前」の記録を書く（押すまで何も書かない）
            return self._finish_register(run, app_settings.run_settings(self._register_context(run), item)) != app_register.STOP_INTERRUPTED
        if not self._audit(run, action, phase="before", outcome="planned"):
            return False
        if action.op == app_ops.OPEN_SCREEN:  # REQ-99（区分 D）：画面を開くだけ。値は何も変えない
            return self._open_screen(run, item)
        if action.op == app_ops.USAGE_QUESTION:  # REQ-99（区分 A）：使い方の説明（guide）をもとに答える
            return self._usage(run)
        label = item.tab_device or ("今のタブ" if item.gen is not None else "")
        if action.op == app_ops.SWITCH_TAB:
            self._notify({"type": "ai_app_do", "id": "", "op": action.op, "gen": item.gen, "origin": run.gen})
            return self._done(run, action.op, app_ops.line_of(action.op, device=label))
        if action.op == app_ops.FILTER_DEVICES:
            self._notify({"type": "ai_app_do", "id": "", "op": action.op, "query": action.query or "", "origin": run.gen})
            return self._done(run, action.op, app_ops.line_of(action.op, query=action.query or ""))
        if action.op in (app_ops.LOG_PAUSE, app_ops.LOG_RESUME, app_ops.LOG_SHOW, app_ops.LOG_OPEN_FOLDER):
            return self._log_simple(run, item, label)
        if action.op == app_ops.LOG_SWITCH:
            return self._log_switch(run, item, label)
        if action.op in (app_ops.RECONNECT, app_ops.OPEN_AGAIN):
            return self._reopen(run, item, label)
        if action.op == app_ops.CONNECT:
            return self._connect(run, item)
        if action.op == app_ops.REGISTER_DEVICES:  # REQ-97（区分 C）：登録の案を人が表で確かめてから登録する
            return self._finish_register(run, self._register(run)) != app_register.STOP_INTERRUPTED
        if action.op == app_ops.UNDO_REGISTRATION:  # REQ-97・98（区分 C）：戻す物を人が確かめてから戻す
            return self._finish_register(run, self._undo(run)) != app_register.STOP_INTERRUPTED
        self._line(run, "頼める操作ではありません", "warning", action.op)  # 表にあって、ここに道が無い操作（後の依頼が足すとき、ここも足す）
        return True

    # ---- 画面を開く（区分 D。REQ-99）

    def _open_screen(self, run: _Run, item: flow.Resolved) -> bool:
        """決まった画面を開き、押す所を会話に出す（文はコードの表 ``app_ops.SCREENS`` のもの。AI が作った文は使わない）。値は何も変えない。
        フォルダの設定は、依頼のフォルダが1つに決まれば、そのフォルダの設定の窓を開く（決まらなければ何も開かず、案内と候補だけを出す）。"""
        action = item.action
        spec = app_ops.SCREENS[str(action.screen)]
        event: dict[str, Any] = {"type": "ai_app_do", "id": "", "op": action.op, "target": spec.target, "origin": run.gen}
        extra = ""
        if spec.target == app_ops.TARGET_FOLDER:
            path, candidates = self._screen_folder(item)
            if path is not None:
                event["folder"] = folder_text(path)
                extra = f"フォルダ「{folder_text(path)}」の設定を開きました。"
            else:
                event["target"] = app_ops.TARGET_NONE  # 決まらない：何も開かない
                extra = "どのフォルダか決められなかったため、何も開いていません。" + ("候補：" + "、".join(candidates) + "。" if candidates else "")
        self._notify(event)
        return self._done(run, action.op, extra + spec.where)

    def _screen_folder(self, item: flow.Resolved) -> tuple[tuple[str, ...] | None, list[str]]:
        """フォルダの設定で開くフォルダ：番号で選ばれていればそのパス、名前なら手元で照らして1つに決まるときだけ。決まらなければ（None, 候補の名前）。
        許可の有無は問わない（手元の照合。画面にだけ出す）。"""
        if item.folder is not None:
            return item.folder, []
        if not item.folder_name:
            return None, []
        devices = self._host.device_list()
        paths = list(devices.folder_paths()) if devices is not None else []
        matches = flow.folder_matches(item.folder_name, paths)
        if len(matches) == 1:
            return matches[0], []
        return None, [folder_text(path) for path in matches[:5]]

    # ---- 使い方の質問（区分 A。REQ-99。答えの作り方は ``gui/app_usage.py``）

    def _usage(self, run: _Run) -> bool:
        from commandpilot.gui import app_usage

        if run.gateway is None or run.permission is None:
            return self._done(run, app_ops.USAGE_QUESTION, "使い方の質問に答えられません（LLM の送り先が決まっていません）", "error")
        reason = app_usage.run_usage_question(
            question=run.ask, gateway=run.gateway, profile_id=run.profile_id, permission=run.permission, task=run.journal.task, places=self._hooks.places,
            journal=run.journal, send=lambda event: self._send(run, event), line=lambda text, level: self._line(run, text, level, app_ops.USAGE_QUESTION),
            guide_dirs=None, known_secrets=run.secrets)
        run.journal.result(app_ops.USAGE_QUESTION, reason != app_usage.STOP_FAILED, reason)
        return True

    # ---- 機器の一括登録・戻し（REQ-97。流れの中身は ``gui/app_register.py``）

    def _register(self, run: _Run) -> str:
        source = run.source
        if source is None:
            # 1〜2行の頼み（「機器一覧に 192.0.2.21 sw01 を登録して」）は、貼り付けた一覧と見なされず見分けの部品へ行く。そこで一括登録と決まったら、
            # 頼みの文の中の一覧らしい部分（依頼の行を除いた残り）を一覧として使う。送る前の確認で全部見せてから送ることは、貼り付けた一覧と同じ（ADR-0046 決定4 の変更）
            body = reg.request_lines_of(run.ask)[1]
            source = reg.load_pasted(body) if body.strip() else reg.Refusal(reg.TEXT_NO_DEVICE_IN_REQUEST)  # 頼みの文に機器の行が無い：一覧を添えてではなく、アドレスの打ち間違いを先に疑ってもらう
        return app_register.run_register(self._register_context(run), source)

    def _undo(self, run: _Run) -> str:
        """直前の変更を戻す：覚えている物が機器一覧の変更（REQ-98）なら ``app_edit``、登録（REQ-97）なら ``app_register`` の流れへ。"""
        context = self._register_context(run)
        change = self._registrations.get()
        if isinstance(change, de.ListChange):
            return app_edit.run_undo(context, change)
        return app_register.run_undo(context)

    def _finish_register(self, run: _Run, reason: str) -> str:
        if reason == app_register.STOP_INTERRUPTED:
            run.stopped_reason = "stop"
        return reason

    def _register_context(self, run: _Run) -> app_register.RegisterContext:
        def audit(op: str, phase: str, outcome: str, target: str | None, devices: Sequence[str], excluded_columns: Sequence[str] = (),
                  image: Mapping[str, Any] | None = None) -> bool:
            return self._audit_raw(run, op, phase=phase, outcome=outcome, target=target, devices=devices, excluded_columns=excluded_columns, image=image)

        return app_register.RegisterContext(
            pane=run.pane, gen=run.gen, request=run.ask, journal=run.journal, host=self._host, store=self._registrations,
            line=lambda text, level: self._line(run, text, level), send=lambda event: self._send(run, event), audit=audit,
            stopped=lambda: run.pane.stop_requested.is_set(), llm_note=self._llm_note, gateway=run.gateway, profile_id=run.profile_id, permission=run.permission,
            profile_name=run.profile_name, places=self._hooks.places, allowed=run.allowed, devices=run.devices, known_secrets=run.secrets,
            folder_allowed=run.folder_allowed, values_text="\n".join((run.ask, *run.answers)))

    def _llm_note(self, names: Sequence[str]) -> str:
        """登録した機器の LLM の許可についての1行（今効いている値を見て、許可が無いとき／引き継ぐとき）。読めなければ空。"""
        locations = self._locations
        if locations is None:
            return ""
        try:
            effective = guard.load_effective(ProtectedPaths(locations.config_file, devices_path(locations), audit_log_path(locations)))
        except (DevicesFileError, ConfigError):
            return ""
        permitted = False
        for name in names:
            found = effective.devices.find_device(name)
            if found is not None:
                safety = effective.device(found)
                permitted = permitted or bool(safety.llm_all or safety.llm_profiles)
        return app_register.llm_note_text(permitted)

    def undo_request(self, *, pane: AiPane, gen: int) -> dict[str, Any]:
        """［元に戻す］のボタン（``ai_app_undo``）：戻す物を見せるカードを出し、人が［元に戻す］を押してから戻す。LLM は使わない。
        戻せる登録が無ければ、何もせずに理由を返す。動いている依頼があるタブでは始めない。"""
        if self._locations is None or self._audit_file is None:
            return failure(CODE_NO_SETTINGS, "設定フォルダ・監査ログの保存先が決まっていないため、戻せません")
        if not self.can_undo:
            return failure("no_registration", app_register.TEXT_UNDO_NOTHING)
        refused = pane.reserve()  # 同じタブへ2つ目の依頼を通さない印（始める・アプリの操作と同じ、欄の鍵1つの中で確かめて立てる）
        if refused == CODE_RUNNING:
            return failure(CODE_RUNNING, "このタブでは、すでに AI の作業が実行中です。終了するか中止してから、もう一度押してください")
        if refused:
            return failure(CODE_BAD_PANE, "このタブは閉じられています")
        try:
            try:
                task = TaskRecord(self._locations.data_dir, self._hooks.new_task_id(), clock=self._hooks.clock)
            except TaskRecordError as exc:
                return failure("task_record_error", f"作業記録を作れません（{ai_view.shown(str(exc), 200)}）")
            run = _Run(
                pane=pane, gen=gen, ask=TEXT_UNDO_REQUEST, connected=False, journal=flow.Journal(task), audit=AuditLog(self._audit_file, entrance=ENTRANCE), gateway=None,
                profile_id="", permission=None, profile_name="", destination="", devices=[], allowed=lambda device: False, lists=flow.PromptLists(),
                decision=flow.Decision(flow.STATUS_FAILED), task_id=task.task_id, mode="undo")
            run.journal.request(TEXT_UNDO_REQUEST, connected=False, device="")
            with pane._lock:  # noqa: SLF001
                self._start_marks(pane, run.task_id)
            if self._hooks.start_thread:
                thread = threading.Thread(target=self._run, args=(run,), name=f"ai-undo-{gen}", daemon=True)
                pane.thread = thread
                thread.start()
            else:
                self._run(run)
            return {"ok": True, "app": True, "task_id": run.task_id}
        finally:
            pane.release()

    def _done(self, run: _Run, op: str, text: str, level: str = "info") -> bool:
        self._line(run, text, level, op)
        run.journal.result(op, level != "error", text)
        return True

    # ---- ログ

    def _log_simple(self, run: _Run, item: flow.Resolved, label: str) -> bool:
        op, gen = item.action.op, int(item.gen or 0)
        call = {app_ops.LOG_PAUSE: self._host.log_pause, app_ops.LOG_RESUME: self._host.log_resume, app_ops.LOG_SHOW: self._host.open_log_file,
                app_ops.LOG_OPEN_FOLDER: self._host.open_log_folder}[op]
        result = call(gen)
        if result.get("ok"):
            return self._done(run, op, app_ops.line_of(op, device=label))
        return self._done(run, op, f"{label}：{result.get('message') or '行えませんでした'}", "error")

    def _log_switch(self, run: _Run, item: flow.Resolved, label: str) -> bool:
        """止める → 新しい名前・保存先で再開。失敗したら、止めたのがこの操作なら元のファイルで再開する。再開もできなければ、止まっていることをはっきり出す。"""
        action, gen = item.action, int(item.gen or 0)
        host = self._host
        # 保存先は、利用者が依頼の文（か AI の問いへの答え）に書いた道だけを使う（ログの既定の変更 set_log_defaults と同じ確かめ。区分 A なので、人の［実行］を通らないため）。
        # 外れたら、ログを止める前に断る（何も変えない）
        if action.directory is not None and action.directory.strip():
            wanted = action.directory.strip()
            if not settings_flow.directory_in_request("\n".join((run.ask, *run.answers)), wanted):
                text = settings_flow.TEXT_DIRECTORY_NOT_IN_REQUEST.format(value=ai_view.shown(wanted, 100))
                return self._done(run, action.op, f"{label}：{text}", "warning")
        paused_here = False
        defaults = host.log_switch_defaults(gen)
        if defaults.get("code") == "log_not_paused":  # 記録中：先に止める（人が止めていたなら、止めたまま切り替える）
            stopped = host.log_pause(gen)
            if not stopped.get("ok"):
                return self._done(run, action.op, f"{label}：{stopped.get('message') or 'ログを止められませんでした'}", "error")
            paused_here = True
            defaults = host.log_switch_defaults(gen)
        if not defaults.get("ok"):
            self._resume_after_failure(run, action.op, gen, label, paused_here)
            return self._done(run, action.op, f"{label}：{defaults.get('message') or 'ログを切り替えられませんでした'}", "error")
        name = action.name if action.name is not None and action.name.strip() else str(defaults.get("name") or "")
        directory = action.directory if action.directory is not None and action.directory.strip() else str(defaults.get("directory") or "")
        result = host.log_switch(gen, name, directory)
        if result.get("ok"):
            raw = str((result.get("log") or {}).get("raw_log") or "")
            return self._done(run, action.op, app_ops.line_of(action.op, device=label, file=Path(raw).name or name))
        self._resume_after_failure(run, action.op, gen, label, paused_here)
        return self._done(run, action.op, f"{label}：{result.get('message') or 'ログを切り替えられませんでした'}", "error")

    def _resume_after_failure(self, run: _Run, op: str, gen: int, label: str, paused_here: bool) -> None:
        if not paused_here:
            return
        resumed = self._host.log_resume(gen)
        if resumed.get("ok"):
            self._line(run, f"{label}：元のファイルで記録を再開しました", "info", op)
        else:
            self._line(run, f"{label}：{TEXT_LOG_STOPPED}", "error", op)

    # ---- 再接続・もう1つ開く

    def _reopen(self, run: _Run, item: flow.Resolved, label: str) -> bool:
        action, gen = item.action, int(item.gen or 0)
        reason = self._host.blocked(gen, run.gen)
        if reason:
            return self._done(run, action.op, f"{label}：{reason}", "warning")
        connect = self._new_connect(label)
        self._notify({"type": "ai_app_do", "id": connect.request_id, "op": action.op, "gen": gen, "origin": run.gen})
        own = gen == run.gen
        if own and action.op == app_ops.RECONNECT:  # この欄のタブ自身を切ってつなぎ直す：この依頼の欄も切れるので、結果を待たず、ここで終える
            self._drop(connect)
            self._done(run, action.op, f"{label} に再接続を始めました")
            self._line(run, TEXT_AFTER_RECONNECT, "info", action.op)
            return False
        return self._wait_connect(run, connect, action.op, label, app_ops.line_of(action.op, device=label))

    # ---- 接続

    def _connect(self, run: _Run, item: flow.Resolved) -> bool:
        action = item.action
        devices_now = self._host.devices()
        if devices_now is None:
            return self._done(run, action.op, "機器一覧を読めないため、つなぎません", "error")
        plan = flow.connect_plan(item.candidates, action.count or app_ops.COUNT_ONE, request=run.ask, devices_now=devices_now,
                                 local=item.local)
        if plan.kind == flow.PLAN_NONE:
            text = TEXT_NO_CANDIDATE + (("。" + TEXT_NEAREST.format(names="、".join(plan.nearest))) if plan.nearest else "")
            return self._done(run, action.op, text, "warning")
        chosen_keys = plan.candidates
        if plan.kind == flow.PLAN_PICK:
            picked = self._pick(run, item, plan, devices_now)
            if picked is None:
                run.stopped_reason = "stop"
                self._line(run, TEXT_STOPPED, "warning", action.op)
                return False
            if not picked:
                self._audit(run, action, phase="picked", outcome="cancelled")
                return self._done(run, action.op, TEXT_PICK_CANCELLED, "info")
            chosen_keys = tuple(plan.candidates[index] for index in picked)
            if not self._audit(run, action, phase="picked", outcome="picked", devices=[key.name for key in chosen_keys]):
                return False
            run.journal.chosen([key.name for key in chosen_keys])
        for key in chosen_keys:
            if run.pane.stop_requested.is_set():
                run.stopped_reason = "stop"
                self._line(run, TEXT_STOPPED, "warning", action.op)
                return False
            device = flow.recheck_device(key, self._host.devices() or ())
            if device is None:  # 選んだあとに、機器が消えた・名前かフォルダが変わった
                self._done(run, action.op, TEXT_DEVICE_GONE.format(device=key.name), "warning")
                continue
            connect = self._new_connect(device.name)
            self._notify({"type": "ai_app_do", "id": connect.request_id, "op": action.op, "name": device.name, "origin": run.gen})
            self._wait_connect(run, connect, action.op, device.name, app_ops.line_of(action.op, device=device.name))
        return True

    def _pick(self, run: _Run, item: flow.Resolved, plan: flow.ConnectPlan, devices_now: Sequence[Device]) -> tuple[int, ...] | None:
        """チェックの一覧を出し、人が［N 台に接続］を押すのを待つ。押すまで、接続の処理は1回も呼ばれない。選んだ番号（0から）・空（やめた）・None（中止）。"""
        rows = []
        for key in plan.candidates:
            device = flow.recheck_device(key, devices_now)
            rows.append({"name": ai_view.shown(key.name), "folder": ai_view.shown(folder_text(key.folder)),
                         "host": ai_view.shown(flow_host(device) if device is not None else "")})
        return run.pane.asker.ask_connect_pick(rows, plan.preselected, many=item.action.count == app_ops.COUNT_MANY)

    def _new_connect(self, device: str) -> _Connect:
        connect = _Connect(secrets.token_urlsafe(9), device)
        with self._lock:
            self._connects[connect.request_id] = connect
        return connect

    def _drop(self, connect: _Connect) -> None:
        with self._lock:
            connect.done = True
            self._connects.pop(connect.request_id, None)

    def _wait_connect(self, run: _Run, connect: _Connect, op: str, device: str, ok_text: str) -> bool:
        deadline = time.monotonic() + CONNECT_WAIT_SECONDS
        try:
            while not connect.event.wait(POLL_SECONDS):
                if time.monotonic() >= deadline or run.pane.stop_requested.is_set():  # 上限・中止・タブを閉じる／アプリを閉じる（待ち続けない）
                    break
        finally:
            self._drop(connect)
        result = connect.result
        if result is None:
            if run.pane.stop_requested.is_set():
                run.stopped_reason = "stop"
                self._line(run, TEXT_STOPPED, "warning", op)
                return False
            return self._done(run, op, TEXT_CONNECT_TIMEOUT.format(device=device), "warning")
        if result[0] == "opened":
            run.new_gens.append(int(result[1]))
            return self._done(run, op, ok_text)
        if result[0] == "hostkey":
            return self._done(run, op, TEXT_HOSTKEY_WAIT.format(device=device), "warning")
        return self._done(run, op, TEXT_CONNECT_FAILED.format(device=device, reason=result[1] if len(result) > 1 else ""), "error")

    # ---- 接続の結果（ブリッジの接続の処理が答える。REQ-67 の ai_request と同じ作り）

    def claim(self, request_id: object, device_name: object = None) -> str | None:
        """接続の呼び出しに付いてきた頼みの印が、待っている頼みに当たるときだけ、その印を返す。印は推測できない乱数で、画面は Python が送った知らせからだけ受け取る。
        機器の名前は、渡されていて、頼みの機器と違うときだけ当たらない（名前を変えた機器の再接続など、名前が取れないときは印だけで見る）。"""
        if not isinstance(request_id, str):
            return None
        if isinstance(device_name, str) and device_name.strip():
            with self._lock:
                item = self._connects.get(request_id)
                if item is not None and item.device != device_name.strip():
                    return None
        with self._lock:
            item = self._connects.get(request_id)
            return item.request_id if item is not None and not item.done and item.result is None else None

    def connect_result(self, request_id: str, result: dict[str, Any]) -> None:
        """接続の呼び出しの結果を、待っている頼みへ答える（開けた・知らないホストキーの確認待ち・失敗）。"""
        with self._lock:
            item = self._connects.get(request_id)
            if item is None or item.done or item.result is not None:
                return
            if result.get("ok"):
                item.result = ("opened", str(result.get("generation") or 0))
            elif result.get("code") == "host_key_unknown":
                item.result = ("hostkey",)
            else:
                item.result = ("failed", ai_view.shown(str(result.get("message") or "接続できませんでした"), 300))
        item.event.set()

    def connect_failed(self, request_id: str, reason: str) -> None:
        self.connect_result(request_id, {"ok": False, "message": reason})

    # ---- 両方が入った依頼

    def _investigate_hint(self, run: _Run, text: str) -> None:
        """「つないで、ログの残り容量を調べて」：つなぐ所まで行い、調査の文をつないだタブの入力欄に入れて止まる（人が送信する。1台のときだけ）。複数台では、案内だけ。"""
        shown = ai_view.shown(text, 600)
        if len(run.new_gens) == 1:
            self._notify({"type": "ai_app_draft", "gen": run.new_gens[0], "text": shown})
            self._line(run, TEXT_INVESTIGATE_HINT_ONE, "info")
        elif len(run.new_gens) > 1:
            self._line(run, TEXT_INVESTIGATE_HINT_MANY.format(text=shown), "info")
        elif run.new_gens == [] and any(a.op == app_ops.CONNECT for a in run.decision.output.actions):
            self._line(run, "どの機器にも接続していないため、調査の文は入力欄に入れません。接続してから、あらためて頼んでください", "warning")


def flow_host(device: Device) -> str:
    from commandpilot.flows.hop_devices import host_text

    return host_text(device)


__all__ = ["AppActionRunner", "AppHost", "TEXT_NOT_CONNECTED_INVESTIGATE", "failure"]
