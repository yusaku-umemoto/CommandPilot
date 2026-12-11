"""①②をまとめて動かす本体（ADR-0008 決定1・2・4・5）。スレッドを持たない。

呼ぶのは1つのスレッドだけ（`TerminalLogger` の書き手のスレッド。始めの `begin` だけは、つなぐ側のスレッド）。
時計・ファイルの開き方・空きの調べ方は差し替えられる（テストで時刻や失敗を決めるため）。

- 人の打鍵は、Enter・Ctrl+C・2秒の間で1件にまとめて②の ``send`` に書く
- パスワードの形の行（`prompts.py`）の後の入力は、次の Enter まで②に書かず、``password_input`` の1件だけを残す。
  人の打鍵だけでなく貼り付け・登録コマンドも対象（AI の送信は対象外。AI はパスワードを送らない決まり）
- ①②のどちらかに書けなくなったら、送信の口の「止める口」で AI・貼り付け・登録コマンドを止め、知らせを出す。
  **人の打鍵は止めない**。書けない間は、受け取った文字と送った記録を捨てる（ためない）。5秒ごとに同じファイルを
  追記で開き直して試し（フォルダは作らない）、書けたら ``log_gap`` を②に書いて止めを外す
- 置き場所の空きを、始めたときと60秒ごとに見て、500MB を切っていたら警告する
- 人が一時停止（REQ-31）すると、①②のどちらにも書かない。再開すると、止めていた時間を②に ``log_paused`` で1行残す。
  止めている間だけ、新しい①②へ切り替えられる（古い②の最後に ``log_switched``、新しい②の頭に ``continued_from`` つきの接続の行）。
  AI の送信を止めるのは `TerminalLogger`（送信の口の「AI だけを止める口」）。ここはファイルの扱いだけ
"""

from __future__ import annotations

import errno
import re
import shutil
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, Final, Protocol

from commandpilot.terminal.logs import records
from commandpilot.terminal.logs.naming import (
    LogPaths,
    OpenFile,
    clean_log_name,
    create_log_files,
    DEFAULT_NAME_FORMAT,
    log_stem,
    open_log_file,
)
from commandpilot.terminal.logs.rawlog import RawLog, write_all
from commandpilot.terminal.normalize import last_line, matching_copy
from commandpilot.terminal.prompts import raw_ends_with_password_prompt
from commandpilot.terminal.sendport import (
    AI,
    KEYS,
    LOGIN,
    KIND_AI_TURN,
    KIND_AUTOLOGIN,
    KIND_BREAK,
    KIND_HOLD,
    KIND_HOP,
    KIND_INPUT_DROPPED,
    KIND_PAUSED,
    KIND_RECEIVER_FAILED,
    KIND_REGISTERED,
    KIND_RESUMED,
    KIND_SIGNAL,
    KIND_TERMINAL_LOG,
    LOG_LOW_SPACE,
    LOG_PAGER_KEPT,
    LOG_RECOVERED,
    LOG_WRITE_FAILED,
    PASTE,
    REGISTERED,
    TerminalEvent,
)

MIN_FREE_BYTES: Final = 500 * 1024 * 1024  # 空きがこれを切ったら警告する
RETRY_SECONDS: Final = 5.0  # 書けない間、書けるか試す間隔
SPACE_SECONDS: Final = 60.0  # 空きを見る間隔
KEYSTROKE_GAP_SECONDS: Final = 2.0  # 人の打鍵をまとめる、間の長さ
TAIL_CHARS: Final = 2048  # パスワードの形の判定のために覚えておく、受け取った文字の末尾の長さ
HOLD_REASON: Final = "端末ログに書けない"

STATE_RECORDING: Final = "recording"  # 記録中
STATE_PAUSED: Final = "paused"  # 人が一時停止している
STATE_FAILED: Final = "failed"  # 書けない（書けない間の止めがかかっている）


class LogSwitchError(Exception):
    """ログのファイルを切り替えられなかった（記録中・名前が使えない・新しいファイルを作れない・閉じている）。
    切り替えに失敗したときは、止めたまま・古いファイルも開いたまま。``message`` は人に見せる文。"""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message

