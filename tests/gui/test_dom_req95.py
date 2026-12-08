"""REQ-95 の画面の動き（機器一覧を取り込む3つの入口・［＋］のキーボード操作・［ひな形を保存…］・端末を広く表示）。
本物の terminal.js・index.html を node の簡易の DOM で動かす（tests/gui/dom_harness.js）。窓・機器・LLM は使わない。

見張りの確かめ：直した所を壊した terminal.js では、シナリオの確かめで落ちる（今の REQ-94 の試験と同じ形）。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.gui.test_dom_behavior import STATIC, assert_scenario_check_fails, run_scenario

ENTRY = "devices_entry_req95"
WIDE = "wide_view_req95"
SOURCE = (STATIC / "terminal.js").read_text("utf-8")
HTML = (STATIC / "index.html").read_text("utf-8")
CSS = (STATIC / "app.css").read_text("utf-8")


def test_the_three_entrances_the_plus_button_by_keyboard_and_the_template_button_behave_as_decided():
    assert run_scenario(ENTRY) == {"menuEntry": True, "plus": True, "template": True}


def test_wide_view_hides_the_top_bar_and_the_devices_pane_and_restores_them_as_they_were():
    assert run_scenario(WIDE) == {"hidden": True, "restored": True, "narrow": True, "ai": True, "noSave": True}


@pytest.mark.parametrize("name, old, new", [
    # 入口：空いた所の右クリックのメニューの［機器一覧を取り込む…］
    (ENTRY, "  $('tree-menu-import').addEventListener('click', () => openImport(''));", ""),
    # ［＋］：押してもメニューを開かない／すぐ下に開かない（ボタンの印を付けない）
    (ENTRY, "    showMenu(treeMenu, rect.left, rect.bottom, false, devicesAddButton);\n    devicesAddButton.setAttribute('aria-expanded', 'true');",
     "    showMenu(treeMenu, rect.left, rect.bottom, false, devicesAddButton);"),
    # Esc で閉じたあとに［＋］へフォーカスを戻さない
    (ENTRY, "if (opener !== null && wasOpen) opener.focus();", ""),
    # ↑↓・Home・End で項目を移れない
    (ENTRY, "      items[next].focus();\n", ""),
    # 閉じるとき、開いたボタンの印（aria-expanded）を戻さない
    (ENTRY, "    devicesAddButton.setAttribute('aria-expanded', 'false');\n  };", "  };"),
    # ひな形：保存先を画面から渡す／答えを欄に入れない
    (ENTRY, "api().devices_template_save()", "api().devices_template_save('/tmp/x.xlsx')"),
    (ENTRY, "      $('import-file').value = result.path;\n      dropImportPreview();   // 欄の中身が変わったので", "      dropImportPreview();   // 欄の中身が変わったので"),
    # 広く表示：機器一覧を隠さない／上の帯を隠さない／押している印を付けない／戻す説明に替えない
    (WIDE, "devicesOpen: devicesWanted && !wideMode,", "devicesOpen: devicesWanted,"),
    (WIDE, "    topBar.hidden = on;\n", ""),
    (WIDE, "    wideToggle.setAttribute('aria-pressed', on ? 'true' : 'false');\n", ""),
    (WIDE, "    wideToggle.setAttribute('title', label);\n", ""),
    # 広く表示している間に、利用者の開け直しを忘れる（戻したあとの窓の幅による自動のたたみが変わる）
    (WIDE, "if (!layout.tight && !wideMode) devicesForced = false;", "if (!layout.tight) devicesForced = false;"),
    # 「機器一覧を開く」が広く表示の間も出る
    (WIDE, "$('devices-open').hidden = layout.showDevices || wideMode;", "$('devices-open').hidden = layout.showDevices;"),
    # 戻さずにボタンが一方通行になる／端末の大きさを合わせ直さない
    (WIDE, "  wideToggle.addEventListener('click', () => setWide(!wideMode));", "  wideToggle.addEventListener('click', () => setWide(true));"),
    (WIDE, "    applyPanes();\n    requestAnimationFrame(() => {   // 上の帯の高さが変わる", "    requestAnimationFrame(() => {   // 上の帯の高さが変わる"),
])
def test_breaking_the_fixes_is_noticed(tmp_path: Path, name: str, old: str, new: str):
    assert_scenario_check_fails(name, tmp_path, old, new)


def test_the_wide_view_does_not_touch_escape_or_the_saved_settings():
    """Esc では戻さない（端末へ送るキーのため）。設定には保存しない。キーの処理も保存の口も、広く表示のコードには無い。"""
    start = SOURCE.index("  // ---- 端末を広く表示（REQ-95）")
    block = SOURCE[start:SOURCE.index("  const savePaneWidth", start)]
    assert "keydown" not in block and "Escape" not in block and "key ===" not in block
    assert "api()" not in block and "comfort" not in block  # 設定にも Python にも書かない
    assert "let wideMode = false;" in SOURCE  # 起動したときはいつもふつうの表示
    assert len(re.findall(r"wideMode = ", SOURCE)) == 2  # 初めの値と、切り替えの1か所だけ


def test_the_html_and_css_have_the_new_parts():
    assert re.search(r'<button id="wide-toggle"[^>]*aria-pressed="false"[^>]*aria-label="端末を広く表示"', HTML)
    tabrow = HTML[HTML.index('<div class="cp-tabrow">'):HTML.index('id="tab-menu"')]
    assert tabrow.index('id="log-state"') < tabrow.index('id="wide-toggle"')  # タブの列の右端（ログの所の後ろ）
    top = HTML[HTML.index('<header class="cp-top">'):HTML.index("</header>")]
    assert "wide-toggle" not in top  # 上の帯の外
    help_end = HTML.index('id="devices-help"')
    assert HTML.index('id="devices-add"') > help_end and HTML.index('id="devices-add"') < HTML.index('id="devices-toggle"')
    assert re.search(r'<button id="devices-add"[^>]*aria-haspopup="menu"[^>]*aria-expanded="false"[^>]*aria-controls="tree-menu"', HTML)
    assert ".cp-top[hidden] { display: none; }" in CSS  # 隠す決まりは CSS にも
    assert "data:image/svg+xml" in CSS  # アイコンは SVG（今の CSP の範囲：img-src に data: がある）
    assert "img-src 'self' data:" in HTML
