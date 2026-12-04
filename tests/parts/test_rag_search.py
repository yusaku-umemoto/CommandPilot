"""部品の層の共通の道具 ``parts/rag_search.py``（REQ-75。ADR-0039 決定1）：検索の確かめ・整え、参考の資料（RAG）の区切り。

値はすべて架空。
"""

from __future__ import annotations

import pytest

from commandpilot.llm.gateway import AttachmentMark
from commandpilot.parts.rag_search import (
    BLOCK_REFERENCE_PREFIX,
    MAX_REFERENCES,
    MAX_SEARCH_TEXTS,
    MAX_TEXT_CHARS,
    MAX_TOTAL_CHARS,
    MAX_WHY_CHARS,
    RagReference,
    SearchRequest,
    check_references,
    clean_search,
    reference_blocks,
)


def search(*texts: str, why: str = "設計書の IP を探す") -> SearchRequest:
    return SearchRequest(texts=list(texts), why=why)


def test_no_search_is_not_a_discard():
    cleaned = clean_search(None)
    assert cleaned.search is None and cleaned.discarded is False


def test_a_good_search_is_kept_with_trimmed_texts():
    cleaned = clean_search(search("  core-sw01 ", "IP アドレス"))
    assert cleaned.discarded is False and cleaned.search == search("core-sw01", "IP アドレス")


def test_empty_and_repeated_texts_are_dropped_before_counting():
    cleaned = clean_search(search("a", " ", "a", "b", "　", "b", "c", "d", "e"))
    assert cleaned.search is not None and cleaned.search.texts == ["a", "b", "c", "d", "e"]  # 重なりを落として5個なので、捨てない


def test_five_texts_are_the_most_and_six_discard_the_whole_search():
    assert clean_search(search(*[f"w{n}" for n in range(MAX_SEARCH_TEXTS)])).search is not None
    cleaned = clean_search(search(*[f"w{n}" for n in range(MAX_SEARCH_TEXTS + 1)]))
    assert cleaned.search is None and cleaned.discarded is True


def test_a_search_with_no_text_left_is_discarded():
    for texts in ([], [" ", ""]):
        cleaned = clean_search(SearchRequest(texts=texts, why="理由"))
        assert cleaned.search is None and cleaned.discarded is True


def test_a_text_over_100_characters_discards_the_whole_search():
    assert clean_search(search("あ" * MAX_TEXT_CHARS)).search is not None
    assert clean_search(search("あ" * (MAX_TEXT_CHARS + 1), "b")).discarded is True


def test_five_texts_of_100_characters_are_exactly_the_total_limit_and_are_kept():
    texts = [f"{n}" * MAX_TEXT_CHARS for n in range(5)]  # 5つ × 100文字 = 合計 500 文字（1つ100文字・5個の上限の積と同じ）
    assert sum(len(t) for t in texts) == MAX_TOTAL_CHARS
    assert clean_search(search(*texts)).search is not None


@pytest.mark.parametrize("bad", ["改行\nあり", "タブ\tあり", "制御\x00文字", "見えない​書式", "行区切り あり", "段落区切り あり"])
def test_a_control_character_in_a_text_discards_the_whole_search(bad: str):
    assert clean_search(search("ok", bad)).discarded is True


def test_the_reason_must_be_short_clean_and_not_empty():
    assert clean_search(search("a", why="あ" * MAX_WHY_CHARS)).search is not None
    for why in ("", "  ", "あ" * (MAX_WHY_CHARS + 1), "改行\nあり", "制御\x07"):
        assert clean_search(search("a", why=why)).discarded is True


def test_the_reason_is_trimmed():
    assert clean_search(search("a", why="  設計値  ")).search.why == "設計値"  # type: ignore[union-attr]


def test_reference_blocks_are_marked_as_attachments_with_the_raw_flag():
    items = [
        RagReference(name="案件A／net.xlsx / Net / A1:C3", text="表の文", raw=False),
        RagReference(name="案件A／design.md / 概要", text="本文", raw=True),
        RagReference(name="案件A／empty", text="  ", raw=False),
    ]
    blocks = reference_blocks(items)
    assert [block.source for block in blocks] == [f"{BLOCK_REFERENCE_PREFIX}案件A／net.xlsx / Net / A1:C3", f"{BLOCK_REFERENCE_PREFIX}案件A／design.md / 概要"]
    assert blocks[0].attachment == AttachmentMark("案件A／net.xlsx / Net / A1:C3", False)
    assert blocks[1].attachment == AttachmentMark("案件A／design.md / 概要", True) and blocks[1].content == "本文"


def test_references_are_limited_to_24():
    one = RagReference(name="a／b", text="x")
    assert len(check_references([one] * MAX_REFERENCES)) == MAX_REFERENCES
    with pytest.raises(ValueError):
        check_references([one] * (MAX_REFERENCES + 1))
