"""AI の欄の「使い方の質問」（REQ-99。ADR-0046 決定1・4・5）に、使い方の説明（guide）の節で答える。画面を知らない流れの層。

画面の側（``gui/app_usage.py``）が呼ぶ。ここは次を持つ。

1. **guide の場所**（``guide_dirs``・``find_guide_dir``）：配る形はパッケージの中の ``commandpilot/guide/ja``（先）、ソースから動かすときはリポジトリの ``guide/ja``。どちらも無ければ
   「使い方の説明が見つかりません」（呼ぶ側が出す）
2. **節に分ける**（``split_sections``）：見出し（``#``〜``###``）と、太字だけの行（``**…**``）で分ける。題は「settings.md ＞ 見出し ＞ 小見出し」。コードの囲み（```）の中は分けない
3. **節を選ぶ**（``select_sections``。Claude の判断：決定者に未確認）：質問の言葉（英数字2文字以上・カタカナ2文字以上・漢字2文字以上〈長い漢字は2文字ずつにも〉・``{{host}}`` の形）を取り出し、
   点数＝題に当たった言葉×3＋本文に当たった言葉の数。点の高い順に ``MAX_SECTIONS``（4節）まで、合わせて ``MAX_TOTAL_CHARS``（12,000 文字）まで。1節は ``MAX_SECTION_CHARS``（6,000 文字）で切る。
   1つも当たらなければ、LLM を呼ばず「書かれていない」と答える（呼ぶ側）
4. **部品 ``usage_answer`` を1回呼ぶ**（``ask_guide``）：関所（``Gateway.ask``）を通す（伏せ字・上限・作業記録）。**LLM に送るのは、利用者の質問と guide の節だけ**（機器の一覧・機器の出力・設定の値は送らない。
   この関数に、それらを受け取る引数が無い）。送り先・プロファイル・関所は、見分けの部品（``flows/app_action.decide``）と同じ。答えの節の番号は、コードが題に引き直す

答えの中の文から、アプリの操作は作らない（答えは文字として返すだけ。見分けの部品へ渡す道は無い）。
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from commandpilot.llm.gateway import Gateway, GatewayRequest, GatewayResult, Preview
from commandpilot.llm.gateway.permission import PermissionSource
from commandpilot.llm.gateway.reason_texts import reason_sentence
from commandpilot.parts.loader import load_part_by_name, run_part
from commandpilot.parts.runtime import PartDone, PartHalted
from commandpilot.parts.spec import PartError, PartPlaces
from commandpilot.tasks.record import TaskRecord

if TYPE_CHECKING:
    from commandpilot.flows.app_action import Journal

PART_NAME: Final = "usage_answer"
GUIDE_LANGUAGE: Final = "ja"
MAX_SECTIONS: Final = 4  # LLM に渡す節の数の上限
MAX_TOTAL_CHARS: Final = 12_000  # 渡す節の本文の合計の上限
MAX_SECTION_CHARS: Final = 6_000  # 1節の本文の上限（超えたら切る）
TITLE_WEIGHT: Final = 3  # 題に当たった言葉の点

STATUS_ANSWER: Final = "answer"
STATUS_NOT_WRITTEN: Final = "not_written"
STATUS_FAILED: Final = "failed"  # 部品が使えなかった（送らなかった・上限・失敗・番号が一覧に無い）

TEXT_NO_GUIDE: Final = "使い方の説明が見つかりません"
TEXT_NOT_WRITTEN: Final = "使い方の説明（guide）には、この質問の答えが書かれていません"
TEXT_PART_UNREADABLE: Final = "使い方の質問の処理を読み込めませんでした"
TEXT_PART_FAILED: Final = "使い方の質問の処理を使えませんでした"
TEXT_BAD_NUMBER: Final = "AI の答えの節の番号が、渡した一覧にありませんでした。答えは出していません"
MAX_ANSWER_CHARS: Final = 1500

_HEADING = re.compile(r"^(#{1,3})[ \t]+(.+?)[ \t#]*$")
_BOLD_LINE = re.compile(r"^\*\*(.+?)\*\*[ \t]*[:：]?[ \t]*$")
_FENCE = re.compile(r"^[ \t]*(```|~~~)")
_TOKEN = re.compile(r"\{\{[0-9a-z_]+\}\}|[0-9a-z._\-]{2,}|[ァ-ヶー]{2,}|[一-龠々]{2,}")
_KANJI = re.compile(r"[一-龠々]{3,}")


def normalize(text: str) -> str:
    """文字の形をそろえる（NFKC・小文字）。全角と半角・大文字と小文字の違いで見落とさないため。"""
    return unicodedata.normalize("NFKC", text).casefold()


# ---------------------------------------------------------------- guide の場所


def package_guide_dir() -> Path:
    """配る形（パッケージの中）の guide の場所：``commandpilot/guide/ja``。"""
    return Path(__file__).resolve().parent.parent / "guide" / GUIDE_LANGUAGE


def repository_guide_dir() -> Path:
    """ソースから動かすときの guide の場所：リポジトリの ``guide/ja``（``src/commandpilot/flows/`` の3つ上）。"""
    return Path(__file__).resolve().parents[3] / "guide" / GUIDE_LANGUAGE


def guide_dirs() -> tuple[Path, ...]:
    """探す場所を、探す順に（パッケージの中が先、リポジトリが後）。"""
    return (package_guide_dir(), repository_guide_dir())


def find_guide_dir(candidates: Iterable[Path] | None = None) -> Path | None:
    """候補のうち、``.md`` を1つ以上持つ最初のフォルダ。どれも無ければ None。"""
    for folder in guide_dirs() if candidates is None else candidates:
        try:
            if folder.is_dir() and any(path.is_file() for path in folder.glob("*.md")):
                return folder
        except OSError:
            continue
    return None


# ---------------------------------------------------------------- 節に分ける


@dataclass(frozen=True)
class Section:
    """guide の節1つ。file はファイル名、title は「settings.md ＞ 見出し ＞ 小見出し」、body は本文（見出しの行は含めない）。"""

    file: str
    title: str
    body: str


def split_sections(file_name: str, text: str) -> list[Section]:
    """Markdown の文を、見出し（#〜###）と太字だけの行（**…**）で分ける。コードの囲みの中は分けない。本文が空の節は作らない。"""
    sections: list[Section] = []
    levels: list[str] = ["", "", ""]  # 見出しの1〜3段目
    bold = ""
    lines: list[str] = []
    in_fence = False

    def title() -> str:
        parts = [file_name, *[part for part in levels if part], *([bold] if bold else [])]
        return " ＞ ".join(parts)

    def flush() -> None:
        body = "\n".join(lines).strip()
        if body:
            sections.append(Section(file_name, title(), body))
        lines.clear()

    for line in text.splitlines():
        if _FENCE.match(line):
            in_fence = not in_fence
            lines.append(line)
            continue
        if not in_fence:
            heading = _HEADING.match(line)
            if heading is not None:
                flush()
                depth = len(heading.group(1))
                levels[depth - 1] = heading.group(2).strip()
                for index in range(depth, 3):
                    levels[index] = ""
                bold = ""
                continue
            marked = _BOLD_LINE.match(line.strip())
            if marked is not None:
                flush()
                bold = marked.group(1).strip()
                continue
        lines.append(line)
    flush()
    return sections


