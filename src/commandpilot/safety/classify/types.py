"""分類の結果の形（ADR-0014 決定1）。どれも変えられない値で、同じ入力には必ず同じ結果になる。

分類は4つ（読み取り・変更・危険・わからない）。印は5つ（接続が切れるおそれ・外への送信・秘密ファイル・重い読み取り・終わらない）で、
1つの行に複数付いてよい。「終わらない」は決定者の決定（2026-11-17）で足した印で、AI が打つときは回数や時間を付けさせるために使う。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum


class Category(Enum):
    """分類。重さは危険 → わからない → 変更 → 読み取りの順（わからないは自動の段階で必ず承認になるため、変更より重い）。"""

    READ = "read"
    CHANGE = "change"
    DANGER = "danger"
    UNKNOWN = "unknown"

    @property
    def weight(self) -> int:
        return _WEIGHTS[self]

    @property
    def label(self) -> str:
        return CATEGORY_LABELS[self]


_WEIGHTS = {Category.READ: 0, Category.CHANGE: 1, Category.UNKNOWN: 2, Category.DANGER: 3}
CATEGORY_LABELS = {
    Category.READ: "参照系",
    Category.CHANGE: "変更",
    Category.DANGER: "危険",
    Category.UNKNOWN: "分類不明",
}


def heavier(first: Category, second: Category) -> Category:
    """重いほうの分類。"""
    return first if first.weight >= second.weight else second


class Mark(Enum):
    """印。分類とは別に付ける。"""

    CONNECTION_LOSS = "connection_loss"
    EXTERNAL_SEND = "external_send"
    SECRET_FILE = "secret_file"
    HEAVY_READ = "heavy_read"
    NEVER_ENDS = "never_ends"

    @property
    def label(self) -> str:
        return MARK_LABELS[self]


MARK_ORDER = (Mark.CONNECTION_LOSS, Mark.EXTERNAL_SEND, Mark.SECRET_FILE, Mark.HEAVY_READ, Mark.NEVER_ENDS)
MARK_LABELS = {
    Mark.CONNECTION_LOSS: "接続が切れるおそれ",
    Mark.EXTERNAL_SEND: "外部への送信",
    Mark.SECRET_FILE: "秘密ファイル",
    Mark.HEAVY_READ: "高負荷の参照系",
    Mark.NEVER_ENDS: "終了しない",
}


@dataclass(frozen=True)
class Reason:
    """どの一覧のどの項目に当たったか（承認の画面と作業記録に出す）。"""

    source: str  # 例：linux.yaml・common.yaml・利用者の追加 user-rules/linux.yaml・部品（一覧の外の決まり）
    section: str  # 例：読み取り・危険・変更・印（外への送信）・当て方
    item: str  # 例：sed・http:・/etc/shadow
    text: str  # 人が読める日本語の短い文
    # 当たった一覧の項目の識別子（REQ-84。承認の画面の「パターン」ボタンと rules check が使う。作業記録に書く形には出さない）。一覧の項目でない理由は空
    entry_id: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"source": self.source, "section": self.section, "item": self.item, "text": self.text}


@dataclass(frozen=True)
class NeverEndsExample:
    """終わらない形を、回数や時間を付けた形に直した例（例：``tail -f x`` → ``tail -n 200 x``）。"""

    before: str
    after: str

    def to_dict(self) -> dict[str, str]:
        return {"before": self.before, "after": self.after}


@dataclass(frozen=True)
class ManagementPath:
    """管理の経路（接続元の IP とそこへの IF・ゲートウェイ。ADR-0014 決定3）。``known`` が偽なら「分からない」（踏み台・シリアル・未取得）。"""

    known: bool = False
    interface: str = ""
    addresses: tuple[str, ...] = ()
    gateway: str | None = None


UNKNOWN_MANAGEMENT = ManagementPath()


@dataclass(frozen=True)
class LlmJudgment:
    """LLM（判定役。ADR-0030）が「読み取り」と判定して、分類を「わからない」から読み取りにした記録。理由・使ったモデル・部品の名前と版を残す。

    分類器は付けない。送信ゲートが、判定役の答えが「読み取り」だったときだけ付ける（外から差し込む口は無い）。
    """

    reason: str
    model: str = ""
    part: str = "read_judge"
    part_version: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"reason": self.reason, "model": self.model, "part": self.part, "part_version": self.part_version}

    def text(self) -> str:
        """承認の画面・作業記録に出す1行。"""
        model = self.model or "（モデル不明）"
        return f"LLM が「参照系」と判定しました（{model}）：{self.reason}"


@dataclass(frozen=True)
class StandingRead:
    """「常に承認」で覚えた読み取り1件（REQ-63）。人が承認の画面で、コマンドの先頭の語の並びの境目を選んで覚えさせたもの。

    ``words`` は承認された先頭の語の並び。``rest`` が真なら、その後ろに語が続いてよい（偽なら語の数まで同じ）。``options`` は、
    承認のときに境目より後ろにあった ``-`` で始まる語（後ろに続く語のうち、これに無い ``-`` で始まる語が増えたら当てない）。
    ``folder`` は表示用のフォルダの名前（フォルダのパスの文字）。分類は推しはからず、先頭の語の並びが同じかを比べるだけ。
    """

    folder: str
    words: tuple[str, ...]
    rest: bool = False
    options: tuple[str, ...] = ()

    def text(self) -> str:
        return " ".join(self.words)

    def matches(self, words: Sequence[str]) -> bool:
        """部分（1つのコマンド）の元の語の並びが、この覚えたものに当たるか。"""
        count = len(self.words)
        if not self.words or len(words) < count or tuple(words[:count]) != self.words:
            return False
        if not self.rest:
            return len(words) == count
        known = set(self.options)
        return all(not word.startswith("-") or word in known for word in words[count:])


@dataclass(frozen=True)
class Classification:
    """1行のコマンドの分類。

    ``opaque`` は「中身の見えない実行」（ADR-0030 決定1）に当たったこと。当たれば分類は「わからない」以上で、判定役には聞かない（理由に、どの形に当たったかが入る）。
    ``llm_judgment`` は LLM の判定で読み取りにした記録（送信ゲートだけが付ける）。
    ``danger_words`` は、一覧のどれにも当たらない行の2語目以降に、危険の一覧のコマンド名（``rm``・``reboot`` など）が1つの語として現れたこと
    （網の目の決まり。判定役には回さず「わからない」のまま。読み取りの一覧に当たる行の分類は変えない）。
    ``judge_eligible`` は、判定役に聞いてよい行か（分類器だけが付ける。真にするのは、一覧のどれにも当たらないことが「わからない」の唯一の理由で、
    パイプの右は許す道具だけ・書き先・``$( )``・``;``・``&&``・``||``・``&``・``$`` の展開・語に分けられない形が無く、印・シェルが変わるコマンド・中身の見えない実行が無いとき）。
    """

    command: str
    category: Category
    marks: tuple[Mark, ...]  # MARK_ORDER の順
    reasons: tuple[Reason, ...]
    never_ends_examples: tuple[NeverEndsExample, ...] = ()
    shell_changes: bool = False  # sudo -i・sudo -s・sudo su など、シェルが変わるコマンド（ADR-0011 決定3）
    opaque: bool = False
    llm_judgment: LlmJudgment | None = None
    judge_eligible: bool = False
    danger_words: tuple[str, ...] = ()  # 一覧に当たらない行の2語目以降に、危険の一覧のコマンド名が語として現れた（判定役には回さない）
    standing: StandingRead | None = None  # 「常に承認」で覚えたものに当たって、その部分を読み取りにした（REQ-63）
    # 「常に承認」の申し出の対象になれる部分（パイプの左の1つのコマンド）の元の語の並び。一覧のどれにも当たらない名前で、
    # 前に付くもの・$ の展開・危険のコマンド名の語が無く、行が1つのパイプだけのときに入る（ゲートが、その部分を仮に覚えて分類し直す）
    standing_candidates: tuple[tuple[str, ...], ...] = ()
    # 宛先とポート1つを確かめるだけの nc -z（REQ-66。決定者 2026-11-22）。真なら承認必須「外部への送信」を当てない（印は残す）。to_dict には出さない
    port_probe: bool = False
    # 一覧のどれにも当たらないことだけが理由の「分類不明」（REQ-84。承認の画面のラベル「該当なし」に使う）。to_dict には出さない
    unmatched: bool = False

    def has(self, mark: Mark) -> bool:
        return mark in self.marks

    def to_dict(self) -> dict[str, object]:
        return {
            "command": self.command,
            "category": self.category.value,
            "category_label": self.category.label,
            "marks": [mark.value for mark in self.marks],
            "mark_labels": [mark.label for mark in self.marks],
            "reasons": [reason.to_dict() for reason in self.reasons],
            "never_ends_examples": [example.to_dict() for example in self.never_ends_examples],
            "shell_changes": self.shell_changes,
            "opaque": self.opaque,
            "llm_judgment": self.llm_judgment.to_dict() if self.llm_judgment is not None else None,
            "judge_eligible": self.judge_eligible,
            "danger_words": list(self.danger_words),
            "standing": (
                {"folder": self.standing.folder, "words": list(self.standing.words), "rest": self.standing.rest, "options": list(self.standing.options)}
                if self.standing is not None
                else None
            ),
        }


@dataclass(frozen=True)
class UserRuleError:
    """利用者の追加の誤り。どのファイルの、どの項目が、なぜ断られたか（``safe_load`` は行番号を持たないので、項目で示す）。"""

    file: str
    location: str
    message: str

    def text(self) -> str:
        return f"{self.file}: {self.location}: {self.message}" if self.location else f"{self.file}: {self.message}"

    def to_dict(self) -> dict[str, str]:
        return {"file": self.file, "location": self.location, "message": self.message}
