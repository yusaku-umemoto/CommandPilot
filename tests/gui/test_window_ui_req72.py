"""窓を開くテスト（REQ-72。`ui` の印。既定では流れない：`pytest -m ui`）。本物の窓で、資料を送る前の確認の窓の部品を確かめる。

REQ-75 で、資料の添付は「依頼の欄へのドラッグと貼り付け」だけになった（ファイルを選ぶ窓と「資料を添付…」のボタンは無い）。ドラッグ・貼り付けは、人が実際にした操作
（isTrusted が真）だけを受けるので、この試験（JavaScript から作ったイベントしか使えない）では添付まで進められない。ここでは、確認の窓の部品（閉じている・送るボタンは押せない・
キャンセルがある）と、添えていない依頼の文が空のときは何も始まらないことを見る。添付から確認の窓・送るまでの動きは、窓を開かない試験（tests/gui/test_dom_ai_attach.py・
tests/gui/test_bridge_ai_attach.py・tests/flows/attachments/test_attachments_flow.py）が見る。本物のドラッグ・貼り付けと確認の窓の見え方は、持ち主の手での確認。値はすべて架空。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.llm.gateway.fake import write_fake_profiles
from commandpilot.safety.protected.guard import ProtectedPaths
from commandpilot.settings.config import ApprovalStage, Comfort, Config, Safety
from tests.flows.investigate_support import make_devices
from tests.protected_support import World
from tests.terminal.test_session_open import FakeTelnetServer
from tests.test_cli_flow_investigate import write_usage

SRC = Path(__file__).resolve().parents[2] / "src"
ROOT = Path(__file__).resolve().parents[2]

CHILD = """
import json, sys, time
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[2])
from commandpilot.gui import launch

def js(window, script):
    return window.evaluate_js(script)

def wait(window, expression, tries=75):
    for _ in range(tries):
        try:
            value = js(window, expression)
            if value:
                return value
        except Exception:
            pass
        time.sleep(0.2)
    return None

def probe(window):
    out = {}
    out["ready"] = bool(wait(window, "typeof window.commandpilot === 'object' && document.readyState === 'complete' && !!document.getElementById('ai-attach-dialog')", 150))
    if out["ready"]:
        time.sleep(0.5)
        js(window, "document.querySelector('.cp-device[data-name=\\\\'core1\\\\']').dispatchEvent(new MouseEvent('dblclick', { bubbles: true }))")
        out["connected"] = bool(wait(window, "document.getElementById('status-main').textContent.startsWith('接続中')"))
        js(window, "document.getElementById('ai-toggle').click()")
        time.sleep(0.5)
        out["no_attach_button"] = js(window, "document.getElementById('ai-attach') === null")
        out["dialog_closed"] = not js(window, "document.getElementById('ai-attach-dialog').open")
        out["send_disabled"] = js(window, "document.getElementById('ai-attach-send').disabled")
        out["cancel_label"] = js(window, "document.getElementById('ai-attach-cancel').textContent")
        js(window, "document.getElementById('ai-start').click()")  # 依頼の文が空：何も始まらない
        time.sleep(0.6)
        out["start_disabled"] = js(window, "document.getElementById('ai-start').disabled")
        out["dialog_still_closed"] = not js(window, "document.getElementById('ai-attach-dialog').open")
        out["task_started"] = js(window, "document.getElementById('ai-steps').children.length > 0")
    print("UI72", json.dumps(out, ensure_ascii=False), flush=True)
    window.destroy()

launch.run(launch.prepare(), after_start=probe)
"""


@pytest.mark.ui
def test_a_window_has_the_confirmation_parts_and_no_attach_button_and_an_empty_ask_starts_nothing(tmp_path):
    server = FakeTelnetServer(b"", False)
    root = tmp_path / "base"
    root.mkdir()
    world = World(tmp_path)
    world.settings_dir = root
    world.config_file = root / "config.toml"
    world.devices_file = root / "devices.json"
    world.audit_file = root / "data" / "audit" / "audit.jsonl"
    world.paths = ProtectedPaths(world.config_file, world.devices_file, world.audit_file)
    world.write_config(Config(safety=Safety(approval_stage=ApprovalStage.SEMI_AUTO), comfort=Comfort()))
    devices = make_devices(llm=True)
    devices.devices[0] = replace(devices.devices[0], kind="telnet", host="127.0.0.1", port=server.port)
    world.write_devices(devices)
    world.confirm_everything()
    write_fake_profiles(root / "llm-profiles.json")  # 偽のプロファイル（プレビューだけで、LLM へは送らない）
    write_usage(root)
    env = {**os.environ, "COMMANDPILOT_DATA": str(root)}
    done = subprocess.run([sys.executable, "-I", "-c", CHILD, str(SRC), str(ROOT)], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=180)
    assert done.returncode == 0, done.stderr
    line = next(text for text in done.stdout.splitlines() if text.startswith("UI72 "))
    out = json.loads(line[len("UI72 "):])
    assert out["ready"] and out["connected"], out
    assert out["no_attach_button"] is True  # 「資料を添付…」のボタンは無い（REQ-75）
    assert out["dialog_closed"] is True and out["send_disabled"] is True and out["cancel_label"] == "キャンセル"
    assert out["start_disabled"] is True and out["dialog_still_closed"] is True and out["task_started"] is False
    assert not (root / "data" / "tasks").exists() or not list((root / "data" / "tasks").glob("T*.jsonl"))
