"""ゲートと端末をつなぐもの（ADR-0013・0010・0009。REQ-42）。開いた端末1本（セッション・見えない画面・端末ログ）を包む。

**terminal の送信の口・セッションを import してよいのは、ゲートの中でもこのファイルだけ**（試験が見る）。ゲートの本体（``gate.py``）は、この口を通して
画面の写しを読み・文字を送り・受け取った文字を受ける。

- **AI の番の合言葉は、この中だけに持つ**（``_token``）。道具・LLM・流れには渡さない。番を取る口（``take_turn``）・返す口（``give_back_turn``）・
  人に渡す口（``switch_to_manual``）を持つ。番を始める・終える口を呼んでよいのは terminal と safety/gate だけ（依存の向きの試験）
- **画面の状態の写し**（``screen_state``）：見えない画面のカーソルの行を「最後の行」にする。カーソルより右に文字があれば、打ちかけの文字として扱う
  （人が打ちかけた文字が行の途中に残っている）。全画面のアプリ（代替画面）の中かも、ここで見る
- **覚えたプロンプト**（``prompt``）：最初の1手のときに、画面のカーソルの行から REQ-35 の決まりで覚える。1手が終わるたびに、判定のあとのプロンプトに更新する
- **受け取った文字**（``open_feed``）：セッションの受け手の種類 ``ai`` に登録した関数が、伏せ字の前の文字を列にためる。ゲートが判定へ渡す
- **送った後の文字**（``open_feed_after_send``。REQ-87）：AI が機器へ送った（``send_line``・``send_chars``）後に届いた文字の末尾（最後の
  ``SINCE_SEND_CHARS`` 文字。伏せ字の前の文字）を持つ。乗り込みのコマンドを送ってから、乗り込みの部品が受け取りの列を開くまでの間に、機器がすぐ答えた分（ssh の
  ホストキーの警告など）を、列を開くのと同じ鍵の中で写して返す。AI が次に送るとき・閉じたときに空に戻る（前のコマンドの出力を混ぜない）。人の打鍵・
  ログインの文字・Ctrl+C では空に戻さない。どこにも書き出さない
- 持たない口：Break・DTR・RTS（AI は送らない。ADR-0013 決定1）。中止は人の中止ボタンと同じ（``abort`` は Ctrl+C を送る）

見えない画面・端末ログは省ける（省くと、画面の写しが無い・端末ログの位置が無い）。型は決めず、セッションなどが持つ口を呼ぶだけ。
"""

from __future__ import annotations

import queue
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

from commandpilot.safety.gate import reasons
from commandpilot.safety.gate.screen import ScreenState
from commandpilot.terminal.completion.prompt_track import learn_new_prompt
from commandpilot.terminal.completion.types import INITIAL_PROMPT_STATE, PromptState
from commandpilot.terminal.logs.writer import STATE_FAILED, STATE_PAUSED
from commandpilot.terminal.screen import ScreenSnapshot
from commandpilot.terminal.sendport import (
    KEYS,
    PASTE,
    REGISTERED,
    DROP_CLOSED,
    DROP_ENCODE,
    DROP_HELD,
    DROP_LOG_PAUSED,
    DROP_PASTE_LINE,
    DROP_PRIORITY,
    DROP_TOKEN,
    DROPPED,
    SENT,
    UNKNOWN,
    KIND_HOP,
    TerminalEvent,
)
from commandpilot.terminal.sendport import WHAT_PASSWORD as _WHAT_PASSWORD
from commandpilot.terminal.sendport import WHAT_USERNAME as _WHAT_USERNAME
from commandpilot.terminal.session import RECEIVER_AI

# 札の結果
TICKET_SENT: Final = SENT
TICKET_DROPPED: Final = DROPPED
TICKET_UNKNOWN: Final = UNKNOWN

# 乗り込みのログインで送るものの名前（REQ-65。秘密の文字ではなく名前だけを渡す。terminal の送信の口を import してよいのはこのファイルだけ）
WHAT_USERNAME: Final = _WHAT_USERNAME
WHAT_PASSWORD: Final = _WHAT_PASSWORD

# 端末ログの止めの種類
LOG_OK: Final = None
LOG_PAUSED: Final = "paused"
LOG_FAILED: Final = "failed"

# 送れなかった理由（送信の口の DROP_*）→ ゲートの理由
_DROP_REASONS: Final = {
    DROP_TOKEN: reasons.NO_TURN,
    DROP_CLOSED: reasons.LINK_CLOSED,
    DROP_LOG_PAUSED: reasons.LOG_PAUSED,
    DROP_HELD: reasons.LOG_UNWRITABLE,
    DROP_PRIORITY: reasons.ABORTED,  # 中止・Ctrl+C でふだんの列の残りを捨てた
    DROP_PASTE_LINE: reasons.UNSENT_TYPING,  # 貼り付けの送りかけの行が入力行に残っている（2026-12-09）
    "ai_turn_ended": reasons.NO_TURN,  # 人が手動に切り替えて AI の番が終わった
}


