"""書き出しファイルの中身（``data`` の JSON）の形と確かめ（REQ-32。ADR-0028 決定3）。**計算だけ**。

中身の欄::

    {"schema_version": 1,
     "contents": ["devices", "credentials", "passwords", "host_keys", "commands"],   # 入れた種類（この並びの順）
     "devices": {…devices.json と同じ形（フォルダの設定・機器。フォルダごとの登録コマンドを含む）},
     "credentials": [{"name", "username", "auth", "key_file", "has_enable"}, …],       # 秘密は入らない
     "passwords": {"<名前>": {"login": …, "ssh_key_passphrase": …, "enable": …}},     # 資格情報を入れたときだけ選べる。無い秘密は null
     "host_keys": {…known_hosts.json と同じ形},
     "commands": [{…commands.toml の1件と同じ形}, …]}                                 # 全体の登録コマンド

- 読み込みの確かめは、今のファイルの読み込みと同じ処理を使う（機器一覧・資格情報の一覧・登録コマンド）。ホスト鍵の記録は、端末の層にある確かめを
  安全の層（safety/transfer）が呼ぶので、ここでは辞書のまま持つ
- 登録コマンドを選ばないときは、機器一覧に入っているフォルダごとの登録コマンドも外す（フォルダの登録コマンドも「登録コマンド」に当たる）
- パスワードは資格情報を選んだときだけ選べる
"""

from __future__ import annotations

import copy
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from commandpilot.settings.credentials.book import (
    TYPE_ENABLE,
    TYPE_LOGIN,
    TYPE_PASSPHRASE,
    Credential,
    CredentialError,
    check_secret,
    credential_to_data,
    credentials_from_items,
)
from commandpilot.settings.credentials.naming import ref_key
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import DeviceList, Folder
from commandpilot.settings.devices.store import DevicesFileError, devices_from_data, to_data
from commandpilot.settings.registered.model import (
    CommandError,
    RegisteredCommand,
    command_to_mapping,
    commands_from_list,
)

SCHEMA_VERSION: Final = 1
MAX_FOLDER_DEPTH: Final = 32  # フォルダの入れ子の深さの上限（人から受け取るファイルで、深すぎる入れ子が Python の再帰の上限に当たって止まらないように）
MAX_HOST_KEYS: Final = 10000  # 1つのファイルに入れられるホスト鍵の記録の数（取り込みで1件ずつ監査ログに書くので、悪意のある巨大なファイルで止まらないように）

KIND_DEVICES: Final = "devices"
KIND_CREDENTIALS: Final = "credentials"
KIND_PASSWORDS: Final = "passwords"
KIND_HOST_KEYS: Final = "host_keys"
KIND_COMMANDS: Final = "commands"
ALL_KINDS: Final = (KIND_DEVICES, KIND_CREDENTIALS, KIND_PASSWORDS, KIND_HOST_KEYS, KIND_COMMANDS)
DEFAULT_KINDS: Final = (KIND_DEVICES, KIND_CREDENTIALS, KIND_HOST_KEYS, KIND_COMMANDS)  # パスワード以外は全部
KIND_LABELS: Final = {
    KIND_DEVICES: "機器一覧とフォルダの設定",
    KIND_CREDENTIALS: "認証情報（名前・ユーザー名・認証の種類・秘密鍵ファイルのパス）",
    KIND_PASSWORDS: "認証情報のパスワード（と enable パスワード）",
    KIND_HOST_KEYS: "SSH ホストキー（known_hosts）",
    KIND_COMMANDS: "登録コマンド",
}
SECRET_TYPES: Final = (TYPE_LOGIN, TYPE_PASSPHRASE, TYPE_ENABLE)

_TOP_KEYS: Final = {"schema_version", "contents", *ALL_KINDS}

Passwords = dict[str, dict[str, "str | None"]]


class BundleError(Exception):
    """中身の形が違う・選び方が正しくない。文は利用者向け（値・秘密は入れない）。"""

    def __init__(self, message: str, code: str = "invalid_file") -> None:
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class Bundle:
    """読んだ（または作った）中身。入っていない種類は None。"""

    contents: tuple[str, ...]
    devices: DeviceList | None = None
    credentials: tuple[Credential, ...] | None = None
    passwords: Passwords | None = field(default=None, repr=False)  # 秘密が入る。repr に出さない
    host_keys: dict[str, Any] | None = None
    commands: tuple[RegisteredCommand, ...] | None = None


