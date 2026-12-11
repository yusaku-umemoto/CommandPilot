"""バグ調査で見つかった音声入力の穴の回帰テスト（gui/voice.py）。偽の音声入力の子プロセスと偽の LLM だけを使う。値はすべて架空。"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from commandpilot.gui import voice as voice_mod
from commandpilot.gui.ai_pane import HistoryEntry
from commandpilot.pilot_call.peer import PeerCli
from tests.gui.test_voice_input import FakeService, FakeTarget, Rig, drive_correction, llm_on
from tests.terminal.fakes import wait_until


@pytest.fixture
def rig(tmp_path):
    made = Rig(tmp_path)
    yield made
    made.close()


def _executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    path.chmod(0o755)
    return path


# ---- CLI の場所の設定は、PartsPilot の CLI だけを受ける ----


def test_saving_a_cli_path_with_another_name_is_refused_and_nothing_is_written(rig: Rig, tmp_path: Path):
    other = _executable(tmp_path / "bin" / "evil-tool")
    result = rig.hub.settings_save({"voice_partspilot_cli": str(other)})
    assert result["ok"] is False and result["code"] == "invalid_input"
    assert not rig.config_file.exists() or "evil-tool" not in rig.config_file.read_text("utf-8")


def test_a_cli_path_that_is_missing_or_not_runnable_is_refused(rig: Rig, tmp_path: Path):
    assert rig.hub.settings_save({"voice_partspilot_cli": str(tmp_path / "none" / "partspilot-cli")})["ok"] is False
    plain = tmp_path / "plain" / "partspilot-cli"
    plain.parent.mkdir()
    plain.write_text("not runnable", encoding="utf-8")
    plain.chmod(0o644)
    assert rig.hub.settings_save({"voice_partspilot_cli": str(plain)})["ok"] is False
    folder = tmp_path / "dir" / "partspilot-cli"
    folder.mkdir(parents=True)
    assert rig.hub.settings_save({"voice_partspilot_cli": str(folder)})["ok"] is False


def test_a_link_named_like_the_cli_that_points_to_another_program_is_refused(rig: Rig, tmp_path: Path):
    target = _executable(tmp_path / "real" / "some-shell")
    link = tmp_path / "link" / "partspilot-cli"
    link.parent.mkdir()
    link.symlink_to(target)
    assert voice_mod.cli_path_problem(str(link), platform="darwin") is not None
    assert rig.hub.settings_save({"voice_partspilot_cli": str(link)})["ok"] is False


def test_the_real_cli_name_an_app_and_an_empty_value_are_accepted(tmp_path: Path):
    cli = _executable(tmp_path / "ok" / "partspilot-cli")
    assert voice_mod.cli_path_problem(str(cli), platform="darwin") is None
    assert voice_mod.cli_path_problem("", platform="darwin") is None  # 空は自動で探す
    app = tmp_path / "Apps" / "PartsPilot.app"
    _executable(app / "Contents" / "MacOS" / "partspilot-cli")
    assert voice_mod.cli_path_problem(str(app), platform="darwin") is None
    assert voice_mod.cli_path_problem(str(app), platform="win32") is not None  # .app は Mac だけ


# ---- 直しの文脈は、送り先が同じ報告だけ ----


def test_the_context_keeps_the_asks_but_drops_reports_made_for_another_destination_or_with_raw_materials(rig: Rig):
    llm_on(rig)
    rig.targets[1] = FakeTarget(1, None, device_name="core1")
    service = rig.ready()
    rig.panes[1].history = [
        HistoryEntry("user", "依頼1", profile_id="other"),
        HistoryEntry("assistant", "別の送り先の報告", profile_id="other"),
        HistoryEntry("user", "依頼2", profile_id="default"),
        HistoryEntry("assistant", "原文の資料つきの報告", profile_id="default", raw_materials=True),
        HistoryEntry("user", "依頼3", profile_id="default"),
        HistoryEntry("assistant", "同じ送り先の報告", profile_id="default"),
        ("assistant", "印の無い報告"),
    ]
    rig.hub.start(1)
    assert rig.hub.stop(1, "default")["correcting"] is True
    contents = [item["content"] for item in service.sent[-1]["context"]]
    assert contents == ["依頼1", "依頼2", "依頼3", "同じ送り先の報告"]


# ---- 遅れて来た前の発話の知らせ ----


def test_a_late_text_failed_of_a_previous_utterance_does_not_end_the_new_recording(rig: Rig):
    service = rig.ready()
    rig.hub.start(1)
    rig.hub.stop(1, None)
    service.emit({"type": "text", "id": "v1", "text": "一回目", "correcting": False})
    rig.hub.start(1)
    rig.hub.stop(1, None)
    service.emit({"type": "text_failed", "id": "v1", "code": "audio_too_short"})  # 終えた発話の遅れた失敗
    assert rig.state() == "transcribing" and rig.of("voice_failed") == []
    service.emit({"type": "text", "id": "v2", "text": "二回目", "correcting": False})
    assert rig.state() == "idle" and [e["text"] for e in rig.of("voice_text")] == ["一回目", "二回目"]


def test_a_text_failed_with_another_id_is_ignored_while_correcting(rig: Rig):
    service = drive_correction(rig)
    service.emit({"type": "text_failed", "id": "v9", "code": "x", "message": "別"})
    assert rig.state() == "correcting" and rig.of("voice_failed") == []


def test_after_a_cancel_timeout_the_late_text_of_the_cancelled_utterance_does_not_go_into_the_next_recording(rig: Rig):
    service = rig.ready()
    rig.hub.start(1)
    rig.hub.cancel(1)
    rig.wait_state("idle")  # 部品が返さないまま、時間切れで待ちへ戻った（id は分からないまま）
    rig.hub.start(1)
    rig.hub.stop(1, None)
    service.emit({"type": "text", "id": "v1", "text": "取り消した発話", "correcting": False})  # 前の発話の遅れた文字
    assert rig.of("voice_text") == [] and rig.state() == "transcribing"
    service.emit({"type": "text", "id": "v2", "text": "今の発話", "correcting": False})
    assert [e["text"] for e in rig.of("voice_text")] == ["今の発話"] and rig.state() == "idle"


def test_a_text_that_arrives_before_stop_without_the_limit_mark_is_not_used(rig: Rig):
    service = rig.ready()
    rig.hub.start(1)
    service.emit({"type": "text", "id": "v7", "text": "止める前の文字", "correcting": False})
    assert rig.state() == "recording" and rig.of("voice_text") == []
    service.emit({"type": "text", "id": "v8", "text": "上限で止まった", "correcting": False, "limit": True})
    assert rig.state() == "idle" and [e["text"] for e in rig.of("voice_text")] == ["上限で止まった"]


# ---- 文字にしている・直している間の時間切れ ----


def test_transcribing_times_out_and_returns_to_idle(rig: Rig):
    rig.hooks.transcribe_wait = 0.2
    rig.ready()
    rig.hub.start(1)
    rig.hub.stop(1, None)
    rig.wait_state("idle")
    assert rig.of("voice_failed")[-1]["code"] == "timeout"
    assert rig.hub.start(1)["ok"] is True


def test_correcting_times_out_and_returns_to_idle(rig: Rig):
    rig.hooks.correct_wait = 0.2
    drive_correction(rig)
    rig.wait_state("idle")
    assert rig.of("voice_failed")[-1]["code"] == "timeout"


# ---- 起こしている間に設定を保存・閉じても、子プロセスを残さない ----


def test_saving_the_settings_while_searching_does_not_start_a_service_with_the_old_settings(rig: Rig):
    entered, release = threading.Event(), threading.Event()
    peer = PeerCli("PartsPilot", Path("/opt/fake/partspilot-cli"), "settings", "1.2.3", "0.1.0", ("voice-serve",))

    def slow_find(product: str, configured: str):
        entered.set()
        release.wait(10)
        return peer

    rig.hooks.find = slow_find
    rig.hub.open()
    assert entered.wait(10)
    assert rig.hub.settings_save({"voice_button_mode": "hold"})["ok"] is True  # 探している間に保存
    release.set()
    assert wait_until(lambda: rig.state() == "initial", 10)
    threading.Event().wait(0.2)
    assert FakeService.instances == []  # 古い設定で起こさない


def test_a_service_that_finished_starting_after_shutdown_is_stopped(rig: Rig):
    started = threading.Event()
    holder: list[FakeService] = []

    class SlowService(FakeService):
        def start(self) -> None:
            holder.append(self)
            rig.hub.shutdown()  # 起こしている最中に窓を閉じた
            super().start()
            started.set()

    rig.hooks.service_factory = SlowService
    rig.hub.open()
    assert started.wait(10)
    assert wait_until(lambda: holder and holder[0].stopped, 10)  # 起きた子プロセスを止める

