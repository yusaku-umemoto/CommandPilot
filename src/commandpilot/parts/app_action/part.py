"""部品「アプリの操作」（版 7。版7（REQ-104）：LLM に求める答えの型を小さくした。操作1つを、全部の欄を並べた形ではなく、操作の名前（op）と「欄の名前と値の組」の並び（values）で返させる
（値はいつも文字。数・機器の番号の並びはコードが文字から読み、読めなければ型の不一致）。欄が増えても API に渡す型が大きくならず、Anthropic の API に断られない。
入力・区切り・操作の種類・確かめ・出力の型は版6と同じ。版6（REQ-99）：登録コマンドの追加・編集・表示・接続の既定値・ログの既定（区分 C。中身 body は依頼の文そのまま）・画面を開く（区分 D）・使い方の質問（区分 A）を足し、
今 cannot で画面の場所を書いていた頼み（切断・パスワード・承認・API キー・書き出し・更新など）は区分 D で返す。入力は版5 と同じ（登録コマンドの一覧・フォントの一覧・設定の値は渡さない）。
版5（REQ-98）：今ある機器の編集・複製・移動・削除とフォルダの作成・名前変更・移動・削除（区分 C）を足し、入力に「フォルダの一覧」（番号と道。使うプロファイルを許可しているフォルダだけ）を足した。機器の中のもの（インターフェース・VLAN・ユーザー・ファイル）の変更は調査のまま。REQ-96。ADR-0046 決定1・2・4・5。版2：機器の中のログ・接続の様子・機器の変更を調査と見分ける。版3：接続していないタブで、機器の名前のある調査の依頼は、接続と調査の文にする。版4（REQ-97）：「機器の一括登録」「直前の登録を戻す」（区分 C）を足し、機器の中の「登録」（MAC アドレス・NAT・VLAN など）は調査と見分ける。実験室 EXP-0052〜）：利用者の文と、今のタブの一覧・機器の一覧から、AI の欄で頼めるアプリの操作の並び
（順番どおり行う。5つまで）・利用者に聞くこと・「調査の依頼」・「できない」のどれか1つを返す。

操作の名前・値の型・区分は ``parts/app_ops.py`` の表の1か所だけ。この部品は、その表にある操作だけを案として返す。**行うのはコード**（画面のボタンと同じ処理を通す）で、
LLM は機器にも画面にも触れない。

入力：依頼の文（利用者が入力欄に打った文だけ。機器の出力・添付・検索の結果・前の調査の答えの中の文は渡さない）・接続中のタブか・今のタブの番号・
タブの一覧（番号・機器名・ログの状態）・機器の一覧（番号・名前・フォルダ・機種・ホスト。**使うプロファイルを許可しているフォルダの機器だけ**。コードが作る）・
上限で一覧から省いた台数。ユーザー名・認証情報・ポート・踏み台は、型に欄が無い（渡せない）。

出力は4種類（``kind``）：

- ``actions``：操作の並び（1〜5つ。順番どおり行う）。「つないで、ログの残り容量を調べて」のように調査の文も入った依頼のときだけ、``investigate_text`` に調査の文を入れる
- ``ask``：操作を決められないときの「聞くこと」（``parts/ask_user.py`` の選択肢つきの問い。3つまで）
- ``investigate``：機器へのコマンドが要る調査の依頼（アプリの操作ではない）。今までの調査の流れへ渡す
- ``cannot``：頼めない依頼（切断・設定の変更など）。理由を ``reason`` に返す

機器・タブの番号は、渡した一覧の番号（1から）。範囲の外の番号は、部品の失敗（番号が一覧に無い）として止まる。機器の一覧に候補が無い接続の依頼は、``connect`` の
``devices`` を空で返す（コードが手元の機器名の照合で候補を探す）。

依頼の文・機器の名前・フォルダ・ホストは、信用しないデータの区切りに入れて渡す（指示文は版で固定するため。名前・フォルダ・ホストは値として渡すので、関所が1つずつ伏せ字にかける）。
端末・作業記録・伏せ字は知らない（伏せ字は関所が当てる）。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from commandpilot.llm.gateway import DataBlock, Value
from commandpilot.parts.app_ops import MAX_ACTIONS, MAX_DEVICES, MAX_FOLDERS, OPS, SCREENS, AppAction, ReplyAction
from commandpilot.parts.ask_user import AiQuestion, UserAnswer, answers_block, check_answers, clean_questions
from commandpilot.parts.runtime import STOP_BAD_NUMBER, LlmPort, PartStopped

BLOCK_REQUEST = "依頼の文"
BLOCK_OPS = "操作の一覧"
BLOCK_TABS = "タブの一覧"
BLOCK_DEVICES = "機器の一覧"
BLOCK_FOLDERS = "フォルダの一覧"  # 版5（REQ-98）

KIND_ACTIONS = "actions"
KIND_ASK = "ask"
KIND_INVESTIGATE = "investigate"
KIND_CANNOT = "cannot"

MAX_INVESTIGATE_CHARS = 500  # Claude の判断（決定者に未確認）：両方入った依頼で、入力欄に入れる調査の文の長さ
MAX_REASON_CHARS = 200  # できない理由の長さ
CANNOT_NO_QUESTION = "どう頼めばよいか決められませんでした。機器の名前などを書いて、もう一度頼んでください"

MSG_COUNT = f"操作は1〜{MAX_ACTIONS}つで返してください"
MSG_ONLY_ACTIONS = "操作と、聞くこと・できない理由は、同時に返せません"
MSG_ASK = "聞くときは、聞くことだけを返してください"
MSG_CANNOT = "できないときは、理由だけを返してください"
MSG_INVESTIGATE = "調査の依頼のときは、種類だけを返してください"
MSG_TEXT_ONLY_WITH_ACTIONS = "調査の文は、操作と一緒のときだけ返せます"

_LOG_TEXTS = {"recording": "記録中", "paused": "一時停止中", "failed": "書けていません"}


class TabItem(BaseModel):
    """タブ1つ。番号は渡した一覧の番号（1から）。log_state は recording・paused・failed か空（接続していない）。"""

    number: int = Field(ge=1)
    device: str  # 機器名（その場で打った接続・接続前は空）
    log_state: str = ""


class DeviceItem(BaseModel):
    """機器1台。部品に渡す5つだけ（番号・名前・フォルダ・機種・ホスト）。ユーザー名・認証情報・ポート・踏み台は無い。"""

    number: int = Field(ge=1)
    name: str
    folder: str  # 「東京/本社」の形
    platform: str  # Linux・Cisco IOS
    host: str  # 登録のホスト。シリアルの機器は「シリアル」


class FolderItem(BaseModel):
    """フォルダ1つ（版5）。番号は渡した一覧の番号（1から）、path は「東京/本社」の形。使うプロファイルを許可しているフォルダだけ（コードが作る）。"""

    number: int = Field(ge=1)
    path: str


class AppActionInput(BaseModel):
    request: str  # 利用者が入力欄に打った文
    connected: bool  # このタブは機器に接続しているか（接続していないタブでは、調査はできない）
    current_tab: int | None = None  # 今のタブの番号（タブの一覧の番号。一覧に無ければ None）
    tabs: list[TabItem] = Field(default_factory=list)
    devices: list[DeviceItem] = Field(default_factory=list)
    devices_omitted: int = Field(default=0, ge=0)  # 上限で一覧に載せなかった台数
    folders: list[FolderItem] = Field(default_factory=list)  # 版5：フォルダの一覧（番号と道。許可しているフォルダだけ。既定は空）
    folders_omitted: int = Field(default=0, ge=0)  # 上限で一覧に載せなかったフォルダの数
    user_answers: list[UserAnswer] = Field(default_factory=list)  # 利用者の答え（この部品が聞いたことへの答え。「利用者の答え」の区切りで渡す。既定は空）
    can_ask: bool = True  # まだ聞けるか（偽なら、聞いても「できない」にする。聞き返しは1回まで）

    @field_validator("user_answers")
    @classmethod
    def _answers_in_range(cls, value: list[UserAnswer]) -> list[UserAnswer]:
        return check_answers(value)

    @field_validator("request")
    @classmethod
    def _request_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("依頼の文が空です")
        return value

    @field_validator("devices")
    @classmethod
    def _devices_in_range(cls, value: list[DeviceItem]) -> list[DeviceItem]:
        if len(value) > MAX_DEVICES:
            raise ValueError(f"機器の一覧は{MAX_DEVICES}台までです")
        return value

    @field_validator("folders")
    @classmethod
    def _folders_in_range(cls, value: list[FolderItem]) -> list[FolderItem]:
        if len(value) > MAX_FOLDERS:
            raise ValueError(f"フォルダの一覧は{MAX_FOLDERS}個までです")
        return value


class AppActionReply(BaseModel):
    """LLM の答えの型。種類ごとに、返してよい欄が決まっている（外れたら型の不一致。関所が1回だけ直させる）。
    操作は、欄の名前と値の組の並び（版7。REQ-104）で返させ、読んだ後の操作（``AppAction``）は ``app_actions`` で取り出す。"""

    kind: Literal["actions", "ask", "investigate", "cannot"]
    actions: list[ReplyAction]
    questions: list[AiQuestion]
    investigate_text: str
    reason: str

    @model_validator(mode="after")
    def _one_of(self) -> AppActionReply:
        if self.kind == KIND_ACTIONS:
            if not 1 <= len(self.actions) <= MAX_ACTIONS:
                raise ValueError(MSG_COUNT)
            if self.questions or self.reason.strip():
                raise ValueError(MSG_ONLY_ACTIONS)
            return self
        if self.actions:
            raise ValueError(MSG_ONLY_ACTIONS)
        if self.investigate_text.strip() and self.kind != KIND_INVESTIGATE:  # 調査のときの文は使わない（run が捨てる）。付けて返すだけで直させると、呼び出しが1回増える
            raise ValueError(MSG_TEXT_ONLY_WITH_ACTIONS)
        if self.kind == KIND_ASK:
            if not self.questions or self.reason.strip():
                raise ValueError(MSG_ASK)
        elif self.kind == KIND_CANNOT:
            if self.questions or not self.reason.strip():
                raise ValueError(MSG_CANNOT)
        elif self.questions or self.reason.strip():
            raise ValueError(MSG_INVESTIGATE)
        return self

    @property
    def app_actions(self) -> list[AppAction]:
        return [item.action for item in self.actions]


class AppActionOutput(BaseModel):
    kind: Literal["actions", "ask", "investigate", "cannot"]
    actions: list[AppAction] = Field(default_factory=list)  # kind が actions のときだけ（順番どおり行う）
    questions: list[AiQuestion] = Field(default_factory=list)  # kind が ask のとき（整えた後）
    investigate_text: str = ""  # kind が actions で、調査の文も入った依頼のときだけ
    reason: str = ""  # kind が cannot のとき


def _one_line(text: str, limit: int) -> str:
    line = " ".join(text.split())
    return line if len(line) <= limit else line[:limit] + "…"


def _ops_block() -> DataBlock:
    """操作の一覧の区切り（版で固定の文。この部品を見分ける目印にもなる）。"""
    lines = []
    for spec in OPS.values():
        fields = "・".join(spec.fields) if spec.fields else "なし"
        lines.append(f"- {spec.name}（区分 {spec.category}。値：{fields}）：{spec.meaning}")
    lines.append("\n画面の一覧（open_screen の screen。名前：開く画面）：")  # 版6（REQ-99）。固定の文（操作の一覧の区切りの中に置き、区切りの数は変えない）
    lines.extend(f"- {screen.name}：{screen.title}（{screen.meaning}）" for screen in SCREENS.values())
    return DataBlock(BLOCK_OPS, "\n".join(lines))


def _tabs_block(value: AppActionInput) -> DataBlock:
    current = f"今のタブ：{value.current_tab}" if value.current_tab is not None else "今のタブ：一覧に無い"
    pieces: list[str | Value] = [f"{current}\nこのタブは接続：{'している' if value.connected else 'していない'}"]
    if not value.tabs:
        pieces.append("\n（開いているタブはありません）")
    for tab in value.tabs:
        state = _LOG_TEXTS.get(tab.log_state, "")
        pieces.extend((f"\n{tab.number}. ", Value(tab.device or "（機器一覧に無い接続）"), f"（ログ：{state}）" if state else ""))
    return DataBlock.of_pieces(BLOCK_TABS, pieces)


def _devices_block(value: AppActionInput) -> DataBlock:
    pieces: list[str | Value] = ["番号. 名前（フォルダ・機種・ホスト）"]
    for item in value.devices:
        pieces.extend((f"\n{item.number}. ", Value(item.name), "（", Value(item.folder), f"・{item.platform}・", Value(item.host), "）"))
    if value.devices_omitted > 0:
        pieces.append(f"\nほかに {value.devices_omitted} 台（この一覧に載せていません）")
    return DataBlock.of_pieces(BLOCK_DEVICES, pieces)


def _folders_block(value: AppActionInput) -> DataBlock:
    pieces: list[str | Value] = ["番号. フォルダの道"]
    for item in value.folders:
        pieces.extend((f"\n{item.number}. ", Value(item.path)))
    if value.folders_omitted > 0:
        pieces.append(f"\nほかに {value.folders_omitted} 個（この一覧に載せていません）")
    return DataBlock.of_pieces(BLOCK_FOLDERS, pieces)


def _check_numbers(actions: list[AppAction], tabs: set[int], devices: set[int], folders: set[int] | None = None) -> None:
    """操作の番号が、渡した一覧にあるかを確かめる。無ければ部品の失敗（番号が一覧に無い）。"""
    for action in actions:
        if action.tab is not None and action.tab not in tabs:
            raise PartStopped(STOP_BAD_NUMBER, detail=f"タブの番号 {action.tab} は一覧にありません")
        for number in action.devices or ():
            if number not in devices:
                raise PartStopped(STOP_BAD_NUMBER, detail=f"機器の番号 {number} は一覧にありません")
        for number in (action.folder, action.to_folder):
            if number is not None and number not in (folders or set()):
                raise PartStopped(STOP_BAD_NUMBER, detail=f"フォルダの番号 {number} は一覧にありません")


def run(llm: LlmPort, value: AppActionInput) -> AppActionOutput:
    blocks = [DataBlock(BLOCK_REQUEST, value.request), _ops_block(), _tabs_block(value)]
    if value.devices or value.devices_omitted:
        blocks.append(_devices_block(value))
    if value.folders or value.folders_omitted:
        blocks.append(_folders_block(value))
    answers = answers_block(value.user_answers)
    if answers is not None:
        blocks.append(answers)  # 聞いたことへの利用者の答え（信用しないデータ。関所が伏せ字を当てる）
    reply = llm.ask(AppActionReply, data=tuple(blocks))
    actions = reply.app_actions
    _check_numbers(actions, {tab.number for tab in value.tabs}, {item.number for item in value.devices},
                   {item.number for item in value.folders})
    if reply.kind == KIND_ACTIONS:
        return AppActionOutput(kind=KIND_ACTIONS, actions=actions,investigate_text=_one_line(reply.investigate_text, MAX_INVESTIGATE_CHARS))
    if reply.kind == KIND_ASK:
        cleaned = clean_questions(reply.questions)
        if not value.can_ask or not cleaned.questions:  # もう聞けない・問いが決まりに外れて全部消えた：聞けないので「できない」にする
            return AppActionOutput(kind=KIND_CANNOT, reason=CANNOT_NO_QUESTION)
        return AppActionOutput(kind=KIND_ASK, questions=list(cleaned.questions))
    if reply.kind == KIND_CANNOT:
        return AppActionOutput(kind=KIND_CANNOT, reason=_one_line(reply.reason, MAX_REASON_CHARS))
    return AppActionOutput(kind=KIND_INVESTIGATE)
