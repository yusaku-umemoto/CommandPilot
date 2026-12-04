"""利用者の「分類の上書き」（REQ-84。ADR-0014 への注記：利用者は画面から同梱の行を弱める上書きを足せる）。

同梱の一覧（``linux.yaml`` など）と利用者の追加は書き換えない。上書きは、設定の置き場所の ``user-rules/overrides.json`` に持つ。
1件の上書きは「どの項目（ファイル・区分・識別子）の、元の分類（read・change・unknown・danger）を、新しい分類にするか」。**行の条件は直さない**。

- 項目は識別子（``loader.item_id``。ファイル名・区分・項目の中身から作る）で指す。同梱の一覧が改訂されて行の中身が変わると識別子が変わり、
  上書きは当たらなくなって同梱の分類に戻る（安全側）
- 元の分類が今の分類と違う上書き・対象が見つからない上書きは使わない（元の分類を偽って弱めることを防ぐ）。``Rules.user_errors`` に出す
- どの上書きを効かせるか（手で足した弱める上書きは確かめるまで効かせない、など）は保護された設定の側（``safety/protected``）が決める。
  ここは「渡された上書きを一覧に当てる」だけ（同じ入力には必ず同じ結果）

この部品は端末にも送信の経路にも LLM にもつながない。
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Final

from commandpilot.safety.classify.loader import READ_WORDS_SECTION, Rules
from commandpilot.safety.classify.matcher import Entry
from commandpilot.safety.classify.network import NetItem
from commandpilot.safety.classify.types import Category, UserRuleError

OVERRIDES_FILE: Final = "overrides.json"
OVERRIDES_LABEL: Final = "user-rules/overrides.json"
VERSION: Final = 1
MAX_FILE_BYTES: Final = 512 * 1024
USER_PREFIX: Final = "ユーザー追加ルール "

CATEGORY_KEYS: Final = {"read": Category.READ, "change": Category.CHANGE, "unknown": Category.UNKNOWN, "danger": Category.DANGER}
KEY_BY_CATEGORY: Final = {category: key for key, category in CATEGORY_KEYS.items()}
KEY_ORDER: Final = ("read", "change", "unknown", "danger")
# 項目の区分の名前 → 元の分類の鍵
SECTION_CATEGORY: Final = {
    "read": "read",
    "read_with_target": "read",
    READ_WORDS_SECTION: "read",
    "change": "change",
    "danger": "danger",
}
ITEM_FIELDS: Final = ("file", "section", "ident", "item", "original", "new")


def category_label(key: str) -> str:
    return CATEGORY_KEYS[key].label


def rule_override_notice(count: int) -> str:
    """調査の始めの知らせ・作業の報告に書く1行（下げた設定の印。効いている分類の上書きがあるときだけ）。"""
    return f"分類の上書き：{count} 件が有効です（同梱の一覧の分類を、ユーザーが画面・CLI で変えています）" if count > 0 else ""


def is_weakening(original: str, new: str) -> bool:
    """分類が軽くなる向きか（危険 → 分類不明 → 変更 → 参照系の順に軽い）。"""
    return CATEGORY_KEYS[new].weight < CATEGORY_KEYS[original].weight


@dataclass(frozen=True)
class RuleOverride:
    """利用者の上書き1件。"""

    os: str
    file: str  # 対象の項目があるファイル（linux.yaml・user-rules/linux.yaml など）
    section: str  # 対象の項目の区分（read・danger・change など）
    ident: str
    item: str  # 項目の文（画面に出す。照合には使わない）
    original: str  # 元の分類の鍵
    new: str  # 新しい分類の鍵

    @property
    def weakens(self) -> bool:
        return is_weakening(self.original, self.new)

    @property
    def note(self) -> str:
        return f"{category_label(self.original)}→{category_label(self.new)}"

    def fields(self) -> dict[str, str]:
        return {name: getattr(self, name) for name in ITEM_FIELDS}

    def canonical(self) -> str:
        """保護された設定・監査ログに持つ、決まった形の JSON 文字列（OS を含む。鍵の順にそろえる）。"""
        return json.dumps({"os": self.os, **self.fields()}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class OverrideFormatError(ValueError):
    """上書きの形の誤り。"""


def from_fields(os_kind: str, raw: Any, *, location: str = "") -> RuleOverride:
    """対応表から上書き1件を作る（形が違えば ``OverrideFormatError``）。"""
    here = f"{location}: " if location else ""
    if not isinstance(raw, Mapping):
        raise OverrideFormatError(f"{here}上書きが対応表ではありません")
    extra = set(raw) - set(ITEM_FIELDS) - {"os"}
    if extra:
        raise OverrideFormatError(f"{here}知らない項目です: {sorted(str(name) for name in extra)}")
    for name in ITEM_FIELDS:
        if not isinstance(raw.get(name), str) or not raw[name].strip():
            raise OverrideFormatError(f"{here}{name} が空でない文字列ではありません")
    if "os" in raw and raw["os"] != os_kind:
        raise OverrideFormatError(f"{here}os が一致しません")
    original, new = raw["original"], raw["new"]
    if original not in CATEGORY_KEYS or new not in CATEGORY_KEYS:
        raise OverrideFormatError(f"{here}分類は read・change・unknown・danger のどれかにしてください")
    if original == new:
        raise OverrideFormatError(f"{here}元の分類と新しい分類が同じです")
    return RuleOverride(os_kind, raw["file"], raw["section"], raw["ident"], raw["item"], original, new)


def from_canonical(text: str) -> RuleOverride:
    """``canonical()`` の文字列から上書きを作る（形が違えば ``OverrideFormatError``）。"""
    try:
        raw = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise OverrideFormatError("JSON として読めません") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("os"), str):
        raise OverrideFormatError("os がありません")
    return from_fields(raw["os"], raw)


# ---------------------------------------------------------------------------
# ファイル（user-rules/overrides.json）
# ---------------------------------------------------------------------------


def parse_file_text(text: str) -> tuple[dict[str, tuple[RuleOverride, ...]], tuple[UserRuleError, ...]]:
    """ファイルの中身を読む。(OS ごとの上書き, 誤り)。ファイルの形が壊れていれば、全部を使わず誤りにする。1件の形が悪いときは、その件だけを使わない。"""
    errors: list[UserRuleError] = []

    def fail(location: str, message: str) -> None:
        errors.append(UserRuleError(OVERRIDES_LABEL, location, message))

    try:
        raw = json.loads(text) if text.strip() else {"version": VERSION, "overrides": {}}
    except ValueError:
        fail("", "JSON として読めません")
        return {}, tuple(errors)
    if not isinstance(raw, dict) or raw.get("version") != VERSION or isinstance(raw.get("version"), bool):
        fail("version", f"version: {VERSION} が要ります")
        return {}, tuple(errors)
    unknown = set(raw) - {"version", "overrides"}
    if unknown:
        fail("", f"知らない項目です: {sorted(str(name) for name in unknown)}")
        return {}, tuple(errors)
    table = raw.get("overrides", {})
    if not isinstance(table, dict):
        fail("overrides", "対応表ではありません")
        return {}, tuple(errors)
    result: dict[str, tuple[RuleOverride, ...]] = {}
    for os_kind, rows in table.items():
        if not isinstance(rows, list):
            fail(f"overrides.{os_kind}", "並びではありません")
            continue
        found: list[RuleOverride] = []
        seen: set[str] = set()
        for number, row in enumerate(rows, start=1):
            where = f"overrides.{os_kind} の{number}件目"
            try:
                item = from_fields(str(os_kind), row, location="")
            except OverrideFormatError as exc:
                fail(where, str(exc))
                continue
            if item.ident in seen:
                fail(where, "同じ項目への上書きが2つあります（後ろのものを使いません）")
                continue
            seen.add(item.ident)
            found.append(item)
        result[str(os_kind)] = tuple(found)
    return result, tuple(errors)


def dump_file_text(by_os: Mapping[str, Sequence[RuleOverride]]) -> str:
    """ファイルの中身（決まった形・鍵の順）。空の OS は書かない。"""
    table = {os_kind: [item.fields() for item in rows] for os_kind, rows in sorted(by_os.items()) if rows}
    return json.dumps({"version": VERSION, "overrides": table}, ensure_ascii=False, sort_keys=True, indent=2) + "\n"


# ---------------------------------------------------------------------------
# 一覧の項目（開いて見せる・探す）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RuleRef:
    """一覧の項目1つ（上書きの対象になれるもの）。画面の「パターン」の窓と ``rules overrides`` が使う。"""

    os: str
    ident: str
    file: str
    section: str
    item: str
    note: str
    conditions: str  # 行の条件の説明（読むだけ）
    category: str  # 今の分類の鍵（上書きが効いていれば新しい分類）
    original: str  # 元の分類の鍵（上書きが無ければ今の分類と同じ）
    example: str = ""  # 当たるコマンドの例（確認の窓に出す）

    def to_dict(self) -> dict[str, str]:
        return {
            "os": self.os, "ident": self.ident, "file": self.file, "section": self.section, "item": self.item, "note": self.note,
            "conditions": self.conditions, "category": self.category, "category_label": category_label(self.category),
            "original": self.original, "original_label": category_label(self.original), "example": self.example,
        }


def example_of_entry(entry: Entry) -> str:
    """項目に当たるコマンドの例（コマンド名・サブコマンドの最初の言い換え・必要なオプション）。確認の窓の「当たるコマンドの例」に出す。"""
    parts = [entry.commands[0].replace("*", "x")]
    if entry.subcommands:
        for word in entry.subcommands[0]:
            parts.append(word.alternatives[0].rstrip("~").replace("*", "x"))
    if entry.with_any:
        parts.append(entry.with_any[0].rstrip("*"))
    return " ".join(parts)


def describe_entry(entry: Entry) -> str:
    """項目の条件を、人が読める文にする（読むだけ。直せるのは分類だけ）。"""
    parts = [f"コマンド：{'・'.join(entry.commands)}"]
    if entry.subcommands:
        parts.append("サブコマンド：" + " ／ ".join(" ".join("|".join(word.alternatives) + ("?" if word.optional else "") for word in seq) for seq in entry.subcommands))
    if entry.with_any:
        parts.append("次のどれかを含む：" + "・".join(entry.with_any))
    if entry.without:
        parts.append("次を含まない：" + "・".join(entry.without))
    if entry.unless_all:
        parts.append("次の組が全部そろうと当たらない：" + " ／ ".join("|".join(group) for group in entry.unless_all))
    if entry.only_options is not None:
        parts.append("使えるオプション：" + ("・".join(entry.only_options) if entry.only_options else "なし"))
    if entry.value_options:
        parts.append("値を取るオプション：" + "・".join(entry.value_options))
    if entry.args_any:
        parts.append("引数のどれか：" + "・".join(entry.args_any))
    if entry.args_all:
        parts.append("引数の全部：" + "・".join(entry.args_all))
    if entry.args_none:
        parts.append("次の引数があると当たらない：" + "・".join(entry.args_none))
    if entry.min_args is not None or entry.max_args is not None:
        parts.append(f"引数の数：{entry.min_args if entry.min_args is not None else 0}〜{entry.max_args if entry.max_args is not None else '制限なし'}")
    if entry.check:
        parts.append(f"コードの判定：{entry.check}")
    return "\n".join(parts)


def _file_of(source: str) -> str:
    return source.removeprefix(USER_PREFIX)


@dataclass(frozen=True)
class _Target:
    ident: str
    file: str
    section: str
    item: str
    note: str
    conditions: str
    category: str  # 今の区分の鍵
    kind: str  # entry・net・word
    obj: Any
    example: str = ""


def _section_key(section: str) -> str | None:
    return SECTION_CATEGORY.get(section)


def _targets(rules: Rules) -> list[_Target]:
    """上書きの対象になれる項目（Linux：読み取り・変更・危険の項目。ネットワーク機器：危険・変更・宛先つきの参照系の項目と、参照系の語）。"""
    found: list[_Target] = []
    if rules.network is None:
        for entries, key in ((rules.read, "read"), (rules.change, "change"), (rules.danger, "danger"), (rules.unknown_entries, "unknown")):
            for entry in entries:
                if entry.ident and (_section_key(entry.section) is not None):
                    found.append(_Target(entry.ident, _file_of(entry.source), entry.section, entry.item, entry.note, describe_entry(entry), key, "entry", entry, example_of_entry(entry)))
        return found
    net = rules.network
    for items, key in ((net.danger, "danger"), (net.change, "change"), (net.read_targets, "read"), (net.read_items, "read"), (net.unknown, "unknown")):
        for item in items:
            if item.ident and _section_key(item.section) is not None:
                found.append(_Target(item.ident, _file_of(item.source), item.section, item.item, item.note, f"語の並び：{item.item}（縮めた形にも当たる）", key, "net", item, item.item))
    for word in net.read_words:
        ident = net.read_word_ids.get(word, "")
        if ident:
            found.append(_Target(ident, f"{rules.os_kind}.yaml", READ_WORDS_SECTION, word, "", f"先頭の語が {word}（縮めた形にも当たる。2語目から後ろは見ない）", "read", "word", word, word))
    return found


def _ref(rules: Rules, target: _Target, original: Mapping[str, str]) -> RuleRef:
    return RuleRef(rules.os_kind, target.ident, target.file, target.section, target.item, target.note, target.conditions, target.category,
                   original.get(target.ident, target.category), target.example)


def list_refs(rules: Rules, overrides: Sequence[RuleOverride] = ()) -> tuple[RuleRef, ...]:
    """上書きの対象になれる項目を全部。``rules`` は、``overrides`` を当てたあとの一覧（「今の分類」は上書き後、「元の分類」は上書きの元）。"""
    original = {item.ident: item.original for item in overrides}
    return tuple(_ref(rules, target, original) for target in _targets(rules))


def find_ref(rules: Rules, ident: str, overrides: Sequence[RuleOverride] = ()) -> RuleRef | None:
    """識別子の項目を、今の一覧から引き直す。無ければ None。"""
    original = {item.ident: item.original for item in overrides}
    for target in _targets(rules):
        if target.ident == ident:
            return _ref(rules, target, original)
    return None


def search_refs(rules: Rules, text: str, overrides: Sequence[RuleOverride] = ()) -> tuple[RuleRef, ...]:
    """項目の文・説明・ファイル名に ``text`` を含む項目を探す（大文字小文字は区別しない。空なら全部）。"""
    needle = text.strip().casefold()
    return tuple(ref for ref in list_refs(rules, overrides) if not needle or needle in f"{ref.item} {ref.note} {ref.file} {ref.conditions}".casefold())


def refs_for_reasons(rules: Rules, entry_ids: Sequence[str], overrides: Sequence[RuleOverride] = ()) -> tuple[RuleRef, ...]:
    """分類の理由に出た項目の識別子から、項目を引く（コマンドから当たった行を探す。順は理由の順、重なりは1つにする）。"""
    wanted = list(dict.fromkeys(entry_ids))
    original = {item.ident: item.original for item in overrides}
    by_id = {target.ident: target for target in _targets(rules)}
    return tuple(_ref(rules, by_id[ident], original) for ident in wanted if ident in by_id)


# ---------------------------------------------------------------------------
# 一覧に当てる
# ---------------------------------------------------------------------------


def _error(item: RuleOverride, message: str) -> UserRuleError:
    return UserRuleError(OVERRIDES_LABEL, f"{item.os}・{item.item}（{item.file}）", message)


def apply_overrides(rules: Rules, overrides: Sequence[RuleOverride]) -> Rules:
    """効かせる上書きを一覧に当てる。対象の項目を元の区分から外し、新しい区分へ入れて、理由の文に「（利用者の上書き：変更→参照系）」が付くようにする。

    使わない上書き（OS が違う・対象が見つからない・元の分類が今の分類と違う・同じ項目への2つ目）は、``Rules.user_errors`` に足す。
    """
    targets = {target.ident: target for target in _targets(rules)}
    errors: list[UserRuleError] = []
    moves: list[tuple[_Target, RuleOverride]] = []
    seen: set[str] = set()
    for item in overrides:
        if item.os != rules.os_kind:
            continue
        target = targets.get(item.ident)
        if item.ident in seen:
            errors.append(_error(item, "同じ項目への上書きが2つあります（後ろのものを使いません）"))
        elif target is None:
            errors.append(_error(item, "対象の項目が今の一覧に見つかりません（同梱の一覧が改訂された可能性があります。この上書きは使いません）"))
        elif target.category != item.original:
            errors.append(_error(item, f"元の分類が今の一覧と違います（今は「{category_label(target.category)}」。この上書きは使いません）"))
        else:
            seen.add(item.ident)
            moves.append((target, item))
    if not moves and not errors:
        return rules
    moved_ids = {target.ident for target, _ in moves}
    result = replace(rules, user_errors=(*rules.user_errors, *errors), applied_overrides=tuple(item for _, item in moves))
    if not moves:
        return result
    if rules.network is None:
        return _apply_entries(result, moves, moved_ids)
    return _apply_network(result, moves, moved_ids)


def _apply_entries(rules: Rules, moves: list[tuple[_Target, RuleOverride]], moved_ids: set[str]) -> Rules:
    lists: dict[str, list[Entry]] = {
        "read": [entry for entry in rules.read if entry.ident not in moved_ids],
        "change": [entry for entry in rules.change if entry.ident not in moved_ids],
        "danger": [entry for entry in rules.danger if entry.ident not in moved_ids],
        "unknown": [entry for entry in rules.unknown_entries if entry.ident not in moved_ids],
    }
    for target, item in moves:
        lists[item.new].append(replace(target.obj, override_note=item.note))
    return replace(rules, read=tuple(lists["read"]), change=tuple(lists["change"]), danger=tuple(lists["danger"]), unknown_entries=tuple(lists["unknown"]))


def _apply_network(rules: Rules, moves: list[tuple[_Target, RuleOverride]], moved_ids: set[str]) -> Rules:
    net = rules.network
    assert net is not None
    lists: dict[str, list[NetItem]] = {
        "danger": [item for item in net.danger if item.ident not in moved_ids],
        "change": [item for item in net.change if item.ident not in moved_ids],
        "unknown": [item for item in net.unknown if item.ident not in moved_ids],
    }
    read_items = [item for item in net.read_items if item.ident not in moved_ids]
    read_targets = [item for item in net.read_targets if item.ident not in moved_ids]
    read_words = [word for word in net.read_words if net.read_word_ids.get(word, "") not in moved_ids]
    for target, item in moves:
        if target.kind == "word":
            word = str(target.obj)
            moved = NetItem(words=(word,), source=f"{rules.os_kind}.yaml", section=READ_WORDS_SECTION, ident=target.ident, override_note=item.note)
        else:
            moved = replace(target.obj, override_note=item.note)
        if item.new == "read":
            read_items.append(moved)
        else:
            lists[item.new].append(moved)
    new_net = replace(
        net, danger=tuple(lists["danger"]), change=tuple(lists["change"]), unknown=tuple(lists["unknown"]), read_items=tuple(read_items),
        read_targets=tuple(read_targets), read_words=tuple(read_words),
    )
    return replace(rules, network=new_net)
