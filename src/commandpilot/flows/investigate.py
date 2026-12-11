"""機器につないだまま AI が読み取りのコマンドを考えて打ち、結果を読んで報告を書く「調査の流れ」（ADR-0021 決定4・5。REQ-38）。

流れ：依頼の整理（intake）→ 基本情報（決まった手順。LLM を使わない）→ 繰り返し（次の一手 → 1つずつ「1手を実行」→ 出力の読み取り → 調査メモに足す）→ 報告の作成（report）。
**LLM が機器へ直接コマンドを打つことは無い。** 機器へ送るのは「1手を実行」（``tools/run_step.py``）を通る送信ゲートだけ。承認は、人に聞く口からだけ（流れ・引数・依頼のファイルから通す口は無い）。
LLM へ送るのは関所（``llm/gateway``）を通したものだけで、許可は機器のフォルダの許可（``FolderGrant``。ADR-0017）。

入口は ``run_investigate``：つないだ端末（``GateLink``）・人に聞く口・知らせの口・関所・作業記録・監査ログ・保護された設定の効く値を受け取る。
CLI（``cli/flow_cmd.py``）も、後の画面（REQ-45）も、同じ入口を呼ぶ。このファイルは画面も CLI も知らない。

止める条件（ADR-0021 決定4）
    ① 十分（次の一手が「十分」と言い、当たる完了の条件の番号つき）→ 報告へ
       ただし調査メモに番号付きの事実が1件も無いうちの「十分」は、調査1回につき1回だけ断って次の周へ進む（作業記録に sufficient_refused。REQ-56）。
       断った周も周の上限には数えるが、「新しい事実が出ない周」には数えない。「渡さなかった」のメモも事実1件に数える
    ② 2周続けて新しい事実が出ない ③ 同じコマンドは送る前に断り、その周の案が全部断られたら止める ④ 回数の上限（profiles の max_rounds）
    ⑤ トークンの上限（関所の上限。今ある上限の問いで聞く）
    ②〜⑤は人に「続ける／やめて報告する」を聞く（人がいなければ聞かずに「やめて報告する」＝終了コード3）。「続ける」なら、その数え方を0に戻す。
    同じ理由での計画のやり直しは1回まで（2回目は聞く）。ゲートが断った理由は、次の一手に返して考え直させる（同じコマンドの数には入れる）。

1手の結果の扱い
    終わった → 読み取りへ。想定外（終了コードの検査が外れた）→ 読み取りへ・残りを捨てて考え直す（調べるうえでの情報。終了コードは変えない。決定者の決定 2026-11-19）。ゲートが断った（終わらない・伏せ字の記号・見えない文字・人が断った など）→
    理由を知らせに入れて、残りを捨てて考え直す。変わった（プロンプトなど）→ 残りを捨てて考え直す。承認待ち → 止める（5）。人の判断が要る・人に渡した・長く止まった・中止・送れなかった → 止める（3）。
    送れたか不明 → 送り直さずに止める（1）。終わりが確かめられなかった → 止める（1）。続けて送るまとまりは、行ごとの結果と「送ったか」で判断する
    （送れたか不明の行が1つでもあれば、すぐ止める）。

LLM に渡す出力：秘密ファイルの印・パスワードの画面・フォルダの許可が無い、の結果は、出力の読み取りに渡さない（調査メモに「渡さなかった」と書く。新しい事実には数えない）。
渡すものは関所が伏せ字を当て、長いものは切る。基本情報は、全文に伏せ字を当ててから、1,000文字を超えたら先頭400＋（中略）＋末尾600に切る（切る前に、渡さないものを外す）。

終了コード（重なったら 130 → 2 → 5 → 1 → 3 → 4 → 0 の順）
    130 Ctrl+C（作業記録に中断を書いてから、KeyboardInterrupt を呼ぶ側へ戻す）。機器へは何も送らない
        画面の「中止」（``should_stop`` が真。REQ-45）も 130：作業記録に中断を書き、報告は作らず、``InvestigateOutcome``（end_kind=interrupted）を返す。
        送っている途中・結果を待っている途中では止めず、その1手の結果を受け取ってから止める。**その1手の出力は、出力の読み取り（LLM）に渡さない**
        （調査の段階の1手の結果を受け取った直後と、読み取りを呼ぶ直前に印を見る。送った行があれば作業記録に output_withheld〔理由：中止のため読み取りに渡さなかった〕を書き、
        1手の記録に「渡していない」の印を付ける。出力そのものは端末ログにある。調査メモには入らない。報告は作らない）。手動への切り替えも同じ印で、同じ扱い
    2   受け付けなかった（依頼の文が送れない形・秘密が残る など。何も送っていない）
    5   承認が要る行の手前で止めた（聞ける人がいない）
    1   報告を出さずに終えた（依頼の整理の失敗・作業記録が書けない など）／送れたか不明・終わりが確かめられなかったで止めた
        （調べるコマンドの失敗〔終了コードのエラー・機器のエラーの文〕は 1 にしない。1手の記録に「想定外の結果」として残る。決定者の決定 2026-11-19）
    3   上限・人の判断で止めた（報告は出す）
    4   一部が未実施のまま終わった（読み取りの失敗・事実が長すぎて入らなかった など）
    0   報告まで出せて、どれにも当たらない

乗り込める機器の一覧と依頼の機器（REQ-79。flows/hop_devices.py）：乗り込める呼び出し（``hop`` を渡された呼び出し）は、依頼の整理と次の一手に、乗り込める機器の一覧
（名前・機種・ホスト。今いる機器と、フォルダが LLM を許していない機器は入れない）を、部品を呼ぶたびに作り直して渡す（作業記録 hop_devices_sent。進み具合に「乗り込める機器：N 台を AI に伝えました」）。
依頼の整理が返した「調べる機器の名前」は、一覧の名前と突き合わせて決め（一覧に無ければ空。作業記録 intake_target_unknown）、次の一手へ「依頼の機器」として渡す。
依頼の機器が今の機器でないときは、今の機器の基本情報を最初には打たず（作業記録 device_info_deferred）、乗り込みでない調べるコマンドを初めて送る直前に、その時いる機器の基本情報を取る。
乗り込みの記録（どの道で・どの機器に入ったか・プロンプトの確かめ・戻ったか）は、報告の ``hops`` に入れる（根拠・コードの結論には入れない）。

作業記録（ADR-0022。書く文は伏せ字を通した後）
    request_received → device_info_collected → (part_called・part_answered は関所、ゲートの各出来事・read_judged) → plan_made → memo_added・output_withheld →
    human_asked・human_answered → flow_stopped（止めた理由）→ report_issued → task_finished。

AI の質問（REQ-73。ADR-0038。flows/ai_questions.py）：依頼の整理（調べる前）と次の一手（調べる途中）が、利用者に選択肢つきで聞ける。聞いたら答えを受けて同じ部品をやり直す
（1つの作業で3回まで。超えたら聞かずに進み、報告に「聞けなかった点」を入れる）。答えは「利用者の答え」の区切りで、以降の全部の部品（依頼の整理・次の一手・報告）に渡る。
答えを得られなかったとき（人がいない・読めない答え）は、調べる前なら機器へ何も送らず報告をコードが作って終了コード3、途中なら報告を作って3（止めた理由 ai_question）。
作業記録には human_asked・human_answered（種類 ai_question）と、聞かなかったことの ai_question_skipped を書く。答えを待つ間に中止したら、何も送らずに止める（130）。

会話・承認モードの読み直し・人の番（REQ-86。ADR-0042。どれも画面の AI の欄だけが渡す。渡さない呼び出しは、今までと全く同じ動き・同じ記録）：
- 会話：``DeviceInvestigateRequest.conversation``（前の作業から引き継ぐもの。``flows/conversation.py``）と ``conversation_id``。続けての質問は新しい作業で、前の事実を
  「［前の依頼］」の印つきで調査メモに入れる（新しい事実には数えない。LLM の生の履歴は積まない）。作業記録には、最初の行に会話の id・前の作業の ID・何番目か、
  intake_done（依頼の整理の結果）・device_info_text（基本情報の中身）・handoff_received（前の依頼から引き継いだ）・base_info_inherited（基本情報を打ち直さなかった）を書く
- 承認モード：``stage_reader`` を送信ゲートへ渡し、1つのコマンドの判定のたびに読み直す。変わったら approval_stage_changed を書き、進み具合に知らせる（出ている承認の画面は残る）
- 人の番：``human_turn``。human_turn_started → （待つ。上限に数えない）→ human_turn_ended（人が打ったコマンドを事実にした数）。中止・閉じたら human_turn_aborted を書いて中断で終える
"""

from __future__ import annotations

import re
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final

from pydantic import ValidationError

from commandpilot.flows import progress as pg
from commandpilot.flows.attachments.confirm import compute_destinations, default_raw
from commandpilot.flows.attachments.payload import ConfirmedAttachments
from commandpilot.flows.attachments.send import AttachmentSender
from commandpilot.flows.rag_search import RagPlan, RagSearcher
from commandpilot.flows.report_layout import steps_text as _steps_text
from commandpilot.parts.rag_search import BLOCK_REFERENCE_PREFIX
from commandpilot.flows.folder_permission import ProtectedFolderPermission
from commandpilot.flows.ai_questions import (
    STOPPED_NO_ANSWER_TEXT,
    UNANSWERED_BEFORE,
    UNANSWERED_DURING,
    AiQuestioner,
    Unanswered,
)
from commandpilot.flows.human import (
    ASK_BEFORE,
    ASK_DURING,
    CONTINUE_ALL_DUPLICATE,
    CONTINUE_NO_NEW_FACTS,
    CONTINUE_REPLAN_AGAIN,
    CONTINUE_ROUND_LIMIT,
    AskedQuestion,
    ContinueQuestion,
    HumanPort,
    LimitQuestion,
    NoHuman,
)
from commandpilot.flows import conversation as conv
from commandpilot.flows import human_hop as human_hop_module
from commandpilot.flows import human_turn as human_turn_module
from commandpilot.flows.hop_devices import HopDeviceList, build_hop_devices
from commandpilot.flows.hop_route import HopRoute, secrets_unavailable_text, skip_text
from commandpilot.flows.hop_support import HopSecretsUnavailable, HopSupport, OpenedDevice
from commandpilot.flows.hop_tab import TabEntry
from commandpilot.flows.llm_scope import LlmScope
from commandpilot.flows.read_judge_port import GatewayReadJudge
from commandpilot.flows.role_profiles import RoleRouter, dry_run_profile, effective_roles, product_part_names
from commandpilot.llm.gateway import (
    FolderGrant,
    Gateway,
    GatewayResult,
    LimitReached,
    NotSent,
    Failed,
    Preview,
    ProfileInfo,
    preview_request,
    reasons,
    task_totals,
)
from commandpilot.llm.gateway.reason_texts import reason_sentence
from commandpilot.llm.gateway.connect import traits_of
from commandpilot.llm.gateway.length import omission_marker
from commandpilot.parts.hop_list import HopDeviceItem
from commandpilot.parts.loader import LoadedPart, load_part_by_name, run_part
from commandpilot.parts.memo import (
    FactSource,
    InvestigationMemo,
    MemoError,
    MemoLimitExceeded,
    add_command,
    add_fact,
    set_device_info,
)
from commandpilot.parts.runtime import STOP_BAD_NUMBER, STOP_DRY_RUN, STOP_LIMIT, PartHalted
from commandpilot.parts.spec import PartError, PartPlaces
from commandpilot.profiles.loader import Profile, ProfileError, load_profile
from commandpilot.safety.classify import UNKNOWN_MANAGEMENT, ManagementPath, Rules, classify_batch
from commandpilot.safety.gate import llm_flag as llm_flag_module
from commandpilot.flows.llm_notice_texts import REFUSAL_TEXTS, WITHHELD_TEXTS
from commandpilot.safety.gate import approval as approval_module
from commandpilot.safety.gate import reasons as gate_reasons
from commandpilot.safety.gate import ai_shell as ai_shell_module
from commandpilot.safety.gate.ai_shell import AiShell
from commandpilot.safety.gate import hop as hop_module
from commandpilot.safety.gate.gate import SendGate
from commandpilot.safety.gate.hop import NO_LOGIN, HopEntered, HopFailed, HopSession, HopStatus
from commandpilot.safety.gate.hop_form import HopPlan, HopScope
from commandpilot.safety.gate import hop_form
from commandpilot.safety.gate.hop_route import ROUTE_IN_SESSION, ROUTE_TAB, SKIP_HUMAN, RouteInfo
from commandpilot.safety.gate.link import GateLink
from commandpilot.safety.gate.port import StopKind
from commandpilot.safety.gate.record import AuditSink
from commandpilot.safety.gate.result import GateStatus
from commandpilot.safety.gate.run_result import TICKET_SENT, TICKET_UNKNOWN, RunResult, RunStatus
from commandpilot.safety.gate.step import SendMode, Step
from commandpilot.safety.gate.waiting import WaitSettings
from commandpilot.safety.masking import mask_text
from commandpilot.safety.protected.guard import Effective
from commandpilot.flows.folder_permission import ProtectedFolderPermission
from commandpilot.settings.config import Config, LlmRoles
from commandpilot.settings.devices.model import Device, effective_hostname
from commandpilot.settings.llm_limits import input_limits_from_settings_file
from commandpilot.settings.llm_profiles import LlmProfilesError, load_profiles, profiles_path
from commandpilot.settings.paths import Locations
from commandpilot.tasks.record import TaskRecord, TaskRecordError
from commandpilot.tools.run_step import run_step

EXIT_OK: Final = 0
EXIT_FAILED: Final = 1
EXIT_REJECTED: Final = 2
EXIT_NEEDS_HUMAN: Final = 3
EXIT_INCOMPLETE: Final = 4
EXIT_AWAITING_APPROVAL: Final = 5
EXIT_INTERRUPTED: Final = 130

PART_INTAKE: Final = "intake"
PART_NEXT_STEP: Final = "next_step"
PART_READ_OUTPUT: Final = "read_output"
PART_REPORT: Final = "report"
PART_READ_JUDGE: Final = "read_judge"
PART_NAMES: Final = (PART_INTAKE, PART_NEXT_STEP, PART_READ_OUTPUT, PART_REPORT, PART_READ_JUDGE)

# 終了区分（end_kind）。--json と報告の文に出す
END_COMPLETED: Final = "completed"
END_INCOMPLETE: Final = "incomplete"
END_ANOMALY: Final = "anomaly"  # 今は出さない（調べるコマンドの失敗では 1 にしない。決定者の決定 2026-11-19）。画面の表示の表のために残す
END_NEEDS_HUMAN: Final = "needs_human"
END_AWAITING_APPROVAL: Final = "awaiting_approval"
END_SEND_UNKNOWN: Final = "send_unknown"
END_LIMIT: Final = "limit"
END_FAILED: Final = "failed"
END_REJECTED: Final = "rejected"
END_INTERRUPTED: Final = "interrupted"

# 止めた理由（作業記録の flow_stopped の reason。--json の stop_reason）
STOP_SUFFICIENT: Final = "sufficient"  # ① 十分
STOP_NO_NEW_FACTS: Final = "no_new_facts"  # ②
STOP_ALL_DUPLICATE: Final = "all_duplicate"  # ③
STOP_ROUND_LIMIT: Final = "round_limit"  # ④
STOP_LLM_LIMIT: Final = "llm_limit"  # ⑤
STOP_REPLAN_AGAIN: Final = "replan_again"
STOP_AWAITING_APPROVAL: Final = "awaiting_approval"
STOP_NEEDS_HUMAN: Final = "needs_human"
STOP_SEND_UNKNOWN: Final = "send_unknown"
STOP_UNCERTAIN: Final = "uncertain"
STOP_RECORD: Final = "task_record_error"
STOP_NUMBER: Final = "number_not_in_list"
STOP_INTERRUPTED: Final = "interrupted"
STOP_HOP_FAILED: Final = "hop_failed"  # 乗り込めなかった・戻れなかった（REQ-65）。人の判断が要る（3）
STOP_HOP_LOST: Final = "hop_lost"  # 経路 A で開いた新しいタブを見失った（人が閉じた・つながりが切れた。REQ-67）。人の判断が要る（3）
STOP_AI_QUESTION: Final = "ai_question"  # AI が聞いたが、答えを得られなかった（人がいない・読めない答え。REQ-73）。人の判断が要る（3）
STOP_NONE: Final = "completed"

REASON_INTAKE_FAILED: Final = "intake_failed"
REASON_PART_ERROR: Final = "part_error"
REASON_BAD_ASK: Final = "bad_ask"
REASON_REPORT_FAILED: Final = "report_failed"

NEW_FACT_STREAK: Final = 2  # 新しい事実が出ない周がこれだけ続いたら聞く（ADR-0021 決定4 ②）
BASE_INFO_LIMIT: Final = 1_000  # 基本情報の1項目の長さ（これを超えたら切る）
BASE_INFO_HEAD: Final = 400
BASE_INFO_TAIL: Final = 600
CHANGE_INTRO: Final = "この AI は調べるだけで、機器は何も変えていません。確かめた結果と、次にできることを示します。"
CHANGE_NOTICE: Final = "この AI は調べるだけで、変更はしません。確かめた結果と手順を示します"  # 変更の依頼と整理したときの、最初の進み具合の知らせ（REQ-83）
NO_FACTS_NOTICE: Final = "調査メモに番号付きの事実がまだありません。基本情報で見えたことを確かめるコマンドを打ってから判断してください（報告の根拠は、調査メモの事実からしか引けません）"
WITHHELD_FACT: Final = "（LLM に渡さない出力のため入れていません：{reason}）"
WITHHELD_BY_STOP: Final = "中止のため出力の解析に送信しなかった"
HUMAN_TURN_WITHHELD: Final = "コマンドを送った後に人の番に入ったため"  # 人の番に入る直前の手の出力を LLM に渡さない理由（REQ-86）
WITHHELD_NOTE: Final = "このコマンドの出力は（{reason}）のため LLM に渡さなかった"
BASE_INFO_SUMMARY: Final = "機器の基本情報"  # 基本情報のコマンドの、調査メモの要約
NEXT_STEP_RETRY: Final = "続きを調べ直す"
FACTS_OMITTED_NOTE: Final = "事実が20件を超えたため残りを省いた"  # 出力の読み取りの部品（parts/read_output）が、事実を切ったときに unknowns の最後に書く文（同じ文）

# 待てる上限と、(上限の窓の長さ（秒）、関所へ呼び直す間隔（秒）)。logs investigate と同じ
_WAIT_WINDOWS: Final[dict[str, tuple[int, int]]] = {
    reasons.LIMIT_PER_MINUTE: (60, 5),
    reasons.LIMIT_PER_HOUR: (3600, 30),
    reasons.LIMIT_PER_DAY: (86400, 30),
}
_FATAL_GATE_REASONS: Final = frozenset({gate_reasons.RECORD_UNWRITABLE, gate_reasons.AUDIT_UNWRITABLE, gate_reasons.UNKNOWN_DEVICE})
_SKIPPABLE_NOT_SENT: Final = frozenset({reasons.TOO_LONG, reasons.SECRET_REMAINS})
_SKIPPABLE_FAILED: Final = frozenset({reasons.SCHEMA_MISMATCH, reasons.BAD_RESPONSE, reasons.TRUNCATED})


# --- 結果の型 ---


@dataclass(frozen=True)
class DeviceInvestigateRequest:
    """機器につないだまま調べる依頼。profile_id は、機器のフォルダが許している LLM のプロファイルの ID。"""

    ask: str
    device: str
    profile_id: str
    origin: Mapping[str, Any] | None = None
    # REQ-72：人が確認の画面で確かめた資料（画面の AI の欄だけが渡す。CLI・実験室は None）。送る前の確認を経た中身だけを持つ
    attachments: ConfirmedAttachments | None = None
    # REQ-86：会話（画面の AI の欄だけが渡す。CLI・実験室は渡さない＝今までと全く同じ動き・同じ記録）。conversation は続けての質問が前の作業から引き継ぐもの、
    # conversation_id は作業をつなぐ会話の id（1つ目の依頼でも付ける。空なら記録に書かない。引き継ぎがあれば、その会話の id を使う）
    conversation: conv.Handoff | None = None
    conversation_id: str = ""


