"""一覧の1項目が、1つのコマンド（名前と引数）に当たるかを見る（ADR-0014 決定2。REQ-36）。

項目の形は「コマンド名＋許すサブコマンド＋外すオプション＋条件」。照らすのは、コマンド名・サブコマンドの位置の語・オプションの語・
位置引数の形だけで、**引数の中の文字列には当てない**。

オプションの形の書き方（一覧のデータで使う）：
- ``-x``（1文字）は、まとめ書き（``-rf``）の中にあれば当たる
- ``-exec`` のように ``-`` の後ろに2文字以上なら、その語そのものに当たる
- ``--long`` は、その語そのものか ``--long=…`` に当たる
- 末尾の ``*`` は前方一致（``--vacuum*``・``-fprint*``）

サブコマンドの形：語を空白で区切り、``|`` で言い換え、末尾の語が ``?`` で終わればその語は省略できる（省略は「その位置に語が無いとき」だけ。
別の語があれば当たらない）。語には ``*`` が使える。

サブコマンドの前のオプション（2026-12-09 のバグ調査の直し）：一覧に無いオプションは、値を取るかどうかが分からない
（``systemctl --reboot-argument status reboot`` の本当のサブコマンドは ``reboot``）。そこで、照らし方を3つに分ける：
- ``read``（読み取り・パイプの右に許す道具）：サブコマンドのある項目で、サブコマンドより前に、項目に書かれていないオプション
  （``value_options``・``flags``・``with_any``・``without``・``only_options``・``unless_all`` のどれでもないもの）があれば当てない
- ``strict``（危険・印・中身の見えない実行・分類不明の上書き。既定）：サブコマンドより前の知らないオプションが次の語を値として取る読み方も試し、
  どれかの読み方で当たれば当てる
- ``plain``（変更）：今までどおり、知らないオプションは値を取らないとみなす（変更に当てないと「分類不明」より軽くならないよう、広げも狭めもしない）

``find`` は ``--`` の後ろも式として読む（``find -- . -delete`` は消す）ので、``find`` では ``--`` をオプションの終わりとみなさない。
"""

from __future__ import annotations

from dataclasses import dataclass
from fnmatch import fnmatchcase

from commandpilot.safety.classify.checks import CHECKS, CheckContext


@dataclass(frozen=True)
class SubWord:
    alternatives: tuple[str, ...]
    optional: bool = False


@dataclass(frozen=True)
class Entry:
    """一覧の1項目。``source``・``section``・``index`` は理由と誤りの場所に使う。"""

    commands: tuple[str, ...]
    subcommands: tuple[tuple[SubWord, ...], ...] = ()  # どれかの並びに当たればよい
    value_options: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()  # 値を取らないと分かっているオプション（サブコマンドの前に置いてよい。読み取りの照らし方で使う）
    with_any: tuple[str, ...] = ()
    without: tuple[str, ...] = ()
    unless_all: tuple[tuple[str, ...], ...] = ()
    only_options: tuple[str, ...] | None = None
    args_any: tuple[str, ...] = ()
    args_all: tuple[str, ...] = ()
    args_none: tuple[str, ...] = ()
    max_args: int | None = None
    min_args: int | None = None
    check: str | None = None
    note: str = ""
    examples: tuple[tuple[str, str], ...] = ()
    when: str = "always"
    source: str = ""
    section: str = ""
    index: int = 0
    ident: str = ""  # 項目の識別子（REQ-84。読み込むときに、ファイル・区分・項目の中身から作る）
    override_note: str = ""  # 利用者の上書きで区分が変わった項目の、「変更→参照系」の形の文（理由に足す。REQ-84）

    @property
    def label(self) -> str:
        return "・".join(self.commands)

    @property
    def item(self) -> str:
        text = self.label
        if self.subcommands:
            text += " " + " / ".join(" ".join("|".join(w.alternatives) + ("?" if w.optional else "") for w in seq) for seq in self.subcommands)
        return text


def parse_subcommand(text: str) -> tuple[SubWord, ...]:
    """``address|addr|a show|list|get?`` のような形を読む。"""
    words = text.split()
    result = []
    for position, word in enumerate(words):
        optional = word.endswith("?") and position == len(words) - 1
        body = word[:-1] if optional else word
        alternatives = tuple(part for part in body.split("|"))
        result.append(SubWord(alternatives, optional))
    return tuple(result)


