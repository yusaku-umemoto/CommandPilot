"""config.toml の型と読み書き（ADR-0005 決定3）。

- 項目はここで決めた一覧だけ。知らない項目・知らない値・型の違いは ``ConfigError``
- ファイルが無ければ既定値で動く。保存は ``save_config`` を呼んだときだけ
- ここで読む値は「ファイルに書いてある値」。``[safety]`` は保護された設定（ADR-0005 決定4）なので、実際に効かせる値は
  ``safety/protected/`` が、ファイルの値と「最後に画面で保存した値」から決める（手で下げた値は画面で確かめるまで効かない）。
  変える口は画面だけ（保存は ``safety/protected/change.py`` が呼ぶ）
- 例外：``[safety]`` の ``reconfirm_minutes``（承認から事前確認のやり直しまでの分数。REQ-37）は保護された設定ではない（安全を下げる設定ではなく、
  短くする向きにだけ効く。30 より大きい値は 30 として扱う）。CLI・画面で変える口は作らず、config.toml を手で書く
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
import tomllib
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

from commandpilot.settings import file_lock
from commandpilot.settings.llm_permission import (
    ALL_MODE,
    NO_PERMISSION,
    PERMISSION_ALL,
    PERMISSION_NONE,
    LlmPermission,
    ids_valid,
    permission_of,
)

SCHEMA_VERSION = "1"

# 表示とキー（REQ-27）。字の大きさの許す範囲。字体の名前に使えない文字（CSS の指定を壊す・複数の名前になる文字）
FONT_SIZE_MIN: Final = 8
FONT_SIZE_MAX: Final = 48
DEFAULT_FONT_SIZE: Final = 14
FONT_NAME_FORBIDDEN: Final = frozenset("\\\"'`;,{}<>")

# 接続の既定値（REQ-30。接続の欄の「詳しい設定」の初めの値）の選べる値。機器一覧の欄（settings/devices/model.py）と同じ（テストで確かめる）
CONNECT_ENCODINGS: Final = ("utf-8", "shift_jis", "euc-jp")
CONNECT_ENTERS: Final = ("CR", "LF", "CRLF")
CONNECT_BACKSPACES: Final = ("DEL", "BS")
# 機器一覧の枠の幅（ピクセル。REQ-30）。0 は既定（画面の既定の幅）
PANE_WIDTH_MIN: Final = 160
PANE_WIDTH_MAX: Final = 2000


# REQ-42：コマンドの終わりの判定の設定の既定値。設定の部品は端末の部品を import しない（CLI の起動を軽く保つため。ADR-0004）ので、
# 端末の部品（terminal/completion/defaults.py）と同じ値をここに持つ。同じであることはテスト（tests/test_config_req42.py）が確かめる
DEFAULT_STALL_SECONDS: Final = 1.0
DEFAULT_STALL_SECONDS_SERIAL: Final = 3.0
DEFAULT_PAGER_PAGE_LIMIT: Final = 500
# 止まったと見なす秒数の上限（「長く止まっている」と見なす 30 秒を超えると意味がないため）
STALL_SECONDS_MAX: Final = 30.0

# 承認から事前確認のやり直しまでの分数の既定（REQ-37。ADR-0013 の未決事項の値。上限でもある）
DEFAULT_RECONFIRM_MINUTES: Final = 30


class ApprovalStage(StrEnum):
    MANUAL = "manual"
    SEMI_AUTO = "semi_auto"
    AUTO = "auto"


class ApprovalUnit(StrEnum):
    PER_STEP = "per_step"
    PER_PLAN = "per_plan"


class ColorScheme(StrEnum):
    DARK = "dark"
    LIGHT = "light"


class CtrlV(StrEnum):
    PASTE = "paste"
    SEND = "send"


class ConfigError(Exception):
    """config.toml の誤り。``location`` に項目の場所（例: comfort.approval_unit）を持つ。"""

    def __init__(self, message: str, *, path: Path | None = None, location: str | None = None) -> None:
        self.path = path
        self.location = location
        self.message = message
        prefix = f"{path}: " if path is not None else ""
        where = f"[{location}] " if location else ""
        super().__init__(f"{prefix}{where}{message}")


@dataclass(frozen=True)
class Safety:
    approval_stage: ApprovalStage = ApprovalStage.SEMI_AUTO
    target_check_mode: bool = False
    # REQ-25：ホスト鍵が記録と違うときに、記録を新しい鍵に差し替えてつなぐか（既定はつながない。フォルダごとに上書きできる）
    host_key_auto_accept: bool = False
    # REQ-37：承認から何分たったら、送る前に事前確認をやり直すか（ADR-0013・0015）。既定は30分。短くする向きにだけ効く
    # （30分より長い値は、読むときに30分として扱う）。保護された設定ではない（CLI・画面で変える口は作らない。config.toml を手で書く）
    reconfirm_minutes: int = DEFAULT_RECONFIRM_MINUTES
    # REQ-70：全体の既定の LLM プロファイル。フォルダの設定が「引き継ぐ」のまま上まで行ったときにこの値を使う（REQ-81：画面では「全体の既定」と呼ぶ）。
    # none（許可しない・既定）・all（すべてのプロファイル）・list（選んだプロファイル）。inherit は書けない。保護された設定
    llm_profiles_default: LlmPermission = PERMISSION_NONE


@dataclass(frozen=True)
class PagerAutoAnswer:
    ai: bool = True
    human: bool = False


@dataclass(frozen=True)
class Comfort:
    approval_unit: ApprovalUnit = ApprovalUnit.PER_STEP
    pager_auto_answer: PagerAutoAnswer = field(default_factory=PagerAutoAnswer)
    # 端末ログ（ADR-0008）。置き場所が空なら、データのフォルダの下の logs/（settings/paths.py の terminal_log_directory）
    terminal_log_dir: str = ""
    terminal_log_timestamp: bool = False  # 既定はオフ（決定者の決定 2026-11-20。ADR-0008 の注記）
    terminal_log_omit_pager: bool = False
    # ファイル名の規則（strftime の書式＋{device}・{host}・{kind}。2026-11-20）。既定は今までの名前と同じ
    terminal_log_name_format: str = "%Y%m%d-%H%M%S_{device}_{kind}"
    # プレーンテキスト（色・カーソルの動きなどの制御文字を除き、見えたとおりの行にする。Tera Term と同じく既定はオン。2026-11-20）
    terminal_log_plain: bool = True
    # 利用者が足すパスワードの形（足すだけ。決まった形は消せない。terminal/prompts.py）
    password_prompts: tuple[str, ...] = ()
    # 貼り付けの待ち時間（ミリ秒。REQ-20）。行と行の間・1文字ごと。既定は 0（待たない）
    paste_line_delay_ms: int = 10  # Tera Term と同じ既定（2026-11-20）
    paste_char_delay_ms: int = 0
    # REQ-42：コマンドの終わりの判定（ADR-0011・0012）。出力が止まったと見なす秒数（通常・シリアル。0 より大きく 30 以下）、ページャを読むページ数の上限
    # （1 以上）、シェルが変わるコマンドの利用者の追加（足すだけ。既定の一覧は外せない）、ページャの表示の利用者の追加（パスワード・確認の質問の形に当たるものは誤り）。
    # 保護された設定ではない（安全を下げる設定ではなく判定の調整）。CLI・画面で変える口は作らず、config.toml を手で書く
    stall_seconds: float = DEFAULT_STALL_SECONDS
    stall_seconds_serial: float = DEFAULT_STALL_SECONDS_SERIAL
    pager_page_limit: int = DEFAULT_PAGER_PAGE_LIMIT
    shell_change_extra_commands: tuple[str, ...] = ()
    pager_display_extra: tuple[str, ...] = ()
    # 表示とキー（REQ-27）。字体の名前が空なら OS ごとの既定（``font_stack``）。保護された設定ではない
    font_family: str = ""
    font_size: int = DEFAULT_FONT_SIZE
    color_scheme: ColorScheme = ColorScheme.DARK
    ctrl_v: CtrlV = CtrlV.PASTE
    copy_on_select: bool = True
    right_click_paste: bool = True
    # 2026-11-20：Tera Term に合わせた表示の欄。スクロールで戻れる行の数・カーソルの形（block 四角・bar 縦線・underline 下線）
    scrollback_lines: int = 10000
    cursor_style: str = "block"
    # REQ-82 件33：端末のプロンプト（Cisco の ``名前#``・Linux の ``ユーザー@ホスト:…$`` など）に当たる行のプロンプトの部分へ、画面の側で色を付ける
    # （表示だけ。端末ログ・操作記録・AI に渡す文字には色の印を混ぜない。機器が色を付けた行は触らない）。色は PROMPT_COLORS のどれか
    prompt_color_enabled: bool = True
    prompt_color: str = "cyan"
    # 接続の既定値（REQ-30）。接続の欄の「古いSSH」「文字コード」「Enter の改行」「BS/DEL」の初めの値（機器一覧から接続するときは機器の欄の値）
    default_legacy_ssh: bool = False
    default_encoding: str = "utf-8"
    default_enter: str = "CR"
    default_backspace: str = "DEL"
    # 機器一覧の枠の幅（ピクセル。REQ-30）。0 は既定
    devices_pane_width: int = 0
    # REQ-31。複数行の貼り付けの前に確認の画面を出すか（既定は出さない。ADR-0027 決定5）
    paste_confirm: bool = False
    # REQ-31。切断（機器の側・人）でタブを閉じるか（既定は閉じる。つながらなかったときは閉じない）
    close_tab_on_disconnect: bool = True
    # REQ-31。接続した後に窓の大きさを変えたとき、機器へ知らせるか（既定は知らせる。ADR-0010 決定3 の注記。機器一覧の列で上書きできる）
    resize_notice_after_connect: bool = True
    # REQ-59：AI の欄の音声入力（ADR-0032 決定4。PartsPilot のオフラインの音声入力を呼ぶ）。保護された設定ではない
    voice_enabled: bool = True  # 音声入力を使う（voice-serve が無ければ効かない）
    voice_llm_correct: bool = False  # LLM で文脈を踏まえて直す（既定はオフ）
    voice_button_mode: str = "toggle"  # ボタンの押し方：toggle＝押すたびに始める・止める／hold＝押している間だけ
    voice_partspilot_cli: str = ""  # PartsPilot の CLI の場所（空なら自動で探す）


VOICE_BUTTON_MODES: Final = ("toggle", "hold")
# 画面の「音声入力」タブの欄（REQ-59。REQ-81 で AI タブから移した。``save_voice_fields`` が入れ替える欄）
VOICE_FIELDS: Final = ("voice_enabled", "voice_llm_correct", "voice_button_mode", "voice_partspilot_cli")


# 画面の「表示とキー」の欄が持つ7つ（``replace_display_keys`` が入れ替える欄。REQ-31：貼り付けの確認を足した）
DISPLAY_KEY_FIELDS: Final = (
    "font_family", "font_size", "color_scheme", "ctrl_v", "copy_on_select", "right_click_paste", "paste_confirm",
    "scrollback_lines", "cursor_style", "prompt_color_enabled", "prompt_color",  # REQ-82 件33：プロンプトの色
)
# 画面の「接続」「端末ログ」のタブと、機器一覧の幅の欄（REQ-30。``save_comfort_fields`` が入れ替える欄。表示とキーと安全の欄は含まない）
CONNECT_FIELDS: Final = (
    "default_legacy_ssh", "default_encoding", "default_enter", "default_backspace",
    "close_tab_on_disconnect", "resize_notice_after_connect",  # REQ-31
    "paste_line_delay_ms", "paste_char_delay_ms",  # 2026-11-20：画面から変えられるようにした（Tera Term の「貼り付けの行間遅延」）
)
TERMINAL_LOG_FIELDS: Final = ("terminal_log_dir", "terminal_log_timestamp", "terminal_log_omit_pager", "terminal_log_name_format",
                               "terminal_log_plain")
LAYOUT_FIELDS: Final = ("devices_pane_width",)
COMFORT_EXTRA_FIELDS: Final = (*CONNECT_FIELDS, *TERMINAL_LOG_FIELDS, *LAYOUT_FIELDS)


# 設定の覚え方（REQ-33。ADR-0028 決定5）。persistent＝① 完全に覚える（既定）・file＝② ファイルがあれば覚える・memory＝③ 閉じたら必ず忘れる
STORAGE_PERSISTENT: Final = "persistent"
STORAGE_FILE: Final = "file"
STORAGE_MEMORY: Final = "memory"
STORAGE_MODES: Final = (STORAGE_PERSISTENT, STORAGE_FILE, STORAGE_MEMORY)

# config.toml を書く口が順番に書くための鍵（保護された設定の書き込み・表示とキーの保存・[storage] の保存が同じ鍵で書く）
CONFIG_FILE_LOCK: Final = threading.RLock()


@dataclass(frozen=True)
class Storage:
    """設定の覚え方（REQ-33）。モードと、②の前回のファイルの場所（絶対パス。無ければ空）だけを、手元の config.toml に覚える。"""

    mode: str = STORAGE_PERSISTENT
    last_file: str = ""


# 画面の見た目の設定（``[gui]``。REQ-76。ADR-0040 決定2）。キャラクターを出すか。表示とキーのタブのチェックと CLI の ``config set`` が書く
GUI_FIELDS: Final = ("character", "auto_update_check")


@dataclass(frozen=True)
class Gui:
    """``[gui]``。``character``＝キャラクターを出すか、``auto_update_check``＝起動したときに新しい版を確認するか（REQ-89）。
    どちらも既定は偽。真偽でない値は誤りにせず偽として読む。"""

    character: bool = False
    auto_update_check: bool = False


_LLM_PART_NAME = re.compile(r"[a-z0-9_]+")  # 部品の名前の形（parts/spec.py の NAME_PATTERN と同じ。settings は部品を import できない）


@dataclass(frozen=True)
class LlmRoles:
    """部品の役割（fast・strong）ごと・部品ごとに使う LLM のプロファイル（``[llm]``。REQ-57 B-1）。値はプロファイルの id。

    空＝「AI の欄で選んだプロファイル（主のプロファイル）」。``part_profiles`` は詳細設定（部品の名前 → プロファイルの id）で、
    無い部品は役割の設定に従う。消えたプロファイルを指していても誤りにしない（呼ぶときに主へ戻す）。
    読めない値（id の形でない・文字でない・表でない・部品の名前の形でない）は誤りにせず、その行を使わず ``warnings`` に残す
    （文は場所だけで値は入れない。知らない部品の名前は settings では分からないので、流れの層が見る）。
    """

    fast_profile: str = ""
    strong_profile: str = ""
    part_profiles: tuple[tuple[str, str], ...] = ()
    warnings: tuple[str, ...] = ()

    def of_role(self, role: str) -> str:
        return {"fast": self.fast_profile, "strong": self.strong_profile}.get(role, "")

    def of_part(self, part_name: str) -> str:
        return dict(self.part_profiles).get(part_name, "")


@dataclass(frozen=True)
class Config:
    schema_version: str = SCHEMA_VERSION
    safety: Safety = field(default_factory=Safety)
    comfort: Comfort = field(default_factory=Comfort)
    storage: Storage = field(default_factory=Storage)
    llm: LlmRoles = field(default_factory=LlmRoles)
    gui: Gui = field(default_factory=Gui)


def _table(value: Any, location: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConfigError("表（テーブル）で書く必要があります", location=location)
    return value


def _check_keys(table: dict[str, Any], allowed: tuple[str, ...], prefix: str) -> None:
    for key in table:
        if key not in allowed:
            where = f"{prefix}.{key}" if prefix else key
            raise ConfigError("知らない項目です", location=where)


def _enum_value(table: dict[str, Any], key: str, enum_cls: type[StrEnum], default: StrEnum, prefix: str):
    if key not in table:
        return default
    where = f"{prefix}.{key}"
    value = table[key]
    if not isinstance(value, str):
        raise ConfigError("文字で書く必要があります", location=where)
    try:
        return enum_cls(value)
    except ValueError:
        choices = " / ".join(member.value for member in enum_cls)
        raise ConfigError(f"知らない値です（{value!r}）。使えるのは {choices}", location=where) from None


def _bool_value(table: dict[str, Any], key: str, default: bool, prefix: str) -> bool:
    if key not in table:
        return default
    value = table[key]
    if not isinstance(value, bool):
        raise ConfigError("true か false で書く必要があります", location=f"{prefix}.{key}")
    return value


def _llm_default_value(table: dict[str, Any], key: str, default: LlmPermission, prefix: str) -> LlmPermission:
    """全体の既定の LLM の許可（REQ-70）。"none"・"all"・プロファイルの ID の並び（1件以上）だけ。"inherit" などは誤り。"""
    if key not in table:
        return default
    where = f"{prefix}.{key}"
    value = table[key]
    if isinstance(value, str):
        if value == NO_PERMISSION:
            return PERMISSION_NONE
        if value == ALL_MODE:
            return PERMISSION_ALL
        raise ConfigError(f'"{NO_PERMISSION}"・"{ALL_MODE}"・プロファイルの ID の並びのどれかで書く必要があります', location=where)
    if isinstance(value, list):
        if not ids_valid(value):
            raise ConfigError("プロファイルの ID の並び（1件以上・重ならない・default か 32 文字の小文字の 16 進数）で書く必要があります", location=where)
        return permission_of(value)
    raise ConfigError(f'"{NO_PERMISSION}"・"{ALL_MODE}"・プロファイルの ID の並びのどれかで書く必要があります', location=where)


def _llm_default_text(permission: LlmPermission) -> str:
    """render_config に書く形。"""
    if permission.mode == "list":
        return "[" + ", ".join(_toml_string(item) for item in permission.profile_ids) + "]"
    return _toml_string(permission.mode)


def _reconfirm_minutes_value(table: dict[str, Any], key: str, default: int, prefix: str) -> int:
    """承認から事前確認のやり直しまでの分数。1 以上の整数だけ（真偽値・0 以下・小数・文字は誤り）。
    30 を超える値は誤りにせず、30 として扱う（短くする向きにだけ効く）。"""
    if key not in table:
        return default
    where = f"{prefix}.{key}"
    value = table[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"1 以上の整数（分）で書く必要があります（{DEFAULT_RECONFIRM_MINUTES} 分より長い値は {DEFAULT_RECONFIRM_MINUTES} 分として扱います）", location=where)
    if value < 1:
        raise ConfigError(f"1 以上の整数（分）で書く必要があります（{value}）", location=where)
    return min(value, DEFAULT_RECONFIRM_MINUTES)


def _stall_seconds_value(table: dict[str, Any], key: str, default: float, prefix: str) -> float:
    """止まったと見なす秒数。0 より大きく 30 以下の数（真偽値・文字・0 以下・30 超は誤り）。"""
    if key not in table:
        return default
    where = f"{prefix}.{key}"
    value = table[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"0 より大きく {STALL_SECONDS_MAX:g} 以下の数（秒）で書く必要があります", location=where)
    if not 0 < value <= STALL_SECONDS_MAX:
        raise ConfigError(f"0 より大きく {STALL_SECONDS_MAX:g} 以下の数（秒）で書く必要があります（{value}）", location=where)
    return float(value)


def _page_limit_value(table: dict[str, Any], key: str, default: int, prefix: str) -> int:
    """ページャを読むページ数の上限。1 以上の整数だけ。"""
    if key not in table:
        return default
    where = f"{prefix}.{key}"
    value = table[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError("1 以上の整数で書く必要があります", location=where)
    if value < 1:
        raise ConfigError(f"1 以上の整数で書く必要があります（{value}）", location=where)
    return value


def _name_format_value(table: dict[str, Any], key: str, default: str, prefix: str) -> str:
    """端末ログのファイル名の規則（strftime の書式＋{device}・{host}・{kind}）。"""
    if key not in table:
        return default
    value = table[key]
    if not isinstance(value, str):
        raise ConfigError("文字で書く必要があります", location=f"{prefix}.{key}")
    from commandpilot.terminal.logs.naming import check_name_format

    try:
        return check_name_format(value)
    except ValueError as exc:
        raise ConfigError(str(exc), location=f"{prefix}.{key}") from None


def _log_dir_value(table: dict[str, Any], key: str, default: str, prefix: str) -> str:
    """端末ログの置き場所。空なら既定。書くなら絶対パス（先頭の ~ は使える）。"""
    if key not in table:
        return default
    where = f"{prefix}.{key}"
    value = table[key]
    if not isinstance(value, str):
        raise ConfigError("文字で書く必要があります", location=where)
    if value == "":
        return value
    if not value.strip() or "\x00" in value:
        raise ConfigError("置き場所が空白だけ、または使えない文字を含んでいます", location=where)
    if not os.path.isabs(os.path.expanduser(value)):
        raise ConfigError(
            f"絶対パスで書く必要があります（{value!r}）。空にすると、データのフォルダの下の logs を使います",
            location=where,
        )
    return value


def _cli_path_value(table: dict[str, Any], key: str, default: str, prefix: str) -> str:
    """PartsPilot の CLI の場所（REQ-59）。空なら自動で探す。書くなら絶対パス（先頭の ~ は使える）。見つかるかは、使うときに確かめる。"""
    if key not in table:
        return default
    where = f"{prefix}.{key}"
    value = table[key]
    if not isinstance(value, str):
        raise ConfigError("文字で書く必要があります", location=where)
    if value == "":
        return value
    if not value.strip() or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ConfigError("場所が空白だけ、または使えない文字（制御文字）を含んでいます", location=where)
    if value != value.strip():
        raise ConfigError("場所の前後に空白があります", location=where)
    if not os.path.isabs(os.path.expanduser(value)):
        raise ConfigError(f"絶対パスで書く必要があります（{value!r}）。空にすると、自動で探します", location=where)
    return value


CURSOR_STYLES: Final = ("block", "bar", "underline")
PROMPT_COLORS: Final = ("cyan", "green", "yellow", "magenta", "blue")  # REQ-82 件33：プロンプトの色の選択肢。既定は cyan
SCROLLBACK_MIN: Final = 100
SCROLLBACK_MAX: Final = 100000


def _scrollback_value(table: dict[str, Any], key: str, default: int, prefix: str) -> int:
    """スクロールで戻れる行の数（100〜100000）。"""
    if key not in table:
        return default
    value = table[key]
    if type(value) is not int or not SCROLLBACK_MIN <= value <= SCROLLBACK_MAX:
        raise ConfigError(f"{SCROLLBACK_MIN}〜{SCROLLBACK_MAX} の整数にしてください", location=f"{prefix}.{key}")
    return value


def _delay_value(table: dict[str, Any], key: str, default: int, prefix: str) -> int:
    """待ち時間（ミリ秒）。0 以上の整数だけ（真偽値・負の数・小数は誤り）。上限は設けない。"""
    if key not in table:
        return default
    value = table[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError("0 以上の整数（ミリ秒）で書く必要があります", location=f"{prefix}.{key}")
    if value < 0:
        raise ConfigError(f"0 以上の整数（ミリ秒）で書く必要があります（{value}）", location=f"{prefix}.{key}")
    return value


def check_font_family(value: str, where: str = "comfort.font_family") -> None:
    """字体の名前。空なら OS の既定。書くなら名前を1つだけ（空白だけ・制御文字・引用符・バックスラッシュ・; , { } < > は誤り）。"""
    if value == "":
        return
    if not value.strip():
        raise ConfigError("フォント名が空白だけです。空にすると、OS ごとの既定を使います", location=where)
    for char in value:
        if unicodedata.category(char) == "Cc":
            raise ConfigError("フォント名に制御文字（改行・タブなど）は使えません", location=where)
        if char in FONT_NAME_FORBIDDEN:
            raise ConfigError(
                f"フォント名に使えない文字（{char!r}）があります。名前は1つだけ、引用符・バックスラッシュ・; , {{ }} < > なしで書きます",
                location=where,
            )


def _font_family_value(table: dict[str, Any], key: str, default: str, prefix: str) -> str:
    if key not in table:
        return default
    where = f"{prefix}.{key}"
    value = table[key]
    if not isinstance(value, str):
        raise ConfigError("文字で書く必要があります", location=where)
    check_font_family(value, where)
    return value


def check_font_size(value: object, where: str = "comfort.font_size") -> int:
    """字の大きさ。8〜48 の整数だけ（真偽値・小数・文字・範囲外は誤り）。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{FONT_SIZE_MIN}〜{FONT_SIZE_MAX} の整数で書く必要があります", location=where)
    if not FONT_SIZE_MIN <= value <= FONT_SIZE_MAX:
        raise ConfigError(f"{FONT_SIZE_MIN}〜{FONT_SIZE_MAX} の整数で書く必要があります（{value}）", location=where)
    return value


