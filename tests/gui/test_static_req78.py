"""REQ-78：画面（index.html・terminal.js・app.css）の新しい要素と文言、画面から呼べる3つの口。文は textContent で入れる（HTML の文字列として組み立てない）。"""

from __future__ import annotations

import re
from pathlib import Path

from commandpilot.gui.bridge import PUBLIC_NAMES

STATIC = Path(__file__).resolve().parents[2] / "src" / "commandpilot" / "gui" / "static"
HTML = (STATIC / "index.html").read_text("utf-8")
JS = (STATIC / "terminal.js").read_text("utf-8")
CSS = (STATIC / "app.css").read_text("utf-8")

NEW_NAMES = ("devices_import_choose_file", "devices_import_preview", "devices_import")
ELEMENTS = ("folder-menu-import", "import-dialog", "import-title", "import-file", "import-choose", "import-folder", "import-folder-list",
            "import-check", "import-message", "import-view", "import-apply", "import-cancel")


def test_the_three_names_are_public_once_and_terminal_js_uses_each():
    for name in NEW_NAMES:
        assert PUBLIC_NAMES.count(name) == 1, name
        assert f"api().{name}(" in JS, name
    assert len(PUBLIC_NAMES) == 138


def test_each_new_element_exists_once_and_the_menu_item_has_its_text():
    for element_id in ELEMENTS:
        assert len(re.findall(rf'id="{element_id}"', HTML)) == 1, element_id
    menu = HTML[HTML.index('<div id="folder-menu"'):]
    menu = menu[: menu.index("</div>")]
    assert re.findall(r'<button id="folder-menu-import"[^>]*role="menuitem"[^>]*>([^<]*)</button>', menu) == ["機器一覧を取り込む…"]


def test_the_dialog_texts_say_what_will_happen():
    dialog = HTML[HTML.index('<dialog id="import-dialog"'):]
    dialog = dialog[: dialog.index("</dialog>")]
    for text in ("機器一覧を取り込む", "取り込むファイル（.csv・.tsv・.xlsx）", "ファイルを選ぶ…", "機器一覧の登録先フォルダ", "確認する", "取り込む", "閉じる",
                 "が空の機器を入れるフォルダです", "まだ無いフォルダは作ります"):
        assert text in dialog, text
    assert "設定変更" not in dialog  # 画面に使わない語


def test_the_empty_guidance_has_the_import_button_and_the_texts_are_in_the_script():
    assert "importButton.textContent = '機器一覧を取り込む…'" in JS
    for text in ("UnisonPilot の台帳として読みます", "取り込む機器（", "作るフォルダ（", "入らない行（", "機種が分からない行（", "使わない列（",
                 "読まなかった列（", "CommandPilot に無い認証情報（", "取り込みは止めません", "取り込まない（既定）", "Linux として取り込む",
                 "Cisco IOS として取り込む", "台を取り込みました"):
        assert text in JS, text
    assert "設定変更" not in JS[JS.index("機器一覧を取り込む（REQ-78）"):JS.index("// ---- 機器の窓（足す・直すで共通）")]


def test_the_import_part_builds_the_screen_with_dom_parts_and_the_apply_needs_a_human():
    block = JS[JS.index("機器一覧を取り込む（REQ-78）"):JS.index("// ---- 機器の窓（足す・直すで共通）")]
    assert "innerHTML" not in block and "outerHTML" not in block and "insertAdjacentHTML" not in block
    apply = block[block.index("$('import-apply').addEventListener('click'"):]
    assert apply.index("event.isTrusted !== true") < apply.index("api().devices_import(token)")


def test_the_style_for_the_import_view_exists():
    assert ".cp-import-section" in CSS and ".cp-import-platform" in CSS
