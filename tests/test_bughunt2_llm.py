"""バグ調査の直し（2026-12-09、2回目）：LLM プロファイルのファイルのロック・openai の SDK の接続の全体の締め切り。

ネットワークへは出ない。値はすべて架空。
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from commandpilot.llm.clients import LLMConnectionError, reply
from commandpilot.settings import file_lock, llm_profiles
from commandpilot.settings.llm_profiles import LlmProfilesError

ROOT = Path(__file__).resolve().parents[1]


# --- 1：プロファイルのファイルのプロセスをまたぐロック ---


def test_profile_writes_wait_for_another_process_holding_the_lock(tmp_path: Path):
    path = tmp_path / "llm-profiles.json"
    llm_profiles.create_first(path)
    holder = (
        "import sys, time\n"
        "from pathlib import Path\n"
        "from commandpilot.settings import file_lock\n"
        "with file_lock.locked(Path(sys.argv[1])):\n"
        "    print('held', flush=True)\n"
        "    time.sleep(1.5)\n"
    )
    env = {"PYTHONPATH": str(ROOT / "src"), "PYTHONUTF8": "1"}
    proc = subprocess.Popen([sys.executable, "-c", holder, str(path)], stdout=subprocess.PIPE, text=True, env=env)
    try:
        assert proc.stdout is not None and proc.stdout.readline().strip() == "held"
        started = time.monotonic()
        llm_profiles.add_profile(path, name="追加", api_format="chat-completions")
        assert time.monotonic() - started >= 1.0  # 別のプロセスが放すまで待った
    finally:
        proc.wait(timeout=30)
    assert len(llm_profiles.load_profiles(path).profiles) == 2


def test_profile_writes_from_two_processes_lose_nothing(tmp_path: Path):
    path = tmp_path / "llm-profiles.json"
    llm_profiles.create_first(path)
    worker = (
        "import sys\n"
        "from pathlib import Path\n"
        "from commandpilot.settings import llm_profiles\n"
        "for i in range(15):\n"
        "    llm_profiles.add_profile(Path(sys.argv[1]), name=f'{sys.argv[2]}-{i}', api_format='chat-completions')\n"
    )
    env = {"PYTHONPATH": str(ROOT / "src"), "PYTHONUTF8": "1"}
    procs = [subprocess.Popen([sys.executable, "-c", worker, str(path), tag], env=env) for tag in ("a", "b", "c")]
    for proc in procs:
        assert proc.wait(timeout=120) == 0
    assert len(llm_profiles.load_profiles(path).profiles) == 1 + 3 * 15


def test_a_lock_that_cannot_be_taken_is_refused_with_the_modules_error(tmp_path: Path, monkeypatch):
    path = tmp_path / "llm-profiles.json"
    llm_profiles.create_first(path)
    before = path.read_bytes()

    def broken(handle):
        raise OSError("busy")

    monkeypatch.setattr(file_lock, "lock", broken)
    with pytest.raises(LlmProfilesError) as info:
        llm_profiles.add_profile(path, name="追加", api_format="chat-completions")
    assert "ほかの CommandPilot" in str(info.value)
    assert path.read_bytes() == before


def test_the_lock_is_nestable_in_one_thread(tmp_path: Path):
    path = tmp_path / "llm-profiles.json"
    with llm_profiles.profiles_locked(path):
        llm_profiles.ensure_saved(path)  # 中でもう一度取る（入れ子）
        llm_profiles.add_profile(path, name="追加", api_format="chat-completions")
    assert len(llm_profiles.load_profiles(path).profiles) == 2


# --- 2：openai の SDK の接続の、送信全体の締め切り ---


def _client(timeout: float):
    pytest.importorskip("openai")
    from commandpilot.llm.clients.openai_client import OpenAICompatibleClient

    return OpenAICompatibleClient(model="m", api_key="sk-test-0000", base_url="http://127.0.0.1:9/v1", timeout=timeout, max_retries=0)


def test_a_non_streaming_call_stops_at_the_whole_deadline():
    client = _client(0.05)  # 全体の締め切り = 0.05 × DEADLINE_FACTOR 秒
    release = threading.Event()

    def create(**kwargs):
        release.wait(5)  # 少しずつ届き続けて、読み取りの待ちでは止まらない応答の代わり
        raise AssertionError("締め切りで止まるはず")

    client._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    started = time.monotonic()
    try:
        with pytest.raises(LLMConnectionError):
            client.ask("hello")
    finally:
        release.set()
    assert time.monotonic() - started < 2.0


def test_a_streaming_call_that_keeps_trickling_stops_at_the_whole_deadline(monkeypatch):
    client = _client(10.0)
    now = [1000.0]
    monkeypatch.setattr(reply, "_monotonic", lambda: now[0])

    class Stream:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def __iter__(self):
            for _ in range(1000):
                now[0] += 10.0  # 1塊ごとに10秒。1回の待ちは短いが、全体では締め切り（40秒）を過ぎる
                yield {"choices": [{"delta": {"content": "a"}, "finish_reason": None}]}

    client._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: Stream())))
    seen: list[str] = []
    with pytest.raises(LLMConnectionError):
        client.ask_stream("hello", seen.append)
    assert 1 <= len(seen) <= 6
