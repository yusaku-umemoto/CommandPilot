"""AI の欄の機器一覧の一括登録（REQ-97。ADR-0046 決定1・2（区分 C）・3・4・6、ADR-0005・0017・0018・0037）。画面を知らない流れの層。

画面の側（``gui/app_register.py``）が、添付・貼り付けた一覧と機器一覧を渡して呼ぶ。ここは次を持つ。

1. **一覧を読む**（``load_attachment``・``load_pasted``）：CSV・TSV・Excel・貼り付けた表は表、PDF・Word・テキストなどは文、画像は1枚（REQ-102。メタデータを除き縮めた後のもの）。
   **表は、確認の画面で送る列を選べる**（``column_infos``・``select_columns``。初めは全部。外した列は見出しも値も送らず、登録の値の写しにも使わない）。
   **何も捨てず、伏せ字もかけない**（REQ-101。決定者 2026-12-06：一覧の形はさまざまで、パスワード・ユーザー名を見つけきれないので、見つけて消す作りをやめた。使う人が渡したものを消さない）
2. **送る文を作る**（``render``）：表は列の番号・行の番号・セルの文字（行が多いときは見出し・初めの行・列ごとの値の種類だけ）、文は行の番号を付けるだけ。人が確かめる「実際に送る文」は、この文と同じ
   （関所は、確認した文と同じときだけ、伏せずに送る）。パスワード・ユーザー名・鍵・コミュニティなどらしい語があれば、``warning_words`` に入れる（確認の画面の注意に使う。送る文は変えない）。
   ``fingerprint`` は、確認した中身と送り先の指紋
3. **部品 device_list を1回呼ぶ**（``decide_list``）：関所の、一括登録だけが使う口（``Gateway.ask_device_list_unmasked``）を通す。AI が返すのは読み方（表）か行（文）か聞くことか「できない」だけ
4. **AI の答えを、登録の案に直す**（``proposal_from_reading``・``proposal_from_text_rows``）：**値の写しはコードが元の表から行う**（AI が返す名前・ホストの文字は表のときは型に無く、文のときは
   元の文にひとまとまりの語としてあるかを確かめる）。登録しない行（AI が決めた・扱えない機種・1行の値の誤り）は理由つきで分け、残りは登録できる
5. **確かめの表**（``evaluate``）：今の取り込みの計画づくり（``settings/devices/importer.py``）を使う。別の確かめは作らない
6. **戻す**（``Registration``・``plan_undo``・``undo_operate``）：直前の AI からの登録で足した機器と、そのとき作ったフォルダだけ。登録の後に直した物は残す

文の長さの上限（``MAX_TEXT_CHARS``）・送る行の上限（``MAX_SEND_ROWS``）・名前とホストの「近く」（``NEAR_LINES``）は Claude の判断（決定者に未確認）。
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final

from commandpilot.flows.app_action import FOLDER_WORDS, REGISTER_WORDS, normalize
from commandpilot.llm.gateway import ConfirmedDeviceList, Gateway, GatewayRequest, GatewayResult, ImagePart, Preview
from commandpilot.llm.gateway.permission import PermissionSource
from commandpilot.llm.gateway.prompt import neutralize
from commandpilot.llm.gateway.reason_texts import reason_sentence
from commandpilot.parts.loader import LoadedPart, load_part_by_name, run_part
from commandpilot.parts.runtime import PartDone, PartHalted
from commandpilot.parts.spec import PartError, PartPlaces
from commandpilot.safety.masking import mask_text
from commandpilot.settings.devices import editing, importer, model
from commandpilot.settings.devices import ledger as ledger_mod
from commandpilot.settings.devices.editing import EditChange, EditResult, NewDeviceDefaults
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.table import (
    COL_CREDENTIAL,
    COL_FOLDER,
    COL_HOST,
    COL_KIND,
    COL_NAME,
    COL_PLATFORM,
    COL_PORT,
    COL_USERNAME,
    COLUMNS,
    LABELS,
    LEGACY_LABELS,
    RawRows,
    Row,
    Sheet,
    Table,
    TableError,
    build_table,
    filled_rows,
    read_sheets_bytes,
    rows_from_text,
)
from commandpilot.tasks.record import TaskRecord

PART_NAME: Final = "device_list"

FORM_TABLE: Final = "table"
FORM_TEXT: Final = "text"
FORM_IMAGE: Final = "image"  # REQ-102：画像1枚の一覧

MAX_SEND_ROWS: Final = 100  # 見出しのほかに送るデータの行が、これまでなら全部送る
HEAD_ROWS: Final = 20  # 超えたとき、見出しのほかに送る初めの行の数
MAX_KIND_VALUES: Final = 30  # 超えたとき、列ごとに書く値の種類の数の上限（超える列は「種類が多い」とだけ書く）
MAX_TEXT_CHARS: Final = 20_000  # 文の長さの上限（超えたら、表にして添付するよう案内する）
MAX_CELL_CHARS: Final = 200
MAX_SHEETS: Final = 20
NEAR_LINES: Final = 2  # 名前とホストが「近い」と見る行の離れ（同じ行か、これ以内で、間に空いた行が無い）
MAX_ASKS: Final = 2  # 1つの頼みで聞く回数
MAX_FOLDERS_SENT: Final = 200  # 許可しているフォルダとして送るパスの数（ADR-0046 決定4）

TEXT_IMAGE_UNREADABLE: Final = "画像を読めませんでした。別の画像にするか、表（CSV・Excel）か、文字を取り出せるファイルにしてください"
TEXT_NO_COLUMNS: Final = "送る列がありません。1つ以上の列を選んでください"
TEXT_IMAGE_ROWS_NOTE: Final = "画像から読んだ行です。名前・ホストを画像と見比べてください"
REASON_IMAGE_NO_NAME: Final = "名前が画像から読み取れなかったため、登録しません"
REASON_IMAGE_NO_HOST: Final = "ホストが画像から読み取れなかったため、登録しません"
TEXT_TOO_MANY_FILES: Final = "一覧のファイルは、1回に1つだけ渡せます。1つにまとめるか、1つずつ頼んでください"
TEXT_NO_TEXT: Final = "一覧から文字を取り出せませんでした。表（CSV・Excel）か、文字のファイルにしてください"
TEXT_TOO_LONG: Final = f"一覧の文が長すぎます（{MAX_TEXT_CHARS:,} 文字まで）。表（CSV・Excel）にして添付してください"
TEXT_EMPTY: Final = "一覧が空です"
TEXT_SECRET_ROLE: Final = "AI が、パスワードらしい列を、名前・ホスト・ユーザー名・認証情報・フォルダなどの列に当てました。パスワードの値を機器一覧に入れないため、使いません"
TEXT_NO_LIST: Final = "一覧のファイルを添付するか、一覧を入力欄に貼り付けてから頼んでください"
# 1〜2行の頼みで、機器の行（アドレスなど）が読めなかったとき（「Ubuntu002 を 19268.10.21 で登録して」のような打ち間違い。決定者が画面で見つけた 2026-12-08）
TEXT_NO_DEVICE_IN_REQUEST: Final = ("頼みの文から、登録する機器のアドレスが読めませんでした。IP アドレスの打ち間違いが無いか確認して、"
                                    "「sw01 192.0.2.21 を登録して」のように、名前とアドレスを書いて頼んでください（一覧のファイルを添付するか、一覧を貼り付けてもかまいません）")
TEXT_FOLDER_UNDECIDED: Final = "入れるフォルダが決まりませんでした。どのフォルダに入れるかを書いて、もう一度頼んでください"


@dataclass(frozen=True)
class Refusal:
    """断る（何も登録しない）。text は人に見せる文。"""

    text: str


# ---------------------------------------------------------------- 一覧を読む


@dataclass(frozen=True)
class SheetData:
    """表のシート1枚。rows は空でない行（ファイルの行の番号, セル）。REQ-101：どの列の値も捨てず、伏せない（渡されたまま）。"""

    number: int
    name: str
    rows: tuple[tuple[int, tuple[str, ...]], ...]
    column_count: int
    merges: tuple[tuple[int, int, int, int], ...] = ()  # REQ-103：Excel の結合セルの範囲（最初の行・最初の列・最後の行・最後の列）。送る列の見出しを見せるときだけ使う（送る文・値の写しには使わない）

    def raw_rows(self) -> RawRows:
        return [(number, list(cells)) for number, cells in self.rows]


@dataclass(frozen=True)
class ImageData:
    """一覧の画像1枚（REQ-102）。添付の読み取りが、メタデータ（EXIF・XMP・コメント）を除き、縮めて作り直した後のもの。確認の画面で見せるのも、送るのも、このバイト列。
    sha256 は、このバイト列の SHA-256。名前は、人に見せる・記録に残す名前（送る文には入れない）。"""

    name: str
    mime: str
    data: bytes = field(repr=False)
    width: int
    height: int
    sha256: str

    def part(self) -> ImagePart:
        return ImagePart(self.name, self.mime, self.data, self.width, self.height, self.sha256)


@dataclass(frozen=True)
class Source:
    """読んだ一覧。table のときは sheets、text のときは text（元の文。名前・ホストが元の文にあるかの確かめに使う。メモリの中だけ）、image のときは image（REQ-102）。"""

    name: str
    form: str
    sha256: str
    sheets: tuple[SheetData, ...] = ()
    text: str = ""
    template: importer.LoadedSource | None = None  # 今のひな形か UnisonPilot の台帳の見出しのとき、そのまま取り込みへ進むための読み込み結果
    image: ImageData | None = None

    @property
    def rows(self) -> int:
        """画面・記録に出す「行の数」（表は空でない行の合計、文は行の数、画像は 0）。"""
        if self.form == FORM_TABLE:
            return sum(len(sheet.rows) for sheet in self.sheets)
        if self.form == FORM_IMAGE:
            return 0
        return len(self.text.splitlines())


def _digest(name: str, content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def clean_name(name: str) -> str:
    return " ".join("".join(ch for ch in name if unicodedata.category(ch) not in ("Cc", "Cf", "Zl", "Zp")).split())[:255] or "一覧"


_DATA_LIKE = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}|[0-9a-fA-F]*:[0-9a-fA-F:]*:[0-9a-fA-F]+|https?://|\w@\w|[A-Za-z0-9-]+\.[A-Za-z0-9-]+\.[A-Za-z]{2,}")
HEADER_CELL_CHARS: Final = 40


_HEADER_WORDS_ASCII = frozenset({"user", "username", "name", "id", "userid", "login", "account", "credential", "credentials", "cred", "ref", "ssh", "telnet", "device", "no"})
_HEADER_WORDS_JAPANESE = ("ユーザー", "ユーザ", "ログイン", "アカウント", "認証情報", "資格", "名前", "認証", "情報", "名", "の")


def _pure_header_phrase(cell: str) -> bool:
    """見出しの語だけでできた文字か（user・ユーザー名・認証情報・SSH user など）。値（alice-user・cred-tokyo）は、ほかの語が混ざるので当たらない。"""
    key = ledger_mod.header_key(cell)
    for word in _HEADER_WORDS_JAPANESE:
        key = key.replace(word, " ")
    return all(part in _HEADER_WORDS_ASCII for part in re.split(r"[\s_\-./:()（）]+", key) if part)



_EXTRA_LABELS = ("id", "装置名","機器id", "ホスト名", "管理ip", "ipアドレス", "ip", "アドレス", "拠点", "場所", "設置場所", "機種", "型番", "メーカー", "用途", "備考", "シリアル", "シリアル番号", "os", "vendor",
                 "device", "host", "hostname", "address", "location", "site", "group", "role", "model", "kind", "folder", "platform", "name")
_KNOWN_LABELS = frozenset(ledger_mod.header_key(text) for text in (*LABELS.values(), *LEGACY_LABELS, *COLUMNS, *ledger_mod.LEDGER_COLUMNS, *_EXTRA_LABELS))


def _label_count(cells: Sequence[str]) -> int:
    """行の中の、見出しの語（機器名・ホスト・フォルダ・機種など。パスワード・ユーザー名・認証情報の見出しも）の数。値らしい文字（アドレス・ドメインなど）がある欄は数えない。"""
    count = 0
    for cell in cells:
        text = cell.strip()
        if not text or _DATA_LIKE.search(text) or len(text) > HEADER_CELL_CHARS:
            continue
        if (ledger_mod.header_key(text) in _KNOWN_LABELS or ledger_mod.is_secret_header(text)
                or (_pure_header_phrase(text) and (ledger_mod.is_username_header(text) or ledger_mod.is_credential_header(text)))):
            count += 1
    return count


def _is_header_word(cell: str) -> bool:
    """欄が見出しの語か。パスワードらしい見出しは、英字の語がすべて見出しの語のときだけ（snmp-mgr01 のような機器名を、snmp の語があるだけで見出しにしない）。"""
    if _label_count([cell]) == 0:
        return False
    key = ledger_mod.header_key(cell)
    if key not in _KNOWN_LABELS and ledger_mod.is_secret_header(cell):
        return all(_segments(word.rstrip("0123456789") or word) or _segments(word) for word in re.findall(r"[a-z][a-z0-9]*", key))
    return True


# 見出しの語の一覧。パスワードらしい語は ledger の1つだけを使う（ずれると AuthKey などが見出しの語にならない）
_KNOWN_WORDS = _HEADER_WORDS_ASCII | _KNOWN_LABELS | ledger_mod.SECRET_TOKENS | {"private", "shared", "pre", "api"}
_EXTRA_PARTS: Final = frozenset({"console", "vty", "aux", "line", "exec", "privileged", "admin", "root", "operator"})  # パスワードの種類を言う語（Console PW・VTY PW）。単独では見出しの語にならない（パスワードらしい語と一緒のときだけ）
_VERSION_WORD = re.compile(r"v\d[a-z]?")  # SNMP の版（snmpv3・snmpv2c の v3・v2c）
_HOSTNAME_LIKE = re.compile(r"[A-Za-z0-9._\-]+")
_ENDS_WITH_SECRET = re.compile(r"[a-z][a-z0-9]+(?:pw|key)\d*")  # 語に pw・key を続けた1語（LoginPW・RadiusKey・BgpMd5Key）。見出しらしい行（行や欄の中に見出しの語が2つ以上）でだけ使う（monkey などの語を、単独では見出しにしない）


def _ends_with_secret(text: str) -> bool:
    return _ENDS_WITH_SECRET.fullmatch(ledger_mod.header_key(text)) is not None


def _segments(word: str) -> bool:
    """英数字の語が、見出しの語（と SNMP の版）をつなげただけでできているか（enablepw＝enable＋pw・sshkey・snmpv3＝snmp＋v3）。数字は版の中にしか認めない（pw1・snmp01 は違う）。"""
    ok = [True] + [False] * len(word)
    for end in range(1, len(word) + 1):
        ok[end] = any(ok[start] and (word[start:end] in _KNOWN_WORDS or word[start:end] in _EXTRA_PARTS or _VERSION_WORD.fullmatch(word[start:end]) is not None)
                      for start in range(end))
    return ok[-1]


def _strong_secret_cell(text: str) -> str | None:
    """強い語（password・パスワードなど）を含む欄の、その語（なければ None）。ほかの語が混ざっても当たる（「Enable Password (Tokyo)」「Password2」）。
    ただし、空白・かっこ・日本語の無い英数字の語（機器名らしい形）は、強い語のほかが見出しの語だけのときに限る（機器名 password-sw を、パスワードの見出しと取り違えない）。"""
    strong = ledger_mod.strong_secret_word(text)
    if strong is None or not _HOSTNAME_LIKE.fullmatch(text):
        return strong
    rest = ledger_mod.header_key(text).replace(strong, " ")
    parts = [re.sub(r"\d+$", "", part) for part in re.split(r"[\s_\-.]+", rest) if part]
    return strong if all(part in _KNOWN_WORDS or not part for part in parts) else None


def _is_strict_secret_word(cell: str) -> bool:
    """見出しのすぐ下の行の欄を、これだけで見るとき：パスワードらしい見出しの語だけでできた欄か。数字で終わる語（snmp01・token01・pass01・pw1）は、機器名の値かもしれないので見出しの語にしない。"""
    if not ledger_mod.is_secret_header(cell) or not _is_header_word(cell):
        return False
    key = ledger_mod.header_key(cell)
    if any(part.isdigit() for part in re.split(r"[\s_\-./:()（）]+", key)):  # 数字だけの部分（pin-01・snmp-01）は機器名の番号
        return False
    return all(_segments(word) for word in re.findall(r"[a-z][a-z0-9]*", key))  # 数字で終わる語は版（snmpv3）のほかは違う


def _clean_sheet(number: int, sheet: Sheet) -> SheetData:
    """シート1枚から、空の行を除くだけ（REQ-101：パスワードらしい列を捨てる・ユーザー名の列を隠す処理は無い。何も捨てず、何も伏せない）。"""
    rows = [(n, tuple(cells)) for n, cells in sheet.rows if any(cell.strip() for cell in cells)]
    column_count = max((len(cells) for _n, cells in rows), default=0)
    return SheetData(number, sheet.name, tuple(rows), column_count, tuple(sheet.merges))


def _template_of(sheet: Sheet) -> importer.LoadedSource | None:
    """見出しが今のひな形か UnisonPilot の台帳のとき、その読み込み結果（そうでなければ None）。台帳は、今の取り込みがパスワードらしい列を読まない。"""
    try:
        if not sheet.rows:
            return None
        if ledger_mod.is_ledger(sheet.rows):
            return importer.LoadedSource(ledger=ledger_mod.read_ledger(sheet.rows))
        return importer.LoadedSource(table=build_table(sheet.rows), check_credentials=True)
    except TableError:
        return None


def _table_source(name: str, sheets: list[Sheet], digest: str) -> Source | Refusal:
    if len(sheets) > MAX_SHEETS:
        sheets = sheets[:MAX_SHEETS]
    cleaned = [_clean_sheet(number, sheet) for number, sheet in enumerate(sheets, start=1)]
    if not any(sheet.rows for sheet in cleaned):
        return Refusal(TEXT_EMPTY)
    return Source(name, FORM_TABLE, digest, tuple(cleaned), template=_template_of(sheets[0]))


def load_table_bytes(name: str, data: bytes) -> Source | Refusal:
    """CSV・TSV・Excel の中身から、表の一覧を作る。読めなければ断る文。"""
    try:
        sheets = read_sheets_bytes(name, data)
    except TableError as exc:
        return Refusal(f"一覧を表として読めません：{exc}")
    return _table_source(clean_name(name), sheets, _digest(name, data))


_TEXT_SPLIT = re.compile(r"[\s|,;:：=＝、。，．・「」『』（）()\[\]{}<>\"'!?！？/\\]+")
MAX_SECRET_WORDS_SHOWN: Final = 8  # 断る文に出す、見つかった語の数の上限


def secret_words_in(text: str) -> tuple[str, ...]:
    """文の中の、パスワードらしい見出しの語（PW・Password・PIN・SNMP・enable・鍵・暗証番号など。表の見出しと同じ決まり）。値は返さない（見つかった語だけ。同じ語は1つ）。
    語は、空白と区切りの文字（| , ; タブ : = と句読点）で分ける。アドレスなど値らしい語・数字で終わる語（snmp01・pw1）・ほかの語が混ざった語（snmp-mgr01）は、強い語（password など）のほかは当てない。"""
    found: dict[str, None] = {}
    for line in text.splitlines():
        tokens = [token for token in _TEXT_SPLIT.split(line) if token]
        header_line = _label_count(tokens) >= 2  # 見出しらしい行（見出しの語が2つ以上）では、数字で終わる語（PW1・Pass2・Secret1・PIN1）も見出しの語と見る
        for token in tokens:
            strong = _strong_secret_cell(token)
            if strong is not None:
                found.setdefault(strong, None)  # 語の全体は出さない（「MyPassword99」のような値の全部を、画面・記録へ出さないため）
            elif len(token) <= HEADER_CELL_CHARS and not _DATA_LIKE.search(token) and (
                    (ledger_mod.is_secret_header(token) and (_is_strict_secret_word(token) or (header_line and _is_header_word(token))))
                    or (header_line and _ends_with_secret(token))):
                found.setdefault(token, None)
    for word in ledger_mod.secret_words_in_text(text):
        found.setdefault(word, None)
    return tuple(found)


def sensitive_words_in(text: str) -> tuple[str, ...]:
    """送る文の中の、パスワード・ユーザー名・認証情報・鍵・コミュニティなどらしい見出しの語（確認の画面の注意に出す。値は返さない。同じ語は1つ。8語まで）。
    ``secret_words_in`` に、ユーザー名・認証情報の見出しの語（user・ユーザー名・認証情報など。見出しの語だけでできた語）を足したもの。
    **注意を出すだけで、送る文は変えない**（見落としても、注意が出ないだけ）。"""
    found: dict[str, None] = dict.fromkeys(secret_words_in(text))
    for line in text.splitlines():
        for token in _TEXT_SPLIT.split(line):
            if (token and len(token) <= HEADER_CELL_CHARS and not _DATA_LIKE.search(token) and _pure_header_phrase(token)
                    and (ledger_mod.is_username_header(token) or ledger_mod.is_credential_header(token))):
                found.setdefault(token, None)
    return tuple(found)[:MAX_SECRET_WORDS_SHOWN]


def load_text(name: str, text: str) -> Source | Refusal:
    """文の一覧（PDF・Word・テキストなど）。元の文はそのまま持つ（REQ-101：伏せ字も、断る処理も無い。パスワードらしい語の注意は ``render`` が付ける）。"""
    if not text.strip():
        return Refusal(TEXT_NO_TEXT)
    return Source(clean_name(name), FORM_TEXT, _digest(name, text.encode("utf-8")), text=text)


def load_image(name: str, images: Sequence[Any]) -> Source | Refusal:
    """画像1枚の一覧（REQ-102）。``images`` は添付の読み取りが、メタデータを除き縮めて作り直した画像（mime・data・width・height を持つ）で、1枚目を使う。
    無ければ断る。SHA-256 は、この作り直した後のバイト列から求める（確認の画面で見せるもの・送るものと同じ）。"""
    if not images:
        return Refusal(TEXT_IMAGE_UNREADABLE)
    first = images[0]
    data = bytes(first.data)
    if not data:
        return Refusal(TEXT_IMAGE_UNREADABLE)
    digest = hashlib.sha256(data).hexdigest()
    shown = clean_name(name)
    image = ImageData(shown, str(first.mime), data, int(first.width), int(first.height), digest)
    return Source(shown, FORM_IMAGE, digest, image=image)


def load_attachment(name: str, kind: str, data: bytes, text: str, images: Sequence[Any] = ()) -> Source | Refusal:
    """添付1つから一覧を作る。kind は ``pilot_attachments`` の形式（csv・tsv・xlsx は表、image は画像1枚（``images`` は作り直した後の画像。REQ-102）、
    それ以外は ``text``（読み取りの文）を使う）。"""
    if kind == "image":
        return load_image(name, images)
    if kind in ("csv", "tsv", "xlsx"):
        return load_table_bytes(name, data)
    return load_text(name, text)


PASTED_NAME: Final = "貼り付けた一覧"


def load_pasted(text: str) -> Source | Refusal:
    """入力欄に貼り付けた一覧。タブ区切りの表（Excel から写した表）なら表、そうでなければ文。"""
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return Refusal(TEXT_EMPTY)
    tabbed = sum(1 for line in lines if "\t" in line)
    if len(lines) >= 2 and tabbed * 2 >= len(lines):
        try:
            sheet = Sheet("", rows_from_text(text, "\t"))
        except TableError as exc:
            return Refusal(f"貼り付けた一覧を表として読めません：{exc}")
        return _table_source(PASTED_NAME, [sheet], _digest(PASTED_NAME, text.encode("utf-8")))
    if len(lines) >= 2:  # markdown の表（|）・; 区切り・コンマ区切りの表は、欄の数がそろった行が8割以上なら表として読む（REQ-101：捨てずにそのまま送るので、表の形にするのは、列の読み方を決めるため）
        for delimiter in ("|", ";", ","):
            if sum(1 for line in lines if delimiter in line) < 2:
                continue
            table = _delimited_source(text, delimiter)
            if table is not None:
                return table
    return load_text(PASTED_NAME, text)  # 空白でそろえた表・欄の数がそろわない表は、表にしない（空の欄で値が隣の列にずれ、パスワードの値が捨てない列に入るのを防ぐ）。文のまま送る（REQ-101：パスワードらしい語があっても断らない。確認の画面に注意が出る）


_MARKDOWN_RULE = re.compile(r":?-{2,}:?")


def _delimited_rows(text: str, delimiter: str) -> RawRows:
    """貼り付けた文を、区切りの文字で行に分ける。コンマは CSV の決まり（引用符つき）、| と ; は単純に分ける（markdown の表の `|---|` の行は除く）。"""
    if delimiter == ",":
        return rows_from_text(text, ",")
    rows: RawRows = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        body = line.strip()
        if delimiter == "|":
            body = body.removeprefix("|").removesuffix("|")
        cells = [cell.strip() for cell in body.split(delimiter)]
        if delimiter == "|" and all(_MARKDOWN_RULE.fullmatch(cell) or not cell for cell in cells) and any(cells):
            continue
        rows.append((number, cells))
    return rows


def _delimited_source(text: str, delimiter: str) -> Source | None:
    """区切りで列に分けられる貼り付けを表にする。欄の数がそろわない行があり、しかもパスワードらしい語があるときは表にしない（None。区切りの文字を含む値で、パスワードの値が別の列へずれるのを防ぐ）。"""
    try:
        rows = _delimited_rows(text, delimiter)
    except TableError:
        return None
    widths = [len(cells) for _n, cells in rows if any(cell.strip() for cell in cells)]
    while len(widths) > 1 and widths[0] == 1:  # 表の上の題名の行（区切りが無い行。「Register these devices」など）は、欄の数をそろえるかの数に入れない
        widths.pop(0)
    counted = list(widths)
    while len(counted) > 1 and counted[-1] == 1:  # 表の後ろの、区切りが無い行（「Thanks」・英語の頼みの行）も、数に入れない（表が文になって、ユーザー名を隠す決まりが効かなくなるのを防ぐ）
        counted.pop()
    common = max(set(counted), key=counted.count) if counted else 0
    if common < 2 or sum(1 for width in counted if width == common) * 5 < len(counted) * 4:
        return None
    if any(width != common for width in widths) and secret_words_in(text):
        return None
    table = _table_source(PASTED_NAME, [Sheet("", rows)], _digest(PASTED_NAME, text.encode("utf-8")))
    return table if isinstance(table, Source) else None


# ---------------------------------------------------------------- 依頼の文と貼り付けた一覧

_PLAIN_REMOVE: Final = sorted(
    ("一括登録", "機器一覧に", "機器一覧へ", "機器一覧", "登録して", "登録したい", "登録する", "登録お願い", "取り込んで", "取り込みたい", "取り込む", "取り込み", "登録",
     "これを", "これ", "この", "一覧", "ファイル", "お願いします", "お願い", "ください", "下さい", "します", "して", "を", "に", "へ", "で", "は", "が", "の", "も", "と", "表"),
    key=len, reverse=True)
_PLAIN_PUNCT = re.compile(r"[\s。、，,.!！?？「」『』（）()・:：]")


def only_register_request(text: str) -> bool:
    """頼みが「登録して」だけか（フォルダの分け方などの頼みが無いか）。登録の言葉・これ・この・一覧・ファイル・お願いします・助詞・句読点を除くと、何も残らないこと。"""
    rest = normalize(text)
    rest = _PLAIN_PUNCT.sub("", rest)
    previous = None
    while previous != rest:
        previous = rest
        for word in _PLAIN_REMOVE:
            rest = rest.replace(word, "")
    return not rest.strip()


_LIST_MARKS = re.compile(r"[\t,;|]|\d{1,3}(?:\.\d{1,3}){3}")  # 一覧の行のしるし：タブ・コンマ・セミコロン・縦線・IPv4 のアドレス
MAX_REQUEST_LINE_CHARS: Final = 200
MAX_REQUEST_LINES: Final = 3


def _is_request_line(line: str) -> bool:
    """依頼の行か：登録の言葉かフォルダの言葉があり、一覧の行のしるし（タブ・コンマなど・アドレス）が無い、短い行。"""
    if not line.strip() or len(line.strip()) > MAX_REQUEST_LINE_CHARS or _LIST_MARKS.search(line):
        return False
    if _has_secret_value(line):  # パスワードなどの値が続く行は、依頼ではなく一覧の行
        return False
    folded = normalize(line)
    return any(word in folded for word in REGISTER_WORDS) or any(word in folded for word in FOLDER_WORDS)


def request_lines_of(text: str) -> tuple[str, str]:
    """貼り付けた文を、依頼の行（3行まで）と、一覧（ほかの行）に分ける。依頼の行にするのは、**一覧の塊の前（先頭から続く行）と後ろ（末尾から続く行）にある行だけ**で、
    登録の言葉かフォルダの言葉があり、タブ・コンマ・アドレスなど一覧の行のしるしが無い行に限る。一覧の途中の行は、言葉があっても一覧の行として扱う
    （その行の値を、依頼の文として LLM・監査ログ・作業記録へ回さない。見出しの行の「フォルダ」の語も同じ）。"""
    lines = text.splitlines()
    taken: set[int] = set()
    for order in (range(len(lines)), range(len(lines) - 1, -1, -1)):
        for index in order:
            if not lines[index].strip():
                continue
            if len(taken) >= MAX_REQUEST_LINES or not _is_request_line(lines[index]):
                break
            taken.add(index)
    requests = [lines[index].strip() for index in sorted(taken)]
    rest = [line for index, line in enumerate(lines) if index not in taken]
    return "\n".join(requests), "\n".join(rest).strip("\n")


# ---------------------------------------------------------------- 列の選択（REQ-102）

HEADER_SCAN_ROWS: Final = 5  # 見出しの行を探す、シートの初めの行の数
EXAMPLE_CHARS: Final = 40  # 値の例の長さ
ColumnKey = tuple[int, int]  # （シートの番号, 列の番号）。どちらも 1 から。ファイルを読んだときの番号（外した後に振り直す前）


@dataclass(frozen=True)
class ColumnInfo:
    """確認の画面に出す、列1つ。header は見出し（無いこともある）、example は見出しより下の最初の空でない欄、warning は、パスワード・ユーザー名・鍵・コミュニティなどらしい語
    （見出しと、そのすぐ下の欄から見つけたもの。注意の印を出すだけ。送る文は変えない）。"""

    sheet: int
    column: int
    header: str = ""
    example: str = ""
    warning_words: tuple[str, ...] = ()


@dataclass(frozen=True)
class SheetColumns:
    number: int
    name: str
    columns: tuple[ColumnInfo, ...]


def _header_index(sheet: SheetData) -> int:
    """シートの初めの5行のうち、見出しの語が最も多い行（同じ数なら上の行）の、``sheet.rows`` の中の位置。見出しの語が1つも無ければ 0（1行目）。"""
    best, best_count = 0, 0
    for index, (_number, cells) in enumerate(sheet.rows[:HEADER_SCAN_ROWS]):
        count = _label_count(cells)
        if count > best_count:
            best, best_count = index, count
    return best


def _cell(cells: Sequence[str], column: int) -> str:
    return cells[column - 1] if 1 <= column <= len(cells) else ""


HEADER_JOIN_CHARS: Final = 80  # 2段の見出しをつないだ文字の長さの上限
HEADER_JOIN: Final = " / "
_Group = tuple[int, int, str, bool]  # （最初の列, 最後の列, 組の見出し, Excel の結合か）


def _header_groups(sheet: SheetData, number: int, cells: Sequence[str]) -> list[_Group]:
    """見出しの行の「横の組」（2列以上）：Excel の、この行だけで横に結合したセルと、隣り合う2つ以上の欄に同じ見出しが続くところ（CSV など。結合の情報が無い表）。"""
    groups: list[_Group] = []
    for first_row, first_col, last_row, last_col in sheet.merges:
        if first_row == number and last_row == number and last_col > first_col:
            groups.append((first_col, last_col, _clean_cell(_cell(cells, first_col)), True))
    column = 1
    while column <= len(cells):
        text = _clean_cell(_cell(cells, column))
        end = column
        while text and end < len(cells) and _clean_cell(_cell(cells, end + 1)) == text:
            end += 1
        if end > column and not any(first <= column <= last and merged for first, last, _t, merged in groups):
            groups.append((column, end, text, False))
        column = end + 1
    return groups


@dataclass(frozen=True)
class _TwoTier:
    upper: tuple[str, ...]
    lower: tuple[str, ...]
    groups: tuple[_Group, ...]
    lower_position: int  # ``sheet.rows`` の中での、下の段の行の位置


def _two_tier(sheet: SheetData, upper_position: int) -> _TwoTier | None:
    """``sheet.rows[upper_position]`` を上の段、その次の行を下の段とする、2段の見出しか（REQ-103）。見分けられなければ None（今のまま見せる）。
    上の段：横の組があり、空でない欄が2つ以上（題名の行を使わない）。下の段：どの欄にも値らしい文字（アドレス・ドメインなど）が無く40文字以内で、
    ある横の組の下で2つ以上の欄が埋まっていて、見出しの語が1つ以上ある。横の組の外の列で、上も下も埋まっている行は2段と見ない。"""
    if upper_position < 0 or upper_position + 1 >= len(sheet.rows):
        return None
    upper_number, upper_cells = sheet.rows[upper_position]
    lower_number, lower_cells = sheet.rows[upper_position + 1]
    if lower_number != upper_number + 1 or sum(1 for cell in upper_cells if cell.strip()) < 2:
        return None
    groups = _header_groups(sheet, upper_number, upper_cells)
    if not groups:
        return None
    if any(cell.strip() and (_DATA_LIKE.search(cell) or len(cell.strip()) > HEADER_CELL_CHARS) for cell in lower_cells):
        return None
    if _label_count(lower_cells) < 1:  # 結合の情報があるときも、下の段に見出しの語が1つ以上あること（ホスト名だけのデータの行を、下の段と取り違えない）
        return None
    covered = {column for first, last, _text, _merged in groups for column in range(first, last + 1)}
    if any(column not in covered and _cell(upper_cells, column).strip() and _cell(lower_cells, column).strip() for column in range(1, max(len(upper_cells), len(lower_cells)) + 1)):
        return None  # 横の組の外の列で、上も下も埋まっている行は、2段の見出しではない（題名の行の右の「作成日 …」など）
    for first, last, _text, _merged in groups:
        if sum(1 for column in range(first, last + 1) if _cell(lower_cells, column).strip()) >= 2:
            return _TwoTier(tuple(upper_cells), tuple(lower_cells), tuple(groups), upper_position + 1)
    return None


def _two_tier_header(tier: _TwoTier, column: int) -> str:
    """2段の見出しの列の見出し：「上（横の組の中なら、組の見出し） / 下」。どちらかが空なら、空でない方だけ（同じ文字なら1つ）。"""
    top = _clean_cell(_cell(tier.upper, column))
    if not top:
        top = next((text for first, last, text, _merged in tier.groups if first <= column <= last), "")
    parts = [part for part in (top, _clean_cell(_cell(tier.lower, column))) if part]
    if len(parts) == 2 and parts[0] == parts[1]:
        parts = parts[:1]
    return HEADER_JOIN.join(parts)[:HEADER_JOIN_CHARS]


def column_infos(source: Source) -> tuple[SheetColumns, ...]:
    """表の一覧の、シートごと・列ごとの情報（確認の画面の列の一覧）。表でなければ空。
    見出しが2段のとき（``_two_tier``）は、見出しを「上 / 下」とつなぎ、値の例は下の段よりさらに下の行から取る。**送る文は変えない**。"""
    if source.form != FORM_TABLE:
        return ()
    found: list[SheetColumns] = []
    for sheet in source.sheets:
        columns: list[ColumnInfo] = []
        if sheet.rows:
            index = _header_index(sheet)
            tier = _two_tier(sheet, index) or _two_tier(sheet, index - 1)
            header_cells = sheet.rows[index][1]
            below = sheet.rows[(tier.lower_position if tier is not None else index) + 1 :]
            for column in range(1, sheet.column_count + 1):
                if tier is not None:
                    header = _two_tier_header(tier, column)
                    shown = header
                    seen_words = (*sensitive_words_in(header), *sensitive_words_in(_clean_cell(_cell(tier.upper, column))),
                                  *sensitive_words_in(_clean_cell(_cell(tier.lower, column))))
                else:
                    header = _clean_cell(_cell(header_cells, column))
                    shown = header[:EXAMPLE_CHARS]
                    seen_words = tuple(sensitive_words_in(header))
                example = next((_clean_cell(_cell(cells, column))[:EXAMPLE_CHARS] for _n, cells in below if _cell(cells, column).strip()), "")
                next_cell = _clean_cell(_cell(below[0][1], column)) if below else ""
                words = dict.fromkeys((*seen_words, *sensitive_words_in(next_cell)))
                columns.append(ColumnInfo(sheet.number, column, shown, example, tuple(words)[:MAX_SECRET_WORDS_SHOWN]))
        found.append(SheetColumns(sheet.number, _clean_cell(sheet.name), tuple(columns)))
    return tuple(found)


def all_column_keys(source: Source) -> tuple[ColumnKey, ...]:
    return tuple((sheet.number, info.column) for sheet in column_infos(source) for info in sheet.columns)


def select_columns(source: Source, excluded: Iterable[ColumnKey]) -> Source | Refusal:
    """外す列（``excluded``）を取り除いた一覧を作る。**外した列は、見出しも値も一覧から消える**（AI に送る文にも、AI の答えから値を写す元にもならない）。残った列は詰めて番号を振り直す。
    行はファイルの行の番号のまま残し、外した結果、全部の欄が空になった行は除く。全部の列を外したシートは「空のシート」として番号を残す。
    送る列が1つも残らなければ断る。外す列が無ければ、渡された一覧をそのまま返す。表でない一覧（文・画像）は、そのまま。
    作り直した一覧には、ひな形として読んだ結果を持たせない。"""
    drop = frozenset(excluded)
    if source.form != FORM_TABLE or not drop:
        return source
    sheets: list[SheetData] = []
    for sheet in source.sheets:
        keep = [column for column in range(1, sheet.column_count + 1) if (sheet.number, column) not in drop]
        rows = []
        for number, cells in sheet.rows:
            kept = tuple(_cell(cells, column) for column in keep)
            if any(cell.strip() for cell in kept):
                rows.append((number, kept))
        sheets.append(SheetData(sheet.number, sheet.name, tuple(rows), len(keep) if rows else 0))
    if not any(sheet.rows for sheet in sheets):
        return Refusal(TEXT_NO_COLUMNS)
    return replace(source, sheets=tuple(sheets), template=None)


def excluded_column_names(source: Source, excluded: Iterable[ColumnKey]) -> tuple[str, ...]:
    """外した列の名前（作業記録・監査ログに残す。値は残さない）。見出しの行がはっきりしているとき（その行に見出しの語が2つ以上あり、その欄がアドレスなどの値らしくなく、
    40文字以内）だけ見出しの文字を使い、それ以外は「シート 1・列 3」とだけ書く（見出しの無い表で、値を名前として記録しないため）。呼ぶ側が、残す前に今の伏せ字をかける。"""
    names: list[str] = []
    sheets = {sheet.number: sheet for sheet in source.sheets}
    for sheet_number, column in sorted(set(excluded)):
        label = f"シート {sheet_number}・列 {column}"
        sheet = sheets.get(sheet_number)
        if sheet is not None and sheet.rows:
            cells = sheet.rows[_header_index(sheet)][1]
            header = _cell(cells, column).strip()
            if _label_count(cells) >= 2 and header and not _DATA_LIKE.search(header) and len(header) <= HEADER_CELL_CHARS:
                label += f"「{_clean_cell(header)}」"
        names.append(label)
    return tuple(names)


# ---------------------------------------------------------------- 送る文


@dataclass(frozen=True)
class Rendered:
    """送る文と、部品に渡す形。text が「実際に送る文」（人が確かめるものと同じ）。"""

    text: str
    sheets: tuple[dict[str, Any], ...] = ()
    line_count: int = 0
    omitted_rows: int = 0  # 送らなかった行の数
    sent_rows: int = 0  # 送った行の数
    masked_lines: int = 0  # 伏せた行の数（REQ-101：一覧は伏せないので、常に 0。監査ログの欄の名前を変えないために残す）
    warning_words: tuple[str, ...] = ()  # 送る文の中にあった、パスワード・ユーザー名・鍵・コミュニティなどらしい語（確認の画面の注意に出す。送る文は変えない。値は持たない）


def _clean_cell(text: str) -> str:
    text = "".join(" " if ch in "\r\n\t" else ch for ch in text)
    text = "".join(ch for ch in text if unicodedata.category(ch) not in ("Cc", "Cf", "Zl", "Zp"))
    return " ".join(text.split())[:MAX_CELL_CHARS]


def render_table(source: Source) -> Rendered:
    """表の一覧の送る文（REQ-101：何も捨てず、伏せ字もかけない。行が多いときの量の絞りだけ）。"""
    lines: list[str] = []
    shapes: list[dict[str, Any]] = []
    omitted_total = 0
    sent_total = 0
    for sheet in source.sheets:
        title = f"シート {sheet.number}" + (f"「{_clean_cell(sheet.name)}」" if sheet.name else "")
        rows = sheet.rows
        lines.append(f"{title}（列の数 {sheet.column_count}。空でない行 {len(rows)}）")
        if not rows:
            lines.append("（空のシート）")
            shapes.append({"number": sheet.number, "name": _clean_cell(sheet.name), "column_count": 0, "row_numbers": [], "rows_total": 0})
            continue
        big = len(rows) - 1 > MAX_SEND_ROWS
        shown = rows[: HEAD_ROWS + 1] if big else rows
        for row_number, cells in shown:
            shown_cells = [_clean_cell(cell) for cell in cells]
            lines.append(f"行 {row_number}: " + " | ".join(shown_cells))
        omitted = len(rows) - len(shown)
        if omitted:
            lines.append(f"（行が多いので省略：{omitted} 行）")
            kinds = _value_kinds(sheet)
            lines.extend(kinds)
        omitted_total += omitted
        sent_total += len(shown)
        shapes.append({"number": sheet.number, "name": _clean_cell(sheet.name), "column_count": sheet.column_count,
                       "row_numbers": [number for number, _cells in shown], "rows_total": len(rows)})
    return Rendered("\n".join(lines), tuple(shapes), 0, omitted_total, sent_total)


def _value_kinds(sheet: SheetData) -> list[str]:
    """行が多いとき、列ごとの値の種類（30種類まで。超える列は、種類が多いとだけ。送る量を絞るための決まり）。"""
    lines: list[str] = []
    for column in range(1, sheet.column_count + 1):
        seen: dict[str, None] = {}
        for _number, cells in sheet.rows[1:]:
            value = _clean_cell(cells[column - 1]) if column <= len(cells) else ""
            if value:
                seen.setdefault(value, None)
        if not seen:
            continue
        if len(seen) <= MAX_KIND_VALUES:
            lines.append(f"列 {column} の値の種類（{len(seen)} 種類）：" + "・".join(seen))
        else:
            lines.append(f"列 {column} の値の種類：{MAX_KIND_VALUES} 種類を超えます（{len(seen)} 種類）")
    return lines


_EXTRA_MASK = re.compile(
    r"(?<![A-Za-z0-9])(パスワード|password\d*|passwd|pwd|pw\d*|pass\d*|secret|シークレット|enable(?:[ _\-]*(?:password|secret|pw))?|イネーブル|コミュニティ(?:名|文字列)?|community|ユーザー名|ユーザ名|"
    r"user[ _\-]?name|username|ユーザー|トークン|token|api[ _\-]?key|秘密鍵|passphrase|パスフレーズ)(?![A-Za-z0-9])(\s*(?:は|が|:|：|=|＝|is)?\s*)([^\s,，、。]+)",
    re.IGNORECASE)


def _has_secret_value(line: str) -> bool:
    """行に、パスワードなどの言葉のすぐ後に値が続く形があるか（依頼の行と一覧の行を分けるためだけに使う。伏せ字はかけない）。"""
    return mask_text(line).text != line or _EXTRA_MASK.search(line) is not None


def render_text(source: Source) -> Rendered | Refusal:
    """文の一覧の送る文（REQ-101：何も捨てず、伏せ字もかけず、断らない。行の番号を付けるだけ）。"""
    lines = source.text.splitlines()
    body = "\n".join(f"行 {number}: {_clean_text_line(line)}" for number, line in enumerate(lines, start=1))
    if len(body) > MAX_TEXT_CHARS:
        return Refusal(TEXT_TOO_LONG)
    return Rendered(body, line_count=len(lines), sent_rows=len(lines))


def _clean_text_line(line: str) -> str:
    return "".join(ch for ch in line if unicodedata.category(ch) not in ("Cc", "Cf", "Zl", "Zp") or ch == "\t")


def image_text(image: ImageData) -> str:
    """画像の一覧のときの、一覧の区切りに入れる決まった1文（画像1枚を添えること・大きさだけ。ファイル名は入れない）。"""
    return f"（この一覧は、添えた画像1枚です。幅 {image.width} × 高さ {image.height} px。画像の中の機器の一覧を読んでください）"


def render(source: Source) -> Rendered | Refusal:
    """送る文を作る。長すぎる文は断る。**この文が、確認の画面に出る文であり、関所が送る文そのもの**（区切りの印の無害化も、ここで先にかけておく）。
    文の中に、パスワード・ユーザー名・鍵・コミュニティなどらしい語があれば ``warning_words`` に入れる（注意を出すだけで、文は変えない）。"""
    if source.form == FORM_IMAGE:  # REQ-102：決まった文だけ。画像のファイル名は入れない（画像には伏せ字が効かないので、文にも名前を入れない）
        assert source.image is not None
        return Rendered(neutralize(image_text(source.image)))
    if source.form == FORM_TABLE:
        made = render_table(source)
        if len(made.text) > MAX_TEXT_CHARS * 4:  # 表は行の上限で絞ってあるが、列が極端に多いときの備え
            return Refusal(TEXT_TOO_LONG)
    else:
        text_made = render_text(source)
        if isinstance(text_made, Refusal):
            return text_made
        made = text_made
    text = neutralize(made.text)  # 関所は、区切りの印の無害化をかけても変わらない文だけを送る（見せた文と送る文を同じにする）
    return replace(made, text=text, warning_words=sensitive_words_in(text))


def fingerprint(list_text: str, destination: Sequence[str], *, excluded: Iterable[ColumnKey] = (), image_sha256: str = "") -> str:
    """確認した中身（一覧の部分の文）と送り先（プロファイルの名前・モデル・接続先）の指紋。送るたびに、直前に作り直して比べる。
    REQ-102：外した列（シートと列の番号の組）と画像の SHA-256 も含める（どちらも無いときは、今までと同じ値）。"""
    body: dict[str, Any] = {"text": list_text, "destination": list(destination)}
    dropped = sorted({(int(sheet), int(column)) for sheet, column in excluded})
    if dropped:
        body["excluded"] = [list(item) for item in dropped]
    if image_sha256:
        body["image"] = image_sha256
    payload = json.dumps(body, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- 部品を呼ぶ

KIND_TABLE: Final = "table"
KIND_ROWS: Final = "rows"
KIND_ASK: Final = "ask"
KIND_CANNOT: Final = "cannot"
STATUS_TABLE: Final = "table"
STATUS_ROWS: Final = "rows"
STATUS_ASK: Final = "ask"
STATUS_CANNOT: Final = "cannot"
STATUS_FAILED: Final = "failed"


@dataclass(frozen=True)
class ListDecision:
    """部品の答え。status は STATUS_*。output は部品の出力（失敗のときは None）、text は失敗・できないときの人に見せる文。"""

    status: str
    output: Any = None
    text: str = ""
    calls: int = 0


def build_input(part: LoadedPart, *, request: str, source: Source, rendered: Rendered, folders: Sequence[str], answers: Sequence[tuple[str, str, bool]] = (),
                revisions: Sequence[str] = (), can_ask: bool = True):  # noqa: ANN201
    """部品の入力（依頼の文・一覧の中身・許可しているフォルダ・利用者の答え・直してほしいこと）。一覧の中身（``rendered.text``）は、確認の画面で人が見た文と同じ（伏せ字なし。REQ-101）。"""
    user_answers = [{"question": question, "answer": answer, "other": other} for question, answer, other in answers]
    return part.input_model(
        request=request, form=source.form, list_name=source.name, list_text=rendered.text, sheets=list(rendered.sheets), line_count=rendered.line_count,
        omitted_rows=rendered.omitted_rows, folders=list(folders)[:MAX_FOLDERS_SENT], user_answers=user_answers, revisions=list(revisions), can_ask=can_ask)


def decide_list(*, request: str, source: Source, rendered: Rendered, folders: Sequence[str], gateway: Gateway, profile_id: str, permission: PermissionSource,
                task: TaskRecord, places: PartPlaces | None = None, calls: list[int] | None = None, answers: Sequence[tuple[str, str, bool]] = (),
                revisions: Sequence[str] = (), can_ask: bool = True, known_secrets: Sequence[str] = ()) -> ListDecision:
    """部品を1回呼ぶ（関所の、一括登録だけが使う口を通す）。一覧の区切りは、確認で見せた文（``rendered.text``）と同じときだけ、伏せずに送る（違えば送らない）。
    ``known_secrets`` は資格情報ストアの値で、依頼の文などの伏せ字と LLM の答えの記録の伏せ字に使う（一覧の区切りには効かない）。
    使えない答え（送らなかった・上限・失敗・番号が表に無い）は ``STATUS_FAILED`` と、人に見せる理由。LLM の答えの中身は理由に入れない。"""
    try:
        part = load_part_by_name(places or PartPlaces(), PART_NAME)
        value = build_input(part, request=request, source=source, rendered=rendered, folders=folders, answers=answers, revisions=revisions, can_ask=can_ask)
    except (PartError, ValueError):
        return ListDecision(STATUS_FAILED, text="一覧の読み方の処理を読み込めませんでした")

    image = source.image if source.form == FORM_IMAGE else None
    confirmed = ConfirmedDeviceList(rendered.text, image_sha256=image.sha256 if image is not None else "")
    secrets = tuple(secret for secret in known_secrets if secret)

    def send(gateway_request: GatewayRequest) -> GatewayResult | Preview:
        with_secrets = replace(gateway_request, known_secrets=(*gateway_request.known_secrets, *secrets))
        if image is not None:  # REQ-102：確認で見せた画像1枚（伏せ字は効かない）を依頼に添える。関所が、確認した SHA-256 と照らす
            with_secrets = replace(with_secrets, images=(image.part(),))
        return gateway.ask_device_list_unmasked(with_secrets, confirmed=confirmed, profile_id=profile_id, permission=permission, task=task)

    try:
        result = run_part(part, value, send)
    except PartError:
        return ListDecision(STATUS_FAILED, text="一覧の読み方の処理を使えませんでした")
    if isinstance(result, PartHalted):
        used = int(result.answered.calls) if result.answered is not None else int(getattr(result.result, "calls", 0) or 0)
        if calls is not None:
            calls.append(used)
        return ListDecision(STATUS_FAILED, text=_halt_text(result), calls=used)
    assert isinstance(result, PartDone)
    used = int(getattr(result.answered, "calls", 1) or 1)
    if calls is not None:
        calls.append(used)
    output = result.output
    status = {KIND_TABLE: STATUS_TABLE, KIND_ROWS: STATUS_ROWS, KIND_ASK: STATUS_ASK}.get(output.kind, STATUS_CANNOT)
    return ListDecision(status, output, text=output.reason if status == STATUS_CANNOT else "", calls=used)


def _halt_text(halted: PartHalted) -> str:
    if halted.reason == "number_not_in_list":
        return "AI が返した読み方の番号（シート・列・行）が、表にありませんでした。何も登録していません"
    return f"一覧の読み方を決められませんでした：{reason_sentence(halted.reason)}"


# ---------------------------------------------------------------- 登録の案


@dataclass(frozen=True)
class Excluded:
    """登録しない行。row は表のファイルの行の番号（文のときは何番目の行か）、reason は人に見せる理由、pickable は人が機種を選べば入れられる行。"""

    row: int
    name: str
    reason: str
    pickable: bool = False
    blank_platform: bool = False  # REQ-103：機種が空の行（機種を聞かずに空で返した行。確かめの表で、まとめて機種を入れられる）。unsupported・読み替えられない値の行は含めない
    needs_folder: bool = False  # REQ-106：入れるフォルダが決まらない行（人がフォルダを選べば入れられる。行ごと・まとめて選べる）


@dataclass(frozen=True)
class Proposal:
    """登録の案（人が確かめる前）。rows は取り込みの計画づくりに渡す行（値はコードが元の表から写したもの）、pending は機種が決まらず人の選びを待つ行
    （機種を選ぶと rows に足す）、excluded は AI・コードが登録しないと決めた行、flags は「確かめてください」の印（行の番号 → 文。初めは登録に含めない）。
    template があるときは、今のひな形・台帳の読み込み結果そのもの（rows は空）。"""

    label: str
    rows: tuple[Row, ...] = ()
    pending: tuple[tuple[Row, str], ...] = ()  # （機種が空の行, 理由）
    excluded: tuple[Excluded, ...] = ()
    flags: Mapping[int, str] = field(default_factory=dict)
    template: importer.LoadedSource | None = None
    secret_columns: tuple[str, ...] = ()  # 台帳の、今の取り込みが読まないパスワードらしい列の見出し（確かめの表に出す）
    omitted_rows: int = 0
    sent_rows: int = 0
    image: ImageData | None = None  # 画像から読んだ行の案のとき、その画像（確かめの表のそばに出す。REQ-102）


def _match(mapping: Mapping[str, str], cell: str) -> str | None:
    value = cell.strip()
    if value in mapping:
        return mapping[value]
    folded = {key.strip().casefold(): to for key, to in mapping.items()}
    return folded.get(value.casefold())


def _empty_cells() -> dict[str, str]:
    return dict.fromkeys(COLUMNS, "")


PLATFORM_UNSUPPORTED: Final = "unsupported"
REASON_UNSUPPORTED: Final = "扱えない機種です（CommandPilot が扱えるのは Linux と Cisco IOS だけです）。機種を選べば登録できます"
REASON_PLATFORM_UNKNOWN: Final = "機種が決まりません。機種を選べば登録できます"
REASON_PLATFORM_BLANK: Final = "機種が書かれていません。機種を選べば登録できます"  # REQ-103：機種が空（AI は聞かずに空で返す）。まとめて選べる行
REASON_FOLDER_BLANK: Final = "入れるフォルダが決まっていません。フォルダを選べば登録できます"  # REQ-106：フォルダが空（AI は聞かずに空で返す）。行ごと・まとめて選べる
REASON_PLATFORM_AND_FOLDER: Final = "機種と入れるフォルダが決まっていません。両方を選べば登録できます"  # REQ-106
TEXT_FOLDER_PICKED: Final = "選んだフォルダに入れます"


TEXT_EMPTY_HEADER_ROLE: Final = "AI が、見出しの無い列を、名前・ホスト・ユーザー名・認証情報・フォルダなどの列に当てました。中身が分からない列は使いません"


def _column_headers(sheet: SheetData, header_row: int, column: int) -> list[str]:
    """列の見出しの候補（AI が選んだ行の欄と、2段の見出しなら上の段・下の段・横の組の見出し・つないだ形）。空の欄は空の文字で返す。
    パスワードらしい見出しが2段目にあっても見逃さないための集め方（``column_infos`` と同じ見方）。"""
    found: list[str] = []
    position = next((index for index, (number, _cells) in enumerate(sheet.rows) if number == header_row), None)
    positions = {position, _header_index(sheet)} - {None}
    for at in sorted(item for item in positions if item is not None):
        found.append(_clean_cell(_cell(sheet.rows[at][1], column)))
        for upper in (at, at - 1):
            tier = _two_tier(sheet, upper)
            if tier is not None:
                found.extend((_clean_cell(_cell(tier.upper, column)), _clean_cell(_cell(tier.lower, column)), _two_tier_header(tier, column)))
    return found


def proposal_from_reading(source: Source, reading: Any) -> Proposal | Refusal:
    """AI の表の読み方から、登録の案を作る。**値（名前・ホスト・ポートなど）は、元の表から写す**。番号が表に無ければ断る。"""
    if not 1 <= reading.sheet <= len(source.sheets):
        return Refusal("AI が選んだシートが表にありません。何も登録していません")
    sheet = source.sheets[reading.sheet - 1]
    raw = sheet.raw_rows()
    roles = {item.role: item.column for item in reading.columns}
    folder_plan = reading.folder_plan
    columns = {role: column for role, column in roles.items() if role in COLUMNS and role != COL_FOLDER}
    for number in (*columns.values(), *reading.fill_down_columns, *(item.column for item in reading.skip_values), *folder_plan.columns):
        if not 1 <= number <= sheet.column_count:
            return Refusal("AI が選んだ列が表にありません。何も登録していません")
    if reading.header_row not in {number for number, _cells in raw}:
        return Refusal("AI が選んだ見出しの行が表にありません。何も登録していません")
    # REQ-106：入れるフォルダが決まらない（mode が none）ときも断らない。どの行もフォルダが空のまま、確かめの表で人が選ぶ
    # REQ-101：パスワードの列を捨てなくなったので、AI が、パスワードらしい見出しの列に、名前・ホスト・ユーザー名・認証情報などの役割（や、フォルダの名前）を当てたら、
    # その列の値が機器一覧に入ってしまう。入れずに断る（値をコードが写すのは、決まった欄だけ。パスワードの欄は無い）
    for number in (*columns.values(), *folder_plan.columns):
        headers = _column_headers(sheet, reading.header_row, number)
        if not any(headers):  # 見出しが空の列（上の段にも下の段にも見出しが無い）に役割を当てるのは、中身が分からないので断る
            return Refusal(TEXT_EMPTY_HEADER_ROLE)
        if any(ledger_mod.is_secret_header(header) or _strong_secret_cell(header) is not None for header in headers if header):
            return Refusal(TEXT_SECRET_ROLE)
    try:
        table = build_table(raw, header_row=reading.header_row, columns=columns, fill_down=reading.fill_down_columns)
        values = {number: cells for number, cells in filled_rows(raw, reading.header_row, reading.fill_down_columns)}
    except TableError as exc:
        return Refusal(f"表を読めません：{exc}")
    kind_map = {item.value: item.to for item in reading.kind_values}
    platform_map = {item.value: item.to for item in reading.platform_values}
    skip_rows = {item.row: item.reason for item in reading.skip_rows}
    parent = folder_plan.fixed.strip().strip("/")
    rows: list[Row] = []
    pending: list[tuple[Row, str]] = []
    excluded: list[Excluded] = []
    for row in table.rows:
        cells = _empty_cells()
        cells.update(row.cells)
        name = cells[COL_NAME].strip()
        shown_name = name or "（名前なし）"
        reason = skip_rows.get(row.number)
        if reason is None:
            for item in reading.skip_values:
                cell = values[row.number][item.column - 1] if item.column <= len(values[row.number]) else ""
                if cell.strip().casefold() == item.value.strip().casefold():
                    reason = item.reason
                    break
        if reason is not None:
            excluded.append(Excluded(row.number, shown_name, reason.strip() or "AI が登録しない行としました"))
            continue
        # 接続方式
        if COL_KIND in columns:
            mapped = _match(kind_map, cells[COL_KIND])
            cells[COL_KIND] = mapped if mapped is not None else cells[COL_KIND]
        else:
            cells[COL_KIND] = reading.kind_default
        # フォルダ
        folder_text = _folder_of(folder_plan, parent, values[row.number], row.number) if folder_plan.mode != "none" else None
        cells[COL_FOLDER] = folder_text or ""  # REQ-106：決まらない（列が空・行の範囲の外・mode が none）行は空のまま。確かめの表で人が選ぶ
        # 機種
        platform: str | None
        blank: bool  # REQ-103：機種が空（列が無くて既定も空・列の欄が空）。書かれた値が読み替えられないとき（「謎」）は空ではない
        if COL_PLATFORM in columns:
            platform = _match(platform_map, cells[COL_PLATFORM])
            blank = not cells[COL_PLATFORM].strip()
        else:
            platform = reading.platform_default or None
            blank = not reading.platform_default
        if platform in ("linux", "cisco-ios"):
            cells[COL_PLATFORM] = platform
            rows.append(Row(row.number, cells))
            continue
        cells[COL_PLATFORM] = ""
        if platform == PLATFORM_UNSUPPORTED:
            why = REASON_UNSUPPORTED
        else:
            why = REASON_PLATFORM_BLANK if blank else REASON_PLATFORM_UNKNOWN
        pending.append((Row(row.number, cells), why))
    return Proposal(source.name, tuple(rows), tuple(pending), tuple(excluded), {}, None)


def _folder_of(plan: Any, parent: str, values: Sequence[str], number: int) -> str | None:
    if plan.mode == "fixed":
        return parent
    if plan.mode == "columns":
        parts = []
        for column in plan.columns:
            cell = values[column - 1].strip() if column <= len(values) else ""
            if not cell:
                return None
            parts.append(cell)
        return "/".join(piece for piece in (parent, *parts) if piece)
    if plan.mode == "rows":
        for item in plan.ranges:
            if item.first_row <= number <= item.last_row:
                return "/".join(piece for piece in (parent, item.folder.strip().strip("/")) if piece)
        return None
    return None


# ---- 文のとき

_BEFORE: Final = r"(?<![0-9A-Za-z_.\-])"
_AFTER: Final = r"(?![0-9A-Za-z_]|[.\-][0-9A-Za-z])"
_CJK: Final = "ァ-ヶー一-龠々"


def word_pattern(word: str) -> re.Pattern[str]:
    """名前・ホストが、文の中にひとまとまりの語としてある（別の語の一部ではない）かを見る形。英数字の前後に英数字・「_」・「.」・「-」が続くものは認めない
    （文の終わりの句点は認める）。漢字・カタカナの名前は、前後に漢字・カタカナが続くものを認めない。大文字と小文字も、元の文と同じであること。"""
    first, last = word[0], word[-1]
    before = _BEFORE if first.isascii() and (first.isalnum() or first in "_") else (f"(?<![{_CJK}])" if not first.isascii() else "")
    after = _AFTER if last.isascii() and (last.isalnum() or last in "_") else (f"(?![{_CJK}])" if not last.isascii() else "")
    return re.compile(before + re.escape(word) + after)


def lines_with(pattern: re.Pattern[str], lines: Sequence[str]) -> list[int]:
    return [index for index, line in enumerate(lines) if pattern.search(line)]


def _near(name_lines: list[int], host_lines: list[int], lines: Sequence[str], name_pattern: re.Pattern[str], host_pattern: re.Pattern[str],
          all_names: Sequence[re.Pattern[str]], all_hosts: Sequence[re.Pattern[str]], name: str, host: str) -> bool:
    """名前とホストが、元の文で近くにあるか。同じ行にあるときは、その行の中で順番に組にして、この組が合うか（別の組と取り違えていないか）を見る。
    同じ行に無いときは、``NEAR_LINES`` 行以内で、間に空いた行が無いこと。"""
    shared = [index for index in name_lines if index in host_lines]
    for index in shared:
        if _same_line_pair(lines[index], name, host, all_names, all_hosts):
            return True
    if shared and any(_other_candidates(lines[index], name, host, all_names, all_hosts) for index in shared):
        return False  # 同じ行に、ほかの機器の名前・ホストもあり、この組は順番が合わない（取り違え）
    for n in name_lines:
        for h in host_lines:
            if n == h:
                continue
            low, high = min(n, h), max(n, h)
            if high - low <= NEAR_LINES and all(lines[k].strip() for k in range(low, high + 1)):
                return True
    return bool(shared)


def _positions(line: str, patterns: Sequence[re.Pattern[str]]) -> list[tuple[int, int]]:
    """行の中の候補の位置。同じ語が1行に何度も出るとき（``192.0.2.62`` と ``ssh://ops@192.0.2.62`` など）は、最初の1つだけを数える（別の機器ではないため）。"""
    found: list[tuple[int, int]] = []
    for pattern in patterns:
        for match in pattern.finditer(line):
            found.append((match.start(), match.end()))
    first: dict[str, tuple[int, int]] = {}
    for start, end in sorted(set(found)):
        first.setdefault(line[start:end], (start, end))
    return sorted(first.values())


