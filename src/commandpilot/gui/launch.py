"""窓を開く（`python -m commandpilot.gui`）。pywebview は `run` の中でだけ import する（このモジュールは pywebview なしでも読める）。

- 表示部品は pywebview の既定（Windows は WebView2、Mac は WKWebView）。**内部の HTTP サーバーは立てない**。ページは `file://` で渡す
- 窓の題は今のタブの題（`Api.set_window_title` が `window.set_title` を呼ぶ）。機器一覧の場所と貼り付けの待ち時間は設定から `Api` へ渡す（REQ-20）
- 画面と Python は `bridge.Api`（js_api）と `ScreenNotifier`（`window.commandpilot.receive` を呼ぶ1本のスレッド）だけでつなぐ
- 置き場所は今の決め方（settings/paths.py）：ホスト鍵の記録 = データのフォルダの known_hosts.json、端末ログ = 設定の値（空ならデータの
  フォルダの `logs/`）、WebView2 の作業のデータ = 設定のフォルダの `webview/`（`%LOCALAPPDATA%` に作業のデータを増やさない。ADR-0005 決定2）
- `webview/` が書けなければ、場所と理由を出して止める（終了コード 1。窓は開かない）
- 設定ファイルが壊れているときは窓は開くが、接続はできない（既定の値で勝手には動かない）。帯に場所と理由を出す
- `COMMANDPILOT_GUI_DEBUG=1` のときだけ、開発者の道具を開ける（CSP の違反を目で見るため）。凍結した版（配った物）では読まない（`COMMANDPILOT_DATA` と同じ扱い）
- 窓のアイコン（REQ-31・REQ-76）：`gui/icons/` の絵を `webview.start(icon=…)` へ渡す（既定はピクセル風：Windows は CommandPilot_Business.ico、Mac とほかは
  CommandPilot_Business_1024.png。設定の `[gui] character` がオンのときだけ Character 版。保存での切り替えは app_icon.py）。
  pywebview 6 は Mac では Dock のアイコン、Windows では窓とタスクバーのアイコンに使う（Mac のタイトルの行には OS の作りで出ない）
- 画面のログの切り替えで置き場所を選ぶ小さな窓（フォルダを選ぶ窓。pywebview）は、ここで関数として `Api` へ渡す（pywebview はこの関数の中でだけ読む）
- 起動の準備（`prepare`）で、保護された設定の手での書き換えを見つけて監査ログに記録する（REQ-25。safety/protected/detect.py）。
  設定ファイルが壊れているときは検出しない。監査ログに書けなくても窓は開き、画面に知らせる（`detection_error`）。
  下げた値は、画面で確かめるまで効かない（効く値は接続のたびに safety/protected/guard.py が決める）
- 使用中の印（REQ-61）：窓が開いている間、データのフォルダの `in-use/<プロセスの番号>.json` に、いま書いている端末ログと AI の作業記録の名前を置く
  （`Api._start_in_use`。書き直しと消すのは bridge.py。中身は tasks/in_use.py の説明）
- 設定の覚え方（REQ-33）：`prepare` が config.toml の `[storage]` を読み、モードに合わせて始める（safety/storage/session.py）。
  ①は今のとおり。②③は手元の設定（機器一覧・資格情報・登録コマンド・ホスト鍵の記録）を読まず、書かない（メモリの置き場所）。前の起動が落ちていたときに備え、
  窓を開く前に画面の部品の置き場所（設定のフォルダの `webview/`）も空にし、窓が閉じたあとにも消す（Windows で部品がまだつかんでいるときに備え、少しの間だけやり直す。
  消せなければ、標準エラーに場所を出す）。config.toml が読めないときは、モードが分からないので③と同じ扱いで窓を開く（理由は帯に出す）。
  ②は窓の「閉じる前」の知らせで1回目の閉じる操作を止め、最新の中身を書き出したことを知らせてから閉じる
"""

from __future__ import annotations

import os
import shutil
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any, Final

