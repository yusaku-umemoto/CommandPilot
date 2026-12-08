"""窓を開くテスト（REQ-95。`ui` の印。既定では流れない：`pytest -m ui`）。本物の窓の画面で、次を確かめる。

- 端末を広く表示すると、上の帯と機器一覧が描かれず（display が none）、端末の幅が広がる。タブの列と AI の右端のつまみは見えたまま
- 戻すと、機器一覧の幅と端末の幅が元と同じ
- 機器一覧を取り込む画面が、3つの入口（フォルダの右クリック・空いた所の右クリック・見出しの［＋］）から開く。［＋］のメニューは［＋］のすぐ下に出る

機器へはつながない。値はすべて架空。アイコンの見た目（Dock の角丸）は持ち主の手での確認。
"""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from tests.gui.test_window_ui import SRC, ui_env

CHILD = """
import json, sys, time
sys.path.insert(0, sys.argv[1])
from commandpilot.gui import launch

def wait_ready(window):
    for _ in range(150):
        try:
            if window.evaluate_js("typeof window.commandpilot === 'object' && document.readyState === 'complete' && !!document.getElementById('wide-toggle')"):
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False

def js(window, script):
    return window.evaluate_js(script)

STATE = (
    "(function () { const box = id => document.getElementById(id).getBoundingClientRect();"
    "const shown = el => el !== null && getComputedStyle(el).display !== 'none' && el.getBoundingClientRect().width > 0;"
    "return { topShown: shown(document.querySelector('header.cp-top')), devicesShown: shown(document.getElementById('devices-pane')),"
    "devicesWidth: Math.round(box('devices-pane').width), terminalWidth: Math.round(box('terminal').width),"
    "tabsShown: shown(document.getElementById('tabs')), newTabShown: shown(document.getElementById('new-tab')),"
    "toggleShown: shown(document.getElementById('wide-toggle')), edgeShown: shown(document.getElementById('ai-edge')),"
    "pressed: document.getElementById('wide-toggle').getAttribute('aria-pressed'),"
    "label: document.getElementById('wide-toggle').getAttribute('title'), inner: [window.innerWidth, window.innerHeight] }; })()"
)

ENTRANCE = (
    "(function (how) {"
    "const dialog = document.getElementById('import-dialog');"
    "const fire = (el, type) => el.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, clientX: 8, clientY: 8 }));"
    "if (how === 'folder') { fire(document.querySelector('.cp-folder-row'), 'contextmenu'); document.getElementById('folder-menu-import').click(); }"
    "else if (how === 'empty') { fire(document.getElementById('device-tree'), 'contextmenu'); document.getElementById('tree-menu-import').click(); }"
    "else { document.getElementById('devices-add').click(); document.getElementById('tree-menu-import').click(); }"
    "const opened = dialog.open; document.getElementById('import-cancel').click(); return [opened, dialog.open]; })"
)

PLUS = (
    "(function () { const plus = document.getElementById('devices-add').getBoundingClientRect(); document.getElementById('devices-add').click();"
    "const menu = document.getElementById('tree-menu'); const box = menu.getBoundingClientRect();"
    "const info = { shown: !menu.hidden, below: Math.round(box.top) >= Math.round(plus.bottom) - 1, left: Math.abs(box.left - plus.left) < 40,"
    "expanded: document.getElementById('devices-add').getAttribute('aria-expanded') };"
    "document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); info.closed = menu.hidden;"
    "info.focusBack = document.activeElement === document.getElementById('devices-add'); return info; })()"
)

def probe(window):
    out = {"ready": wait_ready(window)}
    if out["ready"]:
        time.sleep(0.8)
        out["normal"] = js(window, STATE)
        js(window, "document.getElementById('wide-toggle').click()")
        time.sleep(0.8)
        out["wide"] = js(window, STATE)
        js(window, "document.getElementById('wide-toggle').click()")
        time.sleep(0.8)
        out["back"] = js(window, STATE)
        for how in ("folder", "empty", "plus"):
            out[how] = js(window, ENTRANCE + "('" + how + "')")
        out["plus_menu"] = js(window, PLUS)
    print("UI95", json.dumps(out, ensure_ascii=False), flush=True)
    window.destroy()

launch.run(launch.prepare(), after_start=probe)
"""


@pytest.mark.ui
def test_wide_view_hides_the_top_bar_and_the_devices_pane_and_the_three_entrances_open_the_import_screen(tmp_path):
    done = subprocess.run([sys.executable, "-I", "-c", CHILD, str(SRC)], cwd=tmp_path, env=ui_env(tmp_path / "base"),
                          capture_output=True, text=True, timeout=240)
    assert done.returncode == 0, done.stderr
    line = next(item for item in done.stdout.splitlines() if item.startswith("UI95 "))
    out = json.loads(line[len("UI95 "):])
    assert out["ready"] is True, out
    normal, wide, back = out["normal"], out["wide"], out["back"]
    # ふつうの表示：上の帯も機器一覧も見え、ボタンは押していない
    assert normal["topShown"] and normal["devicesShown"] and normal["pressed"] == "false" and normal["label"] == "端末を広く表示", normal
    # 広く表示：上の帯と機器一覧は描かれず、端末の幅が広がる。窓の大きさは変わらない。タブの列・ボタン・AI の右端のつまみは見える
    assert not wide["topShown"] and not wide["devicesShown"], wide
    assert wide["terminalWidth"] > normal["terminalWidth"], (normal, wide)
    assert wide["inner"] == normal["inner"]
    assert wide["pressed"] == "true" and wide["label"] == "元に戻す"
    assert wide["tabsShown"] and wide["newTabShown"] and wide["toggleShown"] and wide["edgeShown"], wide
    # 戻す：機器一覧の幅と端末の幅が元と同じ
    assert back["topShown"] and back["devicesShown"], back
    assert back["devicesWidth"] == normal["devicesWidth"] and back["terminalWidth"] == normal["terminalWidth"], (normal, back)
    assert back["pressed"] == "false" and back["inner"] == normal["inner"]
    # 3つの入口：どれからも取り込みの画面が開く（開いて、閉じた）
    for how in ("folder", "empty", "plus"):
        assert out[how] == [True, False], (how, out[how])
    # ［＋］のメニューはボタンのすぐ下に開き、Esc で閉じてフォーカスが［＋］に戻る
    menu = out["plus_menu"]
    assert menu["shown"] and menu["below"] and menu["left"] and menu["expanded"] == "true", menu
    assert menu["closed"] and menu["focusBack"], menu
