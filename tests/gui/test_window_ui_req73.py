"""窓を開くテスト（``ui`` の印。既定では流れない：``pytest -m ui``）：AI の質問のカード（REQ-73）。

本物の窓で、問いの文・選択肢に入れた HTML が、要素にならず文字として出ること。出した直後の 1 秒は押せないこと・カードにフォーカスが無いこと。
見た目（カードの並び・おすすめの印・「その他」の欄）は、持ち主の手での確認。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"

AI_QUESTION_CHILD = """
import sys, time
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[2])
from commandpilot.gui import launch
from tests.terminal.test_session_open import FakeTelnetServer

server = FakeTelnetServer(b"", False)

def js(window, script):
    return window.evaluate_js(script)

ASK = '''(() => {
  window.commandpilot.receive({ type: 'ai_ask', gen: 1, id: 'q1', kind: 'ai_question', title: 'AI からの質問', phase: 'before', number: 1,
    questions: [{ text: '<img src=x onerror="document.title=1"> どちら？', choices: ['<b>A</b>', 'B'], recommended: 2 }],
    other_label: 'その他（自由に書く）', recommended_mark: '（おすすめ）' });
  return true;
})()'''

def probe(window):
    ready = False
    for _ in range(150):
        try:
            if js(window, "typeof window.commandpilot === 'object' && document.readyState === 'complete' && !!document.getElementById('connect-form')"):
                ready = True
                break
        except Exception:
            pass
        time.sleep(0.2)
    connected = elements = text = held = released = focused = None
    if ready:
        time.sleep(0.5)
        js(window, f"document.getElementById('kind').value = 'telnet'; document.getElementById('kind').dispatchEvent(new Event('change')); document.getElementById('host').value = '127.0.0.1'; document.getElementById('port').value = '{server.port}'; document.getElementById('connect-form').requestSubmit();")
        for _ in range(50):
            time.sleep(0.2)
            connected = js(window, "document.getElementById('status-main').textContent.startsWith('接続中')")
            if connected:
                break
        js(window, "document.getElementById('ai-toggle').click()")
        js(window, ASK)
        time.sleep(0.3)
        elements = js(window, "document.querySelectorAll('#ai-ask-box img, #ai-ask-box b, #ai-ask-box script').length")  # HTML が要素になっていない
        text = js(window, "document.getElementById('ai-ask-box').textContent.includes('<img src=x onerror=') && document.getElementById('ai-ask-box').textContent.includes('<b>A</b>')")
        held = js(window, "[...document.querySelectorAll('#ai-ask-box button')].every(button => button.disabled)")  # 出した直後：1秒は押せない形
        time.sleep(1.2)
        released = js(window, "[...document.querySelectorAll('#ai-ask-box button')].filter(button => button.textContent !== '答える').every(button => !button.disabled)")
        focused = js(window, "!!document.activeElement && !!document.activeElement.closest('#ai-ask-box')")
    print("AIQ", connected, elements, text, held, released, focused, flush=True)
    window.destroy()

launch.run(launch.prepare(), after_start=probe)
"""


@pytest.mark.ui
def test_html_in_the_question_is_shown_as_text_in_a_real_window_and_the_card_is_held_for_one_second_without_focus(tmp_path):
    root = Path(__file__).resolve().parents[2]
    env = {**os.environ, "COMMANDPILOT_DATA": str(tmp_path / "base")}
    done = subprocess.run([sys.executable, "-I", "-c", AI_QUESTION_CHILD, str(SRC), str(root)], cwd=tmp_path, env=env, capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    line = next(text for text in done.stdout.splitlines() if text.startswith("AIQ "))
    assert line == "AIQ True 0 True True True False", done.stdout
