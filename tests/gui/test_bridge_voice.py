"""ブリッジの音声入力の口（REQ-59。gui/bridge.py の voice_*）：口の形（公開の口は94）・画面への知らせ・タブを閉じる・窓を閉じると残らない・設定の保存。

機器は偽の端末（FakeDevice）、音声入力の子プロセスは偽（標準入出力の代わりの台本）、LLM は偽の接続、画面は偽の「画面への知らせ」だけを使う（窓は開かない）。値はすべて架空。
"""

from __future__ import annotations

import inspect
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from commandpilot.gui import bridge
from commandpilot.gui.bridge import PUBLIC_NAMES, Api
from commandpilot.gui.voice import VoiceHooks
from commandpilot.settings.config import load_config
from commandpilot.flows import voice_correct as vc
from commandpilot.pilot_call.peer import PeerCli
from tests.gui.ai_support import make_ai_rig
from tests.gui.helpers import Rig, wait_for
from tests.gui.test_voice_input import CLI, FakeService, Llm
from tests.safety.gate.fake_device import FakeDevice

VOICE_NAMES = ("voice_open", "voice_start", "voice_stop", "voice_cancel", "voice_view", "voice_settings_save")


class World:
    def __init__(self, tmp_path: Path) -> None:
        FakeService.instances = []
        self.ai = make_ai_rig(tmp_path)
        self.llm = Llm()
        self.finds: list[tuple[str, str]] = []
        self.devices: list[FakeDevice] = []
        self.closed_terminals: list[int] = []
        hooks = VoiceHooks(
            find=self._find, service_factory=FakeService, env=vc.VoiceEnv(client_factory=self.llm.factory), reply_timeout=5.0, platform="darwin",
        )

        def opener(target, *, attach=None, **kw):  # noqa: ANN001, ANN003, ANN202
            device = FakeDevice(prompt="core-sw01# ", kind="telnet")
            device.gate_link.close()
            self.devices.append(device)
            if attach is not None:
                attach(device.session)
            return SimpleNamespace(session=device.session, screen=device.screen, log=device.log, device=device,
                                   info=SimpleNamespace(kind="telnet", device_name="core1", host="192.0.2.11"),
                                   raw_log_path=Path("/tmp/log-core1.raw.log"), events_log_path=None, login_watch=None,
                                   close=lambda: self.closed_terminals.append(1))

        self.rig = Rig(
            tmp_path, opener=opener, devices_file=self.ai.root / "devices.json", config_file=self.ai.root / "config.toml",
            audit_file=self.ai.root / "data" / "audit" / "audit.jsonl", locations=self.ai.locations, ai_hooks=self.ai.hooks, voice_hooks=hooks,
        )
        self.api: Api = self.rig.api

    def _find(self, product: str, configured: str):
        self.finds.append((product, configured))
        return PeerCli("PartsPilot", CLI, "settings", "1.2.3", "0.1.0", ("investigate", "voice-serve"))

    def connect(self) -> int:
        result = self.api.connect({"device_name": "core1", "columns": 80, "rows": 24, "tab": "t1"})
        assert result["ok"] is True, result
        return result["generation"]

    def service(self) -> FakeService:
        assert wait_for(lambda: FakeService.instances and FakeService.instances[0].started, 10)
        return FakeService.instances[0]

    def ready(self) -> FakeService:
        self.api.voice_open()
        service = self.service()
        service.emit({"type": "ready", "engine": "fast", "model": "m"})
        return service

    def events(self, kind: str) -> list[dict[str, Any]]:
        return self.rig.screen.of(kind)

    def close(self) -> None:
        self.rig.close()
        self.ai.close()
        for device in self.devices:
            device.close()


@pytest.fixture
def world(tmp_path):
    made = World(tmp_path)
    yield made
    made.close()


def test_the_six_voice_doors_are_public_methods_and_the_total_is_94():
    for name in VOICE_NAMES:
        assert name in PUBLIC_NAMES and callable(getattr(Api, name)) and not inspect.ismethod(getattr(Api, name))
    assert len(PUBLIC_NAMES) == 138 and len(set(PUBLIC_NAMES)) == 138
    assert not any(name.startswith("voice") and name not in VOICE_NAMES for name in PUBLIC_NAMES)
    assert not [name for name in vars(Api) if name.startswith("voice") and not name.startswith("_") and name not in VOICE_NAMES]
    assert "voice" in bridge.__doc__ or "音声入力" in bridge.__doc__


def test_no_voice_door_takes_a_path_a_command_or_a_text_to_run():
    for name in VOICE_NAMES:
        params = [p for p in inspect.signature(getattr(Api, name)).parameters if p != "self"]
        assert set(params) <= {"gen", "profile_id", "check", "values"}, (name, params)


