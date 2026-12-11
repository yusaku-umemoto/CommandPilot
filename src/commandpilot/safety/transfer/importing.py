"""設定の取り込み（REQ-32。ADR-0028 決定3）。画面（gui/bridge.py）と CLI（cli/config_cmd.py）が同じこの処理を使う。

**この取り込みの中核を import してよいのは、画面と cli/config_cmd.py だけ**（flows・parts・tools・pilot_call は import しない。tests/test_protected_rules.py が見張る）。
取り込みは保護された設定（フォルダの許可・必ず承認・ホスト鍵の自動許可・機器のフォルダ・聞く形）を変えるので、保護された設定を書く口（change.py）と、
ホスト鍵の記録を足す口（terminal/host_key_accept.py の ``add_imported_host_keys``）を使う。承認は、呼び出し側が人に確かめて ``confirmed`` で渡す
（CLI の引数・環境変数・依頼のファイルからは渡せない）。

流れ：

1. ``prepare_import``（何も書かない）：読んで、必要なら合言葉で解き、中身を確かめる。今の手元の設定と比べた「何が足される・変わる・消えるか」と、
   保護された設定の変化（change.py の計画）を作る。復号した中身（パスワードを含む）は、``PreparedImport`` の中のメモリにだけ持つ
2. ``apply_import``：（a）計画のときと今で設定のファイルが違えば断る （b）確認が要るのに ``confirmed`` でなければ断る （c）控えを1つ書く
   （書けなければ何も変えずに止める）（d）監査ログに ``config_imported`` を先に書く（書けなければ何も変えない）（e）機器一覧とフォルダの設定
   （change.py。監査ログに保護された設定の変更を先に書いてから書く）（f）資格情報の一覧とパスワード（g）登録コマンド（h）ホスト鍵の記録
   途中で失敗したら、どこまで変わったかと控えの場所を出す。送れたか不明のものを自動でやり直すことはしない

取り込みは「ファイルの中身で置き換える」。ただし、
- ファイルに入っていない種類は、手元のまま変えない
- ホスト鍵の記録だけは置き換えない：手元に無いホスト:ポートを足すだけで、手元と違う鍵は手元のまま残し（受け入れ直しは、機器の名前を打つ今の口）、
  手元にあってファイルに無い記録は消さない（ADR-0027 決定6）
- 登録コマンドを入れずに機器一覧だけ入れたファイルは、フォルダごとの登録コマンドを手元のまま残す
- パスワードの無い資格情報：名前（大文字・小文字は区別しない）・ユーザー名・認証の種類が手元と同じなら、手元の保管庫のパスワードを残す。違えば消す（違うユーザー名に古いパスワードを送らないため）
- 資格情報がひも付く今の機器の接続先（ホスト・ポート・接続の種類・踏み台・資格情報の参照）が変わるときは、必ず確認を通す（change.py の ``target_changes``）。
  手元のパスワードは資格情報の名前に付くので、接続先だけを差し替えたファイルで、手元のパスワードが知らない接続先へ送られないように
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from commandpilot import __version__
from commandpilot.safety.audit import AuditError, AuditLog
from commandpilot.safety.protected import change, describe
from commandpilot.safety.transfer.common import (
    BACKUP_DIR_NAME,
    TransferError,
    TransferPaths,
    current_bundle,
    read_limited,
    write_new_file,
)
from commandpilot.settings.credentials.book import (
    Credential,
    CredentialError,
    CredentialsFileError,
    check_credentials,
    check_secret,
    credentials_lock,
    load_credentials,
    save_credentials,
)
from commandpilot.settings.credentials.errors import KeyringUnavailable
from commandpilot.settings.credential_text import credential_text
from commandpilot.settings.credentials.naming import credential_username, ref_key
from commandpilot.settings.credentials.store import SecretStore
from commandpilot.settings.devices import model, serial_folder
from commandpilot.settings.devices.model import DeviceList
from commandpilot.settings.devices.store import DevicesFileError, load_devices
from commandpilot.settings.registered.model import RegisteredCommand, command_to_mapping
from commandpilot.settings.registered.store import RegisteredFileError, load_commands, save_commands
from commandpilot.settings.storage import memory
from commandpilot.settings.transfer import bundle as bundles
from commandpilot.settings.transfer import cpconf
from commandpilot.terminal.host_key_accept import add_imported_host_keys
from commandpilot.terminal.known_hosts import KnownHost, KnownHosts, KnownHostsError, known_hosts_from_data, load_known_hosts

SOURCE_IMPORT = "import"


# ---- 見る ----
@dataclass(frozen=True)
class NameDiff:
    """名前の並びの差（足される・変わる・消える）。"""

    added: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    unchanged: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {"added": list(self.added), "changed": list(self.changed), "removed": list(self.removed),
                "unchanged": self.unchanged}

    @property
    def empty(self) -> bool:
        return not (self.added or self.changed or self.removed)


@dataclass(frozen=True)
class HostKeyView:
    target: str
    fingerprint: str
    device: str | None = None
    local_fingerprint: str = ""  # 手元と違うとき、手元の指紋

    def as_dict(self) -> dict[str, Any]:
        return {"target": self.target, "fingerprint": self.fingerprint, "device": self.device,
                "local_fingerprint": self.local_fingerprint}


@dataclass(frozen=True)
class ImportPreview:
    """何が足される・変わる・消えるか。**秘密は入れない**（パスワードは件数だけ）。"""

    file_name: str
    encrypted: bool
    created: str
    app_version: str
    contents: tuple[str, ...]
    devices: NameDiff | None = None
    folders: NameDiff | None = None
    credentials: NameDiff | None = None
    commands: NameDiff | None = None
    folder_commands: tuple[tuple[str, NameDiff], ...] = ()
    host_keys_added: tuple[HostKeyView, ...] = ()
    host_keys_different: tuple[HostKeyView, ...] = ()
    host_keys_same: int = 0
    password_count: int | None = None  # パスワードを入れたファイルのとき、入っている秘密の数（値は出さない）
    needs_confirm: bool = False
    confirm: dict[str, Any] = field(default_factory=dict)  # 確認の窓・端末に出す中身（保護された設定の前後・警告）

    def as_dict(self) -> dict[str, Any]:
        def diff(value: NameDiff | None) -> dict[str, Any] | None:
            return value.as_dict() if value is not None else None

        return {
            "file": self.file_name, "encrypted": self.encrypted, "created": self.created, "app_version": self.app_version,
            "contents": list(self.contents), "devices": diff(self.devices), "folders": diff(self.folders),
            "credentials": diff(self.credentials), "commands": diff(self.commands),
            "folder_commands": [{"folder": name, **value.as_dict()} for name, value in self.folder_commands],
            "host_keys": {"added": [item.as_dict() for item in self.host_keys_added],
                          "different": [item.as_dict() for item in self.host_keys_different],
                          "same": self.host_keys_same},
            "password_count": self.password_count, "needs_confirm": self.needs_confirm, "confirm": self.confirm,
        }


@dataclass(frozen=True)
class PreparedImport:
    """見た結果。復号した中身（パスワードを含む）を持つので、使い終わったら捨てる（``repr`` に中身は出さない）。"""

    file_name: str
    encrypted: bool
    bundle: bundles.Bundle = field(repr=False)
    devices: DeviceList | None = field(repr=False)  # 取り込んだ後の機器一覧（登録コマンドを入れないときは、手元のフォルダの登録コマンドを残した形）
    host_keys: KnownHosts | None = field(repr=False)
    plan: change.ChangePlan | None = field(repr=False)
    digests: tuple[str, ...]
    preview: ImportPreview

    @property
    def needs_confirm(self) -> bool:
        return self.preview.needs_confirm


def inspect_file(path: Path) -> cpconf.Header:
    """ファイルの形と見出しだけを確かめる（合言葉を聞くかを決めるため。何も書かない）。"""
    raw = read_limited(path)
    try:
        return cpconf.inspect(raw)
    except cpconf.CpconfError as exc:
        raise TransferError(exc.code, exc.message) from None


def _diff(old: dict[str, Any], new: dict[str, Any]) -> NameDiff:
    """名前（比べる形）→ 中身 の2つの表の差。名前の表示は新しい側（消えるものは古い側）の書かれ方。"""
    added = tuple(sorted(key for key in new if key not in old))
    removed = tuple(sorted(key for key in old if key not in new))
    changed = tuple(sorted(key for key in new if key in old and old[key][1] != new[key][1]))
    return NameDiff(tuple(new[key][0] for key in added), tuple(new[key][0] for key in changed),
                    tuple(old[key][0] for key in removed), sum(1 for key in new if key in old) - len(changed))


def _table(items: list[tuple[str, str, Any]]) -> dict[str, Any]:
    return {key: (name, value) for key, name, value in items}


def _carry_folder_ai_shell(new: DeviceList, old: DeviceList) -> DeviceList:
    """REQ-63：ファイルに「常に承認」・AI のシェルの2つの設定があっても使わない。手元の値を、同じパスのフォルダに残す
    （手元に無いフォルダは既定＝何も覚えない・引き継ぐ）。他人が作ったファイルで、承認なしで送る範囲が広がらないようにする。"""
    roots = copy.deepcopy(new.roots)
    result = DeviceList(roots=roots, devices=list(new.devices))
    for path in result.folder_paths():
        folder, local = result.folder(path), old.folder(path)
        assert folder is not None
        folder.always_approve = local.always_approve if local is not None else ()
        folder.ai_shell_inherit_env = local.ai_shell_inherit_env if local is not None else model.INHERIT
        folder.ai_shell_load_rc = local.ai_shell_load_rc if local is not None else model.INHERIT
    return result


def _carry_folder_commands(new: DeviceList, old: DeviceList) -> DeviceList:
    """登録コマンドを入れないファイルのとき：フォルダごとの登録コマンドは、手元のまま残す（同じパスのフォルダだけ）。"""
    roots = copy.deepcopy(new.roots)
    result = DeviceList(roots=roots, devices=list(new.devices))
    for path in result.folder_paths():
        folder, local = result.folder(path), old.folder(path)
        assert folder is not None
        folder.commands = local.commands if local is not None else ()
    return result


def _load_local(paths: TransferPaths) -> tuple[DeviceList, tuple[Credential, ...], tuple[RegisteredCommand, ...], KnownHosts]:
    try:
        return (load_devices(paths.devices_file), load_credentials(paths.credentials_file), load_commands(paths.commands_file),
                load_known_hosts(paths.known_hosts_file))
    except (DevicesFileError, CredentialsFileError, RegisteredFileError, KnownHostsError) as exc:
        raise TransferError("config_error", f"ローカルの設定ファイルが読めないので、インポートできません：{exc}") from None


def confirm_view(plan: change.ChangePlan) -> dict[str, Any]:
    """確認の窓・端末に出す、保護された設定の前後・警告（今の確認の窓と同じ中身）。
    接続先が変わる機器は ``targets``（機器ごとの前後）と ``target_warning`` に入れ、今の画面・CLI がそのまま出せるよう、
    「下がる項目」（``lowerings``）の先頭にも同じ中身を1件入れる。"""
    targets = [describe.target_change_view(t.device, t.credential, t.rows) for t in plan.target_changes]
    return {
        "items": [describe.item_view(i.place, i.setting, i.before, i.after) for i in plan.items],
        "lowerings": ([describe.target_change_lowering(targets).as_dict()] if targets else [])
        + [describe.describe(item).as_dict() for item in plan.lowerings],
        "targets": targets,
        "target_warning": describe.TARGET_CHANGE_WARNING if targets else "",
        "moves": [describe.move_view(m.device, m.old_folder, m.new_folder, m.before, m.after) for m in plan.moves],
        "move_note": describe.MOVE_NOTE if plan.moves else "",
        "prompts": [describe.prompt_view(p.device, p.before.username, p.after.username, p.before.password, p.after.password)
                    for p in plan.prompt_adds],
        "prompt_warning": describe.LOGIN_PROMPT_WARNING if plan.prompt_adds else "",
    }


def prepare_import(paths: TransferPaths, file: Path, passphrase: str | None) -> PreparedImport:
    """_prepare_import に、Python の再帰の上限に当たったとき（深すぎる入れ子など。中身を確かめる処理が先に断るが、念のため）の理由づけを足したもの。"""
    try:
        return _prepare_import(paths, file, passphrase)
    except RecursionError:
        raise TransferError("invalid_file", "ファイルの入れ子が深すぎて読めません。壊れているか、設定のファイルではありません。何も変えていません") from None


def _prepare_import(paths: TransferPaths, file: Path, passphrase: str | None) -> PreparedImport:
    """ファイルを読み、中身を確かめ、何が変わるかを作る（**何も書かない**）。

    誤りは ``TransferError``：read_error・too_large・invalid_file・unsupported（形・版が違う）・passphrase_required（暗号化されているのに合言葉が無い）・
    wrong_passphrase（合言葉が違うか、壊れている・書き換えられている。区別できない）・config_error（手元の設定が読めない）・
    audit_error（監査ログの鎖が切れている）。どれも、何も変えない。
    """
    file = Path(file)
    raw = read_limited(file)
    try:
        header, content = cpconf.decode(raw, passphrase)
        bundle = bundles.parse_content(content)
    except cpconf.CpconfError as exc:
        raise TransferError(exc.code, exc.message) from None
    except bundles.BundleError as exc:
        raise TransferError("invalid_file", exc.message) from None
    del content, raw
    return prepare_from_bundle(paths, file.name, header, bundle)


def prepare_from_bundle(paths: TransferPaths, file_name: str, header: cpconf.Header, bundle: bundles.Bundle) -> PreparedImport:
    """読んで確かめた中身（``Bundle``）から、何が変わるかを作る（**何も書かない**）。ファイルから取り込むときの後半と同じ。
    モード②③から①へ戻すとき（REQ-33）は、メモリの中身から作った ``Bundle`` を、「手元を見る」の印の中で、手元と比べる。"""
    host_keys: KnownHosts | None = None
    if bundle.host_keys is not None:
        try:
            host_keys = known_hosts_from_data(bundle.host_keys, "設定ファイルの SSH ホストキー（known_hosts）")
        except KnownHostsError as exc:
            raise TransferError("invalid_file", str(exc)) from None
    old_devices, old_credentials, old_commands, local_keys = _load_local(paths)
    digests = paths.digests()

    new_devices = bundle.devices
    if new_devices is not None and bundles.KIND_COMMANDS not in bundle.contents:
        new_devices = _carry_folder_commands(new_devices, old_devices)
    if new_devices is not None:
        new_devices = _carry_folder_ai_shell(new_devices, old_devices)
        new_devices = serial_folder.with_serial_folder(new_devices)  # REQ-80：「シリアル」フォルダが無ければ作り直す（決まりはすべて「引き継ぐ」）

    plan: change.ChangePlan | None = None
    devices_diff = folders_diff = folder_commands_diff = None
    folder_commands: list[tuple[str, NameDiff]] = []
    if new_devices is not None:
        try:
            plan = change.plan_import(paths.protected, new_devices)
        except change.ChangeError as exc:
            raise TransferError(exc.code, exc.message) from None
        devices_diff = _diff(
            _table([(model.name_key(d.name), d.name, d) for d in old_devices.devices]),
            _table([(model.name_key(d.name), d.name, d) for d in new_devices.devices]))
        folders_diff = _diff(
            _table([(model.folder_text(p), model.folder_text(p), 1) for p in old_devices.folder_paths()]),
            _table([(model.folder_text(p), model.folder_text(p), 1) for p in new_devices.folder_paths()]))
        if bundles.KIND_COMMANDS in bundle.contents:
            for path in new_devices.folder_paths():
                folder, local = new_devices.folder(path), old_devices.folder(path)
                assert folder is not None
                before = local.commands if local is not None else ()
                if before == folder.commands:
                    continue
                folder_commands.append((model.folder_text(path), _diff(
                    _table([(model.name_key(c.name), c.name, command_to_mapping(c)) for c in before]),
                    _table([(model.name_key(c.name), c.name, command_to_mapping(c)) for c in folder.commands]))))
    credentials_diff = commands_diff = None
    if bundle.credentials is not None:
        credentials_diff = _diff(
            _table([(ref_key(c.name), c.name, c) for c in old_credentials]),
            _table([(ref_key(c.name), c.name, c) for c in bundle.credentials]))
    if bundle.commands is not None:
        commands_diff = _diff(
            _table([(model.name_key(c.name), c.name, command_to_mapping(c)) for c in old_commands]),
            _table([(model.name_key(c.name), c.name, command_to_mapping(c)) for c in bundle.commands]))
    added_keys: list[HostKeyView] = []
    different_keys: list[HostKeyView] = []
    same = 0
    if host_keys is not None:
        for target, record in host_keys.hosts.items():
            have = local_keys.get(target)
            if have is None:
                added_keys.append(HostKeyView(target, record.fingerprint, record.device))
            elif (have.key_type, have.key_base64) == (record.key_type, record.key_base64):
                same += 1
            else:
                different_keys.append(HostKeyView(target, record.fingerprint, record.device, have.fingerprint))
    password_count = (sum(1 for entry in bundle.passwords.values() for value in entry.values() if value is not None)
                      if bundle.passwords is not None else None)
    needs_confirm = bool(added_keys) or (plan is not None and plan.needs_confirm)
    preview = ImportPreview(
        file_name=file_name, encrypted=header.encrypted, created=header.created.isoformat(), app_version=header.app_version,
        contents=bundle.contents, devices=devices_diff, folders=folders_diff, credentials=credentials_diff,
        commands=commands_diff, folder_commands=tuple(folder_commands), host_keys_added=tuple(added_keys),
        host_keys_different=tuple(different_keys), host_keys_same=same, password_count=password_count,
        needs_confirm=needs_confirm, confirm=confirm_view(plan) if plan is not None else {})
    return PreparedImport(file_name, header.encrypted, bundle, new_devices, host_keys, plan, digests, preview)


# ---- 取り込む ----
@dataclass(frozen=True)
class MissingPassword:
    name: str
    missing: tuple[str, ...]  # login・enable

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "missing": list(self.missing)}


@dataclass(frozen=True)
class ImportOutcome:
    """取り込んだ結果。パスワードの無い資格情報と、鍵が違うので手元のまま残したホスト鍵の一覧を知らせる。"""

    backup: Path | None  # モード②③（REQ-33）では控えを残さないので None
    steps: tuple[str, ...]
    missing_passwords: tuple[MissingPassword, ...] = ()
    passwords_unchecked: bool = False  # 保管庫が使えず、パスワードの有無を確かめられなかった
    host_keys_added: int = 0
    host_keys_different: tuple[HostKeyView, ...] = ()
    protected_items: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {"backup": self.backup.name if self.backup is not None else "",
                "backup_path": str(self.backup) if self.backup is not None else "", "steps": list(self.steps),
                "missing_passwords": [item.as_dict() for item in self.missing_passwords],
                "passwords_unchecked": self.passwords_unchecked, "host_keys_added": self.host_keys_added,
                "host_keys_different": [item.as_dict() for item in self.host_keys_different],
                "protected_items": self.protected_items}


STEP_BACKUP = "backup"
STEP_DEVICES = "devices"
STEP_CREDENTIALS = "credentials"
STEP_COMMANDS = "commands"
STEP_HOST_KEYS = "host_keys"
STEP_LABELS = {STEP_BACKUP: "バックアップ", STEP_DEVICES: "機器一覧とフォルダの設定", STEP_CREDENTIALS: "認証情報とパスワード",
               STEP_COMMANDS: "登録コマンド", STEP_HOST_KEYS: "SSH ホストキー（known_hosts）"}


def write_backup(paths: TransferPaths, *, now: datetime | None = None) -> Path:
    """今の手元の設定（機器一覧・資格情報の一覧・登録コマンド・ホスト鍵の記録）を、暗号化せず、パスワードを入れずに、
    設定のフォルダの ``backup/config-日時.cpconf`` に書く。取り込みでそのまま戻せる形。古い控えは自動では消さない。"""
    moment = now if now is not None else datetime.now().astimezone()
    kinds = (bundles.KIND_DEVICES, bundles.KIND_CREDENTIALS, bundles.KIND_HOST_KEYS, bundles.KIND_COMMANDS)
    bundle, _ = current_bundle(paths, kinds)
    try:
        data = cpconf.encode(bundles.build_content(bundle), None, app_version=__version__, now=moment)
    except (cpconf.CpconfError, bundles.BundleError) as exc:
        raise TransferError("backup_failed", f"バックアップを作れません：{exc.message}") from None
    stem = f"config-{moment.strftime('%Y%m%d-%H%M%S')}"
    target = paths.backup_dir / f"{stem}{cpconf.EXTENSION}"
    counter = 2
    while target.exists():
        target = paths.backup_dir / f"{stem}-{counter}{cpconf.EXTENSION}"
        counter += 1
    try:
        paths.backup_dir.mkdir(parents=True, exist_ok=True)
        write_new_file(target, data)
    except OSError as exc:
        raise TransferError("backup_failed", f"バックアップを書けません（{exc.strerror or type(exc).__name__}）。何も変えていません") from None
    except TransferError as exc:
        raise TransferError("backup_failed", f"バックアップを書けません：{exc.message}。何も変えていません") from None
    return target


def apply_import(paths: TransferPaths, prepared: PreparedImport, *, audit: AuditLog, store: SecretStore, confirmed: bool,
                 now: datetime | None = None, keep_backup: bool = True) -> ImportOutcome:
    """見た結果を取り込む。``confirmed`` は、呼び出し側が人に確かめたか（確認が要るのに偽なら ``confirm_required`` で断る）。

    先に断る場合（stale・confirm_required・backup_failed・audit_error）は、何も変えていない。途中で失敗したら ``TransferError`` の
    ``progress`` に変わった所、``backup`` に控えの場所を入れる（元に戻すときは、控えを取り込む）。

    ``keep_backup`` が偽のとき（モード②③。REQ-33）は、控えを手元に残さない（手元に書かない）。メモリへの書き込みの知らせは、最後に1回にまとめる。
    """
    with memory.batch():
        return _apply_import(paths, prepared, audit=audit, store=store, confirmed=confirmed, now=now, keep_backup=keep_backup)


def _apply_import(paths: TransferPaths, prepared: PreparedImport, *, audit: AuditLog, store: SecretStore, confirmed: bool,
                  now: datetime | None, keep_backup: bool) -> ImportOutcome:
    if paths.digests() != prepared.digests:
        raise TransferError("stale", "設定のファイルが、中身を見たあとに変わりました。もう一度、中身を見るところからやり直してください")
    if prepared.needs_confirm and not confirmed:
        raise TransferError("confirm_required", "確認していないので、インポートできません")
    bundle = prepared.bundle
    if bundle.credentials is not None:  # 書き始める前に、入れる値をすべて確かめる（途中で値の誤りに当たって、半分だけ変わらないように）
        try:
            _check_credential_values(bundle)
        except CredentialError as exc:
            raise TransferError("invalid_file", f"{credential_text(str(exc))}。何も変えていません") from None
    backup: Path | None = write_backup(paths, now=now) if keep_backup else None
    backup_note = f"バックアップ：{backup}（元に戻すときは、バックアップをインポートしてください）" if backup is not None else "（このモードではバックアップをローカルに残しません）"
    try:
        audit.record("config_imported", file=prepared.file_name, contents=list(bundle.contents),
                     encrypted=prepared.encrypted, backup=backup.name if backup is not None else None)
    except AuditError as exc:
        raise TransferError("audit_error", f"監査ログに書けないので、何も変えていません（{exc}）。{backup_note}",
                            backup=str(backup) if backup is not None else "") from None
    done: list[str] = [STEP_BACKUP] if backup is not None else []
    protected_items = 0

    def fail(code: str, message: str, partial: str = "", note: str = "") -> TransferError:
        """途中の失敗。partial は、途中まで進んだ段（全部は終わっていないが、変わった所がある）。"""
        steps = (*done, partial) if partial else tuple(done)
        labels = "・".join(STEP_LABELS[step] + ("（途中まで）" if step == partial else "") for step in steps) or "なし"
        return TransferError(code, f"{message}。ここまで変わったところ：{labels}。{note}{backup_note}",
                             steps, str(backup) if backup is not None else "")

    if prepared.devices is not None and prepared.plan is not None:
        try:
            applied = change.apply_plan(paths.protected, prepared.plan, audit)
        except change.ChangeError as exc:
            raise fail(exc.code, exc.message) from None
        except Exception as exc:  # noqa: BLE001 - 想定外の誤りも、どこまで変わったかと控えの場所を出す道に通す（文に値は入れない）
            raise fail("write_error", _unexpected(exc), STEP_DEVICES) from None
        protected_items = applied.items
        done.append(STEP_DEVICES)
    if bundle.credentials is not None:
        try:
            _apply_credentials(paths, bundle, store)
        except (CredentialError, KeyringUnavailable) as exc:
            # 保管庫の秘密は、消された・上書きされたものがあるかもしれない（控えにはパスワードが入っていない）ので、そのことも知らせる
            raise fail("keyring_unavailable" if isinstance(exc, KeyringUnavailable) else "write_error", credential_text(str(exc)), STEP_CREDENTIALS,
                       SECRETS_NOTE) from None
        except Exception as exc:  # noqa: BLE001 - 想定外の誤り（文に値・秘密は入れない。例外の種類の名前だけ）
            raise fail("write_error", _unexpected(exc), STEP_CREDENTIALS, SECRETS_NOTE) from None
        done.append(STEP_CREDENTIALS)
    if bundle.commands is not None:
        try:
            save_commands(paths.commands_file, bundle.commands)
        except RegisteredFileError as exc:
            raise fail("write_error", str(exc)) from None
        except Exception as exc:  # noqa: BLE001
            raise fail("write_error", _unexpected(exc), STEP_COMMANDS) from None
        done.append(STEP_COMMANDS)
    added = 0
    different: tuple[HostKeyView, ...] = ()
    if prepared.host_keys is not None:
        def record(item: KnownHost) -> None:
            audit.record("host_key_accepted", target=item.target, key_type=item.key_type, fingerprint=item.fingerprint,
                         device=item.device, source=SOURCE_IMPORT)

        try:
            result = add_imported_host_keys(paths.known_hosts_file, prepared.host_keys.hosts, audit=record)
        except (KnownHostsError, AuditError) as exc:
            raise fail("write_error", str(exc), STEP_HOST_KEYS, "SSH ホストキー（known_hosts）は、監査ログに書けた分だけ足してあります。") from None
        except Exception as exc:  # noqa: BLE001
            raise fail("write_error", _unexpected(exc), STEP_HOST_KEYS, "SSH ホストキー（known_hosts）は、監査ログに書けた分だけ足してあります。") from None
        added = len(result.added)
        different = tuple(HostKeyView(local.target, file.fingerprint, file.device, local.fingerprint)
                          for local, file in result.different)
        done.append(STEP_HOST_KEYS)
    missing, unchecked = (_missing_passwords(bundle.credentials, store) if bundle.credentials is not None else ((), False))
    return ImportOutcome(backup, tuple(done), missing, unchecked, added, different, protected_items)


SECRETS_NOTE = ("OS の認証情報ストアのパスワードは、消えた・書き換わったものがあるかもしれません（バックアップにはパスワードが入っていないので、バックアップでは戻りません。"
                "認証情報の画面で確認してください）。")


def _unexpected(exc: BaseException) -> str:
    """想定外の誤りの文。例外の文には値（パスワードの一部など）が入りうるので、種類の名前だけを出す。"""
    return f"想定外の誤りで止まりました（{type(exc).__name__}）"


def _check_credential_values(bundle: bundles.Bundle) -> None:
    """保管庫と一覧を変え始める前に、入れる値をすべて確かめる（一覧の形・名前の重なり・ファイルに書けるか・秘密の値）。
    誤りは ``CredentialError``（まだ何も変えていない）。"""
    assert bundle.credentials is not None
    check_credentials(bundle.credentials)
    for entry in (bundle.passwords or {}).values():
        for kind, value in entry.items():
            if value is not None:
                check_secret(value, allow_empty=True)


def _apply_credentials(paths: TransferPaths, bundle: bundles.Bundle, store: SecretStore) -> None:
    """``_apply_credentials_locked`` を、資格情報の一覧の鍵（``credentials_lock``）の中で、値を確かめてから呼ぶ。"""
    _check_credential_values(bundle)
    with credentials_lock(paths.credentials_file):
        _apply_credentials_locked(paths, bundle, store)


def _apply_credentials_locked(paths: TransferPaths, bundle: bundles.Bundle, store: SecretStore) -> None:
    """資格情報の一覧と保管庫のパスワードを、ファイルの中身にそろえる。

    名前は、ほかと同じ ``ref_key``（大文字・小文字を区別しない）で照らす（REQ-93）。書き方だけが違い（``Admin`` → ``admin``）、ユーザー名と
    認証の種類が同じなら、保存してある秘密を新しい書き方に引き継ぐ。

    順番：引き継ぐ秘密を読む（読めなければ、まだ何も変えていない）→ 新しい名前・別人になった名前の古い秘密を消す → 同じ人の秘密を入れる →
    一覧を書く → 新しい人の秘密を入れる（一覧を書けなかったときに、前のユーザー名へ別人のパスワードを付けない）→ 古い書き方・一覧から消えた資格情報の秘密を消す → 古い書き方を消したときに、入れた値が一緒に消えていないかを確かめ、
    消えていれば入れ直す（保管庫が大文字・小文字を区別しない場合）。
    """
    assert bundle.credentials is not None
    local = {ref_key(item.name): item for item in load_credentials(paths.credentials_file)}
    new_keys = {ref_key(item.name) for item in bundle.credentials}
    secret_types = bundles.SECRET_TYPES

    def delete(name: str, kinds: tuple[str, ...] = secret_types) -> None:
        for kind in kinds:
            store.delete(credential_username(name, kind))

    def put(username: str, value: str) -> None:
        if value == "":
            store.set_empty(username)
        else:
            store.set(username, value)

    def same_login(have: Credential | None, item: Credential) -> bool:
        return have is not None and (have.username, have.auth) == (item.username, item.auth)

    values: dict[str, str] = {}  # 入れる秘密（保管庫の名前 → 値）
    changed: set[str] = set()  # そのうち、一覧を書いてから入れるもの（新しい名前・別人になった名前の秘密）
    respelled: list[tuple[str, str]] = []  # 書き方だけが変わる（古い書き方, 新しい書き方）
    for item in bundle.credentials:
        entry = (bundle.passwords or {}).get(item.name, {})
        have = local.get(ref_key(item.name))
        if have is not None and have.name != item.name:
            respelled.append((have.name, item.name))
        for kind in secret_types:
            value = entry.get(kind)
            if value is None and have is not None and have.name != item.name and same_login(have, item) and (kind != "enable" or item.has_enable):
                value = store.get(credential_username(have.name, kind))
                if value is None:
                    delete(item.name, (kind,))  # 引き継ぐ値が無い：新しい書き方の名前に前の残りがあっても、使わない
            if value is not None:
                values[credential_username(item.name, kind)] = value
                if not same_login(have, item):
                    changed.add(credential_username(item.name, kind))
    for item in bundle.credentials:
        have = local.get(ref_key(item.name))
        if not same_login(have, item):
            delete(item.name)  # 新しい名前・別人になった名前：古い秘密を残さない
            if have is not None and have.name != item.name:
                delete(have.name)
    for username, value in values.items():
        if username not in changed:
            put(username, value)
    save_credentials(paths.credentials_file, bundle.credentials)
    for username in changed:
        put(username, values[username])
    for key, have in local.items():
        if key not in new_keys:
            delete(have.name)
    for item in bundle.credentials:
        if not item.has_enable:
            delete(item.name, ("enable",))
    for old_name, new_name in respelled:
        kept = {username: values[username] for username in (credential_username(new_name, kind) for kind in secret_types) if username in values}
        try:
            delete(old_name)
            for username, value in kept.items():
                if store.get(username) != value:
                    put(username, value)
        except Exception:
            for username, value in kept.items():  # 途中で失敗した：古い書き方と一緒に消えたかもしれないので、入れ直してから失敗を伝える
                put(username, value)
            raise


def _missing_passwords(credentials: tuple[Credential, ...], store: SecretStore) -> tuple[tuple[MissingPassword, ...], bool]:
    """取り込んだ後に、保管庫にパスワードが無い資格情報（パスワードで認証するもののログイン・特権のパスワードがあるはずのもの）。"""
    missing: list[MissingPassword] = []
    try:
        for item in credentials:
            lacks: list[str] = []
            if item.auth == "password" and store.get(credential_username(item.name, "login")) is None:
                lacks.append("login")
            if item.has_enable and store.get(credential_username(item.name, "enable")) is None:
                lacks.append("enable")
            if lacks:
                missing.append(MissingPassword(item.name, tuple(lacks)))
    except (KeyringUnavailable, CredentialError):
        return (), True
    return tuple(missing), False


__all__ = [
    "BACKUP_DIR_NAME",
    "ImportOutcome",
    "ImportPreview",
    "MissingPassword",
    "NameDiff",
    "PreparedImport",
    "TransferError",
    "apply_import",
    "confirm_view",
    "inspect_file",
    "prepare_import",
    "write_backup",
]
