"""端末の制御文字を処理して、「読む用の文字」を作る（ADR-0026 決定3）。

1行ごとに、小さな「行の書き換え」をなぞる。
- 普通の文字は、カーソルの位置に上書きして、カーソルを1つ進める
- BS はカーソルを1つ戻す。行の途中の CR はカーソルを行頭に戻す
- エスケープ列（ESC で始まる命令）のうち、行を消す（ESC [ K の3種類）・カーソルを左右に動かす・
  指定の桁へ動かす・文字を消す・空白を差し込む命令は、意味どおりに反映する。色などのそのほかの命令は取り除く
- ウィンドウの題名（OSC）や DCS などの文字列は、終わりの印（BEL か ESC \\）まで取り除く
- タブは残す。そのほかの制御文字と DEL は取り除く
- 最後に、行末の空白を取る（``\\b \\b`` で消した跡が空白で残らないように）
- カーソルは表示の幅ではなく文字の数で数える（全角の文字の上を BS で戻ると、ずれることがある）
"""

from __future__ import annotations

import re

_ESC = "\x1b"
_BEL = "\x07"
_MAX_MOVE_COLUMN = 4096  # カーソルを動かす命令だけで作る空白の上限（巨大な桁の指定でメモリを使わせない）
_MAX_LINE = 65536  # 空白の差し込みで行をこの長さより長くしない
_STRING_INTRODUCERS = frozenset("]PX^_")  # OSC・DCS・SOS・PM・APC（終わりの印まで取り除く）


# 処理が要る文字：タブを除く制御文字・DEL・C1。これが無い行は、行末の空白を取るだけで同じ結果になる
_NEEDS_WORK = re.compile("[\x00-\x08\x0a-\x1f\x7f-\x9f]")


def make_readable(raw: str) -> str:
    """1行（改行を含まない）の元の文字から、読む用の文字を作る。"""
    if _NEEDS_WORK.search(raw) is None:
        return raw.rstrip(" ")  # 近道（数十 MB のログを実用的な時間で読むため。結果は下の処理と同じ）
    buf: list[str] = []
    cur = 0
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        i += 1
        if ch == _ESC:
            i, buf, cur = _escape(raw, i, buf, cur)
        elif ch == "\b":
            cur = max(0, cur - 1)
        elif ch == "\r":
            cur = 0
        elif ch == "\t" or (ch >= " " and ch != "\x7f" and not "\x80" <= ch <= "\x9f"):
            if cur < len(buf):
                buf[cur] = ch
            else:
                buf.extend(" " * (cur - len(buf)))
                buf.append(ch)
            cur += 1
        # そのほかの制御文字（BEL・NUL・VT・FF・DEL・C1 など）は取り除く
    return "".join(buf).rstrip(" ")


def _escape(raw: str, i: int, buf: list[str], cur: int) -> tuple[int, list[str], int]:
    """ESC の直後（位置 i）から1つの命令を読み、反映する。(次の位置、行、カーソル) を返す。"""
    n = len(raw)
    if i >= n:
        return i, buf, cur  # 行末の ESC
    kind = raw[i]
    if kind == "[":
        return _csi(raw, i + 1, buf, cur)
    if kind in _STRING_INTRODUCERS:
        return _skip_string(raw, i + 1), buf, cur
    # ESC のあとの中間の文字（ESC ( B など）と、最後の1文字を取り除く
    while i < n and "\x20" <= raw[i] <= "\x2f":
        i += 1
    return min(i + 1, n), buf, cur


def _skip_string(raw: str, i: int) -> int:
    """OSC などの文字列を、終わりの印（BEL か ESC \\）の後まで飛ばす。終わりが無ければ行末まで。"""
    n = len(raw)
    while i < n:
        if raw[i] == _BEL:
            return i + 1
        if raw[i] == _ESC and i + 1 < n and raw[i + 1] == "\\":
            return i + 2
        i += 1
    return n


def _csi(raw: str, i: int, buf: list[str], cur: int) -> tuple[int, list[str], int]:
    """``ESC [`` の後の命令を読む。終わりの文字が無ければ行末まで取り除く。"""
    n = len(raw)
    start = i
    while i < n and "\x30" <= raw[i] <= "\x3f":  # 数と ; ? などの引数
        i += 1
    params = raw[start:i]
    while i < n and "\x20" <= raw[i] <= "\x2f":  # 中間の文字
        i += 1
    if i >= n or not "\x40" <= raw[i] <= "\x7e":
        return n if i >= n else i, buf, cur  # 終わりが無い（行末まで）／命令として成り立たない
    final = raw[i]
    i += 1
    if not _plain_numbers(params) or raw[start + len(params) : i - 1]:
        return i, buf, cur  # ESC [ ? 2004 h のような私的な形や中間の文字つきは、反映しない
    numbers = [_to_int(p) for p in params.split(";")] if params else []
    first = numbers[0] if numbers else 0
    count = max(first, 1)

    if final == "K":
        if first == 0:
            del buf[cur:]
        elif first == 1:
            for k in range(min(cur + 1, len(buf))):
                buf[k] = " "
        elif first == 2:
            buf.clear()
    elif final == "C":
        cur = _move_to(cur + count, cur, buf)
    elif final == "D":
        cur = max(0, cur - count)
    elif final in ("G", "`"):
        cur = _move_to(count - 1, cur, buf)
    elif final == "P":
        del buf[cur : cur + count]
    elif final == "X":
        for k in range(cur, min(cur + count, len(buf))):
            buf[k] = " "
    elif final == "@":
        if len(buf) + count <= _MAX_LINE and cur <= len(buf):
            buf[cur:cur] = [" "] * count
    return i, buf, cur


def _to_int(digits: str) -> int:
    """命令の数。桁が多すぎる数は 10 億にそろえる（Python の桁数の上限で読み込み全体が止まらないように）。"""
    digits = digits.lstrip("0")
    if not digits:
        return 0
    return 10**9 if len(digits) > 9 else int(digits)


def _plain_numbers(params: str) -> bool:
    return all(c.isdigit() or c == ";" for c in params)


def _move_to(target: int, cur: int, buf: list[str]) -> int:
    """カーソルを target へ動かす。行の外へは、上限（_MAX_MOVE_COLUMN と今の行の長さの大きいほう）までしか動かさない。"""
    return max(cur, min(target, max(len(buf), _MAX_MOVE_COLUMN))) if target > cur else target
