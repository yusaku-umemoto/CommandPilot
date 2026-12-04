"""認証の質問を、画面の小さな窓で人に聞く仕組み（REQ-20。ADR-0007 決定1）。

SSH の接続の処理（`ssh_open.SshPrompts`）が呼ぶ3つの関数（パスワード・鍵のパスフレーズ・keyboard-interactive の質問）を作る。
聞くたびに番号を作り、質問の知らせ（`type: prompt`）を画面へ送って、人が答えるまで待つ。答えは画面が `answer` で返す。

- 知らせに入れるのは、種類・どの段か（機器名）・鍵ファイルの場所（パスフレーズのとき）・機器が出した題・説明・質問（質問ごとに見せてよいかの印）だけ。
  機器が出した文は信用しないデータで、画面は `textContent` だけで出す。長すぎる文は切る
- 答えは最大 `ANSWER_TIMEOUT_SECONDS`（120 秒。接続の部品の認証の待ち時間と同じ）まで待つ。「やめる」・時間切れ・タブを閉じたときは
  「答えない」（None）を返し、その方式は失敗として次の方式へ進む（REQ-17 の決まり）
- 接続の処理が終わったら（成功でも失敗でも）、残っている窓を取り消して「窓を閉じる」の知らせ（`type: prompt_close`）を送る
- 答えは受け取ったら入れ物から消す。知らせ・返り値・例外の文・ログには入れない（パスワード・パスフレーズ・答えは持ち続けない）

`keyboard_interactive` は paramiko の通信用のスレッドから、`password`・`passphrase` は接続を呼んだスレッドから呼ばれる。
どちらも `threading.Event` で待つ（画面の部品には触らない。知らせを送るだけ）。
"""

from __future__ import annotations

import secrets
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from commandpilot.terminal.link import Question
from commandpilot.terminal.ssh_errors import StageInfo
from commandpilot.terminal.ssh_open import SshPrompts

ANSWER_TIMEOUT_SECONDS: Final = 120.0  # 接続の部品の AUTH_TIMEOUT_SECONDS と同じ（テストで確かめる）
MAX_TEXT_CHARS: Final = 2000  # 機器が出した文の長さの上限（超えたら切る）

KIND_PASSWORD: Final = "password"
KIND_PASSPHRASE: Final = "passphrase"
KIND_INTERACTIVE: Final = "interactive"

Notify = Callable[[dict[str, Any]], None]


def _cut(text: object) -> str:
    value = str(text)
    return value if len(value) <= MAX_TEXT_CHARS else value[:MAX_TEXT_CHARS] + "…"


@dataclass
class _Waiting:
    prompt_id: str
    gen: int
    tab: str
    expected: int  # 答えの数
    event: threading.Event = field(default_factory=threading.Event)
    answers: list[str] | None = field(default=None, repr=False)  # 受け取ったらすぐ取り出して消す


class PromptBroker:
    """聞いて待つ仕組み。`prompts_for` で接続ごとの関数のまとめを作り、`answer` で人の答えを受ける。"""

    def __init__(self, notify: Notify, *, timeout: float = ANSWER_TIMEOUT_SECONDS) -> None:
        if timeout <= 0:
            raise ValueError("待ち時間は正の数（秒）")
        self._notify = notify
        self._timeout = timeout
        self._lock = threading.Lock()
        self._waiting: dict[str, _Waiting] = {}

    # ---------------------------------------------------------------- 接続の処理へ渡す関数

    def prompts_for(self, gen: int, tab: str = "") -> SshPrompts:
        """この接続（通し番号 `gen`・画面のタブの印 `tab`）の質問を、小さな窓で聞く関数のまとめ。"""

        def password(stage: StageInfo) -> str | None:
            answers = self._ask(gen, tab, KIND_PASSWORD, stage, expected=1)
            return answers[0] if answers else None

        def passphrase(stage: StageInfo, key_path: str) -> str | None:
            answers = self._ask(gen, tab, KIND_PASSPHRASE, stage, expected=1, key_file=key_path)
            return answers[0] if answers else None

        def interactive(stage: StageInfo, title: str, instructions: str,
                        questions: Sequence[Question]) -> list[str] | None:
            return self._ask(gen, tab, KIND_INTERACTIVE, stage, expected=len(questions), title=title,
                             instructions=instructions, questions=questions)

        return SshPrompts(password=password, passphrase=passphrase, keyboard_interactive=interactive)

    # ---------------------------------------------------------------- 画面から

    def answer(self, prompt_id: object, answers: object) -> bool:
        """人の答えを渡す。`answers` が None（やめる）なら「答えない」になる。聞いていない番号なら偽。"""
        if not isinstance(prompt_id, str):
            return False
        with self._lock:
            waiting = self._waiting.get(prompt_id)
        if waiting is None:
            return False
        if isinstance(answers, list) and len(answers) == waiting.expected and all(isinstance(a, str) for a in answers):
            waiting.answers = list(answers)
        waiting.event.set()  # 形が違う答えは「答えない」と同じ
        return True

    def cancel_gen(self, gen: int) -> None:
        """この接続の聞いている途中の質問を全部取り消す（窓を閉じる知らせも送る）。"""
        self._cancel(lambda waiting: waiting.gen == gen)

    def cancel_all(self) -> None:
        self._cancel(lambda waiting: True)

    def pending_count(self) -> int:
        with self._lock:
            return len(self._waiting)

    # ---------------------------------------------------------------- 内部

    def _cancel(self, matches: Callable[[_Waiting], bool]) -> None:
        with self._lock:
            found = [w for w in self._waiting.values() if matches(w)]
        for waiting in found:
            waiting.event.set()  # 答えなしで起こす。待っている側が消して、窓を閉じる知らせを送る
            self._close(waiting.prompt_id, waiting.gen, "cancelled")

    def _close(self, prompt_id: str, gen: int, reason: str) -> None:
        self._notify({"type": "prompt_close", "id": prompt_id, "gen": gen, "reason": reason})

    def _ask(self, gen: int, tab: str, kind: str, stage: StageInfo, *, expected: int, key_file: str | None = None,
             title: str = "", instructions: str = "", questions: Sequence[Question] = ()) -> list[str] | None:
        prompt_id = secrets.token_urlsafe(9)
        waiting = _Waiting(prompt_id, gen, tab, expected)
        with self._lock:
            self._waiting[prompt_id] = waiting
        self._notify({
            "type": "prompt", "id": prompt_id, "gen": gen, "tab": tab, "kind": kind,
            "device": _cut(stage.device), "stage": _cut(stage.label()), "stage_count": stage.count,
            "key_file": _cut(key_file) if key_file is not None else None,
            "title": _cut(title), "instructions": _cut(instructions),
            "questions": [{"text": _cut(q.text), "echo": bool(q.echo)} for q in questions],
        })
        answered = waiting.event.wait(self._timeout)
        with self._lock:
            self._waiting.pop(prompt_id, None)
        answers, waiting.answers = waiting.answers, None  # 取り出して、入れ物からは消す
        if not answered:
            self._close(prompt_id, gen, "timeout")
            return None
        return answers
