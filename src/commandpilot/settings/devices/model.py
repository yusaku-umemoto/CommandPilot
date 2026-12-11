"""機器一覧の型と、欄の確認・許可と承認必須の引き継ぎの計算（ADR-0007 決定5、ADR-0017 決定1・2、ADR-0015 決定3）。

- 機器は必ず1つのフォルダに入る（``Device.folder`` は1つのパスで、空にできない）
- フォルダの「使ってよい LLM プロファイル」は 引き継ぐ／許可なし（明示）／ID の一覧 のどれか。
  承認必須の4項目は 引き継ぐ／オン／オフ のどれか
- 効いている値は、機器の入っているフォルダから上へたどって、最初に「引き継ぐ」でない値を採る。
  最上位まで全部「引き継ぐ」なら、許可は「許可なし」、承認必須は4つともオン
- 子が「許可なし」を明示すれば、親の許可を止める（claude-judgments 43）
- REQ-25：フォルダの「ホストキーが違っても自動で許可する」も同じ引き継ぎ（inherit・true・false。最上位まで引き継ぐなら全体の設定
  ``config.toml`` の ``[safety] host_key_auto_accept``）。どのフォルダから引き継いだかを返す計算（``*_source``）もある

欄の確認（``check_*``）は、devices.json を読むときと取り込むときで同じものを使う。誤りは ``FieldError``（欄の中身は入れない）。

設定のパーツは端末のパーツを import できない（ADR-0004）ので、文字コードの3つの名前と ``usb:`` 指定の形、シリアルの設定の値
（データビット・パリティ・ストップビット・フロー制御と既定）は同じ値をここに持つ。同じであることはテスト
（tests/test_devices_model.py・tests/test_devices_serial_fields.py）が確認する。
"""

from __future__ import annotations

import ipaddress
import json
import re
import unicodedata
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Final

from commandpilot.settings.credentials.naming import check_ref
from commandpilot.settings.llm_permission import (  # noqa: F401  （使う側が今までどおり model から読めるように出し直す）
    ALL_MODE,
    INHERIT,
    LIST_MODE,
    NO_PERMISSION,
    PERMISSION_ALL,
    PERMISSION_INHERIT,
    PERMISSION_NONE,
    LlmPermission,
    permission_of,
)
from commandpilot.settings.llm_profiles import is_profile_id
from commandpilot.settings.rag_cases import CASES_INHERIT, RagCases, check_case_names, valid_case_name  # noqa: F401  （使う側が model から読めるように）
from commandpilot.settings.registered.model import CommandError, RegisteredCommand, check_commands

# ---- 決まった値 ----
KIND_SSH: Final = "ssh"
KIND_TELNET: Final = "telnet"
KIND_SERIAL: Final = "serial"
KINDS: Final = (KIND_SSH, KIND_TELNET, KIND_SERIAL)
ENCODINGS: Final = ("utf-8", "shift_jis", "euc-jp")  # 端末のパーツの ENCODINGS の名前と同じ（テストで確認する）
DEFAULT_ENCODING: Final = "utf-8"
DEFAULT_PORTS: Final = {KIND_SSH: 22, KIND_TELNET: 23, KIND_SERIAL: 9600}  # シリアルは速度
MAX_NETWORK_PORT: Final = 65535
DEFAULT_KEEPALIVE: Final = 30  # SSH のキープアライブの秒（ConvoyPilot と同じ。0 はなし）
MAX_JUMPS: Final = 5  # 踏み台の数（機器自身は数えない。端末のパーツの MAX_JUMPS と同じ。テストで確認する）
TRUE_WORDS: Final = ("はい", "true", "yes", "1")
FALSE_WORDS: Final = ("いいえ", "false", "no", "0")

# REQ-18：シリアルの欄（速度は ``port``）。端末のパーツ（terminal/link/serial_link.py）と同じ値（テストで確認する）。
# 既定は Tera Term の既定と同じ（8 ビット・パリティなし・ストップビット1・フロー制御なし・DTR オン・RTS オン）
DATA_BITS: Final = (7, 8)
PARITIES: Final = ("none", "even", "odd", "mark", "space")
STOP_BITS: Final = (1, 2)
FLOW_CONTROLS: Final = ("none", "rtscts", "xonxoff")
FLOW_RTSCTS: Final = "rtscts"
DEFAULT_DATA_BITS: Final = 8
DEFAULT_PARITY: Final = "none"
DEFAULT_STOP_BITS: Final = 1
DEFAULT_FLOW_CONTROL: Final = "none"
PARITY_WORDS: Final = {"なし": "none", "偶数": "even", "奇数": "odd", "マーク": "mark", "スペース": "space",
                       "none": "none", "even": "even", "odd": "odd", "mark": "mark", "space": "space"}
FLOW_WORDS: Final = {"なし": "none", "none": "none", "rts/cts": "rtscts", "rtscts": "rtscts",
                     "xon/xoff": "xonxoff", "xonxoff": "xonxoff"}
ON_WORDS: Final = ("オン", "on", "はい", "true", "yes", "1")
OFF_WORDS: Final = ("オフ", "off", "いいえ", "false", "no", "0")

# REQ-20：Enter で送る改行と Backspace で送る文字（3つの方式すべてで使える）。端末のパーツ（terminal/sendport.py の
# ENTERS・BACKSPACES）と同じ値（テストで確認する）
ENTERS: Final = ("CR", "LF", "CRLF")
DEFAULT_ENTER: Final = "CR"
# REQ-42：シェルの種類。端末のパーツ（terminal/completion/defaults.py）の目印を付けるシェルと同じ名前（設定のパーツは端末のパーツを import できないので同じ値を持つ。テストが確認する）
SHELL_KINDS: Final = ("bash", "zsh", "sh", "busybox", "other")
DEFAULT_SHELL: Final = "bash"
# REQ-47：機種（platform）。分類のパーツ（safety/classify/loader.py の SUPPORTED_OS）と同じ名前（設定のパーツは分類のパーツを import しないので同じ値を持つ。テストが確認する）
PLATFORMS: Final = ("linux", "cisco-ios")
DEFAULT_PLATFORM: Final = "linux"
PLATFORM_LABELS: Final = {"linux": "Linux", "cisco-ios": "Cisco IOS・IOS-XE"}
# 機種が cisco-ios のときに使うシェルの種類（目印を付けない方式。シェルの種類 other と同じ。ADR-0011 決定2）
NETWORK_SHELL: Final = "other"
BACKSPACES: Final = ("DEL", "BS")
DEFAULT_BACKSPACE: Final = "DEL"

APPROVE_UNKNOWN: Final = "unknown"
APPROVE_OUTBOUND: Final = "outbound"
APPROVE_DISCONNECT_RISK: Final = "disconnect_risk"
APPROVE_DANGEROUS: Final = "dangerous"
APPROVE_HOP: Final = "hop"  # REQ-65：ほかの機器への乗り込み（ssh・telnet）
MUST_APPROVE_ITEMS: Final = (APPROVE_UNKNOWN, APPROVE_OUTBOUND, APPROVE_DISCONNECT_RISK, APPROVE_DANGEROUS, APPROVE_HOP)
# 設定ファイルで省いてよい承認必須の項目（後から足した項目。省いたら「引き継ぐ」として読み、書くときは全部書く。schema_version は "1" のまま）
MUST_APPROVE_OPTIONAL_ITEMS: Final = (APPROVE_HOP,)
# 承認必須の項目の表示名（ADR-0015 決定3）。画面のタイトルと端末の枠の「承認必須オフ：…」に使う
MUST_APPROVE_LABELS: Final = {
    APPROVE_UNKNOWN: "分類不明",
    APPROVE_OUTBOUND: "外部への送信",
    APPROVE_DISCONNECT_RISK: "接続が切れるおそれ",
    APPROVE_DANGEROUS: "危険",
    APPROVE_HOP: "ほかの機器への乗り込み",
}

# 親を引き継ぐ（INHERIT）・許可なし（NO_PERMISSION）・ID の一覧（LIST_MODE）・すべて（ALL_MODE）は settings/llm_permission.py（REQ-70）

PATH_SEPARATOR: Final = "/"

# REQ-23：自動ログインの「プロンプトのパターン」（正規表現）。足せる数と長さの上限（端末のパーツは設定を読まないので、値はここで確認する）
MAX_LOGIN_PATTERNS: Final = 20  # 種類（ユーザー名・パスワード）ごと
MAX_LOGIN_PATTERN_CHARS: Final = 200

# 端末のパーツ（terminal/link/serial_device.py）と同じ形
USB_PREFIX: Final = "usb:"
PORT_PREFIX: Final = "port:"
_USB_SPEC: Final = re.compile(r"usb:([0-9A-Fa-f]{4}):([0-9A-Fa-f]{4}):([A-Za-z0-9._-]+)")

