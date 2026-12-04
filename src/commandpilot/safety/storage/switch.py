"""覚え方のモードの切り替え（REQ-33）。画面（gui/）と CLI（cli/config_cmd.py）が同じこの処理を使う。

- ``plan_switch``：今のモードと変えた先から、聞くこと（ファイルの欄が要るか・手元を消すかを聞くか）・消すことになるものの一覧・確かめの文を返す（何も書かない）
- ``switch_from_persistent``：①から②③へ。手元の設定（機器一覧・資格情報の一覧・登録コマンド・ホスト鍵の記録・保管庫の機器のパスワード）を読み、
  ②なら最初のファイルを書き、監査ログに「モードを変えた」を書き、config.toml の ``[storage]`` を書く。画面（この起動の中で使い続けるとき）は取り出したものを
  メモリへ入れる。「消す」を選んだときは、最後に手元のものを消す（残ったものは一覧で知らせる。切り替えは取り消さない）。消す前に、書き出すよう勧める
- ``switch_between_memory_modes``：②と③の間。②から③は書き戻しをやめて合言葉を捨てる。③から②は今のメモリの中身で最初のファイルを書く
- ②③から①へ戻す取り込みは、取り込みの中核を呼ぶ画面と CLI の今のファイルが行い、そのあとの記録と ``[storage]`` の書き換えを ``commit_mode`` が行う
  （この部品は取り込みの中核・保護された設定を書く口を import しない）

どの切り替えも、先に断る場合（同じモード・読めないファイル・保管庫が使えない・合言葉や場所の誤り）は何も変えない。監査ログに書けなければ、``[storage]`` は書かない。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from commandpilot.safety.audit import AuditError, AuditLog
from commandpilot.safety.storage.session import (
    MODE_LABELS,
    REASON_SWITCH,
    FileSpec,
    StorageSession,
    WriteTarget,
    write_spec,
)
from commandpilot.safety.transfer.common import TransferError, TransferPaths, current_bundle, with_extension
from commandpilot.settings.config import (
    STORAGE_FILE,
    STORAGE_MEMORY,
    STORAGE_MODES,
    STORAGE_PERSISTENT,
    ConfigError,
    save_storage,
)
from commandpilot.settings.credentials.book import CredentialError, CredentialsFileError, load_credentials
from commandpilot.settings.credentials.naming import credential_username
from commandpilot.settings.credentials.store import SecretStore
from commandpilot.settings.devices.store import DevicesFileError, load_devices
from commandpilot.settings.registered.store import RegisteredFileError, load_commands
from commandpilot.settings.storage import memory
from commandpilot.settings.transfer import bundle as bundles
from commandpilot.settings.transfer import cpconf
from commandpilot.terminal.known_hosts import KnownHostsError, load_known_hosts

EXPORT_ADVICE: Final = "消す前に、エクスポートしておくことをおすすめします（消すと、元には戻せません）。"
FORGET_CONFIRM: Final = "閉じると今の設定は消えます。よければ切り替えてください"
RESTORE_CONFIRM: Final = "今のメモリの中身を、このパソコンの設定フォルダへ戻して、「ローカルに保存」のモードに戻します"
# ADR-0028「結果・影響」の案内（パスワードを入れるかの選びに添える。チェックは先に入れない）
PASSWORD_ADVICE: Final = ("自分だけで使うファイルは、パスワードも入れて暗号化すると、起動のたびに入れ直さずに済みます。"
                          "複数の人で同じファイルを使うときは、パスワードを入れないでください。")


class SwitchError(Exception):
    """切り替えられない。``code`` は理由の種類、文は利用者向け（秘密・合言葉は入れない）。何も変えていないときは ``changed`` が偽。"""

    def __init__(self, code: str, message: str, changed: bool = False) -> None:
        self.code = code
        self.message = message
        self.changed = changed
        super().__init__(message)


@dataclass(frozen=True)
class LocalInventory:
    """手元に今ある設定（消すことになるもの）。件数と名前の数だけ（中身は出さない）。"""

    devices: int = 0
    folders: int = 0
    credentials: int = 0
    commands: int = 0
    host_keys: int = 0
    passwords: int | None = 0  # 保管庫に入っている機器のパスワードの数（保管庫を読めなければ None）
    backups: int = 0
    files: tuple[str, ...] = ()  # 手元にあるファイルの名前

    @property
    def empty(self) -> bool:
        return not (self.files or self.backups or self.passwords)

    def as_dict(self) -> dict[str, Any]:
        return {"devices": self.devices, "folders": self.folders, "credentials": self.credentials, "commands": self.commands,
                "host_keys": self.host_keys, "passwords": self.passwords, "backups": self.backups, "files": list(self.files),
                "empty": self.empty}

    def lines(self) -> list[str]:
        """消すものの一覧（画面・端末に出す文）。"""
        out = [f"機器 {self.devices} 台・フォルダ {self.folders}", f"認証情報 {self.credentials} 件",
               f"登録コマンド {self.commands} 件", f"SSH ホストキー（known_hosts） {self.host_keys} 件"]
        out.append("OS の認証情報ストアの機器のパスワード " + (f"{self.passwords} 件" if self.passwords is not None else "（OS の認証情報ストアを読めないので数えられません）"))
        out.append(f"設定のバックアップ（backup の .cpconf） {self.backups} 件")
        return out


@dataclass(frozen=True)
class SwitchPlan:
    before: str
    after: str
    needs_file: bool = False  # ②へ：ファイルの欄（場所・暗号化・合言葉・入れるもの）が要る
    asks_removal: bool = False  # ①から：手元を消すかを聞く
    restores: bool = False  # ②③から①へ：手元へ戻す
    inventory: LocalInventory | None = None
    confirm: str = ""
    advice: str = ""
    password_advice: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"before": self.before, "after": self.after, "before_label": MODE_LABELS[self.before],
                "after_label": MODE_LABELS[self.after], "needs_file": self.needs_file, "asks_removal": self.asks_removal,
                "restores": self.restores, "inventory": self.inventory.as_dict() if self.inventory is not None else None,
                "inventory_lines": self.inventory.lines() if self.inventory is not None else [], "confirm": self.confirm,
                "advice": self.advice, "password_advice": self.password_advice}


@dataclass(frozen=True)
class SwitchResult:
    before: str
    after: str
    file: str = ""
    removed: bool = False
    remaining: tuple[str, ...] = ()  # 消せなかったもの
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {"before": self.before, "after": self.after, "file": self.file, "removed": self.removed,
                "remaining": list(self.remaining), "notes": list(self.notes)}


# ---- 手元の設定を見る ----
def inventory(paths: TransferPaths, store: SecretStore | None) -> LocalInventory:
    """手元のファイル・保管庫を数える（「手元を見る」の印の中で読む）。読めないファイルがあれば ``SwitchError``。"""
    with memory.local_view():
        try:
            devices = load_devices(paths.devices_file)
            credentials = load_credentials(paths.credentials_file)
            commands = load_commands(paths.commands_file)
            host_keys = load_known_hosts(paths.known_hosts_file)
        except (DevicesFileError, CredentialsFileError, RegisteredFileError, KnownHostsError) as exc:
            raise SwitchError("config_error", f"ローカルの設定ファイルが読めないので、切り替えられません：{exc}") from None
        passwords: int | None = 0
        if credentials:
            if store is None:
                passwords = None
            else:
                try:
                    passwords = sum(1 for item in credentials for kind in bundles.SECRET_TYPES
                                    if store.get(credential_username(item.name, kind)) is not None)
                except (CredentialError, OSError):
                    passwords = None
        files = tuple(path.name for path in (paths.devices_file, paths.credentials_file, paths.commands_file, paths.known_hosts_file)
                      if path.exists())
        backups = len(_backup_files(paths))
    folder_count = len(list(devices.folder_paths()))
    return LocalInventory(len(devices.devices), folder_count, len(credentials), len(commands), len(host_keys.hosts), passwords, backups,
                          files)


def _backup_files(paths: TransferPaths) -> list[Path]:
    try:
        return sorted(item for item in paths.backup_dir.glob(f"*{cpconf.EXTENSION}") if item.is_file())
    except OSError:
        return []


# ---- 計画 ----
def check_mode(value: object) -> str:
    if not isinstance(value, str) or value not in STORAGE_MODES:
        raise SwitchError("invalid_input", f"モードは {'・'.join(STORAGE_MODES)} のどれかにしてください")
    return value


def plan_switch(session: StorageSession, after: object, *, store: SecretStore | None = None) -> SwitchPlan:
    """今のモードから ``after`` へ変えるときの計画（何も書かない）。同じモードなら ``SwitchError``（code は ``same_mode``）。"""
    target = check_mode(after)
    before = session.mode
    if before == target:
        raise SwitchError("same_mode", f"すでに「{MODE_LABELS[target]}」のモードです")
    if before == STORAGE_PERSISTENT:
        inv = inventory(session.paths, store if store is not None else session.os_store)
        return SwitchPlan(before, target, needs_file=target == STORAGE_FILE, asks_removal=True, inventory=inv,
                          confirm=f"ローカルの設定を「{MODE_LABELS[target]}」のモードへ移します。", advice=EXPORT_ADVICE,
                          password_advice=PASSWORD_ADVICE if target == STORAGE_FILE else "")
    if target == STORAGE_PERSISTENT:
        return SwitchPlan(before, target, restores=True, confirm=RESTORE_CONFIRM)
    if before == STORAGE_FILE:  # ②から③
        return SwitchPlan(before, target, confirm=FORGET_CONFIRM)
    return SwitchPlan(before, target, needs_file=True, password_advice=PASSWORD_ADVICE)  # ③から②


def commit_mode(paths: TransferPaths, audit: AuditLog | None, before: str, after: str, *, last_file: str = "",
                local_removed: bool = False, file: str | None = None) -> None:
    """モードを変えた記録を監査ログに書き、config.toml の ``[storage]`` を書く。監査ログに書けなければ ``[storage]`` は書かない（``SwitchError``）。"""
    try:
        if audit is None:
            raise AuditError("not_configured", "監査ログの場所が決まっていません")
        audit.record("storage_mode_changed", before=before, after=after, local_removed=local_removed, file=file)
    except AuditError as exc:
        raise SwitchError("audit_error", f"監査ログに書けないので、モードは変えていません（{exc}）") from None
    try:
        save_storage(paths.config_file, after, last_file)
    except ConfigError as exc:
        raise SwitchError("config_error", f"config.toml の [storage] を書けませんでした（{exc}）") from None
    except OSError as exc:
        raise SwitchError("write_error", f"config.toml を書けませんでした（{exc.strerror or type(exc).__name__}）") from None


# ---- ①から②③へ ----
def switch_from_persistent(session: StorageSession, after: object, *, spec: FileSpec | None = None, remove_local: bool = False,
                           in_process: bool = True, store: SecretStore | None = None) -> SwitchResult:
    """①から②③へ変える。``in_process`` が真（画面）のときは、取り出した中身を、この起動の中でメモリへ入れて使い続ける。偽（CLI）のときは
    config.toml の ``[storage]`` だけを変える（次に開いたときから効く）。②のときは ``spec`` が要る。"""
    target_mode = check_mode(after)
    if session.mode != STORAGE_PERSISTENT:
        raise SwitchError("invalid_state", "今のモードは「ローカルに保存」ではありません")
    if target_mode == STORAGE_PERSISTENT:
        raise SwitchError("same_mode", f"すでに「{MODE_LABELS[target_mode]}」のモードです")
    if target_mode == STORAGE_FILE and spec is None:
        raise SwitchError("invalid_input", "ファイルの場所・入れるもの・暗号化を選んでください")
    paths, audit = session.paths, session.audit
    os_store = store if store is not None else session.os_store
    full: bundles.Bundle | None = None
    if target_mode == STORAGE_FILE or in_process:
        try:
            with memory.local_view():
                full, _ = current_bundle(paths, bundles.ALL_KINDS, os_store)
        except TransferError as exc:
            raise SwitchError(exc.code, f"ローカルの設定を読めないので、切り替えていません：{exc.message}") from None
    file_name: str | None = None
    written: Path | None = None
    if target_mode == STORAGE_FILE:
        assert spec is not None and full is not None
        try:
            kinds = bundles.normalize_kinds(spec.contents)
            file_bundle, _ = _select(full, kinds)
            written = write_spec(paths, spec, REASON_SWITCH, audit=audit, store=None, kdf=session.kdf, now=session.now,
                                 bundle=file_bundle)
        except bundles.BundleError as exc:
            raise SwitchError("invalid_input", exc.message) from None
        except TransferError as exc:
            raise SwitchError(exc.code, exc.message) from None
        file_name = written.name
    try:
        commit_mode(paths, audit, STORAGE_PERSISTENT, target_mode, last_file=str(written) if written is not None else "",
                    local_removed=remove_local, file=file_name)
    except SwitchError as exc:
        note = f"（最初のファイル {written} は書いてあります）" if written is not None else ""
        raise SwitchError(exc.code, exc.message + note, changed=written is not None) from None
    if in_process:
        target = WriteTarget(written, bundles.normalize_kinds(spec.contents), spec.passphrase) if written is not None and spec else None
        session.adopt(target_mode, full, target)
    remaining: tuple[str, ...] = ()
    if remove_local:
        remaining = remove_local_settings(paths, os_store, full)
    return SwitchResult(STORAGE_PERSISTENT, target_mode, file_name or "", remove_local, remaining)


def _select(full: bundles.Bundle, kinds: tuple[str, ...]) -> tuple[bundles.Bundle, int]:
    """全部の中身から、入れる種類だけの中身にする。"""
    return bundles.Bundle(
        kinds,
        full.devices if bundles.KIND_DEVICES in kinds else None,
        full.credentials if bundles.KIND_CREDENTIALS in kinds else None,
        full.passwords if bundles.KIND_PASSWORDS in kinds else None,
        full.host_keys if bundles.KIND_HOST_KEYS in kinds else None,
        full.commands if bundles.KIND_COMMANDS in kinds else None), 0


def remove_local_settings(paths: TransferPaths, store: SecretStore | None, bundle: bundles.Bundle | None) -> tuple[str, ...]:
    """手元の設定を消す：4つのファイル・保管庫の資格情報ごとの3種類・設定の控え（backup の .cpconf）。消せなかったものの一覧を返す。"""
    remaining: list[str] = []
    with memory.local_view():
        names: list[str] = []
        if bundle is not None and bundle.credentials is not None:
            names = [item.name for item in bundle.credentials]
        else:
            try:
                names = [item.name for item in load_credentials(paths.credentials_file)]
            except CredentialError:
                remaining.append("OS の認証情報ストアの機器のパスワード（認証情報の一覧を読めないので、探せません）")
        if store is not None:
            for name in names:
                for kind in bundles.SECRET_TYPES:
                    try:
                        store.delete(credential_username(name, kind))
                    except (CredentialError, OSError):
                        remaining.append(f"OS の認証情報ストアの {name} の {kind}")
        for path in (paths.devices_file, paths.credentials_file, paths.commands_file, paths.known_hosts_file):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                remaining.append(path.name)
        for backup in _backup_files(paths):
            try:
                backup.unlink()
            except OSError:
                remaining.append(f"backup/{backup.name}")
        try:
            paths.backup_dir.rmdir()
        except OSError:
            pass
    return tuple(remaining)


# ---- ②と③の間 ----
def switch_between_memory_modes(session: StorageSession, after: object, *, spec: FileSpec | None = None) -> SwitchResult:
    """②から③：書き戻しをやめ、合言葉を捨てる。③から②：今のメモリの中身で最初のファイルを書く（``spec`` が要る）。この起動の中の切り替え（画面）。"""
    target_mode = check_mode(after)
    before = session.mode
    if before == target_mode:
        raise SwitchError("same_mode", f"すでに「{MODE_LABELS[target_mode]}」のモードです")
    if before == STORAGE_PERSISTENT or target_mode == STORAGE_PERSISTENT:
        raise SwitchError("invalid_state", "「ローカルに保存」との切り替えは、ここではできません")
    paths, audit = session.paths, session.audit
    if target_mode == STORAGE_MEMORY:
        commit_mode(paths, audit, before, target_mode, last_file="")
        session.to_memory_mode()
        return SwitchResult(before, target_mode)
    if spec is None:
        raise SwitchError("invalid_input", "ファイルの場所・入れるもの・暗号化を選んでください")
    try:
        written = write_spec(paths, spec, REASON_SWITCH, audit=audit, store=session.secrets,
                             kdf=session.kdf, now=session.now)
    except TransferError as exc:
        raise SwitchError(exc.code, exc.message) from None
    try:
        commit_mode(paths, audit, before, target_mode, last_file=str(written), file=written.name)
    except SwitchError as exc:
        raise SwitchError(exc.code, exc.message + f"（最初のファイル {written} は書いてあります）", changed=True) from None
    session.to_file_mode(WriteTarget(written, bundles.normalize_kinds(spec.contents), spec.passphrase))
    return SwitchResult(before, target_mode, written.name)


# ---- CLI：②③のときの設定だけ変える ----
def set_mode_only(paths: TransferPaths, audit: AuditLog | None, before: str, after: object, *, file: Path | None = None) -> SwitchResult:
    """CLI で、この起動の中に中身が無い切り替え（②から③・③から②・③から①）：config.toml の ``[storage]`` だけを変える。
    ②へ変えるときの ``file`` は、次の起動で読む前回のファイルの場所（絶対パス）。"""
    target_mode = check_mode(after)
    if before == target_mode:
        raise SwitchError("same_mode", f"すでに「{MODE_LABELS[target_mode]}」のモードです")
    last = ""
    name: str | None = None
    if target_mode == STORAGE_FILE:
        if file is None:
            raise SwitchError("invalid_input", "「指定したファイルに保存」へ変えるときは、使うファイルの場所を指定してください")
        place = with_extension(Path(file).expanduser())
        if not place.is_absolute():
            place = place.absolute()
        last, name = str(place), place.name
    commit_mode(paths, audit, before, target_mode, last_file=last, file=name)
    return SwitchResult(before, target_mode, name or "")


__all__ = [
    "EXPORT_ADVICE",
    "FORGET_CONFIRM",
    "LocalInventory",
    "PASSWORD_ADVICE",
    "RESTORE_CONFIRM",
    "SwitchError",
    "SwitchPlan",
    "SwitchResult",
    "check_mode",
    "commit_mode",
    "inventory",
    "plan_switch",
    "remove_local_settings",
    "set_mode_only",
    "switch_between_memory_modes",
    "switch_from_persistent",
]