def _abbreviation(word: str, base: str) -> bool:
    """``--out=x`` や ``--out`` が、``--output`` を頭だけに縮めた形か（GNU のコマンドは長いオプションを頭だけに縮めても受け付ける）。

    語の ``=`` より前の部分が3文字以上（``--`` の後ろが1文字以上）で、``base`` の頭に当たれば縮めた形とみなす。
    """
    if not (word.startswith("--") and base.startswith("--")):
        return False
    stem = word.split("=", 1)[0]
    return len(stem) >= 3 and base.startswith(stem)


def option_matches(word: str, pattern: str, abbreviate: bool = False) -> bool:
    """オプションの語が、形に当たるか（モジュールの説明のとおり）。

    ``abbreviate`` が真なら、長いオプションを頭だけに縮めた形（``--rec`` は ``--recursive``）も当たったとみなす。
    厳しくする側（外す・危険・印を付ける）に倒すために、``with_any`` と、読み取り・危険・変更の ``without`` で真にする。
    ``=-b`` のように ``=`` で始めた形は、その語そのものだけに当たる（``-br`` の中の ``b`` に当てないため）。
    """
    if pattern.startswith("="):
        return word == pattern[1:]
    if pattern.endswith("*"):
        return word.startswith(pattern[:-1]) or (abbreviate and _abbreviation(word, pattern[:-1]))
    if pattern.startswith("--"):
        return word == pattern or word.startswith(pattern + "=") or (abbreviate and _abbreviation(word, pattern))
    if len(pattern) == 2:
        return word.startswith("-") and not word.startswith("--") and pattern[1] in word[1:]
    return word == pattern


def _known_patterns(entry: Entry) -> list[str]:
    """項目に書かれたオプションの形の全部（値を取るもの・値を取らないもの・条件に使うもの）。"""
    return [*entry.value_options, *entry.flags, *entry.with_any, *entry.without, *(entry.only_options or ()), *(p for group in entry.unless_all for p in group)]


def _known_multi(entry: Entry) -> frozenset[str]:
    """項目に書かれた、``-`` 1つで始まる2文字以上のオプション（``-br``・``-exec``）。まとめ書きとは読まない。"""
    patterns = _known_patterns(entry)
    singles = {p for p in patterns if p.startswith("-") and not p.startswith("--") and len(p) > 2 and not p.endswith("*")}
    # 長いオプションの名前そのもの（--report）が、別の値を取るオプション（--report-cycles）の縮めた形として読まれないように
    exact_long = {p for p in [*entry.flags, *entry.with_any, *entry.without, *(entry.only_options or ()), *(p for group in entry.unless_all for p in group)]
                  if p.startswith("--") and not p.endswith("*")}
    return frozenset(singles | exact_long)


# ``--`` をオプションの終わりとみなさないコマンド（``find -- . -delete`` の ``-delete`` も式として動く）
NO_END_OF_OPTIONS = frozenset({"find"})


def _scan(args: tuple[str, ...], value_options: tuple[str, ...], known_multi: frozenset[str], end_marker: bool = True) -> list[tuple[str, int]]:
    """引数を1語ずつ「オプション（``opt``）・位置引数（``pos``）・値（``value``）・``--``（``end``）」に分ける。(種類, 引数の中の位置) の並び。"""
    singles = {opt[1] for opt in value_options if len(opt) == 2 and opt.startswith("-") and not opt.startswith("--")}
    others = {opt for opt in value_options if not (len(opt) == 2 and not opt.startswith("--"))}
    result: list[tuple[str, int]] = []
    index = 0
    end_of_options = False
    while index < len(args):
        arg = args[index]
        position = index
        index += 1
        if end_of_options or arg == "-" or not arg.startswith("-"):
            result.append(("pos", position))
            continue
        if arg == "--":
            if end_marker:
                end_of_options = True
                result.append(("end", position))
            else:
                result.append(("pos", position))
            continue
        result.append(("opt", position))
        takes_value = False
        if arg in others:
            takes_value = True
        elif arg.startswith("--"):
            # 縮めた形（--out）も値を取る（値が次の語に離れているとき。= でつないだ形は値を含んでいる）
            takes_value = "=" not in arg and arg not in known_multi and any(_abbreviation(arg, option) for option in others if option.startswith("--"))
        elif arg not in known_multi:
            for offset, char in enumerate(arg[1:], start=1):
                if char in singles:
                    takes_value = offset == len(arg) - 1
                    break
        if takes_value and index < len(args):
            result.append(("value", index))
            index += 1
    return result