def _font_size_value(table: dict[str, Any], key: str, default: int, prefix: str) -> int:
    if key not in table:
        return default
    return check_font_size(table[key], f"{prefix}.{key}")


def check_pane_width(value: object, where: str = "comfort.devices_pane_width") -> int:
    """機器一覧の枠の幅。0（既定）か、160〜2000 の整数（ピクセル）だけ（真偽値・小数・文字・範囲外は誤り）。"""
    message = f"0（既定）か、{PANE_WIDTH_MIN}〜{PANE_WIDTH_MAX} の整数（ピクセル）で書く必要があります"
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(message, location=where)
    if value != 0 and not PANE_WIDTH_MIN <= value <= PANE_WIDTH_MAX:
        raise ConfigError(f"{message}（{value}）", location=where)
    return value


def _pane_width_value(table: dict[str, Any], key: str, default: int, prefix: str) -> int:
    if key not in table:
        return default
    return check_pane_width(table[key], f"{prefix}.{key}")


def _choice_value(table: dict[str, Any], key: str, choices: tuple[str, ...], default: str, prefix: str) -> str:
    """決まった文字のどれか（接続の既定値）。"""
    if key not in table:
        return default
    where = f"{prefix}.{key}"
    value = table[key]
    if not isinstance(value, str):
        raise ConfigError("文字で書く必要があります", location=where)
    if value not in choices:
        raise ConfigError(f"知らない値です（{value!r}）。使えるのは {' / '.join(choices)}", location=where)
    return value


