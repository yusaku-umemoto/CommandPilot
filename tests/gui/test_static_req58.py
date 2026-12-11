"""画面の静的ファイルの検査（REQ-58）：「設定の覚え方」タブのいちばん上の置き場所の欄・3行それぞれの「開く」「コピー」・案内の1行・
JavaScript は場所の種類だけを渡しパスを textContent で出す・公開の口に2つが入っている。窓は開かない。"""

from __future__ import annotations

import re

from commandpilot.gui.bridge import PUBLIC_NAMES
from tests.gui.test_static import STATIC, js_source, part_of, violations

KINDS = ("settings", "data", "logs")
LABELS = {"settings": "設定フォルダ", "data": "データフォルダ", "logs": "端末ログフォルダ"}


def html() -> str:
    return (STATIC / "index.html").read_text("utf-8")


def storage_panel() -> str:
    return part_of(html(), '<section id="settings-panel-storage"', "</section>")


def places_box() -> str:
    panel = storage_panel()
    return panel[:panel.index("設定のエクスポート")]


def test_the_two_doors_are_public_and_the_javascript_calls_each_from_one_place():
    source = js_source()
    assert "locations_view" in PUBLIC_NAMES and "locations_open" in PUBLIC_NAMES and len(PUBLIC_NAMES) == 138
    assert source.count("api().locations_view(") == 1 and source.count("api().locations_open(") == 1


def test_the_first_box_of_the_storage_tab_is_the_places_box_before_the_mode_section():
    panel = storage_panel()
    headings = re.findall(r'<h3 class="cp-section-title"[^>]*>([^<]*)</h3>', panel)
    assert headings[0] == "保存先" and headings[1] == "設定の保存モード"
    assert panel.index("保存先") < panel.index("設定の保存モード") < panel.index("設定のエクスポート")


def test_the_places_box_has_the_guide_line_under_the_heading():
    box = places_box()
    guide = "画面内の「設定フォルダ」「データフォルダ」は、以下の場所を指します"
    assert guide in box and box.index('id="places-title"') < box.index(guide) < box.index('data-place-row="settings"')


def test_each_of_the_three_rows_has_a_label_a_path_field_and_the_open_and_copy_buttons():
    box = places_box()
    for kind in KINDS:
        row = part_of(box, f'data-place-row="{kind}"', "</div>")
        assert LABELS[kind] in row
        assert f'data-place-path="{kind}"' in row
        assert re.search(rf'<button[^>]*data-place-open="{kind}"[^>]*>開く</button>', row), kind
        assert re.search(rf'<button[^>]*data-place-copy="{kind}"[^>]*>コピー</button>', row), kind
    assert len(re.findall(r"data-place-open=", box)) == 3 and len(re.findall(r"data-place-copy=", box)) == 3
    assert box.index(LABELS["settings"]) < box.index(LABELS["data"]) < box.index(LABELS["logs"])


def test_the_mode_line_is_hidden_at_first_and_the_result_line_exists_and_the_profile_note_is_gone():
    box = places_box()
    assert re.search(r'<p id="places-mode-line"[^>]*\shidden', box)
    assert 'id="places-message"' in box and 'id="places-profile-note"' not in html()  # REQ-81 件16：llm-profiles.json の注意はやめた


def test_the_path_field_wraps_long_paths():
    css = (STATIC / "app.css").read_text("utf-8")
    rule = part_of(css, ".cp-place-path {", "}")
    assert "overflow-wrap: anywhere" in rule and "word-break: break-all" in rule
    assert 'class="cp-place-path"' in html()
    assert "var(--pilot-font-family-mono, Consolas, Menlo, monospace)" in rule  # テーマで定義してある等幅の変数（ほかの等幅の指定と同じ）


def test_the_javascript_passes_only_the_kind_and_shows_the_paths_as_text():
    source = js_source()
    assert "api().locations_open(button.dataset.placeOpen)" in source  # 画面の側のパスの文字は渡さない
    assert not re.search(r"locations_open\([^)]*(placePaths|_dir|\.value)", source)
    block = part_of(source, "const loadLocations", "const reloadLocationsIfShown")
    assert ".textContent = placePaths[kind]" in block and "innerHTML" not in block
    assert "$('places-mode-line').textContent = view.mode_line" in block
    assert "navigator.clipboard.writeText(text)" in part_of(source, "data-place-copy", "const renderStorage")
    assert "settingsTabHooks.storage = async () => {\n    loadLocations();" in source  # タブを開いたとき読む
    assert "reloadLocationsIfShown();" in part_of(source, "const renderStorage", "const refreshAfterStorageChange")  # 覚え方が変わったとき読み直す
    assert violations(source) == []
