"""画面の「機器一覧を取り込む…」（REQ-78）。ファイルを選ぶ窓・取り込みの確認・取り込みの3つの口の中身。

画面は要求を作って結果を描くだけにして、表を読む・台帳に読み替える処理は settings/devices/importer.py に任せる（CLI の ``devices import`` と同じ）。

- 確認（``preview``）：何も書かない。表を読み、今の機器一覧・新しい機器の最初の値・認証情報の名前で計画を作り、結果と札を返す。
  確認待ちは1つだけ持つ（読んだ行・指定・計画。パスワードらしい列は読み込みの時点で捨ててある）。新しい確認で前の確認を捨てる。
  エラーがある・足すものが無いときは札を出さない
- 取り込み（``apply``）：札が合うときだけ、1回だけ。今の機器一覧に対して計画を作り直し、足す機器と作るフォルダが確認のときと違えば断る。
  同じなら、機器一覧の直しの共通の流れ（監査ログに先に書き、次に devices.json。出どころは import）に渡す。確認の窓が要る計画になれば、
  その札と中身を返す（画面が保護された設定の確認の窓に渡す）
"""

from __future__ import annotations

import os
import secrets
import stat
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from commandpilot.settings.devices import editing, importer, model, template
from commandpilot.settings.devices.editing import NewDeviceDefaults
from commandpilot.settings.devices.store import DevicesFileError, load_devices
from commandpilot.settings.devices.table import TableError

FOLDER_LABEL: Final = "機器一覧の登録先フォルダ"
CHANGED_TEXT: Final = "機器一覧が確認のあとに変わりました。もう一度取り込みの確認からやり直してください"
NO_DIALOG_TEXT: Final = "ファイル選択ダイアログを開けません。パスを直接入力してください"
NO_DIALOG_FAILED_TEXT: Final = "ファイル選択ダイアログを開けませんでした。パスを直接入力してください"
INVALID_TEXT: Final = "入力内容を読み取れません"
NO_TEMPLATE_DIALOG_TEXT: Final = "保存先を選ぶダイアログを開けません。ターミナルの commandpilot-cli devices template <ファイル> でひな形を書けます"
NO_TEMPLATE_DIALOG_FAILED_TEXT: Final = "保存先を選ぶダイアログを開けませんでした。ターミナルの commandpilot-cli devices template <ファイル> でひな形を書けます"
NO_TOKEN_TEXT: Final = "取り込みの確認が見つかりません。もう一度、取り込みの確認からやり直してください"

# 画面が渡したパスで読んでよい表の形（ファイルを選ぶ窓の形と同じ。.xls は「読めない」と案内するために受ける）。窓で人が選んだファイルは形を問わない
TABLE_SUFFIXES: Final = frozenset({".csv", ".tsv", ".xlsx", ".xls"})
MAX_TABLE_BYTES: Final = 20 * 1024 * 1024  # 取り込む表のファイルの大きさの上限（Excel の上限と同じ）
MAX_CHOSEN_FILES: Final = 16
BAD_SUFFIX_TEXT: Final = "取り込めるのは機器一覧の表（.csv・.tsv・.xlsx）だけです"
NOT_FILE_TEXT: Final = "取り込むファイルが通常のファイルではありません"
TOO_LARGE_TEXT: Final = f"取り込むファイルが大きすぎます（{MAX_TABLE_BYTES // (1024 * 1024)}MiB まで）"

# 機種の選び方（画面の値）。空は「取り込まない」
_PICKABLE: Final = frozenset(model.PLATFORMS)


def failure(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "code": code, "message": message, **extra}


@dataclass
class _Held:
    """確認待ち：札と、読んだ表・取り込む先・機種の選び方・確認で見せた計画の中身（足す機器と作るフォルダ）。"""

    token: str
    loaded: importer.LoadedSource
    folder: str | None
    platforms: dict[int, str]
    add: tuple[model.Device, ...]
    new_folders: tuple[tuple[str, ...], ...]