@dataclass(frozen=True)
class EvidenceItem:
    """根拠：調査メモの事実1件と、それを出したコマンド。"""

    fact_id: str
    command: str
    statement: str
    steps: tuple[int, ...] = ()  # この事実を出した手順の番号（進み具合の手順の番号。REQ-77。分からなければ空）


@dataclass(frozen=True)
class CriterionResult:
    id: str
    text: str
    satisfied: bool
    fact_ids: tuple[str, ...] = ()  # この条件の根拠にした事実の ID（REQ-77。報告の部品の版 5 が返す）
    steps: tuple[int, ...] = ()  # その事実を出した手順の番号（小さい順。REQ-77）
    value: str = ""  # 分かった値の要点（REQ-77。IP・版など）


HOP_ROUTE_NEW_TAB: Final = "tab"  # 登録の経路で新しいタブ（直接か踏み台）
HOP_ROUTE_REUSED: Final = "reused"  # 開いていたタブを使い回した
HOP_ROUTE_IN_SESSION: Final = "in_session"  # 今の機器から乗り込んだ
HOP_RETURNED: Final = "returned"
HOP_NOT_RETURNED: Final = "not_returned"  # 戻れなかった（行き先に乗り込んだまま）
HOP_LOST: Final = "lost"  # 経路 A で開いたタブを見失った
HOP_STILL_IN: Final = ""  # まだ乗り込んでいる（作業の終わりの前）

_PROMPT_TEXTS: Final = {
    "match": "プロンプトのホスト名が登録と一致",
    "unverified": "ホスト名が機器一覧に未登録のため、プロンプトは確かめていません",
    "mismatch_continued": "プロンプトのホスト名が登録と違いましたが、人が続けると答えました",
}
_RETURN_TEXTS: Final = {
    HOP_RETURNED: "元の機器に戻りました",
    HOP_NOT_RETURNED: "戻れませんでした（行き先に乗り込んだままです）",
    HOP_LOST: "行き先を見失いました（元の機器に戻っています）",
}


@dataclass
class HopFact:
    """乗り込みの事実1件（REQ-79。報告の「乗り込みの記録」・調査メモの「機器 X に乗り込みました」の文・``--json`` の ``hops``）。

    route：HOP_ROUTE_*。route_text：道の文（例「登録の経路で新しいタブ〈直接〉」「今の機器から乗り込み（人が選んだ）」）。prompt_check：プロンプトの確かめの結果
    （match・unverified・mismatch_continued）。returned：HOP_RETURNED などと、まだ乗り込んでいる間の空。
    """

    source: str
    dest: str
    route: str
    route_text: str
    prompt_check: str = ""
    returned: str = HOP_STILL_IN

    def prompt_text(self) -> str:
        return _PROMPT_TEXTS.get(self.prompt_check, "")

    def entered_text(self) -> str:
        """調査メモの文（頭は「機器 X に乗り込みました（元：Y」。道とプロンプトの確かめを続ける）。"""
        parts = [f"元：{self.source}", f"道：{self.route_text}"]
        if self.prompt_text():
            parts.append(self.prompt_text())
        return f"機器 {self.dest} に乗り込みました（{'。'.join(parts)}）"

    def line(self) -> str:
        """報告に出す1行。入った機器・道・プロンプトの確かめ・戻ったか。"""
        text = self.entered_text()
        tail = _RETURN_TEXTS.get(self.returned, "")
        return f"{text}。{tail}" if tail else text

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source, "dest": self.dest, "route": self.route, "route_text": self.route_text,
            "prompt_check": self.prompt_check, "returned": self.returned or "still_in",
        }


@dataclass(frozen=True)
class Report:
    """調査の報告。made_by は llm か code（上限・失敗のときはコードが調査メモから作る）。"""

    conclusion: str
    evidence: tuple[EvidenceItem, ...]
    criteria_results: tuple[CriterionResult, ...]
    unknowns: tuple[str, ...]
    next_steps: tuple[str, ...]
    task_id: str
    made_by: str
    stopped_by_limit: bool = False
    intro: str = ""  # 依頼が「変更」と整理されたときの、決まった文
    is_change: bool = False  # 依頼が「変更」と整理された（見出しを「次にできること」にし、コマンドを［端末に入れる］にできる。REQ-83）
    hops: tuple[HopFact, ...] = ()  # 乗り込みの記録（REQ-79。コードが作る。根拠とは別の欄。乗り込んでいなければ空）


@dataclass(frozen=True)
class StepRecord:
    """送った（送ろうとした）1手の記録。伏せ字の後。--json の「手ごとの結果」。"""

    number: int
    phase: str  # base_info・investigate
    command: str
    category: str = ""
    category_label: str = ""
    marks: tuple[str, ...] = ()
    opaque: bool = False
    llm_judgment: str = ""
    sent: str = pg.NOT_SENT
    result: str = pg.RESULT_NONE
    run_status: str = ""
    reason: str = ""
    withheld: bool = False
    standing: str = ""  # 「常に承認」に当たったときの文（REQ-63。当たらなければ空）

    def to_dict(self) -> dict[str, Any]:
        data = {
            "number": self.number,
            "phase": self.phase,
            "command": self.command,
            "category": self.category,
            "category_label": self.category_label,
            "marks": list(self.marks),
            "opaque": self.opaque,
            "llm_judgment": self.llm_judgment or None,
            "sent": self.sent,
            "result": self.result,
            "run_status": self.run_status,
            "reason": self.reason,
            "withheld": self.withheld,
        }
        if self.standing:
            data["standing"] = self.standing
        return data


@dataclass(frozen=True)
class InvestigateOutcome:
    exit_code: int
    reason: str  # 終わった理由の名前（stop_reason と同じ体系）
    end_kind: str
    device: str = ""
    report: Report | None = None
    steps: tuple[StepRecord, ...] = ()
    stop_reason: str = STOP_NONE
    stop_text: str = ""
    condition_ids: tuple[str, ...] = ()  # 「十分」で止めたとき、当たる完了の条件の ID
    detail: str | None = None  # 標準エラーの知らせ用。場所・理由だけで、機器の出力や応答の中身は入れない
    task_id: str | None = None
    profile: ProfileInfo | None = None
    calls: int = 0
    rounds: int = 0
    waited_seconds: int = 0
    notices: tuple[str, ...] = ()
    limit: LimitReached | None = None
    purpose: str = ""
    conditions: tuple[tuple[str, str], ...] = ()
    # REQ-73：答えを待っていた AI の問い（伏せ字の後。答えを得られずに止まったときだけ。呼ぶ側・人が読むための情報で、答える口ではない）
    ai_questions: tuple[AskedQuestion, ...] = ()
    ai_question_phase: str = ""  # before（調べる前）・during（調べる途中）。問いが無ければ空

    @property
    def ok(self) -> bool:
        return self.exit_code == EXIT_OK


@dataclass(frozen=True)
class IntakePreview:
    """``--dry-run`` で出す、依頼の整理に送る中身（伏せ字を当てた後）。"""

    prompt: str
    reply_schema: dict[str, Any] | None
    example_included: bool
    truncated_data: tuple[tuple[str, int], ...]
    profile_id: str = ""  # 依頼の整理に使うことに決まったプロファイル（役割の設定を当てた後。REQ-57）
    profile_name: str = ""


# --- 共通の補助 ---


def _standing_text(classification: Any, secrets: Sequence[str] = ()) -> str:
    """「常に承認」に当たった行の、進み具合・承認の印に出す文（フォルダと先頭の語の並び）。当たっていなければ空。"""
    standing = getattr(classification, "standing", None) if classification is not None else None
    if standing is None:
        return ""
    words = " ".join(standing.words) + (" …" if standing.rest else "")
    return _mask(f"許可リスト（フォルダ「{standing.folder}」）の「{words}」", secrets)


def _mask(text: str, secrets: Sequence[str] = ()) -> str:
    return mask_text(text, tuple(secrets)).text


def _mask_value(value: Any, secrets: Sequence[str]) -> Any:
    """作業記録に書く値の中の文字（値だけ）に伏せ字を当てる。"""
    if isinstance(value, str):
        return _mask(value, secrets)
    if isinstance(value, dict):
        return {key: _mask_value(item, secrets) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_mask_value(item, secrets) for item in value]
    return value


_CONTROL_CHARS = re.compile("[\\x00-\\x08\\x0a-\\x1f\\x7f-\\x9f\\u2028\\u2029]")  # タブを除く制御文字と行の区切り（人が打った行の確かめ）


def _always() -> bool:
    """いつも真（乗り込みのログインを、始める前に取り消すときの「中止の印」）。"""
    return True


def _normalize(text: str) -> str:
    """前後の空白をそろえた文（同じコマンド・同じ事実の見分け方。ADR-0021 の注記）。"""
    return " ".join(text.split())


def _question(purpose: str, condition_texts: Sequence[str], secrets: Sequence[str]) -> str:
    """出力の読み取りの「知りたいこと」。値（目的・条件）には、「目的：」「- 」を付ける前に伏せ字を当てる。"""
    lines = [f"目的：{_mask(purpose, secrets)}", "完了の条件："]
    lines.extend(f"- {_mask(text, secrets)}" for text in condition_texts)
    return "\n".join(lines)


def cut_for_memo(text: str, *, limit: int = BASE_INFO_LIMIT, head: int = BASE_INFO_HEAD, tail: int = BASE_INFO_TAIL) -> str:
    """基本情報の1項目の切り方：``limit`` 文字を超えたら、先頭 ``head``＋（中略：N行）＋末尾 ``tail``（行の区切りで切る。1行だけで長いときは途中で切る）。"""
    if len(text) <= limit:
        return text
    lines = text.splitlines(keepends=True)
    head_end = 0
    for line in lines:
        if head_end + len(line) > head:
            break
        head_end += len(line)
    if head_end == 0 and lines:
        head_end = min(head, len(lines[0]))
    tail_start = len(text)
    for line in reversed(lines):
        if len(text) - tail_start + len(line) > tail:
            break
        tail_start -= len(line)
    if tail_start == len(text) and lines:
        tail_start = len(text) - min(tail, len(lines[-1]))
    if tail_start <= head_end:
        return text
    omitted = len(text[head_end:tail_start].splitlines())
    first = text[:head_end]
    return first + ("" if first.endswith("\n") or not first else "\n") + omission_marker(omitted) + "\n" + text[tail_start:]


def _halt_kind(halted: PartHalted) -> str:
    """止まった部品の扱い。limit＝上限／unusable＝答えが使えない（その1回だけ飛ばせる）／fatal＝続けられない。"""
    if halted.reason == STOP_LIMIT:
        return "limit"
    if halted.reason == STOP_BAD_NUMBER:
        return "unusable"
    result = halted.result
    if isinstance(result, NotSent):
        return "unusable" if result.reason in _SKIPPABLE_NOT_SENT else "fatal"
    if isinstance(result, Failed):
        return "unusable" if result.reason in _SKIPPABLE_FAILED else "fatal"
    return "fatal"


def _halt_reason(halted: PartHalted) -> str:
    result = halted.result
    if isinstance(result, NotSent | Failed):
        return result.reason
    return halted.reason


def load_parts(places: PartPlaces | None = None) -> dict[str, LoadedPart]:
    """流れが使う部品を全部読む。決まりに合わなければ ``PartError``。"""
    found = places or PartPlaces()
    return {name: load_part_by_name(found, name) for name in PART_NAMES}


# --- dry-run ---


def dry_run_intake(
    request: DeviceInvestigateRequest,
    *,
    locations: Locations,
    places: PartPlaces | None = None,
    roles: LlmRoles | None = None,
    protected: Effective | None = None,
) -> IntakePreview | NotSent:
    """機器にも LLM にもつながず、依頼の整理に送る中身（伏せ字を当てた後）を作る。読むのはプロファイルの設定だけ（キーは読まない）。

    プロファイルが読めない・無いときは ``NotSent``（理由つき）。依頼の文が長すぎる・秘密が残るときも ``NotSent``。
    ``roles`` と ``protected`` を渡したときは、依頼の整理の部品に決まったプロファイルの形式で中身を作る（役割の設定を当てる。
    存在とフォルダの許可だけで決める。無い・許可が無いときは主のプロファイル。キーは読まない）。
    """
    parts = load_parts(places)
    try:
        profiles = load_profiles(profiles_path(locations))
    except LlmProfilesError as exc:
        return NotSent(reasons.PROFILES_INVALID, detail=str(exc))
    if profiles is None:
        return NotSent(reasons.PROFILES_MISSING)
    profile = profiles.get(request.profile_id)
    if profile is None:
        return NotSent(reasons.PROFILE_NOT_FOUND)
    if roles is not None and protected is not None:
        permission = ProtectedFolderPermission(protected)
        profile = dry_run_profile(
            effective_roles(roles, parts.keys()),
            part=PART_INTAKE,
            role=parts[PART_INTAKE].spec.model,
            main=profile,
            profiles=profiles,
            allows=lambda profile_id: permission.allows(request.device, profile_id),
        )
    typed_api = traits_of(profile.api_format).typed_api
    input_limits = input_limits_from_settings_file(locations, profile)  # 本物の送信と同じ1回の入力の上限（REQ-62）

    def preview(llm_request) -> Preview | NotSent:  # noqa: ANN001
        return preview_request(llm_request, typed_api=typed_api, limits=input_limits)

    part = parts[PART_INTAKE]
    value = part.input_model(user_text=request.ask, target_kind="device", targets=[request.device])
    result = run_part(part, value, preview)
    if isinstance(result, PartHalted) and result.reason == STOP_DRY_RUN and result.preview is not None:
        shown = result.preview
        return IntakePreview(
            shown.prompt, shown.reply_schema, shown.example_included, tuple((item.source, item.omitted_lines) for item in shown.truncated_data),
            profile.id, profile.name,
        )
    if isinstance(result, PartHalted) and isinstance(result.result, NotSent):
        return result.result
    raise PartError("dry-run で送る中身を作れませんでした")


# --- 入口 ---


def run_investigate(
    request: DeviceInvestigateRequest,
    *,
    link: GateLink,
    protected: Effective,
    config: Config,
    rules: Rules,
    profile: Profile,
    gateway: Gateway,
    task: TaskRecord,
    audit: AuditSink,
    human: HumanPort | None = None,
    progress: pg.ProgressSink | None = None,
    places: PartPlaces | None = None,
    management: ManagementPath = UNKNOWN_MANAGEMENT,
    known_secrets: Sequence[str] = (),
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
    notices: Sequence[str] = (),
    waiting: WaitSettings | None = None,
    should_stop: Callable[[], bool] | None = None,
    leftover_ai_shell: str | None = None,
    standing_reads: Callable[[str], Sequence[Any]] | None = None,
    hop: HopSupport | None = None,
    rag: RagPlan | None = None,
    stage_reader: Callable[[], Any] | None = None,
    human_turn: human_turn_module.HumanTurnPort | None = None,
) -> InvestigateOutcome:
    """つないだ端末で調べる。承認は ``human``（人に聞く口）からだけ。呼ぶ側が端末を閉じる（この関数は閉じない）。

    ``stage_reader``（REQ-86。画面の AI の欄だけが渡す）：今効いている承認モードを読み直す口。1つのコマンドの判定のたびに1回読み、次のコマンドの判定から新しいモードに従う
    （読めないときは、作業の始めの値と最後に読めた値のうち厳しいほう）。モードが変わったら、作業記録に「承認モードが変わった」を書き、進み具合に知らせる。
    渡さないとき（CLI・実験室）は、作業の始めの値のまま（今までと同じ）。承認を通す口ではない。

    ``human_turn``（REQ-86。画面の AI の欄だけが渡す）：［手動で操作］で作業を終わらせず「人の番」で待ち、［AI に戻す］で同じ作業を続けるための口（``flows/human_turn.py``）。
    流れが、今の中止を見る所（各手順の前・各周の頭など）で、押されていたら人の番に入って待つ。送っている途中の手順は、結果を受け取ってから入る（その出力は LLM に渡さない）。
    待つ時間は、どの上限にも数えない。戻すときに、人の番の間に打たれたコマンドと結果を、端末ログから読んで調査メモの事実にする。渡さないときの動きは今までと同じ。

    ``rag``（REQ-75。ADR-0039）：渡したときだけ、AI は依頼の整理・次の一手・報告の途中で、その機器のフォルダに結んだ案件の資料を自分で検索できる
    （``flows/rag_search.py``）。渡さないときは、検索の口を見せず、今までと全く同じに動く。

    ``hop``（REQ-65）：渡したときだけ、AI は機器一覧にある別の機器へ ssh・telnet で1段だけ乗り込める（承認・LLM の許可はフォルダの決まり）。
    渡さないときは、乗り込みを見ず、今までと全く同じに動く。

    ``gateway`` の ``folder_permission`` には ``ProtectedFolderPermission(protected)`` を渡しておく（``make_gateway_permission`` が作る）。
    KeyboardInterrupt は、作業記録に中断を書いてから、そのまま呼ぶ側へ戻す。

    leftover_ai_shell（REQ-63。画面のタブが覚えている）：前の作業が抜けられずに残した AI 用のシェルの乱数。standing_reads：機器名から「常に承認」の
    覚えた一覧を読み直す口（画面・CLI が、承認の画面で「常に承認」を押した後の保存を、次の1手から効かせるために渡す。無ければ渡された protected の効く値を使う）。

    ``should_stop``（REQ-45。画面の「中止」。別のスレッドが立てる印を見る）：渡したときだけ、基本情報・案の1手ごとの前・各周の頭・
    上限の枠が空くのを待つ間（1秒ごと）に呼び、真なら止める。**送っている途中・結果を待っている途中では止めない**（その1手の結果を
    受け取ってから止める。送れたか不明を作らない）。止めたときは、KeyboardInterrupt と同じ形（作業記録に「作業を終えた（130・中断）」、
    報告は作らない）で、``InvestigateOutcome`` を返す（例外にしない）。送った手の記録は結果に残す。渡さないときの動きは今までと同じ。
    """
    port: HumanPort = human if human is not None else NoHuman()
    sink: pg.ProgressSink = progress if progress is not None else pg.NoProgress()
    if not request.ask.strip():
        return InvestigateOutcome(EXIT_REJECTED, REASON_BAD_ASK, END_REJECTED, device=request.device, stop_reason=REASON_BAD_ASK,
                                  detail="依頼の文を入力してください")
    try:
        parts = load_parts(places)
    except PartError as exc:
        return InvestigateOutcome(EXIT_FAILED, REASON_PART_ERROR, END_FAILED, device=request.device, stop_reason=REASON_PART_ERROR, detail=str(exc))
    flow = _Flow(
        request, link, protected, config, rules, profile, gateway, task, audit, port, sink, parts, management, tuple(known_secrets), clock, sleep,
        tuple(notices), waiting, should_stop=should_stop, leftover_shell=leftover_ai_shell, standing_reads=standing_reads, hop=hop,
        rag_plan=rag, stage_reader=stage_reader, human_port=human_turn,
    )
    return flow.execute()


def make_gateway_permission(protected: Effective) -> ProtectedFolderPermission:
    """関所に差し込む、フォルダの許可の確かめ（保護された設定の今効いている値で引く）。"""
    return ProtectedFolderPermission(protected)


# --- 1手の結果の読み取り ---


@dataclass
class _StepResult:
    """1手（まとまり）の結果を、流れが使う形にしたもの。"""

    kind: str  # done・unexpected・refused・changed・stop・fatal
    sent: list[str] = field(default_factory=list)  # 実際に送った行（送れたか不明を含む）
    output: str = ""
    llm_allowed: bool = False
    llm_texts: tuple[str, ...] = ()  # 画面・作業記録に残す文（新しい言葉）
    llm_codes: tuple[str, ...] = ()  # LLM に渡さない理由の名前。LLM に届く文は WITHHELD_TEXTS から作る
    exit_code: int | None = None  # kind が stop・fatal のときの終了コード
    stop_reason: str = ""
    stop_text: str = ""
    notice: str = ""  # refused・unexpected・changed のとき、次の一手へ返す理由
    code: str = ""  # 理由の名前（考え直しの理由を数える鍵に使う）
    run: RunResult | None = None
    steps: tuple[int, ...] = ()  # 実際に送った手順の番号（REQ-77。報告の根拠の事実と手順の番号を結ぶ）


