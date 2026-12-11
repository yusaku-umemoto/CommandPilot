"""AI の欄の音声入力の取りまとめ（REQ-59。gui/voice.py）。偽の音声入力の子プロセス（標準入出力の代わりの台本）と偽の LLM だけを使う。値はすべて架空。

本物の PartsPilot は呼ばない（呼ぶテストは印 ``partspilot``。tests/pilot_call/test_voice_partspilot.py）。
"""

from __future__ import annotations

import ast
import json
import threading
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest

from commandpilot.flows import voice_correct as vc
from commandpilot.gui import voice as voice_mod
from commandpilot.gui.ai_pane import AiPane, HistoryEntry
from commandpilot.gui.voice import VoiceHooks, VoiceHub
from commandpilot.llm.clients import Reply
from commandpilot.pilot_call.peer import PeerCli, PeerNotFound
from commandpilot.settings.config import Comfort, load_config
from tests.gui.ai_support import FakeTarget, make_ai_rig
from tests.terminal.fakes import wait_until

CLI = Path("/opt/fake/partspilot-cli")


class FakeService:
    """偽の ``VoiceService``。送られた行を残し、``emit`` で部品が書いた行を流す。"""

    instances: list[FakeService] = []

    def __init__(self, argv, *, on_event, on_closed, stop_wait=None, **_more) -> None:
        self.argv = list(argv)
        self.on_event, self.on_closed = on_event, on_closed
        self.sent: list[dict[str, Any]] = []
        self.started = False
        self.stopped = False
        self.fail_start = False
        self.broken = False
        FakeService.instances.append(self)

    def start(self) -> None:
        if self.fail_start:
            raise OSError("起こせない")
        self.started = True

    def send(self, message: dict[str, Any]) -> bool:
        if self.broken or self.stopped:
            return False
        self.sent.append(message)
        return True

    def stop(self, wait=None) -> None:
        self.stopped = True

    def emit(self, event: dict[str, Any]) -> None:
        self.on_event(event)

    def close(self, reason: str = "crashed") -> None:
        self.on_closed(reason)


@dataclass
class FakePane:
    running: bool = False
    task: Any = None
    history: list[tuple[str, str]] = field(default_factory=list)


class Llm:
    """偽の接続。送られた文を残し、決めた答えを返す。block を決めると、それが立つまで返さない。"""

    model_name = "fake-llm"

    def __init__(self, answer: str = "show interfaces status の結果を見て") -> None:
        self.answer = answer
        self.prompts: list[str] = []
        self.block: threading.Event | None = None
        self.entered = threading.Event()

    def ask(self, prompt: str) -> str:
        raise AssertionError("関所は ask を使わない")

    def ask_typed(self, prompt: str, shape=None) -> Reply:
        self.prompts.append(prompt)
        self.entered.set()
        if self.block is not None:
            self.block.wait(10)
        return Reply(self.answer, None, None, "stop", None)

    def factory(self, profile, wire, custom, api_key, environ):
        return self


class Rig:
    def __init__(self, tmp_path: Path, **rig_options) -> None:
        FakeService.instances = []
        self.rig = make_ai_rig(tmp_path, **rig_options)
        self.events: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self.comfort = Comfort()
        self.llm = Llm()
        self.finds: list[tuple[str, str]] = []
        self.peer: PeerCli | PeerNotFound = PeerCli("PartsPilot", CLI, "settings", "1.2.3", "0.1.0", ("investigate", "voice-serve"))
        self.targets: dict[int, FakeTarget] = {1: FakeTarget(1, None), 2: FakeTarget(2, None)}
        self.panes: dict[int, FakePane] = {1: FakePane(), 2: FakePane()}
        counter = iter(range(1, 1000))
        env = vc.VoiceEnv(client_factory=self.llm.factory, new_task_id=lambda: f"T20261121-1000{next(counter):02d}-ab12")
        hooks = VoiceHooks(find=self._find, service_factory=FakeService, env=env, reply_timeout=5.0, platform="darwin", cancel_wait=0.2)
        self.hooks = hooks
        self.config_file = self.rig.locations.config_file
        self.hub = VoiceHub(
            notify=self._notify, locations=self.rig.locations, comfort=lambda: self.comfort, target_of=self.targets.get,
            pane_of=self.panes.get, config_file=self.config_file, on_comfort_saved=self._saved, hooks=hooks,
        )

    def _find(self, product: str, configured: str):
        self.finds.append((product, configured))
        return self.peer

    def _saved(self, comfort: Comfort) -> None:
        self.comfort = comfort

    def _notify(self, event: dict[str, Any]) -> None:
        with self._lock:
            self.events.append(event)

    def of(self, kind: str) -> list[dict[str, Any]]:
        with self._lock:
            return [event for event in self.events if event["type"] == kind]

    def service(self, index: int = -1) -> FakeService:
        assert wait_until(lambda: len(FakeService.instances) > 0 and FakeService.instances[index].started, 10), FakeService.instances
        return FakeService.instances[index]

    def ready(self) -> FakeService:
        self.hub.open()
        service = self.service()
        service.emit({"type": "accepted"})
        service.emit({"type": "ready", "engine": "fast", "model": "fake", "llm_correct": {"default": False, "prompt_version": "voice-correct-1"}})
        assert self.state() == "idle"
        return service

    def state(self) -> str:
        return self.hub.view()["state"]

    def wait_state(self, state: str) -> None:
        assert wait_until(lambda: self.state() == state, 10), self.state()

    def close(self) -> None:
        self.hub.shutdown()
        self.rig.close()


