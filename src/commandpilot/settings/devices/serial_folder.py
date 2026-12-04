"""「シリアル」フォルダ（REQ-80。ADR-0041 決定1）。

接続欄から直接つないだシリアルの接続は、機器一覧のどのフォルダにも属さない。そこで、機器一覧のいちばん上の階に、名前がちょうど「シリアル」の
フォルダを既定で作っておき、その LLM の許可・承認必須の決まりを、直接つないだシリアルのタブに当てる（``flows/serial_direct.py``）。

- **名前で見分ける**（決定者 2026-11-29。ファイルの形は変えない）：いちばん上の階の、名前が完全に一致するフォルダだけ。下の階の同じ名前は普通のフォルダ。
  すでに同じ名前のいちばん上の階のフォルダがあれば、それをそのまま使う（中身と決まりには触らない）
- 無ければ、いちばん上の階の**最後**に足す（新しい機器の欄の既定のフォルダは「木の最初のフォルダ」なので、今ある人の既定は変わらない）。決まりはすべて「引き継ぐ」
- 名前の変更・削除・移動はできない（``editing.py`` が断る）。機器を入れる・出す、下にフォルダを作る、フォルダの設定を変えることはできる

このモジュールは計算だけ（ファイルにも監査ログにも書かない）。書く口は ``safety/protected/operations.py`` の ``ensure_serial_folder``。
"""

from __future__ import annotations

import copy
from collections.abc import Sequence
from typing import Final

from commandpilot.settings.devices.model import DeviceList, Folder

SERIAL_FOLDER_NAME: Final = "シリアル"
SERIAL_FOLDER_PATH: Final = (SERIAL_FOLDER_NAME,)

FIXED_TEXT: Final = "『シリアル』フォルダは、接続欄から直接接続したシリアルの決まりの置き場所なので、名前の変更・削除・移動はできません"


def is_serial_folder(path: Sequence[str]) -> bool:
    """このパスが「シリアル」フォルダか（いちばん上の階で、名前が完全に一致するものだけ）。"""
    return tuple(path) == SERIAL_FOLDER_PATH


def has_serial_folder(devices: DeviceList) -> bool:
    return any(root.name == SERIAL_FOLDER_NAME for root in devices.roots)


def with_serial_folder(devices: DeviceList) -> DeviceList:
    """無ければ「シリアル」フォルダを、いちばん上の階の最後に足した機器一覧を返す（元は直さない。あれば同じ中身の写しを返す）。"""
    new = DeviceList(roots=copy.deepcopy(devices.roots), devices=list(devices.devices))
    if not has_serial_folder(new):
        new.roots.append(Folder(SERIAL_FOLDER_NAME))  # 決まりはすべて「引き継ぐ」
    return new


def is_blank(devices: DeviceList) -> bool:
    """機器が無く、フォルダが決まりをすべて「引き継ぐ」だけの「シリアル」1つなら真（書き出す中身が無い＝空として扱う）。"""
    return not devices.devices and len(devices.roots) == 1 and devices.roots[0] == Folder(SERIAL_FOLDER_NAME)


__all__ = ["FIXED_TEXT", "SERIAL_FOLDER_NAME", "SERIAL_FOLDER_PATH", "has_serial_folder", "is_blank", "is_serial_folder", "with_serial_folder"]