from commandpilot.gui import app_icon, blocked_files
from commandpilot.gui.bridge import Api, ensure_serial_folder
from commandpilot.gui.notifier import ScreenNotifier
from commandpilot.safety.audit import AuditLog
from commandpilot.safety.protected import detect, guard
from commandpilot.safety.storage.session import StorageSession
from commandpilot.safety.transfer.common import TransferPaths
from commandpilot.settings.config import (
    STORAGE_MEMORY,
    STORAGE_PERSISTENT,
    Comfort,
    Config,
    ConfigError,
    Gui,
    load_config,
)
from commandpilot.settings.secret_index import SecretIndex
from commandpilot.settings.storage.memory_secrets import SwitchableSecretStore
from commandpilot.settings.credentials.book import credentials_path
from commandpilot.settings.devices.store import DevicesFileError, devices_path
from commandpilot.settings.llm_profiles import profiles_path
from commandpilot.settings.registered.store import commands_path
from commandpilot.settings.paths import (
    LocationError,
    Locations,
    audit_log_path,
    ensure_writable,
    known_hosts_path,
    resolve_locations,
    terminal_log_directory,
)
from commandpilot.terminal.open_terminal import LogSettings

TITLE: Final = "CommandPilot"
SIZE: Final = (1180, 780)
MIN_SIZE: Final = (720, 480)
PAGE: Final = "static/index.html"
WEBVIEW_DIR_NAME: Final = "webview"
DEBUG_ENV: Final = "COMMANDPILOT_GUI_DEBUG"
EXIT_WAIT_SECONDS: Final = 2.0
SHUTDOWN_WAIT_SECONDS: Final = 15.0  # 窓が閉じた後、アプリの後始末（AI の作業の終わり・端末ログの最後）が終わるのを待つ上限（bridge の上限の合計より長く）
WEBVIEW_REMOVE_TRIES: Final = 10
WEBVIEW_REMOVE_WAIT: Final = 0.2


@dataclass(frozen=True)
class Startup:
    """起動の前に決めた値。"""

    locations: Locations
    webview_dir: Path
    known_hosts: Path
    log_settings: LogSettings
    config_error: str = ""
    devices_file: Path | None = None  # 機器一覧（devices.json）の場所（読むだけ）
    paste_line_delay_ms: int = 10  # 貼り付けの待ち時間（[comfort]。REQ-20。既定は Tera Term と同じ 10 ミリ秒）
    paste_char_delay_ms: int = 0
    credentials_file: Path | None = None  # 資格情報の一覧（credentials.toml）の場所（REQ-23。秘密は keyring にだけ置く）
    audit_file: Path | None = None  # 監査ログ（audit/audit.jsonl）の場所（REQ-24。ホスト鍵を受け入れたときに書く）
    config_file: Path | None = None  # config.toml の場所（REQ-25。保護された設定を、画面からだけ書き換える）
    profiles_file: Path | None = None  # llm-profiles.json の場所（フォルダの設定で、使ってよいプロファイルを選ぶ一覧に使う。読むだけ）
    manual_edits: tuple[detect.ManualEdit, ...] = ()  # 起動時に見つけた手での書き換え（記録した分も、すでに記録してあった分も）
    detection_error: str = ""  # 手での書き換えを監査ログに書けなかったときの文
    commands_file: Path | None = None  # 全体の登録コマンドの一覧（commands.toml）の場所（REQ-26。フォルダごとの一覧は devices.json の中）
    comfort: Comfort = field(default_factory=Comfort)  # 起動のときに読んだ使い勝手の欄（表示とキーは REQ-27。壊れているときは既定の値）
    storage_mode: str = STORAGE_PERSISTENT  # 設定の覚え方（REQ-33。config.toml が読めないときは memory）
    storage_session: StorageSession | None = None  # この起動の覚え方（モードに合わせて始めたもの）
    secret_store: SwitchableSecretStore | None = None  # OS の保管庫とメモリの保管庫を入れ替えられる保管庫（資格情報の処理と書き出し・取り込みへ渡す）
    gui: Gui = field(default_factory=Gui)  # 起動のときに読んだ [gui]（REQ-76。キャラクター。壊れているときは既定＝オフ）