class DeviceImport:
    """画面の取り込みの口。確認待ちは1つだけ。"""

    def __init__(self, *, devices_file: Path | None, credentials_file: Path | None,
                 defaults: Callable[[], NewDeviceDefaults | dict[str, Any]],
                 table_chooser: Callable[[str], str | None] | None,
                 template_chooser: Callable[[str], str | None] | None = None,
                 edit_devices: Callable[[Callable[[model.DeviceList], editing.EditResult]], dict[str, Any]]) -> None:
        """defaults は新しい機器の最初の値（読めなければ、画面に返す失敗の dict）。edit_devices は機器一覧の直しの共通の流れ
        （画面の口が、足した機器の置き場所の記録の出どころ import を付けて渡す。safety/protected の部品は、この部品からは使わない）。"""
        self._devices_file = devices_file
        self._credentials_file = credentials_file
        self._defaults = defaults
        self._table_chooser = table_chooser
        self._template_chooser = template_chooser
        self._edit_devices = edit_devices
        self._lock = threading.Lock()
        self._held: _Held | None = None
        self._chosen: list[str] = []  # ファイルを選ぶ窓で人が選んだ表の場所

    # ---------------------------------------------------------------- ファイルを選ぶ
    def choose_file(self, current: object) -> dict[str, Any]:
        """ファイルを選ぶ窓（.csv・.tsv・.xlsx）。選ばなければ ``path: null``。"""
        if not isinstance(current, str):
            return failure("invalid_input", INVALID_TEXT)
        if self._table_chooser is None:
            return failure("unavailable", NO_DIALOG_TEXT)
        try:
            chosen = self._table_chooser(current)
        except Exception:  # noqa: BLE001 - 窓の失敗は、画面に知らせるだけ
            return failure("unavailable", NO_DIALOG_FAILED_TEXT)
        if isinstance(chosen, str) and chosen:
            with self._lock:
                self._chosen.append(_place_key(Path(chosen).expanduser()))
                del self._chosen[:-MAX_CHOSEN_FILES]
        return {"ok": True, "path": chosen}

    def _source_problem(self, source: Path) -> dict[str, Any] | None:
        """画面が渡したパスを読む前の確かめ：表の形の拡張子（窓で選んだファイルは問わない）・通常のファイル・大きさの上限。
        無いファイルは、読む処理が「見つからない」と答える。"""
        if source.suffix.casefold() not in TABLE_SUFFIXES:
            with self._lock:
                chosen = _place_key(source) in self._chosen
            if not chosen:
                return failure("table_error", BAD_SUFFIX_TEXT)
        try:
            info = source.stat()
        except OSError:
            return None
        if not stat.S_ISREG(info.st_mode):
            return failure("table_error", NOT_FILE_TEXT)
        if info.st_size > MAX_TABLE_BYTES:
            return failure("table_error", TOO_LARGE_TEXT)
        return None

    # ---------------------------------------------------------------- ひな形を保存（REQ-95）
    def save_template(self) -> dict[str, Any]:
        """取り込み用のひな形（.xlsx か .csv）の保存先を選ぶ窓を開き、選ばれた場所に書く。今の機器一覧の行を入れておく（読めなければ、窓を開く前に断る）。保存先のパスは Python の中だけで持つ
        （画面からパスを渡す口は無い）。選ばずに閉じたら ``path: null``（何も書かない）。同じ名前のファイルは、ダイアログで人が「置き換える」を選んだので、置き換える。"""
        if self._template_chooser is None:
            return failure("unavailable", NO_TEMPLATE_DIALOG_TEXT)
        try:
            devices = load_devices(self._devices_file).devices if self._devices_file is not None else []
        except DevicesFileError as exc:
            return failure("devices_error", str(exc))
        try:
            chosen = self._template_chooser(template.DEFAULT_FILE_NAME)
        except Exception:  # noqa: BLE001 - 窓の失敗は、画面に知らせるだけ
            return failure("unavailable", NO_TEMPLATE_DIALOG_FAILED_TEXT)
        if not chosen:
            return {"ok": True, "path": None}
        try:
            written = template.write_template(Path(chosen).expanduser(), devices, overwrite=True)  # 置き換えるかは、保存のダイアログ（OS）が人に確かめている
        except template.TemplateError as exc:
            return failure("template_error", str(exc))
        return {"ok": True, "path": str(written.path), "kind": written.kind, "devices": written.devices}

    # ---------------------------------------------------------------- 確認
    def preview(self, request: object) -> dict[str, Any]:
        """表を読んで計画を作る（何も書かない）。``request`` は ``{file, folder, platforms}``（platforms は 行の番号 → linux か cisco-ios）。"""
        with self._lock:
            self._held = None  # 新しい確認で、前の確認を捨てる（この確認が失敗しても、前の札は使えない）
        parsed = _parse_request(request)
        if isinstance(parsed, dict):
            return parsed
        file, folder, platforms = parsed
        if self._devices_file is None:
            return failure("devices_error", "機器一覧のパスが決まっていません")
        source = Path(file).expanduser()
        problem = self._source_problem(source)
        if problem is not None:
            return problem
        try:
            loaded = importer.load_source(source)
        except TableError as exc:
            return failure("table_error", str(exc))
        return self.preview_loaded(loaded, folder, platforms)

    def preview_loaded(self, loaded: importer.LoadedSource, folder: str | None = None,
                       platforms: Mapping[int, str] | None = None) -> dict[str, Any]:
        """読んだ表（``importer.LoadedSource``）から計画を作る（何も書かない）。画面の取り込みは、ファイルを読んだ結果で呼ぶ。
        AI の欄の一括登録（REQ-97）は、AI の読み方で作った表（人が確かめる前の行）で呼ぶ（別の確かめを作らず、同じ確認待ちと札を使う。AI 用は別の ``DeviceImport`` に持つ）。"""
        with self._lock:
            self._held = None  # 新しい確認で、前の確認を捨てる
        if self._devices_file is None:
            return failure("devices_error", "機器一覧のパスが決まっていません")
        picked = dict(platforms or {})
        try:
            plan = self._plan(loaded, folder, picked)
        except DevicesFileError as exc:
            return failure("devices_error", str(exc))
        if isinstance(plan, dict):
            return plan
        can_import = not plan.errors and plan.has_changes
        token: str | None = None
        if can_import:
            token = secrets.token_urlsafe(16)
            with self._lock:
                self._held = _Held(token, loaded, folder, picked, plan.add, plan.new_folders)
        return {"ok": True, "token": token, "can_import": can_import, **_view(plan, folder)}

    def _plan(self, loaded: importer.LoadedSource, folder: str | None,
              platforms: Mapping[int, str]) -> importer.ImportPlan | dict[str, Any]:
        """今の機器一覧に対して計画を作る。新しい機器の最初の値が読めないときは、失敗の dict を返す。"""
        assert self._devices_file is not None
        current = load_devices(self._devices_file)
        defaults = self._defaults()
        if isinstance(defaults, dict):
            return defaults
        known = importer.registered_credential_names(self._credentials_file) if (loaded.ledger is not None or loaded.check_credentials) else None
        return importer.plan_loaded(loaded, current, folder, defaults, platforms=platforms, known_credentials=known,
                                    folder_label=FOLDER_LABEL)

    # ---------------------------------------------------------------- 取り込み
    def apply(self, token: object) -> dict[str, Any]:
        """札が合う確認だけ、1回だけ取り込む。"""
        if not isinstance(token, str):
            return failure("invalid_input", INVALID_TEXT)
        with self._lock:
            held = self._held
            if held is None or not secrets.compare_digest(held.token.encode(), token.encode()):
                return failure("plan_invalid", NO_TOKEN_TEXT)
            self._held = None  # 札は1回だけ使える
        try:
            plan = self._plan(held.loaded, held.folder, held.platforms)
        except DevicesFileError as exc:
            return failure("devices_error", str(exc))
        if isinstance(plan, dict):
            return plan
        if plan.errors or plan.add != held.add or plan.new_folders != held.new_folders:
            return failure("stale", CHANGED_TEXT)
        result = self._edit_devices(_operate(plan))
        if result.get("ok") and result.get("applied"):
            result["imported"] = len(plan.add)
            result["folders_created"] = len(plan.new_folders)
        return result


