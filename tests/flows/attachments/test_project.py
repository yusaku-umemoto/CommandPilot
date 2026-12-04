"""案件資料の箇所を、送る文にする・伏せる（flows/attachments/project.py。REQ-74・REQ-75）。架空の資料だけ。

（人が箇所を選ぶ入れ物 ProjectPicks は REQ-75 で無くなった。AI が自分で検索して渡す選び方は tests/flows/test_rag_search_unit.py などが見る。）"""

from __future__ import annotations

import pytest

from commandpilot.flows.attachments import project as pj
from commandpilot.flows.attachments.payload import ORIGIN_PROJECT
from tests.pilot_call.rag_support import BROKEN_TABLE, CASE, KEY_VALUE, PLAIN, TABLE_SECRET, make_hit

PLACEHOLDER = pj.SECRET_PLACEHOLDER


def test_a_table_keeps_its_structure_and_each_row_stays_one_line():
    rendered = pj.render_hit(make_hit(TABLE_SECRET, ["B2"]))
    assert isinstance(rendered, pj.Rendered)
    lines = rendered.raw_text.splitlines()
    assert lines[0] == "<table>" and lines[-1] == "</table>"
    assert "<thead>" in lines and "</thead>" in lines and "<tbody>" in lines
    row_lines = [line for line in lines if line.startswith("<tr>")]
    assert len(row_lines) == 4 and all  # 列の記号の行・見出し・2つのデータ行(line.endswith("</tr>") for line in row_lines)
    assert '<tr><th>1</th><th>ホスト</th><th>パスワード</th><th>備考</th></tr>' in row_lines
    assert '<td colspan="2">結合セル</td>' in rendered.raw_text  # 結合は残る
    assert "メモ2<br>二行目" in rendered.raw_text  # セルの中の改行は <br> で1行のまま
    assert "data-range" not in rendered.raw_text and "data-secret" not in rendered.raw_text  # 使わない属性は残さない


def test_masked_text_hides_marked_cells_and_raw_text_keeps_them():
    rendered = pj.render_hit(make_hit(TABLE_SECRET, ["B2"]))
    assert "SECRET-PW-1234" in rendered.raw_text
    assert "SECRET-PW-1234" not in rendered.masked_text
    assert f"<td>{PLACEHOLDER}</td>" in rendered.masked_text
    assert "<td>sw1</td>" in rendered.masked_text  # 印の無いセルは残る
    assert rendered.secret_count == 1


def test_table_text_is_escaped_and_text_outside_the_table_is_kept_as_is():
    display = "（章）設定 & 注意\n<table><tr><td>a &lt;b&gt; & c</td></tr></table>\n以上"
    rendered = pj.render_hit(make_hit(display))
    assert rendered.raw_text.startswith("（章）設定 & 注意\n<table>")
    assert "<td>a &lt;b&gt; &amp; c</td>" in rendered.raw_text
    assert rendered.raw_text.rstrip().endswith("以上")


def test_span_attributes_are_kept_only_when_numeric_and_in_range():
    ok = pj.render_hit(make_hit('<table><tr><td rowspan="2" colspan="3" style="x" onclick="y">a</td></tr></table>'))
    assert '<td rowspan="2" colspan="3">a</td>' in ok.raw_text and "style" not in ok.raw_text and "onclick" not in ok.raw_text
    for bad in ('colspan="x"', 'rowspan="0"', 'colspan="1001"', 'rowspan="-1"', 'colspan=""'):
        assert pj.render_hit(make_hit(f"<table><tr><td {bad}>a</td></tr></table>")) == pj.Broken(pj.BROKEN_TABLE), bad


@pytest.mark.parametrize(
    "display",
    [
        BROKEN_TABLE,  # 閉じていない
        "<table><tr><td>a</td></table>",  # tr が閉じていない
        "<table><tr><td>a</tr></table>",  # セルが閉じていない
        "<table><tr><td><table><tr><td>b</td></tr></table></td></tr></table>",  # 入れ子の表
        "<table><td>a</td></table>",  # tr の外のセル
        "<table><tr><td><b>a</b></td></tr></table>",  # 知らない要素
        "<table><tr><td><script>alert(1)</script></td></tr></table>",
        "<table><tr><td>a</td></tr><caption>x</caption></table>",
        "<table><tr>文字<td>a</td></tr></table>",  # セルの外の文字
        "<table><!-- 隠し --><tr><td>a</td></tr></table>",  # コメント
        "<table><tr><td>a</td></tr></tbody></table>",  # 閉じる相手が違う
        "<table><thead><tr><td>a</td></tr><tbody></tbody></thead></table>",  # thead の中に tbody
        "<table><tr><td>a</td><td/></tr></table>",  # 書き方で構造を確かめられない
    ],
)
def test_broken_tables_become_broken_in_both_modes(display):
    assert pj.render_hit(make_hit(display)) == pj.Broken(pj.BROKEN_TABLE)
    assert pj.material_of(make_hit(display)) == pj.Broken(pj.BROKEN_TABLE)