def debug_enabled(environ: Mapping[str, str], *, frozen: bool | None = None) -> bool:
    """開発者の道具を開けるか。凍結した版（配った物）では環境変数を見ない（settings/paths.py の COMMANDPILOT_DATA と同じ扱い）。"""
    frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    return not frozen and environ.get(DEBUG_ENV) == "1"


def page_url() -> str:
    """ページの `file://` の URL。"""
    return Path(str(resources.files("commandpilot.gui").joinpath(PAGE))).resolve().as_uri()


def icon_path(platform: str | None = None) -> Path:
    """窓のアイコンの既定のファイル（ピクセル風。REQ-76。パッケージの中の gui/icons）。Windows は .ico、Mac は .icns（余白と角丸入り。REQ-95）、そのほかは png。
    キャラクターがオンのときの切り替えは ``app_icon.RunningIcon``。"""
    return app_icon.icon_file(False, platform)


def remove_webview_dir(webview_dir: Path) -> str:
    """画面の部品の置き場所を消す（②③。REQ-33）。Windows で部品がまだつかんでいるときに備え、少しの間だけやり直す。消せなければ、その場所を返す（消せたら空）。"""
    for attempt in range(WEBVIEW_REMOVE_TRIES):
        shutil.rmtree(webview_dir, ignore_errors=True)
        if not webview_dir.exists():
            return ""
        if attempt + 1 < WEBVIEW_REMOVE_TRIES:
            time.sleep(WEBVIEW_REMOVE_WAIT)
    return str(webview_dir)


def current_storage_mode(startup: Startup) -> str:
    """今の覚え方（動いている間に設定の「保存モード」で切り替えた後の値）。閉じるときの後始末は、起動したときの値ではなくこれで決める。"""
    return startup.storage_session.mode if startup.storage_session is not None else startup.storage_mode


def prepare(locations: Locations | None = None, *, session_options: Mapping[str, Any] | None = None) -> Startup:
    """置き場所を決め、`webview/` が書けることを確かめ、設定ファイルを読む。`webview/` が書けなければ `LocationError`。

    設定ファイルが読めなければ `config_error` に場所と理由を入れ、端末ログの設定は既定にする（接続はできない）。
    覚え方（REQ-33）：config.toml の `[storage]` のモードに合わせて始める。②③は手元の設定を読まず、窓を開く前に `webview/` を空にする。
    ``session_options`` は、覚え方の部品への差し替え（テストが暗号の強さなどを渡す）。
    """
    locations = locations or resolve_locations()
    webview_dir = locations.settings_dir / WEBVIEW_DIR_NAME
    config_error = ""
    try:
        config: Config = load_config(locations.config_file)
    except ConfigError as exc:
        config = Config()
        config_error = str(exc)
    mode = STORAGE_MEMORY if config_error else config.storage.mode  # 読めないときは、モードが分からないので③と同じ扱い
    if mode != STORAGE_PERSISTENT:
        stale = remove_webview_dir(webview_dir)  # 前の起動が落ちていたときに残った、画面の部品の置き場所
        if stale:
            print(f"画面の一時フォルダを削除できませんでした：{stale}", file=sys.stderr)
    ensure_writable(webview_dir)
    comfort = config.comfort
    log_settings = LogSettings(terminal_log_directory(locations, comfort.terminal_log_dir), comfort.terminal_log_timestamp,
                               comfort.terminal_log_omit_pager, tuple(comfort.password_prompts), comfort.terminal_log_name_format,
                               comfort.terminal_log_plain)
    audit_file = audit_log_path(locations)
    audit = AuditLog(audit_file, entrance="gui")
    secret_store = SwitchableSecretStore(index=SecretIndex.in_dir(locations.settings_dir))  # 控え（REQ-69）は設定のフォルダの secret-index.json
    session = StorageSession(TransferPaths.from_locations(locations), audit, secret_store, mode=mode,
                             last_file=config.storage.last_file if not config_error else "", **dict(session_options or {}))
    session.begin()  # ①は何もしない。②③は4つの場所をメモリに置き、②は前回のファイルを見る
    edits: tuple[detect.ManualEdit, ...] = ()
    detection_error = ""
    if mode == STORAGE_PERSISTENT and not config_error:
        # REQ-80（ADR-0041）：「シリアル」フォルダを、無ければ作る（初めての起動・消えていたとき）。設定が読めたときだけ。手での書き換えを調べる前に作る。
        # 書けなければ作らずに進む（AI の欄は「『シリアル』フォルダがありません」と断る。何も壊さない）
        problem = ensure_serial_folder(guard.ProtectedPaths(locations.config_file, devices_path(locations), audit_file), audit)
        if problem:
            print(f"「シリアル」フォルダを作れませんでした：{problem}", file=sys.stderr)
    if mode == STORAGE_PERSISTENT and not config_error:  # 設定ファイルが壊れているときは検出しない。②は読めたときに session が検出する
        try:
            effective = guard.load_effective(guard.ProtectedPaths(locations.config_file, devices_path(locations), audit_file))
        except (ConfigError, DevicesFileError):
            effective = None
        if effective is not None:
            detection = detect.detect_and_record(effective, audit)
            edits, detection_error = detection.edits, detection.write_error
    return Startup(locations, webview_dir, known_hosts_path(locations), log_settings, config_error,
                   devices_path(locations), comfort.paste_line_delay_ms, comfort.paste_char_delay_ms,
                   credentials_path(locations), audit_file, locations.config_file, profiles_path(locations), edits,
                   detection_error, commands_path(locations), comfort, mode, session, secret_store, config.gui)