def _other_candidates(line: str, name: str, host: str, all_names: Sequence[re.Pattern[str]], all_hosts: Sequence[re.Pattern[str]]) -> bool:
    return len(_positions(line, all_names)) > 1 or len(_positions(line, all_hosts)) > 1


def _same_line_pair(line: str, name: str, host: str, all_names: Sequence[re.Pattern[str]], all_hosts: Sequence[re.Pattern[str]]) -> bool:
    names = _positions(line, all_names)
    hosts = _positions(line, all_hosts)
    if len(names) <= 1 and len(hosts) <= 1:
        return True
    name_at = word_pattern(name).search(line)
    host_at = word_pattern(host).search(line)
    if name_at is None or host_at is None or len(names) != len(hosts):
        return False
    name_pos, host_pos = (name_at.start(), name_at.end()), (host_at.start(), host_at.end())
    if name_pos not in names or host_pos not in hosts:
        return False
    return names.index(name_pos) == hosts.index(host_pos)


_FOLD_TABLE: Final = {code: chr(code - 0xFEE0).lower() if chr(code - 0xFEE0).isascii() else chr(code - 0xFEE0) for code in range(0xFF01, 0xFF5F)} | {
    code: chr(code + 32) for code in range(ord("A"), ord("Z") + 1)}  # 全角は半角にしてから（大文字なら）小文字に。1回の置き換えで済ませる


