"""プロンプトの色（REQ-82 件33）の置き場所の静的な確かめ：色を付ける処理は terminal.js の 'output' の書き込みの直前の1か所だけ。
端末ログ・操作記録・AI の側（Python）は prompt_color を読まない（色は表示のためだけ）。"""

from __future__ import annotations

import re
from pathlib import Path

from tests.gui.test_static import js_source

SRC = Path(__file__).resolve().parents[2] / "src" / "commandpilot"


def test_the_color_is_added_in_one_place_just_before_the_output_is_written_to_the_terminal():
    source = js_source()
    assert source.count("const promptColorize = ") == 1 and source.count("promptColorize(") == 1  # 定義1つと、'output' の書き込みの1回だけ
    output = source[source.index("case 'output':"):][:400]
    assert "tab.terminal.write(promptColorize(tab, event.text), () =>" in output
    assert source.count("1;38;2;") == 1  # 色の指定を組み立てるのは、この処理の中だけ
    start = source.index("const promptColorize")
    end = source.index("const drawn = new Map()")
    assert "1;38;2;" in source[start:end]
    # 端末へ送る口・貼り付けの口・描いた文字の数は、色を付けた文字を使わない
    assert "send_input(tab.gen, promptColorize" not in source and "display_done(promptColorize" not in source
    # 水位は Python が数えた数（event.chars）のまま
    assert "markDrawn(event.gen, event.chars)" in output


def test_the_colorizer_leaves_lines_with_escape_sequences_and_long_lines_alone():
    source = js_source()
    body = source[source.index("const promptColorize"):source.index("const drawn = new Map()")]
    assert "PROMPT_LINE_LIMIT" in body and "line.skip = true" in body  # 長い行・制御文字の混じった行は触らない
    assert "if (display.prompt_color_enabled === false)" in body  # オフなら何もしない


def test_only_settings_the_cli_help_and_the_bridge_display_read_the_prompt_color_in_python():
    users = {path.relative_to(SRC).as_posix() for path in SRC.rglob("*.py") if re.search(r"prompt_color", path.read_text("utf-8"))}
    assert users == {"settings/config.py", "settings/comfort_edit.py", "gui/bridge.py", "cli/main.py"}, users
    bridge = (SRC / "gui" / "bridge.py").read_text("utf-8")
    start = bridge.index("def _display_view")
    end = bridge.index("    def resize(", start)
    assert "prompt_color" not in bridge[:start] + bridge[end:]  # 画面へ返す表示の値（_display_view）の中だけ


def test_the_terminal_log_the_operation_record_and_the_ai_code_do_not_mention_the_color():
    for folder in ("terminal", "flows", "safety", "storage"):
        for path in (SRC / folder).rglob("*.py"):
            assert "prompt_color" not in path.read_text("utf-8"), path
    assert "prompt_color" not in (SRC / "gui" / "ai_pane.py").read_text("utf-8")