MENU_TITLE: Final = "設定の入出力"
MENU_EXPORT: Final = "設定をエクスポート…"
MENU_IMPORT: Final = "設定をインポート…"
CONFIG_FILE_TYPES: Final = ("設定ファイル (*.cpconf)", "すべてのファイル (*.*)")
REPORT_FILE_TYPES: Final = ("テキスト (*.txt)", "すべてのファイル (*.*)")
TABLE_FILE_TYPES: Final = ("機器一覧 (*.csv;*.tsv;*.xlsx)", "すべてのファイル (*.*)")  # REQ-78：機器一覧の取り込み
TEMPLATE_FILE_TYPES: Final = ("Excel (*.xlsx)", "CSV (*.csv)")  # REQ-95：取り込み用のひな形の保存先。最初が既定の形
PROFILE_FILE_TYPES: Final = ("JSON (*.json)", "すべてのファイル (*.*)")  # REQ-91：LLM のプロファイルの書き出し・取り込み
PROFILE_FILE_DEFAULT_NAME: Final = "commandpilot-llm-profiles.json"


def window_menu(webview_module: Any, api: Api, platform: str | None = None) -> list[Any]:
    """ウィンドウのメニュー「設定の入出力」（REQ-32）：設定の画面の「保存モード」のタブを開く（書き出し・取り込みは、そこで確かめて行う）。
    Windows では出さない（決定者 2026-12-04）：ダイアログを開いていても押せて、Esc を押しても残る。画面の HTML からは止められない。同じ操作は、設定の「保存モード」のタブにある。
    pywebview にメニューの部品が無いとき（古い版）も、メニューを出さない（空の並びを返す）。"""
    if (platform or sys.platform) == "win32":
        return []
    menu_module = getattr(webview_module, "menu", None)
    if menu_module is None:
        return []
    return [menu_module.Menu(MENU_TITLE, [
        menu_module.MenuAction(MENU_EXPORT, lambda: api._menu_open_settings("export")),
        menu_module.MenuAction(MENU_IMPORT, lambda: api._menu_open_settings("import")),
    ])]


