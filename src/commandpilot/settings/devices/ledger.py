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

_SECRET_TOKENS: Final = frozenset({"password", "passwd", "pass", "pwd", "secret", "key", "token", "community", "psk"})
_SECRET_WORDS: Final = ("パスワード", "シークレット", "秘密")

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


def _is_secret_header(cell: str) -> bool:
    key = header_key(cell)
    if any(token in _SECRET_TOKENS for token in re.split(r"[\s_\-./:]+", key)):
        return True
    return any(word in key for word in _SECRET_WORDS)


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
