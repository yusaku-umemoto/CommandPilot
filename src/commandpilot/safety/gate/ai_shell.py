"""AI 用のシェル（まっさらな sh。ADR-0030 の 2026-11-21 の注記・REQ-63）。

送信ゲートはコマンドの名前を信じて分類する。機器の上でその名前が利用者の別名・関数・PATH の中の自作スクリプトだと、中身は別のものになる。
これを、調べてから避けるのではなく、**穴の無い場所で打つ**ことで塞ぐ。Linux の機器で AI の作業を始めるとき、``env -i`` で環境を空にし、PATH を決まった
4つの場所だけにした sh を1つ立ち上げ、AI のコマンドはその中で打つ。

この部品は、**ゲートの外の専用の口**から、次の4つの固定の文だけを送る（ADR-0013 への注記の案：決定者の回答 2026-11-21）。

- 立ち上げ（``start``）：引用符で囲んだ語だけの1行。変わるのは乱数（``secrets`` で作る8桁の16進）だけ
- 確かめ（立ち上げの後に自動）：``CP_OK <乱数> <実行ファイル>`` が返る・実行ファイルが知っているシェル（``/proc`` が無ければ空でよい）・``alias`` が空
- 人が端末に打った後の立ち上げ直し（``before_step``）：``exec`` を付けた立ち上げの文を新しい乱数で送る
- 作業の終わり（``close``）：``exit``

**外から文を渡す引数は無い**（AI・設定・CLI の引数・依頼のファイルのどれからも渡せない。公開の口に文字列の引数は無い。試験が見る）。
送った文は、作業記録に専用の出来事（``ai_shell_started``・``ai_shell_checked``・``ai_shell_left``・``ai_shell_exit``）で書く（送信ゲートの出来事
``command_sending``・``command_sent`` は使わない。AI の手の数・送った数・LLM の呼び出しに数えない）。端末ログには、AI の送信の口を通るのでそのまま残る。

確かめが通らないとき（rbash・csh など）は、そのタブの AI の作業は**全部人の承認**にする（止めはしない）。理由は ``AiShellState.manual_reason``。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Any, Final

from commandpilot.safety.gate import record, target
from commandpilot.safety.gate.link import LOG_PAUSED, TICKET_SENT, GateLink
from commandpilot.safety.gate.screen import check_screen
from commandpilot.safety.gate.waiting import WaitSettings
from commandpilot.settings.devices import model
from commandpilot.terminal.completion import defaults, prompt_track
from commandpilot.terminal.completion.marker import SKIP_SHELL_CHANGE, MarkedCommand, new_marker_id, prepare
from commandpilot.terminal.completion.types import PromptState
from commandpilot.terminal.completion.watch import (
    FINISHED,
    SHELL_CHANGED,
    REASON_NO_MARKER_SIGNAL,
    WAITING,
    CommandWatch,
    Verdict,
)

# 形（フォルダの設定で決まる）
FORM_CLEAN: Final = "clean"  # env -i の、まっさらな sh
FORM_INHERIT_ENV: Final = "inherit_env"  # 利用者の環境変数を引き継ぐ（ENV・BASH_ENV だけ外す）
FORM_RC: Final = "rc"  # 利用者のシェルのまま打つ（立ち上げない。別名・関数も効く）
FORM_NONE: Final = "none"  # 立ち上げない（機種がネットワーク機器・シェルの種類が other など）

PROMPT_WORD: Final = "CPSH"
SHELL_PATH: Final = "/usr/sbin:/usr/bin:/sbin:/bin"
ENV_PROGRAMS: Final = ("/usr/bin/env", "/bin/env")  # 1つ目が無ければ、2つ目でもう1回だけ試す

# 確かめの文（固定）。出力の最初の行が ``CP_OK <乱数> <実行ファイル>``、そのあとの出力（alias の出力）が空であること
CHECK_TEXT: Final = "printf '%s%s %s\\n' CP_ OK \"$CP_NONCE $(readlink /proc/$$/exe 2>/dev/null)\"; alias"
KNOWN_SHELLS: Final = frozenset({"dash", "bash", "busybox", "sh", "ash", "mksh"})
EXIT_TEXT: Final = "'exit'"

BANNER_STUCK: Final = "AI 用シェルを実行中です。exit で元のシェルに戻ります"

# 全部人の承認にする理由（AI の欄に出す）
PROBLEM_SCREEN: Final = "画面が、打てる状態ではなかったので、AI 用シェルを起動していません"
PROBLEM_TARGET: Final = "接続先が機器一覧と合わないので、AI 用シェルを起動していません"
PROBLEM_LAUNCH: Final = "AI 用シェルを起動できませんでした（env が使えない・制限されたシェルなど）"
PROBLEM_PROMPT: Final = "AI 用シェルを起動した後の画面が、想定の形ではありませんでした"
PROBLEM_NO_ANSWER: Final = "AI 用シェルの確認の応答が返りませんでした"
PROBLEM_NONCE: Final = "AI 用シェルの確認の乱数が一致しませんでした（環境変数が渡っていません）"
PROBLEM_ALIAS: Final = "AI 用シェルにエイリアスがあります"
PROBLEM_SHELL: Final = "AI 用シェルが、既知のシェル（dash・bash・busybox・sh・ash・mksh）ではありませんでした"
PROBLEM_CLOSED: Final = "接続が切れました"
PROBLEM_TIMEOUT: Final = "AI 用シェルの起動の途中で、画面の変化が止まりました"
# REQ-79：端末ログが一時停止中で、起動の確かめを決められなかった（AI 用シェルを起動できないのではない。再開すると確かめられる）。AI の欄・CLI は、この文だけを出す
PROBLEM_LOG_PAUSED: Final = "端末ログが一時停止中のため、AI 用シェルの起動を確かめられません（再開すると確かめられます）"
LEFT_OUTSIDE: Final = "AI 用シェルの外へ出ました（プロンプトが変わりました）"

_CHECK_LINE: Final = re.compile(r"^CP_OK ([0-9A-Fa-f]+)(?: (.*))?$")
_PROMPT_LINE: Final = re.compile(rf"{PROMPT_WORD}[0-9A-Fa-f]{{8}}\$")
_NONCE: Final = re.compile(r"^[0-9A-Fa-f]{8}$")


_AT_ORIGINAL: Final = "original"
_AT_SHELL: Final = "shell"
_AT_OTHER: Final = "other"
_AT_UNKNOWN: Final = "unknown"


def _is_shell_prompt(prompt: PromptState) -> bool:
    """AI 用のシェルのプロンプト（``CPSH<8桁の16進>`` ＋ ``$``）か。"""
    return prompt.base is not None and prompt.privilege == "$" and re.fullmatch(rf"{PROMPT_WORD}[0-9A-Fa-f]{{8}}", prompt.base) is not None


def prompt_base_of(nonce: str) -> str:
    """AI 用のシェルのプロンプトの大元（``CPSH<乱数>``。終わりの文字は ``$``）。"""
    return f"{PROMPT_WORD}{nonce}"


@dataclass
class AiShellState:
    """AI 用のシェルの今の状態。ゲートと作業の流れが同じものを見る（書くのはこのファイルの ``AiShell`` とゲートの「外へ出た」の印だけ）。"""

    form: str = FORM_NONE
    nonce: str | None = None
    verified: bool = False  # 確かめが通った
    inside: bool = False  # 画面が AI 用のシェルのプロンプトの中にいる（立ち上げた後で、まだ抜けていない）
    manual_reason: str | None = None  # あれば、AI の作業は読み取りも含めて全部人の承認
    left_reason: str | None = None  # 外へ出たときの理由
    target: target.TargetCheck | None = None  # 立ち上げの直前の接続先の確認（中にいる間のプロンプトにはホスト名が無いので、この結果を使う）
    original_prompt: PromptState | None = None  # 立ち上げる前のプロンプト（終わりに戻る先）
    human_mark: int = 0  # 立ち上げの時点の「人が送った回数」
    stuck: bool = False  # 作業の終わりに抜けられなかった
    log_paused: bool = False  # 確かめが通らなかった理由が、端末ログの一時停止（REQ-79。manual_reason が PROBLEM_LOG_PAUSED のとき）

    @property
    def prompt_base(self) -> str | None:
        return prompt_base_of(self.nonce) if self.nonce else None

    @property
    def active(self) -> bool:
        """確かめの済んだ AI 用のシェルの中にいる（「常に承認」を効かせてよい前提）。"""
        return self.inside and self.verified and self.manual_reason is None and self.form in (FORM_CLEAN, FORM_INHERIT_ENV)

    def in_prompt(self, prompt: PromptState) -> bool:
        """覚えているプロンプトが、AI 用のシェルのものか。"""
        return self.inside and self.prompt_base is not None and prompt.base == self.prompt_base

    def mark_left(self, reason: str) -> None:
        """AI 用のシェルの外へ出たとみなす。そのあとの AI のコマンドは全部人の承認。"""
        self.inside = False
        self.verified = False
        self.left_reason = reason
        self.manual_reason = reason
        self.log_paused = False


@dataclass(frozen=True)
class AiShellReport:
    """作業の流れが画面・CLI へ知らせる AI 用のシェルの様子。"""

    form: str
    inherit_env: bool
    load_rc: bool
    started: bool  # 立ち上げて、確かめが通った
    problem: str | None  # 確かめが通らなかった・外へ出た理由（全部人の承認になる）
    stuck: bool  # 作業の終わりに抜けられなかった
    banner: str | None  # 抜けられなかったときの帯の文
    nonce: str | None = None  # 抜けられなかった AI 用のシェルの乱数（画面が覚えて、次の作業で exec の形にする）
    log_paused: bool = False  # 確かめが通らなかったのは、端末ログが一時停止中で決められなかったため（REQ-79。problem は PROBLEM_LOG_PAUSED の文）


@dataclass
class _Outcome:
    """固定の1文を送った結果。"""

    verdict: Verdict | None
    problem: str | None = None


class AiShell:
    """AI 用のシェルを立ち上げ・確かめ・立ち上げ直し・閉じる。送る文は、このファイルの決まった形だけ（外から渡せない）。

    ``inherit_env``・``load_rc`` はフォルダの設定の効く値（呼ぶ側が渡す）。``load_rc`` がオンなら立ち上げない（利用者のシェルのまま打つ）。
    ``hostname`` は機器一覧のホスト名（接続先の軽い確認に使う。None は未登録）。
    """

    def __init__(
        self,
        link: GateLink,
        *,
        record_sink: record.RecordSink | None = None,
        known_secrets: tuple[str, ...] = (),
        device: str = "",
        hostname: str | None = None,
        inherit_env: bool = False,
        load_rc: bool = False,
        stall_seconds: float = defaults.STALL_SECONDS,
        waiting: WaitSettings | None = None,
        nonce_factory: Callable[[], str] = new_marker_id,
        marker_factory: Callable[[], str] = new_marker_id,
        leftover: str | None = None,
        on_change: Callable[[str, AiShellReport], None] | None = None,
    ) -> None:
        self._link = link
        self._events = record.Events(record_sink, known_secrets=known_secrets)
        self._device = device
        self._hostname = hostname
        self._inherit_env = inherit_env
        self._load_rc = load_rc
        self._stall = stall_seconds
        self._wait = waiting if waiting is not None else WaitSettings()
        self._nonce_factory = nonce_factory
        self._marker_factory = marker_factory
        self._leftover = leftover
        self._on_change = on_change
        self.state = AiShellState(form=_form_of(inherit_env, load_rc))

    # ---- 読む口 ----

    @property
    def inherit_env(self) -> bool:
        return self._inherit_env

    @property
    def load_rc(self) -> bool:
        return self._load_rc

    def report(self) -> AiShellReport:
        """今の様子（作業の流れが画面・CLI へ知らせる）。"""
        return self._report(None)

    def _report(self, banner: str | None) -> AiShellReport:
        state = self.state
        return AiShellReport(
            form=state.form, inherit_env=self._inherit_env, load_rc=self._load_rc, started=state.inside and state.verified,
            problem=state.manual_reason, stuck=state.stuck, banner=banner or (BANNER_STUCK if state.stuck else None),
            nonce=state.nonce if state.stuck else None, log_paused=state.log_paused,
        )

    # ---- 立ち上げ（作業の初め） ----

    def start(self) -> AiShellReport:
        """AI 用のシェルを立ち上げて確かめる（作業の最初の1手の前。画面の確かめ・接続先の確認が済んだ後）。AI の番は、この中で取って返す。

        画面が、前の作業が抜けられずに残した AI 用のシェル（leftover）のプロンプトのときは、exec の形で立ち上げ直す。
        load_rc がオンなら立ち上げない（確かめもしない。利用者のシェルのまま打つ）。
        """
        state = self.state
        if self._load_rc:
            state.form = FORM_RC
            return self.report()
        with self._turn() as ok:
            if not ok:
                self._fail(PROBLEM_CLOSED if self._link.is_closed else PROBLEM_SCREEN)
                return self.report()
            replace_known = False
            if self._leftover:
                screen = self._link.screen_state()
                replace_known = screen is not None and screen.prompt.base == prompt_base_of(self._leftover)
            self._launch(exec_form=replace_known, remember_original=not replace_known)
        return self.report()

    # ---- 人が端末に打った後（AI の1手の前。AI の番を持っている間に呼ぶ） ----

    def before_step(self) -> None:
        """前の1手の後に人が端末に打っていたら、AI 用のシェルの様子を見直す。AI の番を持っている間（ゲートの送る処理の頭）に呼ぶ。

        画面がまだ AI 用のシェルのプロンプトなら、``exec`` 付きの立ち上げ直しと確かめ。外へ出ていて、元のプロンプトに戻っているなら、最初からやり直す。
        そのどちらでもない（人が別のシェルに入ったなど）ときは何もしない（ゲートの画面の確かめが「人に渡す」にする）。
        """
        state = self.state
        if self._load_rc or state.form not in (FORM_CLEAN, FORM_INHERIT_ENV):
            return
        if state.nonce is None or self._link.human_sends == state.human_mark:
            return
        if not self._link.has_turn:
            return
        screen = self._link.screen_state()
        if screen is None:
            return
        if state.inside and state.in_prompt(screen.prompt):
            judged = prompt_track.judge_last_line(screen.last_line, screen.prompt)
            if judged.kind in (prompt_track.PROMPT, prompt_track.RENAMED) and check_screen(screen).ok:
                self._launch(exec_form=True, remember_original=False)
                self._changed("restart")
                return
        original = state.original_prompt
        if original is None:
            return
        judged = prompt_track.judge_last_line(screen.last_line, original)
        if judged.kind in (prompt_track.PROMPT, prompt_track.RENAMED) and check_screen(replace(screen, prompt=judged.state)).ok:
            self._link.set_prompt(judged.state)
            state.inside = False
            self._reset_for_restart()
            self._launch(exec_form=False, remember_original=True)
            self._changed("restart")

    def left_outside(self) -> None:
        """送った後のプロンプトが AI 用のシェルのものでなくなった：外へ出たとみなす（そのあとの AI のコマンドは全部人の承認）。ゲートが呼ぶ。"""
        self.state.mark_left(LEFT_OUTSIDE)
        self._changed("left")

    def _changed(self, phase: str) -> None:
        if self._on_change is None:
            return
        try:
            self._on_change(phase, self.report())
        except Exception:
            pass  # 知らせの失敗で、作業を止めない

    # ---- 作業の終わり ----

    def close(self) -> AiShellReport:
        """作業の終わり。AI 用のシェルの中なら ``exit`` を送って、元のプロンプトを覚え直す。AI の番は、この中で取って返す。

        画面の最後の行を見て決める。
        - 元のプロンプトに戻っている（人が exit を打った・AI の exit を人が承認した）：もう抜けているので、何も送らず、元のプロンプトを覚え直す（帯は出さない）。
        - ``CPSH<乱数>$`` のプロンプトで、打ちかけの文字が無く、AI の番が取れる：``exit`` を送る。送った後が元のプロンプト（か、CPSH 以外のプロンプト）なら抜けた。
          また ``CPSH<乱数>$`` に戻った（入れ子の AI 用のシェルだった）なら、まだ中にいる扱いで、帯を出す。
        - それ以外（手動に切り替えた・コマンドが動いている・番が取れない・別のシェルの中）：``exit`` は送らず、帯の文を返す（``AiShellReport.stuck``）。
        """
        state = self.state
        if state.nonce is None or (not state.inside and state.left_reason is None):
            return self.report()
        screen = self._link.screen_state()
        where, _shell_prompt = self._where(screen)
        if where == _AT_ORIGINAL:
            assert screen is not None and state.original_prompt is not None
            judged = prompt_track.judge_last_line(screen.last_line, state.original_prompt)
            self._link.set_prompt(judged.state)
            self._left_cleanly("元のプロンプトに戻っているので、exit を送っていません")
            return self.report()
        if self._link.manual_switched:  # 人が手動に切り替えた（人が打っている最中に exit を混ぜない）
            return self._stuck("人が手動に切り替えたので、exit を送っていません")
        if where != _AT_SHELL:
            if not state.inside:
                return self._stuck("AI 用シェルの外にいるため、exit を送信していません")
            return self._stuck("画面が AI 用シェルのプロンプトではないため、exit を送信していません")
        with self._turn() as ok:
            if not ok:
                return self._stuck("AI の操作権を取得できなかったため、exit を送信していません")
            screen = self._link.screen_state()
            where, shell_prompt = self._where(screen)
            if where != _AT_SHELL or shell_prompt is None or screen is None or not check_screen(replace(screen, prompt=shell_prompt)).ok:
                return self._stuck("打ちかけの文字がある・コマンドが動いているので、exit を送っていません")
            self._link.set_prompt(shell_prompt)
            state.nonce = (shell_prompt.base or "")[len(PROMPT_WORD):]  # 画面の AI 用のシェルを、今の中として扱う（乱数は画面のものに合わせる）
            state.inside = True
            outcome = self._run_fixed(EXIT_TEXT, shell_change=True, state=shell_prompt)
            verdict = outcome.verdict
            if verdict is not None and verdict.kind == SHELL_CHANGED:
                after = verdict.state
                if _is_shell_prompt(after):  # 入れ子の AI 用のシェルだった：別の CPSH のプロンプトに戻っただけ
                    self._link.set_prompt(after)
                    state.nonce = (after.base or "")[len(PROMPT_WORD):]
                    return self._stuck("exit を送りましたが、別の AI 用シェルのプロンプトに戻りました", sent=True)
                original = state.original_prompt
                restored = original if original is not None and original.base == after.base else after
                self._link.set_prompt(restored)
                self._left_cleanly(None)
                return self.report()
            reason = outcome.problem or "exit を送りましたが、元のプロンプトに戻りませんでした"
            return self._stuck(reason, sent=True)

    def _where(self, screen: Any) -> tuple[str, PromptState | None]:
        """画面の最後の行が、元のプロンプト・AI 用のシェルのプロンプト（``CPSH<乱数>$``。乱数は問わない）・そのほか、のどれか。"""
        if screen is None:
            return _AT_UNKNOWN, None
        original = self.state.original_prompt
        if original is not None:
            judged = prompt_track.judge_last_line(screen.last_line, original)
            if judged.kind in (prompt_track.PROMPT, prompt_track.RENAMED):
                return _AT_ORIGINAL, judged.state
        if _PROMPT_LINE.fullmatch(screen.last_line.strip()) is not None:
            learned = prompt_track.learn_new_prompt(screen.last_line.strip())
            if learned is not None and _is_shell_prompt(learned):
                return _AT_SHELL, learned
        return _AT_OTHER, None

    def _left_cleanly(self, reason: str | None) -> None:
        """抜けた（exit を送って戻った・もう元のプロンプトに戻っていた）。"""
        state = self.state
        state.inside = False
        state.verified = False
        state.stuck = False
        state.left_reason = None
        if reason is None:
            self._events.put(record.AI_SHELL_EXIT, device=self._device, sent=True, result="exited", text=EXIT_TEXT, nonce=state.nonce)
        else:
            self._events.put(record.AI_SHELL_EXIT, device=self._device, sent=False, result="already_outside", reason=reason, nonce=state.nonce)

    def _stuck(self, reason: str, *, sent: bool = False) -> AiShellReport:
        state = self.state
        state.stuck = True
        self._events.put(record.AI_SHELL_EXIT, device=self._device, sent=sent, result="stuck", reason=reason, nonce=state.nonce)
        return self._report(BANNER_STUCK)

    # ---- 中身 ----

    @contextmanager
    def _turn(self) -> Iterator[bool]:
        """AI の番を持って使う。すでに持っていれば、そのまま使い、返さない（ゲートの送る処理の中から呼ばれたとき）。"""
        link = self._link
        if link.has_turn:
            yield True
            return
        if link.is_closed or not link.take_turn():
            yield False
            return
        try:
            yield True
        finally:
            link.give_back_turn()

    def _reset_for_restart(self) -> None:
        state = self.state
        state.verified = False
        state.manual_reason = None
        state.log_paused = False
        state.left_reason = None
        state.stuck = False

    def _fail(self, reason: str) -> None:
        self.state.manual_reason = reason
        self.state.log_paused = reason == PROBLEM_LOG_PAUSED
        self.state.verified = False

    def _launch(self, *, exec_form: bool, remember_original: bool) -> None:
        """立ち上げて確かめる。通ればプロンプトを覚える。通らなければ ``manual_reason`` を入れる（全部人の承認）。"""
        link, state = self._link, self.state
        if link.log_problem() == LOG_PAUSED:  # 端末ログが一時停止中：起動を確かめられない。何も送らない（REQ-79）
            self._fail(PROBLEM_LOG_PAUSED)
            return
        screen = link.screen_state()
        if screen is None or not check_screen(screen).ok:
            self._fail(PROBLEM_SCREEN)
            return
        if remember_original:
            state.original_prompt = link.prompt
            found = target.check_target(link.prompt, self._hostname, "linux")
            state.target = found
            if found.status == target.MISMATCH:
                self._fail(PROBLEM_TARGET)
                return
        elif state.target is None:
            # 前の作業が残した AI 用のシェルの中：プロンプトにホスト名が無いので、確かめられない（同じタブ＝同じ接続なので、そのまま使う）
            state.target = target.TargetCheck(target.UNVERIFIED, None, self._hostname)
        self._reset_for_restart()
        before = link.prompt
        for index, program in enumerate(ENV_PROGRAMS):
            nonce = self._nonce_factory()
            text = launch_text(nonce, program=program, exec_form=exec_form, inherit_env=self._inherit_env)
            outcome = self._run_fixed(text, shell_change=True, state=before)
            verdict = outcome.verdict
            self._events.put(
                record.AI_SHELL_STARTED, device=self._device, form=state.form, nonce=nonce, text=self._events.masked(text),
                exec=exec_form, env_program=program, inherit_env=self._inherit_env,
                result=_verdict_name(verdict), reason=outcome.problem,
            )
            if verdict is None:
                self._fail(outcome.problem or PROBLEM_LAUNCH)
                return
            if verdict.kind == FINISHED and index + 1 < len(ENV_PROGRAMS):
                continue  # 元のプロンプトのまま。env が無いかもしれない：'/bin/env' でもう1回だけ試す
            if verdict.kind != SHELL_CHANGED:
                self._fail(PROBLEM_LAUNCH)
                return
            learned = verdict.state
            if learned.base != prompt_base_of(nonce) or learned.privilege != "$":
                link.set_prompt(learned)  # 想定と違う形：新しいシェルのプロンプトとして覚えるが、AI の作業は全部人の承認
                self._fail(PROBLEM_PROMPT)
                return
            link.set_prompt(learned)
            state.nonce = nonce
            state.inside = True
            self._check(nonce)
            state.human_mark = link.human_sends
            return
        self._fail(PROBLEM_LAUNCH)

    def _check(self, nonce: str) -> None:
        """確かめの文を送って、通るか見る。通らなければ ``manual_reason``。"""
        state, link = self.state, self._link
        outcome = self._run_fixed(CHECK_TEXT, shell_change=False, state=link.prompt)
        problem = outcome.problem
        executable: str | None = None
        if problem is None:
            verdict = outcome.verdict
            if verdict is None or verdict.kind != FINISHED:
                problem = PROBLEM_NO_ANSWER
            else:
                problem, executable = parse_check(verdict.output or "", nonce)
        self._events.put(
            record.AI_SHELL_CHECKED, device=self._device, nonce=nonce, text=CHECK_TEXT, passed=problem is None, reason=problem,
            executable=executable,
        )
        if problem is None:
            state.verified = True
            state.manual_reason = None
        else:
            self._fail(problem)

    def _run_fixed(self, text: str, *, shell_change: bool, state: PromptState) -> _Outcome:
        """固定の1文を、ゲートを通さずに送り、プロンプトが決まるまで待つ。判定が出なければ ``problem`` を返す（AI の番を持っているときだけ呼ぶ）。"""
        link, wait = self._link, self._wait
        if shell_change:
            prepared = MarkedCommand(text=text, marker_id=None, skip_reason=SKIP_SHELL_CHANGE, shell_change=True)
        else:
            prepared = prepare(text, shell="sh", use_marker=True, id_factory=self._marker_factory)
        feed = link.open_feed()
        try:
            ticket = link.send_line(prepared.text)
            deadline = wait.clock() + wait.long_stall_seconds
            while True:
                decided = ticket.wait(wait.poll_seconds)
                if decided is not None:
                    break
                if wait.clock() >= deadline:
                    return _Outcome(None, PROBLEM_TIMEOUT)
            if str(decided) != TICKET_SENT:
                if link.is_closed:
                    return _Outcome(None, PROBLEM_CLOSED)
                return _Outcome(None, PROBLEM_LOG_PAUSED if link.log_problem() == LOG_PAUSED else PROBLEM_LAUNCH)  # 端末ログの一時停止で断られた（REQ-79）
            watch = CommandWatch(
                prepared, state=state, started_at=wait.clock(), link=link.kind, stall_seconds=self._stall,
                long_stall_seconds=wait.long_stall_seconds, actor="ai", auto_answer=False,
            )
            last_output = wait.clock()
            while True:
                if link.is_closed:
                    return _Outcome(None, PROBLEM_CLOSED)
                chunk = feed.get(wait.poll_seconds)
                now = wait.clock()
                if chunk is not None:
                    verdict = watch.receive(chunk, now).verdict
                    last_output = now
                else:
                    verdict = watch.check(now)
                if verdict is not None:
                    if verdict.kind == WAITING:
                        return _Outcome(None, PROBLEM_TIMEOUT)
                    if verdict.kind in (FINISHED, SHELL_CHANGED):
                        return _Outcome(verdict)
                    if verdict.reason == REASON_NO_MARKER_SIGNAL:
                        return _Outcome(verdict, PROBLEM_NO_ANSWER)
                if now - last_output >= wait.long_stall_seconds:
                    return _Outcome(None, PROBLEM_TIMEOUT)
        finally:
            link.close_feed()


# ---- 固定の文を作る（変わるのは乱数だけ。外から文字を渡す口は無い） ----


def launch_text(nonce: str, *, program: str = ENV_PROGRAMS[0], exec_form: bool = False, inherit_env: bool = False) -> str:
    """立ち上げの1行（語はすべて引用符で囲む。囲まないと、zsh のどこでも効く別名に書き換えられる）。``nonce`` は8桁の16進だけ受ける。"""
    if _NONCE.fullmatch(nonce) is None:
        raise ValueError("乱数は8桁の16進です")
    if program not in ENV_PROGRAMS:
        raise ValueError("env の場所は決まった2つだけです")
    words: list[str] = []
    if exec_form:
        words.append("'exec'")
    words.append(f"'{program}'")
    if inherit_env:
        # 利用者の環境変数（PATH を含む）をそのまま渡す。ENV・BASH_ENV だけ外す（sh に rc ファイルを読ませない。読ませるのは「シェルの設定を読み込む」の役目）
        words += ["'-u'", "'ENV'", "'-u'", "'BASH_ENV'"]
    else:
        words += [
            "'-i'", '"HOME=$HOME"', '"TERM=$TERM"', "'LANG=C.UTF-8'", "'PAGER=cat'", "'SYSTEMD_PAGER=cat'", f"'PATH={SHELL_PATH}'",
        ]
    if inherit_env:
        words += ["'PAGER=cat'", "'SYSTEMD_PAGER=cat'"]
    words += [f"'CP_NONCE={nonce}'", f"'PS1={prompt_base_of(nonce)}$ '", "'/bin/sh'", "'-i'"]
    return " ".join(words)


def parse_check(output: str, nonce: str) -> tuple[str | None, str | None]:
    """確かめの出力を読む。(通らない理由 or None, 実行ファイルの名前 or None)。"""
    lines = [line.rstrip("\r") for line in output.splitlines()]
    index = next((i for i, line in enumerate(lines) if _CHECK_LINE.match(line.strip())), None)
    if index is None:
        return PROBLEM_NO_ANSWER, None
    matched = _CHECK_LINE.match(lines[index].strip())
    assert matched is not None
    if matched.group(1).lower() != nonce.lower():
        return PROBLEM_NONCE, None
    executable = (matched.group(2) or "").strip()
    name = executable.rsplit("/", 1)[-1] if executable else ""
    if name and name not in KNOWN_SHELLS:
        return PROBLEM_SHELL, name
    rest = [line.strip() for line in lines[index + 1 :]]
    if any(line and _PROMPT_LINE.fullmatch(line) is None for line in rest):  # alias の出力が空でない（プロンプトの行は出力ではない）
        return PROBLEM_ALIAS, name or None
    return None, name or None


def shell_applies(device: object) -> bool:
    """機器の、実際に使うシェルの種類が、AI 用のシェルを立ち上げてよいもの（bash・zsh・sh・busybox）か。other（ネットワーク機器など）は当てない。"""
    return model.effective_shell(device) in defaults.MARKER_SHELLS  # type: ignore[arg-type]


def _form_of(inherit_env: bool, load_rc: bool) -> str:
    if load_rc:
        return FORM_RC
    return FORM_INHERIT_ENV if inherit_env else FORM_CLEAN


def _verdict_name(verdict: Verdict | None) -> str:
    return verdict.kind if verdict is not None else "no_verdict"


__all__ = [
    "BANNER_STUCK",
    "PROBLEM_LOG_PAUSED",
    "CHECK_TEXT",
    "EXIT_TEXT",
    "FORM_CLEAN",
    "FORM_INHERIT_ENV",
    "FORM_NONE",
    "FORM_RC",
    "AiShell",
    "AiShellReport",
    "AiShellState",
    "launch_text",
    "parse_check",
    "prompt_base_of",
    "shell_applies",
]