def _step_at(outcome: "_StepResult", index: int) -> int | None:
    """送った行の index 番目の手順の番号（送った行と手順の番号の数がそろわないときは None）。"""
    if len(outcome.steps) == len(outcome.sent) and 0 <= index < len(outcome.steps):
        return outcome.steps[index]
    return None


def _withheld_reason(outcome: "_StepResult") -> str:
    """LLM に渡さなかった理由の文（調査メモに入る＝LLM に届く。今の言葉のまま）。"""
    if outcome.llm_codes:
        return "・".join(WITHHELD_TEXTS.get(code, text) for code, text in zip(outcome.llm_codes, outcome.llm_texts))
    return "・".join(outcome.llm_texts) or "LLM に渡さない出力です"


@dataclass
class _HopFrame:
    """乗り込んでいる間だけ持つ、乗り込み元の「今いる機器」の一式（戻るときに元へ差し替える）。"""

    session: HopSession
    plan: HopPlan
    source_device: str
    source_rules: Rules
    source_gate: SendGate
    source_ai_shell: AiShell | None
    # REQ-67：経路の種類（tab：登録の経路で開いた新しい接続・in_session：今の機器から乗り込む）と、元のつなぎ・開けたもの・道の中身
    kind: str = ROUTE_IN_SESSION
    source_link: GateLink | None = None
    opened: OpenedDevice | None = None
    route: RouteInfo | None = None


