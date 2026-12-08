"""UnisonPilot の台帳（機器一覧の CSV）を読む（REQ-78）。

UnisonPilot のコードは写していない。読み込む形の約束（24 列の名前と、日本語の見出しの別名）だけを、こちらで書き直した。
見た版は docs/notes/unisonpilot-import.md に書いてある。

- 台帳の見分け方（Claude の判断）：見出しに ``device_id``（機器ID）と ``mgmt_ip``（管理IP）の両方がある。CommandPilot の表の見出しに
  この2つは無いので、取り違えない。片方だけなら台帳として読まない（今までどおり CommandPilot の表として読み、知らない見出しのエラーになる）
- 見出しは、BOM を除き、NFKC で文字の形をそろえ、前後の空白を除き、大文字小文字を区別せずに比べる
- パスワードらしい列（password・secret・key など）：**見出しを見た時点で値を捨てる**。行にも確認にもエラーにも残さない（見出しの名前だけ警告に出す）
- 使わない列（hostname・model など）と知らない列は、エラーにせず、見出しを書かれたとおりに一覧へ出す
- 1行の仕分け：``method`` が console の行・``jump_host`` のある行・機種が分からない行は取り込まない（理由つき）。
  機種が分からない行は、人が機種を選んだときだけ（画面だけ）その機種で取り込む
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Final

from commandpilot.settings.devices.model import PLATFORMS
from commandpilot.settings.devices.table import RawRows, TableError

LEDGER_COLUMNS: Final = (
    "device_id", "hostname", "mgmt_ip", "port", "method", "platform", "model", "os_version", "serial", "credential_ref",
    "ledger_group", "console_host", "console_port", "console_method", "console_credential_ref", "serial_device", "baud",
    "jump_host", "jump_credential_ref", "depends_on", "redundancy_group", "tags", "legacy_ssh", "newline",
)
DETECT_COLUMNS: Final = ("device_id", "mgmt_ip")  # 台帳と見分ける見出し（両方が要る）

# 日本語の見出しの別名（UnisonPilot の取り込みが受ける名前）。同じ列の別名は複数ある
_JAPANESE: Final = {
    "device_id": ("機器ID",),
    "hostname": ("ホスト名",),
    "mgmt_ip": ("管理IP",),
    "port": ("ポート",),
    "method": ("接続方式",),
    "platform": ("プラットフォーム",),
    "model": ("型番",),
    "os_version": ("OS版",),
    "serial": ("シリアル番号",),
    "credential_ref": ("認証情報", "ログインの情報", "資格情報"),
    "ledger_group": ("フォルダ", "台帳グループ"),
    "console_host": ("コンソールサーバー",),
    "console_port": ("コンソールポート",),
    "serial_device": ("シリアル装置",),
    "baud": ("ボーレート",),
    "jump_host": ("踏み台",),
    "legacy_ssh": ("レガシー SSH", "レガシーSSH", "古いSSH"),
}

# 使う列（これ以外の、台帳の列と知らない列は「使わない列」）
USED_COLUMNS: Final = ("device_id", "mgmt_ip", "port", "method", "platform", "credential_ref", "ledger_group", "legacy_ssh", "jump_host")

PLATFORM_LINUX: Final = PLATFORMS[0]  # linux
PLATFORM_CISCO_IOS: Final = PLATFORMS[1]  # cisco-ios
UNCLASSIFIED: Final = "unclassified"
METHOD_CONSOLE: Final = "console"
METHOD_DEFAULT: Final = "ssh"  # 空は ssh（UnisonPilot と同じ既定）

REASON_CONSOLE: Final = "console"
REASON_JUMP_HOST: Final = "jump_host"
REASON_UNKNOWN_PLATFORM: Final = "unknown_platform"

# REQ-97：AI へ送る前に値を捨てる列の見分けにも使う（``is_secret_header``）。足した言葉：enable・snmp・passphrase・コミュニティ・トークン・パスフレーズ・暗証・認証キー・共有キー・事前共有。
# 「キー」だけは足さない（「キープアライブ」に当たってしまうため）。UnisonPilot の台帳でも、捨てる列が少し増える（値を捨てる側に増えるだけ）
# REQ-100 で足した言葉（捨てる向きだけ）：pin・passcode・authkey・privkey・authpass・privpass・accesskey・鍵（SSH鍵・暗号鍵・公開鍵など）・パスコード（暗証番号は「暗証」に当たる）
SECRET_TOKENS: Final = frozenset({"password", "passwd", "pass", "pwd", "pw", "secret", "key", "token", "community", "psk", "enable", "snmp", "passphrase",
                                  "pin", "passcode", "authkey", "privkey", "authpass", "privpass", "accesskey"})
_SECRET_TOKENS = SECRET_TOKENS
# つながった形（enablePW・SSHKey など）は、語に分けられないので、そのまま含むかで見る（短い語は誤って当たるので入れない）
_SECRET_JOINED: Final = ("password", "passwd", "passphrase", "passcode", "enablepw", "enablesecret", "secret", "community", "privatekey", "sshkey", "presharedkey", "apikey", "token",
                         "authkey", "privkey", "authpass", "privpass", "accesskey")
_SECRET_WORDS: Final = ("パスワード", "シークレット", "秘密", "コミュニティ", "トークン", "パスフレーズ", "パスコード", "暗証", "認証キー", "共有キー", "事前共有", "鍵", "特権パス")
SECRET_WORDS: Final = _SECRET_WORDS
# 強い語：ほかの語が混ざっても、数字で終わっても、パスワードの見出しと見る（機器名に使われそうにない語。捨てる向きにしか働かない）
STRONG_SECRET_ASCII: Final = ("password", "passwd", "passphrase", "passcode")
STRONG_SECRET_WORDS: Final = ("パスワード", "パスフレーズ", "パスコード", "暗証")
# ユーザー名・認証情報の列の見出しの語（REQ-97。確認の画面の注意に使う。REQ-101：AI の一括登録は、この列の値も一覧のまま送る。登録に使う値はコードが元の表から写す）
_USER_TOKENS: Final = frozenset({"user", "username", "login", "account", "userid"})
_USER_WORDS: Final = ("ユーザー", "ユーザ", "ログイン", "アカウント")
_CREDENTIAL_TOKENS: Final = frozenset({"credential", "credentials", "credential_ref", "cred"})
_CREDENTIAL_WORDS: Final = ("認証情報", "資格情報", "ログインの情報", "credential")

# platform の読み替え：大文字小文字を区別せず、空白と _ を - にそろえてから引く。NX-OS・IOS-XR・ASA・cisco だけは入れない
_CISCO_IOS_WORDS: Final = frozenset({"cisco-ios", "ios", "ios-xe", "iosxe", "cisco-iosxe", "cisco-ios-xe", "cisco-xe"})
_LINUX_WORDS: Final = frozenset({
    "linux", "ubuntu", "debian", "rhel", "redhat", "red-hat", "centos", "rocky", "rockylinux", "almalinux", "alma", "fedora",
    "oracle-linux", "amazon-linux", "amzn", "sles", "suse", "opensuse",
})


def header_key(text: str) -> str:
    """見出しを比べる形（BOM を除き、NFKC・前後の空白を除き・小文字）。"""
    return unicodedata.normalize("NFKC", text.replace("﻿", "")).strip().casefold()


_HEADER_COLUMNS: Final = {
    **{header_key(alias): column for column, aliases in _JAPANESE.items() for alias in aliases},
    **{header_key(column): column for column in LEDGER_COLUMNS},
}


def _canonical(cell: str) -> str | None:
    return _HEADER_COLUMNS.get(header_key(cell))


def _tokens_of(key: str) -> list[str]:
    return re.split(r"[\s_\-./:()（）]+", key)


def is_secret_header(cell: str) -> bool:
    """パスワードらしい見出しか（password・secret・key・token・community・enable・snmp・passphrase・パスワード・コミュニティ・トークンなど）。
    見つけたら、その列の値は読んだ時点で捨てる（台帳の取り込みも、AI へ送る一覧も、この見分けを使う）。"""
    key = header_key(cell)
    if any(token.rstrip("0123456789") in _SECRET_TOKENS for token in _tokens_of(key)):  # Password1・pass2・pw1 のような後ろの数字は無いものとして見る
        return True
    squeezed = re.sub(r"[\s_\-./:()（）]+", "", key)
    if re.search(r"(?<![a-z])(?:pw|pin)\d*(?![a-z])", key):  # 日本語のすぐ後ろの PW・PIN（ログインPW・PINコード）。語の途中の pw・pin（upward・ping・spin・shipping）には当たらない
        return True
    if re.search(r"(?<![a-z])[a-z][a-z0-9]+pw\d*(?![a-z])", key):  # 語のすぐ後ろに続けた PW（LoginPW・AdminPW・RootPW）。upward・shipwreck には当たらない（key は monkey などの語に当たるので、ここでは見ない）
        return True
    return any(word in squeezed for word in _SECRET_JOINED) or any(word in key for word in _SECRET_WORDS)


_is_secret_header = is_secret_header


def strong_secret_word(text: str) -> str | None:
    """強い語（password・passwd・passphrase・passcode・パスワード・パスフレーズ・パスコード・暗証）を含むとき、その語（なければ None）。
    ほかの語が混ざっていても、数字で終わっていても当たる（「Enable Password (Tokyo)」「Password2」）。"""
    key = header_key(text)
    squeezed = re.sub(r"[\s_\-./:()（）]+", "", key)
    for word in STRONG_SECRET_ASCII:
        if word in squeezed:
            return word
    for word in STRONG_SECRET_WORDS:
        if word in key:
            return word
    return None


def secret_words_in_text(text: str) -> list[str]:
    """日本語のパスワードらしい語（鍵・秘密・トークンなど）が文にあれば、その語。文の中では語に分けられないので、そのまま含むかで見る（捨てる向きだけ）。"""
    key = header_key(text)
    return [word for word in _SECRET_WORDS if word in key]


def is_credential_header(cell: str) -> bool:
    """認証情報の名前の見出しか（認証情報・資格情報・credential など。パスワードらしい見出しは先に除く）。"""
    if is_secret_header(cell):
        return False
    key = header_key(cell)
    return any(token in _CREDENTIAL_TOKENS for token in _tokens_of(key)) or any(word in key for word in _CREDENTIAL_WORDS)


def is_username_header(cell: str) -> bool:
    """ユーザー名の見出しか（ユーザー・ユーザ・ログイン・アカウント・user・username・login・account。パスワードらしい見出し・認証情報の見出しは先に除く）。"""
    if is_secret_header(cell) or is_credential_header(cell):
        return False
    key = header_key(cell)
    return any(token in _USER_TOKENS for token in _tokens_of(key)) or any(word in key for word in _USER_WORDS)


def _trimmed_header(raw_rows: RawRows) -> list[str]:
    header = list(raw_rows[0][1]) if raw_rows else []
    while header and not header[-1].strip():  # 右に余った空の見出しは無いものとする（CommandPilot の表と同じ）
        header.pop()
    return header


def is_ledger(raw_rows: RawRows) -> bool:
    """見出しに device_id（機器ID）と mgmt_ip（管理IP）の両方があれば、UnisonPilot の台帳。"""
    found = {_canonical(cell) for cell in _trimmed_header(raw_rows)}
    return all(column in found for column in DETECT_COLUMNS)


@dataclass(frozen=True)
class LedgerRow:
    """台帳の1行。cells は台帳の列の名前 → 文字（使う列だけ。パスワードらしい列と使わない列の値は持たない）。"""

    number: int
    cells: dict[str, str]
    overflow: bool = False

    @property
    def name(self) -> str:
        return self.cells.get("device_id", "").strip()


@dataclass(frozen=True)
class LedgerTable:
    rows: tuple[LedgerRow, ...]
    unused_columns: tuple[str, ...]  # 見出しを書かれたとおりに
    secret_columns: tuple[str, ...]  # 読まなかったパスワードらしい列（見出しだけ）


def read_ledger(raw_rows: RawRows) -> LedgerTable:
    """台帳の行にする。同じ列が2回あれば TableError。パスワードらしい列の値は、ここで捨てる。"""
    header = _trimmed_header(raw_rows)
    plan: list[str | None] = []  # 列ごとに、使う列の名前（使わない・読まない列は None）
    unused: list[str] = []
    secret: list[str] = []
    seen: set[str] = set()
    for cell in header:
        column = _canonical(cell)
        label = cell.replace("﻿", "").strip()
        if column is not None:
            if column in seen:
                raise TableError(f"見出しが重なっています: {column}")
            seen.add(column)
            if column in USED_COLUMNS:
                plan.append(column)
                continue
            plan.append(None)
            unused.append(label)
        elif not label:
            plan.append(None)
        elif _is_secret_header(cell):
            plan.append(None)
            secret.append(label)
        else:
            plan.append(None)
            if label not in unused:
                unused.append(label)
    rows: list[LedgerRow] = []
    for number, cells in raw_rows[1:]:
        if not any(cell.strip() for cell in cells):
            continue
        overflow = any(cell.strip() for cell in cells[len(header):])
        values = {column: cells[index] if index < len(cells) else "" for index, column in enumerate(plan) if column is not None}
        rows.append(LedgerRow(number, values, overflow))
    return LedgerTable(tuple(rows), tuple(unused), tuple(secret))


def platform_of(text: str) -> str | None:
    """platform の文字を CommandPilot の機種（linux・cisco-ios）にする。分からなければ None（空も None）。"""
    word = re.sub(r"[\s_]+", "-", unicodedata.normalize("NFKC", text).strip().casefold())
    if word in _CISCO_IOS_WORDS:
        return PLATFORM_CISCO_IOS
    if word in _LINUX_WORDS:
        return PLATFORM_LINUX
    return None


def method_of(row: LedgerRow) -> str:
    """method の文字（空は ssh）。"""
    return row.cells.get("method", "").strip().casefold() or METHOD_DEFAULT


@dataclass(frozen=True)
class Sorted:
    """1行の仕分け。skip があれば取り込まない（reason・message）。unknown_platform は機種が分からない（platform は書かれた文字）。"""

    reason: str | None = None
    message: str = ""
    unknown_platform: bool = False
    platform: str | None = None  # 読み替えた機種


def sort_row(row: LedgerRow) -> Sorted:
    if method_of(row) == METHOD_CONSOLE:
        return Sorted(REASON_CONSOLE, "接続方式が console（コンソールサーバー・シリアル経由）の行は取り込みません"
                                       "（CommandPilot にこの接続の仕組みはありません）")
    jump = row.cells.get("jump_host", "").strip()
    if jump:
        return Sorted(REASON_JUMP_HOST,
                      f"踏み台（jump_host: {jump}）のある行は取り込みません。踏み台は機器の名前ではなくアドレスなので、機器に結べません。"
                      "踏み台の機器を登録してから、機器の「踏み台」欄で指定してください")
    platform = platform_of(row.cells.get("platform", ""))
    if platform is None:
        return Sorted(REASON_UNKNOWN_PLATFORM, "機種が分かりません（platform の値から linux か cisco-ios と分かりません）",
                      unknown_platform=True)
    return Sorted(platform=platform)
