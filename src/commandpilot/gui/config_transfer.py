"""設定の書き出し・取り込みの、画面の口の中身（REQ-32。ADR-0028 決定3・4）。`bridge.Api` の5つの口がここを呼ぶ。

画面は要求を作って結果を描くだけにして、処理は core（safety/transfer/exporting.py・importing.py）に任せる。

- 書き出し（``export``）：入れる種類・暗号化するか・合言葉（2回）・同じ名前のファイルを上書きするか を受け取り、書き出す。合言葉は受け取ったら使うだけで、
  覚えない・返り値や誤りの文に入れない。暗号化しないときは、画面が「中身がそのまま読めます」と確かめた印（``confirm_plain``）が要る
- 取り込み：``preview``（読んで中身を見せる。何も書かない。復号した中身はこの中のメモリにだけ持ち、1件だけ。次の見る・取りやめ・取り込みで捨てる。返り値に秘密は入れない）→
  ``apply``。確認が要るとき（保護された設定が変わる・ホスト鍵の記録を足す）は、1回目の ``apply`` が確認の中身を返し（``confirm: true``）、
  人が確認の窓で「取り込む」を押した2回目（``confirmed: true``）でだけ取り込む。1回目を経ていない ``confirmed`` は断る
- 取り込んだ後は、パスワードの無い資格情報と、鍵が違うので残したホスト鍵の一覧を返す
- 監査ログの入口は画面（gui）
"""

from __future__ import annotations

import os
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from commandpilot import __version__
from commandpilot.safety.audit import AuditLog
from commandpilot.safety.storage import switch
from commandpilot.safety.storage.session import FileSpec, StorageSession
from commandpilot.safety.transfer import exporting, importing
from commandpilot.safety.transfer.common import EXTENSION, TransferError, TransferPaths, with_extension
from commandpilot.settings.config import STORAGE_PERSISTENT
from commandpilot.settings.credentials.store import SecretStore
from commandpilot.settings.storage.indexed_secrets import indexed_store
from commandpilot.settings.storage import memory
from commandpilot.settings.transfer import bundle as bundles
from commandpilot.settings.transfer import cpconf

FileChooser = Callable[[str, str], "str | None"]  # (save か open, 今の場所) → 選んだ場所（選ばなければ None）

CONFIRM_TITLE: Final = "設定のインポートの確認"
CONFIRM_INTRO: Final = ("インポートすると、ローカルの設定がファイルの内容で置き換わります（現在の設定のバックアップを、設定フォルダの backup に保存します）。"
                        "次の安全設定と SSH ホストキーを確認してください。［インポート］を選んだ場合のみ変更されます。")
# モード②③（REQ-33）では、バックアップをローカルに残さないので、バックアップの説明を外す
CONFIRM_INTRO_MEMORY: Final = ("インポートすると、現在の設定がファイルの内容で置き換わります（このモードでは、バックアップをローカルに保存しません）。"
                               "次の安全設定と SSH ホストキーを確認してください。［インポート］を選んだ場合のみ変更されます。")
RESTORE_TITLE: Final = "ローカルへ戻す確認"
RESTORE_INTRO: Final = ("現在のメモリ上の設定をローカル（設定フォルダ）へ戻し、「ローカルに保存」モードに戻します（現在のローカルの設定のバックアップを、設定フォルダの backup に保存します）。"
                        "次の安全設定と SSH ホストキーを確認してください。［戻す］を選んだ場合のみ変更されます。")
MAX_PASSPHRASE_INPUT: Final = 4096
MAX_CHOSEN_FILES: Final = 16  # ファイルを選ぶ窓で人が選んだ場所を覚える数


NOT_ABSOLUTE: Final = "保存先は［参照］で選択するか、絶対パスで入力してください（ファイル名だけの場合、アプリの作業フォルダに保存されます）"
HIDDEN_PLACE: Final = "隠しファイル・隠しフォルダ（名前が「.」で始まるもの）には保存できません。別の場所を選んでください"
SETTINGS_PLACE: Final = "設定フォルダ・データフォルダの中には保存できません。別の場所を選んでください"
OVERWRITE_NOT_CHOSEN: Final = "既にあるファイルへの上書きは、［参照］で選んだファイルにだけできます。［参照］で選び直すか、別の名前にしてください"
NOT_CPCONF: Final = "インポートできるのは設定ファイル（.cpconf）だけです"

SaveGuard = Callable[[Path, bool], "dict[str, Any] | None"]  # (保存先, 上書きするか) → 断る理由の返り値（受けるなら None）