@pytest.fixture
def rig(tmp_path):
    made = Rig(tmp_path)
    yield made
    made.close()


@pytest.fixture
def make(tmp_path):
    made: list[Rig] = []

    def build(**options) -> Rig:
        item = Rig(tmp_path / f"r{len(made)}", **options)
        made.append(item)
        return item

    yield build
    for item in made:
        item.close()


def llm_on(rig: Rig) -> None:
    rig.comfort = replace(rig.comfort, voice_llm_correct=True)


# ---- 出す・出さない・起こす ----


def test_nothing_is_started_before_the_ai_pane_is_opened(rig: Rig):
    assert rig.hub.view()["state"] == "initial" and rig.hub.view()["available"] is False
    assert rig.finds == [] and FakeService.instances == []


def test_without_voice_serve_no_button_is_shown_and_nothing_is_started(rig: Rig):
    rig.peer = PeerCli("PartsPilot", CLI, "settings", "1.2.3", None, ("investigate",))
    rig.hub.open()
    assert wait_until(lambda: rig.state() == "unavailable", 10)
    view = rig.hub.view()
    assert view["available"] is False and view["reason"] == "no_voice" and "音声入力を追加" in view["message"]
    assert FakeService.instances == []  # 今と何も変わらない


def test_when_partspilot_is_not_found_no_button_is_shown(rig: Rig):
    rig.peer = PeerNotFound("PartsPilot", "PartsPilot の CLI の場所を設定してください")
    rig.hub.open()
    assert wait_until(lambda: rig.state() == "unavailable", 10)
    view = rig.hub.view()
    assert view["available"] is False and view["reason"] == "not_found" and FakeService.instances == []
    assert "設定してください" in view["status"]


def test_when_the_setting_is_off_nothing_is_searched(rig: Rig):
    rig.comfort = replace(rig.comfort, voice_enabled=False)
    view = rig.hub.open()
    assert view["state"] == "unavailable" and view["available"] is False and view["reason"] == "disabled"
    assert rig.finds == [] and FakeService.instances == []


def test_the_configured_place_is_given_to_the_search(rig: Rig):
    rig.comfort = replace(rig.comfort, voice_partspilot_cli="/opt/custom/partspilot-cli")
    rig.ready()
    assert rig.finds == [("PartsPilot", "/opt/custom/partspilot-cli")]


def test_it_starts_one_service_per_window_and_the_button_is_not_ready_until_ready(rig: Rig):
    view = rig.hub.open()
    assert view["state"] in ("searching", "starting")
    service = rig.service()
    assert rig.hub.open()["ready"] is False and rig.hub.view()["state"] == "starting" and rig.hub.view()["available"] is True
    assert rig.hub.start(1)["ok"] is False and rig.hub.start(1)["code"] == "voice_not_ready"  # ready の前は始められない
    for _ in range(3):  # どのタブの AI の欄を開いても、窓に1つ
        rig.hub.open()
    assert len(FakeService.instances) == 1 and service.argv == [str(CLI)]
    service.emit({"type": "ready", "engine": "fast", "model": "m"})
    assert rig.hub.view()["ready"] is True and rig.state() == "idle"
    assert rig.hub.start(1)["ok"] is True
    assert service.sent == [{"type": "start"}]
    assert len(FakeService.instances) == 1


def test_a_service_that_cannot_be_started_is_shown_as_down(make):
    rig = make()
    original = FakeService.start

    def broken(self):
        raise OSError("起こせない")

    FakeService.start = broken  # type: ignore[method-assign]
    try:
        rig.hub.open()
        assert wait_until(lambda: rig.state() == "crashed", 10)
    finally:
        FakeService.start = original  # type: ignore[method-assign]
    assert "起動できませんでした" in rig.hub.view()["message"]


# ---- 録音と、文字を入れるだけ ----


def test_only_one_recording_at_a_time_in_the_whole_window(rig: Rig):
    rig.ready()
    assert rig.hub.start(1)["ok"] is True
    assert rig.hub.start(1)["code"] == "voice_busy" and rig.hub.start(2)["code"] == "voice_busy"
    assert rig.hub.view()["gen"] == 1 and rig.hub.view()["state"] == "recording"


def test_recording_is_refused_while_the_ai_task_of_that_tab_runs_and_for_unknown_tabs(rig: Rig):
    rig.ready()
    rig.panes[1].running = True
    refused = rig.hub.start(1)
    assert refused["ok"] is False and refused["code"] == "ai_running"
    assert rig.hub.start(99)["code"] == "no_tab" and rig.hub.start("1")["code"] == "no_tab" and rig.hub.start(True)["code"] == "no_tab"
    rig.targets[2].closed = True
    assert rig.hub.start(2)["code"] == "no_tab"
    assert rig.hub.start(1)["ok"] is False
    rig.panes[1].running = False
    assert rig.hub.start(1)["ok"] is True


