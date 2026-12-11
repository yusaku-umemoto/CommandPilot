"""分類の一覧（YAML）を読んで、形を確かめる（ADR-0014 決定5。REQ-36）。

- 既定の一覧は製品の中の ``safety/rules/common.yaml``（共通）と ``linux.yaml``（Linux）。読むのは PyYAML の ``safe_load`` だけ。
  形の違い・知らない項目があれば起動時の誤り（``RuleFormatError``）にする。黙って無視しない
- 機種 ``cisco-ios``（REQ-47）は専用の形の ``cisco-ios.yaml``（項目は ``{words: 語の並び, note: 説明}``）を読み、``Rules.network`` に入れる
  （照らすのは ``network.py``）。利用者の追加 ``user-rules/cisco-ios.yaml`` は danger・opaque・marks だけ（厳しくする向き）。``user-rules/common.yaml`` も読む
  - ``marks.external_send`` は、既定の一覧では ``url_schemes`` と ``words``（語の並びで外への送信の印を付ける。REQ-50。項目は ``words``・``note`` だけ）、
    利用者の追加では ``url_schemes`` だけ（``words`` は具体的な文で断る）
- 利用者の追加は設定の置き場所の ``user-rules/common.yaml``・``user-rules/linux.yaml``（無ければ何もしない）。足せるのは**厳しくする向きだけ**
  （危険・外への送信・秘密ファイル・接続が切れるおそれ・終わらない）。読み取りへ足す項目、既定の項目を消す・弱める項目は断る。
  誤りがあれば、そのファイルだけを使わない（既定の一覧は効いたまま）。誤りは ``UserRuleError`` にして、``Rules.user_errors`` で返す
- ``yaml`` はここで、読み込むときにだけ import する（入っていなくても、この部品を import するだけでは失敗しない）

YAML 1.1 では、引用符の無い ``yes``・``no``・``on``・``off`` が真偽値に読まれる。コマンドの ``yes`` は ``"yes"`` と引用符で書く
（真偽値や数は「文字列でない値」の誤りになる）。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from commandpilot.safety.classify.checks import CHECKS
from commandpilot.safety.classify.matcher import Entry, parse_subcommand
from commandpilot.safety.classify.network import NetItem, NetworkRules
from commandpilot.safety.classify.types import UserRuleError
from commandpilot.safety.classify.wrappers import OPAQUE_PREFIX_NAMES

RULES_DIR = Path(__file__).resolve().parent.parent / "rules"
SUPPORTED_OS = ("linux", "cisco-ios")
NETWORK_OS = ("cisco-ios",)  # ネットワーク機器の機種（専用の形の一覧 <機種>.yaml を network.py で照らす。REQ-47）
NET_ITEM_KEYS = frozenset({"words", "note", "example", "except_session", "outside_config_only"})
READ_WORDS_SECTION = "unisonpilot_read.words"  # cisco-ios.yaml の参照系の語の区分の名前（項目の識別子の材料。REQ-84）
USER_RULES_NAME = "user-rules"
MAX_USER_FILE_BYTES = 512 * 1024
VERSION = 1

ENTRY_KEYS = frozenset(
    {"command", "subcommand", "value_options", "flags", "with_any", "without", "unless_all", "only_options", "args_any", "args_all", "args_none",
     "max_args", "min_args", "check", "note", "example", "when"}
)
WHEN_VALUES = ("always", "touches_management")
# 既定の項目を消す・弱める・置き換えることを表す名前（利用者の追加では、知らない項目より具体的に断る）
WEAKENING_KEYS = frozenset({"remove", "delete", "disable", "override", "replace", "exclude", "except", "unset", "relax", "skip", "ignore", "allow", "allowlist"})
_BOOL_HINT = "（yes・no・on・off は引用符で囲んでください：\"yes\"）"


def item_id(file: str, section: str, content: Any) -> str:
    """一覧の1項目の識別子（REQ-84）。ファイル名・区分・項目の中身（鍵の順にそろえた JSON）から SHA-256 を取り、先頭16桁を使う。
    項目の中身が変わる（一覧が改訂される）と変わる。利用者の上書きはこの識別子で項目を指すので、改訂された行には当たらなくなる（安全側）。"""
    body = json.dumps({"file": file, "section": section, "item": content}, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


class RuleFormatError(Exception):
    """既定の一覧の形の誤り（起動時の誤り）。どのファイルのどこが、なぜ。"""

    def __init__(self, file: str, location: str, message: str) -> None:
        self.file = file
        self.location = location
        self.message = message
        super().__init__(f"{file}: {location}: {message}" if location else f"{file}: {message}")


@dataclass(frozen=True)
class Rules:
    """読み込んだ一覧（既定の共通・OS ごと・利用者の追加を合わせたもの）。変えられない。値の ``str`` の組は（値, 出どころのファイル）。"""

    os_kind: str
    read: tuple[Entry, ...] = ()
    danger: tuple[Entry, ...] = ()
    change: tuple[Entry, ...] = ()
    pipe_filters: tuple[Entry, ...] = ()
    external_send: tuple[Entry, ...] = ()
    secret_commands: tuple[Entry, ...] = ()
    heavy_read: tuple[Entry, ...] = ()
    connection_loss: tuple[Entry, ...] = ()
    never_ends: tuple[Entry, ...] = ()
    exit_code_one_ok: tuple[Entry, ...] = ()  # 終了コード1を想定どおりとするコマンド（REQ-37。機種の一覧だけに置ける。利用者は足せない）
    opaque: tuple[Entry, ...] = ()  # 中身の見えない実行のコマンドの形（ADR-0030 決定1。REQ-38。利用者も足せる＝厳しくする向き）
    opaque_prefixes: tuple[tuple[str, str], ...] = ()  # 後ろにコマンドが付くと中身が見えなくなる前置き（名前, 出どころ）
    opaque_dirs: tuple[tuple[str, str], ...] = ()  # コマンド名に / を含むとき、中身が分かるものとして扱う場所（機種の一覧だけ。利用者は足せない）
    url_schemes: tuple[tuple[str, str], ...] = ()
    external_paths: tuple[tuple[str, str], ...] = ()  # 外へつなぐパスの形（bash の /dev/tcp/ホスト/ポート など）
    secret_paths: tuple[tuple[str, str], ...] = ()
    unknown_path_commands: tuple[tuple[str, str], ...] = ()
    danger_targets: tuple[tuple[str, str], ...] = ()
    pipe_words: tuple[str, ...] = ()
    unisonpilot_words: tuple[str, ...] = ()  # 写した危険の語。共通・Linux の判定には使わない（機器の一覧の依頼書で使う）
    user_errors: tuple[UserRuleError, ...] = ()
    network: NetworkRules | None = None  # ネットワーク機器の一覧（機種 cisco-ios のときだけ。Linux では None）
    unknown_entries: tuple[Entry, ...] = ()  # 利用者の上書きで「分類不明」にした項目（REQ-84。危険の次・参照系の前に照らす。判定役には回さない）
    applied_overrides: tuple[Any, ...] = ()  # 実際に当てた利用者の上書き（REQ-84。RuleOverride の並び。使わなかったものは user_errors に出る）

    def target_patterns(self) -> tuple[str, ...]:
        return tuple(pattern for pattern, _ in self.danger_targets)


# ---------------------------------------------------------------------------
# 形の確かめ
# ---------------------------------------------------------------------------


class _Errors:
    """誤りの集め場所。``(場所, 理由)`` を足す。"""

    def __init__(self) -> None:
        self.items: list[tuple[str, str]] = []

    def add(self, location: str, message: str) -> None:
        self.items.append((location, message))

    def __bool__(self) -> bool:
        return bool(self.items)


def _type_name(value: object) -> str:
    return {bool: "真偽値", int: "数", float: "数", str: "文字列", list: "並び", dict: "対応表", type(None): "空"}.get(type(value), type(value).__name__)


def _strings(value: Any, location: str, errs: _Errors, *, prefix_dash: bool = False, allow_empty: bool = False) -> tuple[str, ...]:
    if not isinstance(value, list):
        errs.add(location, f"並びではありません（{_type_name(value)}）")
        return ()
    if not value and not allow_empty:
        errs.add(location, "空の並びです")
        return ()
    result = []
    for number, item in enumerate(value, start=1):
        if not isinstance(item, str):
            errs.add(f"{location} の{number}番目", f"文字列でない値です（{_type_name(item)}）{_BOOL_HINT if isinstance(item, bool) else ''}")
        elif not item.strip():
            errs.add(f"{location} の{number}番目", "空の文字です")
        elif prefix_dash and not item.startswith(("-", "=-")):
            errs.add(f"{location} の{number}番目", f"オプションの形は - で始めます: {item!r}")
        else:
            result.append(item)
    return tuple(result)


def _parse_entry(raw: Any, location: str, errs: _Errors, *, source: str, section: str, index: int, allow_when: bool, need_example: bool,
                 is_user: bool) -> Entry | None:
    if not isinstance(raw, dict):
        errs.add(location, f"項目が対応表ではありません（{_type_name(raw)}）")
        return None
    start = len(errs.items)
    command_raw = raw.get("command")
    if isinstance(command_raw, str):
        command_raw = [command_raw]
    label = "・".join(str(c) for c in command_raw) if isinstance(command_raw, list) else "?"
    here = f"{location}（{label}）"
    for key in raw:
        if key not in ENTRY_KEYS:
            if is_user and isinstance(key, str) and key in WEAKENING_KEYS:
                errs.add(here, f"「{key}」は追加できません（既定の項目を消す・弱める・置き換える項目は拒否します）")
            else:
                errs.add(here, f"知らない項目です: {key!r}")
    if "command" not in raw:
        errs.add(here, "command がありません")
        commands: tuple[str, ...] = ()
    else:
        commands = _strings(command_raw, f"{here} の command", errs) if isinstance(command_raw, list) else ()
        if not isinstance(command_raw, list):
            errs.add(f"{here} の command", f"文字列か文字列の並びではありません（{_type_name(raw['command'])}）{_BOOL_HINT if isinstance(raw['command'], bool) else ''}")
    subcommands: tuple[Any, ...] = ()
    if "subcommand" in raw:
        value = raw["subcommand"]
        texts = _strings([value] if isinstance(value, str) else value, f"{here} の subcommand", errs)
        subcommands = tuple(parse_subcommand(text) for text in texts)
    lists: dict[str, tuple[str, ...]] = {}
    for key in ("value_options", "flags", "with_any", "without", "only_options"):
        if key in raw:
            lists[key] = _strings(raw[key], f"{here} の {key}", errs, prefix_dash=True, allow_empty=key == "only_options")
    unless_all: tuple[tuple[str, ...], ...] = ()
    if "unless_all" in raw:
        groups = _strings(raw["unless_all"], f"{here} の unless_all", errs)
        parsed = []
        for number, group in enumerate(groups, start=1):
            options = tuple(part for part in group.split("|") if part)
            if not options or any(not part.startswith(("-", "=-")) for part in options):
                errs.add(f"{here} の unless_all の{number}番目", f"オプションの形（| で言い換え）で書いてください: {group!r}")
            else:
                parsed.append(options)
        unless_all = tuple(parsed)
    args_lists = {key: _strings(raw[key], f"{here} の {key}", errs) for key in ("args_any", "args_all", "args_none") if key in raw}
    counts: dict[str, int | None] = {}
    for key in ("max_args", "min_args"):
        value = raw.get(key)
        if key in raw:
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                errs.add(f"{here} の {key}", f"0以上の整数ではありません: {value!r}")
            else:
                counts[key] = value
    check = raw.get("check")
    if "check" in raw and (not isinstance(check, str) or check not in CHECKS):
        errs.add(f"{here} の check", f"知らない判定の名前です: {check!r}（{'・'.join(sorted(CHECKS))}）")
        check = None
    note = raw.get("note", "")
    if "note" in raw and (not isinstance(note, str) or not note.strip()):
        errs.add(f"{here} の note", "空でない文字列にしてください")
        note = ""
    examples: tuple[tuple[str, str], ...] = ()
    if "example" in raw:
        value = raw["example"]
        pairs = []
        if not isinstance(value, list) or not value:
            errs.add(f"{here} の example", "before と after の組の並び（空でない）にしてください")
        else:
            for number, item in enumerate(value, start=1):
                if (
                    not isinstance(item, dict)
                    or set(item) != {"before", "after"}
                    or not all(isinstance(item[k], str) and item[k].strip() for k in ("before", "after"))
                ):
                    errs.add(f"{here} の example の{number}番目", "before と after（どちらも空でない文字列）だけの組にしてください")
                else:
                    pairs.append((item["before"], item["after"]))
        examples = tuple(pairs)
    elif need_example:
        errs.add(here, "終了しない形式の項目には example（回数や時間を付けた形の例）が必要です")
    when = "always"
    if "when" in raw:
        when = raw["when"]
        if not allow_when:
            errs.add(f"{here} の when", "この区分では when は使えません")
            when = "always"
        elif when not in WHEN_VALUES:
            errs.add(f"{here} の when", f"always か touches_management にしてください: {when!r}")
            when = "always"
    if len(errs.items) > start:
        return None
    return Entry(
        commands=commands,
        subcommands=subcommands,
        value_options=lists.get("value_options", ()),
        flags=lists.get("flags", ()),
        with_any=lists.get("with_any", ()),
        without=lists.get("without", ()),
        unless_all=unless_all,
        only_options=lists.get("only_options") if "only_options" in raw else None,
        args_any=args_lists.get("args_any", ()),
        args_all=args_lists.get("args_all", ()),
        args_none=args_lists.get("args_none", ()),
        max_args=counts.get("max_args"),
        min_args=counts.get("min_args"),
        check=check,
        note=note,
        examples=examples,
        when=when,
        source=source,
        section=section,
        index=index,
    )


def _entries(raw: Any, path: str, errs: _Errors, *, source: str, file: str, allow_when: bool = False, need_example: bool = False,
             is_user: bool = False) -> tuple[Entry, ...]:
    if not isinstance(raw, list):
        errs.add(f"{file} の {path}", f"並びではありません（{_type_name(raw)}）")
        return ()
    result = []
    for number, item in enumerate(raw, start=1):
        entry = _parse_entry(item, f"{file} の {path} の{number}件目", errs, source=source, section=path, index=number, allow_when=allow_when,
                             need_example=need_example, is_user=is_user)
        if entry is not None:
            result.append(replace(entry, ident=item_id(file, path, item)))
    return tuple(result)


def _mapping(raw: Any, allowed: set[str] | frozenset[str], location: str, errs: _Errors, *, is_user: bool = False,
             special: Mapping[str, str] | None = None) -> dict[str, Any]:
    """対応表で、鍵が ``allowed`` の中だけであることを確かめる。``special`` は、鍵ごとの具体的な断り方。"""
    if not isinstance(raw, dict):
        errs.add(location, f"対応表ではありません（{_type_name(raw)}）")
        return {}
    for key in raw:
        if key in allowed:
            continue
        if special and key in special:
            errs.add(f"{location} の {key}", special[key])
        elif is_user and isinstance(key, str) and key in WEAKENING_KEYS:
            errs.add(f"{location} の {key}", "既定の項目を消す・弱める・置き換える項目は追加できません")
        else:
            errs.add(f"{location} の {key}", f"知らない項目です: {key!r}")
    return {k: v for k, v in raw.items() if k in allowed}


def _check_version(raw: dict[str, Any], file: str, errs: _Errors) -> None:
    value = raw.get("version")
    if isinstance(value, bool) or value != VERSION:
        errs.add(f"{file} の version", f"version: {VERSION} が要ります（{value!r}）")


def _check_strings(value: Any, location: str, errs: _Errors, suffix: str | None = None) -> tuple[str, ...]:
    items = _strings(value, location, errs, allow_empty=True)
    if suffix:
        for number, item in enumerate(items, start=1):
            if not item.endswith(suffix):
                errs.add(f"{location} の{number}番目", f"{suffix} で終わる形にしてください: {item!r}")
    return items


# ---------------------------------------------------------------------------
# 1つのファイル
# ---------------------------------------------------------------------------


@dataclass
class _Parts:
    """1つのファイルから読んだ中身。``Rules`` を作る前の、足し込む入れ物。"""

    read: list[Entry]
    danger: list[Entry]
    change: list[Entry]
    pipe_filters: list[Entry]
    external_send: list[Entry]
    secret_commands: list[Entry]
    heavy_read: list[Entry]
    connection_loss: list[Entry]
    never_ends: list[Entry]
    exit_code_one_ok: list[Entry]
    opaque: list[Entry]
    opaque_prefixes: list[tuple[str, str]]
    opaque_dirs: list[tuple[str, str]]
    url_schemes: list[tuple[str, str]]
    external_paths: list[tuple[str, str]]
    secret_paths: list[tuple[str, str]]
    unknown_path_commands: list[tuple[str, str]]
    danger_targets: list[tuple[str, str]]
    pipe_words: list[str]
    unisonpilot_words: list[str]
    net_read_words: list[str]
    net_read_pipe_words: list[str]
    net_session_lines: list[str]
    net_heavy: list[str]
    net_danger: list[NetItem]
    net_change: list[NetItem]
    net_opaque: list[NetItem]
    net_loss: list[NetItem]
    net_never_ends: list[NetItem]
    net_session_end: list[NetItem]
    net_error_patterns: list[str]
    net_external_send: list[NetItem]
    net_read_targets: list[NetItem]

    @classmethod
    def empty(cls) -> _Parts:
        return cls(*([] for _ in range(len(cls.__dataclass_fields__))))


def _parse_marks(raw: Any, file: str, source: str, errs: _Errors, parts: _Parts, *, is_user: bool) -> None:
    allowed = {"external_send", "secret_file", "connection_loss", "never_ends"} | (set() if is_user else {"heavy_read"})
    special = {"heavy_read": "高負荷の参照系のフラグは、ユーザー追加ルールでは追加できません（追加できるフラグは、外部への送信・秘密ファイル・接続が切れるおそれ・終了しない）"} if is_user else None
    marks = _mapping(raw, allowed, f"{file} の marks", errs, is_user=is_user, special=special)
    if "external_send" in marks:
        section = _mapping(marks["external_send"], {"commands", "url_schemes", "paths"}, f"{file} の marks.external_send", errs, is_user=is_user)
        parts.external_send += _entries(section.get("commands", []), "marks.external_send.commands", errs, source=source, file=file, is_user=is_user)
        for scheme in _check_strings(section.get("url_schemes", []), f"{file} の marks.external_send.url_schemes", errs, suffix=":"):
            parts.url_schemes.append((scheme.lower(), source))
        for path in _check_strings(section.get("paths", []), f"{file} の marks.external_send.paths", errs):
            parts.external_paths.append((path, source))
    if "secret_file" in marks:
        section = _mapping(marks["secret_file"], {"paths", "commands"}, f"{file} の marks.secret_file", errs, is_user=is_user)
        for path in _check_strings(section.get("paths", []), f"{file} の marks.secret_file.paths", errs):
            parts.secret_paths.append((path, source))
        parts.secret_commands += _entries(section.get("commands", []), "marks.secret_file.commands", errs, source=source, file=file, is_user=is_user)
    if "connection_loss" in marks:
        section = _mapping(marks["connection_loss"], {"entries", "unknown_path_commands"}, f"{file} の marks.connection_loss", errs, is_user=is_user)
        parts.connection_loss += _entries(section.get("entries", []), "marks.connection_loss.entries", errs, source=source, file=file, allow_when=True,
                                          is_user=is_user)
        for name in _check_strings(section.get("unknown_path_commands", []), f"{file} の marks.connection_loss.unknown_path_commands", errs):
            parts.unknown_path_commands.append((name, source))
    if "heavy_read" in marks:
        parts.heavy_read += _entries(marks["heavy_read"], "marks.heavy_read", errs, source=source, file=file, is_user=is_user)
    if "never_ends" in marks:
        parts.never_ends += _entries(marks["never_ends"], "marks.never_ends", errs, source=source, file=file, need_example=True, is_user=is_user)


def _parse_common_default(raw: dict[str, Any], file: str, source: str, errs: _Errors, parts: _Parts) -> None:
    top = _mapping(raw, {"version", "unisonpilot", "pipe_filters", "marks", "danger"}, file, errs)
    _check_version(raw, file, errs)
    if "unisonpilot" in top:
        section = _mapping(top["unisonpilot"], {"words", "pipe_words", "url_schemes"}, f"{file} の unisonpilot", errs)
        parts.unisonpilot_words += _check_strings(section.get("words", []), f"{file} の unisonpilot.words", errs)
        parts.pipe_words += _check_strings(section.get("pipe_words", []), f"{file} の unisonpilot.pipe_words", errs)
        for scheme in _check_strings(section.get("url_schemes", []), f"{file} の unisonpilot.url_schemes", errs, suffix=":"):
            parts.url_schemes.append((scheme.lower(), source))
    if "pipe_filters" in top:
        parts.pipe_filters += _entries(top["pipe_filters"], "pipe_filters", errs, source=source, file=file)
    if "danger" in top:
        parts.danger += _entries(top["danger"], "danger", errs, source=source, file=file)
    if "marks" in top:
        _parse_marks(top["marks"], file, source, errs, parts, is_user=False)


def _parse_opaque(raw: Any, file: str, source: str, errs: _Errors, parts: _Parts, *, is_user: bool) -> None:
    """中身の見えない実行の節（ADR-0030 決定1）。決まった場所（trusted_dirs）は機種の一覧だけ。利用者の追加は、コマンドの形と前置きだけ足せる（厳しくする向き）。"""
    special = (
        {"trusted_dirs": "決まった場所を追加・変更する項目は追加できません（緩める向きのため拒否します。追加できるのは commands と prefixes だけです）"}
        if is_user
        else None
    )
    allowed = {"commands", "prefixes"} | (set() if is_user else {"trusted_dirs"})
    section = _mapping(raw, allowed, f"{file} の opaque", errs, is_user=is_user, special=special)
    if "commands" in section:
        parts.opaque += _entries(section["commands"], "opaque.commands", errs, source=source, file=file, is_user=is_user)
    if "prefixes" in section:
        location = f"{file} の opaque.prefixes"
        for number, name in enumerate(_check_strings(section["prefixes"], location, errs), start=1):
            if name not in OPAQUE_PREFIX_NAMES:
                errs.add(f"{location} の{number}番目", f"前置きとして外せる名前ではありません: {name!r}（{'・'.join(sorted(OPAQUE_PREFIX_NAMES))}）")
            else:
                parts.opaque_prefixes.append((name, source))
    if "trusted_dirs" in section:
        location = f"{file} の opaque.trusted_dirs"
        for number, path in enumerate(_check_strings(section["trusted_dirs"], location, errs), start=1):
            if not path.startswith("/") or (len(path) > 1 and path.endswith("/")):
                errs.add(f"{location} の{number}番目", f"/ で始まり、/ で終わらない場所にしてください: {path!r}")
            else:
                parts.opaque_dirs.append((path, source))


def _parse_os_default(raw: dict[str, Any], file: str, source: str, errs: _Errors, parts: _Parts) -> None:
    top = _mapping(raw, {"version", "read", "danger", "change", "marks", "redirect_danger_targets", "exit_code_one_ok", "opaque"}, file, errs)
    _check_version(raw, file, errs)
    if "opaque" in top:
        _parse_opaque(top["opaque"], file, source, errs, parts, is_user=False)
    for key, target in (("read", parts.read), ("danger", parts.danger), ("change", parts.change), ("exit_code_one_ok", parts.exit_code_one_ok)):
        if key in top:
            target += _entries(top[key], key, errs, source=source, file=file)
    if "marks" in top:
        _parse_marks(top["marks"], file, source, errs, parts, is_user=False)
    if "redirect_danger_targets" in top:
        for pattern in _check_strings(top["redirect_danger_targets"], f"{file} の redirect_danger_targets", errs):
            parts.danger_targets.append((pattern, source))


_USER_SPECIAL = {
    "read": "参照系へは追加できません（ユーザー追加ルールは厳しくする向きだけです。参照系へ追加する項目は拒否します）",
    "change": "変更の一覧へは追加できません（変更は「分類不明」より軽くなるため拒否します。追加できるのは危険だけです）",
    "pipe_filters": "パイプの右に許す道具は追加できません（緩める向きのため拒否します）",
    "exit_code_one_ok": "終了コード1を想定どおりとする一覧には追加できません（緩める向きのため拒否します。決まったコマンドだけが想定どおりになります）",
    "unisonpilot": "共通の写しの区分には追加できません（外部への送信の形は marks.external_send.url_schemes に書きます）",
}


def _parse_user(raw: dict[str, Any], file: str, source: str, errs: _Errors, parts: _Parts) -> None:
    top = _mapping(raw, {"version", "danger", "marks", "redirect_danger_targets", "opaque"}, file, errs, is_user=True, special=_USER_SPECIAL)
    _check_version(raw, file, errs)
    if "opaque" in top:
        _parse_opaque(top["opaque"], file, source, errs, parts, is_user=True)
    if "danger" in top:
        parts.danger += _entries(top["danger"], "danger", errs, source=source, file=file, is_user=True)
    if "marks" in top:
        _parse_marks(top["marks"], file, source, errs, parts, is_user=True)
    if "redirect_danger_targets" in top:
        for pattern in _check_strings(top["redirect_danger_targets"], f"{file} の redirect_danger_targets", errs):
            parts.danger_targets.append((pattern, source))


# ---------------------------------------------------------------------------
# ネットワーク機器の一覧（cisco-ios.yaml。REQ-47）
# ---------------------------------------------------------------------------


def _net_examples(value: Any, here: str, errs: _Errors) -> tuple[tuple[str, str], ...]:
    pairs: list[tuple[str, str]] = []
    if not isinstance(value, list) or not value:
        errs.add(f"{here} の example", "before と after の組の並び（空でない）にしてください")
        return ()
    for number, item in enumerate(value, start=1):
        if (
            not isinstance(item, dict)
            or set(item) != {"before", "after"}
            or not all(isinstance(item[k], str) and item[k].strip() for k in ("before", "after"))
        ):
            errs.add(f"{here} の example の{number}番目", "before と after（どちらも空でない文字列）だけの組にしてください")
        else:
            pairs.append((item["before"], item["after"]))
    return tuple(pairs)


def _parse_net_item(raw: Any, location: str, errs: _Errors, *, source: str, section: str, need_example: bool, allow_except: bool,
                    is_user: bool, allow_outside: bool = False, allow_example: bool = True) -> NetItem | None:
    if not isinstance(raw, dict):
        errs.add(location, f"項目が対応表ではありません（{_type_name(raw)}）")
        return None
    start = len(errs.items)
    words_raw = raw.get("words")
    label = words_raw if isinstance(words_raw, str) else "?"
    here = f"{location}（{label}）"
    for key in raw:
        if key not in NET_ITEM_KEYS:
            if is_user and isinstance(key, str) and key in WEAKENING_KEYS:
                errs.add(here, f"「{key}」は追加できません（既定の項目を消す・弱める・置き換える項目は拒否します）")
            else:
                errs.add(here, f"知らない項目です: {key!r}")
    words: tuple[str, ...] = ()
    if "words" not in raw:
        errs.add(here, "words がありません")
    elif not isinstance(words_raw, str) or not words_raw.split():
        errs.add(f"{here} の words", f"語の並び（空白で区切った空でない文字列）にしてください（{_type_name(words_raw)}）{_BOOL_HINT if isinstance(words_raw, bool) else ''}")
    else:
        words = tuple(word.lower() for word in words_raw.split())
    note = raw.get("note", "")
    if "note" in raw and (not isinstance(note, str) or not note.strip()):
        errs.add(f"{here} の note", "空でない文字列にしてください")
        note = ""
    examples: tuple[tuple[str, str], ...] = ()
    if "example" in raw and not allow_example:
        errs.add(f"{here} の example", "この区分では example は使えません")
    elif "example" in raw:
        examples = _net_examples(raw["example"], here, errs)
    elif need_example:
        errs.add(here, "終了しない形式の項目には example（実行し直す形の例）が必要です")
    except_session = False
    if "except_session" in raw:
        if not allow_except:
            errs.add(f"{here} の except_session", "この区分では except_session は使えません")
        elif type(raw["except_session"]) is not bool:
            errs.add(f"{here} の except_session", "true か false にしてください")
        else:
            except_session = raw["except_session"]
    outside_only = False
    if "outside_config_only" in raw:
        if not allow_outside:
            where = "ユーザー追加ルールでは使えません（既定の一覧の中だけ。追加した項目は設定モードの中でも該当します）" if is_user else "この区分では使えません"
            errs.add(f"{here} の outside_config_only", where)
        elif type(raw["outside_config_only"]) is not bool:
            errs.add(f"{here} の outside_config_only", "true か false にしてください")
        else:
            outside_only = raw["outside_config_only"]
    if len(errs.items) > start:
        return None
    return NetItem(words=words, note=note, examples=examples, except_session=except_session, outside_config_only=outside_only, source=source,
                   section=section)


def _net_items(raw: Any, path: str, file: str, errs: _Errors, *, source: str, need_example: bool = False, allow_except: bool = False,
               is_user: bool = False, allow_outside: bool = False, allow_example: bool = True) -> list[NetItem]:
    if not isinstance(raw, list):
        errs.add(f"{file} の {path}", f"並びではありません（{_type_name(raw)}）")
        return []
    result = []
    for number, item in enumerate(raw, start=1):
        parsed = _parse_net_item(item, f"{file} の {path} の{number}件目", errs, source=source, section=path, need_example=need_example,
                                 allow_except=allow_except, is_user=is_user, allow_outside=allow_outside, allow_example=allow_example)
        if parsed is not None:
            result.append(replace(parsed, ident=item_id(file, path, item)))
    return result


def _parse_net_marks(raw: Any, file: str, source: str, errs: _Errors, parts: _Parts, *, is_user: bool) -> None:
    marks = _mapping(raw, {"connection_loss", "never_ends", "external_send"}, f"{file} の marks", errs, is_user=is_user)
    if "connection_loss" in marks:
        section = _mapping(marks["connection_loss"], {"config_mode", "session_end"}, f"{file} の marks.connection_loss", errs, is_user=is_user)
        if "config_mode" in section:
            parts.net_loss += _net_items(section["config_mode"], "marks.connection_loss.config_mode", file, errs, source=source, is_user=is_user)
        if "session_end" in section:
            parts.net_session_end += _net_items(section["session_end"], "marks.connection_loss.session_end", file, errs, source=source,
                                                is_user=is_user, allow_outside=not is_user)
    if "never_ends" in marks:
        parts.net_never_ends += _net_items(marks["never_ends"], "marks.never_ends", file, errs, source=source, need_example=True, is_user=is_user)
    if "external_send" in marks:
        special = (
            {"words": "語の並びで外部への送信のフラグを付ける書き方は、既定の一覧だけで使えます。ユーザー追加ルールでは url_schemes を使ってください"}
            if is_user
            else None
        )
        section = _mapping(marks["external_send"], {"url_schemes"} | (set() if is_user else {"words"}), f"{file} の marks.external_send", errs,
                           is_user=is_user, special=special)
        for scheme in _check_strings(section.get("url_schemes", []), f"{file} の marks.external_send.url_schemes", errs, suffix=":"):
            parts.url_schemes.append((scheme.lower(), source))
        if "words" in section:
            parts.net_external_send += _net_items(section["words"], "marks.external_send.words", file, errs, source=source, is_user=is_user,
                                                  allow_example=False)


def _parse_network_default(raw: dict[str, Any], file: str, source: str, errs: _Errors, parts: _Parts) -> None:
    top = _mapping(raw, {"version", "unisonpilot_read", "read_with_target", "danger", "change", "opaque", "marks", "error_patterns"}, file, errs)
    _check_version(raw, file, errs)
    if "error_patterns" in top:
        parts.net_error_patterns += _strings(top["error_patterns"], f"{file} の error_patterns", errs)
    if "unisonpilot_read" in top:
        section = _mapping(top["unisonpilot_read"], {"words", "pipe_words", "session_lines", "heavy"}, f"{file} の unisonpilot_read", errs)
        parts.net_read_words += _check_strings(section.get("words", []), f"{file} の unisonpilot_read.words", errs)
        parts.net_read_pipe_words += _check_strings(section.get("pipe_words", []), f"{file} の unisonpilot_read.pipe_words", errs)
        parts.net_session_lines += _check_strings(section.get("session_lines", []), f"{file} の unisonpilot_read.session_lines", errs)
        parts.net_heavy += _check_strings(section.get("heavy", []), f"{file} の unisonpilot_read.heavy", errs)
    if "read_with_target" in top:  # 宛先つきのときだけ読み取り（ping・traceroute。既定の一覧だけ。利用者の追加では足せない）
        parts.net_read_targets += _net_items(top["read_with_target"], "read_with_target", file, errs, source=source, allow_example=False)
    if "danger" in top:
        parts.net_danger += _net_items(top["danger"], "danger", file, errs, source=source)
    if "change" in top:
        parts.net_change += _net_items(top["change"], "change", file, errs, source=source, allow_except=True)
    if "opaque" in top:
        parts.net_opaque += _net_items(top["opaque"], "opaque", file, errs, source=source)
    if "marks" in top:
        _parse_net_marks(top["marks"], file, source, errs, parts, is_user=False)


_USER_NET_SPECIAL = {
    "unisonpilot_read": "写した参照系の一覧には追加できません（ユーザー追加ルールは厳しくする向きだけです。追加できるのは danger・opaque・marks だけです）",
    "read_with_target": "参照系へは追加できません（ユーザー追加ルールは厳しくする向きだけです。参照系へ追加する項目は拒否します）",
    "read": "参照系へは追加できません（ユーザー追加ルールは厳しくする向きだけです。参照系へ追加する項目は拒否します）",
    "change": "変更の一覧へは追加できません（変更は「分類不明」より軽くなるため拒否します。追加できるのは危険だけです）",
}


def _parse_user_network(raw: dict[str, Any], file: str, source: str, errs: _Errors, parts: _Parts) -> None:
    top = _mapping(raw, {"version", "danger", "opaque", "marks"}, file, errs, is_user=True, special=_USER_NET_SPECIAL)
    _check_version(raw, file, errs)
    if "danger" in top:
        parts.net_danger += _net_items(top["danger"], "danger", file, errs, source=source, is_user=True)
    if "opaque" in top:
        parts.net_opaque += _net_items(top["opaque"], "opaque", file, errs, source=source, is_user=True)
    if "marks" in top:
        _parse_net_marks(top["marks"], file, source, errs, parts, is_user=True)


def _safe_load(text: str) -> Any:
    import yaml  # 読み込むときにだけ import する

    return yaml.safe_load(text)


def _load_yaml_text(text: str, file: str, errs: _Errors) -> dict[str, Any] | None:
    try:
        raw = _safe_load(text)
    except Exception as exc:  # yaml.YAMLError と、alias の展開などの失敗。中身は読めない
        errs.add(file, f"YAML として読めません（{type(exc).__name__}: {str(exc).splitlines()[0] if str(exc) else ''}）")
        return None
    if not isinstance(raw, dict):
        errs.add(file, f"一番外側が対応表ではありません（{_type_name(raw)}）")
        return None
    return raw


# ---------------------------------------------------------------------------
# 外から使う口
# ---------------------------------------------------------------------------


def _read_default(directory: Path, name: str, parse: Callable[[dict[str, Any], str, str, _Errors, _Parts], None], parts: _Parts) -> None:
    path = directory / name
    errs = _Errors()
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise RuleFormatError(name, "", f"読めません（{exc}）") from exc
    raw = _load_yaml_text(text, name, errs)
    if raw is not None:
        parse(raw, name, name, errs, parts)
    if errs:
        location, message = errs.items[0]
        raise RuleFormatError(name, location.removeprefix(f"{name} の ").removeprefix(name), message)


def _read_user(directory: Path, name: str, parts: _Parts, user_errors: list[UserRuleError],
               parse: Callable[[dict[str, Any], str, str, _Errors, _Parts], None] | None = None) -> None:
    path = directory / name
    label = f"{USER_RULES_NAME}/{name}"
    try:
        exists = path.exists()
    except OSError:
        exists = False
    if not exists:
        return
    errs = _Errors()
    own = _Parts.empty()
    try:
        if path.stat().st_size > MAX_USER_FILE_BYTES:
            errs.add("", f"大きすぎます（{MAX_USER_FILE_BYTES // 1024} KB まで）")
            text = None
        else:
            text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        errs.add("", "UTF-8 の文字として読めません")
        text = None
    except OSError as exc:
        errs.add("", f"読めません（{exc}）")
        text = None
    if text is not None:
        raw = _load_yaml_text(text, label, errs)
        if raw is not None:
            (parse or _parse_user)(raw, label, f"ユーザー追加ルール {label}", errs, own)
    if errs:
        for location, message in errs.items:
            shown = location.removeprefix(f"{label} の ").removeprefix(label)
            user_errors.append(UserRuleError(label, shown, message))
        return
    for field in own.__dataclass_fields__:
        getattr(parts, field).extend(getattr(own, field))


def load_rules(
    os_kind: str = "linux",
    *,
    user_rules_dir: Path | str | None = None,
    defaults_dir: Path | str | None = None,
    overrides: Sequence[Any] = (),
) -> Rules:
    """既定の一覧（共通と OS ごと）と、利用者の追加を読む。

    ``user_rules_dir`` は設定の置き場所の ``user-rules/``（無い・None なら何もしない）。``defaults_dir`` は既定の一覧の場所（テスト用の差し替え）。
    既定の一覧が壊れていれば ``RuleFormatError``。利用者の追加の誤りは例外にせず、``Rules.user_errors`` で返す（そのファイルだけを使わない）。

    ``overrides`` は、効かせる利用者の上書き（REQ-84。``overrides.RuleOverride`` の並び。どれを効かせるかは保護された設定の側が決める）。
    既定の一覧と利用者の追加を読んだあとで当てる。対象が無い・元の分類が今と違う上書きは使わず、``Rules.user_errors`` に出す。
    """
    if os_kind not in SUPPORTED_OS:
        raise RuleFormatError(f"{os_kind}.yaml", "", f"この OS の一覧はまだありません（使えるのは {'・'.join(SUPPORTED_OS)}）")
    directory = Path(defaults_dir) if defaults_dir is not None else RULES_DIR
    parts = _Parts.empty()
    _read_default(directory, "common.yaml", _parse_common_default, parts)
    is_network = os_kind in NETWORK_OS
    _read_default(directory, f"{os_kind}.yaml", _parse_network_default if is_network else _parse_os_default, parts)
    user_errors: list[UserRuleError] = []
    if user_rules_dir is not None:
        _read_user(Path(user_rules_dir), "common.yaml", parts, user_errors)
        _read_user(Path(user_rules_dir), f"{os_kind}.yaml", parts, user_errors, _parse_user_network if is_network else _parse_user)
    network = None
    if is_network:
        network = NetworkRules(
            read_words=tuple(parts.net_read_words),
            read_pipe_words=tuple(parts.net_read_pipe_words),
            session_lines=tuple(parts.net_session_lines),
            heavy=tuple(parts.net_heavy),
            danger=tuple(parts.net_danger),
            change=tuple(parts.net_change),
            opaque=tuple(parts.net_opaque),
            loss_config=tuple(parts.net_loss),
            never_ends=tuple(parts.net_never_ends),
            session_end=tuple(parts.net_session_end),
            external_send=tuple(parts.net_external_send),
            read_targets=tuple(parts.net_read_targets),
            error_patterns=tuple(parts.net_error_patterns),
            read_word_ids={word: item_id(f"{os_kind}.yaml", READ_WORDS_SECTION, word) for word in parts.net_read_words},
        )
    rules = Rules(
        os_kind=os_kind,
        read=tuple(parts.read),
        danger=tuple(parts.danger),
        change=tuple(parts.change),
        pipe_filters=tuple(parts.pipe_filters),
        external_send=tuple(parts.external_send),
        secret_commands=tuple(parts.secret_commands),
        heavy_read=tuple(parts.heavy_read),
        connection_loss=tuple(parts.connection_loss),
        never_ends=tuple(parts.never_ends),
        exit_code_one_ok=tuple(parts.exit_code_one_ok),
        opaque=tuple(parts.opaque),
        opaque_prefixes=tuple(parts.opaque_prefixes),
        opaque_dirs=tuple(parts.opaque_dirs),
        url_schemes=tuple(parts.url_schemes),
        external_paths=tuple(parts.external_paths),
        secret_paths=tuple(parts.secret_paths),
        unknown_path_commands=tuple(parts.unknown_path_commands),
        danger_targets=tuple(parts.danger_targets),
        pipe_words=tuple(parts.pipe_words),
        unisonpilot_words=tuple(parts.unisonpilot_words),
        user_errors=tuple(user_errors),
        network=network,
    )
    if overrides:
        from commandpilot.safety.classify.overrides import apply_overrides  # 循環 import を避けるため、使うときに読む

        rules = apply_overrides(rules, overrides)
    return rules
