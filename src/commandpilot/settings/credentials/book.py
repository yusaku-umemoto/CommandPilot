"""名前を付けた資格情報の一覧（credentials.toml）と、秘密を keyring に置く中心の処理（REQ-23。ADR-0027 決定1）。

- 一覧（名前・ユーザー名・認証の種類・鍵ファイルのパス・特権のパスワードを持つか）は設定のフォルダの ``credentials.toml``。
  **秘密（パスワード・パスフレーズ・特権のパスワード）はファイルに書かず、keyring にだけ置く**
- keyring の項目は ``cred/<名前>/login``（ログインのパスワード）・``ssh_key_passphrase``（鍵のパスフレーズ。任意）・
  ``enable``（特権のパスワード。任意）。service は ``CommandPilot``（開発・テストは ``CommandPilot-dev``）
- 画面と CLI は同じこの処理を使う。秘密は受け取ったら keyring に渡すだけで、覚えない。一覧・返り値・例外の文・repr に秘密を入れない
- 足す：keyring に先に書き、あとでファイルに書く（ファイルに書けなければ keyring の分を消して戻す）
- 名前を直す：新しい名前で keyring に書く → credentials.toml → devices.json の参照 → 古い名前を keyring から消す。
  途中で失敗したら、書いた分をできる範囲で戻し、どこまで変わったかを知らせる。古い名前を消せなかったら、残ったことを知らせる
- 消す：まず使っている機器の名前を返す（呼ぶ側が人に確かめる）。keyring を消してからファイルから外す。keyring を消せなければファイルは変えない
- credentials.toml の読み→直し→書き（足す・直す・入れ直す・消す・設定の取り込み）は、``credentials_lock`` の中で行う（画面と CLI が同時に書いても、
  片方の変更を消さないため）
- 表示のためだけに鍵を読まない（REQ-69）：保存・置き換え・削除のとき、保管庫の層（settings/storage/indexed_secrets.py）が
  秘密でない控え（settings/secret_index.py）を書く。``secret_states`` は控えだけを見る。鍵を読むのは、使うとき・``check``（確かめる）だけ
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import tomllib
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from commandpilot.settings import file_lock
from commandpilot.settings.credentials.errors import CredentialError, KeyringUnavailable, SecretValueRejected
from commandpilot.settings.credentials.naming import check_ref, credential_username, ref_key
from commandpilot.settings.credentials.store import EMPTY_PASSWORD_MARK, SecretStore
from commandpilot.settings.devices.jumps import JumpError, jump_chain
from commandpilot.settings.devices.model import Device, DeviceList
from commandpilot.settings.devices.store import DevicesFileError, load_devices, save_devices
from commandpilot.settings.paths import Locations
from commandpilot.settings.secret_index import SecretIndex
from commandpilot.settings.storage import memory
from commandpilot.settings.storage.indexed_secrets import MISSING, SAVED, IndexedSecretStore
from commandpilot.settings.storage.memory_secrets import mark_missing, mark_saved, stored_state

CREDENTIALS_NAME: Final = "credentials.toml"
SCHEMA_VERSION: Final = "1"

AUTH_PASSWORD: Final = "password"
AUTH_KEY_FILE: Final = "key_file"
AUTH_KINDS: Final = (AUTH_PASSWORD, AUTH_KEY_FILE)
AUTH_LABELS: Final = {AUTH_PASSWORD: "パスワード", AUTH_KEY_FILE: "秘密鍵ファイル"}

TYPE_LOGIN: Final = "login"
TYPE_PASSPHRASE: Final = "ssh_key_passphrase"
TYPE_ENABLE: Final = "enable"
SECRET_TYPES: Final = (TYPE_LOGIN, TYPE_PASSPHRASE, TYPE_ENABLE)

MAX_SECRET_CHARS: Final = 1024
# 制御文字（改行・タブを含む）と行の区切りの文字。対になっていないサロゲート（U+D800〜DFFF）も断る（UTF-8 で書けず、
# 保存の途中で UnicodeEncodeError になるため。Python の文字は対になったサロゲートを持たないので、この範囲の文字はどれも対になっていない）
_CONTROL: Final = re.compile("[\\x00-\\x1f\\x7f-\\x9f\\u2028\\u2029\\ud800-\\udfff]")
LOCK_NAME: Final = ".credentials.lock"  # credentials.toml の読み→直し→書きを、画面と CLI の間でも順番にするロックのファイル（隣に置く）
_PROCESS_LOCK = threading.RLock()
_LOCK_DEPTH = threading.local()  # このスレッドが credentials_lock を持っている深さ

_TOP_KEYS: Final = {"schema_version", "credential"}
_ITEM_KEYS: Final = {"name", "username", "auth", "key_file", "has_enable"}
_ITEM_REQUIRED: Final = {"name", "username", "auth", "has_enable"}


class CredentialsFileError(CredentialError):
    """credentials.toml が読めない・書けない・形が違う。文は場所だけで、ファイルの中の値は入れない。"""


class CredentialsInputError(CredentialError):
    """入力の誤り（名前・ユーザー名・種類・重なり・無い名前など）。文に秘密は入れない。"""


@dataclass(frozen=True)
class Credential:
    """一覧の1件。秘密は持たない。"""

    name: str
    username: str
    auth: str  # password か key_file
    key_file: str | None = None
    has_enable: bool = False


@dataclass(frozen=True)
class RenameResult:
    """名前を直した結果。`leftover` は消せずに残った古い keyring の項目の名前（秘密の値ではない）。"""

    credential: Credential
    devices_updated: tuple[str, ...] = ()
    leftover: tuple[str, ...] = ()
    notes: tuple[str, ...] = field(default_factory=tuple)


def credentials_path(locations: Locations) -> Path:
    """credentials.toml の場所（設定のフォルダの直下。フォルダは作らない）。"""
    return locations.settings_dir / CREDENTIALS_NAME


# ---------------------------------------------------------------- 値の確かめ
def _has_control(text: str) -> bool:
    return _CONTROL.search(text) is not None


def check_secret(value: object, *, allow_empty: bool = False) -> str:
    """秘密の値の確かめ：1〜1024文字、改行・タブ・制御文字・対になっていないサロゲートは不可。パスワードなしの印（store.py の
    ``EMPTY_PASSWORD_MARK``）と同じ文字も不可（保管庫から読むと空のパスワードに化けるため。コードは ``reserved``）。
    `SecretValueRejected`（検査のコードだけ。値は入れない）。"""
    if not isinstance(value, str):
        raise SecretValueRejected(("not_text",))
    errors: list[str] = []
    if not value and not allow_empty:
        errors.append("empty")
    if len(value) > MAX_SECRET_CHARS:
        errors.append("too_large")
    if _has_control(value):
        errors.append("forbidden_char")
    if value == EMPTY_PASSWORD_MARK:
        errors.append("reserved")
    if errors:
        raise SecretValueRejected(errors)
    return value


def check_username(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CredentialsInputError("ユーザー名は空にできません")
    name = value.strip()
    if _has_control(name):
        raise CredentialsInputError("ユーザー名に制御文字・使えない文字は使えません")
    return name


def check_key_file_path(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CredentialsInputError("秘密鍵ファイルのパスは空にできません")
    path = value.strip()
    if _has_control(path):
        raise CredentialsInputError("秘密鍵ファイルのパスに制御文字・使えない文字は使えません")
    return path


def _check_name(name: object) -> str:
    try:
        return check_ref(name)
    except ValueError as exc:
        raise CredentialsInputError(str(exc)) from None


def _check_credential(item: Credential) -> Credential:
    name = _check_name(item.name)
    username = check_username(item.username)
    if item.auth not in AUTH_KINDS:
        raise CredentialsInputError("認証の種類は password か key_file にしてください")
    if item.auth == AUTH_KEY_FILE:
        key_file: str | None = check_key_file_path(item.key_file)
    elif item.key_file is not None:
        raise CredentialsInputError("秘密鍵ファイルのパスは、認証方式が「秘密鍵ファイル」のときだけ登録できます")
    else:
        key_file = None
    if type(item.has_enable) is not bool:
        raise CredentialsInputError("enable パスワードの有無は真偽にしてください")
    return Credential(name, username, item.auth, key_file, item.has_enable)


# ---------------------------------------------------------------- 読む・書く（credentials.toml）
def load_credentials(path: Path) -> tuple[Credential, ...]:
    """credentials.toml を読む。ファイルが無ければ空。読めない・形が違うときは `CredentialsFileError`（文は場所だけ）。"""
    if memory.is_placed(path):  # モード②③（REQ-33）：メモリの置き場所
        raw = memory.read(path)
        if raw is None:
            return ()
    else:
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            return ()
        except OSError as exc:
            raise CredentialsFileError(f"{path}: 読めません（{exc.strerror or type(exc).__name__}）") from None
    try:
        data = tomllib.loads(raw.decode("utf-8-sig"))
    except UnicodeDecodeError:
        raise CredentialsFileError(f"{path}: UTF-8 の文字として読めません") from None
    except tomllib.TOMLDecodeError:
        raise CredentialsFileError(f"{path}: TOML として読めません") from None
    return _from_data(data, path)


def _fail(path: Path, where: str, message: str) -> CredentialsFileError:
    return CredentialsFileError(f"{path}: {where} {message}")


def _from_data(data: dict[str, Any], path: Path) -> tuple[Credential, ...]:
    for key in data:
        if key not in _TOP_KEYS:
            raise _fail(path, key, "は知らない項目です")
    version = data.get("schema_version")
    if not isinstance(version, str) or version != SCHEMA_VERSION:
        raise CredentialsFileError(f'{path}: schema_version は文字の "{SCHEMA_VERSION}" にしてください')
    items = data.get("credential", [])
    if not isinstance(items, list):
        raise _fail(path, "credential", "は [[credential]] の並びにしてください")
    result: list[Credential] = []
    seen: set[str] = set()
    for index, item in enumerate(items):
        where = f"credential[{index}]"
        if not isinstance(item, dict):
            raise _fail(path, where, "は表にしてください")
        for key in item:
            if key not in _ITEM_KEYS:
                raise _fail(path, f"{where}.{key}", "は知らない項目です")
        for key in sorted(_ITEM_REQUIRED - set(item)):
            raise _fail(path, f"{where}.{key}", "がありません")
        for key in ("name", "username", "auth"):
            if not isinstance(item[key], str):
                raise _fail(path, f"{where}.{key}", "は文字にしてください")
        if type(item["has_enable"]) is not bool:
            raise _fail(path, f"{where}.has_enable", "は true か false にしてください")
        key_file = item.get("key_file")
        if key_file is not None and not isinstance(key_file, str):
            raise _fail(path, f"{where}.key_file", "は文字にしてください")
        try:
            credential = _check_credential(
                Credential(item["name"], item["username"], item["auth"], key_file, item["has_enable"]))
        except CredentialsInputError as exc:
            raise _fail(path, where, f"{exc}") from None
        if credential.name != item["name"]:
            raise _fail(path, f"{where}.name", "は NFKC にそろえた形で書いてください")
        key = ref_key(credential.name)
        if key in seen:
            raise _fail(path, f"{where}.name", "が前の認証情報と同じです（大文字小文字は区別しません）")
        seen.add(key)
        result.append(credential)
    return tuple(result)


def credentials_from_items(items: Any, label: str) -> tuple[Credential, ...]:
    """資格情報の一覧（``credential_to_data`` の並び）を確かめて読む（設定の書き出しファイルの中身。REQ-32）。
    credentials.toml の読み込みと同じ確かめ。誤りの文の場所には ``label`` を使う。"""
    return _from_data({"schema_version": SCHEMA_VERSION, "credential": items}, Path(label))


def credential_to_data(item: Credential) -> dict[str, Any]:
    """一覧の1件を、書き出しファイルに入れる辞書にする。秘密は入っていない。"""
    return {"name": item.name, "username": item.username, "auth": item.auth, "key_file": item.key_file,
            "has_enable": item.has_enable}


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def render_credentials(items: Iterable[Credential]) -> str:
    """credentials.toml の中身。秘密は入っていない。"""
    lines = [f'schema_version = "{SCHEMA_VERSION}"']
    for item in items:
        lines += ["", "[[credential]]", f"name = {_toml_string(item.name)}", f"username = {_toml_string(item.username)}",
                  f"auth = {_toml_string(item.auth)}"]
        if item.key_file is not None:
            lines.append(f"key_file = {_toml_string(item.key_file)}")
        lines.append(f"has_enable = {'true' if item.has_enable else 'false'}")
    return "\n".join(lines) + "\n"


def check_credentials(items: Iterable[Credential]) -> tuple[Credential, ...]:
    """一覧を書く前の確かめ（何も書かない）：1件ずつの確かめ・名前の重なり・UTF-8 で書けるか。誤りは ``CredentialsInputError``。
    設定の取り込みは、保管庫と一覧を変え始める前にこれを呼び、途中で値の誤りに当たらないようにする。"""
    checked = tuple(_check_credential(item) for item in items)
    keys = [ref_key(item.name) for item in checked]
    if len(set(keys)) != len(keys):
        raise CredentialsInputError("同じ名前の認証情報があります（大文字小文字は区別しません）")
    try:
        render_credentials(checked).encode("utf-8")
    except UnicodeEncodeError:
        raise CredentialsInputError("認証情報の一覧に、ファイルに書けない文字があります") from None
    return checked


def _write_target(path: Path) -> Path:
    """書き戻す先。利用者が置いたシンボリックリンクなら、リンクを普通のファイルで置き換えずに、リンクの先（実体）へ書く。"""
    return Path(os.path.realpath(path)) if path.is_symlink() else path


@contextmanager
def credentials_lock(path: Path) -> Iterator[None]:
    """credentials.toml の読み→直し→書きを順番にする鍵（同じプロセスの鍵と、隣の ``.credentials.lock`` のファイルの鍵）。
    画面と CLI が同時に足す・消すときに、片方の書き込みがもう片方を上書きしないため。モード②③（メモリの置き場所）と、
    フォルダが無い・ロックのファイルを開けないときは、プロセスの鍵だけを取る。"""
    with _PROCESS_LOCK:
        if getattr(_LOCK_DEPTH, "depth", 0) > 0:  # 入れ子：このスレッドがもう持っている（ファイルの鍵を掛け直すと、同じプロセスの中で待ち続ける）
            _LOCK_DEPTH.depth += 1
            try:
                yield
            finally:
                _LOCK_DEPTH.depth -= 1
            return
        handle = None
        if not memory.is_placed(path) and path.parent.is_dir():
            try:
                handle = open(path.parent / LOCK_NAME, "ab")  # noqa: SIM115 - 下で閉じる
            except OSError:
                handle = None
        try:
            locked = False
            if handle is not None:
                try:
                    file_lock.lock(handle)
                    locked = True
                except OSError:
                    locked = False
            _LOCK_DEPTH.depth = 1
            try:
                yield
            finally:
                _LOCK_DEPTH.depth = 0
                if locked and handle is not None:
                    file_lock.unlock(handle)
        finally:
            if handle is not None:
                handle.close()


def save_credentials(path: Path, items: Iterable[Credential]) -> None:
    """一覧を credentials.toml に書く。同じフォルダの一時ファイルに書いて fsync し、置き換える。"""
    checked = check_credentials(items)
    text = render_credentials(checked)
    tmp_name: str | None = None
    try:
        if memory.is_placed(path):
            memory.write(path, text.encode("utf-8"))
            return
        target = _write_target(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except OSError as exc:
        if tmp_name is not None:
            Path(tmp_name).unlink(missing_ok=True)
        raise CredentialsFileError(f"{path}: 書けません（{exc.strerror or type(exc).__name__}）") from None
    except BaseException:
        if tmp_name is not None:
            Path(tmp_name).unlink(missing_ok=True)
        raise


# ---------------------------------------------------------------- 中心の処理
class CredentialBook:
    """資格情報の一覧と keyring の秘密を扱う。画面と CLI が同じものを使う。"""

    def __init__(self, credentials_file: Path, devices_file: Path | None = None, store: SecretStore | None = None) -> None:
        self._file = credentials_file
        self._devices_file = devices_file
        # 控えは credentials.toml と同じフォルダの secret-index.json（REQ-69。表示のために鍵を読まないため）
        self._store = store if store is not None else IndexedSecretStore(index=SecretIndex.beside(credentials_file))

    @classmethod
    def for_locations(cls, locations: Locations, store: SecretStore | None = None) -> CredentialBook:
        from commandpilot.settings.devices.store import devices_path

        if store is None:
            store = IndexedSecretStore(index=SecretIndex.in_dir(locations.settings_dir))
        return cls(credentials_path(locations), devices_path(locations), store)

    # ------------------------------------------------ 読む
    def list(self) -> tuple[Credential, ...]:
        """一覧（秘密を含まない）。"""
        return load_credentials(self._file)

    def get(self, name: str) -> Credential | None:
        key = ref_key(name) if isinstance(name, str) else ""
        return next((c for c in self.list() if ref_key(c.name) == key), None)

    def devices_using(self, name: str) -> tuple[str, ...]:
        """この名前を使っている機器の名前（機器一覧の「資格情報」の欄が同じ名前）。機器一覧を読めないときは空（読めなかったことを
        知りたいときは `devices_using_report` を使う。消す前の確かめは必ずそちら）。"""
        return self.devices_using_report(name)[0]

    def devices_using_report(self, name: str) -> tuple[tuple[str, ...], str | None]:
        """使っている機器の名前と、確かめられなかったときの文。機器一覧（devices.json）が読めないときは、機器の名前は空で、
        「使っている機器を確かめられません」の文を返す（「使っている機器はない」と見せない）。文は場所だけで、中の値は入れない。"""
        if self._devices_file is None:
            return (), None
        key = ref_key(name)
        try:
            devices = load_devices(self._devices_file)
        except DevicesFileError as exc:
            return (), f"機器一覧を読めないので、使っている機器を確認できません（{exc}）"
        return tuple(d.name for d in devices.devices if d.credential is not None and ref_key(d.credential) == key), None

    # ------------------------------------------------ 表示のための状態（鍵を読まない。REQ-69）
    @staticmethod
    def secret_types_of(item: Credential) -> tuple[str, ...]:
        """この資格情報に当てはまる秘密の種類。パスワード認証はログインのパスワード、鍵ファイルはパスフレーズ。
        特権のパスワードは ``has_enable`` が真のときだけ。"""
        base = TYPE_LOGIN if item.auth == AUTH_PASSWORD else TYPE_PASSPHRASE
        return (base, TYPE_ENABLE) if item.has_enable else (base,)

    def secret_states(self, name: str) -> dict[str, str]:
        """当てはまる種類ごとの状態（saved・missing・unknown）。**OS の保管庫は読まない**（控えだけを見る。控えが無ければ unknown）。
        メモリだけのモードの保管庫は、メモリを読む（OS の確認は出ない）。"""
        item = self.get(name)
        if item is None:
            raise CredentialsInputError("その名前の認証情報がありません")
        return self.secret_states_of(item)

    def secret_states_of(self, item: Credential) -> dict[str, str]:
        """secret_states の、一覧の1件（list() が返した物）を渡す形。一覧のファイルを読み直さない（一覧を作るときは、こちらを使う）。"""
        return {secret_type: stored_state(self._store, credential_username(item.name, secret_type))
                for secret_type in self.secret_types_of(item)}

    def check(self, name: str) -> dict[str, str]:
        """「確かめる」：この1つの資格情報の、当てはまる種類だけを OS の保管庫から読み、状態（saved・missing）を返す。
        読んだ結果は、保管庫の層が控えに残す。秘密の値は返さない。保管庫が使えなければ `KeyringUnavailable`。"""
        item = self.get(name)
        if item is None:
            raise CredentialsInputError("その名前の認証情報がありません")
        states: dict[str, str] = {}
        for secret_type in self.secret_types_of(item):
            value = self._store.get(credential_username(item.name, secret_type))
            states[secret_type] = SAVED if value is not None else MISSING
        return states

    # ------------------------------------------------ 秘密を読む（使うときだけ。覚えない）
    def _stored_name(self, name: str) -> str:
        """保管庫を引くときの名前。機器の欄は大文字・小文字が一覧と違ってもよい（``Admin`` と ``admin`` は同じ資格情報）が、
        保管庫の項目は一覧の綴りで作るので、一覧にあればその綴りに直す。一覧に無い・読めないときは、確かめた名前のまま。"""
        ref = _check_name(name)
        try:
            item = self.get(ref)
        except CredentialsFileError:
            return ref
        return item.name if item is not None else ref

    def read_secret(self, name: str, secret_type: str) -> str | None:
        """keyring から読む。無ければ None。keyring が使えなければ `KeyringUnavailable`。"""
        if secret_type not in SECRET_TYPES:
            raise ValueError(f"秘密の種類が違う: {secret_type!r}")
        return self._store.get(credential_username(self._stored_name(name), secret_type))

    def known_secrets(self, name: str) -> tuple[str, ...]:
        """伏せ字に渡す既知の秘密（パスワード・パスフレーズ・特権のパスワードのうち、あるもの）。読めなければ読めた分だけ。"""
        found: list[str] = []
        try:
            ref = self._stored_name(name)
        except CredentialsInputError:
            return ()
        for secret_type in SECRET_TYPES:
            try:
                value = self._store.get(credential_username(ref, secret_type))
            except KeyringUnavailable:
                continue
            if value:
                found.append(value)
        return tuple(found)

    def known_secrets_for_device(self, devices: DeviceList, device: Device) -> tuple[str, ...]:
        """機器の既知の秘密（機器と、踏み台の各段の資格情報の分）。重なりは除く。"""
        names: list[str] = []
        try:
            hops: tuple[Device, ...] = (*jump_chain(devices, device), device)
        except JumpError:
            hops = (device,)
        for hop in hops:  # 大文字・小文字だけが違う参照は同じ資格情報（ref_key でそろえる。綴りは known_secrets が一覧に直す）
            if hop.credential is not None and all(ref_key(hop.credential) != ref_key(name) for name in names):
                names.append(hop.credential)
        secrets: list[str] = []
        for name in names:
            for value in self.known_secrets(name):
                if value not in secrets:
                    secrets.append(value)
        return tuple(secrets)

    # ------------------------------------------------ 足す
    def add(self, name: str, username: str, auth: str, secret: str | None, *, key_file: str | None = None,
            enable: str | None = None, no_password: bool = False) -> Credential:
        """資格情報を足す（``credentials_lock`` の中で ``_add``）。"""
        with credentials_lock(self._file):
            return self._add(name, username, auth, secret, key_file=key_file, enable=enable, no_password=no_password)

    def _add(self, name: str, username: str, auth: str, secret: str | None, *, key_file: str | None = None,
             enable: str | None = None, no_password: bool = False) -> Credential:
        """資格情報を足す。`secret` は password ならログインのパスワード（必須）、key_file ならパスフレーズ（無ければ None）。
        `enable` は特権のパスワード（無ければ None）。keyring に先に書き、あとでファイルに書く。
        `no_password` が真なら、パスワードなし（Enter だけでログインする機器。Si-R の admin など）として保存する（password のときだけ。
        `secret` は空か None。打ち忘れの空と分けるため、空のパスワードはこの印があるときだけ受け付ける。決定者 2026-12-09）。"""
        item = _check_credential(Credential(name, username, auth, key_file, enable is not None))
        existing = self.list()
        if any(ref_key(c.name) == ref_key(item.name) for c in existing):
            raise CredentialsInputError("同じ名前の認証情報がもうあります（大文字小文字は区別しません）")
        writes: list[tuple[str, str]] = []
        if no_password:
            if auth != AUTH_PASSWORD or secret:
                raise CredentialsInputError("パスワードなしにできるのは、認証方式がパスワードで、パスワードの欄が空のときだけです")
            writes.append((TYPE_LOGIN, EMPTY_PASSWORD_MARK))
        elif auth == AUTH_PASSWORD:
            writes.append((TYPE_LOGIN, check_secret(secret)))
        elif secret is not None:
            writes.append((TYPE_PASSPHRASE, check_secret(secret)))
        if enable is not None:
            writes.append((TYPE_ENABLE, check_secret(enable)))
        written: list[str] = []
        try:
            for secret_type, value in writes:
                username_key = credential_username(item.name, secret_type)
                self._store.set(username_key, value)
                written.append(username_key)
            save_credentials(self._file, (*existing, item))
        except BaseException:
            self._delete_quietly(written)
            raise
        # 設定のフォルダが、鍵を書いた時点ではまだ無かったとき（初めての保存）に控えが書けていないので、ファイルを書いた今、保存した分を控えに書く
        for _secret_type, _ in writes:
            mark_saved(self._store, credential_username(item.name, _secret_type))
        # 書かなかった種類（パスフレーズなし・特権なし）は「未設定」と控えに書く（鍵は読まない）
        written_types = {t for t, _ in writes}
        for secret_type in ((TYPE_PASSPHRASE,) if auth == AUTH_KEY_FILE else ()) + (TYPE_ENABLE,):
            if secret_type not in written_types:
                mark_missing(self._store, credential_username(item.name, secret_type))
        return item

    # ------------------------------------------------ 直す
    def update(self, name: str, *, new_name: str | None = None, username: str | None = None,
               key_file: str | None = None) -> RenameResult:
        """名前・ユーザー名・鍵ファイルのパスを直す（``credentials_lock`` の中で ``_update``）。"""
        with credentials_lock(self._file):
            return self._update(name, new_name=new_name, username=username, key_file=key_file)

    def _update(self, name: str, *, new_name: str | None = None, username: str | None = None,
                key_file: str | None = None) -> RenameResult:
        """名前・ユーザー名・鍵ファイルのパスを直す。名前を変えるときの手順は、このファイルの説明のとおり。"""
        items = list(self.list())
        index = self._index(items, name)
        old = items[index]
        changed = Credential(
            old.name,
            check_username(username) if username is not None else old.username,
            old.auth,
            (check_key_file_path(key_file) if key_file is not None else old.key_file),
            old.has_enable,
        )
        if key_file is not None and old.auth != AUTH_KEY_FILE:
            raise CredentialsInputError("秘密鍵ファイルのパスは、認証方式が「秘密鍵ファイル」のときだけ変更できます")
        if new_name is None or _check_name(new_name) == old.name:
            items[index] = _check_credential(changed)
            save_credentials(self._file, items)
            return RenameResult(items[index])
        target = _check_name(new_name)
        if ref_key(target) == ref_key(old.name):
            raise CredentialsInputError("大文字・小文字だけが違う名前には変えられません（別の名前にしてください）")
        if any(ref_key(c.name) == ref_key(target) for c in items):
            raise CredentialsInputError("同じ名前の認証情報がもうあります（大文字小文字は区別しません）")
        return self._rename(items, index, changed, target)

    def _rename(self, items: list[Credential], index: int, changed: Credential, target: str) -> RenameResult:
        old = items[index]
        renamed = _check_credential(Credential(target, changed.username, changed.auth, changed.key_file, changed.has_enable))
        # 1) 古い名前の秘密を読み、新しい名前で keyring に書く
        copies: list[tuple[str, str]] = []
        for secret_type in SECRET_TYPES:
            value = self._store.get(credential_username(old.name, secret_type))
            if value is not None:
                copies.append((secret_type, value))
        written: list[str] = []
        try:
            for secret_type, value in copies:
                key = credential_username(target, secret_type)
                self._store.set(key, value)
                written.append(key)
        except BaseException:
            self._delete_quietly(written)
            raise
        copied = {t for t, _ in copies}
        del copies
        # 2) credentials.toml
        new_items = list(items)
        new_items[index] = renamed
        try:
            save_credentials(self._file, new_items)
        except BaseException:
            self._delete_quietly(written)
            raise
        # 3) devices.json の参照
        users: tuple[str, ...] = ()
        try:
            users = self._rewrite_device_refs(old.name, target)
        except BaseException as exc:
            restored = True
            try:
                save_credentials(self._file, items)
            except BaseException:
                restored = False
            self._delete_quietly(written)
            if isinstance(exc, DevicesFileError):
                tail = ("認証情報の一覧は元に戻しました。名前は変わっていません" if restored
                        else "認証情報の一覧を元に戻せませんでした（新しい名前のまま。機器一覧は古い名前のままです）")
                raise CredentialsFileError(f"{exc}。{tail}") from None
            raise
        # 4) 古い名前を keyring から消す
        leftover: list[str] = []
        for secret_type in SECRET_TYPES:
            key = credential_username(old.name, secret_type)
            try:
                self._store.delete(key)
            except KeyringUnavailable:
                leftover.append(key)
        # 古い名前で読んで無かった種類は、新しい名前の控えにも「未設定」と書く（鍵は読まない）
        for secret_type in SECRET_TYPES:
            if secret_type not in copied:
                mark_missing(self._store, credential_username(target, secret_type))
        notes = ((f"古い名前の秘密を消せませんでした（残った項目: {'、'.join(leftover)}）。"
                  "OS の認証情報ストアから手動で削除してください",) if leftover else ())
        return RenameResult(renamed, users, tuple(leftover), notes)

    def _rewrite_device_refs(self, old: str, new: str) -> tuple[str, ...]:
        """機器一覧の `資格情報` の欄を新しい名前にする（使っている機器が無ければファイルには触らない）。"""
        if self._devices_file is None:
            return ()
        devices = load_devices(self._devices_file)
        key = ref_key(old)
        users = [d for d in devices.devices if d.credential is not None and ref_key(d.credential) == key]
        if not users:
            return ()
        from dataclasses import replace

        devices.devices[:] = [replace(d, credential=new) if d in users else d for d in devices.devices]
        save_devices(self._devices_file, devices)
        return tuple(d.name for d in users)

    # ------------------------------------------------ 秘密を入れ直す
    def set_secret(self, name: str, value: str | None, *, enable: bool = False, no_password: bool = False) -> Credential:
        """秘密を入れ直す（``credentials_lock`` の中で ``_set_secret``）。"""
        with credentials_lock(self._file):
            return self._set_secret(name, value, enable=enable, no_password=no_password)

    def _set_secret(self, name: str, value: str | None, *, enable: bool = False, no_password: bool = False) -> Credential:
        """秘密を入れ直す。`enable` が偽なら、パスワードの資格情報はログインのパスワード、鍵ファイルの資格情報はパスフレーズ
        （`value` が None なら、パスフレーズを持たない状態に戻す）。`enable` が真なら特権のパスワード（None で持たない状態に戻す）。
        `no_password` が真なら、パスワードの資格情報のログインのパスワードを「パスワードなし」にする（`value` は空か None）。"""
        items = list(self.list())
        index = self._index(items, name)
        current = items[index]
        if enable:
            secret_type = TYPE_ENABLE
        else:
            secret_type = TYPE_LOGIN if current.auth == AUTH_PASSWORD else TYPE_PASSPHRASE
        if no_password:
            if secret_type != TYPE_LOGIN or value:
                raise CredentialsInputError("パスワードなしにできるのは、認証方式がパスワードの認証情報のログインのパスワードで、欄が空のときだけです")
        elif value is None and secret_type == TYPE_LOGIN:
            raise SecretValueRejected(("empty",))
        key = credential_username(current.name, secret_type)
        new_value = EMPTY_PASSWORD_MARK if no_password else (check_secret(value) if value is not None else None)
        flag = current.has_enable if secret_type != TYPE_ENABLE else new_value is not None
        updated = Credential(current.name, current.username, current.auth, current.key_file, flag)
        # 失敗したときに戻すための前の値は、credentials.toml が変わるとき（特権の有無が変わるとき）だけ読む（REQ-69。
        # ふつうの入れ直しで鍵を読まない）
        previous = self._store.get(key) if updated != current else None
        if new_value is None:
            self._store.delete(key)
            mark_missing(self._store, key)
        else:
            self._store.set(key, new_value)
        if updated != current:
            items[index] = updated
            try:
                save_credentials(self._file, items)
            except BaseException:
                try:
                    if previous is None:
                        self._store.delete(key)
                        mark_missing(self._store, key)
                    else:
                        self._store.set(key, previous or EMPTY_PASSWORD_MARK)  # 前がパスワードなし（""）なら印に戻す
                except CredentialError:
                    pass
                raise
        return updated

    # ------------------------------------------------ 消す
    def remove(self, name: str) -> Credential:
        """資格情報を消す（``credentials_lock`` の中で ``_remove``）。"""
        with credentials_lock(self._file):
            return self._remove(name)

    def _remove(self, name: str) -> Credential:
        """keyring の項目を消してから、ファイルから外す。keyring を消せなければファイルは変えずに `KeyringUnavailable`。
        使っている機器の確かめは、呼ぶ側が `devices_using_report` で行う。"""
        items = list(self.list())
        index = self._index(items, name)
        target = items[index]
        failed: list[str] = []
        for secret_type in SECRET_TYPES:
            key = credential_username(target.name, secret_type)
            try:
                self._store.delete(key)
            except KeyringUnavailable:
                failed.append(key)
        if failed:
            raise KeyringUnavailable(failed[0], "削除できなかった項目があります。認証情報の一覧は変えていません")
        del items[index]
        save_credentials(self._file, items)
        return target

    # ------------------------------------------------ 内部
    @staticmethod
    def _index(items: list[Credential], name: str) -> int:
        key = ref_key(name) if isinstance(name, str) else ""
        for index, item in enumerate(items):
            if ref_key(item.name) == key:
                return index
        raise CredentialsInputError("その名前の認証情報がありません")

    def _delete_quietly(self, usernames: Iterable[str]) -> None:
        for key in usernames:
            try:
                self._store.delete(key)
            except CredentialError:
                pass
