"""音声入力の子プロセス（REQ-59）。偽の PartsPilot の CLI（標準入出力だけの Python の台本）を使う。本物の PartsPilot は呼ばない。値はすべて架空。"""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from commandpilot.pilot_call import peer, voice
from commandpilot.pilot_call.voice import MAX_LINE_BYTES, VoiceService, parse_line, read_lines, request_body

FAKE_CLI = Path(__file__).resolve().parent.parent / "fixtures" / "partspilot" / "fake_partspilot_cli.py"
ARGV = [sys.executable, str(FAKE_CLI)]


class Collector:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.closed: list[str] = []
        self._cond = threading.Condition()

    def on_event(self, event: dict[str, Any]) -> None:
        with self._cond:
            self.events.append(event)
            self._cond.notify_all()

    def on_closed(self, reason: str) -> None:
        with self._cond:
            self.closed.append(reason)
            self._cond.notify_all()

    def wait_for(self, predicate, timeout: float = 15.0) -> bool:
        deadline = time.monotonic() + timeout
        with self._cond:
            while not predicate():
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                self._cond.wait(left)
        return True

    def types(self) -> list[str]:
        return [event["type"] for event in self.events]


@pytest.fixture
def services():
    made: list[VoiceService] = []

    def make(collector: Collector, **more) -> VoiceService:
        service = VoiceService(ARGV, on_event=collector.on_event, on_closed=collector.on_closed, **more)
        made.append(service)
        return service

    yield make
    for service in made:
        service.stop(wait=2)


def records(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_request_file_has_the_agreed_shape_and_is_removed_after_the_child_ends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, services):
    record = tmp_path / "record.jsonl"
    monkeypatch.setenv("FAKE_RECORD", str(record))
    got = Collector()
    service = services(got)
    service.start()
    assert got.wait_for(lambda: "ready" in got.types())
    request = next(item["value"] for item in records(record) if item["kind"] == "request")
    assert request["schema"] == "pilot.call-request" and request["schema_version"] == "1"
    assert request["operation"] == "voice-serve" and request["llm"] == "off"
    assert request["caller"]["product"] == "CommandPilot" and len(request["caller"]["correlation_id"]) >= 8
    assert request["params"] == {"engine": "auto", "llm_correct": False}
    assert service.request_argv[-4:-1] == ["pilot-call", "voice-serve", "--request"]
    request_file = Path(service.request_argv[-1])
    service.stop(wait=10)
    assert got.wait_for(lambda: got.closed)
    assert not request_file.exists() and not request_file.parent.exists()  # 子が終わったら、依頼のファイルを消す


def test_request_bodies_differ_by_correlation_id_only():
    first, second = request_body(correlation_id="a"), request_body(correlation_id="b")
    assert first["caller"]["correlation_id"] == "a" and second["caller"]["correlation_id"] == "b"
    assert first["params"] == second["params"] == {"engine": "auto", "llm_correct": False}


def test_events_flow_and_the_commands_reach_the_child(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, services):
    record = tmp_path / "record.jsonl"
    monkeypatch.setenv("FAKE_RECORD", str(record))
    monkeypatch.setenv("FAKE_TEXT", "架空の文字")
    got = Collector()
    service = services(got)
    service.start()
    assert got.wait_for(lambda: "ready" in got.types())
    assert service.send({"type": "start"}) is True
    assert got.wait_for(lambda: "level" in got.types())
    assert service.send({"type": "stop", "correct": False}) is True
    assert got.wait_for(lambda: "text" in got.types())
    text = next(event for event in got.events if event["type"] == "text")
    assert text["text"] == "架空の文字" and text["id"] == "v1"
    assert [item["value"] for item in records(record) if item["kind"] == "line"] == [{"type": "start"}, {"type": "stop", "correct": False}]