def place_key(path: Path) -> str:
    """場所を比べるための形（シンボリックリンクと大文字・小文字の扱いを OS に合わせてそろえる）。"""
    try:
        resolved = path.resolve(strict=False)
    except (OSError, RuntimeError):
        resolved = Path(os.path.abspath(path))
    return os.path.normcase(str(resolved))


def _is_hidden(path: Path) -> bool:
    """名前が「.」で始まる部分（隠しファイル・隠しフォルダ）を含むか（シンボリックリンクの行き先でも見る）。"""
    try:
        resolved = path.resolve(strict=False)
    except (OSError, RuntimeError):
        resolved = path
    return any(part.startswith(".") for candidate in (path, resolved) for part in candidate.parts[1:])


def _absolute(text: str) -> Path | None:
    """欄に入れた場所。先頭の ~ はホームのフォルダに直す。名前だけ・相対の場所は None（どのフォルダか分からなくなるので受けない）。"""
    path = Path(text.strip()).expanduser()
    return path if path.is_absolute() else None


def _failure(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "code": code, "message": message, **extra}


def bad_request(code: str) -> dict[str, Any]:
    """画面側のバグでしか出ない「要求の形が違う」誤り。利用者向けの1つの文にまとめ、英語のコード名（引数の名前）を付ける。"""
    return _failure("invalid_input", f"内部エラー：要求の形式が正しくありません（コード：{code}）")


def bad_token() -> dict[str, Any]:
    return _failure("invalid_input", "内部エラー：確認トークンが不正です")


def bad_param(name: str) -> dict[str, Any]:
    return _failure("invalid_input", f"内部エラー：パラメーターが不正です（{name}）")


def parse_file_spec(request: object, guard: SaveGuard | None = None) -> tuple[FileSpec | None, dict[str, Any] | None]:
    """②で書くファイルの選び（書き出しと同じ欄：file・kinds・encrypt・passphrase・passphrase_again・confirm_plain・overwrite）を確かめる。
    返すのは（選び, None）か（None, 誤りの返り値）。合言葉は受け取ったら選びの中にだけ持ち、誤りの文に入れない。
    ``guard`` は保存先の確かめ（``ConfigTransfer.check_save_target``。隠しの場所・設定フォルダ・［参照］で選んでいない上書きを断る）。"""
    if not isinstance(request, dict):
        return None, _failure("invalid_input", "入力内容を読み取れません")
    file, kinds = request.get("file"), request.get("kinds")
    if not isinstance(file, str) or not file.strip():
        return None, _failure("invalid_input", "ファイルのパスを入力してください")
    if not isinstance(kinds, list) or not all(isinstance(kind, str) for kind in kinds):
        return None, _failure("invalid_input", "エクスポートする項目を選択してください")
    try:
        ordered = bundles.normalize_kinds(kinds)
    except bundles.BundleError as exc:
        return None, _failure("invalid_input", exc.message)
    encrypt = request.get("encrypt", True)
    if not isinstance(encrypt, bool):
        return None, bad_param("encrypt")
    passphrase: str | None = None
    if encrypt:
        first, second = request.get("passphrase"), request.get("passphrase_again")
        if not isinstance(first, str) or not isinstance(second, str) or len(first) > MAX_PASSPHRASE_INPUT:
            return None, _failure("invalid_input", "パスフレーズを2回入力してください")
        if first != second:
            return None, _failure("passphrase_mismatch", "パスフレーズが一致しません。何も変更していません")
        try:
            cpconf.check_new_passphrase(first)
        except cpconf.CpconfError as exc:
            return None, _failure("invalid_input", exc.message)
        passphrase = first
    elif request.get("confirm_plain") is not True:
        return None, _failure("plain_unconfirmed", "暗号化しないと内容が平文で保存されます。確認したうえで、もう一度押してください")
    target = _absolute(file)
    if target is None:
        return None, _failure("path_not_absolute", NOT_ABSOLUTE)
    overwrite = request.get("overwrite") is True
    if guard is not None:
        refused = guard(target, overwrite)
        if refused is not None:
            return None, refused
    return FileSpec(target, ordered, passphrase, overwrite), None


@dataclass
class _ImportState:
    token: str
    prepared: importing.PreparedImport
    confirm_shown: bool = False
    memory_digest: str = ""  # ②③から①へ戻すとき：計画を作ったときのメモリの中身の印
    source: str = ""  # ②③から①へ戻すとき：監査ログに入れるファイルの名前（②はそのファイル・③は memory）


