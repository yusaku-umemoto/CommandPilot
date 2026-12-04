"""画面の静的ファイルの検査（REQ-70）：Ctrl+V は画面の側でクリップボードを読まない・⌘ と Ctrl は OS で書き分ける・新しい欄の id・
新しい画面の言葉が REQ-64 の言葉の検査（test_static_req64。古い言葉を使わない）に合う。窓は開かない。"""

from __future__ import annotations

import re

from tests.gui.test_static import STATIC, js_source, strip_js_comments
from tests.gui.test_static_req64 import OLD_WORDS, html_text

NEW_IDS = (
    # 初めての起動：機器の窓の「新しいフォルダ…」
    "dev-new-folder", "dev-new-folder-name", "dev-new-folder-create",
    # 全体の既定の LLM プロファイル（「安全」タブ）
    "settings-llm-default-row", "settings-llm-default", "settings-llm-list", "settings-llm-warning", "settings-note-llm",
    # フォルダの設定：すべてのプロファイル
    "folder-llm-all-warning",
    # AI の欄：許可が無いときのボタン
    "ai-nopermission", "ai-open-folder-settings", "ai-open-safety",
    # フォント名のプルダウンと見本
    "display-font-select", "display-font-other", "display-font-family", "display-font-sample",
)


def html() -> str:
    return re.sub(r"<!--.*?-->", "", (STATIC / "index.html").read_text("utf-8"), flags=re.DOTALL)


def test_the_screen_never_reads_the_clipboard_itself():
    """Windows の WebView2 は、画面の側の読み取りのたびに「クリップボードの参照」の許可の窓を出す。Ctrl+V も右クリックも Python の側で読む。"""
    raw = (STATIC / "terminal.js").read_text("utf-8")
    assert "readText" not in raw  # コメントにも書かない（書き戻されたとき、検査が見つける）
    assert "navigator.clipboard.readText" not in strip_js_comments(raw)
    source = js_source()
    assert "api().paste_clipboard(tab.gen)" in source
    assert "navigator.clipboard.writeText(" in source  # 書き出し（コピー）は今までどおり
    assert "readText" not in html()


def test_the_paste_takes_one_request_at_a_time():
    source = js_source()
    assert "pasting: false" in source  # タブごとの印
    assert "if (!tab.connected || tab.pasting) return;" in source
    assert "tab.pasting = true;" in source and "tab.pasting = false;" in source
    assert "const pressedWhilePasting = tab.pasting;" in source


def test_the_key_names_are_written_per_os_and_not_both_at_once():
    page = html()
    assert "Ctrl（⌘）" not in page and "Ctrl/⌘" not in page
    assert "⌘" not in page  # HTML には Ctrl とだけ書き、Mac のときだけ JS が書き換える
    assert 'Shift／<span class="cp-mod-key">Ctrl</span>で複数選択' in page
    assert '<span class="cp-mac-only" hidden>Mac の Cmd+C・Cmd+V は、常に OS のコピー・貼り付けです。</span>' in page
    source = js_source()
    assert "element.textContent = mac ? '⌘' : 'Ctrl'" in source and "element.hidden = !mac" in source
    assert "applyPlatform(info.platform);" in source


def test_the_new_fields_have_their_ids_once():
    page = html()
    for name in NEW_IDS:
        assert len(re.findall(rf'\sid="{re.escape(name)}"', page)) == 1, name
    assert "<select id=\"display-font-select\"" in page and "<input id=\"display-font-family\"" in page  # 保存の値は打ち込みの欄から


def test_the_folder_choice_has_all_and_the_default_has_three_choices():
    page = html()
    folder = re.search(r'<select id="folder-llm-mode".*?</select>', page, flags=re.DOTALL).group(0)
    assert [m for m in re.findall(r'value="([^"]*)"', folder)] == ["inherit", "none", "list", "all"]
    assert "すべてのプロファイル（あとから追加したプロファイルも許可）" in folder
    default = re.search(r'<select id="settings-llm-default".*?</select>', page, flags=re.DOTALL).group(0)
    assert [m for m in re.findall(r'value="([^"]*)"', default)] == ["none", "list", "all"]
    assert "許可しない（既定）" in default and "選択したプロファイルのみ" in default
    assert "全体の既定の LLM プロファイル" in page
    assert "あとから追加したプロファイル（外の送り先を含む）にも、このフォルダの機器の出力が送られます" in page
    assert "あとから追加したプロファイル（外の送り先を含む）にも、全体の既定を継承しているフォルダの機器の出力が送られます" in page


def test_the_font_sample_is_set_by_script_without_a_style_attribute():
    """CSP の決まりの中：見本のフォントは JS で当てる（要素の style 属性は書かない）。"""
    page = html()
    assert 'id="display-font-sample"' in page and "style=" not in re.search(r'<p id="display-font-sample"[^>]*>', page).group(0)
    assert "$('display-font-sample').style.fontFamily = " in js_source()
    assert "setAttribute('style'" not in js_source() and ".cssText" not in js_source()


def test_the_new_screen_words_do_not_use_the_old_words():
    """追加した画面の言葉（HTML の文・JS の文）に、REQ-64 の古い言葉（窓・確かめ・ホスト鍵 など）が無い。"""
    page = html_text() + js_source()
    for needle in ("新しいフォルダ…", "フォルダを作成", "全体の既定", "OS の既定（空欄）", "その他（名前を入力）", "設定ダイアログの「安全」タブを開く",
                   "フォルダの設定を開く…"):
        assert needle in page, needle
    new_texts = ["機器を入れる新しいフォルダを、最上位に作れます", "先に、新しいフォルダの名前を入れて［フォルダを作成］を押してください",
                 "すべてのプロファイル", "OS の既定（空欄）", "その他（名前を入力）", "フォント名（一覧に無い名前を打ち込む）",
                 "フォルダの設定が「親フォルダから継承」のまま、いちばん上まで行ったフォルダで、この値を使います"]
    for text in new_texts:
        assert OLD_WORDS.search(text) is None, text
