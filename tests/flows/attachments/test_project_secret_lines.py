"""「項目：値」の続きの行の見分け方と、表の外の秘密の印（flows/attachments/project.py。REQ-74 のレビューの直し）。

伏せる範囲を終わらせて「次の項目の行」とみなすのは、PartsPilot が書く形に厳密に合う行だけ（番地が大文字・行の番号が印の行より大きい・「：」の後ろに
同じ行の番号の番地が続く）。合わない行は値の続きとして伏せる（迷ったら伏せる側）。架空の資料だけ。
"""

from __future__ import annotations

import pytest

from commandpilot.flows.attachments import project as pj
from tests.pilot_call.rag_support import make_hit

HEAD = "Net!A1:B6（番地つきの「項目：値」）\n"


def kv(*lines: str) -> str:
    return HEAD + "\n".join(lines)


@pytest.mark.parametrize(
    "tail",
    [
        "ab12 line2",  # 小文字の番地で始まる続きの行
        "AB12 line2",  # 番地の形だが、「：」が無い
        "A2 line2 ：B2 x",  # 行の番号が印の行（3）より小さい
        "A3 line2：B9 x",  # 「：」の後ろの番地の行の番号が、頭と違う
        "A4 line2：ほかの文字",  # 「：」の後ろに番地が無い
        "a4 line2：b4 x",  # 小文字
        "A4",  # 項目だけの行の形（「：」なし）
    ],
)
def test_a_continuation_line_that_does_not_exactly_look_like_an_item_line_is_masked(tail):
    display = kv("A3 パスワード：［秘密の可能性］B3 line1", tail, "A5 ホスト：B5 sw1")
    rendered = pj.render_hit(make_hit(display, ["B3"]))
    assert isinstance(rendered, pj.Rendered)
    assert "line1" not in rendered.masked_text and "line2" not in rendered.masked_text and tail not in rendered.masked_text
    assert "A5 ホスト：B5 sw1" in rendered.masked_text.splitlines()  # 形に合う次の行からは、また見せる
    assert "line2" in rendered.raw_text or tail in rendered.raw_text  # 原文には残っている（伏せるのは送る文だけ）


def test_the_example_of_the_review_is_masked():
    display = "A3 パスワード：［秘密の可能性］B3 line1\nab12 line2\nA4 ホスト：B4 sw1"
    rendered = pj.render_hit(make_hit(display, ["B3"]))
    assert "ab12 line2" not in rendered.masked_text and "line1" not in rendered.masked_text


def test_an_exact_next_item_line_ends_the_masked_range():
    rendered = pj.render_hit(make_hit(kv("A3 パスワード：［秘密の可能性］B3 line1", "A4 ホスト：B4 sw1"), ["B3"]))
    assert "line1" not in rendered.masked_text and "A4 ホスト：B4 sw1" in rendered.masked_text.splitlines()


def test_a_marked_line_whose_row_cannot_be_read_never_ends_the_range():
    rendered = pj.render_hit(make_hit("見出し：［秘密の可能性］B3 line1\nA4 ホスト：B4 sw1", []))
    assert "line1" not in rendered.masked_text and "A4 ホスト" not in rendered.masked_text  # 迷ったら伏せる


def test_data_secret_outside_a_table_or_on_a_non_cell_is_broken():
    assert pj.render_hit(make_hit("<td data-secret>pw</td>")) == pj.Broken(pj.BROKEN_TABLE)
    assert pj.render_hit(make_hit("本文 data-secret=1 の話")) == pj.Broken(pj.BROKEN_TABLE)  # 迷ったら送らない
    assert pj.render_hit(make_hit('<table><tr data-secret="1"><td>pw</td></tr></table>')) == pj.Broken(pj.BROKEN_TABLE)
    assert pj.render_hit(make_hit('<table data-secret="1"><tr><td>pw</td></tr></table>')) == pj.Broken(pj.BROKEN_TABLE)
    assert isinstance(pj.render_hit(make_hit('<table><tr><td data-secret="1">pw</td></tr></table>')), pj.Rendered)