def _fold(text: str) -> str:
    """大文字・小文字と全角・半角の違いをそろえる（REQ-105）。1文字ずつ置き換え、**長さは変えない**。全角の英数字・記号（U+FF01〜U+FF5E）は半角に、ASCII の大文字は小文字にする。
    それ以外の文字は変えない（そろえる範囲は Claude の判断）。"""
    return text.translate(_FOLD_TABLE)


FORM_FOUND: Final = "found"
FORM_MISSING: Final = "missing"
FORM_AMBIGUOUS: Final = "ambiguous"


def _form_in_text(word: str, text: str) -> tuple[str, str]:
    """AI が返した名前・ホスト（``word``）が、元の文（``text``）に、どんな形で書かれているか。返すのは（FORM_*, 元の文の形）。
    1. まったく同じ形の語があれば、その形（同じ形を優先）。
    2. 無ければ、両方に ``_fold`` をかけたうえで、ひとまとまりの語として探し、見つけた位置の**元の文の形**を集める。形が1つならその形、2つ以上なら FORM_AMBIGUOUS、無ければ FORM_MISSING。
    前後の語の切れ目も、そろえた後の文で見る。足りない・多い文字や別の語は当たらない。"""
    if not word:
        return FORM_MISSING, ""
    if word_pattern(word).search(text):
        return FORM_FOUND, word
    forms: dict[str, None] = {}
    for match in word_pattern(_fold(word)).finditer(_fold(text)):
        forms.setdefault(text[match.start() : match.end()], None)
    if not forms:
        return FORM_MISSING, ""
    if len(forms) > 1:
        return FORM_AMBIGUOUS, ""
    return FORM_FOUND, next(iter(forms))