def drop_reason_code(drop_reason: str) -> str:
    """送信の口が断った理由を、ゲートの止まる理由の名前にする（知らない理由は「送れなかった」）。"""
    return _DROP_REASONS.get(drop_reason, reasons.SEND_FAILED)


ENCODE_DROP: Final = DROP_ENCODE

# 送った後の文字の末尾として持つ長さ（REQ-87）。乗り込みの部品が見分けに使う 600 文字より長くする（ssh の警告の全文はおよそ 1000 文字で、最後に失敗の一文が来る）
SINCE_SEND_CHARS: Final = 1000


class Feed:
    """受け取った文字（伏せ字の前）をためる列。セッションの読みのスレッドが入れ、ゲートの待つ処理が取り出す。"""

    def __init__(self) -> None:
        self._queue: queue.SimpleQueue[str] = queue.SimpleQueue()

    def put(self, text: str) -> None:
        self._queue.put(text)

    def get(self, timeout: float) -> str | None:
        """1つ取り出す。無ければ ``timeout`` 秒まで待つ（0 なら待たない）。無ければ None。"""
        try:
            if timeout <= 0:
                return self._queue.get_nowait()
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None


class GateLink:
    """端末1本を包む。作った時点で、セッションの受け手 ``ai`` に登録する（``close`` で外す）。"""

    def __init__(
        self,
        session: Any,
        *,
        screen: Any | None = None,
        log: Any | None = None,
        snapshot_seconds: float = 1.0,
        prompt: PromptState | None = None,
    ) -> None:
        self._session = session
        self._screen = screen
        self._log = log
        self._snapshot_seconds = snapshot_seconds
        self._token: str | None = None
        self._turn_problem = ""
        self._prompt = prompt if prompt is not None else INITIAL_PROMPT_STATE
        self._feed: Feed | None = None
        self._since_send = ""  # 直近の AI の送信の後に届いた文字の末尾（REQ-87。最後の SINCE_SEND_CHARS 文字）
        self._lock = threading.Lock()
        self._closed = False
        self._manual_switched = False  # 直近の AI の番が、人の手動への切り替えで終わった（REQ-63：作業の終わりに exit を混ぜないため）
        self._human_sends = 0  # 人（打鍵・貼り付け・登録コマンド）が実際に機器へ送った回数（REQ-63：AI 用のシェルの見直しに使う）
        # 2026-12-09（決定者）：乗り込みのパスワードは、直前に CommandPilot が送ったのが乗り込みのコマンドのときだけ送る。その見分けに使う
        self._last_ai_line: str | None = None  # 直近の AI の送信が send_line の1行なら、その文。send_chars・中止の後は None
        self._human_sends_at_ai_send = 0  # 直近の AI の送信の時点の、人が送った回数
        self._cancels_at_ai_send = 0  # 直近の AI の送信の時点の、中止を受けた回数
        session.add_receiver(RECEIVER_AI, self._on_text)
        add_sent = getattr(session, "add_sent_handler", None)
        if callable(add_sent):
            add_sent(self._on_sent)

    @classmethod
    def of(cls, opened: Any, **options: Any) -> GateLink:
        """``open_terminal`` が返した端末（``OpenedTerminal``）から作る。"""
        return cls(opened.session, screen=getattr(opened, "screen", None), log=getattr(opened, "log", None), **options)

    def close(self) -> None:
        """受け手を外す（セッションは閉じない）。"""
        if self._closed:
            return
        self._closed = True
        with self._lock:
            self._since_send = ""
        try:
            self._session.remove_receiver(RECEIVER_AI)
        except Exception:
            pass
        remove_sent = getattr(self._session, "remove_sent_handler", None)
        if callable(remove_sent):
            try:
                remove_sent(self._on_sent)
            except Exception:
                pass

    # ---- 状態 ----

    @property
    def kind(self) -> str:
        """つなぎ方（ssh・telnet・serial）。"""
        return str(self._session.kind)

    @property
    def is_closed(self) -> bool:
        """送信の口が閉じているか（閉じた後・切れた後）。"""
        return bool(self._session.is_closed)

    @property
    def abort_count(self) -> int:
        """中止を受けた回数（人の Ctrl+C を含む）。"""
        return int(self._session.abort_count)

    @property
    def prompt(self) -> PromptState:
        return self._prompt

    def set_prompt(self, state: PromptState) -> None:
        self._prompt = state

    def log_problem(self) -> str | None:
        """端末ログに書けない（``LOG_FAILED``）・人が一時停止している（``LOG_PAUSED``）・問題なし（None）。"""
        state = getattr(self._log, "state", None) if self._log is not None else None
        if state == STATE_PAUSED:
            return LOG_PAUSED
        if state == STATE_FAILED:
            return LOG_FAILED
        if self._session.is_held or self._session.is_ai_held:
            return LOG_FAILED
        return LOG_OK

    def log_position(self) -> tuple[str | None, int]:
        """端末ログの位置：（ファイル名。無ければ None, 受け取った文字の通し番号）。"""
        if self._log is None:
            return None, int(self._session.received_chars)
        raw = getattr(self._log, "raw_path", None)
        return (Path(raw).name if raw else None), int(self._log.received_chars)

    def log_info(self) -> Any | None:
        """端末ログの2つのファイル（生ログ・操作記録）の今の場所・大きさ・状態（``LogFilesInfo``。REQ-86：人の番の間に足された分を後で読む目印）。
        書き手が書き終えるのを待ってから測る。ログを取っていない（書き手が無い）・測れないときは None。"""
        files_info = getattr(self._log, "files_info", None) if self._log is not None else None
        if not callable(files_info):
            return None
        try:
            return files_info()
        except Exception:
            return None

    # ---- AI の番（合言葉はこの中だけ） ----

    @property
    def has_turn(self) -> bool:
        return self._token is not None and bool(self._session.is_ai_turn)

    @property
    def turn_problem(self) -> str:
        """番を取れなかった（取れなくなった）理由の説明。"""
        return self._turn_problem

    def take_turn(self) -> bool:
        """AI の番を取る。もう AI の番・閉じている、のときは取れず偽（理由は ``turn_problem``）。"""
        try:
            self._token = self._session.begin_ai_turn()
        except RuntimeError as exc:
            self._token = None
            self._turn_problem = str(exc) or "AI の操作権を取得できませんでした"
            return False
        self._turn_problem = ""
        self._manual_switched = False
        return True

    def give_back_turn(self) -> bool:
        """AI の番を返す。人が手動に切り替えていたときは何もせず偽。"""
        token, self._token = self._token, None
        if token is None:
            return False
        returned = bool(self._session.end_ai_turn(token))
        if not returned:
            self._manual_switched = True
        return returned

    def switch_to_manual(self) -> bool:
        """人に渡す（パスワードなど）。AI の番を外して手動に切り替える。"""
        self._token = None
        self._manual_switched = True
        return bool(self._session.switch_to_manual())

    @property
    def manual_switched(self) -> bool:
        """直近の AI の番が、人の手動への切り替え（か、人に渡すための切り替え）で終わったか。次に番を取ると偽に戻る。"""
        return self._manual_switched

    # ---- 画面の状態の写し ----

    def screen_state(self) -> ScreenState | None:
        """画面の状態の写し。見えない画面が無い・追いついていない・読めないときは None（古い・間違った画面で判断しない）。"""
        if self._screen is None:
            return None
        snapshot = self._screen.snapshot(self._snapshot_seconds)
        if not isinstance(snapshot, ScreenSnapshot):
            return None
        left = snapshot.cursor_left_text
        line = snapshot.lines[snapshot.cursor_row] if 0 <= snapshot.cursor_row < len(snapshot.lines) else ""
        right = line[len(left):] if line.startswith(left.rstrip()) and len(line) > len(left) else ""
        typing = bool(self._session.has_unsent_typing) or bool(right.strip())
        fullscreen = bool(snapshot.in_alternate_screen)
        if self._prompt.base is None and not typing and not fullscreen:
            learned = learn_new_prompt(left.strip())
            if learned is not None:
                self._prompt = learned
        return ScreenState(
            last_line=left.rstrip(), prompt=self._prompt, has_unsent_typing=typing, in_fullscreen=fullscreen
        )

    # ---- 受け取った文字 ----

    def open_feed(self) -> Feed:
        """受け取った文字をためる列を開く（送る前に開く。開く前に届いた文字は入らない）。"""
        feed = Feed()
        with self._lock:
            self._feed = feed
        return feed

    def open_feed_after_send(self) -> tuple[Feed, str]:
        """受け取った文字をためる列を開き、同時に、直近の AI の送信の後に届いていた文字の末尾（最後の ``SINCE_SEND_CHARS`` 文字）を返す（REQ-87）。
        列を開くのと写すのを同じ鍵の中でするので、列と写しの間で文字が抜けることも、二重に入ることもない（写しは列を開く前に届いた分、列は開いた後の分）。"""
        feed = Feed()
        with self._lock:
            self._feed = feed
            earlier = self._since_send
        return feed, earlier

    def close_feed(self) -> None:
        with self._lock:
            self._feed = None

    @property
    def human_sends(self) -> int:
        """人が実際に機器へ送った回数（打鍵・貼り付け・登録コマンド。AI と自動ログインの送信は数えない）。"""
        return self._human_sends

    def _on_sent(self, source: str, text: str, *rest: Any) -> None:
        if source in (KEYS, PASTE, REGISTERED) and text:
            self._human_sends += 1

    def last_sent_line_is(self, text: str) -> bool:
        """直近に機器へ送った入力が、AI（CommandPilot）が ``send_line`` で送った ``text`` の1行か（2026-12-09：乗り込みのパスワードを送ってよい窓）。

        その後に、人の打鍵・貼り付け・登録コマンド・中止（人の Ctrl+C を含む）・AI のほかの送信（``send_line``・``send_chars``・``interrupt``）が
        あれば偽。ログインの口（``send_login_secret``）で送ったユーザー名・パスワードは、乗り込みのログインの続きなので数えない。"""
        return (
            self._last_ai_line is not None and self._last_ai_line == text and self._human_sends == self._human_sends_at_ai_send
            and self._cancels_now() == self._cancels_at_ai_send
        )

    def _cancels_now(self) -> int:
        try:
            return int(getattr(self._session, "abort_count", 0) or 0)
        except Exception:  # noqa: BLE001 - 数えられないときは「中止があった」側（窓を閉じる）
            return -1

    def _mark_ai_send(self, line: str | None) -> None:
        """AI が機器へ送る直前に、何を送ったか（1行ならその文）と、その時点の人の送信・中止の回数を覚える。"""
        self._last_ai_line = line
        self._human_sends_at_ai_send = self._human_sends
        self._cancels_at_ai_send = self._cancels_now()

    def _forget_since_send(self) -> None:
        """AI が機器へ送る直前に、送った後の文字を空に戻す（空にしてから渡すので、機器がすぐ答えても返事は消えない）。"""
        with self._lock:
            self._since_send = ""

    def _on_text(self, text: str) -> None:
        with self._lock:
            self._since_send = (self._since_send + text)[-SINCE_SEND_CHARS:]
            feed = self._feed
        if feed is not None:
            feed.put(text)

    # ---- 送る（AI の送信の口。口はこの1つだけ） ----

    def send_line(self, text: str) -> Any:
        """1行を送る（Enter を付ける）。結果は札で返す。"""
        self._forget_since_send()
        self._mark_ai_send(text)
        return self._session.send_ai(self._token or "", text + "\n")

    def send_chars(self, text: str) -> Any:
        """Enter を付けずに文字を送る（ページャへの Space・q）。結果は札で返す。"""
        self._forget_since_send()
        self._mark_ai_send(None)
        return self._session.send_ai(self._token or "", text)

    def interrupt(self) -> None:
        """中止する。人の中止ボタンと同じ（ふだんの列の残りを捨て、Ctrl+C を先に送る）。"""
        self._last_ai_line = None
        self._session.send_ctrl_c()

    # ---- 乗り込み（REQ-65。口はこの2つだけ。文字列の引数は持たない：送るものの名前と、秘密を読む関数だけ） ----

    def send_login_secret(self, what: str, read: Callable[[], str | None]) -> Any | None:
        """乗り込み先へのユーザー名・パスワードを、ログインの口から送る（AI の番の合言葉が合うときだけ受けられる）。
        ``what`` は送るものの名前（username か password）、``read`` は秘密を読む関数（送るときにだけ呼び、覚えない）。
        読めない・空のときは何も送らず None。結果は札で返す。端末ログには ``what`` の名前だけが残る。"""
        try:
            secret = read()
        except Exception:  # noqa: BLE001 - 保管庫が使えない。例外の文は出さない（秘密が入りうる経路を作らない）
            return None
        if not secret:
            return None
        try:
            return self._session.send_login_ai(self._token or "", secret, what)
        finally:
            del secret

    def withdraw_login_secret(self, ticket: Any) -> bool:
        """send_login_secret で頼んだ項目を、まだ書き始めていなければ取り下げる（結果は「捨てた」に決まる）。取り下げたら真。"""
        withdraw = getattr(self._session, "withdraw_login", None)
        if not callable(withdraw):
            return False
        try:
            return bool(withdraw(ticket))
        except Exception:  # noqa: BLE001 - 取り下げの失敗で、乗り込みの後始末を止めない
            return False

    def notice_hop(self, reason: str, message: str) -> None:
        """端末ログに、乗り込みの出来事の知らせを残す（種類は hop だけ。文はコードが作る。秘密・機器の出力は入れない）。"""
        emit = getattr(self._session, "emit_event", None)
        if callable(emit):
            try:
                emit(TerminalEvent(KIND_HOP, reason, message))
            except Exception:  # noqa: BLE001 - 知らせの失敗で、乗り込みを止めない
                pass