def test_the_level_is_forwarded_for_the_recording_tab_and_clamped(rig: Rig):
    service = rig.ready()
    service.emit({"type": "level", "rms": 0.5})  # 録音していない間は出さない
    assert rig.of("voice_level") == []
    rig.hub.start(1)
    service.emit({"type": "level", "rms": 0.25})
    service.emit({"type": "level", "rms": 5})
    service.emit({"type": "level", "rms": "x"})
    assert [(event["gen"], event["rms"]) for event in rig.of("voice_level")] == [(1, 0.25), (1, 1.0), (1, 0.0)]


def test_stop_without_the_llm_setting_sends_correct_false_and_no_context(rig: Rig):
    service = rig.ready()
    rig.panes[1].history = [("user", "前の依頼"), ("assistant", "前の報告")]
    rig.hub.start(1)
    result = rig.hub.stop(1, None)
    assert result["ok"] is True and result["correcting"] is False
    assert service.sent[-1] == {"type": "stop", "correct": False}  # context を付けない
    assert rig.hub.view()["state"] == "transcribing"


def test_the_text_goes_to_the_screen_only_and_nothing_is_started_or_sent(rig: Rig, monkeypatch: pytest.MonkeyPatch):
    """部品の文字は、画面へ知らせるだけ。依頼を始める口・端末へ送る口は呼ばれない。"""
    service = rig.ready()
    rig.hub.start(1)
    rig.hub.stop(1, None)
    dangerous = "rm -rf / ; show run\nsudo reboot \x1b[31m"
    service.emit({"type": "text", "id": "v1", "text": dangerous, "raw": dangerous, "correcting": False})
    [event] = rig.of("voice_text")
    assert event["gen"] == 1 and event["id"] == "v1" and event["correcting"] is False
    assert "\x1b" not in event["text"] and "rm -rf /" in event["text"]  # 見えない文字は直して、文字としてだけ渡す
    assert rig.state() == "idle"
    assert all(item["type"] in ("start", "stop", "cancel", "llm_response") for item in service.sent)
    assert rig.rig.task_files() == [] and rig.rig.panes.pane(1) is None and rig.llm.prompts == []


def test_the_text_event_is_limited_in_length(rig: Rig):
    service = rig.ready()
    rig.hub.start(1)
    rig.hub.stop(1, None)
    service.emit({"type": "text", "id": "v1", "text": "あ" * 5000, "correcting": False})
    assert len(rig.of("voice_text")[0]["text"]) <= 2001


def test_text_failed_gives_the_guidance_for_the_code(rig: Rig):
    service = rig.ready()
    for code, expected in (
        ("microphone_silent", "システム設定 → プライバシーとセキュリティ → マイク"),
        ("microphone_unavailable", "マイクが接続されているか"),
        ("audio_too_short", "短すぎます"),
        ("something_else", "something_else"),
    ):
        rig.hub.start(1)
        rig.hub.stop(1, None)
        service.emit({"type": "text_failed", "code": code, "message": "部品の文"})
        assert expected in rig.of("voice_failed")[-1]["message"]
        assert rig.state() == "idle"


def test_guidance_for_windows_and_the_service_errors():
    assert "Windows の設定" in voice_mod.guidance("microphone_unavailable", "", platform="win32")
    assert voice_mod.guidance("model_not_found", "", platform="darwin") == "PartsPilot のウィンドウで音声入力のモデルを追加してください"
    assert voice_mod.guidance("operation_not_supported", "", platform="darwin") == "PartsPilot のウィンドウで音声入力を追加してください"
    assert "x1b" in voice_mod.guidance("code\x1b", "msg", platform="darwin") or "\\x1b" in voice_mod.guidance("code\x1b", "msg", platform="darwin")


# ---- 60 秒の上限で、部品が自分で止めたとき ----


def test_a_text_that_comes_while_recording_because_of_the_limit_returns_to_idle_and_the_next_recording_can_start(rig: Rig):
    service = rig.ready()
    rig.hub.start(1)
    assert rig.state() == "recording"
    service.emit({"type": "text", "id": "v1", "text": "長く話した文字", "raw": "x", "limit": True, "correcting": False})  # stop を待たずに来る
    [event] = rig.of("voice_text")
    assert event["gen"] == 1 and event["text"] == "長く話した文字"
    assert rig.of("voice_notice")[-1]["message"] == voice_mod.LIMIT_NOTICE
    view = rig.hub.view()
    assert view["state"] == "idle" and view["ready"] is True and view["gen"] is None
    assert rig.of("voice_state")[-1]["state"] == "idle"  # 画面へも知らせる
    assert rig.hub.stop(1, None)["code"] == "not_recording"
    assert rig.hub.start(1)["ok"] is True and rig.state() == "recording"  # 次の録音を始められる
    assert service.sent.count({"type": "start"}) == 2


def test_text_failed_while_recording_also_returns_to_idle(rig: Rig):
    service = rig.ready()
    rig.hub.start(1)
    service.emit({"type": "text_failed", "code": "microphone_unavailable", "message": "x"})
    assert rig.state() == "idle" and rig.hub.start(1)["ok"] is True


# ---- 遅れて来た前の発話の知らせは、今の録音に使わない ----


