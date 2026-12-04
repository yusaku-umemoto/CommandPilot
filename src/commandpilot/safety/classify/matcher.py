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


def _known_multi(entry: Entry) -> frozenset[str]:
    """項目に書かれた、``-`` 1つで始まる2文字以上のオプション（``-br``・``-exec``）。まとめ書きとは読まない。"""
    patterns = [*entry.value_options, *entry.with_any, *entry.without, *(entry.only_options or ()), *(p for group in entry.unless_all for p in group)]
    singles = {p for p in patterns if p.startswith("-") and not p.startswith("--") and len(p) > 2 and not p.endswith("*")}
    # 長いオプションの名前そのもの（--report）が、別の値を取るオプション（--report-cycles）の縮めた形として読まれないように
    exact_long = {p for p in [*entry.with_any, *entry.without, *(entry.only_options or ()), *(p for group in entry.unless_all for p in group)]
                  if p.startswith("--") and not p.endswith("*")}
    return frozenset(singles | exact_long)


def split_args(args: tuple[str, ...], value_options: tuple[str, ...], known_multi: frozenset[str] = frozenset()) -> tuple[list[str], list[str]]:
    """引数を、オプションの語と位置引数に分ける。値を取るオプションの値は、どちらにも入れない。"""
    singles = {opt[1] for opt in value_options if len(opt) == 2 and opt.startswith("-") and not opt.startswith("--")}
    others = {opt for opt in value_options if not (len(opt) == 2 and not opt.startswith("--"))}
    options: list[str] = []
    positionals: list[str] = []
    index = 0
    end_of_options = False
    while index < len(args):
        arg = args[index]
        index += 1
        if end_of_options or arg == "-" or not arg.startswith("-"):
            positionals.append(arg)
            continue
        if arg == "--":
            end_of_options = True
            continue
        options.append(arg)
        takes_value = False
        if arg in others:
            takes_value = True
        elif arg.startswith("--"):
            # 縮めた形（--out）も値を取る（値が次の語に離れているとき。= でつないだ形は値を含んでいる）
            takes_value = "=" not in arg and arg not in known_multi and any(_abbreviation(arg, option) for option in others if option.startswith("--"))
        elif arg not in known_multi:
            for position, char in enumerate(arg[1:], start=1):
                if char in singles:
                    takes_value = position == len(arg) - 1
                    break
        if takes_value:
            index += 1
    return options, positionals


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


def entry_matches(entry: Entry, name: str, args: tuple[str, ...], context: CheckContext) -> bool:
    """項目が、コマンド名 ``name``（パスを外したもの）と引数 ``args`` に当たるか。``when`` は見ない（管理の経路の判定の側が見る）。"""
    if not any(fnmatchcase(name, command) for command in entry.commands):
        return False
    options, positionals = split_args(args, entry.value_options, _known_multi(entry))
    rest = positionals
    if entry.subcommands:
        for sequence in entry.subcommands:
            consumed = _match_sequence(sequence, positionals)
            if consumed is not None:
                rest = positionals[consumed:]
                break
        else:
            return False
    if entry.with_any and not any(option_matches(opt, pattern, True) for opt in options for pattern in entry.with_any):
        return False
    # 外す条件は、読み取り・危険・変更の項目では縮めた形も外す（厳しい側）。印の項目では、縮めた形で印が消えないように、そのままの形だけ
    if entry.without and any(option_matches(opt, pattern, not entry.section.startswith("marks")) for opt in options for pattern in entry.without):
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
