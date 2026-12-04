"""人の番で人が打った「実行された1行」を、操作記録（②）の「送った」の並びから組み立てる（REQ-92。ADR-0042 決定4）。計算だけの部品（端末・作業記録・LLM を知らない）。

操作記録の「送った」は、人が2秒以上止まると2つに分かれる（``cat /etc/`` ＋ ``shadow``）。改行の無い前半だけを見て判定すると、後半だけが判定される。
そこで、人の打鍵・貼り付け・登録コマンドの「送った」を、**改行が来るまで順につないで**1行にする（パスワードの入力や AI の送信が間に入る場合も順番を崩さない）。

1行は、次のどれかの種類になる。
- ``plain``：打った文字だけでコマンドが決まる行（文字とバックスペースだけ）。コマンドは、バックスペースを当てた文字
- ``echo``：Tab の補完・矢印・Home/End・Ctrl+A/E/B/F・Ctrl+R・エスケープ列など、**打った文字だけでは実行した行が決まらない**行。
  実際に実行された行は、機器が返した（エコーした）文字から取る（``human_turn.py``）。ここでは、打った文字からエコーを真似て作れるとき（``Expect``）だけ、確かめる材料を持つ
- ``unsure``：確かめられない行。人の番が始まる前から打ちかけの文字がある・AI の送信が間に入った・続きの行がある形・履歴の展開（``!!``・``!cat``・行頭の ``^``）・
  行を実行するキー（Ctrl+O）やエディタで書くキー（Ctrl+X）を含む・［AI に戻す］の時に改行がまだ
- ``password``：パスワードの入力（文字は無い。記録に「入力した」とだけある）

Ctrl+C で終わった行は取り消しなので、コマンドにしない。パスワードの入力・自動ログインの送信が来たら、打ちかけの文字は捨てる（文字はどこにも出さない）。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Final

from commandpilot.terminal.logs import records

KIND_PLAIN: Final = "plain"
KIND_ECHO: Final = "echo"
KIND_UNSURE: Final = "unsure"
KIND_PASSWORD: Final = "password"

EXPECT_EXACT: Final = "exact"  # エコーが、この文字と完全に同じはず
EXPECT_PREFIX: Final = "prefix"  # エコーの頭が、この文字のはず（Tab の補完）
EXPECT_NONE: Final = "none"  # 文字では確かめられない（↑↓・Ctrl+R など。機器名と数の確かめだけにする）

MAX_JOINED_LINES: Final = 200  # 続きの行をつなぐ上限（超えたら確かめられない行にして、つなぎ直す）

_NOT_CONTINUOUS_KINDS: Final = frozenset({records.KIND_LOG_PAUSED, records.KIND_LOG_SWITCHED, records.KIND_LOG_GAP})
_HUMAN_SENDERS: Final = frozenset({records.BY_HUMAN, records.BY_PASTE, records.BY_REGISTERED})
_BACKSPACE: Final = ("\x7f", "\b")
_HISTORY_EXPANSION: Final = re.compile(r"!(?![\s=(]|$)")
_HEREDOC_MARK: Final = re.compile(r"(?<!<)<<(?!<)")
_HEREDOC: Final = re.compile(r"(?<!<)<<(?!<)(-?)\s*(?:\"([^\"]*)\"|'([^']*)'|\\?([A-Za-z0-9_.\-]+))")
_OPENERS: Final = {"if": "fi", "for": "done", "while": "done", "until": "done", "select": "done", "case": "esac"}
_COMMAND_START: Final = frozenset({"", ";", "&&", "||", "|", "&", "then", "do", "else", "elif", "{", "!", "(", "time"})
_CONTROL: Final = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]")


@dataclass(frozen=True)
class Expect:
    """打った文字から真似て作ったエコー。kind が ``none`` のとき text は使わない。"""

    kind: str
    text: str = ""


@dataclass(frozen=True)
class TypedLine:
    """実行された1行（のもと）。command は plain の素のコマンド、keys は echo の打った文字（伏せ字の前。LLM には出さない）。"""

    kind: str
    command: str = ""
    keys: str = ""
    expect: Expect = Expect(EXPECT_NONE)
    unfinished: bool = False  # 改行がまだで、実行されていない行（出力は無い）


@dataclass(frozen=True)
class Assembled:
    """組み立ての結果。broken は、ログが途切れた印（一時停止・切り替え・欠け）があったか。pending は、最後に改行がまだの文字が残っているか。"""

    lines: tuple[TypedLine, ...] = ()
    broken: bool = False
    pending: bool = False


# --------------------------------------------------------------------------- 打った文字の読み取り


def apply_backspaces(text: str) -> str:
    """バックスペース（DEL・BS）を当てる。改行は除く。"""
    chars: list[str] = []
    for char in text:
        if char in _BACKSPACE:
            if chars:
                chars.pop()
        elif char not in ("\r", "\n"):
            chars.append(char)
    return "".join(chars)


def is_plain_keys(keys: str) -> bool:
    """文字とバックスペースだけか（打った文字だけでコマンドが決まる）。"""
    return all(char in _BACKSPACE or not _CONTROL.match(char) for char in keys)


def expected_echo(keys: str) -> Expect:
    """打った文字（制御文字を含む）から、機器が返すはずの1行を真似て作る。

    文字・バックスペース・左右の矢印・Home・End・Delete・Ctrl+A/E/B/F は、1行の編集として真似る（``exact``）。
    Tab に着いたら、そこまでのカーソルの左側の文字を ``prefix`` にする。↑↓・Ctrl+R などは ``none``（文字では確かめられない）。
    """
    text: list[str] = []
    cursor = 0
    index = 0
    size = len(keys)
    while index < size:
        char = keys[index]
        index += 1
        if char == "\t":
            return Expect(EXPECT_PREFIX, "".join(text[:cursor]))
        if char in _BACKSPACE:
            if cursor:
                del text[cursor - 1]
                cursor -= 1
        elif char == "\x01":
            cursor = 0
        elif char == "\x05":
            cursor = len(text)
        elif char == "\x02":
            cursor = max(0, cursor - 1)
        elif char == "\x06":
            cursor = min(len(text), cursor + 1)
        elif char == "\x1b":
            move, index = _escape_move(keys, index)
            if move is None:
                return Expect(EXPECT_NONE)
            if move == "left":
                cursor = max(0, cursor - 1)
            elif move == "right":
                cursor = min(len(text), cursor + 1)
            elif move == "home":
                cursor = 0
            elif move == "end":
                cursor = len(text)
            elif move == "delete":
                if cursor < len(text):
                    del text[cursor]
        elif _CONTROL.match(char):
            return Expect(EXPECT_NONE)
        else:
            text.insert(cursor, char)
            cursor += 1
    return Expect(EXPECT_EXACT, "".join(text).strip())


def _escape_move(keys: str, index: int) -> tuple[str | None, int]:
    """ESC の直後（index）から1つのキーを読む。真似られるものは名前、そうでなければ None。"""
    if index >= len(keys):
        return None, index
    introducer = keys[index]
    index += 1
    if introducer == "O" and index < len(keys):
        final = keys[index]
        return {"C": "right", "D": "left", "H": "home", "F": "end"}.get(final), index + 1
    if introducer != "[":
        return None, index
    start = index
    while index < len(keys) and not (0x40 <= ord(keys[index]) <= 0x7E):
        index += 1
    if index >= len(keys):
        return None, index
    body, final = keys[start:index], keys[index]
    index += 1
    if final == "~":
        return {"1": "home", "7": "home", "4": "end", "8": "end", "3": "delete"}.get(body), index
    if body:
        return None, index  # 修飾つき（Ctrl+矢印など）は真似ない
    return {"C": "right", "D": "left", "H": "home", "F": "end"}.get(final), index


# --------------------------------------------------------------------------- 続きの行がある形・履歴の展開


def _strip_quoted(text: str) -> tuple[str, bool]:
    """引用符の中を空にした文字と、引用符が閉じていないか。"""
    out: list[str] = []
    quote = ""
    escaped = False
    for char in text:
        if escaped:
            escaped = False
            if not quote:
                out.append(" ")
            continue
        if char == "\\" and quote != "'":
            escaped = True
            continue
        if quote:
            if char == quote:
                quote = ""
            continue
        if char in "'\"":
            quote = char
            continue
        out.append(char)
    return "".join(out), bool(quote)


def needs_more(text: str) -> bool:
    """コマンドの行に、続きの行がある形か（行の終わりが ``\\``・``|``・``&&``・``||``、引用符が閉じていない、``for``・``while``・``if``・``case``・``{``・``(`` が閉じていない）。

    ``<<``（ヒアドキュメント）は呼ぶ側が終わりの行まで見る。
    """
    stripped = text.rstrip()
    trailing = len(stripped) - len(stripped.rstrip("\\"))
    if trailing % 2 == 1:
        return True
    bare, unclosed = _strip_quoted(text)
    if unclosed:
        return True
    tail = bare.rstrip()
    if tail.endswith(("|", "&&", "||")):
        return True
    if bare.count("(") > bare.count(")"):
        return True
    if bare.count("`") % 2 == 1:  # 閉じていない逆引用符
        return True
    spaced = re.sub(r"([;|&()\n])", r" \1 ", bare).replace("\n", " ; ")
    depth = 0
    previous = ""
    for word in spaced.split():
        if word in _OPENERS and previous in _COMMAND_START:
            depth += 1
        elif word in ("fi", "done", "esac") and previous in _COMMAND_START:
            depth -= 1
        elif word == "{":  # f() {・function f {・{ のどれでも、単独の { は閉じるまで続く
            depth += 1
        elif word == "}":
            depth -= 1
        previous = word
    return depth > 0


def heredoc_delimiter(text: str) -> tuple[str, bool] | None:
    """``<<``（ヒアドキュメント。``<<<`` は除く）があれば、（終わりの行の文字, ``<<-`` か）。文字を読み取れないときは空の文字を返す。なければ None。"""
    bare, _unclosed = _strip_quoted(text)
    if _HEREDOC_MARK.search(bare) is None:
        return None
    match = _HEREDOC.search(text)
    if match is None:
        return "", False
    word = next((group for group in match.group(2, 3, 4) if group is not None), "")
    return word, bool(match.group(1))


def has_history_expansion(text: str) -> bool:
    """履歴の展開（``!!``・``!cat``・行頭の ``^``）があるか。多めに見つける（単一引用符の中でも当てる）。"""
    return text.lstrip().startswith("^") or _HISTORY_EXPANSION.search(text) is not None


# --------------------------------------------------------------------------- 組み立て


class _Machine:
    def __init__(self, *, pending_before: bool) -> None:
        self.out: list[TypedLine] = []
        self.keys: list[str] = []  # 今の1行（物理の行）の打った文字
        self.dirty = pending_before  # 今の行が、確かめられない（前から打ちかけ・AI の送信が間に入った）
        self.human = pending_before  # 今の行に、人の文字が入っているか
        self.joined: list[str] = []  # つないでいる途中の行（plain の文字）。続きの行がある形の間だけ
        self.joined_unsure = False
        self.delimiter: str | None = None  # ヒアドキュメントの終わりの行

    def reset_line(self) -> None:
        self.keys = []
        self.dirty = False
        self.human = False

    def reset_all(self) -> None:
        self.reset_line()
        self._finish()

    @property
    def pending(self) -> bool:
        return bool(self.keys) or bool(self.joined)

    def feed(self, text: str, *, human: bool) -> None:
        previous = ""
        for char in text:
            if char == "\n" and previous == "\r":
                previous = char
                continue
            previous = char
            if char in ("\r", "\n"):
                self._end_line()
            elif char == "\x03":
                self.reset_all()
            else:
                self.keys.append(char)
                if human:
                    self.human = True

    def _end_line(self) -> None:
        keys = "".join(self.keys)
        dirty, had_human = self.dirty, self.human
        self.reset_line()
        in_logical = bool(self.joined)
        if not in_logical and ((not keys.strip() and not dirty) or (not had_human and not dirty)):
            return  # 空の Enter・AI だけが打った行（人のコマンドではない）
        if "\x0f" in keys or "\x18" in keys:  # Ctrl+O（行を実行して次を呼ぶ）・Ctrl+X（エディタで書いて実行する）
            self._emit_unsure()
            return
        if not is_plain_keys(keys):
            if in_logical or dirty:
                self._emit_unsure()
            else:
                self.out.append(TypedLine(KIND_ECHO, keys=keys, expect=expected_echo(keys)))
            return
        self._add(apply_backspaces(keys).strip(), dirty)

    def _add(self, text: str, dirty: bool) -> None:
        """plain の行を、つないでいる途中の行に足す。続きが要らなければ1件にする。"""
        if dirty:
            self.joined_unsure = True
        self.joined.append(text)
        if self.delimiter is not None:  # ヒアドキュメントの本文
            if text == self.delimiter or len(self.joined) > MAX_JOINED_LINES:
                self._emit_unsure()
            return
        whole = "\n".join(self.joined)
        found = heredoc_delimiter(whole)
        if found is not None:
            if not found[0]:
                self._emit_unsure()
            else:
                self.delimiter = found[0]
            return
        if needs_more(whole) and len(self.joined) <= MAX_JOINED_LINES:
            return
        unsure = self.joined_unsure or len(self.joined) > 1 or has_history_expansion(whole) or not whole.strip()
        self._finish()
        if unsure:
            self.out.append(TypedLine(KIND_UNSURE))
        else:
            self.out.append(TypedLine(KIND_PLAIN, command=whole.strip()))

    def _emit_unsure(self) -> None:
        self._finish()
        self.out.append(TypedLine(KIND_UNSURE))

    def _finish(self) -> None:
        self.joined = []
        self.joined_unsure = False
        self.delimiter = None


def assemble(events_text: str, *, pending_before: bool = False) -> Assembled:
    """操作記録（②）の足された分から、人が打った1行の並びを順に取る。

    pending_before は、人の番が始まる前から打ちかけの文字があったか（真なら、最初の1行は確かめられない）。
    最後に改行がまだの文字が残っていれば、確かめられない1行として最後に足す（``pending`` も真）。
    """
    machine = _Machine(pending_before=pending_before)
    broken = False
    for raw in events_text.splitlines():
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        kind = row.get("kind")
        by = row.get("by")
        if kind in _NOT_CONTINUOUS_KINDS:
            broken = True
        elif kind in (records.KIND_PASSWORD_INPUT, records.KIND_LOGIN_SEND):
            if kind == records.KIND_PASSWORD_INPUT and by not in _HUMAN_SENDERS:
                continue
            machine.reset_all()
            if kind == records.KIND_PASSWORD_INPUT:
                machine.out.append(TypedLine(KIND_PASSWORD))
        elif kind == records.KIND_SEND and isinstance(row.get("text"), str):
            if by in _HUMAN_SENDERS:
                machine.feed(row["text"], human=True)
            elif by == records.BY_AI:
                if machine.pending:
                    machine.dirty = True  # 人の打ちかけの行に、AI の送信が入った
                machine.feed(row["text"], human=False)
                if machine.keys:
                    machine.dirty = True
    pending = machine.pending
    if pending:
        machine.out.append(TypedLine(KIND_UNSURE, unfinished=True))
    return Assembled(tuple(machine.out), broken, pending)


__all__ = [
    "EXPECT_EXACT",
    "EXPECT_NONE",
    "EXPECT_PREFIX",
    "KIND_ECHO",
    "KIND_PASSWORD",
    "KIND_PLAIN",
    "KIND_UNSURE",
    "Assembled",
    "Expect",
    "TypedLine",
    "apply_backspaces",
    "assemble",
    "expected_echo",
    "has_history_expansion",
    "needs_more",
]
