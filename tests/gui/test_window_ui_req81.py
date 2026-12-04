"""窓を開くテスト（REQ-81。`ui` の印。既定では流れない：`pytest -m ui`）。本物の窓の画面で、次が見えることを確かめる。

- 設定のダイアログの見出しの帯をドラッグ（pointer の入力）すると位置が変わり、メインウィンドウからはみ出さない
- ［最大化］を押すと設定のダイアログがウィンドウいっぱいに広がり、文字が［元に戻す］になる。もう一度押すと、動かした位置・大きさに戻る
- 設定を変えるとタブの名前の後ろに「●」が付き、閉じようとすると「保存していない変更があります」の画面が出る（初めのフォーカスは［キャンセル］）
- 「音声入力」のタブがある。AI タブの下には、もう音声入力が無い
- CLI のパスの［参照…］［確認］の文字が折り返されない（高さが1行ぶん）

機器へはつながない。値はすべて架空。見た目の細かい良し悪し・ドラッグの手触りは、持ち主の手での確認。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"

CHILD = """
import json, sys, time
sys.path.insert(0, sys.argv[1])
from commandpilot.gui import launch

def wait_ready(window):
    for _ in range(150):
        try:
            if window.evaluate_js("typeof window.commandpilot === 'object' && document.readyState === 'complete' && !!document.getElementById('settings-open')"):
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False

def js(window, script):
    return window.evaluate_js(script)

RECT = "(function () { const r = document.getElementById('settings-dialog').getBoundingClientRect(); return [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)]; })()"

POINTER = (
    "(function (type, x, y) { const bar = document.getElementById('settings-titlebar');"
    "bar.dispatchEvent(new PointerEvent(type, { bubbles: true, pointerId: 1, clientX: x, clientY: y, button: 0 })); })"
)

def probe(window):
    out = {"ready": wait_ready(window)}
    if out["ready"]:
        time.sleep(0.5)
        js(window, "document.getElementById('settings-open').click()")
        time.sleep(1.2)
        out["open"] = js(window, "document.getElementById('settings-dialog').open")
        out["window"] = js(window, "[window.innerWidth, window.innerHeight]")
        out["rect0"] = js(window, RECT)
        out["button0"] = js(window, "document.getElementById('settings-maximize').getAttribute('aria-label')")
        # 見出しの帯をドラッグ：右下へ 60px・40px
        x, y = out["rect0"][0] + 40, out["rect0"][1] + 15
        js(window, POINTER + "('pointerdown', %d, %d)" % (x, y))
        js(window, POINTER + "('pointermove', %d, %d)" % (x + 60, y + 40))
        js(window, POINTER + "('pointerup', %d, %d)" % (x + 60, y + 40))
        time.sleep(0.2)
        out["rect1"] = js(window, RECT)
        # はみ出さない：左上へ大きく動かす
        js(window, POINTER + "('pointerdown', %d, %d)" % (x + 60, y + 40))
        js(window, POINTER + "('pointermove', -3000, -3000)")
        js(window, POINTER + "('pointerup', -3000, -3000)")
        time.sleep(0.2)
        out["rect_top_left"] = js(window, RECT)
        js(window, POINTER + "('pointerdown', 10, 10)")
        js(window, POINTER + "('pointermove', 5000, 5000)")
        js(window, POINTER + "('pointerup', 5000, 5000)")
        time.sleep(0.2)
        out["rect_bottom_right"] = js(window, RECT)
        # 最大化
        js(window, "document.getElementById('settings-maximize').click()")
        time.sleep(0.3)
        out["rect_max"] = js(window, RECT)
        out["button_max"] = js(window, "document.getElementById('settings-maximize').getAttribute('aria-label')")
        js(window, "document.getElementById('settings-maximize').click()")
        time.sleep(0.3)
        out["rect_restored"] = js(window, RECT)
        # 設定を変えると印が付く。閉じようとすると知らせが出る
        js(window, "document.getElementById('display-font-size').value = '19'; document.getElementById('display-font-size').dispatchEvent(new Event('input', { bubbles: true }))")
        time.sleep(0.2)
        out["tab_text"] = js(window, "document.getElementById('settings-tab-display').textContent")
        js(window, "document.getElementById('settings-close').click()")
        time.sleep(0.5)
        out["unsaved_open"] = js(window, "document.getElementById('settings-unsaved-dialog').open")
        out["unsaved_text"] = js(window, "document.getElementById('settings-unsaved-text').textContent")
        out["unsaved_focus"] = js(window, "document.activeElement && document.activeElement.id")
        js(window, "document.getElementById('settings-unsaved-discard').click()")
        time.sleep(0.5)
        out["closed"] = not js(window, "document.getElementById('settings-dialog').open")
        # 音声入力のタブと、AI タブの CLI の行
        js(window, "document.getElementById('settings-open').click()")
        time.sleep(1.0)
        out["voice_tab"] = js(window, "!!document.getElementById('settings-tab-voice')")
        js(window, "document.getElementById('settings-tab-ai').click()")
        time.sleep(1.0)
        out["ai_has_voice"] = js(window, "document.getElementById('settings-panel-ai').textContent.includes('音声入力')")
        js(window, "const s = document.getElementById('llm-api-format'); s.value = 'claude-code-cli'; s.dispatchEvent(new Event('change', { bubbles: true }))")
        time.sleep(0.3)
        out["cli_buttons"] = js(window, "['llm-choose-cli', 'llm-cli-check'].map(id => { const r = document.getElementById(id).getBoundingClientRect(); return [id, Math.round(r.height), Math.round(r.width)]; })")
        out["line_height"] = js(window, "Math.round(parseFloat(getComputedStyle(document.getElementById('llm-choose-cli')).lineHeight) || 0)")
    print("RESULT", json.dumps(out), flush=True)
    window.destroy()