REASON_NAME_NOT_IN_TEXT: Final = "名前が元の文にそのままの形で書かれていないため、登録しません"
REASON_HOST_NOT_IN_TEXT: Final = "ホストが元の文にそのままの形で書かれていないため、登録しません"
REASON_NAME_AMBIGUOUS: Final = "名前が元の文に、大文字・小文字・全角・半角だけが違う形で複数あり、どれを使うか決められないため、登録しません"
REASON_HOST_AMBIGUOUS: Final = "ホストが元の文に、大文字・小文字・全角・半角だけが違う形で複数あり、どれを使うか決められないため、登録しません"
REASON_HOST_FULLWIDTH: Final = "ホストに全角の文字が入っているため、登録しません。半角に直して貼り直してください"


def _has_fullwidth(text: str) -> bool:
    return any(0xFF01 <= ord(ch) <= 0xFF5E for ch in text)


def proposal_from_text_rows(source: Source, text_rows: Sequence[Any]) -> Proposal:
    """AI が文から作った行から、登録の案を作る。名前とホストが**元の文にひとまとまりの語として**ある行だけを登録に使う（無い行は理由つきで登録しない）。
    **大文字・小文字・全角・半角だけが違う形**は外さず、**元の文に書かれている形**を登録に使う（AI の書いた形は使わない。REQ-105）。違う形が元の文に複数あって決められない行・
    ホストに全角の文字が入っている行は、理由つきで登録しない（全角のホストでは接続できないため）。
    名前とホストが元の文の近くに無い組は「確かめてください」の印を付け、初めは登録に含めない。"""
    lines = source.text.splitlines()
    names = [_form_in_text(item.name.strip(), source.text) for item in text_rows]
    hosts = [_form_in_text(item.host.strip(), source.text) for item in text_rows]
    all_names = [word_pattern(form) for state, form in names if state == FORM_FOUND]
    all_hosts = [word_pattern(form) for state, form in hosts if state == FORM_FOUND]
    rows: list[Row] = []
    pending: list[tuple[Row, str]] = []
    excluded: list[Excluded] = []
    flags: dict[int, str] = {}
    for number, item in enumerate(text_rows, start=1):
        (name_state, name), (host_state, host) = names[number - 1], hosts[number - 1]
        shown = (name if name_state == FORM_FOUND else item.name.strip()) or "（名前なし）"
        if name_state == FORM_MISSING:
            excluded.append(Excluded(number, shown, REASON_NAME_NOT_IN_TEXT))
            continue
        if name_state == FORM_AMBIGUOUS:
            excluded.append(Excluded(number, shown, REASON_NAME_AMBIGUOUS))
            continue
        if host_state == FORM_MISSING:
            excluded.append(Excluded(number, shown, REASON_HOST_NOT_IN_TEXT))
            continue
        if host_state == FORM_AMBIGUOUS:
            excluded.append(Excluded(number, shown, REASON_HOST_AMBIGUOUS))
            continue
        if _has_fullwidth(host):
            excluded.append(Excluded(number, shown, REASON_HOST_FULLWIDTH))
            continue
        cells = _empty_cells()
        cells.update({COL_NAME: name, COL_HOST: host, COL_KIND: item.kind, COL_FOLDER: item.folder.strip()})
        name_pattern, host_pattern = word_pattern(name), word_pattern(host)
        if not _near(lines_with(name_pattern, lines), lines_with(host_pattern, lines), lines, name_pattern, host_pattern, all_names, all_hosts, name, host):
            flags[number] = "名前とホストが、元の文の近くにありません。確認してください"
        if item.platform in ("linux", "cisco-ios"):
            cells[COL_PLATFORM] = item.platform
            rows.append(Row(number, cells))
        else:
            pending.append((Row(number, cells), REASON_PLATFORM_BLANK if not item.platform.strip() else REASON_UNSUPPORTED))
    return Proposal(source.name, tuple(rows), tuple(pending), tuple(excluded), flags)