# ②の notice に写す事件の種類（送信の止め・再開、捨てた入力、AI の番、受け手の失敗、水位、人の Break・DTR・RTS。REQ-18）
NOTICE_KINDS: Final = (KIND_HOLD, KIND_INPUT_DROPPED, KIND_AI_TURN, KIND_RECEIVER_FAILED, KIND_PAUSED, KIND_RESUMED,
                       KIND_BREAK, KIND_SIGNAL, KIND_AUTOLOGIN,  # 自動ログインの知らせ（REQ-23）の行も残る。文に秘密は入らない
                       KIND_REGISTERED,  # 登録コマンドの始まり・終わり・止まり（REQ-26）
                       KIND_HOP)  # AI の乗り込み・戻り・失敗（REQ-65）。行き先の機器の名前つき。文に秘密は入らない

_BY = {KEYS: records.BY_HUMAN, PASTE: records.BY_PASTE, REGISTERED: records.BY_REGISTERED, AI: records.BY_AI}
# 1行ぶん（Enter か Ctrl+C で終わる）か、その手前の切れ端
_UNIT = re.compile(r"[^\r\n\x03]*(?:\r\n|\r|\n|\x03)|[^\r\n\x03]+")
_ENDS = ("\r", "\n", "\x03")
# 打った後にパスワードを聞かれると分かっている行（enable・su・sudo・ssh など）。この行の直後の1行は、問いが届く前に先打ちしても
# ②に書かない（判定は「打鍵が届いた時点の受信の末尾」なので、問いより先に打ったパスワードが平文で残らないように）
_SECRET_NEXT = re.compile(r"^\s*(?:en|ena|enab|enabl|enable|su|sudo|ssh|telnet|login|rlogin|passwd|super|ftp|sftp|scp)(?:\s.*)?$",
                          re.IGNORECASE | re.DOTALL)
# 新しいプロンプトが出たとみなす行の終わり（機器・シェルのプロンプト）。これが出ていれば、先打ちではない
_NEW_PROMPT = re.compile(r"[#$>%\]]\s*$")
_LINE_KEEP: Final = 512  # 打った行を覚えておく長さ（コマンドの頭を見るだけなので短くてよい）


@dataclass(frozen=True)
class ConnectionInfo:
    """②の最初の行に書く、接続の情報。シリアルはホストにポート名（COM3 など）を入れ、ポートは None。"""

    device_name: str
    kind: str  # ssh・telnet・serial
    host: str
    port: int | None
    encoding: str


class LogControl(Protocol):
    """端末ログが、送信の口とセッションへ働きかける口。"""

    def hold(self, reason: str) -> int: ...

    def release(self, token: int) -> bool: ...

    def emit(self, event: TerminalEvent) -> None: ...


def local_now() -> datetime:
    """手元の時刻（タイムゾーン付き）。"""
    return datetime.now().astimezone()


def disk_free_bytes(directory: Path) -> int:
    return shutil.disk_usage(directory).free


