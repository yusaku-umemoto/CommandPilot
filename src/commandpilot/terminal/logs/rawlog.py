"""① 生ログの書き手（ADR-0008 決定1・4・5）。

受け取った文字（接続ごとの文字コードで読んだ後）を UTF-8 で書く。既定はプレーンテキスト（``PlainText``。制御文字を除き、
見えたとおりの行にする。2026-11-20）。プレーンテキストを切ると、画面に出た文字そのまま（エスケープ列も残す）。注釈は混ぜない。行頭の時刻は Tera Term と同じ形 ``[Sun Nov 15 10:23:45.123 2026] ``（手元の時刻。日は空白で詰める。
曜日と月は PC の言語の設定に左右されない自前の表）で、**LF の後の最初の文字**を書くときに付ける（LF を伴わない CR では付けない）。

ページャの表示を除くために（``terminal_log_omit_pager``）、直近の書き込みについて、文字の通し番号とファイルの位置の
対応を覚える。ファイルの末尾にある範囲だけ、ファイルを切り詰めて消せる。
"""

from __future__ import annotations

import errno
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from typing import BinaryIO, Final

WEEKDAYS: Final = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTHS: Final = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
REMEMBER_CHARS: Final = 64 * 1024  # 切り詰められるように覚えておく、直近の書き込みの文字数（目安）


def tera_term_stamp(when: datetime) -> str:
    """``[Sun Nov 15 10:23:45.123 2026] ``（日が1桁のときは ``Nov  5`` のように空白で詰める）。"""
    return (
        f"[{WEEKDAYS[when.weekday()]} {MONTHS[when.month - 1]} {when.day:2d} "
        f"{when.hour:02d}:{when.minute:02d}:{when.second:02d}.{when.microsecond // 1000:03d} {when.year}] "
    )


def render(text: str, line_start: bool, stamp: str | None) -> tuple[str, bool]:
    """文字に行頭の時刻を付ける。(書く文字, 書いた後に行頭か) を返す。``stamp`` が None なら時刻は付けない。"""
    if stamp is None:
        return text, (text.endswith("\n") if text else line_start)
    out: list[str] = []
    pieces = text.split("\n")
    last = len(pieces) - 1
    for index, piece in enumerate(pieces):
        if piece:
            if line_start:
                out.append(stamp)
                line_start = False
            out.append(piece)
        if index < last:
            out.append("\n")
            line_start = True
    return "".join(out), line_start


def encode(text: str) -> bytes:
    return text.encode("utf-8", errors="replace")


def write_all(handle: BinaryIO, data: bytes) -> None:
    """全部書く。途中までしか書けなければ続きを書く。進まなければ ``OSError``。"""
    view = memoryview(data)
    while view:
        count = handle.write(view)
        if not count or count < 0:
            raise OSError(errno.EIO, "書き込みが進まない")
        view = view[count:]


MAX_ESCAPE_CHARS: Final = 4096  # 終わりの来ないエスケープ列は、この長さで捨てる
# 1行の長さの上限（文字）。カーソルの移動・挿入の数もこの値で切り詰める（pyte が画面の幅で切り詰めるのと同じ考え）。
# これを越える行は、ここで確定して次の行へ進む（画面の折り返しと同じ。LF の無い長い出力で、仮の行を毎回大きく書き直さないため）
MAX_LINE_CHARS: Final = 8192
_CSI_FINAL = range(0x40, 0x7F)


