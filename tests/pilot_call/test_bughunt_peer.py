"""相手の CLI を探す・呼ぶ部品の穴（バグ調査）：孫が出力を持ち続ける・実行前の確かめ・環境変数・taskkill・音声の書き込みの詰まり。値はすべて架空。"""

from __future__ import annotations

import os
import sys
import threading
import time
import types
from pathlib import Path

from commandpilot.pilot_call import peer, voice
from commandpilot.pilot_call.peer import Environment, PeerCli, PeerNotFound, find_peer, run_capabilities


def script(path: Path, body: str, mode: int = 0o755) -> Path:
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(mode)
    return path


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


GRANDCHILD = (
    "import json, subprocess, sys\n"
    "p = subprocess.Popen(['sleep', '14'])\n"
    "open(sys.argv[0] + '.pid', 'w').write(str(p.pid))\n"
    "print(json.dumps({'product': 'PartsPilot', 'operations': {}}), flush=True)\n"
)


def test_grandchild_holding_stdout_does_not_defeat_the_deadline(tmp_path):
    cli = script(tmp_path / "cli", GRANDCHILD)
    started = time.monotonic()
    data = run_capabilities(cli)
    assert time.monotonic() - started < 5
    assert data == {"product": "PartsPilot", "operations": {}}
    pid = int((tmp_path / "cli.pid").read_text())
    time.sleep(0.3)
    assert not alive(pid)  # 孫も止める


def test_timeout_kills_the_whole_group(tmp_path, monkeypatch):
    monkeypatch.setattr(peer, "CAPABILITIES_TIMEOUT_SECONDS", 1.0)
    body = "import subprocess, sys, time\np = subprocess.Popen(['sleep', '14'])\nopen(sys.argv[0] + '.pid', 'w').write(str(p.pid))\ntime.sleep(30)\n"
    cli = script(tmp_path / "cli", body)
    started = time.monotonic()
    assert run_capabilities(cli) is None
    assert time.monotonic() - started < 6
    time.sleep(0.3)
    assert not alive(int((tmp_path / "cli.pid").read_text()))


def test_capabilities_child_gets_no_api_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "dummy-key")
    monkeypatch.setenv("KEEP_ME", "1")
    body = "import json, os\nprint(json.dumps({'product': 'X', 'key': 'ANTHROPIC_API_KEY' in os.environ, 'keep': os.environ.get('KEEP_ME')}))\n"
    data = run_capabilities(script(tmp_path / "cli", body))
    assert data == {"product": "X", "key": False, "keep": "1"}


def test_spawn_default_env_has_no_api_keys(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "dummy-key")
    captured = {}

    class Fake:
        def __init__(self, argv, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(peer.subprocess, "Popen", Fake)
    peer.spawn(["x"])
    assert "OPENAI_API_KEY" not in captured["env"] and "PATH" in captured["env"]


# --- 実行の前の確かめ ---


def test_untrusted_reasons(tmp_path):
    good = script(tmp_path / "ok", "")
    assert peer._untrusted_reason(good, container=tmp_path) is None
    assert peer._untrusted_reason(script(tmp_path / "w", "", 0o757), container=tmp_path)  # other が書ける
    assert peer._untrusted_reason(script(tmp_path / "g", "", 0o775), container=tmp_path)  # group が書ける
    assert peer._untrusted_reason(tmp_path, container=None)  # フォルダ
    outside = tmp_path / "outside"
    outside.mkdir()
    target = script(outside / "real", "")
    inside = tmp_path / "inside"
    inside.mkdir()
    link = inside / "link"
    link.symlink_to(target)
    assert peer._untrusted_reason(link, container=inside)  # 実体が入れ物の外
    assert peer._untrusted_reason(link, container=None) is None  # 設定の場所は、リンクを許す
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o777)
    assert peer._untrusted_reason(script(shared / "c", ""), container=shared)  # 親が他人に書ける
    assert peer._untrusted_reason(good, container=tmp_path, platform="win32") is None


def test_find_peer_does_not_run_an_untrusted_candidate(tmp_path):
    cli = script(tmp_path / "cli", "", 0o777)
    probed = []
    env = Environment(frozen=False, platform="darwin", probe=lambda p: probed.append(p) or {"product": "PartsPilot"})
    found = find_peer("PartsPilot", configured=str(cli), env=env)
    assert isinstance(found, PeerNotFound) and probed == []
    cli.chmod(0o755)
    assert isinstance(find_peer("PartsPilot", configured=str(cli), env=env), PeerCli)


# --- taskkill ---


def test_taskkill_uses_absolute_path_and_timeout(monkeypatch):
    monkeypatch.setenv("SystemRoot", "C:/Win")
    calls = []

    class Proc:
        pid = 42

        def poll(self):
            return None

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(peer, "sys", types.SimpleNamespace(platform="win32"))
    monkeypatch.setattr(peer.subprocess, "run", lambda argv, **kw: calls.append((argv, kw)))
    peer.kill_tree(Proc())
    argv, kw = calls[0]
    assert argv[0].replace("\\", "/") == "C:/Win/System32/taskkill.exe" and kw["timeout"] == peer.KILL_WAIT_SECONDS


# --- 音声：書き込みが詰まっても止められる ---


def test_stop_does_not_wait_for_a_stuck_write(monkeypatch):
    release = threading.Event()
    killed = []

    class Stdin:
        def write(self, line):
            release.wait(10)
            raise OSError("broken pipe")

        def flush(self):
            pass

        def close(self):
            release.wait(10)

    class Stdout:
        def readline(self, n=-1):
            release.wait(10)
            return b""

        def close(self):
            pass

    class Proc:
        stdin, stdout = Stdin(), Stdout()

        def poll(self):
            return None if not release.is_set() else 0

        def wait(self, timeout=None):
            if not release.wait(timeout or 0):
                import subprocess

                raise subprocess.TimeoutExpired("x", timeout)

    monkeypatch.setattr(peer, "kill_tree", lambda p: (killed.append(1), release.set()))
    service = voice.VoiceService(["x"], on_event=lambda e: None, on_closed=lambda r: None, spawn=lambda argv: Proc(), stop_wait=0.2)
    service.start()
    threading.Thread(target=service.send, args=({"type": "start"},), daemon=True).start()
    time.sleep(0.3)
    started = time.monotonic()
    service.stop()
    assert time.monotonic() - started < 5 and killed
    release.set()
