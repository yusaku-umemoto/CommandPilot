"""タブごとの「AI に頼む欄」の作業（ADR-0029 決定1〜4、ADR-0010 決定5・6。REQ-45）。

調査の流れ（``flows/investigate.py``）を、画面の開いている端末で動かす。このモジュールは、始める前の確かめ・流れを動かす別のスレッド・中止・手動に切り替え・
進み具合の知らせを画面の知らせにする、までを持つ。流れ・送信ゲート・部品の判定は変えない（機器へ送るのは送信ゲートを通したものだけ。承認は ``AiAsker`` だけ）。

- **1つのタブに AI の作業は同時に1つ**。別のタブでは同時に進めてよい（タブごと = 接続の通し番号 ``gen`` ごとに ``AiPane`` を持つ）
- **始める前の確かめ**（外れたら、何も送らず理由を返す）：開いているタブ・切れていない・機器一覧から開いた接続（その場で打った接続は不可）・そのタブで AI が動いていない・
  フォルダが LLM を許している・プロファイルが決まっている（複数あれば選んでもらう）・画面の状態（ゲートの画面の確かめ：打ちかけの文字・全画面のアプリ・プロンプトでない・
  画面を読めない）
- **中止**：中止の印を立て、待っている問いを取り消す。**端末へ Ctrl+C は送らない**。流れは、送っている途中・結果を待っている途中では止まらず、その1手の結果を受け取ってから止まる
- **手動で操作**（REQ-86。ADR-0042 決定4）：作業は終わらせず「人の番」で待つ。流れが、送っている途中の手順の結果を受け取ってから人の番に入り、そのとき今ある「人に渡す」
  （``GateLink.switch_to_manual``）でキーボードを人に渡す。［AI に戻す］（``AiPane.resume``）で、AI を始める前と同じ画面の確かめを通して同じ作業を続ける
  （人が打ったコマンドと結果は、流れが端末ログから読んで調査メモの事実にする）。人の番の間も、中止・タブを閉じる・アプリを閉じると、作業は中断で終わる
- 切断・タブを閉じる・アプリを閉じるとき、そのタブの AI を取り消す（``cancel``）
- 注意の印（``attention``）：承認待ち（approval）・質問（question）・止まった（stopped）・無し（空）。畳んでいても、画面はタブと欄の端にこの印を出す
- 作業記録（``data/tasks``）・監査ログ（入口 ``gui``）・端末ログは、CLI と同じ（流れとゲートが書く）。進み具合の知らせは作業記録とは別に、画面へ出す
- **資料の添付**（REQ-72、ADR-0037）：タブごとの添付の一覧（``AttachmentSet``。読み取りの結果は Python の側に持ち、画面へは要約と縮小画像だけ返す）と、
  送る前の確認の札（``ConfirmGate``。1枚だけ・1回だけ・10分）。添付があるときの ``start`` は、確認の画面で出した札が要る（無ければ ``confirm_required``）。
  札を使うときに、今の内容・選択・依頼の文・送り先で作り直した確認済みの中身と照合し、違えば ``changed`` で止める。ファイルのパスは画面から受けない
  （ファイルを選ぶ窓は Python が開き、読んだ中身だけを持つ。パスは残さない）。タブを閉じたら（``forget``）、一覧も札も捨てる
- **資料の添付の入口**（REQ-75、ADR-0039 決定4）：依頼の欄へのドラッグと貼り付けで、画面の JS が読んだファイルを1つずつ ``attach_file`` へ渡す（名前と中身。パスは受けない）。
  形式・大きさ・名前は、中身を戻す前に Python が確かめる
- **AI が自分で案件資料を検索する**（REQ-75、ADR-0039）：人が検索して選ぶ道具（REQ-74 の「案件資料を検索…」）はやめた。AI の欄の「PartsPilot-RAG」のチェックが入っていて、
  機器のフォルダに結んだ案件があるときだけ、``RagPlan`` を作って流れに渡す（検索そのものは ``flows/rag_search.py``。作業1つに1つ ``RagService`` を作る）。
  チェックでできるのは「使わない」だけ（案件を足す口は無い）。画面の「中止」で、動いている検索の子プロセスも止める
- **会話**（REQ-86。ADR-0042 決定1）：1つのタブの AI の欄が1つの会話（会話の id・機器・次が引き継ぐ作業）を持つ（メモリの中だけ。作業記録に会話の id が残り、再起動の後は
  作業記録から読み直す）。続けての質問は新しい作業で、前の作業の調査メモの事実・調べた機器・完了条件を引き継ぐ（LLM の生の履歴は積まない）。機器が変わったら新しい会話にする
- **承認モードの読み直し**（REQ-86。ADR-0042 決定3）：作業を始めるたびに、今効いている承認モードを読み直す口を流れに渡す。実行中の作業にも、次のコマンドの判定から効く
  （切り替えは今の保護された設定の口だけ。下げる側は確認の画面を通る。この欄は読むだけ）
- **アプリの操作を頼む**（REQ-96、ADR-0046。中身は ``gui/app_actions.py``・``flows/app_action.py``・部品 ``app_action``）：接続中のタブの ``start`` は、添付・前の資料が無く、操作らしい言葉
  （``flows.app_action.looks_like_app_request``）があるときだけ、アプリの操作かを見分ける（部品を1回。調査の依頼・部品の失敗・準備の失敗は、今の始め方 ``_start_reserved`` をそのまま通す）。
  接続していないタブは、ブリッジが振る**欄の番号**（接続の通し番号と同じ数え方なので重ならない）の ``AiPane`` を使い、``app_options``（選べるプロファイル。初めは「今使う設定」・送り先の名前と接続先）と
  ``app_start`` で、アプリの操作だけを頼める（調査は接続してから）。接続の一覧への答えも ``ai_answer``（問いの種類 ``connect_pick``。承認の答えとしては使えない）。``cancel``・``forget``・``stop`` は欄の番号も受ける
- **前の依頼の資料の引き継ぎ**（REQ-74、ADR-0037 決定9）：資料を確認して始めた依頼の文字の資料（作業を始めた時点で置き換える。原文と伏せた後。画像は入れない）を ``AiPane.carry`` に、
  メモリの中だけで持つ。次の依頼で、資料が届きうる送り先（部品・プロファイル・モデル）が前と全部同じで、機器も同じときだけ使える。使うときも確認の画面を通し、
  「伏せる／原文」をまた選ぶ。ファイル・作業記録・設定の書き出しには入れない。タブを閉じる（``forget``）・機器が変わると捨てる
"""

from __future__ import annotations

import base64
import dataclasses
import threading
import time
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

from commandpilot.flows import app_action as app_flow
from commandpilot.flows import conversation as conv
from commandpilot.flows import human_turn as hturn
from commandpilot.flows import investigate as flow
from commandpilot.flows import investigate_setup as setup
from commandpilot.flows import progress as pg
from commandpilot.flows import serial_direct
from commandpilot.flows.folder_permission import ProtectedFolderPermission
from commandpilot.flows.report_record import read_report
from commandpilot.flows.attachments import confirm as attach_confirm
from commandpilot.flows.attachments import reading as attach_reading
from commandpilot.flows.attachments import texts as attach_texts
from commandpilot.flows.attachments.payload import DestinationKey, Material
from commandpilot.flows.rag_search import ENTRANCE_GUI, RagPlan, make_local_check
from commandpilot.flows.role_profiles import RoleRouter, known_roles, part_label
from commandpilot.flows.serial_direct import DirectSerial
from commandpilot.llm.gateway.gateway import Gateway
from commandpilot.pilot_call import rag as rag_mod
from commandpilot.gui import ai_view
from commandpilot.gui.ai_asker import AiAsker, failure
from commandpilot.gui.app_actions import AppActionRunner, AppHost
from commandpilot.safety.audit import AuditError, AuditLog
from commandpilot.safety.gate import target as gate_target
from commandpilot.safety.gate.link import GateLink
from commandpilot.safety.gate.screen import ScreenState, check_screen
from commandpilot.safety.gate.texts import HANDOVER_TEXTS
from commandpilot.safety.protected import guard
from commandpilot.safety.protected.guard import ProtectedPaths
from commandpilot.settings.config import ConfigError
from commandpilot.settings.devices import serial_folder
from commandpilot.settings.devices.store import DevicesFileError, devices_path
from commandpilot.settings.llm_limits import DEFAULT_INPUT_LIMITS, InputLimits, input_limits_of
from commandpilot.settings.llm_profiles import LlmProfilesError, load_profiles, profiles_path
from commandpilot.settings.llm_usage import LlmUsageError, load_llm_usage, usage_settings_path
from commandpilot.settings.paths import Locations, audit_log_path
from commandpilot.tasks import unfinished
from commandpilot.tasks.record import TaskRecord, TaskRecordError, is_task_id, new_task_id
from pilot_attachments import AttachmentError
from pilot_attachments.names import MAX_NAME_LENGTH as MAX_NAME_CHARS
from pilot_attachments.names import check_name

Notify = Callable[[dict[str, Any]], None]

ENTRANCE: Final = "gui"

# 注意の印
ATTENTION_NONE: Final = ""
ATTENTION_APPROVAL: Final = "approval"
ATTENTION_QUESTION: Final = "question"
ATTENTION_STOPPED: Final = "stopped"

# 始められない理由（何も送っていない）
CODE_NO_TAB: Final = "no_tab"
CODE_DISCONNECTED: Final = "disconnected"
CODE_NOT_FROM_LIST: Final = "not_from_device_list"
CODE_RUNNING: Final = "already_running"
CODE_PROFILE_REQUIRED: Final = "profile_required"
CODE_SCREEN: Final = "screen_not_ready"
CODE_NO_SETTINGS: Final = "no_locations"
CODE_NOT_RUNNING: Final = "not_running"
CODE_BORROWED: Final = "borrowed"  # 別の AI の作業が使用中のタブ（REQ-67）
CODE_CONFIRM_REQUIRED: Final = "confirm_required"  # 資料が添えてあるのに、確認の札が無い（REQ-72）
CODE_NO_ATTACHMENTS: Final = "no_attachments"  # 確認の画面を出そうとしたが、資料が添えてない（REQ-72）
CODE_ATTACH_RUNNING: Final = "attach_while_running"  # AI が動いている間は、資料を足したり外したりしない（REQ-72）
CODE_PLATFORM_REQUIRED: Final = setup.REASON_PLATFORM_REQUIRED  # 直接つないだシリアルで、機種が選ばれていない（REQ-80）
CODE_NOT_HUMAN_TURN: Final = "not_human_turn"  # 人の番ではない（［AI に戻す］を押したが、人の番で待っていない。REQ-86）
CODE_CARRY_UNUSABLE: Final = "carry_unusable"  # 前の資料だけで、しかも使えない（送り先・機器が前と違う。REQ-74）
CODE_MANUAL_APP: Final = "manual_not_available"  # アプリの操作の間は［手動で操作］を受けない（人の番に入らないため）

TEXT_RUNNING: Final = "このタブでは、すでに AI の作業が実行中です（1つのタブで同時に実行できるのは1つです）。終了するか中止してから開始してください"
TEXT_FORGOTTEN: Final = "このタブは閉じられています"
TEXT_MANUAL_APP: Final = "アプリの操作の間は［手動で操作］を使えません。止めるときは［中止］を押してください"

# 動いている作業の種類（AiPane.kind）
WORK_INVESTIGATE: Final = "investigate"
WORK_APP: Final = "app"

HISTORY_LIMIT: Final = 24  # 覚えておく直近のやり取りの数（音声入力に渡すのは、このうちの新しい12件まで）


class HistoryEntry(tuple):
    """このタブの AI の欄の直近のやり取り1件（役割, 文）。今までどおり2つの組として読める（``for role, text in history``・組との比較）。

    足した印（読む側が、送り先の違う履歴を外すため）：``profile_id``（その調査の主の送り先のプロファイルの id）と、
    ``raw_materials``（原文の資料（伏せずに送る添付・前の資料）を付けた調査だったか）。"""

    profile_id: str
    raw_materials: bool

    def __new__(cls, role: str, text: str, *, profile_id: str = "", raw_materials: bool = False) -> HistoryEntry:
        entry = super().__new__(cls, (role, text))
        entry.profile_id = profile_id
        entry.raw_materials = raw_materials
        return entry

STOP_ENDS: Final = ("needs_human", "awaiting_approval", "send_unknown", "limit", "failed", "anomaly", "interrupted", "incomplete", "rejected")



_NAME_DROP_CATEGORIES: Final = frozenset({"Cc", "Cf", "Zl", "Zp"})  # 制御文字・見えない書式の文字（向きを変える印を含む）・行と段落の区切り


def clean_file_name(name: object) -> str:
    """ドラッグ・貼り付けで届いたファイル名を整える：最後の部分だけ（/ と \\ で切る）・制御文字を除く・前後の空白を除く・255文字まで（長ければ拡張子を残して前を切る）。"""
    if not isinstance(name, str):
        return ""
    last = name.replace("\\", "/").rsplit("/", 1)[-1]
    kept = "".join(ch for ch in last if unicodedata.category(ch) not in _NAME_DROP_CATEGORIES).strip()
    if len(kept) > MAX_NAME_CHARS:
        dot = kept.rfind(".")
        suffix = kept[dot:] if 0 < dot and len(kept) - dot <= 16 else ""
        kept = kept[: MAX_NAME_CHARS - len(suffix)] + suffix
    return kept