def test_text_without_a_table_tag_is_plain_text_even_with_other_tags():
    rendered = pj.render_hit(make_hit("<tr><td>a</td></tr> と <b>太字</b>"))
    assert rendered.raw_text == "<tr><td>a</td></tr> と <b>太字</b>"  # 表ではないので、そのまま（関所の伏せ字だけがかかる）


def test_fewer_data_secret_cells_than_secret_cells_is_broken():
    display = '<table><tr><td data-secret="1">a</td><td>b</td></tr></table>'
    assert isinstance(pj.render_hit(make_hit(display, ["A1"])), pj.Rendered)
    assert pj.render_hit(make_hit(display, ["A1", "B1"])) == pj.Broken(pj.BROKEN_TABLE)  # 印が2つ要るのに、セルの印は1つ


def test_a_marked_cell_without_secret_cells_is_still_masked():
    display = '<table><tr><td data-secret="1">SECRET-X</td></tr></table>'
    rendered = pj.render_hit(make_hit(display))
    assert "SECRET-X" in rendered.raw_text and "SECRET-X" not in rendered.masked_text and rendered.secret_count == 1


def test_key_value_lines_are_masked_after_the_mark_including_the_continuation_lines():
    rendered = pj.render_hit(make_hit(KEY_VALUE, ["B2"]))
    assert isinstance(rendered, pj.Rendered)
    assert "SECRET-KV-5678" in rendered.raw_text and "SECRET-KV-TAIL" in rendered.raw_text
    assert "SECRET-KV-5678" not in rendered.masked_text and "SECRET-KV-TAIL" not in rendered.masked_text
    lines = rendered.masked_text.splitlines()
    assert any(line.startswith("A2 パスワード：［秘密の可能性］") and line.endswith(PLACEHOLDER) for line in lines)
    assert "A1 ホスト名：B1 sw1" in lines and "A3 場所：B3 データセンター" in lines  # 印の無い行は残る
    assert rendered.secret_count == 1


def test_key_value_with_an_address_not_found_on_a_marked_line_is_broken():
    assert pj.render_hit(make_hit(KEY_VALUE, ["B2", "C9"])) == pj.Broken(pj.BROKEN_SECRET)
    assert pj.render_hit(make_hit(PLAIN, ["B2"])) == pj.Broken(pj.BROKEN_SECRET)  # 印のセルがあるのに、印の付いた行が無い


def test_plain_text_without_secrets_is_kept_as_is():
    rendered = pj.render_hit(make_hit(PLAIN))
    assert rendered.raw_text == rendered.masked_text == PLAIN and rendered.secret_count == 0


def test_control_characters_are_removed_except_newline_and_tab():
    rendered = pj.render_hit(make_hit("a\x1b[31mb\x00c\r\nd\te\r"))
    assert rendered.raw_text == "a[31mbc\nd\te\n"
    table = pj.render_hit(make_hit("<table><tr><td>x\x07y\r\nz</td></tr></table>"))
    assert "x" in table.raw_text and "\x07" not in table.raw_text and "xy<br>z" in table.raw_text


def test_empty_and_oversized_hits_are_broken():
    assert pj.render_hit(make_hit("   \n")) == pj.Broken(pj.BROKEN_EMPTY)
    assert pj.render_hit(make_hit("", oversized=True)) == pj.Broken(pj.BROKEN_TOO_LARGE)


def test_a_material_is_like_an_attachment_and_has_no_pre_masked_original_loss():
    material = pj.material_of(make_hit(TABLE_SECRET, ["B2"], sheet="Net", range="A1:C3"))
    assert material.origin == ORIGIN_PROJECT and material.case == CASE and material.source == "net.xlsx / Net / A1:C3"
    assert material.name == f"{CASE}／net.xlsx / Net / A1:C3"
    assert material.key.startswith("p:") and material.secret_cells == 1 and not material.carried
    assert "SECRET-PW-1234" in material.sent_text(True) and "SECRET-PW-1234" not in material.sent_text(False)


def test_every_broken_code_has_a_text():
    from commandpilot.flows.attachments import texts

    for code in pj.BROKEN_CODES:
        assert texts.PROJECT_PROBLEM_TEXTS[code]
    from commandpilot.pilot_call import rag

    for code in (*rag.ERROR_CODES, "unknown_case", "busy"):
        assert texts.RAG_TEXTS[code]