def default_font_families(platform: str | None = None) -> tuple[str, ...]:
    """OS ごとの既定の字体（REQ-31：Tera Term に近づける）。Windows は「ＭＳ ゴシック」「MS Gothic」のあと Consolas・Cascadia Mono、
    Mac は「Osaka−等幅」「Osaka-Mono」のあと Menlo・Monaco（最近の macOS には Osaka が無いことがある。無ければ次の字体が使われる）。
    そのほかは今までと同じ並び。"""
    platform = sys.platform if platform is None else platform
    if platform == "win32":
        return ("ＭＳ ゴシック", "MS Gothic", "Consolas", "Cascadia Mono")
    if platform == "darwin":
        return ("Osaka−等幅", "Osaka-Mono", "Menlo", "Monaco")
    return ("Consolas", "Cascadia Mono", "Menlo")


_PLAIN_FONT_NAME = re.compile(r"[A-Za-z0-9_-]+")


def _font_item(name: str) -> str:
    """CSS の font-family の1つの名前。英数字・_・- だけの名前はそのまま、全角・空白・記号を含む名前は引用符で囲む。"""
    return name if _PLAIN_FONT_NAME.fullmatch(name) else f'"{name}"'


def font_stack(font_family: str, platform: str | None = None) -> str:
    """端末へ渡す字体の指定（CSS の font-family の形）。名前を書いたときは、その名前を先頭に置き、後ろに OS の既定と monospace を続ける
    （その字体が無い PC でも崩れない）。空なら OS の既定だけ。"""
    defaults = default_font_families(platform)
    name = font_family.strip()
    # OS の既定の名前は、英数字だけのもの以外（空白・全角・記号を含むもの）を引用符で囲む
    parts = [_font_item(item) for item in defaults if item != name]
    if name:
        # 人が書いた名前は、常に引用符で囲む（0xProto・Input.Mono・M+1m・inherit のように、囲まないと CSS の識別子にならず
        # 指定全体が捨てられる名前がある。引用符・バックスラッシュ・制御文字は確かめで断っているので、囲んでも壊れない）
        parts.insert(0, f'"{name}"')
    return ", ".join(parts) + ", monospace"