_CONTROL: Final = re.compile("[\\x00-\\x1f\\x7f-\\x9f\\u2028\\u2029]")  # 制御文字と行の区切りの文字
_SPACE: Final = re.compile(r"\s")
# 見えない文字・表示の向きを変える文字（ゼロ幅・左右の向き・BOM）。見た目が同じ別の名前や、画面の並びを入れ替える名前を作れるので、新しく書くときは断る
_INVISIBLE: Final = re.compile("[\\u200b-\\u200f\\u202a-\\u202e\\u2066-\\u2069\\ufeff]")
# 新しく書くとき（画面・取り込み・AI の登録）だけの長さの上限。読むときは見ない（今ある機器一覧を読めなくしない）
MAX_NAME_CHARS: Final = 128  # 機器名・フォルダ名
MAX_HOST_CHARS: Final = 255  # ホスト・プロンプトのホスト名・ユーザー名
MAX_FOLDER_DEPTH: Final = 64  # フォルダの入れ子の深さ（これより深い一覧は読まない・書かない。再帰で落ちないため）
MAX_SERIAL_SPEED: Final = 12_000_000  # シリアルの速度（bps）の上限
MAX_KEEPALIVE_SECONDS: Final = 86_400  # キープアライブの上限（1日）
MAX_NUMBER_DIGITS: Final = 12  # 表の文字を数にするときの桁数の上限（int() が桁数で落ちるのを防ぐ）
# ホストに使えない文字（シェル・コマンドの区切りや引用）。-始まりと合わせて、ホストが ssh・telnet のオプションやコマンドに化けるのを防ぐ。新しく書くときだけ
_HOST_FORBIDDEN: Final = re.compile("[;|&$`<>(){}\"'!*?\\\\]")
_SERIAL_HOST_FORBIDDEN: Final = re.compile("[;|&$`<>\"']")  # シリアルのポート名は Windows の ``\\.\COM10`` の形があるので、\ は許す


class FieldError(ValueError):
    """欄の値が使えない。文は欄の中身を入れない。"""


# ---- 保護された設定（ADR-0005 決定3・4、claude-judgments 45）----
@dataclass(frozen=True)
class ProtectedSetting:
    """安全に関わるので、取り込みや CLI では変えない欄。変える口（画面の確認・監査ログ・手での書き換えの検出）は別の依頼で作る。"""

    owner: str  # "folder" か "device"
    field: str
    reason: str


PROTECTED_SETTINGS: Final = (
    ProtectedSetting(
        "folder",
        "llm_profiles",
        "どの機器の情報を、どの LLM へ送ってよいかを決める。広げると機器の情報が外へ出る範囲が広がる（ADR-0017）",
    ),
    ProtectedSetting(
        "folder",
        "rag_cases",
        "AI が案件資料（PartsPilot-rag）を検索してよい案件を決める。広げると、別の顧客の資料が LLM へ送られるおそれがある（ADR-0039 決定3）",
    ),
    ProtectedSetting(
        "folder",
        "must_approve",
        "承認なしで進めない操作（分類不明・外部への送信・接続が切れるおそれ・危険）の設定。オフにすると安全確認が減る（ADR-0015 決定3）",
    ),
    ProtectedSetting(
        "device",
        "folder",
        "機器が入っているフォルダで、効く許可と承認必須が決まる。移すと安全の設定が変わるので、設定を変えるのと同じ扱い（claude-judgments 45）",
    ),
    ProtectedSetting(
        "folder",
        "host_key_auto_accept",
        "SSH ホストキーが登録済みのものと異なるときに、自動で受け入れて更新するか。オンにすると、機器の入れ替わりやなりすましでも止まらない（ADR-0027 決定6）",
    ),
    ProtectedSetting(
        "folder",
        "login_prompts",
        "自動ログインでパスワードを送信する条件（プロンプトのパターン）を決める。範囲の広いパターンを追加すると、バナーなどにも一致してパスワードが送信される（ADR-0027 決定2）",
    ),
    ProtectedSetting(
        "folder",
        "always_approve",
        "分類不明のコマンドのうち、承認なしで送信する先頭の語の並び（許可リスト）。追加すると、参照系として承認なしで機器へ送信されるコマンドが増える（REQ-63）",
    ),
    ProtectedSetting(
        "folder",
        "ai_shell_inherit_env",
        "AI 用シェルにユーザーの環境変数（PATH を含む）を引き継ぐか。オンにすると、ユーザーのエイリアス・関数・スクリプトが有効になる余地が増える（REQ-63）",
    ),
    ProtectedSetting(
        "folder",
        "ai_shell_load_rc",
        "AI 用シェルでユーザーのシェル設定（.bashrc など）を読み込むか。オンにすると、クリーンな sh を使わず、ユーザーのエイリアス・関数が有効になる（REQ-63）",
    ),
    ProtectedSetting(
        "device",
        "login_prompts",
        "自動ログインでパスワードを送信する条件（プロンプトのパターン）を決める。範囲の広いパターンを追加すると、バナーなどにも一致してパスワードが送信される（ADR-0027 決定2）",
    ),
)


# ---- 型 ----
@dataclass(frozen=True)
class LoginPrompts:
    """自動ログインの「プロンプトのパターン」を足すもの（正規表現の文字の並び。ユーザー名をプロンプトのパターン・パスワードをプロンプトのパターン）。
    最初から持つ形（terminal/autologin.py）に足すだけで、最初から持つ形は消せない。"""

    username: tuple[str, ...] = ()
    password: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.username or self.password)

    def plus(self, other: LoginPrompts) -> LoginPrompts:
        return LoginPrompts((*self.username, *other.username), (*self.password, *other.password))


NO_LOGIN_PROMPTS: Final = LoginPrompts()


# REQ-63：「許可リスト」の1件の上限（語の数・1語の文字数・オプションの数・フォルダ1つに覚える件数）
MAX_ALWAYS_WORDS: Final = 16
MAX_ALWAYS_WORD_CHARS: Final = 200
MAX_ALWAYS_OPTIONS: Final = 32
MAX_ALWAYS_APPROVE: Final = 200


def _check_always_word(word: object, *, option: bool) -> str:
    if not isinstance(word, str) or not word:
        raise FieldError("許可リストの語は、1文字以上の文字にしてください")
    if len(word) > MAX_ALWAYS_WORD_CHARS:
        raise FieldError(f"許可リストの語は {MAX_ALWAYS_WORD_CHARS} 文字までにしてください")
    if _CONTROL.search(word) or _SPACE.search(word):
        raise FieldError("許可リストの語に、空白・制御文字は使えません")
    if option and not word.startswith("-"):
        raise FieldError("許可リストの「オプション」は - で始まる語にしてください")
    return word


