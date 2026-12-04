"""窓を開くテスト（REQ-70。`ui` の印。既定では流れない：`pytest -m ui`）。本物の窓の画面で、次が見えることを確かめる。

- 機器が1台も無い（初めての起動）とき、機器を追加のダイアログで、フォルダの選択の欄が「新しいフォルダ…」で、名前の欄と［フォルダを作成］のボタンが見える
- 設定のダイアログの「安全」タブに、全体の既定の LLM プロファイル（3つの選択肢）が見える
- 設定のダイアログの「表示とキー」タブに、フォント名のプルダウン（先頭は「OS の既定（空欄）」）と見本が見える
- 機器一覧の説明の文が、この OS の修飾キー（Mac は ⌘、Windows は Ctrl）で書かれている

機器へはつながない。値はすべて架空。Windows の Ctrl+V の許可の窓は、窓を開くテストでは再現できないので、DELL の Windows で人が確かめる。"""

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

def visible(window, element_id):
    return js(window, "(function () { const el = document.getElementById('" + element_id + "'); "
                      "return el !== null && !el.hidden && el.getClientRects().length > 0; })()")

def probe(window):
    out = {"ready": wait_ready(window)}
    if out["ready"]:
        time.sleep(0.5)
        # 修飾キーの書き分け
        out["mod_keys"] = js(window, "Array.from(document.querySelectorAll('.cp-mod-key')).map(el => el.textContent)")
        # 初めての起動：機器を追加のダイアログ
        js(window, "document.getElementById('device-add').click()")
        time.sleep(1.0)
        out["device_dialog_open"] = js(window, "document.getElementById('device-dialog').open")
        out["folder_options"] = js(window, "Array.from(document.getElementById('dev-folder').children).map(el => el.textContent)")
        out["new_folder_row"] = visible(window, "dev-new-folder")
        out["create_button"] = visible(window, "dev-new-folder-create")
        js(window, "document.getElementById('dev-cancel').click()")
        time.sleep(0.3)
        # 設定のダイアログ：「安全」タブ
        js(window, "document.getElementById('settings-open').click()")
        time.sleep(1.0)
        js(window, "document.getElementById('settings-tab-safety').click()")
        time.sleep(0.4)
        out["llm_default_row"] = visible(window, "settings-llm-default")
        out["llm_default_options"] = js(window, "Array.from(document.getElementById('settings-llm-default').children).map(el => el.value)")
        # 「表示とキー」タブ
        js(window, "document.getElementById('settings-tab-display').click()")
        time.sleep(0.4)
        out["font_select"] = visible(window, "display-font-select")
        out["font_first"] = js(window, "document.getElementById('display-font-select').children[0].textContent")
        out["font_count"] = js(window, "document.getElementById('display-font-select').children.length")
        out["font_sample"] = visible(window, "display-font-sample")
        out["sample_family"] = js(window, "getComputedStyle(document.getElementById('display-font-sample')).fontFamily")
    print("RESULT", json.dumps(out), flush=True)
    window.destroy()

launch.run(launch.prepare(), after_start=probe)
"""


@pytest.mark.ui
def test_the_new_fields_are_visible_in_the_real_window(tmp_path):
    env = {**os.environ, "COMMANDPILOT_DATA": str(tmp_path / "base")}
    done = subprocess.run([sys.executable, "-I", "-c", CHILD, str(SRC)], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=180)
    assert done.returncode == 0, done.stderr
    line = next(item for item in done.stdout.splitlines() if item.startswith("RESULT "))
    result = json.loads(line[len("RESULT "):])
    assert result["ready"] is True
    expected_key = "⌘" if sys.platform == "darwin" else "Ctrl"
    assert result["mod_keys"] and set(result["mod_keys"]) == {expected_key}
    assert result["device_dialog_open"] is True
    assert result["folder_options"] == ["シリアル", "新しいフォルダ…"]
    assert result["new_folder_row"] is True and result["create_button"] is True  # 初めての起動では、「シリアル」ではなく新しいフォルダを作る欄から始まる
    assert result["llm_default_row"] is True and result["llm_default_options"] == ["none", "list", "all"]
    assert result["font_select"] is True and result["font_first"] == "OS の既定（空欄）" and result["font_count"] >= 3
    assert result["font_sample"] is True and result["sample_family"]