def test_only_the_four_command_types_can_be_sent(services):
    got = Collector()
    service = services(got)
    service.start()
    assert got.wait_for(lambda: "ready" in got.types())
    assert service.send({"type": "shutdown"}) is False
    assert service.send({"type": "text", "text": "x"}) is False
    assert service.send({"type": "llm_response", "id": "v1", "content": "x"}) is True


def test_a_line_over_one_mebibyte_cannot_be_sent(services):
    got = Collector()
    service = services(got)
    service.start()
    assert got.wait_for(lambda: "ready" in got.types())
    assert service.send({"type": "llm_response", "id": "v1", "content": "x" * (MAX_LINE_BYTES + 1)}) is False
    assert service.send({"type": "start"}) is True  # 次の行は書ける


def test_garbage_lines_are_dropped_and_the_service_keeps_going(monkeypatch: pytest.MonkeyPatch, services):
    monkeypatch.setenv("FAKE_MODE", "garbage")
    got = Collector()
    service = services(got)
    service.start()
    assert got.wait_for(lambda: "ready" in got.types())
    # JSON でない行・配列の行・知らない type・type の無い行・1MiB を超える行は捨てる
    assert got.types() == ["accepted", "ready"]
    service.send({"type": "start"})
    assert got.wait_for(lambda: "recording" in got.types())  # そのあとも動く


def test_read_lines_discards_an_overlong_line_up_to_the_newline():
    import io

    data = b'{"type":"a"}\n' + b"x" * (MAX_LINE_BYTES + 5) + b'\n{"type":"b"}\n' + b"y" * MAX_LINE_BYTES + b"\n" + b'{"type":"c"}'
    lines: list[bytes] = []
    read_lines(io.BytesIO(data), lines.append)
    assert [json.loads(line)["type"] for line in lines if line.startswith(b"{")] == ["a", "b", "c"]
    assert all(len(line) <= MAX_LINE_BYTES for line in lines)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (b'{"type":"ready"}', "ready"),
        (b'{"type":"text","text":"x"}\n', "text"),
        (b"not json", None),
        (b"[1]", None),
        (b'"text"', None),
        (b'{"type":"nope"}', None),
        (b'{"type":5}', None),
        (b'{"x":1}', None),
        (b"\xff\xfe", None),
    ],
)
def test_parse_line_keeps_only_known_types(raw: bytes, expected: str | None):
    parsed = parse_line(raw)
    assert (parsed["type"] if parsed else None) == expected


def test_stop_closes_stdin_and_the_child_ends_by_itself(services):
    got = Collector()
    service = services(got)
    service.start()
    assert got.wait_for(lambda: "ready" in got.types())
    started = time.monotonic()
    service.stop()
    assert time.monotonic() - started < 40
    assert got.wait_for(lambda: got.closed) and got.closed == ["stopped"]
    assert "stopped" in got.types()
    assert service.alive is False
    assert service.send({"type": "start"}) is False  # 止めた後は書けない


def test_a_child_that_does_not_end_is_killed_after_the_wait(monkeypatch: pytest.MonkeyPatch, services):
    monkeypatch.setenv("FAKE_MODE", "hang")
    got = Collector()
    service = services(got, stop_wait=0.5)
    service.start()
    assert got.wait_for(lambda: "ready" in got.types())
    process = service._process
    started = time.monotonic()
    service.stop()
    assert time.monotonic() - started < 60
    assert process.poll() is not None  # 終わらせた
    assert got.wait_for(lambda: got.closed)


def test_a_child_that_exits_without_stopped_or_error_is_reported_as_crashed(monkeypatch: pytest.MonkeyPatch, services):
    monkeypatch.setenv("FAKE_MODE", "crash")
    got = Collector()
    service = services(got)
    service.start()
    assert got.wait_for(lambda: got.closed)
    assert got.closed == ["crashed"]
    assert service.alive is False