def _direct_origin(direct: DirectSerial) -> dict[str, Any]:
    """作業記録の最初の行（依頼を受けた）に残す、どこから始めたかの情報（REQ-80）：直接つないだシリアルのポート・速さ・プロンプトの名前・当てたフォルダ・機種。"""
    return {
        "direct_serial": True, "serial_port": direct.port, "serial_baud": direct.baud,
        "prompt_name": direct.prompt_name or None,
        "policy_folder": serial_folder.SERIAL_FOLDER_NAME, "platform": direct.platform,
    }


def _not_prepared(found: setup.NotPrepared) -> dict[str, Any]:
    """準備できなかったときの失敗の答え。LLM の許可が無いときは、フォルダの名前（``folder``）と、設定の窓の「安全」タブを開く案内（``open_safety``）を添える
    （REQ-70：画面が［フォルダの設定を開く…］などのボタンを置く）。"""
    extra: dict[str, Any] = {}
    if found.folder:
        extra["folder"] = ai_view.shown(found.folder)
        extra["open_safety"] = bool(found.open_safety)
    return failure(found.reason, ai_view.shown(found.message), **extra)

class Target(Protocol):
    """画面のタブ1つ（接続の通し番号 ``gen``）の、AI の欄が使う値。ブリッジの ``_Live`` から作る。"""

    gen: int
    device_name: str  # 機器一覧の機器名（その場で打った接続は空）
    in_device_list: bool
    opened: Any  # 開いた端末（``OpenedTerminal`` の形：session・screen・log）。接続前は None
    closed: bool
    label: str  # 接続先の文（ホスト:ポート）
    borrowed: bool  # 別の AI の作業が使用中か（REQ-67。真のタブでは AI 調査を始められない）
    serial_port: str  # 接続欄から直接つないだシリアルのポート（REQ-80。機器一覧から開いたタブ・SSH・Telnet は空）
    serial_baud: int  # その速さ（上と同じ。無ければ 0）


@dataclass(frozen=True)
class AppPaneTarget:
    """接続していないタブの AI の欄（REQ-97）。資料の添付の口（足す・外す・状態・やめる）が、接続の通し番号の代わりに、ブリッジが振った欄の番号を受けるための入れ物。
    ほかの口（確認の画面・範囲の指定・前の資料）は使えない（接続していないタブの欄の資料は、AI の欄の「機器の一覧」としてだけ読む）。"""

    gen: int


@dataclass
class AiHooks:
    """テスト用の差し替え（画面の引数にはしない）。"""

    clock: Callable[[], float] = time.time
    sleep: Callable[[float], None] = time.sleep
    ask_clock: Callable[[], float] = time.monotonic  # 問いを出した時刻を取る時計（出してから1秒は答えにしない決まり用。戻されても狂わない時計）
    client_factory: Any = None
    key_loader: Any = None
    environ: Mapping[str, str] | None = None
    places: Any = None
    waiting: Any = None  # ゲートの待ち時間の差し替え（``WaitSettings``）
    new_task_id: Callable[[], str] = new_task_id
    start_thread: bool = True  # 偽にすると、流れを呼ぶ側のスレッドで動かす（テスト用）
    standing_reads: Callable[[str], Any] | None = None  # 「常に承認」の覚えを読み直す口（既定は、今の設定ファイルと監査ログから決める。テスト用の差し替え）
    attachment_extractor: Any = None  # 資料を読む関数（名前・中身・読み方 → Document）。None なら共通部品の extract（子プロセス）。テスト用の差し替え
    confirm_clock: Callable[[], float] = time.monotonic  # 確認の札の時計（10分の期限・出してから1秒。テスト用の差し替え）
    stage_reader: Callable[[], str] | None = None  # 今効いている承認モードを読み直す口の差し替え（REQ-86。既定は、今の設定ファイルと監査ログから決める。テスト用）
    rag: Any = None  # 案件資料の検索の呼び出し口（``pilot_call.rag.RagService``）の差し替え（テスト用。渡すと、どの作業もこの1つを使う）


@dataclass(frozen=True)
class Carry:
    """前の依頼から引き継ぐ資料（メモリの中だけ。画像は入れない）。destinations は、その資料が届きうる送り先の全部、device は機器名。"""

    materials: tuple[Material, ...]
    destinations: tuple[DestinationKey, ...]
    device: str


class _Sink:
    """進み具合の知らせを、画面の知らせにして流し、報告のテキスト用に覚える口（``flows.progress.ProgressSink``）。"""

    def __init__(self, pane: AiPane) -> None:
        self._pane = pane

    def notify(self, item: pg.Progress) -> None:
        try:
            self._pane._on_progress(item)
        except Exception:  # noqa: BLE001 - 画面への進み具合の知らせを作れなくても、流れ（送信ゲートを通る作業）は止めない
            pass


CONVERSATION_DEVICE_CHANGED: Final = "機器が変わったため、新しい会話として始めます"
CONVERSATION_NOT_CARRIED: Final = "前の依頼の記録を読めなかったため、前の依頼の事実は引き継がずに始めます"
HUMAN_TURN_POLL_SECONDS: Final = 0.2  # 人の番で待つとき、中止の印を見に行く間隔
TEXT_HUMAN_TURN: Final = "人の番です。端末を操作できます。［AI に戻す］で同じ作業を続けます"
TEXT_MANUAL_PENDING: Final = "［手動で操作］を受け付けました。実行中のコマンドがあれば、その結果を受け取ってから人の番になります"
TEXT_HUMAN_TURN_ENDED: Final = "AI に戻しました。同じ作業を続けます"
TEXT_RESUME_PREFIX: Final = "AI に戻せません："
TEXT_RESUME_HINT: Final = "直してから、もう一度［AI に戻す］を押してください"


class _HumanPort:
    """流れが人の番で使う口（``flows.human_turn.HumanTurnPort``）の、画面の AI の欄の側の実体。承認を通す口ではない。

    ［手動で操作］（``AiPane.manual``）が立てた印を流れが見つけると ``enter`` で人の番に入り、［AI に戻す］（``AiPane.resume``）か中止・閉じるまで ``wait`` で待つ。
    待つ時間はどの上限にも数えない（流れの側が時計を止める）。人が打ったコマンドの読み取りは流れが端末ログから行う（``flows/human_turn.py``）。"""

    def __init__(self, pane: AiPane) -> None:
        self._pane = pane

    def requested(self) -> bool:
        return self._pane.manual_requested

    def enter(self, info: dict[str, Any]) -> None:
        self._pane._human_entered(info)

    def wait(self) -> str:
        return self._pane._human_wait()

    def resumed(self, info: dict[str, Any]) -> None:
        self._pane._human_resumed(info)