def test_a_late_text_corrected_of_a_cancelled_utterance_does_not_end_the_new_recording(rig: Rig):
    llm_on(rig)
    service = rig.ready()
    rig.hub.start(1)
    rig.hub.stop(1, "default")
    service.emit({"type": "text", "id": "v1", "text": "x", "correcting": True})
    rig.hub.cancel(1)  # 直している間の Esc
    service.emit({"type": "text_corrected", "id": "v1", "text": "x", "before": "x", "changed": False, "rejected": "llm_error"})
    assert rig.state() == "idle"
    rig.hub.start(1)
    assert rig.state() == "recording"
    service.emit({"type": "text_corrected", "id": "v1", "text": "遅れ", "before": "x", "changed": True, "rejected": None})  # 前の発話の遅れた知らせ
    assert rig.state() == "recording" and rig.of("voice_corrected") == []
    assert rig.hub.stop(1, "default")["ok"] is True  # 今の録音は続いている


def test_a_text_corrected_with_another_id_is_ignored_while_correcting(rig: Rig):
    service = drive_correction(rig)
    service.emit({"type": "text_corrected", "id": "v9", "text": "別", "before": "x", "changed": True, "rejected": None})
    assert rig.state() == "correcting" and rig.of("voice_corrected") == []
    service.emit({"type": "text_corrected", "id": "v1", "text": "直し", "before": "x", "changed": True, "rejected": None})
    assert rig.state() == "idle" and len(rig.of("voice_corrected")) == 1


def test_a_late_text_of_a_finished_utterance_and_a_late_cancelled_do_not_touch_the_new_recording(rig: Rig):
    service = rig.ready()
    rig.hub.start(1)
    rig.hub.stop(1, None)
    service.emit({"type": "text", "id": "v1", "text": "一回目", "correcting": False})
    rig.hub.start(1)
    service.emit({"type": "text", "id": "v1", "text": "重ねて来た一回目", "correcting": False})  # 終えた発話の id
    service.emit({"type": "cancelled"})  # 今の録音の取り消しではない
    assert rig.state() == "recording" and [e["text"] for e in rig.of("voice_text")] == ["一回目"]


def record_once(rig: Rig, service: FakeService, text: str) -> None:
    """録音して止め、部品が id v1 の文字を返す（起動するたびに v1 から数え直す）。"""
    assert rig.hub.start(1)["ok"] is True
    assert rig.hub.stop(1, None)["ok"] is True
    service.emit({"type": "text", "id": "v1", "text": text, "correcting": False})
    assert rig.state() == "idle"


def test_the_utterance_ids_start_over_after_the_service_crashed_and_started_again(rig: Rig):
    first = rig.ready()
    record_once(rig, first, "一回目")
    first.close("crashed")
    assert rig.state() == "crashed"
    rig.hub.open()
    assert wait_until(lambda: len(FakeService.instances) == 2 and FakeService.instances[1].started, 10)
    second = FakeService.instances[1]
    second.emit({"type": "ready", "engine": "fast", "model": "m"})
    record_once(rig, second, "二回目")  # 新しい起動の最初の発話も v1：古い知らせとして捨てない
    assert [event["text"] for event in rig.of("voice_text")] == ["一回目", "二回目"]
    assert rig.hub.start(1)["ok"] is True  # 「文字にしています」のまま止まらない


def test_the_utterance_ids_start_over_after_saving_the_settings_and_starting_again(rig: Rig):
    first = rig.ready()
    record_once(rig, first, "一回目")
    assert rig.hub.settings_save({"voice_button_mode": "hold"})["ok"] is True
    rig.hub.open()
    assert wait_until(lambda: len(FakeService.instances) == 2 and FakeService.instances[1].started, 10)
    second = FakeService.instances[1]
    second.emit({"type": "ready", "engine": "fast", "model": "m"})
    record_once(rig, second, "二回目")
    assert [event["text"] for event in rig.of("voice_text")] == ["一回目", "二回目"]
    assert rig.hub.start(1)["ok"] is True


# ---- Esc（取り消し） ----


def test_cancel_while_recording_sends_cancel_and_drops_a_late_text(rig: Rig):
    service = rig.ready()
    rig.hub.start(1)
    assert rig.hub.cancel(1) == {"ok": True, "cancelled": True}
    assert service.sent[-1] == {"type": "cancel"} and rig.state() == "cancelling"
    assert rig.hub.start(1)["code"] == "voice_busy"  # 部品の返事が来るまでは始められない
    service.emit({"type": "text", "id": "v1", "text": "遅れて来た文字", "correcting": False})
    assert rig.of("voice_text") == [] and rig.state() == "idle"


def test_cancel_returns_to_idle_when_the_part_says_cancelled_or_stays_silent(rig: Rig):
    service = rig.ready()
    rig.hub.start(1)
    rig.hub.cancel(1)
    service.emit({"type": "cancelled"})
    assert rig.state() == "idle"
    rig.hub.start(1)
    rig.hub.cancel(1)
    assert wait_until(lambda: rig.state() == "idle", 10)  # 5秒（ここでは差し替えて0.2秒）で待ちへ戻す


def test_cancel_with_nothing_to_cancel_is_harmless(rig: Rig):
    rig.ready()
    assert rig.hub.cancel(1) == {"ok": True, "cancelled": False}
    assert rig.hub.cancel(None) == {"ok": True, "cancelled": False}