def _string_list_value(table: dict[str, Any], key: str, default: tuple[str, ...], prefix: str) -> tuple[str, ...]:
    if key not in table:
        return default
    where = f"{prefix}.{key}"
    value = table[key]
    if not isinstance(value, list):
        raise ConfigError('文字の並び（["...", ...]）で書く必要があります', location=where)
    for item in value:
        if not isinstance(item, str):
            raise ConfigError("文字の並びの中は、すべて文字で書く必要があります", location=where)
        if not item.strip():
            raise ConfigError("空の文字は書けません（どの行にも当たってしまいます）", location=where)
    return tuple(value)


def _shell_change_value(table: dict[str, Any], key: str, default: tuple[str, ...], prefix: str) -> tuple[str, ...]:
    """シェルが変わるコマンドの利用者の追加。REQ-35 の検査（空・語に分けられないものは誤り）を通す。既定の一覧は外せない（足すだけ）。"""
    items = _string_list_value(table, key, default, prefix)
    if not items:
        return items
    from commandpilot.terminal.completion.shell_change import ShellChangeListError, normalize_additions  # 使うときまで読み込まない

    try:
        normalize_additions(items)
    except ShellChangeListError as exc:
        raise ConfigError(str(exc), location=f"{prefix}.{key}") from None
    return items


