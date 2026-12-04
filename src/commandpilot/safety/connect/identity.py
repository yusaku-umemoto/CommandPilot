"""機器の資格情報を、つなぐときに使う処理のうち、画面と CLI が共有する部分（REQ-23・REQ-34。ADR-0027 決定1・2）。
もとは gui/credential_use.py にあった。画面側のファイルは、ここから引いて今までの名前でも使えるようにしている。

- **ユーザー名・鍵ファイル**：機器の欄が先、無ければ資格情報のもの（機器ごとの上書き）。踏み台の各段も同じ
- **SSH の認証の答え**：人に聞く関数のまとめ（`SshPrompts`）を包み、その段の資格情報にパスワードがあれば keyring から読んで返す。
  無い・読めないときは、``base``（画面は小さな窓。CLI は端末で伏せて聞く）に任せる。パスフレーズは、使う鍵ファイルが資格情報の鍵ファイルと同じで、
  パスフレーズが保存されているときだけ返す。keyboard-interactive には保存したパスワードを自動では答えない
- 資格情報の名前が一覧に無いときは、「資格情報『○○』がありません」と知らせ（``HopIdentity.notice``）、自動ログインせずに人に任せる

秘密は、keyring から読んで使うときだけ持つ。覚えない。例外の文・知らせに秘密は入れない。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from commandpilot.settings.credentials.book import (
    AUTH_KEY_FILE,
    TYPE_LOGIN,
    TYPE_PASSPHRASE,
    Credential,
    load_credentials,
)
from commandpilot.settings.credentials.naming import ref_key
from commandpilot.settings.devices.model import Device
from commandpilot.terminal.ssh_errors import StageInfo
from commandpilot.terminal.ssh_open import SshPrompts

# 名前と種類（login・ssh_key_passphrase・enable）から秘密を読む関数。無ければ None。保管庫が使えなければ例外
SecretReader = Callable[[str, str], "str | None"]
# 保管庫を読めなかったことを知らせる関数（文に秘密は入れない）
Notify = Callable[[str], None]


@dataclass(frozen=True)
class StageCredential:
    """SSH の1段（踏み台 → 機器の順）の資格情報。`name` が None なら、その段は資格情報を使わない。"""

    name: str | None = None
    key_file: str | None = None  # 資格情報が鍵ファイルの認証のときの、その鍵ファイルのパス


@dataclass(frozen=True)
class HopIdentity:
    """1台の機器（踏み台を含む）の、ユーザー名・鍵ファイル・資格情報。`notice` は資格情報が見つからなかったときの知らせ。"""

    username: str | None
    key_file: str | None
    stage: StageCredential
    credential: Credential | None
    notice: str | None = None


class CredentialLookup:
    """credentials.toml の一覧を、名前（大文字小文字を区別しない）で引く。"""

    def __init__(self, items: tuple[Credential, ...] = ()) -> None:
        self._items = {ref_key(item.name): item for item in items}

    @classmethod
    def load(cls, path: Path | None) -> CredentialLookup:
        """ファイルが無ければ空。読めない・形が違うときは `CredentialsFileError`。path が None なら空。"""
        return cls(load_credentials(path) if path is not None else ())

    def find(self, name: str | None) -> Credential | None:
        return self._items.get(ref_key(name)) if name else None


def identify_hop(device: Device, lookup: CredentialLookup) -> HopIdentity:
    """機器の欄が先、無ければ資格情報のものを使う（ユーザー名・鍵ファイル）。資格情報が一覧に無ければ知らせの文を添える。"""
    credential = lookup.find(device.credential)
    notice = None
    if device.credential and credential is None:
        notice = (f"認証情報「{device.credential}」がありません。{device.name} は自動ログインせず、手動で入力してもらいます"
                  "（認証情報の画面で作り直すか、機器の編集画面の認証情報の欄を修正してください）")
    cred_key_file = credential.key_file if credential is not None and credential.auth == AUTH_KEY_FILE else None
    username = device.username or (credential.username if credential is not None else None)
    key_file = device.key_file or cred_key_file
    stage = StageCredential(credential.name if credential is not None else None, cred_key_file)
    return HopIdentity(username, key_file, stage, credential, notice)


def _same_path(a: str, b: str) -> bool:
    try:
        return Path(a).expanduser() == Path(b).expanduser()
    except (RuntimeError, OSError):  # ホームのフォルダが引けないとき
        return a == b


def wrap_prompts(base: SshPrompts, stages: tuple[StageCredential, ...], read: SecretReader,
                 notify: Notify | None = None) -> SshPrompts:
    """人に聞く関数のまとめを包む。その段の資格情報から読めた秘密があれば、人に聞かずにそれを返す。無い・読めないときは `base` の
    関数（画面は今の小さな窓。CLI は端末で伏せて聞く）に任せる。keyboard-interactive は包まない（保存したパスワードを自動では答えない）。"""
    unavailable_told: set[str] = set()

    def stage_credential(stage: StageInfo) -> StageCredential | None:
        index = stage.index - 1
        return stages[index] if 0 <= index < len(stages) else None

    def read_or_none(name: str, secret_type: str) -> str | None:
        try:
            return read(name, secret_type)
        except Exception:  # noqa: BLE001 - 保管庫が使えない・ロックされている。例外の文は出さない（秘密が入りうる経路を作らない）
            if notify is not None and name not in unavailable_told:
                unavailable_told.add(name)
                notify(f"認証情報「{name}」を OS の認証情報ストアから読み取れませんでした。パスワードを入力してもらいます")
            return None

    def password(stage: StageInfo) -> str | None:
        found = stage_credential(stage)
        if found is not None and found.name is not None and found.key_file is None:
            value = read_or_none(found.name, TYPE_LOGIN)
            if value:
                return value
        return base.password(stage) if base.password is not None else None

    def passphrase(stage: StageInfo, key_path: str) -> str | None:
        found = stage_credential(stage)
        if (found is not None and found.name is not None and found.key_file is not None
                and _same_path(found.key_file, key_path)):
            value = read_or_none(found.name, TYPE_PASSPHRASE)
            if value:
                return value
        return base.passphrase(stage, key_path) if base.passphrase is not None else None

    return SshPrompts(password=password, passphrase=passphrase, keyboard_interactive=base.keyboard_interactive)