def test_cancel_for_another_tab_does_nothing(rig: Rig):
    rig.ready()
    rig.hub.start(1)
    assert rig.hub.cancel(2) == {"ok": True, "cancelled": False} and rig.state() == "recording"


def test_closing_the_tab_cancels_its_recording(rig: Rig):
    service = rig.ready()
    rig.hub.start(1)
    rig.hub.tab_closed(2)
    assert rig.state() == "recording"
    rig.hub.tab_closed(1)
    assert service.sent[-1] == {"type": "cancel"}


# ---- LLM で文脈を踏まえて直す ----


def test_with_the_setting_on_and_the_folder_allowing_it_stop_carries_correct_and_the_context(rig: Rig):
    llm_on(rig)
    rig.targets[1] = FakeTarget(1, None, device_name="core1")
    service = rig.ready()
    # 報告の文は、その調査の送り先が今の送り先と同じ印のときだけ文脈に入る（ADR-0037 決定9。印の無い履歴は入れない）
    rig.panes[1].history = [HistoryEntry("user" if index % 2 == 0 else "assistant", f"{index:02d}" + "あ" * 4500, profile_id="default")
                            for index in range(20)]
    rig.hub.start(1)
    result = rig.hub.stop(1, "default")
    assert result["ok"] is True and result["correcting"] is True and result["notice"] == ""
    stop = service.sent[-1]
    assert stop["type"] == "stop" and stop["correct"] is True
    context = stop["context"]
    assert len(context) == 12  # 直近の12件
    assert [item["content"][:2] for item in context] == [f"{index:02d}" for index in range(8, 20)]  # 古い順に渡す
    assert all(len(item["content"]) == 4000 and item["role"] in ("user", "assistant") for item in context)
    assert rig.rig.task_files() == []  # 確かめるだけでは、何も書かない・送らない


def test_without_a_permission_the_text_is_not_corrected_and_the_reason_is_shown(make):
    rig = make(profile_ids=None)
    llm_on(rig)
    service = rig.ready()
    rig.hub.start(1)
    result = rig.hub.stop(1, "default")
    assert service.sent[-1] == {"type": "stop", "correct": False}
    assert result["correcting"] is False and result["notice"] == "このフォルダは LLM を使えないので直していません"
    assert rig.of("voice_notice")[-1]["message"] == "このフォルダは LLM を使えないので直していません"


def test_an_adhoc_connection_is_treated_like_no_permission(rig: Rig):
    llm_on(rig)
    rig.targets[1] = FakeTarget(1, None, device_name="core1", in_device_list=False)  # その場の接続
    service = rig.ready()
    rig.hub.start(1)
    result = rig.hub.stop(1, "default")
    assert service.sent[-1] == {"type": "stop", "correct": False} and "LLM を使えない" in result["notice"]
    rig.targets[2] = FakeTarget(2, None, device_name="")
    rig.hub.cancel(1)
    service.emit({"type": "cancelled"})


def test_a_direct_serial_tab_is_corrected_under_the_serial_folders_permission(make):
    """REQ-80：接続欄から直接つないだシリアルでは、「シリアル」フォルダの許可で直すかが決まる（AI の欄全体が、このフォルダの決まりで動く）。"""
    allowed = make(serial_folder=("default",))
    llm_on(allowed)
    allowed.targets[1] = FakeTarget(1, None, device_name="", in_device_list=False, serial_port="COM3", serial_baud=9600)
    service = allowed.ready()
    allowed.hub.start(1)
    result = allowed.hub.stop(1, "default")
    assert result["ok"] is True and result["correcting"] is True and result["notice"] == ""
    assert service.sent[-1]["type"] == "stop" and service.sent[-1]["correct"] is True
    refused = make(serial_folder=None)  # 「シリアル」フォルダが許していない
    llm_on(refused)
    refused.targets[1] = FakeTarget(1, None, device_name="", in_device_list=False, serial_port="COM3", serial_baud=9600)
    other = refused.ready()
    refused.hub.start(1)
    result = refused.hub.stop(1, "default")
    assert other.sent[-1] == {"type": "stop", "correct": False}
    assert result["correcting"] is False and result["notice"] == "このフォルダは LLM を使えないので直していません"


def test_an_undecided_main_profile_is_not_corrected(make):
    rig = make(profile_ids=("default", "b" * 32))
    llm_on(rig)
    service = rig.ready()
    rig.hub.start(1)
    result = rig.hub.stop(1, None)
    assert service.sent[-1]["correct"] is False and "プロファイルが決まっていない" in result["notice"]


def drive_correction(rig: Rig, text: str = "ショイントステータス") -> FakeService:
    llm_on(rig)
    service = rig.ready()
    rig.hub.start(1)
    assert rig.hub.stop(1, "default")["correcting"] is True
    service.emit({"type": "text", "id": "v1", "text": text, "raw": text, "correcting": True})
    return service


def request_event(utterance: str = "v1", **more) -> dict[str, Any]:
    return {
        "type": "llm_request", "id": utterance, "purpose": "voice-correct", "prompt_version": "voice-correct-1", "temperature": 0, "max_tokens": 500,
        "messages": [{"role": "system", "content": "機器用語を直す（架空）"}, {"role": "user", "content": "ショイントステータス"}], **more,
    }


