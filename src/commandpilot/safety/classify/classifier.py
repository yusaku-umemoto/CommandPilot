"""1行のコマンドを、決まった一覧で分類する（ADR-0014 決定1〜4。REQ-36）。

入力は1行のコマンドの文字と、分類に要る情報（一覧・管理の経路）。出力は分類と印と理由。LLM・端末・送信の経路・時刻・乱数・外の状態は使わない
（同じ入力には必ず同じ結果を返す）。LLM の見立ては分類を下げることに使わない（ADR-0014 決定1）。

当てる順（1つのコマンドについて）：前に付くもの（sudo など）を外す → 印を全部調べる → 危険の一覧 → 読み取りの一覧 → 変更の一覧 → どれでもなければ「分類不明」。
危険に当たれば読み取りの一覧は見ない。``;``・``&&``・``||`` でつないだ行は、部分ごとに分類して、いちばん重いもの（危険 → わからない → 変更 → 読み取り）を採り、
印は全部を合わせる。**引数の中の文字列には当てない**（照らすのは、コマンド名・サブコマンドの位置の語・オプションの語・位置引数の形だけ。
例外は URL の形と秘密ファイルのパスで、これは引数の語も照らす）。
リダイレクトは、``2>/dev/null``（``2> /dev/null`` を含む）と ``2>&1`` の2つの形だけ、読み取りから外す記号に数えない（ほかは書き先で危険・変更にする）。
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from fnmatch import fnmatchcase

from commandpilot.safety.classify.checks import CheckContext, names_private_ssh_file, path_matches_target
from commandpilot.safety.classify.lexer import MAX_LINE_LENGTH, Parsed, Redirect, Simple, parse
from commandpilot.safety.classify.loader import Rules
from commandpilot.safety.classify.management import touches_management
from commandpilot.safety.classify.matcher import Entry, entry_matches, entry_positionals
from commandpilot.safety.classify.network import classify_network, classify_network_batch
from commandpilot.safety.classify.secrets import secret_match
from commandpilot.safety.classify.types import (
    MARK_ORDER,
    UNKNOWN_MANAGEMENT,
    Category,
    Classification,
    ManagementPath,
    Mark,
    NeverEndsExample,
    Reason,
    StandingRead,
    heavier,
)
from commandpilot.safety.classify.wrappers import WRAPPER_NAMES, command_name, unwrap

MAX_SUBSTITUTION_DEPTH = 8
ROUGH_SECTION = "読めない行の中の危険"  # 理由の区分の名前（粗く区切る決まり。決定者 2026-12-09）
# 粗く区切るときの区切り：つなぎ・括弧・リダイレクト・置き換え・展開・引用符・\\・空白以外の制御文字
_ROUGH_QUOTES = re.compile(r"['\"\\\\]")
_ROUGH_SEPARATORS = re.compile(r"[;|&()<>`{}$'\"\\\x00-\x08\x0e-\x1f\x7f]")
TRUSTED_DIRS = frozenset({"/bin", "/usr/bin", "/sbin", "/usr/sbin", "/usr/local/bin", "/usr/local/sbin"})
PART = "パーツ"  # 一覧の外の決まり（パーツのコード）
DANGER_WORD_SECTION = "後半に危険なコマンド名を含む"  # 理由の区分の名前（網の目の決まり）
STANDING_SECTION = "許可リスト（常に許可）"  # 理由の区分の名前（REQ-63）
OPAQUE_SECTION = "内容を判定できない実行"  #理由の区分の名前（承認の画面・rules check・作業記録に出る）
PORT_PROBE_SECTION = "承認（外部への送信）"  # 理由の区分の名前（REQ-66）
PORT_PROBE_TEXT = "宛先とポート1つを調べるだけの nc -z なので、承認必須「外部への送信」を当てません（印は残します。決定者の決定 2026-11-22）"
PORT_PROBE_COMMANDS = frozenset({"nc", "ncat", "netcat"})
_PORT = re.compile(r"[0-9]+")
_SECTION_LABEL ={"read": "参照系", "danger": "危険", "change": "変更", "pipe_filters": "パイプの右に許す道具"}


@dataclass
class _Acc:
    """分類を集める入れ物（部分ごとの結果を合わせる）。"""

    category: Category | None = None
    marks: set[Mark] = field(default_factory=set)
    reasons: list[Reason] = field(default_factory=list)
    examples: list[NeverEndsExample] = field(default_factory=list)
    shell_changes: bool = False
    opaque: bool = False  # 中身の見えない実行に当たった（ADR-0030 決定1）
    # 判定役に聞いてよい行かを決めるための印（ADR-0030 決定1。REQ-38）。「分類不明」の理由が、一覧のどれにも当たらないことだけか
    list_miss: bool = False  # 一覧のどれにも当たらない段があった
    other_unknown: bool = False  # それ以外の理由で「分類不明」になった（展開・記号・語に分けられない・パイプの右の道具など）
    blocked: bool = False  # 書き先のリダイレクト・``;``・``&&``・``||`` でつないだ行
    danger_words: list[str] = field(default_factory=list)  # 一覧に当たらない行の2語目以降にある、危険の一覧のコマンド名
    standing: StandingRead | None = None  # 「常に承認」に当たった部分（REQ-63）
    standing_candidates: list[tuple[str, ...]] = field(default_factory=list)  # 「常に承認」の申し出の対象になれる部分の語の並び

    def raise_to(self, category: Category) -> None:
        self.category = category if self.category is None else heavier(self.category, category)

    def unknown(self, reason: Reason | None = None) -> None:
        """一覧に当たらないこと以外の理由で、「分類不明」にする。"""
        self.other_unknown = True
        self.raise_to(Category.UNKNOWN)
        if reason is not None:
            self.reason(reason)

    def reason(self, reason: Reason) -> None:
        if reason not in self.reasons:
            self.reasons.append(reason)

    def mark(self, mark: Mark, reason: Reason) -> None:
        self.marks.add(mark)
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
            and not self.shell_changes
            and not self.danger_words
            and self.standing is None
        )
        return Classification(
            command=line,
            category=category,
            marks=tuple(mark for mark in MARK_ORDER if mark in self.marks),
            reasons=tuple(self.reasons),
            never_ends_examples=tuple(self.examples),
            shell_changes=self.shell_changes,
            opaque=self.opaque,
            judge_eligible=eligible,
            danger_words=tuple(self.danger_words),
            standing=self.standing,
            standing_candidates=tuple(self.standing_candidates),
            unmatched=category is Category.UNKNOWN and self.list_miss and not self.other_unknown and not self.opaque and not self.shell_changes
            and not self.danger_words and self.standing is None,
        )


def _stdin_terminal(simple: Simple, right: bool) -> bool:
    """段の標準入力が端末のままか（パイプの左の段で、``<``・``0<``・``<&`` などの入力のリダイレクトが無い）。"""
    return not right and not any("<" in redirect.op for redirect in simple.redirects)


def _is_harmless_stderr_redirect(redirect: Redirect) -> bool:
    """読み取りから外す記号に数えないリダイレクト（ADR-0014 注記。この2つの形だけ）。

    ``2>/dev/null``（記号と先の間の空白はあってよい）と ``2>&1``（空白なし）。先は、行に書かれたままの文字が ``/dev/null``・``1`` と
    1文字も違わないときだけ（引用符・``\\``・ブレース・ワイルドカードを使った形、``/dev/null2`` などは許さない）。
    """
    if redirect.target is None:
        return False
    if redirect.op == "2>":
        return redirect.raw_target == "/dev/null"
    if redirect.op == "2>&":
        return redirect.raw_target == "1" and not redirect.spaced
    return False


def _redirect_text(redirect: Redirect) -> str:
    return f"{redirect.op}{' ' if redirect.spaced else ''}{redirect.raw_target}"


def _entry_reason(entry: Entry, section: str, text: str) -> Reason:
    note = f"（{entry.note}）" if entry.note else ""
    over = f"（ユーザーの上書き：{entry.override_note}）" if entry.override_note else ""
    return Reason(entry.source, section, entry.item, f"{text}{note}{over}", entry.ident)


def classify(
    line: str,
    *,
    rules: Rules,
    management: ManagementPath = UNKNOWN_MANAGEMENT,
    prompt_mode: str | None = None,
    standing_reads: Sequence[StandingRead] = (),
) -> Classification:
    """1行のコマンドを分類する。``management`` を省略すると「管理の経路が分からない」として判定する（安全側）。

    ``prompt_mode`` は、プロンプトのモードの部分（``R1(config-if)#`` なら ``config-if``）。ネットワーク機器の一覧（機種 cisco-ios）のときだけ使う
    （Linux では使わない。Linux の分類は変わらない。REQ-47）。ネットワーク機器の一覧は ``network.py`` で照らす（管理の経路は「分からない」扱いだけ）。

    ``standing_reads`` は「常に承認」で覚えたもの（REQ-63。Linux の一覧だけが使う。ネットワーク機器の一覧は使わない）。1つのパイプだけの行で、
    パイプの左の1つのコマンドが、どの一覧にも無い名前で、元の語の並びの先頭が覚えたものと同じなら、その部分を読み取りにする（``Classification.standing``）。
    印・リダイレクト・``$( )``・``$`` の展開・``;``・``&&``・パイプの右の道具など、ほかの決まりは今までどおり後から効く。
    """
    if rules.network is not None:
        return classify_network(line, rules, prompt_mode)
    acc = _Acc()
    worker = _Classifier(rules, management, tuple(standing_reads))
    try:
        worker.line(line, acc, 0)
    except RecursionError:
        # 入れ子の上限（lexer の MAX_NESTING）で先に止まるはずだが、念のため：例外を外へ出さず「分類不明」にする（2026-12-09 のバグ調査の直し）
        acc = _Acc()
        acc.unknown(Reason(PART, "当て方", "入れ子", "入れ子が深すぎて語に分けられません。参照系にしません"))
        worker._marks_from_words(line[:MAX_LINE_LENGTH].split(), acc)
    result = acc.result(line)
    if worker.port_probe(line, acc):
        reason = Reason(PART, PORT_PROBE_SECTION, "nc -z", PORT_PROBE_TEXT)
        result = replace(result, reasons=(*result.reasons, reason), port_probe=True)
    return result


def classify_batch(
    lines: Sequence[str],
    *,
    rules: Rules,
    management: ManagementPath = UNKNOWN_MANAGEMENT,
    prompt_mode: str | None = None,
    reply: str | None = None,
    standing_reads: Sequence[StandingRead] = (),
) -> tuple[Classification, ...]:
    """続けて送る複数の行を分類する（送信ゲートが使う）。Linux では1行ずつの分類と同じ結果。

    ネットワーク機器の一覧（cisco-ios）では、まとまりの中の設定モード・line の中・tclsh の中を追う（``network.classify_network_batch``）。
    ``reply`` は確認の質問への答え。cisco-ios だけが使う（``configure`` だけの行に答えを付けて分類し直す。REQ-49）。Linux は受け取っても使わない。
    """
    if rules.network is not None:
        return classify_network_batch(lines, rules, prompt_mode, reply)
    return tuple(classify(line, rules=rules, management=management, standing_reads=standing_reads) for line in lines)


class _Classifier:
    def __init__(self, rules: Rules, management: ManagementPath, standing_reads: tuple[StandingRead, ...] = ()) -> None:
        self.rules = rules
        self.management = management
        self.standing_reads = standing_reads
        self.standing_ok = False  # 「常に承認」を当てられる行か（1つのパイプだけで、$( ) の中ではない）
        self.rough = False  # 粗く区切った部分を分類している最中か（その中では、もう一度粗く区切らない）
        self.context = CheckContext(danger_targets=rules.target_patterns())
        # 行の中の cd・pushd で移った先（秘密ファイルの印を、相対のパスにも当てるため。cd /etc && cat shadow。None は移っていない）
        self.cwd: str | None = None

    # ---- 行 ----

    def line(self, line: str, acc: _Acc, depth: int) -> None:
        if depth > MAX_SUBSTITUTION_DEPTH:
            acc.unknown(Reason(PART, "当て方", "$( )", f"$( ) やバッククォートの入れ子が {MAX_SUBSTITUTION_DEPTH} 段を超えています"))
            return
        parsed = parse(line)
        for problem in parsed.problems:
            acc.unknown(Reason(PART, "当て方", "語に分けられない・決められない形", problem))
        if parsed.aborted:
            acc.unknown()
            self._marks_from_words(parsed.loose_words, acc, track_cd=True)
            self._rough_danger(line, acc, "語に分けられない行")
            return
        if not parsed.pipelines and not parsed.problems:
            acc.unknown(Reason(PART, "当て方", "空の行", "コマンドがありません"))
            return
        if len(parsed.pipelines) > 1:  # ;・&&・||・& でつないだ行は、判定役に聞かない（ADR-0030 決定1）
            acc.blocked = True
        previous = self.standing_ok
        self.standing_ok = depth == 0 and len(parsed.pipelines) == 1 and not parsed.background and not parsed.problems
        self._pipelines(parsed, acc)
        if parsed.background:
            acc.unknown(Reason(PART, "当て方", "&", "後ろで動かす（&）形は、結果が見えないので、参照系にしません"))
        for inner in parsed.substitutions:
            acc.unknown(Reason(PART, "当て方", "$( )・バッククォート", "コマンドの置き換え（$( ) かバッククォート）を含むので、参照系にしません。中身も分類しました"))
            self.line(inner, acc, depth + 1)
        self.standing_ok = previous

    def _pipelines(self, parsed: Parsed, acc: _Acc) -> None:
        for pipeline in parsed.pipelines:
            for position, stage in enumerate(pipeline.stages):
                self.simple(stage, acc, right=position > 0)
                self._track_cd([word.text for word in stage.words])

    def _track_cd(self, words: Sequence[str]) -> None:
        """``cd``・``pushd`` の行き先を覚える（引数なしは家のフォルダ。``cd -`` は分からないので忘れる）。"""
        if not words or command_name(words[0]) not in ("cd", "pushd"):
            return
        targets = [word for word in words[1:] if not word.startswith("-") or word == "-"]
        target = targets[0] if targets else "~"
        if target == "-":
            self.cwd = None
        elif target.startswith(("/", "~")):
            self.cwd = target
        else:
            self.cwd = posixpath.join(self.cwd or "", target)

    def _with_cwd(self, text: str) -> list[str]:
        """``cd`` で移った先から見た、相対のパスの語（``=`` の右側も）。移っていなければ空。"""
        if self.cwd is None:
            return []
        result = []
        for part in (text, text.split("=", 1)[1] if "=" in text else ""):
            if part and not part.startswith(("/", "~", "$", "-")):
                result.append(posixpath.join(self.cwd, part))
        return result

    # ---- 読めない行の中の危険（決定者 2026-12-09）----

    def _rough_danger(self, text: str, acc: _Acc, what: str) -> None:
        """読めない行の中に、危険の一覧に当たる部分があれば「危険」にする。

        語に分けられない行や、前に付く変数（``PAGER='sh -c …'`` など）で何が動くか決められない行は「分類不明」になる。そのため、承認モードが自動で
        「分類不明」の承認を切っていると、中に ``rm -rf /`` があっても OK なしで送られてしまう。そこで、行を記号（つなぎ・括弧・リダイレクト・
        展開・引用符など）で粗く区切り（引用符と \\ を消してから区切ったものも見る）、区切った部分のどの語からでもコマンドが始まるものとして、ふつうの決まりで分類する。どこかが「危険」なら
        行を「危険」にする（多めに付く側に倒す。一覧の条件はそのまま効くので、``rm`` だけの部分は危険にならない）。「危険」以外の結果は使わない。
        """
        if self.rough:
            return
        self.rough = True
        previous = self.standing_ok
        try:
            unquoted = _ROUGH_QUOTES.sub("", text)  # 'r'm・r\\m のように引用符と \\ でつないだ語も、1語として見る
            segments = [*_ROUGH_SEPARATORS.split(text), *_ROUGH_SEPARATORS.split(unquoted)]
            for segment in dict.fromkeys(segments):
                words = segment.split()
                for start in range(len(words)):
                    part = " ".join(words[start:])
                    sub = _Acc()
                    self.line(part, sub, MAX_SUBSTITUTION_DEPTH)
                    if sub.category is Category.DANGER:
                        acc.raise_to(Category.DANGER)
                        acc.reason(Reason(PART, ROUGH_SECTION, part,
                                          f"{what}を記号で粗く区切ると、危険に当たる部分（{part}）があるので、「危険」にします"))
                        return
        finally:
            self.rough = False
            self.standing_ok = previous

    # ---- 印（語から）----

    def _marks_from_words(self, texts: Iterable[str], acc: _Acc, *, track_cd: bool = False) -> None:
        """語から印を付ける。``track_cd`` は、語に分けられなかった行の粗い語で、``cd <先>`` の並びを追うとき。"""
        previous = ""
        for text in texts:
            if track_cd and previous in ("cd", "pushd"):
                self._track_cd([previous, text])
            previous = text
            lowered = text.lower()
            for scheme, source in self.rules.url_schemes:
                position = lowered.find(scheme)
                while position >= 0:
                    if position == 0 or not lowered[position - 1].isalnum():
                        acc.mark(Mark.EXTERNAL_SEND, Reason(source, "フラグ（外部への送信）", scheme, f"行の中に {scheme} の形があります（外部への送信）"))
                        break
                    position = lowered.find(scheme, position + 1)
            external = secret_match(text, tuple(pattern for pattern, _ in self.rules.external_paths))
            if external is not None:
                source = next(src for pattern, src in self.rules.external_paths if pattern == external)
                acc.mark(Mark.EXTERNAL_SEND, Reason(source, "フラグ（外部への送信）", external, f"外部へ接続するパスの形（{external}）があります（bash はこのパスで外部へ接続する）"))
            secret_patterns = tuple(pattern for pattern, _ in self.rules.secret_paths)
            hit = next((found for candidate in (text, *self._with_cwd(text)) if (found := secret_match(candidate, secret_patterns)) is not None), None)
            if hit is not None:
                source = next(src for pattern, src in self.rules.secret_paths if pattern == hit)
                acc.mark(Mark.SECRET_FILE, Reason(source, "フラグ（秘密ファイル）", hit, f"秘密ファイルの形（{hit}）に当たります。出力は LLM に送信しません"))
            elif any(names_private_ssh_file((candidate,), self.context) for candidate in (text, *self._with_cwd(text))):
                # 秘密鍵の名前は自由に付けられる（~/.ssh/mykey）。.ssh の中の、公開しても困らない名前以外のファイル（2026-12-09 のバグ調査の直し）
                acc.mark(Mark.SECRET_FILE, Reason(PART, "フラグ（秘密ファイル）", "~/.ssh/*",
                                                  f"{text} は .ssh の中のファイル（known_hosts・authorized_keys・config・*.pub 以外）で、秘密鍵かもしれません。出力は LLM に送信しません"))

    # ---- 1つの段 ----

    def simple(self, simple: Simple, acc: _Acc, *, right: bool) -> None:
        redirects: list[Redirect] = []
        for redirect in simple.redirects:
            if _is_harmless_stderr_redirect(redirect):
                acc.reason(Reason(PART, "当て方", redirect.op, f"{_redirect_text(redirect)} はエラーの出力を捨てる（またはふつうの出力に混ぜる）だけなので、記号に数えません"))
            else:
                redirects.append(redirect)
        if redirects:  # 書き先などのリダイレクトがある行は、判定役に聞かない（ADR-0030 決定1）
            acc.blocked = True
        texts = [word.text for word in simple.words]
        texts += [redirect.target.text for redirect in redirects if redirect.target is not None]
        self._marks_from_words(texts, acc)
        category = Category.READ
        if simple.words:
            category = self._command(simple, acc, right=right)
        elif not redirects:
            acc.other_unknown = True
            category = Category.UNKNOWN
        for redirect in redirects:
            category = heavier(category, self._redirect(redirect, acc))
        acc.raise_to(category)

    def _redirect(self, redirect: Redirect, acc: _Acc) -> Category:
        if redirect.target is not None:
            external = secret_match(redirect.target.text, tuple(pattern for pattern, _ in self.rules.external_paths))
            if external is not None:  # /dev/tcp/ホスト/ポートなど：読む向きでも外へつなぐので、読み取りにしない
                acc.reason(Reason(PART, "当て方", external, f"{redirect.op} の先 {redirect.target.text} は外部へ接続するパスなので、参照系にしません"))
                acc.other_unknown = True
                return Category.UNKNOWN
        if not redirect.writes:
            return Category.READ
        target = redirect.target.text if redirect.target is not None else ""
        hit = path_matches_target(target, self.rules.target_patterns()) if target else None
        if hit is not None:
            source = next(src for pattern, src in self.rules.danger_targets if pattern == hit)
            acc.reason(Reason(source, "危険（書き先）", hit, f"{redirect.op} の書き先 {target} が、危険な書き先の形（{hit}）に当たります"))
            return Category.DANGER
        acc.reason(Reason(PART, "当て方", redirect.op, f"出力のリダイレクト（{redirect.op}）でファイルに書くので、参照系にしません（変更）"))
        if redirect.target is not None and redirect.target.has_expansion:
            acc.other_unknown = True
            return Category.UNKNOWN
        return Category.CHANGE

    # ---- 1つのコマンド ----

    def _command(self, simple: Simple, acc: _Acc, *, right: bool) -> Category:
        unwrapped = unwrap(simple.words)
        for step in unwrapped.steps:
            acc.reason(Reason(PART, "前に付くもの", step.split()[0], step))
        if unwrapped.shell_change:
            acc.shell_changes = True
        if unwrapped.unknown is not None:
            acc.other_unknown = True
            acc.reason(Reason(PART, "当て方", "前に付くもの", unwrapped.unknown))
            # 後ろのコマンドは決められないが、印は取りこぼさない（どの語からでもコマンドが始まるものとして調べる。多めに付く側に倒す）
            for start in range(len(unwrapped.words)):
                self._entry_marks(command_name(unwrapped.words[start].text), tuple(w.text for w in unwrapped.words[start + 1 :]), Category.UNKNOWN, False, acc)
            self._rough_danger(" ".join(word.text for word in unwrapped.words), acc, "前に付くもので何が動くか決められない行")
            return Category.UNKNOWN
        if unwrapped.bare is not None:
            acc.reason(Reason(PART, "当て方", unwrapped.bare, f"単独の {unwrapped.bare} は環境や設定を表示するだけなので、参照系です"))
            if unwrapped.bare == "env":  # 環境変数を全部出す（printenv と同じ。トークンや鍵が入っていることがある）
                acc.mark(Mark.SECRET_FILE, Reason(PART, "フラグ（秘密ファイル）", "env", "単独の env は環境変数を全部出します（トークンやパスワードが入っていることがあります）。出力は LLM に送信しません"))
            return Category.READ
        words = unwrapped.words
        name_text = words[0].text
        name = command_name(name_text)
        args = tuple(word.text for word in words[1:])
        hit = self._standing_part(unwrapped, name_text, name, args, acc, right=right)
        if hit is not None:  # 「常に承認」に当たった部分：読み取り（印・リダイレクトなど、ほかの決まりは行の側で今までどおり効く）
            acc.standing = acc.standing or hit
            acc.reason(Reason("許可リスト", STANDING_SECTION, hit.text(), f"許可リスト（フォルダ「{hit.folder}」）の「{hit.text()}」に一致しました"))
            self._entry_marks(name, args, Category.READ, unwrapped.timeout, acc, stdin_terminal=_stdin_terminal(simple, right))
            return Category.READ
        category = self._category(words, name_text, name, args, acc, right=right)
        category = heavier(category, self._expansion_floor(words, acc))
        opaque = self._opaque(name_text, name, args, unwrapped.wrappers, acc)
        if opaque:  # 中身の見えない実行：「分類不明」を下限にする（危険・変更はそのまま。印も今までどおり調べる）
            category = heavier(category, Category.UNKNOWN)
        if name == "xargs":
            category = heavier(category, self._xargs_following(args, acc))
        self._entry_marks(name, args, category, unwrapped.timeout, acc, stdin_terminal=_stdin_terminal(simple, right))
        return category

    def _expansion_floor(self, words, acc: _Acc) -> Category:  # noqa: ANN001
        if any(word.has_expansion for word in words[1:]):
            acc.other_unknown = True
            acc.reason(Reason(PART, "当て方", "$", "引数に $ の展開があり、中身が決められないので、参照系にしません"))
            return Category.UNKNOWN
        return Category.READ

    # ---- 中身の見えない実行（ADR-0030 決定1。REQ-38）----

    def _opaque(self, name_text: str, name: str, args: tuple[str, ...], wrappers: tuple[str, ...], acc: _Acc) -> bool:
        """中身の見えない実行に当たるか。当たれば、どの形に当たったかを理由に足し、結果の ``opaque`` を真にする。"""
        rules = self.rules
        found = False
        if rules.opaque_dirs and "/" in name_text:
            directory = name_text.rsplit("/", 1)[0]
            if directory not in {path for path, _ in rules.opaque_dirs}:
                found = True
                shown = "・".join(path for path, _ in rules.opaque_dirs)
                acc.reason(Reason(rules.opaque_dirs[0][1], OPAQUE_SECTION, name_text,
                                  f"{name_text} は決まった場所（{shown}）の外のパスで呼ぶので、内容を判定できません。LLM に問い合わせず「分類不明」にします"))
        for entry in rules.opaque:
            if entry_matches(entry, name, args, self.context):
                found = True
                acc.reason(_entry_reason(entry, OPAQUE_SECTION, f"内容を判定できない実行の一覧（{entry.source}）の「{entry.item}」に当たりました。LLM に問い合わせず「分類不明」にします"))
        prefixes = {prefix: source for prefix, source in rules.opaque_prefixes}
        for wrapper in wrappers:
            if wrapper in prefixes:
                found = True
                acc.reason(Reason(prefixes[wrapper], OPAQUE_SECTION, wrapper,
                                  f"{wrapper} の後ろにコマンドがあり、内容を判定できなくなります。後ろも分類しましたが、LLM に問い合わせず「分類不明」を下限にします"))
        if found:
            acc.opaque = True
        return found

    def _xargs_following(self, args: tuple[str, ...], acc: _Acc) -> Category:
        """``xargs`` の後ろのコマンドは決められないので、どの語から始まるとみても、危険の一覧と印を調べる（厳しい側。``unwrapped.unknown`` の印の調べ方と同じ）。"""
        category = Category.UNKNOWN
        for start in range(len(args)):
            name = command_name(args[start])
            rest = args[start + 1 :]
            danger = self._first_match(self.rules.danger, name, rest)
            if danger is not None:
                acc.reason(_entry_reason(danger, "危険", f"xargs の後ろが {name} だとすると、危険の一覧（{danger.source}）の「{danger.item}」に当たります"))
                category = Category.DANGER
            self._entry_marks(name, rest, Category.UNKNOWN, False, acc)
        return category

    def _first_match(self, entries: tuple[Entry, ...], name: str, args: tuple[str, ...], mode: str = "strict") -> Entry | None:
        """``mode`` は照らし方（matcher の説明。読み取りの一覧は read、変更の一覧は plain、ほかは strict）。"""
        for entry in entries:
            if entry_matches(entry, name, args, self.context, mode):
                return entry
        return None

    def _category(self, words, name_text: str, name: str, args: tuple[str, ...], acc: _Acc, *, right: bool) -> Category:  # noqa: ANN001
        if words[0].has_glob or words[0].has_expansion or "{" in name_text:
            acc.other_unknown = True
            acc.reason(Reason(PART, "当て方", name_text, "コマンド名に $ かワイルドカードがあり、何を動かすか決められません"))
            return Category.UNKNOWN
        danger = self._first_match(self.rules.danger, name, args)
        if danger is not None:
            acc.reason(_entry_reason(danger, "危険", f"危険の一覧（{danger.source}）の「{danger.item}」に当たりました"))
            return Category.DANGER
        trusted = "/" not in name_text or name_text.rsplit("/", 1)[0] in TRUSTED_DIRS
        pipe_word = right and name in self.rules.pipe_words
        if right and trusted:
            filter_entry = self._first_match(self.rules.pipe_filters, name, args, "read")
            if filter_entry is not None:
                acc.reason(_entry_reason(filter_entry, "パイプの右に許す道具", f"パイプの右に許す道具（{filter_entry.source}）の「{filter_entry.item}」に当たりました"))
                return Category.READ
        category = self._lists(name_text, name, args, acc, trusted)
        if pipe_word:
            acc.blocked = True  # パイプの右が書き出す道具の行は、判定役に聞かない
            acc.reason(Reason("common.yaml", "パイプの右", name, f"パイプの右の {name} は、書き出す道具なので、変更以上です"))
            return heavier(category, Category.CHANGE)
        if right:
            acc.other_unknown = True
            acc.reason(Reason(PART, "当て方", name, "パイプの右が行を絞る道具ではないので、参照系にしません（少なくとも「分類不明」）"))
            return heavier(category, Category.UNKNOWN)
        return category

    def _lists(self, name_text: str, name: str, args: tuple[str, ...], acc: _Acc, trusted: bool) -> Category:
        override = self._first_match(self.rules.unknown_entries, name, args)
        if override is not None:  # 利用者の上書きで「分類不明」にした項目（REQ-84。危険の次・参照系の前。判定役には回さない）
            acc.other_unknown = True
            acc.reason(_entry_reason(override, "分類不明（上書き）", f"分類不明の上書き（{override.source}）の「{override.item}」に当たりました。LLM に問い合わせず「分類不明」にします"))
            return Category.UNKNOWN
        read = self._first_match(self.rules.read, name, args, "read")
        if read is not None:
            if trusted:
                acc.reason(_entry_reason(read, "参照系", f"参照系の一覧（{read.source}）の「{read.item}」に当たりました"))
                return Category.READ
            acc.other_unknown = True
            acc.reason(Reason(PART, "当て方", name_text, f"{name} は参照系の一覧にありますが、決まったフォルダ以外のパスなので中身が分からず、参照系にしません"))
        change = self._first_match(self.rules.change, name, args, "plain")
        if change is not None:
            acc.reason(_entry_reason(change, "変更", f"変更の一覧（{change.source}）の「{change.item}」に当たりました"))
            return Category.CHANGE
        acc.list_miss = True
        acc.reason(Reason(PART, "当て方", name_text, "どのルールにも一致しないため「分類不明」（変更として扱います）"))
        self._danger_names_after(args, acc)
        return Category.UNKNOWN

    def _danger_names_after(self, args: tuple[str, ...], acc: _Acc) -> None:
        """網の目の決まり：一覧に当たらない行の2語目以降に、危険の一覧のコマンド名が1つの語として現れたら、判定役には回さない（「分類不明」のまま）。

        語は今の分け方のまま（引用符の中の文字列は1語で、語として数えない）。比べるときは、語のパスを外した名前（``/usr/sbin/reboot`` → ``reboot``）。
        危険の一覧は、既定の一覧と利用者の追加の両方。読み取りの一覧に当たる行の分類は変えない（ここは一覧に当たらないときだけ通る）。
        """
        for word_name, pattern in self._danger_names(args):
            if word_name not in acc.danger_words:
                acc.danger_words.append(word_name)
                acc.reason(Reason(PART, DANGER_WORD_SECTION, word_name,
                                  f"後ろの語 {word_name} は、危険の一覧のコマンド名（{pattern}）です。何を動かすか決められないので、LLM に問い合わせず「分類不明」にします"))

    def _danger_names(self, args: tuple[str, ...]) -> list[tuple[str, str]]:
        """2語目以降にある、危険の一覧のコマンド名（(語の名前, 当たった形)の並び）。"""
        patterns = tuple(dict.fromkeys(command for entry in self.rules.danger for command in entry.commands))
        found: list[tuple[str, str]] = []
        for word in args:
            word_name = command_name(word)
            for pattern in patterns:
                if fnmatchcase(word_name, pattern):
                    found.append((word_name, pattern))
                    break
        return found

    # ---- 宛先とポート1つの nc -z（REQ-66）----

    def port_probe(self, line: str, acc: _Acc) -> bool:
        """宛先とポート1つを確かめるだけの ``nc -z`` か（決定者 2026-11-22。真なら承認必須「外部への送信」を当てない。印は残す）。

        すべて満たすときだけ真（厳しい側）：行がコマンド1つだけ（パイプ・``;``・``&&``・``&``・``$( )``・語に分けられない形が無い）／
        リダイレクトは ``2>/dev/null``・``2>&1`` だけ／最初の語がそのまま nc・ncat・netcat（前に付くもの・パスで呼ぶ形は除く）／
        どの語にも ``$`` の展開・ワイルドカードが無い／分類が読み取りで、読み取りの一覧の「-z」の項目に当たり、付いた印は「外部への送信」だけ／
        位置引数が2個で、2つ目が 1〜65535 の10進の数だけ（範囲・サービス名・0・65536 は偽）。
        """
        if acc.category is not Category.READ or acc.marks - {Mark.EXTERNAL_SEND} or acc.shell_changes or acc.opaque or acc.standing is not None:
            return False
        parsed = parse(line)
        if parsed.problems or parsed.aborted or parsed.background or parsed.substitutions or len(parsed.pipelines) != 1:
            return False
        stages = parsed.pipelines[0].stages
        if len(stages) != 1 or not all(_is_harmless_stderr_redirect(redirect) for redirect in stages[0].redirects):
            return False
        words = stages[0].words
        if not words or words[0].text not in PORT_PROBE_COMMANDS or any(word.has_glob or word.has_expansion for word in words):
            return False
        name = words[0].text
        args = tuple(word.text for word in words[1:])
        entry = self._first_match(self.rules.read, name, args, "read")
        if entry is None or entry.with_any != ("-z",) or not set(entry.commands) & PORT_PROBE_COMMANDS:
            return False
        positionals = entry_positionals(entry, args)
        return len(positionals) == 2 and _PORT.fullmatch(positionals[1]) is not None and 1 <= int(positionals[1]) <= 65535

    # ---- 常に承認（REQ-63）----

    def _listed_names(self) -> tuple[str, ...]:
        """どれかの一覧（読み取り・変更・危険・中身の見えない実行・パイプの右・印・管理の経路）に名前が書かれたコマンド。"""
        rules = self.rules
        groups = (
            rules.read, rules.change, rules.danger, rules.opaque, rules.pipe_filters, rules.external_send, rules.secret_commands,
            rules.heavy_read, rules.never_ends, rules.connection_loss, rules.unknown_entries,  # REQ-84：上書きで分類不明にした項目も、一覧に書かれた名前
        )
        names = [command for group in groups for entry in group for command in entry.commands]
        names += [command for command, _ in rules.unknown_path_commands]
        names += list(rules.pipe_words)
        names += [prefix for prefix, _ in rules.opaque_prefixes]
        names += list(WRAPPER_NAMES)
        return tuple(dict.fromkeys(names))

    def _standing_part(self, unwrapped, name_text: str, name: str, args: tuple[str, ...], acc: _Acc, *, right: bool) -> StandingRead | None:  # noqa: ANN001
        """「常に承認」の対象になれる部分か見て、なれるなら申し出の対象に足す。覚えたものに当たればそれを返す。

        対象：1つのパイプだけの行（``;``・``&&``・``||``・``&``・``$( )`` の中は外す）の、パイプの左のコマンドで、前に付くもの・名前=値が無く、
        コマンド名とどの引数にも ``$`` の展開・ワイルドカードが無く、名前がどの一覧にも書かれておらず、2語目以降に危険のコマンド名が無いもの。
        比べるのは、部分の元の語の並び（パスで呼ぶときはパスのままの語）だけ。
        """
        if not self.standing_ok or right:
            return None
        if unwrapped.steps or unwrapped.wrappers or unwrapped.shell_change or unwrapped.unknown is not None:
            return None
        words = unwrapped.words
        if any(word.has_glob or word.has_expansion for word in words) or "{" in name_text:
            return None
        if any(fnmatchcase(name, pattern) for pattern in self._listed_names()):
            return None
        if self._danger_names(args):
            return None
        texts = tuple(word.text for word in words)
        acc.standing_candidates.append(texts)
        for standing in self.standing_reads:
            if standing.matches(texts):
                return standing
        return None

    # ---- 印（コマンドから）----

    def _entry_marks(self, name: str, args: tuple[str, ...], category: Category, ends_by_time: bool, acc: _Acc, *, stdin_terminal: bool = False) -> None:
        """印を付ける。``stdin_terminal`` は、この段の標準入力が端末のままか（ファイルを渡さない ``cat`` などの「終わらない」の印に使う）。"""
        rules = self.rules
        for entry in rules.external_send:
            if entry_matches(entry, name, args, self.context):
                acc.mark(Mark.EXTERNAL_SEND, _entry_reason(entry, "フラグ（外部への送信）", f"外部への送信の一覧（{entry.source}）の「{entry.item}」に当たりました"))
        for entry in rules.secret_commands:
            if entry_matches(entry, name, args, self.context):
                acc.mark(Mark.SECRET_FILE, _entry_reason(entry, "フラグ（秘密ファイル）", f"秘密ファイルを出すコマンド（{entry.source}）の「{entry.item}」に当たりました。出力は LLM に送信しません"))
        for entry in rules.heavy_read:
            if entry_matches(entry, name, args, self.context):
                acc.mark(Mark.HEAVY_READ, _entry_reason(entry, "フラグ（高負荷の参照系）", f"高負荷の参照系の一覧（{entry.source}）の「{entry.item}」に当たりました"))
        if not ends_by_time:
            stdin_context = replace(self.context, stdin_terminal=stdin_terminal)
            for entry in rules.never_ends:
                if entry_matches(entry, name, args, stdin_context):
                    acc.mark(Mark.NEVER_ENDS, _entry_reason(entry, "フラグ（終了しない）", f"終了しない形式の一覧（{entry.source}）の「{entry.item}」に当たりました。回数や時間を付けて実行し直します"))
                    for before, after in entry.examples:
                        example = NeverEndsExample(before, after)
                        if example not in acc.examples:
                            acc.examples.append(example)
        self._connection_loss(name, args, category, acc)

    def _connection_loss(self, name: str, args: tuple[str, ...], category: Category, acc: _Acc) -> None:
        management = self.management
        for entry in self.rules.connection_loss:
            if not entry_matches(entry, name, args, self.context):
                continue
            if entry.when == "touches_management" and not touches_management(args, management):
                continue
            why = "管理の経路に触るので" if management.known else "管理の経路が分からないので"
            acc.mark(Mark.CONNECTION_LOSS, _entry_reason(entry, "フラグ（接続が切れるおそれ）", f"{why}、接続が切れるおそれの一覧（{entry.source}）の「{entry.item}」に当たりました"))
        if not management.known and category is not Category.READ:
            for command, source in self.rules.unknown_path_commands:
                if name == command:
                    acc.mark(
                        Mark.CONNECTION_LOSS,
                        Reason(source, "フラグ（接続が切れるおそれ）", command, f"管理の経路が分からないので、IF・経路・ファイアウォールに触る {command} の変更は全部このフラグを付けます"),
                    )
                    break