def split_args(args: tuple[str, ...], value_options: tuple[str, ...], known_multi: frozenset[str] = frozenset(), *,
               end_marker: bool = True) -> tuple[list[str], list[str]]:
    """引数を、オプションの語と位置引数に分ける。値を取るオプションの値は、どちらにも入れない。

    ``end_marker`` が偽なら、``--`` をオプションの終わりとみなさず、ただの位置引数にする（``find``）。"""
    options: list[str] = []
    positionals: list[str] = []
    for kind, position in _scan(args, value_options, known_multi, end_marker):
        if kind == "opt":
            options.append(args[position])
        elif kind == "pos":
            positionals.append(args[position])
    return options, positionals


def _known_option(word: str, entry: Entry, known_multi: frozenset[str]) -> bool:
    """オプションの語が、項目に書かれたオプション（値を取る・取らない・条件に使う）だけでできているか。縮めた形は知らないものとみなす。"""
    patterns = _known_patterns(entry)
    if word.startswith("--"):
        return any(option_matches(word, pattern) for pattern in patterns if pattern.startswith(("--", "=--")))
    if word in known_multi or any(option_matches(word, pattern) for pattern in patterns if len(pattern) > 2 and not pattern.startswith(("--", "=--"))):
        return True
    value_singles = {p[1] for p in entry.value_options if len(p) == 2 and p.startswith("-")}
    known_singles = {p[1] for p in patterns if len(p) == 2 and p.startswith("-")} | {p[2] for p in patterns if len(p) == 3 and p.startswith("=-")}
    for char in word[1:]:
        if char in value_singles:
            return True  # 残りはその値
        if char not in known_singles:
            return False
    return True


def _leading_unknown(args: tuple[str, ...], scanned: list[tuple[str, int]], entry: Entry, known_multi: frozenset[str]) -> bool:
    """最初の位置引数より前に、項目に書かれていないオプションがあるか。"""
    for kind, position in scanned:
        if kind in ("pos", "end"):
            return False
        if kind == "opt" and not _known_option(args[position], entry, known_multi):
            return True
    return False


def _readings(args: tuple[str, ...], entry: Entry, known_multi: frozenset[str], end_marker: bool) -> list[tuple[list[str], list[str]]]:
    """厳しい側（strict）の読み方の並び（オプション, 位置引数）。最初は今までの読み方。

    サブコマンドより前の知らないオプションのすぐ後ろの語は、そのオプションの値かもしれない。その語を値とみた読み方（サブコマンドが後ろへずれる）も足す。
    """
    scanned = _scan(args, entry.value_options, known_multi, end_marker)
    base = split_args(args, entry.value_options, known_multi, end_marker=end_marker)
    readings = [base]
    leading: list[str] = []
    for number, (kind, position) in enumerate(scanned):
        if kind == "end":
            break
        if kind == "opt":
            leading.append(args[position])
            continue
        if kind != "pos":
            continue
        previous = scanned[number - 1] if number > 0 else None
        if previous is None or previous[0] != "opt" or _known_option(args[previous[1]], entry, known_multi) or "=" in args[previous[1]]:
            break
        # この位置引数は、すぐ前の知らないオプションの値かもしれない：値とみて、後ろから読み直す
        rest = args[position + 1 :]
        options, positionals = split_args(rest, entry.value_options, known_multi, end_marker=end_marker)
        readings.append(([*leading, *options], positionals))
    return readings


def _covered(option: str, patterns: tuple[str, ...]) -> bool:
    if option.startswith("--") or len(option) == 1:
        return any(option_matches(option, pattern) for pattern in patterns)
    # -xyz のまとめ書きは、1文字ずつ全部が許されているとき。2文字以上の形（-br・-exec）は、その語そのもの
    if any(len(p) != 2 and option_matches(option, p) for p in patterns if not p.startswith("--")):
        return True
    allowed = {p[1] for p in patterns if len(p) == 2 and p.startswith("-") and not p.startswith("--")}
    return all(char in allowed for char in option[1:])