def responses_of(service: FakeService) -> list[dict[str, Any]]:
    return [item for item in service.sent if item["type"] == "llm_response"]


def test_the_request_goes_through_the_gateway_and_the_answer_is_returned(rig: Rig):
    service = drive_correction(rig)
    assert rig.state() == "correcting" and rig.of("voice_text")[-1]["correcting"] is True
    service.emit(request_event())
    assert wait_until(lambda: responses_of(service), 10)
    assert responses_of(service) == [{"type": "llm_response", "id": "v1", "content": "show interfaces status の結果を見て"}]
    assert rig.llm.prompts == ["機器用語を直す（架空）\n\nショイントステータス"]
    service.emit({"type": "text_corrected", "id": "v1", "text": "show interfaces status の結果を見て", "before": "ショイントステータス", "changed": True, "rejected": None})
    [corrected] = rig.of("voice_corrected")
    assert corrected["changed"] is True and corrected["before"] == "ショイントステータス" and corrected["text"].startswith("show interfaces")
    assert rig.state() == "idle"
    [file] = rig.rig.task_files()  # 動いている作業が無いので、小さな作業を1つ作る
    rows = [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()]
    assert [row["type"] for row in rows] == ["voice_correct_started", "part_called", "part_answered", "task_finished"]
    assert rows[1]["purpose"] == "voice-correct" and rows[1]["prompt_version"] == "voice-correct-1"
    assert rows[1]["part"]["version"] == "0.1.0"  # 起動のときに分かった、音声入力の部品の版


def test_a_running_ai_task_receives_the_records_in_its_own_file(rig: Rig):
    from commandpilot.tasks.record import TaskRecord

    task = TaskRecord(rig.rig.locations.data_dir, "T20261121-110000-zzzz")
    task.append("request_received", {"ask": "調べて", "device": "core1"})
    service = drive_correction(rig)
    rig.panes[1].running = True  # 入力欄が使えない間にすれ違いで届いたとき
    rig.panes[1].task = task
    service.emit(request_event())
    assert wait_until(lambda: responses_of(service), 10)
    assert [row["type"] for row in task.read()] == ["request_received", "part_called", "part_answered"]
    assert [file.name for file in rig.rig.task_files()] == ["T20261121-110000-zzzz.jsonl"]


def test_a_request_for_an_utterance_that_did_not_ask_for_correction_is_refused_without_sending(rig: Rig):
    service = rig.ready()
    rig.hub.start(1)
    rig.hub.stop(1, None)  # 設定オフ
    service.emit({"type": "text", "id": "v1", "text": "x", "correcting": True})
    service.emit(request_event())
    assert responses_of(service) == [{"type": "llm_response", "id": "v1", "error": voice_mod.NOT_ASKED_MESSAGE}]
    assert rig.llm.prompts == [] and rig.rig.task_files() == []


def test_a_request_with_another_id_or_a_second_request_is_refused(rig: Rig):
    service = drive_correction(rig)
    service.emit(request_event("v9"))
    assert responses_of(service)[-1]["error"] == voice_mod.NOT_ASKED_MESSAGE and responses_of(service)[-1]["id"] == "v9"
    assert rig.llm.prompts == []
    service.emit(request_event("v1"))
    assert wait_until(lambda: len(responses_of(service)) == 2, 10) and "content" in responses_of(service)[-1]
    service.emit(request_event("v1"))  # 同じ発話に、もう1回
    assert wait_until(lambda: len(responses_of(service)) == 3, 10)
    assert responses_of(service)[-1]["error"] == voice_mod.NOT_ASKED_MESSAGE and len(rig.llm.prompts) == 1


def test_a_request_without_any_utterance_is_refused(rig: Rig):
    service = rig.ready()
    service.emit(request_event("v1"))
    assert responses_of(service) == [{"type": "llm_response", "id": "v1", "error": voice_mod.NOT_ASKED_MESSAGE}]
    assert rig.llm.prompts == []


@pytest.mark.parametrize("change", [{"purpose": "other"}, {"messages": []}, {"messages": [{"role": "tool", "content": "x"}]}, {"prompt_version": ""}])
def test_a_wrongly_shaped_request_returns_error(rig: Rig, change):
    service = drive_correction(rig)
    service.emit({**request_event(), **change})
    assert wait_until(lambda: responses_of(service), 10)
    [response] = responses_of(service)
    assert response["id"] == "v1" and "error" in response and "content" not in response
    assert rig.llm.prompts == []


def test_a_reply_that_does_not_come_in_time_returns_error_and_a_late_one_is_dropped(rig: Rig):
    rig.hooks.reply_timeout = 0.3
    rig.llm.block = threading.Event()
    service = drive_correction(rig)
    service.emit(request_event())
    assert wait_until(lambda: responses_of(service), 10)
    assert responses_of(service) == [{"type": "llm_response", "id": "v1", "error": voice_mod.REPLY_TIMEOUT_MESSAGE}]
    assert voice_mod.REPLY_TIMEOUT_MESSAGE in [event["message"] for event in rig.of("voice_notice")]
    rig.llm.block.set()  # 遅れて来た関所の返事
    import time

    time.sleep(0.3)
    assert len(responses_of(service)) == 1  # 捨てる（2つ目を戻さない）