def proposal_from_image_rows(source: Source, image_rows: Sequence[Any]) -> Proposal:
    """AI が画像から作った行から、登録の案を作る（REQ-102）。**元の文が無いので、名前・ホストが元の文にそのままあるかの確かめはできない。**
    名前かホストが空の行は、理由つきで登録しない行にする。残りの行は、画像から読んだ行の印（``image``）を付けて、初めから選んだ状態で出す
    （人が、表のそばの画像と見比べて外す）。ホストの形（IP・ドメイン）は、今の取り込みの確かめがそのまま当たる。"""
    rows: list[Row] = []
    pending: list[tuple[Row, str]] = []
    excluded: list[Excluded] = []
    for number, item in enumerate(image_rows, start=1):
        name, host = item.name.strip(), item.host.strip()
        shown = name or "（名前なし）"
        if not name:
            excluded.append(Excluded(number, shown, REASON_IMAGE_NO_NAME))
            continue
        if not host:
            excluded.append(Excluded(number, shown, REASON_IMAGE_NO_HOST))
            continue
        cells = _empty_cells()
        cells.update({COL_NAME: name, COL_HOST: host, COL_KIND: item.kind, COL_FOLDER: item.folder.strip()})
        if item.platform in ("linux", "cisco-ios"):
            cells[COL_PLATFORM] = item.platform
            rows.append(Row(number, cells))
        else:
            pending.append((Row(number, cells), REASON_PLATFORM_BLANK if not item.platform.strip() else REASON_UNSUPPORTED))
    return Proposal(source.name, tuple(rows), tuple(pending), tuple(excluded), {}, image=source.image)