class TerminalLogWriter:
    def __init__(self, directory: Path, info: ConnectionInfo, control: LogControl, *, timestamps: bool = True,
                 omit_pager: bool = False, password_prompts: Iterable[str] = (), name_format: str = DEFAULT_NAME_FORMAT,
                 plain: bool = True,
                 clock: Callable[[], datetime] = local_now, monotonic: Callable[[], float] = time.monotonic,
                 opener: OpenFile = open_log_file, free_space: Callable[[Path], int] = disk_free_bytes,
                 min_free_bytes: int = MIN_FREE_BYTES, retry_seconds: float = RETRY_SECONDS,
                 space_seconds: float = SPACE_SECONDS, keystroke_gap_seconds: float = KEYSTROKE_GAP_SECONDS) -> None:
        self._directory = directory
        self._info = info
        self._control = control
        self._timestamps = timestamps
        self._omit_pager = omit_pager
        self._name_format = name_format
        self._plain = plain  # プレーンテキスト（制御文字を除き、見えたとおりの行にする。既定はオン。2026-11-20）
        self._extra = tuple(password_prompts)
        self._clock = clock
        self._mono = monotonic
        self._opener = opener
        self._free_space = free_space
        self._min_free = min_free_bytes
        self._retry = retry_seconds
        self._space_every = space_seconds
        self._gap = keystroke_gap_seconds

        self._paths: LogPaths | None = None
        self._raw: RawLog | None = None
        self._raw_handle: BinaryIO | None = None
        self._events: BinaryIO | None = None
        self._connected_at: datetime | None = None
        self._connect_written = False
        self._closed = False

        self._paused = False  # 人が一時停止している（REQ-31）
        self._paused_at: datetime | None = None
        self._failed = False
        self._hold_token: int | None = None
        self._gap_start: datetime | None = None
        self._next_retry = 0.0
        self._next_space_check = 0.0

        self._next_seq = 0
        self._tail = ""
        self._armed = False  # 機器から新しい文字が届いた後か（同じパスワードの行で二度は入らないため）
        self._pw_active = False
        self._pw_by = records.BY_HUMAN
        self._pw_typed = False
        self._line_typed: list[str] = []  # 今の行で打った文字（パスワードの問いが続くコマンドかを、Enter のときに見る）
        self._line_len = 0
        self._expect_seq: int | None = None  # パスワードの問いが続くコマンドを送った時点の受信の通し番号

        self._hbuf: list[str] = []
        self._h_first: datetime | None = None
        self._h_last = 0.0

    # ---------------------------------------------------------------- 状態

    @property
    def raw_path(self) -> Path | None:
        return self._paths.raw if self._paths else None

    @property
    def events_path(self) -> Path | None:
        return self._paths.events if self._paths else None

    @property
    def failed(self) -> bool:
        return self._failed

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def state(self) -> str:
        """端末ログの状態。人が止めていれば ``paused``（書けない状態と重なっていても）、書けなければ ``failed``、そうでなければ ``recording``。"""
        if self._paused:
            return STATE_PAUSED
        return STATE_FAILED if self._failed else STATE_RECORDING

    @property
    def directory(self) -> Path:
        """今の①②の置き場所（切り替えると変わる）。"""
        return self._paths.raw.parent if self._paths is not None else self._directory

    @property
    def received_chars(self) -> int:
        """今まで受け取った文字の通し番号（次の文字の番号）。ページャの範囲はこの番号で伝える。"""
        return self._next_seq

    # ---------------------------------------------------------------- 始める

    def begin(self) -> None:
        """①②を作って、最初の行（connect）を書く。作れなければ、書けないときと同じ扱いにする（5秒ごとに作り直す）。"""
        self._connected_at = self._clock()
        self._next_space_check = self._mono() + self._space_every
        try:
            self._create()
            self._write_connect()
        except OSError as exc:
            self._fail(exc)
        self._check_space()

    def _create(self) -> None:
        assert self._connected_at is not None
        try:
            stem = log_stem(self._connected_at, self._info.device_name, self._info.host, self._info.kind, self._name_format)
        except ValueError:  # 規則が読めない（設定は保存のときに確かめてあるので、ふつうは起きない）：今までの名前にする
            stem = log_stem(self._connected_at, self._info.device_name, self._info.host, self._info.kind)
        paths, raw_handle, events_handle = create_log_files(self._directory, stem, self._opener)
        self._paths = paths
        self._raw_handle = raw_handle
        self._events = events_handle
        self._raw = RawLog(raw_handle, timestamps=self._timestamps, size=0, plain=self._plain)

    def _reopen(self) -> None:
        assert self._paths is not None and self._raw is not None
        raw_handle = self._opener(self._paths.raw, "a")
        try:
            events_handle = self._opener(self._paths.events, "a")
        except BaseException:
            _close_quietly(raw_handle)
            raise
        try:
            size = raw_handle.seek(0, 2)
            self._drop_partial_line(events_handle)
        except BaseException:
            _close_quietly(raw_handle)
            _close_quietly(events_handle)
            raise
        self._raw_handle = raw_handle
        self._events = events_handle
        self._raw.attach(raw_handle, size, self._clock())  # プレーンテキストの仮の行を、確定した行の終わりから書き直す

    def _drop_partial_line(self, events_handle: BinaryIO) -> None:
        """②の末尾が改行で終わっていなければ（ディスクがいっぱいで1行が途中まで書かれて止まった）、
        その途中の行を切り捨てる。続きに log_gap などを書いて、1行1件（JSONL）が崩れるのを防ぐ。"""
        assert self._paths is not None
        complete = _complete_length(self._paths.events)
        if complete is not None:
            events_handle.truncate(complete)
            events_handle.seek(complete)

    def _write_connect(self) -> None:
        assert self._connected_at is not None and self._paths is not None
        self._put(records.connect(
            self._connected_at, device_name=self._info.device_name, kind=self._info.kind, host=self._info.host,
            port=self._info.port, encoding=self._info.encoding, raw_file=self._paths.raw.name))
        self._connect_written = True

    # ---------------------------------------------------------------- ②へ書く

    def _put(self, record: dict) -> None:
        """②へ1件書く。書けなければ ``OSError``。"""
        if self._events is None:
            raise OSError(errno.EBADF, "②が開いていない")
        write_all(self._events, records.dump(record))

    def _record(self, record: dict) -> None:
        """②へ1件書く。書けなければ、書けないときの処理へ。書けない間は捨てる。"""
        if self._failed or self._closed or self._paused:
            return
        try:
            self._put(record)
        except OSError as exc:
            self._fail(exc)

    # ---------------------------------------------------------------- 受け取った文字（①）

    def receive(self, text: str, start: int) -> None:
        """受け取った文字（通し番号 ``start`` から）を①へ書く。"""
        if self._closed:
            return
        if start > self._next_seq:
            # 途中の文字が届かなかった（受信が多すぎて、ためずに捨てた）。書けないときと同じ扱い
            self._fail(OSError(errno.ENOBUFS, "書き込みが追いつかず、受け取った文字を破棄した"))
        self._next_seq = start + len(text)
        if not text:
            return
        self._tail = (self._tail + text)[-TAIL_CHARS:]
        self._armed = True
        if self._failed or self._paused or self._raw is None:  # 一時停止中も、通し番号と末尾の文字は数え続ける
            return
        try:
            self._raw.write(text, start, self._clock())
        except OSError as exc:
            self._fail(exc)

    def overflow(self) -> None:
        """受信の列にたまりすぎた（書き込みが追いつかない）。書けないときと同じ扱いにする。"""
        if not self._closed:
            self._fail(OSError(errno.ENOBUFS, "書き込みが追いつかず、受け取った文字を破棄した"))

    # ---------------------------------------------------------------- 送った文字（②）

    def sent(self, source: str, text: str, name: str | None = None) -> None:
        """機器へ実際に書けた文字（出どころは `sendport` の KEYS・PASTE・REGISTERED・AI）。登録コマンドの1行には名前（`name`）が付き、②に残る。"""
        if self._closed or self._paused or not text:  # 一時停止中は、人の打鍵も含めて何も書かない
            return
        if source == LOGIN:  # 自動ログイン・特権のパスワード：text は「何を送ったか」の名前（秘密の文字ではない）
            self._login_sent(text)
            return
        by = _BY.get(source)
        if by is None:
            return
        if by == records.BY_AI:
            self._flush_human()
            self._record(records.send(self._clock(), by, text))
            return
        for unit in _UNIT.findall(text):
            self._unit(by, unit, name if by == records.BY_REGISTERED else None)

    def _login_sent(self, what: str) -> None:
        """秘密を送ったことを、何を送ったかだけで②に書く（秘密の文字は①②のどちらにも書かない）。
        パスワードを聞かれている間は人の打鍵を記録しない状態を、ここで終わらせる（送ったのは機器の合図への答え）。"""
        self._flush_human()
        self._pw_reset()
        self._armed = False
        self._expect_seq = None
        self._forget_line()
        if what in records.LOGIN_SEND_NOTES:
            self._record(records.login_send(self._clock(), what))

    def _unit(self, by: str, unit: str, name: str | None = None) -> None:
        if not self._pw_active and ((self._armed and raw_ends_with_password_prompt(self._tail, self._extra))
                                    or self._typed_ahead()):
            self._flush_human()
            self._pw_active = True
            self._pw_by = by
            self._pw_typed = False
        self._armed = False
        self._expect_seq = None  # 見るのは、パスワードの問いが続くコマンドの直後の1行だけ
        if self._pw_active:
            self._forget_line()
            self._password_unit(unit)
            return
        self._track_line(unit)
        if by == records.BY_HUMAN:
            self._human_unit(unit)
            return
        self._flush_human()
        self._record(records.send(self._clock(), by, unit, name=name))

    def _track_line(self, unit: str) -> None:
        """打った行を覚え、Enter で終わったら、パスワードの問いが続くコマンドか（`_SECRET_NEXT`）を見る。"""
        end = unit[-1]
        if end == "\x03":
            self._forget_line()
            return
        if end not in ("\r", "\n"):
            if self._line_len < _LINE_KEEP:
                self._line_typed.append(unit)
                self._line_len += len(unit)
            return
        line = _typed_text("".join(self._line_typed) + unit)
        self._forget_line()
        if _SECRET_NEXT.match(line):
            self._expect_seq = self._next_seq

    def _forget_line(self) -> None:
        self._line_typed = []
        self._line_len = 0

    def _typed_ahead(self) -> bool:
        """パスワードの問いが続くコマンドの直後の行を、機器が新しいプロンプトを出す前に打ったか（先打ちのパスワードとみなして伏せる）。
        コマンドを送った後に機器から届いた文字の最後の行が、プロンプトの終わり（# $ > % ]）で終わっていれば、先打ちではない。"""
        if self._expect_seq is None:
            return False
        count = self._next_seq - self._expect_seq
        if count <= 0:
            return True  # 機器からまだ何も届いていない
        since = self._tail[-count:] if count < len(self._tail) else self._tail
        return _NEW_PROMPT.search(last_line(matching_copy(since))) is None

    def _password_unit(self, unit: str) -> None:
        """パスワードの入力中。中身は②に書かない。"""
        end = unit[-1]
        if end in ("\r", "\n"):
            self._record(records.password_input(self._clock(), self._pw_by))
            self._pw_reset()
        elif end == "\x03":
            if self._pw_typed or len(unit) > 1:
                self._record(records.password_input(self._clock(), self._pw_by))
            self._pw_reset()
            self._record(records.send(self._clock(), records.BY_HUMAN, "\x03"))
        else:
            self._pw_typed = True

    def _pw_reset(self) -> None:
        self._pw_active = False
        self._pw_typed = False
        self._pw_by = records.BY_HUMAN

    def _human_unit(self, unit: str) -> None:
        if self._failed:
            return  # 書けない間の記録は捨てる
        now = self._mono()
        if self._hbuf and now - self._h_last >= self._gap:
            self._flush_human()
        if not self._hbuf:
            self._h_first = self._clock()
        self._hbuf.append(unit)
        self._h_last = now
        if unit[-1] in _ENDS:
            self._flush_human()

    def _flush_human(self) -> None:
        if not self._hbuf:
            return
        text = "".join(self._hbuf)
        first = self._h_first
        self._hbuf = []
        self._h_first = None
        self._record(records.send(self._clock(), records.BY_HUMAN, text, first_at=first))

    # ---------------------------------------------------------------- 知らせの事件

    def event(self, event: TerminalEvent) -> None:
        """知らせの事件を②の notice に写す（対象の種類だけ）。説明の文には、送った文字は入っていない。"""
        if self._closed or self._paused or event.kind not in NOTICE_KINDS:
            return
        self._flush_human()
        self._record(records.notice(self._clock(), event.kind, event.reason, event.message))

    # ---------------------------------------------------------------- ページャの表示を①から除く

    def omit_pager(self, start: int, end: int) -> bool:
        """ページャの判定が「この範囲（受け取った文字の通し番号。``end`` は含まない）はページャの表示」と知らせた。

        設定がオフなら何もしない。オンで、範囲が①の末尾にあるときだけ、①を切り詰めて消し、②に notice を書く。
        末尾でなければ消さずに、知らせの事件で伝える。②の ``pager_answer`` には触らない。消したら真。
        """
        if not self._omit_pager or self._failed or self._closed or self._paused or self._raw is None:
            return False
        try:
            removed = self._raw.omit_tail(start, end)
        except OSError as exc:
            self._fail(exc)
            return False
        self._flush_human()
        if removed is None:
            message = "ページャの表示が生ログの末尾になかったため、取り除けませんでした"
            self._control.emit(TerminalEvent(KIND_TERMINAL_LOG, LOG_PAGER_KEPT, message))
            self._record(records.notice(self._clock(), KIND_TERMINAL_LOG, LOG_PAGER_KEPT, message))
            return False
        self._record(records.notice(self._clock(), KIND_TERMINAL_LOG, "pager_omitted",
                                    f"ページャの表示（{removed} 文字）を生ログから取り除きました"))
        return True

    # ---------------------------------------------------------------- 時間で動くこと

    def tick(self) -> None:
        """時間が進んだときに呼ぶ。打鍵のまとめの締め・書けるかの再試行・空きの確認。"""
        if self._closed:
            return
        now = self._mono()
        if self._hbuf and now - self._h_last >= self._gap:
            self._flush_human()
        if self._failed and not self._paused and now >= self._next_retry:  # 止めている間は書き直しを試さない
            self._recover()
        if now >= self._next_space_check:
            self._next_space_check = now + self._space_every
            if not self._paused:
                self._check_space()

    def _check_space(self) -> None:
        try:
            free = self._free_space(self._directory)
        except OSError:
            return  # 調べられないときは警告しない。書けないことは、書けないときの処理で見つかる
        if free >= self._min_free:
            return
        message = (f"ログの保存先の空き容量が少なくなっています（空き {free // (1024 * 1024)} MB。"
                   f"{self._min_free // (1024 * 1024)} MB を下回っています）。不要なファイルを削除するか、"
                   "設定で保存先を変更して再接続してください")
        self._control.emit(TerminalEvent(KIND_TERMINAL_LOG, LOG_LOW_SPACE, message))
        self._record(records.notice(self._clock(), KIND_TERMINAL_LOG, LOG_LOW_SPACE, message))

    # ---------------------------------------------------------------- 書けないとき

    def _fail(self, exc: OSError) -> None:
        first = not self._failed
        self._failed = True
        self._close_handles()
        self._hbuf = []  # 書けない間の記録は捨てる（まとめかけの打鍵も、後からは書かない）
        self._h_first = None
        self._next_retry = self._mono() + self._retry
        if not first:
            return
        self._gap_start = self._clock()
        # 先に送信を止める（止めてから知らせる）。人の打鍵は止めない
        self._hold_token = self._control.hold(HOLD_REASON)
        reason = exc.strerror or type(exc).__name__
        self._control.emit(TerminalEvent(
            KIND_TERMINAL_LOG, LOG_WRITE_FAILED,
            f"端末ログに書き込めなくなりました（{reason}。保存先: {self._directory}）。AI・貼り付け・登録コマンドの送信を停止しました"
            "（ユーザーのキー入力は停止していません）。次にできること：保存先の空き容量や接続（USB メモリなど）を確認する／"
            "設定で保存先を変更して再接続する／切断する。書き込めるようになれば、自動で再開します"))

    def unexpected_error(self, exc: Exception) -> None:
        """書き手の想定外の失敗。書けないときと同じ扱いにする（理由には例外の型の名前だけを書く。機器の出力が入りうるため）。"""
        if not self._closed:
            self._fail(OSError(errno.EIO, f"端末ログの内部の失敗（{type(exc).__name__}）"))

    def _recover(self) -> None:
        """5秒ごと。同じ2つのファイルを追記で開き直す（フォルダは作らない）。作れていなかったときは作り直す。"""
        try:
            if self._paths is None:
                self._create()
            else:
                self._reopen()
            if not self._connect_written:
                self._write_connect()
            now = self._clock()
            assert self._gap_start is not None
            self._put(records.log_gap(now, self._gap_start, now, "端末ログに書けなかった"))
        except OSError as exc:
            self._fail(exc)
            return
        self._failed = False
        self._gap_start = None
        token, self._hold_token = self._hold_token, None
        if token is not None:
            self._control.release(token)
        self._control.emit(TerminalEvent(
            KIND_TERMINAL_LOG, LOG_RECOVERED,
            "端末ログに書けるようになりました。送信の停止を解除しました（記録できなかった時間は、注釈付きログに残しました）"))

    def _close_handles(self) -> None:
        if self._raw is not None and self._raw_handle is not None and not self._failed:
            try:
                self._raw.finish(self._clock())  # プレーンテキストで確定していない最後の行（プロンプトなど）を書く
            except OSError:
                pass
        for handle in (self._raw_handle, self._events):
            if handle is not None:
                _close_quietly(handle)
        self._raw_handle = None
        self._events = None

    # ---------------------------------------------------------------- 人が止める・再開する・切り替える（REQ-31）

    def pause(self) -> bool:
        """人が端末ログを一時停止する。まとめかけの打鍵を書き出し、パスワードの入力中なら「パスワードを入力」の1行を書いて
        その状態を終わらせてから止める。止めている間は①②のどちらにも書かない（受け取った文字の通し番号と判定用の末尾は数え続ける）。
        止めたら真。もう停止している・閉じているなら偽。書けない状態でも止められる。"""
        if self._closed or self._paused:
            return False
        self._flush_human()
        if self._pw_active and self._pw_typed:
            self._record(records.password_input(self._clock(), self._pw_by))
        self._pw_reset()
        self._paused = True
        self._paused_at = self._clock()
        return True

    def resume(self) -> bool:
        """一時停止を終わらせ、止めていた時間（何時から何時まで、人が止めた）を②に1行残す。止めていなければ偽。
        書けない状態のままなら、②には書けないので行は残さず、書けない間の再試行を続ける（欠けた時間は ``log_gap`` に残る）。"""
        if self._closed or not self._paused:
            return False
        start, self._paused_at, self._paused = self._paused_at, None, False
        if self._failed:
            self._next_retry = 0.0  # すぐ試し直す
            return True
        now = self._clock()
        if self._raw is not None:
            try:  # 止めている間の文字は①に無い。仮の行を確定し、読みかけのエスケープ列を捨てる（続きを前の行につなげない）
                self._raw.gap(now)
            except OSError as exc:
                self._fail(exc)
                return True
        self._record(records.log_paused(now, start or now, now))
        return True

    def switch(self, name: str, directory: Path, *, timestamps: bool | None = None, plain: bool | None = None,
               omit_pager: bool | None = None) -> LogPaths:
        """止めている間だけ、新しい①②（名前は ``name``、置き場所は ``directory``）へ切り替えて再開する。上書きせず、同じ名前なら ``_2`` を付ける。

        順番：①②を作る → 古い②の最後に ``log_switched`` を書いて古い①②を閉じる → 新しい②の頭に接続の行（``continued_from`` が古い①の名前）と
        ``log_paused`` を書く。作れなければ、止めたまま・古いファイルも開いたまま（``LogSwitchError``）。記録中に呼ぶと ``LogSwitchError``。
        書けない状態からの切り替えでは、新しいファイルに欠けた時間（``log_gap``）を書いて、書けない間の止めを外し、「書けるようになった」を知らせる。
        ``timestamps``・``plain``・``omit_pager`` を渡すと、新しいファイルからその値で書く（今の設定。None は今までの値のまま）。新しいファイルが作れなければ変えない。"""
        if self._closed:
            raise LogSwitchError("端末ログはもう閉じています")
        if not self._paused:
            raise LogSwitchError("記録中はログのファイルを切り替えられません。先に一時停止してください")
        try:
            stem = clean_log_name(name)
        except ValueError as exc:
            raise LogSwitchError(str(exc)) from None
        try:
            paths, raw_handle, events_handle = create_log_files(directory, stem, self._opener)
        except OSError as exc:
            reason = exc.strerror or type(exc).__name__
            raise LogSwitchError(
                f"新しいログファイルを作成できませんでした（{reason}。保存先: {directory}）。停止したまま、現在のファイルを使います") from None
        old_paths = self._paths
        now = self._clock()
        # 古い②の最後に切り替えの印を書いて、古い①②を閉じる（書けなくても、新しいファイルへ進む）
        if not self._failed and self._events is not None:
            try:
                self._put(records.log_switched(now, paths.raw.name))
            except OSError:
                pass
        self._close_handles()
        # 新しいファイルへ
        self._paths = paths
        self._directory = directory
        self._raw_handle = raw_handle
        self._events = events_handle
        # 新しいファイルは、今の設定（時刻・プレーンテキスト・ページャ）で書く（2026-12-08：設定で時刻を外して切り替えても、時刻が付いていた）
        if timestamps is not None:
            self._timestamps = timestamps
        if plain is not None:
            self._plain = plain
        if omit_pager is not None:
            self._omit_pager = omit_pager
        self._raw = RawLog(raw_handle, timestamps=self._timestamps, size=0, plain=self._plain)
        self._connect_written = False
        was_failed = self._failed
        paused_at, self._paused_at, self._paused = self._paused_at, None, False
        self._pw_reset()
        try:
            self._put(records.connect(
                now, device_name=self._info.device_name, kind=self._info.kind, host=self._info.host,
                port=self._info.port, encoding=self._info.encoding, raw_file=paths.raw.name,
                continued_from=old_paths.raw.name if old_paths is not None else None))
            self._connect_written = True
            if was_failed and self._gap_start is not None:
                self._put(records.log_gap(now, self._gap_start, now, "端末ログに書けなかった"))
            self._put(records.log_paused(now, paused_at or now, now))
        except OSError as exc:
            self._fail(exc)
            return paths
        self._next_space_check = self._mono() + self._space_every
        if was_failed:
            self._failed = False
            self._gap_start = None
            token, self._hold_token = self._hold_token, None
            if token is not None:
                self._control.release(token)
            self._control.emit(TerminalEvent(
                KIND_TERMINAL_LOG, LOG_RECOVERED,
                "新しいログのファイルに切り替えて、端末ログに書けるようになりました。送信の停止を解除しました（記録できなかった時間は、注釈付きログに残しました）"))
        self._check_space()
        return paths

    # ---------------------------------------------------------------- 終わり

    def disconnect(self, reason: str, message: str = "") -> None:
        """まとめかけの打鍵と password_input を書き出し、disconnect を書いて、ファイルを閉じる。何度呼んでもよい。"""
        if self._closed:
            return
        paused_at, was_paused = self._paused_at, self._paused
        self._paused = False  # 止めたまま切断したときは、止めていた時間と切断を書いてから閉じる
        self._paused_at = None
        if self._failed:
            self._recover()  # 書けるようになっていれば、切断まで残す（1回だけ試す）
        if was_paused and paused_at is not None:
            self._record(records.log_paused(self._clock(), paused_at, self._clock()))
        self._flush_human()
        if self._pw_active and self._pw_typed:
            self._record(records.password_input(self._clock(), self._pw_by))
        self._pw_reset()
        self._record(records.disconnect(self._clock(), reason, message))
        self._closed = True
        self._close_handles()
        token, self._hold_token = self._hold_token, None
        if token is not None:
            self._control.release(token)


def _typed_text(text: str) -> str:
    """打った文字から、Backspace を当て、改行・制御文字・エスケープ列を除いた行（コマンドの頭を見るためだけ）。"""
    out: list[str] = []
    for char in re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b.", "", text):
        if char in "\x7f\x08":
            if out:
                out.pop()
        elif ord(char) >= 0x20:
            out.append(char)
    return "".join(out)


def _complete_length(path: Path) -> int | None:
    """ファイルの、最後の改行までの長さ。末尾がすでに改行で終わっている（または空）なら None（切り捨てなし）。
    読めなければ ``OSError``。"""
    block = 64 * 1024
    with open(path, "rb") as handle:
        size = handle.seek(0, 2)
        if size == 0:
            return None
        handle.seek(size - 1)
        if handle.read(1) == b"\n":
            return None
        end = size
        while end > 0:
            start = max(end - block, 0)
            handle.seek(start)
            data = handle.read(end - start)
            index = data.rfind(b"\n")
            if index >= 0:
                return start + index + 1
            end = start
    return 0


def _close_quietly(handle: BinaryIO) -> None:
    try:
        handle.close()
    except Exception:
        pass