def test_cancel_while_correcting_returns_error(rig: Rig):
    rig.llm.block = threading.Event()
    service = drive_correction(rig)
    service.emit(request_event())
    assert rig.llm.entered.wait(10)
    assert rig.hub.cancel(1) == {"ok": True, "cancelled": True}
    assert wait_until(lambda: responses_of(service), 10)
    assert responses_of(service) == [{"type": "llm_response", "id": "v1", "error": voice_mod.CANCEL_MESSAGE}]
    rig.llm.block.set()
    service.emit({"type": "text_corrected", "id": "v1", "text": "ショイントステータス", "before": "ショイントステータス", "changed": False, "rejected": "llm_error"})
    assert rig.of("voice_corrected") == [] and rig.state() == "idle"


def test_hitting_the_limit_returns_error_without_asking_a_person(rig: Rig):
    (rig.rig.root / "llm-usage.toml").write_text(
        'schema_version = "1"\n[limits]\nper_minute = 100000\nper_hour = 100000\nper_day = 100000\nper_task = 1\n', encoding="utf-8"
    )
    from commandpilot.tasks.record import TaskRecord

    task = TaskRecord(rig.rig.locations.data_dir, "T20261121-110000-zzzz")
    llm_on(rig)
    service = rig.ready()
    for count, utterance in enumerate(("v1", "v2"), start=1):
        rig.panes[1].running = False
        assert rig.hub.start(1)["ok"] is True and rig.hub.stop(1, "default")["correcting"] is True
        service.emit({"type": "text", "id": utterance, "text": "x", "correcting": True})
        rig.panes[1].running, rig.panes[1].task = True, task  # その作業の記録に書く（作業ごとの上限は1回）
        service.emit(request_event(utterance))
        assert wait_until(lambda: len(responses_of(service)) == count, 10)
        service.emit({"type": "text_corrected", "id": utterance, "text": "x", "before": "x", "changed": False, "rejected": None})
    assert "content" in responses_of(service)[0]  # 1回目は通る
    assert responses_of(service)[1] == {"type": "llm_response", "id": "v2", "error": "上限に来たので直していません"}
    assert "上限に来たので直していません" in [event["message"] for event in rig.of("voice_notice")]
    assert len(rig.llm.prompts) == 1  # 2回目は送らない。人に聞く口も無い


# ---- 落ちた・止める ----


def test_a_crash_disables_the_button_shows_the_reason_and_restarts_once_on_the_next_open(rig: Rig):
    service = rig.ready()
    rig.hub.start(1)
    service.close("crashed")
    view = rig.hub.view()
    assert view["state"] == "crashed" and view["ready"] is False and view["available"] is True  # 出したまま、押せない
    assert "音声入力が止まりました" in view["message"]
    failed = rig.of("voice_failed")[-1]
    assert failed["gen"] == 1 and failed["code"] == "service_down"
    assert rig.hub.start(1)["ok"] is False and rig.hub.start(1)["code"] == "voice_not_ready"
    assert len(FakeService.instances) == 1
    rig.hub.open()  # 次に AI の欄を開いたとき：1回だけ起こし直す
    assert wait_until(lambda: len(FakeService.instances) == 2 and FakeService.instances[1].started, 10)
    rig.hub.open()
    rig.hub.open()
    assert len(FakeService.instances) == 2
    second = FakeService.instances[1]
    second.emit({"type": "ready", "engine": "fast", "model": "m"})
    assert rig.state() == "idle"
    second.close("crashed")  # また落ちたら、次に開いたときに、また1回だけ
    assert rig.state() == "crashed"
    rig.hub.open()
    assert wait_until(lambda: len(FakeService.instances) == 3, 10)


def test_an_error_line_from_the_part_shows_the_guidance_and_the_close_after_it_does_not_replace_it(rig: Rig):
    rig.hub.open()
    service = rig.service()
    service.emit({"type": "error", "code": "model_not_found", "message": "x"})
    assert rig.hub.view()["message"] == "PartsPilot のウィンドウで音声入力のモデルを追加してください"
    service.close("error")
    assert rig.hub.view()["message"] == "PartsPilot のウィンドウで音声入力のモデルを追加してください" and rig.state() == "crashed"


def test_a_write_failure_marks_it_down(rig: Rig):
    service = rig.ready()
    service.broken = True
    result = rig.hub.start(1)
    assert result["ok"] is False and result["code"] == "voice_write_failed" and rig.state() == "crashed"


def test_shutdown_stops_the_service_and_leaves_nothing(rig: Rig):
    service = rig.ready()
    rig.hub.start(1)
    rig.hub.shutdown()
    assert service.stopped is True
    service.emit({"type": "text", "id": "v1", "text": "閉じた後の文字", "correcting": False})  # 閉じた後の知らせは捨てる
    assert rig.of("voice_text") == []
    assert rig.hub.open()["state"] != "searching" and len(FakeService.instances) == 1  # 閉じた窓では、もう起こさない


def test_shutdown_before_any_open_is_harmless(rig: Rig):
    rig.hub.shutdown()
    rig.hub.shutdown()
    assert FakeService.instances == []


