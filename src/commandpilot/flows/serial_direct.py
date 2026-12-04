"""接続欄から直接つないだシリアルの接続で AI を使うための部品（REQ-80。ADR-0041 決定2・3）。流れの層（画面も CLI も知らない）。

直接つないだシリアルの接続は、機器一覧のどの機器でもない。そこで、そのタブ専用の**保存しない仮の機器**を作り、「シリアル」フォルダに置いて、
調査の流れ・送信ゲート・LLM の関所に渡す（どれも「機器の名前」で機器一覧を引くため）。ファイルにも機器一覧の画面にも足さない。

- 仮の機器：接続の方式はシリアル、ホストはポート、ポート番号の欄は速さ。機種は人が選んだもの（linux か cisco-ios）。
  ホスト名は「調査を始めたときのプロンプトの名前」（読めなければ空）。これを、その作業のあいだ、接続先の確かめで比べる相手に使う
  （途中でケーブルを挿し替えて別の機器に変わったら、止めて人に聞く。決定者 2026-11-29）。
- 名前：「C1000（シリアル COM3）」の形（プロンプトの名前が読めなければ「シリアル（COM3）」）。依頼の文の「C1000」が今の機器のことだと AI が分かるように、
  プロンプトの名前を入れる。登録した機器と名前が重なるときは、後ろに番号を付ける。
- 機種を推す決まり（Claude の判断。決めるのは人）：見るのは画面のカーソルの行だけ。Linux を先に見る。どちらにも当たらなければ推さない。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final

from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import DEFAULT_PLATFORM, KIND_SERIAL, PLATFORMS, Device
from commandpilot.settings.devices.serial_folder import SERIAL_FOLDER_PATH

PLATFORM_CISCO: Final = "cisco-ios"
PLATFORM_LINUX: Final = "linux"

NAME_LIMIT: Final = 64  # プロンプトの名前の長さの上限（これを超える名前は、読めなかったものとして扱う）
_CONTROL: Final = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")

# Linux：``user@host:…$``・``user@host:…#``、``[user@host …]$``・``[user@host …]#``
_LINUX_PLAIN: Final = re.compile(r"^[^\s@:\[\]]+@[^\s@:]+:.*[$#]$")
_LINUX_BRACKET: Final = re.compile(r"^\[[^\s@\[\]]+@[^\s@\[\]]+(?: [^\]]*)?\][$#]$")
# Cisco IOS：英数字で始まり、空白・``@``・``:``・``/``・``~`` を含まない名前の後に ``#`` か ``>``（``名前(config-if)#`` も）
_CISCO: Final = re.compile(r"^[A-Za-z0-9][^\s@:/~()#>$%]*(?:\([^()\s]*\))?[#>]$")


@dataclass(frozen=True)
class DirectSerial:
    """接続欄から直接つないだシリアルの情報。``platform`` は人が選んだ機種（まだなら空）、``prompt_name`` は調査を始めたときのプロンプトの名前（読めなければ空）。"""

    port: str
    baud: int
    platform: str = ""
    prompt_name: str = ""

    def with_choice(self, platform: str, prompt_name: str) -> DirectSerial:
        return DirectSerial(self.port, self.baud, platform, prompt_name)


def direct_of(target: object) -> DirectSerial | None:
    """タブが「接続欄から直接つないだシリアル」なら、その情報（ポート・速さ。機種とプロンプトの名前はまだ空）。違えば None
    （機器一覧から開いたタブ・SSH・Telnet は、ポートも速さも持たない）。"""
    if getattr(target, "in_device_list", False):
        return None
    port = getattr(target, "serial_port", "")
    baud = getattr(target, "serial_baud", 0)
    if not isinstance(port, str) or not port or isinstance(baud, bool) or not isinstance(baud, int) or baud < 1:
        return None
    return DirectSerial(port, baud)


def is_platform(value: object) -> bool:
    """機種として選べる値（cisco-ios・linux）か。"""
    return isinstance(value, str) and value in PLATFORMS


def platform_label(platform: str) -> str:
    return {PLATFORM_CISCO: "Cisco IOS", PLATFORM_LINUX: "Linux"}.get(platform, platform)


def guess_platform(line: object) -> str:
    """画面のカーソルの行（プロンプト）から、機種を推す。推せなければ空。後ろの空白は外す。Linux を先に見る（``root@host:~#`` は Linux）。"""
    if not isinstance(line, str):
        return ""
    text = line.rstrip()
    if not text or _CONTROL.search(text):
        return ""
    if _LINUX_PLAIN.match(text) or _LINUX_BRACKET.match(text):
        return PLATFORM_LINUX
    if _CISCO.match(text):
        return PLATFORM_CISCO
    return ""


def clean_prompt_name(name: object) -> str:
    """プロンプトの名前を整える。制御文字を含む・長すぎるものは、読めなかったもの（空）として扱う。"""
    if not isinstance(name, str):
        return ""
    text = name.strip()
    if not text or len(text) > NAME_LIMIT or _CONTROL.search(text):
        return ""
    return text


def device_name(direct: DirectSerial, taken: Iterable[str] = ()) -> str:
    """仮の機器の名前。登録した機器と重なるとき（大文字・小文字を区別しない）は、後ろに番号を付ける。"""
    port = direct.port.strip() or "?"
    base = f"{direct.prompt_name}（シリアル {port}）" if direct.prompt_name else f"シリアル（{port}）"
    keys = {model.name_key(name) for name in taken}
    name, number = base, 1
    while model.name_key(name) in keys:
        number += 1
        name = f"{base} {number}"
    return name


def build_device(direct: DirectSerial, taken: Iterable[str] = ()) -> Device:
    """保存しない仮の機器（「シリアル」フォルダに置く）。機種が cisco-ios・linux のどちらでもなければ、既定（linux）にする（呼ぶ側が先に断る）。"""
    platform = direct.platform if is_platform(direct.platform) else DEFAULT_PLATFORM
    return Device(
        name=device_name(direct, taken), host=direct.port, kind=KIND_SERIAL, port=direct.baud, username=None,
        encoding=model.DEFAULT_ENCODING, hostname=direct.prompt_name or None, folder=SERIAL_FOLDER_PATH, platform=platform,
    )


__all__ = [
    "DirectSerial",
    "PLATFORM_CISCO",
    "PLATFORM_LINUX",
    "build_device",
    "direct_of",
    "clean_prompt_name",
    "device_name",
    "guess_platform",
    "is_platform",
    "platform_label",
]
