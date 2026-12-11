"""ネットワーク機器（Cisco IOS・IOS-XE。機種 cisco-ios）の1行の分類（ADR-0014 決定1〜5、ADR-0030 決定1・6。REQ-47）。

Linux の部品（シェルの文法で語に分ける ``classifier.py``）は使わない。Cisco のコマンドは、小文字にして ``?`` を取り除き
（IOS は ``?`` でヘルプを出したあと同じ行の続きを打てる：``rel?oad`` は ``reload`` として動く）、空白で語に分けて照らす。
``|`` はほかの文字にくっついていても1語にする。端末にも送信の経路にも LLM にもつながない（同じ入力には必ず同じ結果）。

照らす順（設定モードの外）：
  URL の形（外への送信の印）→ パイプの右 → 危険 → 中身の見えない実行 → 終わらない → 外への送信の語の並び（``write network``。REQ-50）
  → 変更 → （どれにも当たらない行だけ）読み取り → わからない。
読み取りは最後で、危険・変更・印・中身の見えない実行を上書きしない。
外への送信の語の並び（``cisco-ios.yaml`` の ``marks.external_send.words``）は、危険・変更と同じ縮めの決まりで照らし、印だけを付ける（分類は上げない）。
設定モードかどうかの分かれ道より前に照らすので、まとまりの中の行・``do wr net`` にも付く。

縮めた形の当て方（決定者の決定 2026-11-18。行の語が一覧の語の頭の部分であれば当たる。行の語の数が一覧の語の数より少なければ当たらない）：
- 危険・変更・中身の見えない実行・接続が切れるおそれ・終わらない：1語目は2文字以上、2語目から後ろは1文字以上
  （一覧の語がその長さより短ければ、その語は完全一致。``no`` は ``no`` のみ）
- 読み取り：``show`` は2文字以上、``display`` は3文字以上。写し元に新しい語が足されたときは縮めを当てない（完全一致）
- つなぎの間だけの設定：どの語も3文字以上（一覧の語が3文字未満なら完全一致。数字だけの語は完全一致）。語の数も同じ
- 重い読み取り：読み取りに当たった行で、1語目が ``show`` の2文字以上の縮めで、2語目から後ろが一覧の語の頭の部分
- パイプの右：``include``・``exclude``・``begin``・``section`` は1文字以上の縮めも読み取りのまま。``redirect``・``tee``・``append`` は
  1文字以上の縮めも外への送信（変更以上）。それ以外（``count``・``format`` など）は読み取りにせず、判定役にも回さない
縮め方の長さは、写したデータ（``unisonpilot_read``）には入れず、このファイルの決まった値にする。

プロンプトにモードがあり ``config`` を含まないとき（``R1(tcl)#``・``cs-server``・``cfg-crypto-trans``・``ca-trustpoint`` など）は、ふだんのプロンプトではないので、
読み取りの一覧（show・display・つなぎの間だけの設定）に照らさず「分類不明」にする（判定役にも回さない。ADR-0030 決定1・決定6。Tcl の中では
``;`` が区切り・``[ ]`` がコマンドの実行になるため）。危険・変更・印は今までどおり照らして、重いほうを採る。

プロンプトのモードが ``tcl``（``R1(tcl)#``。大文字小文字は区別しない）のときは、全部の行を「中身の見えない実行」（判定役に回さず「分類不明」が下限）にする
（REQ-48。危険・印は今までどおり照らして重いほうを採る）。まとまりの中で ``conf t`` などが続いても外さない。

接続を終えるコマンド（``logout``・``exit``・``quit``・``disconnect``。``cisco-ios.yaml`` の ``session_end``）は「変更」＋「接続が切れるおそれ」の印。
``exit`` は設定モードの中では当てない（1つ前のモードへ戻るだけ）。ただしまとまりの中で、設定モードの中の ``end``・``exit`` が先に出たあとの行には当てる。

設定モード（プロンプトのモードの部分に ``config`` を含む、またはまとまりの中で ``configure`` の後ろ）の行は、一覧によらず「変更」を下限にする。
危険の一覧は設定モードの中でも照らす（重いほうを採る）。``do <コマンド>`` は後ろのコマンドを設定モードの外の行として分類し直す。

改行・制御文字・``;`` を含む行（2026-12-09 のバグ調査の直し）：改行は機器にとって Enter（次のコマンド）、Ctrl-C・Ctrl-Z などの制御文字は
中断・モードの切り替えになる。``;`` は IOS では区切りではないが、``;`` を区切りにする機種の一覧に当てたときに見逃さないよう、同じに扱う。
そうした文字で区切った部分ごとに分類して重いほうを採り、「分類不明」を下限にする（判定役には回さない）。

確認の質問への答え（REQ-49）：``configure`` だけの行に答えが付いているときは、「``configure`` ＋答え」の1行として分類し直し、元の分類と重いほうを採る
（``classify_network_batch`` の説明を見る）。答えが ``memory``・``network``・``overwrite-network``（縮めた形を含む）なら危険の一覧に当たる。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

from commandpilot.safety.classify.checks import CheckContext
from commandpilot.safety.classify.matcher import Entry, entry_matches
from commandpilot.safety.classify.secrets import secret_match
from commandpilot.safety.classify.types import (
    MARK_ORDER,
    Category,
    Classification,
    Mark,
    NeverEndsExample,
    Reason,
    heavier,
)

if TYPE_CHECKING:
    from commandpilot.safety.classify.loader import Rules

PART: Final = "パーツ"
SOURCE_DEFAULT: Final = "cisco-ios.yaml"
OPAQUE_SECTION: Final = "内容を判定できない実行"
DANGER_WORD_SECTION: Final = "後半に危険なコマンド名を含む"
REPLY_SECTION: Final = "確認プロンプトへの応答"
REPLY_REASON_TEXT: Final = (
    "configure だけの行は、機器が設定の読み込み元を確認してきます。事前に指定した応答を付けた1行（configure ＋応答）として分類し直し、重いほうを採りました"
)
TCL_MODE: Final = "tcl"  # プロンプトのモードがこれのとき（R1(tcl)#）は、全部の行を中身の見えない実行にする

# 縮め方の長さの決まり（写したデータには入れない）
FIRST_MIN: Final = 2
REST_MIN: Final = 1
READ_FIRST_MIN: Final = {"show": 2, "display": 3}
# read_with_target（ping・traceroute）の1つ目の引数がこれなら宛先ではない（プロトコル・VRF を選ぶと、宛先を対話で聞く拡張モードに入る）。
# コマンド名は縮めた形を当てない（縮めずに書いた形だけを読み取りにする）
TARGET_NOT_ADDRESS: Final = frozenset({"ip", "ipv6", "vrf", "clns", "atm", "mpls", "tag", "appletalk", "decnet", "ipx", "vines", "xns", "srb", "apollo", "cmdp"})
SESSION_MIN: Final = 3
PIPE_MIN: Final = 1
# 1行の中の区切り（改行・制御文字・;）。タブは空白として扱う
_LINE_BREAKS: Final = re.compile(r"[\x00-\x08\x0a-\x1f\x7f;]")


@dataclass(frozen=True)
class NetItem:
    """Cisco の一覧の1項目（語の並び・説明）。"""

    words: tuple[str, ...]
    note: str = ""
    examples: tuple[tuple[str, str], ...] = ()
    except_session: bool = False  # つなぎの間だけの設定に当たる行は除く（terminal）
    outside_config_only: bool = False  # 設定モードの中では当てない（session_end の exit。既定の一覧だけで使える）
    source: str = SOURCE_DEFAULT
    section: str = ""
    ident: str = ""  # 項目の識別子（REQ-84）
    override_note: str = ""  # 利用者の上書きで区分が変わった項目の、「変更→参照系」の形の文（REQ-84）

    @property
    def item(self) -> str:
        return " ".join(self.words)


@dataclass(frozen=True)
class NetworkRules:
    """cisco-ios.yaml と利用者の追加から読んだ中身。"""

    read_words: tuple[str, ...] = ()
    read_pipe_words: tuple[str, ...] = ()
    session_lines: tuple[str, ...] = ()
    heavy: tuple[str, ...] = ()
    danger: tuple[NetItem, ...] = ()
    change: tuple[NetItem, ...] = ()
    opaque: tuple[NetItem, ...] = ()
    loss_config: tuple[NetItem, ...] = ()
    never_ends: tuple[NetItem, ...] = ()
    session_end: tuple[NetItem, ...] = ()  # 接続を終えるコマンド（変更＋接続が切れるおそれ）
    external_send: tuple[NetItem, ...] = ()  # URL が無くても外への送信の印を付ける語の並び（既定の一覧だけ。REQ-50）
    read_targets: tuple[NetItem, ...] = ()  # 宛先つきのときだけ読み取り（ping・traceroute。既定の一覧だけ。決定者の決定 2026-11-20）
    read_word_ids: Mapping[str, str] = field(default_factory=dict)  # 参照系の語 → 識別子（REQ-84）
    read_items: tuple[NetItem, ...] = ()  # 利用者の上書きで「参照系」にした項目（REQ-84。危険・変更・印に当たらなかった行だけに照らす）
    unknown: tuple[NetItem, ...] = ()  # 利用者の上書きで「分類不明」にした項目（REQ-84。危険の次・変更の前に照らす。判定役には回さない）
    error_patterns: tuple[str, ...] = ()  # 機器のエラーの形（結果の検査が使う。分類には使わない）

    def danger_first_words(self) -> tuple[str, ...]:
        """1語だけの危険の項目の語（網の目の決まりで、後ろの語として現れたら判定役に回さない）。"""
        return tuple(dict.fromkeys(item.words[0] for item in self.danger if len(item.words) == 1))


# ---------------------------------------------------------------------------
# 語に分ける・照らす
# ---------------------------------------------------------------------------


def tokens_of(line: str) -> list[str]:
    """小文字にして ``?`` を取り除き、空白で語に分ける。``|`` は1語にする。"""
    text = line.lower().replace("?", "").replace("|", " | ")
    return text.split()


def _segments(tokens: Sequence[str]) -> list[list[str]]:
    result: list[list[str]] = [[]]
    for token in tokens:
        if token == "|":
            result.append([])
        else:
            result[-1].append(token)
    return result


def prefix_match(item_words: Sequence[str], words: Sequence[str], first_min: int = FIRST_MIN, rest_min: int = REST_MIN) -> bool:
    """行の語が、一覧の語の頭の部分であれば当たる。行の語の数が一覧の語の数より少なければ当たらない。"""
    if len(words) < len(item_words):
        return False
    for position, (item_word, word) in enumerate(zip(item_words, words, strict=False)):
        need = min(first_min if position == 0 else rest_min, len(item_word))
        if len(word) < need or not item_word.startswith(word):
            return False
    return True


def session_match(session_words: Sequence[str], words: Sequence[str]) -> bool:
    """つなぎの間だけの設定に、行全体が当たるか（語の数も同じ。各語3文字以上の縮め。数字だけの語は完全一致）。"""
    if len(session_words) != len(words):
        return False
    for session_word, word in zip(session_words, words, strict=True):
        if session_word.isdigit():
            if word != session_word:
                return False
            continue
        need = min(SESSION_MIN, len(session_word))
        if len(word) < need or not session_word.startswith(word):
            return False
    return True


def _is_short(word: str, base: str, minimum: int) -> bool:
    return len(word) >= min(minimum, len(base)) and base.startswith(word)


def is_abbreviation_of(word: str, base: str, minimum: int = FIRST_MIN) -> bool:
    """``word`` が ``base`` の頭の部分（``minimum`` 文字以上）か。"""
    return bool(word) and _is_short(word, base, minimum)


# ---------------------------------------------------------------------------
# 結果を集める
# ---------------------------------------------------------------------------


@dataclass
class _Acc:
    category: Category | None = None
    marks: set[Mark] = field(default_factory=set)
    reasons: list[Reason] = field(default_factory=list)
    examples: list[NeverEndsExample] = field(default_factory=list)
    opaque: bool = False
    list_miss: bool = False
    other_unknown: bool = False
    blocked: bool = False
    danger_words: list[str] = field(default_factory=list)

    def raise_to(self, category: Category) -> None:
        self.category = category if self.category is None else heavier(self.category, category)

    def reason(self, reason: Reason) -> None:
        if reason not in self.reasons:
            self.reasons.append(reason)

    def mark(self, mark: Mark, reason: Reason) -> None:
        self.marks.add(mark)
        self.reason(reason)

    def unknown(self, reason: Reason) -> None:
        """一覧に当たらないこと以外の理由で、「分類不明」にする（判定役に回さない）。"""
        self.other_unknown = True
        self.raise_to(Category.UNKNOWN)
        self.reason(reason)

    def result(self, line: str) -> Classification:
        category = self.category if self.category is not None else Category.UNKNOWN
        eligible = (
            category is Category.UNKNOWN
            and self.list_miss
            and not self.other_unknown
            and not self.blocked
            and not self.opaque
            and not self.marks
            and not self.danger_words
        )
        return Classification(
            command=line,
            category=category,
            marks=tuple(mark for mark in MARK_ORDER if mark in self.marks),
            reasons=tuple(self.reasons),
            never_ends_examples=tuple(self.examples),
            shell_changes=False,
            opaque=self.opaque,
            judge_eligible=eligible,
            danger_words=tuple(self.danger_words),
            unmatched=category is Category.UNKNOWN and self.list_miss and not self.other_unknown and not self.opaque and not self.danger_words,
        )


def _entry_reason(entry: Entry, section: str, text: str) -> Reason:
    note = f"（{entry.note}）" if entry.note else ""
    over = f"（ユーザーの上書き：{entry.override_note}）" if entry.override_note else ""
    return Reason(entry.source, section, entry.item, f"{text}{note}{over}", entry.ident)


def _item_reason(item: NetItem, section: str, text: str) -> Reason:
    note = f"（{item.note}）" if item.note else ""
    over = f"（ユーザーの上書き：{item.override_note}）" if item.override_note else ""
    return Reason(item.source, section, item.item, f"{text}{note}{over}", item.ident)


# ---------------------------------------------------------------------------
# 1行
# ---------------------------------------------------------------------------


class _Line:
    def __init__(self, rules: Rules, *, config: bool, loss_all: bool, other_mode: str | None = None, after_exit: bool = False) -> None:
        assert rules.network is not None
        self.rules = rules
        self.net: NetworkRules = rules.network
        self.config = config
        self.loss_all = loss_all
        self.after_exit = after_exit  # まとまりの中で、設定モードの中の end・exit が先に出た（設定モードを抜けたかもしれない）
        self.other_mode = other_mode  # config を含まないモード名（tcl・cs-server など）。あれば読み取りの一覧に照らさない
        self.context = CheckContext(danger_targets=rules.target_patterns())

    def run(self, tokens: list[str], acc: _Acc, *, config: bool, loss_all: bool, depth: int = 0) -> None:
        if not tokens:
            acc.unknown(Reason(PART, "当て方", "空の行", "コマンドがありません"))
            return
        if tokens[0] == "do" and depth < 8:
            rest = tokens[1:]
            if rest:
                acc.reason(Reason(PART, "設定モード", "do", "do の後ろのコマンドを、設定モードの外の行として分類し直しました（do に「変更」の下限は付けません）"))
                self.run(rest, acc, config=False, loss_all=False, depth=depth + 1)
                return
            if config:
                acc.raise_to(Category.CHANGE)
                acc.reason(Reason(PART, "設定モード", "do", "設定モードの中の行は、一覧によらず変更です"))
            else:
                acc.unknown(Reason(PART, "当て方", "do", "do の後ろにコマンドがありません"))
            return
        segments = _segments(tokens)
        first, rights = segments[0], segments[1:]
        if any(not segment for segment in segments):
            acc.unknown(Reason(PART, "当て方", "|", "パイプの前後に何も無い区間があるので、参照系にしません"))
        if any(">" in token for token in tokens):
            acc.unknown(Reason(PART, "当て方", ">", "「>」を含む語があり、書き出しかもしれないので、参照系にしません"))
        if any("{{" in token for token in tokens):
            acc.unknown(Reason(PART, "当て方", "{{", "「{{」を含む語があり、中身が決められないので、参照系にしません"))
        self._marks_from_tokens(tokens, acc)
        self._pipes(rights, acc)
        if not first:
            return
        self._lists(first, acc, config=config, loss_all=loss_all)

    # ---- 印（語から）----

    def _marks_from_tokens(self, tokens: Iterable[str], acc: _Acc) -> None:
        rules = self.rules
        for text in tokens:
            for scheme, source in rules.url_schemes:
                position = text.find(scheme)
                while position >= 0:
                    if position == 0 or not text[position - 1].isalnum():
                        acc.mark(Mark.EXTERNAL_SEND, Reason(source, "フラグ（外部への送信）", scheme, f"行の中に {scheme} の形があります（外部への送信）"))
                        break
                    position = text.find(scheme, position + 1)
            external = secret_match(text, tuple(pattern for pattern, _ in rules.external_paths))
            if external is not None:
                source = next(src for pattern, src in rules.external_paths if pattern == external)
                acc.mark(Mark.EXTERNAL_SEND, Reason(source, "フラグ（外部への送信）", external, f"外部へ接続するパスの形（{external}）があります"))
            hit = secret_match(text, tuple(pattern for pattern, _ in rules.secret_paths))
            if hit is not None:
                source = next(src for pattern, src in rules.secret_paths if pattern == hit)
                acc.mark(Mark.SECRET_FILE, Reason(source, "フラグ（秘密ファイル）", hit, f"秘密ファイルの形（{hit}）に当たります。出力は LLM に送信しません"))

    # ---- パイプの右 ----

    def _pipes(self, rights: list[list[str]], acc: _Acc) -> None:
        for segment in rights:
            if not segment:
                continue  # 空の区間は run が「分類不明」にしている
            word = segment[0]
            write = next((name for name in self.rules.pipe_words if is_abbreviation_of(word, name, PIPE_MIN)), None)
            if write is not None:
                acc.blocked = True
                acc.mark(Mark.EXTERNAL_SEND, Reason("common.yaml", "パイプの右", write,
                                                    f"パイプの右の {word}（{write}）は、書き出す道具なので、外部への送信で、変更以上です"))
                acc.raise_to(Category.CHANGE)
                continue
            if any(is_abbreviation_of(word, name, PIPE_MIN) for name in self.net.read_pipe_words):
                acc.reason(Reason(SOURCE_DEFAULT, "パイプの右", word, f"パイプの右の {word} は、行を絞る語なので、参照系のままです"))
                continue
            acc.unknown(Reason(PART, "当て方", word, f"パイプの右の {word} は、行を絞る語ではないので、参照系にしません。LLM にも問い合わせず、人に確認します"))

    # ---- 最初の区間 ----

    def _lists(self, first: list[str], acc: _Acc, *, config: bool, loss_all: bool) -> None:
        net, rules = self.net, self.rules
        name, args = first[0], tuple(first[1:])
        danger_hit = False
        for item in net.danger:
            if prefix_match(item.words, first):
                danger_hit = True
                acc.reason(_item_reason(item, "危険", f"危険の一覧（{item.source}）の「{item.item}」に当たりました"))
        for entry in rules.danger:  # 利用者の user-rules/common.yaml（1語目をコマンド名として照らす）
            if entry_matches(entry, name, args, self.context):
                danger_hit = True
                acc.reason(_entry_reason(entry, "危険", f"危険の一覧（{entry.source}）の「{entry.item}」に当たりました"))
        if danger_hit:
            acc.raise_to(Category.DANGER)
        self._override_unknown(first, name, args, acc)
        self._opaque(first, acc)
        self._never_ends(first, acc)
        self._entry_marks(name, args, acc)
        self._external_words(first, acc)
        self._session_end(first, acc, config=config)
        if config:
            acc.raise_to(Category.CHANGE)
            acc.reason(Reason(PART, "設定モード", "(config", "設定モードの中の行は、一覧によらず変更です"))
            self._config_loss(first, acc, loss_all)
            return
        session = any(session_match(line.split(), first) for line in net.session_lines)
        for item in net.change:
            if prefix_match(item.words, first):
                if item.except_session and session:
                    acc.reason(_item_reason(item, "変更", f"「{item.item}」ですが、つなぎの間だけの設定に当たるので、変更には数えません"))
                    continue
                acc.raise_to(Category.CHANGE)
                acc.reason(_item_reason(item, "変更", f"変更の一覧（{item.source}）の「{item.item}」に当たりました"))
        if acc.category is not None or acc.marks:
            return  # 危険・変更・中身の見えない実行・印に当たった行は、読み取りの一覧に照らさない
        if self.other_mode is not None:
            # プロンプトにモードがあり config を含まない（tcl・cs-server・cfg-crypto-trans・ca-trustpoint など）：ふだんのプロンプトではないので、
            # 読み取りの一覧に照らさない（ADR-0030 決定1・決定6）。Tcl の中では ; が区切り・[ ] がコマンドの実行になる。判定役にも回さない
            acc.unknown(Reason(PART, "当て方", f"({self.other_mode}", f"プロンプトのモード（{self.other_mode}）はふだんのプロンプトではないので、"
                                                                 "参照系の一覧に照らしません。LLM にも問い合わせず「分類不明」にします（危険・変更・フラグは照らしました）"))
            return
        target_item = self._read_with_target(first)
        if target_item is not None:
            acc.raise_to(Category.READ)
            acc.reason(_item_reason(target_item, "参照系", f"宛先つきの参照系の一覧（{target_item.source}）の「{target_item.item}」に当たりました"))
            return
        for item in self.net.read_items:  # 利用者の上書きで「参照系」にした項目（REQ-84）
            if prefix_match(item.words, first):
                acc.raise_to(Category.READ)
                acc.reason(_item_reason(item, "参照系", f"参照系の上書き（{item.source}）の「{item.item}」に当たりました"))
                return
        read_word = self._is_read(first, session)
        if read_word is not None:
            acc.raise_to(Category.READ)
            acc.reason(Reason(SOURCE_DEFAULT, "参照系", name, "参照系の一覧（UnisonPilot の read-common.yaml）に当たりました（縮めた形を含む）。2語目から後ろは見ません",
                              self.net.read_word_ids.get(read_word, "")))
            for heavy in net.heavy:
                if prefix_match(heavy.split(), first):
                    acc.mark(Mark.HEAVY_READ, Reason(SOURCE_DEFAULT, "フラグ（高負荷の参照系）", heavy, f"高負荷の参照系の一覧の「{heavy}」に当たりました"))
            return
        acc.list_miss = True
        acc.raise_to(Category.UNKNOWN)
        acc.reason(Reason(PART, "当て方", name, "どのルールにも一致しないため「分類不明」（変更として扱います）"))
        self._danger_names_after(first, acc)

    def _read_with_target(self, first: list[str]) -> NetItem | None:
        """ping・traceroute など、宛先（1つ目の引数）があるときだけ読み取りにする項目に当たるか。コマンド名は縮めない形だけ。
        宛先が無い・1つ目の引数がプロトコルや VRF の語（対話の拡張モードに入る）なら当たらない（「分類不明」のまま判定役へ）。"""
        if len(first) < 2 or first[1] in TARGET_NOT_ADDRESS:
            return None
        for item in self.net.read_targets:
            if len(item.words) == 1 and first[0] == item.words[0]:
                return item
        return None

    def _is_read(self, first: list[str], session: bool) -> str | None:
        """読み取りの語に当たるか。当たった語（つなぎの間だけの設定は空の文字）を返す。当たらなければ None。"""
        if session:
            return ""
        word = first[0]
        for read_word in self.net.read_words:
            minimum = READ_FIRST_MIN.get(read_word, len(read_word))
            if len(word) >= minimum and read_word.startswith(word):
                return read_word
        return None

    def _override_unknown(self, first: list[str], name: str, args: tuple[str, ...], acc: _Acc) -> None:
        """利用者の上書きで「分類不明」にした項目（REQ-84）。当たれば「分類不明」にして、判定役には回さない。"""
        for item in self.net.unknown:
            if prefix_match(item.words, first):
                acc.unknown(_item_reason(item, "分類不明（上書き）", f"分類不明の上書き（{item.source}）の「{item.item}」に当たりました。LLM に問い合わせず「分類不明」にします"))
        for entry in self.rules.unknown_entries:
            if entry_matches(entry, name, args, self.context):
                acc.unknown(_entry_reason(entry, "分類不明（上書き）", f"分類不明の上書き（{entry.source}）の「{entry.item}」に当たりました。LLM に問い合わせず「分類不明」にします"))

    def _opaque(self, first: list[str], acc: _Acc) -> None:
        name, args = first[0], tuple(first[1:])
        found = False
        for item in self.net.opaque:
            if prefix_match(item.words, first):
                found = True
                acc.reason(_item_reason(item, OPAQUE_SECTION, f"内容を判定できない実行の一覧（{item.source}）の「{item.item}」に当たりました。LLM に問い合わせず「分類不明」にします"))
        for entry in self.rules.opaque:
            if entry_matches(entry, name, args, self.context):
                found = True
                acc.reason(_entry_reason(entry, OPAQUE_SECTION, f"内容を判定できない実行の一覧（{entry.source}）の「{entry.item}」に当たりました。LLM に問い合わせず「分類不明」にします"))
        if found:
            acc.opaque = True
            acc.raise_to(Category.UNKNOWN)

    def _never_ends(self, first: list[str], acc: _Acc) -> None:
        name, args = first[0], tuple(first[1:])
        for item in self.net.never_ends:
            if prefix_match(item.words, first):
                acc.mark(Mark.NEVER_ENDS, _item_reason(item, "フラグ（終了しない）", f"終了しない形式の一覧（{item.source}）の「{item.item}」に当たりました。回数や時間を付けて実行し直します"))
                for before, after in item.examples:
                    example = NeverEndsExample(before, after)
                    if example not in acc.examples:
                        acc.examples.append(example)
        for entry in self.rules.never_ends:
            if entry_matches(entry, name, args, self.context):
                acc.mark(Mark.NEVER_ENDS, _entry_reason(entry, "フラグ（終了しない）", f"終了しない形式の一覧（{entry.source}）の「{entry.item}」に当たりました。回数や時間を付けて実行し直します"))
                for before, after in entry.examples:
                    example = NeverEndsExample(before, after)
                    if example not in acc.examples:
                        acc.examples.append(example)

    def _session_end(self, first: list[str], acc: _Acc, *, config: bool) -> None:
        """接続を終えるコマンド（logout・exit・quit・disconnect）：変更の下限と、接続が切れるおそれの印。判定役には回さない。

        ``outside_config_only`` の項目（exit）は、設定モードの中では当てない（1つ前のモードへ戻るだけ）。ただし、まとまりの中で設定モードの中の
        end・exit が先に出たあとは当てる（その前に設定モードを抜けているかもしれない。決定者の決定 2026-11-18）。
        """
        for item in self.net.session_end:
            if not prefix_match(item.words, first):
                continue
            if item.outside_config_only and config and not self.after_exit:
                acc.reason(_item_reason(item, "フラグ（接続が切れるおそれ）", f"「{item.item}」ですが、設定モードの中なので、接続を終えるコマンドには数えません（変更です）"))
                continue
            acc.raise_to(Category.CHANGE)
            acc.mark(Mark.CONNECTION_LOSS, _item_reason(item, "フラグ（接続が切れるおそれ）",
                                                        f"接続を終えるコマンドの一覧（{item.source}）の「{item.item}」に当たりました。接続が切れるおそれがあります"
                                                        + ("（まとまりの中で、先に設定モードの end か exit が出ています）" if item.outside_config_only and config else "")))

    def _external_words(self, first: list[str], acc: _Acc) -> None:
        """語の並びで付ける外への送信の印（``write network``。URL が無くても、機器が送り先を聞いて外へ送る。REQ-50）。

        設定モードかどうかの分かれ道より前に照らす（まとまりの中の行・``do wr net`` にも付く）。分類は上げない（``write`` は変更の一覧に当たる）。
        """
        for item in self.net.external_send:
            if prefix_match(item.words, first):
                acc.mark(Mark.EXTERNAL_SEND, _item_reason(item, "フラグ（外部への送信）",
                                                          f"外部への送信の一覧（{item.source}）の「{item.item}」に当たりました（縮めた形を含む。URL が無くても外部へ送信します）"))

    def _entry_marks(self, name: str, args: tuple[str, ...], acc: _Acc) -> None:
        """利用者の user-rules/common.yaml のコマンドの形の印（外への送信・秘密ファイル・接続が切れるおそれ）。"""
        rules = self.rules
        for entry in rules.external_send:
            if entry_matches(entry, name, args, self.context):
                acc.mark(Mark.EXTERNAL_SEND, _entry_reason(entry, "フラグ（外部への送信）", f"外部への送信の一覧（{entry.source}）の「{entry.item}」に当たりました"))
        for entry in rules.secret_commands:
            if entry_matches(entry, name, args, self.context):
                acc.mark(Mark.SECRET_FILE, _entry_reason(entry, "フラグ（秘密ファイル）", f"秘密ファイルを出すコマンド（{entry.source}）の「{entry.item}」に当たりました。出力は LLM に送信しません"))
        for entry in rules.connection_loss:
            if entry_matches(entry, name, args, self.context):
                acc.mark(Mark.CONNECTION_LOSS, _entry_reason(entry, "フラグ（接続が切れるおそれ）", f"管理の経路が分からないので、接続が切れるおそれの一覧（{entry.source}）の「{entry.item}」に当たりました"))

    def _config_loss(self, first: list[str], acc: _Acc, loss_all: bool) -> None:
        """設定モードの中で、接続が切れるおそれの印（管理の経路は分からない扱い）。行の頭の no は外して照らす。"""
        stripped = first[1:] if first[0] == "no" and len(first) > 1 else first
        for item in self.net.loss_config:
            if prefix_match(item.words, stripped):
                acc.mark(Mark.CONNECTION_LOSS, _item_reason(item, "フラグ（接続が切れるおそれ）",
                                                            f"管理の経路が分からないので、接続が切れるおそれの一覧（{item.source}）の「{item.item}」に当たりました"))
        if loss_all:
            acc.mark(Mark.CONNECTION_LOSS, Reason(PART, "フラグ（接続が切れるおそれ）", "line", "line の中の行です。line vty と line con はプロンプトでは見分けられないので、全部このフラグを付けます"))

    def _danger_names_after(self, first: list[str], acc: _Acc) -> None:
        """網の目の決まり：一覧に当たらない行の2語目以降に、危険の1語の語（reload・erase など）がそのまま現れたら、判定役には回さない。"""
        names = self.net.danger_first_words()
        for word in first[1:]:
            if word in names and word not in acc.danger_words:
                acc.danger_words.append(word)
                acc.reason(Reason(PART, DANGER_WORD_SECTION, word, f"後ろの語 {word} は、危険の一覧の語です。何を動かすか決められないので、LLM に問い合わせず「分類不明」にします"))


# ---------------------------------------------------------------------------
# 外から使う口
# ---------------------------------------------------------------------------


def _mode_flags(prompt_mode: str | None) -> tuple[bool, bool]:
    mode = (prompt_mode or "").lower()
    return "config" in mode, "config-line" in mode


def _other_mode(prompt_mode: str | None) -> str | None:
    """プロンプトにモードがあり、config を含まないときのモード名（``tcl``・``cs-server`` など）。無い・config を含むときは None。"""
    mode = (prompt_mode or "").strip()
    return mode if mode and "config" not in mode.lower() else None


def classify_network_batch(
    lines: Sequence[str], rules: Rules, prompt_mode: str | None = None, reply: str | None = None
) -> tuple[Classification, ...]:
    """続けて送る複数の行を分類する。まとまりの中の設定モード・line の中・tclsh の中を追う（途中の end・exit ではモードを戻さない。安全側）。

    - 設定モードの外で ``configure`` を2文字以上に縮めた形の行があれば、その後ろの行は全部設定モードとして分類する
    - 設定モードの中で ``line`` を2文字以上に縮めた形の行があれば、その後ろの行に全部、接続が切れるおそれの印を付ける
    - ``tclsh`` の行の後ろは、全部「分類不明」を下限にして、判定役に回さない（Tcl の中で動くため）。プロンプトのモードが ``tcl`` のときは
      最初の行から同じ（途中で ``conf t`` などが続いても外さない）
    - 設定モードの中で ``end`` か ``exit``（2文字以上の縮めを含む）が出たら、その後ろの ``exit``・``logout``・``quit``・``disconnect`` には、
      接続が切れるおそれの印を付ける（その前に設定モードを抜けているかもしれない）。モードは戻さない
    - ``reply`` は、確認の質問への答え（REQ-49）。``configure`` だけの行（``co``・``conf``・``do conf`` を含む。後ろに語が無い行）は、機器が
      「Configuring from terminal, memory, or network [terminal]?」と聞く。答えに語があるときは、その行と答えをつないだ1行（``configure memory``）として
      同じモードの決まりで分類し直し、元の分類と重いほうを採る（答えの文字は理由に入れない）。答えが空（Enter だけ）なら分類し直さない。
      まとまりの中の ``configure`` だけの行は、どこにあっても同じように分類し直す（答えは、どの行から出た質問にも使われうる）
    """
    config, loss_all = _mode_flags(prompt_mode)
    other_mode = _other_mode(prompt_mode)
    tcl = other_mode is not None and other_mode.lower() == TCL_MODE
    tcl_reason = (
        f"プロンプトのモードが {TCL_MODE} です。Tcl の中で動くので内容を判定できません。LLM に問い合わせず「分類不明」を下限にします"
        if tcl
        else "tclsh の後ろの行は、Tcl の中で動くので内容を判定できません。LLM に問い合わせず「分類不明」を下限にします"
    )
    after_exit = False
    results: list[Classification] = []
    for line in lines:
        pieces = _LINE_BREAKS.split(line)
        merged: _Acc | None = None
        for piece in pieces:
            tokens = tokens_of(piece)
            if len(pieces) > 1 and not tokens:
                continue  # 区切りの前後の空の部分（行全体の「分類不明」は下で付ける）
            acc = _classify_tokens(rules, tokens, config=config, loss_all=loss_all, other_mode=other_mode, after_exit=after_exit,
                                   tcl=tcl, tcl_reason=tcl_reason)
            reply_tokens = _reply_tokens(tokens, reply)
            if reply_tokens:
                # configure だけの行に、確認の質問への答えが付いている：「configure ＋答え」の1行として分類し直し、元の分類と重いほうを採る
                again = _classify_tokens(rules, [*tokens, *reply_tokens], config=config, loss_all=loss_all, other_mode=other_mode,
                                         after_exit=after_exit, tcl=tcl, tcl_reason=tcl_reason)
                acc = _merge(acc, again)
                acc.reason(Reason(PART, REPLY_SECTION, "configure", REPLY_REASON_TEXT))
            merged = acc if merged is None else _merge(merged, acc)
            first = _segments(tokens)[0] if tokens and tokens[0] != "do" else []
            if first:
                if config and (is_abbreviation_of(first[0], "end") or is_abbreviation_of(first[0], "exit")):
                    after_exit = True
                if not config and is_abbreviation_of(first[0], "configure"):
                    config = True
                elif config and is_abbreviation_of(first[0], "line"):
                    loss_all = True
                if is_abbreviation_of(first[0], "tclsh"):
                    tcl = True
                    tcl_reason = "tclsh の後ろの行は、Tcl の中で動くので内容を判定できません。LLM に問い合わせず「分類不明」を下限にします"
        if merged is None:
            merged = _Acc()
        if len(pieces) > 1:
            merged.unknown(Reason(PART, "当て方", "改行・制御文字・;", "行に改行・制御文字か ; があります。区切った部分ごとに分類して重いほうを採り、"
                                                                  "参照系にしません（LLM にも問い合わせません）"))
        results.append(merged.result(line))
    return tuple(results)


def _classify_tokens(
    rules: Rules, tokens: list[str], *, config: bool, loss_all: bool, other_mode: str | None, after_exit: bool, tcl: bool, tcl_reason: str
) -> _Acc:
    acc = _Acc()
    _Line(rules, config=config, loss_all=loss_all, other_mode=other_mode, after_exit=after_exit).run(tokens, acc, config=config, loss_all=loss_all)
    if tcl:
        acc.opaque = True
        acc.raise_to(Category.UNKNOWN)
        acc.reason(Reason(PART, OPAQUE_SECTION, TCL_MODE if other_mode is not None and other_mode.lower() == TCL_MODE else "tclsh", tcl_reason))
    return acc


def _reply_tokens(tokens: Sequence[str], reply: str | None) -> list[str]:
    """答えを付けて分類し直す行か。configure だけの行（語が1つで、configure の2文字以上の縮め。頭の do は外して見る）で、
    答えに語があるときだけ、答えの語を返す。それ以外は空。"""
    if not reply or "|" in tokens:
        return []
    words = list(tokens[1:] if tokens and tokens[0] == "do" else tokens)
    if len(words) != 1 or not is_abbreviation_of(words[0], "configure"):
        return []
    return tokens_of(reply)


def _merge(first: _Acc, second: _Acc) -> _Acc:
    """2つの分類を重いほうに合わせる（分類は重いほう、印・理由・例・危険の語は両方）。"""
    merged = _Acc()
    for acc in (first, second):
        if acc.category is not None:
            merged.raise_to(acc.category)
        merged.marks |= acc.marks
        for reason in acc.reasons:
            merged.reason(reason)
        for example in acc.examples:
            if example not in merged.examples:
                merged.examples.append(example)
        for word in acc.danger_words:
            if word not in merged.danger_words:
                merged.danger_words.append(word)
        merged.opaque = merged.opaque or acc.opaque
        merged.other_unknown = merged.other_unknown or acc.other_unknown
        merged.blocked = merged.blocked or acc.blocked
    merged.list_miss = first.list_miss and second.list_miss
    return merged


def classify_network(line: str, rules: Rules, prompt_mode: str | None = None, reply: str | None = None) -> Classification:
    """1行を分類する。``prompt_mode`` は、プロンプトのモードの部分（``R1(config-if)#`` なら ``config-if``。無ければ None）。"""
    return classify_network_batch([line], rules, prompt_mode, reply)[0]
