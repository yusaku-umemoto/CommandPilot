"""バグ調査で見つかった、画面と Python のつなぎ（gui/bridge.py・launch.py・notifier.py・config_transfer.py・device_import.py）の穴の回帰テスト。
画面は開かない。接続は偽の端末を直接置く。値はすべて架空。"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from commandpilot.gui import bridge as bridge_mod
from commandpilot.gui import launch
from commandpilot.gui.bridge import MAX_APP_PANES, MAX_PLANS, Api, _Live
from commandpilot.gui.config_transfer import ConfigTransfer
from commandpilot.gui.device_import import MAX_TABLE_BYTES, DeviceImport
from commandpilot.gui.notifier import RECEIVER, ScreenNotifier
from commandpilot.safety.transfer.common import TransferPaths
from tests.gui.helpers import Rig, wait_for


@pytest.fixture
def make(tmp_path: Path):
    made: list[Rig] = []

    def build(**options) -> Rig:
        r = Rig(tmp_path / f"r{len(made)}", **options)
        made.append(r)
        return r

    yield build
    for r in made:
        r.close()


class FakeLog:
    def __init__(self, directory: Path, state: str = "paused") -> None:
        self.directory = directory
        self.state = state
        self.switched: list[tuple[str, Path]] = []

    def switch_files(self, name: str, directory: Path, **settings: Any) -> None:
        self.switched.append((name, directory))
        self.directory = directory
        self.state = "recording"


def put_live(r: Rig, gen: int, *, kind: str = "ssh", log_dir: Path | None = None) -> SimpleNamespace:
    """偽の開いた端末を、その番号の接続として置く。"""
    opened = SimpleNamespace(info=SimpleNamespace(kind=kind), log=FakeLog(log_dir or r.log_directory), raw_log_path=None,
                             events_log_path=None, closed=False)
    opened.close = lambda: setattr(opened, "closed", True)
    with r.api._lock:
        r.api._live[gen] = _Live(gen, kind, f"tab{gen}", (), opened=opened)  # type: ignore[arg-type]
    return opened


# ---- 1. シリアルの速度の自動検出 ----


def test_serial_probe_refuses_while_a_serial_tab_is_open_instead_of_failing(make):
    r = make()
    put_live(r, 3, kind="serial")
    result = r.api.serial_probe_speed("/dev/ttyFAKE0")
    assert result["ok"] is False and result["code"] == "serial_in_use"


def test_serial_probe_goes_on_to_look_for_the_port_when_no_serial_tab_is_open(make, monkeypatch):
    from commandpilot.terminal import link
    from commandpilot.terminal.errors import Unreachable

    def missing(port: str):
        raise Unreachable("serial_device_not_found", "ポートが見つかりません（架空）")

    monkeypatch.setattr(link, "resolve_serial_device", missing)
    r = make()
    put_live(r, 3, kind="ssh")
    assert r.api.serial_probe_speed("/dev/ttyFAKE0")["code"] == "serial_not_found"


# ---- 2. 閉じるときは AI の作業の終わりを待つ ----


def test_shutdown_waits_for_the_ai_work_after_cancelling_and_only_runs_once(make):
    r = make()
    calls: list[tuple[str, Any]] = []
    r.api._ai.cancel_all = lambda reason="closing": calls.append(("cancel_all", reason))  # type: ignore[method-assign]
    r.api._ai.join_all = lambda timeout: calls.append(("join_all", timeout))  # type: ignore[method-assign]
    opened = put_live(r, 4)
    r.api._shutdown()
    assert calls[:2] == [("cancel_all", "closing"), ("join_all", bridge_mod.SHUTDOWN_AI_WAIT_SECONDS)]
    assert opened.closed is True and r.api._wait_shutdown(0) is True
    r.api._shutdown()  # 2回目は待つだけ
    assert [name for name, _ in calls].count("join_all") == 1


def test_finish_after_close_runs_the_cleanup_when_the_closing_event_was_skipped(make):
    r = make()
    assert r.api._wait_shutdown(0) is False
    assert launch.finish_after_close(r.api, wait=10) is True
    assert r.api._wait_shutdown(0) is True


def test_finish_after_close_gives_up_after_the_limit():
    gate = threading.Event()

    class Stuck:
        def _shutdown(self) -> None:
            gate.wait(5)

        def _wait_shutdown(self, timeout: float) -> bool:
            return False

    assert launch.finish_after_close(Stuck(), wait=0.1) is False  # type: ignore[arg-type]
    gate.set()


# ---- 3. 閉じた接続の AI の欄は、止まってから捨てる ----


class FakePane:
    def __init__(self) -> None:
        self.running = True
        self.reserved = False
        self.thread = None
        self.task_id = "T20261209-100000-ab12"
        self.report_text = ""
        self.cancelled: list[str] = []

    def cancel(self, reason: str = "cancelled") -> None:
        self.cancelled.append(reason)


def test_a_closed_connection_pane_is_forgotten_only_after_its_work_stops(make, tmp_path: Path):
    saved = tmp_path / "report.txt"
    r = make(text_saver=lambda name: str(saved))
    pane = FakePane()
    forgotten: list[int] = []
    r.api._ai.pane = lambda gen: pane if gen == 5 and 5 not in forgotten else None  # type: ignore[method-assign]
    r.api._ai.forget = forgotten.append  # type: ignore[method-assign]
    put_live(r, 5)
    r.api._close_live(5)
    threading.Event().wait(0.3)
    assert forgotten == [] and pane.cancelled == ["closed"]  # 取り消すが、動いている間は捨てない
    pane.report_text = "報告（架空）"
    pane.running = False
    assert wait_for(lambda: forgotten == [5], 5)
    result = r.api.ai_report_export(5)  # 捨てた後も、報告の書き出しはできる
    assert result["ok"] is True and saved.read_text("utf-8") == "報告（架空）\n"


# ---- 7. ログの切り替えの名前と保存先 ----


@pytest.mark.parametrize("name", ["../up", "a/b", "a\\b", "   ", "x\x07y", "x" * 300])
def test_log_switch_refuses_a_bad_name(make, name):
    r = make()
    put_live(r, 6)
    result = r.api.log_switch(6, name, "")
    assert result["ok"] is False and result["code"] == "invalid_input"


def test_log_switch_accepts_only_the_current_the_configured_or_a_chosen_folder(make, tmp_path: Path):
    chosen = tmp_path / "chosen-place"
    r = make(folder_chooser=lambda start: str(chosen))
    opened = put_live(r, 7, log_dir=tmp_path / "current")
    assert r.api.log_switch(7, "x", str(tmp_path / "typed"))["code"] == "invalid_input"  # 打った好きな場所は断る
    assert opened.log.switched == []
    assert r.api.log_switch(7, "a", str(r.log_directory))["ok"] is True  # 設定の置き場所
    opened.log.state = "paused"
    assert r.api.log_choose_folder(7)["directory"] == str(chosen)
    assert r.api.log_switch(7, "b", str(chosen))["ok"] is True  # ［参照］で選んだ場所
    opened.log.state = "paused"
    assert r.api.log_switch(7, "c", "")["ok"] is True  # 今の置き場所
    assert [name for name, _ in opened.log.switched] == ["a", "b", "c"]


# ---- 8. 形の確かめ ----


def test_connect_with_a_non_dict_is_refused_without_an_exception(make):
    r = make()
    for bad in (None, "x", [1]):
        assert r.api.connect(bad)["code"] == "invalid_input"  # type: ignore[arg-type]
        assert r.api.accept_and_connect(bad, "p", "f")["code"] == "invalid_input"  # type: ignore[arg-type]
        assert r.api.replace_and_connect(bad, "p", "n")["code"] == "invalid_input"  # type: ignore[arg-type]


def test_display_done_refuses_negative_and_huge_counts(make):
    r = make()
    assert r.api.display_done(-1, 1)["ok"] is False
    assert r.api.display_done(bridge_mod.MAX_DISPLAY_DONE_CHARS + 1, 1)["ok"] is False
    assert r.api.display_done(10, 1)["ok"] is True


def test_log_name_suggest_refuses_a_too_long_wish_before_calling_the_llm(make, tmp_path: Path):
    from commandpilot.settings.paths import Locations

    r = make(locations=Locations(tmp_path / "s", tmp_path / "s" / "config.toml", tmp_path / "d"))
    result = r.api.log_name_suggest("あ" * (bridge_mod.MAX_LOG_NAME_WISH_CHARS + 1))
    assert result["ok"] is False and result["code"] == "invalid_input"
    assert r.api.log_name_suggest(None)["code"] == "invalid_input"  # type: ignore[arg-type]


# ---- 11. 上限と掃除 ----


def test_dropping_old_plans_also_drops_their_always_marks_and_hooks(make):
    r = make()
    with r.api._lock:
        for index in range(MAX_PLANS + 2):
            token = f"t{index}"
            r.api._plans[token] = object()  # type: ignore[assignment]
            r.api._always_tokens[token] = (1, "q")
            r.api._plan_hooks[token] = lambda result: None
        r.api._drop_old_plans()
        assert len(r.api._plans) == MAX_PLANS
        assert set(r.api._always_tokens) <= set(r.api._plans) and set(r.api._plan_hooks) <= set(r.api._plans)


def test_app_pane_numbers_are_capped(make):
    r = make()
    r.api._ai.app_options = lambda: {"ok": True}  # type: ignore[method-assign]
    for _ in range(MAX_APP_PANES + 10):
        assert r.api.ai_app_options(0)["ok"] is True
    assert len(r.api._app_panes) <= MAX_APP_PANES


def test_the_notifier_forgets_the_character_count_of_a_closed_connection():
    sent: list[str] = []
    notifier = ScreenNotifier(sent.append, flush_seconds=0.005)
    notifier.start()
    notifier.output("abc", 1)
    notifier.event({"type": "mark"})
    notifier.forget(1)
    notifier.output("de", 1)
    notifier.stop()
    outputs = [json.loads(s[len(RECEIVER) + 1:-1]) for s in sent]
    ends = [item["end"] for item in outputs if item["type"] == "output"]
    assert ends == [3, 2]  # 捨てた後は、数え直す（数えを持ち続けない）


# ---- 12. 凍結した版では開発者の道具を開かない ----


def test_the_debug_flag_is_ignored_in_the_frozen_app():
    environ = {launch.DEBUG_ENV: "1"}
    assert launch.debug_enabled(environ, frozen=False) is True
    assert launch.debug_enabled(environ, frozen=True) is False
    assert launch.debug_enabled({}, frozen=False) is False


# ---- 5. 設定の書き出しの保存先 ----


def _transfer(tmp_path: Path, chooser=None) -> ConfigTransfer:
    settings, data = tmp_path / "settings", tmp_path / "data"
    paths = TransferPaths(settings / "config.toml", settings / "devices.json", settings / "credentials.toml", settings / "commands.toml",
                          data / "known_hosts.json", data / "audit" / "audit.jsonl", settings / "backup")
    return ConfigTransfer(paths, None, file_chooser=chooser)


def test_save_targets_in_hidden_places_or_the_settings_folders_are_refused(tmp_path: Path):
    transfer = _transfer(tmp_path)
    assert transfer.check_save_target(tmp_path / ".hidden" / "x.cpconf", False)["code"] == "invalid_place"
    assert transfer.check_save_target(tmp_path / ".x.cpconf", False)["code"] == "invalid_place"
    assert transfer.check_save_target(tmp_path / "settings" / "out.cpconf", False)["code"] == "invalid_place"
    assert transfer.check_save_target(tmp_path / "data" / "audit" / "out", False)["code"] == "invalid_place"
    assert transfer.check_save_target(tmp_path / "exports" / "out.cpconf", False) is None


def test_overwriting_needs_the_file_to_be_chosen_in_the_save_dialog(tmp_path: Path):
    existing = tmp_path / "old.cpconf"
    existing.write_text("先にあった（架空）", encoding="utf-8")
    transfer = _transfer(tmp_path, chooser=lambda mode, current: str(tmp_path / "old"))
    assert transfer.check_save_target(existing, True)["code"] == "overwrite_not_chosen"
    assert transfer.choose_file("save", "")["ok"] is True  # 窓で選んだ（拡張子は足して比べる）
    assert transfer.check_save_target(existing, True) is None


def test_import_preview_reads_only_cpconf_unless_chosen_in_the_open_dialog(tmp_path: Path):
    secret = tmp_path / "id_fake"
    secret.write_text("架空の中身", encoding="utf-8")
    transfer = _transfer(tmp_path, chooser=lambda mode, current: str(secret))
    assert transfer._check_open_source(secret)["code"] == "invalid_file"
    transfer.choose_file("open", "")
    assert transfer._check_open_source(secret) is None


# ---- 6. 機器一覧の取り込みで読むファイル ----


def _importer(tmp_path: Path, chooser=None) -> DeviceImport:
    return DeviceImport(devices_file=tmp_path / "devices.json", credentials_file=None, defaults=lambda: {"ok": False},
                        table_chooser=chooser, edit_devices=lambda operate: {"ok": False})


def test_device_import_refuses_files_that_are_not_tables(tmp_path: Path):
    secret = tmp_path / "id_fake"
    secret.write_text("name\thost\nx\t192.0.2.1\n", encoding="utf-8")
    result = _importer(tmp_path).preview({"file": str(secret)})
    assert result["ok"] is False and result["code"] == "table_error" and "192.0.2.1" not in json.dumps(result, ensure_ascii=False)


def test_device_import_refuses_a_folder_and_a_too_large_file(tmp_path: Path):
    folder = tmp_path / "folder.csv"
    folder.mkdir()
    assert _importer(tmp_path).preview({"file": str(folder)})["code"] == "table_error"
    large = tmp_path / "large.csv"
    with large.open("wb") as handle:
        handle.truncate(MAX_TABLE_BYTES + 1)
    result = _importer(tmp_path).preview({"file": str(large)})
    assert result["code"] == "table_error" and "大きすぎ" in result["message"]


def test_device_import_reads_another_extension_when_chosen_in_the_dialog(tmp_path: Path):
    odd = tmp_path / "list.txt"
    odd.write_text("x", encoding="utf-8")
    importer = _importer(tmp_path, chooser=lambda current: str(odd))
    assert importer._source_problem(odd) is not None
    importer.choose_file("")
    assert importer._source_problem(odd) is None


def test_api_is_still_importable_and_public_names_unchanged():
    assert sorted(name for name in dir(Api) if not name.startswith("_")) == sorted(bridge_mod.PUBLIC_NAMES)