def run(startup: Startup, environ: Mapping[str, str] | None = None, *,
        after_start: Callable[[Any], None] | None = None, update_launch: UpdateLaunch | None = None) -> None:
    """窓を開いて、閉じるまで待つ。`after_start` は窓が開いたあとに別のスレッドで呼ばれる（窓を渡す。`ui` のテストが窓を閉じるために使う）。
    `update_launch` は、更新の入れ替えの後に起動されたときの引数（REQ-90）。画面が読み終わったときに、結果を1回だけ出す。"""
    import webview  # noqa: PLC0415 - pywebview は窓を開くときだけ読む

    environ = os.environ if environ is None else environ
    holder: list = []  # 窓ができた後に、知らせを送る関数が窓を見つけるための入れ物

    def send(script: str) -> None:
        holder[0].evaluate_js(script)

    def set_title(title: str) -> None:
        holder[0].set_title(title)  # pywebview は HTML の題を窓の題に写さないので、Python から渡す（REQ-20）

    def choose_folder(directory: str) -> str | None:
        """フォルダを選ぶ窓を開く（ログの切り替えの置き場所）。選ばずに閉じたら None。"""
        dialog = getattr(getattr(webview, "FileDialog", None), "FOLDER", None) or webview.FOLDER_DIALOG
        chosen = holder[0].create_file_dialog(dialog, directory=directory)
        return str(chosen[0]) if chosen else None

    def choose_file(mode: str, current: str) -> str | None:
        """設定のファイル（.cpconf）を選ぶ・保存先を決める窓を開く（REQ-32）。選ばずに閉じたら None。"""
        file_dialog = getattr(webview, "FileDialog", None)
        dialog = (getattr(file_dialog, "SAVE" if mode == "save" else "OPEN", None) if file_dialog is not None
                  else getattr(webview, "SAVE_DIALOG" if mode == "save" else "OPEN_DIALOG"))
        place = Path(current).expanduser() if current else None
        directory = str(place.parent) if place is not None and place.parent.is_dir() else ""
        chosen = holder[0].create_file_dialog(dialog, directory=directory, save_filename=place.name if place is not None else "",
                                              file_types=CONFIG_FILE_TYPES)
        if not chosen:
            return None
        return str(chosen if isinstance(chosen, str) else chosen[0])

    def choose_cli(current: str) -> str | None:
        """LLM の CLI（Codex・Claude Code）の場所を選ぶ窓を開く（REQ-57）。ファイルの種類は絞らない。選ばずに閉じたら None。"""
        file_dialog = getattr(webview, "FileDialog", None)
        dialog = getattr(file_dialog, "OPEN", None) if file_dialog is not None else getattr(webview, "OPEN_DIALOG")
        place = Path(current).expanduser() if current else None
        directory = str(place.parent) if place is not None and place.parent.is_dir() else ""
        chosen = holder[0].create_file_dialog(dialog, directory=directory)
        if not chosen:
            return None
        return str(chosen if isinstance(chosen, str) else chosen[0])

    def choose_table(current: str) -> str | None:
        """取り込む機器一覧の表（.csv・.tsv・.xlsx）を選ぶ窓を開く（REQ-78）。設定のファイル（.cpconf）の窓とは別。選ばずに閉じたら None。"""
        file_dialog = getattr(webview, "FileDialog", None)
        dialog = getattr(file_dialog, "OPEN", None) if file_dialog is not None else getattr(webview, "OPEN_DIALOG")
        place = Path(current).expanduser() if current else None
        directory = str(place.parent) if place is not None and place.parent.is_dir() else ""
        chosen = holder[0].create_file_dialog(dialog, directory=directory, file_types=TABLE_FILE_TYPES)
        if not chosen:
            return None
        return str(chosen if isinstance(chosen, str) else chosen[0])

    def choose_template(default_name: str) -> str | None:
        """取り込み用のひな形の保存先を決める窓を開く（REQ-95）。選ばずに閉じたら None。場所は Python の中だけで持つ。"""
        file_dialog = getattr(webview, "FileDialog", None)
        dialog = getattr(file_dialog, "SAVE", None) if file_dialog is not None else getattr(webview, "SAVE_DIALOG")
        chosen = holder[0].create_file_dialog(dialog, save_filename=default_name, file_types=TEMPLATE_FILE_TYPES)
        if not chosen:
            return None
        return str(chosen if isinstance(chosen, str) else chosen[0])

    def choose_profiles_file(mode: str) -> str | None:
        """LLM のプロファイルの書き出し先（"save"）・取り込むファイル（"open"）を選ぶ窓を開く（REQ-91）。選ばずに閉じたら None。
        場所は Python の中だけで持つ（画面から好きなパスを渡せる口は無い）。"""
        file_dialog = getattr(webview, "FileDialog", None)
        dialog = (getattr(file_dialog, "SAVE" if mode == "save" else "OPEN", None) if file_dialog is not None
                  else getattr(webview, "SAVE_DIALOG" if mode == "save" else "OPEN_DIALOG"))
        if mode == "save":
            chosen = holder[0].create_file_dialog(dialog, save_filename=PROFILE_FILE_DEFAULT_NAME, file_types=PROFILE_FILE_TYPES)
        else:
            chosen = holder[0].create_file_dialog(dialog, file_types=PROFILE_FILE_TYPES)
        if not chosen:
            return None
        return str(chosen if isinstance(chosen, str) else chosen[0])

    def save_text(default_name: str) -> str | None:
        """AI の報告のテキストの保存先を決める窓（REQ-45）。選ばずに閉じたら None。"""
        file_dialog = getattr(webview, "FileDialog", None)
        dialog = getattr(file_dialog, "SAVE", None) if file_dialog is not None else getattr(webview, "SAVE_DIALOG")
        chosen = holder[0].create_file_dialog(dialog, save_filename=default_name, file_types=REPORT_FILE_TYPES)
        if not chosen:
            return None
        return str(chosen if isinstance(chosen, str) else chosen[0])

    running_icon = app_icon.RunningIcon()  # REQ-76：動いている間のアイコン（キャラクターがオンのときだけ Character 版）
    running_icon_file = running_icon.startup(startup.gui.character)

    def follow_icon(character: bool) -> None:
        running_icon.follow(character, list(holder))  # 窓は1つだけ（pywebview の非公開の記録には触らない）

    notifier = ScreenNotifier(send)
    api = Api(known_hosts=startup.known_hosts, log_settings=startup.log_settings, notifier=notifier,
              config_error=startup.config_error, devices_file=startup.devices_file,
              paste_delays=(startup.paste_line_delay_ms, startup.paste_char_delay_ms), title_setter=set_title,
              credentials_file=startup.credentials_file, audit_file=startup.audit_file,
              config_file=startup.config_file, profiles_file=startup.profiles_file,
              detection_error=startup.detection_error, commands_file=startup.commands_file, comfort=startup.comfort,
              folder_chooser=choose_folder, file_chooser=choose_file,
              secret_store=startup.secret_store, storage_session=startup.storage_session,
              window_closer=lambda: holder[0].destroy(), locations=startup.locations, text_saver=save_text, cli_chooser=choose_cli,
              table_chooser=choose_table, template_chooser=choose_template, profiles_file_chooser=choose_profiles_file,
              log_directory=lambda configured: terminal_log_directory(startup.locations, configured),  # REQ-30：端末ログの置き場所を保存したら次の接続から
              gui=startup.gui, icon_follow=follow_icon,
              update_started=update_launch.started if update_launch is not None else None,
              update_failed=update_launch.failed if update_launch is not None else None)
    api._start_in_use()  # REQ-61：窓が開いている間、使用中の印をデータのフォルダに置く（閉じるときの後始末 `_shutdown` で消す）
    window = webview.create_window(TITLE, page_url(), js_api=api, width=SIZE[0], height=SIZE[1], min_size=MIN_SIZE,
                                   text_select=True)  # False にすると pywebview が <style> を差し込み、CSP に引っかかる
    holder.append(window)
    notifier.start()
    window.events.closing += api._on_closing  # ②は1回目の閉じる操作を止める（偽を返す）。それ以外は後始末をして閉じる
    start_options: dict[str, Any] = {}
    menu = window_menu(webview, api)
    if menu:
        start_options["menu"] = menu
    try:
        webview.start(after_start, (window,) if after_start is not None else None, debug=debug_enabled(environ),
                      private_mode=True, storage_path=str(startup.webview_dir), icon=running_icon_file, **start_options)
    except Exception:
        api._shutdown()  # 画面を開けなかった：使用中の印などを残さない（Windows の報告 N8）
        raise

    finish_after_close(api)

    if current_storage_mode(startup) != STORAGE_PERSISTENT:  # ②③：画面の部品の一時ファイル・キャッシュを、閉じるときに消す
        left = remove_webview_dir(startup.webview_dir)
        if left:
            print(f"画面の一時フォルダを削除できませんでした：{left}", file=sys.stderr)

    # js_api の呼び出しのスレッドが、窓が閉じた後の evaluate_js で待ち続けることがあるので、少し待って終わる
    deadline = time.monotonic() + EXIT_WAIT_SECONDS
    for thread in threading.enumerate():
        if thread is not threading.current_thread() and not thread.daemon:
            thread.join(timeout=max(0.0, deadline - time.monotonic()))
    os._exit(0)