class AiPane:
    """タブ1つぶんの AI の作業の状態。流れを動かすスレッドと、画面へ送る知らせを持つ。"""

    def __init__(self, gen: int, notify: Notify, *, attachment_extractor: Any = None,
                 confirm_clock: Callable[[], float] = time.monotonic) -> None:
        self.gen = gen
        self._notify = notify
        self.asker = AiAsker(notify, gen)
        # 動いている印（running・reserved）の確かめと立て下げは、全部この鍵の中で行う（始める前の確かめ・アプリの操作・［元に戻す］・中止・終わり）。
        # 同じスレッドから入り直せる鍵にする（終わりの知らせを鍵の中で出すため）
        self._lock = threading.RLock()
        self.stop_requested = threading.Event()
        self.running = False
        self.reserved = False  # 始める前の確かめの間（同じタブへ2つ目の依頼を通さない）
        self.cut = False  # 始める前の確かめの間に、切断・タブを閉じるが来た（始めたら、すぐ終わらせる。REQ-93）
        self.forgotten = False  # タブを閉じて欄を捨てた（もう始めない。動いている作業は止まってから捨てる）
        self.kind = ""  # 動いている（直近の）作業の種類：調査 WORK_INVESTIGATE・アプリの操作 WORK_APP
        self.on_done: Callable[[AiPane], None] | None = None  # 作業が終わって running を下ろした後に呼ぶ（捨てた欄の片付け。AiPanes が決める）
        self._history_mark: tuple[str, bool] = ("", False)  # 履歴に付ける印（今の調査の送り先のプロファイルの id, 原文の資料つきか）
        self.manual_requested = False
        # REQ-86：人の番（［手動で操作］で作業を終わらせず、［AI に戻す］まで待つ）。resume_requested は［AI に戻す］が確かめを通った印
        self.human_waiting = False
        self.resume_requested = False
        self._human_event = threading.Event()
        self.human_since = 0.0
        self.on_human_enter: Callable[[], None] | None = None  # 人の番に入ったときに呼ぶ（借りたタブのつなぎも手動にする。AiPanes が決める）
        self.stage_reader: Callable[[], str] | None = None  # 今効いている承認モードを読み直す口（作業を始めるたびに、AiPanes が決める。REQ-86）
        self.task_id = ""
        self.device = ""
        self.ask_text = ""
        self.profile_name = ""
        self.destination = ""
        self.outcome: flow.InvestigateOutcome | None = None
        self.outcome_view: dict[str, Any] | None = None
        self.error = ""
        self.report_text = ""
        self.insertable: tuple[str, ...] = ()  # 報告の［端末に入れる］にしてよいコマンド（REQ-83。報告を出したときに覚え、新しい調査を始めたら消す）
        self._state: dict[str, Any] | None = None
        self._steps: list[dict[str, Any]] = []
        self._approvals: list[dict[str, Any]] = []
        self._questions: list[dict[str, Any]] = []
        self._substitutions: list[dict[str, Any]] = []
        self.thread: threading.Thread | None = None
        self.link: GateLink | None = None
        # REQ-63：抜けられずに残した AI 用のシェルの乱数（タブごとに覚える。次の作業で、画面がその ``CPSH<乱数>`` のプロンプトのときだけ exec の形で立ち上げ直す。使い終わったら忘れる）
        self.leftover_shell: str | None = None
        self.shell_view: dict[str, Any] | None = None  # 直近の AI 用のシェルの様子の知らせ
        self.hop_view: dict[str, Any] | None = None  # 直近の乗り込みの様子の知らせ（REQ-65）
        self.standing_reads: Callable[[str], Any] | None = None  # 「常に承認」の覚えを読み直す口（作業を始めるたびに、AiPanes が決める）
        # REQ-59：動いている作業の記録（音声入力の直しが、動いている間はこの記録に書く）と、このタブの AI の欄の直近のやり取り
        # （依頼の文 user と報告の文 assistant。音声入力の「LLM で直す」に渡す文脈。タブを閉じれば消える）
        self.task: TaskRecord | None = None
        self.history: list[HistoryEntry] = []  # 項目は（役割, 文）の組として読める。送り先の印つき（HistoryEntry）
        # REQ-72：このタブの資料の添付の一覧と、送る前の確認の札（どちらもタブを閉じたら捨てる）
        self.attachments = attach_reading.AttachmentSet(extractor=attachment_extractor)
        self.gate = attach_confirm.ConfirmGate(clock=confirm_clock)
        # REQ-74：前の依頼の資料の引き継ぎ（メモリの中だけ。タブを閉じたら捨てる）。REQ-75：動いている作業の検索の呼び出し口（中止で止める）
        self.rag_service: Any = None
        self.carry: Carry | None = None
        # REQ-86：このタブの会話（1つ。ADR-0042 決定1）。会話の id・機器・次の続けての質問が引き継ぐ作業の ID・（前の会話を開いたとき）まず閉じる終わっていない作業の ID。
        # メモリの中だけ（作業記録に残っている。［新しい会話］・タブを閉じると捨てる）
        self.conversation_id = ""
        self.conv_device = ""
        self.conv_turn = 0
        self.last_task_id = ""
        self.pending_close = ""
        self.answer_lines: list[str] = []
        self.status_detail: list[dict[str, str]] = []
        self.carry_reason = ""  # 前の資料を使えない理由（直近の確認の画面を作ったときのもの）
        # REQ-97：資料つきの依頼で、先に「アプリの操作か調査か」を見分けた印（依頼の文と添付の指紋に結ぶ。違う依頼・添付が変われば、使えない）。調査と決まったときだけ付く
        self.decided: tuple[str, tuple[str, ...]] | None = None

    def decided_key(self, ask: str) -> tuple[str, tuple[str, ...]]:
        """見分け済みの印の鍵（依頼の文と、今の添付の SHA-256 の並び）。"""
        return ask, tuple(item.sha256 for item in self.attachments.items())

    # ---------------------------------------------------------------- 状態

    @property
    def attention(self) -> str:
        """注意の印。承認待ち・質問・止まった（人の判断が要る終わり方）・無し。"""
        kind = self.asker.pending_kind
        if kind == ai_view.KIND_APPROVAL:
            return ATTENTION_APPROVAL
        if kind and kind != ai_view.KIND_HANDOVER:
            return ATTENTION_QUESTION
        view = self.outcome_view
        if not self.running and view is not None and view.get("end_kind") in STOP_ENDS and view.get("end_kind") != "interrupted":
            return ATTENTION_STOPPED
        return ATTENTION_NONE

    @property
    def busy(self) -> bool:
        """作業が動いているか、始める前の確かめの間か。"""
        return self.running or self.reserved

    def reserve(self) -> str:
        """始める前の確かめの印を立てる（動いていない・確かめの間でない・捨てていない、の確かめと同じ鍵の中で）。立てられたら空、立てられなければ理由のコード。
        中止・手動の印は、ここで消す（始めた後で消すと、始めた直後の［中止］が消えてしまうため）。"""
        with self._lock:
            if self.forgotten:
                return CODE_NO_TAB
            if self.running or self.reserved:
                return CODE_RUNNING
            self.cut = False
            self.stop_requested.clear()
            self.manual_requested = False
            self.reserved = True
            return ""

    def release(self) -> None:
        """始める前の確かめの印を下ろす（始めたなら、もう running が立っている）。"""
        with self._lock:
            self.reserved = False

    def clear_result(self) -> None:
        """前の作業の結果（終わり方・報告の文・［端末に入れる］のコマンド）を消す。新しい作業を始めるとき（調査・アプリの操作）に呼ぶ。"""
        with self._lock:
            self.outcome = None
            self.outcome_view = None
            self.error = ""
            self.report_text = ""
            self.insertable = ()

    def done(self) -> None:
        """作業が終わって running を下ろした後の片付け（捨てた欄なら、AiPanes の覚えから外す）。鍵の外で呼ぶ。"""
        hook = self.on_done
        if hook is not None:
            try:
                hook(self)
            except Exception:  # noqa: BLE001
                pass

    @property
    def waiting_for_human(self) -> bool:
        """承認・質問など、人の答えを待つ問いが出ているか（REQ-83）。"""
        return bool(self.asker.pending_kind)

    def snapshot(self) -> dict[str, Any]:
        return {
            "running": self.running, "attention": self.attention, "task_id": self.task_id, "device": self.device,
            "pending_kind": self.asker.pending_kind, "outcome": self.outcome_view,
        }

    # ---------------------------------------------------------------- 画面への知らせ

    def _send(self, event: dict[str, Any]) -> None:
        try:
            self._notify({**event, "gen": self.gen})
        except Exception:  # noqa: BLE001
            pass

    def _on_progress(self, item: pg.Progress) -> None:
        view = ai_view.progress_view(item, profile_name=self.profile_name, destination=self.destination)
        section = view["section"]
        if view.get("kind") == ai_view.KIND_NOTICE:  # REQ-86：会話の欄の知らせ（承認モードが途中で変わった・人が打ったコマンドを渡した、など）。手の一覧には入れない。報告の文には残す
            self._substitutions.append(view)
            self._send({"type": "ai_notice", "level": view["level"], "text": view["text"], "notice_kind": view["notice_kind"]})
            return
        if view.get("kind") == ai_view.KIND_HOP:  # 乗り込みの様子（REQ-65）。状態の帯の本体は置き換えない
            self.hop_view = view
        elif view.get("kind") == ai_view.KIND_AI_SHELL:  # AI 用のシェルの様子（REQ-63）。状態の帯の本体は置き換えない
            self.shell_view = view
            if view["phase"] == "end":  # 作業の終わり：抜けられなかった乱数は覚え、抜けられたら忘れる
                self.leftover_shell = view["nonce"] if view["stuck"] and view["nonce"] else None
        elif section == pg.SECTION_STATE:
            self._state = view
        elif section == pg.SECTION_PROGRESS:
            if view.get("kind") in (ai_view.KIND_SUBSTITUTED, ai_view.KIND_AI_QUESTION, ai_view.KIND_RAG):  # 代わりに呼んだ知らせ（REQ-57）・AI の質問と答え（REQ-73）・資料の検索（REQ-75）は、手の一覧ではなく知らせの欄へ
                self._substitutions.append(view)
            else:
                self._steps.append(view)
        elif section == pg.SECTION_APPROVAL:
            self._approvals.append(view)
        elif section == pg.SECTION_QUESTION:
            self._questions.append(view)
        self._send({"type": "ai_progress", **view})

    def _text(self, outcome: dict[str, Any] | None) -> str:
        return ai_view.report_text(
            device=self.device, ask=self.ask_text, state=self._state, steps=self._steps, approvals=self._approvals,
            questions=self._questions, outcome=outcome, substitutions=self._substitutions,
        )

    # ---------------------------------------------------------------- 動かす

    def begin(self, prepared: setup.Prepared, link: GateLink, task: TaskRecord, audit: AuditLog, hooks: AiHooks, destination: str,
              rag: RagPlan | None = None, extra_notices: Sequence[str] = ()) -> None:
        """流れを動かし始める（別のスレッド。``hooks.start_thread`` が偽なら呼んだスレッドで最後まで）。rag（REQ-75）は、AI が検索してよいときだけ渡す。
        extra_notices（REQ-86）：会話の欄に出す始めの知らせ（機器が変わって新しい会話にしたこと、など）。"""
        # 前の作業の印・結果を消してから running を立てる（同じ鍵の中。中止・手動の印は reserve で消してある：始めた直後の［中止］［手動で操作］を消さないため）
        with self._lock:
            self.rag_service = rag.service if rag is not None else None
            self.kind = WORK_INVESTIGATE
            self.human_waiting = False
            self.resume_requested = False
            self._human_event.clear()
            self.outcome = None
            self.outcome_view = None
            self.error = ""
            self.report_text = ""
            self.insertable = ()
            self.link = link
            self.task = task
            self.task_id = task.task_id
            self.device = prepared.request.device
            self.ask_text = prepared.request.ask
            handoff = getattr(prepared.request, "conversation", None)
            self.conversation_id = getattr(prepared.request, "conversation_id", "") or (handoff.conversation_id if handoff is not None else "")
            self.conv_turn = handoff.turn if handoff is not None else 1
            self.conv_device = self.device
            self.last_task_id = task.task_id  # 次の続けての質問が引き継ぐ作業（この作業）
            self.pending_close = ""
            self.status_detail = []
            self.answer_lines = []
            attachments = getattr(prepared.request, "attachments", None)
            self._history_mark = (str(getattr(prepared, "profile_id", "") or ""), bool(attachments is not None and getattr(attachments, "raw", False)))
            self._remember("user", self.ask_text)
            self.profile_name = prepared.profile_name
            self.destination = destination
            self._state, self._steps, self._approvals, self._questions, self._substitutions = None, [], [], [], []
            self.shell_view = None
            self.hop_view = None
            self.asker = AiAsker(self._notify, self.gen, hooks.ask_clock)
            # 確かめの間に切れた（cut）・中止を押された：機器へも LLM へも送らずに終わり、終わりの知らせと報告を出す
            stopped = "closed" if self.cut else ("stop" if self.stop_requested.is_set() else "")
            self.running = True
        if stopped:
            self.stop_requested.set()
            self.asker.cancel(stopped)
        targets = ai_view.targets_view(prepared.targets)
        self._send({
            "type": "ai_started", "device": ai_view.shown(self.device), "ask": ai_view.shown_own(self.ask_text), "profile": ai_view.shown(self.profile_name),
            "destination": ai_view.shown(destination), "task_id": task.task_id,
            "notices": [ai_view.shown(text) for text in (*extra_notices, *prepared.notices)],
            "conversation_id": self.conversation_id, "turn": self.conv_turn,
            "warnings": [ai_view.shown(text) for text in prepared.rule_warnings],
            "targets": targets, "targets_text": ai_view.targets_line(targets),
        })
        if hooks.start_thread:
            self.thread = threading.Thread(target=self._run, args=(prepared, link, task, audit, hooks, rag), name=f"ai-flow-{self.gen}", daemon=True)
            self.thread.start()
        else:
            self._run(prepared, link, task, audit, hooks, rag)

    def _run(self, prepared: setup.Prepared, link: GateLink, task: TaskRecord, audit: AuditLog, hooks: AiHooks, rag: RagPlan | None = None) -> None:
        outcome: flow.InvestigateOutcome | None = None
        leftover, self.leftover_shell = self.leftover_shell, None  # 使い終わったら忘れる（今度の作業の終わりに、抜けられなければ、また覚える）
        more: dict[str, Any] = {"rag": rag} if rag is not None else {}  # REQ-75：検索してよいときだけ渡す（渡さないときの動きは今までと同じ）
        more["human_turn"] = _HumanPort(self)  # REQ-86：［手動で操作］で作業を終わらせず、人の番で待つ口（画面の AI の欄だけが渡す）
        if self.stage_reader is not None:  # REQ-86：今効いている承認モードを、1コマンドの判定ごとに読み直す口（画面の AI の欄だけが渡す）
            more["stage_reader"] = self.stage_reader
        try:
            outcome = flow.run_investigate(
                prepared.request, link=link, protected=prepared.protected, config=prepared.config, rules=prepared.rules,
                profile=prepared.flow_profile, gateway=prepared.gateway, task=task, audit=audit, human=self.asker, progress=_Sink(self),
                places=hooks.places, clock=hooks.clock, sleep=hooks.sleep, notices=prepared.notices, waiting=hooks.waiting,
                should_stop=self.stop_requested.is_set, leftover_ai_shell=leftover, standing_reads=self.standing_reads,
                hop=getattr(prepared, "hop", None), **more,
            )
        except BaseException as exc:  # noqa: BLE001 - 流れの想定外の誤り。成功として扱わず、理由（型の名前だけ）を知らせる
            self.error = f"AI の作業が想定外のエラーで停止しました（{type(exc).__name__}）。作業記録（作業 ID：{task.task_id}）を確認してください"
        finally:
            try:
                link.close()
            except Exception:  # noqa: BLE001
                pass
            try:
                self.asker.cancel("finished")
            except Exception:  # noqa: BLE001
                pass
            self._finish(outcome)  # 中で何が起きても、終わりの知らせを出して running を下ろす

    def _failed_view(self, detail: str) -> dict[str, Any]:
        return {
            "exit_code": 1, "end_kind": "failed", "end_text": ai_view.END_TEXTS["failed"], "end_badge": ai_view.end_badge("failed"), "stop_text": "",
            "detail": ai_view.shown(detail), "task_id": self.task_id, "report": None, "steps": [], "notices": [], "status_detail": [],
        }

    def _finish(self, outcome: flow.InvestigateOutcome | None) -> None:
        """終わりの片付け：結果を画面の形にし、running を下ろし、終わりの知らせ（ai_finished）を出す。
        結果を作る途中で例外が出ても、「想定外のエラーで止まった」の知らせを必ず出す（画面が「調査中」のまま残らないように）。
        running を下ろすのは結果を書き終えた後（次の作業の始まりが、この作業の結果で上書きされないように）。知らせも同じ鍵の中で出す（次の作業の始まりより先に届く）。"""
        try:
            event = self._finished_event(outcome)
        except Exception as exc:  # noqa: BLE001 - 画面の形にできない（想定外）。成功として扱わず、理由（型の名前だけ）を知らせる
            event = self._broken_event(exc)
        with self._lock:
            self.running = False
            self.human_waiting = False
            try:
                event["attention"] = self.attention
            except Exception:  # noqa: BLE001
                event["attention"] = ATTENTION_STOPPED
            self._send(event)
        self.done()

    def _finished_event(self, outcome: flow.InvestigateOutcome | None) -> dict[str, Any]:
        self.outcome = outcome
        if outcome is not None:
            self.outcome_view = ai_view.outcome_view(outcome)
        else:
            self.outcome_view = self._failed_view(self.error)
        self.status_detail = ai_view.status_detail(self._state)  # REQ-86：状況の行から消した値は、詳しいレポートの先頭に出す
        self.outcome_view["status_detail"] = self.status_detail
        self.answer_lines = self._answer_lines(outcome)
        self.report_text = self._text(self.outcome_view)
        report = self.outcome_view.get("report")
        self.insertable = tuple(report["layout"].get("commands") or ()) if report else ()
        self._remember("assistant", self.report_text)
        return {
            "type": "ai_finished", "outcome": self.outcome_view, "report_text": self.report_text,
            "conversation_id": self.conversation_id, "answer_lines": self.answer_lines, "status_detail": self.status_detail,
        }

    def _broken_event(self, exc: BaseException) -> dict[str, Any]:
        """結果を画面の形にできなかったときの終わりの知らせ（失敗。報告なし。［端末に入れる］も無し）。ここは例外を出さない作りにする。"""
        detail = f"AI の作業が想定外のエラーで停止しました（{type(exc).__name__}）。作業記録（作業 ID：{self.task_id}）を確認してください"
        self.error = detail
        view = self._failed_view(detail)
        self.outcome_view = view
        self.status_detail = []
        self.answer_lines = [view["end_text"], view["detail"]]
        self.insertable = ()
        try:
            self.report_text = self._text(view)
        except Exception:  # noqa: BLE001
            self.report_text = f"終了状態：{view['end_text']}（終了コード 1）\n理由：{view['detail']}"
        return {
            "type": "ai_finished", "outcome": view, "report_text": self.report_text, "conversation_id": self.conversation_id,
            "answer_lines": self.answer_lines, "status_detail": [],
        }

    def _answer_lines(self, outcome: flow.InvestigateOutcome | None) -> list[str]:
        """答えの数行（3行まで。コードが報告から作る。LLM は呼ばない。REQ-86）：作業記録の事実・送ったコマンドの数を数えて、再起動の後の読み直しと同じ文にする。"""
        view = self.outcome_view or {}
        reason = ai_view.shown(view.get("stop_text") or view.get("detail") or "")
        if outcome is None:
            return [view.get("end_text", ""), reason or conv.NO_REASON_TEXT]
        commands = facts = 0
        try:
            rows = self.task.read() if self.task is not None else []
            commands = sum(1 for row in rows if row.get("type") == "command_sent")
            facts = sum(1 for row in rows if row.get("type") == conv.EVENT_FACT and row.get("counted") is True)
        except Exception:  # noqa: BLE001 - 数えられなくても、答えの数行は出す
            pass
        lines = conv.answer_lines(outcome.report, end_kind=outcome.end_kind, end_text=view.get("end_text", ""), reason=reason, commands=commands,
                                  devices=(outcome.device or self.device,), facts=facts)
        return [ai_view.shown(line) for line in lines]

    def _remember(self, role: str, text: str) -> None:
        if text:
            profile_id, raw = self._history_mark
            self.history.append(HistoryEntry(role, text, profile_id=profile_id, raw_materials=raw))
            del self.history[:-HISTORY_LIMIT]

    # ---------------------------------------------------------------- 止める

    def stop(self) -> bool:
        """中止：印を立て、待っている問いを取り消す。端末へ Ctrl+C は送らない。動いていなければ偽。
        始める前の確かめの間（reserved。アプリの操作の見分けで LLM を待っている間も）も受け、始める前に止める（始めても、何も送らずに終わる）。"""
        with self._lock:
            if not (self.running or self.reserved):
                return False
            self.stop_requested.set()
            asker = self.asker
        asker.cancel("stop")
        self._cancel_rag()
        return True

    def _cancel_rag(self) -> None:
        """動いている案件資料の検索があれば、子プロセスを止める（REQ-75）。"""
        service = self.rag_service
        if service is not None:
            try:
                service.cancel()
            except Exception:  # noqa: BLE001 - 止める合図の失敗で、中止そのものを止めない
                pass

    def manual(self) -> bool:
        """［手動で操作］（REQ-86。ADR-0042 決定4）：作業は終わらせず、人の番に入る。待っている問いを取り消し（そのコマンドは送らない）、案件資料の検索があれば止める。
        流れが、今の中止を見る所（各手順の後・各周の頭など）でこの印を見つけ、送っている途中の手順は結果を受け取ってから、人の番に入って待つ。
        キーボードを人に渡す（今ある「人に渡す」。借りたタブも同じ）のは、人の番に入った時（_human_entered）：送っている途中の手順の番を先に外すと、結果を受け取れず
        「送れたか不明」を作ってしまうため。中止の印は立てない（立てると作業が終わってしまう）。動いていなければ偽。
        アプリの操作の間も偽（人の番に入る口が無いので、受けると問いだけ取り消して人の番に入らない。AiPanes.manual が理由を返す）。"""
        with self._lock:
            if not self.running or self.kind == WORK_APP:
                return False
            if self.manual_requested or self.human_waiting:  # もう人の番（か、入る途中）。2回目は何もしない
                return True
            self.manual_requested = True
            asker = self.asker
        asker.cancel("manual")
        self._cancel_rag()
        self._send({"type": "ai_notice", "level": "info", "text": TEXT_MANUAL_PENDING, "notice_kind": "manual_pending"})
        return True

    # ---------------------------------------------------------------- 人の番（REQ-86）

    def _human_entered(self, info: dict[str, Any]) -> None:
        """流れが人の番に入った：画面に、人の番であることと［AI に戻す］を出させる。"""
        self.human_since = time.monotonic()
        link = self.link
        if link is not None:  # すぐキーボードを人に渡す（今ある「人に渡す」。AI の番を外す）
            try:
                link.switch_to_manual()
            except Exception:  # noqa: BLE001
                pass
        hook = self.on_human_enter
        if hook is not None:  # AI が借りている新しいタブ（経路 A）のつなぎも手動にする（REQ-67）
            try:
                hook()
            except Exception:  # noqa: BLE001
                pass
        self.resume_requested = False
        self._human_event.clear()
        self.human_waiting = True
        self._send({"type": "ai_human_turn", "phase": "start", "text": TEXT_HUMAN_TURN, "task_id": self.task_id, "round": int(info.get("round", 0) or 0)})

    def _human_wait(self) -> str:
        """［AI に戻す］（確かめを通った後）か、中止・タブを閉じた・アプリを閉じたまで待つ。待つ時間は、どの上限にも数えない（流れが時計を止める）。"""
        while True:
            if self.stop_requested.is_set():
                self.human_waiting = False
                self._send({"type": "ai_human_turn", "phase": "end", "text": "人の番のまま作業を終えます", "task_id": self.task_id})
                return hturn.ABORT
            if self._human_event.wait(HUMAN_TURN_POLL_SECONDS):
                if self.stop_requested.is_set():
                    continue
                return hturn.RESUME

    def _human_resumed(self, info: dict[str, Any]) -> None:
        """AI に戻した：人の番を終え、画面を［手動で操作］に戻させる。人が打ったコマンドを渡した数・渡さなかった数を添える。"""
        self.manual_requested = False
        self.resume_requested = False
        self._human_event.clear()
        self.human_waiting = False
        if not self.stop_requested.is_set():  # ［手動で操作］で立てた「以後の問いは聞かずに止める」状態を戻す（戻した後の承認・質問の問いを人に出すため。中止なら戻さない）
            self.asker.reopen()
        handed, skipped = int(info.get("handed", 0) or 0), int(info.get("skipped", 0) or 0)
        self._send({"type": "ai_human_turn", "phase": "end", "text": TEXT_HUMAN_TURN_ENDED, "task_id": self.task_id, "handed": handed, "skipped": skipped})

    def resume(self) -> dict[str, Any]:
        """［AI に戻す］：戻す前の画面の確かめ（AI を始める前の確かめと同じ：画面が読める・プロンプトにいる・入力途中の文字が無い・全画面のアプリでない）を通し、
        通れば流れの待ちを解く。通らなければ人の番のままにして、理由を返す。人の番でなければ断る。承認を通す口ではない。"""
        link = self.link
        if not self.running or not self.human_waiting or link is None:
            return failure(CODE_NOT_HUMAN_TURN, "今は人の番ではありません（AI に戻せるのは、人の番で待っているときだけです）")
        try:
            screen = link.screen_state()
        except Exception:  # noqa: BLE001
            screen = None
        if screen is None:
            return failure(CODE_SCREEN, f"{TEXT_RESUME_PREFIX}端末の画面を読み取れません。少し待ってから、もう一度［AI に戻す］を押してください", handover="unreadable")
        checked = check_screen(screen)
        if not checked.ok:
            text = HANDOVER_TEXTS.get(checked.handover_kind or "", "端末の画面の状態が、AI に戻せる状態ではありません")
            return failure(CODE_SCREEN, f"{TEXT_RESUME_PREFIX}{text}（{TEXT_RESUME_HINT}）", handover=checked.handover_kind or "", detail=ai_view.shown(checked.detail))
        self.resume_requested = True
        self._human_event.set()
        return {"ok": True}

    def cancel(self, reason: str = "cancelled") -> None:
        """切断・タブを閉じる・アプリを閉じる：中止の印を立て、待っている問いを取り消す。"""
        with self._lock:
            self.cut = True  # 始める前の確かめの間なら、begin が見て終わらせる
            busy = self.running or self.reserved
            if busy:
                self.stop_requested.set()
            asker = self.asker
        if busy:
            self._cancel_rag()
        asker.cancel(reason)

    def join(self, timeout: float | None = None) -> None:
        thread = self.thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)