class PlainText:
    """プレーンテキスト（Tera Term の「プレーンテキスト」と同じ考え方。2026-11-20）。

    エスケープ列（色・カーソル・窓の題・シェルの統合の印 OSC 3008 など）と制御文字を取り除き、Backspace・行の頭への戻り（CR）・
    行の消去（CSI K）・カーソルの左右（CSI C・D・G）・文字の削除（CSI P）を1行の中で当てて、**画面に見えたとおりの行**にする。
    行は LF で確定して返す（確定していない行は ``pending`` に持つ。閉じるときに ``flush`` で書く）。区切りをまたいだエスケープ列も続きから読む。
    1行は ``MAX_LINE_CHARS`` 文字まで。越えたら、そこで確定して次の行へ進む（CSI の数も同じ値で切り詰める）。
    """

    def __init__(self) -> None:
        self._line: list[str] = []
        self._cursor = 0
        self._escape = ""  # 読みかけのエスケープ列（ESC から）
        self._after_cr = False  # 直前の文字が CR か（CR LF の行の終わりは、そのまま CR LF で残す。Tera Term と同じ）

    @property
    def pending(self) -> str:
        return "".join(self._line)

    def flush(self) -> str:
        """確定していない行を返して空にする（改行は付けない）。読みかけのエスケープ列も捨てる。"""
        text = "".join(self._line)
        self._line, self._cursor = [], 0
        self._escape = ""
        self._after_cr = False
        return text

    def snapshot(self) -> tuple[list[str], int, str, bool]:
        """今の状態の写し（書けなかったときに、読む前の状態へ戻すため。行は上限があるので写しは小さい）。"""
        return list(self._line), self._cursor, self._escape, self._after_cr

    def restore(self, state: tuple[list[str], int, str, bool]) -> None:
        line, self._cursor, self._escape, self._after_cr = state
        self._line = list(line)

    def feed(self, text: str) -> str:
        out: list[str] = []
        for char in text:
            if self._escape:
                self._escape += char
                if self._escape_done() or len(self._escape) > MAX_ESCAPE_CHARS:
                    self._apply_escape(self._escape)
                    self._escape = ""
                continue
            code = ord(char)
            after_cr, self._after_cr = self._after_cr, char == "\r"
            if char == "\x1b":
                self._escape = char
            elif char == "\n":
                out.append("".join(self._line).rstrip(" ") + ("\r\n" if after_cr else "\n"))
                self._line, self._cursor = [], 0
            elif char == "\r":
                self._cursor = 0
            elif char == "\b":
                self._cursor = max(0, self._cursor - 1)
            elif char == "\t" or (code >= 0x20 and code != 0x7F and not 0x80 <= code < 0xA0):
                if self._cursor >= MAX_LINE_CHARS:  # 行の長さの上限：ここで確定して次の行へ（折り返し。行末の空白も残す）
                    out.append("".join(self._line) + "\n")
                    self._line, self._cursor = [], 0
                self._put(char)
            # ほかの制御文字（BEL など）は捨てる
        return "".join(out)

    def _put(self, char: str) -> None:
        if self._cursor > len(self._line):
            self._line.extend(" " * (self._cursor - len(self._line)))
        if self._cursor == len(self._line):
            self._line.append(char)
        else:
            self._line[self._cursor] = char
        self._cursor += 1

    def _escape_done(self) -> bool:
        seq = self._escape
        if len(seq) < 2:
            return False
        kind = seq[1]
        if kind == "[":  # CSI：最後の文字が 0x40〜0x7E
            return len(seq) > 2 and ord(seq[-1]) in _CSI_FINAL
        if kind in "]PX^_":  # OSC・DCS など：BEL か ST（ESC \\）で終わる
            return seq.endswith("\x07") or seq.endswith("\x1b\\")
        if kind in "()*+-./#%":  # 文字の組の指定：もう1文字
            return len(seq) >= 3
        return True  # ESC ＋ 1文字

    def _apply_escape(self, seq: str) -> None:
        if len(seq) < 3 or seq[1] != "[":
            return
        final, body = seq[-1], seq[2:-1]
        # 数は行の長さの上限で切り詰める（`ESC[2000000000C` で大きな行を作らない。桁の多すぎる数も読まずに上限にする）
        if body.isascii() and body.isdigit():
            number = int(body) if len(body) <= 6 else MAX_LINE_CHARS
            number = min(number, MAX_LINE_CHARS)
        else:
            number = 0
        if final == "K":  # 行の消去：0（既定）カーソルから右・1 左・2 全部
            if number == 0:
                del self._line[self._cursor:]
            elif number == 1:
                for index in range(min(self._cursor + 1, len(self._line))):
                    self._line[index] = " "
            elif number == 2:
                self._line = []
        elif final == "C":
            self._cursor = min(self._cursor + max(1, number), MAX_LINE_CHARS)
        elif final == "D":
            self._cursor = max(0, self._cursor - max(1, number))
        elif final == "G":
            self._cursor = min(max(0, max(1, number) - 1), MAX_LINE_CHARS)
        elif final == "P":
            del self._line[self._cursor:self._cursor + max(1, number)]
        elif final == "@":  # 挿入は1回でまとめて入れる（1文字ずつ入れると2乗の時間になる）。行は上限で切る
            at = min(self._cursor, len(self._line))
            self._line[at:at] = [" "] * max(1, number)
            del self._line[MAX_LINE_CHARS:]