def load_sections(folder: Path) -> list[Section]:
    """フォルダの ``.md`` を名前順に全部読み、節に分ける。読めないファイルは飛ばす。"""
    sections: list[Section] = []
    for path in sorted(folder.glob("*.md")):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        sections.extend(split_sections(path.name, text))
    return sections


# ---------------------------------------------------------------- 節を選ぶ


def question_words(question: str) -> tuple[str, ...]:
    """質問から取り出す言葉（そろえた形。重なりは除く）。英数字2文字以上・カタカナ2文字以上・漢字2文字以上（3文字以上の漢字は、2文字ずつ〈1文字ずらして〉にも分ける）・``{{host}}`` の形。"""
    folded = normalize(question)
    words: list[str] = []
    for token in _TOKEN.findall(folded):
        words.append(token)
        if _KANJI.fullmatch(token):
            words.extend(token[index:index + 2] for index in range(len(token) - 1))
    return tuple(dict.fromkeys(words))


def score(words: Sequence[str], section: Section) -> int:
    """点数：題に当たった言葉×3＋本文に当たった言葉の数。"""
    title = normalize(section.title)
    body = normalize(section.body)
    return sum(TITLE_WEIGHT for word in words if word in title) + sum(1 for word in words if word in body)


def select_sections(question: str, sections: Sequence[Section], *, max_sections: int = MAX_SECTIONS, max_total: int = MAX_TOTAL_CHARS,
                    max_section: int = MAX_SECTION_CHARS) -> tuple[Section, ...]:
    """質問に関係する節を、点の高い順に ``max_sections`` 節まで、本文の合計 ``max_total`` 文字まで選ぶ（1節は ``max_section`` 文字で切る）。点が0の節は選ばない。
    点が同じなら、元の並び（ファイル名・節の順）。1つも当たらなければ空。"""
    words = question_words(question)
    if not words:
        return ()
    scored = [(score(words, section), index, section) for index, section in enumerate(sections)]
    ranked = sorted((item for item in scored if item[0] > 0), key=lambda item: (-item[0], item[1]))
    chosen: list[Section] = []
    remaining = max_total
    for _points, _index, section in ranked:
        if len(chosen) >= max_sections or remaining <= 0:
            break
        body = section.body[:min(max_section, remaining)]
        chosen.append(replace(section, body=body))
        remaining -= len(body)
    return tuple(chosen)


