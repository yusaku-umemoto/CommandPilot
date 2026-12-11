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
)
from commandpilot.terminal.completion.types import PromptState
from commandpilot.terminal.normalize import (
    BEL,
    BS,
    ESC,
    NUL,
    _csi_end,
    last_line,
    matching_copy,
    strip_trailing_interrupts,
)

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


_OSC_END: Final = re.compile("\x07|\x1b\\\\")  # OSC の終わり（BEL か ESC \）
_OVERWRITE: Final = re.compile("[\n\r\x08]")  # 上書きで意味を持つ文字（LF・CR・BS）


class _ReceptionTail:
    """受け取った全部の照合の写し（``reception_copy``）の、最後の行と改行の有無を、届いた分だけ読んで保つ。

    文字が届くたびに全部を写し直すと、出力が長いとき時間が2乗になる（2026-12-09 のバグ調査）。結果は
    ``reception_copy(受け取った全部)`` と1文字も違わない。持ち越すものは次の3つだけ：

    - エスケープ列：終わっていないかもしれない列（CSI の途中・末尾の ESC）の文字。OSC の中は、中身が写しに
      残らないので文字は持たず、「OSC の中か」と「最後の文字が ESC か（次の塊の ``\\`` で終わる）」だけを持つ。
      写しを読むときは、終わっていない列は写しに入れない（``strip_escapes`` が末尾の終わっていない列を除くのと同じ）。
    - 上書き：書きかけの最後の行と、その中のカーソルの位置。行は LF ごとに独立している（CR の直後の LF を見る
      先読みは、どちらでも行の中身が同じになる）。
    - 末尾の割り込みの行の取り除き：終わった行について、「その行までで取り除きを始めたら、何行残り、残った最後の
      行は何か」を、最後の2行の分だけ持つ（取り除きは最後の行と、その1つ前の行しか見ないため）。
    """

    def __init__(self, interrupt: re.Pattern[str] | None) -> None:
        self._interrupt = interrupt
        self._pending = ""  # 終わっていないかもしれないエスケープ列（次の塊とつないで読み直す）
        self._in_osc = False
        self._osc_esc = False  # OSC の中で、最後に読んだ文字が ESC
        self._row: list[str] = []  # 書きかけの最後の行
        self._cursor = 0
        self._lines = 0  # 終わった行の数（k）
        self._kept: tuple[int, str] = (0, "")  # 終わった k 行で取り除きを始めたときの（残る行の数, 残った最後の行）
        self._kept_before: tuple[int, str] = (0, "")  # 同じく k-1 行のとき（k が1以上のときだけ使う）
        self._last_hit = False  # k 行目（終わった最後の行）が割り込みの行か

    def feed(self, chunk: str) -> None:
        self._overwrite(self._strip(chunk))

    def tail(self) -> tuple[bool, str]:
        """（写しに改行があるか, 写しの最後の行）。``reception_copy`` の結果に ``"\\n" in``・``last_line`` を当てたものと同じ。"""
        last = "".join(self._row)
        pattern = self._interrupt
        if pattern is None:
            kept = (self._lines + 1, last)
        elif pattern.search(last):
            kept = self._kept
        elif self._lines >= 1 and last == "" and self._last_hit:
            kept = self._kept_before
        else:
            kept = (self._lines + 1, last)
        return kept[0] >= 2, kept[1].rstrip(" \t")

    # ---- エスケープ列を除く（normalize.strip_escapes と同じ読み方を、届いた分だけ）

    def _strip(self, chunk: str) -> str:
        start = 0
        if self._in_osc:
            start = self._skip_osc(chunk, 0)
            if self._in_osc:
                return ""
        data = self._pending + chunk[start:]
        self._pending = ""
        out: list[str] = []
        index = 0
        size = len(data)
        while index < size:
            found = data.find(ESC, index)
            if found == -1:
                out.append(data[index:])
                break
            out.append(data[index:found])
            if found + 1 == size:  # 末尾の ESC：次の塊とつないで読む
                self._pending = ESC
                break
            nxt = data[found + 1]
            if nxt == "[":
                end = _csi_end(data, found + 1)
                if end is None:  # 形が崩れた：ESC だけを除き、続きはふつうの文字として読む
                    index = found + 1
                elif end == size:  # 終わっていないかもしれない：持ち越す（終わっていても、読み直せば同じ）
                    self._pending = data[found:]
                    break
                else:
                    index = end
            elif nxt == "]":
                self._in_osc = True
                self._osc_esc = False
                index = self._skip_osc(data, found + 2)
                if self._in_osc:
                    break
            elif "\x40" <= nxt <= "\x5f":
                index = found + 2
            else:
                index = found + 1
        return "".join(out).replace(BEL, "").replace(NUL, "")

    def _skip_osc(self, data: str, start: int) -> int:
        """OSC の中を読み飛ばす。終わりが見つかればその次の位置を返して OSC を出る。無ければ ``len(data)``。"""
        if self._osc_esc and data.startswith("\\", start):
            self._in_osc = False
            self._osc_esc = False
            return start + 1
        match = _OSC_END.search(data, start)
        if match is not None:
            self._in_osc = False
            self._osc_esc = False
            return match.end()
        if start < len(data):
            self._osc_esc = data[-1] == ESC
        return len(data)

    # ---- 上書き（normalize.apply_overwrite と同じ当て方を、届いた分だけ）

    def _overwrite(self, text: str) -> None:
        position = 0
        for match in _OVERWRITE.finditer(text):
            self._put(text[position : match.start()])
            char = match.group()
            if char == "\n":
                self._end_line()
            elif char == "\r":
                self._cursor = 0
            else:
                assert char == BS
                self._cursor = max(self._cursor - 1, 0)
            position = match.end()
        self._put(text[position:])

    def _put(self, piece: str) -> None:
        if not piece:
            return
        cursor = self._cursor
        if cursor == len(self._row):
            self._row.extend(piece)
        else:
            self._row[cursor : cursor + len(piece)] = piece
        self._cursor = cursor + len(piece)

    def _end_line(self) -> None:
        """行が終わった。normalize.strip_trailing_interrupts の取り除きを、この行までで始めたときの結果を足す。"""
        line = "".join(self._row)
        self._row = []
        self._cursor = 0
        pattern = self._interrupt
        hit = pattern is not None and pattern.search(line) is not None
        if hit:
            kept = self._kept
        elif pattern is not None and self._lines >= 1 and line == "" and self._last_hit:
            kept = self._kept_before
        else:
            kept = (self._lines + 1, line)
        self._kept_before = self._kept
        self._kept = kept
        self._last_hit = hit
        self._lines += 1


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
        # 受け取った文字（合図を除いたもの）。塊の並びで持ち、要るときだけつなぐ（文字列を足し続けると長さの2乗になる）
        self._raw_parts: list[str] = []
        self._raw_size = 0
        self._tail = _ReceptionTail(self._pattern)  # 照合の写しの最後の行（届いた分だけ読む）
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
            self._keep(scan.text[: scan.found_at])
            verdict = self._finish(FINISHED, decided_by=BY_MARKER, state=self._state, exit_code=scan.exit_code)
            return ReceiveResult(scan.text, verdict, scan.signals)
        self._keep(scan.text)
        verdict = None
        if self._prepared.marker_id is None and not self._settle_only:
            verdict = self._prompt_returned()
        return ReceiveResult(scan.text, verdict, scan.signals)

    def last_line(self) -> str:
        """受け取った文字（伏せ字の前）の、照合の写しの最後の行（REQ-42：長く止まったときに、人へ見せる画面の最後の行に使う）。"""
        return self._tail.tail()[1]

    def _keep(self, text: str) -> None:
        if text:
            self._raw_parts.append(text)
            self._raw_size += len(text)
            self._tail.feed(text)

    def flush(self) -> str:
        """受け取りの流れが終わるとき、預かっていた文字（合図にならなかった文字）を返す。"""
        return self._scanner.flush()

    def _prompt_returned(self) -> Verdict | None:
        """目印を付けないとき：送った後に改行が届き、最後の行が覚えたプロンプトに当たれば終わり（決め手はプロンプト）。"""
        has_newline, line = self._tail.tail()
        if not has_newline:
            return None
        judged = judge_last_line(line, self._state, self._planned)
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
        line = self._tail.tail()[1]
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
            at = self._raw_size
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
        copy = matching_copy("".join(self._raw_parts))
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
