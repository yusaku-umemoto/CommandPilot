"""Telnet・シリアルの自動ログインの判断（REQ-23。ADR-0027 決定2）。画面にも時計にも触れない（行の文字と時刻を受けて、次にすることを返す）。

見る行は、見えない画面（terminal/screen/）の写しの「カーソルの行のうち、カーソルより左の文字」。その行が、ユーザー名を聞く形・
パスワードを聞く形で**終わっている**ときだけ送る（行の終わりで当てる。末尾の空白は許し、大文字・小文字は区別しない）。
文の途中に Password がある行（バナーなど）は、行の終わりで当たらないので送らない。パスワードの形を先に、ユーザー名の形を次に見る。

- 最初から持つ形：ユーザー名は ``login:``・``Username:``・``User Name:``・``User:``（と全角の「：」・日本語）、パスワードは
  ``Password:``・``パスワード:``（と全角の「：」）と、ConvoyPilot の機器の文字の表（core/drivers/device-strings.yaml・2e09088）の
  ``secretPromptPatterns``（``(?i)password\\s*:\\s*$``・``(?i)(secret|passphrase|key)\\s*:\\s*$``）。機器ごと・フォルダごとに足せる
  （settings/devices。保護された設定）。最初から持つ形は消せない
- ユーザー名・パスワードは1回ずつ送ったら終わる。送った後は、機器から改行が届くまで次の合図として数えない（送った直後の画面に前の
  合図がまだ残っていても、2回目と間違えないため）。同じ形が2回目に出たら、送らずに「パスワードが違うおそれ」を知らせて終わる。
  パスワードを送った後も ``repeat_seconds``（15秒）は見張り、合図がもう一度出たら同じ文で知らせる
- 始めてから ``wait_seconds``（15秒）のうちに合図が1つも見えなければ、何も送らずに「ログインの合図が見つかりませんでした。手で入力してください」
  を知らせて終わる。合図を見つけていないうちに人が Enter を押したら、数え直す（シリアルでは Enter まで何も出ない機器が多い）。
  数え直すのは ``MAX_ENTER_RESTARTS``（3回）まで、始めてから ``MAX_TOTAL_SECONDS``（60秒）まで（2026-12-09 バグ調査：上限が無いと、
  ログイン済みのシリアルで Enter を打ち続ける間、自動ログインがいつまでも生きていて、後で打った ssh のパスワードの問いに送っていた）
- 「今がログインの場面」の条件（2026-12-09 バグ調査）：人が Enter 以外の文字（コマンド）を打った・貼り付けた・登録コマンドや AI が送ったら、
  人が引き取ったとして静かに終える（``human_typed``）。``user@host's password:``（ssh などの別の接続のパスワード）と
  ``[sudo] password for``（sudo）の形には送らず、静かに終える（その形が出るのは、もうログインした後）
- ユーザー名が無い・パスワードが保存されていないときは、その合図で送らずに理由を知らせて終わる
- 時計は外から渡す（テストでは偽物）

知らせの文に、ユーザー名・パスワードそのものは入れない。この部品は秘密を受け取らない（送るかどうかだけを決める）。
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Final

LOGIN_WAIT_SECONDS: Final = 15.0  # 形を待つ時間（ADR-0027 の未決事項。Claude の判断）
REPEAT_WATCH_SECONDS: Final = 15.0  # パスワードを送った後に、合図の繰り返しを見張る時間
MAX_ENTER_RESTARTS: Final = 3  # 人の Enter で待つ時間を数え直す回数の上限（2026-12-09 バグ調査。Claude の判断）
MAX_TOTAL_SECONDS: Final = 60.0  # 始めてから、数え直しで待つ時間を延ばせる合計の上限

# 自動ログインでは送らない形（ログインした後に出る、別の接続・sudo のパスワードの問い）。大文字・小文字は区別しない
FOREIGN_PASSWORD_PATTERNS: Final = (
    re.compile(r"\S+@\S+'s\s+password\s*[:：]\s*$", re.IGNORECASE),  # OpenSSH の user@host's password:
    re.compile(r"\[sudo\]", re.IGNORECASE),
)

# 最初から持つ形（正規表現。大文字・小文字を区別せず、行の終わりで当てる）
BUILTIN_USERNAME_PATTERNS: Final = (
    r"(?<![A-Za-z])(?:login|user\s?name|user)\s*[:：]",
    r"(?:ユーザー名|ユーザ名|ログイン)\s*[:：]",
)
BUILTIN_PASSWORD_PATTERNS: Final = (
    r"password\s*[:：]",
    r"パスワード\s*[:：]",
    r"(secret|passphrase|key)\s*:",  # ConvoyPilot の secretPromptPatterns（cisco-secret-prompt）
)

SEND_USERNAME: Final = "username"
SEND_PASSWORD: Final = "password"

# 知らせの理由のコード
NOTICE_NO_CUE: Final = "no_cue"
NOTICE_NO_PASSWORD_CUE: Final = "no_password_cue"
NOTICE_REPEATED: Final = "repeated"
NOTICE_NO_USERNAME: Final = "no_username"
NOTICE_NO_PASSWORD: Final = "no_password"
NOTICE_BLOCKED: Final = "blocked"
NOTICE_SECRET_UNAVAILABLE: Final = "secret_unavailable"
NOTICE_SCREEN_BROKEN: Final = "screen_broken"
NOTICE_SEND_TIMEOUT: Final = "send_timeout"  # 送信が間に合わず、まだ書き始めていなかったので取り下げた（何も送っていない）
NOTICE_SEND_UNKNOWN: Final = "send_unknown"  # 送れたかどうか分からない
NOTICE_CUE_GONE: Final = "cue_gone"  # 送る直前に確かめたら、合図が消えていた・人が打っていた（何も送っていない。2026-12-09）

MESSAGE_NO_CUE: Final = "ログインプロンプトが見つかりませんでした。手動で入力してください"
MESSAGE_NO_PASSWORD_CUE: Final = "パスワードプロンプトが見つかりませんでした。手動で入力してください"
MESSAGE_REPEATED: Final = "ログインプロンプトがもう一度表示されました。パスワードが違う可能性があるため自動では送信しません。手動で入力してください"
MESSAGE_NO_USERNAME: Final = "ユーザー名が認証情報にも機器一覧にもないので、自動ログインを中止しました。手動で入力してください"
MESSAGE_NO_PASSWORD: Final = "パスワードが保存されていないので、自動ログインを中止しました。手動で入力してください"
MESSAGE_BLOCKED: Final = "AI の操作権がある間か送信を停止している間なので、自動ログインを中止しました。手動で入力してください"
MESSAGE_SEND_TIMEOUT: Final = "ログインの送信が間に合わなかったので、送信せずに中止しました（何も送信していません）。手動で入力してください"
MESSAGE_SEND_UNKNOWN: Final = (
    "ログインの送信が、機器へ届いたかどうか分かりません。自動では再送信しません。画面で、ログインが進んだかを確認してください")
MESSAGE_CUE_GONE: Final = "送信する直前に画面が変わったので、送信せずに中止しました（何も送信していません）。手動で入力してください"
MESSAGE_SCREEN_BROKEN: Final = "画面バッファを読み取れなくなったので、自動ログインを中止しました。手動で入力してください"


def cue_regex(pattern: str) -> re.Pattern[str]:
    """聞く形を「行の終わりで当たる」正規表現にする（末尾の空白は許し、大文字・小文字は区別しない）。
    settings/devices/model.py の login_pattern_regex と同じ作り方（テストで確かめる）。"""
    if pattern.startswith("(?i)"):  # 大文字・小文字は区別しないので、ConvoyPilot の表の形（先頭が (?i)）はそのまま書ける
        pattern = pattern[4:]
    return re.compile(f"(?:{pattern})\\s*$", re.IGNORECASE)


def compile_cues(builtin: Iterable[str], extra: Iterable[str]) -> tuple[re.Pattern[str], ...]:
    """最初から持つ形と足した形をまとめて読む。足した形が正規表現として読めなければ `ValueError`（形の中身は文に入れない）。"""
    compiled = [cue_regex(pattern) for pattern in builtin]
    for pattern in extra:
        try:
            compiled.append(cue_regex(pattern))
        except re.error:
            raise ValueError("追加したログインプロンプトのパターンが正規表現として読み取れません") from None
    return tuple(compiled)


def is_cue(line: str, cues: Iterable[re.Pattern[str]]) -> bool:
    """行（カーソルの行のカーソルより左の文字）が、聞く形のどれかで終わっているか。"""
    return any(cue.search(line) is not None for cue in cues)


def classify_line(line: str, username_cues: Iterable[re.Pattern[str]], password_cues: Iterable[re.Pattern[str]]) -> str | None:
    """行の合図。パスワードを先に見る。``"password"``・``"username"``・``None``。"""
    if is_cue(line, password_cues):
        return SEND_PASSWORD
    if is_cue(line, username_cues):
        return SEND_USERNAME
    return None


@dataclass(frozen=True)
class LoginAction:
    """次にすること。kind は ``send``（what の秘密を送る）か ``notify``（code・message を知らせて、自動ログインを終える）。"""

    kind: str
    what: str = ""
    code: str = ""
    message: str = ""


def _notify(code: str, message: str) -> LoginAction:
    return LoginAction("notify", code=code, message=message)


class AutoLogin:
    """自動ログインの状態。`observe` に行を渡し、`tick` で時間を進める。終わったら `finished` が真になり、何も返さない。"""

    def __init__(self, *, username_patterns: Iterable[str] = (), password_patterns: Iterable[str] = (),
                 can_send_username: bool, can_send_password: bool,
                 clock: Callable[[], float] = time.monotonic,
                 wait_seconds: float = LOGIN_WAIT_SECONDS, repeat_seconds: float = REPEAT_WATCH_SECONDS) -> None:
        self._username_cues = compile_cues(BUILTIN_USERNAME_PATTERNS, username_patterns)
        self._password_cues = compile_cues(BUILTIN_PASSWORD_PATTERNS, password_patterns)
        self._can_username = can_send_username
        self._can_password = can_send_password
        self._clock = clock
        self._wait = wait_seconds
        self._repeat = repeat_seconds
        self._started_at = clock()
        self._deadline = self._started_at + wait_seconds
        self._restarts = 0
        self._sent_username = False
        self._sent_password = False
        self._armed_after = -1  # この数より多く改行が届いてから、合図を数える
        self._finished = False

    @property
    def finished(self) -> bool:
        return self._finished

    @property
    def sent_username(self) -> bool:
        return self._sent_username

    @property
    def sent_password(self) -> bool:
        return self._sent_password

    @property
    def username_cues(self) -> tuple[re.Pattern[str], ...]:
        return self._username_cues

    @property
    def password_cues(self) -> tuple[re.Pattern[str], ...]:
        return self._password_cues

    def human_enter(self) -> None:
        """人が Enter を打った。合図をまだ見つけていなければ、待つ時間を数え直す。パスワードを送った後なら、人が引き取ったので、
        静かに終える（ログイン後に打った enable などが出すパスワードの合図を、パスワードが違うおそれと間違えないため）。"""
        if self._finished:
            return
        if self._sent_password:
            self._finished = True
        elif not self._sent_username:
            now = self._clock()
            if self._restarts >= MAX_ENTER_RESTARTS or now - self._started_at >= MAX_TOTAL_SECONDS:
                return  # 数え直しの上限：もう延ばさない（今の期限で「見つかりませんでした」を知らせて終わる）
            self._restarts += 1
            self._deadline = min(now + self._wait, self._started_at + MAX_TOTAL_SECONDS)

    def human_typed(self) -> None:
        """人が Enter 以外の文字を打った（または貼り付け・登録コマンド・AI が送った）。人が引き取ったので、静かに終える
        （自分でユーザー名を打った・ログイン後のコマンドを打った。そのあとに出るパスワードの問いへ保存したパスワードを送らない）。"""
        self._finished = True

    def observe(self, line: str, newlines: int) -> LoginAction | None:
        """画面の最後の行（カーソルの行のカーソルより左の文字）と、これまでに機器から届いた改行の数を受けて、次にすることを返す。
        ``send`` を返したら、送ったものとして状態を進める（送れなかったときは `stop` を呼ぶ）。"""
        if self._finished:
            return None
        if newlines <= self._armed_after:
            return None  # 送った後、機器から改行が届くまでは、次の合図として数えない
        cue = classify_line(line, self._username_cues, self._password_cues)
        if cue is None:
            return self._check_time()
        if cue == SEND_PASSWORD and any(pattern.search(line) for pattern in FOREIGN_PASSWORD_PATTERNS):
            self._finished = True  # ssh・sudo のパスワードの問い：もうログインした後なので、送らずに静かに終える
            return None
        if self._sent_password or (cue == SEND_USERNAME and self._sent_username):
            self._finished = True
            return _notify(NOTICE_REPEATED, MESSAGE_REPEATED)
        if cue == SEND_USERNAME:
            if not self._can_username:
                self._finished = True
                return _notify(NOTICE_NO_USERNAME, MESSAGE_NO_USERNAME)
            self._sent_username = True
        else:
            if not self._can_password:
                self._finished = True
                return _notify(NOTICE_NO_PASSWORD, MESSAGE_NO_PASSWORD)
            self._sent_password = True
        self._armed_after = newlines
        self._deadline = self._clock() + (self._repeat if self._sent_password else self._wait)
        return LoginAction("send", what=cue)

    def tick(self) -> LoginAction | None:
        """時間だけを見る（合図が無くても呼ぶ）。"""
        if self._finished:
            return None
        return self._check_time()

    def stop(self) -> None:
        """送れなかった・画面を読めない・閉じた、などで終える。"""
        self._finished = True

    def _check_time(self) -> LoginAction | None:
        if self._clock() < self._deadline:
            return None
        self._finished = True
        if self._sent_password:
            return None  # パスワードを送ってから繰り返しが無いまま時間が来た：うまくいったので、静かに終わる
        if self._sent_username:
            return _notify(NOTICE_NO_PASSWORD_CUE, MESSAGE_NO_PASSWORD_CUE)
        return _notify(NOTICE_NO_CUE, MESSAGE_NO_CUE)
