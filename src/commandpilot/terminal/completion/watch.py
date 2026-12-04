"""1つのコマンドを見張って、終わったか・入力を待っているかを決める（ADR-0011 決定1〜5・ADR-0012。REQ-35）。

端末にも送信の経路にもつながない、端末から切り離した部品。時刻は引数で受け取る（偽の時計で試せる）。機器へは何も送らず、
ページャへの答えも「返すべき文字」を結果に入れるだけ（送るのは REQ-37 の送信ゲートを通したときだけ）。

使い方：

1. ``prepare_command`` で送る文字を作る（目印を付けるか、付けない理由は何か）。
2. ``CommandWatch`` に、覚えているプロンプトと始めた時刻を渡して作る。
3. 機器から文字が届くたびに ``receive``（画面へ渡す文字と、判定が出ていれば判定が返る）。
4. 文字が届かない間は、時刻だけ渡して ``check``（止まったとみなす時間がたっていれば、分類した判定が返る）。
5. 受け取りの流れが終わるとき ``flush`` で、預かっていた文字を受け取る。

**時間で打ち切らない**（ADR-0011 決定5）：長く止まったら「長く止まっている」の印を付けるだけで、待つ・介入する・中止するは
呼ぶ側が決める。判定が「終わった」「シェルが変わった」「プロンプトが変わった」になったら見張りは終わりで、それより後に届く
合図（古い番号のものも、自分の番号のものも）は無視し、画面へ渡す文字から取り除くだけにする。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Final

from commandpilot.terminal.completion import defaults
from commandpilot.terminal.completion.alt_screen import AltScreenTracker
from commandpilot.terminal.completion.classify import (
    PAGER,
    Waiting,
    check_pager_additions,
    classify_last_line,
)
from commandpilot.terminal.completion.marker import MarkedCommand, MarkerScanner, new_marker_id, prepare
from commandpilot.terminal.completion.pager import PagerCounter, PagerStats, auto_answer_default, build_output
from commandpilot.terminal.completion.prompt_track import (
    CHANGED,
    NOT_PROMPT,
    PROMPT,
    RENAMED,
    compile_interrupt,
    is_prompt_line,
    judge_last_line,
    learn_new_prompt,
    reception_copy,
)
from commandpilot.terminal.completion.types import PromptState
from commandpilot.terminal.normalize import last_line, matching_copy, strip_trailing_interrupts

# 判定の種類
FINISHED: Final = "finished"  # 終わった
WAITING: Final = "waiting"  # 入力待ち
SHELL_CHANGED: Final = "shell_changed"  # シェルが変わった（新しいプロンプトを覚え直した）
PROMPT_CHANGED: Final = "prompt_changed"  # プロンプトが変わった（計画にない。人に確かめる）
UNKNOWN: Final = "unknown"  # わからない（人に回す）

# 終わりの決め手
BY_MARKER: Final = "marker"
BY_PROMPT: Final = "prompt"

# 「わからない」「入力待ち」の補足
REASON_NO_MARKER_SIGNAL: Final = "no_marker_signal"  # 目印を付けたのに合図が無いまま、元のプロンプトに戻った
REASON_PROMPT_NOT_LEARNED: Final = "prompt_not_learned"  # まだプロンプトを覚えていない
REASON_UNCLASSIFIED: Final = "unclassified"  # どの入力待ちの形にも当たらない

LINKS: Final = ("ssh", "telnet", "serial")
ACTORS: Final = ("ai", "human")


@dataclass(frozen=True)
class Verdict:
    """判定の結果。"""

    kind: str
    state: PromptState  # そのあとのプロンプトの状態
    exit_code: int | None = None
    decided_by: str | None = None
    waiting: str | None = None  # 入力待ちの種類（password・confirm・pager・continuation・fullscreen）
    answer: str | None = None  # 返すべき答え（Space か q）。ページャのときだけ。None は答えない
    pager: PagerStats = field(default_factory=PagerStats)
    output: str | None = None  # 終わったときの、全ページをつないだ出力
    idle_seconds: float = 0.0  # 最後に文字が届いてからの秒数
    long_stall: bool = False  # 「長く止まっている」の印
    reason: str | None = None


@dataclass(frozen=True)
class ReceiveResult:
    display: str  # 画面へ渡す文字（合図を取り除いたもの）
    verdict: Verdict | None
    # 見つけた全部の合図（番号・終了コード。番号は小文字。自分の番号以外も含む。REQ-42：続けて送るとき、途中の行の終了コードを拾う）
    signals: tuple[tuple[str, int], ...] = ()


def prepare_command(
    command: str,
    *,
    shell: str | None = defaults.DEFAULT_SHELL,
    use_marker: bool = True,
    extra_shell_change: Iterable[str] = (),
    id_factory: Callable[[], str] = new_marker_id,
) -> MarkedCommand:
    """送る前の準備。送る文字・番号（付けないなら ``None``）・付けない理由・シェルが変わるコマンドか、を返す。"""
    return prepare(
        command,
        shell=shell,
        use_marker=use_marker,
        extra_shell_change=extra_shell_change,
        id_factory=id_factory,
    )


class CommandWatch:
    def __init__(
        self,
        prepared: MarkedCommand,
        *,
        state: PromptState,
        started_at: float,
        planned_renames: Iterable[str] = (),
        link: str = "ssh",
        stall_seconds: float | None = None,
        long_stall_seconds: float = defaults.LONG_STALL_SECONDS,
        actor: str = "ai",
        auto_answer: bool | None = None,
        page_limit: int = defaults.PAGER_PAGE_LIMIT,
        extra_passwords: Iterable[str] = (),
        extra_pagers: Iterable[str] = (),
        interrupt_pattern: str | re.Pattern[str] | None = defaults.INTERRUPT_PATTERN,
        in_alt_screen: bool = False,
        settle_only: bool = False,
    ) -> None:
        if isinstance(planned_renames, str):
            raise TypeError("planned_renames は文字列の並びにします")
        if link not in LINKS:
            raise ValueError(f"つなぎ方は {'・'.join(LINKS)} のどれかにします: {link!r}")
        if actor not in ACTORS:
            raise ValueError(f"操作する人は {'・'.join(ACTORS)} のどれかにします: {actor!r}")
        self._prepared = prepared
        self._state = state
        # 目印の無いコマンドを、文字が届くたびではなく、出力が止まってからだけプロンプトで決める（REQ-42：続けて送るとき、前の行のプロンプトで終わりにしないため）
        self._settle_only = settle_only
        self._planned = tuple(planned_renames)
        if stall_seconds is None:
            stall_seconds = defaults.STALL_SECONDS_SERIAL if link == "serial" else defaults.STALL_SECONDS
        self._stall = stall_seconds
        self._long = long_stall_seconds
        self._extra_passwords = tuple(extra_passwords)
        self._extra_pagers = check_pager_additions(extra_pagers)  # パスワード・確認の質問の形に当たるものは断る
        self._pattern = compile_interrupt(interrupt_pattern)
        self._alt = AltScreenTracker(in_alt_screen)
        self._scanner = MarkerScanner(prepared.marker_id)
        enabled = auto_answer_default(actor) if auto_answer is None else auto_answer
        self._counter = PagerCounter(auto_answer=enabled, page_limit=page_limit)
        self._last_at = started_at
        self._raw = ""
        self._done = False
        self._counted_at = -1  # 最後にページを数えたときの受け取りの長さ
        self._answered_at = -1  # 最後に答えを返したときの受け取りの長さ

    # ---- 読む口

    @property
    def state(self) -> PromptState:
        return self._state

    @property
    def prepared(self) -> MarkedCommand:
        return self._prepared

    @property
    def done(self) -> bool:
        return self._done

    @property
    def pager_stats(self) -> PagerStats:
        return self._counter.stats

    # ---- 受け取り

    def receive(self, chunk: str, now: float) -> ReceiveResult:
        """機器から文字が届いた。画面へ渡す文字（合図を除いたもの）と、判定が出ていればその判定を返す。"""
        self._last_at = now
        self._alt.feed(chunk)
        scan = self._scanner.feed(chunk)
        if self._done:
            return ReceiveResult(scan.text, None, scan.signals)
        if scan.found_at is not None:
            self._raw += scan.text[: scan.found_at]
            verdict = self._finish(FINISHED, decided_by=BY_MARKER, state=self._state, exit_code=scan.exit_code)
            return ReceiveResult(scan.text, verdict, scan.signals)
        self._raw += scan.text
        verdict = None
        if self._prepared.marker_id is None and not self._settle_only:
            verdict = self._prompt_returned()
        return ReceiveResult(scan.text, verdict, scan.signals)

    def last_line(self) -> str:
        """受け取った文字（伏せ字の前）の、照合の写しの最後の行（REQ-42：長く止まったときに、人へ見せる画面の最後の行に使う）。"""
        return last_line(reception_copy(self._raw, self._pattern))

    def flush(self) -> str:
        """受け取りの流れが終わるとき、預かっていた文字（合図にならなかった文字）を返す。"""
        return self._scanner.flush()

    def _prompt_returned(self) -> Verdict | None:
        """目印を付けないとき：送った後に改行が届き、最後の行が覚えたプロンプトに当たれば終わり（決め手はプロンプト）。"""
        copy = reception_copy(self._raw, self._pattern)
        if "\n" not in copy:
            return None
        judged = judge_last_line(last_line(copy), self._state, self._planned)
        if judged.kind in (PROMPT, RENAMED):
            return self._finish(FINISHED, decided_by=BY_PROMPT, state=judged.state)
        return None

    # ---- 時刻だけの確かめ

    def check(self, now: float) -> Verdict | None:
        """文字が届かない間の確かめ。止まったとみなす時間がたっていなければ ``None``。

        たっていれば入力待ちの分類の順に当て、当たらなければプロンプトで判定する。時間で打ち切らない。
        """
        if self._done:
            return None
        idle = now - self._last_at
        if idle < self._stall:
            return None
        line = last_line(reception_copy(self._raw, self._pattern))
        waiting = classify_last_line(
            line,
            in_alt_screen=self._alt.inside,
            extra_passwords=self._extra_passwords,
            extra_pagers=self._extra_pagers,
        )
        if waiting is not None:
            return self._waiting_verdict(waiting, idle)
        return self._settled_verdict(line, idle)

    def _waiting_verdict(self, waiting: Waiting, idle: float) -> Verdict | None:
        long_stall = idle >= self._long
        answer: str | None = None
        if waiting.kind == PAGER and waiting.answer is not None:
            at = len(self._raw)
            if self._counted_at != at:  # 新しい止まり：ページを数えて、答えを決める
                self._counted_at = at
                answer = self._counter.stopped(waiting.answer)
                if answer is not None:
                    self._answered_at = at
            elif self._answered_at == at:  # 答えたあと、新しい文字が届いていない。同じ画面に2回答えない
                if not long_stall:
                    return None
        return Verdict(
            WAITING,
            state=self._state,
            waiting=waiting.kind,
            answer=answer,
            pager=self._counter.stats,
            idle_seconds=idle,
            long_stall=long_stall,
        )

    def _settled_verdict(self, line: str, idle: float) -> Verdict:
        long_stall = idle >= self._long
        marked = self._prepared.marker_id is not None
        stats = self._counter.stats

        def unknown(reason: str) -> Verdict:
            return Verdict(
                UNKNOWN, state=self._state, pager=stats, idle_seconds=idle, long_stall=long_stall, reason=reason
            )

        if self._state.base is None:
            return unknown(REASON_PROMPT_NOT_LEARNED)
        judged = judge_last_line(line, self._state, self._planned)
        if marked or self._prepared.shell_change:
            if judged.kind == PROMPT:
                if marked:  # 合図が無いまま元のプロンプトに戻った。終わったかは不明：成功にしない
                    return unknown(REASON_NO_MARKER_SIGNAL)
                return self._finish(FINISHED, decided_by=BY_PROMPT, state=judged.state, idle=idle)
            learned = learn_new_prompt(line)
            if learned is None:
                return unknown(REASON_UNCLASSIFIED)
            return self._finish(SHELL_CHANGED, state=learned, idle=idle)
        if judged.kind in (PROMPT, RENAMED):
            return self._finish(FINISHED, decided_by=BY_PROMPT, state=judged.state, idle=idle)
        if judged.kind == CHANGED:
            return self._finish(PROMPT_CHANGED, state=self._state, idle=idle)
        assert judged.kind == NOT_PROMPT
        return unknown(REASON_UNCLASSIFIED)

    # ---- 終わり

    def _finish(
        self,
        kind: str,
        *,
        state: PromptState,
        decided_by: str | None = None,
        exit_code: int | None = None,
        idle: float = 0.0,
    ) -> Verdict:
        previous = self._state
        self._done = True
        self._state = state
        output = self._output(previous, state) if kind == FINISHED else None
        return Verdict(
            kind,
            state=state,
            exit_code=exit_code,
            decided_by=decided_by,
            pager=self._counter.stats,
            output=output,
            idle_seconds=idle,
            long_stall=idle >= self._long,
        )

    def _output(self, before: PromptState, after: PromptState) -> str:
        """全ページをつないだ出力。割り込みの syslog の行は出力として残す。"""
        copy = matching_copy(self._raw)
        trimmed, interrupts = strip_trailing_interrupts(copy, self._pattern)
        tail = last_line(trimmed)
        prompt_lines = tuple(
            tail for known in (after, before) if is_prompt_line(tail, known)
        )
        text = build_output(
            trimmed,
            sent=self._prepared.text,
            prompt_lines=prompt_lines,
            extra_pagers=self._extra_pagers,
            had_pager=self._counter.stats.pages > 0,
        )
        if interrupts:
            text = "\n".join([*([text] if text else []), *interrupts])
        return text
