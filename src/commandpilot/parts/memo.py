"""調査メモ（ADR-0020 決定4、ADR-0019 決定5）：部品どうしで共有してよい唯一のもの。

中身は4つ。①機器の基本情報（項目と値）②わかった事実（ID・事実の文・根拠）③打ったコマンドの一覧（古い順）④今の仮説
（ID・仮説の文・根拠にした事実の ID）。加えて、省いたものの印（省いたコマンドの件数・省いた事実の ID）と、最後に付けた
事実と仮説の番号（省いた後・消した後も同じ ID を二度使わないため）を持つ。

- **作るのも変えるのもコードだけ。** 部品は「足すもの」（事実の文と根拠、コマンド、仮説の文など）を返すだけで、メモを書き換えない。
  足すのはこのファイルの関数だけ。どれも元のメモを書き換えず、新しいメモを返す（型は変更できない）
- ID はコードが付ける。事実は F1・F2…、仮説は H1・H2…。最後の番号に1を足す
- 上限は 8,000文字（``MEMO_LIMIT``）。数えるのは、LLM に渡す形に書き出した文（見出しと省いた印を含む）。足すたびに確かめ、
  超えたら「古い打ったコマンドの原文（要約だけ残す）→ 事実の根拠（手順N）に使われていない古い打ったコマンド → どの仮説の根拠にもなっていない
  古い事実（ID の順）」の順に1件ずつ省いて印を残す。残っている事実が指す手順のコマンドは、少なくとも要約の形で残す（2026-12-09。
  コマンドを先に全部省くと、事実の「手順N」がどのコマンドか見えず、AI が同じコマンドを打ち直そうとして止まった）。
- **事実の根拠は手順の番号で書く**（2026-12-09。決定者が NAS で試し、根拠のコマンドの全文を事実ごとに付けていたため、長いコマンドだと事実が
  20件ほどしか入らず、古い事実を省いた AI が同じコマンドを何度も打ち直した）。打ったコマンドは「手順N：要約／原文」の形で1回だけ載せ、
  事実は「（根拠：手順N）」と書く。要約は次の一手の部品がコマンドごとに返す理由（LLM をもう一度呼ばない）。手順の番号が無い事実
  （前の依頼から引き継いだもの・注記）は、根拠のコマンドを ``SOURCE_SHOWN_CHARS`` 文字で切って見せる（全文は作業記録と報告の根拠に残る）
  機器の基本情報・仮説・仮説の根拠になっている事実は省かない。省ける物を全部省いても超えるなら ``MemoLimitExceeded``
  （元のメモは変わらない。流れが「上限に来たら聞く」につなぐ）
- LLM に渡す形（``render_memo``）：事実には ID ではなく 1. 2. … の番号を付ける（LLM は番号で答え、コードが ID に直す。
  ADR-0020 決定3）。省いた後は番号と ID の数字がずれるので、対応表（``fact_ids``）を一緒に返す。文は1行にそろえる
  （事実の文の中の改行で、偽の「2. …」の行を作れないように）

伏せ字は当てない（部品のフォルダの依存の向き。ADR-0004）。**切って見せる値**（手順の番号が無い事実の根拠のコマンド・要約・原文を省いたコマンドの頭）は、
ここで切ってから ``Value`` に入れるので、既知の秘密の語が切れ目をまたぐと関所の伏せ字に当たらない。コマンドと要約は、流れが**伏せ字を当ててから**
足す（``flows/investigate.py``。「全文に伏せ字を当ててから切る」の決まり）。書き出しは、整形の文と値（``Value``）に分けた並び（``pieces``）も返す。
LLM へ渡すときは ``DataBlock.of_pieces`` に入れ、関所が値を、番号や根拠を付ける前に1つずつ伏せ字にかける
（整形した後の行では、行頭から探す伏せ字の規則が当たらず、秘密が残るため）。端末・作業記録は知らない。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from commandpilot.llm.gateway import Value

MEMO_LIMIT = 8_000
SOURCE_SHOWN_CHARS = 80  # 手順の番号が無い事実の根拠のコマンドを、メモに見せる長さ（引き継ぎの数え方も同じ長さを使う）
SUMMARY_CHARS = 80  # 打ったコマンドの要約の長さ
ORIGINAL_SHORT_CHARS = 60  # 原文を省いた古いコマンドで、要約が無いときに見せる原文の頭の長さ

FACT_ID_PATTERN = re.compile(r"F([1-9][0-9]*)")
HYPOTHESIS_ID_PATTERN = re.compile(r"H([1-9][0-9]*)")

HEADING_DEVICE = "【機器の基本情報】"
HEADING_FACTS = "【わかった事実】"
HEADING_COMMANDS = "【打ったコマンド】"
HEADING_HYPOTHESES = "【今の仮説】"
NONE_TEXT = "（なし）"


class MemoError(Exception):
    """メモの扱いの誤り（無い事実を根拠にした仮説・無い仮説を消すなど）。文は理由だけで、メモの中身は入れない。"""


class MemoLimitExceeded(MemoError):
    """省ける物を全部省いても上限を超える。文には文字数だけを書く（メモの中身は書かない）。"""

    def __init__(self, chars: int, limit: int = MEMO_LIMIT) -> None:
        super().__init__(f"調査メモが上限を超えます（{chars:,}文字。上限 {limit:,}文字。省ける物は省いてあります）")
        self.chars = chars
        self.limit = limit


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class InfoItem(_Frozen):
    """機器の基本情報の1項目（例：ホスト名 = core-sw01）。"""

    key: str = Field(min_length=1)
    value: str


class FactSource(_Frozen):
    """事実の根拠。ログなら「ファイル名＋開始行＋終了行」、機器なら「コマンド」のどちらか一方。"""

    file: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    command: str | None = None

    @model_validator(mode="after")
    def _one_form(self) -> Self:
        in_log = (self.file, self.start_line, self.end_line)
        if self.command is not None:
            if any(item is not None for item in in_log):
                raise ValueError("根拠は、ファイル名と行の範囲か、コマンドのどちらか一方だけで書いてください")
            if not self.command.strip():
                raise ValueError("根拠のコマンドが空です")
            return self
        if any(item is None for item in in_log):
            raise ValueError("根拠は、ファイル名と行の範囲（開始行・終了行）か、コマンドのどちらかで書いてください")
        assert self.file is not None and self.start_line is not None and self.end_line is not None
        if not self.file.strip():
            raise ValueError("根拠のファイル名が空です")
        if self.start_line < 1 or self.end_line < 1 or self.start_line > self.end_line:
            raise ValueError("根拠の行の範囲が正しくありません（1以上で、開始が終了より後ろにならないこと）")
        return self

    @classmethod
    def of_log(cls, file: str, start_line: int, end_line: int) -> FactSource:
        return cls(file=file, start_line=start_line, end_line=end_line)

    @classmethod
    def of_command(cls, command: str) -> FactSource:
        return cls(command=command)

    def pieces(self) -> list[str | Value]:
        """LLM に見せる根拠の文（1行）を、整形の文と値（コマンド・ファイル名）に分けた並びで返す。"""
        if self.command is not None:
            return ["コマンド「", Value(self.command), "」"]
        assert self.start_line is not None and self.end_line is not None
        lines = f"{self.start_line}行目" if self.start_line == self.end_line else f"{self.start_line}〜{self.end_line}行目"
        return [Value(self.file or ""), f" {lines}"]

    def describe(self) -> str:
        """LLM に見せる根拠の文（1行。伏せ字の前）。"""
        return "".join(piece.line if isinstance(piece, Value) else piece for piece in self.pieces())


class Fact(_Frozen):
    id: str  # F1・F2…。コードが付ける
    text: str
    source: FactSource
    steps: tuple[int, ...] = ()  # 根拠の手順の番号（あればメモには「根拠：手順N」と見せる）


class MemoCommand(_Frozen):
    """打ったコマンドの1件。メモには「手順N：要約／原文」と1回だけ見せる。上限に近づくと、古いものから原文を省く（要約は残す）。"""

    text: str = Field(min_length=1)
    step: int | None = None  # 手順の番号（進み具合・報告の「手順N」と同じ番号）
    summary: str = ""  # 次の一手の部品が返した、このコマンドの理由（短い要約）
    compact: bool = False  # 上限のために原文を省いた


class Hypothesis(_Frozen):
    id: str  # H1・H2…。コードが付ける
    text: str
    fact_ids: tuple[str, ...] = ()  # 根拠にした事実の ID


class InvestigationMemo(_Frozen):
    device_info: tuple[InfoItem, ...] = ()
    facts: tuple[Fact, ...] = ()
    commands: tuple[MemoCommand, ...] = ()  # 古い順
    hypotheses: tuple[Hypothesis, ...] = ()
    omitted_commands: int = Field(default=0, ge=0)  # 上限のために省いたコマンドの件数
    omitted_fact_ids: tuple[str, ...] = ()  # 上限のために省いた事実の ID
    last_fact_no: int = Field(default=0, ge=0)  # 最後に付けた事実の番号（F の後ろの数）
    last_hypothesis_no: int = Field(default=0, ge=0)

    @field_validator("commands", mode="before")
    @classmethod
    def _plain_commands(cls, value: object) -> object:
        """コマンドは文だけでも受ける（手順の番号と要約の無い形。部品の試験の入力・前の形のメモ）。"""
        if isinstance(value, (list, tuple)):
            return tuple({"text": item} if isinstance(item, str) else item for item in value)
        return value

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        fact_ids = [fact.id for fact in self.facts]
        _check_ids(fact_ids, FACT_ID_PATTERN, "事実")
        _check_ids(list(self.omitted_fact_ids), FACT_ID_PATTERN, "省いた事実")
        if set(fact_ids) & set(self.omitted_fact_ids):
            raise ValueError("省いた事実の ID が、今ある事実の ID と重なっています")
        used = [*fact_ids, *self.omitted_fact_ids]
        if used and max(_number_of(item) for item in used) > self.last_fact_no:
            raise ValueError("最後に付けた事実の番号が、今ある事実の ID より小さいです")
        hypothesis_ids = [h.id for h in self.hypotheses]
        _check_ids(hypothesis_ids, HYPOTHESIS_ID_PATTERN, "仮説")
        if hypothesis_ids and max(_number_of(item) for item in hypothesis_ids) > self.last_hypothesis_no:
            raise ValueError("最後に付けた仮説の番号が、今ある仮説の ID より小さいです")
        known = set(fact_ids)
        for hypothesis in self.hypotheses:
            if any(item not in known for item in hypothesis.fact_ids):
                raise ValueError("仮説が、メモに無い事実を根拠にしています")
        return self


def _check_ids(ids: list[str], pattern: re.Pattern[str], what: str) -> None:
    if any(pattern.fullmatch(item) is None for item in ids):
        raise ValueError(f"{what}の ID の形が正しくありません")
    if len(set(ids)) != len(ids):
        raise ValueError(f"{what}の ID が重なっています")


def _number_of(item_id: str) -> int:
    return int(item_id[1:])


# --- LLM に渡す形 ---


@dataclass(frozen=True)
class RenderedMemo:
    """書き出したメモ。fact_ids[0] が「1.」の事実の ID（番号は1から。省いた後は番号と ID の数字がずれる）。"""

    text: str
    fact_ids: tuple[str, ...]
    # text を、整形の文と値（Value）に分けた並び。LLM へ渡すときは DataBlock.of_pieces に入れ、関所が値を整形の前に伏せ字にかける
    # （「1. 」などを付けた後の行では、行頭から探す伏せ字の規則が当たらず、秘密が残るため）
    pieces: tuple[str | Value, ...] = ()

    @property
    def chars(self) -> int:
        return len(self.text)

    def fact_id_of_number(self, number: int) -> str | None:
        if 1 <= number <= len(self.fact_ids):
            return self.fact_ids[number - 1]
        return None


type _Line = list[str | Value]


def render_memo(memo: InvestigationMemo) -> RenderedMemo:
    """LLM に渡す形に書き出す。事実は番号付き（ID は見せない）。省いた印も入る。"""
    number_of = {fact.id: index for index, fact in enumerate(memo.facts, start=1)}

    device: list[_Line] = [
        ["- ", Value(f"{item.key}: {item.value}", (item.key, item.value), ": ")]
        for item in memo.device_info
    ]
    facts: list[_Line] = [
        [f"{index}. ", Value(fact.text), "（根拠：", *_source_pieces(fact), "）"]
        for index, fact in enumerate(memo.facts, start=1)
    ]
    if memo.omitted_fact_ids:
        facts.append([f"（省いた印：仮説の根拠になっていない古い事実を {len(memo.omitted_fact_ids)} 件省いた）"])

    commands: list[_Line] = []
    if memo.omitted_commands:
        commands.append([f"（省いた印：古いコマンドを {memo.omitted_commands} 件省いた）"])
    commands.extend(_command_line(command) for command in memo.commands)

    hypotheses: list[_Line] = []
    for hypothesis in memo.hypotheses:
        basis = ", ".join(str(number_of[item]) for item in hypothesis.fact_ids) or "なし"
        hypotheses.append(["- ", Value(hypothesis.text), f"（根拠の事実：{basis}）"])

    pieces: list[str | Value] = []
    for position, (heading, lines) in enumerate(
        (
            (HEADING_DEVICE, device),
            (HEADING_FACTS, facts),
            (HEADING_COMMANDS, commands),
            (HEADING_HYPOTHESES, hypotheses),
        )
    ):
        pieces.append(("\n\n" if position else "") + heading)
        for line in lines or [[NONE_TEXT]]:
            pieces.append("\n")
            pieces.extend(line)
    text = "".join(piece.line if isinstance(piece, Value) else piece for piece in pieces)
    return RenderedMemo(text, tuple(fact.id for fact in memo.facts), tuple(pieces))


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _cut(text: str, limit: int) -> str:
    text = _one_line(text)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def steps_text(steps: Sequence[int]) -> str:
    """手順の番号を「手順3」「手順3・4」「手順3〜5」の形にする。"""
    numbers = sorted(set(steps))
    if len(numbers) >= 3 and numbers == list(range(numbers[0], numbers[-1] + 1)):
        return f"手順{numbers[0]}〜{numbers[-1]}"
    return "手順" + "・".join(str(number) for number in numbers)


def _source_pieces(fact: Fact) -> list[str | Value]:
    """事実の根拠：手順の番号があれば「手順N」。無ければ根拠を短く切って見せる（ログの根拠はそのまま）。"""
    if fact.steps:
        return [steps_text(fact.steps)]
    source = fact.source
    if source.command is not None:
        return ["コマンド「", Value(_cut(source.command, SOURCE_SHOWN_CHARS)), "」"]
    return source.pieces()


def command_fact_chars(text: str, command: str, number: int = 1) -> int:
    """手順の番号が無く、根拠がコマンドの事実1件が、メモの書き出しで使う文字数（番号・「（根拠：コマンド「…」）」と改行を含む）。
    前の依頼から引き継ぐ事実を選ぶとき、メモと同じ数え方で数えるために使う。"""
    fact = Fact(id="F1", text=text, source=FactSource.of_command(command))
    return 1 + _line_chars([f"{number}. ", Value(fact.text), "（根拠：", *_source_pieces(fact), "）"])


def _command_line(command: MemoCommand) -> _Line:
    head = f"- 手順{command.step}：" if command.step is not None else "- "
    summary = _cut(command.summary, SUMMARY_CHARS) if command.summary.strip() else ""
    if command.compact:
        if summary:
            return [head, Value(summary), "（原文は省いた）"]
        return [head, Value(_cut(command.text, ORIGINAL_SHORT_CHARS)), "（原文は省いた）"]
    if summary:
        return [head, Value(summary), "／原文：", Value(_one_line(command.text))]
    return [head, Value(_one_line(command.text))]


def _line_chars(line: _Line) -> int:
    return sum(len(piece.line) if isinstance(piece, Value) else len(piece) for piece in line)


def _shrinks(command: MemoCommand) -> bool:
    """原文を省くと短くなるか（短いコマンドは、印を付けるとかえって長くなるので省かない）。"""
    if command.compact:
        return False
    return _line_chars(_command_line(command.model_copy(update={"compact": True}))) < _line_chars(_command_line(command))


# --- 足す・消す（コードだけがメモを変える） ---


def set_device_info(memo: InvestigationMemo, items: Sequence[tuple[str, str]]) -> InvestigationMemo:
    """機器の基本情報を入れる（今ある基本情報は置き換える）。"""
    info = tuple(InfoItem(key=key, value=value) for key, value in items)
    return _fit(memo.model_copy(update={"device_info": info}))


def add_fact(memo: InvestigationMemo, text: str, source: FactSource, steps: Sequence[int] = ()) -> tuple[InvestigationMemo, str]:
    """事実を足す。(新しいメモ, 付けた ID)。``steps`` は根拠の手順の番号（あればメモに「根拠：手順N」と見せる）。"""
    if not text.strip():
        raise MemoError("事実の文が空です")
    number = memo.last_fact_no + 1
    fact = Fact(id=f"F{number}", text=text, source=source, steps=tuple(steps))
    updated = memo.model_copy(update={"facts": (*memo.facts, fact), "last_fact_no": number})
    return _fit(updated), fact.id


def add_command(memo: InvestigationMemo, command: str, *, step: int | None = None, summary: str = "") -> InvestigationMemo:
    """打ったコマンドを足す（古い順の最後）。``step`` は手順の番号、``summary`` はコマンドの理由（短い要約）。"""
    if not command.strip():
        raise MemoError("コマンドが空です")
    item = MemoCommand(text=command, step=step, summary=summary.strip())
    return _fit(memo.model_copy(update={"commands": (*memo.commands, item)}))


def add_hypothesis(memo: InvestigationMemo, text: str, fact_ids: Sequence[str]) -> tuple[InvestigationMemo, str]:
    """仮説を足す。(新しいメモ, 付けた ID)。根拠の事実の ID が今のメモに無ければ ``MemoError``。"""
    if not text.strip():
        raise MemoError("仮説の文が空です")
    known = {fact.id for fact in memo.facts}
    basis = tuple(dict.fromkeys(fact_ids))
    if any(item not in known for item in basis):
        raise MemoError("仮説の根拠にした事実が、メモにありません")
    number = memo.last_hypothesis_no + 1
    hypothesis = Hypothesis(id=f"H{number}", text=text, fact_ids=basis)
    updated = memo.model_copy(update={"hypotheses": (*memo.hypotheses, hypothesis), "last_hypothesis_no": number})
    return _fit(updated), hypothesis.id


def remove_hypothesis(memo: InvestigationMemo, hypothesis_id: str) -> InvestigationMemo:
    """仮説を消す。無い ID なら ``MemoError``。最後に付けた番号は戻さない（同じ ID を二度使わない）。"""
    kept = tuple(h for h in memo.hypotheses if h.id != hypothesis_id)
    if len(kept) == len(memo.hypotheses):
        raise MemoError("消す仮説がメモにありません")
    return _fit(memo.model_copy(update={"hypotheses": kept}))


# --- 上限 ---


def _fit(memo: InvestigationMemo) -> InvestigationMemo:
    """上限に収まるまで、古いコマンドの原文 → 事実の根拠に使われていない古いコマンド → 仮説の根拠でない古い事実（その事実だけが指していた
    コマンドは、次の周で省ける側に回る）の順に1件ずつ省く。収まらなければ ``MemoLimitExceeded``。
    一番新しいコマンドの原文は省かない（直前に打ったものは、そのまま見せる）。"""
    current = memo
    while (chars := render_memo(current).chars) > MEMO_LIMIT:
        full = next((index for index, item in enumerate(current.commands[:-1]) if _shrinks(item)), None)
        if full is not None:
            items = list(current.commands)
            items[full] = items[full].model_copy(update={"compact": True})
            current = current.model_copy(update={"commands": tuple(items)})
            continue
        # 残っている事実が「根拠：手順N」で指すコマンドは省かない（要約の形で残す）。省くと、どのコマンドの結果かが AI から見えず、
        # 同じコマンドを打ち直そうとして「すでに打った」で外され続ける（2026-12-09 の直しの退行）。指されていない古いコマンドから省く
        # 一番新しい根拠の手順より後のコマンドは、これから事実が付く（打った直後で、読み取りの事実はまだ足していない）ので省かない
        cited = {step for fact in current.facts for step in fact.steps}
        newest = max(cited, default=None)
        loose = next(
            (
                index for index, item in enumerate(current.commands)
                if item.step is None or newest is None or (item.step not in cited and item.step < newest)
            ),
            None,
        )
        if loose is not None:
            current = current.model_copy(
                update={
                    "commands": (*current.commands[:loose], *current.commands[loose + 1 :]),
                    "omitted_commands": current.omitted_commands + 1,
                }
            )
            continue
        based = {item for hypothesis in current.hypotheses for item in hypothesis.fact_ids}
        victim = next((fact for fact in current.facts if fact.id not in based), None)  # facts は ID の順
        if victim is None:
            raise MemoLimitExceeded(chars)
        current = current.model_copy(
            update={
                "facts": tuple(fact for fact in current.facts if fact.id != victim.id),
                "omitted_fact_ids": (*current.omitted_fact_ids, victim.id),
            }
        )
    return current