def _word_matches(word: str, alternative: str) -> bool:
    """サブコマンドの語が、言い換えの1つに当たるか。末尾が ``~`` なら、その語の頭だけに縮めた形（``del~`` は d・de・del・dele…）も当たる
    （iproute2 や nmcli は動詞・対象を頭の一致で受け付ける。厳しくする側の項目（危険・印）だけで使う）。"""
    if alternative.endswith("~"):
        return bool(word) and alternative[:-1].startswith(word)
    return fnmatchcase(word, alternative)


def _match_sequence(sequence: tuple[SubWord, ...], positionals: list[str]) -> int | None:
    consumed = 0
    for position, word in enumerate(sequence):
        if position >= len(positionals):
            if word.optional:
                break
            return None
        if not any(_word_matches(positionals[position], alternative) for alternative in word.alternatives):
            return None
        consumed += 1
    return consumed


def entry_positionals(entry: Entry, args: tuple[str, ...]) -> list[str]:
    """項目の値を取るオプションで、引数から位置引数（オプションでない引数）だけを取り出す。"""
    return split_args(args, entry.value_options, _known_multi(entry))[1]


MODES = ("strict", "read", "plain")


def entry_matches(entry: Entry, name: str, args: tuple[str, ...], context: CheckContext, mode: str = "strict") -> bool:
    """項目が、コマンド名 ``name``（パスを外したもの）と引数 ``args`` に当たるか。``when`` は見ない（管理の経路の判定の側が見る）。

    ``mode`` はモジュールの説明の3つ（``strict``・``read``・``plain``）。
    """
    if not any(fnmatchcase(name, command) for command in entry.commands):
        return False
    known_multi = _known_multi(entry)
    end_marker = name not in NO_END_OF_OPTIONS
    if entry.subcommands and mode == "read":
        if _leading_unknown(args, _scan(args, entry.value_options, known_multi, end_marker), entry, known_multi):
            return False
    if entry.subcommands and mode == "strict":
        readings = _readings(args, entry, known_multi, end_marker)
    else:
        readings = [split_args(args, entry.value_options, known_multi, end_marker=end_marker)]
    return any(_reading_matches(entry, options, positionals, args, context) for options, positionals in readings)


def _reading_matches(entry: Entry, options: list[str], positionals: list[str], args: tuple[str, ...], context: CheckContext) -> bool:
    rest = positionals
    if entry.subcommands:
        for sequence in entry.subcommands:
            consumed = _match_sequence(sequence, positionals)
            if consumed is not None:
                rest = positionals[consumed:]
                break
        else:
            return False
    # 項目に書かれた長いオプションの名前そのもの（--output）は、別の長いオプション（--output-directory）を縮めた形とは読まない
    # （GNU の getopt_long も、名前がそのまま一致するものを先に採る）
    exact = {p for p in _known_patterns(entry) if p.startswith("--") and not p.endswith("*")}

    def short_ok(opt: str) -> bool:
        return opt.split("=", 1)[0] not in exact

    if entry.with_any and not any(option_matches(opt, pattern, short_ok(opt)) for opt in options for pattern in entry.with_any):
        return False
    # 外す条件は、読み取り・危険・変更の項目では縮めた形も外す（厳しい側）。印の項目では、縮めた形で印が消えないように、そのままの形だけ
    marks = entry.section.startswith("marks")
    if entry.without and any(option_matches(opt, pattern, not marks and short_ok(opt)) for opt in options for pattern in entry.without):
        return False
    if entry.unless_all:
        satisfied = all(any(option_matches(opt, pattern) for opt in options for pattern in group) for group in entry.unless_all)
        if satisfied:
            return False
    if entry.only_options is not None and not all(_covered(opt, entry.only_options) for opt in options):
        return False
    if entry.args_any and not any(fnmatchcase(arg, pattern) for arg in rest for pattern in entry.args_any):
        return False
    if entry.args_all and not all(any(fnmatchcase(arg, pattern) for arg in rest) for pattern in entry.args_all):
        return False
    if entry.args_none and any(fnmatchcase(arg, pattern) for arg in rest for pattern in entry.args_none):
        return False
    if entry.max_args is not None and len(rest) > entry.max_args:
        return False
    if entry.min_args is not None and len(rest) < entry.min_args:
        return False
    if entry.check is not None and not CHECKS[entry.check](args, context):
        return False
    return True
