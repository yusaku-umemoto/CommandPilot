"""設定の覚え方（REQ-33）：使う人向けの説明（guide/ja/settings.md）に、3つの保存モードの使い方と限界（スワップ・休止状態）を書いてあること。"""

from __future__ import annotations

from pathlib import Path

GUIDE = (Path(__file__).resolve().parent.parent / "guide" / "ja" / "settings.md").read_text("utf-8")


def section() -> str:
    return GUIDE[GUIDE.index("## 3つの保存モード"):]


def test_the_readme_explains_the_three_modes_and_how_to_change_them():
    text = section()
    for expected in ("ローカルに保存（既定）", "指定したファイルに保存", "保存しない", "persistent", "file", "memory", "[storage]",
                     "commandpilot-cli config mode", "TTY でなければ"):
        assert expected in text, expected


def test_the_readme_says_what_the_memory_modes_do_to_the_cli_and_the_vault():
    text = section()
    for expected in ("画面で操作してください（このモードでは手元に書きません）", "終了コード 2", "OS の資格情報ストアに入れません", "API キーは、どのモードでも OS の資格情報ストア",
                     "webview/", "既に書き出したファイルを「指定したファイルに保存」で使う手順", "取り込み"):
        assert expected in text, expected


def test_the_readme_says_the_limits_including_swap_and_hibernation_and_names_no_service():
    text = section()
    assert "スワップ・休止状態" in text and "防げません" in text
    assert "強く終わらせたとき" in text and "古い資格情報ストアの項目" in text
    for service in ("Google", "Dropbox", "OneDrive", "iCloud", "SharePoint"):
        assert service not in text, service