class ConfigTransfer:
    def __init__(self, paths: TransferPaths | None, audit: AuditLog | None, store: SecretStore | None = None,
                 file_chooser: FileChooser | None = None, session: StorageSession | None = None) -> None:
        self._paths = paths
        self._audit = audit
        self._store = store
        self._file_chooser = file_chooser
        self._session = session  # 保存モード（REQ-33）。②③のときは、インポートでバックアップを残さない・メモリへ書く
        self._lock = threading.Lock()
        self._import: _ImportState | None = None
        self._restore: _ImportState | None = None
        self._chosen_save: list[str] = []  # 保存の窓で人が選んだ場所（OS の窓が上書きを確かめているので、ここだけ上書きを受ける）
        self._chosen_open: list[str] = []  # 開く窓で人が選んだ場所（拡張子が .cpconf でなくても読む）

    def set_session(self, session: StorageSession | None) -> None:
        self._session = session

    @property
    def _keep_backup(self) -> bool:
        return self._session.keeps_backup if self._session is not None else True

    def _ready(self) -> dict[str, Any] | None:
        if self._paths is None:
            return _failure("settings_error", "設定ファイルのパスが決まっていません")
        if self._audit is None:
            return _failure("audit_unavailable", "監査ログの保存先が決まっていないため、エクスポート・インポートはできません")
        return None

    def _secret_store(self) -> SecretStore:
        if self._store is not None:
            return self._store
        return indexed_store(self._paths.credentials_file) if self._paths is not None else SecretStore()

    # ---------------------------------------------------------------- ファイルを選ぶ
    def choose_file(self, mode: object, current: object) -> dict[str, Any]:
        """保存・開くの窓（拡張子 .cpconf）。選ばなければ ``path: null``。"""
        if mode not in ("save", "open"):
            return bad_param("mode")
        if self._file_chooser is None:
            return _failure("unavailable", "ファイル選択ダイアログを開けません。パスを直接入力してください")
        try:
            chosen = self._file_chooser(str(mode), current if isinstance(current, str) else "")
        except Exception:  # noqa: BLE001 - 窓の失敗は、画面に知らせるだけ
            return _failure("unavailable", "ファイル選択ダイアログを開けませんでした。パスを直接入力してください")
        if isinstance(chosen, str) and chosen:
            path = Path(chosen).expanduser()
            with self._lock:
                remembered = self._chosen_save if mode == "save" else self._chosen_open
                remembered.append(place_key(with_extension(path) if mode == "save" else path))
                del remembered[:-MAX_CHOSEN_FILES]
        return {"ok": True, "path": chosen}

    # ---------------------------------------------------------------- 保存先・読むファイルの確かめ
    def _own_places(self) -> list[Path]:
        """書き出しを置かせない場所（設定フォルダ・データフォルダ）。"""
        if self._paths is None:
            return []
        return [self._paths.config_file.parent, self._paths.known_hosts_file.parent, self._paths.audit_file.parent]

    def check_save_target(self, target: Path, overwrite: bool) -> dict[str, Any] | None:
        """書き出し・②のファイルの保存先を確かめる（画面が渡したパスで、好きなファイルを書き換えさせないため）。断るときはその返り値、受けるなら None。
        隠しの場所（名前が「.」で始まる部分）・設定フォルダとデータフォルダの中は断る。既にあるファイルの上書きは、保存の窓（OS が上書きを確かめる）で選んだ場所だけ。"""
        final = with_extension(target)
        if _is_hidden(final):
            return _failure("invalid_place", HIDDEN_PLACE)
        key = place_key(final)
        for place in self._own_places():
            own = place_key(place)
            if key == own or key.startswith(own.rstrip(os.sep) + os.sep):
                return _failure("invalid_place", SETTINGS_PLACE)
        if overwrite and final.exists():
            with self._lock:
                chosen = key in self._chosen_save
            if not chosen:
                return _failure("overwrite_not_chosen", OVERWRITE_NOT_CHOSEN)
        return None

    def _check_open_source(self, source: Path) -> dict[str, Any] | None:
        """取り込むファイルは .cpconf だけ（開く窓で人が選んだファイルは、拡張子を問わない）。"""
        if source.name.lower().endswith(EXTENSION):
            return None
        with self._lock:
            if place_key(source) in self._chosen_open:
                return None
        return _failure("invalid_file", NOT_CPCONF)

    # ---------------------------------------------------------------- 書き出し
    def export(self, request: object) -> dict[str, Any]:
        not_ready = self._ready()
        if not_ready is not None:
            return not_ready
        if not isinstance(request, dict):
            return _failure("invalid_input", "入力内容を読み取れません")
        file, kinds = request.get("file"), request.get("kinds")
        if not isinstance(file, str) or not file.strip():
            return _failure("invalid_input", "エクスポート先のファイルのパスを入力してください")
        if not isinstance(kinds, list) or not all(isinstance(kind, str) for kind in kinds):
            return _failure("invalid_input", "エクスポートする項目を選択してください")
        encrypt = request.get("encrypt", True)
        if not isinstance(encrypt, bool):
            return bad_param("encrypt")
        passphrase: str | None = None
        if encrypt:
            first, second = request.get("passphrase"), request.get("passphrase_again")
            if not isinstance(first, str) or not isinstance(second, str) or len(first) > MAX_PASSPHRASE_INPUT:
                return _failure("invalid_input", "パスフレーズを2回入力してください")
            if first != second:
                return _failure("passphrase_mismatch", "パスフレーズが一致しません。何もエクスポートしていません")
            passphrase = first
        elif request.get("confirm_plain") is not True:
            return _failure("plain_unconfirmed", "暗号化しないと内容が平文で保存されます。確認したうえで、もう一度押してください")
        target = _absolute(file)
        if target is None:
            return _failure("path_not_absolute", NOT_ABSOLUTE)
        overwrite = request.get("overwrite") is True
        refused = self.check_save_target(target, overwrite)
        if refused is not None:
            return refused
        assert self._paths is not None and self._audit is not None
        try:
            result = exporting.export_config(self._paths, target, kinds, passphrase, audit=self._audit,
                                             store=self._secret_store(), overwrite=overwrite)
        except TransferError as exc:
            return _failure(exc.code, exc.message)
        finally:
            del passphrase
        return {"ok": True, "file": str(result.path), "name": result.path.name, "contents": list(result.contents),
                "encrypted": result.encrypted, "missing_secrets": result.missing_secrets}

    # ---------------------------------------------------------------- 取り込み：見る
    def preview(self, request: object) -> dict[str, Any]:
        not_ready = self._ready()
        if not_ready is not None:
            return not_ready
        if not isinstance(request, dict):
            return _failure("invalid_input", "入力内容を読み取れません")
        file = request.get("file")
        if not isinstance(file, str) or not file.strip():
            return _failure("invalid_input", "インポートするファイルのパスを入力してください")
        passphrase = request.get("passphrase")
        if passphrase is not None and (not isinstance(passphrase, str) or len(passphrase) > MAX_PASSPHRASE_INPUT):
            return bad_param("passphrase")
        source = _absolute(file)
        if source is None:
            return _failure("path_not_absolute", NOT_ABSOLUTE)
        refused = self._check_open_source(source)
        if refused is not None:
            return refused
        assert self._paths is not None
        self.cancel()
        try:
            header = importing.inspect_file(source)
            prepared = importing.prepare_import(self._paths, source, (passphrase or None) if header.encrypted else None)
        except TransferError as exc:
            return _failure(exc.code, exc.message)
        finally:
            del passphrase
        token = secrets.token_urlsafe(16)
        with self._lock:
            self._import = _ImportState(token, prepared)
        return {"ok": True, "token": token, "encrypted": prepared.encrypted, "needs_confirm": prepared.needs_confirm,
                "preview": prepared.preview.as_dict(), "kind_labels": dict(bundles.KIND_LABELS)}

    def cancel(self) -> dict[str, Any]:
        """プレビューした内容を捨てる（取りやめ）。"""
        with self._lock:
            self._import = None
            self._restore = None
        return {"ok": True}

    # ---------------------------------------------------------------- 取り込み：書く
    def apply(self, token: object, confirmed: object) -> dict[str, Any]:
        not_ready = self._ready()
        if not_ready is not None:
            return not_ready
        if not isinstance(token, str):
            return bad_token()
        with self._lock:
            state = self._import
            if state is None or not secrets.compare_digest(state.token.encode(), token.encode()):
                return _failure("plan_invalid", "インポートする内容が見つかりません。もう一度ファイルを選択して、内容をプレビューしてください")
            prepared = state.prepared
            if prepared.needs_confirm and confirmed is not True:
                state.confirm_shown = True
                return self._confirm_view(state)
            if prepared.needs_confirm and not state.confirm_shown:
                return _failure("confirm_required", "確認ダイアログを経ていないため、インポートできません")
            self._import = None  # 札は1回だけ。成功しても失敗しても、見た中身は捨てる
        assert self._paths is not None and self._audit is not None
        try:
            outcome = importing.apply_import(self._paths, prepared, audit=self._audit, store=self._secret_store(),
                                             confirmed=True, keep_backup=self._keep_backup)
        except TransferError as exc:
            return _failure(exc.code, exc.message, progress=list(exc.progress), backup=exc.backup)
        return {"ok": True, "applied": True, "outcome": outcome.as_dict()}

    def _confirm_view(self, state: _ImportState) -> dict[str, Any]:
        preview = state.prepared.preview
        view = dict(preview.confirm)
        view.setdefault("items", [])
        view.setdefault("lowerings", [])
        view.setdefault("moves", [])
        restoring = state is self._restore
        title = RESTORE_TITLE if restoring else CONFIRM_TITLE
        intro = RESTORE_INTRO if restoring else (CONFIRM_INTRO if self._keep_backup else CONFIRM_INTRO_MEMORY)
        return {"ok": True, "applied": False, "confirm": True, "token": state.token, "title": title,
                "intro": intro, "apply_text": "戻す" if restoring else "インポート", **view,
                "host_keys_added": [key.as_dict() for key in preview.host_keys_added],
                "host_keys_different": [key.as_dict() for key in preview.host_keys_different]}

    # ---------------------------------------------------------------- ②③から①へ戻す（REQ-33）
    def restore_start(self) -> dict[str, Any]:
        """②③から①へ戻す計画（何も書かない）。今のメモリの中身（パスワードを含む）から取り込みと同じ「中身」を作り、「手元を見る」の印の中で、
        手元と比べる。確認が要る（保護された設定が変わる・ホスト鍵の記録を足す）ときは ``needs_confirm``。返り値に秘密は入れない。"""
        not_ready = self._ready()
        if not_ready is not None:
            return not_ready
        session = self._session
        if session is None or not session.in_memory:
            return _failure("invalid_state", "現在のモードには、ローカルへ戻す内容がありません")
        assert self._paths is not None
        source = session.target.file.name if session.target is not None else "memory"
        try:
            bundle = session.snapshot_bundle()
            header = cpconf.Header(cpconf.VERSION, False, datetime.now().astimezone(), __version__)
            with memory.local_view():
                prepared = importing.prepare_from_bundle(self._paths, source, header, bundle)
        except TransferError as exc:
            return _failure(exc.code, exc.message)
        token = secrets.token_urlsafe(16)
        with self._lock:
            self._restore = _ImportState(token, prepared, memory_digest=memory.snapshot_digest(), source=source)
        return {"ok": True, "token": token, "needs_confirm": prepared.needs_confirm, "preview": prepared.preview.as_dict()}

    def restore_apply(self, token: object, confirmed: object) -> dict[str, Any]:
        """②③から①へ戻す。確認が要るときは、1回目が確認の中身を返し（``confirm: true``）、確認の窓で押した2回目（``confirmed: true``）でだけ戻す。
        確認の窓を出したあとにメモリの中身が変わっていたら断る。戻せたら、メモリに置く登録を外し、保管庫を OS のものに戻し、[storage] を persistent にする。"""
        not_ready = self._ready()
        if not_ready is not None:
            return not_ready
        session = self._session
        if session is None or not session.in_memory:
            return _failure("invalid_state", "現在のモードには、ローカルへ戻す内容がありません")
        if not isinstance(token, str):
            return bad_token()
        with self._lock:
            state = self._restore
            if state is None or not secrets.compare_digest(state.token.encode(), token.encode()):
                return _failure("plan_invalid", "戻す内容が見つかりません。もう一度、モードの変更をやり直してください")
            prepared = state.prepared
            if prepared.needs_confirm and confirmed is not True:
                state.confirm_shown = True
                return self._confirm_view(state)
            if prepared.needs_confirm and not state.confirm_shown:
                return _failure("confirm_required", "確認ダイアログを経ていないため、戻せません")
            self._restore = None  # 札は1回だけ
        if memory.snapshot_digest() != state.memory_digest:
            return _failure("stale", "確認ダイアログの表示後に、設定が変更されました。もう一度、モードの変更をやり直してください。何も変更していません")
        assert self._paths is not None and self._audit is not None
        before = session.mode
        try:
            with memory.local_view():
                outcome = importing.apply_import(self._paths, prepared, audit=self._audit, store=session.os_store, confirmed=True,
                                                 keep_backup=True)
        except TransferError as exc:
            return _failure(exc.code, exc.message, progress=list(exc.progress), backup=exc.backup)
        try:
            switch.commit_mode(self._paths, self._audit, before, STORAGE_PERSISTENT, last_file="", file=None)
        except switch.SwitchError as exc:
            return _failure(exc.code, f"{exc.message}。ローカルへは戻せています。このモードのまま続行しています", progress=list(outcome.steps))
        session.finish_restore()
        return {"ok": True, "applied": True, "outcome": outcome.as_dict(), "mode": STORAGE_PERSISTENT}