def _place_key(path: Path) -> str:
    """場所を比べるための形（シンボリックリンクと大文字・小文字の扱いを OS に合わせてそろえる）。"""
    try:
        resolved = path.resolve(strict=False)
    except (OSError, RuntimeError):
        resolved = Path(os.path.abspath(path))
    return os.path.normcase(str(resolved))


def _operate(plan: importer.ImportPlan) -> Callable[[model.DeviceList], editing.EditResult]:
    """足す機器と作るフォルダを、機器一覧の直しにする（確かめ・既定・重なりは、計画を作るときに済んでいる）。"""
    names = tuple(device.name for device in plan.add)
    folders = plan.new_folders
    counts = (len(plan.add), len(plan.new_folders), 0, len(plan.skipped))  # 変える既存の機器は無い（取り込みは足すだけ）。監査ログの devices_imported

    def operate(devices: model.DeviceList) -> editing.EditResult:
        return editing.EditResult(importer.apply_plan(plan, devices), editing.EditChange(added=names, folders_added=folders, imported=counts))

    return operate


def _parse_request(request: object) -> tuple[str, str | None, dict[int, str]] | dict[str, Any]:
    if not isinstance(request, dict):
        return failure("invalid_input", INVALID_TEXT)
    file, folder, platforms = request.get("file"), request.get("folder", ""), request.get("platforms", {})
    if not isinstance(file, str) or not file.strip():
        return failure("invalid_input", "取り込むファイルのパスを入力してください")
    if not isinstance(folder, str) or not isinstance(platforms, dict):
        return failure("invalid_input", INVALID_TEXT)
    picked: dict[int, str] = {}
    for key, value in platforms.items():
        try:
            row = int(key)
        except (TypeError, ValueError):
            return failure("invalid_input", INVALID_TEXT)
        if not isinstance(value, str) or (value and value not in _PICKABLE):
            return failure("invalid_input", INVALID_TEXT)
        if value:
            picked[row] = value
    return file.strip(), (folder.strip() or None), picked


