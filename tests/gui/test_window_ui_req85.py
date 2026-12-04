"""窓を開くテスト（REQ-85。`ui` の印。既定では流れない：`pytest -m ui`）。本物の窓の画面で、次が見えることを確かめる。

- タブを16個開いたとき、タブの並びに横・縦のスクロールが無い（scrollWidth・scrollHeight が見えている幅・高さ以下。灰色の縦棒が出ない）。タブが2行以上になる
- ログの所の幅が、タブが1個のときと同じ（押しつぶされない）
- 「登録コマンド ▾」が「選んだ機器に接続」より下にあり、「ログフォルダを開く」が［設定］より左にある。一番下の行（.cp-log-row）が無い

機器へはつながない。値はすべて架空。折り返したときの見た目の細かい良し悪しは、持ち主の手での確認。"""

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
            if window.evaluate_js("typeof window.commandpilot === 'object' && document.readyState === 'complete' && !!document.getElementById('new-tab')"):
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False

def js(window, script):
    return window.evaluate_js(script)

SIZES = (
    "(function () { const tabs = document.getElementById('tabs'); const chip = document.querySelector('.cp-log-chip').getBoundingClientRect();"
    "const tops = new Set(Array.from(tabs.querySelectorAll('.cp-tab-item')).map(el => Math.round(el.getBoundingClientRect().top)));"
    "return { scrollWidth: tabs.scrollWidth, clientWidth: tabs.clientWidth, scrollHeight: tabs.scrollHeight, clientHeight: tabs.clientHeight,"
    "overflowX: getComputedStyle(tabs).overflowX, overflowY: getComputedStyle(tabs).overflowY, rows: tops.size,"
    "tabCount: tabs.querySelectorAll('.cp-tab-item').length, chipWidth: Math.round(chip.width), chipRight: Math.round(chip.right),"
    "stateWidth: Math.round(document.getElementById('log-state').getBoundingClientRect().width), inner: window.innerWidth }; })()"
)

LAYOUT = (
    "(function () { const rect = id => document.getElementById(id).getBoundingClientRect();"
    "return { connectBottom: Math.round(rect('device-connect').bottom), commandsTop: Math.round(rect('commands-open').top),"
    "commandsInPane: document.getElementById('devices-pane').contains(document.getElementById('commands-open')),"
    "folderRight: Math.round(rect('open-log-folder').right), settingsLeft: Math.round(rect('settings-open').left),"
    "logRow: document.querySelectorAll('.cp-log-row').length, secret: document.getElementById('secret-notice') === null }; })()"
)

def probe(window):
    out = {"ready": wait_ready(window)}
    if out["ready"]:
        time.sleep(0.5)
        out["one"] = js(window, SIZES)
        out["layout"] = js(window, LAYOUT)
        for _ in range(15):
            js(window, "document.getElementById('new-tab').click()")
            time.sleep(0.05)
        time.sleep(0.6)
        out["sixteen"] = js(window, SIZES)
        out["layout16"] = js(window, LAYOUT)
    print("UI85", json.dumps(out, ensure_ascii=False), flush=True)
    window.destroy()

launch.run(launch.prepare(), after_start=probe)
"""


@pytest.mark.ui
def test_sixteen_tabs_wrap_without_scrollbars_the_log_chip_keeps_its_width_and_the_moved_parts_are_where_decided(tmp_path):
    env = {**os.environ, "COMMANDPILOT_DATA": str(tmp_path / "base")}
    done = subprocess.run([sys.executable, "-I", "-c", CHILD, str(SRC)], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=240)
    assert done.returncode == 0, done.stderr
    line = next(item for item in done.stdout.splitlines() if item.startswith("UI85 "))
    out = json.loads(line[len("UI85 "):])
    assert out["ready"] is True
    one, sixteen = out["one"], out["sixteen"]
    assert one["tabCount"] == 1 and sixteen["tabCount"] == 16
    # 横にも縦にもスクロールしない（灰色の縦棒が出ない）
    for sizes in (one, sixteen):
        assert sizes["scrollWidth"] <= sizes["clientWidth"], sizes
        assert sizes["scrollHeight"] <= sizes["clientHeight"], sizes
        assert "auto" not in (sizes["overflowX"], sizes["overflowY"]) and "scroll" not in (sizes["overflowX"], sizes["overflowY"]), sizes
    # タブが2行以上に折り返す
    assert one["rows"] == 1 and sixteen["rows"] >= 2, (one["rows"], sixteen["rows"])
    # ログの所は、押しつぶされない（幅も位置も、タブが1個のときと同じ）
    assert one["chipWidth"] == sixteen["chipWidth"] and one["chipRight"] == sixteen["chipRight"], (one, sixteen)
    assert one["stateWidth"] == sixteen["stateWidth"]
    # 登録コマンド ▾ は機器一覧の「選んだ機器に接続」より下。「ログフォルダを開く」は［設定］より左。一番下の行・秘密の注意は無い
    for layout in (out["layout"], out["layout16"]):
        assert layout["commandsInPane"] is True and layout["commandsTop"] >= layout["connectBottom"], layout
        assert layout["folderRight"] <= layout["settingsLeft"], layout
        assert layout["logRow"] == 0 and layout["secret"] is True, layout