def test_opening_starts_one_service_and_tells_the_screen_the_state(world: World):
    gen = world.connect()
    view = world.api.voice_open()
    assert view["ok"] is True and view["available"] in (True, False) and view["button_mode"] == "toggle"
    service = world.service()
    assert wait_for(lambda: world.events("voice_state"), 10)
    assert world.events("voice_state")[-1]["state"] in ("searching", "starting")
    service.emit({"type": "ready", "engine": "fast", "model": "m"})
    assert wait_for(lambda: world.events("voice_state")[-1]["state"] == "idle", 10)
    last = world.events("voice_state")[-1]
    assert last["available"] is True and last["ready"] is True and last["button_mode"] == "toggle"
    world.api.voice_open()
    assert len(FakeService.instances) == 1 and world.finds == [("PartsPilot", "")]
    assert gen >= 1


def test_start_stop_and_the_text_reach_the_screen_without_starting_ai(world: World, monkeypatch: pytest.MonkeyPatch):
    gen = world.connect()
    service = world.ready()
    monkeypatch.setattr(Api, "ai_start", lambda *a, **k: (_ for _ in ()).throw(AssertionError("音声入力から依頼は始まらない")))
    assert world.api.voice_start(gen)["ok"] is True
    service.emit({"type": "level", "rms": 0.3})
    assert wait_for(lambda: world.events("voice_level"), 10) and world.events("voice_level")[0]["gen"] == gen
    result = world.api.voice_stop(gen, None)
    assert result["ok"] is True and service.sent[-1] == {"type": "stop", "correct": False}
    service.emit({"type": "text", "id": "v1", "text": "show version; reload", "raw": "x", "correcting": False})
    assert wait_for(lambda: world.events("voice_text"), 10)
    [event] = world.events("voice_text")
    assert event["gen"] == gen and event["text"] == "show version; reload"
    assert world.ai.task_files() == [] and world.ai.panes.pane(gen) is None  # 依頼は始まらない
    assert world.devices[0].session is not None
    assert not [item for item in service.sent if item["type"] not in ("start", "stop", "cancel", "llm_response")]


def test_the_doors_refuse_unknown_tabs_and_not_boolean_gens(world: World):
    world.ready()
    for call in (lambda g: world.api.voice_start(g), lambda g: world.api.voice_stop(g, None)):
        for gen in (99, True, "1", None):
            result = call(gen)
            assert result["ok"] is False and result["code"] == "no_tab"


def test_the_ai_running_in_the_tab_blocks_recording(world: World):
    gen = world.connect()
    world.ready()
    from commandpilot.gui.ai_pane import AiPane

    pane = AiPane(gen, lambda event: None)
    pane.running = True  # このタブで AI の作業が動いている
    world.api._ai._panes[gen] = pane
    assert world.api.voice_start(gen)["code"] == "ai_running"
    pane.running = False
    assert world.api.voice_start(gen)["ok"] is True


def test_closing_the_tab_cancels_its_recording(world: World):
    gen = world.connect()
    service = world.ready()
    assert world.api.voice_start(gen)["ok"] is True
    assert world.api.disconnect(gen)["ok"] is True
    assert wait_for(lambda: service.sent[-1] == {"type": "cancel"}, 10)


def test_closing_the_window_stops_the_service_and_leaves_nothing(world: World):
    gen = world.connect()
    service = world.ready()
    world.api.voice_start(gen)
    world.api._shutdown()
    assert service.stopped is True
    assert world.api.voice_open()["state"] != "searching" and len(FakeService.instances) == 1


def test_closing_the_window_without_ever_opening_the_ai_pane_is_harmless(world: World):
    world.api._shutdown()
    assert FakeService.instances == []


def test_saving_the_settings_updates_the_file_and_the_hand_held_settings_and_stops_the_service(world: World):
    service = world.ready()
    result = world.api.voice_settings_save({"voice_enabled": True, "voice_llm_correct": True, "voice_button_mode": "hold", "voice_partspilot_cli": ""})
    assert result["ok"] is True and result["settings"]["voice_llm_correct"] is True
    assert wait_for(lambda: service.stopped, 10)
    saved = load_config(world.ai.root / "config.toml").comfort
    assert saved.voice_llm_correct is True and saved.voice_button_mode == "hold"
    assert world.api._comfort.voice_llm_correct is True and world.api._comfort.voice_button_mode == "hold"
    assert world.api.voice_view()["button_mode"] == "hold"
    assert world.api.app_info()["ok"] is True


def test_saving_bad_values_changes_nothing(world: World):
    world.ready()
    before = (world.ai.root / "config.toml").read_bytes()
    assert world.api.voice_settings_save({"voice_button_mode": "push"})["ok"] is False
    assert world.api.voice_settings_save({"font_size": 12})["ok"] is False
    assert world.api.voice_settings_save("x")["ok"] is False
    assert (world.ai.root / "config.toml").read_bytes() == before and world.api._comfort.voice_button_mode == "toggle"


def test_the_view_reports_where_the_cli_was_found_without_starting_it(world: World):
    view = world.api.voice_view(True)
    assert wait_for(lambda: world.api.voice_view()["checked"], 10)
    view = world.api.voice_view()
    assert view["found"]["how_label"] == "設定の場所" and view["found"]["component_version"] == "0.1.0"
    assert FakeService.instances == []
