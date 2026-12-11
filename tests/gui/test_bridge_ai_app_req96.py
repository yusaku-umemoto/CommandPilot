"""ブリッジの AI の操作の口（REQ-96。gui/bridge.py の ``ai_app_*``・``app_request``）：口は3つ増えるだけで承認の口は ``ai_answer`` のまま・欄の番号を振る・
``ai_answer`` と ``ai_stop`` が欄の番号も受ける・接続の呼び出しに付いた頼みの印は接続の設定に渡さず結果だけを答える・ログの切り替えは今の口をそのまま通り、失敗しても記録が続く。

機器は偽の端末か偽の Telnet サーバー（127.0.0.1）、LLM は偽の接続、画面は偽の「画面への知らせ」だけを使う（窓は開かない）。値はすべて架空。
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from commandpilot.gui.bridge import PUBLIC_NAMES, Api
from commandpilot.settings.devices.model import DeviceList
from tests.flows.investigate_support import Brain
from tests.gui.ai_support import make_ai_rig
from tests.gui.app_support import act, app_device_list, device_numbers, reply, tab_numbers
from tests.gui.helpers import Rig, wait_for
from tests.safety.gate.fake_device import FakeDevice
from tests.safety.gate.support import make_device
from tests.terminal.test_session_open import FakeTelnetServer

NEW_DOORS = ("ai_app_options", "ai_app_start", "ai_app_forget")


class World:
    """偽の端末（opener）の Api と、アプリの操作を使える偽の LLM。"""

    def __init__(self, tmp_path: Path, *, brain: Brain | None = None, device_list: DeviceList | None = None, opener=None) -> None:
        self.ai = make_ai_rig(tmp_path, brain=brain, device_list=device_list if device_list is not None else app_device_list())
        self.devices: list[FakeDevice] = []

        def fake_opener(target, *, attach=None, device_name="", **kw):  # noqa: ANN001, ANN003, ANN202
            device = FakeDevice(prompt="core-sw01# ", kind="telnet")
            device.gate_link.close()
            self.devices.append(device)
            if attach is not None:
                attach(device.session)
            return SimpleNamespace(session=device.session, screen=device.screen, log=device.log, device=device,
                                   info=SimpleNamespace(kind="telnet", device_name=device_name, host="192.0.2.11"),
                                   raw_log_path=Path("/tmp/log.raw.log"), events_log_path=None, login_watch=None, close=lambda: None)

        extra = {"opener": opener if opener is not None else fake_opener}
        self.rig = Rig(tmp_path, devices_file=self.ai.root / "devices.json", config_file=self.ai.root / "config.toml",
                       audit_file=self.ai.root / "data" / "audit" / "audit.jsonl", locations=self.ai.locations, ai_hooks=self.ai.hooks, **extra)
        self.api: Api = self.rig.api

    def connect(self, name: str = "core-sw01", **more) -> dict:
        return self.api.connect({"device_name": name, "columns": 80, "rows": 24, "tab": "t1", **more})

    def events(self, kind: str) -> list[dict]:
        return self.rig.screen.of(kind)

    def wait_event(self, kind: str, count: int = 1, timeout: float = 10.0) -> list[dict]:
        assert wait_for(lambda: len(self.events(kind)) >= count, timeout), (kind, [e["type"] for e in self.rig.screen.events][-12:])
        return self.events(kind)

    def lines(self) -> list[str]:
        return [e["text"] for e in self.events("ai_app_line")]

    def close(self) -> None:
        self.rig.close()
        self.ai.close()
        for device in self.devices:
            device.close()


@pytest.fixture
def world(tmp_path):
    made: list[World] = []

    def make(**options):
        item = World(tmp_path / f"w{len(made)}", **options)
        made.append(item)
        return item

    yield make
    for item in made:
        item.close()


# ---- 口の形 ----


def test_the_three_new_doors_are_public_and_the_approval_door_is_still_only_ai_answer():
    for name in NEW_DOORS:
        assert name in PUBLIC_NAMES and callable(getattr(Api, name)) and inspect.ismethod(getattr(Api, name)) is False
    assert len(PUBLIC_NAMES) == 138 and len(set(PUBLIC_NAMES)) == 138  # 133 + 3 + ai_app_undo（REQ-97）
    assert "ai_answer" in PUBLIC_NAMES and not [name for name in PUBLIC_NAMES if name.startswith("ai_app") and ("answer" in name or "approv" in name)]  # 承認を受ける口は ai_answer のまま
    assert not [name for name in PUBLIC_NAMES if name.startswith("ai_app_") and name not in (*NEW_DOORS, "ai_app_undo")]  # 接続の答え専用の新しい口は無い（REQ-97 の ai_app_undo は元に戻すだけ）


def test_the_new_doors_take_no_path_no_url_and_no_credentials():
    for name in NEW_DOORS:
        params = set(inspect.signature(getattr(Api, name)).parameters) - {"self"}
        assert params <= {"pane_id", "ask", "profile_id"}, (name, params)


# ---- 欄の番号 ----


def test_the_pane_number_is_given_from_the_same_counter_as_the_connection_numbers_so_they_never_overlap(world):
    w = world()
    first = w.api.ai_app_options(0)
    assert first["ok"] is True and first["pane"] >= 1 and first["default_id"] == "default" and first["choices"] and first["destination"] != ""
    assert w.api.ai_app_options(first["pane"])["pane"] == first["pane"]  # 渡した番号は、振ったものだけ受ける
    gen = w.connect()["generation"]
    second = w.api.ai_app_options(0)
    assert len({first["pane"], gen, second["pane"]}) == 3  # 接続の通し番号と欄の番号は重ならない
    assert w.api.ai_app_options(9999)["code"] == "no_tab"
    assert w.api.ai_app_options(True)["ok"] is False and w.api.ai_app_options("1")["ok"] is False  # type: ignore[arg-type]


def test_an_unknown_pane_number_is_refused_by_start_and_forgetting_it_is_harmless(world):
    w = world()
    assert w.api.ai_app_start(777, "つないで", "default")["code"] == "no_tab"
    assert w.api.ai_app_forget(777) == {"ok": True, "forgot": False}
    pane = w.api.ai_app_options(0)["pane"]
    assert w.api.ai_app_forget(pane) == {"ok": True, "forgot": True}
    assert w.api.ai_app_start(pane, "つないで", "default")["code"] == "no_tab"  # 捨てた番号は使えない


def test_start_stop_and_answer_accept_the_pane_number_and_the_list_answers_through_ai_answer(world):
    brain = Brain()
    brain.respond["app_action"] = lambda prompt: reply(actions=[act("connect", devices=[device_numbers(prompt)["core-sw01"], device_numbers(prompt)["core-sw02"]], count="one")])
    w = world(brain=brain)
    pane = w.api.ai_app_options(0)["pane"]
    started = w.api.ai_app_start(pane, "コアスイッチにつないで", "default")
    assert started["ok"] is True and started["app"] is True
    card = [e for e in w.wait_event("ai_ask") if e["kind"] == "connect_pick"][-1]
    assert card["gen"] == pane  # 知らせの宛先は欄の番号
    assert w.api.ai_answer(pane, "stale-id", [{"device": 1}])["code"] == "stale_question"
    assert w.api.ai_answer(pane, card["id"], "approve", "x" * 64)["code"] == "bad_answer"  # 承認の答えは使えない
    assert w.api.ai_stop(pane) == {"ok": True}
    w.wait_event("ai_app_finished")
    assert w.api.ai_stop(pane)["code"] == "not_running"
    assert w.api.ai_answer(4242, "x", "cancel")["code"] == "not_connected"  # 番号が欄にも接続にも無い


def test_the_unconnected_tab_with_a_second_request_while_busy_is_refused(world):
    brain = Brain()
    brain.respond["app_action"] = lambda prompt: reply(actions=[act("connect", devices=[device_numbers(prompt)["core-sw01"], device_numbers(prompt)["core-sw02"]], count="one")])
    w = world(brain=brain)
    pane = w.api.ai_app_options(0)["pane"]
    w.api.ai_app_start(pane, "コアスイッチにつないで", "default")
    w.wait_event("ai_ask")
    assert w.api.ai_app_start(pane, "もう一度", "default")["code"] == "already_running"
    w.api.ai_stop(pane)
    w.wait_event("ai_app_finished")


# ---- 接続の呼び出しに付いた頼みの印 ----


def test_the_app_request_mark_is_answered_with_the_result_and_never_passed_into_the_connection_settings(world):
    seen: list[dict] = []

    def opener(target, *, attach=None, device_name="", **kw):  # noqa: ANN001, ANN003, ANN202
        seen.append({"target": target, "device_name": device_name, **kw})
        device = FakeDevice(prompt="core-sw01# ", kind="telnet")
        device.gate_link.close()
        w.devices.append(device)
        if attach is not None:
            attach(device.session)
        return SimpleNamespace(session=device.session, screen=device.screen, log=device.log, device=device,
                               info=SimpleNamespace(kind="telnet", device_name=device_name, host="192.0.2.11"),
                               raw_log_path=Path("/tmp/log.raw.log"), events_log_path=None, login_watch=None, close=lambda: None)

    brain = Brain()
    brain.respond["app_action"] = lambda prompt: reply(actions=[act("connect", devices=[device_numbers(prompt)["core-sw01"]], count="one")])
    w = world(brain=brain, opener=opener)
    pane = w.api.ai_app_options(0)["pane"]
    w.api.ai_app_start(pane, "core-sw01 につないで", "default")
    do = [e for e in w.wait_event("ai_app_do") if e["op"] == "connect"][-1]
    assert do["name"] == "core-sw01" and do["id"] and do["origin"] == pane
    result = w.connect("core-sw01", app_request=do["id"])  # 画面が、頼みの印つきで接続を呼ぶ
    assert result["ok"] is True
    w.wait_event("ai_app_finished")
    assert w.lines() == ["core-sw01 に接続しました"]
    assert all("app_request" not in item and do["id"] not in repr(item["target"]) for item in seen)  # 印は接続の設定に渡らない
    assert w.api._ai.app.claim(do["id"]) is None  # 1回だけ使える


def test_a_failed_connection_with_the_mark_is_told_with_the_reason_and_a_wrong_mark_is_ignored(world):
    def opener(target, **kw):  # noqa: ANN001, ANN003, ANN202


        raise OSError("down")

    brain = Brain()
    brain.respond["app_action"] = lambda prompt: reply(actions=[act("connect", devices=[device_numbers(prompt)["core-sw01"]], count="one")])
    w = world(brain=brain, opener=opener)
    pane = w.api.ai_app_options(0)["pane"]
    w.api.ai_app_start(pane, "core-sw01 につないで", "default")
    do = [e for e in w.wait_event("ai_app_do") if e["op"] == "connect"][-1]
    assert w.connect("core-sw01", app_request="forged-mark")["ok"] is False  # 知らない印は答えにならない（待っている頼みはそのまま）
    assert not w.events("ai_app_finished")
    assert w.connect("core-sw01", app_request=do["id"])["ok"] is False
    w.wait_event("ai_app_finished")
    assert w.lines()[0].startswith("core-sw01 に接続できませんでした：")


# ---- 接続中のタブから（ai_start） ----


def test_ai_start_on_a_connected_tab_goes_to_the_app_flow_only_with_the_words_and_then_the_refresh_of_the_in_use_mark_still_works(world):
    brain = Brain()
    brain.respond["app_action"] = lambda prompt: reply(actions=[act("switch_tab", tab=tab_numbers(prompt)["core-sw01"])])
    w = world(brain=brain)
    gen = w.connect()["generation"]
    result = w.api.ai_start(gen, "core-sw01 のタブに切り替えて", "default")
    assert result["ok"] is True and result["app"] is True
    w.wait_event("ai_app_finished")
    assert [e["op"] for e in w.events("ai_app_do")] == ["switch_tab"] and w.events("ai_app_do")[0]["gen"] == gen
    assert w.lines() == ["core-sw01 のタブに切り替えました"]


def test_the_connected_tab_door_for_attachments_and_the_conversation_do_not_see_the_app_request(world):
    w = world()
    gen = w.connect()["generation"]
    pane = w.api._ai.pane(gen)
    assert pane is None or not pane.running
    assert w.api.ai_conversations(gen)["ok"] is True  # 会話の一覧は今までどおり（アプリの操作は会話の作業記録に入らない）


# ---- ログ（本物の端末ログ・偽の Telnet サーバー）----


class LogWorld(World):
    def __init__(self, tmp_path: Path, server: FakeTelnetServer, brain: Brain) -> None:
        devices = app_device_list()
        devices.devices[:] = [make_device("core-sw01", ("東京", "本社"), host="127.0.0.1", kind="telnet", port=server.port, platform="cisco-ios")]
        super().__init__(tmp_path, brain=brain, device_list=devices, opener=None)

    # opener=None は偽の端末になるので、本物の open_terminal に戻す
    def real(self) -> None:
        from commandpilot.terminal.open_terminal import open_terminal

        self.api._opener = open_terminal


@pytest.fixture
def log_world(tmp_path):
    made: list[tuple[LogWorld, FakeTelnetServer]] = []

    def make(action: dict, **extra):
        server = FakeTelnetServer()
        brain = Brain()
        brain.respond["app_action"] = lambda prompt: reply(actions=[action])
        item = LogWorld(tmp_path / f"l{len(made)}", server, brain)
        item.real()
        made.append((item, server))
        gen = item.connect()
        assert gen["ok"] is True, gen
        return item, server, gen["generation"]

    yield make
    for item, server in made:
        item.close()
        server.close()


def run_log_request(w: World, gen: int, ask: str = "ログを切り替えて") -> list[str]:
    result = w.api.ai_start(gen, ask, "default")
    assert result["ok"] is True and result["app"] is True, result
    w.wait_event("ai_app_finished")
    return w.lines()


def opened_log(w: World, gen: int):  # noqa: ANN201
    return w.api._live_of(gen).opened.log


def test_log_switch_with_the_current_form_pauses_switches_and_the_recording_goes_on_in_the_new_file(log_world):
    w, server, gen = log_world(act("log_switch"))
    before = opened_log(w, gen).directory
    lines = run_log_request(w, gen)
    assert len(lines) == 1 and lines[0].startswith("core-sw01 の端末ログを切り替えました（") and lines[0].endswith(".log）")
    assert opened_log(w, gen).state == "recording" and opened_log(w, gen).directory == before  # 保存先を省くと今の場所
    w.api.send_input(gen, "after\r")
    assert wait_for(lambda: bytes(server.received) == b"after\r")


def test_log_switch_with_a_name_and_a_place_creates_the_files_there(log_world, tmp_path):
    place = tmp_path / "elsewhere"
    w, _server, gen = log_world(act("log_switch", name="after_ai", directory=str(place)))
    lines = run_log_request(w, gen, f"ログを after_ai で {place} に切り替えて")  # 保存先は依頼の文に書いた道だけ使う
    assert lines == ["core-sw01 の端末ログを切り替えました（after_ai.log）"]
    assert (place / "after_ai.log").exists() and opened_log(w, gen).directory == place


@pytest.mark.parametrize("action, reason", [
    (act("log_switch", name="CON"), "使えない名前"),                                          # 使えない名前
    (act("log_switch", directory="relative/place"), "絶対パス"),                               # 絶対パスでない保存先
])
def test_log_switch_that_fails_resumes_the_recording_in_the_original_file(log_world, action, reason):
    w, server, gen = log_world(action)
    old = opened_log(w, gen).directory
    lines = run_log_request(w, gen, "ログを relative/place に切り替えて")  # 保存先は依頼の文に書いた道だけ使う
    assert lines[0] == "core-sw01：元のファイルで記録を再開しました" and reason in lines[1]
    assert opened_log(w, gen).state == "recording" and opened_log(w, gen).directory == old
    w.api.send_input(gen, "still\r")
    assert wait_for(lambda: bytes(server.received) == b"still\r")  # 失敗しても記録が続く（打ったものは今のファイルへ）


def test_log_switch_to_a_place_that_cannot_be_written_resumes_the_recording(log_world, tmp_path):
    blocker = tmp_path / "afile"
    blocker.write_text("x", encoding="utf-8")
    w, _server, gen = log_world(act("log_switch", name="x", directory=str(blocker / "sub")))  # ファイルの下は作れない
    lines = run_log_request(w, gen, f"ログを {blocker / 'sub'} に切り替えて")
    assert lines[0] == "core-sw01：元のファイルで記録を再開しました"
    assert opened_log(w, gen).state == "recording"


def test_log_switch_that_fails_and_cannot_resume_shows_clearly_that_the_recording_is_stopped(log_world, monkeypatch):
    w, _server, gen = log_world(act("log_switch", name="CON"))
    real = w.api.log_resume
    monkeypatch.setattr(w.api._ai.app._host, "log_resume", lambda g: {"ok": False, "code": "log_error", "message": "端末ログを再開できませんでした"})
    lines = run_log_request(w, gen)
    assert any("記録が止まっています" in line for line in lines)
    assert [e for e in w.events("ai_app_line") if e["level"] == "error" and "記録が止まっています" in e["text"]]
    assert opened_log(w, gen).state == "paused"
    real(gen)  # 後始末（人がログの［再開］を押す）


def test_log_pause_show_and_the_folder_go_through_the_buttons_doors(log_world):
    w, _server, gen = log_world(act("log_pause"))
    assert run_log_request(w, gen, "ログを一時停止して") == ["core-sw01 の端末ログを一時停止しました"]
    assert opened_log(w, gen).state == "paused"
    w.api.log_resume(gen)


def test_the_audit_log_line_of_the_log_operation_has_the_request_and_no_secret(log_world):
    w, _server, gen = log_world(act("log_pause"))
    run_log_request(w, gen, "ログを一時停止して")
    rows = [json.loads(line) for line in (w.ai.root / "data" / "audit" / "audit.jsonl").read_text("utf-8").splitlines()]
    mine = [row for row in rows if row["kind"] == "ai_app_action"]
    assert [(r["payload"]["op"], r["payload"]["category"], r["payload"]["phase"]) for r in mine] == [("log_pause", "A", "before")]
    assert mine[0]["payload"]["request"] == "ログを一時停止して"
    w.api.log_resume(gen)