def test_stopping_twice_is_harmless_and_stop_before_start_does_nothing(services):
    got = Collector()
    service = services(got)
    service.stop()  # 起動していない
    service.start()
    assert got.wait_for(lambda: "ready" in got.types())
    service.stop(wait=10)
    service.stop(wait=10)
    assert got.wait_for(lambda: got.closed)
    assert got.closed == ["stopped"]


def test_start_twice_is_refused(services):
    got = Collector()
    service = services(got)
    service.start()
    with pytest.raises(RuntimeError):
        service.start()


def test_a_callback_that_raises_does_not_stop_the_reader(services):
    seen: list[str] = []

    def bad(event: dict[str, Any]) -> None:
        seen.append(event["type"])
        raise RuntimeError("呼ぶ側の誤り")

    closed: list[str] = []
    service = VoiceService(ARGV, on_event=bad, on_closed=closed.append)
    service.start()
    deadline = time.monotonic() + 15
    while "ready" not in seen and time.monotonic() < deadline:
        time.sleep(0.05)
    assert seen[:2] == ["accepted", "ready"]
    service.stop(wait=10)


def test_the_child_gets_pipes_only_and_no_port(monkeypatch: pytest.MonkeyPatch):
    """起こし方：シェルを使わず引数の並び・標準入出力はパイプ・標準エラーは捨てる（ポートの設定は無い）。"""
    seen: dict[str, Any] = {}
    real = peer.subprocess.Popen

    class Spy:
        def __init__(self, argv, **kwargs):
            seen["argv"], seen["kwargs"] = argv, kwargs
            self._inner = real(argv, **kwargs)

        def __getattr__(self, name):
            return getattr(self._inner, name)

    monkeypatch.setattr(peer.subprocess, "Popen", Spy)
    got = Collector()
    service = VoiceService(ARGV, on_event=got.on_event, on_closed=got.on_closed)
    service.start()
    try:
        assert got.wait_for(lambda: "ready" in got.types())
    finally:
        service.stop(wait=10)
    kwargs = seen["kwargs"]
    assert isinstance(seen["argv"], list) and not kwargs.get("shell")
    assert kwargs["stdin"] == peer.subprocess.PIPE and kwargs["stdout"] == peer.subprocess.PIPE
    assert kwargs["stderr"] == peer.subprocess.DEVNULL
    assert sorted(set(kwargs) - {"stdin", "stdout", "stderr", "env", "start_new_session", "creationflags"}) == []


def test_the_test_audio_variable_reaches_the_child(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """環境変数 PARTSPILOT_VOICE_TEST_AUDIO は、そのまま子へ渡す（env を指定せずに継ぐ）。"""
    captured: dict[str, Any] = {}
    real = peer.subprocess.Popen

    def spy(argv, **kwargs):
        captured["env"] = kwargs.get("env")
        return real(argv, **kwargs)

    monkeypatch.setattr(peer.subprocess, "Popen", spy)
    monkeypatch.setenv("PARTSPILOT_VOICE_TEST_AUDIO", str(tmp_path / "sample.wav"))
    got = Collector()
    service = VoiceService(ARGV, on_event=got.on_event, on_closed=got.on_closed)
    service.start()
    try:
        assert got.wait_for(lambda: "ready" in got.types())
    finally:
        service.stop(wait=10)
    assert captured["env"]["PARTSPILOT_VOICE_TEST_AUDIO"] == str(tmp_path / "sample.wav")  # 環境変数は継ぐ（API キーの類だけ除く。test_bughunt_peer_env.py）


def test_constants_follow_the_agreement():
    assert voice.STOP_WAIT_SECONDS == 30.0 and MAX_LINE_BYTES == 1024 * 1024
    assert voice.KNOWN_TYPES >= {"accepted", "ready", "recording", "level", "text", "llm_request", "text_corrected", "text_failed", "cancelled", "warning", "stopped", "error"}
    assert voice.SENT_TYPES == {"start", "stop", "cancel", "llm_response"}
