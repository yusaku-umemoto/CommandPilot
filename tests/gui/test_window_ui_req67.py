"""窓を開くテスト（REQ-67。`ui` の印。既定では流れない：`pytest -m ui`）。AI が新しいタブを開く知らせ（``ai_open_tab``）で、後ろにタブができ、
元のタブの表示のままであること、「AI が使用中」の帯が使用中のタブだけに出て返すと消えることを、本物の窓の画面で確かめる。
機器へはつながない（機器一覧に無い機器名なので、接続は誤りで終わる。誤りの帯が新しいタブに出る）。"""

from __future__ import annotations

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

COUNT = "document.querySelectorAll('#tabs .cp-tab-item').length"
SELECTED = "Array.from(document.querySelectorAll('#tabs .pilot-tab')).map(el => el.getAttribute('aria-selected'))"
BAND = "(function () { const el = document.getElementById('ai-borrowed-band'); return el === null ? 'none' : (el.hidden ? 'hidden' : el.textContent); })()"

def wait_ready(window):
    for _ in range(150):
        try:
            if window.evaluate_js("typeof window.commandpilot === 'object' && document.readyState === 'complete' && !!document.getElementById('new-tab')"):
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False

def probe(window):
    out = {"ready": wait_ready(window)}
    if out["ready"]:
        time.sleep(0.5)
        out["before"] = window.evaluate_js(COUNT)
        window.evaluate_js("window.commandpilot.receive({type: 'ai_open_tab', id: 'u1', device_name: 'no-such-device', origin_gen: 1, origin_device: 'core1'})")
        time.sleep(1.0)
        out["after"] = window.evaluate_js(COUNT)
        out["selected"] = window.evaluate_js(SELECTED)
        out["band_first"] = window.evaluate_js(BAND)
        window.evaluate_js("document.querySelectorAll('#tabs .pilot-tab')[1].click()")
        time.sleep(0.3)
        out["band_second_before"] = window.evaluate_js(BAND)
    print("RESULT", json.dumps(out), flush=True)
    window.destroy()

launch.run(launch.prepare(), after_start=probe)
"""


@pytest.mark.ui
def test_an_ai_open_tab_notice_makes_a_tab_behind_and_keeps_the_current_tab_shown(tmp_path):
    env = {**os.environ, "COMMANDPILOT_DATA": str(tmp_path / "base")}
    done = subprocess.run([sys.executable, "-I", "-c", CHILD, str(SRC)], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    line = next(item for item in done.stdout.splitlines() if item.startswith("RESULT "))
    import json

    result = json.loads(line[len("RESULT "):])
    assert result["ready"] is True
    assert result["after"] == result["before"] + 1  # 後ろに1つできた
    assert result["selected"][0] == "true" and result["selected"][-1] == "false"  # 元のタブの表示のまま
    assert result["band_first"] == "hidden" and result["band_second_before"] == "hidden"  # 使用中の知らせが無いタブには、帯は出ない


BORROWED_BODY = """
BAND = "(function () { const el = document.getElementById('ai-borrowed-band'); return el === null ? 'none' : (el.hidden ? 'hidden' : el.textContent); })()"

def probe(window):
    ready = wait_ready(window)
    out = {"ready": ready}
    if ready:
        port = sys.argv[2]
        js(window, "(() => { const set = (id, v) => { document.getElementById(id).value = v; };"
                   "set('kind', 'telnet'); document.getElementById('kind').dispatchEvent(new Event('change'));"
                   "set('host', '127.0.0.1'); set('port', '" + port + "');"
                   "document.getElementById('connect-form').requestSubmit(); })()")
        out["connected"] = wait_for(window, "!document.getElementById('disconnect').hidden")
        out["band_before"] = js(window, BAND)
        # 最初の接続の通し番号は 1（まだ何も接続していないプロセス）。AI が使用中の知らせ・題の知らせを、そのタブへ送る
        js(window, "window.commandpilot.receive({type: 'ai_borrowed', gen: 1, active: true, origin_gen: 7, origin_device: 'core1'})")
        out["band_shown"] = wait_for(window, "!document.getElementById('ai-borrowed-band').hidden && document.getElementById('ai-borrowed-band').textContent")
        js(window, "window.commandpilot.receive({type: 'title', gen: 1, title: '127.0.0.1 [AI が開いた]', ai_turn: false})")
        out["label"] = wait_for(window, "(document.querySelector('#tabs .pilot-tab') || {}).textContent")
        js(window, "window.commandpilot.receive({type: 'ai_borrowed', gen: 1, active: false, origin_gen: 7, origin_device: ''})")
        out["band_after"] = wait_for(window, "document.getElementById('ai-borrowed-band').hidden === true")
        out["label_after"] = js(window, "(document.querySelector('#tabs .pilot-tab') || {}).textContent")
    report(**out)
    window.destroy()
"""


@pytest.mark.ui
def test_the_borrowed_band_shows_the_origin_tab_and_disappears_when_given_back_and_the_title_keeps_the_ai_mark(tmp_path):
    """偽の Telnet サーバー（127.0.0.1）へつないだタブに、使用中の知らせ（ai_borrowed）を送る。帯の文「AI が使用中（元のタブ core1）」が出て、
    返す知らせで消える。題の「[AI が開いた]」が出て、返した後も残る。"""
    from tests.gui.test_window_ui import HoldServer, run_ui_child

    server = HoldServer()
    try:
        out = run_ui_child(tmp_path, BORROWED_BODY, str(server.port))
    finally:
        server.close()
    assert out["ready"] is True and out["connected"] is True
    assert out["band_before"] == "hidden"  # 使用中の知らせの前は、帯は出ない
    assert out["band_shown"] == "AI が使用中（元のタブ core1）"
    assert "[AI が開いた]" in out["label"]  # 題の印
    assert out["band_after"] is True  # 返すと帯は消える
    assert "[AI が開いた]" in out["label_after"]  # 戻った後も、題の印は残る
