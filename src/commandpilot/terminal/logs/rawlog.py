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
_CSI_FINAL = range(0x40, 0x7F)


class PlainText:
    """プレーンテキスト（Tera Term の「プレーンテキスト」と同じ考え方。2026-11-20）。

    エスケープ列（色・カーソル・窓の題・シェルの統合の印 OSC 3008 など）と制御文字を取り除き、Backspace・行の頭への戻り（CR）・
    行の消去（CSI K）・カーソルの左右（CSI C・D・G）・文字の削除（CSI P）を1行の中で当てて、**画面に見えたとおりの行**にする。
    行は LF で確定して返す（確定していない行は ``pending`` に持つ。閉じるときに ``flush`` で書く）。区切りをまたいだエスケープ列も続きから読む。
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
        """確定していない行を返して空にする（改行は付けない）。"""
        text = "".join(self._line)
        self._line, self._cursor = [], 0
        return text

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
        try:
            number = int(body) if body.isdigit() else 0
        except ValueError:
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
            self._cursor += max(1, number)
        elif final == "D":
            self._cursor = max(0, self._cursor - max(1, number))
        elif final == "G":
            self._cursor = max(0, max(1, number) - 1)
        elif final == "P":
            del self._line[self._cursor:self._cursor + max(1, number)]
        elif final == "@":
            for _ in range(max(1, number)):
                self._line.insert(min(self._cursor, len(self._line)), " ")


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

    def attach(self, handle: BinaryIO, size: int) -> None:
        """書けなくなった後で開き直したファイルに付け替える。覚えていた対応は、位置が信用できないので捨てる。"""
        self._handle = handle
        self._size = size
        self._marks.clear()
        self._remembered = 0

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
        done = self._plain.feed(text)
        pending = self._plain.pending
        if not done and pending == "" and self._pending_bytes == 0:
            return
        if self._pending_bytes:
            new_size = self._size - self._pending_bytes
            self._handle.truncate(new_size)
            self._handle.seek(new_size)
            self._size = new_size
            self._line_start = True
        out: list[str] = []
        for line in done.splitlines(keepends=True):
            stamp = self._pending_stamp or (tera_term_stamp(when) if self._timestamps else None)
            self._pending_stamp = None
            out.append((stamp or "") + line)
        pending_text = ""
        if pending:
            if self._pending_stamp is None and self._timestamps:
                self._pending_stamp = tera_term_stamp(when)
            pending_text = (self._pending_stamp or "") + pending
        data_done = encode("".join(out))
        data_pending = encode(pending_text)
        write_all(self._handle, data_done + data_pending)
        self._size += len(data_done) + len(data_pending)
        self._pending_bytes = len(data_pending)
        self._line_start = not pending_text

    def finish(self, when: datetime) -> None:
        """閉じる前に、プレーンテキストで仮に書いた最後の行（プロンプトなど）を確定する（改行を付ける）。"""
        if self._plain is None:
            return
        rest = self._plain.flush()
        if rest or self._pending_bytes:
            write_all(self._handle, b"\n")
            self._size += 1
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