def proposal_from_template(source: Source) -> Proposal:
    """見出しが今のひな形か UnisonPilot の台帳のとき、LLM を呼ばずに今の取り込みの確認へ進む案。"""
    assert source.template is not None
    ledger = source.template.ledger
    return Proposal(source.name, template=source.template, secret_columns=tuple(ledger.secret_columns) if ledger is not None else ())  # 台帳の、今の取り込みが読まないパスワードらしい列だけ


# ---------------------------------------------------------------- 確かめの表


@dataclass(frozen=True)
class CardRow:
    """確かめの表の、登録する機器1台。index は答えで使う行の番号（表のときはファイルの行の番号）。"""

    index: int
    device: Device
    flag: str = ""


@dataclass(frozen=True)
class Evaluation:
    """今の取り込みの計画（``plan``）と、確かめの表に出す中身。loaded は、この計画を作った読み込み結果（人が選んだ行だけ）。problem があれば計画は作れなかった。"""

    plan: importer.ImportPlan
    rows: tuple[CardRow, ...] = ()
    excluded: tuple[Excluded, ...] = ()
    loaded: importer.LoadedSource | None = None
    picks: Mapping[int, str] = field(default_factory=dict)
    problem: str = ""
    picked: tuple[Excluded, ...] = ()  # 人が機種・フォルダを選んだので表に入った行（「登録しない行」の欄に、選んだ値を見せ、選び直し・取り消しができるように残す）
    folder_picks: Mapping[int, str] = field(default_factory=dict)  # REQ-106：人が選んだフォルダ（行の番号 → 「東京/本社」の形）

    @property
    def blank_rows(self) -> tuple[int, ...]:
        """機種が空で、行ごとにまだ選んでいない行の番号（REQ-103：まとめて機種を入れる対象。行ごとに選んだ行・扱えない機種の行は入らない）。"""
        return tuple(item.row for item in self.excluded if item.blank_platform and item.pickable and item.row not in self.picks)

    @property
    def blank_folder_rows(self) -> tuple[int, ...]:
        """入れるフォルダが決まらず、行ごとにまだ選んでいない行の番号（REQ-106：まとめてフォルダを入れる対象）。"""
        return tuple(item.row for item in self.excluded if item.needs_folder and item.row not in self.folder_picks)

    @property
    def can_pick(self) -> bool:
        """人が機種・フォルダを選べば入れられる行があるか。"""
        return any(item.pickable or item.needs_folder for item in self.excluded)


