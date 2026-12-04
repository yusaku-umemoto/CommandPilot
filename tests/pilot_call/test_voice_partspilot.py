"""本物の PartsPilot の音声入力を呼ぶテスト（REQ-59。印 ``partspilot``。既定では流れない）。

マイクは使わない：環境変数 ``PARTSPILOT_VOICE_TEST_AUDIO`` に 16kHz の WAV のパスを入れて ``voice-serve`` を起こすと、``start``・``stop`` で、その WAV を録音した
ものとして文字にする（PartsPilot の取り決め calling.md の7章）。流すには：

    PARTSPILOT_VOICE_TEST_AUDIO=/path/to/16k.wav [PARTSPILOT_CLI=/path/to/partspilot-cli] pytest -m partspilot tests/pilot_call/test_voice_partspilot.py

PartsPilot の CLI は、``PARTSPILOT_CLI``（無ければ、設定の場所と同じ探し方。凍結していない実行では設定の場所だけなので、実質この変数が要る）で決める。
見つからない・WAV が無い・音声入力が入っていないときは、スキップする。LLM は呼ばない（直しは ``correct: false``）。
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from commandpilot.pilot_call.peer import PeerCli, find_peer
from commandpilot.pilot_call.voice import VoiceService

pytestmark = pytest.mark.partspilot

READY_TIMEOUT = 180.0  # モデルの読み込みに数秒〜（初回は長い）
TEXT_TIMEOUT = 120.0


def test_the_wav_is_turned_into_text_by_the_real_partspilot_with_start_and_stop():
    audio = os.environ.get("PARTSPILOT_VOICE_TEST_AUDIO", "")
    if not audio or not Path(audio).is_file():
        pytest.skip("PARTSPILOT_VOICE_TEST_AUDIO（16kHz の WAV）が指定されていません")
    found = find_peer("PartsPilot", configured=os.environ.get("PARTSPILOT_CLI", ""))
    if not isinstance(found, PeerCli) or not found.has("voice-serve"):
        pytest.skip("PartsPilot の CLI（voice-serve あり）が見つかりません（PARTSPILOT_CLI で指定できます）")

    events: list[dict[str, Any]] = []
    closed: list[str] = []
    condition = threading.Condition()

    def on_event(event: dict[str, Any]) -> None:
        with condition:
            events.append(event)
            condition.notify_all()

    def wait_for(kind: str, timeout: float) -> dict[str, Any] | None:
        deadline = time.monotonic() + timeout
        with condition:
            while True:
                for event in events:
                    if event["type"] in (kind, "error", "text_failed") or kind == "any":
                        return event
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                condition.wait(left)

    service = VoiceService([str(found.cli)], on_event=on_event, on_closed=closed.append)
    service.start()
    try:
        first = wait_for("ready", READY_TIMEOUT)
        assert first is not None and first["type"] == "ready", events
        assert service.send({"type": "start"}) is True
        time.sleep(0.5)
        assert service.send({"type": "stop", "correct": False}) is True
        deadline = time.monotonic() + TEXT_TIMEOUT
        with condition:
            while not any(event["type"] in ("text", "text_failed", "error") for event in events):
                left = deadline - time.monotonic()
                assert left > 0, events
                condition.wait(left)
        text = next(event for event in events if event["type"] in ("text", "text_failed", "error"))
        assert text["type"] == "text", text
        assert isinstance(text["text"], str) and text["text"].strip() and text["id"] == "v1"
        assert text.get("correcting") in (None, False)  # correct: false なので、LLM の依頼は来ない
        assert not any(event["type"] == "llm_request" for event in events)
    finally:
        service.stop(wait=60)
    assert closed in (["stopped"], ["crashed"]) or closed == []