# ---------------------------------------------------------------- 部品を呼ぶ


@dataclass(frozen=True)
class Answer:
    """答え。status は STATUS_*。text は答えの本文（answer のとき。HTML にしない文字。1500 文字まで）か、failed のときの人に見せる理由。
    sources はもとにした節の題（部品が返した番号から、コードが引いた）。calls は LLM を呼んだ回数。"""

    status: str
    text: str = ""
    sources: tuple[str, ...] = ()
    calls: int = 0
    used: tuple[int, ...] = field(default=())  # 部品が返した節の番号（渡した一覧の番号。1から）


def build_input(part: Any, question: str, sections: Sequence[Section]):  # noqa: ANN201
    """部品の入力（利用者の質問と、選んだ節だけ。番号は1から、渡した順）。"""
    items = [{"number": number, "file": section.file, "title": section.title, "body": section.body} for number, section in enumerate(sections, start=1)]
    return part.input_model(question=question, sections=items)


def ask_guide(*, question: str, sections: Sequence[Section], gateway: Gateway, profile_id: str, permission: PermissionSource, task: TaskRecord,
              places: PartPlaces | None = None, journal: Journal | None = None, known_secrets: Sequence[str] = ()) -> Answer:
    """部品 ``usage_answer`` を1回呼ぶ（関所を通す）。使えない答えのときは ``STATUS_FAILED`` と、人に見せる理由（LLM の答えの中身は入れない）。
    ``sections`` は ``select_sections`` の結果（空では呼ばない）。**LLM に送るのは、質問と節だけ**。"""
    try:
        part = load_part_by_name(places or PartPlaces(), PART_NAME)
        value = build_input(part, question, sections)
    except (PartError, ValueError):
        return Answer(STATUS_FAILED, text=TEXT_PART_UNREADABLE)

    def send(gateway_request: GatewayRequest) -> GatewayResult | Preview:
        extra = tuple(secret for secret in known_secrets if secret)
        if extra:
            gateway_request = replace(gateway_request, known_secrets=(*gateway_request.known_secrets, *extra))
        return gateway.ask(gateway_request, profile_id=profile_id, permission=permission, task=task)

    try:
        result = run_part(part, value, send)
    except PartError:
        return Answer(STATUS_FAILED, text=TEXT_PART_FAILED)
    if isinstance(result, PartHalted):
        calls = int(result.answered.calls) if result.answered is not None else int(getattr(result.result, "calls", 0) or 0)
        if journal is not None:
            journal.calls += calls
        return Answer(STATUS_FAILED, text=_halt_text(result.reason), calls=calls)
    assert isinstance(result, PartDone)
    calls = int(getattr(result.answered, "calls", 1) or 1)
    if journal is not None:
        journal.calls += calls
    output = result.output
    if output.kind != STATUS_ANSWER:
        return Answer(STATUS_NOT_WRITTEN, calls=calls)
    numbers = tuple(number for number in output.sections if 1 <= number <= len(sections))
    sources = tuple(dict.fromkeys(sections[number - 1].title for number in numbers))
    return Answer(STATUS_ANSWER, text=clean_answer(output.answer), sources=sources, calls=calls, used=numbers)


def clean_answer(text: str) -> str:
    """答えの本文：改行を LF にそろえ、1500 文字までにする（見えない文字は画面の側が直す。HTML にはしない＝画面は textContent だけで入れる）。"""
    value = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    return value if len(value) <= MAX_ANSWER_CHARS else value[:MAX_ANSWER_CHARS] + "…"


def _halt_text(reason: str) -> str:
    if reason == "number_not_in_list":
        return TEXT_BAD_NUMBER
    return f"使い方の質問に答えられませんでした：{reason_sentence(reason)}"


__all__ = [
    "MAX_SECTIONS",
    "MAX_SECTION_CHARS",
    "MAX_TOTAL_CHARS",
    "PART_NAME",
    "STATUS_ANSWER",
    "STATUS_FAILED",
    "STATUS_NOT_WRITTEN",
    "TEXT_NOT_WRITTEN",
    "TEXT_NO_GUIDE",
    "Answer",
    "Section",
    "ask_guide",
    "build_input",
    "clean_answer",
    "find_guide_dir",
    "guide_dirs",
    "load_sections",
    "normalize",
    "package_guide_dir",
    "question_words",
    "repository_guide_dir",
    "score",
    "select_sections",
    "split_sections",
]
