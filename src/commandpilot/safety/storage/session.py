"""その起動での設定の覚え方（REQ-33。ADR-0028 決定5）。画面と CLI が同じこの処理を使う。

3つのモード（config.toml の ``[storage] mode``）：

- ① ``persistent``：完全に覚える（既定。今の形。何もしない）
- ② ``file``：ファイルがあれば覚える。起動で ``last_file`` を読む。使っている間に変えるたび、そのファイルへ書き戻す。閉じるときにもう一度書き出して知らせる
- ③ ``memory``：閉じたら必ず忘れる。起動では何も読まず、使っている間はメモリの上だけ。閉じたら何も書かない

②③は、機器一覧・資格情報の一覧・登録コマンド・ホスト鍵の記録を手元のフォルダに書かない（メモリの置き場所。settings/storage/memory.py）。
機器のパスワード・特権のパスワードは OS の保管庫に入れない（メモリの保管庫。②はファイルの中だけ）。AI の API キーは保管庫のまま。

②の状態：

- ``needs_passphrase``：前回のファイルが暗号化されていて、合言葉を待っている（メモリは「まだ使えない」）
- ``unreadable``：前回のファイルが読めなかった（暗号化していない壊れたファイル。何も読んでいない）
- ``missing``：前回のファイルが無い（警告を出し、新しく作るか、作らずに始めるかを聞く）
- ``ready``：読めた（または作った）。変えるたびに書き戻す
- ``no_target``：初期状態で始めた（書き戻し先が無い。変更はメモリにだけ残る。書き戻していないことを出し続ける）

読めなかったファイルは、黙って上書きしない。合言葉を間違えて「初期状態で始める」を選んだときも書き戻し先なしになる。
合言葉は、保管庫にも config.toml にも書かない。このプロセスのメモリにだけ持ち、repr に出さない。
書き戻しは、読んだとき（または作ったとき）の暗号化・合言葉・入れる種類に従う。書き戻せなかったら、変更はメモリに残し、知らせる
（次の変更か「もう一度書く」で、また書く）。監査ログに先に書き、書けなければファイルは書かない（名前だけ。中身・合言葉は残さない）。
この部品は取り込みの中核・保護された設定を書く口（change.py）を import しない（取り込みの中核を呼ぶのは画面と CLI の今のファイルだけ）。
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from commandpilot import __version__
from commandpilot.safety.audit import AuditError, AuditLog
from commandpilot.safety.protected import detect, guard
from commandpilot.safety.transfer.common import (
    TransferError,
    TransferPaths,
    current_bundle,
    read_limited,
    with_extension,
    write_new_file,
)
from commandpilot.settings.config import STORAGE_FILE, STORAGE_MEMORY, STORAGE_PERSISTENT, ConfigError, save_storage
from commandpilot.settings.credentials.book import CredentialError, render_credentials
from commandpilot.settings.credentials.naming import credential_username
from commandpilot.settings.storage.memory_secrets import MemorySecretStore, SwitchableSecretStore
from commandpilot.settings.credentials.store import SecretStore
from commandpilot.settings.storage.indexed_secrets import indexed_store
from commandpilot.settings.devices import serial_folder
from commandpilot.settings.devices.store import DevicesFileError, load_devices, render_devices
from commandpilot.settings.registered.store import render_commands
from commandpilot.settings.storage import memory
from commandpilot.settings.transfer import bundle as bundles
from commandpilot.settings.transfer import cpconf
from commandpilot.terminal.known_hosts import KnownHostsError, known_hosts_from_data

S_PERSISTENT: Final = "persistent"
S_MEMORY: Final = "memory"
S_NEEDS_PASSPHRASE: Final = "needs_passphrase"
S_UNREADABLE: Final = "unreadable"
S_MISSING: Final = "missing"
S_READY: Final = "ready"
S_NO_TARGET: Final = "no_target"
FILE_STATES: Final = (S_NEEDS_PASSPHRASE, S_UNREADABLE, S_MISSING, S_READY, S_NO_TARGET)

MODE_LABELS: Final = {
    STORAGE_PERSISTENT: "ローカルに保存",
    STORAGE_FILE: "指定したファイルに保存",
    STORAGE_MEMORY: "保存しない",
}

# 書き戻した理由（監査ログの reason）
REASON_SWITCH: Final = "switch"
REASON_CHANGE: Final = "change"
REASON_CREATE: Final = "create"
REASON_RETRY: Final = "retry"
REASON_CLOSE: Final = "close"

CLOSE_SAVED: Final = "最新の設定を {place} にエクスポートしました。必要に応じて、このファイルを端末の外の保管先へ移してください"
CLOSE_FORGET_NO_TARGET: Final = "閉じると今の設定は消えます。残すには、［設定］の「保存モード」のタブでエクスポートしてください"
CLOSE_UNSAVED: Final = "閉じると、書き戻していない変更は消えます"
READ_ONLY_WARNING: Final = "このモードではローカルに設定を置きません（ローカルのファイルは読みません）"


def missing_warning(last_file: str) -> str:
    if not last_file:
        return "前回のファイルが決まっていません。初期状態で始めます"
    return f"前回のファイル（{last_file}）がありません。初期状態で始めます"


@dataclass
class WriteTarget:
    """②の書き戻し先。合言葉はメモリにだけ持ち、repr に出さない。"""

    file: Path
    contents: tuple[str, ...]
    passphrase: str | None = field(default=None, repr=False)

    @property
    def encrypted(self) -> bool:
        return self.passphrase is not None


@dataclass(frozen=True)
class FileSpec:
    """②で書くファイルの選び（書き出しと同じ欄）。``passphrase`` が None なら暗号化しない（呼び出し側が注意を出して確かめてから）。"""

    file: Path
    contents: tuple[str, ...]
    passphrase: str | None = field(default=None, repr=False)
    overwrite: bool = False


@dataclass(frozen=True)
class Outcome:
    ok: bool
    code: str = ""
    message: str = ""


@dataclass(frozen=True)
class CloseReport:
    """閉じるときの知らせ（②）。``saved`` は書けたか。``file`` は書いたファイル（場所を開くボタン用。無ければ空）。"""

    mode: str
    saved: bool
    message: str
    file: str = ""
    folder: str = ""
    retry: bool = False
    omitted: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {"mode": self.mode, "saved": self.saved, "message": self.message, "file": self.file, "folder": self.folder,
                "retry": self.retry, "omitted": list(self.omitted)}


def _problem(exc: Exception) -> str:
    return exc.message if isinstance(exc, (TransferError, cpconf.CpconfError, bundles.BundleError)) else str(exc)


class StorageSession:
    """この起動の覚え方。``begin`` でモードに合わせて始める。"""

    def __init__(self, paths: TransferPaths, audit: AuditLog | None, secrets: SwitchableSecretStore | None = None, *,
                 mode: str = STORAGE_PERSISTENT, last_file: str = "", write_back: bool = True,
                 kdf: cpconf.KdfParams | None = None, now: Callable[[], datetime] | None = None) -> None:
        self.paths = paths
        self._audit = audit
        self._secrets = secrets
        self._mode = mode
        self._last_file = last_file
        self._write_back = write_back
        self._kdf = kdf
        self._now = now
        self._lock = threading.RLock()
        self._state = S_PERSISTENT if mode == STORAGE_PERSISTENT else S_MEMORY
        self._target: WriteTarget | None = None
        self._unsaved = False
        self._error = ""
        self._warning = ""
        self._audit_problem = ""
        self._edits: tuple[detect.ManualEdit, ...] = ()
        self._detection_error = ""
        self._listening = False
        self.on_change: Callable[[], None] | None = None  # 状態が変わったことを画面へ知らせる口

    def __repr__(self) -> str:
        return f"StorageSession(mode={self._mode!r}, state={self._state!r})"

    # ---- 見る ----
    @property
    def mode(self) -> str:
        return self._mode

    @property
    def state(self) -> str:
        return self._state

    @property
    def last_file(self) -> str:
        return self._last_file

    @property
    def target(self) -> WriteTarget | None:
        return self._target

    @property
    def audit(self) -> AuditLog | None:
        return self._audit

    @property
    def secrets(self) -> SwitchableSecretStore | None:
        return self._secrets

    @property
    def kdf(self) -> cpconf.KdfParams | None:
        return self._kdf

    @property
    def now(self) -> Callable[[], datetime] | None:
        return self._now

    @property
    def unsaved(self) -> bool:
        return self._unsaved

    @property
    def error(self) -> str:
        return self._error

    @property
    def warning(self) -> str:
        return self._warning

    @property
    def manual_edits(self) -> tuple[detect.ManualEdit, ...]:
        return self._edits

    @property
    def detection_error(self) -> str:
        return self._detection_error

    @property
    def audit_problem(self) -> str:
        return self._audit_problem

    @property
    def in_memory(self) -> bool:
        """②③（手元に書かない）か。"""
        return self._mode in (STORAGE_FILE, STORAGE_MEMORY)

    @property
    def keeps_backup(self) -> bool:
        """取り込みで、控えを手元に残すか（①のときだけ）。"""
        return not self.in_memory

    @property
    def os_store(self) -> SecretStore:
        return self._secrets.os_store if self._secrets is not None else indexed_store(self.paths.credentials_file)

    @property
    def needs_choice(self) -> bool:
        """起動の窓で、人が選ぶまで閉じられないか（合言葉・読めなかった・前回のファイルが無い）。"""
        return self._mode == STORAGE_FILE and self._state in (S_NEEDS_PASSPHRASE, S_UNREADABLE, S_MISSING)

    @property
    def needs_target(self) -> bool:
        """書き戻し先が無いか（帯に出し続ける）。"""
        return self._mode == STORAGE_FILE and self._state in (S_NO_TARGET, S_MISSING)

    def view(self) -> dict[str, Any]:
        """画面へ返す覚え方の状態（合言葉・秘密は入れない）。"""
        target = self._target
        return {
            "mode": self._mode, "mode_label": MODE_LABELS.get(self._mode, self._mode), "state": self._state,
            "last_file": self._last_file, "file": str(target.file) if target is not None else "",
            "file_name": target.file.name if target is not None else "",
            "contents": list(target.contents) if target is not None else [],
            "encrypted": target.encrypted if target is not None else None,
            "unsaved": self._unsaved, "error": self._error, "warning": self._warning,
            "needs_choice": self.needs_choice, "needs_target": self.needs_target,
            "audit_problem": self._audit_problem, "detection_error": self._detection_error, "in_memory": self.in_memory,
        }

    def _changed(self) -> None:
        callback = self.on_change
        if callback is not None:
            try:
                callback()
            except Exception:  # noqa: BLE001 - 画面への知らせの失敗で止めない
                pass

    # ---- 始める ----
    def place_paths(self) -> tuple[Path, ...]:
        return (self.paths.devices_file, self.paths.credentials_file, self.paths.commands_file, self.paths.known_hosts_file)

    def begin(self) -> None:
        """モードに合わせて始める。①は何もしない。③は4つの場所をメモリに置き、何も読まない。②は同じく置いたうえで、前回のファイルを見る。"""
        with self._lock:
            if self._mode == STORAGE_PERSISTENT:
                self._state = S_PERSISTENT
                return
            self._start_memory()
            if self._mode == STORAGE_MEMORY:
                self._state = S_MEMORY
                self._ensure_serial_folder()
                return
            memory.set_ready(False)
            self._state = S_MISSING
            self._warning = ""
            last = self._last_file
            file = Path(last) if last else None
            if file is None or not file.is_file():
                self._warning = missing_warning(last)
                return
            try:
                header = cpconf.inspect(read_limited(file))
            except TransferError as exc:
                self._state, self._error = S_UNREADABLE, exc.message
                return
            except cpconf.CpconfError as exc:
                self._state, self._error = S_UNREADABLE, exc.message
                return
            if header.encrypted:
                self._state = S_NEEDS_PASSPHRASE
                return
            self._state = S_UNREADABLE  # 暗号化していないファイルは、その場で読む（読めなければこの状態のまま）
            self.unlock(None)

    def _ensure_serial_folder(self) -> None:
        """②③（REQ-80）：メモリの機器一覧に「シリアル」フォルダが無ければ足す（決まりはすべて「引き継ぐ」）。書き戻しの知らせは出さない
        （足すだけで、自分のファイルへ書き戻しを起こさない）。読めない・書けないときは何もしない（AI の欄が断る）。"""
        try:
            devices = load_devices(self.paths.devices_file)
            if serial_folder.has_serial_folder(devices):
                return
            with memory.muted():
                memory.write(self.paths.devices_file, render_devices(serial_folder.with_serial_folder(devices)).encode("utf-8"))
        except (DevicesFileError, OSError, KeyError):
            return

    def _start_memory(self) -> None:
        memory.place(self.place_paths())
        if self._secrets is not None:
            self._secrets.use_memory()
        if self._write_back and self._mode == STORAGE_FILE:
            memory.add_listener(self._on_memory_change)
            self._listening = True

    def end(self) -> None:
        """メモリの置き場所を外し、保管庫を OS のものに戻す（①へ戻るとき・テストの後始末）。"""
        with self._lock:
            if self._listening:
                memory.remove_listener(self._on_memory_change)
                self._listening = False
            memory.release()
            if self._secrets is not None:
                self._secrets.use_os()
            self._target = None
            self._unsaved = False
            self._error = ""

    # ---- ②：前回のファイルを読む ----
    def unlock(self, passphrase: str | None) -> Outcome:
        """前回のファイルを読む（合言葉は暗号化したときだけ）。違う・壊れている・書き換えられているときは、何も読まずに理由を返す。"""
        with self._lock:
            if self._mode != STORAGE_FILE or self._state not in (S_NEEDS_PASSPHRASE, S_UNREADABLE):
                return Outcome(False, "invalid_state", "前回のファイルを読める状態ではありません")
            file = Path(self._last_file)
            header: cpconf.Header | None = None
            try:
                raw = read_limited(file)
                header = cpconf.inspect(raw)
                _, content = cpconf.decode(raw, passphrase if header.encrypted else None)
                bundle = bundles.parse_content(content)
                if bundle.host_keys is not None:
                    known_hosts_from_data(bundle.host_keys, "前回のファイルの SSH ホストキー（known_hosts）")
            except (TransferError, cpconf.CpconfError, bundles.BundleError, KnownHostsError) as exc:
                code = getattr(exc, "code", "invalid_file")
                message = _problem(exc)
                waiting = header is not None and header.encrypted and code in ("wrong_passphrase", "passphrase_required")
                self._state = S_NEEDS_PASSPHRASE if waiting else S_UNREADABLE
                self._error = message
                self._changed()
                return Outcome(False, code, message)
            assert header is not None
            try:
                self._fill(bundle)
            except Exception as exc:  # noqa: BLE001 - 途中まで入れた中身を捨て、読めなかったときと同じにする（文に値は入れない）
                memory.place(self.place_paths())  # 入れかけた中身を空に戻す（場所の登録はそのまま）
                memory.set_ready(False)
                store = self._memory_secrets()
                if store is not None:
                    store.clear()
                message = f"前回のファイルの中身をメモリに入れられませんでした（{type(exc).__name__}）。何も読んでいません"
                self._state, self._error = S_UNREADABLE, message
                self._changed()
                return Outcome(False, "invalid_file", message)
            self._ensure_serial_folder()
            self._target = WriteTarget(file, bundle.contents, passphrase if header.encrypted else None)
            self._state = S_READY
            self._error = ""
            self._unsaved = False
            memory.set_ready(True)
            self._detect()
            try:
                if self._audit is None:
                    raise AuditError("not_configured", "監査ログの場所が決まっていません")
                self._audit.record("storage_file_loaded", file=file.name, contents=list(bundle.contents), encrypted=header.encrypted)
            except AuditError as exc:
                self._audit_problem = f"前回のファイルを読んだことを監査ログに記録できませんでした（{exc}）"
            self._changed()
            return Outcome(True)

    def _fill(self, bundle: bundles.Bundle) -> None:
        """読んだ中身を、メモリの置き場所とメモリの保管庫に入れる（取り込みではない。書き戻しの知らせは出さない）。"""
        with memory.muted():
            memory.set_ready(True)
            self._fill_memory(self.paths, bundle, self._memory_secrets())

    def _memory_secrets(self) -> MemorySecretStore | None:
        return self._secrets.memory_store if self._secrets is not None else None

    @staticmethod
    def _fill_memory(paths: TransferPaths, bundle: bundles.Bundle, secrets: MemorySecretStore | None) -> None:
        if bundle.devices is not None:
            memory.write(paths.devices_file, render_devices(bundle.devices).encode("utf-8"))
        if bundle.credentials is not None:
            memory.write(paths.credentials_file, render_credentials(bundle.credentials).encode("utf-8"))
        if bundle.commands is not None:
            memory.write(paths.commands_file, render_commands(bundle.commands).encode("utf-8"))
        if bundle.host_keys is not None:
            memory.write(paths.known_hosts_file, (json.dumps(bundle.host_keys, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        if secrets is not None and bundle.passwords is not None:
            for name, entry in bundle.passwords.items():
                for kind, value in entry.items():
                    if value is None:
                        continue
                    username = credential_username(name, kind)
                    if value == "":
                        secrets.set_empty(username)
                    else:
                        secrets.set(username, value)

    def _detect(self) -> None:
        """読んだ中身の保護された設定を、今の「手での書き換えの検出」と同じ扱いにする（保存した値より下がっていたら、確かめるまで効かない）。"""
        self._edits, self._detection_error = (), ""
        try:
            effective = guard.load_effective(self.paths.protected)
        except (ConfigError, DevicesFileError):
            return
        detection = detect.detect_and_record(effective, self._audit)
        self._edits, self._detection_error = detection.edits, detection.write_error

    def start_empty(self) -> Outcome:
        """初期状態で始める。書き戻し先は無い（変更はメモリにだけ残る。読めなかったファイルは上書きしない）。"""
        with self._lock:
            if self._mode != STORAGE_FILE or self._state not in (S_NEEDS_PASSPHRASE, S_UNREADABLE, S_MISSING):
                return Outcome(False, "invalid_state", "初期状態で始められる状態ではありません")
            self._state = S_NO_TARGET
            self._target = None
            self._error = ""
            self._unsaved = False
            memory.set_ready(True)
            self._ensure_serial_folder()
            self._changed()
            return Outcome(True)

    # ---- ②：ファイルを作る・書き戻す ----
    def create_file(self, spec: FileSpec, *, reason: str = REASON_CREATE) -> Outcome:
        """今のメモリの中身で、新しいファイルを書く（前回のファイルが無いとき・書き戻し先が無いとき・作り直し）。書けたら、そのファイルが書き戻し先になる。"""
        with self._lock:
            if self._mode != STORAGE_FILE or self._state not in (S_MISSING, S_NO_TARGET, S_READY):
                return Outcome(False, "invalid_state", "ファイルを作れる状態ではありません")
            try:
                file = self._write_spec(spec, REASON_CREATE if reason == REASON_CREATE else reason, self._secrets)
            except (TransferError, cpconf.CpconfError, bundles.BundleError, CredentialError) as exc:
                return Outcome(False, getattr(exc, "code", "write_error"), _problem(exc))
            self._target = WriteTarget(file, bundles.normalize_kinds(spec.contents), spec.passphrase)
            self._state = S_READY
            self._unsaved = False
            self._error = ""
            self._warning = ""
            memory.set_ready(True)
        # config.toml を書く鍵は、この部品の鍵の外で取る（保護された設定の書き込みは、config.toml の鍵を持ったまま、書き戻しを呼ぶので、順番が逆にならないように）
        problem = self._remember(file)
        with self._lock:
            if problem:
                self._error = problem
            self._changed()
        return Outcome(True)

    def _write_spec(self, spec: FileSpec, reason: str, store: SecretStore | None) -> Path:
        """spec のとおりに、今の設定（メモリの置き場所・保管庫）から作った中身でファイルを書く。書いた場所を返す。"""
        return write_spec(self.paths, spec, reason, audit=self._audit, store=store, kdf=self._kdf, now=self._now)

    def _remember(self, file: Path) -> str:
        """前回のファイルの場所を config.toml に覚える。書けなくても使い続けられる（書けなかったときの文を返す。書けたら空）。"""
        self._last_file = str(file)
        try:
            save_storage(self.paths.config_file, STORAGE_FILE, str(file))
        except (ConfigError, OSError) as exc:
            return f"前回のファイルの場所を config.toml に書けませんでした（{exc}）。次の起動では、このファイルは自動では読まれません"
        return ""

    def _on_memory_change(self, keys: tuple[str, ...]) -> None:
        with self._lock:
            if self._mode != STORAGE_FILE:
                return
            if self._state == S_NO_TARGET:
                if not self._unsaved:
                    self._unsaved = True
                    self._changed()
                return
            target = self._target
            if self._state != S_READY or target is None:
                return
            if keys == ("secrets",) and bundles.KIND_PASSWORDS not in target.contents:
                return  # パスワードをファイルに入れない選びなら、保管庫の変化は書き戻さない
            self._write_back_now(REASON_CHANGE)

    def _write_back_now(self, reason: str) -> bool:
        target = self._target
        assert target is not None
        try:
            write_spec(self.paths, FileSpec(target.file, target.contents, target.passphrase, overwrite=True), reason,
                       audit=self._audit, store=self._secrets, kdf=self._kdf, now=self._now)
        except (TransferError, cpconf.CpconfError, bundles.BundleError, CredentialError) as exc:
            self._unsaved = True
            self._error = f"{target.file.name} へ書き戻せませんでした：{_problem(exc)}。変更はメモリに残しています"
            self._changed()
            return False
        was = (self._unsaved, self._error)
        self._unsaved, self._error = False, ""
        if was != (False, ""):
            self._changed()
        return True

    def retry(self) -> Outcome:
        """書き戻せなかったものを、もう一度書く。"""
        with self._lock:
            if self._mode != STORAGE_FILE or self._state != S_READY or self._target is None:
                return Outcome(False, "invalid_state", "書き戻し先がありません。先にファイルを作ってください")
            if self._write_back_now(REASON_RETRY):
                return Outcome(True)
            return Outcome(False, "write_error", self._error)

    # ---- 閉じる ----
    def omitted_kinds(self) -> tuple[str, ...]:
        """書き戻し先のファイルに入れていないが、メモリに中身がある種類（閉じると消える）。"""
        target = self._target
        if target is None:
            return ()
        omitted: list[str] = []
        try:
            for kind in bundles.ALL_KINDS:
                if kind in target.contents:
                    continue
                if kind == bundles.KIND_PASSWORDS:
                    store = self._memory_secrets()
                    if store is not None and store.count() > 0:
                        omitted.append(kind)
                    continue
                bundle, _ = current_bundle(self.paths, (kind,), None)
                if _bundle_has(bundle, kind):
                    omitted.append(kind)
        except TransferError:
            return tuple(omitted)
        return tuple(omitted)

    def closing(self) -> CloseReport | None:
        """閉じるときの扱い。②は最新の中身をもう一度書き出して知らせる。①③は ``None``（今のとおりすぐ閉じる）。"""
        with self._lock:
            if self._mode != STORAGE_FILE:
                return None
            if self._state in (S_NEEDS_PASSPHRASE, S_UNREADABLE, S_MISSING):
                return None  # まだ何も読んでいない・書いていない（起動の窓で選ぶ前に閉じた）。知らせることが無い
            if self._state != S_READY or self._target is None:
                return CloseReport(self._mode, False, CLOSE_FORGET_NO_TARGET)
            target = self._target
            if not self._write_back_now(REASON_CLOSE):
                return CloseReport(self._mode, False, f"{self._error}。{CLOSE_UNSAVED}", retry=True)
            message = CLOSE_SAVED.format(place=str(target.file))
            omitted = self.omitted_kinds()
            if omitted:
                labels = "・".join(bundles.KIND_LABELS[kind] for kind in omitted)
                message += f"。ファイルに入れていない種類（{labels}）は、閉じると消えます"
            return CloseReport(self._mode, True, message, str(target.file), str(target.file.parent), omitted=omitted)

    # ---- モードの切り替え（switch.py が使う） ----
    def adopt(self, mode: str, bundle: bundles.Bundle | None, target: WriteTarget | None) -> None:
        """①から②③へ切り替えた後、この起動の中で使い続ける（取り出した中身をメモリへ入れる）。②は ``target`` に書き戻す。"""
        with self._lock:
            self._mode = mode
            self._last_file = str(target.file) if target is not None else ""
            self._start_memory()
            if bundle is not None:
                with memory.muted():
                    self._fill_memory(self.paths, bundle, self._memory_secrets())
            self._ensure_serial_folder()
            self._target = target
            self._unsaved = False
            self._error = ""
            self._warning = ""
            self._state = S_READY if mode == STORAGE_FILE and target is not None else S_MEMORY
            memory.set_ready(True)
            self._changed()

    def to_memory_mode(self) -> None:
        """②から③へ：書き戻しをやめ、合言葉を捨てる（メモリの中身はそのまま使い続ける）。"""
        with self._lock:
            if self._listening:
                memory.remove_listener(self._on_memory_change)
                self._listening = False
            self._mode = STORAGE_MEMORY
            self._target = None
            self._last_file = ""
            self._unsaved = False
            self._error = ""
            self._warning = ""
            self._state = S_MEMORY
            memory.set_ready(True)
            self._changed()

    def to_file_mode(self, target: WriteTarget) -> None:
        """③から②へ：最初のファイルを書いた後、そのファイルへ書き戻す。"""
        with self._lock:
            self._mode = STORAGE_FILE
            self._target = target
            self._last_file = str(target.file)
            self._unsaved = False
            self._error = ""
            self._state = S_READY
            if not self._listening and self._write_back:
                memory.add_listener(self._on_memory_change)
                self._listening = True
            memory.set_ready(True)
            self._changed()

    def snapshot_bundle(self) -> bundles.Bundle:
        """メモリの中身（パスワードを含む）から作った、取り込みと同じ「中身」。②③から①へ戻すときに使う。"""
        kinds = bundles.ALL_KINDS
        bundle, _ = current_bundle(self.paths, kinds, self._memory_secrets())
        return bundle

    def finish_restore(self) -> None:
        """②③から①へ戻した後：メモリに置く登録を外し、保管庫を OS のものに戻す（記録と [storage] の書き換えは、呼び出し側が先に済ませる）。"""
        with self._lock:
            self.end()
            self._mode = STORAGE_PERSISTENT
            self._last_file = ""
            self._state = S_PERSISTENT
            self._warning = ""
            self._changed()


def bundle_is_empty(bundle: bundles.Bundle) -> bool:
    """パスワード以外の全部の種類が空か（空の中身は書き出さない）。"""
    return not any(_bundle_has(bundle, kind) for kind in bundles.DEFAULT_KINDS)


def _bundle_has(bundle: bundles.Bundle, kind: str) -> bool:
    if kind == bundles.KIND_DEVICES:
        # REQ-80：決まりをすべて「引き継ぐ」の「シリアル」フォルダだけの機器一覧は、中身が無いものとして扱う（空の設定を書き出させない）
        return bool(bundle.devices is not None and (bundle.devices.devices or bundle.devices.roots)
                    and not serial_folder.is_blank(bundle.devices))
    if kind == bundles.KIND_CREDENTIALS:
        return bool(bundle.credentials)
    if kind == bundles.KIND_COMMANDS:
        if bundle.commands:
            return True
        return False
    if kind == bundles.KIND_HOST_KEYS:
        return bool(bundle.host_keys and bundle.host_keys.get("hosts"))
    return False


def write_spec(paths: TransferPaths, spec: FileSpec, reason: str, *, audit: AuditLog | None, store: SecretStore | None,
               kdf: cpconf.KdfParams | None = None, now: Callable[[], datetime] | None = None,
               bundle: bundles.Bundle | None = None) -> Path:
    """今の設定（読み方は呼び出し側の状態に従う。``bundle`` を渡せば、それを使う）から、spec のとおりにファイルを書く。書いた場所を返す。

    監査ログ（``storage_file_written``。ファイルの名前・入れた種類・暗号化したか・理由）を、置き換える直前に書く。書けなければファイルは作らない。
    誤りは ``TransferError``（invalid_input・exists・config_error・keyring_unavailable・audit_error・write_error）。
    """
    file = with_extension(Path(spec.file))
    try:
        kinds = bundles.normalize_kinds(spec.contents)
    except bundles.BundleError as exc:
        raise TransferError("invalid_input", exc.message) from None
    if spec.passphrase is not None:
        try:
            cpconf.check_new_passphrase(spec.passphrase)
        except cpconf.CpconfError as exc:
            raise TransferError("invalid_input", exc.message) from None
    if file.exists() and not spec.overwrite:
        raise TransferError("exists", f"{file.name} は、もうあります。上書きするか、別の名前にしてください")
    if file.is_dir():
        raise TransferError("write_error", f"{file.name} はフォルダです。ファイルの名前を指定してください")
    if bundle is None:
        bundle, _ = current_bundle(paths, kinds, store)
    try:
        data = cpconf.encode(bundles.build_content(bundle), spec.passphrase, app_version=__version__,
                             now=now() if now is not None else None, kdf=kdf)
    except (cpconf.CpconfError, bundles.BundleError) as exc:
        raise TransferError("invalid_input", exc.message) from None

    def record() -> None:
        try:
            if audit is None:
                raise AuditError("not_configured", "監査ログの場所が決まっていません")
            audit.record("storage_file_written", file=file.name, contents=list(kinds), encrypted=spec.passphrase is not None,
                         reason=reason)
        except AuditError as exc:
            raise TransferError("audit_error", f"監査ログに書けないので、ファイルを書いていません（{exc}）") from None

    write_new_file(file, data, before_replace=record)
    return file


__all__ = [
    "CloseReport",
    "FileSpec",
    "MODE_LABELS",
    "Outcome",
    "StorageSession",
    "WriteTarget",
    "bundle_is_empty",
    "missing_warning",
    "write_spec",
]
