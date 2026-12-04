"""調査の流れの進み具合の知らせ（ADR-0029 決定2・5。REQ-38）：知らせの口と型。

流れは、画面か CLI かを知らない。「依頼・状態の帯・進み具合・承認・質問・報告」の6つの区分の知らせを、この口（``ProgressSink``）に流すだけ。
CLI は端末の文字にして出す（``cli/render_flow.py``）。画面（AI の欄）は REQ-45 でこの口の実体を作る。区分の名前は ADR-0029 決定2 と同じ。

- 知らせは変えられない値（frozen）。機器から来た文字（コマンドの文・結果の文）は、**伏せ字を通した後**の文字だけを入れる（口の先で作業記録とは別に出されるため）
- 1手ごとの知らせ（``StepProgress``）は、素のコマンド（伏せ字の後）・分類と印・中身の見えない実行と LLM の判定・送った／承認待ち／断った・結果・端末ログの位置を持つ
- 口の中身が例外を出しても、流れは止まらない（呼ぶ側が握りつぶす。知らせは調査の本体ではない）
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final, Protocol

# 区分の名前（ADR-0029 決定2。CLI の出力でも同じ名前を使う）
SECTION_REQUEST: Final = "request"  # 依頼
SECTION_STATE: Final = "state"  # 状態の帯
SECTION_PROGRESS: Final = "progress"  # 進み具合
SECTION_APPROVAL: Final = "approval"  # 承認
SECTION_QUESTION: Final = "question"  # 質問
SECTION_REPORT: Final = "report"  # 報告
SECTIONS: Final = (SECTION_REQUEST, SECTION_STATE, SECTION_PROGRESS, SECTION_APPROVAL, SECTION_QUESTION, SECTION_REPORT)
SECTION_LABELS: Final = {
    SECTION_REQUEST: "依頼",
    SECTION_STATE: "ステータス",
    SECTION_PROGRESS: "進捗",
    SECTION_APPROVAL: "承認",
    SECTION_QUESTION: "質問",
    SECTION_REPORT: "レポート",
}

# 1手の送信の状態
SENT: Final = "sent"  # 送った
AWAITING_APPROVAL: Final = "awaiting_approval"  # 承認待ち（聞ける人がいない）
REFUSED: Final = "refused"  # 断った（ゲートが送らなかった）
NOT_SENT: Final = "not_sent"  # 送らなかった（人が断った・人の判断が要る・止まった など）
UNKNOWN: Final = "send_unknown"  # 送れたか不明

# 1手の結果の種類
RESULT_DONE: Final = "done"  # 想定どおり終わった
RESULT_UNEXPECTED: Final = "unexpected"  # 想定外（終了コードの検査が外れた など）
RESULT_NONE: Final = "none"  # 結果なし（送っていない）


@dataclass(frozen=True)
class RequestProgress:
    """依頼の知らせ：依頼の文・機器・調査か変更か・目的・完了の条件・知らせの文。

    変更と整理した依頼は、この AI が調べるだけで変更しないことを、notice で最初に知らせる（REQ-83）。"""

    ask: str
    device: str
    profile: str = ""
    destination: str = ""  # 接続先（ホスト:ポート）
    kind: str = "investigate"
    purpose: str = ""
    conditions: tuple[str, ...] = ()
    notice: str = ""  # 画面・CLI に1行出す知らせの文（既定は空）


@dataclass(frozen=True)
class LlmTarget:
    """LLM の送り先1つ（役割・部品ごとのプロファイル。REQ-57）。label は「strong」「fast」か部品の日本語の名前。

    substituted が真なら、決めたプロファイルへ送れないので主のプロファイルで代わりに呼ぶ（呼んだ）もの。name・destination は実際に呼ぶ先。
    """

    label: str
    name: str
    destination: str = ""
    substituted: bool = False

    def text(self) -> str:
        """「strong 〈名前〉（接続先）」の形（代わりのときは名前の後ろに「（代わり）」）。"""
        where = f"（{self.destination}）" if self.destination else ""
        mark = "（代わり）" if self.substituted else ""
        return f"{self.label} {self.name}{mark}{where}"


@dataclass(frozen=True)
class LlmUsage:
    """主のプロファイルの縛り方と今月の使用量（状態の帯の「今月 …」の行の材料。REQ-62）。

    kind は yen・tokens・calls・none。limit_value は縛り方に合う月の上限（縛らないは None）。
    tokens_known が偽なら、応答にトークン数が返らない（縛らないの行に「トークン不明」と出す）。
    """

    kind: str
    limit_value: float | int | None
    calls: int
    tokens: int
    cost_yen: float
    tokens_known: bool = True


@dataclass(frozen=True)
class StateProgress:
    """状態の帯の知らせ：承認の段階と単位・オフにしている必ず承認の項目・使う LLM のプロファイル・呼び出しの回数。

    llm_targets は、主のプロファイルと違う送り先を使う役割・部品があるときだけ入る（使う先を全部。ADR-0029 決定2。REQ-57）。
    """

    stage: str = ""
    unit: str = ""
    must_off: tuple[str, ...] = ()
    llm_profile: str = ""
    llm_targets: tuple[LlmTarget, ...] = ()
    calls: int = 0
    rounds: int = 0
    max_rounds: int = 0
    cost_yen: float = 0.0  # 呼び出しの料金の目安（作業記録から数えた円の合計。REQ-45）
    unpriced_calls: int = 0  # 料金が分からなかった呼び出しの数（合計に入っていない）
    usage: LlmUsage | None = None  # 主のプロファイルの縛り方と今月の使用量（取れなかったときは None）
    refresh: bool = False  # 数を直すだけの知らせ（REQ-93。画面は値を描き直す。CLI の進み具合には行を足さない）


@dataclass(frozen=True)
class StepProgress:
    """進み具合：1手ごと。"""

    number: int  # 通し番号（1から。基本情報も含む）
    phase: str  # base_info・investigate
    command: str  # 素のコマンド（伏せ字の後）
    category: str = ""  # 分類の値（read・change・danger・unknown）
    category_label: str = ""
    marks: tuple[str, ...] = ()  # 印の表示名
    opaque: bool = False  # 中身の見えない実行
    llm_judgment: str = ""  # LLM の判定（理由・モデルつき。無ければ空）
    sent: str = NOT_SENT  # SENT・AWAITING_APPROVAL・REFUSED・NOT_SENT・UNKNOWN
    result: str = RESULT_NONE  # RESULT_*
    reason: str = ""  # 断った・止まった理由（短い名前と説明。伏せ字の後）
    log_file: str | None = None  # 端末ログのファイル名
    log_chars: int | None = None  # 端末ログの位置（受け取った文字の通し番号）
    withheld: bool = False  # 結果を LLM に渡さなかった
    standing: str = ""  # 「常に承認」に当たったときの文（フォルダと先頭の語の並び。承認の印に出す。REQ-63）。無ければ空


@dataclass(frozen=True)
class AiShellProgress:
    """AI 用のシェル（まっさらな sh。REQ-63）の様子の知らせ。画面の状態の帯・CLI の出力が使う。

    phase は start（立ち上げと確かめの結果）・restart（人が打った後の立ち上げ直しと確かめ直しの結果）・left（作業の途中で外へ出たとみなした）・end（作業の終わり）。form は clean・inherit_env・rc・none。
    problem は、確かめが通らない・外へ出た理由（あれば、AI の作業は全部人の承認）。stuck の帯の文（banner）と、画面が覚える乱数（nonce）は、抜けられなかったときだけ。
    inherit_env・load_rc は、下げた設定がオンであること（印に出す）。standing_count は、効いている「常に承認」の件数。
    """

    phase: str
    form: str
    started: bool = False
    problem: str = ""
    stuck: bool = False
    banner: str = ""
    nonce: str = ""
    inherit_env: bool = False
    load_rc: bool = False
    standing_count: int = 0
    log_paused: bool = False  # problem が「端末ログが一時停止中のため確かめられない」であること（REQ-79。「使用できません」とは出さない）


@dataclass(frozen=True)
class HopProgress:
    """ほかの機器への乗り込み（REQ-65）の様子の知らせ。画面の状態の帯・CLI の出力が使う。

    phase は waiting（人の入力を待っている。wait は password・confirm・username）・entered（乗り込み中）・failed（乗り込めなかった）・left（戻った）・
    stuck（戻れなかった。banner に帯の文）・midway（ログインの途中のまま人に任せた。banner に帯の文）。source は乗り込み元、dest は行き先の機器名。
    REQ-79：devices（乗り込める機器を AI に伝えた。text に「乗り込める機器：N 台を AI に伝えました」。source は今いる機器、dest は空）を足す。
    REQ-67：lost（経路 A で開いたタブを見失った）・hostkey（新しいタブで、知らないホストキーの確認を待っている）・fallback（登録の経路では届かず、今の機器から乗り込む）を足す。
    route は経路の種類（tab：登録の経路で開いた新しいタブ・in_session：今の機器から乗り込む。空は REQ-65 のまま）。
    """

    phase: str
    source: str
    dest: str
    text: str = ""
    wait: str = ""
    banner: str = ""
    route: str = ""


@dataclass(frozen=True)
class ApprovalProgress:
    """承認の知らせ：承認が要る行の手前で止まった・人に聞く、など（承認の問い自体は人に聞く口に渡る）。"""

    command: str  # 素のコマンド（伏せ字の後）
    asked: bool  # 人に聞いたか（偽なら、聞ける人がいなくて止めた）
    answer: str = ""  # approve・decline・（聞かなかったときは空）


@dataclass(frozen=True)
class QuestionProgress:
    """質問の知らせ：続けるか・上限・送られましたか など（問い自体は人に聞く口に渡る）。"""

    kind: str
    text: str
    answer: str = ""  # continue・stop・（聞かなかったときは空）


# AI の質問（REQ-73）の知らせの種類
AI_QUESTION_ASKED: Final = "asked"  # AI が質問した（答えを待つ）
AI_QUESTION_ANSWERED: Final = "answered"  # 人が答えた
AI_QUESTION_UNANSWERED: Final = "unanswered"  # 答えられる人がいない・中止・読めない答えで、止まった


@dataclass(frozen=True)
class AiQuestionProgress:
    """進み具合の知らせ：AI が利用者に質問した・人が答えた・答えを得られず止まった（REQ-73。ADR-0038）。

    phase は before（調べる前）か during（調べる途中）、number はこの作業で何回目の質問か。questions は問いの文、answers は答えの文
    （answered のときだけ。「その他」は先頭に「（その他）」が付く）。どれも伏せ字の後。問いの選択肢を答える口は、人に聞く口（flows/human.py）。
    """

    kind: str
    phase: str
    number: int
    questions: tuple[str, ...] = ()
    answers: tuple[str, ...] = ()


RAG_SEARCHED: Final = "searched"  # 資料を検索した（terms・count・sources が入る）
RAG_NOTE: Final = "note"  # 検索の様子の知らせ（使えない・索引が古い・時間切れなど。text に1行の文が入る）


@dataclass(frozen=True)
class RagProgress:
    """進み具合の知らせ：AI が案件資料を検索した・検索の様子（REQ-75。ADR-0039）。

    kind が searched のとき、terms は何を探したか（AI が書いた理由。伏せ字の後）、count は渡した箇所の数、sources は「案件／出典」の並び（伏せ字の後）。
    kind が note のとき、text が1行の文（伏せ字の後）。画面も CLI も、この知らせの文は ``line()`` をそのまま出す（文字として出す）。
    """

    kind: str
    terms: str = ""
    count: int = 0
    sources: tuple[str, ...] = ()
    text: str = ""

    def line(self) -> str:
        if self.kind == RAG_SEARCHED:
            shown = "・".join(self.sources[:8])
            more = f" ほか{len(self.sources) - 8}件" if len(self.sources) > 8 else ""
            detail = f"{self.count} 件" + (f"・{shown}{more}" if self.sources else "")
            return f"資料を検索しました：{self.terms}（{detail}）"
        return self.text


@dataclass(frozen=True)
class ReportProgress:
    """報告の知らせ：報告を出した（本文は結果の型に入る）。"""

    made_by: str  # llm か code
    conclusion: str = ""
    exit_code: int = 0
    stop_reason: str = ""


@dataclass(frozen=True)
class SubstitutionProgress:
    """進み具合の知らせ：決めたプロファイルへ送れないので、主のプロファイルで代わりに呼んだ（REQ-57。作業ごとに同じ理由は1回）。

    text は「fast（出力の読み取り）は〈名前〉の許可が無いので、〈主の名前〉で代わりに呼びました」の形（名前は伏せ字の対象外の設定の値）。
    """

    part: str
    role: str
    decided_name: str
    called_name: str
    reason: str
    text: str


NOTICE_STAGE_CHANGED: Final = "stage_changed"  # 承認モードが作業の途中で変わった（before・after に保存の値）
NOTICE_HUMAN_HANDED: Final = "human_handed"  # 人の番の間に人が打ったコマンドと結果を、調査メモの事実にして AI に渡した（handed・skipped）
NOTICE_HUMAN_NOT_HANDED: Final = "human_not_handed"  # 人が打ったコマンドを渡さなかった（理由は text）
NOTICE_CONVERSATION: Final = "conversation"  # 会話の引き継ぎの様子（前の依頼から引き継いだ事実の数・省いた数）


@dataclass(frozen=True)
class NoticeProgress:
    """会話の欄に1行出す知らせ（REQ-86）：承認モードが途中で変わった・人が打ったコマンドを AI に渡した・会話の引き継ぎ、など。text は伏せ字の後の人向けの文。

    kind は NOTICE_*。level は info か warning。before・after は承認モードの保存の値（stage_changed のとき）、handed・skipped は人が打ったコマンドを渡した数・渡さなかった数。
    """

    kind: str
    text: str
    level: str = "info"
    before: str = ""
    after: str = ""
    handed: int = 0
    skipped: int = 0


Progress = (
    RequestProgress | StateProgress | StepProgress | ApprovalProgress | QuestionProgress | ReportProgress | SubstitutionProgress
    | AiShellProgress | HopProgress | AiQuestionProgress | RagProgress | NoticeProgress
)


def section_of(item: Progress) -> str:
    """知らせの区分（ADR-0029 決定2 の名前）。"""
    if isinstance(item, RequestProgress):
        return SECTION_REQUEST
    if isinstance(item, StateProgress | AiShellProgress | HopProgress):
        return SECTION_STATE
    if isinstance(item, StepProgress | SubstitutionProgress | AiQuestionProgress | RagProgress | NoticeProgress):
        return SECTION_PROGRESS
    if isinstance(item, ApprovalProgress):
        return SECTION_APPROVAL
    if isinstance(item, QuestionProgress):
        return SECTION_QUESTION
    return SECTION_REPORT


class ProgressSink(Protocol):
    """進み具合の知らせの口。流れが、区分ごとの知らせを1件ずつ流す。"""

    def notify(self, item: Progress) -> None: ...


class NoProgress:
    """知らせを捨てる口（知らせの先が無いとき）。"""

    def notify(self, item: Progress) -> None:
        return None


@dataclass
class CollectingProgress:
    """知らせを集めるだけの口（テストと、後で報告にまとめる用）。"""

    items: list[Progress] = field(default_factory=list)

    def notify(self, item: Progress) -> None:
        self.items.append(item)

    def of(self, kind: type) -> list:
        return [item for item in self.items if isinstance(item, kind)]


__all__ = [
    "NOTICE_CONVERSATION",
    "NOTICE_HUMAN_HANDED",
    "NOTICE_HUMAN_NOT_HANDED",
    "NOTICE_STAGE_CHANGED",
    "NoticeProgress",
    "AI_QUESTION_ANSWERED",
    "AI_QUESTION_ASKED",
    "AI_QUESTION_UNANSWERED",
    "RAG_NOTE",
    "RAG_SEARCHED",
    "RagProgress",
    "SECTIONS",
    "AiQuestionProgress",
    "SECTION_LABELS",
    "AiShellProgress",
    "ApprovalProgress",
    "CollectingProgress",
    "HopProgress",
    "LlmTarget",
    "NoProgress",
    "Progress",
    "ProgressSink",
    "QuestionProgress",
    "ReportProgress",
    "RequestProgress",
    "StateProgress",
    "StepProgress",
    "SubstitutionProgress",
    "section_of",
]