def _candidate_rows(proposal: Proposal, picks: Mapping[int, str]) -> list[Row]:
    rows = list(proposal.rows)
    for row, _reason in proposal.pending:
        chosen = picks.get(row.number)
        if chosen in model.PLATFORMS:
            cells = dict(row.cells)
            cells[COL_PLATFORM] = chosen
            rows.append(Row(row.number, cells))
    return sorted(rows, key=lambda item: item.number)


def _filter_loaded(loaded: importer.LoadedSource, include: set[int] | None, removed: set[int]) -> importer.LoadedSource:
    keep = (lambda number: (include is None or number in include) and number not in removed)
    if loaded.table is not None:
        return replace(loaded, table=Table(loaded.table.columns, tuple(row for row in loaded.table.rows if keep(row.number))))
    assert loaded.ledger is not None
    ledger = loaded.ledger
    return replace(loaded, ledger=ledger_mod.LedgerTable(tuple(row for row in ledger.rows if keep(row.number)), ledger.unused_columns, ledger.secret_columns))


def evaluate(proposal: Proposal, current: DeviceList, defaults: NewDeviceDefaults | None, known_credentials: Iterable[str] | None, *,
             picks: Mapping[int, str] | None = None, include: set[int] | None = None, folder_label: str = "フォルダ",
             folder_picks: Mapping[int, str] | None = None) -> Evaluation:
    """登録の案に、今の取り込みの計画づくり（確かめ・既定・重なり・既にある機器の扱い）を当てる。何も書かない。
    1行の中の値の誤りは、その行を「登録しない行」にして、残りの行で計画を作り直す。``include`` は、人が選んだ行（None は全部）。
    REQ-106：入れるフォルダが空の行は、``folder_picks``（人が選んだフォルダ）があればそのフォルダに入れ、無ければ「フォルダを選べば登録できる行」にする。"""
    picks = dict(picks or {})
    pick_map = {number: platform for number, platform in picks.items() if platform in model.PLATFORMS}
    chosen_folders = {number: folder.strip().strip("/") for number, folder in (folder_picks or {}).items() if folder.strip().strip("/")}
    folder_wait: list[Excluded] = []
    folder_used: dict[int, str] = {}
    if proposal.template is not None:
        base = proposal.template
    else:
        candidates: list[Row] = []
        pending_numbers = {row.number for row, _reason in proposal.pending}
        for row in _candidate_rows(proposal, picks):
            if row.cells.get(COL_FOLDER, "").strip():
                candidates.append(row)
            elif row.number in chosen_folders:
                cells = dict(row.cells)
                cells[COL_FOLDER] = chosen_folders[row.number]
                folder_used[row.number] = chosen_folders[row.number]
                candidates.append(Row(row.number, cells))
            else:  # フォルダが空で、まだ選んでいない：計画に入れず、選べる行として見せる（機種を選んだ行は、機種の選びも残す）
                folder_wait.append(Excluded(row.number, row.cells.get(COL_NAME, "") or "（名前なし）", REASON_FOLDER_BLANK,
                                            pickable=row.number in pending_numbers, needs_folder=True))
        base = importer.LoadedSource(table=Table(COLUMNS, tuple(candidates)), check_credentials=True)
    removed: set[int] = set()
    errors_excluded: list[Excluded] = []
    names = {row.number: row.cells.get(COL_NAME, "") for row in (base.table.rows if base.table is not None else ())}
    plan: importer.ImportPlan | None = None
    loaded = base
    for _attempt in range(4):
        loaded = _filter_loaded(base, include, removed)
        plan = importer.plan_loaded(loaded, current, None, defaults, platforms=pick_map, known_credentials=known_credentials, folder_label=folder_label)
        row_errors = [issue for issue in plan.errors if issue.row is not None]
        global_errors = [issue for issue in plan.errors if issue.row is None]
        if global_errors:
            return Evaluation(plan, problem="；".join(issue.message for issue in global_errors))
        if not row_errors:
            break
        for issue in row_errors:
            assert issue.row is not None
            if issue.row in removed:
                continue
            removed.add(issue.row)
            label = f"{issue.column}：" if issue.column else ""
            errors_excluded.append(Excluded(issue.row, names.get(issue.row) or _ledger_name(base, issue.row), f"{label}{issue.message}"))
    assert plan is not None
    if plan.errors:
        return Evaluation(plan, problem="；".join(issue.message for issue in plan.errors))
    by_name = {model.name_key(row.cells.get(COL_NAME, "")): row.number for row in (loaded.table.rows if loaded.table is not None else ())}
    if loaded.ledger is not None:
        by_name = {model.name_key(row.name): row.number for row in loaded.ledger.rows}
    card = tuple(CardRow(by_name.get(model.name_key(device.name), index), device, proposal.flags.get(by_name.get(model.name_key(device.name), -1), ""))
                 for index, device in enumerate(plan.add, start=1))
    excluded: list[Excluded] = [*proposal.excluded, *errors_excluded, *folder_wait]
    for row, reason in proposal.pending:
        if row.number not in pick_map:
            folder_blank = not row.cells.get(COL_FOLDER, "").strip() and row.number not in chosen_folders
            excluded.append(Excluded(row.number, row.cells.get(COL_NAME, "") or "（名前なし）", REASON_PLATFORM_AND_FOLDER if folder_blank and reason == REASON_PLATFORM_BLANK else reason,
                                     pickable=True, blank_platform=reason == REASON_PLATFORM_BLANK, needs_folder=folder_blank))
    for item in plan.not_imported:
        picked_row = next((u for u in plan.unknown_platform if u.row == item.row), None)
        blank = picked_row is not None and picked_row.chosen is None and not picked_row.platform.strip()  # 台帳で platform の欄が空の行
        excluded.append(Excluded(item.row, item.name or "（名前なし）", item.reason, pickable=picked_row is not None, blank_platform=blank))
    excluded.sort(key=lambda item: item.row)
    in_table = {item.row for item in excluded}
    picked_rows = sorted({number for number in (*pick_map, *folder_used) if number not in in_table})
    picked = tuple(Excluded(number, names.get(number) or _ledger_name(base, number),
                            "・".join(text for text, on in (("選んだ機種で登録します", number in pick_map), (TEXT_FOLDER_PICKED, number in folder_used)) if on),
                            pickable=number in pick_map, needs_folder=number in folder_used)
                   for number in picked_rows)
    return Evaluation(plan, card, tuple(excluded), loaded, pick_map, picked=picked, folder_picks=folder_used | {n: f for n, f in chosen_folders.items() if n in in_table})