def _pager_display_value(table: dict[str, Any], key: str, default: tuple[str, ...], prefix: str) -> tuple[str, ...]:
    """ページャの表示の利用者の追加。REQ-35 の検査（足した形で自動に送るのは Space・q だけ。パスワード・確認の質問の形に当たる値は断る）を通す。
    通らない値は誤りにして、効かせない。"""
    items = _string_list_value(table, key, default, prefix)
    if not items:
        return items
    from commandpilot.terminal.completion.classify import PagerAdditionError, check_pager_additions  # 使うときまで読み込まない

    try:
        return check_pager_additions(items)
    except PagerAdditionError as exc:
        raise ConfigError(str(exc), location=f"{prefix}.{key}") from None


def parse_config(data: dict[str, Any]) -> Config:
    """TOML を読んだ辞書から ``Config`` を作る。"""
    _check_keys(data, ("schema_version", "safety", "comfort", "storage", "llm", "gui"), "")
    if "schema_version" not in data:
        raise ConfigError("schema_version がありません", location="schema_version")
    version = data["schema_version"]
    if not isinstance(version, str) or version != SCHEMA_VERSION:
        raise ConfigError(
            f'schema_version は文字の "{SCHEMA_VERSION}" である必要があります（{version!r}）',
            location="schema_version",
        )

    defaults = Config()

    safety_table = _table(data.get("safety", {}), "safety")
    _check_keys(
        safety_table,
        ("approval_stage", "target_check_mode", "host_key_auto_accept", "reconfirm_minutes", "llm_profiles_default"),
        "safety",
    )
    safety = Safety(
        approval_stage=_enum_value(
            safety_table, "approval_stage", ApprovalStage, defaults.safety.approval_stage, "safety"
        ),
        target_check_mode=_bool_value(
            safety_table, "target_check_mode", defaults.safety.target_check_mode, "safety"
        ),
        host_key_auto_accept=_bool_value(
            safety_table, "host_key_auto_accept", defaults.safety.host_key_auto_accept, "safety"
        ),
        reconfirm_minutes=_reconfirm_minutes_value(
            safety_table, "reconfirm_minutes", defaults.safety.reconfirm_minutes, "safety"
        ),
        llm_profiles_default=_llm_default_value(
            safety_table, "llm_profiles_default", defaults.safety.llm_profiles_default, "safety"
        ),
    )

    comfort_table = _table(data.get("comfort", {}), "comfort")
    _check_keys(
        comfort_table,
        (
            "approval_unit",
            "pager_auto_answer",
            "terminal_log_dir",
            "terminal_log_timestamp",
            "terminal_log_omit_pager",
            "terminal_log_name_format",
            "terminal_log_plain",
            "password_prompts",
            "paste_line_delay_ms",
            "paste_char_delay_ms",
            "stall_seconds",
            "stall_seconds_serial",
            "pager_page_limit",
            "shell_change_extra_commands",
            "pager_display_extra",
            *DISPLAY_KEY_FIELDS,
            *CONNECT_FIELDS,
            *LAYOUT_FIELDS,
            *VOICE_FIELDS,
        ),
        "comfort",
    )
    pager_table = _table(comfort_table.get("pager_auto_answer", {}), "comfort.pager_auto_answer")
    _check_keys(pager_table, ("ai", "human"), "comfort.pager_auto_answer")
    pager_defaults = defaults.comfort.pager_auto_answer
    comfort = Comfort(
        approval_unit=_enum_value(
            comfort_table, "approval_unit", ApprovalUnit, defaults.comfort.approval_unit, "comfort"
        ),
        pager_auto_answer=PagerAutoAnswer(
            ai=_bool_value(pager_table, "ai", pager_defaults.ai, "comfort.pager_auto_answer"),
            human=_bool_value(pager_table, "human", pager_defaults.human, "comfort.pager_auto_answer"),
        ),
        terminal_log_dir=_log_dir_value(
            comfort_table, "terminal_log_dir", defaults.comfort.terminal_log_dir, "comfort"
        ),
        terminal_log_timestamp=_bool_value(
            comfort_table, "terminal_log_timestamp", defaults.comfort.terminal_log_timestamp, "comfort"
        ),
        terminal_log_omit_pager=_bool_value(
            comfort_table, "terminal_log_omit_pager", defaults.comfort.terminal_log_omit_pager, "comfort"
        ),
        terminal_log_name_format=_name_format_value(
            comfort_table, "terminal_log_name_format", defaults.comfort.terminal_log_name_format, "comfort"
        ),
        terminal_log_plain=_bool_value(comfort_table, "terminal_log_plain", defaults.comfort.terminal_log_plain, "comfort"),
        password_prompts=_string_list_value(
            comfort_table, "password_prompts", defaults.comfort.password_prompts, "comfort"
        ),
        paste_line_delay_ms=_delay_value(
            comfort_table, "paste_line_delay_ms", defaults.comfort.paste_line_delay_ms, "comfort"
        ),
        paste_char_delay_ms=_delay_value(
            comfort_table, "paste_char_delay_ms", defaults.comfort.paste_char_delay_ms, "comfort"
        ),
        stall_seconds=_stall_seconds_value(comfort_table, "stall_seconds", defaults.comfort.stall_seconds, "comfort"),
        stall_seconds_serial=_stall_seconds_value(
            comfort_table, "stall_seconds_serial", defaults.comfort.stall_seconds_serial, "comfort"
        ),
        pager_page_limit=_page_limit_value(comfort_table, "pager_page_limit", defaults.comfort.pager_page_limit, "comfort"),
        shell_change_extra_commands=_shell_change_value(
            comfort_table, "shell_change_extra_commands", defaults.comfort.shell_change_extra_commands, "comfort"
        ),
        pager_display_extra=_pager_display_value(
            comfort_table, "pager_display_extra", defaults.comfort.pager_display_extra, "comfort"
        ),
        font_family=_font_family_value(comfort_table, "font_family", defaults.comfort.font_family, "comfort"),
        font_size=_font_size_value(comfort_table, "font_size", defaults.comfort.font_size, "comfort"),
        color_scheme=_enum_value(
            comfort_table, "color_scheme", ColorScheme, defaults.comfort.color_scheme, "comfort"
        ),
        ctrl_v=_enum_value(comfort_table, "ctrl_v", CtrlV, defaults.comfort.ctrl_v, "comfort"),
        copy_on_select=_bool_value(
            comfort_table, "copy_on_select", defaults.comfort.copy_on_select, "comfort"
        ),
        right_click_paste=_bool_value(
            comfort_table, "right_click_paste", defaults.comfort.right_click_paste, "comfort"
        ),
        scrollback_lines=_scrollback_value(comfort_table, "scrollback_lines", defaults.comfort.scrollback_lines, "comfort"),
        cursor_style=_choice_value(comfort_table, "cursor_style", CURSOR_STYLES, defaults.comfort.cursor_style, "comfort"),
        prompt_color_enabled=_bool_value(
            comfort_table, "prompt_color_enabled", defaults.comfort.prompt_color_enabled, "comfort"
        ),
        prompt_color=_choice_value(comfort_table, "prompt_color", PROMPT_COLORS, defaults.comfort.prompt_color, "comfort"),
        default_legacy_ssh=_bool_value(
            comfort_table, "default_legacy_ssh", defaults.comfort.default_legacy_ssh, "comfort"
        ),
        default_encoding=_choice_value(
            comfort_table, "default_encoding", CONNECT_ENCODINGS, defaults.comfort.default_encoding, "comfort"
        ),
        default_enter=_choice_value(
            comfort_table, "default_enter", CONNECT_ENTERS, defaults.comfort.default_enter, "comfort"
        ),
        default_backspace=_choice_value(
            comfort_table, "default_backspace", CONNECT_BACKSPACES, defaults.comfort.default_backspace, "comfort"
        ),
        devices_pane_width=_pane_width_value(
            comfort_table, "devices_pane_width", defaults.comfort.devices_pane_width, "comfort"
        ),
        paste_confirm=_bool_value(comfort_table, "paste_confirm", defaults.comfort.paste_confirm, "comfort"),
        close_tab_on_disconnect=_bool_value(
            comfort_table, "close_tab_on_disconnect", defaults.comfort.close_tab_on_disconnect, "comfort"
        ),
        resize_notice_after_connect=_bool_value(
            comfort_table, "resize_notice_after_connect", defaults.comfort.resize_notice_after_connect, "comfort"
        ),
        voice_enabled=_bool_value(comfort_table, "voice_enabled", defaults.comfort.voice_enabled, "comfort"),
        voice_llm_correct=_bool_value(comfort_table, "voice_llm_correct", defaults.comfort.voice_llm_correct, "comfort"),
        voice_button_mode=_choice_value(
            comfort_table, "voice_button_mode", VOICE_BUTTON_MODES, defaults.comfort.voice_button_mode, "comfort"
        ),
        voice_partspilot_cli=_cli_path_value(
            comfort_table, "voice_partspilot_cli", defaults.comfort.voice_partspilot_cli, "comfort"
        ),
    )
    storage_table = _table(data.get("storage", {}), "storage")
    _check_keys(storage_table, ("mode", "last_file"), "storage")
    storage = Storage(
        mode=_choice_value(storage_table, "mode", STORAGE_MODES, defaults.storage.mode, "storage"),
        last_file=_last_file_value(storage_table, "last_file", defaults.storage.last_file, "storage"),
    )
    llm = _llm_roles(_table(data.get("llm", {}), "llm"))
    gui = _gui(_table(data.get("gui", {}), "gui"))
    return Config(schema_version=version, safety=safety, comfort=comfort, storage=storage, llm=llm, gui=gui)