def finish_after_close(api: Api, wait: float = SHUTDOWN_WAIT_SECONDS) -> bool:
    """窓が閉じた後、プロセスを終わらせる前に、アプリの後始末を済ませる。アプリのスレッドは裏のスレッド（daemon）なので、
    スレッドの種類ではなく、後始末（``Api._shutdown``：AI の作業を取り消して終わりまで待つ・端末ログを閉じる・使用中の印を消す）が終わったかで待つ。
    「閉じる前」の知らせで済んでいれば待つだけ。知らせを通らずに閉じたとき（Mac の destroy など）は、ここで行う。上限の秒数で先へ進む。終わっていれば真。"""
    done: list[bool] = []

    def run_shutdown() -> None:
        try:
            api._shutdown()
        except Exception:  # noqa: BLE001 - 後始末の失敗で、終われなくしない
            pass
        done.append(True)

    worker = threading.Thread(target=run_shutdown, name="shutdown-after-close", daemon=True)
    worker.start()
    worker.join(wait)
    return bool(done) and api._wait_shutdown(0)


FLAG_STARTED: Final = "--update-started"
FLAG_FAILED: Final = "--update-failed"


@dataclass(frozen=True)
class UpdateLaunch:
    """更新の入れ替えの後に起動されたときの引数（REQ-90）。started は「--update-started <started-ok>」、failed は「--update-failed <last-failed.log>」の値。"""

    started: str | None = None
    failed: str | None = None


