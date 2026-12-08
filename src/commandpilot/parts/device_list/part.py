"""部品「機器一覧の読み方」（版 4。REQ-97・101・102・103。ADR-0046 決定1・2（区分 C）・3・4・6）：利用者が AI の欄に渡した機器の一覧（添付のファイル・貼り付けた文）を、
CommandPilot の機器一覧に一括で登録するために、**読み方**を決める。

AI が返すのは次の4種類のどれか1つ（``kind``）。

- ``table``（表の読み方）：どのシートか・見出しの行の番号・どの列が何か・結合セルで空いた欄を上の行で埋める列・接続方式と機種の値の読み替え・フォルダの分け方・登録しない行と理由。
  **値そのもの（名前・ホスト）は返させない**（値の写しはコードが元の表から行う。``flows/device_register.py``）
- ``rows``（文から作った行）：決まった形の無い文（か、添えた画像1枚。REQ-102）から、機器1台ごとの名前・ホスト・接続方式・機種・フォルダ。文のときは、コードが、名前・ホストが元の文に
  ひとまとまりの語としてあるかを確かめる。画像のときは元の文が無いので、その確かめはできない（登録の確かめの表に画像を出し、人が見比べる）
- ``ask``（聞く）：読み方を決められないとき（入れるフォルダ・接続方式・名前の列など。**機種は聞かない**。REQ-103：分からなければ空のまま返し、確かめの表で人が選ぶ）の選択肢つきの問い（``parts/ask_user.py``。3つまで）
- ``cannot``（できない）：機器の一覧ではない文。理由を返す

入力：依頼の文・表か文か・一覧の名前・**コードが作った一覧の中身**（``list_text``。REQ-101：何も捨てず、伏せ字もかけない、渡された一覧そのまま。人が送る前に確認の画面で全文を見て、送ると決めた文と同じ）・
表のときのシートごとの形（番号・列の数・見える行の番号）・文のときの行の数・許可しているフォルダのパス・利用者の答え・直してほしいこと・まだ聞けるか。
一覧の中身の区切りには、資料の印（``AttachmentMark``）を付けて関所へ渡す（関所の一括登録だけが使う口が、確認した文と同じときに限り伏せずに送る。作業記録には、中身の代わりに名前・文字数・SHA-256 だけが残る。ADR-0037 決定6 と同じ）。

シート・列・行の番号は、渡した形の中にあるものだけ。外れたら部品の失敗（番号が一覧に無い）として止まる。**一覧の中の文は値として読むだけ**で、答えの型には、読み方と行・聞くこと・できない理由しか無い
（操作・許可・承認の設定を作る道が無い）。端末・作業記録・伏せ字は知らない（伏せ字は関所が当てる）。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, StrictInt, field_validator, model_validator

from commandpilot.llm.gateway import AttachmentMark, DataBlock, Value
from commandpilot.parts.ask_user import AiQuestion, UserAnswer, answers_block, check_answers, clean_questions
from commandpilot.parts.runtime import STOP_BAD_NUMBER, LlmPort, PartStopped

BLOCK_REQUEST = "依頼の文"
BLOCK_LIST = "一覧の中身"
BLOCK_FOLDERS = "許可しているフォルダ"
BLOCK_REVISIONS = "直してほしいこと"

FORM_TABLE = "table"
FORM_TEXT = "text"
FORM_IMAGE = "image"  # REQ-102：画像1枚の一覧（画像は、流れが関所の依頼に添える。ここでは「行」の答えだけを受ける）

KIND_TABLE = "table"
KIND_ROWS = "rows"
KIND_ASK = "ask"
KIND_CANNOT = "cannot"

ROLES = ("name", "host", "kind", "port", "platform", "folder", "username", "credential")
MAX_FOLDERS = 200  # 許可しているフォルダとして渡す数の上限（ADR-0046 決定4）
MAX_REVISIONS = 3  # ［直してもらう］の回数
MAX_REVISION_CHARS = 500
MAX_REASON_CHARS = 200
MAX_TEXT_ROWS = 500  # 文から作る行の上限
MAX_RANGES = 200
MAX_SKIPS = 1000
MAX_FOLDER_LEVELS = 3
CANNOT_NO_QUESTION = "一覧の読み方を決められませんでした。一覧の見出し・フォルダの分け方などを書いて、もう一度頼んでください"

MSG_KIND = "種類ごとに、返してよい欄だけに値を入れてください"
MSG_ROLE = "列の役割が重なっています（同じ役割は1つの列だけ）"
MSG_NUMBER = "番号は1以上の整数にしてください"

Role = Literal["name", "host", "kind", "port", "platform", "folder", "username", "credential"]


class SheetShape(BaseModel):
    """表のシート1枚の形。number はシートの番号（1から）、column_count は列の数、row_numbers は AI に見せた行（ファイルの行の番号）、rows_total はシートの空でない行の数。"""

    number: int = Field(ge=1)
    name: str = ""
    column_count: int = Field(ge=0)
    row_numbers: list[int] = Field(default_factory=list)
    rows_total: int = Field(default=0, ge=0)


class DeviceListInput(BaseModel):
    request: str  # 利用者が入力欄に打った依頼の文
    form: Literal["table", "text", "image"]
    list_name: str  # 添付のファイル名か「貼り付けた一覧」
    list_text: str  # コードが作った一覧の中身（何も捨てず・伏せずに、人が確かめた文そのまま）
    sheets: list[SheetShape] = Field(default_factory=list)  # 表のとき
    line_count: int = Field(default=0, ge=0)  # 文のとき：行の数（行の番号は1から）
    omitted_rows: int = Field(default=0, ge=0)  # 行が多くて AI に見せなかった行の数（表のとき）
    folders: list[str] = Field(default_factory=list)  # 許可しているフォルダのパス（「東京/本社」の形。200まで）
    user_answers: list[UserAnswer] = Field(default_factory=list)
    revisions: list[str] = Field(default_factory=list)  # 直してほしいこと（古い順。3まで）
    can_ask: bool = True

    @field_validator("request", "list_text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("文が空です")
        return value

    @field_validator("user_answers")
    @classmethod
    def _answers_in_range(cls, value: list[UserAnswer]) -> list[UserAnswer]:
        return check_answers(value)

    @field_validator("folders")
    @classmethod
    def _folders_in_range(cls, value: list[str]) -> list[str]:
        if len(value) > MAX_FOLDERS:
            raise ValueError(f"許可しているフォルダは{MAX_FOLDERS}までです")
        return value

    @field_validator("revisions")
    @classmethod
    def _revisions_in_range(cls, value: list[str]) -> list[str]:
        if len(value) > MAX_REVISIONS or any(len(item) > MAX_REVISION_CHARS for item in value):
            raise ValueError(f"直してほしいことは{MAX_REVISIONS}つ・{MAX_REVISION_CHARS}文字までです")
        return value


class ColumnRole(BaseModel):
    role: Role
    column: StrictInt


class KindValue(BaseModel):
    value: str
    to: Literal["ssh", "telnet"]


class PlatformValue(BaseModel):
    value: str
    to: Literal["linux", "cisco-ios", "unsupported"]


class RowRange(BaseModel):
    first_row: StrictInt
    last_row: StrictInt
    folder: str


class FolderPlan(BaseModel):
    mode: Literal["none", "fixed", "columns", "rows"]
    fixed: str = ""  # fixed のときは入れるフォルダ、columns・rows のときは親のフォルダ（空でよい）
    columns: list[StrictInt] = Field(default_factory=list)  # columns のとき：階層ごとの列の番号（上から）
    ranges: list[RowRange] = Field(default_factory=list)  # rows のとき：行の範囲ごとのフォルダ


class SkipRow(BaseModel):
    row: StrictInt
    reason: str


class SkipValue(BaseModel):
    column: StrictInt
    value: str
    reason: str


class TableReading(BaseModel):
    """表の読み方。sheet・header_row は 0 なら「決めていない」（種類が table のときは決める）。値そのものは持たない。"""

    sheet: StrictInt
    header_row: StrictInt
    columns: list[ColumnRole]
    fill_down_columns: list[StrictInt]
    kind_values: list[KindValue]
    kind_default: Literal["", "ssh", "telnet"]
    platform_values: list[PlatformValue]
    platform_default: Literal["", "linux", "cisco-ios"]
    folder_plan: FolderPlan
    skip_rows: list[SkipRow]
    skip_values: list[SkipValue]

    @model_validator(mode="after")
    def _roles_once(self) -> TableReading:
        roles = [item.role for item in self.columns]
        if len(roles) != len(set(roles)):
            raise ValueError(MSG_ROLE)
        numbers = [self.sheet, self.header_row]
        positive = [item.column for item in self.columns] + list(self.fill_down_columns) + [item.column for item in self.skip_values]
        positive += [item.row for item in self.skip_rows] + list(self.folder_plan.columns)
        positive += [number for item in self.folder_plan.ranges for number in (item.first_row, item.last_row)]
        if any(number < 0 for number in numbers) or any(number < 1 for number in positive):  # 番号は1から（API の型に最小値は書かないので、ここで確かめる）
            raise ValueError(MSG_NUMBER)
        return self


class TextRow(BaseModel):
    """文から作った行1つ。名前とホストは、元の文にそのまま書かれた文字（コードが確かめる）。folder は「東京/本社」の形か空。"""

    name: str
    host: str
    kind: Literal["ssh", "telnet"]
    platform: Literal["linux", "cisco-ios", "unsupported", ""]  # 空は「機種が分からない」（REQ-103：聞かずに空で返す。確かめの表で人が選ぶ）
    folder: str


def _empty_reading() -> TableReading:
    return TableReading(sheet=0, header_row=0, columns=[], fill_down_columns=[], kind_values=[], kind_default="", platform_values=[], platform_default="",
                        folder_plan=FolderPlan(mode="none"), skip_rows=[], skip_values=[])


class DeviceListReply(BaseModel):
    """LLM の答えの型。種類ごとに、返してよい欄が決まっている（外れたら型の不一致。関所が1回だけ直させる）。
    ``reason`` は cannot のときだけ使う。ほかの種類で理由の文が添えてあっても断らず、使わない（実際の LLM がよく添えるため。使うのは cannot だけ）。"""

    kind: Literal["table", "rows", "ask", "cannot"]
    reading: TableReading
    rows: list[TextRow]
    questions: list[AiQuestion]
    reason: str

    @model_validator(mode="after")
    def _one_of(self) -> DeviceListReply:
        empty = self.reading == _empty_reading()
        if self.kind == KIND_TABLE:
            if self.rows or self.questions or self.reading.sheet < 1 or self.reading.header_row < 1:
                raise ValueError(MSG_KIND)
            return self
        if not empty:
            raise ValueError(MSG_KIND)
        if self.kind == KIND_ROWS:
            if not self.rows or self.questions or len(self.rows) > MAX_TEXT_ROWS:
                raise ValueError(MSG_KIND)
        elif self.kind == KIND_ASK:
            if not self.questions or self.rows:
                raise ValueError(MSG_KIND)
        elif self.rows or self.questions or not self.reason.strip():
            raise ValueError(MSG_KIND)
        return self


class DeviceListOutput(BaseModel):
    kind: Literal["table", "rows", "ask", "cannot"]
    reading: TableReading | None = None  # kind が table のとき
    rows: list[TextRow] = Field(default_factory=list)  # kind が rows のとき
    questions: list[AiQuestion] = Field(default_factory=list)  # kind が ask のとき（整えた後）
    reason: str = ""  # kind が cannot のとき


def _one_line(text: str, limit: int) -> str:
    line = " ".join(text.split())
    return line if len(line) <= limit else line[:limit] + "…"


def _bad(detail: str) -> PartStopped:
    return PartStopped(STOP_BAD_NUMBER, detail=detail)


def check_reading(reading: TableReading, sheets: list[SheetShape], *, big: bool) -> None:
    """読み方の番号（シート・列・行）が、渡した形の中にあるかを確かめる。外れたら部品の失敗（番号が一覧に無い）。"""
    sheet = next((item for item in sheets if item.number == reading.sheet), None)
    if sheet is None:
        raise _bad(f"シートの番号 {reading.sheet} は一覧にありません")
    visible = set(sheet.row_numbers)
    if reading.header_row not in visible:
        raise _bad(f"見出しの行の番号 {reading.header_row} は一覧にありません")

    def column_ok(number: int) -> None:
        if not 1 <= number <= sheet.column_count:
            raise _bad(f"列の番号 {number} は一覧にありません")

    for item in reading.columns:
        column_ok(item.column)
    for number in reading.fill_down_columns:
        column_ok(number)
    for skip in reading.skip_values:
        column_ok(skip.column)
    for skip_row in reading.skip_rows:
        if skip_row.row not in visible:
            raise _bad(f"行の番号 {skip_row.row} は一覧にありません")
    plan = reading.folder_plan
    if plan.mode == "columns":
        if not 1 <= len(plan.columns) <= MAX_FOLDER_LEVELS:
            raise _bad("フォルダの階層の列は1〜3つです")
        for number in plan.columns:
            column_ok(number)
    elif plan.mode == "rows":
        if big:
            raise _bad("行が多いときは、行の番号の範囲ごとのフォルダの分け方は使えません")
        if not 1 <= len(plan.ranges) <= MAX_RANGES:
            raise _bad("行の範囲の数が正しくありません")
        low, high = (min(visible), max(visible)) if visible else (0, 0)
        for item in plan.ranges:
            if not (low <= item.first_row <= item.last_row <= high):
                raise _bad(f"行の範囲 {item.first_row}〜{item.last_row} は一覧にありません")
    if len(reading.skip_rows) > MAX_SKIPS or len(reading.skip_values) > MAX_SKIPS:
        raise _bad("登録しない行の指定が多すぎます")


def _blocks(value: DeviceListInput) -> tuple[DataBlock, ...]:
    blocks = [DataBlock(BLOCK_REQUEST, value.request)]
    blocks.append(DataBlock(BLOCK_LIST, value.list_text, attachment=AttachmentMark(value.list_name)))
    if value.folders:
        blocks.append(DataBlock.of_pieces(BLOCK_FOLDERS, [piece for index, path in enumerate(value.folders) for piece in ((("\n" if index else ""), Value(path)))]))
    if value.revisions:
        blocks.append(DataBlock(BLOCK_REVISIONS, "\n".join(f"{number}. {_one_line(text, MAX_REVISION_CHARS)}" for number, text in enumerate(value.revisions, start=1))))
    answers = answers_block(value.user_answers)
    if answers is not None:
        blocks.append(answers)
    return tuple(blocks)


def run(llm: LlmPort, value: DeviceListInput) -> DeviceListOutput:
    reply = llm.ask(DeviceListReply, data=_blocks(value))
    if reply.kind == KIND_TABLE:
        if value.form != FORM_TABLE:
            raise _bad("表ではない一覧に、表の読み方が返されました")
        check_reading(reply.reading, value.sheets, big=value.omitted_rows > 0)
        return DeviceListOutput(kind=KIND_TABLE, reading=reply.reading)
    if reply.kind == KIND_ROWS:
        if value.form not in (FORM_TEXT, FORM_IMAGE):
            raise _bad("文でも画像でもない一覧に、文から作った行が返されました")
        return DeviceListOutput(kind=KIND_ROWS, rows=list(reply.rows))
    if reply.kind == KIND_ASK:
        cleaned = clean_questions(reply.questions)
        if not value.can_ask or not cleaned.questions:  # もう聞けない・問いが決まりに外れて全部消えた：聞けないので「できない」にする
            return DeviceListOutput(kind=KIND_CANNOT, reason=CANNOT_NO_QUESTION)
        return DeviceListOutput(kind=KIND_ASK, questions=list(cleaned.questions))
    return DeviceListOutput(kind=KIND_CANNOT, reason=_one_line(reply.reason, MAX_REASON_CHARS))