def _gui(table: dict[str, Any]) -> Gui:
    """``[gui]`` を読む。知らない項目は誤り（ほかの表と同じ）。``character``・``auto_update_check`` が true・false でないときは、誤りにせず偽として読む。"""
    _check_keys(table, GUI_FIELDS, "gui")
    character = table.get("character", False)
    auto_update_check = table.get("auto_update_check", False)
    return Gui(
        character=character if isinstance(character, bool) else False,
        auto_update_check=auto_update_check if isinstance(auto_update_check, bool) else False,
    )


def _is_role_profile_id(value: object) -> bool:
    """役割・部品の設定の値の形：プロファイルの id（default か32文字の小文字の16進）。"""
    return isinstance(value, str) and (value == "default" or re.fullmatch(r"[0-9a-f]{32}", value) is not None)


def _llm_roles(table: dict[str, Any]) -> LlmRoles:
    """``[llm]`` を読む。知らない項目は誤り（ほかの表と同じ）。値が読めないときは誤りにせず、その行を使わず警告に残す。"""
    _check_keys(table, ("fast_profile", "strong_profile", "part_profiles"), "llm")
    warnings: list[str] = []
    chosen: dict[str, str] = {}
    for key in ("fast_profile", "strong_profile"):
        value = table.get(key, "")
        if value == "" or _is_role_profile_id(value):
            chosen[key] = value
        else:
            chosen[key] = ""
            warnings.append(f"[llm] {key} の値がプロファイルの id の形ではないので、この行は使いません")
    parts: list[tuple[str, str]] = []
    raw_parts = table.get("part_profiles", {})
    if not isinstance(raw_parts, dict):
        warnings.append("[llm] part_profiles が表（テーブル）ではないので、この項目は使いません")
    else:
        for name, value in raw_parts.items():
            if not isinstance(name, str) or _LLM_PART_NAME.fullmatch(name) is None:
                warnings.append("[llm.part_profiles] パーツの名前の形が違う行があるので、その行は使いません")
            elif value == "":
                continue  # 空は「役割の設定に従う」と同じ
            elif not _is_role_profile_id(value):
                warnings.append(f"[llm.part_profiles] {name} の値がプロファイルの id の形ではないので、この行は使いません")
            else:
                parts.append((name, value))
    return LlmRoles(chosen["fast_profile"], chosen["strong_profile"], tuple(parts), tuple(warnings))


def check_last_file(value: object, where: str = "storage.last_file") -> str:
    """②の前回のファイルの場所。空か、絶対パス（制御文字は不可。先頭の ~ は受けない）。"""
    if not isinstance(value, str):
        raise ConfigError("文字で書く必要があります", location=where)
    if value == "":
        return value
    if not value.strip() or any(unicodedata.category(char) == "Cc" for char in value):
        raise ConfigError("場所が空白だけ、または制御文字を含んでいます", location=where)
    if not os.path.isabs(value):
        raise ConfigError(f"絶対パスで書く必要があります（{value!r}）。空にすると、前回のファイルは無いものとして扱います", location=where)
    return value


def _last_file_value(table: dict[str, Any], key: str, default: str, prefix: str) -> str:
    if key not in table:
        return default
    return check_last_file(table[key], f"{prefix}.{key}")


def load_config(path: Path) -> Config:
    """config.toml を読む。無ければ既定値を返す（ファイルは作らない）。"""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return Config()
    except OSError as exc:
        raise ConfigError(f"読めません（{exc.strerror or type(exc).__name__}）", path=path) from exc
    try:
        # Windows のメモ帳が付ける先頭の印（BOM）は受け付ける
        text = raw.decode("utf-8-sig")
        data = tomllib.loads(text)
    except UnicodeDecodeError as exc:
        raise ConfigError("UTF-8 の文字として読めません", path=path) from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"TOML として読めません（{exc}）", path=path) from exc
    try:
        return parse_config(data)
    except ConfigError as exc:
        raise ConfigError(exc.message, path=path, location=exc.location) from None


def _bool_text(value: bool) -> str:
    return "true" if value else "false"


def _float_text(value: float) -> str:
    """TOML の小数（整数に見える値も 1.0 の形で書く）。"""
    return repr(float(value))


