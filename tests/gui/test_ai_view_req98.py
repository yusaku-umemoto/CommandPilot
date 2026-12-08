"""AI の欄の機器一覧の編集の確かめの表・戻すカード（REQ-98。gui/ai_view.py）：文字は全部「文字として出す」処理を通す。登録の戻すカードは今までどおり。値はすべて架空。"""

from __future__ import annotations

from commandpilot.gui import ai_view


def row(**more):  # noqa: ANN003, ANN201
    base = dict(index=0, title="sw1", lines=(("ホスト", "192.0.2.11", "192.0.2.21"),), details=(), note="", error="", mark="", checked=True)
    base.update(more)
    return ai_view.edit_row_item(**base)


def table(rows, **more):  # noqa: ANN001, ANN003, ANN201
    base = dict(op="edit_device", title="機器の編集の確認", note="確かめてください", rows=rows, exclusive=False, dests=[], dest_label="", dest_chosen=None, problem="",
                run_label="1 台のホストを変更", confirm_note="", undo_note="戻せます", whole_delete=False)
    base.update(more)
    return ai_view.edit_table_view(**base)


def test_the_table_card_has_the_kind_the_buttons_and_the_cancel_value():
    view = table([row()])
    assert view["kind"] == ai_view.KIND_EDIT_TABLE == "edit_table" and view["cancel_value"] == ai_view.EDIT_CANCEL_VALUE and view["cancel_label"] == "やめる"
    assert view["rows"][0]["lines"] == [{"label": "ホスト", "before": "192.0.2.11", "after": "192.0.2.21"}] and view["rows"][0]["selectable"] is True


def test_invisible_and_control_characters_in_names_and_values_are_made_visible():
    item = row(title="sw‮1\x07", lines=(("名​前", "a\nb", "c‮d"),), details=("中\x1b身",), mark="印‮", note="n\x00")
    text = str(item)
    for bad in ("‮", "​", "\x07", "\x1b", "\x00", "\n"):
        assert bad not in text
    assert "\\u202e" in text and "\\x07" in text


def test_html_in_names_is_kept_as_plain_text_for_the_screen_to_put_in_as_text():
    item = row(title="<img src=x onerror=alert(1)>", details=("<script>alert(1)</script>",))
    assert item["title"] == "<img src=x onerror=alert(1)>" and item["details"] == ["<script>alert(1)</script>"]  # 画面は textContent だけで入れる（HTML にしない）


def test_a_row_with_an_error_cannot_be_selected_and_is_not_checked():
    item = row(error="同じ名前の機器があります", checked=True)
    assert item["selectable"] is False and item["checked"] is False


def test_the_chosen_destination_must_be_one_of_the_candidates():
    assert table([row()], dests=["大阪", "東京"], dest_chosen=1)["dest_chosen"] == 1
    assert table([row()], dests=["大阪"], dest_chosen=5)["dest_chosen"] is None
    assert table([row()], dests=["大阪"], dest_chosen=None)["dest_chosen"] is None
    assert table([row()], dests=[], dest_chosen=0)["dest_chosen"] is None


def test_the_whole_delete_flag_and_notes_are_carried():
    view = table([row()], whole_delete=True, notes=["手元で見つけた機器：lab-sw01"], confirm_note="確認の窓が出ます")
    assert view["whole_delete"] is True and view["notes"] == ["手元で見つけた機器：lab-sw01"] and view["confirm_note"] == "確認の窓が出ます"


def test_the_undo_card_for_a_registration_keeps_its_old_texts_and_a_change_gets_the_lines_and_the_title():
    old = ai_view.undo_confirm_view(devices=["sw-a1"], folders=["東京/新館"], keep=[])
    assert old["title"] == "さっきの登録を元に戻します" and "lines" not in old and old["note"].startswith("次の物を、機器一覧から消します")
    new = ai_view.undo_confirm_view(devices=(), folders=(), keep=["web01：戻せません"], lines=["sw1 のホスト 192.0.2.21 → 192.0.2.11"], title="さっきの変更を元に戻します")
    assert new["title"] == "さっきの変更を元に戻します" and new["lines"] == ["sw1 のホスト 192.0.2.21 → 192.0.2.11"] and new["note"].startswith("次の変更を戻します")
    assert new["undo_value"] == old["undo_value"] and new["cancel_value"] == old["cancel_value"]
