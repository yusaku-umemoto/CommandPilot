"""1行のコマンドを、部分・パイプの段・語・リダイレクト・置き換えに分ける（ADR-0014 決定1・2）。

引用符を1文字ずつ追って、引用符の外にあるシェルの記号（``;`` ``&&`` ``||`` ``&`` ``|`` ``>`` ``<`` ``$( )`` バッククォート）を見つける。
語の引用符の外し方は POSIX の規則（shlex と同じ。閉じていない引用符・行末の ``\\`` は語に分けられないので「わからない」）。
**引用符の中は記号ではない**（``awk '$3 > 5' f`` の ``>`` は語の一部）。

見つけたものの扱い（読み取りにしてよいか）は classifier が決める。ここは分けるだけで、一覧は見ない。
次のものは「わからない」の理由（problems）にする：プロセス置換・ヒアドキュメント・``$'…'``・履歴の展開・コメント・
改行や制御文字・行末の ``\\``・``( )`` のサブシェル・``;;``・``;&``・引用符が閉じていない。

``${…}`` は ``\\``・引用符・入れ子の ``${``・``$( )``・バッククォートを追って閉じる位置を決め（最初の ``}`` では閉じない）、中の ``$( )`` と
バッククォートも置き換えとして拾う（UnisonPilot の REQ-242 の直し。2026-12-09）。二重引用符の中の ``${…}`` に ``'`` があるときは、読み方が決められない
（既定の bash と POSIX モードで違う）ので、語に分けるのをやめる（中断。粗く区切った語を見る決まりが当たる）。
引用符の外の ``${…}`` と ``$( )`` の中の ``$'…'`` は、``\\'`` を飛ばして閉じる ``'`` を探す。
引用符の外の ``${…}`` の中の ``<(`` ``>(``（プロセス置換。bash は右側を展開するときに中のコマンドを動かす）も、語に分けるのをやめる
（二重引用符の中の ``"${x:-<(cmd)}"`` は動かないので、今までどおり）。
引用符の外の ``$"…"`` は ``"…"`` と同じに読む（``$`` は捨てる）。

大きさの上限（2026-12-09 のバグ調査の直し）：行の長さ（``MAX_LINE_LENGTH`` 文字）・``$( )``・``${…}``・二重引用符の入れ子の深さ（``MAX_NESTING`` 段）・
``;`` などで分けた部分とパイプの段の数（``MAX_PARTS``）・1語の中の引用符の外の ``{`` の数（``BRACE_LIMIT``）。越えたら例外にせず、語に分けるのをやめる
（中断。「わからない」になり、粗く区切った語を見る決まりが当たる）。
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass

_BREAK = set(" \t;&|<>()")
_NAME_START = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789@*#?$!-")
_BANG_OK_AFTER = set(" \t=(")
BRACE_LIMIT = 64
MAX_LINE_LENGTH = 8192  # 1行の文字の数の上限
MAX_NESTING = 32  # $( )・${…}・二重引用符の入れ子の深さの上限
MAX_PARTS = 256  # ;・&&・||・& で分けた部分と、| でつないだ段の数の合計の上限


class _BraceTooLarge(Exception):
    """ブレース展開の結果が上限を超える・展開の形を読めない（展開しきれない。呼ぶ側は「わからない」にする）。"""


@dataclass(frozen=True)
class Word:
    """引用符を外した語。``has_glob`` は引用符の外にワイルドカード、``has_expansion`` は ``$`` の展開・置き換えがあること。"""

    text: str
    has_glob: bool = False
    has_expansion: bool = False


@dataclass(frozen=True)
class Redirect:
    """リダイレクト。``writes`` が真なら書き出す向き（``>`` ``>>`` ``>|`` ``&>`` ``>&``）。

    ``raw_target`` は先の、行に書かれたままの文字（引用符・``\\``・ブレースを外す前。先が無ければ空）。
    ``spaced`` は記号と先の間に空白があったか。文字どおりの ``/dev/null`` だけを許すために使う。
    """

    op: str
    target: Word | None
    writes: bool
    raw_target: str = ""
    spaced: bool = False


@dataclass(frozen=True)
class Simple:
    """パイプの1段（語とリダイレクト）。"""

    words: tuple[Word, ...]
    redirects: tuple[Redirect, ...] = ()


@dataclass(frozen=True)
class Pipeline:
    """``|`` でつないだ段。"""

    stages: tuple[Simple, ...]


@dataclass(frozen=True)
class Parsed:
    """分けた結果。``pipelines`` は ``;`` ``&&`` ``||`` ``&`` で分けた部分。``aborted`` が真なら語に分けられていない。"""

    line: str
    pipelines: tuple[Pipeline, ...]
    background: bool
    substitutions: tuple[str, ...]  # ``$( )`` とバッククォートの中身（呼ぶ側が同じ規則で分類する）
    problems: tuple[str, ...]
    aborted: bool = False

    @property
    def loose_words(self) -> tuple[str, ...]:
        """語に分けられなかった行の、空白だけで区切った語（印を調べるためだけに使う）。"""
        return tuple(self.line.split())


def parse(line: str) -> Parsed:
    return _Scanner(line).run()


class _Scanner:
    def __init__(self, line: str) -> None:
        self.s = line
        self.n = len(line)
        self.i = 0
        self.problems: list[str] = []
        self.subs: list[str] = []
        self.pipelines: list[Pipeline] = []
        self.stages: list[Simple] = []
        self.words: list[Word] = []
        self.redirects: list[Redirect] = []
        self.background = False
        self.aborted = False
        self._glob = False
        self._expansion = False
        self._depth = 0  # 今の入れ子の深さ（$( )・${…}・二重引用符）
        self._parts = 0  # ここまでに分けた部分と段の数

    # ---- 結果 ----

    def problem(self, text: str) -> None:
        if text not in self.problems:
            self.problems.append(text)

    def abort(self, text: str) -> None:
        self.problem(text)
        self.aborted = True

    def result(self) -> Parsed:
        return Parsed(
            line=self.s,
            pipelines=tuple(self.pipelines),
            background=self.background,
            substitutions=tuple(self.subs),
            problems=tuple(self.problems),
            aborted=self.aborted,
        )

    def _enter(self) -> bool:
        """入れ子を1段深くする。上限を越えたら中断して偽を返す（呼んだ側は -1 などで抜ける）。"""
        self._depth += 1
        if self._depth > MAX_NESTING:
            self.abort(f"$( )・${{…}}・引用符の入れ子が {MAX_NESTING} 段を超えています")
            return False
        return True

    def end_simple(self) -> None:
        self._parts += 1
        if self._parts > MAX_PARTS:
            self.abort(f"区切り（; && || & |）で分けた部分が {MAX_PARTS} を超えています")
        self.stages.append(Simple(tuple(self.words), tuple(self.redirects)))
        self.words = []
        self.redirects = []

    def end_pipeline(self) -> None:
        self.end_simple()
        stages = self.stages
        self.stages = []
        if len(stages) > 1 and any(not stage.words and not stage.redirects for stage in stages):
            self.problem("パイプ（|）の前か後ろに何も無い部分があります")
        if len(stages) == 1 and not stages[0].words and not stages[0].redirects:
            return
        self.pipelines.append(Pipeline(tuple(stages)))

    # ---- 走査 ----

    def run(self) -> Parsed:
        s = self.s
        if self.n > MAX_LINE_LENGTH:
            self.abort(f"行が長すぎます（{MAX_LINE_LENGTH} 文字まで）")
            return self.result()
        if any((ord(ch) < 32 and ch != "\t") or ord(ch) == 0x7F for ch in s):
            self.abort("改行か制御文字を含みます")
            return self.result()
        if s.lstrip().startswith("^"):
            self.problem("行頭の ^ は履歴の置き換えです")
        try:
            shlex.split(s)  # 引用符の閉じ忘れ・行末の \ を、もう1つの目でも確かめる
        except ValueError:
            self.abort("引用符が閉じていないか、行末が \\ で、語に分けられません")
            return self.result()
        while self.i < self.n and not self.aborted:
            self._step()
        if not self.aborted:
            self.end_pipeline()
        return self.result()

    def _step(self) -> None:
        s, i = self.s, self.i
        c = s[i]
        nxt = s[i + 1 : i + 2]
        if c in " \t":
            self.i += 1
        elif c == "#":
            self.problem("語の頭の # はコメントです（どこまでがコメントかを行の外では決められません）")
            self.i = self.n
        elif c == ";":
            if nxt in (";", "&"):
                self.problem(";;・;&（case 文の区切り）を含みます")
                self.i += 2
            else:
                self.i += 1
            self.end_pipeline()
        elif c == "&":
            if nxt == "&":
                self.i += 2
                self.end_pipeline()
            elif nxt == ">":
                self._redirect(None, "&")
            else:
                self.background = True
                self.i += 1
                self.end_pipeline()
        elif c == "|":
            if nxt == "|":
                self.i += 2
                self.end_pipeline()
            else:
                self.i += 2 if nxt == "&" else 1
                self.end_simple()
        elif c in "<>":
            self._redirect(None, "")
        elif c in "()":
            self.problem("( ) のサブシェル・グループを含みます")
            self.i += 1
        else:
            word, plain_digits = self._read_word()
            if self.aborted:
                return
            if plain_digits and self.i < self.n and s[self.i] in "<>":
                self._redirect(word[0].text if word else None, "")
            else:
                self.words.extend(word)

    def _redirect(self, fd: str | None, lead: str) -> None:
        s = self.s
        i = self.i
        if lead == "&":  # &> と &>>
            op = "&>>" if s.startswith("&>>", i) else "&>"
            self.i = i + len(op)
            writes = True
        elif s[i] == ">":
            if s.startswith(">(", i):
                self.problem("プロセス置換（>( ）を含みます")
                self.i = i + 1
                return
            op = next(o for o in (">>", ">|", ">&", ">") if s.startswith(o, i))
            self.i = i + len(op)
            writes = True
        else:
            if s.startswith("<(", i):
                self.problem("プロセス置換（<( ）を含みます")
                self.i = i + 1
                return
            if s.startswith("<<", i) or s.startswith("<>", i):
                self.problem("ヒアドキュメント・ヒアストリング・<> を含みます")
                self.i = i + 2
                return
            op = "<&" if s.startswith("<&", i) else "<"
            self.i = i + len(op)
            writes = False
        after_op = self.i
        while self.i < self.n and s[self.i] in " \t":
            self.i += 1
        spaced = self.i > after_op
        target: Word | None = None
        raw_target = ""
        if self.i < self.n and s[self.i] not in _BREAK:
            word_start = self.i
            words, _ = self._read_word()
            if self.aborted:
                return
            target = words[0] if words else None
            raw_target = s[word_start : self.i]
        if target is None:
            self.problem("リダイレクトの先がありません")
        self.redirects.append(Redirect(op=(fd or "") + op, target=target, writes=writes, raw_target=raw_target, spaced=spaced))

    # ---- 語 ----

    def _read_word(self) -> tuple[list[Word], bool]:
        """語を1つ読む（ブレース展開で複数になる）。2つ目は、引用符なしの数字だけの語か。"""
        s = self.s
        chars: list[tuple[str, bool]] = []
        self._glob = False
        self._expansion = False
        while self.i < self.n:
            c = s[self.i]
            if c in _BREAK:
                break
            if c == "'":
                end = s.find("'", self.i + 1)
                if end < 0:
                    self.abort("引用符が閉じていません")
                    return [], False
                chars.extend((ch, True) for ch in s[self.i + 1 : end])
                self.i = end + 1
            elif c == '"':
                if not self._double_quoted(chars):
                    return [], False
            elif c == "\\":
                if self.i + 1 >= self.n:
                    self.abort("行末が \\ です")
                    return [], False
                chars.append((s[self.i + 1], True))
                self.i += 2
            elif c == "$":
                if not self._dollar(chars, quoted=False):
                    return [], False
            elif c == "`":
                if not self._backtick(chars):
                    return [], False
            else:
                if c == "!" and self._history_bang(self.i, in_double=False):
                    self.problem("! は履歴の展開になるおそれがあります")
                if c in "*?[":
                    self._glob = True
                chars.append((c, False))
                self.i += 1
        plain_digits = bool(chars) and all(ch.isdigit() and not quoted for ch, quoted in chars)
        words = []
        try:
            expansions = _expand_braces(chars)
        except _BraceTooLarge as exc:
            self.problem(str(exc) or f"ブレース展開が大きすぎます（{BRACE_LIMIT}語まで）。展開した結果が決められません")
            expansions = [chars]
        for expanded in expansions:
            text = "".join(ch for ch, _ in expanded)
            glob = self._glob and any(ch in "*?[" and not quoted for ch, quoted in expanded)
            words.append(Word(text=text, has_glob=glob, has_expansion=self._expansion))
        return words, plain_digits

    def _history_bang(self, index: int, *, in_double: bool) -> bool:
        after = self.s[index + 1 : index + 2]
        if after == "" or after in _BANG_OK_AFTER:
            return False
        return not (in_double and after == '"')

    def _double_quoted(self, chars: list[tuple[str, bool]]) -> bool:
        if not self._enter():
            return False
        try:
            return self._double_quoted_inner(chars)
        finally:
            self._depth -= 1

    def _double_quoted_inner(self, chars: list[tuple[str, bool]]) -> bool:
        s = self.s
        i = self.i + 1
        while i < self.n:
            c = s[i]
            if c == '"':
                self.i = i + 1
                return True
            if c == "\\":
                if i + 1 >= self.n:
                    break
                nxt = s[i + 1]
                if nxt in '$`"\\':
                    chars.append((nxt, True))
                else:
                    chars.append(("\\", True))
                    chars.append((nxt, True))
                i += 2
                continue
            if c == "$":
                self.i = i
                if not self._dollar(chars, quoted=True):
                    return False
                i = self.i
                continue
            if c == "`":
                self.i = i
                if not self._backtick(chars):
                    return False
                i = self.i
                continue
            if c == "!" and self._history_bang(i, in_double=True):
                self.problem("二重引用符の中の ! は履歴の展開になるおそれがあります")
            chars.append((c, True))
            i += 1
        self.abort("引用符が閉じていません")
        return False

    def _dollar(self, chars: list[tuple[str, bool]], *, quoted: bool) -> bool:
        s = self.s
        i = self.i
        nxt = s[i + 1 : i + 2]
        if nxt == "'" and not quoted:
            self.problem("$'…' を含みます")
            self.i = i + 1
            chars.append(("$", True))
            return True
        if nxt == "(":
            end = self._paren_end(i + 2)
            if end < 0:
                self.abort("$( が閉じていません")
                return False
            self.subs.append(s[i + 2 : end])
            chars.extend((ch, True) for ch in s[i : end + 1])
            self._expansion = True
            self.i = end + 1
            return True
        if nxt == "{":
            inner_subs: list[str] = []
            end = self._brace_end(i + 2, in_double=quoted, subs=inner_subs)
            if end < 0:
                if not self.aborted:  # ' で中断したときは、その理由が先に入っている
                    self.abort("${ が閉じていません")
                return False
            self.subs.extend(inner_subs)  # ${…} の中の $( ) とバッククォートも置き換え（呼ぶ側が分類する）
            chars.extend((ch, True) for ch in s[i : end + 1])
            self._expansion = True
            self.i = end + 1
            return True
        if nxt == '"' and not quoted:
            self.i = i + 1  # $"…" は "…" と同じに読む（$ は捨てる。続きは次の回で "…" として読む）
            return True
        if nxt != "" and nxt in _NAME_START:
            self._expansion = True
        chars.append(("$", True))
        self.i = i + 1
        return True

    def _backtick(self, chars: list[tuple[str, bool]]) -> bool:
        s = self.s
        i = self.i + 1
        while i < self.n:
            if s[i] == "\\":
                i += 2
                continue
            if s[i] == "`":
                inner = s[self.i + 1 : i].replace("\\`", "`")
                self.subs.append(inner)
                chars.extend((ch, True) for ch in s[self.i : i + 1])
                self._expansion = True
                self.i = i + 1
                return True
            i += 1
        self.abort("バッククォートが閉じていません")
        return False

    def _brace_end(self, start: int, *, in_double: bool, subs: list[str]) -> int:
        if not self._enter():
            return -1
        try:
            return self._brace_end_inner(start, in_double=in_double, subs=subs)
        finally:
            self._depth -= 1

    def _brace_end_inner(self, start: int, *, in_double: bool, subs: list[str]) -> int:
        """``${`` の中身の終わりの ``}`` の位置（``\\``・引用符・入れ子の ``${``・``$( )``・バッククォートを追う）。無ければ -1。

        中で見つけた ``$( )`` とバッククォートの中身を ``subs`` に足す（入れ子の ``${…}`` の中のものも）。
        ``in_double`` は、この ``${`` が二重引用符の中にあること。そこにある ``'`` は、シェルや POSIX モードかどうかで読み方が揺れる
        （既定の bash は単引用符を対にして引用する・``$'…'`` も解釈する。POSIX モードはふつうの文字）ので、語に分けるのをやめる
        （中断すれば、どの読み方でも見逃さない）。引用符の外の ``$'…'`` は ``\\'`` で単引用符そのものを入れられるので、``\\`` の次の 1 文字を飛ばして閉じる ``'`` を探す。
        """
        s = self.s
        i = start
        while i < self.n:
            c = s[i]
            if c == "\\":
                i += 2
                continue
            if c in "<>" and not in_double and s.startswith("(", i + 1):
                # 引用符の外の ${…:-<(cmd)} は、bash が右側を展開するときにプロセス置換として中のコマンドを動かす。
                # 括弧の数え方をここで決めずに済むよう、語に分けるのをやめる（二重引用符の中は動かないので、そのまま読む）
                self.abort(f"プロセス置換（{c}( ）を含みます")
                return -1
            if c == "$" and not in_double and s.startswith("$'", i):
                self.problem("$'…' を含みます")
                end = self._ansi_quote_end(i)
                if end < 0:
                    return -1
                i = end + 1
                continue
            if c == "'":
                if in_double:
                    self.abort("二重引用符の中の ${…} に ' があります（読み方が決められないので、語に分けません）")
                    return -1
                end = s.find("'", i + 1)
                if end < 0:
                    return -1
                i = end + 1
                continue
            if c == '"':
                i = self._skip_double(i, subs)
                if i < 0:
                    return -1
                continue
            if c == "`":
                end = self._backtick_end(i)
                if end < 0:
                    return -1
                subs.append(s[i + 1 : end].replace("\\`", "`"))
                i = end + 1
                continue
            if c == "$" and s.startswith("$(", i):
                end = self._paren_end(i + 2)
                if end < 0:
                    return -1
                subs.append(s[i + 2 : end])
                i = end + 1
                continue
            if c == "$" and s.startswith("${", i):
                end = self._brace_end(i + 2, in_double=in_double, subs=subs)
                if end < 0:
                    return -1
                i = end + 1
                continue
            if c == "}":
                return i
            i += 1
        return -1

    def _ansi_quote_end(self, start: int) -> int:
        """``$'…'`` の始まりの ``$``（start）に対する、閉じる ``'`` の位置（``\\`` の次の 1 文字は飛ばす）。無ければ -1。"""
        s = self.s
        end = start + 2
        while end < self.n and s[end] != "'":
            end += 2 if s[end] == "\\" else 1
        return end if end < self.n else -1

    def _backtick_end(self, start: int) -> int:
        """バッククォートの始まり（start）に対する、閉じるバッククォートの位置。無ければ -1。"""
        s = self.s
        end = start + 1
        while end < self.n and s[end] != "`":
            end += 2 if s[end] == "\\" else 1
        return end if end < self.n else -1

    def _paren_end(self, start: int) -> int:
        if not self._enter():
            return -1
        try:
            return self._paren_end_inner(start)
        finally:
            self._depth -= 1

    def _paren_end_inner(self, start: int) -> int:
        """``$(`` の中身の終わりの ``)`` の位置（入れ子と引用符を追う）。無ければ -1。"""
        s = self.s
        depth = 1
        i = start
        while i < self.n:
            c = s[i]
            if c == "\\":
                i += 2
                continue
            if c == "$" and s.startswith("$'", i):
                end = self._ansi_quote_end(i)
                if end < 0:
                    return -1
                i = end + 1
                continue
            if c == "'":
                end = s.find("'", i + 1)
                if end < 0:
                    return -1
                i = end + 1
                continue
            if c == '"':
                i = self._skip_double(i)
                if i < 0:
                    return -1
                continue
            if c == "`":
                end = self._backtick_end(i)
                if end < 0:
                    return -1
                i = end + 1
                continue
            if c == "$" and s.startswith("${", i):
                end = self._brace_end(i + 2, in_double=False, subs=[])
                if end < 0:
                    return -1
                i = end + 1
                continue
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    return i
            i += 1
        return -1

    def _skip_double(self, start: int, subs: list[str] | None = None) -> int:
        if not self._enter():
            return -1
        try:
            return self._skip_double_inner(start, subs)
        finally:
            self._depth -= 1

    def _skip_double_inner(self, start: int, subs: list[str] | None = None) -> int:
        """二重引用符の始まり（start）の次の位置から、閉じる引用符の次の位置を返す。無ければ -1。

        ``subs`` を渡すと、中の ``$( )``・バッククォート・``${…}`` の中の置き換えの中身をそこに足す。
        """
        s = self.s
        found: list[str] = subs if subs is not None else []
        i = start + 1
        while i < self.n:
            c = s[i]
            if c == "\\":
                i += 2
                continue
            if c == '"':
                return i + 1
            if c == "$" and s.startswith("$(", i):
                end = self._paren_end(i + 2)
                if end < 0:
                    return -1
                found.append(s[i + 2 : end])
                i = end + 1
                continue
            if c == "$" and s.startswith("${", i):
                end = self._brace_end(i + 2, in_double=True, subs=found)
                if end < 0:
                    return -1
                i = end + 1
                continue
            if c == "`":
                end = self._backtick_end(i)
                if end < 0:
                    return -1
                found.append(s[i + 1 : end].replace("\\`", "`"))
                i = end + 1
                continue
            i += 1
        return -1


# ---- ブレース展開（{a,b} と {1..3}。引用符の外のものだけ）----


def _match_brace(chars: list[tuple[str, bool]], start: int) -> int | None:
    depth = 0
    for index in range(start, len(chars)):
        ch, quoted = chars[index]
        if quoted:
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return index
    return None


def _split_commas(inner: list[tuple[str, bool]]) -> list[list[tuple[str, bool]]]:
    parts: list[list[tuple[str, bool]]] = [[]]
    depth = 0
    for ch, quoted in inner:
        if not quoted and ch == "{":
            depth += 1
        elif not quoted and ch == "}":
            depth -= 1
        if not quoted and ch == "," and depth == 0:
            parts.append([])
        else:
            parts[-1].append((ch, quoted))
    return parts


def _range_items(inner: list[tuple[str, bool]]) -> list[list[tuple[str, bool]]] | None:
    """{開始..終わり} と {開始..終わり..増やし幅}。範囲の形でなければ None（文字のまま）。

    範囲の形（.. でつないだ、点を含まない2〜3個の部分）なのに、展開できない（整数か1文字でない・増やし幅が整数でない）ときは、
    bash は文字のままか展開するかを、ここでは決められないので _BraceTooLarge（呼ぶ側は「わからない」にする）。
    """
    text = "".join(ch for ch, _ in inner)
    parts = text.split("..")
    if len(parts) not in (2, 3) or any("." in part for part in parts):
        return None
    first, second = parts[0], parts[1]
    step = 1
    if len(parts) == 3:
        if not parts[2].lstrip("-").isdigit():
            raise _BraceTooLarge("ブレース展開の増やし幅を読めません")
        step = abs(int(parts[2])) or 1
    items: list[str]
    if first.lstrip("-").isdigit() and second.lstrip("-").isdigit():
        low, high = int(first), int(second)
        if abs(high - low) // step >= BRACE_LIMIT:
            raise _BraceTooLarge
        direction = 1 if high >= low else -1
        items = [str(value) for value in range(low, high + direction, direction * step)]
    elif len(first) == 1 and len(second) == 1 and first.isalpha() and second.isalpha():
        low, high = ord(first), ord(second)
        direction = 1 if high >= low else -1
        items = [chr(value) for value in range(low, high + direction, direction * step)]
    else:
        raise _BraceTooLarge("ブレース展開の並び（..）を読めません")
    return [[(ch, True) for ch in item] for item in items]


def _expand_from(chars: list[tuple[str, bool]], start: int) -> list[list[tuple[str, bool]]]:
    index = start
    while index < len(chars):
        ch, quoted = chars[index]
        if ch == "{" and not quoted:
            end = _match_brace(chars, index)
            if end is not None:
                inner = chars[index + 1 : end]
                parts = _split_commas(inner)
                items = parts if len(parts) > 1 else _range_items(inner)
                if items:
                    out: list[list[tuple[str, bool]]] = []
                    for item in items:
                        out.extend(_expand_from(chars[:index] + item + chars[end + 1 :], index))
                        if len(out) > BRACE_LIMIT:
                            raise _BraceTooLarge
                    return out
        index += 1
    return [chars]


def _expand_braces(chars: list[tuple[str, bool]]) -> list[list[tuple[str, bool]]]:
    opens = sum(1 for ch, quoted in chars if ch == "{" and not quoted)
    if not opens:
        return [chars]
    if opens > BRACE_LIMIT:  # 1つずつ閉じる位置を探すと、{ の数の2乗の手間がかかる
        raise _BraceTooLarge(f"引用符の外の {{ が多すぎます（{BRACE_LIMIT} 個まで）。展開した結果が決められません")
    expanded = _expand_from(chars, 0)
    if len(expanded) > BRACE_LIMIT:
        raise _BraceTooLarge
    return expanded
