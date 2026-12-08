"""送信ゲートが「人に聞く」ための差し込み口の型（ADR-0021 決定3、ADR-0004 決定3。REQ-37）。

送信ゲートは、画面か CLI か実験室かを知らない。承認・送れたか不明・接続先が合わない・長く止まった・人に操作を渡す、の5つの問いを
この口（``GatePort``）に頼む。中身は、人がいない（``flows/human.py``）・CLI で人に聞く（``cli/ask_tty.py``）・テスト用の偽。画面と実験室の中身は後の依頼書。

- 問いは5つ。どれも、変えられない値（frozen）で、機器から来た文字（プロンプトの行など）は、そのまま入れる（見せる側が制御文字を直す）
- 答えは問いごとに選択肢を決める。どの問いにも「答えなし」（``NoAnswer``）を返してよく、そのときは止まる種類（``StopKind``）を添える
  （承認待ち・人の判断が要る・送れたか不明。終了コードは cli/exit_codes.py の表）
- **承認は人だけ**：承認の答えを受ける口は、この口の ``ask_approval`` だけ。ゲートにも「1手を実行」にも、承認済みを渡す引数は無い（ADR-0006・0015）
- 流れ・CLI・画面を import しない（ADR-0004）。この型を、``flows/human.py`` の口が引き継ぐ
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Final, Protocol

from commandpilot.safety.gate.send_view import SendView


class StopKind(Enum):
    """止まる種類。終了コードに直す表は cli/exit_codes.py（承認待ち=5・人の判断が要る=3・送れたか不明=1）。"""

    AWAITING_APPROVAL = "awaiting_approval"
    NEEDS_HUMAN = "needs_human"
    SEND_UNKNOWN = "send_unknown"


@dataclass(frozen=True)
class NoAnswer:
    """答えが得られなかった（人がいない・入力が読めない）。止まる種類を添える。"""

    stop: StopKind


class ApprovalChoice(Enum):
    """承認の答え。``APPROVE_ALWAYS``（常に承認した。REQ-63）は、画面と TTY の CLI の人に聞く口だけが返す。
    返す前に、その口が「常に承認」の覚えを保護された設定として保存し終えている。ゲートは「一度だけ承認」と同じに扱ったうえで、覚えた一覧を読み直す。"""

    APPROVE = "approve"
    DECLINE = "decline"
    APPROVE_ALWAYS = "approve_always"


class SendUnknownChoice(Enum):
    """「送られましたか？」の答え。"""

    SENT = "sent"
    NOT_SENT = "not_sent"
    UNSURE = "unsure"


class TargetChoice(Enum):
    CONTINUE = "continue"
    STOP = "stop"


class StallChoice(Enum):
    """長く止まっているときの答え。"""

    WAIT = "wait"
    HUMAN_OPERATES = "human_operates"
    ABORT = "abort"


class HandoverAck(Enum):
    """操作を渡す知らせを出した。"""

    SHOWN = "shown"


# 「送れたか不明」の場面（ADR-0013 決定1 の2つ目・3つ目の宿題）
SCENE_TICKET_UNKNOWN: Final = "ticket_unknown"  # 送信の口の札が「書けたか分からない」で終わった
SCENE_DISCONNECT_WHILE_SENDING: Final = "disconnect_while_sending"  # 送っている途中に切れた
SCENE_DISCONNECT_WHILE_AWAITING_APPROVAL: Final = "disconnect_awaiting_approval"  # 承認待ちの間に切れた（自動ログアウトを含む）
SCENE_DISCONNECT_AFTER_SENT: Final = "disconnect_after_sent"  # 送った後、終わりを見る前に切れた（REQ-42）。送られてはいるが、結果が分からない
SEND_UNKNOWN_SCENES: Final = (
    SCENE_TICKET_UNKNOWN,
    SCENE_DISCONNECT_WHILE_SENDING,
    SCENE_DISCONNECT_WHILE_AWAITING_APPROVAL,
    SCENE_DISCONNECT_AFTER_SENT,
)

# 操作を渡す場面
HANDOVER_PASSWORD: Final = "password"
HANDOVER_CONTINUATION: Final = "continuation"
HANDOVER_FULLSCREEN: Final = "fullscreen"
HANDOVER_UNSENT_TYPING: Final = "unsent_typing"
HANDOVER_NOT_AT_PROMPT: Final = "not_at_prompt"
HANDOVER_UNCLASSIFIED: Final = "unclassified"
HANDOVER_CONFIRM: Final = "confirm"  # 確認の質問（答えが渡されていない・同じ質問がもう一度出た）
HANDOVER_PAGER: Final = "pager"  # ページャ（自動の答えがオフ・同じ画面に2回目・送れなかった）
HANDOVER_KINDS: Final = (
    HANDOVER_PASSWORD,
    HANDOVER_CONTINUATION,
    HANDOVER_FULLSCREEN,
    HANDOVER_UNSENT_TYPING,
    HANDOVER_NOT_AT_PROMPT,
    HANDOVER_UNCLASSIFIED,
    HANDOVER_CONFIRM,
    HANDOVER_PAGER,
)


@dataclass(frozen=True)
class LineView:
    """承認の問いに出す、1行ぶんの分類（素のコマンド・分類・印・当たった一覧の項目の文）。"""

    command: str
    category: str  # Category の値（read・change・danger・unknown）
    category_label: str
    marks: tuple[str, ...] = ()  # 印の表示名
    reasons: tuple[str, ...] = ()
    opaque: bool = False  # 中身の見えない実行に当たった（ADR-0030 決定1。LLM に聞かず「わからない」に固定）
    danger_words: tuple[str, ...] = ()  # 危険の一覧のコマンド名が後ろの語にある（網の目の決まり。LLM に聞かず「わからない」）
    llm_judgment: str = ""  # LLM が「読み取り」と判定したときの1行（理由・モデルつき。無ければ空）
    # REQ-84：分類を決めたもの（llm・allowlist・pattern・unmatched・rule）とその表示名、当たったパターン（pattern のときだけ）
    decision: str = ""
    decision_label: str = ""
    patterns: tuple[PatternView, ...] = ()


@dataclass(frozen=True)
class PatternView:
    """承認の画面の「パターン」ボタンが指す、当たった一覧の項目（REQ-84）。画面は ``os`` と ``ident`` だけを返す（Python が今の一覧から引き直す）。"""

    os: str
    ident: str
    name: str  # 項目の短い名前（ボタンの補足に出す）


@dataclass(frozen=True)
class StandingOffer:
    """「常に承認」の申し出（REQ-63）。ゲートが、条件を全部満たしたときだけ承認の問いに付ける。

    ``folder`` は覚える先のフォルダ（機器が入っているフォルダ）のパスの文字、``words`` は申し出の対象になる部分（パイプなどで区切った1つのコマンド）の
    元の語の並び。人が選ぶのは境目の番号だけで、覚える中身は画面・CLI がこの ``words`` から作る（人が打った文字は受けない）。
    """

    folder: str
    folder_path: tuple[str, ...]
    words: tuple[str, ...]


@dataclass(frozen=True)
class HopView:
    """承認の問いに出す、乗り込みの中身（REQ-65）。``ai_proposal`` は AI が書いた文（ユーザーを足す前）、``commands`` と ``send_texts`` は足した後の文。"""

    source: str  # 乗り込み元の機器名
    dest: str  # 行き先の機器名
    dest_folder: str  # 行き先のフォルダのパス（文字）
    ai_proposal: str
    user_added: bool = False
    # REQ-67（ADR-0036 決定3）：道を選ぶ部品があるときだけ入る（無ければ空＝REQ-65 のまま）
    route_order: str = ""  # 選ぶ順の決まった文（まず登録の経路で新しいタブ → 届かなければ今の機器から乗り込む）
    route_a: str = ""  # 経路 A の中身：直接・踏み台の並び・使わない（理由つき）
    hostkey_note: str = ""  # 乗り込みではホストキーを確かめられないことの決まった文
    added: tuple[str, ...] = ()  # CommandPilot が足したもの（ユーザー・VRF・送り元）
    skipped: tuple[str, ...] = ()  # 付けなかった項目とその理由
    host_replaced: str = ""  # 行き先の名前を登録のホストに置き換えたとき、その中身の文（例「Ubuntu → 192.0.2.20」）。置き換えなければ空（REQ-88）


@dataclass(frozen=True)
class ApprovalQuestion:
    """承認の問い（ADR-0015 決定5）。承認の画面・CLI に出すものを全部含む。"""

    device: str
    hostname: str | None
    stage: str  # manual・semi_auto・auto
    stage_label: str
    unit_configured: str  # per_step・per_plan（設定の値）
    unit_effective: str  # いま使う単位（この依頼では per_step）
    unit_note: str  # 設定と実際が違うときの注記（同じなら空）
    commands: tuple[str, ...]  # 素のコマンド（まとまりは全部の行）
    send_texts: tuple[str, ...]  # 実際に送る文字（終わりの目印つき）
    lines: tuple[LineView, ...]
    need_reasons: tuple[str, ...]  # OK が要る理由
    heavy_read: bool = False  # 「重い」の印を出すか
    must_off: tuple[str, ...] = ()  # オフにしている必ず承認の項目の表示名
    batch: bool = False  # 続けて送るまとまりか
    # 確認の質問への答えの承認のとき（REQ-42）：どの質問（画面の最後の行）への答えか。``commands`` は元のコマンド、``reply`` は渡された答えの文字
    reply_to: str | None = None
    reply: str | None = None
    # ゲートが作る、承認に結び付けた中身の照合値（ADR-0015 決定5。作業記録の「承認を求めた」に書くのと同じ値）。画面は、見せた中身の照合値と
    # 答えを受けた時点のこの値が合うかで、答えを受けるか断るかを決める（REQ-45）。CLI・偽の口は見なくてよい。空は「渡されていない」
    binding_hash: str = ""
    # REQ-63：「常に承認」の申し出（条件を満たすときだけ。無ければ None）
    standing_offer: StandingOffer | None = None
    # REQ-63：AI 用のシェルの確かめが通らなかった・外へ出た、ときの理由（全部人の承認にした理由。無ければ空）
    ai_shell_note: str = ""
    # REQ-65：ほかの機器への乗り込みの承認のとき（無ければ None）
    hop: HopView | None = None
    # REQ-84：実際に送る文字の表示用のまとまり（``commands`` と同じ数。素のコマンドと同じなら「違う」にならず、足した終了マーカーは別に分かれる）。
    # ``send_texts`` は今のまま残す（CLI が使う）。承認の照合（札）の材料ではない
    send_views: tuple[SendView, ...] = ()
    # 承認が要る行（1 から）。承認の画面で、その行に印を付ける（表示だけ。承認の照合の材料ではない）
    need_lines: tuple[int, ...] = ()


@dataclass(frozen=True)
class SendUnknownQuestion:
    device: str
    command: str
    scene: str  # SEND_UNKNOWN_SCENES のどれか
    after_sent: bool = False  # 送った後、終わりを見る前に切れたか（REQ-42。真なら、送られてはいる）


# 比べる相手（登録のホスト名）の出どころ（REQ-80）。既定は機器一覧の登録。直接つないだシリアルでは、調査を始めたときのプロンプトの名前。
# 問いの文を決める印なので、重い部品を読まないこのファイルに置く（CLI の起動が端末の部品を読み込まないため）
ORIGIN_REGISTERED: Final = ""
ORIGIN_START_PROMPT: Final = "start_prompt"
_ORIGIN_LABELS: Final = {ORIGIN_REGISTERED: "機器一覧", ORIGIN_START_PROMPT: "調査を始めたときのプロンプト"}


def registered_label(origin: str = ORIGIN_REGISTERED) -> str:
    """比べる相手の出どころの呼び名（案内の文に使う）。知らない出どころは機器一覧。"""
    return _ORIGIN_LABELS.get(origin, _ORIGIN_LABELS[ORIGIN_REGISTERED])


@dataclass(frozen=True)
class TargetMismatchQuestion:
    device: str
    prompt_host: str | None  # プロンプトから読めたホスト名（読めなければ None）
    registered_host: str
    prompt_line: str
    registered_origin: str = ""  # 比べる相手の出どころ（REQ-80。空は機器一覧の登録。start_prompt は調査を始めたときのプロンプトの名前）


@dataclass(frozen=True)
class LongStallQuestion:
    device: str
    command: str
    stalled_seconds: float


@dataclass(frozen=True)
class HandoverQuestion:
    device: str
    kind: str  # HANDOVER_KINDS のどれか
    command: str | None = None
    detail: str = ""
    notes: tuple[str, ...] = field(default=())


class GatePort(Protocol):
    """送信ゲートが人に聞く口。5つの問い。どれも ``NoAnswer`` を返してよい。"""

    @property
    def interactive(self) -> bool:
        """人に聞けるか。"""
        ...

    def ask_approval(self, question: ApprovalQuestion) -> ApprovalChoice | NoAnswer:
        """承認を聞く。OK なら ``APPROVE``、断るなら ``DECLINE``。"""
        ...

    def ask_send_unknown(self, question: SendUnknownQuestion) -> SendUnknownChoice | NoAnswer:
        """「送られましたか？」を聞く。"""
        ...

    def ask_target_mismatch(self, question: TargetMismatchQuestion) -> TargetChoice | NoAnswer:
        """接続先が合わないことを知らせて、続けるかを聞く。"""
        ...

    def ask_long_stall(self, question: LongStallQuestion) -> StallChoice | NoAnswer:
        """長く止まっていることを知らせて、待つ・人が操作する・中止するを聞く。"""
        ...

    def hand_over(self, question: HandoverQuestion) -> HandoverAck | NoAnswer:
        """人に操作を渡す（パスワード・続きの入力・全画面など）。知らせを出すだけで、答えは要らない。"""
        ...