@dataclass
class _Flow:
    request: DeviceInvestigateRequest
    link: GateLink
    protected: Effective
    config: Config
    rules: Rules
    profile: Profile
    gateway: Gateway
    task: TaskRecord
    audit: AuditSink
    human: HumanPort
    sink: pg.ProgressSink
    parts: dict[str, LoadedPart]
    management: ManagementPath
    secrets: tuple[str, ...]
    clock: Callable[[], float]
    sleep: Callable[[float], None]
    notices: tuple[str, ...]
    waiting: WaitSettings | None = None
    should_stop: Callable[[], bool] | None = None
    leftover_shell: str | None = None
    standing_reads: Callable[[str], Sequence[Any]] | None = None
    ai_shell: AiShell | None = None
    _ai_closed: bool = False
    memo: InvestigationMemo = field(default_factory=InvestigationMemo)
    purpose: str = ""
    conditions: list[tuple[str, str]] = field(default_factory=list)
    kind: str = "investigate"
    tried: set[str] = field(default_factory=set)
    skipped_pending: list[tuple[str, str]] = field(default_factory=list)  # 前の手で省いたコマンド（文・行き先の印つきの文）。次の一手へ知らせる（REQ-83）
    skip_streak: dict[str, int] = field(default_factory=dict)  # 省いたコマンドごとの、続けて省いた回数
    steps: list[StepRecord] = field(default_factory=list)
    unknowns: list[str] = field(default_factory=list)
    incomplete: bool = False
    stop: _StopInfo | None = None
    limit: LimitReached | None = None
    condition_ids: tuple[str, ...] = ()
    waited: float = 0.0
    profile_info: ProfileInfo | None = None
    rounds: int = 0
    base_infos: list[tuple[str, str]] = field(default_factory=list)
    replan_counts: dict[str, int] = field(default_factory=dict)
    gate: SendGate | None = None
    step_number: int = 0
    new_facts: int = 0  # 調査メモに足した「新しい事実」の数（重なる事実・「渡さなかった」の書き込みは数えない）
    sufficient_refused: bool = False  # 調査メモに事実が無いうちの「十分」を、すでに1回断ったか（断るのは調査1回につき1回まで）
    router: RoleRouter | None = None  # 部品が呼ぶたびに使うプロファイルを決める（REQ-57）。最初に使うときに作る
    hop: HopSupport | None = None  # REQ-65：渡されたときだけ、乗り込める
    current_device: str = ""  # 今いる機器（乗り込み中は行き先。無ければ依頼の機器）
    hop_frame: _HopFrame | None = None
    route_kind: str = ""  # 今の乗り込みの経路の種類（tab・in_session。道を選ぶ部品が無いときは空）
    hop_router: HopRoute | None = None  # REQ-67：道を選ぶ部品（開く口が渡されたときだけ。作業1つに1つ）
    hop_stuck: bool = False  # 戻れなかった（作業の終わりに、乗り込み元の AI 用のシェルへ exit を送らない）
    llm_scope: LlmScope | None = None
    judge: GatewayReadJudge | None = None
    attachment_sender: AttachmentSender | None = None  # 資料を載せる前の確かめ（REQ-72。作業1つに1つ。最初に使うときに作る）
    note_ids: tuple[str, ...] = ()  # 乗り込み・戻りの注記の事実の ID（報告の根拠・報告の部品へ渡すメモから外す。REQ-66）
    asker: AiQuestioner | None = None  # AI の質問の帳面と手順（REQ-73。作業1つに1つ。最初に使うときに作る）
    rag_plan: RagPlan | None = None  # 案件資料の検索の設定（REQ-75。入口が渡す。無ければ検索の口を見せない）
    searcher: RagSearcher | None = None  # 案件資料の検索の帳面と手順（作業1つに1つ。最初に使うときに作る）
    # REQ-79：乗り込める機器の一覧・依頼の機器・基本情報の後回し・乗り込みの記録
    intake_hop_list: HopDeviceList | None = None  # 依頼の整理に最後に渡した一覧（依頼の整理が返した機器の名前を突き合わせる相手）
    hop_devices_told: bool = False  # 進み具合に「乗り込める機器：N 台を AI に伝えました」を出したか（最初の1回だけ）
    target_device: str = ""  # 依頼の機器（一覧の名前。今の機器のことなら空）
    target_reached: bool = False  # 依頼の機器へ乗り込んだ（次の一手へ「依頼の機器」を渡すのをやめる）
    base_deferred: bool = False  # 今の機器の基本情報を、最初には打たずに後回しにしている（乗り込みでない調べるコマンドを初めて送る直前に取る）
    hop_facts: list[HopFact] = field(default_factory=list)  # 乗り込みの記録（乗り込めた順。戻ったときに直す）
    fact_steps: dict[str, tuple[int, ...]] = field(default_factory=dict)  # 事実の ID → その事実を出した手順の番号（REQ-77）
    # REQ-86：承認モードの読み直し・人の番・会話
    stage_reader: Callable[[], Any] | None = None  # 今の承認モードを読み直す口（画面の AI の欄だけが渡す。無ければ作業の始めの値のまま）
    human_port: human_turn_module.HumanTurnPort | None = None  # 人の番の口（画面の AI の欄だけが渡す）
    stage_seen: Any = None  # 作業の中で最後に知った承認モード（``ApprovalStage``）。変わったかの見分けと、状況の知らせに使う
    human_seconds: float = 0.0  # 人の番で待った時間の合計（どの上限にも数えない）
    inherit_omitted: int = 0  # 引き継ぎの事実のうち、調査メモの上限で入らなかった数
    command_reasons: dict[str, str] = field(default_factory=dict)  # 次の一手が返したコマンドごとの理由（調査メモの「手順N：要約」に使う）。鍵は「打ったコマンド」と同じ札（乗り込み中は「[行き先] コマンド」）をそろえた文
    fact_commands: dict[str, tuple[str, ...]] = field(default_factory=dict)  # 事実の ID → 根拠のコマンドの並び（まとめて送った手は1行ずつ。札つき・伏せ字の前）
    basis_ids: set[str] = field(default_factory=set)  # 報告の根拠にできる事実の ID（読み取りの事実・引き継いだ事実。注記・「渡さなかった」の印は入れない）
    conversation_id: str = ""  # 作業をつなぐ会話の id（無ければ会話の記録は書かない）

    def _asker(self) -> AiQuestioner:
        if self.asker is None:
            self.asker = AiQuestioner(
                human=self.human, mask=lambda text: _mask(text, self.secrets), record=self._record, notify=self._notify, check_stop=self._check_stop_only,
                human_turn=self._human_turn_if_requested,
            )
        return self.asker

    def _rag(self) -> RagSearcher:
        if self.searcher is None:
            self.searcher = RagSearcher(
                plan=self.rag_plan, mask=lambda text: _mask(text, self.secrets), record=self._record, notify=self._notify,
                check_stop=self._check_stop_only, stop_requested=self._stop_requested, audit=self.audit, task_id=self.task.task_id,
                raw_now=self._rag_raw_now,
            )
        return self.searcher

    def _rag_raw_now(self) -> bool:
        """検索した資料を原文で渡してよいか：その時点の3つの送り先（依頼の整理・次の一手・報告）が全部「機密情報を送付可能な LLM」のときだけ真
        （REQ-72 の添付の既定と同じ決め方。呼ぶたびに数え直す）。入口が判定の口を渡さなければ（CLI）常に偽。読めないときも偽（伏せる側）。"""
        plan = self.rag_plan
        if plan is None or plan.is_local is None:
            return False
        try:
            return default_raw(compute_destinations(self._router(), self.parts, self.gateway, plan.is_local))
        except Exception:  # noqa: BLE001 - 決められないときは伏せる側
            return False

    def _rag_guard(self, llm_request, profile_id: str):  # noqa: ANN001, ANN202
        """送る直前の最後の確かめ：原文の印の付いた案件資料の区切りを、「機密情報を送付可能な LLM」でない送り先へは送らない。"""
        plan = self.rag_plan
        raw_blocks = [
            block for block in getattr(llm_request, "data", ())
            if block.source.startswith(BLOCK_REFERENCE_PREFIX) and block.attachment is not None and block.attachment.raw
        ]
        if not raw_blocks:
            return None
        if plan is not None and plan.is_local is not None and plan.is_local(profile_id):
            return None
        self._record("rag_blocked", part=llm_request.part_name, reason="destination_not_local")
        return NotSent(reasons.ATTACHMENT_DESTINATION_CHANGED, profile=self.gateway.profile_info(profile_id))

    @property
    def cur(self) -> str:
        """今いる機器の名前（乗り込み中は行き先）。"""
        return self.current_device or self.request.device

    def _scope(self) -> LlmScope | None:
        """LLM へ送ってよい機器の範囲（乗り込める呼び出しだけ。乗り込んだ先の機器も許可を見る）。"""
        if self.hop is None:
            return None
        if self.llm_scope is None:
            self.llm_scope = LlmScope(self.request.device)
        return self.llm_scope

    def _grant(self, profile_id: str) -> FolderGrant:
        scope = self._scope()
        return scope.grant(profile_id) if scope is not None else FolderGrant(self.request.device, profile_id)

    def _tag(self, command: str) -> str:
        """乗り込み中に行き先で打ったコマンドは、「[<行き先>] <コマンド>」の形で覚える（重なりの確かめと調査メモの「打ったコマンド」）。元と同じコマンドを先でも打てる。"""
        return f"[{self.cur}] {command}" if self.hop_frame is not None else command

    def _router(self) -> RoleRouter:
        if self.router is None:
            roles = effective_roles(self.config.llm, {*self.parts, *product_part_names()})
            self.router = RoleRouter(
                gateway=self.gateway, device=self.request.device, main_id=self.request.profile_id, roles=roles,
                record=lambda event, fields: self._record(event, **fields), notify=self._notify, scope=self._scope(),
            )
        return self.router

    # --- 全体 ---

    def execute(self) -> InvestigateOutcome:
        try:
            return self._guarded()
        finally:
            self._close_ai_shell()  # 終わり方（報告・失敗・中止・上限）にかかわらず、最後に AI 用のシェルを閉じる（REQ-63）

    def _guarded(self) -> InvestigateOutcome:
        try:
            return self._flow()
        except KeyboardInterrupt:
            self._finish_quietly(EXIT_INTERRUPTED, STOP_INTERRUPTED)
            raise
        except _StopRequested:  # 画面の「中止」。KeyboardInterrupt と同じ形で作業記録に残し、結果として返す
            self._finish_quietly(EXIT_INTERRUPTED, STOP_INTERRUPTED)
            self._notify_state(refresh=True)
            return self._outcome(
                EXIT_INTERRUPTED, STOP_INTERRUPTED, END_INTERRUPTED, stop_reason=STOP_INTERRUPTED, stop_text="中止されました",
                detail="中止されました",
            )
        except (TaskRecordError, OSError) as exc:  # 作業記録が書けない。送れたか不明なので、成功として扱わない
            self._finish_quietly(EXIT_FAILED, STOP_RECORD)
            return self._outcome(
                EXIT_FAILED, STOP_RECORD, END_FAILED, detail=f"作業記録に書き込めませんでした（{type(exc).__name__}）", stop_reason=STOP_RECORD
            )

    def _flow(self) -> InvestigateOutcome:
        request = self.request
        extra: dict[str, Any] = dict(request.origin or {})
        handoff = request.conversation
        conversation_id = request.conversation_id or (handoff.conversation_id if handoff is not None else "")
        if conversation_id:  # REQ-86：作業をつなぐ会話の id・前の作業の ID・何番目の依頼か（無ければ今までと同じ記録）
            extra.update(conversation_id=conversation_id, turn=handoff.turn if handoff is not None else 1)
            if handoff is not None:
                extra["previous_task_id"] = handoff.previous_task_id
        self.conversation_id = conversation_id
        self._record(
            "request_received", ask=request.ask, device=request.device, profile_id=request.profile_id, profile=self.profile.name,
            batch_size=self.profile.batch_size, max_rounds=self.profile.max_rounds, **extra,
        )
        if request.attachments is not None and request.attachments.documents:
            # 資料を受けたこと（名前・SHA-256・文字数・原文か・画像を送るか）。パス・本文・画像は書かない
            self._record("attachments_received", **request.attachments.record_view())
        self._notify(pg.RequestProgress(ask=_mask(request.ask, self.secrets), device=request.device, profile=self.profile.name))
        self._notify_state()
        self._check_stop_only()  # 始める前の確かめの間に切断・中止が来ていた：LLM へ一度も送らずに終わる（REQ-93）

        # 依頼の整理
        self._rag().start()  # 検索の口を見せられるかの確かめ（結んだ案件・PartsPilot の CLI と操作・案件の一覧。検索しない呼び出しは何もしない）
        intake = self._asker().run(
            ASK_BEFORE,
            lambda answers, can_ask: self._rag().run(
                PART_INTAKE,
                lambda references, can_search: self._call(
                    PART_INTAKE,
                    self._input(
                        PART_INTAKE, user_text=request.ask, target_kind="device", targets=[request.device], user_answers=answers, can_ask=can_ask,
                        references=list(references), can_search=can_search, **self._hop_inputs(PART_INTAKE),
                        **({"previous_request": handoff.previous_request()} if handoff is not None and handoff.previous is not None else {}),
                    ),
                ),
            ),
        )
        if isinstance(intake, Unanswered):  # 聞いたが答えを得られなかった（REQ-73）。機器へは何も送らず、コードが報告を作って 3 で終える
            self.unknowns.append(UNANSWERED_BEFORE)
            self._set_stop(_StopInfo(EXIT_NEEDS_HUMAN, STOP_AI_QUESTION, STOPPED_NO_ANSWER_TEXT, "needs_human"))
            return self._finish_with_code_report(limit=False, lead="AI が依頼について質問しましたが、答えを得られなかったため、調べずに停止しました")
        if isinstance(intake, PartHalted):
            kind = _halt_kind(intake)
            reason = _halt_reason(intake)
            if kind == "limit":  # 依頼の整理の前に上限に来た。何も調べていない
                self.unknowns.append("依頼の整理の前に上限に達したため、機器を調査していません（完了条件も作成できていません）")
                return self._finish_with_code_report(limit=True)
            if isinstance(intake.result, NotSent) and reason in _SKIPPABLE_NOT_SENT:  # 依頼の文が送れない形。何も送っていない
                return self._fail(EXIT_REJECTED, reason, END_REJECTED)
            return self._fail(EXIT_FAILED, REASON_INTAKE_FAILED if kind == "unusable" else reason, END_FAILED, detail=reason)
        self.conditions = [(item.id, item.text) for item in intake.output.conditions]
        self.purpose = intake.output.purpose
        self.kind = intake.output.kind
        self.target_device = self._decide_target(intake.output.target_device)  # 依頼の機器（一覧の名前と突き合わせて決める。今の機器のことなら空。REQ-79）
        if self.conversation_id:  # REQ-86：次の続けての質問が前の依頼の要点を作れるように、整理の結果を残す（伏せ字は _record が当てる）
            self._record(conv.EVENT_INTAKE, purpose=self.purpose, kind=self.kind, conditions=[{"id": item_id, "text": text} for item_id, text in self.conditions])
        self._notify(
            pg.RequestProgress(
                ask=_mask(request.ask, self.secrets), device=request.device, profile=self.profile.name, kind=self.kind,
                purpose=_mask(self.purpose, self.secrets), conditions=tuple(_mask(text, self.secrets) for _id, text in self.conditions),
                notice=CHANGE_NOTICE if self.kind == "change" else "",
            )
        )

        # 送信ゲート（作業記録・監査ログ・判定役・必ず承認・段階を渡す）
        self.judge = GatewayReadJudge(
            self.parts[PART_READ_JUDGE], self.gateway, device=request.device, profile_id=request.profile_id, task=self.task,
            router=self._router(), scope=self._scope(), secrets=lambda: self.secrets,
        )
        self.current_device = request.device
        if self.hop is not None and (self.hop.find_open is not None or self.hop.open_new is not None or self.hop.in_session_only):
            self.hop_router = HopRoute(  # 道を選ぶ部品（REQ-67）。開く口を渡されない呼び出しは、今までと同じ（経路 B だけ）。人が「今の機器から乗り込む」を選んだときは、開く口が無くても作る（REQ-79）
                self.hop, self.protected.devices, origin=lambda: self.cur, on_dest=self._add_dest_secrets,
                should_cancel=self._stop_requested, on_wait=self._on_route_wait, in_session_only=self.hop.in_session_only,
            )
        self.ai_shell = self._make_ai_shell(self.leftover_shell)
        self.gate = self._new_gate(self.rules, self.ai_shell, destination=False)
        self._start_ai_shell()

        # 基本情報（LLM を使わない決まった手順）。依頼の機器が今の機器でないときは、最初には打たない（乗り込み先で取る。REQ-79）
        if self.target_device:
            self.base_deferred = True
            self._record("device_info_deferred", device=self.cur, target=self.target_device)
        elif handoff is not None and handoff.base_info and handoff.device == request.device:
            self._inherit_base_info(handoff)  # REQ-86：同じ機器への続けての質問は、基本情報のコマンドを打ち直さない
        else:
            done = self._collect_base_info()
            if done is not None:
                return done
        if handoff is not None:
            self._inherit(handoff)

        # 繰り返し
        question = _question(self.purpose, [text for _id, text in self.conditions], self.secrets)
        result = self._loop(question)
        if result is not None:
            return result
        return self._make_report()

    # --- AI 用のシェル（まっさらな sh。REQ-63） ---

    def _new_gate(self, rules: Rules, ai_shell: AiShell | None, *, destination: bool) -> SendGate:
        """送信ゲートを作る。乗り込める呼び出しでは、乗り込み元用（乗り込みの形の行を別の決まりで扱う）か行き先用（乗り込みの形の行を1段だけで止める）にする。"""
        scope = None
        if self.hop is not None:
            scope = HopScope(
                self.request.profile_id, self.hop.username_for, destination=destination,
                router=None if destination else self.hop_router,
            )
        return SendGate(
            rules=rules, protected=self.protected, config=self.config, human=_ObservedHuman(self.human, self),
            task_id=self.task.task_id, record=self.task, audit=self.audit, known_secrets=self.secrets, read_judge=self.judge,
            waiting=self.waiting, ai_shell=ai_shell, standing_reads=self.standing_reads, hop=scope,
            stage_reader=self.stage_reader, on_stage_change=self._on_stage_change if self.stage_reader is not None else None,
        )

    def _on_stage_change(self, before: Any, after: Any) -> None:
        """送信ゲートが、次のコマンドの判定のために承認モードを読み直して、前の判定と違う値だったとき（REQ-86）：作業記録に残し、会話の欄に知らせる。
        新しい値は、次のコマンドの判定から効く（出ている承認の画面はそのまま残る）。"""
        seen = self.stage_seen if self.stage_seen is not None else self.protected.approval_stage
        if after is seen:
            return
        self.stage_seen = after
        self._record("approval_stage_changed", before=seen.value, after=after.value, round=self.rounds)
        label = approval_module.STAGE_LABELS
        self._notify(pg.NoticeProgress(
            pg.NOTICE_STAGE_CHANGED,
            f"承認モードが「{label[seen]}」から「{label[after]}」に変わりました。次のコマンドから新しいモードで判定します",
            before=seen.value, after=after.value,
        ))
        self._notify_state()

    def _make_ai_shell(self, leftover: str | None = None) -> AiShell | None:
        """Linux の機器（実際に使うシェルの種類が bash・zsh・sh・busybox。その場で打つ接続は bash とみなす）のときだけ作る。ネットワーク機器（other）には当てない。"""
        if self.rules.os_kind != "linux":
            return None
        device = self.protected.devices.find_device(self.cur)
        inherit_env = load_rc = False
        hostname: str | None = None
        if device is not None:
            if not ai_shell_module.shell_applies(device):
                return None
            safety = self.protected.device(device)
            inherit_env, load_rc = bool(safety.ai_shell_inherit_env), bool(safety.ai_shell_load_rc)
            hostname = effective_hostname(device)
        comfort = self.config.comfort
        stall = comfort.stall_seconds_serial if self.link.kind == "serial" else comfort.stall_seconds
        return AiShell(
            self.link, record_sink=self.task, known_secrets=self.secrets, device=self.cur, hostname=hostname,
            inherit_env=inherit_env, load_rc=load_rc, stall_seconds=stall, waiting=self.waiting, leftover=leftover,
            on_change=self._notify_ai_shell,  # 作業の途中（外へ出た・立ち上げ直した）の様子も、帯へ知らせる
        )

    def _start_ai_shell(self) -> None:
        shell = self.ai_shell
        if shell is None:
            return
        report = shell.start()
        self._notify_ai_shell("start", report)

    def _close_ai_shell(self) -> None:
        self._leave_hop()  # 乗り込んでいたら、先に戻る（REQ-65）。戻ってから、元の AI 用のシェルを閉じる
        if self.hop_stuck:  # 戻れなかったとき：今いるのは行き先。乗り込み元の AI 用のシェルへ exit は送らない
            self._notify_source_shell_stuck()
            return
        shell = self.ai_shell
        if shell is None or self._ai_closed:
            return
        self._ai_closed = True
        try:
            report = shell.close()
        except Exception:  # 閉じる処理の失敗で、作業の結果を失わない（抜けられなかった扱い）
            shell.state.stuck = True
            report = replace(shell.report(), stuck=True, banner=ai_shell_module.BANNER_STUCK)
        self._notify_ai_shell("end", report)

    def _notify_source_shell_stuck(self) -> None:
        """乗り込み元の AI 用のシェル（まっさらな sh）が残っていることを、「抜けられなかった」として乱数つきで知らせる（画面が乱数を覚え、次の作業で入れ子の扱いにする。REQ-63）。"""
        frame = self.hop_frame
        shell = frame.source_ai_shell if frame is not None else None
        if shell is None or self._ai_closed or shell.state.nonce is None or not shell.state.inside:
            return
        self._ai_closed = True
        shell.state.stuck = True
        self._notify_ai_shell("end", replace(shell.report(), stuck=True, banner=ai_shell_module.BANNER_STUCK, nonce=shell.state.nonce))

    def _notify_ai_shell(self, phase: str, report: ai_shell_module.AiShellReport) -> None:
        count = 0
        device = self.protected.devices.find_device(self.cur)
        if device is not None and report.started and not report.load_rc:
            count = len(self.protected.device(device).always_approve)
        self._notify(
            pg.AiShellProgress(
                phase=phase, form=report.form, started=report.started, problem=_mask(report.problem or "", self.secrets), stuck=report.stuck,
                banner=report.banner or "", nonce=report.nonce or "", inherit_env=report.inherit_env, load_rc=report.load_rc,
                standing_count=count, log_paused=bool(report.log_paused),  # 端末ログの一時停止で確かめられなかった印（REQ-79）
            )
        )

    # --- ほかの機器への乗り込み（REQ-65。ADR-0035） ---

    def _hop_text(self) -> str:
        """次の一手に渡す「乗り込み」の区切りの文（コードが作る）。乗り込みを使えない呼び出しは空（区切りを付けない）。"""
        if self.hop is None:
            return ""
        frame = self.hop_frame
        if frame is None:
            return f"機器一覧にある別の機器へ1段だけ乗り込めます。今いる機器：{self.cur}"
        return f"乗り込み中：{frame.plan.dest}（元：{frame.source_device}）。ここからさらに乗り込むことはできません"

    # --- 乗り込める機器の一覧と依頼の機器（REQ-79） ---

    def _hop_list(self, part_name: str) -> HopDeviceList | None:
        """部品に渡す、乗り込める機器の一覧（呼ぶたびに作り直す）。乗り込みの道具が無い呼び出し・乗り込み中は None（一覧を作らない）。

        入れるのは、今いる機器を除き、フォルダが次の両方を許している機器だけ：主のプロファイル（送信ゲートが乗り込みを許す条件）と、その部品を実際に送るプロファイル
        （役割ごとの送り先を決める仕組みが、呼ぶ前に決めたもの。主と同じなら主だけ）。呼ぶ直前に決める処理は副作用が無く毎回同じ結果なので、実際に送る先と食い違わない。"""
        if self.hop is None or self.hop_frame is not None:
            return None
        permission = ProtectedFolderPermission(self.protected)
        main_id = self.request.profile_id
        called_id = main_id
        try:
            called_id = self._router().decide(part_name, self.parts[part_name].spec.model).called_id
        except Exception:  # noqa: BLE001 - 決められなければ主だけで確かめる（厳しい側ではなく、主の許可は必ず見る）
            called_id = main_id

        def allowed(device: Device) -> bool:
            if not permission.allows(device.name, main_id):
                return False
            return called_id == main_id or permission.allows(device.name, called_id)

        return build_hop_devices(self.protected.devices.devices, current=self.cur, ask=self.request.ask, allowed=allowed)

    def _hop_inputs(self, part_name: str) -> dict[str, Any]:
        """依頼の整理・次の一手の入力に足す、乗り込める機器の一覧（作業記録 hop_devices_sent・最初の1回だけ進み具合）。作れないときは何も足さない（今までと同じ入力）。"""
        listing = self._hop_list(part_name)
        if listing is None:
            return {}
        if part_name == PART_INTAKE:
            self.intake_hop_list = listing
        self._record("hop_devices_sent", part=part_name, count=len(listing.devices), omitted=listing.omitted, names=list(listing.names))
        if not self.hop_devices_told:
            self.hop_devices_told = True
            more = f"（ほかに {listing.omitted} 台は載せていません）" if listing.omitted else ""
            self._notify(pg.HopProgress("devices", self.cur, "", f"乗り込める機器：{len(listing.devices)} 台を AI に伝えました{more}"))
        return {"hop_devices": list(listing.devices), "hop_devices_omitted": listing.omitted}

    def _decide_target(self, raw: str) -> str:
        """依頼の整理が返した「調べる機器の名前」を、依頼の整理に渡した一覧の名前と突き合わせて決める。まず文字どおり、無ければ大文字・小文字を区別せず1台だけ一致するもの。
        一覧に無い名前（今の機器の名前を含む）は空として扱い、作業記録に intake_target_unknown を残す。"""
        name = (raw or "").strip()
        if not name:
            return ""
        listed = self.intake_hop_list.names if self.intake_hop_list is not None else ()
        if name in listed:
            return name
        folded = [item for item in listed if item.casefold() == name.casefold()]
        if len(folded) == 1:
            return folded[0]
        self._record("intake_target_unknown", target=name, listed=len(listed))
        return ""

    def _route_text(self, route: RouteInfo | None, *, tab: bool) -> tuple[str, str]:
        """乗り込みの道の文（調査メモ・報告に出す）。(HOP_ROUTE_*, 文)。登録の経路で届かず切り替えたときと、人が選んだときは、そのことも文に入れる。"""
        if tab:
            if route is not None and route.reused:
                return HOP_ROUTE_REUSED, "開いていたタブを使い回し"
            jumps = route.jump_hosts if route is not None else ()
            way = f"踏み台 {' → '.join(jumps)}" if jumps else "直接"
            return HOP_ROUTE_NEW_TAB, f"登録の経路で新しいタブ〈{way}〉"
        text = "今の機器から乗り込み"
        if route is not None:
            if route.chosen_by or route.skipped == SKIP_HUMAN:
                text += "（人が選んだ）"
            elif route.failure:
                text += f"（登録の経路で届かず切り替え：{route.failure_text or route.failure}）"
            elif route.skipped:
                text += f"（登録の経路は使いません：{skip_text(route.skipped)}）"
        return HOP_ROUTE_IN_SESSION, text

    def _add_hop_fact(self, plan: HopPlan, route: RouteInfo | None, *, tab: bool, prompt_check: str) -> HopFact:
        """乗り込めたときに、乗り込みの記録を1件作る（戻ったとき・見失ったときに直す）。"""
        kind, text = self._route_text(route, tab=tab)
        fact = HopFact(plan.source, plan.dest, kind, text, prompt_check=prompt_check)
        self.hop_facts.append(fact)
        if plan.dest == self.target_device:
            self.target_reached = True
        return fact

    def _mark_hop(self, how: str) -> None:
        """いちばん新しい乗り込みの記録に、戻った・戻れなかった・見失った、を入れる（まだ乗り込み中のものだけ）。"""
        if self.hop_facts and self.hop_facts[-1].returned == HOP_STILL_IN:
            self.hop_facts[-1].returned = how

    def _on_hop_status(self, status: HopStatus) -> None:
        banner = status.text if status.kind == "stuck" else ""  # 戻れなかったときの帯の文
        self._notify(pg.HopProgress(status.kind, status.source, status.dest, _mask(status.text, self.secrets), status.wait, banner, self.route_kind))

    def _add_dest_secrets(self, dest: Device) -> None:
        """行き先の認証情報の秘密を、伏せ字の一覧へ足す（REQ-66）。乗り込みに失敗しても一覧に残る（伏せ字が多くなるだけの側）。
        読めなければ ``HopSecretsUnavailable`` をそのまま出す（道を選ぶ部品は何も送らずに止め、経路 A の後なら呼ぶ側が止める）。"""
        if self.hop is not None:
            self.secrets = tuple(dict.fromkeys((*self.secrets, *self.hop.secrets_for(dest))))

    def _on_route_wait(self, text: str) -> None:
        """経路 A の新しいタブで、人の確認（知らないホストキー）を待っている：元のタブの AI の欄へ出す。"""
        self._notify(pg.HopProgress("hostkey", self.cur, "", _mask(text, self.secrets), route=ROUTE_TAB))

    def _note_fallback(self, plan: HopPlan, route: RouteInfo | None) -> None:
        """登録の経路では届かなかったので今の機器から乗り込む、という知らせ（AI の欄・CLI。AI への文には入れない）。"""
        if route is None or not route.failure:
            return
        text = f"登録の経路では届かなかったため、今の機器から乗り込みました（理由：{route.failure_text or route.failure}）"
        self._notify(pg.HopProgress("fallback", plan.source, plan.dest, _mask(text, self.secrets), route=ROUTE_IN_SESSION))

    def _after_hop_opened(self, run: RunResult, result: _StepResult) -> _StepResult:
        """経路 A（登録の経路で新しい接続を開けた）の後：プロンプトの名前の確かめ → 今いる機器を行き先に差し替える。合わなければ閉じて止める。
        AI から見て、経路 B と同じ（今の機器の印・機器名・分類の一覧・行き先用のゲート・Linux のまっさらな sh）。"""
        plan, support, route, opened = run.hop, self.hop, run.route, run.opened
        assert plan is not None and support is not None and self.gate is not None and route is not None and opened is not None
        dest = self.protected.devices.find_device(plan.dest)
        assert dest is not None
        try:
            self._add_dest_secrets(dest)
        except HopSecretsUnavailable:  # 伏せ字の一覧を作れない：新しい接続には何も送らずに閉じ（使い回したものは閉じない）、止める
            try:
                opened.close()
            except Exception:  # noqa: BLE001 - 閉じる処理の失敗は、止める理由を変えない
                pass
            text = secrets_unavailable_text(plan.dest)
            self._record("hop_secrets_unavailable", dest=plan.dest, route=ROUTE_TAB)
            return self._hop_stop(result, text, note=text)
        self.route_kind = ROUTE_TAB
        source_link = self.link
        tab = TabEntry(
            opened, plan=plan, source_link=source_link, dest_os=dest.platform, dest_hostname=effective_hostname(dest), route=route,
            record_sink=self.task, known_secrets=self.secrets, on_status=self._on_hop_status,
        )
        entered = tab.enter()
        if isinstance(entered, HopFailed):
            return self._hop_stop(result, f"{plan.dest} へ乗り込めませんでした：{entered.text}", note=entered.text)
        self._add_hop_fact(plan, route, tab=True, prompt_check=entered.target.status)
        dest_rules = support.rules_for(dest)
        if dest_rules is None:
            tab.leave()
            self._mark_hop(HOP_RETURNED)
            return self._hop_stop(result, f"{plan.dest} の機種に合うコマンドの分類の一覧を読めなかったため、戻りました", note="分類の一覧を読めません")
        frame = _HopFrame(tab, plan, self.cur, self.rules, self.gate, self.ai_shell, kind=ROUTE_TAB, source_link=source_link, opened=opened, route=route)
        self.hop_frame = frame
        self.current_device = dest.name
        self.rules = dest_rules
        self.link = opened.link  # 流れが使うつなぎも、新しい接続のものに替える（戻るときに元へ戻す）
        scope = self._scope()
        if scope is not None:
            scope.add(dest.name)
        self.ai_shell = self._make_ai_shell(None)
        self.gate = self._new_gate(dest_rules, self.ai_shell, destination=True)
        self._start_ai_shell()
        self._notify_state()
        result.notice = f"機器 {plan.dest} に乗り込みました（元：{plan.source}）。ここからさらに乗り込むことはできません。"
        return result

    def _after_hop_sent(self, run: RunResult, result: _StepResult) -> _StepResult:
        """乗り込みのコマンドが送られた後：ログイン → 行き先のプロンプトと接続先の確かめ → 今いる機器を行き先に差し替える。失敗したら元に戻って止める。"""
        plan = run.hop
        support = self.hop
        assert plan is not None and support is not None and self.gate is not None
        dest = self.protected.devices.find_device(plan.dest)
        assert dest is not None
        comfort = self.config.comfort
        stall = comfort.stall_seconds_serial if self.link.kind == "serial" else comfort.stall_seconds
        # 行き先の認証情報の秘密は、ログインの部品を作る前に伏せ字の一覧へ足す（ログインのやり取りの知らせ・記録にも伏せ字を当てるため。REQ-66）。
        # 乗り込みに失敗しても一覧に残る（伏せ字が多くなるだけの側）
        # 読めないとき（HopSecretsUnavailable）は、ログインせずに乗り込みのコマンドを取り消して（Ctrl+C）元へ戻り、止める
        # （乗り込みのコマンドはもう送ってある。行き先のパスワードが伏せ字の一覧に入らないまま、行き先の出力を LLM へ送らないため）
        try:
            self.secrets = tuple(dict.fromkeys((*self.secrets, *support.secrets_for(dest))))
            secrets_ok = True
        except HopSecretsUnavailable:
            secrets_ok = False
            self._record("hop_secrets_unavailable", dest=plan.dest, route=ROUTE_IN_SESSION)
        route = run.route
        self.route_kind = ROUTE_IN_SESSION if route is not None else ""
        if secrets_ok:
            self._note_fallback(plan, route)
        session = HopSession(
            self.link, plan=plan, source_os=self.rules.os_kind, dest_os=dest.platform,
            dest_hostname=effective_hostname(dest), login=support.login_for(dest) if secrets_ok else NO_LOGIN, can_type=support.can_type,
            record_sink=self.task, known_secrets=self.secrets, waiting=self.waiting, stall_seconds=stall,
            should_cancel=self._stop_requested if secrets_ok else _always, on_status=self._on_hop_status, extra_passwords=tuple(comfort.password_prompts),
            route=route.fields() if route is not None else None,
        )
        entered = session.enter()
        if not secrets_ok:
            text = secrets_unavailable_text(plan.dest)
            if isinstance(entered, HopFailed):
                if entered.banner:
                    self._notify(pg.HopProgress("midway", plan.source, plan.dest, banner=_mask(entered.banner, self.secrets)))
                return self._hop_stop(result, text, note=text)
            if not session.leave().ok:  # 取り消す前に行き先のプロンプトが出ていた（ログインが要らない形）：何も打たずに戻る
                self.hop_stuck = True
            return self._hop_stop(result, text, note=text)
        if isinstance(entered, HopFailed):
            if entered.banner:
                self._notify(pg.HopProgress("midway", plan.source, plan.dest, banner=_mask(entered.banner, self.secrets)))
            return self._hop_stop(result, f"{plan.dest} へ乗り込めませんでした：{entered.text}", note=entered.text)
        assert isinstance(entered, HopEntered)
        self._add_hop_fact(plan, route, tab=False, prompt_check=entered.target.status)
        dest_rules = support.rules_for(dest)
        if dest_rules is None:
            session.leave()
            self._mark_hop(HOP_RETURNED)
            return self._hop_stop(result, f"{plan.dest} の機種に合うコマンドの分類の一覧を読めなかったため、戻りました", note="分類の一覧を読めません")
        frame = _HopFrame(session, plan, self.cur, self.rules, self.gate, self.ai_shell)
        self.hop_frame = frame
        self.current_device = dest.name
        self.rules = dest_rules
        scope = self._scope()
        if scope is not None:
            scope.add(dest.name)  # 乗り込んだ後は、元と先のフォルダ全部が許すプロファイルにだけ LLM へ送る
        self.ai_shell = self._make_ai_shell(None)  # 行き先が Linux なら、行き先のフォルダの設定でまっさらな sh を立ち上げて確かめる
        self.gate = self._new_gate(dest_rules, self.ai_shell, destination=True)
        self._start_ai_shell()
        self._notify_state()
        result.notice = f"機器 {plan.dest} に乗り込みました（元：{plan.source}）。ここからさらに乗り込むことはできません。"
        return result

    def _hop_stop(self, result: _StepResult, text: str, *, note: str) -> _StepResult:
        """乗り込めなかった：元に戻っている（か、帯で人に任せた）。作業は止める（人の判断が要る＝3）。"""
        return _StepResult(
            "stop", sent=result.sent, exit_code=EXIT_NEEDS_HUMAN, stop_reason=STOP_HOP_FAILED, stop_text=text, code=STOP_HOP_FAILED,
            notice=note, run=result.run,
        )

    def _leave_hop(self) -> bool:
        """乗り込んでいたら戻る（行き先の AI 用のシェルを閉じてから、決まった文で戻る）。戻れたら真（乗り込んでいなければ何もせず真）。
        戻れなかったら、帯に「<行き先> に乗り込んだままです。exit で戻ります」を出し、偽。"""
        frame = self.hop_frame
        if frame is None:
            return True
        if self.hop_stuck:
            return False
        plan = frame.plan
        stuck = False
        shell = self.ai_shell
        tab = frame.kind == ROUTE_TAB
        if shell is not None and not (tab and frame.opened is not None and frame.opened.lost()):  # 見失った新しいタブには、閉じる文を送らない
            try:
                report = shell.close()
                stuck = report.stuck
                if not stuck:
                    self._notify_ai_shell("end", report)  # 行き先の AI 用のシェルを閉じた：画面の帯から、行き先のシェルの様子を消す
            except Exception:  # noqa: BLE001 - 閉じる処理の失敗は、抜けられなかった扱い
                stuck = True
        if tab and frame.opened is not None:
            # 経路 A：AI 用のシェルを抜けられなくても、元の機器はそのままなので元に戻る。抜けられなかったことは、新しいタブの帯に出す（乱数は元のタブへ知らせない）
            if stuck:
                try:
                    frame.opened.notice_stuck(ai_shell_module.BANNER_STUCK)
                except Exception:  # noqa: BLE001 - 帯の表示の失敗で、戻ることを止めない
                    pass
            frame.session.leave(reason="ai_shell_stuck" if stuck else "")  # type: ignore[call-arg]  # TabEntry：何も送らず、AI の番と帯を返す
            self._restore_frame(frame)
            return True
        left = None if stuck else frame.session.leave()
        if left is None or not left.ok:
            self.hop_stuck = True
            self._mark_hop(HOP_NOT_RETURNED)
            if left is None:  # 行き先の AI 用のシェルを抜けられなかった：乗り込みの exit は送っていない（戻る部品は呼ばない）。出来事と帯は、ここで出す
                banner = hop_module.stuck_banner(plan.dest)
                self._record("hop_left", source=plan.source, dest=plan.dest, ok=False, reason="ai_shell_stuck", sent=False)
                self._notify(pg.HopProgress("stuck", plan.source, plan.dest, banner=banner, text=banner))
            return False
        self._restore_frame(frame)
        return True

    def _restore_frame(self, frame: _HopFrame, how: str = HOP_RETURNED) -> None:
        """今いる機器の一式を、乗り込み元へ戻す（戻ったとき・見失ったとき）。乗り込みの記録に、戻った（か見失った）ことを入れる。"""
        self._mark_hop(how)
        self.hop_frame = None
        self.route_kind = ""
        self.current_device = frame.source_device
        self.rules = frame.source_rules
        self.gate = frame.source_gate
        self.ai_shell = frame.source_ai_shell
        if frame.source_link is not None:
            self.link = frame.source_link
        self._notify_state()

    def _lost_text(self, frame: _HopFrame) -> str:
        return (
            f"{frame.plan.dest} を見失いました（AI が開いたタブが閉じられたか、接続が切れました）。作業を止めました。"
            f"元の機器 {frame.source_device} に戻っています"
        )

    def _check_lost(self) -> _StepResult | None:
        """経路 A で開いた接続を見失っていたら、何も送らずに元の一式へ戻して、止める結果を返す（人の判断が要る＝3）。見失っていなければ None。"""
        frame = self.hop_frame
        if frame is None or frame.kind != ROUTE_TAB or frame.opened is None or not frame.opened.lost():
            return None
        text = self._lost_text(frame)
        frame.session.lost()  # type: ignore[attr-defined]  # TabEntry：作業記録・帯の知らせ
        self._restore_frame(frame, HOP_LOST)
        self._notify(pg.HopProgress("lost", frame.plan.source, frame.plan.dest, _mask(text, self.secrets), route=ROUTE_TAB))
        return _StepResult("stop", exit_code=EXIT_NEEDS_HUMAN, stop_reason=STOP_HOP_LOST, stop_text=text, code=STOP_HOP_LOST, notice=text)

    # --- 基本情報 ---

    def _collect_base_info(self) -> InvestigateOutcome | None:
        self._run_base_info(self.profile.base_info)
        if self.stop is not None and self.stop.kind == "fatal":
            return self._fail(self.stop.exit_code, self.stop.reason, END_FAILED, detail=self.stop.text)
        self._set_base_info()
        self._record("device_info_collected", items=[{"key": key, "chars": len(value)} for key, value in self.base_infos])
        if self.conversation_id:  # REQ-86：続けての質問が打ち直さずに使えるように、基本情報の中身を残す（伏せ字は _record が当てる）
            self._record(conv.EVENT_BASE_INFO, items=[{"key": key, "text": value} for key, value in self.base_infos])
        return None

    def _inherit_base_info(self, handoff: conv.Handoff) -> None:
        """前の依頼の基本情報を、そのまま調査メモに入れる（基本情報のコマンドは打たない）。記録に「基本情報を引き継いだ」を残し、次の続けての質問のために中身も残す。"""
        self.base_infos = [(key, text) for key, text in handoff.base_info]
        self._set_base_info()
        self._record(conv.EVENT_BASE_INHERITED, items=[{"key": key, "chars": len(value)} for key, value in self.base_infos], previous_task_id=handoff.previous_task_id)
        self._record(conv.EVENT_BASE_INFO, items=[{"key": key, "text": value} for key, value in self.base_infos])

    def _inherit(self, handoff: conv.Handoff) -> None:
        """前の依頼から引き継ぐ事実を、調査メモに入れる（出元のコマンドの前に「［前の依頼］」の印。新しい事実には数えない。LLM の生の履歴は積まない）。
        引き継がなかった・送れたか不明の注記は、報告の根拠にしない注記の事実として入れる。記録に「前の依頼から引き継いだ」の行を書く。"""
        self._record(
            conv.EVENT_HANDOFF, previous_task_id=handoff.previous_task_id, turn=handoff.turn, facts=len(handoff.facts), omitted=handoff.omitted,
            excluded=handoff.excluded, devices=list(handoff.devices),
            condition_ids=[item.id for item in (handoff.previous.conditions if handoff.previous is not None else ())],
            unknown_commands=len(handoff.unknown_commands),
        )
        added: list[str] = []
        repeated = 0
        for fact in handoff.facts:
            if self._has_fact(fact.statement):
                repeated += 1  # 同じ文の事実がもうある（重ねて足さない。中身は入っている）
                continue
            fact_id = self._add_fact(fact.statement, fact.command, counts=False, inherited=True)
            if fact_id is not None:
                added.append(fact_id)
        for note in handoff.notes:
            self._add_fact(note, f"{conv.MARK_PREVIOUS} （引き継ぎの注記）", counts=False, note=True, inherited=True)
        # 実際に調査メモに残った数で知らせる（足した後に、上限で古い事実として省かれた分も「引き継いでいない」に数える。同じ文の重なりは、どちらにも数えない）
        present = {fact.id for fact in self.memo.facts}
        kept = sum(1 for fact_id in added if fact_id in present)
        not_in_memo = len(handoff.facts) - kept - repeated
        if not_in_memo:
            self._record("handoff_memo_full", omitted=not_in_memo)
        omitted = handoff.omitted + not_in_memo
        self._notify(pg.NoticeProgress(
            pg.NOTICE_CONVERSATION,
            f"前の依頼から事実 {kept} 件を引き継ぎました" + (f"（上限のため {omitted} 件は引き継いでいません）" if omitted else ""),
        ))

    def _run_base_info(self, commands: Sequence[str]) -> None:
        """基本情報のコマンドを、今いる機器へ1つずつ送る（決まった手順。LLM を使わない）。止まる結果は _set_stop で残す。調査メモの札は、乗り込み中なら「[機器名] コマンド」。"""
        for command in commands:
            outcome = self._send([command], phase="base_info", batch=False)
            for index, sent in enumerate(outcome.sent):
                try:
                    self.memo = add_command(self.memo, _mask(sent, self.secrets) or sent, step=_step_at(outcome, index), summary=BASE_INFO_SUMMARY)
                except (MemoError, MemoLimitExceeded):
                    pass
            if outcome.kind in ("stop", "fatal"):
                self._set_stop(outcome)
                break
            if outcome.kind != "done":
                # 基本情報の手順で断られた・想定外・変わった：入れずに、わからなかったこととして残す（決まった手順なので、考え直しは無い）
                self.incomplete = True
                self.unknowns.append(f"基本情報のコマンド「{_mask(command, self.secrets)}」は実行できませんでした：{_mask(outcome.notice, self.secrets)}")
                if outcome.kind == "fatal":
                    break
                continue
            self.base_infos.append((self._tag(command), self._base_info_text(command, outcome)))

    def _base_info_deferred(self, commands: list[str]) -> _StepResult | None:
        """後回しにした基本情報を、乗り込みでない調べるコマンドを初めて送る直前に、そのとき今いる機器から取る（REQ-79）。コマンドは、その機器の機種の決まった一覧
        （profiles/<機種>.toml）から読み、その機器のゲートを通して送る。乗り込みの形のコマンドの前では取らない（乗り込み先で取る）。止まったときは、止める結果を返す。"""
        if not self.base_deferred:
            return None
        if any(hop_form.is_hop_form(command, self.rules.os_kind) for command in commands):
            return None
        self.base_deferred = False
        device = self.protected.devices.find_device(self.cur)
        base = self.profile.base_info  # 依頼の機器（元の機器）のままなら、この作業の流れの設定。乗り込んだ先は、その機器の機種の決まった一覧
        if self.hop_frame is not None and device is not None:
            try:
                base = load_profile(device.platform).base_info
            except ProfileError:
                base = ()
                self.incomplete = True
                self.unknowns.append(f"機器 {self.cur} の基本情報のコマンドの一覧を読めなかったため、基本情報を取っていません")
        self._run_base_info(base)
        if self.stop is None:
            self._set_base_info()
            self._record("device_info_collected", device=self.cur, items=[{"key": key, "chars": len(value)} for key, value in self.base_infos])
            return None
        stop = self.stop
        return _StepResult("fatal" if stop.kind == "fatal" else "stop", exit_code=stop.exit_code, stop_reason=stop.reason, stop_text=stop.text, code=stop.reason)

    def _base_info_text(self, command: str, outcome: _StepResult) -> str:
        if not outcome.llm_allowed:
            reason = _withheld_reason(outcome)
            self._record("output_withheld", command=_mask(command, self.secrets), reasons=list(outcome.llm_texts), phase="base_info")
            self._mark_withheld(command)
            return WITHHELD_FACT.format(reason=_mask(reason, self.secrets))
        return cut_for_memo(_mask(outcome.output, self.secrets))  # 全文に伏せ字を当ててから切る

    def _set_base_info(self) -> None:
        items = list(self.base_infos)
        while True:
            try:
                self.memo = set_device_info(self.memo, items)
                return
            except MemoLimitExceeded:  # 基本情報だけで上限を超える：いちばん長い値を半分にして、入るまで繰り返す
                longest = max(range(len(items)), key=lambda i: len(items[i][1]))
                key, value = items[longest]
                if len(value) <= 40:
                    items.pop(longest)
                else:
                    items[longest] = (key, value[: len(value) // 2] + "…")
                self.incomplete = True
                note = "基本情報が長いため、一部を切り詰めました"
                if note not in self.unknowns:
                    self.unknowns.append(note)
                if not items:
                    return

    # --- 繰り返し ---

    def _loop(self, question: str) -> InvestigateOutcome | None:
        profile = self.profile
        in_cycle = 0  # 「続ける」と答えてから（最初から）の周の数
        idle = 0  # 新しい事実が出なかった周が続いた数
        notice = ""
        while self.stop is None:
            self._check_stop()
            if in_cycle >= profile.max_rounds:
                if not self._ask_continue(CONTINUE_ROUND_LIMIT, f"回数の上限（{profile.max_rounds} ラウンド）に達しました", STOP_ROUND_LIMIT):
                    break
                in_cycle = 0
                idle = 0
            self.rounds += 1
            in_cycle += 1
            plan = self._plan(notice)
            notice = ""
            if isinstance(plan, _Halt):
                if plan.outcome is not None:
                    return plan.outcome
                break
            if plan.unusable:
                notice = "前の答えが決まった形になりませんでした。決まった形で答えてください。"
                continue
            notice = " ".join(plan.rejected)  # 案から外した理由（改行を含むコマンドなど）を、次の一手に返す
            if plan.sufficient and not self._has_basis_fact() and not self.sufficient_refused:
                # 調査メモに番号付きの事実が1つも無いうちの「十分」は、1回だけ断る（報告の根拠は事実からしか引けない）。基本情報は事実に入らない
                self.sufficient_refused = True
                self._record("sufficient_refused", round=self.rounds, reason="no_facts", condition_ids=list(plan.condition_ids))
                notice = NO_FACTS_NOTICE + ("\n" + notice if notice else "")
                self._notify_state()
                continue
            if plan.sufficient:
                self.condition_ids = tuple(plan.condition_ids)
                self._set_stop(_StopInfo(EXIT_OK, STOP_SUFFICIENT, "AI が調査を十分と判断しました", "sufficient"))
                break
            if plan.leave:  # 乗り込み先から戻る：その答えのコマンドは送らずに戻り、考え直させる（REQ-65）
                if self.hop_frame is None:
                    notice = "乗り込んでいないので戻れません"
                    self._notify_state()
                    continue
                frame = self.hop_frame
                if not self._leave_hop():
                    self._set_stop(_StopInfo(EXIT_NEEDS_HUMAN, STOP_HOP_FAILED, f"{frame.plan.dest} から戻れませんでした（{hop_module.stuck_banner(frame.plan.dest)}）", "needs_human"))
                    break
                self._add_fact(f"機器 {frame.plan.source} に戻りました", f"[{frame.plan.dest}] exit", counts=False, note=True)
                self._notify_state()
                continue
            # 鍵は「打ったコマンド」と同じ札にそろえる（乗り込み中は「[行き先] コマンド」で引くため。素のコマンドで覚えると要約が空になる）
            self.command_reasons.update({_normalize(self._tag(item.command.strip())): str(getattr(item, "reason", "") or "") for item in plan.commands})
            commands, duplicates = self._without_tried(plan.commands)
            if not commands:
                if duplicates:
                    text = "そのラウンドの案がすべて、すでに実行したコマンドと同じでした"
                    if not self._ask_continue(CONTINUE_ALL_DUPLICATE, text, STOP_ALL_DUPLICATE):
                        break
                    idle = 0
                    continue
                again = self._replan_again("empty_plan", "次のコマンドの選定でコマンドが1つも出力されませんでした")
                if again is False:
                    break
                notice = "コマンドの案が1つもありませんでした。読み取りのコマンドを挙げてください。"
                continue
            facts_before = self.new_facts
            # 案を1つずつ送る（続けて送るまとまりは1手にまとめる）。1手ごとに、結果を読み取りに渡して調査メモに足し、想定外・断られた・変わったなら残りを捨てる
            together = plan.send_together and len(commands) > 1
            groups = [commands] if together else [[command] for command in commands]
            for index, group in enumerate(groups):
                outcome = self._send(group, phase="investigate", batch=together)
                if outcome.kind in ("stop", "fatal"):
                    self._set_stop(outcome)
                self._read_if_any(question, outcome)
                if self.stop is not None:
                    break
                if outcome.kind == "done":
                    continue
                rest = [command for later in groups[index + 1 :] for command in later]
                dropped = f"残りの案「{'」「'.join(rest)}」は送りませんでした。" if rest else ""
                # コマンドの失敗（終了コードのエラー・機器のエラーの文）は、調べるうえでの情報として次の一手に渡し、やり直しの数に入れない
                # （決定者の決定 2026-11-18。周の上限・呼び出しの上限・新しい事実が出ない周の数はそのまま効く）。断られた・機器が変わったは今までどおり数える
                key = f"{outcome.kind}:{outcome.code}"
                again = None if outcome.kind in ("unexpected", "hopped") else self._replan_again(key, outcome.notice)
                notice = (notice + "\n" if notice else "") + outcome.notice + (" " + dropped if dropped else "")
                if again is False:
                    break
                break  # 残りは捨てて、考え直す
            if self.stop is not None:
                break
            if self.new_facts > facts_before:
                idle = 0
            else:
                idle += 1
                if idle >= NEW_FACT_STREAK:
                    if not self._ask_continue(CONTINUE_NO_NEW_FACTS, f"{NEW_FACT_STREAK} ラウンド連続で新しい情報が得られませんでした", STOP_NO_NEW_FACTS):
                        break
                    idle = 0
            self._notify_state()
        if self.stop is not None and self.stop.kind == "fatal":
            return self._fail(self.stop.exit_code, self.stop.reason, END_FAILED, detail=self.stop.text)
        if self.stop is not None and self.stop.kind == "limit":
            return self._finish_with_code_report(limit=True)
        return None

    def _has_basis_fact(self) -> bool:
        """報告の根拠にできる事実が調査メモに1つでもあるか（乗り込み・戻り・引き継ぎの注記と「出力を渡さなかった」の印は数えない）。"""
        return any(fact.id in self.basis_ids for fact in self.memo.facts)

    def _plan(self, notice: str) -> _Plan | _Halt:
        """次の一手を呼ぶ。上限・続けられない失敗は ``_Halt``（``outcome`` があれば、流れをそこで終える）。"""
        skipped_notice = self._skipped_notice()  # 前の手で省いたコマンドを知らせる（REQ-83。メモの番号は、今のメモから作る）
        if skipped_notice:
            notice = skipped_notice + ("\n" + notice if notice else "")
        value = self._input(
            PART_NEXT_STEP,
            purpose=self.purpose,
            conditions=[{"id": item_id, "text": text} for item_id, text in self.conditions],
            memo=self.memo,
            max_commands=self.profile.batch_size,
            os_kind=self.rules.os_kind,  # 機器の機種（次の一手が機種に合ったコマンドを出す。REQ-48）。乗り込み中は行き先の機種
            hop=self._hop_text(),  # 「乗り込み」の区切り（乗り込みを使えない呼び出しは空＝区切りを付けない。REQ-65）
            notice=notice,
            ask=self.request.ask,  # 利用者の依頼の文（前提を落とさないため。次の一手の版 3）
            **self._hop_inputs(PART_NEXT_STEP),  # 乗り込める機器の一覧（REQ-79。乗り込み中・乗り込みを使えない呼び出しは足さない）
            target_device=self.target_device if self.hop_frame is None and not self.target_reached else "",  # 依頼の機器（まだ乗り込んでいないときだけ。REQ-79）
        )
        result = self._asker().run(
            ASK_DURING,
            lambda answers, can_ask: self._rag().run(
                PART_NEXT_STEP,
                lambda references, can_search: self._call(
                    PART_NEXT_STEP,
                    value.model_copy(update={"user_answers": answers, "can_ask": can_ask, "references": list(references), "can_search": can_search}),
                ),
            ),
        )
        if isinstance(result, Unanswered):  # 聞いたが答えを得られなかった（REQ-73）。今の「続けますか」に人がいないときと同じく、報告を作って 3 で終える
            self.unknowns.append(UNANSWERED_DURING)
            self._set_stop(_StopInfo(EXIT_NEEDS_HUMAN, STOP_AI_QUESTION, STOPPED_NO_ANSWER_TEXT, "needs_human"))
            return _Halt()
        if isinstance(result, PartHalted):
            kind = _halt_kind(result)
            reason = _halt_reason(result)
            if kind == "limit":
                self._set_stop(_StopInfo(EXIT_NEEDS_HUMAN, STOP_LLM_LIMIT, "LLM の呼び出し回数の上限に達しました", "limit"))
                return _Halt()
            if kind == "unusable":
                if reason == STOP_BAD_NUMBER:  # 「十分」の番号が一覧に無い：止める
                    self._set_stop(_StopInfo(EXIT_NEEDS_HUMAN, STOP_NUMBER, "次のコマンドの選定の応答に含まれる完了条件の番号が、一覧にありませんでした", "needs_human"))
                    self.incomplete = True
                    self.unknowns.append("次のコマンドの選定で「十分」と判定されましたが、完了条件の番号が一覧になかったため、そこで停止しました")
                    return _Halt()
                again = self._replan_again(f"next_step_unusable:{reason}", "次のコマンドの選定の応答を利用できる形式で取得できませんでした")
                if again is False:
                    return _Halt()
                return _Plan(False, [], [], False, unusable=True)
            self._set_stop(_StopInfo(EXIT_FAILED, reason, f"次のコマンドの選定を呼び出せませんでした（{reason_sentence(reason)}）", "fatal"))
            return _Halt()
        output = result.output
        leave = bool(getattr(output, "leave", False))
        skipped: list[str] = []
        if not output.sufficient and not leave:  # 十分・戻るの答えでは、コマンドを外さない
            _, skipped = self._without_tried(output.commands)
        self._remember_skipped(skipped)
        self._record(
            "plan_made", round=self.rounds, sufficient=output.sufficient, condition_ids=list(output.condition_ids),
            commands=[item.command for item in output.commands], send_together=output.send_together, dropped=output.dropped,
            rejected=list(output.rejected),
            skipped=len(skipped), skipped_commands=list(skipped),  # 前に打ったので省いた数とコマンド（dropped＝上限を超えて捨てた数とは別）
        )
        if output.dropped:
            self.unknowns.append(f"次のコマンドの選定が上限（{self.profile.batch_size}）を超える案を出したため、{output.dropped} 件を破棄しました")
        return _Plan(
            output.sufficient, list(output.condition_ids), list(output.commands), output.send_together, tuple(output.rejected),
            leave=bool(getattr(output, "leave", False)),
        )

    def _without_tried(self, proposed: Sequence[Any]) -> tuple[list[str], list[str]]:
        """案から、すでに試したコマンド（前後の空白をそろえた文で同じもの）を外す。(送る案, 断った案)。"""
        keep: list[str] = []
        dropped: list[str] = []
        seen: set[str] = set()
        for item in proposed:
            command = item.command.strip()
            normal = _normalize(self._tag(command))
            if normal in self.tried or normal in seen:
                dropped.append(command)
                continue
            seen.add(normal)
            keep.append(command)
        return keep, dropped

    def _remember_skipped(self, skipped: Sequence[str]) -> None:
        """今の手で省いたコマンドを覚える（次に次の一手を呼ぶとき知らせる）。続けて省いた回数も数える（途切れたら0に戻る）。"""
        tagged = [(command, self._tag(command)) for command in skipped]
        streak: dict[str, int] = {}
        for command, tag in tagged:
            key = _normalize(tag)
            streak[key] = self.skip_streak.get(key, 0) + 1
        self.skip_streak = streak
        self.skipped_pending = list(dict.fromkeys(tagged))

    def _fact_numbers_of(self, tag: str) -> list[int]:
        """調査メモの事実のうち、このコマンド（行き先の印つき）を根拠にしたものの番号（AI に見せている番号）。"""
        key = _normalize(tag)
        masked_key = _normalize(_mask(tag, self.secrets))
        found: list[int] = []
        for number, fact in enumerate(self.memo.facts, start=1):
            sent = self.fact_commands.get(fact.id)
            if sent is not None:  # 送ったコマンドの並びで照らす（「cd /var/log ; ls」のような、中に「 ; 」を含む1行も1つとして見る）
                if any(_normalize(item) == key for item in sent):
                    found.append(number)
                continue
            command = fact.source.command  # 並びを持たない事実（前の依頼から引き継いだもの）は、根拠の文全体で照らす（メモには伏せ字の後の文が入っている）
            if command is not None and _normalize(command) in (key, masked_key):
                found.append(number)
        return found

    def _skipped_notice(self) -> str:
        """前の手で省いたコマンドを、次の一手へ知らせる文（結果が調査メモのどこにあるかを添える。REQ-83）。"""
        if not self.skipped_pending:
            return ""
        parts: list[str] = []
        repeated: list[str] = []
        base_keys = {_normalize(key) for key, _ in self.base_infos}
        for command, tag in self.skipped_pending:
            numbers = self._fact_numbers_of(tag)
            if numbers:
                where = "調査メモの事実 " + "・".join(str(number) for number in numbers) + " "  # 番号のあとに空白（「事実 3 にあります」）
            elif _normalize(tag) in base_keys:
                where = "調査メモの機器の基本情報"
            else:
                where = ""
            shown = _mask(command, self.secrets)
            parts.append(f"「{shown}」（結果は{where}にあります）" if where else
                         f"「{shown}」（結果は調査メモに残っていません。前に断られたか、出力を渡していないか、古い事実として省かれました）")
            if self.skip_streak.get(_normalize(tag), 0) >= 2:
                repeated.append(f"「{shown}」")
        text = f"次のコマンドは前に打ったので省きました（送っていません）：{'、'.join(parts)}。前の結果を使うか、別のコマンドか、引数を変えた形にしてください。"
        if repeated:
            text += f" {'・'.join(repeated)}を続けて挙げています。前の結果を使って次を決めてください。前の結果で完了の条件が言えるなら「十分」にしてください。"
        return text

    # --- 1手を送る ---

    def _send(self, commands: list[str], *, phase: str, batch: bool) -> _StepResult:
        """1手（1つのコマンド、または続けて送るまとまり）を、「1手を実行」で送る。機器へ送る口は、これ（送信ゲート）だけ。"""
        assert self.gate is not None
        self._check_stop()  # 1手ごとの前（基本情報も案も、ここを通る）
        lost = self._check_lost()  # 経路 A で開いた新しいタブを見失っていたら、何も送らずに元へ戻って止める（REQ-67）
        if lost is not None:
            return lost
        if phase == "investigate":  # 後回しにした基本情報は、乗り込みでない調べるコマンドを初めて送る直前に、今いる機器から取る（REQ-79）
            deferred = self._base_info_deferred(commands)
            if deferred is not None:
                return deferred
        step = (
            Step(self.cur, tuple(commands), mode=SendMode.BATCH)
            if batch and len(commands) > 1
            else Step(self.cur, (commands[0],))
        )
        run = run_step(self.gate, self.link, step, management=self.management)
        first_record = len(self.steps)
        result = self._interpret(run, commands, phase)
        sent_numbers = tuple(record.number for record in self.steps[first_record:] if record.sent != pg.NOT_SENT)
        if sent_numbers:
            result = replace(result, steps=sent_numbers)  # 報告の根拠の事実と手順の番号を結ぶ（REQ-77）
        if run.status is RunStatus.HOP_SENT and result.kind == "hopped":  # 乗り込み（REQ-65）：ログインと確かめ。今いる機器を差し替える
            result = self._after_hop_sent(run, result)
        elif run.status is RunStatus.HOP_OPENED and result.kind == "hopped":  # 登録の経路で新しく開けた（REQ-67）：名前の確かめ。今いる機器を差し替える
            result = self._after_hop_opened(run, result)
        else:
            lost = self._check_lost()  # 1手が「接続が閉じている」で返った・送っている最中に閉じられた：新しいタブを見失っていたら、元へ戻って止める
            if lost is not None:
                if result.kind == "stop":  # 止まりの結果（送れたか不明など）の扱いは消さず、見失ったことを文に足す（作業記録・AI の欄には _check_lost が出している）
                    result = replace(result, stop_text=f"{result.stop_text}。{lost.stop_text}" if result.stop_text else lost.stop_text)
                else:
                    result = replace(lost, sent=result.sent, output=result.output, run=result.run)
        stopping = self._stop_requested()
        if stopping and phase == "investigate":
            # 送っている途中に中止・手動への切り替えが来た。その1手の出力は読み取りに渡さず、作業記録に残して中断で終える（調査メモにも入れない）
            self._withhold_for_stop(result)
            raise _StopRequested
        if result.kind == "stop" and stopping:
            # 中止で人への問いが取り消され、ゲートが止まった。終わり方は中断（今の「130 を先にする」並び）。送った手の記録は残っている
            raise _StopRequested
        if not stopping and phase == "investigate" and self._human_requested():
            return self._human_after_step(result)
        if (not stopping and phase == "base_info" and self._human_requested() and result.kind == "stop" and not result.sent
                and result.stop_reason in (STOP_AWAITING_APPROVAL, STOP_NEEDS_HUMAN) and not self._output_not_read(result)):
            # 基本情報の承認の問いで［手動で操作］が押された（REQ-86）：問いは取り消され、何も送っていない。人の番に入って待ち、戻ったら同じ基本情報のコマンドをもう一度（承認の問いも出し直す）
            self._human_turn()
            return self._send(commands, phase=phase, batch=batch)
        return result

    def _human_after_step(self, result: _StepResult) -> _StepResult:
        """1手の後に［手動で操作］が来ていた（REQ-86）：結果を受け取ってから人の番に入る。その手の出力は LLM に渡さない（今の中止と同じ）。
        承認の問いが取り消されてゲートが止まっただけのとき（何も送っていない）は、送らずに人の番に入る。本物の止まり（送れたか不明・終わりが確かめられない・送った後の止まり）は、
        そのまま止める（人の番には入らない）。人の番から戻ったら、同じ作業を続ける。"""
        if result.kind == "stop":
            if result.sent or result.stop_reason not in (STOP_AWAITING_APPROVAL, STOP_NEEDS_HUMAN) or self._output_not_read(result):
                return result
            self._human_turn()
            return _StepResult(
                "unexpected", run=result.run, code="human_turn",
                notice="人の番に入ったため、承認待ちだったコマンドは送っていません（承認の問いは取り消しました）。人が打ったコマンドの結果は調査メモに入れました。今の状態を踏まえて考え直してください。",
            )
        if result.kind in ("fatal", "changed", "hopped") or not result.sent:
            self._human_turn()
            return result
        self._withhold_for_stop(result, HUMAN_TURN_WITHHELD)  # 人の番に入る前に残す（人の番のまま中止しても、渡さなかったことが記録に残る）
        self._human_turn()
        return replace(
            result, kind="unexpected", output="", llm_allowed=False, llm_texts=(HUMAN_TURN_WITHHELD,), llm_codes=("human_turn",), code="human_turn",
            notice="コマンドを送ったあと、人の番に入ったため、その出力は読んでいません（調査メモには入れていません）。必要なら、同じコマンドを打ち直して確かめてください。",
        )

    def _interpret(self, run: RunResult, planned: list[str], phase: str) -> _StepResult:
        """1手の結果を、流れが使う形にする。まとまりは、行ごとの結果と「送ったか」で判断する（結果の状態だけでは決めない）。"""
        sent_lines = [line for line in run.lines if line.ticket in (TICKET_SENT, TICKET_UNKNOWN)]
        sent = [line.raw for line in sent_lines]
        if run.hop is not None:  # 乗り込み：調査メモ・LLM には、AI が書いた文（ユーザーを足す前）を使う（ユーザー名を LLM へ送らない）
            sent = [run.hop.original for _line in sent_lines]
            if run.status is RunStatus.HOP_OPENED:  # 新しい接続で開けた（今の機器には何も送っていない）：「打ったコマンド」には AI の文を入れる
                sent = [run.hop.original]
        unknown_line = any(line.ticket == TICKET_UNKNOWN for line in run.lines)
        flag = run.llm
        allowed = bool(flag.allowed) if flag is not None else False
        texts = tuple(flag.texts) if flag is not None else ("LLM に渡してよいかの印がありません",)
        codes = tuple(flag.reasons) if flag is not None else ()
        base = dict(sent=sent, output=run.output, llm_allowed=allowed, llm_texts=texts, llm_codes=codes, run=run)
        sent = [self._tag(command) for command in sent]  # 乗り込み中は「[<行き先>] <コマンド>」（乗り込みの文そのものは、まだ元の機器のもの）
        base["sent"] = sent
        for command in sent:
            self.tried.add(_normalize(command))
        records = self._step_records(run, planned, phase)

        # 送れたか不明：送り直さずに止める（まとまりの行ごとの札でも見る）
        if run.status is RunStatus.SEND_UNKNOWN or unknown_line:
            self._finish_steps(records, pg.UNKNOWN, pg.RESULT_NONE, run, "送信結果不明")
            return _StepResult("stop", exit_code=EXIT_FAILED, stop_reason=STOP_SEND_UNKNOWN,
                               stop_text="送信結果不明の行があるため、再送信せずに停止しました（機器の画面で確認してください）", code=STOP_SEND_UNKNOWN, **base)  # type: ignore[arg-type]
        if run.status is RunStatus.UNCERTAIN:
            self._finish_steps(records, pg.SENT, pg.RESULT_UNEXPECTED, run, "終了を確認できなかった")
            return _StepResult("stop", exit_code=EXIT_FAILED, stop_reason=STOP_UNCERTAIN,
                               stop_text="コマンドの終了を確認できなかったため、停止しました", code=STOP_UNCERTAIN, **base)  # type: ignore[arg-type]
        if run.status is RunStatus.STOPPED:
            return self._interpret_stopped(run, records, planned, base)
        if run.status in (RunStatus.HANDED_OVER, RunStatus.STALLED, RunStatus.ABORTED, RunStatus.NOT_SENT, RunStatus.WAITED):
            stop = run.stop.title if run.stop is not None else run.status.value
            self._finish_steps(records, pg.SENT if sent else pg.NOT_SENT, pg.RESULT_NONE, run, stop)
            return _StepResult("stop", exit_code=EXIT_NEEDS_HUMAN, stop_reason=STOP_NEEDS_HUMAN,
                               stop_text=f"人の判断が必要なため停止しました：{stop}", code=run.status.value, **base)  # type: ignore[arg-type]
        if run.status in (RunStatus.HOP_SENT, RunStatus.HOP_OPENED):
            self._finish_steps(records, pg.SENT, pg.RESULT_DONE, run, "")
            return _StepResult("hopped", code="hopped", **base)  # type: ignore[arg-type]
        if run.status is RunStatus.CHANGED:
            self._finish_steps(records, pg.SENT, pg.RESULT_DONE, run, "プロンプトなどが変わった")
            notice = "コマンドを送ったあと、プロンプト（かシェル・接続先）が変わりました。残りのコマンドは送っていません。画面の状態を踏まえて考え直してください。"
            return _StepResult("changed", notice=notice, code=run.change or "changed", **base)  # type: ignore[arg-type]
        if run.status is RunStatus.UNEXPECTED:
            self._finish_steps(records, pg.SENT, pg.RESULT_UNEXPECTED, run, "要確認の結果")
            return _StepResult("unexpected", notice="コマンドの結果が想定外でした（終了コードのエラーか、機器のエラーの文）。その出力を読んだうえで、考え直してください。",
                               code="unexpected", **base)  # type: ignore[arg-type]
        self._finish_steps(records, pg.SENT, pg.RESULT_DONE, run, "")
        return _StepResult("done", **base)  # type: ignore[arg-type]

    def _interpret_stopped(self, run: RunResult, records: list[StepRecord], planned: list[str], base: dict[str, Any]) -> _StepResult:
        gate = run.gate
        stop = run.stop
        code = stop.code if stop is not None else "stopped"
        title = stop.title if stop is not None else "停止しました"
        explanation = stop.explanation if stop is not None else ""
        detail = run.stop_detail
        if gate is not None and gate.status is GateStatus.AWAITING_APPROVAL:
            self._finish_steps(records, pg.AWAITING_APPROVAL, pg.RESULT_NONE, run, title)
            command = records[0].command if records else ""
            return _StepResult("stop", exit_code=EXIT_AWAITING_APPROVAL, stop_reason=STOP_AWAITING_APPROVAL,
                               stop_text=f"承認が必要なコマンドの手前で停止しました（確認できる人がいません）：{command}", code=code, **base)  # type: ignore[arg-type]
        if code in _FATAL_GATE_REASONS:
            self._finish_steps(records, pg.NOT_SENT, pg.RESULT_NONE, run, title)
            return _StepResult("fatal", exit_code=EXIT_FAILED, stop_reason=code, stop_text=f"{title}：{explanation}", code=code, **base)  # type: ignore[arg-type]
        if gate is not None and gate.status is GateStatus.REFUSED:
            self._finish_steps(records, pg.REFUSED, pg.RESULT_NONE, run, title)
            for command in planned:  # 断られたコマンドも、試したコマンドに入れる（同じコマンドを繰り返し送ろうとさせない）
                self.tried.add(_normalize(self._tag(command)))
            examples = "；".join(f"{item.before} → {item.after}" for item in (gate.never_ends_examples if gate is not None else ()))
            llm_title, llm_explanation = REFUSAL_TEXTS.get(code, (title, explanation))  # LLM に届く文は今の言葉のまま
            notice = f"送ろうとしたコマンドは断られました（送っていません）：{llm_title}。{llm_explanation}"
            if detail:
                notice += f" 詳しく：{detail}"
            if examples:
                notice += f" 例：{examples}"
            return _StepResult("refused", notice=notice, code=code, **base)  # type: ignore[arg-type]
        # 人の判断が要る・事前確認のやり直し・画面の状態など
        self._finish_steps(records, pg.NOT_SENT, pg.RESULT_NONE, run, title)
        if code == gate_reasons.HOP_ROUTE_FAILED:  # 登録の経路でつなげなかった（届かない以外）：理由を添えて止める。今の機器には何も送っていない（REQ-67）
            text = f"{title}：{detail}" if detail else title
            return _StepResult("stop", exit_code=EXIT_NEEDS_HUMAN, stop_reason=STOP_HOP_FAILED, stop_text=text, code=code, notice=text, **base)  # type: ignore[arg-type]
        return _StepResult("stop", exit_code=EXIT_NEEDS_HUMAN, stop_reason=STOP_NEEDS_HUMAN, stop_text=f"人の判断が必要なため停止しました：{title}", code=code, **base)  # type: ignore[arg-type]

    # --- 1手ごとの記録と知らせ ---

    def _step_records(self, run: RunResult, planned: list[str], phase: str) -> list[StepRecord]:
        lines = run.gate.lines if run.gate is not None else ()
        records: list[StepRecord] = []
        for index, command in enumerate(planned):
            classification = lines[index] if index < len(lines) else None
            self.step_number += 1
            records.append(
                StepRecord(
                    number=self.step_number, phase=phase, command=_mask(command, self.secrets),
                    category=classification.category.value if classification is not None else "",
                    category_label=classification.category.label if classification is not None else "",
                    marks=tuple(mark.label for mark in classification.marks) if classification is not None else (),
                    opaque=classification.opaque if classification is not None else False,
                    llm_judgment=_mask(classification.llm_judgment.text(), self.secrets) if classification is not None and classification.llm_judgment else "",
                    standing=_standing_text(classification, self.secrets),
                )
            )
        return records

    def _finish_steps(self, records: list[StepRecord], sent: str, result: str, run: RunResult, reason: str) -> None:
        """記録を確定して、進み具合の知らせを流す。送った行は送った・結果つき、まとまりで送らなかった行は送らなかった。
        ゲートが送る前に止めた（断った・承認待ち・送らなかった）ときは、まとまりの全部の行が同じ扱い（ゲートはまとまりを1つとして判定し、1行も送っていない）。
        同じコマンドがまとまりに2回あるときは、送った行の数だけ前から「送った」にする。"""
        sent_left = Counter(_mask(line.raw, self.secrets) for line in run.lines if line.ticket in (TICKET_SENT, TICKET_UNKNOWN))
        whole = sent in (pg.REFUSED, pg.AWAITING_APPROVAL, pg.NOT_SENT)
        log_file, log_chars = self.link.log_position()
        for record in records:
            was_sent = len(records) == 1 or whole or sent_left[record.command] > 0
            if not whole and sent_left[record.command] > 0:
                sent_left[record.command] -= 1
            final_sent = sent if was_sent else pg.NOT_SENT
            final_result = result if was_sent else pg.RESULT_NONE
            final = StepRecord(
                number=record.number, phase=record.phase, command=record.command, category=record.category,
                category_label=record.category_label, marks=record.marks, opaque=record.opaque, llm_judgment=record.llm_judgment,
                sent=final_sent, result=final_result, run_status=run.status.value, reason=_mask(reason, self.secrets), standing=record.standing,
            )
            self.steps.append(final)
            self._notify(
                pg.StepProgress(
                    number=final.number, phase=final.phase, command=final.command, category=final.category,
                    category_label=final.category_label, marks=final.marks, opaque=final.opaque, llm_judgment=final.llm_judgment,
                    sent=final.sent, result=final.result, reason=final.reason, log_file=log_file, log_chars=log_chars,
                    standing=final.standing,
                )
            )

    def _mark_withheld(self, command: str) -> None:
        masked = _mask(command, self.secrets)
        for index in range(len(self.steps) - 1, -1, -1):
            if self.steps[index].command == masked:
                old = self.steps[index]
                self.steps[index] = StepRecord(
                    old.number, old.phase, old.command, old.category, old.category_label, old.marks, old.opaque, old.llm_judgment,
                    old.sent, old.result, old.run_status, old.reason, True, old.standing,
                )
                return

    # --- 出力を読んで、調査メモに足す ---

    @staticmethod
    def _output_not_read(outcome: _StepResult) -> bool:
        """出力を読み取りに渡さない形の結果か（プロンプトなどが変わった・想定外の止まり方・送れたか不明・終わりが確かめられない）。"""
        return outcome.kind in ("changed", "fatal", "hopped") or (
            outcome.kind == "stop" and outcome.stop_reason in (STOP_SEND_UNKNOWN, STOP_UNCERTAIN, STOP_HOP_FAILED)
        )

    def _withhold_for_stop(self, outcome: _StepResult, reason: str = WITHHELD_BY_STOP) -> None:
        """中止・手動への切り替えで止めるとき、その1手の出力を読み取りに渡さなかったことを、作業記録と1手の記録に残す（送った行が無ければ何もしない）。"""
        if not outcome.sent or self._output_not_read(outcome):
            return  # 送っていない／もともと読まない形の結果は、「渡さなかった」の記録を作らない
        self._record("output_withheld", command=_mask(" ; ".join(outcome.sent), self.secrets), reasons=[reason], phase="investigate")
        self._mark_withheld(outcome.sent[0])

    def _read_if_any(self, question: str, outcome: _StepResult) -> None:
        """送ったコマンドを調査メモに足し、出力を読み取りに渡す（渡せないものは渡さず、メモに書く）。"""
        if not outcome.sent:
            return
        for index, command in enumerate(outcome.sent):
            try:
                summary = self.command_reasons.get(_normalize(command), "")
                # 伏せ字を当ててから入れる（メモは原文を省いたコマンドの頭・要約を切って見せる。切った後では秘密の語が切れ目をまたぐと伏せ字に当たらない）
                self.memo = add_command(self.memo, _mask(command, self.secrets) or command, step=_step_at(outcome, index), summary=_mask(summary, self.secrets))
            except (MemoError, MemoLimitExceeded):
                pass
        if outcome.kind == "hopped" and self.hop_frame is not None:
            # 乗り込めた：ログインのやり取りは LLM に渡さない。調査メモには、コードが作った文だけを入れる（事実に数えない）
            plan = self.hop_frame.plan
            noted = self.hop_facts[-1].entered_text() if self.hop_facts else f"機器 {plan.dest} に乗り込みました（元：{plan.source}）"
            self._add_fact(noted, " ; ".join(outcome.sent), counts=False, note=True, commands=outcome.sent)
            return
        if self._output_not_read(outcome):
            return  # プロンプトなどが変わった・送れたか不明・終わりが確かめられない：出力は信用しない／読まない
        command_text = " ; ".join(outcome.sent)
        if not outcome.llm_allowed:
            reason = _withheld_reason(outcome)
            if outcome.code != "human_turn":  # 人の番に入る前に、もう「渡さなかった」を記録している（_human_after_step）
                self._record("output_withheld", command=_mask(command_text, self.secrets), reasons=list(outcome.llm_texts), phase="investigate")
                self._mark_withheld(outcome.sent[0])
            self._add_fact(WITHHELD_NOTE.format(reason=_mask(reason, self.secrets)), command_text, counts=False, steps=outcome.steps, commands=outcome.sent)
            return
        if self._stop_requested():  # 出力の読み取り（LLM）を呼ぶ直前にも、止めてよいかを見る
            self._withhold_for_stop(outcome)
            raise _StopRequested
        value = self._input(PART_READ_OUTPUT, question=question, command=command_text, output=outcome.output)
        result = self._call(PART_READ_OUTPUT, value)
        if isinstance(result, PartHalted):
            kind = _halt_kind(result)
            reason = _halt_reason(result)
            if kind == "limit":
                self._set_stop(_StopInfo(EXIT_NEEDS_HUMAN, STOP_LLM_LIMIT, "LLM の呼び出し回数の上限に達しました", "limit"))
                return
            if kind == "fatal":
                self._set_stop(_StopInfo(EXIT_FAILED, reason, f"出力の解析を呼び出せませんでした（{reason_sentence(reason)}）", "fatal"))
                return
            self.incomplete = True
            self.unknowns.append(f"「{_mask(command_text, self.secrets)}」の出力は、解析に失敗したためスキップしました（{reason_sentence(reason)}）")
            return
        # 出力の読み取りが返す「この出力からはわからないこと」は、報告の「わからなかったこと」へ足さない（REQ-77。「コマンド」：完了条件の文 の形の行が
        # 大量に並んで、本当に分からない点が埋もれていたため。作業記録の部品の答えには今までどおり残る）。事実を省いた印だけは、手順の番号を添えた1文で残す
        if any(text.strip() == FACTS_OMITTED_NOTE for text in result.output.unknowns):
            where = f"（{_steps_text(outcome.steps)}）" if outcome.steps else ""
            note = f"{FACTS_OMITTED_NOTE}{where}"
            if note not in self.unknowns:
                self.unknowns.append(note)
        for fact in result.output.facts:
            self._add_fact(fact.statement, command_text, counts=True, steps=outcome.steps, commands=outcome.sent)

    def _has_fact(self, text: str) -> bool:
        """同じ文（空白をそろえた文）の事実が、もう調査メモにあるか。"""
        normal = _normalize(text)
        return any(_normalize(item.text) == normal for item in self.memo.facts)

    def _add_fact(
        self, text: str, command: str, *, counts: bool, note: bool = False, steps: tuple[int, ...] = (), inherited: bool = False,
        commands: Sequence[str] = (),
    ) -> str | None:
        """事実を調査メモに足す。足せたらその ID を返す（足さなかったら None）。``note`` は、乗り込み・戻りの注記（REQ-66）：
        調査メモと作業記録には残すが、報告の部品へ渡すメモ・報告の根拠からは外す。``inherited``（REQ-86）は、前の依頼から引き継いだ事実・人が打ったコマンドの結果：
        メモの上限に入らなくても「未完了」にはしない（数だけ覚える）。``commands`` は、根拠の手の送ったコマンドの並び（まとめて送った手は1行ずつ。
        前に打ったコマンドを省いたときに、結果が事実の何番にあるかを引くため）。"""
        normal = _normalize(text)
        if not normal:
            return None
        if self._has_fact(text):
            return None  # 重なる事実は足さない（新しい事実に数えない）
        # 根拠のコマンドは伏せ字を当ててから調査メモに入れる。メモは手順の番号が無い事実の根拠を短く切って見せるので、切った後では
        # 既知の秘密の語が切れ目をまたいだときに関所の伏せ字に当たらず、頭が残る（全文に伏せ字を当ててから切る。作業記録には今までどおり書く）
        source = FactSource.of_command(_mask(command, self.secrets) or command)
        try:
            probe, probe_id = add_fact(InvestigationMemo(), text, source)  # 事実1件だけで上限を超えるなら、足さない
            if probe_id in probe.omitted_fact_ids:
                raise MemoLimitExceeded(len(text))
            self.memo, fact_id = add_fact(self.memo, text, source, steps)
        except MemoLimitExceeded:
            if inherited:
                self.inherit_omitted += 1
                return None
            self.incomplete = True
            self.unknowns.append(f"「{_mask(command, self.secrets)}」の事実が長すぎて調査メモに入らなかったため、載せていません")
            return None
        except MemoError:
            return None
        if steps:
            self.fact_steps[fact_id] = steps
        if commands:
            self.fact_commands[fact_id] = tuple(commands)
        if note:
            self.note_ids = (*self.note_ids, fact_id)
        elif counts or inherited:
            self.basis_ids.add(fact_id)
        if counts:
            self.new_facts += 1
        self._record("memo_added", fact_id=fact_id, statement=text, source={"command": command}, counted=counts)
        return fact_id

    def _report_memo(self) -> InvestigationMemo:
        """報告の部品へ渡す調査メモ。乗り込み・戻りの事実（引用の無い決まった文）も入れる（REQ-79。報告を書く AI が、乗り込んだことを知らずに
        「接続は確認できず」と書かないため）。**報告の根拠には、今までどおり選べない**（_make_report と _finish_with_code_report が、注記の ID を根拠から外す。REQ-66）。"""
        return self.memo

    # --- 続けるか・考え直し ---

    def _ask_continue(self, kind: str, text: str, stop_reason: str) -> bool:
        """「続ける／やめて報告する」を聞く（上限以外）。人がいなければ聞かずに「やめて報告する」。続けるなら真。やめるなら、止めた理由を決めて偽。"""
        answer = False
        if self.human.interactive:
            self._record("human_asked", question="continue", kind=kind, text=text, rounds=self.rounds)
            while True:
                try:
                    answer = bool(self.human.ask_continue(ContinueQuestion(kind, self.rounds, text)))
                except Exception:  # noqa: BLE001 - 口の誤りは「やめて報告する」（黙って続けない）
                    answer = False
                if not self._check_stop():  # 中止で問いが取り消されたなら、「やめて報告する」ではなく中断で終える
                    break
                # 問いの最中に［手動で操作］が押された（REQ-86）：人の番から戻ったら、同じ問いをもう一度出す
            self._record("human_answered", question="continue", kind=kind, answer="continue" if answer else "stop")
            self._notify(pg.QuestionProgress(kind, _mask(text, self.secrets), "continue" if answer else "stop"))
        else:
            self._notify(pg.QuestionProgress(kind, _mask(text, self.secrets), ""))
        if not answer:
            suffix = "" if self.human.interactive else "（確認できる人がいないため、確認せずに停止しました）"
            self._set_stop(_StopInfo(EXIT_NEEDS_HUMAN, stop_reason, text + suffix, "needs_human"))
        return answer

    def _replan_again(self, key: str, text: str) -> bool | None:
        """同じ理由での計画のやり直しを数える。1回目は何も聞かず None、2回目は聞く（続けるなら真、やめるなら偽）。"""
        count = self.replan_counts.get(key, 0) + 1
        self.replan_counts[key] = count
        if count < 2:
            return None
        if self._ask_continue(CONTINUE_REPLAN_AGAIN, f"同じ理由（{_mask(text, self.secrets)}）で計画を2回立て直しました", STOP_REPLAN_AGAIN):
            self.replan_counts[key] = 1
            return True
        return False

    # --- 部品を呼ぶ ---

    def _input(self, part_name: str, **values: Any):  # noqa: ANN202
        return self.parts[part_name].input_model(**values)

    def _call(self, part_name: str, value):  # noqa: ANN001, ANN202
        return run_part(self.parts[part_name], value, self._ask_gateway)

    def _with_flow_secrets(self, llm_request):  # noqa: ANN001, ANN202
        """部品の依頼の既知の秘密に、流れの伏せ字の一覧（乗り込み先の認証情報の秘密を含む）を足す。関所が決まった形の伏せ字だけでなく、この語も伏せるため（REQ-66）。
        部品の指示文は変えない。"""
        extra = tuple(secret for secret in self.secrets if secret)
        if not extra or not hasattr(llm_request, "known_secrets"):
            return llm_request
        return replace(llm_request, known_secrets=tuple(dict.fromkeys((*llm_request.known_secrets, *extra))))

    def _ask_gateway(self, llm_request) -> GatewayResult:  # noqa: ANN001
        """部品が使う「送る口」。上限に来たら聞き、待って呼び直す（部品は LLM を1回しか呼べないため、ここで行う）。"""
        # 部品ごと → 役割 → 主 の順に使うプロファイルを決める。送れない先なら主で代わりに呼ぶ（許可の無い先には送らない。REQ-57）
        profile_id = self._router().route(llm_request)

        # REQ-75：原文の印の付いた案件資料は、「機密情報を送付可能な LLM」でない送り先へは送らない（送る直前の確かめ）
        blocked = self._rag_guard(llm_request, profile_id)
        if blocked is not None:
            return blocked

        # REQ-72：確認した資料があるときは、部品に合わせて資料の区切りと画像を足す。送る直前に、この送り先が確認した一覧にあるかを見る
        attached = self._attach(llm_request, profile_id)
        if isinstance(attached, NotSent):
            return attached
        llm_request = attached

        # 結果（--json の profile）と状態の帯の予備の表示は、役割の設定があっても、今までどおり主のプロファイル。
        # 実際に呼んだ先は、作業記録の part_called と、状態の帯の送り先の並び（llm_targets）に残る
        if self.profile_info is None:
            self.profile_info = self.gateway.profile_info(self.request.profile_id)

        def ask() -> GatewayResult:
            result = self.gateway.ask(
                self._with_flow_secrets(llm_request), profile_id=profile_id, permission=self._grant(profile_id), task=self.task
            )
            info = getattr(result, "profile", None)
            if info is not None and info.id == self.request.profile_id:
                self.profile_info = info
            return result

        try:
            result = ask()
            while isinstance(result, LimitReached):
                self.limit = result
                if not self._wants_to_continue(result):
                    return result
                result = self._wait_until_free(result, ask)
            self.limit = None  # 待った末に空いた：上限で止めたことにはならない
            return result
        finally:
            self._notify_state(refresh=True)  # 呼び出しの回数・今月の使用量を、呼ぶたびに直す（REQ-93）

    def _attach(self, llm_request, profile_id: str):  # noqa: ANN001, ANN202
        """確認した資料を、部品の依頼に足す（渡さない部品は何も足さない）。足せなければ NotSent（送らずに止まる）。

        足す前に、(1) その部品の送り先（プロファイル・モデル）が、確認の画面で見せた一覧にあること、(2) 最初に資料を載せる呼び出しの前に
        監査ログ llm_attachments_sent を書けること、を確かめる（確かめは flows/attachments/send.py。ログの調査と同じ処理）。
        """
        if self.attachment_sender is None:
            self.attachment_sender = AttachmentSender(
                self.request.attachments, self.gateway, self.audit, self.task.task_id, self._record
            )
        return self.attachment_sender.apply(llm_request, profile_id)

    def _wants_to_continue(self, limit: LimitReached) -> bool:
        if not self.human.interactive:
            return False
        window = _WAIT_WINDOWS.get(limit.limit)
        can_wait = window is not None and not limit.during_repair
        self._record("human_asked", question="limit", limit=limit.limit, value=limit.value, current=limit.current, can_wait=can_wait)
        while True:
            try:
                answer = bool(self.human.ask_limit(LimitQuestion(limit.limit, limit.value, limit.current, can_wait, window[0] if window else None)))
            except Exception:  # noqa: BLE001
                answer = False
            if not self._check_stop():  # 中止で問いが取り消されたなら、「やめて報告する」ではなく中断で終える
                break
            # 問いの最中に［手動で操作］が押された（REQ-86）：人の番から戻ったら、同じ問いをもう一度出す
        answer = answer and can_wait
        self._record("human_answered", question="limit", answer="continue" if answer else "stop")
        self._notify(pg.QuestionProgress("limit", limit.limit, "continue" if answer else "stop"))
        return answer

    def _wait_until_free(self, limit: LimitReached, ask: Callable[[], GatewayResult]) -> GatewayResult:
        window, poll = _WAIT_WINDOWS[limit.limit]
        started = self.clock()
        try:
            while True:
                slept_from = self.clock()
                held_before = self.human_seconds
                for _ in range(poll):
                    before_human = self.human_seconds
                    self._check_stop()  # 枠が空くのを待つ間、1秒ごとに見る
                    started += self.human_seconds - before_human  # 人の番の時間は、待つ窓に数えない（REQ-86）
                    remaining = max(0, window - int(self.clock() - started))
                    self.human.wait_notice(remaining)
                    self.sleep(1)
                self.waited += max(0.0, self.clock() - slept_from - (self.human_seconds - held_before))
                result = ask()
                if not isinstance(result, LimitReached):
                    return result
                if result.limit != limit.limit or result.during_repair:
                    return result
                if self.clock() - started >= window:
                    return result
        finally:
            self.human.wait_done()

    # --- 報告 ---

    def _make_report(self) -> InvestigateOutcome:
        if self.stop is not None and self.stop.kind == "limit":
            return self._finish_with_code_report(limit=True)
        value = self._report_input()
        if value is None:
            return self._finish_with_code_report(limit=False, failed_text="調査メモがレポートの入力に収まりませんでした")
        result = self._rag().run(
            PART_REPORT,
            lambda references, can_search: self._call(PART_REPORT, value.model_copy(update={"references": list(references), "can_search": can_search})),
        )
        if isinstance(result, PartHalted):
            kind = _halt_kind(result)
            if kind == "limit":
                self._set_stop(_StopInfo(EXIT_NEEDS_HUMAN, STOP_LLM_LIMIT, "LLM の呼び出し回数の上限に達しました", "limit"))
                return self._finish_with_code_report(limit=True)
            if kind == "fatal":
                reason = _halt_reason(result)
                return self._fail(EXIT_FAILED, reason, END_FAILED, detail=reason)
            return self._finish_with_code_report(limit=False, failed_text=reason_sentence(_halt_reason(result)))
        output = result.output
        facts = {fact.id: fact for fact in self.memo.facts}
        texts = dict(self.conditions)
        criteria = tuple(self._criterion(item, facts, texts) for item in output.condition_results)
        cited = list(dict.fromkeys((*output.fact_ids, *(fact_id for item in criteria for fact_id in item.fact_ids))))  # 結論の根拠の後に、条件の根拠だけにあるものを足す
        report = Report(
            conclusion=_mask(output.conclusion, self.secrets),
            evidence=tuple(self._evidence(facts[fact_id]) for fact_id in cited if fact_id in facts and fact_id not in self.note_ids),
            criteria_results=criteria,
            unknowns=tuple(_mask(text, self.secrets) for text in (*output.unknowns, *self._all_unknowns())),
            next_steps=tuple(_mask(text, self.secrets) for text in output.next_steps),
            task_id=self.task.task_id,
            made_by="llm",
            intro=CHANGE_INTRO if self.kind == "change" else "",
            is_change=self.kind == "change",
        )
        return self._finish(report)

    def _report_input(self):  # noqa: ANN202
        try:
            return self._input(
                PART_REPORT, purpose=self.purpose, conditions=[{"id": item_id, "text": text} for item_id, text in self.conditions], memo=self._report_memo(),
                user_answers=list(self._asker().answers),  # 利用者の答え（REQ-73。報告は聞かない。分からない点は「わからなかったこと」に書かせる）
            )
        except ValidationError:
            return None

    def _hops_for_report(self) -> tuple[HopFact, ...]:
        """報告に入れる乗り込みの記録（その時点の写し。名前・文に伏せ字を当てる）。"""
        return tuple(
            HopFact(
                _mask(item.source, self.secrets), _mask(item.dest, self.secrets), item.route, _mask(item.route_text, self.secrets),
                item.prompt_check, item.returned,
            )
            for item in self.hop_facts
        )

    def _evidence(self, fact) -> EvidenceItem:  # noqa: ANN001
        return EvidenceItem(fact.id, _mask(fact.source.command or "", self.secrets), _mask(fact.text, self.secrets), steps=self.fact_steps.get(fact.id, ()))

    def _criterion(self, item, facts: Mapping[str, Any], texts: Mapping[str, str]) -> CriterionResult:  # noqa: ANN001
        """報告の部品の完了の条件の答え1件を、報告の1行にする。根拠の事実（乗り込みの注記は外す）と、それを出した手順の番号を結ぶ（REQ-77）。"""
        fact_ids = tuple(fact_id for fact_id in item.fact_ids if fact_id in facts and fact_id not in self.note_ids)
        steps = tuple(sorted({number for fact_id in fact_ids for number in self.fact_steps.get(fact_id, ())}))
        return CriterionResult(
            item.id, _mask(texts.get(item.id, ""), self.secrets), item.satisfied, fact_ids=fact_ids, steps=steps, value=_mask(item.value, self.secrets),
        )

    def _all_unknowns(self) -> list[str]:
        unknowns = list(self.unknowns)
        if self.stop is not None and self.stop.kind != "sufficient" and self.stop.text:
            unknowns.append(f"停止理由：{self.stop.text}")
        if self.memo.omitted_fact_ids:
            unknowns.append(f"調査メモが上限を超えたため、古い事実 {len(self.memo.omitted_fact_ids)} 件を省いてレポートを作成しました")
        unknowns.extend(self._asker().unasked)  # 「聞けなかった点：…」（REQ-73。AI が書く報告にも、コードが作る報告にも入る）
        unknowns.extend(self._rag().unverified)  # 「資料で確かめられなかった点：…」（REQ-75。同じく両方に入る）
        return unknowns

    def _finish_with_code_report(self, *, limit: bool, failed_text: str = "", lead: str | None = None) -> InvestigateOutcome:
        """LLM を使わず、コードが調査メモから決まった形で報告を作る（上限で止めたとき・報告の作成が失敗したとき）。

        lead を渡したときは、それを報告の書き出しにする（AI の質問に答えを得られなかったとき。REQ-73。止めた理由はすでに決めてある）。"""
        facts = [fact for fact in self.memo.facts if fact.id not in self.note_ids]  # 乗り込み・戻りの注記は、根拠にも「分かった事実」にも入れない（REQ-66）
        listing = "；".join(_mask(fact.text, self.secrets) for fact in facts) if facts else ""
        if lead is not None:
            pass
        elif limit:
            assert self.limit is not None or self.stop is not None
            lead = "上限に達したため停止しました" + (f"（{_limit_text(self.limit)}）" if self.limit is not None else "")
            if self.stop is None:
                self._set_stop(_StopInfo(EXIT_NEEDS_HUMAN, STOP_LLM_LIMIT, "LLM の呼び出し回数の上限に達しました", "limit"))
        else:
            lead = "レポートの生成に失敗したため、LLM を使わず調査メモから作成したレポートです" + (f"（{failed_text}）" if failed_text else "")
        conclusion = f"{lead}。ここまでに分かった事実：{listing}" if facts else f"{lead}。ここまでに分かった事実はありません"
        report = Report(
            conclusion=conclusion,
            evidence=tuple(self._evidence(fact) for fact in facts),
            criteria_results=tuple(CriterionResult(item_id, _mask(text, self.secrets), False) for item_id, text in self.conditions),
            unknowns=tuple(_mask(text, self.secrets) for text in self._all_unknowns()),
            next_steps=(NEXT_STEP_RETRY,),
            task_id=self.task.task_id,
            made_by="code",
            stopped_by_limit=limit,
            intro=CHANGE_INTRO if self.kind == "change" else "",
            is_change=self.kind == "change",
        )
        if not limit and (self.stop is None or self.stop.exit_code == EXIT_OK):  # 報告の作成が失敗した：「十分」で止めていても、人の判断が要る（3）
            self.incomplete = True
            self.stop = None
            self._set_stop(_StopInfo(EXIT_NEEDS_HUMAN, REASON_REPORT_FAILED, lead, "needs_human"))
        return self._finish(report)

    # --- 終わり ---

    def _set_stop(self, info_or_outcome: _StopInfo | _StepResult) -> None:
        if self.stop is not None:
            return
        info = (
            info_or_outcome
            if isinstance(info_or_outcome, _StopInfo)
            else _StopInfo(
                info_or_outcome.exit_code if info_or_outcome.exit_code is not None else EXIT_NEEDS_HUMAN,
                info_or_outcome.stop_reason or STOP_NEEDS_HUMAN,
                info_or_outcome.stop_text,
                info_or_outcome.kind if info_or_outcome.kind == "fatal" else _kind_of(info_or_outcome.exit_code, info_or_outcome.stop_reason),
            )
        )
        self.stop = info
        self._record("flow_stopped", reason=info.reason, exit_code=info.exit_code, text=info.text, rounds=self.rounds)

    def _finish(self, report: Report) -> InvestigateOutcome:
        exit_code, end_kind, reason = self._decide()
        self._close_ai_shell()  # 報告を出す前に、AI 用のシェルを閉じる（進み具合の最後は報告のまま）
        report = replace(report, hops=self._hops_for_report())  # 乗り込みの記録は、乗り込みから戻った後に決める（作業の最後の戻りも反映する。REQ-79）
        self._record(
            "report_issued", made_by=report.made_by, conclusion=report.conclusion, fact_ids=[item.fact_id for item in report.evidence],
            criteria_results=[
                {"id": item.id, "satisfied": item.satisfied, "text": item.text, "fact_ids": list(item.fact_ids), "steps": list(item.steps), "value": item.value}
                for item in report.criteria_results
            ],
            unknowns_count=len(report.unknowns),
            exit_code=exit_code, hops_count=len(report.hops), hops=[item.to_dict() for item in report.hops],
            # REQ-77：記録から報告を同じ形で読み直せるように、報告の中身を足す（今の欄は残す。文は伏せ字を当てた後のもの）
            unknowns=list(report.unknowns), next_steps=list(report.next_steps), intro=report.intro, is_change=report.is_change, stopped_by_limit=report.stopped_by_limit,
            evidence=[
                {"fact_id": item.fact_id, "command": item.command, "statement": item.statement, "steps": list(item.steps)} for item in report.evidence
            ],
        )
        self._notify_state(refresh=True)  # 最後の値（報告の知らせより先に出す。進み具合の最後は報告のまま）
        self._notify(pg.ReportProgress(report.made_by, report.conclusion, exit_code, reason))
        self._record_finished(exit_code, reason)
        return self._outcome(exit_code, reason, end_kind, report=report, stop_reason=self.stop.reason if self.stop is not None else STOP_NONE,
                             stop_text=self.stop.text if self.stop is not None else "")

    def _decide(self) -> tuple[int, str, str]:
        """終了コードの重なり：130 → 2 → 5 → 1 → 3 → 4 → 0。(終了コード, 終了区分, 理由)。"""
        stop = self.stop
        if stop is not None and stop.exit_code == EXIT_AWAITING_APPROVAL:
            return EXIT_AWAITING_APPROVAL, END_AWAITING_APPROVAL, stop.reason
        if stop is not None and stop.exit_code == EXIT_FAILED:
            return EXIT_FAILED, END_SEND_UNKNOWN if stop.reason == STOP_SEND_UNKNOWN else END_FAILED, stop.reason
        if stop is not None and stop.exit_code == EXIT_NEEDS_HUMAN:
            return EXIT_NEEDS_HUMAN, END_LIMIT if stop.kind == "limit" else END_NEEDS_HUMAN, stop.reason
        if self.incomplete:
            return EXIT_INCOMPLETE, END_INCOMPLETE, "incomplete"
        return EXIT_OK, END_COMPLETED, stop.reason if stop is not None else STOP_NONE

    def _fail(self, exit_code: int, reason: str, end_kind: str, *, detail: str | None = None) -> InvestigateOutcome:
        """報告を出さずに終える（理由は標準エラー）。作業記録には「作業を終えた」を書く。"""
        self._record_finished(exit_code, reason)
        self._notify_state(refresh=True)
        return self._outcome(exit_code, reason, end_kind, detail=detail, stop_reason=reason)

    def _outcome(self, exit_code: int, reason: str, end_kind: str, **more: Any) -> InvestigateOutcome:
        waiting = self.asker.waiting if self.asker is not None else None  # 答えを待っていた AI の問い（REQ-73。結果に入れて、呼んだ側が読めるようにする）
        asked: dict[str, Any] = {"ai_questions": waiting.questions, "ai_question_phase": waiting.phase} if waiting is not None else {}
        return InvestigateOutcome(
            exit_code, reason, end_kind, device=self.request.device, steps=tuple(self.steps), condition_ids=self.condition_ids,
            task_id=self.task.task_id if self.task.path.exists() else None, profile=self.profile_info, calls=self._calls(), rounds=self.rounds,
            waited_seconds=round(self.waited), notices=self.notices, limit=self.limit, purpose=_mask(self.purpose, self.secrets),
            conditions=tuple((item_id, _mask(text, self.secrets)) for item_id, text in self.conditions), **asked, **more,
        )

    def _calls(self) -> int:
        try:
            return task_totals(self.task.read()).calls
        except (TaskRecordError, OSError):
            return 0

    def _stop_requested(self) -> bool:
        if self.should_stop is None:
            return False
        try:
            return bool(self.should_stop())
        except Exception:  # noqa: BLE001 - 確かめられないときは、止める側（中止の合図を見落として、送り続けない）
            return True

    def _check_stop_only(self) -> None:
        """止めてよいか（画面の「中止」）だけを見る。真なら止める（人の番には入らない）。"""
        if self._stop_requested():
            raise _StopRequested

    def _check_stop(self) -> bool:
        """止めてよいか（画面の「中止」）を見る。真なら止める。送っている途中・結果を待っている途中では呼ばない。
        ［手動で操作］が押されていたら（REQ-86）、人の番に入って待ち、［AI に戻す］で戻ったら真を返す（中止・閉じたなら止める）。"""
        if self._stop_requested():
            raise _StopRequested
        if self._human_requested():
            self._human_turn()
            return True
        return False

    # --- 人の番（REQ-86） ---

    def _human_turn_if_requested(self) -> bool:
        """［手動で操作］が押されていたら人の番に入って待ち、［AI に戻す］で戻ったら真。押されていなければ偽（中止・閉じたなら _human_turn が止める）。"""
        if self._human_requested():
            self._human_turn()
            return True
        return False

    def _human_requested(self) -> bool:
        port = self.human_port
        if port is None:
            return False
        try:
            return bool(port.requested())
        except Exception:  # noqa: BLE001 - 確かめられないときは「押された」側（人の番の口へ回す。口も使えなければ、人の番は中断で終える）
            return True

    def _human_allowed(self, command: str) -> tuple[bool, str]:
        """人が打ったコマンドの出力を LLM に渡してよいか（AI の手順と同じ決まり：秘密のファイルを読む形・フォルダの LLM の許可）。理由は LLM に届く文。"""
        device = self.protected.devices.find_device(self.cur)
        if device is None:
            return False, WITHHELD_TEXTS.get(llm_flag_module.ADHOC_CONNECTION, "機器一覧にない接続のため")
        if _CONTROL_CHARS.search(command):  # 改行・制御文字の入った行は、1行の分類が当てにならないので渡さない（分類の側でも断る）
            return False, "分類できなかったため"
        try:
            lines = classify_batch([command], rules=self.rules, management=self.management)
        except Exception:  # noqa: BLE001 - 分類できないものは渡さない
            return False, "分類できなかったため"
        flag = llm_flag_module.llm_flag(lines, has_folder_permission=self.protected.device(device).allows_llm(self.request.profile_id))
        if flag.allowed:
            return True, ""
        return False, "・".join(WITHHELD_TEXTS.get(code, text) for code, text in zip(flag.reasons, flag.texts))

    def _human_turn(self) -> None:
        """人の番：端末を人に渡して、［AI に戻す］（か、中止・タブを閉じた）まで待つ。待つ時間は、どの上限にも数えない（ADR-0019 決定3）。
        戻したら、人の番の間に人が打ったコマンドと結果を、端末ログから読んで調査メモの事実にし（伏せ字・長さの切り方・LLM に渡す決まりは AI の手順と同じ）、同じ作業を続ける。
        中止・タブを閉じた・アプリを閉じたときは、記録に「人の番のまま終えた」を書いて、中断で終える。"""
        port = self.human_port
        assert port is not None
        started = self.clock()
        snapshot = human_turn_module.snapshot_logs(self.link.log_info())  # 書き手が書き終わるのを待ってから、2つのファイルの場所と大きさを覚える
        self._record("human_turn_started", round=self.rounds, device=self.cur)
        try:
            port.enter({"round": self.rounds, "task_id": self.task.task_id, "device": self.cur})
            answer = port.wait()
        except Exception:  # noqa: BLE001 - 口の誤りは「戻さない」（黙って続けない）
            answer = human_turn_module.ABORT
        seconds = max(0.0, self.clock() - started)
        self.human_seconds += seconds
        if answer != human_turn_module.RESUME:
            self._record("human_turn_aborted", round=self.rounds, seconds=round(seconds))
            raise _StopRequested
        result = human_turn_module.read_human_turn(
            snapshot, self.link.log_info(), mask=lambda text: _mask(text, self.secrets), cut=cut_for_memo,
            allowed_of=self._human_allowed, is_hop=lambda command: human_hop_module.is_hop(command, self.rules.os_kind),
        )
        self._record(
            "human_turn_ended", round=self.rounds, seconds=round(seconds), commands=result.total, handed=result.handed, skipped=result.skipped,
            reasons=list(result.reasons), notes=list(result.notes), log_ok=result.log_ok,
        )
        for fact in result.facts:
            self._add_fact(fact.statement, fact.command, counts=False, inherited=True)
        if result.total:
            text = f"人が打ったコマンド {result.total} 個のうち、{result.handed} 個の結果を AI に渡しました" + (f"（{result.skipped} 個は渡していません）" if result.skipped else "")
            self._notify(pg.NoticeProgress(pg.NOTICE_HUMAN_HANDED, _mask(text, self.secrets), handed=result.handed, skipped=result.skipped))
        for note in result.notes:
            self._notify(pg.NoticeProgress(pg.NOTICE_HUMAN_NOT_HANDED, note, level="warning", skipped=result.skipped))
        # AI の番は、次の1手を送るとき run_step が取り直す（流れは番の口を呼ばない）。AI 用のシェルの見直しは、ゲートの送る処理の頭の確かめ（before_step）が通す
        try:
            port.resumed({"handed": result.handed, "skipped": result.skipped, "seconds": round(seconds), "total": result.total})
        except Exception:  # noqa: BLE001 - 知らせの誤りで、調査を止めない
            pass
        self._notify_state()

    def _record(self, event: str, /, **fields: Any) -> None:
        self.task.append(event, _mask_value(fields, self.secrets))

    def _record_finished(self, exit_code: int, reason: str) -> None:
        self._close_ai_shell()  # 作業を終えたと書く前に、AI 用のシェルを閉じる（作業記録の最後は task_finished のまま）
        more: dict[str, Any] = {"human_seconds": round(self.human_seconds)} if self.human_seconds else {}  # REQ-86：人の番で待った時間（上限には数えない）
        self._record("task_finished", exit_code=exit_code, stop_reason=reason, calls=self._calls(), rounds=self.rounds, waited_seconds=round(self.waited), **more)

    def _finish_quietly(self, exit_code: int, reason: str) -> None:
        """中断・記録の誤りで終わるとき。書けなくても、元の終わり方を優先する。"""
        try:
            self._record_finished(exit_code, reason)
        except (TaskRecordError, OSError):
            pass

    # --- 知らせ ---

    def _notify(self, item: pg.Progress) -> None:
        try:
            self.sink.notify(item)
        except Exception:  # noqa: BLE001 - 知らせの口の誤りで、調査を止めない
            pass

    def _notify_state(self, *, refresh: bool = False) -> None:
        """状態の帯の知らせ。refresh は、数（呼び出し・使用量・周）を直すだけの知らせ（CLI の進み具合には行を足さない）。"""
        stage = self.stage_seen if self.stage_seen is not None else self.protected.approval_stage  # REQ-86：読み直した値（無ければ作業の始めの値）
        device = self.protected.devices.find_device(self.cur)
        must_off = self.protected.device(device).must_approve_off if device is not None else ()
        totals = self._totals()
        self._notify(
            pg.StateProgress(
                stage=stage.value, unit=self.config.comfort.approval_unit.value, must_off=tuple(must_off), llm_profile=self.profile_info.name if self.profile_info else self.request.profile_id,
                llm_targets=self._llm_targets(),
                calls=totals.calls if totals is not None else 0, rounds=self.rounds, max_rounds=self.profile.max_rounds,
                cost_yen=totals.cost_yen if totals is not None else 0.0,
                unpriced_calls=totals.unknown_usage_calls if totals is not None else 0,
                usage=self._llm_usage(), refresh=refresh,
            )
        )

    def _llm_usage(self) -> pg.LlmUsage | None:
        """主のプロファイルの縛り方と今月の使用量（関所の口から。取れなくても調査は止めない）。"""
        try:
            summary = self.gateway.usage_summary(self.request.profile_id)
        except Exception:  # noqa: BLE001 - 知らせは調査の本体ではない
            return None
        if summary is None:
            return None
        return pg.LlmUsage(
            summary.kind, summary.limit_value, summary.calls, summary.tokens, summary.cost_yen, summary.tokens_known
        )

    def _llm_targets(self) -> tuple[pg.LlmTarget, ...]:
        """状態の帯に出す送り先の並び（主と違う送り先があるときだけ）。知らせは調査の本体ではないので、失敗しても止めない。"""
        try:
            return self._router().targets()
        except Exception:  # noqa: BLE001
            return ()

    def _totals(self):  # noqa: ANN202
        try:
            return task_totals(self.task.read())
        except (TaskRecordError, OSError):
            return None


class _StopRequested(Exception):
    """画面の「中止」で止める（流れの中だけで使う。``execute`` が受けて、中断として終える）。"""


@dataclass(frozen=True)
class _StopInfo:
    exit_code: int
    reason: str
    text: str
    kind: str  # sufficient・limit・needs_human・fatal


@dataclass(frozen=True)
class _Plan:
    sufficient: bool
    condition_ids: list[str]
    commands: list[Any]
    send_together: bool
    rejected: tuple[str, ...] = ()
    unusable: bool = False  # 答えが使える形にならなかった（すでに考え直しとして数えた）
    leave: bool = False  # 乗り込み先から戻る（REQ-65。その答えのコマンドは送らない）


@dataclass(frozen=True)
class _Halt:
    """次の一手の呼び出しで止まった（止めた理由は ``_Flow.stop`` に入っている）。"""

    outcome: InvestigateOutcome | None = None


def _kind_of(exit_code: int | None, reason: str) -> str:
    if reason == STOP_LLM_LIMIT:
        return "limit"
    return "needs_human"


def _limit_text(limit: LimitReached | None) -> str:
    if limit is None:
        return ""
    value = int(limit.value) if float(limit.value).is_integer() else limit.value
    current = int(limit.current) if float(limit.current).is_integer() else limit.current
    return f"{limit.limit}：上限 {value}・今 {current}"


class _ObservedHuman:
    """人に聞く口を包み、承認の問いの知らせを進み具合の口へ流す。ほかの問いは、そのまま中身へ渡す（答えは中身のものだけ。ここで答えを作らない）。"""

    def __init__(self, inner: HumanPort, flow: _Flow) -> None:
        self._inner = inner
        self._flow = flow

    def __getattr__(self, name: str):  # noqa: ANN204
        return getattr(self._inner, name)

    @property
    def interactive(self) -> bool:
        return bool(self._inner.interactive)

    def ask_approval(self, question):  # noqa: ANN001, ANN201
        answer = self._inner.ask_approval(question)
        value = getattr(answer, "value", None)
        asked = value is not None
        text = " ; ".join(question.commands)
        self._flow._notify(pg.ApprovalProgress(_mask(text, self._flow.secrets), asked, str(value or "")))
        return answer


__all__ = [
    "END_ANOMALY",
    "END_AWAITING_APPROVAL",
    "END_COMPLETED",
    "END_FAILED",
    "END_INCOMPLETE",
    "END_INTERRUPTED",
    "END_LIMIT",
    "END_NEEDS_HUMAN",
    "END_REJECTED",
    "END_SEND_UNKNOWN",
    "EXIT_AWAITING_APPROVAL",
    "EXIT_FAILED",
    "EXIT_INCOMPLETE",
    "EXIT_INTERRUPTED",
    "EXIT_NEEDS_HUMAN",
    "EXIT_OK",
    "EXIT_REJECTED",
    "CriterionResult",
    "DeviceInvestigateRequest",
    "HOP_LOST",
    "HOP_NOT_RETURNED",
    "HOP_RETURNED",
    "HOP_ROUTE_IN_SESSION",
    "HOP_ROUTE_NEW_TAB",
    "HOP_ROUTE_REUSED",
    "EvidenceItem",
    "HopFact",
    "IntakePreview",
    "InvestigateOutcome",
    "Report",
    "StepRecord",
    "cut_for_memo",
    "dry_run_intake",
    "load_parts",
    "make_gateway_permission",
    "run_investigate",
]