def _view(plan: importer.ImportPlan, folder: str | None) -> dict[str, Any]:
    """確認の画面に見せる中身（秘密は入らない。パスワードらしい列は見出しの名前だけ）。"""
    return {
        "ledger": plan.ledger,
        "folder": folder or "",
        "count": len(plan.add),
        "add": [
            {"name": d.name, "folder": model.folder_text(d.folder), "kind": d.kind, "host": d.host, "port": d.port,
             "platform": d.platform, "credential": d.credential or ""}
            for d in plan.add
        ],
        "new_folders": [model.folder_text(path) for path in plan.new_folders],
        "skipped": [{"name": s.name, "folder": model.folder_text(s.folder)} for s in plan.skipped],
        "existing": [
            {"name": e.name, "folder": model.folder_text(e.folder), "requested_folder": model.folder_text(e.requested_folder),
             "moved": e.moved, "differing": list(e.differing)}
            for e in plan.existing
        ],
        "not_imported": [
            {"row": n.row, "name": n.name, "reason_code": n.reason_code, "reason": n.reason} for n in plan.not_imported
        ],
        "unknown_platform": [
            {"row": u.row, "name": u.name, "platform": u.platform, "chosen": u.chosen or ""} for u in plan.unknown_platform
        ],
        "unused_columns": list(plan.unused_columns),
        "secret_columns": list(plan.secret_columns),
        "missing_credentials": [
            {"name": m.name, "devices": list(m.devices), "message": m.message} for m in plan.missing_credentials
        ],
        "credentials_checked": plan.credentials_checked,
        "errors": [{"row": i.row, "column": i.column, "message": i.message} for i in plan.errors],
    }