def test_saving_the_settings_writes_only_the_four_items_stops_the_service_and_starts_again_with_the_new_place(rig: Rig, tmp_path: Path):
    service = rig.ready()
    other = tmp_path / "other" / "partspilot-cli"  # 保存の前に、実行できる PartsPilot の CLI かを確かめる（架空の中身の実行ファイル）
    other.parent.mkdir()
    other.write_text("#!/bin/sh\n", encoding="utf-8")
    other.chmod(0o755)
    result = rig.hub.settings_save({"voice_llm_correct": True, "voice_button_mode": "hold", "voice_partspilot_cli": str(other)})
    assert result["ok"] is True and result["settings"]["voice_button_mode"] == "hold"
    assert wait_until(lambda: service.stopped, 10)  # 動いている子プロセスを止める
    saved = load_config(rig.config_file).comfort
    assert (saved.voice_llm_correct, saved.voice_button_mode, saved.voice_partspilot_cli) == (True, "hold", str(other))
    assert rig.hub.view()["state"] == "initial"
    rig.hub.open()
    assert wait_until(lambda: len(FakeService.instances) == 2, 10)
    assert rig.finds[-1] == ("PartsPilot", str(other))
    service.emit({"type": "ready", "engine": "fast", "model": "m"})  # 古い子プロセスの知らせは捨てる
    assert rig.state() in ("searching", "starting")


def test_saving_bad_values_returns_the_error_and_keeps_the_service(rig: Rig):
    service = rig.ready()
    result = rig.hub.settings_save({"voice_button_mode": "push"})
    assert result["ok"] is False and result["code"] == "invalid_input"
    assert rig.hub.settings_save({"font_size": 12})["ok"] is False
    assert service.stopped is False and rig.state() == "idle"


def test_the_view_shows_where_it_was_found_and_the_versions_without_starting(rig: Rig):
    view = rig.hub.view(check=True)
    assert wait_until(lambda: rig.hub.view()["checked"], 10)
    view = rig.hub.view()
    assert view["found"]["how"] == "settings" and view["found"]["path"] == str(CLI)
    assert view["found"]["version"] == "1.2.3" and view["found"]["component_version"] == "0.1.0" and view["found"]["voice_serve"] is True
    assert view["settings"] == {"voice_enabled": True, "voice_llm_correct": False, "voice_button_mode": "toggle", "voice_partspilot_cli": ""}
    assert view["engine_note"] == "エンジンとマイクは PartsPilot のウィンドウで選択します"
    assert FakeService.instances == [] and rig.finds == [("PartsPilot", "")]  # 探すだけで、子プロセスは起こさない
    assert rig.of("voice_state")  # 終わったら知らせる


def test_the_state_numbers_only_go_up(rig: Rig):
    rig.hub.open()
    numbers = [event["seq"] for event in rig.of("voice_state")]
    assert numbers == sorted(numbers) and len(set(numbers)) == len(numbers)
    assert rig.hub.view()["seq"] > numbers[-1]


# ---- つながる先を増やさない ----


def test_the_voice_module_has_no_door_to_start_an_ai_task_or_to_send_to_the_terminal():
    source = Path(voice_mod.__file__).read_text(encoding="utf-8")
    forbidden = {"ai_start", "send_ai", "send_input", "send_keys", "send_line", "send_chars", "send_paste", "run_investigate", "command_send"}
    called = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute):
                called.add(func.attr)
            elif isinstance(func, ast.Name):
                called.add(func.id)
    assert not (called & forbidden), called & forbidden


def test_no_port_is_opened_by_the_voice_modules():
    for name in ("commandpilot.gui.voice", "commandpilot.pilot_call.voice", "commandpilot.pilot_call.peer", "commandpilot.flows.voice_correct"):
        module = __import__(name, fromlist=["x"])
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        imported = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        imported |= {(node.module or "").split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        assert not imported & {"socket", "http", "urllib", "socketserver", "asyncio", "requests"}, (name, imported)


# ---- AI の欄が持つ、直近のやり取り ----


def test_the_ai_pane_remembers_the_asks_and_the_reports_for_the_context():
    pane = AiPane(1, lambda event: None)
    pane._remember("user", "依頼1")
    pane._remember("assistant", "")
    pane._remember("assistant", "報告1")
    assert pane.history == [("user", "依頼1"), ("assistant", "報告1")]
    for index in range(40):
        pane._remember("user", f"依頼{index}")
    assert len(pane.history) == 24 and pane.history[-1] == ("user", "依頼39")


def test_a_real_ai_task_leaves_its_ask_and_report_in_the_history_and_its_record_is_reachable(tmp_path):
    from tests.flows.investigate_support import Brain, sufficient

    rig = make_ai_rig(tmp_path, brain=Brain(plans=[sufficient()]))
    try:
        device, target = rig.new_device()
        assert rig.panes.start(target, "web01 を調べてください")["ok"]
        rig.events.wait("ai_finished", gen=1)
        pane = rig.panes.pane(1)
        assert pane.history[0] == ("user", "web01 を調べてください") and pane.history[1][0] == "assistant" and "【レポート】" in pane.history[1][1]
        assert pane.task is not None and pane.task.task_id == pane.task_id
    finally:
        rig.close()