def _toml_string(value: str) -> str:
    """TOML の基本の文字列（Windows のパスの \\ や引用符を TOML の決まりどおりに書く）。"""
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def render_config(config: Config) -> str:
    """全部の項目を ADR-0005 の例と同じ形の TOML にする。"""
    return (
        f'schema_version = "{config.schema_version}"\n'
        "\n"
        "[safety]\n"
        f'approval_stage = "{config.safety.approval_stage.value}"\n'
        f"target_check_mode = {_bool_text(config.safety.target_check_mode)}\n"
        f"host_key_auto_accept = {_bool_text(config.safety.host_key_auto_accept)}\n"
        f"reconfirm_minutes = {config.safety.reconfirm_minutes}\n"
        f"llm_profiles_default = {_llm_default_text(config.safety.llm_profiles_default)}\n"
        "\n"
        "[comfort]\n"
        f'approval_unit = "{config.comfort.approval_unit.value}"\n'
        f"pager_auto_answer.ai = {_bool_text(config.comfort.pager_auto_answer.ai)}\n"
        f"pager_auto_answer.human = {_bool_text(config.comfort.pager_auto_answer.human)}\n"
        f"terminal_log_dir = {_toml_string(config.comfort.terminal_log_dir)}\n"
        f"terminal_log_timestamp = {_bool_text(config.comfort.terminal_log_timestamp)}\n"
        f"terminal_log_omit_pager = {_bool_text(config.comfort.terminal_log_omit_pager)}\n"
        f"terminal_log_name_format = {_toml_string(config.comfort.terminal_log_name_format)}\n"
        f"terminal_log_plain = {_bool_text(config.comfort.terminal_log_plain)}\n"
        f"password_prompts = [{', '.join(_toml_string(item) for item in config.comfort.password_prompts)}]\n"
        f"paste_line_delay_ms = {config.comfort.paste_line_delay_ms}\n"
        f"paste_char_delay_ms = {config.comfort.paste_char_delay_ms}\n"
        f"stall_seconds = {_float_text(config.comfort.stall_seconds)}\n"
        f"stall_seconds_serial = {_float_text(config.comfort.stall_seconds_serial)}\n"
        f"pager_page_limit = {config.comfort.pager_page_limit}\n"
        f"shell_change_extra_commands = [{', '.join(_toml_string(item) for item in config.comfort.shell_change_extra_commands)}]\n"
        f"pager_display_extra = [{', '.join(_toml_string(item) for item in config.comfort.pager_display_extra)}]\n"
        f"font_family = {_toml_string(config.comfort.font_family)}\n"
        f"font_size = {config.comfort.font_size}\n"
        f'color_scheme = "{config.comfort.color_scheme.value}"\n'
        f'ctrl_v = "{config.comfort.ctrl_v.value}"\n'
        f"copy_on_select = {_bool_text(config.comfort.copy_on_select)}\n"
        f"right_click_paste = {_bool_text(config.comfort.right_click_paste)}\n"
        f"scrollback_lines = {config.comfort.scrollback_lines}\n"
        f'cursor_style = "{config.comfort.cursor_style}"\n'
        f"prompt_color_enabled = {_bool_text(config.comfort.prompt_color_enabled)}\n"
        f'prompt_color = "{config.comfort.prompt_color}"\n'
        f"default_legacy_ssh = {_bool_text(config.comfort.default_legacy_ssh)}\n"
        f'default_encoding = "{config.comfort.default_encoding}"\n'
        f'default_enter = "{config.comfort.default_enter}"\n'
        f'default_backspace = "{config.comfort.default_backspace}"\n'
        f"devices_pane_width = {config.comfort.devices_pane_width}\n"
        f"paste_confirm = {_bool_text(config.comfort.paste_confirm)}\n"
        f"close_tab_on_disconnect = {_bool_text(config.comfort.close_tab_on_disconnect)}\n"
        f"resize_notice_after_connect = {_bool_text(config.comfort.resize_notice_after_connect)}\n"
        f"voice_enabled = {_bool_text(config.comfort.voice_enabled)}\n"
        f"voice_llm_correct = {_bool_text(config.comfort.voice_llm_correct)}\n"
        f'voice_button_mode = "{config.comfort.voice_button_mode}"\n'
        f"voice_partspilot_cli = {_toml_string(config.comfort.voice_partspilot_cli)}\n"
        "\n"
        "[storage]\n"
        f'mode = "{config.storage.mode}"\n'
        f"last_file = {_toml_string(config.storage.last_file)}\n"
        "\n"
        "[gui]\n"
        f"character = {_bool_text(config.gui.character)}\n"
        f"auto_update_check = {_bool_text(config.gui.auto_update_check)}\n"
        "\n"
        "[llm]\n"
        f"fast_profile = {_toml_string(config.llm.fast_profile)}\n"
        f"strong_profile = {_toml_string(config.llm.strong_profile)}\n"
        "\n"
        "[llm.part_profiles]\n"
        + "".join(f"{name} = {_toml_string(profile_id)}\n" for name, profile_id in config.llm.part_profiles)
    )