@dataclass(frozen=True)
class AlwaysApprove:
    """REQ-63：「許可リスト」で覚えた1件。承認された先頭の語の並び（``words``）と、後ろに語が続いてよいか（``rest``）。

    ``rest`` が偽なら「この行だけ」（語の数まで同じ）。真なら ``words`` で始まる行（後ろは何でもよい。ただし ``options`` に無い新しい
    ``-`` で始まる語が増えたら聞き直す。比べるのは分類のパーツ）。``options`` は、承認したときに境目より後ろにあった ``-`` で始まる語
    （``rest`` が偽のときは空）。コードは推しはからず、語の並びを比べるだけ。
    """

    words: tuple[str, ...]
    rest: bool = False
    options: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        words, options = tuple(self.words), tuple(self.options)
        object.__setattr__(self, "words", words)
        object.__setattr__(self, "options", options)
        if not words:
            raise FieldError("許可リストの語の並びは空にできません")
        if len(words) > MAX_ALWAYS_WORDS:
            raise FieldError(f"許可リストの語は {MAX_ALWAYS_WORDS} 語までにしてください")
        for word in words:
            _check_always_word(word, option=False)
        if not isinstance(self.rest, bool):
            raise FieldError("許可リストの rest は true か false にしてください")
        if len(options) > MAX_ALWAYS_OPTIONS:
            raise FieldError(f"許可リストのオプションは {MAX_ALWAYS_OPTIONS} 個までにしてください")
        for option in options:
            _check_always_word(option, option=True)
        if options and not self.rest:
            raise FieldError("「この行だけ」の許可リストに、オプションは付けられません")

    def to_dict(self) -> dict[str, object]:
        """devices.json に書く形（キー順は固定）。"""
        return {"words": list(self.words), "rest": self.rest, "options": list(self.options)}

    def to_text(self) -> str:
        """決まった形の JSON 文字列（キー順固定）。監査ログの値の1件。"""
        return json.dumps(self.to_dict(), ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def from_dict(cls, data: object) -> AlwaysApprove:
        if not isinstance(data, dict) or set(data) - {"words", "rest", "options"} or "words" not in data:
            raise FieldError("許可リストの1件は {words, rest, options} の形にしてください")
        words, rest, options = data["words"], data.get("rest", False), data.get("options", [])
        if not isinstance(words, list) or not isinstance(options, list):
            raise FieldError("許可リストの words・options は文字の並びにしてください")
        if not isinstance(rest, bool):
            raise FieldError("許可リストの rest は true か false にしてください")
        for item in (*words, *options):
            if not isinstance(item, str):
                raise FieldError("許可リストの words・options は文字の並びにしてください")
        return cls(tuple(words), rest, tuple(options))

    @classmethod
    def from_text(cls, text: object) -> AlwaysApprove:
        """``to_text`` の文字から作る。読めなければ ``FieldError``。"""
        if not isinstance(text, str):
            raise FieldError("許可リストの値は文字で渡してください")
        try:
            data = json.loads(text)
        except ValueError:
            raise FieldError("許可リストの値を読めません") from None
        return cls.from_dict(data)

    @classmethod
    def from_boundary(cls, line_words: Sequence[str], boundary: int | None = None) -> AlwaysApprove:
        """送る行を語に分けた並び（``line_words``）と、人が選んだ境目から作る。

        ``boundary`` は「先頭の何語まで同じならよいか」（1 以上）。既定（``None``）と、語の数以上は「行の全部」（この行だけ）。
        それより小さいときは、先頭の ``boundary`` 語を覚えて後ろは何でもよいことにし、境目より後ろにある ``-`` で始まる語を ``options`` に入れる
        （承認のときに無かった ``-`` で始まる語が増えたら聞き直すための記録）。コードは推しはからない。語の分け方は呼ぶ側（分類のパーツ）が決める。
        """
        words = tuple(line_words)
        if not words:
            raise FieldError("許可リストの語の並びは空にできません")
        if boundary is None or boundary >= len(words):
            return cls(words, False, ())
        if boundary < 1:
            raise FieldError("許可リストの境目は 1 語以上にしてください")
        return cls(words[:boundary], True, tuple(dict.fromkeys(word for word in words[boundary:] if word.startswith("-"))))

    def display(self) -> str:
        """画面に出す形：``systemctl status …``（後ろが続いてよい）か ``systemctl status``（この行だけ）。"""
        return " ".join(self.words) + (" …" if self.rest else "")


@dataclass(frozen=True)
class AlwaysApproveSource:
    """効いている「許可リスト」1件と、それを書いたフォルダ（親から引き継いだものは親のパス）。"""

    folder: tuple[str, ...]
    entry: AlwaysApprove


def always_approve_texts(entries: Sequence[AlwaysApprove]) -> list[str]:
    """監査ログに書く値（1件ずつ ``to_text``）。"""
    return [entry.to_text() for entry in entries]


def always_approve_from_texts(items: object) -> tuple[AlwaysApprove, ...]:
    """``always_approve_texts`` の逆。保存した値（監査ログ）・変更の値から作る。形の違う値は ``FieldError``。重なりは1つにまとめる。"""
    if not isinstance(items, (list, tuple)):
        raise FieldError("許可リストの値は文字の並びで渡してください")
    result: list[AlwaysApprove] = []
    for item in items:
        entry = AlwaysApprove.from_text(item)
        if entry not in result:
            result.append(entry)
    return check_always_approve(result)


def check_always_approve(entries: Sequence[object]) -> tuple[AlwaysApprove, ...]:
    """フォルダ1つの許可リストの並び（型・件数の上限・重なり）を確認する。"""
    if len(entries) > MAX_ALWAYS_APPROVE:
        raise FieldError(f"許可リストは 1 つのフォルダに {MAX_ALWAYS_APPROVE} 件までです")
    result: list[AlwaysApprove] = []
    for entry in entries:
        if not isinstance(entry, AlwaysApprove):
            raise FieldError("許可リストの型が違います")
        if entry in result:
            raise FieldError("許可リストが重なっています")
        result.append(entry)
    return tuple(result)


def _inherit_all() -> dict[str, bool | str]:
    return {item: INHERIT for item in MUST_APPROVE_ITEMS}


@dataclass
class Folder:
    """フォルダ。許可と承認必須は保護された設定。新しく作るフォルダはすべて「引き継ぐ」。"""

    name: str
    llm_profiles: LlmPermission = PERMISSION_INHERIT
    must_approve: dict[str, bool | str] = field(default_factory=_inherit_all)  # 値は INHERIT・True・False
    children: list[Folder] = field(default_factory=list)
    # REQ-23：自動ログインのプロンプトのパターン。None は親を引き継ぐ、LoginPrompts は自分の形（空はっきり書けば親を止める）。保護された設定
    login_prompts: LoginPrompts | None = None
    # REQ-25：ホストキーが違っても自動で許可するか。INHERIT・True・False。保護された設定（既定は「引き継ぐ」。最上位まで引き継ぐなら全体の設定）
    host_key_auto_accept: bool | str = INHERIT
    # REQ-63：「許可リスト」で覚えた先頭の語の並び（下のフォルダへ足し合わせて引き継ぐ）・AI のシェルにユーザーの環境変数を引き継ぐ・
    # AI のシェルでユーザーのシェルの設定を読み込む（後ろの2つは INHERIT・True・False。最上位まで引き継ぐならオフ）。3つとも保護された設定
    always_approve: tuple[AlwaysApprove, ...] = ()
    ai_shell_inherit_env: bool | str = INHERIT
    ai_shell_load_rc: bool | str = INHERIT
    # REQ-75：AI が検索してよい案件（PartsPilot-rag）。引き継ぐ・なし・案件の名前の並び。保護された設定（最上位まで引き継ぐなら「なし」）
    rag_cases: RagCases = CASES_INHERIT
    # REQ-26：このフォルダの登録コマンド（下のフォルダへ引き継ぐ。同じ名前は近いフォルダが勝つ）。保護された設定ではない
    commands: tuple[RegisteredCommand, ...] = ()

    def __post_init__(self) -> None:
        # 後から足した承認必須の項目（REQ-65 の hop）を省いて作ったときは「引き継ぐ」で補う（読み書きの KeyError を防ぐ。足りない必須の項目は補わない）
        missing = {item: INHERIT for item in MUST_APPROVE_OPTIONAL_ITEMS if item not in self.must_approve}
        if missing:
            self.must_approve = {**self.must_approve, **missing}

    def child(self, name: str) -> Folder | None:
        return next((c for c in self.children if c.name == name), None)


@dataclass(frozen=True)
class Device:
    """機器。folder は入っているフォルダのパス（名前の並び）で、空にできない。"""

    name: str
    host: str
    kind: str
    port: int  # ssh・telnet はポート番号、serial は速度
    username: str | None
    encoding: str
    hostname: str | None
    folder: tuple[str, ...]
    # REQ-17：SSH の欄。どれも省ける（devices.json に無ければ既定値）。秘密鍵ファイル・踏み台・レガシーSSH は SSH の機器だけに書ける
    key_file: str | None = None  # 秘密鍵のファイル（先頭の ~ は接続するときにホームのフォルダに直す）
    jump_hosts: tuple[str, ...] = ()  # 踏み台の機器の名前（通る順）
    keepalive: int = DEFAULT_KEEPALIVE  # 秒。0 はなし
    legacy_ssh: bool = False  # 古い SSH の暗号（diffie-hellman-group14-sha1・ssh-rsa）も受け付ける
    # REQ-18：シリアルの欄。どれも省ける（devices.json に無ければ既定値）。既定でない値はシリアルの機器だけに書ける
    data_bits: int = DEFAULT_DATA_BITS  # 7・8
    parity: str = DEFAULT_PARITY  # none・even・odd・mark・space
    stop_bits: int = DEFAULT_STOP_BITS  # 1・2
    flow_control: str = DEFAULT_FLOW_CONTROL  # none・rtscts・xonxoff
    dtr: bool = True  # 開いたときの DTR（true がオン）
    rts: bool = True  # 開いたときの RTS（true がオン。rtscts のときはオフにできない）
    # REQ-20：端末の欄。どれも省ける（devices.json に無ければ既定値）。3つの方式すべてで使える
    enter: str = DEFAULT_ENTER  # Enter で送る改行（CR・LF・CRLF）
    backspace: str = DEFAULT_BACKSPACE  # Backspace で送る文字（DEL・BS）
    # REQ-31：接続した後のウィンドウサイズの変更を機器へ通知しない（True）・通知する（False）・None は全体の設定（config.toml の resize_notice_after_connect）に従う。
    # 3つの方式すべてで使える。保護された設定ではない
    no_resize_notice: bool | None = None
    # REQ-42：終わりの判定の設定（ADR-0011 決定2）。シェルの種類（目印を付けるかの決め手。bash・zsh・sh・busybox は目印を付け、other は付けずにプロンプトで終わりを決める）と、
    # 終了マーカーを使わない（真ならシェルの種類によらず目印を付けない）。3つの方式すべてで使える。どちらも保護された設定ではない（安全を下げる設定ではなく、判定の方法を選ぶもの）
    shell: str = "bash"
    no_marker: bool = False
    # REQ-47：機種（linux・cisco-ios。既定は linux）。分類の一覧・調査の流れの設定・終わりの判定の方式を機種で選ぶ。保護された設定ではない
    platform: str = "linux"
    # REQ-23：名前を付けた認証情報（credentials.toml の名前。無ければ None）と、機器ごとに足す自動ログインのプロンプトのパターン（保護された設定）
    credential: str | None = None
    login_prompts: LoginPrompts = NO_LOGIN_PROMPTS
    # REQ-67：乗り込むときのオプション（AI が今の機器から ssh・telnet で乗り込むとき、CommandPilot が付け忘れの分だけ足す）。
    # VRF の名前と、送り元のインタフェースまたはアドレス。どれも省ける。すべての接続方式で書ける（シリアルの機器も、乗り込みの行き先になるため）。
    # 保護された設定ではない（安全を下げる設定ではなく、届く道を選ぶ設定）。コマンドの形に合わない値は、乗り込むときにその項目だけ付けずに記録する
    hop_vrf: str | None = None
    hop_source: str | None = None


@dataclass
class DeviceList:
    """機器一覧全体。roots は最上位のフォルダ（複数）。"""

    roots: list[Folder] = field(default_factory=list)
    devices: list[Device] = field(default_factory=list)

    def chain(self, path: Sequence[str]) -> list[Folder] | None:
        """最上位からそのフォルダまでの並び。無ければ None。"""
        if not path:
            return None
        level = self.roots
        found: list[Folder] = []
        for name in path:
            node = next((f for f in level if f.name == name), None)
            if node is None:
                return None
            found.append(node)
            level = node.children
        return found

    def folder(self, path: Sequence[str]) -> Folder | None:
        chain = self.chain(path)
        return chain[-1] if chain else None

    def folder_paths(self) -> Iterator[tuple[str, ...]]:
        """すべてのフォルダのパス（親が先）。"""

        def walk(nodes: list[Folder], prefix: tuple[str, ...]) -> Iterator[tuple[str, ...]]:
            for node in nodes:
                path = (*prefix, node.name)
                yield path
                yield from walk(node.children, path)

        yield from walk(self.roots, ())

    def find_device(self, name: str) -> Device | None:
        key = name_key(name)
        return next((d for d in self.devices if name_key(d.name) == key), None)

    def effective_llm_profiles(self, device: Device, default: LlmPermission = PERMISSION_NONE) -> tuple[str, ...]:
        return self.effective_llm(device, default).profile_ids

    def effective_llm(self, device: Device, default: LlmPermission = PERMISSION_NONE) -> LlmPermission:
        """機器のフォルダで効いている許可（none・list・all）。最上位まで引き継ぐなら ``default``（全体の既定）。"""
        chain = self.chain(device.folder)
        if chain is None:
            raise ValueError("機器のフォルダが一覧にありません")
        return effective_llm(chain, default)

    def effective_must_approve(self, device: Device) -> dict[str, bool]:
        chain = self.chain(device.folder)
        if chain is None:
            raise ValueError("機器のフォルダが一覧にありません")
        return effective_must_approve(chain)

    def effective_host_key_auto_accept(self, device: Device, global_value: bool = False) -> bool:
        """機器のフォルダで効いている「ホストキーが違っても自動で許可する」。最上位まで引き継ぐなら ``global_value``（全体の設定）。"""
        chain = self.chain(device.folder)
        if chain is None:
            raise ValueError("機器のフォルダが一覧にありません")
        return effective_host_key_auto_accept(chain, global_value)

    def effective_always_approve(self, device: Device) -> tuple[AlwaysApproveSource, ...]:
        """機器のフォルダで効いている「許可リスト」（上のフォルダから足し合わせた並びと、書いたフォルダ。REQ-63）。"""
        chain = self.chain(device.folder)
        if chain is None:
            raise ValueError("機器のフォルダが一覧にありません")
        return effective_always_approve(chain)

    def effective_rag_cases(self, device: Device) -> tuple[str, ...]:
        """機器のフォルダで効いている「RAG で検索する案件」（結んだ順。最上位まで引き継ぐなら空＝なし。REQ-75）。"""
        chain = self.chain(device.folder)
        if chain is None:
            raise ValueError("機器のフォルダが一覧にありません")
        return effective_rag_cases(chain)

    def effective_ai_shell_inherit_env(self, device: Device) -> bool:
        chain = self.chain(device.folder)
        if chain is None:
            raise ValueError("機器のフォルダが一覧にありません")
        return effective_ai_shell_inherit_env(chain)

    def effective_ai_shell_load_rc(self, device: Device) -> bool:
        chain = self.chain(device.folder)
        if chain is None:
            raise ValueError("機器のフォルダが一覧にありません")
        return effective_ai_shell_load_rc(chain)

    def effective_login_prompts(self, device: Device) -> LoginPrompts:
        """足すプロンプトのパターン（効いているフォルダの形 + 機器の形）。最初から持つ形は含まない。"""
        chain = self.chain(device.folder)
        if chain is None:
            raise ValueError("機器のフォルダが一覧にありません")
        return effective_folder_login_prompts(chain).plus(device.login_prompts)


# ---- 引き継ぎの計算 ----
def effective_llm(chain: Sequence[Folder], default: LlmPermission = PERMISSION_NONE) -> LlmPermission:
    """効いている許可（none・list・all のどれか）。chain は最上位からの並び。下から上へたどって、最初に「引き継ぐ」でない値。
    最上位まで引き継ぐなら ``default``（全体の既定。REQ-70。何も決めていなければ許可なし。claude-judgments 42）。"""
    for folder in reversed(chain):
        permission = folder.llm_profiles
        if permission.mode != INHERIT:
            return permission
    return default if default.mode != INHERIT else PERMISSION_NONE


def effective_llm_profiles(chain: Sequence[Folder], default: LlmPermission = PERMISSION_NONE) -> tuple[str, ...]:
    """効いている許可の、プロファイルの ID の並び（許可なしは空）。「すべて」のときも空（すべてかどうかは ``effective_llm`` で見る）。"""
    return effective_llm(chain, default).profile_ids


def effective_must_approve(chain: Sequence[Folder]) -> dict[str, bool]:
    """効いている承認必須（4項目それぞれ）。最上位まで引き継ぐならオン（ADR-0015 決定3）。"""
    result: dict[str, bool] = {}
    for item in MUST_APPROVE_ITEMS:
        value = True
        for folder in reversed(chain):
            own = folder.must_approve[item]
            if own != INHERIT:
                value = bool(own)
                break
        result[item] = value
    return result


def effective_host_key_auto_accept(chain: Sequence[Folder], global_value: bool = False) -> bool:
    """効いている「ホストキーの自動許可」。下から上へたどって、最初に「引き継ぐ」でない値。最上位まで引き継ぐなら全体の設定の値。"""
    for folder in reversed(chain):
        if folder.host_key_auto_accept != INHERIT:
            return bool(folder.host_key_auto_accept)
    return global_value


def effective_always_approve(chain: Sequence[Folder]) -> tuple[AlwaysApproveSource, ...]:
    """効いている「許可リスト」（REQ-63）。最上位から順に、親の件に子の件を足す。同じ（フォルダ・中身）の重複は1つ。"""
    found: list[AlwaysApproveSource] = []
    for index, folder in enumerate(chain):
        path = tuple(f.name for f in chain[: index + 1])
        for entry in folder.always_approve:
            item = AlwaysApproveSource(path, entry)
            if item not in found:
                found.append(item)
    return tuple(found)


def effective_rag_cases(chain: Sequence[Folder]) -> tuple[str, ...]:
    """効いている「RAG で検索する案件」（REQ-75）。下から上へたどって、最初に「引き継ぐ」でない値。最上位まで引き継ぐなら「なし」（空）。
    案件の名前は、使う前に確かめた形だけ（形の違う名前は捨てる）。"""
    for folder in reversed(chain):
        cases = folder.rag_cases
        if cases.mode != INHERIT:
            return tuple(name for name in cases.names if valid_case_name(name))
    return ()


def effective_ai_shell_inherit_env(chain: Sequence[Folder]) -> bool:
    """効いている「AI のシェルにユーザーの環境変数を引き継ぐ」。下から上へたどって、最初に「引き継ぐ」でない値。最上位まで引き継ぐならオフ。"""
    for folder in reversed(chain):
        if folder.ai_shell_inherit_env != INHERIT:
            return bool(folder.ai_shell_inherit_env)
    return False


def effective_ai_shell_load_rc(chain: Sequence[Folder]) -> bool:
    """効いている「AI のシェルでユーザーのシェルの設定を読み込む」。引き継ぎ方は環境変数と同じ。最上位まで引き継ぐならオフ。"""
    for folder in reversed(chain):
        if folder.ai_shell_load_rc != INHERIT:
            return bool(folder.ai_shell_load_rc)
    return False


# 「どのフォルダから引き継いだか」。値を持つフォルダまでのパス（名前の並び）。最上位まで引き継ぐなら None（全体の設定・組み込みの初期値）
def llm_profiles_source(chain: Sequence[Folder]) -> tuple[str, ...] | None:
    for index in range(len(chain) - 1, -1, -1):
        if chain[index].llm_profiles.mode != INHERIT:
            return tuple(folder.name for folder in chain[: index + 1])
    return None


def rag_cases_source(chain: Sequence[Folder]) -> tuple[str, ...] | None:
    for index in range(len(chain) - 1, -1, -1):
        if chain[index].rag_cases.mode != INHERIT:
            return tuple(folder.name for folder in chain[: index + 1])
    return None


def must_approve_source(chain: Sequence[Folder], item: str) -> tuple[str, ...] | None:
    for index in range(len(chain) - 1, -1, -1):
        if chain[index].must_approve[item] != INHERIT:
            return tuple(folder.name for folder in chain[: index + 1])
    return None


def host_key_auto_accept_source(chain: Sequence[Folder]) -> tuple[str, ...] | None:
    for index in range(len(chain) - 1, -1, -1):
        if chain[index].host_key_auto_accept != INHERIT:
            return tuple(folder.name for folder in chain[: index + 1])
    return None


def ai_shell_inherit_env_source(chain: Sequence[Folder]) -> tuple[str, ...] | None:
    for index in range(len(chain) - 1, -1, -1):
        if chain[index].ai_shell_inherit_env != INHERIT:
            return tuple(folder.name for folder in chain[: index + 1])
    return None


def ai_shell_load_rc_source(chain: Sequence[Folder]) -> tuple[str, ...] | None:
    for index in range(len(chain) - 1, -1, -1):
        if chain[index].ai_shell_load_rc != INHERIT:
            return tuple(folder.name for folder in chain[: index + 1])
    return None


def effective_folder_login_prompts(chain: Sequence[Folder]) -> LoginPrompts:
    """効いているフォルダのプロンプトのパターン。下から上へたどって、最初に自分の形を持つフォルダのもの（ADR-0017 と同じ引き継ぎ方）。
    空の形をはっきり書いたフォルダは、親の形を止める。最上位まで引き継ぐなら空。"""
    for folder in reversed(chain):
        if folder.login_prompts is not None:
            return folder.login_prompts
    return NO_LOGIN_PROMPTS


def must_approve_off_items(must_approve: dict[str, bool]) -> tuple[str, ...]:
    """効いている承認必須（4項目）のうち、オフの項目の表示名（4項目の順）。全部オンなら空。"""
    return tuple(MUST_APPROVE_LABELS[item] for item in MUST_APPROVE_ITEMS if not must_approve.get(item, True))


def effective_hostname(device: Device) -> str | None:
    """ADR-0016 の軽い確認に使うホスト名。欄があればそれ。無ければ、ssh・telnet でホストが IP アドレスでないときはホスト。"""
    if device.hostname:
        return device.hostname
    if device.kind in (KIND_SSH, KIND_TELNET) and not _is_ip(device.host):
        return device.host
    return None


def _is_ip(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return True


# ---- 欄の確認 ----
def name_key(name: str, *, normalize: bool = True) -> str:
    """機器の名前の重なりを見る形（大文字小文字を区別しない。Mac ではログのファイル名が分かれないため）。
    ``normalize`` が真なら NFC にそろえてから比べる（「が」の1文字と「か」＋濁点は、見た目が同じなので同じ名前）。
    偽は、NFC にそろえる前の見方（すでに保存されている機器一覧を読むときだけ。読めなくならないように）。"""
    text = name.strip()
    return (unicodedata.normalize("NFC", text) if normalize else text).casefold()


def _has_control(text: str) -> bool:
    return _CONTROL.search(text) is not None


def _check_strict_text(text: str, label: str, limit: int) -> None:
    """新しく書くときだけの確かめ：見えない文字・向きを変える文字は不可、長さの上限。"""
    if _INVISIBLE.search(text):
        raise FieldError(f"{label}に、見えない文字・表示の向きを変える文字は使えません")
    if len(text) > limit:
        raise FieldError(f"{label}は {limit} 文字までにしてください")


def check_device_name(value: str, *, strict: bool = False) -> str:
    """機器名。``strict`` は新しく書くとき（画面・取り込み）：見えない文字・向きを変える文字と、長すぎる名前も断る。"""
    name = value.strip()
    if not name:
        raise FieldError("機器名は空にできません")
    if _has_control(name):
        raise FieldError("機器名に制御文字は使えません")
    if strict:
        _check_strict_text(name, "機器名", MAX_NAME_CHARS)
    return name


def check_kind(value: str) -> str:
    kind = value.strip().casefold()
    if kind not in KINDS:
        raise FieldError(f"接続方式は {'・'.join(KINDS)} のどれかにしてください")
    return kind


def check_encoding(value: str) -> str:
    encoding = value.strip().casefold()
    if encoding not in ENCODINGS:
        raise FieldError(f"文字コードは {'・'.join(ENCODINGS)} のどれかにしてください")
    return encoding


def check_enter(value: str) -> str:
    """Enter の改行。CR・LF・CRLF（大文字小文字は区別しない。devices.json では大文字で書く）。"""
    if not isinstance(value, str):
        raise FieldError(f"Enter送信コードは文字（{'・'.join(ENTERS)}）にしてください")
    enter = value.strip().upper()
    if enter not in ENTERS:
        raise FieldError(f"Enter送信コードは {'・'.join(ENTERS)} のどれかにしてください")
    return enter


def check_backspace(value: str) -> str:
    """Backspace で送る文字。DEL・BS（大文字小文字は区別しない）。"""
    if not isinstance(value, str):
        raise FieldError(f"Backspace は文字（{'・'.join(BACKSPACES)}）にしてください")
    backspace = value.strip().upper()
    if backspace not in BACKSPACES:
        raise FieldError(f"Backspace は {'・'.join(BACKSPACES)} のどれかにしてください")
    return backspace


def check_no_resize_notice(value: bool | None) -> bool | None:
    """ウィンドウサイズを通知しない（REQ-31）。None（全体の設定に従う）・True・False のどれか。"""
    if value is not None and type(value) is not bool:
        raise FieldError("ウィンドウサイズを通知しない は 真偽（true・false）か空にしてください")
    return value


def parse_no_resize_notice_text(text: str) -> bool | None:
    """表の文字を「ウィンドウサイズを通知しない」にする。空は None（全体の設定に従う）。ほかは ``parse_bool_text`` と同じ言葉。"""
    if not text.strip():
        return None
    return parse_bool_text(text, "ウィンドウサイズを通知しない")


def check_shell(value: str) -> str:
    """シェルの種類（REQ-42）。bash・zsh・sh・busybox・other のどれか（大文字小文字は区別せず、小文字にして返す）。"""
    if not isinstance(value, str) or value.strip().casefold() not in SHELL_KINDS:
        raise FieldError(f"シェルの種類は {'・'.join(SHELL_KINDS)} のどれかにしてください")
    return value.strip().casefold()


def parse_shell_text(text: str) -> str:
    """表の文字をシェルの種類にする（空は bash。「その他」は other）。"""
    word = text.strip()
    if not word:
        return DEFAULT_SHELL
    if word == "その他":
        return "other"
    return check_shell(word)


def check_platform(value: str) -> str:
    """機種（REQ-47）。linux・cisco-ios のどれか（前後の空白を外し、大文字小文字は区別せず、小文字にして返す）。"""
    if not isinstance(value, str) or value.strip().casefold() not in PLATFORMS:
        raise FieldError(f"機種は {'・'.join(PLATFORMS)} のどれかにしてください")
    return value.strip().casefold()


def parse_platform_text(text: str) -> str:
    """表の文字を機種にする（空は linux）。"""
    word = text.strip()
    if not word:
        return DEFAULT_PLATFORM
    return check_platform(word)


def effective_shell(device: Device) -> str:
    """実際に使うシェルの種類。機種が cisco-ios なら、シェルの種類の設定によらず other（目印を付けない方式。設定の誤りにはしない）。"""
    return NETWORK_SHELL if device.platform != DEFAULT_PLATFORM else device.shell


def shell_ignored(device: Device) -> bool:
    """機種が cisco-ios で、シェルの種類が other 以外（設定は残るが使われない。画面に「Cisco IOS では目印を使いません」と出す）。"""
    return device.platform != DEFAULT_PLATFORM and device.shell != NETWORK_SHELL


def check_no_marker(value: bool) -> bool:
    """終了マーカーを使わない（REQ-42）。真偽（true・false）。"""
    if type(value) is not bool:
        raise FieldError("終了マーカーを使わない は 真偽（true・false）にしてください")
    return value


def parse_enter_text(text: str) -> str:
    """表の文字を Enter の改行にする（空は CR）。"""
    return check_enter(text) if text.strip() else DEFAULT_ENTER


def parse_backspace_text(text: str) -> str:
    """表の文字を Backspace で送る文字にする（空は DEL）。"""
    return check_backspace(text) if text.strip() else DEFAULT_BACKSPACE


def check_host(kind: str, value: str, *, strict: bool = False) -> str:
    """ホスト（シリアルはポート）。``strict`` は新しく書くとき：見えない文字・長すぎる値、``-`` で始まる値、``;`` ``|`` ``$`` などのコマンドの
    区切り・引用の文字を含む値も断る（ssh・telnet のオプションやコマンドに化けないように。IPv6・ホスト名・COM ポート・``/dev/…`` は通る）。"""
    host = value.strip()
    if not host:
        raise FieldError("ホストは空にできません")
    if _has_control(host) or _SPACE.search(host):
        raise FieldError("ホストに空白・制御文字は使えません")
    if strict:
        _check_strict_text(host, "ホスト", MAX_HOST_CHARS)
        if host.startswith("-"):
            raise FieldError("ホストは - で始められません")
        if (_SERIAL_HOST_FORBIDDEN if kind == KIND_SERIAL else _HOST_FORBIDDEN).search(host):
            raise FieldError("ホストに ; | & $ などの記号（コマンドの区切り・引用の文字）は使えません")
    if kind != KIND_SERIAL:
        return host
    if host.startswith(USB_PREFIX):
        match = _USB_SPEC.fullmatch(host)
        if match is None:
            raise FieldError("usb: 指定は usb:<VID 4桁>:<PID 4桁>:<シリアル番号> の形にしてください")
        vid, pid, number = match.groups()
        return f"{USB_PREFIX}{vid.lower()}:{pid.lower()}:{number}"
    if "://" in host:
        raise FieldError("シリアルのポートに URL は使えません（COM3・port:名前・usb:… の形にしてください）")
    if host.startswith(PORT_PREFIX) and not host[len(PORT_PREFIX):]:
        raise FieldError("port: の後にポートの名前を書いてください")
    return host


def check_port(kind: str, value: int | None) -> int:
    """ポート（シリアルは速度）。None は方式ごとの既定。"""
    if value is None:
        return DEFAULT_PORTS[kind]
    if type(value) is not int:
        raise FieldError("ポートは整数にしてください")
    if kind == KIND_SERIAL:
        if not 1 <= value <= MAX_SERIAL_SPEED:
            raise FieldError(f"シリアルの速度は 1〜{MAX_SERIAL_SPEED} の整数にしてください")
    elif not 1 <= value <= MAX_NETWORK_PORT:
        raise FieldError(f"ポートは 1〜{MAX_NETWORK_PORT} にしてください")
    return value


def _digits_to_int(stripped: str, message: str, too_big: str) -> int:
    """数字だけの文字を数にする。桁が多すぎるものは ``FieldError``（4300 桁を超えると ``int()`` が ``ValueError`` で落ちるため、先に桁数で断る）。"""
    if not (stripped.isascii() and stripped.isdigit()):
        raise FieldError(message)
    if len(stripped.lstrip("0")) > MAX_NUMBER_DIGITS:
        raise FieldError(too_big)
    return int(stripped)


def parse_port_text(text: str) -> int | None:
    """表の文字をポートの数にする（空は None）。数字以外・大きすぎる数は FieldError。"""
    stripped = text.strip()
    if not stripped:
        return None
    return _digits_to_int(stripped, "ポートは整数にしてください", "ポートの数が大きすぎます")


def check_username(value: str | None, *, strict: bool = False) -> str | None:
    """ユーザー名。``strict`` は新しく書くとき：見えない文字・向きを変える文字と、長すぎる値も断る。"""
    if value is None:
        return None
    name = value.strip()
    if not name:
        return None
    if _has_control(name):
        raise FieldError("ユーザー名に制御文字は使えません")
    if strict:
        _check_strict_text(name, "ユーザー名", MAX_HOST_CHARS)
    return name


def _check_hop_option(value: object, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise FieldError(f"{label}は文字か null にしてください")
    text = value.strip()
    if not text:
        return None
    if _has_control(text) or _SPACE.search(text):
        raise FieldError(f"{label}に空白・制御文字は使えません")
    return text


def check_hop_vrf(value: object) -> str | None:
    """乗り込むときの VRF の名前（REQ-67）。None・空は無し。空白・制御文字は不可。コマンドの形に合うかは、乗り込むときに確認する。"""
    return _check_hop_option(value, "乗り込むときの VRF")


def check_hop_source(value: object) -> str | None:
    """乗り込むときの送り元（REQ-67。インタフェース名か IP アドレス）。None・空は無し。空白・制御文字は不可。コマンドの形に合うかは、乗り込むときに確認する。"""
    return _check_hop_option(value, "乗り込むときの送り元")


def check_credential_ref(value: object) -> str | None:
    """機器の「認証情報」の欄（認証情報の名前）。None・空は無し。名前の形だけを確認する（あるかは、接続するときに確認する）。"""
    if value is None:
        return None
    if not isinstance(value, str):
        raise FieldError("認証情報は文字か null にしてください")
    if not value.strip():
        return None
    try:
        return check_ref(value)
    except ValueError as exc:
        raise FieldError(str(exc)) from None


def login_pattern_regex(pattern: str) -> re.Pattern[str]:
    """プロンプトのパターンを「行の終わりで当たる」正規表現にする（末尾の空白は許し、大文字・小文字は区別しない）。
    端末のパーツ（terminal/autologin.py）の同じ名前の処理と同じ作り方（テストで確認する）。"""
    if pattern.startswith("(?i)"):  # 大文字・小文字は区別しないので、ConvoyPilot の表の形（先頭が (?i)）はそのまま書ける
        pattern = pattern[4:]
    return re.compile(f"(?:{pattern})\\s*$", re.IGNORECASE)


# 「どの行にも当たる形」を断るための、ふつうの行（機器の出力・プロンプト・バナーの例）。これらのどれかに当たる形は、パスワードを送る条件として広すぎる。
# 本物のパスワードのプロンプト（``Password:`` など）は、これらのどれにも当たらない
_ORDINARY_LINES: Final = (
    "", " ", "   ", "a", "x", "1", "abc", "#", ">", "$", ":", "x:", "x#", "x>", "x$", "show version", "R1#", "R1> ", "Router(config)#",
    "Router# ", "[user@host ~]$ ", "Last login: Mon Dec  9 10:00:00 2026 from 192.0.2.1", "Welcome to the router",
    "Type help or '?' for help.", "Connection established.", "total 0",
)
_MAX_REPEAT_BOUND: Final = 1000  # {n,m} の回数の上限（ひどく大きい回数で重くしない）


def _regex_children(op: object, arg: object) -> list[object]:
    """正規表現を読んだ木の1つの項目から、中にある並び（部分の木）を取り出す。"""
    name = str(op)
    if name in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"):
        return [arg[2]]  # type: ignore[index]
    if name == "SUBPATTERN":
        return [arg[-1]]  # type: ignore[index]
    if name == "ATOMIC_GROUP":
        return [arg]
    if name == "BRANCH":
        return list(arg[1])  # type: ignore[index]
    if name in ("ASSERT", "ASSERT_NOT"):
        return [arg[1]]  # type: ignore[index]
    if name == "GROUPREF_EXISTS":
        return [part for part in arg[1:] if part is not None]  # type: ignore[index]
    return []


def _is_repeat(op: object) -> bool:
    return str(op) in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT")


def _has_variable_part(items: object) -> bool:
    """この並びの中に、回数が決まっていない繰り返し・重なる選択肢があるか（外側の繰り返しと組むと、組み合わせが爆発する）。"""
    for op, arg in items:  # type: ignore[attr-defined]
        if _is_repeat(op) and arg[0] != arg[1]:
            return True
        if str(op) == "BRANCH":
            firsts = [repr(list(branch)[:1]) for branch in arg[1]]
            if len(set(firsts)) != len(firsts) or any(not list(branch) for branch in arg[1]):
                return True
        if any(_has_variable_part(child) for child in _regex_children(op, arg)):
            return True
    return False


def _risky_repeat(items: object) -> bool:
    """入れ子の繰り返し（``(a+)+b`` など。当たらないときに何万倍も遅くなる）や、ひどく大きい回数の繰り返しがあるか。"""
    for op, arg in items:  # type: ignore[attr-defined]
        if _is_repeat(op):
            low, high, body = arg
            if high != low and high > 1 and _has_variable_part(body):
                return True
            if (high != re._constants.MAXREPEAT and high > _MAX_REPEAT_BOUND) or low > _MAX_REPEAT_BOUND:  # type: ignore[attr-defined]
                return True
        if any(_risky_repeat(child) for child in _regex_children(op, arg)):
            return True
    return False


def check_login_pattern(value: object) -> str:
    """プロンプトのパターン（正規表現）1つ。文字で、200 文字まで、制御文字なし、正規表現として読め、
    ふつうの行（空の行・``show version``・``R1#``・``Last login: …``・1文字の行など。``_ORDINARY_LINES``）に当たらないこと
    （``.*``・``\\S``・``:`` のように、どの行でもパスワードを送ってしまう形を断る）。入れ子の繰り返し（``(a+)+b`` など。ReDoS）も断る。"""
    if not isinstance(value, str):
        raise FieldError("プロンプトのパターンは文字にしてください")
    if not value.strip():
        raise FieldError("プロンプトのパターンは空にできません")
    if len(value) > MAX_LOGIN_PATTERN_CHARS:
        raise FieldError(f"プロンプトのパターンは {MAX_LOGIN_PATTERN_CHARS} 文字までにしてください")
    if _has_control(value):
        raise FieldError("プロンプトのパターンに制御文字は使えません")
    try:
        compiled = login_pattern_regex(value)
    except (re.error, RecursionError, OverflowError):
        raise FieldError("プロンプトのパターンが正規表現として読めません") from None
    if any(compiled.search(line) is not None for line in _ORDINARY_LINES):
        raise FieldError(
            "プロンプトのパターンが、ふつうの行（空の行・コマンド・プロンプト・バナーなど）にも当たります"
            "（どの行にも当たる形は使えません。「Password:」のように、プロンプトの文字を書いてください）")
    try:
        from re import _parser  # noqa: PLC0415 - 標準ライブラリの正規表現を読む部分。無い版では入れ子の確かめだけを飛ばす

        tree = _parser.parse(f"(?:{value[4:] if value.startswith('(?i)') else value})\\s*$", re.IGNORECASE)
    except ImportError:
        return value
    except Exception:  # noqa: BLE001 - 読めた形だけが来るはずだが、読めなければ安全側で断る
        raise FieldError("プロンプトのパターンが正規表現として読めません") from None
    if _risky_repeat(tree):
        raise FieldError("プロンプトのパターンに、入れ子の繰り返し（(a+)+ など）や大きすぎる回数があります（処理が極端に遅くなるので使えません）")
    return value


def check_login_pattern_list(value: object, label: str) -> tuple[str, ...]:
    if isinstance(value, str) or not isinstance(value, (list, tuple)):
        raise FieldError(f"{label}は文字の並びにしてください")
    if len(value) > MAX_LOGIN_PATTERNS:
        raise FieldError(f"{label}は {MAX_LOGIN_PATTERNS} 個までです")
    return tuple(check_login_pattern(item) for item in value)


def check_login_prompts(value: LoginPrompts) -> LoginPrompts:
    """足すプロンプトのパターン（ユーザー名・パスワード）を確認する。"""
    return LoginPrompts(
        check_login_pattern_list(value.username, "ユーザー名プロンプトのパターン"),
        check_login_pattern_list(value.password, "パスワードプロンプトのパターン"),
    )


def check_hostname(value: str | None, *, strict: bool = False) -> str | None:
    """プロンプトのホスト名。``strict`` は新しく書くとき：見えない文字・向きを変える文字と、長すぎる値も断る。"""
    if value is None:
        return None
    hostname = value.strip()
    if not hostname:
        return None
    if _has_control(hostname) or _SPACE.search(hostname):
        raise FieldError("プロンプトのホスト名に空白・制御文字は使えません")
    if strict:
        _check_strict_text(hostname, "プロンプトのホスト名", MAX_HOST_CHARS)
    return hostname


def check_key_file(kind: str, value: str | None) -> str | None:
    """秘密鍵ファイル（パス）。None は無し。空の文字・制御文字は不可。SSH の機器だけに書ける。"""
    if value is None:
        return None
    if not isinstance(value, str):
        raise FieldError("秘密鍵ファイルは文字か null にしてください")
    if kind != KIND_SSH:
        raise FieldError("秘密鍵ファイルは SSH の機器だけに書けます")
    path = value.strip()
    if not path:
        raise FieldError("秘密鍵ファイルは空にできません（使わないときは書かない）")
    if _has_control(path):
        raise FieldError("秘密鍵ファイルに制御文字は使えません")
    return path


def check_jump_hosts(kind: str, value: Sequence[object], own_name: str | None = None) -> tuple[str, ...]:
    """踏み台の機器の名前の並び。名前の形・重なり・自分自身・最大 5 段をここで確認する（ほかの機器があるかは、接続するときに確認する）。"""
    if isinstance(value, str) or not isinstance(value, (list, tuple)):
        raise FieldError("踏み台は名前の並びにしてください")
    if not value:
        return ()
    if kind != KIND_SSH:
        raise FieldError("踏み台は SSH の機器だけに書けます")
    names: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise FieldError("踏み台の名前は文字にしてください")
        names.append(check_device_name(item))
    if len(names) > MAX_JUMPS:
        raise FieldError(f"踏み台は最大 {MAX_JUMPS} 段です")
    keys = [name_key(name) for name in names]
    if len(set(keys)) != len(keys):
        raise FieldError("踏み台に同じ機器が2回あります")
    if own_name is not None and name_key(own_name) in keys:
        raise FieldError("踏み台に機器自身は入れられません")
    return tuple(names)


def check_keepalive(value: int) -> int:
    if type(value) is not int:
        raise FieldError("キープアライブは整数（秒。0 はなし）にしてください")
    if not 0 <= value <= MAX_KEEPALIVE_SECONDS:
        raise FieldError(f"キープアライブは 0〜{MAX_KEEPALIVE_SECONDS} の整数（秒）にしてください")
    return value


def check_legacy_ssh(kind: str, value: bool) -> bool:
    if type(value) is not bool:
        raise FieldError("レガシーSSH は真偽（true・false）にしてください")
    if value and kind != KIND_SSH:
        raise FieldError("レガシーSSH は SSH の機器だけに書けます")
    return value


def parse_jump_hosts_text(text: str) -> tuple[str, ...]:
    """表の文字（``bastion01,bastion02``）を名前の並びにする。前後の空白は除く。空は空の並び。"""
    if not text.strip():
        return ()
    parts = [part.strip() for part in text.split(",")]
    if any(not part for part in parts):
        raise FieldError("踏み台の名前の間に空の項目があります")
    return tuple(parts)


def parse_keepalive_text(text: str) -> int:
    """表の文字をキープアライブの秒にする（空は既定の 30 秒）。"""
    stripped = text.strip()
    if not stripped:
        return DEFAULT_KEEPALIVE
    return _digits_to_int(stripped, "キープアライブは 0 以上の整数（秒）にしてください", "キープアライブの秒が大きすぎます")


def parse_bool_text(text: str, label: str) -> bool:
    """表の文字を真偽にする（空は偽）。はい・いいえ・true・false・yes・no・1・0（大文字小文字は区別しない。Excel の TRUE・FALSE も）。"""
    word = text.strip().casefold()
    if not word:
        return False
    if word in TRUE_WORDS:
        return True
    if word in FALSE_WORDS:
        return False
    raise FieldError(f"{label} は はい・いいえ・true・false のどれかにしてください")


def check_ssh_fields(device: Device) -> None:
    """機器の SSH の欄（秘密鍵ファイル・踏み台・キープアライブ・レガシーSSH）を確認する。"""
    check_key_file(device.kind, device.key_file)
    check_jump_hosts(device.kind, device.jump_hosts, device.name)
    check_keepalive(device.keepalive)
    check_legacy_ssh(device.kind, device.legacy_ssh)


def _serial_only(kind: str, label: str, is_default: bool) -> None:
    if not is_default and kind != KIND_SERIAL:
        raise FieldError(f"{label} はシリアルの機器だけに書けます")


def check_data_bits(kind: str, value: int) -> int:
    if type(value) is not int:
        raise FieldError("データビットは整数（7・8）にしてください")
    if value not in DATA_BITS:
        raise FieldError("データビットは 7・8 のどちらかにしてください")
    _serial_only(kind, "データビット", value == DEFAULT_DATA_BITS)
    return value


def check_parity(kind: str, value: str) -> str:
    if not isinstance(value, str):
        raise FieldError(f"パリティは文字（{'・'.join(PARITIES)}）にしてください")
    if value not in PARITIES:
        raise FieldError(f"パリティは {'・'.join(PARITIES)} のどれかにしてください")
    _serial_only(kind, "パリティ", value == DEFAULT_PARITY)
    return value


def check_stop_bits(kind: str, value: int) -> int:
    if type(value) is not int:
        raise FieldError("ストップビットは整数（1・2）にしてください")
    if value not in STOP_BITS:
        raise FieldError("ストップビットは 1・2 のどちらかにしてください")
    _serial_only(kind, "ストップビット", value == DEFAULT_STOP_BITS)
    return value


def check_flow_control(kind: str, value: str) -> str:
    if not isinstance(value, str):
        raise FieldError(f"フロー制御は文字（{'・'.join(FLOW_CONTROLS)}）にしてください")
    if value not in FLOW_CONTROLS:
        raise FieldError(f"フロー制御は {'・'.join(FLOW_CONTROLS)} のどれかにしてください")
    _serial_only(kind, "フロー制御", value == DEFAULT_FLOW_CONTROL)
    return value


def check_line_state(kind: str, label: str, value: bool) -> bool:
    """DTR・RTS（開いたときの状態）。既定はオン。オフはシリアルの機器だけに書ける。"""
    if type(value) is not bool:
        raise FieldError(f"{label} は真偽（true・false）にしてください")
    _serial_only(kind, label, value is True)
    return value


def check_rts_with_flow(flow_control: str, rts: bool) -> None:
    """フロー制御が RTS/CTS のとき、RTS は機器との間で自動で切り替わるので、オフにはできない。"""
    if flow_control == FLOW_RTSCTS and not rts:
        raise FieldError("フロー制御が RTS/CTS のとき、RTS はオフにできません")


def check_serial_fields(device: Device) -> None:
    """機器のシリアルの欄（データビット・パリティ・ストップビット・フロー制御・DTR・RTS）を確認する。"""
    check_data_bits(device.kind, device.data_bits)
    check_parity(device.kind, device.parity)
    check_stop_bits(device.kind, device.stop_bits)
    check_flow_control(device.kind, device.flow_control)
    check_line_state(device.kind, "DTR", device.dtr)
    check_line_state(device.kind, "RTS", device.rts)
    check_rts_with_flow(device.flow_control, device.rts)


def _parse_choice(text: str, label: str, words: dict[str, str], default: str) -> str:
    stripped = text.strip()
    if not stripped:
        return default
    found = words.get(stripped) or words.get(stripped.casefold())
    if found is None:
        raise FieldError(f"{label} は {'・'.join(dict.fromkeys(words))} のどれかにしてください")
    return found


def parse_parity_text(text: str) -> str:
    """表の文字をパリティにする（空は none）。なし・偶数・奇数・マーク・スペース／none・even・odd・mark・space。"""
    return _parse_choice(text, "パリティ", PARITY_WORDS, DEFAULT_PARITY)


def parse_flow_control_text(text: str) -> str:
    """表の文字をフロー制御にする（空は none）。なし・RTS/CTS・XON/XOFF／none・rtscts・xonxoff（大文字小文字は区別しない）。"""
    return _parse_choice(text, "フロー制御", FLOW_WORDS, DEFAULT_FLOW_CONTROL)


def _parse_small_int(text: str, label: str, default: int) -> int:
    stripped = text.strip()
    if not stripped:
        return default
    return _digits_to_int(stripped, f"{label} は整数にしてください", f"{label} の数が大きすぎます")


def parse_data_bits_text(text: str) -> int:
    """表の文字をデータビットにする（空は 8）。7・8 の確認は ``check_data_bits``。"""
    return _parse_small_int(text, "データビット", DEFAULT_DATA_BITS)


def parse_stop_bits_text(text: str) -> int:
    """表の文字をストップビットにする（空は 1）。1・2 の確認は ``check_stop_bits``。"""
    return _parse_small_int(text, "ストップビット", DEFAULT_STOP_BITS)


def parse_on_off_text(text: str, label: str) -> bool:
    """表の文字を DTR・RTS の状態にする（空はオン）。オン・オフ・on・off（はい・いいえ・true・false・yes・no・1・0 と Excel の TRUE・FALSE も）。"""
    word = text.strip().casefold()
    if not word:
        return True
    if word in ON_WORDS:
        return True
    if word in OFF_WORDS:
        return False
    raise FieldError(f"{label} は オン・オフ（on・off）のどちらかにしてください")


def check_folder_name(value: str, *, strict: bool = False) -> str:
    """フォルダの名前。``strict`` は新しく書くとき：``.``・``..``、見えない文字・向きを変える文字、長すぎる名前も断る。"""
    name = value.strip()
    if not name:
        raise FieldError("フォルダの名前は空にできません")
    if PATH_SEPARATOR in name:
        raise FieldError(f"フォルダの名前に {PATH_SEPARATOR} は使えません")
    if _has_control(name):
        raise FieldError("フォルダの名前に制御文字は使えません")
    if strict:
        if name in (".", ".."):
            raise FieldError("フォルダの名前に . と .. は使えません")
        _check_strict_text(name, "フォルダの名前", MAX_NAME_CHARS)
    return name


def parse_folder_path(text: str, *, strict: bool = False) -> tuple[str, ...]:
    """``東京/本社/コア`` を名前の並びにする。空の区切り（``東京//コア``・先頭や末尾の ``/``）は誤り。``strict`` は ``check_folder_name`` と同じ。"""
    if not text.strip():
        raise FieldError("フォルダのパスは空にできません")
    return tuple(check_folder_name(part, strict=strict) for part in text.split(PATH_SEPARATOR))


def folder_name_key(name: str) -> str:
    """兄弟のフォルダ名の重なりを見る形（機器名と同じ：大文字小文字を区別せず、NFC にそろえる）。"""
    return name_key(name)


def folder_text(path: Sequence[str]) -> str:
    return PATH_SEPARATOR.join(path)


def check_profile_ids(ids: Sequence[object]) -> tuple[str, ...]:
    """ID の一覧（1件以上・重ならない・ID の形）。"""
    if not ids:
        raise FieldError("ID の一覧は1件以上にしてください（許可なしは none）")
    for item in ids:
        if not is_profile_id(item):
            raise FieldError("プロファイルの ID は default か 32 文字の小文字の 16 進数にしてください")
    if len(set(ids)) != len(ids):
        raise FieldError("プロファイルの ID が重なっています")
    return tuple(str(item) for item in ids)


def check_device_list(devices: DeviceList, *, loading: bool = False) -> None:
    """一覧全体の整合：兄弟のフォルダ名が重ならない（大文字小文字・NFC の違いは区別しない）、機器のフォルダが木にある、機器の名前が重ならない、
    フォルダの入れ子が深すぎない。機器の欄（名前・ホスト・方式・ポート・ユーザー名・文字コード・プロンプトのホスト名・乗り込むときのオプション・
    SSH・シリアルの欄など）も、devices.json を読むときと同じ確かめを通す（書いた直後に読めなくなる一覧を書かない）。
    ``loading`` は devices.json を読むとき：フォルダ名の重なりを大文字小文字・NFC を区別せずに見る確かめだけは、前と同じ（完全に同じ名前だけ）にする
    （すでに保存されている一覧を読めなくしないため）。"""

    def siblings(nodes: list[Folder], depth: int) -> None:
        if depth > MAX_FOLDER_DEPTH:
            raise FieldError(f"フォルダの入れ子が深すぎます（{MAX_FOLDER_DEPTH} 段まで）")
        names = [n.name for n in nodes]
        keys = names if loading else [folder_name_key(name) for name in names]
        if len(set(keys)) != len(keys):
            raise FieldError("同じフォルダの中でフォルダの名前が重なっています（大文字小文字は区別しません）")
        for node in nodes:
            if not isinstance(node.name, str):
                raise FieldError("フォルダの名前は文字にしてください")
            check_folder_name(node.name)
            siblings(node.children, depth + 1)

    siblings(devices.roots, 1)

    def folder_prompts(nodes: list[Folder]) -> None:
        for node in nodes:
            if not (node.host_key_auto_accept is True or node.host_key_auto_accept is False
                    or (isinstance(node.host_key_auto_accept, str) and node.host_key_auto_accept == INHERIT)):
                raise FieldError("ホストキーの自動許可は inherit・true・false のどれかにしてください")
            for flag in (node.ai_shell_inherit_env, node.ai_shell_load_rc):
                if not (flag is True or flag is False or (isinstance(flag, str) and flag == INHERIT)):
                    raise FieldError("AI 用シェルの設定は inherit・true・false のどれかにしてください")
            check_always_approve(node.always_approve)
            if not isinstance(node.rag_cases, RagCases):
                raise FieldError("RAG で検索する案件の型が違います")
            if node.rag_cases.mode == "list":
                try:
                    check_case_names(node.rag_cases.names)
                except ValueError as exc:
                    raise FieldError(str(exc)) from None
            if node.login_prompts is not None:
                check_login_prompts(node.login_prompts)
            try:
                check_commands(node.commands, "commands")
            except CommandError as exc:
                raise FieldError(f"フォルダの登録コマンドが正しくありません（{exc}）") from None
            folder_prompts(node.children)

    folder_prompts(devices.roots)
    seen: set[str] = set()
    for device in devices.devices:
        if devices.chain(device.folder) is None:
            raise FieldError("機器のフォルダが一覧にありません")
        key = name_key(device.name, normalize=not loading)
        if key in seen:
            raise FieldError("機器の名前が重なっています")
        seen.add(key)
        # 読むときと同じ欄の確かめ（書く前にも通す）。方式を先に確かめる（ほかの欄が方式に頼るため）
        for text in (device.name, device.host, device.kind, device.encoding):
            if not isinstance(text, str):
                raise FieldError("機器の名前・ホスト・接続方式・文字コードは文字にしてください")
        check_device_name(device.name)
        check_kind(device.kind)
        check_host(device.kind, device.host)
        check_port(device.kind, device.port)
        for optional in (device.username, device.hostname):
            if optional is not None and not isinstance(optional, str):
                raise FieldError("ユーザー名・プロンプトのホスト名は文字か空にしてください")
        check_username(device.username)
        check_encoding(device.encoding)
        check_hostname(device.hostname)
        for part in device.folder:
            check_folder_name(part)
        check_hop_vrf(device.hop_vrf)
        check_hop_source(device.hop_source)
        check_ssh_fields(device)
        check_serial_fields(device)
        check_enter(device.enter)
        check_backspace(device.backspace)
        check_no_resize_notice(device.no_resize_notice)
        check_shell(device.shell)
        check_platform(device.platform)
        check_no_marker(device.no_marker)
        check_credential_ref(device.credential)
        check_login_prompts(device.login_prompts)
