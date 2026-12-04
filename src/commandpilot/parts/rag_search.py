"""AI が案件資料の検索を頼むときの、共通の型と確かめ（ADR-0039 決定1。REQ-75）。

依頼の整理（intake）・次の一手（next_step）・報告（report）が、目的・コマンドの案・報告の本文の代わりに「検索」を返せる。この部品の層の共通の道具は次の3つ。

- AI が返す検索の型（``SearchRequest``）：検索の言葉（texts。1〜5個）と、何を探すか（why。短い理由）
- コードが検索を確かめて整える処理（``clean_search``）。AI の文なので、決まりに外れたものはコードが捨てる
- 部品の入力の「参考の資料（RAG）」（``RagReference``）と、それを「参考の資料（RAG）：<案件>／<出典>」の区切りのデータにする処理（``reference_blocks``）

決まり（長さの上限は Claude の判断で、決定者には未確認）：

- 検索の言葉は、前後の空白を除き、空のものと重なったものを落として1〜5個にする
- 検索を丸ごと捨てる：残った言葉が0個または6個以上、1つが100文字を超える、合計が500文字を超える、制御文字を含む、
  理由が空・200文字を超える・制御文字を含む
- 制御文字は、Unicode の分類 Cc（改行・タブを含む）・Cf（見えない書式の文字）・Zl・Zp（行・段落の区切り）（ask_user と同じ）
- 捨てたときは ``discarded`` の印を立てる。流れは、検索の口を見せずに部品をやり直す

案件の名前は、AI の答えには入れない（検索する案件は、機器のフォルダに結んだものだけ。コードが決める）。
端末・作業記録・伏せ字は知らない（伏せ字は関所が当てる。部品の層なので safety は import しない）。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from pydantic import BaseModel

from commandpilot.llm.gateway import AttachmentMark, DataBlock
from commandpilot.parts.ask_user import has_control

MAX_SEARCH_TEXTS = 5  # 検索の言葉の数
MAX_TEXT_CHARS = 100  # Claude の判断（決定者に未確認）：検索の言葉1つの長さ
MAX_TOTAL_CHARS = 500  # 同：検索の言葉の合計の長さ
MAX_WHY_CHARS = 200  # 同：何を探すか（理由）の長さ

BLOCK_REFERENCE_PREFIX: Final = "参考の資料（RAG）："  # 区切りの名前の頭（このあとに「<案件>／<出典>」が続く）
MSG_SEARCH_AND_OTHER: Final = "検索するときは、ほかの答え（目的・完了の条件・聞くこと・コマンドの案・十分・戻る・報告の本文）を空にしてください（検索と、ほかの答えは、どちらか一方だけ返します）"


class SearchRequest(BaseModel):
    """検索1つ。AI が返す形と、コードが整えた後の形で同じ。texts は検索の言葉、why は何を探すか。"""

    texts: list[str]
    why: str


@dataclass(frozen=True)
class CleanedSearch:
    """整えた検索。search は使える検索（無ければ None）、discarded は、AI が検索を返したのに決まりに外れて捨てた印。"""

    search: SearchRequest | None
    discarded: bool


def clean_search(raw: SearchRequest | None) -> CleanedSearch:
    """AI の検索を確かめて整える（決まりはこのファイルの冒頭）。検索が無ければ ``CleanedSearch(None, False)``。"""
    if raw is None:
        return CleanedSearch(None, False)
    why = raw.why.strip()
    if not why or len(why) > MAX_WHY_CHARS or has_control(why):
        return CleanedSearch(None, True)
    texts: list[str] = []
    seen: set[str] = set()
    for item in raw.texts:
        value = item.strip()
        if not value:
            continue
        if len(value) > MAX_TEXT_CHARS or has_control(value):
            return CleanedSearch(None, True)
        if value in seen:
            continue
        seen.add(value)
        texts.append(value)
    if not texts or len(texts) > MAX_SEARCH_TEXTS or sum(len(item) for item in texts) > MAX_TOTAL_CHARS:
        return CleanedSearch(None, True)
    return CleanedSearch(SearchRequest(texts=texts, why=why), False)


class RagReference(BaseModel):
    """部品の入力の「参考の資料（RAG）」1つ。name は「案件／出典」、text は送る文（流れが決める）、raw は原文か（真のとき関所はこの中身だけ伏せない）。"""

    name: str
    text: str
    raw: bool = False


MAX_REFERENCES = 24  # 1つの作業で渡す資料の箇所の数の上限（流れの上限と合わせる）


def check_references(value: list[RagReference]) -> list[RagReference]:
    """部品の入力の確かめ：箇所は24件まで。"""
    if len(value) > MAX_REFERENCES:
        raise ValueError(f"参考の資料（RAG）は{MAX_REFERENCES}件までです")
    return value


def reference_blocks(references: Sequence[RagReference]) -> list[DataBlock]:
    """「参考の資料（RAG）：<案件>／<出典>」の区切り（信用しないデータ。資料の印つき）。中身の無い資料は付けない。"""
    return [
        DataBlock(f"{BLOCK_REFERENCE_PREFIX}{item.name}", item.text, attachment=AttachmentMark(item.name, item.raw))
        for item in references
        if item.text.strip()
    ]


__all__ = [
    "BLOCK_REFERENCE_PREFIX",
    "MAX_REFERENCES",
    "MAX_SEARCH_TEXTS",
    "MAX_TEXT_CHARS",
    "MAX_TOTAL_CHARS",
    "MAX_WHY_CHARS",
    "MSG_SEARCH_AND_OTHER",
    "CleanedSearch",
    "RagReference",
    "SearchRequest",
    "check_references",
    "clean_search",
    "reference_blocks",
]