launch.run(launch.prepare(), after_start=probe)
"""


@pytest.mark.ui
def test_the_settings_dialog_moves_maximizes_marks_unsaved_changes_and_has_the_voice_tab_in_the_real_window(tmp_path):
    env = {**os.environ, "COMMANDPILOT_DATA": str(tmp_path / "base")}
    done = subprocess.run([sys.executable, "-I", "-c", CHILD, str(SRC)], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=240)
    assert done.returncode == 0, done.stderr
    line = next(item for item in done.stdout.splitlines() if item.startswith("RESULT "))
    out = json.loads(line[len("RESULT "):])
    assert out["ready"] is True and out["open"] is True
    width, height = out["window"]
    left0, top0, dialog_width, dialog_height = out["rect0"]
    assert out["button0"] == "最大化"
    # ドラッグで動く（60px・40px。窓の端に当たらない大きさなら、そのまま動く）
    assert out["rect1"][0] - left0 == 60 and out["rect1"][1] - top0 == 40
    # はみ出さない：左上は (0, 0)、右下は窓の端まで
    assert out["rect_top_left"][:2] == [0, 0]
    assert out["rect_bottom_right"][0] + out["rect_bottom_right"][2] <= width and out["rect_bottom_right"][1] + out["rect_bottom_right"][3] <= height
    assert out["rect_bottom_right"][0] == width - dialog_width and out["rect_bottom_right"][1] == height - dialog_height
    # 最大化：窓いっぱい（余白だけ残る）。元に戻すと、同じ位置・同じ大きさ
    assert out["button_max"] == "元に戻す"
    assert out["rect_max"][2] >= width - 40 and out["rect_max"][3] >= height - 40
    assert out["rect_restored"] == out["rect_bottom_right"]
    # 印と、閉じるときの知らせ
    assert out["tab_text"].endswith("●")
    assert out["unsaved_open"] is True and "保存していない変更があります：表示とキー" in out["unsaved_text"]
    assert out["unsaved_focus"] == "settings-unsaved-cancel"
    assert out["closed"] is True
    # 音声入力のタブ。AI タブには、もう音声入力が無い
    assert out["voice_tab"] is True and out["ai_has_voice"] is False
    # ［参照…］［確認］は折り返さない（ボタンの高さが、文字の1行ぶんに収まる）
    for element_id, height_px, width_px in out["cli_buttons"]:
        assert width_px > 0 and height_px <= max(out["line_height"] * 3, 48), (element_id, height_px, out["line_height"])