@dataclass
class _Mark:
    char_start: int  # 受け取った文字の通し番号（この塊の最初）
    text: str  # この塊の文字（時刻を付ける前）
    pos_before: int  # この塊を書く前のファイルの大きさ
    line_start_before: bool
    stamp: str | None

    @property
    def char_end(self) -> int:
        return self.char_start + len(self.text)


class RawLog:
    """①のファイルへ書く。書けなければ ``OSError``（そのとき内部の状態は書く前のまま）。スレッドは持たない。"""

    def __init__(self, handle: BinaryIO, *, timestamps: bool, size: int = 0, plain: bool = False) -> None:
        self._handle = handle
        self._timestamps = timestamps
        self._plain = PlainText() if plain else None  # プレーンテキスト（制御文字を除き、見えたとおりの行にする）
        self._pending_bytes = 0  # プレーンテキストで、確定していない行を仮に書いたバイト数（続きが来たら、ファイルの末尾のその分を書き直す）
        self._pending_stamp: str | None = None  # 仮に書いた行の頭の時刻（書き直しても同じ時刻にする）
        self._committed = size  # プレーンテキストで、確定した行まで書き終えたファイルの大きさ（仮の行はこの後ろ）
        self._size = size
        self._line_start = True
        self._marks: deque[_Mark] = deque()
        self._remembered = 0

    @property
    def size(self) -> int:
        return self._size

    @property
    def at_line_start(self) -> bool:
        return self._line_start

    def attach(self, handle: BinaryIO, size: int, when: datetime | None = None) -> None:
        """書けなくなった後で開き直したファイルに付け替える。覚えていた対応は、位置が信用できないので捨てる。

        プレーンテキストでは、ファイルの末尾にある仮の行（書けなくなる前に仮に書いた分・書きかけで止まった分）を、確定した行の終わりまで
        切り詰めて消し、覚えている仮の行を1行として確定して書き直す（書けない間に届いた文字は捨てているので、続きをその行へつなげない）。
        ファイルが確定した行より短い（外で入れ替わった）ときは切り詰めず、新しい行から続ける。書けなければ ``OSError``。"""
        self._handle = handle
        self._size = size
        self._marks.clear()
        self._remembered = 0
        if self._plain is None:
            return
        if size >= self._committed:
            if size > self._committed:
                handle.truncate(self._committed)
                handle.seek(self._committed)
            self._size = self._committed
            self._line_start = True
        else:  # 外で入れ替わった：末尾が行の途中かもしれないので、改行してから続ける
            self._committed = size
            self._line_start = size == 0
        self._pending_bytes = 0  # 仮の行はもうファイルに無い（finish が書き直す）
        if not self._line_start:
            write_all(handle, b"\n")
            self._size += 1
            self._committed = self._size
            self._line_start = True
        self.finish(when if when is not None else datetime.now().astimezone())

    def gap(self, when: datetime) -> None:
        """受け取った文字が途中で欠けた（人の一時停止の後）。読みかけのエスケープ列を捨て、仮の行を確定する
        （欠けた後の文字を、前の行やエスケープ列の続きとして読まない）。書けなければ ``OSError``。"""
        self.finish(when)

    def write(self, text: str, char_start: int, when: datetime) -> None:
        if not text:
            return
        if self._plain is not None:
            self._write_plain(text, when)
            return
        stamp = tera_term_stamp(when) if self._timestamps else None
        shown, line_start_after = render(text, self._line_start, stamp)
        data = encode(shown)
        write_all(self._handle, data)
        mark = _Mark(char_start, text, self._size, self._line_start, stamp)
        self._size += len(data)
        self._line_start = line_start_after
        self._marks.append(mark)
        self._remembered += len(text)
        while self._remembered > REMEMBER_CHARS and len(self._marks) > 1:
            self._remembered -= len(self._marks.popleft().text)

    def _write_plain(self, text: str, when: datetime) -> None:
        """プレーンテキスト：確定した行を書き、確定していない行は仮に書く（前に仮に書いた行は、ファイルの末尾から消して書き直す）。
        ファイルはいつも、画面に見えている今の状態と同じになる（プロンプト・パスワードの問いも、すぐファイルに出る）。"""
        assert self._plain is not None
        # 書けなかったときに、読む前の状態へ戻す（この塊は書けなかった分として捨てる。ファイルの確定した行は消さない）
        before = self._plain.snapshot()
        saved_stamp = self._pending_stamp
        done = self._plain.feed(text)
        pending = self._plain.pending
        if not done and pending == "" and self._pending_bytes == 0:
            return
        stamp_now = tera_term_stamp(when) if self._timestamps else None
        pending_stamp = self._pending_stamp
        out: list[str] = []
        for line in done.splitlines(keepends=True):
            stamp = pending_stamp or stamp_now
            pending_stamp = None
            out.append((stamp or "") + line)
        pending_text = ""
        if pending:
            if pending_stamp is None and self._timestamps:
                pending_stamp = stamp_now
            pending_text = (pending_stamp or "") + pending
        data_done = encode("".join(out))
        data_pending = encode(pending_text)
        # 先に内部の状態を変えずに、切り詰める → 書く。どちらかで失敗したら、状態は書く前のまま（確定した行の終わりの位置も変わらない）
        try:
            if self._pending_bytes:
                self._handle.truncate(self._committed)
                self._handle.seek(self._committed)
            write_all(self._handle, data_done + data_pending)
        except OSError:
            self._plain.restore(before)
            self._pending_stamp = saved_stamp
            raise
        self._committed += len(data_done)
        self._size = self._committed + len(data_pending)
        self._pending_bytes = len(data_pending)
        self._pending_stamp = pending_stamp
        self._line_start = not pending_text

    def finish(self, when: datetime) -> None:
        """閉じる前に、プレーンテキストで仮に書いた最後の行（プロンプトなど）を確定する（改行を付ける）。
        仮の行がファイルに無い（開き直した後）ときは、行ごと書く。読みかけのエスケープ列は捨てる。書けなければ ``OSError``（状態はそのまま）。"""
        if self._plain is None:
            return
        rest = self._plain.pending
        if self._pending_bytes:
            data = b"\n"
        elif rest:
            stamp = self._pending_stamp or (tera_term_stamp(when) if self._timestamps else None)
            data = encode((stamp or "") + rest + "\n")
        else:
            data = b""
        if data:
            write_all(self._handle, data)
            self._size += len(data)
        self._plain.flush()
        self._committed = self._size
        self._pending_bytes = 0
        self._pending_stamp = None
        self._line_start = True

    def omit_tail(self, start: int, end: int) -> int | None:
        """通し番号 ``start`` 以上 ``end`` 未満の文字を、ファイルの末尾を切り詰めて消す。

        範囲が、覚えている書き込みのちょうど末尾にあるときだけ消せる（消した文字数を返す）。
        末尾でない・覚えていない範囲は何もせず ``None``。切り詰められなければ ``OSError``。
        すでに消した所（通し番号の隙間）は、消す範囲の始めを後ろへ寄せて扱う。
        """
        if self._plain is not None:  # プレーンテキストでは、書いた文字と受け取った文字の番号が合わないので切り詰めない（行の中の上書きで消える）
            return None
        if not self._marks or start >= end or end != self._marks[-1].char_end:
            return None
        index = next((i for i, mark in enumerate(self._marks) if mark.char_end > start), None)
        if index is None:
            return None
        marks = list(self._marks)
        first = marks[index]
        if index == 0 and start < first.char_start:
            return None  # 覚えている範囲より前から始まる（前に書いた分は位置が分からない）
        effective = max(start, first.char_start)
        keep = effective - first.char_start
        prefix, line_start = render(first.text[:keep], first.line_start_before, first.stamp)
        new_size = first.pos_before + len(encode(prefix))
        removed = end - effective
        self._handle.truncate(new_size)
        self._handle.seek(new_size)  # 追記の開き方でなくても、次の書き込みが切り詰めた所から続くように
        self._size = new_size
        self._line_start = line_start
        del marks[index:]
        if keep:
            marks.append(_Mark(first.char_start, first.text[:keep], first.pos_before, first.line_start_before, first.stamp))
        self._marks = deque(marks)
        self._remembered = sum(len(mark.text) for mark in marks)
        return removed
