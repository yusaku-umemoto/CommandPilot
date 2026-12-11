"""送信ゲート本体（ADR-0013 決定1〜4、ADR-0015、ADR-0016 決定1、ADR-0011・0012。REQ-37 の1回目：判定、REQ-42：実際に送る処理）。

AI が機器へ送る1手は、必ずここを通す。1回目の ``evaluate`` は、送る直前までの判定だけで、機器へは何も送らない。2回目の ``run`` は、判定 →（承認）→ 送る →
終わりを待つ → 結果を返す、までをする。呼ぶのは「1手を実行」（``tools/run_step.py``）だけ。

判定の順（ADR-0013 決定2）：
1. 機器を引く（機器一覧に無ければ止める。その場で打つ接続は ``Step.adhoc``）
2. コマンドが空・改行や制御文字（タブを含む。機器の補完で実行される文が変わるため）を含む、を断る（1度に1つずつ、の守り）。確認の質問への答え（``Step.reply``）も同じ。
   人の目に見えない文字（幅のない空白・文字の向きを変える文字・行区切り・全角空白や NBSP など。REQ-44）も、取り除く前の文字で見て断る（承認では通さない）
3. 画面の状態（全画面でない・打ちかけの文字が無い・プロンプトにいる）。外れたら人に渡す
4. 接続先の軽い確認（プロンプトのホスト名と機器一覧。合わなければ人に聞く。未登録なら「確かめていない」を結果に入れて進む）
5. 伏せ字の記号が入っていたら止める
6. 行ごとの分類
7. 「終わらない」の印があれば、断る（人には聞かない。承認でも通さない。まとまりに1行でもあれば全体を断る）
8. OK の要否（段階・分類・印・必ず承認）
9. 帳面の承認を使う／事前確認をやり直す／人に聞く（聞いたあとは、AI の番・接続・画面を見直す）
10. 送ってよい（送る文字は REQ-35 の目印を付ける部品で作る。機器のシェルの種類・目印を使わない設定と、シェルが変わるコマンドの利用者の追加を使う）

送る処理（``run``）の順（REQ-42）：AI の番があるか → 作業記録と監査ログがあるか → 端末ログに書けるか・人が一時停止していないか → 画面の写し →
判定 → 作業記録に「送ります」を書く → 送る → 札を待つ → 終わりを待つ（時間で打ち切らない。長く止まったら人に聞く）→ 送った後に接続先をもう一度確かめる。

**承認は人だけ**：承認の答えは、人に聞く口（``GatePort.ask_approval``）からだけ受ける。このクラスの作るとき・判定・送る・知らせの口に、承認済みを渡せる引数は無い
（試験が関数の形を調べて見張る）。CLI の引数・依頼のファイル・環境変数から承認を通す口は無い（このパッケージは環境変数を読まない）。
**Break を送る口は作らない**（ADR-0013 決定1 の5つ目）。**送れたか不明なら送り直さない**（4つの場面。どれも人に聞き、答えを作業記録に書く）。
承認は、このゲートの中の帳面（メモリだけ）に持ち、送ろうとした時点で消す。承認の後の見直し（AI の番・端末ログ・画面・接続先）で止まったときも消す。

流れ・CLI・画面・LLM は import しない（ADR-0004）。作業記録と監査ログは、書く口の型（``record.py``）で受け取る。
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Final

from commandpilot.safety.classify import (
    UNKNOWN_MANAGEMENT,
    Category,
    Classification,
    LlmJudgment,
    ManagementPath,
    Mark,
    NeverEndsExample,
    Reason,
    Rules,
    StandingRead,
    classify_batch,
)
from commandpilot.safety.classify.decision import decide
from commandpilot.safety.classify.types import heavier
from commandpilot.safety.gate import ai_shell as ai_shell_module
from commandpilot.safety.gate import approval, binding, exit_check, hidden_chars, reasons, record, target
from commandpilot.safety.gate.ai_shell import AiShell
from commandpilot.safety.gate import hop_form
from commandpilot.safety.gate.hop_form import HopPlan, HopRefusal, HopScope
from commandpilot.safety.gate.hop_route import (
    ACTION_IN_SESSION,
    ACTION_OPENED,
    HOSTKEY_NOTE_TEXT,
    OPTION_LABELS,
    ROUTE_ORDER_TEXT,
)
from commandpilot.safety.gate import link as link_module
from commandpilot.safety.gate.link import GateLink
from commandpilot.safety.gate.llm_flag import PASSWORD_SCREEN, LlmFlag, llm_flag
from commandpilot.safety.gate.mask_symbols import find_mask_symbols
from commandpilot.safety.gate.read_judge import FAIL_BAD_ANSWER, FAIL_EXCEPTION, ReadJudge, ReadJudgment
from commandpilot.safety.gate.port import (
    HANDOVER_CONFIRM,
    HANDOVER_CONTINUATION,
    HANDOVER_FULLSCREEN,
    HANDOVER_PAGER,
    HANDOVER_PASSWORD,
    HANDOVER_UNCLASSIFIED,
    SCENE_DISCONNECT_AFTER_SENT,
    SCENE_DISCONNECT_WHILE_AWAITING_APPROVAL,
    SCENE_DISCONNECT_WHILE_SENDING,
    SCENE_TICKET_UNKNOWN,
    ApprovalChoice,
    ApprovalQuestion,
    GatePort,
    HandoverQuestion,
    HopView,
    LineView,
    LongStallQuestion,
    NoAnswer,
    PatternView,
    SendUnknownQuestion,
    StallChoice,
    StandingOffer,
    StopKind,
    TargetChoice,
    TargetMismatchQuestion,
)
from commandpilot.safety.gate.result import (
    ANSWERED_BY_HUMAN,
    ANSWERED_BY_LEDGER,
    ApprovalInfo,
    GateResult,
    GateStatus,
    ReconfirmNotice,
    SendLine,
)
from commandpilot.safety.gate.run_result import (
    CHANGE_PROMPT,
    CHANGE_SHELL,
    CHANGE_TARGET,
    TICKET_SENT,
    TICKET_UNKNOWN,
    LineOutcome,
    PagerCount,
    RunResult,
    RunStatus,
)
from commandpilot.safety.gate.screen import ScreenState, check_screen
from commandpilot.safety.gate.send_view import build_send_view
from commandpilot.safety.gate.step import SendMode, Step
from commandpilot.safety.gate.waiting import WaitSettings
from commandpilot.safety.protected.guard import Effective
from commandpilot.settings.config import ApprovalStage, Config
from commandpilot.settings.devices.model import Device, effective_hostname
from commandpilot.settings.devices.model import APPROVE_HOP, APPROVE_UNKNOWN, AlwaysApprove, FieldError
from commandpilot.settings.devices.model import folder_text as model_folder_text
from commandpilot.settings.devices.model import effective_shell as model_effective_shell
from commandpilot.terminal.completion import defaults as completion_defaults
from commandpilot.terminal.completion.classify import CONFIRM, CONTINUATION, FULLSCREEN, PAGER, PASSWORD
from commandpilot.terminal.completion import prompt_track
from commandpilot.terminal.completion.prompt import split_prompt_line
from commandpilot.terminal.completion.marker import MarkedCommand, new_marker_id, prepare
from commandpilot.terminal.completion.shell_change import is_shell_change
from commandpilot.terminal.completion.watch import (
    BY_MARKER,
    FINISHED,
    PROMPT_CHANGED,
    REASON_NO_MARKER_SIGNAL,
    SHELL_CHANGED,
    UNKNOWN,
    WAITING,
    CommandWatch,
    Verdict,
)

# 機器の設定が無いとき（その場で打つ接続）のシェルの種類
DEFAULT_SHELL: Final = completion_defaults.DEFAULT_SHELL


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _prompt_mode(screen: ScreenState) -> str | None:
    """画面のプロンプトのモードの部分（``R1(config-if)#`` なら ``config-if``）。分類の部品に渡す（ネットワーク機器の一覧だけが使う）。

    覚えているプロンプトのモードと、最後の行のモードの両方を見て、``config`` を含むほうを採る（どちらかが設定モードなら設定モードとして扱う。安全側）。
    """
    modes: list[str] = []
    parts = split_prompt_line(screen.last_line)
    if parts is not None and parts[1]:
        modes.append(parts[1])
    if screen.prompt.mode:
        modes.append(screen.prompt.mode)
    for mode in modes:
        if "config" in mode.lower():
            return mode
    return modes[0] if modes else None


def _is_control(char: str) -> bool:
    # タブも断る：機器の readline の補完で、分類・承認した文と実際に実行される文が食い違う（``cat /etc/shado\t`` が ``/etc/shadow`` になる）
    return unicodedata.category(char) == "Cc"


_TAB_DETAIL: Final = "タブが入っています（機器の補完で、承認した文と違う文が実行されるおそれがあります）"


class _SendUnknown(Exception):
    """判定の途中で「送れたか不明」の場面になった（承認待ちの間に切れた）。``run`` が受けて、人に聞く。"""

    def __init__(self, scene: str) -> None:
        super().__init__(scene)
        self.scene = scene


@dataclass
class _Run:
    """1回の ``run`` の間だけ持つもの（判定の途中の出来事を、作業記録と監査ログに書くため）。"""

    link: GateLink
    step: Step


_STAGE_STRICTNESS: Final = {ApprovalStage.MANUAL: 2, ApprovalStage.SEMI_AUTO: 1, ApprovalStage.AUTO: 0}  # 厳しいほうが大きい（承認モードの読み直しで、読めないときに使う）


class SendGate:
    def __init__(
        self,
        *,
        rules: Rules,
        protected: Effective,
        config: Config,
        human: GatePort,
        clock: Callable[[], datetime] | None = None,
        id_factory: Callable[[], str] = new_marker_id,
        task_id: str = "",
        record: record.RecordSink | None = None,  # noqa: A002 - 作業記録の口（ゲートは作業記録を import しない）
        audit: record.AuditSink | None = None,
        waiting: WaitSettings | None = None,
        known_secrets: Sequence[str] = (),
        read_judge: ReadJudge | None = None,
        ai_shell: AiShell | None = None,
        standing_reads: Callable[[str], Sequence[Any]] | None = None,
        hop: HopScope | None = None,
        stage_reader: Callable[[], Any] | None = None,
        on_stage_change: Callable[[ApprovalStage, ApprovalStage], None] | None = None,
    ) -> None:
        # stage_reader（REQ-86。画面の AI の欄だけが渡す）：今効いている承認モード（``ApprovalStage`` かその値の文字）を読み直す口。1つのコマンドの判定のたびに1回だけ読み、
        # その判定の中（承認が要るか・承認の結び付け・承認の画面・記録）は同じ値を使う。読めないとき（例外・知らない値）は、作業の始めの値と最後に読めた値のうち厳しいほうを使う。
        # 渡さなければ（CLI・実験室）、渡された保護された設定の作業の始めの値のまま（今までと同じ）。承認済みを渡す口ではない
        self._stage_reader = stage_reader
        self._on_stage_change = on_stage_change  # 読み直した値が前の判定と違ったときに（前・後）で呼ぶ（記録・画面の知らせ用。承認を通す口ではない）
        self._stage_start = protected.approval_stage
        self._stage_last = protected.approval_stage
        self._stage_now = protected.approval_stage
        # hop（REQ-65）：渡したときだけ、乗り込みの形の行を別の決まりで扱う（乗り込み元用）か、乗り込みの形の行を「1段だけ」で止める（行き先用）。
        # 承認済みを渡す口ではない（None なら、今までと同じ動き）
        self._hop = hop
        # ai_shell（REQ-63）：AI 用のシェル（まっさらな sh）の部品。渡したときだけ、確かめの済んだ中にいる間の決まり（接続先の確認・全部人の承認・常に承認）が効く。
        # standing_reads：機器名から「常に承認」の覚えた一覧（``AlwaysApproveSource`` の並び）を読み直す口。無ければ、渡された保護された設定の効く値を使う。
        # どちらも承認済みを渡す口ではない（承認の答えは、人に聞く口からだけ）
        self._ai_shell = ai_shell
        self._standing_reads = standing_reads
        self._rules = rules
        self._protected = protected
        self._config = config
        self._human = human
        self._clock = clock if clock is not None else _utc_now
        self._id_factory = id_factory
        self._task_id = task_id
        self._ledger = binding.ApprovalLedger(self._clock, config.safety.reconfirm_minutes)
        self._events = _events_of(record, known_secrets)
        self._audit = audit
        self._waiting = waiting if waiting is not None else WaitSettings()
        # 判定役（ADR-0030）：作るときに任意で受け取る（判定の結果を渡す引数は、1手の中身・送る処理には無い）。
        # 同じ作業（このゲート1つ）の中の同じ文の判定は覚えて使い回す（作業をまたがない・失敗は覚えない）
        self._read_judge = read_judge
        self._judge_memory: dict[tuple[str, str], ReadJudgment] = {}

    # ---- 判定 ----

    def evaluate(self, step: Step, screen: ScreenState, *, management: ManagementPath = UNKNOWN_MANAGEMENT) -> GateResult:
        """1手を判定する。機器へは何も送らない。"""
        return self._judge(step, screen, management, None)

    def _refresh_stage(self) -> None:
        """1つのコマンドの判定の最初に、今の承認モードを1回だけ読む（``stage_reader`` を渡されたときだけ）。読めなければ、厳しいほう（作業の始めの値と最後に読めた値）。"""
        if self._stage_reader is None:
            return
        try:
            read = self._stage_reader()
            stage = read if isinstance(read, ApprovalStage) else ApprovalStage(str(read))
        except Exception:  # noqa: BLE001 - 設定のファイルが壊れた・知らない値など。安全な側へ倒す
            stage = self._stage_start if _STAGE_STRICTNESS[self._stage_start] >= _STAGE_STRICTNESS[self._stage_last] else self._stage_last
        else:
            self._stage_last = stage
        before = self._stage_now
        self._stage_now = stage
        if stage is not before and self._on_stage_change is not None:
            try:
                self._on_stage_change(before, stage)
            except Exception:  # noqa: BLE001 - 知らせの誤りで判定を止めない
                pass

    @property
    def stage_now(self) -> ApprovalStage:
        """今の判定に使っている承認モード（``stage_reader`` を渡していなければ、作業の始めの値のまま）。"""
        return self._stage_now

    def _judge(self, step: Step, screen: ScreenState, management: ManagementPath, run: _Run | None) -> GateResult:
        self._refresh_stage()
        device = self._protected.devices.find_device(step.device)
        if device is None and not step.adhoc:
            return self._stop(GateStatus.REFUSED, step.device, reasons.UNKNOWN_DEVICE, detail=f"機器の名前: {step.device}")
        if device is not None:
            name = device.name
            safety = self._protected.device(device)
            hostname = effective_hostname(device)
            adhoc = False
        else:
            name = step.device
            safety = self._protected.adhoc()
            hostname = None
            adhoc = True

        refusal = self._check_text(step, name, hostname)
        if refusal is not None:
            return refusal
        commands = tuple(command.strip() for command in step.commands)

        checked = check_screen(screen)
        if not checked.ok:
            assert checked.reason is not None and checked.handover_kind is not None
            self._hand_over(HandoverQuestion(name, checked.handover_kind, command=commands[0], detail=checked.detail), run)
            return self._stop(GateStatus.NEEDS_HUMAN, name, checked.reason, hostname=hostname, detail=checked.detail)

        notes: list[str] = []
        found = self._target_check(screen.prompt, hostname)
        if found.status == target.MISMATCH:
            assert found.registered_host is not None
            choice = self._ask(
                self._human.ask_target_mismatch,
                TargetMismatchQuestion(name, found.prompt_host, found.registered_host, screen.last_line,
                                       registered_origin=self._origin_of(name)),
                run,
                "target_mismatch",
            )
            if choice is not TargetChoice.CONTINUE:
                self._audit_target(run, name, found, "before")  # 止めた結果も残す（書けなくても止まる）
                return self._stop(GateStatus.NEEDS_HUMAN, name, reasons.TARGET_MISMATCH, hostname=hostname, target=found,
                                  detail=f"プロンプトのホスト名: {found.prompt_host or '（読めません）'} / {self._origin_label(name)}: {found.registered_host}")
            found = replace(found, status=target.MISMATCH_CONTINUED)
            notes.append("接続先が一致しないまま、人が続行を選択しました（ステップごとに確認します）")
        elif found.status == target.UNVERIFIED:
            notes.append("ホスト名が未登録のため、接続先は確認していません")
        if run is not None and not self._audit_target(run, name, found, "before"):
            return self._stop(GateStatus.REFUSED, name, reasons.AUDIT_UNWRITABLE, hostname=hostname, target=found, notes=notes)

        for command in commands:
            symbols = find_mask_symbols(command)
            if symbols:
                return self._stop(GateStatus.REFUSED, name, reasons.MASK_SYMBOL, hostname=hostname, target=found, notes=notes,
                                  detail="見つかった記号: " + "・".join(symbols))
        if step.reply is not None:
            symbols = find_mask_symbols(step.reply)
            if symbols:
                return self._stop(GateStatus.REFUSED, name, reasons.MASK_SYMBOL, hostname=hostname, target=found, notes=notes,
                                  detail="確認の質問への答えに、見つかった記号: " + "・".join(symbols))

        # 乗り込みの形の行（REQ-65）：当たる機器が1台で、行き先のフォルダが主のプロファイルを許していれば、ユーザーを足した後の文に差し替える
        hop_plan: HopPlan | None = None
        decided_hop = self._hop_decide(step, commands, name, device)
        if isinstance(decided_hop, HopRefusal):
            return self._stop(GateStatus.REFUSED, name, decided_hop.code, hostname=hostname, target=found, notes=notes, detail=decided_hop.detail)
        if decided_hop is not None:
            hop_plan = decided_hop
            commands = (hop_plan.text,)

        standing = self._standing_for(name, safety, adhoc, device)
        try:
            lines = classify_batch(
                commands, rules=self._rules, management=management, prompt_mode=_prompt_mode(screen), reply=step.reply,
                standing_reads=standing,
            )
        except Exception as exc:  # noqa: BLE001 - 分類の部品の思わぬ誤り：分類できない文は送らない（人に回す）
            return self._stop(GateStatus.REFUSED, name, reasons.NEEDS_HUMAN, hostname=hostname, target=found, notes=notes,
                              detail=f"コマンドの分類でエラーが起きたため、送信していません（{type(exc).__name__}）")
        if hop_plan is not None:
            lines = self._mark_hop_lines(lines)  # 例外：シェルが変わるコマンドの決まり・判定役・「常に許可」を当てない
            judge_written = True
        else:
            lines = self._apply_shell_change(lines)
            lines = self._apply_second_hop(lines)
            lines, judge_written = self._judge_reads(lines, name, safety, adhoc, screen, run)
        if not judge_written:
            return self._stop(GateStatus.REFUSED, name, reasons.RECORD_UNWRITABLE, hostname=hostname, target=found, notes=notes)
        flag = llm_flag(lines, has_folder_permission=safety.any_llm, adhoc=adhoc)

        endless = [line for line in lines if line.has(Mark.NEVER_ENDS)]
        if endless:
            return self._stop(
                GateStatus.REFUSED, name, reasons.NEVER_ENDS, hostname=hostname, lines=lines, target=found, llm=flag, notes=notes,
                detail="終わらない形: " + "・".join(line.command for line in endless),
                examples=_examples(endless),
            )

        shell_reason = self._ai_shell_reason()
        dest_must = True
        if hop_plan is not None:
            dest_device = self._protected.devices.find_device(hop_plan.dest)
            dest_must = bool(self._protected.device(dest_device).must_approve.get(APPROVE_HOP, True)) if dest_device is not None else True
        need = approval.decide(
            self._stage_now, lines, safety.must_approve, self._config.comfort.approval_unit, ai_shell_reason=shell_reason,
            hop=hop_plan is not None, hop_dest_must=dest_must,
        )
        if need.unit_note:
            notes.append(need.unit_note)
        sends = self._prepare_hop_send(hop_plan) if hop_plan is not None else self._prepare_send(commands, device)
        common = {"hostname": hostname, "lines": lines, "target": found, "llm": flag, "send": sends, "batch": step.batch, "hop": hop_plan}
        info = self._info(need, None, None)
        if run is not None and not self._must(
            record.JUDGED, device=name, hostname=hostname, lines=[self._line_fields(line) for line in lines], approval_required=need.required,
            reason_codes=[reason.code for reason in need.reasons], notes=list(notes), llm_allowed=flag.allowed,
            llm_reasons=list(flag.reasons),
        ):
            return self._stop(GateStatus.REFUSED, name, reasons.RECORD_UNWRITABLE, hostname=hostname, target=found, notes=notes)
        if not need.required:
            if run is not None:
                self._record_standing_used(name, lines)
            return self._result(GateStatus.READY, name, approval=info, notes=notes, **common)

        digest = binding.binding_hash(
            device=name, hostname=hostname, commands=commands, lines=lines,
            stage=self._stage_now, unit=need.unit_configured,  # 設定の値を入れる（変えたら承認し直し）
            hop=hop_plan.dest if hop_plan is not None else None,
        )
        state = self._ledger.status(name, digest)
        if state == binding.VALID:
            if run is not None:
                self._events.put(record.APPROVAL_GRANTED, device=name, binding_hash=digest, by=ANSWERED_BY_LEDGER)
            return self._result(GateStatus.READY, name, approval=self._info(need, ANSWERED_BY_LEDGER, digest), notes=notes, **common)
        if state == binding.RECONFIRM:
            return self._stop(GateStatus.RECONFIRM, name, reasons.RECONFIRM, approval=self._info(need, None, digest), notes=notes, **common)

        question = ApprovalQuestion(
            device=name,
            hostname=hostname,
            stage=self._stage_now.value,
            stage_label=approval.STAGE_LABELS[self._stage_now],
            unit_configured=need.unit_configured.value,
            unit_effective=need.unit_effective.value,
            unit_note=need.unit_note,
            commands=commands,
            send_texts=tuple(line.text for line in sends),
            lines=tuple(_view(line, self._rules.os_kind) for line in lines),
            send_views=tuple(build_send_view(send.raw, send.text, send.marker_id) for send in sends),
            need_reasons=tuple(reason.text for reason in need.reasons),
            need_lines=tuple(sorted({reason.line for reason in need.reasons if reason.line > 0})),
            heavy_read=need.heavy_read,
            must_off=need.must_off,
            batch=step.batch,
            binding_hash=digest,
            standing_offer=None if hop_plan is not None else self._standing_offer(step, name, device, safety, adhoc, commands, lines, screen, management, standing),
            ai_shell_note=shell_reason or "",
            hop=self._hop_view(hop_plan),
        )
        if run is not None and not self._must(record.APPROVAL_ASKED, device=name, binding_hash=digest, subject="command"):
            return self._stop(GateStatus.REFUSED, name, reasons.RECORD_UNWRITABLE, approval=self._info(need, None, digest), notes=notes, **common)
        answer = self._ask(self._human.ask_approval, question)
        if answer is ApprovalChoice.APPROVE or answer is ApprovalChoice.APPROVE_ALWAYS:
            if run is None and self._audit is not None and not self._audit_approval(
                name, hostname, digest, True, need, lines, step.batch, "command"
            ):
                # 判定だけ（送らない）の呼び出しでも、帳面に書く承認は監査ログに残してから。残せなければ帳面に書かない
                return self._stop(GateStatus.REFUSED, name, reasons.AUDIT_UNWRITABLE, approval=self._info(need, None, digest), notes=notes, **common)
            self._ledger.grant(name, digest)
            if run is not None:
                failure = self._after_approval(
                    run, name, hostname, digest, need, lines, step, found, always=answer is ApprovalChoice.APPROVE_ALWAYS
                )
                if failure is not None:
                    # 承認の後の見直しで止まった（AI の番・端末ログ・画面・接続先）：この承認は捨てる。同じ文を後で出し直しても、人に聞き直す
                    self._ledger.consume(name, digest)
                    return replace(failure, approval=self._info(need, None, digest), lines=lines, llm=flag, notes=tuple(notes) + failure.notes)
            return self._result(GateStatus.READY, name, approval=self._info(need, ANSWERED_BY_HUMAN, digest), notes=notes, **common)
        info = self._info(need, None, digest)
        if answer is ApprovalChoice.DECLINE:
            if run is not None:
                self._audit_approval(name, hostname, digest, False, need, lines, step.batch, "command")  # 断ったことも残す（書けなくても止まる）
                self._events.put(record.APPROVAL_DECLINED, device=name, binding_hash=digest, subject="command")
            return self._stop(GateStatus.REFUSED, name, reasons.DECLINED, approval=info, notes=notes, **common)
        if isinstance(answer, NoAnswer) and answer.stop is StopKind.AWAITING_APPROVAL:
            return self._stop(GateStatus.AWAITING_APPROVAL, name, reasons.AWAITING_APPROVAL, approval=info, notes=notes, **common)
        return self._stop(GateStatus.NEEDS_HUMAN, name, reasons.NEEDS_HUMAN, approval=info, notes=notes, **common)

    # ---- 判定役（ADR-0030。REQ-38）----

    def _judge_reads(
        self, lines: tuple[Classification, ...], device: str, safety: Any, adhoc: bool, screen: ScreenState, run: _Run | None
    ) -> tuple[tuple[Classification, ...], bool]:
        """一覧に当たらない行を、判定役に「読み取りか」聞く。(行, 作業記録に書けたか)。書けないのは、送る処理の中で「判定の出来事」を書けなかったときだけ（呼ぶ側が止める）。

        聞くのは、次を全部満たすときだけ：判定役が渡されている・行が「判定役に聞いてよい行」（分類器が付ける）・その場で打つ接続でない・
        機器のフォルダに LLM の許可がある・画面の確かめを通っていて（呼ぶ前に済んでいる）プロンプトにモードが無い（ふだんのプロンプト）。
        「読み取り」と答えたときだけ、分類を読み取りにして「LLM の判定」を付ける。「変更」「わからない」・失敗は「わからない」のまま。
        """
        # モードは、分類と同じ見方（覚えたプロンプトと最後の行の両方）で見る。どちらかにモードがあれば聞かない
        if self._read_judge is None or adhoc or not safety.any_llm or screen.prompt.mode is not None or _prompt_mode(screen) is not None:
            return lines, True
        judged: list[Classification] = []
        for line in lines:
            if not line.judge_eligible or line.llm_judgment is not None:
                judged.append(line)
                continue
            answer, reused = self._ask_read_judge(line.command)
            masked_reason = self._events.masked(answer.reason)
            if run is not None and not self._must(
                record.READ_JUDGED, device=device, command=self._events.masked(line.command), verdict=answer.verdict, reason=masked_reason,
                model=answer.model, part=answer.part, part_version=answer.part_version, reused=reused, failure=answer.failure,
                list_candidate=answer.is_read,
            ):
                return lines, False
            if answer.is_read:
                judgment = LlmJudgment(masked_reason, answer.model, answer.part, answer.part_version)
                line = replace(
                    line, category=Category.READ, judge_eligible=False, llm_judgment=judgment,
                    reasons=(*line.reasons, Reason("パーツ", "LLM の判定", answer.part, judgment.text())),
                )
            judged.append(line)
        return tuple(judged), True

    def _ask_read_judge(self, command: str) -> tuple[ReadJudgment, bool]:
        """判定役に1行を聞く（同じ作業の中の同じ文は、覚えた答えを使う）。口が例外を出す・形の違う答えを返すときは「わからない」。"""
        assert self._read_judge is not None
        key = (self._rules.os_kind, command.strip())
        remembered = self._judge_memory.get(key)
        if remembered is not None:
            return remembered, True
        try:
            answer = self._read_judge.judge(key[1], key[0])
        except Exception:
            answer = ReadJudgment.failed(FAIL_EXCEPTION)
        if not isinstance(answer, ReadJudgment):
            answer = ReadJudgment.failed(FAIL_BAD_ANSWER)
        if answer.failure is None:
            self._judge_memory[key] = answer
        return answer, False

    def _line_fields(self, line: Classification) -> dict[str, object]:
        """作業記録（判定の出来事）に書く、1行ぶんの分類。理由は伏せ字を通す。"""
        fields: dict[str, object] = {
            "category": line.category.value, "marks": sorted(mark.value for mark in line.marks), "opaque": line.opaque,
            "llm_judgment": None,
        }
        if line.llm_judgment is not None:
            fields["llm_judgment"] = {"model": line.llm_judgment.model, "reason": self._events.masked(line.llm_judgment.reason)}
        if line.standing is not None:  # 「常に承認」に当たった先頭の語の並び（REQ-63）
            fields["standing"] = {
                "folder": line.standing.folder, "words": list(line.standing.words), "rest": line.standing.rest,
                "options": list(line.standing.options),
            }
        return fields

    def _after_approval(
        self,
        run: _Run,
        name: str,
        hostname: str | None,
        digest: str,
        need: approval.ApprovalNeed,
        lines: Sequence[Classification],
        step: Step,
        found: target.TargetCheck,
        *,
        always: bool = False,
    ) -> GateResult | None:
        """承認を受けたあと：監査ログと作業記録に書き、AI の番・接続・画面を見直す。送れないなら止めた結果（送らない）。切れていたら ``_SendUnknown``。"""
        if not self._audit_approval(name, hostname, digest, True, need, lines, step.batch, "command"):
            self._ledger.consume(name, digest)  # 監査ログに残せなかった承認は、あとから使えないようにする
            return self._stop(GateStatus.REFUSED, name, reasons.AUDIT_UNWRITABLE)
        extra: dict[str, Any] = {"standing_saved": True} if always else {}  # 「常に承認」：人に聞く口が、覚えを保存し終えている（REQ-63）
        if not self._must(record.APPROVAL_GRANTED, device=name, binding_hash=digest, by=ANSWERED_BY_HUMAN, **extra):
            self._ledger.consume(name, digest)
            return self._stop(GateStatus.REFUSED, name, reasons.RECORD_UNWRITABLE)
        link = run.link
        if link.is_closed:  # 承認を待っている間に切れた（自動ログアウトを含む）：送れたか不明の3つ目の場面。承認は送ろうとした時点で消す
            self._ledger.consume(name, digest)
            raise _SendUnknown(SCENE_DISCONNECT_WHILE_AWAITING_APPROVAL)
        if not link.has_turn:
            return self._stop(GateStatus.NEEDS_HUMAN, name, reasons.NO_TURN, hostname=hostname, detail=link.turn_problem or "承認を待っている間に AI の操作権が解除されました")
        problem = link.log_problem()
        if problem is not None:
            code = reasons.LOG_PAUSED if problem == link_module.LOG_PAUSED else reasons.LOG_UNWRITABLE
            return self._stop(GateStatus.NEEDS_HUMAN, name, code, hostname=hostname)
        screen = link.screen_state()
        if screen is None:
            return self._stop(GateStatus.NEEDS_HUMAN, name, reasons.SCREEN_UNREADABLE, hostname=hostname)
        checked = check_screen(screen)
        if not checked.ok:  # つながったまま画面だけが変わった：送らずに人に渡す（送っていないことがはっきりしている）
            assert checked.reason is not None and checked.handover_kind is not None
            self._hand_over(HandoverQuestion(name, checked.handover_kind, command=step.commands[0].strip(), detail=checked.detail), run)
            return self._stop(GateStatus.NEEDS_HUMAN, name, checked.reason, hostname=hostname, detail=checked.detail or "承認を待っている間に画面が変わりました")
        again = self._target_check(screen.prompt, hostname)
        if again.status == target.MISMATCH and found.status != target.MISMATCH_CONTINUED:
            return self._stop(GateStatus.NEEDS_HUMAN, name, reasons.TARGET_MISMATCH, hostname=hostname, target=again,
                              detail=f"承認を待っている間に、プロンプトのホスト名が{self._origin_label(name)}と合わなくなりました")
        return None

    # ---- 事前確認のやり直しの知らせ・送ったあとの書き留め（呼ぶのは流れ・送る処理） ----

    def precheck_redone(self, device: str) -> ReconfirmNotice:
        """流れから「事前確認をやり直した」と知らされたとき、承認の時計を戻す。**時計を戻すだけ**で、承認はできない。

        受け取るのは機器名だけ。やり直し待ちの承認が無い・やり直しを求めたあとに同じ機器へ読み取りが終わっていない、のときは断る（理由つき）。
        作業記録に、作業の ID・機器・時刻・受けたかを書く（書けなくても知らせの結果は変わらない）。
        """
        found = self._protected.devices.find_device(device)
        name = found.name if found is not None else device
        notice = self._ledger.precheck_redone(name)
        result = ReconfirmNotice(
            accepted=notice.accepted,
            device=name,
            at=self._clock(),
            task_id=self._task_id,
            reset_count=notice.reset_count,
            stop=reasons.REASONS[notice.reason] if notice.reason is not None else None,
        )
        self._events.put(
            record.PRECHECK_REDONE, task=self._task_id or self._events.task_id, device=name, at=result.at.isoformat(),
            accepted=result.accepted, reset_count=result.reset_count, stop=result.stop.code if result.stop is not None else None,
        )
        return result

    def record_sent(self, result: GateResult) -> None:
        """送ったので、その結果に使った承認を消す（1つの承認は1回の送信にだけ使う）。"""
        if result.ready and result.approval is not None and result.approval.binding_hash is not None:
            self._ledger.consume(result.device, result.approval.binding_hash)

    def record_read_finished(self, result: GateResult) -> None:
        """ゲートを通した読み取り（全部の行が読み取り）が終わったことを書き留める。"""
        if result.ready and result.send and result.lines and all(line.category is Category.READ for line in result.lines):
            self._ledger.note_read_finished(result.device)

    # ---- AI 用のシェル・常に承認（REQ-63） ----

    def _ai_shell_reason(self) -> str | None:
        """AI 用のシェルの確かめが通らなかった・外へ出た、の理由。あれば、AI の作業は読み取りも含めて全部人の承認（approval.decide が使う）。"""
        return self._ai_shell.state.manual_reason if self._ai_shell is not None else None

    def _origin_of(self, name: str) -> str:
        """接続先の確かめで比べる相手の出どころ（REQ-80）：直接つないだシリアルの仮の機器なら、調査を始めたときのプロンプトの名前。それ以外は機器一覧の登録。"""
        is_direct = getattr(self._protected, "is_direct_serial", None)
        return target.ORIGIN_START_PROMPT if callable(is_direct) and is_direct(name) else target.ORIGIN_REGISTERED

    def _origin_label(self, name: str) -> str:
        return target.registered_label(self._origin_of(name))

    def _target_check(self, prompt: Any, hostname: str | None) -> target.TargetCheck:
        """接続先の軽い確認。AI 用のシェルの中にいる間は、プロンプトにホスト名が無いので、立ち上げの直前の確認の結果を使う（覚えたプロンプトが同じ間だけ）。"""
        shell = self._ai_shell
        if shell is not None and shell.state.in_prompt(prompt) and shell.state.target is not None:
            return shell.state.target
        return target.check_target(prompt, hostname, self._rules.os_kind)

    def _note_prompt_after(self, status: RunStatus, link: GateLink, device: str) -> None:
        """送った後のプロンプトが AI 用のシェルのものでなければ、外へ出たとみなす（そのあとの AI のコマンドは全部人の承認）。"""
        shell = self._ai_shell
        if shell is None or not shell.state.inside:
            return
        if status is RunStatus.CHANGED or link.prompt.base != shell.state.prompt_base:
            self._mark_shell_left(device)

    def _mark_shell_left(self, device: str) -> None:
        shell = self._ai_shell
        if shell is None or not shell.state.inside:
            return
        shell.left_outside()
        self._events.put(record.AI_SHELL_LEFT, device=device, nonce=shell.state.nonce, reason=ai_shell_module.LEFT_OUTSIDE)

    def _standing_entries(self, name: str, safety: Any) -> Sequence[Any]:
        if self._standing_reads is not None:
            try:
                return tuple(self._standing_reads(name))
            except Exception:
                return ()  # 読み直せないときは、覚えを使わない（聞き直す側＝安全側）
        return tuple(getattr(safety, "always_approve", ()))

    def _standing_for(self, name: str, safety: Any, adhoc: bool, device: Device | None) -> tuple[StandingRead, ...]:
        """今の1手に効かせる「常に承認」の一覧。次を全部満たすときだけ：確かめの済んだ AI 用のシェルの中・「シェルの設定を読み込む」がオフ・
        フォルダの「必ず承認：わからない」がオフ・機器がフォルダに入っている。満たさなければ空（一覧を覚えていても使わない）。"""
        shell = self._ai_shell
        if shell is None or not shell.state.active or adhoc or device is None:
            return ()
        if getattr(safety, "ai_shell_load_rc", False) or bool(safety.must_approve.get(APPROVE_UNKNOWN, True)):
            return ()
        reads = []
        for source in self._standing_entries(name, safety):
            entry = source.entry
            reads.append(StandingRead(model_folder_text(source.folder), tuple(entry.words), bool(entry.rest), tuple(entry.options)))
        return tuple(reads)

    def _apply_shell_change(self, lines: tuple[Classification, ...]) -> tuple[Classification, ...]:
        """ADR-0011 のシェルが変わるコマンド（既定の一覧と利用者の追加）に当たる行は、「わからない」を下限にし、判定役に回さず、理由を付ける。Linux の一覧のときだけ。"""
        if self._rules.os_kind != "linux":
            return lines
        extra = self._config.comfort.shell_change_extra_commands
        changed: list[Classification] = []
        for line in lines:
            if not is_shell_change(line.command, extra):
                changed.append(line)
                continue
            head = line.command.split(None, 1)[0] if line.command.split() else line.command
            reason = Reason("パーツ", "シェルが変わるコマンド", head, "シェルが変わる（AI 用シェルの外へ出る）おそれがあるコマンドのため、承認が必要です")
            changed.append(replace(
                line, category=heavier(line.category, Category.UNKNOWN), judge_eligible=False, standing=None, reasons=(*line.reasons, reason),
            ))
        return tuple(changed)

    # ---- ほかの機器への乗り込み（REQ-65。ADR-0035） ----

    def _hop_decide(self, step: Step, commands: Sequence[str], name: str, device: Device | None) -> HopPlan | HopRefusal | None:
        """乗り込み元用のゲートで、1手が乗り込みの形かを決める（機器へも作業記録へも何も書かない計算だけ）。

        乗り込みの形でなければ None（今までどおり）。形だが機器一覧に当たらない・複数・自分自身・行き先のフォルダが主のプロファイルを許していない・
        1行だけの1手でない（まとまり・確認の質問への答え）・登録のユーザー名が使えない、のときは ``HopRefusal``。送れるなら ``HopPlan``。
        """
        scope = self._hop
        if scope is None or scope.destination or device is None:
            return None
        os_kind = self._rules.os_kind
        plans = [
            hop_form.plan_hop(
                command, os_kind=os_kind, source=device, source_name=name, devices=self._protected.devices.devices,
                username_of=scope.username_of,
            )
            for command in commands
        ]
        found = [plan for plan in plans if plan is not None]
        if not found:
            return None
        for plan in found:
            if isinstance(plan, HopRefusal):
                return plan
        if len(commands) != 1 or step.batch or step.reply is not None:
            return HopRefusal(reasons.HOP_NOT_ALONE, "")
        plan = found[0]
        assert isinstance(plan, HopPlan)
        dest = self._protected.devices.find_device(plan.dest)
        if dest is None or not self._protected.device(dest).allows_llm(scope.main_profile_id):
            return HopRefusal(reasons.HOP_LLM_NOT_ALLOWED, f"行き先の機器: {plan.dest}")
        return plan

    @staticmethod
    def _mark_hop_lines(lines: tuple[Classification, ...]) -> tuple[Classification, ...]:
        """乗り込みの行：判定役（LLM）に回さず、「常に許可」は消す。シェルが変わるコマンドの決まり・外への送信の決まりは当てない（この形だけの例外）。"""
        return tuple(replace(line, judge_eligible=False, standing=None, standing_candidates=()) for line in lines)

    def _apply_second_hop(self, lines: tuple[Classification, ...]) -> tuple[Classification, ...]:
        """行き先用のゲート：乗り込みの形の行は、機種によらず「シェルが変わるコマンド」と同じ扱い（わからないより軽くしない・判定役に回さない・常に許可は消す）。"""
        scope = self._hop
        if scope is None or not scope.destination:
            return lines
        changed: list[Classification] = []
        for line in lines:
            if not hop_form.is_hop_form(line.command, self._rules.os_kind):
                changed.append(line)
                continue
            reason = Reason("パーツ", "乗り込みは1段だけです", line.command.split(None, 1)[0], "乗り込んだ先から、さらに別の機器へ乗り込むことはできません。承認が必要です")
            changed.append(replace(
                line, category=heavier(line.category, Category.UNKNOWN), judge_eligible=False, standing=None, standing_candidates=(),
                reasons=(*line.reasons, reason),
            ))
        return tuple(changed)

    @staticmethod
    def _prepare_hop_send(plan: HopPlan) -> tuple[SendLine, ...]:
        """乗り込みの文を送る形にする（終わりの目印は付けない。シェルが変わる文と同じ）。"""
        return (SendLine(plan.text, plan.text, None, "hop", True),)

    def _hop_view(self, plan: HopPlan | None) -> HopView | None:
        if plan is None:
            return None
        base = HopView(plan.source, plan.dest, model_folder_text(plan.dest_folder), plan.original, plan.user_added)
        scope = self._hop
        router = scope.router if scope is not None else None
        if router is None:  # 道を選ぶ部品が無い（REQ-65 のまま）：選ぶ順・ホストキーの文は出さない
            return replace(base, **self._option_view(plan))
        order, hostkey = ROUTE_ORDER_TEXT, HOSTKEY_NOTE_TEXT
        try:
            route = router.describe(plan)
            route_a = route.plan_a
            if route.route_order:  # 人が経路 B を選んだ（REQ-79）：選ぶ順の文を差し替え、重なるホストキーの文は出さない
                order, hostkey = route.route_order, ""
        except Exception:  # noqa: BLE001 - 画面の文を作れないことで、承認の問いを止めない
            route_a = "（経路の中身を作れませんでした）"
        return replace(base, route_order=order, route_a=route_a, hostkey_note=hostkey, **self._option_view(plan))

    @staticmethod
    def _option_view(plan: HopPlan) -> dict[str, Any]:
        """承認の画面に出す、CommandPilot が足したもの（ユーザー・VRF・送り元）と、付けなかった項目とその理由。"""
        added: list[str] = []
        if plan.user_added:
            added.append("ユーザー")
        added.extend(f"{OPTION_LABELS.get(option, option)}：{value}" for option, value in plan.options_added)
        skipped = [f"{OPTION_LABELS.get(skip.option, skip.option)}：{skip.value}（{skip.reason}）" for skip in plan.options_skipped]
        replaced = f"{plan.host_replaced[0]} → {plan.host_replaced[1]}" if plan.host_replaced is not None else ""
        return {"added": tuple(added), "skipped": tuple(skipped), "host_replaced": replaced}

    def _record_standing_used(self, device: str, lines: Sequence[Classification]) -> None:
        for line in lines:
            if line.standing is not None:
                self._events.put(
                    record.STANDING_READ_USED, device=device, folder=line.standing.folder, words=list(line.standing.words),
                    rest=line.standing.rest, command=self._events.masked(line.command),
                )

    def _standing_offer(
        self,
        step: Step,
        name: str,
        device: Device | None,
        safety: Any,
        adhoc: bool,
        commands: Sequence[str],
        lines: Sequence[Classification],
        screen: ScreenState,
        management: ManagementPath,
        standing: Sequence[StandingRead],
    ) -> StandingOffer | None:
        """「常に承認」の申し出。次を全部満たすときだけ：1行の1手（まとまり・確認の質問への答えでない）・効かせる条件を満たす（_standing_for が空でない前提ではなく、
        一覧が空でも条件は見る）・機器がフォルダに入っている・申し出の対象になる部分がちょうど1つ・その部分を「この行だけ」で覚えたと仮定して分類し直すと、行が読み取りになる。"""
        shell = self._ai_shell
        if shell is None or not shell.state.active or adhoc or device is None or step.batch or step.reply is not None or len(commands) != 1:
            return None
        if getattr(safety, "ai_shell_load_rc", False) or bool(safety.must_approve.get(APPROVE_UNKNOWN, True)):
            return None
        line = lines[0]
        if line.standing is not None or len(line.standing_candidates) != 1:
            return None
        words = tuple(line.standing_candidates[0])
        try:  # 覚えられない形（空白・制御文字を含む語・語が多すぎる・語が長すぎる）には、申し出を出さない（押しても保存できないため）
            for boundary in range(1, len(words) + 1):
                AlwaysApprove.from_boundary(words, boundary)
        except FieldError:
            return None
        folder_text = model_folder_text(device.folder)
        hypothetical = StandingRead(folder_text, words, False, ())
        again = classify_batch(
            commands, rules=self._rules, management=management, prompt_mode=_prompt_mode(screen), reply=None,
            standing_reads=(*standing, hypothetical),
        )
        again = self._apply_shell_change(again)
        if again[0].category is not Category.READ or again[0].standing is None:
            return None
        return StandingOffer(folder_text, tuple(device.folder), words)

    # ---- 送る処理 ----

    def run(self, step: Step, link: GateLink, *, management: ManagementPath = UNKNOWN_MANAGEMENT) -> RunResult:
        """1手を、判定して・送って・終わりを待って、結果を返す。呼ぶのは「1手を実行」（AI の番を取ったあと）。承認を渡す引数は無い。"""
        device = self._device_name(step)
        events = self._events
        if not link.has_turn:
            return self._not_sent(step, device, reasons.NO_TURN, detail=link.turn_problem or "AI の操作権がありません")
        if not events.available:
            return self._stopped(step, device, reasons.RECORD_UNWRITABLE, detail="作業記録の口がありません")
        if self._audit is None:
            return self._stopped(step, device, reasons.AUDIT_UNWRITABLE, detail="監査ログの口がありません")
        if link.is_closed:
            return self._not_sent(step, device, reasons.LINK_CLOSED)
        problem = link.log_problem()
        if problem is not None:  # 承認を聞く前に止める
            code = reasons.LOG_PAUSED if problem == link_module.LOG_PAUSED else reasons.LOG_UNWRITABLE
            return self._not_sent(step, device, code)
        proposed_texts = [events.masked(command) for command in step.commands]
        proposed_extra: dict[str, Any] = {}
        hop_preview = self._hop_decide(step, tuple(command.strip() for command in step.commands), device, self._protected.devices.find_device(step.device))
        if isinstance(hop_preview, HopPlan):  # 乗り込み：作業記録には、ユーザーを足した後の文を書く（AI の文は別の欄に）
            proposed_texts = [events.masked(hop_preview.text)]
            proposed_extra = {"hop": hop_preview.dest, "ai_proposal": events.masked(hop_preview.original)}
            if hop_preview.host_replaced is not None:  # 名前を登録のホストに置き換えた（REQ-88）
                proposed_extra["host_replaced"] = {"from": events.masked(hop_preview.host_replaced[0]), "to": events.masked(hop_preview.host_replaced[1])}
            if hop_preview.options_added:
                proposed_extra["options_added"] = [{"option": option, "value": events.masked(value)} for option, value in hop_preview.options_added]
            if hop_preview.options_skipped:  # 付けなかった項目と理由（REQ-67）
                proposed_extra["options_skipped"] = [
                    {"option": skip.option, "value": events.masked(skip.value), "reason": skip.reason} for skip in hop_preview.options_skipped
                ]
        if not events.put(
            record.PROPOSED, device=device, commands=proposed_texts, mode=step.mode.value,
            batch=step.batch, reply_given=step.reply is not None, **proposed_extra,
        ):
            return self._stopped(step, device, reasons.RECORD_UNWRITABLE, detail="コマンドの提案を作業記録に書けませんでした")
        if self._ai_shell is not None:
            self._ai_shell.before_step()  # 前の1手の後に人が端末に打っていたら、AI 用のシェルを見直す（REQ-63）
        screen = link.screen_state()
        if screen is None:
            return self._stopped(step, device, reasons.SCREEN_UNREADABLE)
        context = _Run(link, step)
        try:
            judged = self._judge(step, screen, management, context)
        except _SendUnknown as unknown:
            return self._send_unknown(context, step, device, unknown.scene, judged=None)
        if not judged.ready:
            assert judged.stop is not None
            events.put(record.STOPPED, device=device, reason=judged.stop.code, detail=events.masked(judged.stop_detail), phase="gate")
            return RunResult(
                RunStatus.STOPPED, device, gate=judged, stop=judged.stop, stop_detail=judged.stop_detail, llm=judged.llm,
                notes=judged.notes, task_id=events.task_id,
            )
        if judged.hop is not None and self._hop is not None and self._hop.router is not None:
            return self._route_hop(context, judged)
        return _Execution(self, context, judged).run()

    def _route_hop(self, context: _Run, judged: GateResult) -> RunResult:
        """乗り込みの1手の、道を選ぶ（REQ-67。ADR-0036 決定1〜3）。承認（要るときは取った後）の後、機器へ送る前に、道を選ぶ部品を1回だけ呼ぶ。

        呼ぶ前に承認を消す（送ろうとした時点で消すのと同じ）。経路 B（今の機器から乗り込む）へ切り替えても、承認は取り直さない（この承認のまま、同じ1手の中で送る）。
        新しい接続で開けたときは、今の機器には何も送らない（``HOP_OPENED``）。止めるときも何も送らない。
        """
        plan = judged.hop
        assert plan is not None and self._hop is not None and self._hop.router is not None
        events = self._events
        self.record_sent(judged)
        try:
            choice = self._hop.router.choose(plan)
        except Exception as exc:  # noqa: BLE001 - 道を選ぶ部品の誤りは、何も送らずに止める（送れたか不明にはならない：まだ何も送っていない）
            events.put(record.STOPPED, device=judged.device, reason=reasons.HOP_ROUTE_FAILED, detail=type(exc).__name__, phase="route")
            return RunResult(
                RunStatus.STOPPED, judged.device, gate=judged, stop=reasons.REASONS[reasons.HOP_ROUTE_FAILED],
                stop_detail=type(exc).__name__, llm=judged.llm, notes=judged.notes, task_id=events.task_id,
            )
        skipped_options = [  # 付けなかった項目と理由（登録のオプションが、そのコマンドの形に合わなかったもの。REQ-67）
            {"option": skip.option, "value": events.masked(skip.value), "reason": skip.reason} for skip in plan.options_skipped
        ]
        extra = {"options_skipped": skipped_options} if skipped_options else {}
        written = events.put(record.HOP_ROUTE, device=judged.device, dest=plan.dest, action=choice.action, **choice.info.fields(), **extra)
        if not written:
            opened = choice.opened
            # 使い回したタブも、返す必要がある（閉じる口は、使い回したタブを閉じずに、使用中の印と帯だけを返す）
            if opened is not None and callable(getattr(opened, "close", None)):
                try:
                    opened.close()
                except Exception:  # noqa: BLE001 - 閉じる処理の失敗は、止める理由を変えない
                    pass
            return RunResult(
                RunStatus.STOPPED, judged.device, gate=judged, stop=reasons.REASONS[reasons.RECORD_UNWRITABLE],
                stop_detail="「道を選んだ」を作業記録に書けませんでした", llm=judged.llm, notes=judged.notes, task_id=events.task_id,
            )
        if choice.action == ACTION_OPENED:
            return RunResult(
                RunStatus.HOP_OPENED, judged.device, gate=judged, llm=judged.llm, notes=judged.notes, task_id=events.task_id,
                hop=plan, route=choice.info, opened=choice.opened,
            )
        if choice.action == ACTION_IN_SESSION:
            stopped = self._recheck_before_hop_send(context, judged, choice.info)
            if stopped is not None:
                return stopped
            return replace(_Execution(self, context, judged).run(), route=choice.info)
        detail = events.masked(choice.detail)
        events.put(record.STOPPED, device=judged.device, reason=reasons.HOP_ROUTE_FAILED, detail=detail, phase="route")
        return RunResult(
            RunStatus.STOPPED, judged.device, gate=judged, stop=reasons.REASONS[reasons.HOP_ROUTE_FAILED], stop_detail=detail,
            llm=judged.llm, notes=judged.notes, task_id=events.task_id, route=choice.info,
        )

    def _recheck_before_hop_send(self, context: _Run, judged: GateResult, route: Any) -> RunResult | None:
        """道を選んでいる間（長くなりうる）に変わったことが無いか、今の機器へ乗り込みの文を送る直前に見直す（接続・AI の番・端末ログ・画面・接続先）。

        外れたら何も送らずに止める（承認は道を選ぶ前に消してあるので、もう一度出すには承認を取り直す）。送ってよければ None。
        """
        link, name, events = context.link, judged.device, self._events
        code: str | None = None
        detail = ""
        if link.is_closed:
            code = reasons.LINK_CLOSED
        elif not link.has_turn:
            code, detail = reasons.NO_TURN, link.turn_problem or "道を選んでいる間に AI の操作権が解除されました"
        else:
            problem = link.log_problem()
            if problem is not None:
                code = reasons.LOG_PAUSED if problem == link_module.LOG_PAUSED else reasons.LOG_UNWRITABLE
            else:
                screen = link.screen_state()
                if screen is None:
                    code = reasons.SCREEN_UNREADABLE
                else:
                    checked = check_screen(screen)
                    if not checked.ok:
                        assert checked.reason is not None and checked.handover_kind is not None
                        self._hand_over(HandoverQuestion(name, checked.handover_kind, command=context.step.commands[0].strip(), detail=checked.detail), context)
                        code, detail = checked.reason, checked.detail or "道を選んでいる間に画面が変わりました"
                    else:
                        again = self._target_check(screen.prompt, judged.hostname)
                        before = judged.target.status if judged.target is not None else None
                        if again.status == target.MISMATCH and before != target.MISMATCH_CONTINUED:
                            code = reasons.TARGET_MISMATCH
                            detail = f"道を選んでいる間に、プロンプトのホスト名が{self._origin_label(name)}と合わなくなりました"
        if code is None:
            return None
        events.put(record.STOPPED, device=name, reason=code, detail=events.masked(detail), phase="route")
        return RunResult(
            RunStatus.STOPPED, name, gate=judged, stop=reasons.REASONS[code], stop_detail=detail, llm=judged.llm, notes=judged.notes,
            task_id=events.task_id, route=route,
        )

    # ---- 中の処理 ----

    def _check_text(self, step: Step, name: str, hostname: str | None) -> GateResult | None:
        if not step.commands or any(not command.strip() for command in step.commands):
            return self._stop(GateStatus.REFUSED, name, reasons.EMPTY_COMMAND, hostname=hostname)
        for command in step.commands:
            text = command.strip()
            if "\n" in text or "\r" in text:
                return self._stop(GateStatus.REFUSED, name, reasons.MULTILINE_COMMAND, hostname=hostname)
            if any(_is_control(char) for char in text):
                return self._stop(GateStatus.REFUSED, name, reasons.CONTROL_CHARACTERS, hostname=hostname, detail=_TAB_DETAIL if "\t" in text else "")
        # 確認の質問への答えは、前後を取り除かずにそのまま送るので、タブを含む制御文字を文字全体で見て断る
        if step.reply is not None and any(_is_control(char) for char in step.reply):
            detail = "確認の質問への答えに、" + (_TAB_DETAIL if "\t" in step.reply else "制御文字が入っています")
            return self._stop(GateStatus.REFUSED, name, reasons.CONTROL_CHARACTERS, hostname=hostname, detail=detail)
        # 見えない文字（REQ-44）。前後の空白を取り除く前の文字で見る（先頭・末尾の全角空白・NBSP も断る）。承認では通さない・人には聞かない
        many = len(step.commands) > 1
        for number, command in enumerate(step.commands, start=1):
            found = hidden_chars.find_hidden(command)
            if found:
                where = f"{number}行目に、" if many else ""
                return self._stop(
                    GateStatus.REFUSED, name, reasons.HIDDEN_CHARACTERS, hostname=hostname,
                    detail=f"{where}見えない文字: {'・'.join(found)}",
                )
        if step.reply is not None:
            found = hidden_chars.find_hidden(step.reply)
            if found:
                return self._stop(
                    GateStatus.REFUSED, name, reasons.HIDDEN_CHARACTERS, hostname=hostname,
                    detail=f"確認の質問への答えに、見えない文字: {'・'.join(found)}",
                )
        return None

    def _prepare_send(self, commands: Sequence[str], device: Device | None) -> tuple[SendLine, ...]:
        """送る文字を作る。機器の「シェルの種類」「目印を使わない」と、シェルが変わるコマンドの利用者の追加を使う（その場で打つ接続は bash・目印あり）。"""
        shell = model_effective_shell(device) if device is not None else DEFAULT_SHELL  # 機種が cisco-ios なら other（目印を付けない。REQ-47）
        if self._ai_shell is not None and self._ai_shell.state.inside:
            shell = "sh"  # AI 用のシェルの中は sh（REQ-63）
        use_marker = not device.no_marker if device is not None else True
        extra = self._config.comfort.shell_change_extra_commands
        lines = []
        for command in commands:
            marked = prepare(command, shell=shell, use_marker=use_marker, extra_shell_change=extra, id_factory=self._id_factory)
            lines.append(SendLine(command.strip(), marked.text, marked.marker_id, marked.skip_reason, marked.shell_change))
        return tuple(lines)

    def _info(self, need: approval.ApprovalNeed, answered_by: str | None, digest: str | None) -> ApprovalInfo:
        return ApprovalInfo(
            required=need.required,
            reasons=tuple(reason.text for reason in need.reasons),
            reason_codes=tuple(reason.code for reason in need.reasons),
            heavy_read=need.heavy_read,
            must_off=need.must_off,
            stage=self._stage_now.value,
            unit_configured=need.unit_configured.value,
            unit_effective=need.unit_effective.value,
            unit_note=need.unit_note,
            answered_by=answered_by,
            binding_hash=digest,
        )

    def _ask(self, method: Callable, question: object, run: _Run | None = None, label: str | None = None):  # noqa: ANN202
        """人に聞く。口がエラーを出したら、答えなし（人の判断が要る）として扱う（黙って送らない）。``run`` と ``label`` があれば、作業記録に聞いた・答えたを書く。"""
        if run is not None and label is not None:
            self._events.put(record.HUMAN_ASKED, question=label, **_question_fields(question))
        try:
            answer = method(question)
        except Exception:
            answer = NoAnswer(StopKind.NEEDS_HUMAN)
        if run is not None and label is not None:
            self._events.put(record.HUMAN_ANSWERED, question=label, answer=_answer_text(answer))
        return answer

    def _hand_over(self, question: HandoverQuestion, run: _Run | None = None) -> None:
        self._ask(self._human.hand_over, question, run, "handover" if run is not None else None)

    def _must(self, kind: str, **fields: Any) -> bool:
        """作業記録に書く（送る前の出来事。書けなければ偽。呼ぶ側が送らずに止める）。"""
        return self._events.put(kind, **fields)

    def _audit_target(self, run: _Run | None, name: str, found: target.TargetCheck, phase: str) -> bool:
        """接続先の確認を監査ログに書く（``run`` が無いときは書かない。書けなければ偽）。"""
        if run is None:
            return True
        if self._audit is None:
            return False
        try:
            self._audit.record(
                "target_checked", task_id=self._events.task_id or self._task_id or None, device=name, result=found.status, phase=phase,
                prompt_host=found.prompt_host, registered_host=found.registered_host,
            )
        except Exception:
            return False
        return True

    def _audit_approval(
        self,
        name: str,
        hostname: str | None,
        digest: str,
        approved: bool,
        need: approval.ApprovalNeed,
        lines: Sequence[Classification],
        batch: bool,
        subject: str,
    ) -> bool:
        """承認の答え（OK・断る）を監査ログに書く。ハッシュと分類だけ（コマンドの文は入れない）。書けなければ偽。"""
        if self._audit is None:
            return False
        try:
            self._audit.record(
                "command_approval", task_id=self._events.task_id or self._task_id or None, device=name, hostname=hostname,
                binding_hash=digest, approved=approved, stage=self._stage_now.value, unit=need.unit_configured.value,
                lines=[_line_descriptor(line) for line in lines], subject=subject, batch=batch, must_off=list(need.must_off),
            )
        except Exception:
            return False
        return True

    def _result(self, status: GateStatus, device: str, *, notes: Sequence[str] = (), **fields: object) -> GateResult:
        return GateResult(status=status, device=device, notes=tuple(notes), **fields)  # type: ignore[arg-type]

    def _stop(
        self,
        status: GateStatus,
        device: str,
        code: str,
        *,
        detail: str = "",
        notes: Sequence[str] = (),
        examples: Sequence[NeverEndsExample] = (),
        **fields: object,
    ) -> GateResult:
        fields.pop("send", None)  # 止まった結果は、送る文字を持たない（呼ぶ側が取り違えて送らないように）
        return GateResult(
            status=status,
            device=device,
            stop=reasons.REASONS[code],
            stop_detail=detail,
            never_ends_examples=tuple(examples),
            notes=tuple(notes),
            **fields,  # type: ignore[arg-type]
        )

    def _device_name(self, step: Step) -> str:
        found = self._protected.devices.find_device(step.device)
        return found.name if found is not None else step.device

    def _early(self, status: RunStatus, step: Step, device: str, code: str, detail: str) -> RunResult:
        stop = reasons.REASONS[code]
        self._events.put(record.STOPPED, device=device, reason=code, detail=self._events.masked(detail), phase="before_gate")
        return RunResult(status, device, stop=stop, stop_detail=detail, task_id=self._events.task_id)

    def _not_sent(self, step: Step, device: str, code: str, *, detail: str = "") -> RunResult:
        return self._early(RunStatus.NOT_SENT, step, device, code, detail)

    def _stopped(self, step: Step, device: str, code: str, *, detail: str = "") -> RunResult:
        return self._early(RunStatus.STOPPED, step, device, code, detail)

    def _send_unknown(
        self,
        context: _Run,
        step: Step,
        device: str,
        scene: str,
        *,
        judged: GateResult | None,
        lines: Sequence[LineOutcome] = (),
        output: str = "",
        pager: PagerCount | None = None,
    ) -> RunResult:
        """送れたか不明：送り直さずに、人に聞く（送られた・送られていない・わからない）。答えを作業記録に書く。承認は消えている。"""
        question = SendUnknownQuestion(device, step.commands[-1].strip(), scene, after_sent=scene == SCENE_DISCONNECT_AFTER_SENT)
        events = self._events
        events.put(record.SEND_UNKNOWN, device=device, scene=scene, command=events.masked(question.command))
        answer = self._ask(self._human.ask_send_unknown, question, context, "send_unknown")
        text = _answer_text(answer)
        events.put(record.STOPPED, device=device, reason=reasons.SEND_UNKNOWN, scene=scene, human_answer=text, phase="send")
        return RunResult(
            RunStatus.SEND_UNKNOWN, device, gate=judged, stop=reasons.REASONS[reasons.SEND_UNKNOWN], stop_detail=f"場面: {scene}",
            lines=tuple(lines), output=output, pager=pager or PagerCount(), llm=judged.llm if judged is not None else None, scene=scene,
            human_answer=text, notes=judged.notes if judged is not None else (), task_id=events.task_id,
        )


def _events_of(sink: record.RecordSink | None, known_secrets: Sequence[str]) -> record.Events:
    return record.Events(sink, known_secrets=known_secrets)


# ---- 送って、終わりを待つ（1回の ``run`` の間だけ） ----


class _Execution:
    """判定が通った1手を送り、終わりを待ち、結果にする。承認の帳面・人に聞く口・作業記録は、ゲートのものを使う。"""

    def __init__(self, gate: SendGate, context: _Run, judged: GateResult) -> None:
        self._g = gate
        self._run = context
        self._link = context.link
        self._step = context.step
        self._judged = judged
        self._device = judged.device
        self._wait = gate._waiting
        self._events = gate._events
        self._outcomes: list[LineOutcome] = []
        self._signals: dict[str, int] = {}
        self._display: list[str] = []
        self._reply_used = False
        self._reply_line: str | None = None
        self._reply_sent = False
        self._abort0 = self._link.abort_count
        self._watch: CommandWatch | None = None

    # ---- 全体 ----

    def run(self) -> RunResult:
        g, link, events, judged, step = self._g, self._link, self._events, self._judged, self._step
        names = [events.masked(line.raw) for line in judged.send]
        if not events.put(record.SENDING, device=self._device, commands=names, mode=step.mode.value, texts=[events.masked(line.text) for line in judged.send]):
            return RunResult(
                RunStatus.STOPPED, self._device, gate=judged, stop=reasons.REASONS[reasons.RECORD_UNWRITABLE],
                stop_detail="「送ります」を作業記録に書けませんでした", llm=judged.llm, notes=judged.notes, task_id=events.task_id,
            )
        g.record_sent(judged)  # 送ろうとした時点で、承認を消す（人が「送られていない」と答えても、もう一度送るには承認を取り直す）
        feed = link.open_feed()
        try:
            return self._send_all(feed)
        finally:
            link.close_feed()

    def _send_all(self, feed: link_module.Feed) -> RunResult:
        g, link, judged, step = self._g, self._link, self._judged, self._step
        send_lines = judged.send
        last = send_lines[-1]
        prepared = MarkedCommand(text=last.text, marker_id=last.marker_id, skip_reason=last.skip_reason, shell_change=last.shell_change)
        comfort = g._config.comfort
        stall = comfort.stall_seconds_serial if link.kind == "serial" else comfort.stall_seconds
        self._watch = CommandWatch(
            prepared,
            state=link.prompt,
            started_at=self._wait.clock(),
            link=link.kind,
            stall_seconds=stall,
            long_stall_seconds=self._wait.long_stall_seconds,
            actor="ai",
            auto_answer=comfort.pager_auto_answer.ai,
            page_limit=comfort.pager_page_limit,
            extra_passwords=comfort.password_prompts,
            extra_pagers=comfort.pager_display_extra,
            settle_only=step.batch,
        )
        self._feed = feed
        delay = comfort.paste_line_delay_ms / 1000
        for index, line in enumerate(send_lines):
            if index > 0:
                if delay > 0:
                    self._wait.sleep(delay)
                interrupted = self._check_interrupted()
                if interrupted is not None:
                    return interrupted
            before = link.log_position()[1]
            ticket = link.send_line(line.text)
            result, drop_reason = self._await_ticket(ticket, line.raw)
            outcome = LineOutcome(line.raw, line.text, line.marker_id, line.skip_reason, ticket=result, log_before=before)
            self._outcomes.append(outcome)
            if result == TICKET_UNKNOWN:
                scene = SCENE_DISCONNECT_WHILE_SENDING if link.is_closed else SCENE_TICKET_UNKNOWN
                return g._send_unknown(self._run, step, self._device, scene, judged=judged, lines=self._outcomes)
            if result != TICKET_SENT:
                return self._not_sent_midway(drop_reason)
            self._events.put(
                record.SENT, device=self._device, command=self._events.masked(line.raw), marker_id=line.marker_id,
                log_file=link.log_position()[0], log_before=before, ticket=result,
            )
        if judged.hop is not None:  # 乗り込み（REQ-65）：プロンプトは待たない。ログイン・接続先の確かめ・戻りは、乗り込みの部品（hop.py）が受け持つ
            return self._finish_result(RunStatus.HOP_SENT, None, hop=judged.hop)
        deadline = None
        if step.mode is SendMode.WAIT:
            assert step.wait_seconds is not None
            deadline = self._wait.clock() + step.wait_seconds
        return self._wait_for_end(deadline)

    # ---- 札を待つ ----

    def _await_ticket(self, ticket: Any, command: str) -> tuple[str, str]:
        """送信の口の札を待つ。決まるまで長くかかったら、人に聞く（待つ・人が操作する・中止する）。

        「待つ」以外の答え（か、答えが得られない）のときは、札をもう一度見る。決まっていればその結果を返す。まだ決まっていなければ、
        「結果不明」（``TICKET_UNKNOWN``）として返す（呼ぶ側が、送れたか不明として人に聞く。成功とも「送っていない」とも扱わない）。
        """
        started = self._wait.clock()
        asked_at: float | None = None
        while True:
            result = ticket.wait(self._wait.poll_seconds)
            if result is not None:
                return str(result), str(ticket.reason)
            now = self._wait.clock()
            if now - max(started, asked_at or started) < self._wait.long_stall_seconds:
                continue
            answer = self._g._ask(
                self._g._human.ask_long_stall, LongStallQuestion(self._device, command, now - started), self._run, "long_stall"
            )
            if answer is StallChoice.WAIT:
                asked_at = now
                continue
            if answer is StallChoice.HUMAN_OPERATES:
                self._link.give_back_turn()
            elif answer is StallChoice.ABORT:
                self._link.interrupt()
            result = ticket.wait(self._wait.poll_seconds)  # 人の選択のあとで、もう一度見る
            if result is not None:
                return str(result), str(ticket.reason)
            return TICKET_UNKNOWN, "undecided"

    def _not_sent_midway(self, drop_reason: str) -> RunResult:
        code = link_module.drop_reason_code(drop_reason)
        sent = sum(1 for outcome in self._outcomes[:-1] if outcome.ticket == TICKET_SENT)
        notes = (f"{sent} 行目まで送りました。残りは送っていません",) if sent else ()
        status = RunStatus.ABORTED if code == reasons.ABORTED else RunStatus.NOT_SENT
        return self._finish_result(status, code, notes=notes)

    def _check_interrupted(self) -> RunResult | None:
        """人が中止・Ctrl+C・手動への切り替えをしていたら、続きを送らずに止める。"""
        link = self._link
        if link.is_closed:
            return self._g._send_unknown(self._run, self._step, self._device, SCENE_DISCONNECT_WHILE_SENDING, judged=self._judged, lines=self._outcomes)
        if link.abort_count != self._abort0:
            return self._finish_result(RunStatus.ABORTED, reasons.ABORTED, detail="人が中止（Ctrl+C）しました")
        if not link.has_turn:
            return self._finish_result(RunStatus.ABORTED, reasons.NO_TURN, detail="人が手動に切り替えました")
        return None

    # ---- 終わりを待つ ----

    def _wait_for_end(self, deadline: float | None) -> RunResult:
        link, wait, watch = self._link, self._wait, self._watch
        assert watch is not None
        last_output_at = wait.clock()
        asked_at: float | None = None
        awaiting_output = False  # 答えを送ったあと、新しい文字が届くまで、同じ入力待ちを無視する
        while True:
            closed = link.is_closed
            if not closed:
                if link.abort_count != self._abort0:
                    return self._finish_result(RunStatus.ABORTED, reasons.ABORTED, detail="人が中止（Ctrl+C）しました")
                if not link.has_turn:
                    return self._finish_result(RunStatus.ABORTED, reasons.NO_TURN, detail="人が手動に切り替えました")
            if deadline is not None and wait.clock() >= deadline:
                return self._waited()
            chunk = self._feed.get(0 if closed else wait.poll_seconds)
            now = wait.clock()
            if chunk is not None:
                received = watch.receive(chunk, now)
                self._display.append(received.display)
                for marker_id, code in received.signals:
                    self._signals.setdefault(marker_id, code)
                last_output_at = now
                awaiting_output = False
                verdict = received.verdict
            elif closed:  # 送った後、終わりを見る前に切れた
                return self._g._send_unknown(
                    self._run, self._step, self._device, SCENE_DISCONNECT_AFTER_SENT, judged=self._judged, lines=self._outcomes,
                    output=self._output_text(), pager=self._pager(),
                )
            else:
                verdict = watch.check(now)
            if verdict is None:
                continue
            if verdict.kind == FINISHED:
                return self._finished(verdict)
            if verdict.kind == SHELL_CHANGED:
                link.set_prompt(verdict.state)
                return self._changed(CHANGE_SHELL, reasons.SHELL_CHANGED)
            if verdict.kind == PROMPT_CHANGED:
                return self._changed(CHANGE_PROMPT, reasons.PROMPT_CHANGED)
            if verdict.kind == WAITING:
                handled = self._on_waiting(verdict, awaiting_output)
                if handled is None:
                    awaiting_output = True
                    continue
                return handled
            assert verdict.kind == UNKNOWN
            if verdict.reason == REASON_NO_MARKER_SIGNAL:  # 合図が無いまま元のプロンプトに戻った。成功にせず、すぐ止める
                link.set_prompt(verdict.state)
                return self._finish_result(
                    RunStatus.UNCERTAIN, reasons.NO_MARKER_SIGNAL, output=self._output_text(),
                )
            if deadline is not None:
                continue  # N 秒待って次へ：どの形にも当たらない無言は、N 秒まで待つだけ
            base = max(last_output_at, asked_at if asked_at is not None else last_output_at)
            if now - base < wait.long_stall_seconds:
                continue
            asked = self._ask_stall(now - last_output_at)
            if asked is None:
                asked_at = now
                continue
            return asked

    def _ask_stall(self, stalled: float) -> RunResult | None:
        """長く止まっていることを知らせて聞く。待つなら None（また聞くのは、さらに長く止まったとき）。"""
        question = LongStallQuestion(self._device, self._step.commands[-1].strip(), stalled)
        answer = self._g._ask(self._g._human.ask_long_stall, question, self._run, "long_stall")
        if answer is StallChoice.WAIT:
            return None
        if answer is StallChoice.HUMAN_OPERATES:
            self._link.give_back_turn()
            return self._finish_result(RunStatus.HANDED_OVER, reasons.LONG_STALL, waiting="stall", output=self._output_text())
        if answer is StallChoice.ABORT:
            self._link.interrupt()  # 人の中止ボタンと同じ（Ctrl+C を送る）
            return self._finish_result(
                RunStatus.STALLED, reasons.LONG_STALL, detail="人が中止を選んだので、Ctrl+C を送りました", output=self._output_text(), waiting="stall",
            )
        return self._finish_result(RunStatus.STALLED, reasons.LONG_STALL, detail="聞ける人がいません", output=self._output_text(), waiting="stall")

    # ---- 入力待ち ----

    def _on_waiting(self, verdict: Verdict, awaiting_output: bool) -> RunResult | None:
        """入力待ちへの対応。続けるなら None、止めるなら結果。"""
        link = self._link
        kind = verdict.waiting
        if kind == PASSWORD:  # 送らない。手動に切り替えて、人に渡す。この画面は LLM に渡さない
            link.switch_to_manual()
            self._g._hand_over(HandoverQuestion(self._device, HANDOVER_PASSWORD, command=self._step.commands[-1].strip()), self._run)
            return self._finish_result(RunStatus.HANDED_OVER, reasons.PASSWORD_PROMPT, waiting="password", password=True)
        if kind == PAGER:
            return self._on_pager(verdict, awaiting_output)
        if kind == CONFIRM:
            return self._on_confirm(verdict, awaiting_output)
        # 続きの入力・全画面のアプリ：人に渡して、AI の番を終える
        link.give_back_turn()
        question = HandoverQuestion(
            self._device, HANDOVER_FULLSCREEN if kind == FULLSCREEN else HANDOVER_CONTINUATION if kind == CONTINUATION else HANDOVER_UNCLASSIFIED,
            command=self._step.commands[-1].strip(),
        )
        self._g._hand_over(question, self._run)
        return self._finish_result(RunStatus.HANDED_OVER, reasons.CONTINUATION, waiting=str(kind), output=self._output_text())

    def _on_pager(self, verdict: Verdict, awaiting_output: bool) -> RunResult | None:
        if verdict.answer is not None:  # Space か q だけを送る（Enter は付けない）
            ticket = self._link.send_chars(verdict.answer)
            decided = self._await_ticket(ticket, self._step.commands[-1].strip())
            if decided[0] == TICKET_SENT:
                return None
            return self._pager_handover(reasons.PAGER_MANUAL)
        if not self._g._config.comfort.pager_auto_answer.ai:
            return self._pager_handover(reasons.PAGER_MANUAL)
        if awaiting_output:  # 答えたあと、新しい文字が届かないまま長く止まった。同じ画面に2回は答えない
            return self._pager_handover(reasons.SAME_SCREEN_TWICE)
        return None

    def _pager_handover(self, code: str) -> RunResult:
        self._link.give_back_turn()
        self._g._hand_over(HandoverQuestion(self._device, HANDOVER_PAGER, command=self._step.commands[-1].strip()), self._run)
        return self._finish_result(RunStatus.HANDED_OVER, code, waiting="pager", output=self._output_text())

    def _on_confirm(self, verdict: Verdict, awaiting_output: bool) -> RunResult | None:
        watch = self._watch
        assert watch is not None
        question_line = watch.last_line()
        reply = self._step.reply
        if self._reply_used and awaiting_output:
            # 答えたあと、新しい文字が届かないまま同じ質問が残っている
            if not verdict.long_stall:
                return None
        if reply is None or self._reply_used:
            same = self._reply_used and question_line == self._reply_line
            return self._confirm_handover(reasons.SAME_SCREEN_TWICE if same else reasons.CONFIRM_NO_REPLY)
        # 元のコマンドの分類で承認にかける（reboot から出た質問なら危険の扱い）。承認のハッシュは、元のコマンドと答えの組
        g, judged = self._g, self._judged
        name, hostname = self._device, judged.hostname
        commands = tuple(line.raw for line in judged.send)
        need = approval.decide(
            g._stage_now, judged.lines, self._must_approve(), g._config.comfort.approval_unit,
            ai_shell_reason=g._ai_shell_reason(),
        )
        if need.required:
            digest = binding.binding_hash(
                device=name, hostname=hostname, commands=commands, lines=judged.lines,
                stage=g._stage_now, unit=need.unit_configured, reply=reply,
            )
            state = g._ledger.status(name, digest)
            if state == binding.RECONFIRM:
                return self._confirm_handover(reasons.CONFIRM_NO_REPLY)
            if state != binding.VALID:
                shown = reply if reply else "（Enter だけ）"
                asked = ApprovalQuestion(
                    device=name, hostname=hostname, stage=g._stage_now.value,
                    stage_label=approval.STAGE_LABELS[g._stage_now], unit_configured=need.unit_configured.value,
                    unit_effective=need.unit_effective.value, unit_note=need.unit_note, commands=commands,
                    send_texts=(shown,), lines=tuple(_view(line, g._rules.os_kind) for line in judged.lines),
                    need_reasons=tuple(reason.text for reason in need.reasons), heavy_read=need.heavy_read, must_off=need.must_off,
                    batch=self._step.batch, reply_to=question_line, reply=reply, binding_hash=digest,
                )
                if not self._events.put(record.APPROVAL_ASKED, device=name, binding_hash=digest, subject="reply"):
                    return self._reply_unwritable()
                answer = g._ask(g._human.ask_approval, asked)
                if answer is ApprovalChoice.DECLINE:
                    g._audit_approval(name, hostname, digest, False, need, judged.lines, self._step.batch, "reply")
                    self._events.put(record.APPROVAL_DECLINED, device=name, binding_hash=digest, subject="reply")
                    return self._finish_result(RunStatus.STOPPED, reasons.DECLINED, detail="確認の質問への答えが断られました（質問は端末に残っています）", output=self._output_text())
                if answer is not ApprovalChoice.APPROVE:
                    awaiting = isinstance(answer, NoAnswer) and answer.stop is StopKind.AWAITING_APPROVAL
                    return self._finish_result(
                        RunStatus.STOPPED, reasons.AWAITING_APPROVAL if awaiting else reasons.NEEDS_HUMAN,
                        detail="確認の質問への答えの承認が得られませんでした（質問は端末に残っています）", output=self._output_text(),
                        awaiting=awaiting,
                    )
                g._ledger.grant(name, digest)
                if not g._audit_approval(name, hostname, digest, True, need, judged.lines, self._step.batch, "reply"):
                    g._ledger.consume(name, digest)
                    return self._finish_result(RunStatus.STOPPED, reasons.AUDIT_UNWRITABLE, output=self._output_text())
                if not self._events.put(record.APPROVAL_GRANTED, device=name, binding_hash=digest, subject="reply", by=ANSWERED_BY_HUMAN):
                    g._ledger.consume(name, digest)
                    return self._reply_unwritable()
            g._ledger.consume(name, digest)  # 答えは1回だけ使う
        interrupted = self._check_interrupted()
        if interrupted is not None:
            return interrupted
        self._reply_used = True
        self._reply_line = question_line
        if not self._events.put(record.SENDING, device=name, reply=g._events.masked(reply), subject="reply"):
            return self._reply_unwritable()  # 「送ります」を書けなければ、答えも送らない
        ticket = self._link.send_line(reply)  # 空の文字は「Enter だけ」
        decided = self._await_ticket(ticket, self._step.commands[-1].strip())
        if decided[0] == TICKET_UNKNOWN:
            return g._send_unknown(
                self._run, self._step, name,
                SCENE_DISCONNECT_WHILE_SENDING if self._link.is_closed else SCENE_TICKET_UNKNOWN,
                judged=judged, lines=self._outcomes, output=self._output_text(), pager=self._pager(),
            )
        if decided[0] != TICKET_SENT:
            return self._confirm_handover(link_module.drop_reason_code(decided[1]))
        self._reply_sent = True
        self._events.put(record.REPLY_SENT, device=name, reply=g._events.masked(reply))
        return None

    def _reply_unwritable(self) -> RunResult:
        """確認の質問への答えに関わる出来事を作業記録に書けなかった。答えは送らない（質問は端末に残っている）。"""
        return self._finish_result(
            RunStatus.STOPPED, reasons.RECORD_UNWRITABLE, detail="確認の質問への答えの出来事を作業記録に書けませんでした（答えは送っていません）",
            output=self._output_text(),
        )

    def _confirm_handover(self, code: str) -> RunResult:
        self._link.give_back_turn()
        self._g._hand_over(HandoverQuestion(self._device, HANDOVER_CONFIRM, command=self._step.commands[-1].strip()), self._run)
        return self._finish_result(RunStatus.HANDED_OVER, code, waiting="confirm", output=self._output_text())

    def _must_approve(self) -> dict[str, bool]:
        g = self._g
        device = g._protected.devices.find_device(self._step.device)
        safety = g._protected.device(device) if device is not None else g._protected.adhoc()
        return dict(safety.must_approve)

    # ---- 結果にする ----

    def _sent_any(self) -> bool:
        """コマンド（か確認の質問への答え）を、1つでも機器へ送ったか（結果不明の行を含む）。"""
        return self._reply_sent or any(outcome.ticket in (TICKET_SENT, TICKET_UNKNOWN) for outcome in self._outcomes)

    def _pager(self) -> PagerCount:
        stats = self._watch.pager_stats if self._watch is not None else None
        if stats is None:
            return PagerCount()
        return PagerCount(stats.pages, stats.spaces, stats.quits, stats.truncated)

    def _output_text(self) -> str:
        return "".join(self._display)

    def _flag(self, *, password: bool) -> LlmFlag | None:
        flag = self._judged.llm
        if flag is None or not password or PASSWORD_SCREEN in flag.reasons:
            return flag
        return LlmFlag(False, (*flag.reasons, PASSWORD_SCREEN))

    def _line_results(self, verdict: Verdict | None) -> tuple[LineOutcome, ...]:
        """行ごとの結果。途中の行の終了コードは合図から拾い、最後の行は判定の終了コードを使う。終了コードの検査を当てる。"""
        lines: list[LineOutcome] = []
        last = len(self._outcomes) - 1
        _, position = self._link.log_position()
        rules = self._g._rules
        device_errors = verdict is not None and exit_check.uses_device_errors(rules)
        found: str | None = None
        last_sent = -1
        if device_errors:
            # 機器（cisco-ios）は終了コードを見ない。1手の出力全体を1回だけ、機器のエラーの形に照らす（REQ-48）
            assert verdict is not None
            found = exit_check.find_device_error(verdict.output if verdict.output is not None else self._output_text(), rules=rules)
            last_sent = max((i for i, outcome in enumerate(self._outcomes) if outcome.ticket == TICKET_SENT), default=-1)
        for index, outcome in enumerate(self._outcomes):
            code: int | None = None
            if outcome.marker_id is not None:
                code = self._signals.get(outcome.marker_id.lower())
            if index == last and verdict is not None and verdict.exit_code is not None:
                code = verdict.exit_code
            if verdict is not None and outcome.ticket == TICKET_SENT:
                if device_errors:
                    checked = exit_check.device_error_verdict(found, last=index == last_sent)
                else:
                    checked = exit_check.check_exit_code(outcome.raw, code, rules=rules)
                lines.append(replace(outcome, exit_code=code, exit_status=checked.status, exit_text=checked.text, log_after=position))
            else:
                lines.append(replace(outcome, exit_code=code))
        return tuple(lines)

    def _finished(self, verdict: Verdict) -> RunResult:
        link = self._link
        link.set_prompt(verdict.state)  # 1手が終わるたびに、判定のあとのプロンプトに更新する
        lines = self._line_results(verdict)
        output = verdict.output if verdict.output is not None else self._output_text()
        # 送った後に、画面の状態と接続先をもう一度確かめる（目印で終わりを決めたときは、あとからプロンプトが来るので少し待つ）
        notes = list(self._judged.notes)
        review = self._review_after(verdict)
        after = review.after
        audited = self._g._audit_target(self._run, self._device, after, "after")
        if not audited:
            notes.append("接続先の確認（送った後）を監査ログに書けませんでした")
        notes.extend(review.notes)
        if review.unconfirmed:
            self._g._mark_shell_left(self._device)  # 送った後のプロンプトが AI 用のシェルのものと確かめられない：外へ出たとみなす（REQ-63）
        unexpected = [line for line in lines if line.exit_status == exit_check.UNEXPECTED]
        if review.prompt_changed:
            code = reasons.TARGET_CHANGED if after.status == target.MISMATCH else reasons.PROMPT_CHANGED
            change = CHANGE_TARGET if after.status == target.MISMATCH else CHANGE_PROMPT
            return self._finish_result(
                RunStatus.CHANGED, code, lines=lines, output=output, change=change, after=after, notes=tuple(notes),
                detail=f"プロンプトのホスト名: {after.prompt_host or '（読めません）'} / {self._g._origin_label(self._device)}: {after.registered_host or '（未登録）'}", read_done=True,
            )
        if after.status == target.MISMATCH:
            return self._finish_result(
                RunStatus.CHANGED, reasons.TARGET_CHANGED, lines=lines, output=output, change=CHANGE_TARGET, after=after, notes=tuple(notes),
                detail=f"プロンプトのホスト名: {after.prompt_host or '（読めません）'} / {self._g._origin_label(self._device)}: {after.registered_host}", read_done=True,
            )
        status = RunStatus.UNEXPECTED if unexpected else RunStatus.FINISHED
        return self._finish_result(status, None, lines=lines, output=output, after=after, notes=tuple(notes), read_done=True,
                                   detail="; ".join(line.exit_text for line in unexpected))

    def _review_after(self, verdict: Verdict) -> _Review:
        """送った後の画面の最後の行を、覚えたプロンプトと照らす。プロンプトのホスト名が変わっていれば ``prompt_changed``。"""
        link, wait = self._link, self._wait
        hostname = self._judged.hostname
        if verdict.decided_by != BY_MARKER:  # プロンプトで終わりを決めたときは、もう照らしてある
            return _Review(self._g._target_check(link.prompt, hostname))
        stall = self._g._config.comfort.stall_seconds_serial if link.kind == "serial" else self._g._config.comfort.stall_seconds
        deadline = wait.clock() + max(stall, wait.poll_seconds)
        while True:
            state = link.screen_state()
            if state is not None:
                judged = prompt_track.judge_last_line(state.last_line, link.prompt)
                if judged.kind in (prompt_track.PROMPT, prompt_track.RENAMED):
                    link.set_prompt(judged.state)
                    return _Review(self._g._target_check(link.prompt, hostname))
                if judged.kind == prompt_track.CHANGED:
                    learned = prompt_track.learn_new_prompt(state.last_line)
                    return _Review(
                        self._g._target_check(learned if learned is not None else link.prompt, hostname), prompt_changed=True,
                        notes=("コマンドの後で、プロンプトが覚えているものと違う形になっています",),
                    )
            if wait.clock() >= deadline:
                return _Review(
                    self._g._target_check(link.prompt, hostname), notes=("コマンドの後のプロンプトを、画面から確認できませんでした",), unconfirmed=True,
                )
            self._feed.get(wait.poll_seconds)  # 文字が届くのを待つ（届いた文字は、ここでは読まない。画面の写しが追いつく）

    def _changed(self, change: str, code: str) -> RunResult:
        link = self._link
        after = self._g._target_check(link.prompt, self._judged.hostname)
        self._g._audit_target(self._run, self._device, after, "after")
        return self._finish_result(
            RunStatus.CHANGED, code, lines=self._line_results(None), output=self._output_text(), change=change, after=after,
        )

    def _waited(self) -> RunResult:
        return self._finish_result(
            RunStatus.WAITED, None, lines=self._line_results(None), output=self._output_text(),
            notes=("N 秒待ちました。終了は確認していません（コマンドは機器で動き続けている可能性があります）",),
        )

    def _finish_result(
        self,
        status: RunStatus,
        code: str | None,
        *,
        detail: str = "",
        lines: Sequence[LineOutcome] | None = None,
        output: str = "",
        change: str | None = None,
        after: target.TargetCheck | None = None,
        waiting: str | None = None,
        notes: Sequence[str] = (),
        password: bool = False,
        awaiting: bool = False,
        read_done: bool = False,
        hop: HopPlan | None = None,
    ) -> RunResult:
        g, events = self._g, self._events
        if status is not RunStatus.HOP_SENT:  # 乗り込んだ後のプロンプトは、AI 用のシェルの外ではない（乗り込みの部品が見る）
            g._note_prompt_after(status, self._link, self._device)
        stop = reasons.REASONS[code] if code is not None else None
        if stop is not None and self._sent_any():  # もう送ったあとに止まった：「何も送っていません」と書かない
            stop = reasons.after_sent(code)
        outcomes = tuple(lines) if lines is not None else tuple(self._outcomes)
        flag = self._flag(password=password)
        all_notes = tuple(self._judged.notes) + tuple(note for note in notes if note not in self._judged.notes)
        pager = self._pager()
        if pager.pages:
            events.put(record.PAGER_ANSWERED, device=self._device, **pager.to_dict())
        # 出力は、LLM に渡してよいときだけ、伏せ字の後で書く（許可の無いフォルダ・秘密ファイルの印・パスワードの画面では、端末ログの位置だけ）
        position = self._link.log_position()
        fields: dict[str, Any] = {
            "device": self._device, "status": status.value, "log_file": position[0], "log_end": position[1],
            "exit_codes": [line.exit_code for line in outcomes], "pager": pager.to_dict(),
        }
        if flag is not None and flag.allowed and output:
            fields["output"] = events.masked(output)
        if status in (RunStatus.FINISHED, RunStatus.UNEXPECTED, RunStatus.WAITED, RunStatus.CHANGED) or output:
            events.put(record.OUTPUT, **fields)
        if stop is not None:
            events.put(record.STOPPED, device=self._device, reason=stop.code, status=status.value, detail=events.masked(detail), phase="run")
        if read_done and status in (RunStatus.FINISHED, RunStatus.UNEXPECTED):
            g.record_read_finished(self._judged)
        return RunResult(
            status, self._device, gate=self._judged, stop=stop, stop_detail=detail, lines=outcomes,
            output="" if password else output, pager=pager, llm=flag, change=change, target_after=after, waiting=waiting,
            reply_sent=self._reply_sent, awaiting_approval=awaiting, notes=all_notes, task_id=events.task_id, hop=hop,
        )


@dataclass(frozen=True)
class _Review:
    """送った後の見直しの結果。"""

    after: target.TargetCheck
    prompt_changed: bool = False
    notes: tuple[str, ...] = ()
    unconfirmed: bool = False  # 送った後の画面の最後の行が、覚えたプロンプトだと確かめられなかった（REQ-63：AI 用のシェルの外へ出た可能性）


def _examples(lines: Sequence[Classification]) -> tuple[NeverEndsExample, ...]:
    found: list[NeverEndsExample] = []
    for line in lines:
        for example in line.never_ends_examples:
            if example not in found:
                found.append(example)
    return tuple(found)


def _view(line: Classification, os_kind: str) -> LineView:
    decision = decide(line)
    return LineView(
        command=line.command,
        category=line.category.value,
        category_label=line.category.label,
        marks=tuple(mark.label for mark in line.marks),
        reasons=tuple(reason.text for reason in line.reasons),
        opaque=line.opaque,
        danger_words=line.danger_words,
        llm_judgment=line.llm_judgment.text() if line.llm_judgment is not None else "",
        decision=decision.kind,
        decision_label=decision.label,
        patterns=tuple(PatternView(os_kind, pattern.ident, pattern.item) for pattern in decision.patterns),
    )


def _line_descriptor(line: Classification) -> str:
    """行の分類と印を、短い文字にする（監査ログ用。コマンドの文は入れない）。例：``change`` ・ ``read+heavy_read``。"""
    marks = sorted(mark.value for mark in line.marks)
    return line.category.value + ("+" + "+".join(marks) if marks else "")


def _question_fields(question: object) -> dict[str, Any]:
    """作業記録に書く、問いの中身（コマンドの文は伏せ字の部品を通さずには書かないので、種類・場面・機器だけ）。"""
    fields: dict[str, Any] = {}
    for name in ("device", "kind", "scene", "after_sent", "stalled_seconds"):
        value = getattr(question, name, None)
        if value is not None:
            fields[name] = value
    return fields


def _answer_text(answer: object) -> str:
    if isinstance(answer, NoAnswer):
        return "no_answer"
    return str(getattr(answer, "value", answer))


__all__ = ["DEFAULT_SHELL", "LlmFlag", "SendGate"]