class AiPanes:
    """全タブの AI の欄（接続の通し番号 → ``AiPane``）。ブリッジが1つ持つ。"""

    def __init__(self, notify: Notify, locations: Locations | None, audit_file: Any, hooks: AiHooks | None = None,
                 book_provider: Callable[[], Any] | None = None, tabs_provider: Callable[[], Any] | None = None,
                 rag_cli: Callable[[], str] | None = None, app_host: AppHost | None = None) -> None:
        # rag_cli（REQ-75）：PartsPilot の CLI の場所を返す関数（音声入力と同じ設定）。AI が検索する作業のたびに、これで案件資料の呼び出し口を1つ作る
        # （渡さなければ、場所が空のもの＝自動検出）。テストは ``hooks.rag`` で呼び出し口そのものを差し替える
        self._hooks = hooks or AiHooks()
        self._rag_cli: Callable[[], str] = rag_cli or (lambda: "")
        # tabs_provider（REQ-67）：AI が新しいタブを開く口（``gui/ai_tabs.py``）を返す関数。渡さなければ、経路 A は使わない
        self._tabs_provider = tabs_provider
        # book_provider（REQ-65）：乗り込みの自動ログインが読む認証情報の保管庫を返す関数。画面のふだんの接続と同じもの（覚え方のモードで切り替わる保管庫）
        self._book_provider = book_provider
        self._notify = notify
        self._locations = locations
        self._audit_file = audit_file
        self._lock = threading.Lock()
        self._panes: dict[int, AiPane] = {}
        self._retired: set[AiPane] = set()  # 捨てた（タブを閉じた）が、まだ作業が動いていた欄（終わったら外す。アプリを閉じるときの join_all が待つ）
        # REQ-96：アプリの操作（接続・ログ・タブ・絞り込み）を頼む流れ。画面と同じ処理への口（app_host）を渡されたときだけ使う
        self.app: AppActionRunner | None = (
            AppActionRunner(self, notify, locations, audit_file, self._hooks, app_host) if app_host is not None else None
        )

    def pane(self, gen: int) -> AiPane | None:
        with self._lock:
            return self._panes.get(gen)

    def panes(self) -> dict[int, AiPane]:
        with self._lock:
            return dict(self._panes)

    # ---------------------------------------------------------------- 始める前の確かめ

    def options(self, target: Target | None) -> dict[str, Any]:
        """この欄で依頼できるか（できないときは理由）と、選べるプロファイル・送り先の接続先。"""
        problem = self._tab_problem(target)
        if problem is not None:
            return problem
        assert target is not None
        pane = self.pane(target.gen)
        if self._locations is None:
            return failure(CODE_NO_SETTINGS, "設定フォルダが決まっていないため、AI アシスタントを開始できません")
        direct = serial_direct.direct_of(target)
        serial: dict[str, Any] = {}
        if direct is not None:  # REQ-80：画面を読むだけ（何も送らない）。機種を推し、プロンプトの名前を取る
            busy = pane is not None and (pane.running or pane.reserved)
            direct, guess = self._suggest(target, direct, read=not busy)
            serial = {"serial": {"port": ai_view.shown(direct.port), "baud": direct.baud, "platform_guess": guess,
                                 "prompt_name": ai_view.shown(direct.prompt_name)}}
        found = setup.options(self._locations, target.device_name, direct)
        if isinstance(found, setup.NotPrepared):
            return {**_not_prepared(found), **serial}
        usage_lines = self._usage_lines([choice.id for choice in found.choices])
        return {
            **serial,
            "ok": True, "running": bool(pane is not None and pane.running), "device": ai_view.shown(found.device.name),
            "destination": ai_view.shown(target.label),
            "choices": [{"id": choice.id, "name": ai_view.shown(choice.name), "usage_line": usage_lines.get(choice.id, "")} for choice in found.choices],
            # REQ-86：状況の行の1つ目（作業の前は呼び出し 0 回と、選んだプロファイルの今月の使用量）。選んだプロファイルごとの文は choices の usage_line
            "usage": self._usage_view(found.default_id or (found.choices[0].id if found.choices else ""), usage_lines),
            "default_id": found.default_id,  # 最初に選ぶプロファイル（REQ-81 件32。既定のプロファイルが使えればそれ、使えなければ先頭）
            # REQ-75：この機器に今効いている結んだ案件の名前（PartsPilot は呼ばない。画面の「PartsPilot-RAG」の横に出す）
            "rag_cases": [ai_view.shown(name) for name in self._rag_cases_of(found.effective, found.device.name)],
            **self._materials_state(pane),
        }

    def _usage_lines(self, profile_ids: Sequence[str]) -> dict[str, str]:
        """プロファイルごとの、作業の前の状況の行（「呼び出し 0 回（今月 M／上限）」）。使用量を読めないプロファイルは入れない（画面は「呼び出し 0 回」だけを出す）。送らない・数えない・キーは読まない。"""
        locations = self._locations
        if locations is None or not profile_ids:
            return {}
        hooks = self._hooks
        try:
            gateway = Gateway(profiles_file=profiles_path(locations), data_dir=locations.data_dir, settings=load_llm_usage(usage_settings_path(locations)),
                              clock=hooks.clock, environ=hooks.environ, key_loader=hooks.key_loader, client_factory=hooks.client_factory)
        except (LlmUsageError, OSError):
            return {}
        lines: dict[str, str] = {}
        for profile_id in profile_ids:
            try:
                summary = gateway.usage_summary(profile_id)
            except Exception:  # noqa: BLE001 - 状況の行は調査の本体ではない
                summary = None
            if summary is not None:
                usage = pg.LlmUsage(summary.kind, summary.limit_value, summary.calls, summary.tokens, summary.cost_yen, summary.tokens_known)
                lines[profile_id] = ai_view.calls_line(0, usage)
        return lines

    @staticmethod
    def _usage_view(profile_id: str, lines: Mapping[str, str]) -> dict[str, Any]:
        line = lines.get(profile_id, "呼び出し 0 回")
        return {"calls": 0, "line": line, "month_text": line.partition("（")[2].rstrip("）")}

    @staticmethod
    def _rag_cases_of(effective: Any, device_name: str) -> tuple[str, ...]:
        """機器に今効いている、RAG で検索する案件の名前（結んだ順。結んでいなければ空）。"""
        found = effective.devices.find_device(device_name)
        if found is None:
            return ()
        return tuple(str(name) for name in effective.device(found).rag_cases)

    @staticmethod
    def _tab_problem(target: Target | None) -> dict[str, Any] | None:
        if target is None:
            return failure(CODE_NO_TAB, "このタブは開いていません。接続してから AI アシスタントを開始してください")
        if target.opened is None or target.closed:
            return failure(CODE_DISCONNECTED, "このタブは接続されていません（切断済み、または接続前です）。機器に接続してから AI アシスタントを開始してください")
        if getattr(target, "borrowed", False):
            return failure(CODE_BORROWED, "このタブは、別の AI の作業が使用中です。その作業が終わってから AI アシスタントを開始してください")
        if target.in_device_list and target.device_name:
            return None
        if serial_direct.direct_of(target) is not None:  # REQ-80：接続欄から直接つないだシリアルは、「シリアル」フォルダの決まりで使える
            return None
        return failure(CODE_NOT_FROM_LIST, "AI アシスタントは機器一覧から開いた接続でのみ使用できます（手入力の接続では、フォルダの許可を参照できません）")

    def _new_pane(self, gen: int) -> AiPane:
        pane = AiPane(gen, self._notify, attachment_extractor=self._hooks.attachment_extractor, confirm_clock=self._hooks.confirm_clock)

        def hand_over_borrowed() -> None:  # 人の番に入ったとき、AI が借りている新しいタブ（経路 A）のつなぎも手動にする（REQ-67）
            tabs = self._tabs_provider() if self._tabs_provider is not None else None
            if tabs is not None:
                tabs.switch_to_manual_from(gen)

        pane.on_human_enter = hand_over_borrowed
        pane.on_done = self._retire_done
        return pane

    def _retire_done(self, pane: AiPane) -> None:
        """作業が終わった欄が、捨てた欄なら覚えから外す。"""
        with self._lock:
            self._retired.discard(pane)

    def _prune_retired(self) -> None:
        with self._lock:
            self._retired = {pane for pane in self._retired if pane.busy or (pane.thread is not None and pane.thread.is_alive())}

    # ---------------------------------------------------------------- 直接つないだシリアル（REQ-80）

    @staticmethod
    def _read_screen(target: Target) -> ScreenState | None:
        """一時の受け口で、画面の今の状態を読む（読むだけ。何も送らない。読めない・受け口が使えないときは None）。AI の作業が動いているタブでは呼ばない。"""
        try:
            link = GateLink.of(target.opened)
        except Exception:  # noqa: BLE001 - 受け口がもう使われている・端末が無い
            return None
        try:
            return link.screen_state()
        except Exception:  # noqa: BLE001
            return None
        finally:
            link.close()

    def _suggest(self, target: Target, direct: DirectSerial, *, read: bool = True) -> tuple[DirectSerial, str]:
        """画面のカーソルの行から、機種を推し（推せなければ空）、そのプロンプトの名前を取る。返すのは、プロンプトの名前を入れた情報と、推した機種。"""
        if not read:
            return direct, ""
        screen = self._read_screen(target)
        if screen is None:
            return direct, ""
        guess = serial_direct.guess_platform(screen.last_line)
        name = serial_direct.clean_prompt_name(gate_target.prompt_hostname(screen.prompt, guess)) if guess else ""
        return direct.with_choice("", name), guess

    def _direct_for(self, target: Target, platform: object) -> DirectSerial | dict[str, Any] | None:
        """直接つないだシリアルのタブなら、人が選んだ機種とプロンプトの名前（今の画面から。読めなければ空）を入れた情報を返す。
        機種が cisco-ios・linux のどちらでもなければ、何も送らずに断る（失敗の答え）。直接つないだシリアルでないタブは None（今までどおり）。"""
        direct = serial_direct.direct_of(target)
        if direct is None:
            return None
        if not isinstance(platform, str) or not serial_direct.is_platform(platform):
            return failure(CODE_PLATFORM_REQUIRED, setup.PLATFORM_REQUIRED_TEXT)
        screen = self._read_screen(target)
        name = serial_direct.clean_prompt_name(gate_target.prompt_hostname(screen.prompt, platform)) if screen is not None else ""
        return direct.with_choice(platform, name)

    def start(self, target: Target | None, ask: object, profile_id: object = None, token: object = None,
              use_carry: object = False, rag: object = True, hop_in_session: object = False, platform: object = None) -> dict[str, Any]:
        """依頼を始める。確かめに外れたら、何も送らずに理由を返す。

        platform（REQ-80）：直接つないだシリアルのタブで、人が AI の欄で選んだ機種（cisco-ios・linux）。選ばれていなければ、何も送らずに platform_required で断る
        （ほかのタブでは見ない）。

        資料（添付・使う印の入った前の資料）があるときは、確認の画面で出した札（token）が要る（REQ-72・REQ-74）。
        札が無ければ confirm_required。札は、使うときに、今の内容・選択・依頼の文・送り先で作り直した中身と照合する（違えば changed）。
        rag（REQ-75。AI の欄の「PartsPilot-RAG」のチェック。既定は真）：偽のときだけ、AI は検索しない。真でも、機器のフォルダに案件を結んでいなければ検索しない。
        hop_in_session（REQ-79。AI の欄の「ほかの機器へは、今の機器から乗り込む」のチェック。既定は偽）：真そのものだけをオンとして受ける（それ以外は偽）。
        オンのとき、AI が ssh・telnet で乗り込む道は、使い回しも新しいタブも試さず、今の機器から乗り込むだけにする。"""
        problem = self._tab_problem(target)
        if problem is not None:
            return problem
        assert target is not None
        if self._locations is None:
            return failure(CODE_NO_SETTINGS, "設定フォルダが決まっていないため、AI アシスタントを開始できません")
        if not isinstance(ask, str) or not ask.strip():
            return failure("bad_ask", "依頼内容を入力してください")
        pane = self._pane_for(target.gen)
        # 「動いていない・確かめの間でない」の確かめと印を立てるのは、欄の鍵1つの中（アプリの操作・［元に戻す］・終わりの片付けと同じ鍵）
        with pane._lock:  # noqa: SLF001
            if pane.forgotten:
                return failure(CODE_NO_TAB, TEXT_FORGOTTEN)
            if pane.busy:
                return failure(CODE_RUNNING, TEXT_RUNNING)
            carry_wanted = use_carry is True and pane.carry is not None
            has_token = isinstance(token, str) and bool(token)
            # REQ-97：添付があり、依頼の文に登録の言葉があり、まだ見分けていないとき（札なし）は、確認の画面より先に、アプリの操作か調査かを見分ける
            # （前の資料の引き継ぎがあるとき・登録の言葉が無いときは、今の道のまま）
            register_first = (self.app is not None and len(pane.attachments) > 0 and not carry_wanted and not has_token and serial_direct.direct_of(target) is None
                              and app_flow.looks_like_register_request(ask) and pane.decided != pane.decided_key(ask))
            if (len(pane.attachments) > 0 or carry_wanted) and not has_token and not register_first:
                return failure(CODE_CONFIRM_REQUIRED, attach_confirm.REFUSAL_TEXTS[attach_confirm.CODE_MISSING])
            refused = pane.reserve()  # 確かめている間に、同じタブへ2つ目の依頼が通らないようにする（同じ鍵の中。入り直せる鍵）
            if refused:
                return failure(refused, TEXT_FORGOTTEN if refused == CODE_NO_TAB else TEXT_RUNNING)
            has_materials = len(pane.attachments) > 0 or carry_wanted
        try:
            if self.app is not None and serial_direct.direct_of(target) is None and not has_materials and app_flow.looks_like_pasted_list(ask, connected=True):
                # REQ-97：貼り付けた一覧は、見分けの部品を呼ばず、すぐ一括登録の流れへ（調査には回さない：一覧を、送る前の確認なしに LLM へ送らないため）
                return self.app.begin(pane=pane, gen=target.gen, ask=ask, connected=True, device_name=target.device_name, profile_id=profile_id, fallback=False) or failure(
                    "app_failed", "機器の一覧の登録を始められませんでした")
            # REQ-96：接続中のタブでも、操作らしい言葉があり、添付・前の資料が無いときだけ、アプリの操作かを見分ける（部品を1回呼ぶ）。
            # 調査の依頼・部品の失敗のときは、今の始め方（_start_reserved）をそのまま通す（画面の確かめ・プロファイル・会話も今のまま）
            if register_first or (self.app is not None and not has_materials and serial_direct.direct_of(target) is None and app_flow.looks_like_app_request(ask)):
                assert self.app is not None
                handled = self.app.begin(pane=pane, gen=target.gen, ask=ask, connected=True, device_name=target.device_name, profile_id=profile_id,
                                         fallback=True)
                if handled is not None:
                    return handled
                if register_first:  # 調査と決まった（か、決められなかった）：見分け済みの印を付け、今までどおりの確認（送る前の確認）から調査へ進む
                    pane.decided = pane.decided_key(ask)
                    return failure(CODE_CONFIRM_REQUIRED, attach_confirm.REFUSAL_TEXTS[attach_confirm.CODE_MISSING], reopen_confirm=True)
            return self._start_reserved(target, pane, ask, profile_id, token, use_carry is True, rag is not False, hop_in_session is True,
                                        platform)
        finally:
            pane.release()

    # ---------------------------------------------------------------- 接続していないタブ（REQ-96）

    def app_options(self) -> dict[str, Any]:
        """接続していないタブの AI の欄：選べるプロファイル（全部。既定は「今使う設定」）と、送り先の名前・接続先。何も送らない。"""
        if self.app is None:
            return failure(CODE_NO_SETTINGS, "設定フォルダが決まっていないため、AI アシスタントを開始できません")
        return self.app.options()

    def app_start(self, pane_id: int, ask: object, profile_id: object = None) -> dict[str, Any]:
        """接続していないタブから、アプリの操作（接続・ログ・タブ・絞り込み）を頼む。調査は頼めない（接続してから）。見分けの部品は毎回1回呼ぶ。
        送り先のプロファイルは人が欄で選んだもの（明示して選んだ扱い）。pane_id は、ブリッジが振った「欄の番号」（接続の通し番号と同じ数え方なので重ならない）。"""
        if self.app is None or self._locations is None:
            return failure(CODE_NO_SETTINGS, "設定フォルダが決まっていないため、AI アシスタントを開始できません")
        if not isinstance(ask, str) or not ask.strip():
            return failure("bad_ask", "依頼内容を入力してください")
        pane = self._pane_for(pane_id)
        refused = pane.reserve()
        if refused:
            return failure(refused, TEXT_FORGOTTEN if refused == CODE_NO_TAB else TEXT_RUNNING)
        try:
            result = self.app.begin(pane=pane, gen=pane_id, ask=ask, connected=False, profile_id=profile_id, fallback=False)
            return result if result is not None else failure("app_failed", "アプリの操作を始められませんでした")
        finally:
            pane.release()

    def _pane_for(self, gen: int) -> AiPane:
        """その番号の欄（無ければ作る）。"""
        with self._lock:
            pane = self._panes.get(gen)
            if pane is None:
                pane = self._new_pane(gen)
                self._panes[gen] = pane
            return pane

    def app_undo(self, gen: int) -> dict[str, Any]:
        """［元に戻す］（REQ-97）：直前の AI からの登録を戻す。戻す物を見せるカードを、このタブの欄に出し、人が［元に戻す］を押してから戻す（LLM は使わない）。
        gen は、接続していないタブの欄の番号か、接続の通し番号（ブリッジが確かめたもの）。戻せる登録が無ければ、理由を返す。"""
        if self.app is None or self._locations is None:
            return failure(CODE_NO_SETTINGS, "設定フォルダが決まっていないため、戻せません")
        return self.app.undo_request(pane=self._pane_for(gen), gen=gen)

    def _start_reserved(self, target: Target, pane: AiPane, ask: str, profile_id: object, token: object = None,
                        use_carry: bool = False, rag_on: bool = True, in_session: bool = False, platform: object = None) -> dict[str, Any]:
        assert self._locations is not None
        chosen = profile_id if isinstance(profile_id, str) and profile_id else None
        direct = self._direct_for(target, platform)  # REQ-80：準備の前に画面を読み、プロンプトの名前を取る。機種が無ければ、ここで断る
        if isinstance(direct, dict):
            return direct
        options = setup.options(self._locations, target.device_name, direct)
        if isinstance(options, setup.NotPrepared):
            return _not_prepared(options)
        if chosen is None and len(options.choices) > 1:
            return failure(
                CODE_PROFILE_REQUIRED, "フォルダが複数のプロファイルを許可しています。使用するプロファイルを選択してください",
                choices=[{"id": choice.id, "name": ai_view.shown(choice.name)} for choice in options.choices],
            )
        hooks = self._hooks
        prepared = setup.prepare(
            self._locations, device_name=target.device_name, ask=ask, profile_id=chosen, environ=hooks.environ, clock=hooks.clock,
            key_loader=hooks.key_loader, client_factory=hooks.client_factory,
            origin={"entrance": ENTRANCE, **(_direct_origin(direct) if direct is not None else {})},
            **({"book": self._book_provider()} if self._book_provider is not None else {}),
            **self._open_hooks(target.gen, in_session),
            **({"direct": direct} if direct is not None else {}),
        )
        if isinstance(prepared, setup.NotPrepared):
            return _not_prepared(prepared)
        link = GateLink.of(target.opened)
        try:
            screen = link.screen_state()
        except Exception:  # noqa: BLE001
            screen = None
        if screen is None:
            link.close()
            return failure(CODE_SCREEN, "端末の画面を読み取れないため、開始できません（少し待ってから、もう一度実行してください）", handover="unreadable")
        checked = check_screen(screen)
        if not checked.ok:
            link.close()
            text = HANDOVER_TEXTS.get(checked.handover_kind or "", "端末の画面の状態が、AI アシスタントの開始条件を満たしていません")
            return failure(CODE_SCREEN, f"開始できません：{text}", handover=checked.handover_kind or "", detail=ai_view.shown(checked.detail))
        audit = AuditLog(self._audit_file, entrance=ENTRANCE) if self._audit_file is not None else None
        if audit is None:
            link.close()
            return failure(CODE_NO_SETTINGS, "監査ログの保存先が決まっていないため、AI アシスタントを開始できません")
        attached = len(pane.attachments) > 0 or (use_carry and pane.carry is not None)
        confirmed = None
        if attached:  # REQ-72：札を取り外して確かめる（今の内容・選択・依頼の文・送り先で作り直した中身と照合する）。外れたら、何も送らない
            redeemed = pane.gate.redeem(
                token, lambda raw, send_images, carry: self._rebuild(target, prepared, pane, ask, raw, send_images, carry)
            )
            if not redeemed.ok or redeemed.confirmed is None:
                link.close()
                return failure(redeemed.code or attach_confirm.CODE_CHANGED, redeemed.text, confirm_again=True)
            confirmed = redeemed.confirmed
            prepared = dataclasses.replace(prepared, request=dataclasses.replace(prepared.request, attachments=confirmed))
        joined = self._join_conversation(pane, prepared)  # REQ-86：続けての質問なら前の作業の事実などを引き継ぐ。終わっていない前の作業は、先に「記録を閉じた」を書く
        if isinstance(joined, dict):
            link.close()
            return joined
        prepared, extra_notices = joined
        task = TaskRecord(self._locations.data_dir, hooks.new_task_id(), clock=hooks.clock)
        if direct is not None:  # REQ-80：「シリアル」フォルダの決まりを当てたことを、調査を始める前に監査ログへ書く。書けなければ、何も送らずに断る
            try:
                audit.record("direct_serial_policy_applied", device=prepared.request.device, port=direct.port, baud=direct.baud,
                             prompt_name=direct.prompt_name or None, folder=serial_folder.SERIAL_FOLDER_NAME, platform=direct.platform,
                             task_id=task.task_id)
            except AuditError as exc:
                link.close()
                return failure("audit_error", f"監査ログに書けないため、AI アシスタントを開始できません（{exc}）。何も送っていません")
        pane.standing_reads = hooks.standing_reads or self._standing_reader(direct, prepared.request.device)
        pane.stage_reader = hooks.stage_reader or self._stage_reader()  # REQ-86：承認モードを、1コマンドの判定ごとに読み直す（実行中の作業にもすぐ効かせる）
        pane.begin(prepared, link, task, audit, hooks, target.label, rag=self._rag_plan(prepared, rag_on), extra_notices=extra_notices)
        if attached:
            pane.attachments.clear()  # 送った資料は、次の依頼へ持ち越さない（次は選び直して、確認の画面を通す）
            self._remember_carry(pane, prepared.request.device, confirmed)
        result = {"ok": True, "task_id": task.task_id, "device": ai_view.shown(prepared.request.device), "profile": ai_view.shown(prepared.profile_name)}
        if attached:
            result["attachments_cleared"] = True
            result.update(self._materials_state(pane))  # 選んだ箇所は空に、前の資料は今送った分になった（画面の一覧を合わせる。本文は返さない）
        return result

    def _join_conversation(self, pane: AiPane, prepared: setup.Prepared) -> tuple[setup.Prepared, tuple[str, ...]] | dict[str, Any]:
        """このタブの会話に、これから始める依頼をつなぐ（REQ-86。ADR-0042 決定1）。依頼に、会話の id と、前の作業から引き継ぐもの（調査メモの事実・調べた機器・完了条件。
        LLM の生の履歴は積まない）を足して返す。会話が無ければ、新しい会話の id だけ。機器が前と違うときは、新しい会話にして知らせる（前の事実は引き継がない）。
        前の作業の記録を読めないときは、引き継がずに新しい会話として始める。引き継ぐときは、フォルダが今のプロファイルを許していない機器の事実を外す（ADR-0017）。
        前の会話を開いて、その最後の作業が終わっていなければ、先にその作業の記録に「記録を閉じた」を書く（続きからは動かさない。書けなければ、何も始めずに断る）。"""
        assert self._locations is not None
        notices: list[str] = []
        previous = pane.last_task_id
        if pane.conversation_id and pane.conv_device and pane.conv_device != prepared.request.device:
            notices.append(CONVERSATION_DEVICE_CHANGED)
            previous = ""
            pane.conversation_id = ""
        if pane.pending_close and previous:
            try:
                rows = TaskRecord(self._locations.data_dir, pane.pending_close).read()
                if unfinished.build(pane.pending_close, rows) is not None:
                    unfinished.close_task(self._locations.data_dir, pane.pending_close, choice=unfinished.CHOICE_NEW_REQUEST, source=unfinished.CLOSE_FROM_GUI)
            except Exception as exc:  # noqa: BLE001 - 書けなかった理由を出して、何も始めない。記録はそのまま残る
                return failure("record_close_failed", f"前の作業の記録を閉じられなかったため、始められません（{ai_view.shown(str(exc), 300)}）。何も送っていません")
            pane.pending_close = ""
        handoff = None
        if previous and pane.conversation_id:
            handoff = self._handoff_of(pane, prepared, previous)
            if handoff is None:
                notices.append(CONVERSATION_NOT_CARRIED)
        conversation_id = handoff.conversation_id if handoff is not None else (pane.conversation_id or conv.new_conversation_id())
        request = dataclasses.replace(prepared.request, conversation=handoff, conversation_id=conversation_id)
        return dataclasses.replace(prepared, request=request), tuple(notices)

    def _previous_request_of(self, pane: AiPane, prepared: setup.Prepared) -> dict[str, Any] | None:
        """依頼の整理に渡す「前の依頼」（続けての質問のとき。確認の画面に出す文を、実際に送る文と同じにするため、プレビューも同じものを使う）。"""
        handoff = self._handoff_of(pane, prepared)
        return handoff.previous_request() if handoff is not None else None

    def _handoff_of(self, pane: AiPane, prepared: setup.Prepared, previous: str | None = None) -> conv.Handoff | None:
        """このタブの会話の、前の作業から引き継ぐもの（作業記録から作る。何も書かない）。会話が無い・機器が違う・記録を読めないときは None。
        フォルダが今のプロファイルを許していない機器の事実は外す（ADR-0017）。"""
        assert self._locations is not None
        previous = pane.last_task_id if previous is None else previous
        if not (previous and pane.conversation_id and pane.conv_device == prepared.request.device):
            return None
        permission = ProtectedFolderPermission(prepared.protected)
        try:
            return conv.build_handoff(self._locations.data_dir, previous, allowed_for_profile=lambda name: permission.allows(name, prepared.profile_id),
                                      device=prepared.request.device)
        except (TaskRecordError, OSError, ValueError):
            return None

    # ---------------------------------------------------------------- 会話（REQ-86）

    def conversations(self, target: Target | None) -> dict[str, Any]:
        """このタブの機器の前の会話の一覧（新しい順・10件まで。作業記録から毎回作る）。このタブの会話がもう始まっているときも返す（画面は、会話が空のときだけ使う）。"""
        problem = self._tab_problem(target)
        if problem is not None:
            return problem
        assert target is not None
        if self._locations is None:
            return failure(CODE_NO_SETTINGS, "データフォルダが決まっていないため、前の会話を読めません")
        device = target.device_name  # 直接つないだシリアルのタブは機器名が無く、前の会話は出さない（機器名が空）
        if not device:
            return {"ok": True, "items": []}
        try:
            items = conv.list_conversations(self._locations.data_dir, device)
        except Exception as exc:  # noqa: BLE001
            return failure("conversations_failed", f"前の会話を読めませんでした（{ai_view.shown(str(exc), 300)}）")
        return {"ok": True, "items": [
            {"conversation_id": item.conversation_id, "title": ai_view.shown(item.title), "started_at": item.started_at, "last_at": item.last_at,
             "turns": len(item.task_ids), "unfinished": bool(item.unfinished_task_id), "unknown_count": item.unknown_count}
            for item in items
        ]}

    def open_conversation(self, target: Target | None, conversation_id: object) -> dict[str, Any]:
        """前の会話を開く：やり取り（依頼・答えの数行）を返し、次の質問はその会話の続き（前の作業の事実を引き継いだ新しい作業）にする。止まった作業を途中から動かすことはしない
        （ADR-0022 決定3）。最後の作業が終わっていなければ、その旨と送れたか不明の数を返し、続けて質問したときに先にその記録を閉じる。動いている作業があれば断る。"""
        pane, problem = self._conversation_pane(target)
        if problem is not None:
            return problem
        assert pane is not None and target is not None and self._locations is not None
        if not isinstance(conversation_id, str) or not conversation_id:
            return failure("invalid_input", "会話の指定が正しくありません")
        device = target.device_name  # 直接つないだシリアルのタブは機器名が無く、前の会話は出さない（機器名が空）
        try:
            view = conv.read_conversation(self._locations.data_dir, conversation_id)
        except Exception as exc:  # noqa: BLE001
            return failure("conversations_failed", f"前の会話を読めませんでした（{ai_view.shown(str(exc), 300)}）")
        if view is None or view.device != device:
            return failure("no_conversation", "その会話は見つかりません（この機器の会話だけ開けます）")
        pane.conversation_id = view.conversation_id
        pane.conv_device = view.device
        pane.conv_turn = len(view.turns)
        pane.last_task_id = view.last_task_id
        pane.pending_close = view.unfinished_task_id
        return {
            "ok": True, "conversation_id": view.conversation_id, "title": ai_view.shown(view.title),
            "turns": [
                {"task_id": turn.task_id, "ask": ai_view.shown_own(turn.ask), "answer_lines": [ai_view.shown(line) for line in turn.answer_lines],
                 "end_kind": turn.end_kind, "end_text": ai_view.shown(turn.end_text), "has_report": bool(turn.has_report), "started_at": turn.started_at}
                for turn in view.turns
            ],
            "unfinished": ({"task_id": view.unfinished_task_id, "unknown_count": view.unknown_count} if view.unfinished_task_id else None),
        }

    def new_conversation(self, target: Target | None) -> dict[str, Any]:
        """［新しい会話］：このタブの会話を捨てる（作業記録には残っている）。動いている作業があれば断る。"""
        pane, problem = self._conversation_pane(target)
        if problem is not None:
            return problem
        assert pane is not None
        pane.conversation_id = ""
        pane.conv_device = ""
        pane.conv_turn = 0
        pane.last_task_id = ""
        pane.pending_close = ""
        pane.answer_lines = []
        pane.history = []  # 直近のやり取り（音声入力の「LLM で直す」に渡す文脈）も、前の会話のものは渡さない
        return {"ok": True}

    def _conversation_pane(self, target: Target | None) -> tuple[AiPane | None, dict[str, Any] | None]:
        problem = self._tab_problem(target)
        if problem is not None:
            return None, problem
        assert target is not None
        if self._locations is None:
            return None, failure(CODE_NO_SETTINGS, "データフォルダが決まっていないため、会話を扱えません")
        with self._lock:
            pane = self._panes.get(target.gen)
            if pane is None:
                pane = self._new_pane(target.gen)
                self._panes[target.gen] = pane
        if pane.running or pane.reserved:
            return None, failure(CODE_RUNNING, "AI の作業が動いている間は、会話を切り替えられません")
        return pane, None

    def conversation_report(self, target: Target | None, task_id: object) -> dict[str, Any]:
        """会話の中の作業1つの［詳しいレポート］（REQ-86）：作業記録から報告を読み直して、画面の形にする（再起動の後も同じ）。このタブの機器の会話の作業だけ読む。"""
        problem = self._tab_problem(target)
        if problem is not None:
            return problem
        assert target is not None
        if self._locations is None:
            return failure(CODE_NO_SETTINGS, "データフォルダが決まっていないため、レポートを読めません")
        if not isinstance(task_id, str) or not is_task_id(task_id):
            return failure("invalid_input", "作業の指定が正しくありません")
        device = target.device_name  # 直接つないだシリアルのタブは機器名が無く、前の会話は出さない（機器名が空）
        try:
            record = TaskRecord(self._locations.data_dir, task_id)
            rows = record.read()
            first = next((row for row in rows if row.get("type") == conv.EVENT_REQUEST), None)
            report = read_report(record)
        except Exception as exc:  # noqa: BLE001
            return failure("report_failed", f"レポートを読めませんでした（{ai_view.shown(str(exc), 300)}）")
        if first is None or str(first.get("device", "")) != device:
            return failure("no_report", "この機器の作業のレポートが見つかりません")
        if report is None:
            return failure("no_report", "この作業にはレポートがありません（レポートを作る前に終わった作業です）")
        view = conv.read_conversation(self._locations.data_dir, str(first.get("conversation_id") or task_id))
        turn = next((item for item in (view.turns if view is not None else ()) if item.task_id == task_id), None)
        end_kind = turn.end_kind if turn is not None else "completed"
        end_text = turn.end_text if turn is not None else ai_view.END_TEXTS["completed"]
        outcome = {
            "exit_code": 0 if end_kind == "completed" else 1, "end_kind": end_kind, "end_text": ai_view.shown(end_text),
            "end_badge": ai_view.end_badge(end_kind, report) if end_kind in ai_view.END_TEXTS else "", "stop_text": "", "detail": "", "task_id": task_id,
            "report": ai_view.report_view(report), "steps": [], "notices": [], "status_detail": [],
        }
        text = ai_view.report_text(device=ai_view.shown(device), ask=ai_view.shown(str(first.get("ask", ""))), state=None, steps=[], approvals=[], questions=[], outcome=outcome)
        return {"ok": True, "task_id": task_id, "report_text": text, "outcome": outcome}

    def _rag_plan(self, prepared: setup.Prepared, rag_on: bool) -> RagPlan | None:
        """AI が案件資料を検索してよいときの設定（REQ-75）。チェックがオフ・結んだ案件が無いときは None（部品に検索の口を見せない）。

        検索の呼び出し口は作業1つに1つ作る（テストは ``hooks.rag`` の差し替えを使う）。原文にしてよいかは、流れが送り先ごとに、プロファイルが今「機密情報を送付可能な LLM」か（保護された設定を読み直す口 ``is_local``）で決める
        （全部の送り先がそうであるときだけ原文。読めなければ伏せる）。"""
        if not rag_on or self._locations is None:
            return None
        device_name = prepared.request.device
        cases = self._rag_cases_of(prepared.protected, device_name)
        if not cases:
            return None
        locations = self._locations
        paths = ProtectedPaths(locations.config_file, devices_path(locations), audit_log_path(locations))

        def load() -> Any:
            return guard.load_effective(paths)

        service = self._hooks.rag or rag_mod.RagService(self._rag_cli)
        return RagPlan(device=device_name, cases=cases, service=service, is_local=make_local_check(load), entrance=ENTRANCE_GUI)

    @staticmethod
    def _remember_carry(pane: AiPane, device_name: str, confirmed: Any) -> None:
        """資料を確認して始めた依頼の、文字の資料を引き継ぎとして持つ（始めた時点で置き換える。そのあと送れなかった依頼も含む）（メモリの中だけ。画像は入れない）。文字の資料が無い依頼（画像だけ）では、持っているものを消さない。"""
        if confirmed is None:
            return
        texts = tuple(dataclasses.replace(m, carried=True) for m in confirmed.materials if m.raw_text or m.masked_text)
        if texts:
            pane.carry = Carry(texts, tuple(confirmed.destinations), device_name)
        pane.carry_reason = ""

    def _open_hooks(self, gen: int, in_session: bool = False) -> dict[str, Any]:
        """経路 A（登録の経路で新しいタブを開く）の口を、このタブ（元のタブ）に結びつけて渡す（REQ-67）。
        REQ-79：端末ログが一時停止中のタブがあるかを答える口と、人が選んだ「今の機器から乗り込む」の印も渡す（印は、開く口が無くても渡す）。"""
        hooks: dict[str, Any] = {"in_session_only": True} if in_session else {}
        tabs = self._tabs_provider() if self._tabs_provider is not None else None
        if tabs is None:
            return hooks
        return {
            **hooks,
            "find_open": lambda device: tabs.find_open(gen, device),
            "open_new": lambda device, request: tabs.open_new(gen, device, request),
            "has_paused": lambda device: tabs.has_paused(gen, device),
        }

    def _standing_reader(self, direct: DirectSerial | None = None, direct_name: str = "") -> Callable[[str], Any]:
        """「常に承認」の覚えを読み直す口：機器名から、今の設定ファイルと監査ログで効いている覚え（``AlwaysApproveSource`` の並び）を返す。
        承認の画面で「常に承認」を保存した後の次の1手から効かせるため、呼ぶたびにファイルを読み直す。読めなければ空（覚えを使わない＝聞き直す側）。
        direct（REQ-80）：直接つないだシリアルのタブでは、同じ仮の機器（名前は ``direct_name``）を入れて読む（覚えは「シリアル」フォルダに残っている）。"""
        locations = self._locations
        assert locations is not None

        def read(device_name: str) -> Any:
            paths = ProtectedPaths(locations.config_file, devices_path(locations), audit_log_path(locations))
            try:
                extra = dataclasses.replace(serial_direct.build_device(direct), name=direct_name) if direct is not None else None
                effective = guard.load_effective(paths, extra)
            except (ConfigError, DevicesFileError):
                return ()
            device = effective.devices.find_device(device_name)
            return effective.device(device).always_approve if device is not None else ()

        return read

    def _stage_reader(self) -> Callable[[], str]:
        """今効いている承認モード（全体。ファイルと監査ログから決める保護された設定の値）を、呼ぶたびに読み直す口（REQ-86。「常に承認」の読み直しの隣）。
        読めないときは例外のまま返す（送信ゲートが、作業の始めの値と最後に読めた値のうち厳しいほうを使う）。読むだけで、承認モードを変える口ではない。"""
        locations = self._locations
        assert locations is not None

        def read() -> str:
            paths = ProtectedPaths(locations.config_file, devices_path(locations), audit_log_path(locations))
            return guard.load_effective(paths).approval_stage.value

        return read

    # ---------------------------------------------------------------- 資料の添付（REQ-72）

    def _attach_pane(self, target: Target | None) -> tuple[AiPane | None, dict[str, Any] | None]:
        """資料を足す・外す・確認の画面を出すときの、タブの確かめ。足せないとき（開いていない・切れている・動いている最中）は理由を返す。
        接続していないタブの欄（REQ-97。``AppPaneTarget``）は、タブの接続の確かめを要らない（欄の番号は、ブリッジが振ったものだけ受けている）。"""
        if isinstance(target, AppPaneTarget):
            if self._locations is None:
                return None, failure(CODE_NO_SETTINGS, "設定フォルダが決まっていないため、資料を添えられません")
            with self._lock:
                pane = self._panes.get(target.gen)
                if pane is None:
                    pane = self._new_pane(target.gen)
                    self._panes[target.gen] = pane
            if pane.running or pane.reserved:
                return None, failure(CODE_ATTACH_RUNNING, "AI の作業が動いている間は、資料を足したり外したりできません")
            return pane, None
        problem = self._tab_problem(target)
        if problem is not None:
            return None, problem
        assert target is not None
        if self._locations is None:
            return None, failure(CODE_NO_SETTINGS, "設定フォルダが決まっていないため、資料を添えられません")
        with self._lock:
            pane = self._panes.get(target.gen)
            if pane is None:
                pane = self._new_pane(target.gen)
                self._panes[target.gen] = pane
        if pane.running or pane.reserved:
            return None, failure(CODE_ATTACH_RUNNING, "AI の作業が動いている間は、資料を足したり外したりできません")
        return pane, None

    @staticmethod
    def _attachment_view(pane: AiPane) -> list[dict[str, Any]]:
        """画面へ返す添付の一覧（要約と縮小画像だけ。本文・パスは返さない）。"""
        rows = pane.attachments.summaries()
        for row in rows:
            row["name"] = ai_view.shown(row["name"])
            row["warnings"] = [ai_view.shown(text) for text in row["warnings"]]
            row["sheets"] = [ai_view.shown(text) for text in row["sheets"]]
        return rows

    def attach_problem(self, target: Target | None) -> dict[str, Any] | None:
        """資料を足せるタブか（足せないときは理由）。何も変えない。"""
        return self._attach_pane(target)[1]

    def attach_state(self, target: Target | None) -> dict[str, Any]:
        """今の添付の一覧と、選んだ案件の箇所・前の資料（読むだけ）。タブが開いていなければ空。"""
        pane = self.pane(target.gen) if target is not None else None
        return {
            "ok": True, "attachments": self._attachment_view(pane) if pane is not None else [], "running": bool(pane and pane.running),
            **self._materials_state(pane),
        }

    @staticmethod
    def _material_row(material: Material) -> dict[str, Any]:
        return {
            "key": material.key, "name": ai_view.shown(material.name), "case": ai_view.shown(material.case),
            "source": ai_view.shown(material.source), "chars": len(material.raw_text), "secret_cells": material.secret_cells,
        }

    def _materials_state(self, pane: AiPane | None) -> dict[str, Any]:
        """画面へ返す、前の資料（carry。使える理由・使えない理由つき）。本文は返さない（名前・出典・文字数・印のセルの数だけ）。"""
        if pane is None:
            return {"carry": [], "carry_reason": ""}
        carry = pane.carry
        return {
            "carry":[self._material_row(m) for m in (carry.materials if carry is not None else ())],
            "carry_reason": ai_view.shown(pane.carry_reason),
        }

    def attach_file(self, target: Target | None, name: object, data: object) -> dict[str, Any]:
        """依頼の欄へドラッグ・貼り付けされたファイル1つを足す（REQ-75。ADR-0039 決定4）。

        画面の JS が読んだ名前と中身（base64 の文字）だけを受ける。**パスは受けない**。名前は最後の部分だけにして制御文字を除き、255文字までにする。
        形式（20の拡張子）・1ファイルの大きさ（20 MiB）は、中身を戻す前に確かめる（外れたら、読み取りの部品へ渡さない）。足せなかったときは、理由を ``results`` に入れて返す。
        足したら、確認の札は使えなくなる（内容が変わるため）。"""
        pane, problem = self._attach_pane(target)
        if problem is not None:
            return problem
        assert pane is not None
        shown_name = ai_view.shown(clean_file_name(name) or "?")
        row = self._check_dropped(name, data)
        if isinstance(row, str):
            return {"ok": True, "results": [{"name": shown_name, "ok": False, "text": row, "code": "rejected"}], "attachments": self._attachment_view(pane)}
        clean, content = row
        added = pane.attachments.add(clean, content)
        pane.gate.cancel()
        return {"ok": True, "results": [{"name": ai_view.shown(clean), "ok": added.ok, "text": ai_view.shown(added.text), "code": added.code}],
                "attachments": self._attachment_view(pane)}

    @staticmethod
    def _check_dropped(name: object, data: object) -> str | tuple[str, bytes]:
        """名前・形式・大きさ・base64 を確かめる。外れたら人に見せる文、通れば（きれいにした名前, 中身）。"""
        if not isinstance(name, str) or not isinstance(data, str):
            return attach_texts.error_text("invalid_name")
        clean = clean_file_name(name)
        try:
            check_name(clean)
        except AttachmentError as exc:
            return attach_texts.error_text(exc.code, exc.params)
        limit = attach_reading.Limits().max_file_bytes
        if len(data) > ((limit + 2) // 3) * 4 + 4:  # 中身を戻す（復号する）前に、文字の長さで断る
            return attach_texts.error_text("file_too_large")
        try:
            content = base64.b64decode(data, validate=True)
        except (ValueError, TypeError):
            return attach_texts.error_text(attach_texts.CODE_READ_FAILED)
        if len(content) > limit:
            return attach_texts.error_text("file_too_large")
        return clean, content

    def attach_remove(self, target: Target | None, item_id: object) -> dict[str, Any]:
        pane, problem = self._attach_pane(target)
        if problem is not None:
            return problem
        assert pane is not None
        if isinstance(item_id, bool) or not isinstance(item_id, int):
            return failure("invalid_input", "外す資料の番号が正しくありません")
        removed = pane.attachments.remove(item_id)
        pane.gate.cancel()
        return {"ok": removed.ok, "message": ai_view.shown(removed.text), "attachments": self._attachment_view(pane)}

    def attach_options(self, target: Target | None, item_id: object, options: object) -> dict[str, Any]:
        """範囲の指定（PDF のページ・シートとセル・行）を変えて読み直す。書き方が悪ければ、前の指定のまま理由を返す。"""
        if isinstance(target, AppPaneTarget):
            return failure("not_available", "接続していないタブでは、範囲の指定は使えません")
        pane, problem = self._attach_pane(target)
        if problem is not None:
            return problem
        assert pane is not None
        if isinstance(item_id, bool) or not isinstance(item_id, int) or not isinstance(options, dict):
            return failure("invalid_input", "範囲の指定が正しくありません")
        changed = pane.attachments.set_options(item_id, options)
        pane.gate.cancel()
        return {"ok": changed.ok, "message": ai_view.shown(changed.text), "attachments": self._attachment_view(pane)}

    def attach_cancel(self, target: Target | None) -> dict[str, Any]:
        """確認の画面で「キャンセル」：札を捨てる。何も送らない。"""
        pane = self.pane(target.gen) if target is not None else None
        if pane is not None:
            pane.gate.cancel()
        return {"ok": True}

    def _carry_extra(self, pane: AiPane, target: Target, destinations: Sequence[attach_confirm.Destination], use_carry: bool,
                     device_name: str | None = None) -> tuple[tuple[Material, ...], str]:
        """使う前の資料（使えるときだけ）と、使えない理由。確かめは、プレビューと札の照合のたびに行う：
        機器名が違えば引き継ぎを捨てる／いま求めた送り先の一覧（部品・プロファイル・モデル）が持っている一覧と全部同じときだけ使える。
        使う選択でなければ、資料は足さない（理由も空）。"""
        carry = pane.carry
        if carry is None:
            return (), ""
        if device_name is None:  # 直接つないだシリアル（REQ-80）は、機器名の代わりに仮の機器の名前を渡す
            device_name = target.device_name
        if carry.device != device_name:
            pane.carry = None
            pane.carry_reason = attach_texts.CARRY_DEVICE_CHANGED
            return (), pane.carry_reason
        if not use_carry:
            return (), ""
        now = {d.part: d.key for d in destinations}
        before = {key.part: key for key in carry.destinations}
        if now == before:
            pane.carry_reason = ""
            return carry.materials, ""
        differing = [part for part in dict.fromkeys((*before, *now)) if now.get(part) != before.get(part)]
        names = "・".join(f"「{part_label(part)}」" for part in differing)
        reason = f"{attach_texts.CARRY_DESTINATION_CHANGED}（違う処理：{names}）"
        pane.carry_reason = reason
        return (), reason

    def attach_preview(self, target: Target | None, ask: object, profile_id: object = None, *, raw: object = None,
                       send_images: object = False, use_carry: object = False, platform: object = None) -> dict[str, Any]:
        """確認の画面に出す中身を作る（送らない）。送り先・実際に送る文・画像・伏せた件数と、1回だけ使える札を返す。
        raw が None のときは既定（送り先が全部 PC 内なら原文）。選択を変えるたびに、プレビューと札を作り直す（前の札は使えなくなる）。
        添付のほか、選んだ案件の箇所と、使う印の入った前の資料も同じ確認に載せる（前の資料だけで使えないときは carry_unusable と理由）。
        platform（REQ-80）：直接つないだシリアルのタブで人が選んだ機種。選ばれていなければ、何も作らずに ``platform_required`` で断る。
        REQ-97：添付があり、依頼の文に登録の言葉があり、まだ見分けていないときは、確認の画面を作らずに ``decide_first``（先に、アプリの操作か調査かを見分ける）を返す。"""
        if isinstance(target, AppPaneTarget):
            return failure("not_available", "接続していないタブでは、送る前の確認のダイアログは使いません")
        pane, problem = self._attach_pane(target)
        if problem is not None:
            return problem
        assert target is not None and pane is not None
        if not isinstance(ask, str) or not ask.strip():
            return failure("bad_ask", "依頼内容を入力してください")
        direct = self._direct_for(target, platform)  # REQ-80：直接つないだシリアルで機種が無ければ、ここで断る（何も作らない）
        if isinstance(direct, dict):
            return direct
        carry_on = use_carry is True and pane.carry is not None
        if len(pane.attachments) == 0 and not carry_on:
            return failure(CODE_NO_ATTACHMENTS, "資料が添えられていません")
        if (self.app is not None and len(pane.attachments) > 0 and not carry_on and direct is None and app_flow.looks_like_register_request(ask)
                and pane.decided != pane.decided_key(ask)):
            return {"ok": True, "decide_first": True}  # 資料を送る前の確認は作らない（調査と決まったら、開始の側が「確認が要る」と返して、画面が確認を開き直す）
        pane.gate.cancel()  # 作り直す間、前の札は使えない
        context = self._attach_context(target, ask, profile_id, direct)
        if isinstance(context, dict):
            return context
        prepared, parts, router, profiles = context
        destinations = attach_confirm.compute_destinations(router, parts, prepared.gateway, prepared.protected.llm_local)
        device_name = prepared.request.device  # 機器一覧の機器なら機器名、直接つないだシリアルなら仮の機器の名前（REQ-80）
        carried, carry_reason = self._carry_extra(pane, target, destinations, use_carry is True, device_name)
        if carry_reason and len(pane.attachments) == 0 and not carried:
            return failure(CODE_CARRY_UNUSABLE, ai_view.shown(carry_reason), **self._materials_state(pane))  # carry_reason も入っている
        use_raw = raw if isinstance(raw, bool) else None
        shown = attach_confirm.build_preview(
            pane.attachments.items(), ask=ask, device=device_name, profile_id=prepared.profile_id, raw=use_raw,
            send_images=send_images is True, parts=parts, router=router, gateway=prepared.gateway, is_local=prepared.protected.llm_local,
            limits_of=self._limits_of(profiles), known_secrets=(), extra=carried, carry_reason=carry_reason,
            previous_request=self._previous_request_of(pane, prepared),
        )
        if isinstance(shown, attach_confirm.Problem):
            return failure(shown.code, ai_view.shown(shown.text))
        ticket = pane.gate.issue(shown.confirmed, use_carry=bool(carried))
        counts = shown.counts
        rows = [
            {"name": ai_view.shown(name), "chars": chars, "sha256": digest, "raw": was_raw}
            for name, chars, digest, was_raw in shown.attachments_chars
        ]
        if len(rows) == len(shown.sources):
            for row, source in zip(rows, shown.sources, strict=True):
                row.update(
                    origin=source["origin"], case=ai_view.shown(source["case"]), source=ai_view.shown(source["source"]),
                    secret_cells=source["secret_cells"], key=source["key"],
                )
        return {
            "ok": True, "token": ticket.token, "min_wait_seconds": attach_confirm.MIN_WAIT_SECONDS,
            "expires_seconds": int(attach_confirm.TICKET_TTL_SECONDS),
            "destinations": [{**row, "profile": ai_view.shown(row["profile"]), "model": ai_view.shown(row["model"])}
                              for row in attach_confirm.destinations_view(shown.destinations)],
            "default_raw": shown.default_raw, "raw": shown.raw, "send_images": shown.send_images,
            "images_selectable": shown.images_selectable, "images_reason": ai_view.shown(shown.images_reason),
            "image_count": len(shown.confirmed.images), "image_tokens": shown.image_tokens,
            "prompt": ai_view.full(shown.prompt), "next_step_excerpt": ai_view.full(shown.next_step_excerpt),
            "thumbnails": [{"name": ai_view.shown(name), "url": url} for name, url in shown.image_thumbnails],
            "counts": {"values_masked": counts.values_masked, "lines_dropped": counts.lines_dropped, "known_secrets": counts.known_secrets,
                       "extra_rules": counts.extra_rules, "total_lines": counts.total_lines},
            "attachments": rows,
            "truncated": [{"source": ai_view.shown(source), "omitted_lines": omitted} for source, omitted in shown.truncated],
            "raw_warning": attach_confirm.RAW_WARNING, "image_warning": attach_confirm.IMAGE_WARNING, "key_note": attach_confirm.API_KEY_NOTE,
            "secret_cells": shown.secret_cells, "carry_reason": ai_view.shown(shown.carry_reason), "use_carry": bool(carried),
        }

    def _attach_context(self, target: Target, ask: str, profile_id: object, direct: DirectSerial | None = None):  # noqa: ANN202
        """プレビュー・札の照合で使う、準備した流れ・部品・送り先を決める道具。作れなければ失敗の答え。"""
        assert self._locations is not None
        chosen = profile_id if isinstance(profile_id, str) and profile_id else None
        options = setup.options(self._locations, target.device_name, direct)
        if isinstance(options, setup.NotPrepared):
            return _not_prepared(options)
        if chosen is None and len(options.choices) > 1:
            return failure(
                CODE_PROFILE_REQUIRED, "フォルダが複数のプロファイルを許可しています。使用するプロファイルを選択してください",
                choices=[{"id": choice.id, "name": ai_view.shown(choice.name)} for choice in options.choices],
            )
        hooks = self._hooks
        prepared = setup.prepare(
            self._locations, device_name=target.device_name, ask=ask, profile_id=chosen, environ=hooks.environ, clock=hooks.clock,
            key_loader=hooks.key_loader, client_factory=hooks.client_factory, origin={"entrance": ENTRANCE},
            book=None, **({"direct": direct} if direct is not None else {}),
        )
        if isinstance(prepared, setup.NotPrepared):
            return _not_prepared(prepared)
        try:
            parts = flow.load_parts(hooks.places)
        except Exception:  # noqa: BLE001 - 部品を読めない（想定外）。何も送らない
            return failure("parts_error", "AI の処理を読み込めないので、確認の画面を作れません")
        roles = known_roles(prepared.config.llm)
        router = RoleRouter(gateway=prepared.gateway, device=prepared.request.device, main_id=prepared.profile_id, roles=roles)
        return prepared, parts, router, self._profiles_of()

    def _profiles_of(self) -> Any:
        assert self._locations is not None
        try:
            return load_profiles(profiles_path(self._locations))
        except LlmProfilesError:
            return None

    def _limits_of(self, profiles: Any) -> Callable[[str], InputLimits]:
        """送り先ごとの1回の入力の上限（本物の送信と同じ決め方。設定が読めなければ既定）。"""
        assert self._locations is not None
        try:
            usage = load_llm_usage(usage_settings_path(self._locations))
        except LlmUsageError:
            return lambda _pid: DEFAULT_INPUT_LIMITS

        def limits(profile_id: str) -> InputLimits:
            profile = profiles.get(profile_id) if profiles is not None else None
            return input_limits_of(profile, usage) if profile is not None else DEFAULT_INPUT_LIMITS

        return limits

    def _rebuild(self, target: Target, prepared: setup.Prepared, pane: AiPane, ask: str, raw: bool, send_images: bool,
                 use_carry: bool = False):  # noqa: ANN202
        """札を使うときに、今の内容・依頼の文・送り先で確認済みの中身を作り直す（札の中身と照合するため。前の資料は、札に結んだ選択で）。"""
        parts = flow.load_parts(self._hooks.places)
        roles = known_roles(prepared.config.llm)
        router = RoleRouter(gateway=prepared.gateway, device=prepared.request.device, main_id=prepared.profile_id, roles=roles)
        destinations = attach_confirm.compute_destinations(router, parts, prepared.gateway, prepared.protected.llm_local)
        carried, _reason = self._carry_extra(pane, target, destinations, use_carry, prepared.request.device)
        return attach_confirm.build_confirmed(
            pane.attachments.items(), raw=raw, send_images=send_images, destinations=destinations, ask=ask,
            device=prepared.request.device, profile_id=prepared.profile_id, extra=carried,
        )

    def carry_remove(self, target: Target | None, key: object) -> dict[str, Any]:
        """前の資料を1つ外す（外したものは、その場で捨てる）。"""
        pane, problem = self._attach_pane(target)
        if problem is not None:
            return problem
        assert pane is not None
        removed = False
        carry = pane.carry
        if carry is not None and isinstance(key, str):
            left = tuple(m for m in carry.materials if m.key != key)
            removed = len(left) != len(carry.materials)
            pane.carry = dataclasses.replace(carry, materials=left) if left else None
            if pane.carry is None:
                pane.carry_reason = ""
        pane.gate.cancel()
        return {"ok": removed, **self._materials_state(pane)}

    # ---------------------------------------------------------------- 動いている間

    def stop(self, gen: int) -> dict[str, Any]:
        pane = self.pane(gen)
        if pane is None or not pane.stop():
            return failure(CODE_NOT_RUNNING, "このタブでは、AI の作業は実行されていません")
        return {"ok": True}

    def manual(self, gen: int) -> dict[str, Any]:
        pane = self.pane(gen)
        if pane is not None and pane.running and pane.kind == WORK_APP:  # アプリの操作の間は、人の番に入る口が無い（受けずに理由を返す）
            return failure(CODE_MANUAL_APP, TEXT_MANUAL_APP)
        if pane is None or not pane.manual():
            return failure(CODE_NOT_RUNNING, "このタブでは、AI の作業は実行されていません")
        return {"ok": True}

    def resume(self, gen: int) -> dict[str, Any]:
        """［AI に戻す］（REQ-86）：人の番で待っている作業を、同じ作業のまま続けさせる。画面の確かめに外れたら、理由を返して人の番のままにする。"""
        pane = self.pane(gen)
        if pane is None:
            return failure(CODE_NOT_HUMAN_TURN, "今は人の番ではありません（AI に戻せるのは、人の番で待っているときだけです）")
        return pane.resume()

    def answer(self, gen: int, question_id: object, answer: object, binding_hash: object = None) -> dict[str, Any]:
        """画面の人の答えを受ける。そのタブの、今待っている問いの ID と一致するときだけ（``AiAsker.answer`` の条件）。"""
        pane = self.pane(gen)
        if pane is None:
            return failure("no_question", "現在、回答を待っている確認はありません")
        return pane.asker.answer(question_id, answer, binding_hash)

    def drawn(self, gen: int, question_id: object) -> dict[str, Any]:
        """画面が問いを描き終えた合図（2026-12-09）。そのタブの、今待っている問いの ID と合うときだけ受ける（``AiAsker.drawn``）。"""
        pane = self.pane(gen)
        if pane is None:
            return failure("no_question", "現在、回答を待っている確認はありません")
        return pane.asker.drawn(question_id)

    def standing_offer_of(self, gen: int, question_id: object) -> Any:
        """そのタブの、今待っている承認の問いの「常に承認」の申し出（ID が合うときだけ。無ければ None）。"""
        pane = self.pane(gen)
        return pane.asker.standing_offer_of(question_id) if pane is not None else None

    def mark_standing_saved(self, gen: int, question_id: object) -> bool:
        """その問いについて「常に承認」の保存が済んだと知らせる（ブリッジが、人が確認の画面で「変更する」を押して書けた後に呼ぶ）。"""
        pane = self.pane(gen)
        return pane.asker.mark_standing_saved(question_id) if pane is not None else False

    def cancel(self, gen: int, reason: str = "cancelled") -> None:
        pane = self.pane(gen)
        if pane is not None:
            pane.cancel(reason)

    def cancel_all(self, reason: str = "closing") -> None:
        for pane in self.panes().values():
            pane.cancel(reason)

    def forget(self, gen: int) -> None:
        """切れた接続・閉じたタブの欄を捨てる（動いていれば、先に取り消す。AI の資料の検索が動いていれば、それも止める。引き継ぎの資料もここで消える）。
        作業が動いている最中に呼ばれても壊さない：番号からは外す（もう答え・始めるは届かない）が、作業が止まるまでは覚えておき（join_all が待つ）、止まった後に捨てる。"""
        pane = self.pane(gen)
        if pane is not None:
            with pane._lock:  # noqa: SLF001
                pane.forgotten = True  # この欄では、もう始めない
        self.cancel(gen, "closed")
        with self._lock:
            popped = self._panes.pop(gen, None)
            if popped is not None and popped.busy:
                self._retired.add(popped)
        self._prune_retired()

    def join_all(self, timeout: float) -> None:
        """動いている AI の作業（調査の流れ・アプリの操作）のスレッドを全部、合計 timeout 秒まで待つ（アプリを閉じるとき、cancel_all の後にブリッジが呼ぶ）。
        始める前の確かめの間の欄は、確かめが終わる（始めるか断るか）まで待ってから、そのスレッドを待つ。待ち切れなければ、そのまま戻る（スレッドは daemon）。"""
        deadline = time.monotonic() + max(0.0, float(timeout))
        with self._lock:
            panes = [*self._panes.values(), *self._retired]
        for pane in panes:
            # 確かめの間・始めた直後（スレッドを作る前）は、スレッドが動き出すか、作業が終わるまで待つ
            while pane.busy and not (pane.thread is not None and pane.thread.is_alive()) and time.monotonic() < deadline:
                time.sleep(0.02)
            left = deadline - time.monotonic()
            if left <= 0:
                break
            pane.join(left)
        self._prune_retired()


__all__ = [
    "ATTENTION_APPROVAL",
    "ATTENTION_NONE",
    "ATTENTION_QUESTION",
    "ATTENTION_STOPPED",
    "AiHooks",
    "AiPane",
    "AiPanes",
    "HistoryEntry",
    "Target",
]