def _ledger_name(loaded: importer.LoadedSource, row: int) -> str:
    if loaded.ledger is not None:
        for item in loaded.ledger.rows:
            if item.number == row:
                return item.name
    return "（名前なし）"


# ---------------------------------------------------------------- 戻す


@dataclass(frozen=True)
class Registration:
    """直前の AI からの登録（メモリの中だけ。アプリを終えると消える）。devices は足した機器（全部の欄）、folders は作ったフォルダ（親が先）、
    folder_snapshots は、作った直後のフォルダ（中の機器・フォルダを除いた形。設定が作ったときのままかを確かめるため）。"""

    devices: tuple[Device, ...]
    folders: tuple[tuple[str, ...], ...] = ()
    folder_snapshots: Mapping[tuple[str, ...], Folder] = field(default_factory=dict)
    task_id: str = ""


def folder_snapshot(folder: Folder) -> Folder:
    return replace(folder, children=[], commands=tuple(folder.commands))


@dataclass(frozen=True)
class UndoPlan:
    """戻す物（消す機器・消すフォルダ）と、残す物（理由つきの文）。"""

    devices: tuple[str, ...] = ()
    folders: tuple[tuple[str, ...], ...] = ()  # 深いフォルダから
    keep: tuple[str, ...] = ()

    @property
    def empty(self) -> bool:
        return not self.devices and not self.folders


def plan_undo(registration: Registration, current: DeviceList) -> UndoPlan:
    """直前の登録で足した機器・作ったフォルダのうち、今も登録したときのままの物だけを戻す物にする。登録の後に直した機器・別の機器を入れたフォルダ・設定を付けたフォルダは残す
    （何を残したかを理由と一緒に返す）。ほかの変更は巻き戻さない。"""
    keep: list[str] = []
    remaining = copy.deepcopy(current)
    candidates: dict[str, str] = {}  # 名前の鍵 → 機器名（登録したときのままの機器。登録の順）
    for device in registration.devices:
        found = remaining.find_device(device.name)
        if found is None:
            keep.append(f"機器「{device.name}」は、もう機器一覧にありません（戻す物がありません）")
            continue
        if found != device:
            keep.append(f"機器「{device.name}」は、登録した後に直されているため、残します")
            continue
        candidates[model.name_key(found.name)] = found.name
    # 踏み台に使われている機器は、使う機器が全部いっしょに消えるときだけ消す。残す機器が出たら、その踏み台も残す（決まるまで繰り返す）。
    # 前は「今回の登録に入っているか」で見ていたので、登録の後に直して残す機器の踏み台まで消そうとして、戻しが全部断られていた（公開前のレビューで見つけた）
    changed = True
    while changed:
        changed = False
        for key, name in list(candidates.items()):
            users = editing.jump_users(remaining, name)
            if users and not all(model.name_key(user) in candidates for user in users):
                keep.append(f"機器「{name}」は、ほかの機器の踏み台に使われているため、残します")
                del candidates[key]
                changed = True
    # 消す順：踏み台を使う側から先に（今の機器の削除は、ほかの機器の踏み台を消そうとすると断るため）
    remove_devices: list[str] = []
    pending = dict(candidates)
    while pending:
        for key, name in list(pending.items()):
            if not any(model.name_key(user) in pending for user in editing.jump_users(remaining, name)):
                remove_devices.append(name)
                del pending[key]
                break
        else:  # 踏み台の輪（起きないはず）：残りをそのまま並べる
            remove_devices.extend(pending.values())
            break
    removed_keys = {model.name_key(name) for name in remove_devices}
    remaining.devices[:] = [d for d in remaining.devices if model.name_key(d.name) not in removed_keys]
    remove_folders: list[tuple[str, ...]] = []
    for path in sorted(registration.folders, key=len, reverse=True):
        folder = remaining.folder(path)
        text = model.folder_text(path)
        if folder is None:
            continue
        snapshot = registration.folder_snapshots.get(path)
        if folder.children or any(model.name_key(d.name) for d in remaining.devices if tuple(d.folder[: len(path)]) == path):
            keep.append(f"フォルダ「{text}」は、中にほかの機器かフォルダがあるため、残します")
            continue
        if snapshot is not None and folder_snapshot(folder) != snapshot:
            keep.append(f"フォルダ「{text}」は、設定が付けられているため、残します")
            continue
        remove_folders.append(path)
        parent = remaining.folder(path[:-1]) if len(path) > 1 else None
        siblings = parent.children if parent is not None else remaining.roots
        siblings[:] = [item for item in siblings if item.name != path[-1]]
    return UndoPlan(tuple(remove_devices), tuple(remove_folders), tuple(keep))


def undo_operate(plan: UndoPlan) -> Callable[[DeviceList], EditResult]:
    """戻す物を、今の機器の削除・フォルダの削除の処理をまとめた1回の直しにする（共通の流れ：監査ログが先 → devices.json）。"""

    def operate(devices: DeviceList) -> EditResult:
        current = devices
        removed: list[str] = []
        edited: list[tuple[str, str | None]] = []
        prompts: list[Any] = []
        folders_removed: list[tuple[str, ...]] = []
        for name in plan.devices:
            result = editing.remove_device(current, name)
            current = result.devices
            removed.extend(result.change.removed)
            edited.extend(result.change.edited)
            prompts.extend(result.change.prompts)
        for path in plan.folders:
            result = editing.remove_folder(current, path)
            current = result.devices
            folders_removed.extend(result.change.folders_removed)
        return EditResult(current, EditChange(removed=tuple(removed), edited=tuple(edited), prompts=tuple(prompts), folders_removed=tuple(folders_removed)))

    return operate


__all__ = [
    "FORM_IMAGE",
    "FORM_TABLE",
    "FORM_TEXT",
    "HEAD_ROWS",
    "MAX_ASKS",
    "MAX_SEND_ROWS",
    "MAX_TEXT_CHARS",
    "NEAR_LINES",
    "PART_NAME",
    "REASON_HOST_AMBIGUOUS",
    "REASON_HOST_FULLWIDTH",
    "REASON_HOST_NOT_IN_TEXT",
    "REASON_NAME_AMBIGUOUS",
    "REASON_NAME_NOT_IN_TEXT",
    "CardRow",
    "ColumnInfo",
    "Evaluation",
    "Excluded",
    "ImageData",
    "ListDecision",
    "Proposal",
    "Refusal",
    "Registration",
    "Rendered",
    "SheetColumns",
    "SheetData",
    "Source",
    "UndoPlan",
    "all_column_keys",
    "build_input",
    "clean_name",
    "column_infos",
    "decide_list",
    "evaluate",
    "excluded_column_names",
    "fingerprint",
    "image_text",
    "load_attachment",
    "load_image",
    "load_pasted",
    "load_table_bytes",
    "load_text",
    "only_register_request",
    "plan_undo",
    "proposal_from_image_rows",
    "proposal_from_reading",
    "proposal_from_template",
    "proposal_from_text_rows",
    "render",
    "request_lines_of",
    "select_columns",
    "sensitive_words_in",
    "undo_operate",
    "word_pattern",
]