def save_config(config: Config, path: Path) -> None:
    """頼まれたときだけ呼ぶ。同じフォルダの一時ファイルに書いてから置き換える。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(render_config(config))
            handle.flush()
            os.fsync(handle.fileno())  # 置き換える前にディスクへ（devices.json と同じ。電源が落ちても空のファイルにならないように）
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def parse_display_keys(values: Mapping[str, Any]) -> dict[str, Any]:
    """画面から渡された「表示とキー」の欄を確かめる（渡された欄だけ。誤りは場所つきの ``ConfigError``）。
    返すのは、確かめた値（列挙は列挙の値）。知らない欄は誤り。"""
    parsed: dict[str, Any] = {}
    for key, value in values.items():
        where = f"comfort.{key}"
        if key == "font_family":
            if not isinstance(value, str):
                raise ConfigError("文字で書く必要があります", location=where)
            check_font_family(value, where)
            parsed[key] = value
        elif key == "font_size":
            parsed[key] = check_font_size(value, where)
        elif key == "color_scheme":
            parsed[key] = _enum_value({key: value}, key, ColorScheme, ColorScheme.DARK, "comfort")
        elif key == "ctrl_v":
            parsed[key] = _enum_value({key: value}, key, CtrlV, CtrlV.PASTE, "comfort")
        elif key in ("copy_on_select", "right_click_paste", "paste_confirm", "prompt_color_enabled"):
            parsed[key] = _bool_value({key: value}, key, True, "comfort")
        elif key == "prompt_color":
            parsed[key] = _choice_value({key: value}, key, PROMPT_COLORS, "cyan", "comfort")
        elif key == "scrollback_lines":
            parsed[key] = _scrollback_value({key: value}, key, 10000, "comfort")
        elif key == "cursor_style":
            parsed[key] = _choice_value({key: value}, key, CURSOR_STYLES, "block", "comfort")
        elif key in GUI_FIELDS:  # REQ-76（character）・REQ-89（auto_update_check）：画面・CLI から渡す値は true か false だけ（ファイルを読むときとちがい、ほかは入力の誤り）
            if not isinstance(value, bool):
                raise ConfigError("true か false で書く必要があります", location=f"gui.{key}")
            parsed[key] = value
        else:
            raise ConfigError("知らない項目です", location=where)
    return parsed


def replace_display_keys(config: Config, values: Mapping[str, Any]) -> Config:
    """``Config`` の「表示とキー」の欄のうち、渡された欄だけを入れ替えた ``Config`` を返す（ほかは変えない）。
    ``character`` は ``[gui]`` の欄なので、``Config.gui`` のほうを入れ替える。"""
    parsed = parse_display_keys(values)
    gui_values = {name: parsed.pop(name) for name in GUI_FIELDS if name in parsed}
    return replace(config, comfort=replace(config.comfort, **parsed), gui=replace(config.gui, **gui_values))


def save_display_keys(path: Path, values: Mapping[str, Any]) -> Config:
    """config.toml の「表示とキー」の欄だけを書き換える。ファイルを読み直し、渡された欄だけを入れ替えて保存し、保存した ``Config`` を返す。
    ファイルが読めない（壊れている）ときは ``ConfigError`` で、保存しない。安全の欄とほかの使い勝手の欄は、ファイルにある値のまま書く。
    ファイル全体を書き直すので、手で書いたコメントは消える。"""
    with CONFIG_FILE_LOCK, file_lock.locked(path):  # 読み直して書くまでの間、ほかのプロセス・スレッドの保存を入れない
        current = load_config(path)  # 読めなければ ConfigError（保存しない）。無ければ既定値
        updated = replace_display_keys(current, values)
        save_config(updated, path)
    return updated


def save_storage(path: Path, mode: str, last_file: str) -> Config:
    """config.toml の ``[storage]`` だけを書き換える（REQ-33）。ファイルを読み直し、``[storage]`` だけを入れ替えて保存し、保存した ``Config`` を返す。
    ファイルが読めない（壊れている）ときは ``ConfigError`` で、保存しない。安全の欄とほかの欄は、ファイルにある値のまま書く。
    config.toml を書く鍵の中で書く（呼び出し側は鍵を持たずに呼ぶ）。"""
    if mode not in STORAGE_MODES:
        raise ConfigError(f"知らない値です（{mode!r}）。使えるのは {' / '.join(STORAGE_MODES)}", location="storage.mode")
    last = check_last_file(last_file)
    with CONFIG_FILE_LOCK, file_lock.locked(path):
        current = load_config(path)
        updated = replace(current, storage=Storage(mode, last))
        save_config(updated, path)
    return updated


def save_llm_roles(path: Path, fast_profile: str, strong_profile: str, part_profiles: Mapping[str, str]) -> Config:
    """config.toml の ``[llm]`` だけを書き換える（REQ-57 B-1）。ファイルを読み直し、``[llm]`` だけを入れ替えて保存し、保存した ``Config`` を返す。
    ファイルが読めない（壊れている）ときは ``ConfigError`` で、保存しない。渡す値は、空か、プロファイルの id。
    消えたプロファイルの id でも誤りにしない（呼ぶときに主へ戻す）。config.toml を書く鍵の中で書く（呼び出し側は鍵を持たずに呼ぶ）。"""
    for key, value in (("fast_profile", fast_profile), ("strong_profile", strong_profile)):
        if value != "" and not _is_role_profile_id(value):
            raise ConfigError("プロファイルの id の形ではありません", location=f"llm.{key}")
    pairs: list[tuple[str, str]] = []
    for name, value in part_profiles.items():
        where = "llm.part_profiles"
        if not isinstance(name, str) or _LLM_PART_NAME.fullmatch(name) is None:
            raise ConfigError("パーツの名前の形が違います", location=where)
        if value == "":
            continue  # 空は「役割の設定に従う」（書かない）
        if not _is_role_profile_id(value):
            raise ConfigError("プロファイルの id の形ではありません", location=f"{where}.{name}")
        pairs.append((name, value))
    with CONFIG_FILE_LOCK, file_lock.locked(path):
        current = load_config(path)
        updated = replace(current, llm=LlmRoles(fast_profile, strong_profile, tuple(pairs)))
        save_config(updated, path)
    return updated


def parse_comfort_fields(values: Mapping[str, Any]) -> dict[str, Any]:
    """画面から渡された「接続」「端末ログ」のタブと機器一覧の幅の欄を確かめる（渡された欄だけ。誤りは場所つきの ``ConfigError``）。
    返すのは、確かめた値。「表示とキー」の欄・安全の欄・知らない欄は誤り（この口では書かせない）。"""
    parsed: dict[str, Any] = {}
    for key, value in values.items():
        where = f"comfort.{key}"
        if key in (
            "default_legacy_ssh", "terminal_log_timestamp", "terminal_log_omit_pager", "terminal_log_plain",
            "close_tab_on_disconnect", "resize_notice_after_connect",
        ):
            parsed[key] = _bool_value({key: value}, key, False, "comfort")
        elif key == "default_encoding":
            parsed[key] = _choice_value({key: value}, key, CONNECT_ENCODINGS, "utf-8", "comfort")
        elif key == "default_enter":
            parsed[key] = _choice_value({key: value}, key, CONNECT_ENTERS, "CR", "comfort")
        elif key == "default_backspace":
            parsed[key] = _choice_value({key: value}, key, CONNECT_BACKSPACES, "DEL", "comfort")
        elif key == "terminal_log_dir":
            parsed[key] = _log_dir_value({key: value}, key, "", "comfort")
        elif key in ("paste_line_delay_ms", "paste_char_delay_ms"):
            parsed[key] = _delay_value({key: value}, key, 0, "comfort")
        elif key == "terminal_log_name_format":
            parsed[key] = _name_format_value({key: value}, key, "", "comfort")
        elif key == "devices_pane_width":
            parsed[key] = check_pane_width(value, where)
        else:
            raise ConfigError("知らない項目です（この保存で書けるのは、接続・端末ログ・機器一覧の幅の欄だけです）", location=where)
    return parsed


def replace_comfort_fields(config: Config, values: Mapping[str, Any]) -> Config:
    """``Config`` の「接続」「端末ログ」と機器一覧の幅の欄のうち、渡された欄だけを入れ替えた ``Config`` を返す（ほかは変えない）。"""
    return replace(config, comfort=replace(config.comfort, **parse_comfort_fields(values)))


def save_comfort_fields(path: Path, values: Mapping[str, Any]) -> Config:
    """config.toml の「接続」「端末ログ」と機器一覧の幅の欄だけを書き換える（``save_display_keys`` と同じやり方）。
    ファイルが読めないときは ``ConfigError`` で、保存しない。安全の欄と、ほかの欄は、ファイルにある値のまま書く。"""
    with CONFIG_FILE_LOCK, file_lock.locked(path):  # 読み直して書くまでの間、ほかのプロセス・スレッドの保存を入れない
        current = load_config(path)
        updated = replace_comfort_fields(current, values)
        save_config(updated, path)
    return updated


def parse_voice_fields(values: Mapping[str, Any]) -> dict[str, Any]:
    """画面から渡された「音声入力」タブの欄（``VOICE_FIELDS``）を確かめる（渡された欄だけ。誤りは場所つきの ``ConfigError``）。
    返すのは、確かめた値。ほかの欄・知らない欄は誤り（この口では書かせない）。"""
    parsed: dict[str, Any] = {}
    for key, value in values.items():
        if key in ("voice_enabled", "voice_llm_correct"):
            parsed[key] = _bool_value({key: value}, key, False, "comfort")
        elif key == "voice_button_mode":
            parsed[key] = _choice_value({key: value}, key, VOICE_BUTTON_MODES, "toggle", "comfort")
        elif key == "voice_partspilot_cli":
            parsed[key] = _cli_path_value({key: value}, key, "", "comfort")
        else:
            raise ConfigError("知らない項目です（この保存で書けるのは、音声入力の欄だけです）", location=f"comfort.{key}")
    return parsed


def replace_voice_fields(config: Config, values: Mapping[str, Any]) -> Config:
    """``Config`` の音声入力の欄のうち、渡された欄だけを入れ替えた ``Config`` を返す（ほかは変えない）。"""
    return replace(config, comfort=replace(config.comfort, **parse_voice_fields(values)))


def save_voice_fields(path: Path, values: Mapping[str, Any]) -> Config:
    """config.toml の音声入力の欄だけを書き換える（``save_comfort_fields`` と同じやり方）。ファイルが読めないときは ``ConfigError`` で、保存しない。"""
    with CONFIG_FILE_LOCK, file_lock.locked(path):  # 読み直して書くまでの間、ほかのプロセス・スレッドの保存を入れない
        current = load_config(path)
        updated = replace_voice_fields(current, values)
        save_config(updated, path)
    return updated
