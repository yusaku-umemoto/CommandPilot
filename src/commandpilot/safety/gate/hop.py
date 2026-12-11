"""AI が別の機器へ乗り込むときの、ログイン・乗り込んだ後の確かめ・戻り（ADR-0035 決定3〜5。REQ-65 の3〜5）。

REQ-63 の AI 用のシェル（``ai_shell.py``）と同じ作りの、**送信ゲートの外の固定の口**。送ってよい文は次の2種類だけで、**文字列の引数は持たない**
（AI・設定・CLI の引数・依頼のファイルのどれからも文を渡せない。公開の口に文字列の引数が無いことは試験が見る）。

- ログイン：``link.send_login_secret``（送るものの名前 ``username``・``password`` と、秘密を読む関数だけを渡す。パスワードは LLM にも作業記録にも書かない）
- 戻り：決まった文 ``exit``（Linux は ``'exit'``。Cisco は ``exit``）。戻る前に、手動に切り替えていない・入力行が空・AI の番が取れる、を確かめる

乗り込みのコマンドそのもの（``ssh ...``）は、送信ゲート（``gate.py``）が承認を取って送る。ここは、それが送られた後を受け持つ。

ログインの流れ（``enter``）
1. 送る前に覚えた乗り込み元のプロンプトと、画面のカーソルの行・届く文字を見る。乗り込みのコマンドを送ってから受け取りを始めるまでに届いた文字の末尾は、
   つなぐもの（``GateLink.open_feed_after_send``）が持っていて、ホストキーの警告の見分けにだけ使う（REQ-87）。
2. 聞く形（自動ログインの部品 ``terminal/autologin.py`` の形に、行き先の機器・フォルダのログインの形を足す）に当たったら：
   - yes/no の確認の質問・ホスト鍵が変わった知らせ → AI にも CommandPilot にも答えさせず、人に回す
   - ユーザー名を聞く形 → 認証情報のユーザー名を送る（Telnet）
   - パスワードを聞く形 → 認証情報があり、コマンドのユーザーが登録のユーザーと同じなら送る。そうでなければ人に回す
   - 同じ形がもう一度出た（送った後に）→ ログイン失敗
   - 送ってよい窓（2026-12-09 決定者：直前に CommandPilot が送ったのが乗り込みのコマンドのときだけ送る）：
     (a) 送信ゲートがこの乗り込みのコマンド（``plan.text``）を送った直後から (b) 乗り込みの成功・失敗が決まる（この ``enter`` を抜ける）まで
     (c) その間に、人の打鍵・貼り付け・登録コマンド・中止・AI のほかの送信が無く、人が手動に切り替えていない（``GateLink.last_sent_line_is``）
     (d) ユーザー名・パスワードは1回ずつまで（2回目の問いはログイン失敗）。
     問いの形は、行の終わりで、出力が止まったときだけ見る（見張り役の「止まった」の後の最後の行）。``[sudo]`` の形、乗り込みのコマンドと違う
     ユーザーの ``ユーザー@ホスト's password:``・``(ユーザー@ホスト) Password:``、Telnet の乗り込みに出たその形は、乗り込みのログインの問いではない。
     送る直前に、画面のカーソルの行がまだ同じ問いの形で、打ちかけが無いことを確かめる。
     どれかが外れたら送らず、人に回す（帯に、何をすればよいかの文）。人が端末で打てない呼び出し（CLI）は ``unexpected_prompt`` で失敗にする
3. 乗り込み元のプロンプトに戻った → 失敗（Permission denied・Host key verification failed など。もう元に戻っている）。
   届いた文字の区切れ目の最後の行だけでは決めず、文字が止まった後も最後の行が乗り込み元のプロンプトのときに決める（行き先のバナーの行との取り違えを避ける）
4. 行き先のシェルのプロンプトが出た → ログインできた。ホスト名を行き先の機器の登録名と比べる（合わなければ戻って止める。未登録なら警告だけ）
5. 待つ時間：自動の間は送ってから 15 秒（``LOGIN_WAIT_SECONDS``）、人に回した後は 5 分（``HUMAN_WAIT_SECONDS``）。
   人に回す間は AI の番を返し、人の打鍵が機器へ届くようにする。待ちが終わったら番を取り直す。CLI（人が端末で打てない呼び出し）では人に回さず失敗にする。
6. 失敗・時間切れ・中止のとき：もう乗り込み元のプロンプトなら何も送らない。ログインの途中なら、入力行が空で人の打ちかけが無いときだけ Ctrl+C を1回送り、
   乗り込み元のプロンプトを数秒待つ。打ちかけがある・戻らないときは何も送らず、人に任せる（帯に出す文を返す）。

戻り（``leave``）：決まった文を送り、乗り込み元のプロンプト（覚えたもの）に戻ったかを確かめる。戻れなければ帯の文を返す。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Final

from commandpilot.safety.gate import record, target
from commandpilot.safety.gate.hop_form import HopPlan, parse_hop
from commandpilot.safety.gate.link import TICKET_SENT, WHAT_PASSWORD, WHAT_USERNAME, GateLink
from commandpilot.safety.gate.target import TargetCheck
from commandpilot.safety.gate.waiting import WaitSettings
from commandpilot.terminal.autologin import (
    BUILTIN_PASSWORD_PATTERNS,
    BUILTIN_USERNAME_PATTERNS,
    LOGIN_WAIT_SECONDS,
    SEND_PASSWORD,
    SEND_USERNAME,
    classify_line,
    compile_cues,
)
from commandpilot.terminal.completion import defaults, prompt_track
from commandpilot.terminal.completion.classify import CONFIRM, PASSWORD
from commandpilot.terminal.completion.marker import SKIP_SHELL_CHANGE, MarkedCommand
from commandpilot.terminal.completion.types import PromptState
from commandpilot.terminal.completion.watch import (
    FINISHED,
    SHELL_CHANGED,
    UNKNOWN,
    WAITING,
    CommandWatch,
)

HUMAN_WAIT_SECONDS: Final = 300.0  # 人が端末で入力するのを待つ上限（Claude の判断。事前の質問の答え：5分）
AUTO_WAIT_SECONDS: Final = LOGIN_WAIT_SECONDS  # 自動ログインで行き先のプロンプトを待つ時間（15秒）
RETURN_WAIT_SECONDS: Final = 3.0  # Ctrl+C を送った後、乗り込み元のプロンプトを待つ秒数
SEND_WAIT_SECONDS: Final = 5.0  # ログインの文字が書けるのを待つ秒数
CANCEL_POLL_SECONDS: Final = 1.0  # 人に回している間、中止の印を見る間隔
RECENT_CHARS: Final = 600  # ホストキーの警告の見分けに使う、最近届いた文字の長さ（REQ-87：これより長い ``SINCE_SEND_CHARS`` から、最後のこれだけを初めの値にする）

EXIT_TEXT_LINUX: Final = "'exit'"
EXIT_TEXT_CISCO: Final = "exit"

# 失敗の理由の名前（作業記録の hop_failed と AI の欄に出す）
FAIL_LOGIN: Final = "login_failed"  # 同じ形がもう一度出た（パスワード違いのおそれ）・乗り込み元のプロンプトに戻った
FAIL_TIMEOUT: Final = "timeout"  # 決まった時間で行き先のプロンプトが出なかった
FAIL_CLOSED: Final = "closed"
FAIL_NO_TURN: Final = "no_turn"
FAIL_ABORTED: Final = "aborted"
FAIL_CANNOT_TYPE: Final = "cannot_type"  # 人が端末で入力できない呼び出し（CLI）
FAIL_TARGET: Final = "target_mismatch"
FAIL_SEND: Final = "send_failed"
FAIL_UNEXPECTED_PROMPT: Final = "unexpected_prompt"  # 乗り込みのログインの問いと確認できない問い（送ってよい窓の外・ほかの出どころの形。2026-12-09）

WAIT_PASSWORD: Final = "password"
WAIT_CONFIRM: Final = "confirm"
WAIT_USERNAME: Final = "username"

TEXT_WAIT_PASSWORD: Final = "パスワードの入力を待っています"
TEXT_WAIT_CONFIRM: Final = "乗り込み先の確認の質問に、端末で答えてください"
TEXT_WAIT_USERNAME: Final = "ユーザー名の入力を待っています"
TEXT_WAIT_UNEXPECTED: Final = (
    "乗り込みのログインの問いと確認できなかったため、ユーザー名・パスワードを自動では送信しません。"
    "乗り込み先のログインであれば端末で入力し、違う場合は Ctrl+C で中止してください"
)

_WAIT_TEXTS: Final = {WAIT_PASSWORD: TEXT_WAIT_PASSWORD, WAIT_CONFIRM: TEXT_WAIT_CONFIRM, WAIT_USERNAME: TEXT_WAIT_USERNAME}
_FAIL_TEXTS: Final = {
    FAIL_LOGIN: "ログインできませんでした",
    FAIL_TIMEOUT: "決まった時間のうちに、行き先のプロンプトが出ませんでした",
    FAIL_CLOSED: "接続が切れました",
    FAIL_NO_TURN: "AI の操作権を取れませんでした",
    FAIL_ABORTED: "中止されました",
    FAIL_CANNOT_TYPE: "端末で入力できないため、人に回せませんでした",
    FAIL_TARGET: "行き先のプロンプトのホスト名が、機器一覧の登録と合いませんでした",
    FAIL_SEND: "ログインの文字を送れませんでした",
    FAIL_UNEXPECTED_PROMPT: (
        "乗り込みのログインの問いと確認できなかったため、ユーザー名・パスワードを自動では送信しませんでした。"
        "画面で問いの出どころを確認し、必要なら端末から手動で乗り込んでください"
    ),
}

# ホスト鍵が変わった知らせ（ssh はこの後すぐ元に戻る。人に回す形：AI にも CommandPilot にも答えさせない）
_HOST_KEY_WORDS: Final = ("REMOTE HOST IDENTIFICATION HAS CHANGED", "Host key verification failed")

# 乗り込みのログインの問いではない形（2026-12-09）。大文字・小文字は区別しない。行の終わりで当てる
_SUDO_PROMPT: Final = re.compile(r"\[sudo\]", re.IGNORECASE)
_SSH_USER_PROMPTS: Final = (
    re.compile(r"([^\s@()]+)@[^\s']+'s\s+password\s*[:：]\s*$", re.IGNORECASE),  # OpenSSH の パスワード認証
    re.compile(r"\(([^\s@()]+)@[^\s()]+\)\s*password\s*[:：]\s*$", re.IGNORECASE),  # OpenSSH の キーボード対話の認証
)


def release_turn(link: GateLink) -> None:
    """AI の番を持っていれば返す（経路 A で開いたタブの「返す口」が使う。REQ-67）。番の口を呼んでよいのは送信ゲートの中だけなので、画面はここを通す。
    持っていなければ何もしない。何も送らない。"""
    if link.has_turn:
        link.give_back_turn()


def exit_text(platform: str) -> str:
    """戻るための決まった文。Linux は ``'exit'``（別名で書き換えられないよう引用符で囲む）、Cisco は ``exit``。"""
    return EXIT_TEXT_CISCO if platform == "cisco-ios" else EXIT_TEXT_LINUX


def stuck_banner(dest: str) -> str:
    return f"{dest} に乗り込んだままです。exit で戻ります"


def midway_banner(dest: str) -> str:
    return f"{dest} へのログインの途中です。画面を確認してください"


@dataclass(frozen=True)
class HopLogin:
    """行き先の機器のログインの材料。秘密そのものは持たず、読む関数だけを持つ（送るときにだけ読む）。

    ``username``：登録のユーザー名（機器一覧の欄 → 認証情報の順。無ければ None）。``read_password``：パスワードを読む関数（無ければ None）。
    ``username_patterns``・``password_patterns``：機器・フォルダごとに足した聞く形（最初から持つ形に足される）。
    """

    username: str | None = None
    read_password: Callable[[], str | None] | None = None
    username_patterns: tuple[str, ...] = ()
    password_patterns: tuple[str, ...] = ()


NO_LOGIN: Final = HopLogin()


@dataclass(frozen=True)
class HopStatus:
    """乗り込みの途中の様子（流れが AI の欄の帯へ知らせる）。``kind`` は waiting・entered・failed・left・stuck。"""

    kind: str
    source: str
    dest: str
    text: str = ""
    wait: str = ""  # kind が waiting のとき：password・confirm・username


@dataclass(frozen=True)
class HopEntered:
    source: str
    dest: str
    prompt: PromptState
    target: TargetCheck


@dataclass(frozen=True)
class HopFailed:
    """乗り込めなかった。``back`` は乗り込み元に戻れている（か、もともと戻っている）こと。戻っていないときは ``banner`` に人への知らせ。"""

    reason: str
    text: str
    back: bool
    banner: str | None = None
    notes: tuple[str, ...] = field(default=())


@dataclass(frozen=True)
class HopLeft:
    ok: bool
    banner: str | None = None
    reason: str = ""


class HopSession:
    """乗り込み1回（1段）ぶんのログイン・確かめ・戻り。1つの乗り込みに1つ作る。"""

    def __init__(
        self,
        link: GateLink,
        *,
        plan: HopPlan,
        source_os: str,
        dest_os: str,
        dest_hostname: str | None,
        login: HopLogin = NO_LOGIN,
        can_type: bool = False,
        record_sink: record.RecordSink | None = None,
        known_secrets: tuple[str, ...] = (),
        waiting: WaitSettings | None = None,
        stall_seconds: float = defaults.STALL_SECONDS,
        auto_wait_seconds: float = AUTO_WAIT_SECONDS,
        human_wait_seconds: float = HUMAN_WAIT_SECONDS,
        return_wait_seconds: float = RETURN_WAIT_SECONDS,
        should_cancel: Callable[[], bool] | None = None,
        on_status: Callable[[HopStatus], None] | None = None,
        extra_passwords: tuple[str, ...] = (),
        route: dict[str, object] | None = None,
    ) -> None:
        self._route: dict[str, object] = dict(route) if route else {}  # REQ-67：作業記録の乗り込みの出来事に足す、経路の種類・踏み台・経路 A の失敗の理由
        self._link = link
        self._plan = plan
        self._source_os = source_os
        self._dest_os = dest_os
        self._dest_hostname = dest_hostname
        self._login = login
        self._can_type = can_type
        self._events = record.Events(record_sink, known_secrets=known_secrets)
        self._wait = waiting if waiting is not None else WaitSettings()
        self._stall = stall_seconds
        self._auto_wait = auto_wait_seconds
        self._human_wait = human_wait_seconds
        self._return_wait = return_wait_seconds
        self._should_cancel = should_cancel
        self._on_status = on_status
        self._extra_passwords = extra_passwords
        self._username_cues = compile_cues(BUILTIN_USERNAME_PATTERNS, login.username_patterns)
        self._password_cues = compile_cues(BUILTIN_PASSWORD_PATTERNS, login.password_patterns)
        self._source_prompt: PromptState | None = None
        self._dest_prompt: PromptState | None = None
        self._entered = False
        self._left = False
        parsed = parse_hop(plan.text, source_os)
        self._command_user = parsed.user if parsed is not None else None

    # ---- 読む口 ----

    @property
    def source(self) -> str:
        return self._plan.source

    @property
    def dest(self) -> str:
        return self._plan.dest

    @property
    def entered(self) -> bool:
        """乗り込んだまま（戻っていない）か。"""
        return self._entered and not self._left

    @property
    def source_prompt(self) -> PromptState | None:
        return self._source_prompt

    # ---- 乗り込む ----

    def enter(self) -> HopEntered | HopFailed:
        """乗り込みのコマンドが送られた後のログインと確かめ。AI の番は、この中で取って返す。乗り込み元のプロンプトは、送る前に覚えたもの。"""
        link = self._link
        self._source_prompt = link.prompt
        if self._source_prompt.base is None:
            return self._failed(FAIL_LOGIN, back=False, banner=midway_banner(self.dest), detail="乗り込み元のプロンプトを覚えていません")
        with self._turn() as ok:
            if not ok:
                return self._failed(FAIL_CLOSED if link.is_closed else FAIL_NO_TURN, back=False, banner=midway_banner(self.dest))
            return self._login_loop()

    def _login_loop(self) -> HopEntered | HopFailed:
        link, wait = self._link, self._wait
        assert self._source_prompt is not None
        prepared = MarkedCommand(text=self._plan.text, marker_id=None, skip_reason=SKIP_SHELL_CHANGE, shell_change=True)
        feed, since_send = link.open_feed_after_send()
        try:
            started = wait.clock()
            watch = self._new_watch(prepared, started)
            self._prime(watch, started)
            deadline = started + self._auto_wait
            sent = {SEND_USERNAME: False, SEND_PASSWORD: False}
            human = False
            recent = since_send[-RECENT_CHARS:]  # REQ-87：乗り込みのコマンドを送ってから列を開くまでに届いた文字。ホストキーの警告の見分けだけに使う（見張り役には渡さない）
            while True:
                now = wait.clock()
                if link.is_closed:
                    return self._failed(FAIL_CLOSED, back=False)
                if self._cancelled():
                    return self._back_out_failed(FAIL_ABORTED)
                if now >= deadline:
                    return self._back_out_failed(FAIL_TIMEOUT)
                chunk = feed.get(min(wait.poll_seconds, CANCEL_POLL_SECONDS))
                now = wait.clock()
                if chunk is not None:
                    recent = (recent + chunk)[-RECENT_CHARS:]
                    verdict = watch.receive(chunk, now).verdict
                else:
                    verdict = watch.check(now)
                if verdict is None:
                    continue
                if verdict.kind == FINISHED and chunk is not None:
                    # 届いた文字の最後の行が乗り込み元のプロンプトの形でも、すぐには決めない（行き先のバナーの行が、たまたま区切れ目に来ただけかもしれない）。
                    # その行から見張り直し、文字が止まった後も同じ行のままなら（下の check の側で）戻ったと決める
                    line_now = watch.last_line()
                    watch = self._new_watch(prepared, now)
                    if line_now.strip():
                        watch.receive(line_now, now)  # 改行を含まないので、ここでは決まらない
                    continue
                if verdict.kind == FINISHED:  # 乗り込み元のプロンプトに戻った（Permission denied など）。文字が止まった後も同じ。もう元に戻っている
                    text = "SSH のホストキーが変わった警告が出て、乗り込み元に戻りました" if _host_key_trouble(recent) else ""
                    return self._failed(FAIL_LOGIN, back=True, detail=text)
                if verdict.kind == SHELL_CHANGED:
                    return self._arrived(verdict.state)
                line = watch.last_line()
                cue = None
                waiting_kind = verdict.waiting if verdict.kind == WAITING else None
                if verdict.kind in (WAITING, UNKNOWN):
                    cue = classify_line(line, self._username_cues, self._password_cues)
                if human:
                    # 人に回している間：聞く形が出ても何も送らない。人が打った結果（行き先のプロンプトか、元のプロンプト）だけを待つ
                    watch = self._new_watch(prepared, now)
                    continue
                if waiting_kind == CONFIRM or _is_host_key_question(line):  # yes/no の確認：AI にも CommandPilot にも答えさせない
                    handed = self._hand_over(WAIT_CONFIRM)
                    if isinstance(handed, HopFailed):
                        return handed
                    human, deadline = True, wait.clock() + self._human_wait
                    watch = self._new_watch(prepared, wait.clock())
                    continue
                if cue == SEND_USERNAME and waiting_kind != PASSWORD:
                    if sent[SEND_USERNAME]:
                        return self._back_out_failed(FAIL_LOGIN)
                    name = self._login.username
                    # 送ってよい窓の外・送る直前に画面の問いが消えた：送らずに人に回す（2026-12-09）
                    unexpected = not self._is_hop_login(line) or (bool(name) and not self._cue_on_screen(SEND_USERNAME))
                    if unexpected or not name:
                        step = self._hand_over(WAIT_USERNAME, unexpected=unexpected)
                        if isinstance(step, HopFailed):
                            return step
                        human, deadline = True, wait.clock() + self._human_wait
                    else:
                        failed = self._send_secret(WHAT_USERNAME, lambda: name)
                        if failed is not None:
                            return failed
                        sent[SEND_USERNAME] = True
                        deadline = wait.clock() + self._auto_wait
                    watch = self._new_watch(prepared, wait.clock())
                    continue
                if cue == SEND_PASSWORD or (waiting_kind == PASSWORD and cue is None):
                    if sent[SEND_PASSWORD]:
                        return self._back_out_failed(FAIL_LOGIN)
                    # 送ってよい窓の外・ほかの出どころの形・送る直前に画面の問いが消えた：送らずに人に回す（2026-12-09）
                    auto = cue == SEND_PASSWORD and self._can_send_password()
                    if not self._is_hop_login(line) or (auto and not self._cue_on_screen(SEND_PASSWORD)):
                        step = self._hand_over(WAIT_PASSWORD, unexpected=True)
                        if isinstance(step, HopFailed):
                            return step
                        human, deadline = True, wait.clock() + self._human_wait
                    elif auto:
                        reader = self._login.read_password
                        assert reader is not None
                        failed = self._send_secret(WHAT_PASSWORD, reader)
                        if failed is not None:
                            if failed.reason != FAIL_SEND or not self._can_type:
                                return failed
                            # 秘密を読めなかった（保管庫が使えないなど）：人に回す
                            step = self._hand_over(WAIT_PASSWORD)
                            if isinstance(step, HopFailed):
                                return step
                            human, deadline = True, wait.clock() + self._human_wait
                        else:
                            sent[SEND_PASSWORD] = True
                            deadline = wait.clock() + self._auto_wait
                    else:
                        step = self._hand_over(WAIT_PASSWORD)
                        if isinstance(step, HopFailed):
                            return step
                        human, deadline = True, wait.clock() + self._human_wait
                    watch = self._new_watch(prepared, wait.clock())
                    continue
                # どの形にも当たらない（バナー・読み込み中など）：決まった時間まで待つ（次の周へ）
        finally:
            link.close_feed()

    def _is_hop_login(self, line: str) -> bool:
        """今の問いが、この乗り込みのログインの問いと言えるか（2026-12-09 決定者）。

        送ってよい窓：直前に機器へ送った入力が、送信ゲートが送ったこの乗り込みのコマンドで、その後に人・AI のほかの入力が無く、人が手動に切り替えていない。
        （成功・失敗が決まった後は、この部品はもう送らない。1回ずつの決まりは呼ぶ側が見る。）
        形：``[sudo]`` の形、乗り込みのコマンドと違うユーザーの ``ユーザー@ホスト's password:``・``(ユーザー@ホスト) Password:``、
        Telnet の乗り込みに出たその形は、ほかの出どころ。"""
        link = self._link
        check = getattr(link, "last_sent_line_is", None)
        if not callable(check) or not check(self._plan.text) or link.manual_switched:
            return False
        if _SUDO_PROMPT.search(line):
            return False
        for pattern in _SSH_USER_PROMPTS:
            found = pattern.search(line)
            if found is not None:
                return self._plan.kind == "ssh" and self._command_user is not None and found.group(1) == self._command_user
        return True

    def _cue_on_screen(self, what: str) -> bool:
        """送る直前に、画面のカーソルの行がまだ ``what`` を聞く形で終わっていて、打ちかけ・全画面の表示が無いか（受け取りと画面が食い違うときは送らない）。"""
        screen = self._link.screen_state()
        if screen is None or screen.has_unsent_typing or screen.in_fullscreen:
            return False
        return classify_line(screen.last_line, self._username_cues, self._password_cues) == what and self._is_hop_login(screen.last_line)

    def _can_send_password(self) -> bool:
        """パスワードを自動で送ってよいか：認証情報があり、コマンドのユーザーが登録のユーザーと同じ（ssh）。Telnet はユーザー名を聞かれた後なので、登録があれば送る。"""
        login = self._login
        if login.read_password is None:
            return False
        if self._plan.kind == "ssh":
            return bool(login.username) and self._command_user == login.username
        return True

    def _send_secret(self, what: str, read: Callable[[], str | None]) -> HopFailed | None:
        """ログインの口から1つ送る。送れたら None。送れなかったら失敗（読めない・書けない）。作業記録には名前と送った人だけを書く。"""
        link, wait = self._link, self._wait
        ticket = link.send_login_secret(what, read)
        if ticket is None:
            return self._failed(FAIL_SEND, back=False, banner=midway_banner(self.dest), detail="認証情報を読めませんでした")
        deadline = wait.clock() + SEND_WAIT_SECONDS
        result = None
        while result is None and wait.clock() < deadline:
            result = ticket.wait(wait.poll_seconds)
        if result is None:
            link.withdraw_login_secret(ticket)  # 待ちを諦めたあとに、並んだままの文字があとから機器へ書かれないようにする
            return self._failed(FAIL_SEND, back=False, banner=midway_banner(self.dest), detail="ログインの文字が書けるのを待ちきれませんでした")
        self._events.put(record.HOP_LOGIN, source=self.source, dest=self.dest, what=what, by="auto", result=str(result))
        if str(result) != TICKET_SENT:
            return self._failed(FAIL_SEND, back=False, banner=midway_banner(self.dest), detail="ログインの文字を送れませんでした")
        return None

    def _hand_over(self, kind: str, *, unexpected: bool = False) -> HopFailed | None:
        """人に回す：AI の番を返し、帯に待ちの文を出す。人が端末で打てない呼び出し（CLI）では回さず失敗にする。
        ``unexpected``：乗り込みのログインの問いと確認できなかった（2026-12-09）。帯には何をすればよいかの文、CLI は ``unexpected_prompt`` で失敗。"""
        if not self._can_type:
            return self._back_out_failed(FAIL_UNEXPECTED_PROMPT if unexpected else FAIL_CANNOT_TYPE)
        extra = {"unexpected_prompt": True} if unexpected else {}
        self._events.put(record.HOP_LOGIN, source=self.source, dest=self.dest, what=kind, by="human", handed_over=True, **extra)
        self._link.give_back_turn()
        self._status(HopStatus("waiting", self.source, self.dest, TEXT_WAIT_UNEXPECTED if unexpected else _WAIT_TEXTS[kind], wait=kind))
        return None

    def _arrived(self, state: PromptState) -> HopEntered | HopFailed:
        """行き先のシェルのプロンプトが出た。ホスト名を行き先の機器の登録名と比べる。"""
        link = self._link
        found = target.check_target(state, self._dest_hostname, self._dest_os)
        link.set_prompt(state)
        self._dest_prompt = state
        self._entered = True
        if found.status == target.MISMATCH:
            self._events.put(
                record.HOP_ENTERED, source=self.source, dest=self.dest, prompt=state.base, target=found.status, prompt_host=found.prompt_host,
                registered_host=found.registered_host, accepted=False, **self._route,
            )
            left = self.leave()
            return HopFailed(
                FAIL_TARGET, _FAIL_TEXTS[FAIL_TARGET], back=left.ok, banner=None if left.ok else (left.banner or stuck_banner(self.dest)),
                notes=(f"プロンプトのホスト名: {found.prompt_host or '（読めません）'} / 機器一覧: {found.registered_host or '（未登録）'}",),
            )
        self._events.put(
            record.HOP_ENTERED, source=self.source, dest=self.dest, prompt=state.base, target=found.status, prompt_host=found.prompt_host,
            registered_host=found.registered_host, accepted=True, **self._route,
        )
        link.notice_hop("hop_enter", f"乗り込み：{self.dest}（元：{self.source}）")
        self._status(HopStatus("entered", self.source, self.dest, f"乗り込み中：{self.dest}（元：{self.source}）"))
        return HopEntered(self.source, self.dest, state, found)

    # ---- 失敗のとき ----

    def _failed(self, reason: str, *, back: bool, banner: str | None = None, detail: str = "") -> HopFailed:
        text = _FAIL_TEXTS.get(reason, reason)
        self._events.put(record.HOP_FAILED, source=self.source, dest=self.dest, reason=reason, back=back, detail=detail or None, **self._route)
        self._link.notice_hop("hop_failed", f"乗り込みの失敗：{self.dest}（{text}）")
        self._status(HopStatus("failed", self.source, self.dest, f"{self.dest} へ乗り込めませんでした：{text}"))
        return HopFailed(reason, text + (f"（{detail}）" if detail else ""), back=back, banner=banner)

    def _back_out_failed(self, reason: str) -> HopFailed:
        link, wait = self._link, self._wait
        assert self._source_prompt is not None
        if link.is_closed:
            return self._failed(FAIL_CLOSED, back=False)
        if self._at_source():
            return self._failed(reason, back=True)
        screen = link.screen_state()  # Ctrl+C は AI の番が無くても送れる口。人が手動に切り替えていたら、人の操作を邪魔しない
        if link.manual_switched or screen is None or screen.has_unsent_typing or screen.in_fullscreen:
            return self._failed(reason, back=False, banner=midway_banner(self.dest))
        link.interrupt()  # Ctrl+C を1回だけ送る
        deadline = wait.clock() + self._return_wait
        while wait.clock() < deadline:
            if self._at_source():
                return self._failed(reason, back=True)
            wait.sleep(wait.poll_seconds)
        if self._at_source():
            return self._failed(reason, back=True)
        return self._failed(reason, back=False, banner=midway_banner(self.dest))

    def _at_source(self) -> bool:
        assert self._source_prompt is not None
        screen = self._link.screen_state()
        if screen is None:
            return False
        judged = prompt_track.judge_last_line(screen.last_line, self._source_prompt)
        return judged.kind in (prompt_track.PROMPT, prompt_track.RENAMED) and not screen.has_unsent_typing

    # ---- 戻る ----

    def leave(self) -> HopLeft:
        """決まった文で戻り、乗り込み元のプロンプトに戻ったかを確かめる。乗り込んでいなければ何もしない。AI の番は、この中で取って返す。"""
        if not self.entered:
            return HopLeft(True)
        link, wait = self._link, self._wait
        assert self._source_prompt is not None
        if link.is_closed:
            return self._left_result(False, FAIL_CLOSED, "接続が切れました")
        if self._at_source():  # 人が先に exit を打っていた：もう戻っている。何も送らない
            return self._left_result(True, "", "", sent=False)
        if link.manual_switched:
            return self._left_result(False, FAIL_NO_TURN, "人が手動に切り替えたので、exit を送っていません")
        with self._turn() as ok:
            if not ok:
                return self._left_result(False, FAIL_NO_TURN, "AI の操作権を取得できなかったため、exit を送信していません")
            screen = link.screen_state()
            if screen is None or screen.has_unsent_typing or screen.in_fullscreen:
                return self._left_result(False, "typing", "入力行が空ではないので、exit を送っていません")
            text = exit_text(self._dest_os)
            prepared = MarkedCommand(text=text, marker_id=None, skip_reason=SKIP_SHELL_CHANGE, shell_change=True)
            dest_prompt = link.prompt
            feed = link.open_feed()
            try:
                watch = CommandWatch(
                    prepared, state=dest_prompt, started_at=wait.clock(), link=link.kind, stall_seconds=self._stall,
                    long_stall_seconds=wait.long_stall_seconds, actor="ai", auto_answer=False,
                )
                ticket = link.send_line(text)
                deadline = wait.clock() + SEND_WAIT_SECONDS
                result = None
                while result is None and wait.clock() < deadline:
                    result = ticket.wait(wait.poll_seconds)
                self._events.put(record.HOP_EXIT, source=self.source, dest=self.dest, text=text, sent=str(result) == TICKET_SENT)
                if result is None or str(result) != TICKET_SENT:
                    return self._left_result(False, FAIL_SEND, "exit を送れませんでした", sent=False)
                until = wait.clock() + max(self._return_wait, self._stall * 3)
                while wait.clock() < until:
                    if link.is_closed:
                        return self._left_result(False, FAIL_CLOSED, "接続が切れました")
                    chunk = feed.get(wait.poll_seconds)
                    now = wait.clock()
                    verdict = watch.receive(chunk, now).verdict if chunk is not None else watch.check(now)
                    if verdict is None:
                        continue
                    if verdict.kind == SHELL_CHANGED:
                        base = self._source_prompt.base
                        if verdict.state.base == base or self._at_source():
                            link.set_prompt(verdict.state if verdict.state.base == base else self._source_prompt)
                            return self._left_result(True, "", "")
                        link.set_prompt(verdict.state)
                        return self._left_result(False, "not_returned", "exit を送りましたが、乗り込み元のプロンプトに戻りませんでした")
                    if verdict.kind == FINISHED:
                        return self._left_result(False, "not_returned", "exit を送りましたが、行き先のプロンプトのままです")
                    watch = CommandWatch(
                        prepared, state=dest_prompt, started_at=wait.clock(), link=link.kind, stall_seconds=self._stall,
                        long_stall_seconds=wait.long_stall_seconds, actor="ai", auto_answer=False,
                    )
                if self._at_source():
                    return self._left_result(True, "", "")
                return self._left_result(False, FAIL_TIMEOUT, "exit を送りましたが、乗り込み元のプロンプトに戻りませんでした")
            finally:
                link.close_feed()

    def _left_result(self, ok: bool, reason: str, detail: str, *, sent: bool = True) -> HopLeft:
        self._events.put(record.HOP_LEFT, source=self.source, dest=self.dest, ok=ok, reason=reason or None, detail=detail or None, sent=sent, **self._route)
        if ok:
            self._left = True
            if self._source_prompt is not None:
                self._link.set_prompt(self._source_prompt if self._link.prompt.base != self._source_prompt.base else self._link.prompt)
            self._link.notice_hop("hop_leave", f"戻り：{self.source}")
            self._status(HopStatus("left", self.source, self.dest, f"{self.source} に戻りました"))
            return HopLeft(True)
        banner = stuck_banner(self.dest)
        self._link.notice_hop("hop_failed", f"戻れませんでした：{self.dest}（{detail}）")
        self._status(HopStatus("stuck", self.source, self.dest, banner))
        return HopLeft(False, banner, reason)

    # ---- 中身 ----

    def _new_watch(self, prepared: MarkedCommand, started_at: float) -> CommandWatch:
        assert self._source_prompt is not None
        return CommandWatch(
            prepared, state=self._source_prompt, started_at=started_at, link=self._link.kind, stall_seconds=self._stall,
            long_stall_seconds=self._wait.long_stall_seconds, actor="ai", auto_answer=False, extra_passwords=self._extra_passwords,
        )

    def _prime(self, watch: CommandWatch, now: float) -> None:
        """乗り込みの文を送ってから、ここで受け取りを始めるまでの間に届いた文字は列に入らない。見張り役には、画面のカーソルの行を先に渡しておく。
        （ホストキーの警告の見分けには、``_login_loop`` が列を開くときに写した「送った後の文字」を使う。ここでは見張り役へ渡さない。）"""
        screen = self._link.screen_state()
        if screen is not None and screen.last_line.strip():
            watch.receive(screen.last_line, now)

    def _cancelled(self) -> bool:
        if self._should_cancel is None:
            return False
        try:
            return bool(self._should_cancel())
        except Exception:  # noqa: BLE001 - 印を読めないときは、中止の印が立ったとみなす（安全側：ログインの文字を送り続けない）
            return True

    def _status(self, status: HopStatus) -> None:
        if self._on_status is None:
            return
        try:
            self._on_status(status)
        except Exception:  # noqa: BLE001 - 知らせの失敗で、乗り込みを止めない
            pass

    @contextmanager
    def _turn(self) -> Iterator[bool]:
        """AI の番を持って使う。すでに持っていれば、そのまま使い、返さない。"""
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


def _is_host_key_question(line: str) -> bool:
    lowered = line.lower()
    return "continue connecting" in lowered or ("yes/no" in lowered and "fingerprint" in lowered)


def _host_key_trouble(recent: str) -> bool:
    return any(word in recent for word in _HOST_KEY_WORDS)


__all__ = [
    "AUTO_WAIT_SECONDS",
    "FAIL_UNEXPECTED_PROMPT",
    "HUMAN_WAIT_SECONDS",
    "NO_LOGIN",
    "HopEntered",
    "HopFailed",
    "HopLeft",
    "HopLogin",
    "HopSession",
    "HopStatus",
    "exit_text",
    "midway_banner",
    "release_turn",
    "stuck_banner",
]
