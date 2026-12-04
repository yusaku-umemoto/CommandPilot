"""CLI で人に聞く中身（flows/human.py の口の実体）。端末のキーボードで答えを受け、知らせは標準エラーに出す。

使うのは、標準入力と標準出力の両方が端末のときだけ（ADR-0006 決定4。判定は cli/main.py）。
答えが読めない（空・EOF）ときは、安全な側の「やめて報告する」にする。人の答えを待つ時間は、どの上限にも数えない。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, TextIO

from commandpilot.cli import render_gate
from commandpilot.cli.render_gate import safe
from commandpilot.cli.render import llm_limit_text
from commandpilot.cli.render_ai_question import PHASE_TEXT, question_lines
from commandpilot.flows.human import AiAnswer, AiQuestionSet, ContinueQuestion, LimitQuestion
from commandpilot.parts.ask_user import MAX_OTHER_CHARS, has_control
from commandpilot.safety.gate.port import (
    ApprovalChoice,
    ApprovalQuestion,
    HandoverAck,
    HandoverQuestion,
    LongStallQuestion,
    NoAnswer,
    SendUnknownChoice,
    SendUnknownQuestion,
    StallChoice,
    StandingOffer,
    TargetChoice,
    TargetMismatchQuestion,
)

_ASK_RETRIES = 3  # AI の質問で、答えが決まらないときに聞き直す回数（REQ-73）


def _usable_other(text: str) -> bool:
    """「その他」に書いた文として使えるか：空でなく、500文字以内で、制御文字が無い。"""
    return bool(text) and len(text) <= MAX_OTHER_CHARS and not has_control(text)


_CONTINUE_ANSWERS = frozenset({"c", "continue", "続ける", "つづける"})
_SENT_ANSWERS = frozenset({"送られた", "sent"})
_NOT_SENT_ANSWERS = frozenset({"送られていない", "not sent", "not_sent", "not-sent"})
_WAIT_ANSWERS = frozenset({"w", "wait", "待つ"})
_ABORT_ANSWERS = frozenset({"a", "abort", "中止する", "中止"})


if TYPE_CHECKING:
    from commandpilot.cli.confirm_tty import Terminal


class _SafeReader:
    """入力が読めない（OSError・ValueError）ときも「入力の終わり」（空の文字）として扱う（承認は断る側に倒す）。"""

    def __init__(self, stream: TextIO) -> None:
        self._stream = stream

    def readline(self) -> str:
        try:
            return self._stream.readline()
        except (OSError, ValueError):
            return ""


class TtyHuman:
    """人の端末のキーボードでだけ答えを受ける。承認の既定の答えは無い（``yes`` と打ったときだけ OK）。

    承認の問いに機器名を打たせる必要は無く、``yes`` を打たせる（機器名を打たせるのは、ホスト鍵の受け入れ直しのような取り返しにくい設定の変更だけ）。
    空・入力の終わり・``yes`` 以外の文字は「断る」。送信ゲートの5つの問いは、``cli/render_gate.py`` の文を標準エラーに出して聞く。
    """

    interactive = True

    def __init__(self, stdin: TextIO, stderr: TextIO, *, save_always: Callable[[StandingOffer, int | None], bool] | None = None) -> None:
        """save_always（REQ-63）：「常に承認」を保護された設定として保存する関数（``cli/devices_edit_cmd.make_always_saver`` が作る。この部品は中核を import しない）。
        渡さないときは、承認の問いに申し出があっても、「常に承認」は選ばせない（一度だけ承認か、断るだけ）。"""
        self._stdin = stdin
        self._stderr = stderr
        self._save_always = save_always
        self._waiting_line = False
        self._terminal_cache: Terminal | None = None

    def _terminal(self) -> Terminal:
        """今ある TTY の確認の部品（``cli/confirm_tty.py``）の入力の口。使うときまで読み込まない（CLI の起動を軽く保つ）。"""
        if self._terminal_cache is None:
            from commandpilot.cli.confirm_tty import Terminal

            self._terminal_cache = Terminal(_SafeReader(self._stdin), self._stderr, self._stderr)  # type: ignore[arg-type]
        return self._terminal_cache

    def ask_limit(self, question: LimitQuestion) -> bool:
        err = self._stderr
        print(f"\n上限に来ました：{llm_limit_text(question.limit, question.value, question.current)}", file=err)
        if not question.can_wait:
            print("この上限は待っても空かないので、続けられません。Enter でやめて報告します", file=err)
            self._read_line()
            return False
        minutes = max(1, (question.max_wait_seconds or 60) // 60)
        print(f"続ける：枠が空くまで待ってから呼び直します（最長 約{minutes}分）", file=err)
        print("やめて報告する：ここまでに分かったことで報告を作ります", file=err)
        err.write("続けるなら c、やめて報告するなら Enter：")
        err.flush()
        return self._read_line().strip().lower() in _CONTINUE_ANSWERS

    def ask_continue(self, question: ContinueQuestion) -> bool:
        """「続けるか」（上限以外の止める条件）。c と打ったときだけ続ける（空・入力の終わり・ほかの文字は、やめて報告する）。"""
        err = self._stderr
        print(f"\n調査を続けますか？（{question.rounds} 周目まで終わりました）", file=err)
        print(f"  理由：{safe(question.text)}", file=err)
        print("続ける：もう少し調べます。やめて報告する：ここまでに分かったことで報告を作ります", file=err)
        err.write("続けるなら c、やめて報告するなら Enter：")
        err.flush()
        return self._read_line().strip().lower() in _CONTINUE_ANSWERS

    def ask_ai_questions(self, question: AiQuestionSet) -> tuple[AiAnswer, ...] | None:
        """AI の質問（REQ-73。ADR-0038 決定4）：問いと番号つきの選択肢を標準エラーに出し、番号か文字で答えを受ける。

        半角の数字で範囲の中なら、選んだ番号。範囲の外の数字・空・長すぎる・制御文字は聞き直す（問いごとに3回まで。決まらなければ「答えなし」）。
        数字以外の文字は「その他」の答え。「その他（自由に書く）」の番号（選択肢の数 + 1）を打つと、続けて文を聞く。入力の終わり（EOF）は、すぐ「答えなし」。
        答えを作らない・既定の答えは無い。
        """
        err = self._stderr
        print(f"\nAI からの質問（{PHASE_TEXT.get(question.phase, question.phase)}。{question.number}回目）", file=err)
        answers: list[AiAnswer] = []
        for number, item in enumerate(question.questions, start=1):
            print("", file=err)
            for line in question_lines((item,), start=number):
                print(line, file=err)
            print("番号以外の文字を入力すると、その文が「その他」の答えになります", file=err)
            answer = self._ask_one(number, len(item.choices))
            if answer is None:
                return None
            answers.append(answer)
        return tuple(answers)

    def _ask_one(self, number: int, choices: int) -> AiAnswer | None:
        """1つの問いの答えを受ける。決まらない（3回聞き直した・入力の終わり）ときは None。"""
        other_number = choices + 1
        for _attempt in range(_ASK_RETRIES):
            typed = self._line(f"問い{number}の答え（1〜{other_number}、または文）：")
            if typed is None:  # 入力の終わり
                return None
            text = typed.strip()
            if text.isascii() and text.isdigit():  # 半角の数字
                index = int(text)
                if 1 <= index <= choices:
                    return AiAnswer(choice=index)
                if index == other_number:
                    free = self._line("その他の答え（自由に書いてください）：")
                    if free is None:
                        return None
                    text = free.strip()
                    if _usable_other(text):
                        return AiAnswer(other=text)
                self._stderr.write("その答えは使えません。もう一度入力してください\n")
                continue
            if _usable_other(text):
                return AiAnswer(other=text)
            self._stderr.write("その答えは使えません（空・長すぎる・制御文字）。もう一度入力してください\n")
        return None

    def wait_notice(self, remaining_seconds: int) -> None:
        self._waiting_line = True
        self._stderr.write(f"\r待っています…最長であと {remaining_seconds} 秒    ")
        self._stderr.flush()

    def wait_done(self) -> None:
        if self._waiting_line:
            self._stderr.write("\n")
            self._stderr.flush()
            self._waiting_line = False

    # ---- 送信ゲートの5つの問い（REQ-37） ----

    def ask_approval(self, question: ApprovalQuestion) -> ApprovalChoice | NoAnswer:
        from commandpilot.cli.confirm_tty import confirm_yes

        print("\n" + render_gate.render_approval(question), file=self._stderr)
        offer = question.standing_offer if self._save_always is not None else None
        if offer is None:  # 申し出が無い問いは、今までのまま（yes だけ）
            confirmed = confirm_yes(self._terminal(), "実行してよければ yes と入力してください（それ以外は断ります）：")
            return ApprovalChoice.APPROVE if confirmed is not None else ApprovalChoice.DECLINE
        print(render_gate.render_standing_offer(question), file=self._stderr)
        answer = self._line(
            "今回だけ実行してよければ yes、次から同じ形を承認なしで送ってよければ always と入力してください（それ以外は断ります）："
        )
        typed = (answer or "").strip()
        if typed == "yes":
            return ApprovalChoice.APPROVE
        if typed != "always":
            return ApprovalChoice.DECLINE
        return self._always(offer)

    def _always(self, offer: StandingOffer) -> ApprovalChoice:
        """「常に承認」：語の境目を番号で選ばせ（Enter は「この行だけ」）、保存の関数（確認の表示と、もう一度の yes を含む）に渡す。

        境目の番号が読めなければ3回まで聞き直し、それでも読めなければ断る。覚えられなかった（確認で yes でない・書けない）ときは、
        承認の問いに戻り、今回だけの yes を聞く（常に承認は覚えない）。
        """
        from commandpilot.cli.confirm_tty import confirm_yes

        assert self._save_always is not None
        count = len(offer.words)
        example = " ".join(offer.words[: min(2, count)])
        boundary: int | None = None
        for _attempt in range(3):
            raw = self._line(
                f"どこまで同じなら、後ろは何でもよいですか？ 番号を入力してください（1〜{count}。例：{min(2, count)} なら「{example}」まで同じなら通す）。"
                "Enter は「この行だけ」（語の数まで同じ）："
            )
            if raw is None:  # 入力の終わり：決められないので断る（Enter とは違う）
                print("入力が読めなかったので、断ります", file=self._stderr)
                return ApprovalChoice.DECLINE
            typed = raw.strip()
            if typed == "":
                boundary = None
                break
            if typed.isascii() and typed.isdigit() and 1 <= int(typed) <= count:
                boundary = int(typed)
                break
            print(f"番号が読めません（1〜{count} の数字か、Enter だけ）", file=self._stderr)
        else:
            print("番号が決まらなかったので、断ります", file=self._stderr)
            return ApprovalChoice.DECLINE
        if boundary is not None and boundary >= count:
            boundary = None  # 最後の語まで＝この行だけ
        if self._save_always(offer, boundary):
            return ApprovalChoice.APPROVE_ALWAYS
        print("「常に承認」は覚えていません。承認の問いに戻ります（今回だけなら yes）", file=self._stderr)
        confirmed = confirm_yes(self._terminal(), "今回だけ実行してよければ yes と入力してください（それ以外は断ります）：")
        return ApprovalChoice.APPROVE if confirmed is not None else ApprovalChoice.DECLINE

    def ask_target_mismatch(self, question: TargetMismatchQuestion) -> TargetChoice | NoAnswer:
        from commandpilot.cli.confirm_tty import confirm_yes

        print("\n" + render_gate.render_target_mismatch(question), file=self._stderr)
        confirmed = confirm_yes(self._terminal(), "それでも続けるなら yes と入力してください（それ以外は止めます）：")
        return TargetChoice.CONTINUE if confirmed is not None else TargetChoice.STOP

    def ask_send_unknown(self, question: SendUnknownQuestion) -> SendUnknownChoice | NoAnswer:
        print("\n" + render_gate.render_send_unknown(question), file=self._stderr)
        answer = self._line("「送られた」「送られていない」のどちらかを打ってください（それ以外は「わからない」として扱います）：")
        typed = (answer or "").strip().casefold()
        if typed in _SENT_ANSWERS:
            return SendUnknownChoice.SENT
        if typed in _NOT_SENT_ANSWERS:
            return SendUnknownChoice.NOT_SENT
        return SendUnknownChoice.UNSURE

    def ask_long_stall(self, question: LongStallQuestion) -> StallChoice | NoAnswer:
        print("\n" + render_gate.render_long_stall(question), file=self._stderr)
        answer = self._line("待つなら w、中止するなら a、人が操作するなら h か Enter：")
        typed = (answer or "").strip().casefold()
        if typed in _WAIT_ANSWERS:
            return StallChoice.WAIT
        if typed in _ABORT_ANSWERS:
            return StallChoice.ABORT
        return StallChoice.HUMAN_OPERATES  # 空・入力の終わり・ほかの文字：人が操作する

    def hand_over(self, question: HandoverQuestion) -> HandoverAck | NoAnswer:
        print("\n" + render_gate.render_handover(question), file=self._stderr)
        return HandoverAck.SHOWN

    def _line(self, prompt: str) -> str | None:
        try:
            return self._terminal().line(prompt)
        except EOFError:
            return None

    def _read_line(self) -> str:
        try:
            return self._stdin.readline()
        except (OSError, ValueError):
            return ""