def parse_launch_args(argv: Sequence[str]) -> UpdateLaunch:
    """起動の引数を読む。ちょうど「--update-started <値>」か「--update-failed <値>」の2つのときだけ読み、ほかの引数は読まない（なにも起きない）。"""
    args = list(argv)
    if len(args) == 2 and args[0] == FLAG_STARTED:
        return UpdateLaunch(started=args[1])
    if len(args) == 2 and args[0] == FLAG_FAILED:
        return UpdateLaunch(failed=args[1])
    return UpdateLaunch()


def _cleanup_stale() -> None:
    """古い準備のフォルダーと控えを消す（配った物で動いているときだけ。消せなくても止めない）。"""
    try:
        from commandpilot.update import prepare as update_prepare  # noqa: PLC0415 - 起動のときだけ使う

        update_prepare.cleanup_stale()
    except Exception:  # noqa: BLE001 - 掃除できなくても画面は開く（次の起動でまた消す）
        pass


def main(argv: Sequence[str] | None = None) -> int:
    """窓を開いて、閉じるまで待つ。argv を省くと、起動の引数（sys.argv[1:]）を読む（REQ-90）。
    「--update-started」で起動したとき以外は、画面を開く前に古い準備のフォルダーと控えを消す（入れ替えの最中の控えを消さないため）。"""
    launch = parse_launch_args(sys.argv[1:] if argv is None else argv)
    if launch.started is None:
        _cleanup_stale()
    try:
        startup = prepare()
    except LocationError as exc:
        print(f"CommandPilot を起動できません：{exc}", file=sys.stderr)
        return 1
    try:
        run(startup, update_launch=launch)
    except Exception:
        if blocked_files.explain():  # Windows：印の付いた部品で画面を開けなかった。直し方を出して終わる
            return 1
        raise
    return 0
