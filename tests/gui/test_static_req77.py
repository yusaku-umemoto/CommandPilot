"""REQ-77：画面の HTML・CSS の決まり。レポートが進捗の前にあり、進捗は畳める囲み。結果の印の class が、ライト・ダークの両方で決まっている色の変数だけで色づけされ、
ダークの値は2か所でそろっている。logs investigate の表示は今のまま（新しい並びを使わない）。
"""

from __future__ import annotations

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "src" / "commandpilot" / "gui" / "static"
SRC = STATIC.parents[1]
HTML = (STATIC / "index.html").read_text("utf-8")
APP_CSS = (STATIC / "app.css").read_text("utf-8")
PILOT_CSS = (STATIC / "pilot.css").read_text("utf-8")
TONES = ("ok", "ng", "warn", "muted")


def block_after(text: str, marker: str) -> str:
    start = text.index(marker)
    open_at = text.index("{", start)
    depth, index = 0, open_at
    while True:
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return text[open_at + 1 : index]
        index += 1


def variables(block: str) -> dict[str, str]:
    return dict(re.findall(r"(--pilot-color-[\w-]+):\s*([^;]+);", block))


def test_the_progress_box_comes_before_the_answer_and_the_report_is_a_separate_window():
    # REQ-86：会話の欄は、依頼の吹き出し → 進み具合（畳める囲み）→ 答え（数行）→ 承認・質問。レポート本体は別の窓（ai-report-dialog）で開く
    pane = HTML[HTML.index('<aside id="ai-pane"') : HTML.index("</aside>", HTML.index('<aside id="ai-pane"'))]
    order = [pane.index(f'id="{name}"') for name in ("ai-user-bubble", "ai-progress", "ai-answer", "ai-asks")]
    assert order == sorted(order)
    assert 'id="ai-report-body"' not in pane and 'id="ai-report"' not in pane  # レポート本体は欄の中に置かない
    dialog = HTML[HTML.index('<dialog id="ai-report-dialog"') : HTML.index("</dialog>", HTML.index('<dialog id="ai-report-dialog"'))]
    for element_id in ("ai-report-status", "ai-report-body", "ai-report-steps", "ai-report-copy", "ai-report-export", "ai-report-close"):
        assert f'id="{element_id}"' in dialog
    progress = re.search(r'<details id="ai-progress"[^>]*>', pane).group(0)
    assert "cp-ai-box" in progress and "cp-ai-box--progress" in progress
    assert progress.count("hidden") == 1 and "open" not in progress.replace("hidden", "").split()  # 畳める囲み（<details>）。開閉は画面が決める
    assert '<summary id="ai-progress-summary"' in pane and 'id="ai-steps"' in pane[pane.index('<details id="ai-progress"') :]


def test_the_box_styles_exist_for_the_frame_the_background_and_the_title():
    box = re.search(r"\.cp-ai-box \{([^}]*)\}", APP_CSS).group(1)
    assert "border" in box and "background" in box and "padding" in box
    assert ".cp-ai-box-title" in APP_CSS and "summary.cp-ai-box-title" in APP_CSS


def test_every_badge_tone_has_a_class_that_uses_only_color_variables_defined_for_light_and_dark():
    light = variables(block_after(PILOT_CSS, "\n:root {"))
    dark_media = variables(block_after(PILOT_CSS, ':root:not([data-theme="light"])'))
    dark_forced = variables(block_after(PILOT_CSS, ':root[data-theme="dark"]'))
    assert dark_media == dark_forced  # ダークの値は2か所に同じ値で書く（決まり）
    for tone in TONES:
        rule = re.search(rf"\.cp-ai-badge--{tone} \{{([^}}]*)\}}", APP_CSS)
        assert rule is not None, tone
        used = re.findall(r"var\((--pilot-color-[\w-]+)\)", rule.group(1))
        assert len(used) >= 2, tone  # 背景と文字
        for name in used:
            assert name in light and name in dark_media, (tone, name)  # ライト・ダークの両方で決まっている
        assert not re.search(r"#[0-9a-fA-F]{3,6}\b|rgb\(", rule.group(1)), tone  # 色を直接書かない（変数だけ）


def test_the_badge_base_style_has_text_so_the_color_is_not_the_only_signal():
    base = re.search(r"\.cp-ai-badge \{([^}]*)\}", APP_CSS).group(1)
    assert "font-weight" in base and "white-space: nowrap" in base


def test_the_table_has_borders_and_stripes_and_the_code_box_and_values_are_monospace():
    assert re.search(r"\.cp-ai-table th, \.cp-ai-table td \{[^}]*border:", APP_CSS)
    assert "nth-child(even)" in APP_CSS and "--pilot-color-stripe" in APP_CSS
    assert re.search(r"\.cp-ai-value-code[^{]*\{[^}]*font-family: Menlo", APP_CSS) and ".cp-ai-code-text" in APP_CSS


def test_the_logs_investigate_output_does_not_use_the_new_layout():
    for path in ("cli/render_logs.py", "flows/logs_investigate.py", "cli/logs_cmd.py"):
        file = SRC / path
        if file.exists():
            text = file.read_text("utf-8")
            assert "report_layout" not in text and "report_record" not in text, path  # 範囲の外：見た目は今のまま（REQ-77 の事前の質問の答え）


def test_the_progress_heading_and_the_detail_heading_use_the_req64_words():
    source = (STATIC / "terminal.js").read_text("utf-8")
    assert "ステップ）`;" in source and " 手）`" not in source  # 「1手」は「ステップ」に直した（REQ-64）
    assert "'完了条件'" in source and "'完了の条件'" not in source
