"""設定の書き出し・取り込み（REQ-32）のテストの共通の道具。値はすべて架空。keyring はメモリ（conftest の memory_keyring）。

``Home``：1台のパソコンの設定（設定のフォルダ・データのフォルダ・監査ログ・保管庫）。``fill`` で、機器・フォルダの設定・資格情報・パスワード・
登録コマンド・ホスト鍵の記録を入れる。2台目の ``Home`` に取り込めば「別のパソコンで取り込む」になる。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from commandpilot.safety.audit import AuditLog
from commandpilot.safety.protected.guard import ProtectedPaths
from commandpilot.safety.transfer.common import TransferPaths
from commandpilot.settings.credentials.book import Credential, save_credentials
from commandpilot.settings.credentials.naming import credential_username
from commandpilot.settings.credentials.store import SecretStore
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import INHERIT, DeviceList, Folder, LoginPrompts
from commandpilot.settings.registered.model import RegisteredCommand
from commandpilot.settings.registered.store import save_commands
from commandpilot.settings.transfer.cpconf import KdfParams
from commandpilot.terminal.host_key_accept import _write as write_known_hosts
from commandpilot.terminal.known_hosts import KnownHost, KnownHosts
from commandpilot.terminal.link import host_key_info_from_pkey
from tests.protected_support import ID_A, World, make_device
from tests.terminal.fake_ssh_hosts import make_key

FAST_KDF = KdfParams(n=2**4, r=8, p=1)  # テストを速くする scrypt の強さ（本番の既定は 2^17・8・1）
PASSPHRASE = "fake-pass-phrase-1"
LOGIN_SECRET = "Fake-Login-Secret-7"
ENABLE_SECRET = "Fake-Enable-Secret-8"
PHRASE_SECRET = "Fake-Key-Phrase-9"
JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 17, 9, 0, 0, tzinfo=JST)


_KEYS: dict[tuple[str, str], object] = {}


def make_record(target: str, kind: str = "ed25519", device: str | None = None) -> KnownHost:
    """ホスト鍵の記録。同じホスト:ポートと鍵の種類なら、どの Home でも同じ鍵（別の鍵にしたいときは種類を変える）。"""
    key = _KEYS.setdefault((target, kind), make_key(kind))
    info = host_key_info_from_pkey(key)  # type: ignore[arg-type]
    return KnownHost(target=target, key_type=info.key_type, key_base64=info.key_base64, fingerprint=info.fingerprint,
                     accepted_at=NOW, device=device)


class Home:
    """1台のパソコンの設定。"""

    def __init__(self, root: Path, *, cli: bool = False) -> None:
        """cli が真なら、CLI が COMMANDPILOT_DATA=<root> で使う置き場所（設定のフォルダ = root、データ = root/data）と、CLI の保管庫（service CommandPilot-dev）。"""
        self.root = root
        self.world = World(root)
        if cli:
            self.world.settings_dir = root
            self.world.config_file = root / "config.toml"
            self.world.devices_file = root / "devices.json"
            self.world.audit_file = root / "data" / "audit" / "audit.jsonl"
            self.world.paths = ProtectedPaths(self.world.config_file, self.world.devices_file, self.world.audit_file)
        # パソコンごとに別の保管庫（同じメモリの keyring の中の別の service）
        self.store = SecretStore("CommandPilot-dev" if cli else f"CommandPilot-test-{root.name}")
        self.known_hosts_file = root / "data" / "known_hosts.json"
        self.credentials_file = self.world.settings_dir / "credentials.toml"
        self.commands_file = self.world.settings_dir / "commands.toml"
        self.paths = TransferPaths(self.world.config_file, self.world.devices_file, self.credentials_file, self.commands_file,
                                   self.known_hosts_file, self.world.audit_file, self.world.settings_dir / "backup")

    # ---- 入れる ----
    def fill(self, *, confirm: bool = True) -> Home:
        """機器3台・フォルダの設定・資格情報2つ（パスワードあり）・登録コマンド（全体とフォルダ）・ホスト鍵2件を入れる。"""
        devices = self.world.write_devices(sample_devices_with_settings())
        del devices
        save_credentials(self.credentials_file, (
            Credential("lab-cred", "admin", "password", None, True),
            Credential("key-cred", "ops", "key_file", "~/keys/id_ed25519", False)))
        self.store.set(credential_username("lab-cred", "login"), LOGIN_SECRET)
        self.store.set(credential_username("lab-cred", "enable"), ENABLE_SECRET)
        self.store.set(credential_username("key-cred", "ssh_key_passphrase"), PHRASE_SECRET)
        save_commands(self.commands_file, (RegisteredCommand("版を見る", "show version\n"),
                                           RegisteredCommand("時刻", "show clock\n")))
        self.write_known_hosts(make_record("192.0.2.11:22", device="core1"), make_record("198.51.100.5:22", "ecdsa", "osaka1"))
        if confirm:
            self.world.confirm_everything()
        return self

    def write_known_hosts(self, *records: KnownHost) -> None:
        write_known_hosts(self.known_hosts_file, KnownHosts({r.target: r for r in records}))

    def known_hosts(self) -> dict[str, dict]:
        if not self.known_hosts_file.exists():
            return {}
        return json.loads(self.known_hosts_file.read_text("utf-8"))["hosts"]

    # ---- 見る ----
    def audit(self, entrance: str = "cli") -> AuditLog:
        return AuditLog(self.world.audit_file, entrance=entrance)

    def secrets(self) -> dict[str, str | None]:
        names = ("lab-cred", "key-cred", "other")
        return {credential_username(n, k): self.store.get(credential_username(n, k))
                for n in names for k in ("login", "enable", "ssh_key_passphrase")
                if self.store.get(credential_username(n, k)) is not None}

    def snapshot(self) -> dict[str, bytes | None]:
        """設定のファイルと監査ログと保管庫の中身（変わっていないことを確かめる）。"""
        files = (self.paths.config_file, self.paths.devices_file, self.credentials_file, self.commands_file,
                 self.known_hosts_file, self.paths.audit_file)
        data: dict[str, bytes | None] = {path.name: path.read_bytes() if path.exists() else None for path in files}
        data["secrets"] = json.dumps(self.secrets(), sort_keys=True).encode()
        backup = self.paths.backup_dir
        data["backups"] = json.dumps(sorted(p.name for p in backup.glob("*"))).encode() if backup.exists() else b"[]"
        return data


def write_deep_file(path: Path, depth: int, *, with_commands: bool) -> Path:
    """フォルダが ``depth`` 段に入れ子になった、暗号化しない設定のファイル（人から受け取る悪意のある・壊れたファイルの例）。"""
    from commandpilot.settings.transfer import cpconf

    folder: dict = {"name": "f0", "llm_profiles": "inherit", "folders": [],
                    "must_approve": dict.fromkeys(model.MUST_APPROVE_ITEMS, INHERIT)}
    for level in range(1, depth):
        folder = {"name": f"f{level}", "llm_profiles": "inherit", "folders": [folder],
                  "must_approve": dict.fromkeys(model.MUST_APPROVE_ITEMS, INHERIT)}
    content: dict = {"schema_version": 1, "contents": ["devices", "commands"] if with_commands else ["devices"],
                     "devices": {"schema_version": "1", "folders": [folder], "devices": []}}
    if with_commands:
        content["commands"] = []
    path.write_bytes(cpconf.encode(content, None, app_version="0.0.1", now=NOW))
    return path


def sample_devices_with_settings() -> DeviceList:
    """東京 > 本社 > コア・支社、大阪。東京の「危険」は承認しない・本社は LLM p1 を許可・大阪は自動許可。機器3台（core1 は資格情報つき）。
    本社に登録コマンド・支社に聞く形を持たせる。"""
    core = Folder("コア")
    hq = Folder("本社", children=[core], llm_profiles=model.LlmPermission(model.LIST_MODE, (ID_A,)),
                commands=(RegisteredCommand("本社の確認", "show ip route\n"),))
    branch = Folder("支社", login_prompts=LoginPrompts(("login name:",), ("secret word:",)))
    tokyo = Folder("東京", children=[hq, branch], must_approve={**dict.fromkeys(model.MUST_APPROVE_ITEMS, INHERIT),
                                                                  model.APPROVE_DANGEROUS: False})
    osaka = Folder("大阪", host_key_auto_accept=True)
    return DeviceList(roots=[tokyo, osaka], devices=[
        make_device("core1", ("東京", "本社", "コア"), host="192.0.2.11", credential="lab-cred"),
        make_device("hq1", ("東京", "本社"), host="192.0.2.12"),
        make_device("osaka1", ("大阪",), host="198.51.100.5", login_prompts=LoginPrompts(("user:",), ())),
    ])
