"""REQ-69：画面の側（index.html・terminal.js）。AI タブのキーの欄と認証情報のタブに「確認」のボタンがあり、押したときだけ口を呼ぶ。"""

from __future__ import annotations

import re
from pathlib import Path

from commandpilot.gui.bridge import PUBLIC_NAMES

STATIC = Path(__file__).resolve().parents[2] / "src" / "commandpilot" / "gui" / "static"
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
JS = (STATIC / "terminal.js").read_text(encoding="utf-8")


def test_the_two_check_doors_are_public_and_the_screen_calls_them():
    for name in ("llm_key_check", "credentials_check"):
        assert name in PUBLIC_NAMES and f"api().{name}(" in JS, name


def test_the_check_buttons_exist_in_the_key_box_and_the_credentials_tab():
    assert re.search(r'<button id="llm-key-check"[^>]*>確認</button>', HTML)
    assert re.search(r'<button id="cred-check"[^>]*>確認</button>', HTML)
    key_box = HTML[HTML.index('<fieldset id="llm-key-box"'):HTML.index("</fieldset>", HTML.index('<fieldset id="llm-key-box"'))]
    assert 'id="llm-key-check"' in key_box  # キーを使わない形式では、キーの欄ごと隠れる（押せない）


def test_the_credentials_table_has_the_password_column_and_the_unknown_note():
    head = re.search(r'<thead><tr>(.*?)</tr></thead>', HTML[HTML.index('aria-label="認証情報の一覧"'):], re.DOTALL).group(1)
    assert re.findall(r"<th>(.*?)</th>", head) == ["名前", "ユーザー名", "認証方式", "パスワード", "秘密鍵ファイル", "enable パスワード"]
    assert 'id="cred-unknown-note"' in HTML


def test_the_screen_reads_nothing_by_itself_and_only_the_buttons_call_the_check_doors():
    # 確かめの口は、ボタンの click からだけ呼ぶ（一覧を開く・選ぶの処理からは呼ばない）
    for name, button in (("llm_key_check", "llm-key-check"), ("credentials_check", "cred-check")):
        calls = [m.start() for m in re.finditer(rf"api\(\)\.{name}\(", JS)]
        assert len(calls) == 1
        handler = JS.rfind(f"$('{button}').addEventListener('click'", 0, calls[0])
        assert handler != -1 and calls[0] - handler < 900, name