def normalize_kinds(kinds: Iterable[str]) -> tuple[str, ...]:
    """入れる種類を確かめて、決まった並びにそろえる。知らない種類・パスワードだけの選び方・空は ``BundleError``（code は ``invalid_input``）。"""
    chosen = list(kinds)
    for kind in chosen:
        if kind not in ALL_KINDS:
            raise BundleError(f"知らない種類です: {kind}（{'・'.join(ALL_KINDS)}）", "invalid_input")
    ordered = tuple(kind for kind in ALL_KINDS if kind in chosen)
    if not ordered:
        raise BundleError("エクスポートする項目を1つ以上選んでください", "invalid_input")
    if KIND_PASSWORDS in ordered and KIND_CREDENTIALS not in ordered:
        raise BundleError("パスワードは、認証情報を選んだときだけ入れられます", "invalid_input")
    return ordered


def without_folder_commands(devices: DeviceList) -> DeviceList:
    """フォルダごとの登録コマンドを外した写し（元は直さない）。"""
    roots = copy.deepcopy(devices.roots)

    def clear(folder: Folder) -> None:
        folder.commands = ()
        for child in folder.children:
            clear(child)

    for root in roots:
        clear(root)
    return DeviceList(roots=roots, devices=list(devices.devices))


def without_folder_ai_shell(devices: DeviceList) -> DeviceList:
    """REQ-63：フォルダごとの「常に承認」・AI のシェルの2つの設定（環境変数の引き継ぎ・シェルの設定の読み込み）を外した写し（元は直さない）。

    設定の書き出し（.cpconf）は、3つの欄をいつも外す。他人が作った設定ファイルの取り込みで「承認なしで送る範囲」や「利用者の別名・関数が効く範囲」が
    広がる口を作らないため（決定者の答え 2026-11-21）。共通の部品 ``build_content`` は直さない：モード②の保存のファイルと、取り込み前の控えは
    3つの欄を残す必要があるので、書き出しの処理（safety/transfer/exporting.py）だけがこの写しを使う。
    """
    roots = copy.deepcopy(devices.roots)

    def clear(folder: Folder) -> None:
        folder.always_approve = ()
        folder.ai_shell_inherit_env = model.INHERIT
        folder.ai_shell_load_rc = model.INHERIT
        for child in folder.children:
            clear(child)

    for root in roots:
        clear(root)
    return DeviceList(roots=roots, devices=list(devices.devices))


def build_content(bundle: Bundle) -> dict[str, Any]:
    """中身の辞書（JSON にできる形）。``bundle.contents`` に入れた種類だけを書く。"""
    contents = normalize_kinds(bundle.contents)
    content: dict[str, Any] = {"schema_version": SCHEMA_VERSION, "contents": list(contents)}
    if KIND_DEVICES in contents:
        devices = bundle.devices if bundle.devices is not None else DeviceList()
        content[KIND_DEVICES] = to_data(devices if KIND_COMMANDS in contents else without_folder_commands(devices))
        _check_folder_depth(content[KIND_DEVICES])
    if KIND_CREDENTIALS in contents:
        content[KIND_CREDENTIALS] = [credential_to_data(item) for item in (bundle.credentials or ())]
    if KIND_PASSWORDS in contents:
        content[KIND_PASSWORDS] = {name: {kind: values.get(kind) for kind in SECRET_TYPES}
                                   for name, values in (bundle.passwords or {}).items()}
    if KIND_HOST_KEYS in contents:
        content[KIND_HOST_KEYS] = bundle.host_keys if bundle.host_keys is not None else {"schema_version": "1", "hosts": {}}
        _check_host_key_count(content[KIND_HOST_KEYS])
    if KIND_COMMANDS in contents:
        content[KIND_COMMANDS] = [command_to_mapping(command) for command in (bundle.commands or ())]
    return content


