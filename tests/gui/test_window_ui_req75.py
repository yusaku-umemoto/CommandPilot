"""窓を開くテスト（REQ-75。`ui` の印。既定では流れない：`pytest -m ui`）。本物の窓で、AI の欄の「PartsPilot-RAG」と、依頼の欄へのドラッグ・貼り付けの道を確かめる。

見るもの：「資料を添付…」「案件資料を検索…」のボタンが無いこと／「PartsPilot-RAG」のチェックと結んだ案件の名前が出ること／JavaScript が作ったドロップ・貼り付け
（isTrusted が偽）では添付されないこと（合成のイベントは、人が実際にした操作ではない）。機器は偽の telnet サーバー（127.0.0.1）。LLM・PartsPilot へは何も送らない。
本物の Finder・エクスプローラーからのドラッグ、ファイル・スクリーンショットの貼り付け、窓の外に落としたときに画面が移らないことは、持ち主の手での確認。値はすべて架空。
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
from commandpilot.settings.devices.store import save_devices
from commandpilot.settings.rag_cases import cases_of
from tests.flows.investigate_support import make_devices
from tests.protected_support import World
from tests.terminal.test_session_open import FakeTelnetServer
from tests.test_cli_flow_investigate import write_usage

SRC = Path(__file__).resolve().parents[2] / "src"
ROOT = Path(__file__).resolve().parents[2]
CASE_A = "架空案件A"
CASE_B = "架空案件B"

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
    out["ready"] = bool(wait(window, "typeof window.commandpilot === 'object' && document.readyState === 'complete' && !!document.getElementById('ai-rag-use')", 150))
    if out["ready"]:
        time.sleep(0.5)
        out["no_attach_button"] = js(window, "document.getElementById('ai-attach') === null")
        out["no_project_button"] = js(window, "document.getElementById('ai-project') === null && document.getElementById('ai-project-dialog') === null")
        js(window, "document.querySelector('.cp-device[data-name=\\\\'core1\\\\']').dispatchEvent(new MouseEvent('dblclick', { bubbles: true }))")
        out["connected"] = bool(wait(window, "document.getElementById('status-main').textContent.startsWith('接続中')"))
        js(window, "document.getElementById('ai-toggle').click()")
        out["rag_note"] = wait(window, "document.getElementById('ai-rag-note').textContent.startsWith('検索する案件：') && document.getElementById('ai-rag-note').textContent")
        out["rag_checked"] = js(window, "document.getElementById('ai-rag-use').checked && !document.getElementById('ai-rag-use').disabled")
        # JavaScript が作ったドロップ・貼り付け：isTrusted が偽なので、添付されない
        js(window, "(() => { const file = new File(['hostname web01\\\\n'], 'design.txt', { type: 'text/plain' }); const data = new DataTransfer(); data.items.add(file);"
                   " document.getElementById('ai-ask').dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: data }));"
                   " document.getElementById('ai-ask').dispatchEvent(new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData: data })); })()")
        time.sleep(1.0)
        out["attached_by_synthetic"] = not js(window, "document.getElementById('ai-attach-list').hidden")
        out["trusted"] = js(window, "new DragEvent('drop').isTrusted")
        # ファイルのドラッグは、依頼の欄でも窓のほかの所でも、既定の動き（ファイルを開いて画面が移る）を止める。窓のほかの所では「落とせない」形
        probe_drag = "(target) => { const data = new DataTransfer(); data.items.add(new File(['x'], 'a.txt')); const e = new DragEvent('dragover', { bubbles: true, cancelable: true, dataTransfer: data }); target.dispatchEvent(e); return [e.defaultPrevented, data.dropEffect]; }"
        out["over_ask"] = js(window, "(" + probe_drag + ")(document.getElementById('ai-ask'))")
        out["over_outside"] = js(window, "(" + probe_drag + ")(document.getElementById('ai-title'))")
    print("UI75", json.dumps(out, ensure_ascii=False), flush=True)
    window.destroy()

launch.run(launch.prepare(), after_start=probe)
"""


@pytest.mark.ui
def test_a_window_has_no_attach_buttons_shows_the_rag_check_with_the_case_names_and_ignores_synthetic_drops_and_pastes(tmp_path):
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
    folder = devices.folder(devices.devices[0].folder)
    assert folder is not None
    folder.rag_cases = cases_of([CASE_A, CASE_B])  # 機器のフォルダに案件を結ぶ
    save_devices(world.devices_file, devices)
    world.confirm_everything()
    write_fake_profiles(root / "llm-profiles.json")
    write_usage(root)
    env = {**os.environ, "COMMANDPILOT_DATA": str(root)}
    done = subprocess.run([sys.executable, "-I", "-c", CHILD, str(SRC), str(ROOT)], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=180)
    assert done.returncode == 0, done.stderr
    line = next(text for text in done.stdout.splitlines() if text.startswith("UI75 "))
    out = json.loads(line[len("UI75 "):])
    assert out["ready"] and out["connected"], out
    assert out["no_attach_button"] is True and out["no_project_button"] is True  # 「資料を添付…」「案件資料を検索…」のボタンと窓は無い
    assert out["rag_note"] == f"検索する案件：{CASE_A}、{CASE_B}" and out["rag_checked"] is True  # 既定でオン。結んだ案件の名前が出る
    assert out["attached_by_synthetic"] is False  # 合成のドロップ・貼り付けでは添付されない（isTrusted が偽）
    assert out["trusted"] is False
    assert out["over_ask"][0] is True and out["over_outside"][0] is True  # どちらも既定の動きを止める（画面が移らない）
    assert not (root / "data" / "tasks").exists() or not list((root / "data" / "tasks").glob("T*.jsonl"))  # 何も送っていない