def parse_content(content: Mapping[str, Any]) -> Bundle:
    """中身を確かめて ``Bundle`` にする。形が違えば ``BundleError``（どこが違うかを出す）。ホスト鍵の記録は辞書のまま持つ。"""
    if not isinstance(content, Mapping):
        raise BundleError("中身は表（JSON のオブジェクト）にしてください")
    _check_no_surrogates(content)
    for key in content:
        if key not in _TOP_KEYS:
            raise BundleError(f"中身の {key} は知らない欄です")
    version = content.get("schema_version")
    if type(version) is not int or version != SCHEMA_VERSION:
        raise BundleError(f"中身の schema_version は {SCHEMA_VERSION} にしてください")
    raw_contents = content.get("contents")
    if not isinstance(raw_contents, list) or not all(isinstance(item, str) for item in raw_contents):
        raise BundleError("contents は種類の名前の並びにしてください")
    try:
        contents = normalize_kinds(raw_contents)
    except BundleError as exc:
        raise BundleError(f"contents: {exc.message}") from None
    if list(contents) != raw_contents:
        raise BundleError("contents の並びが決まった順（devices・credentials・passwords・host_keys・commands）ではありません")
    for kind in ALL_KINDS:
        if (kind in content) != (kind in contents):
            raise BundleError(f"contents と {kind} の有無が合いません")

    devices = credentials = passwords = host_keys = commands = None
    try:
        if KIND_DEVICES in contents:
            _check_folder_depth(content[KIND_DEVICES])
            devices = devices_from_data(content[KIND_DEVICES], "設定ファイルの機器一覧")
        if KIND_CREDENTIALS in contents:
            credentials = credentials_from_items(content[KIND_CREDENTIALS], "設定ファイルの認証情報")
        if KIND_COMMANDS in contents:
            commands = commands_from_list(content[KIND_COMMANDS], "設定ファイルの登録コマンド")
    except (DevicesFileError, CredentialError, CommandError) as exc:
        raise BundleError(str(exc)) from None
    if KIND_PASSWORDS in contents:
        passwords = _passwords(content[KIND_PASSWORDS], credentials or ())
    if KIND_HOST_KEYS in contents:
        raw_keys = content[KIND_HOST_KEYS]
        if not isinstance(raw_keys, dict):
            raise BundleError("host_keys は表（JSON のオブジェクト）にしてください")
        _check_host_key_count(raw_keys)
        host_keys = raw_keys
    if devices is not None:
        try:
            model.check_device_list(devices)
        except model.FieldError as exc:
            raise BundleError(f"機器一覧: {exc}") from None
    return Bundle(contents, devices, credentials, passwords, host_keys, commands)


def _has_surrogate(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return True
    return False


def _check_no_surrogates(content: object) -> None:
    """中身のどこかの文字（表の名前を含む）に、対になっていないサロゲート（JSON の ``"\\ud800"`` など）があれば断る。
    UTF-8 で書けないので、取り込みの途中（ファイル・保管庫へ書くところ）で落ちないよう、読むときに断る。再帰を使わずに見る。"""
    stack: list[object] = [content]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            if _has_surrogate(item):
                raise BundleError("中身に、使えない文字（対になっていないサロゲート）があります。壊れているか、設定のファイルではありません")
        elif isinstance(item, Mapping):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)


def _check_folder_depth(data: object) -> None:
    """機器一覧の中身のフォルダの入れ子が深すぎたら断る（読み込みの前に、再帰を使わずに数える）。形の誤りは、あとの読み込みの確かめが出す。"""
    level = data.get("folders") if isinstance(data, dict) else None
    depth = 0
    while isinstance(level, list) and level:
        depth += 1
        if depth > MAX_FOLDER_DEPTH:
            raise BundleError(f"フォルダの入れ子が深すぎます（{MAX_FOLDER_DEPTH} 段まで）")
        level = [child for item in level if isinstance(item, dict) and isinstance(item.get("folders"), list) for child in item["folders"]]


def _check_host_key_count(raw: Mapping[str, Any]) -> None:
    hosts = raw.get("hosts")
    if isinstance(hosts, dict) and len(hosts) > MAX_HOST_KEYS:
        raise BundleError(f"SSH ホストキー（known_hosts）が多すぎます（{MAX_HOST_KEYS} 件まで）")


def _passwords(raw: object, credentials: Sequence[Credential]) -> Passwords:
    if not isinstance(raw, dict):
        raise BundleError("passwords は表（JSON のオブジェクト）にしてください")
    known = {ref_key(item.name): item.name for item in credentials}
    result: Passwords = {}
    for name, item in raw.items():
        if ref_key(name) not in known or known[ref_key(name)] != name:
            raise BundleError("passwords に、認証情報の一覧に無い名前があります")
        if not isinstance(item, dict):
            raise BundleError("passwords の各項目は表（JSON のオブジェクト）にしてください")
        for key in item:
            if key not in SECRET_TYPES:
                raise BundleError("passwords に、知らない種類の秘密があります")
        entry: dict[str, str | None] = {}
        for kind in SECRET_TYPES:
            value = item.get(kind)
            if value is None:
                entry[kind] = None
                continue
            try:
                entry[kind] = check_secret(value, allow_empty=(kind == TYPE_LOGIN))
            except CredentialError:
                raise BundleError("passwords に、使えない値の秘密があります（長すぎる・制御文字を含む など）") from None
        result[name] = entry
    return result
