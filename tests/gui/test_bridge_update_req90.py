"""ブリッジ（REQ-90）：設定の「更新」タブの［更新する］の口（update_start・update_cancel・update_answer・update_launch_notice）。

本物のネットワークには接続しない（確認する関数・準備する関数・新しい版を起動する関数は偽物）。新しい版は起動しない・今の版は閉じない（閉じる関数は偽物）。窓は開かない。
値はすべて架空。②（ファイルに書き戻す形）の合言葉もテストの中の架空の値。
"""

from __future__ import annotations

import json
import threading
import types
from pathlib import Path

import pytest

from commandpilot import __version__
from commandpilot.gui import update_control
from commandpilot.gui.bridge import PUBLIC_NAMES
from commandpilot.gui.update_control import UpdateHooks, storage_notes
from commandpilot.safety.storage.session import CLOSE_FORGET_NO_TARGET, CLOSE_UNSAVED, StorageSession
from commandpilot.settings.config import STORAGE_FILE, STORAGE_MEMORY, STORAGE_PERSISTENT, Config, save_config
from commandpilot.settings.storage.memory_secrets import SwitchableSecretStore
from commandpilot.settings.transfer import cpconf
from commandpilot.update.check import UpdateStatus
from commandpilot.update.errors import (
    CONTENT_FAILED,
    INTEGRITY_FAILED,
    NO_ASSET,
    NOT_STARTED,
    SIGNATURE_FAILED,
    WRONG_LOCATION,
    ContentError,
    DownloadError,
    IntegrityError,
    NoAssetError,
    NotNewerError,
    NotWritableError,
    SignatureError,
    UpdateCancelled,
    WrongLocationError,
    not_newer_text,
    not_writable_text,
)
from commandpilot.update.prepare import STAGE_DOWNLOADING, STAGE_PREPARING, STAGE_VERIFYING, PreparedUpdate
from tests.gui.helpers import Rig, wait_for
from tests.storage_support import make_file
from tests.transfer_support import ENABLE_SECRET, FAST_KDF, LOGIN_SECRET, NOW, PASSPHRASE, PHRASE_SECRET, Home

NEW = "9.8.7"
MIB = 1024 * 1024


def newer() -> UpdateStatus:
    return UpdateStatus("newer", __version__, latest=NEW, published="2026-12-01", notes="架空の変更の内容")


LATEST = UpdateStatus("latest", __version__, latest=__version__)
UNAVAILABLE = UpdateStatus("unavailable", __version__, reason="GitHub が混み合っています")


class Checker:
    def __init__(self, status: UpdateStatus) -> None:
        self.status = status

    def __call__(self) -> UpdateStatus:
        return self.status


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class Fake:
    """偽の準備・偽の新しい版の起動・偽の捨てる関数。呼ばれた順を ``order`` に残す。"""

    def __init__(self, tmp_path: Path, *, kind: str = "windows_zip", raises: BaseException | None = None, applier: bool = True,
                 script=None) -> None:
        self.kind = kind
        self.raises = raises
        self.applier = applier
        self.script = script
        self.clock = FakeClock()
        self.order: list[str] = []
        self.prepare_calls: list[dict] = []
        self.applier_calls: list[PreparedUpdate] = []
        self.discarded: list[PreparedUpdate] = []
        self.started_ok: list[str] = []
        staging = tmp_path / "app" / "_update" / NEW
        self.prepared = PreparedUpdate(NEW, kind, tmp_path / "app", staging, staging / "plan.json")

    def prepare(self, status, *, cancel, progress, kind):
        self.prepare_calls.append({"status": status, "kind": kind, "cancel": cancel})
        self.order.append("prepare")
        if self.script is not None:
            self.script(progress, cancel, self.clock)
        if self.raises is not None:
            raise self.raises
        return self.prepared

    def start_applier(self, prepared):
        self.order.append("applier")
        self.applier_calls.append(prepared)
        return self.applier

    def discard(self, prepared):
        self.order.append("discard")
        self.discarded.append(prepared)

    def hooks(self, *, start_thread: bool = False) -> UpdateHooks:
        return UpdateHooks(prepare=self.prepare, start_applier=self.start_applier, discard=self.discard, kind=lambda: self.kind,
                           write_started_ok=lambda path: self.started_ok.append(path) or True, start_thread=start_thread, clock=self.clock)


@pytest.fixture
def rig(tmp_path: Path):
    made: list[Rig] = []

    def make(**options) -> Rig:
        r = Rig(tmp_path, **options)
        made.append(r)
        return r

    yield make
    for r in made:
        r.close()


def flushed(rig: Rig, kind: str) -> list[dict]:
    """画面への知らせの列に目印を入れ、届くのを待ってから、その種類の知らせを返す（それまでの知らせは全部届いている）。"""
    mark = f"sentinel-{len(rig.screen.scripts)}"
    rig.notifier.event({"type": mark})
    assert wait_for(lambda: rig.screen.of(mark))
    return rig.screen.of(kind)


class Env:
    """偽の部品を渡した Api（窓を閉じる関数は偽物）と、確認の結果が「新しい版がある」になった状態。"""

    def __init__(self, tmp_path: Path, rig, *, checked: UpdateStatus | None = None, start_thread: bool = False, **fake_options) -> None:
        self.fake = Fake(tmp_path, **fake_options)
        self.closed = threading.Event()
        self.fake_close_calls: list[str] = []

        def closer() -> None:
            self.fake.order.append("close")
            self.closed.set()

        self.rig = rig(update_checker=Checker(checked or newer()), update_hooks=self.fake.hooks(start_thread=start_thread),
                       window_closer=closer)
        self.api = self.rig.api
        if checked is None or checked.state == "newer":
            assert self.api.update_check()["state"] == "newer"

    def of(self, kind: str) -> list[dict]:
        return flushed(self.rig, kind)


def wait_event(env: Env, kind: str) -> dict:
    assert wait_for(lambda: env.rig.screen.of(kind)), kind
    return env.rig.screen.of(kind)[-1]


# ---- 公開の口 ----


def test_the_four_doors_are_public_and_take_nothing_from_the_screen_but_the_answer(rig):
    for name in ("update_start", "update_cancel", "update_answer", "update_launch_notice"):
        assert name in PUBLIC_NAMES
    assert len(PUBLIC_NAMES) == 132 and len(set(PUBLIC_NAMES)) == 132
    api = rig().api
    for name in ("update_start", "update_cancel", "update_launch_notice"):
        with pytest.raises(TypeError):
            getattr(api, name)("https://example.invalid/x")  # URL・パス・版は受けない
    with pytest.raises(TypeError):
        api.update_answer()  # type: ignore[call-arg]


# ---- ［更新する］は配布版だけ ----


def test_start_does_nothing_for_a_source_run(tmp_path: Path, rig):
    env = Env(tmp_path, rig, kind="source")
    result = env.api.update_start()
    assert result["ok"] is False and result["code"] == "not_distributed"
    assert env.fake.prepare_calls == [] and env.of("update_progress") == []


@pytest.mark.parametrize("status", [LATEST, UNAVAILABLE])
def test_start_does_nothing_unless_the_last_check_found_a_newer_version(tmp_path: Path, rig, status):
    env = Env(tmp_path, rig, checked=status)
    env.api.update_check()
    result = env.api.update_start()
    assert result["ok"] is False and result["code"] == "not_checked"
    assert env.fake.prepare_calls == []


def test_start_does_nothing_before_any_check(tmp_path: Path, rig):
    env = Env(tmp_path, rig, checked=UpdateStatus("unavailable", __version__, reason="x"))  # 確認はしていない
    r = rig(update_hooks=env.fake.hooks())
    assert r.api.update_start()["code"] == "not_checked" and env.fake.prepare_calls == []


@pytest.mark.parametrize("kind", ["windows_zip", "mac_app"])
def test_start_works_for_the_two_built_installs_and_hands_the_decided_status_only(tmp_path: Path, rig, kind):
    env = Env(tmp_path, rig, kind=kind)
    assert env.api.update_start() == {"ok": True, "started": True}
    [call] = env.fake.prepare_calls
    assert call["kind"] == kind and call["status"].latest == NEW  # 画面からは何も受け取らず、Python が持っている確認の結果だけを渡す


def test_start_runs_in_a_background_thread_when_asked(tmp_path: Path, rig):
    env = Env(tmp_path, rig, start_thread=True)
    assert env.api.update_start() == {"ok": True, "started": True}
    event = wait_event(env, "update_ready")
    assert event["version"] == NEW


def test_a_second_start_while_waiting_for_the_answer_does_nothing(tmp_path: Path, rig):
    env = Env(tmp_path, rig)
    assert env.api.update_start()["ok"] is True
    again = env.api.update_start()
    assert again["ok"] is False and again["code"] == "busy" and len(env.fake.prepare_calls) == 1


# ---- 進み具合 ----


def test_progress_texts_are_sent_per_stage_and_throttled_inside_a_stage(tmp_path: Path, rig):
    total = 10 * MIB

    def script(progress, cancel, clock):
        progress(STAGE_DOWNLOADING, 0, total)  # 段の始まり：すぐ送る
        clock.now = 0.05
        progress(STAGE_DOWNLOADING, 1 * MIB, total)  # 0.2 秒たっていない：送らない
        clock.now = 0.19
        progress(STAGE_DOWNLOADING, 2 * MIB, total)  # まだ：送らない
        clock.now = 0.25
        progress(STAGE_DOWNLOADING, 3 * MIB + MIB // 2, total)  # 0.2 秒あいた：送る
        clock.now = 0.3
        progress(STAGE_DOWNLOADING, 10 * MIB, total)  # 取り終えた：すぐ送る
        clock.now = 0.31
        progress(STAGE_VERIFYING, total, total)  # 段が変わった：すぐ送る
        progress(STAGE_PREPARING, total, total)

    env = Env(tmp_path, rig)
    env.fake.script = script
    env.api.update_start()
    texts = [event["text"] for event in env.of("update_progress")]
    assert texts == [
        "ダウンロードしています… 0.0 / 10.0 MB",
        "ダウンロードしています… 3.5 / 10.0 MB",
        "ダウンロードしています… 10.0 / 10.0 MB",
        "署名と SHA-256 を確認しています…",
        "入れ替えの準備をしています…",
    ]
    stages = [event["stage"] for event in env.of("update_progress")]
    assert stages == [STAGE_DOWNLOADING] * 3 + [STAGE_VERIFYING, STAGE_PREPARING]
    assert all(event["cancellable"] is True for event in env.of("update_progress"))


def test_the_progress_texts_follow_the_screen_word_rules():
    import re

    for text in (update_control.TEXT_DOWNLOADING, update_control.TEXT_VERIFYING, update_control.TEXT_PREPARING, update_control.TEXT_CONFIRM,
                 update_control.TEXT_TABS, update_control.TEXT_AI_RUNS, update_control.TEXT_REOPEN, update_control.TEXT_MEMORY_MODE,
                 update_control.TEXT_OMITTED, update_control.TEXT_DONE, update_control.TEXT_FAILED_NOTICE):
        assert not re.search("確かめ|窓|つな(?:ぐ|い|が)|知らせ|控え|鍵|指紋|印", text), text


# ---- 止まる理由 ----


@pytest.mark.parametrize(("error", "message"), [
    (SignatureError(), SIGNATURE_FAILED),
    (IntegrityError(), INTEGRITY_FAILED),
    (NoAssetError(), NO_ASSET),
    (WrongLocationError(), WRONG_LOCATION),
    (ContentError(), CONTENT_FAILED),
    (DownloadError(), "確認できませんでした"),
    (NotNewerError(not_newer_text("0.1.0")), not_newer_text("0.1.0")),
    (NotWritableError(not_writable_text("/x/y")), not_writable_text("/x/y")),
])
def test_a_stopped_update_shows_the_reason_and_installs_nothing(tmp_path: Path, rig, error, message):
    env = Env(tmp_path, rig, raises=error)
    env.api.update_start()
    event = env.of("update_failed")[-1]
    assert event["message"] == message
    assert env.of("update_ready") == []
    assert env.api.update_answer(True)["code"] == "not_prepared"  # 何も準備できていないので、入れ替えに進めない
    assert env.fake.applier_calls == [] and not env.closed.is_set()
    assert env.api.update_start()["ok"] is True  # 止まったあとは、もう一度始められる


def test_an_unexpected_exception_shows_the_fixed_text_without_its_own_words(tmp_path: Path, rig):
    env = Env(tmp_path, rig, raises=RuntimeError("架空の想定外：/secret/path"))
    env.api.update_start()
    event = env.of("update_failed")[-1]
    assert event["message"] == CONTENT_FAILED and "架空の想定外" not in json.dumps(event, ensure_ascii=False)


# ---- やめる ----


def test_cancel_during_the_preparation_stops_it_and_discards(tmp_path: Path, rig):
    started = threading.Event()

    def script(progress, cancel, clock):
        progress(STAGE_DOWNLOADING, 0, 10 * MIB)
        started.set()
        assert cancel.wait(5)
        raise UpdateCancelled

    env = Env(tmp_path, rig, start_thread=True, script=script)
    assert env.api.update_start()["ok"] is True
    assert started.wait(5)
    assert env.api.update_cancel() == {"ok": True}
    wait_event(env, "update_cancelled")
    assert env.of("update_ready") == [] and env.of("update_failed") == []
    assert env.api.update_start()["ok"] is True  # やめたあとは、もう一度始められる


def test_cancel_after_the_preparation_finished_discards_what_was_fetched(tmp_path: Path, rig):
    env = Env(tmp_path, rig)
    env.api.update_start()
    assert env.of("update_ready")
    assert env.api.update_cancel() == {"ok": True}
    assert env.fake.discarded == [env.fake.prepared]
    assert env.api.update_answer(True)["code"] == "not_prepared"


def test_the_no_answer_discards_and_does_not_start_the_new_version(tmp_path: Path, rig):
    env = Env(tmp_path, rig)
    env.api.update_start()
    assert env.api.update_answer(False) == {"ok": True, "cancelled": True}
    assert env.fake.discarded == [env.fake.prepared] and env.fake.applier_calls == [] and not env.closed.is_set()


def test_a_non_boolean_answer_is_refused_and_keeps_the_prepared_update(tmp_path: Path, rig):
    env = Env(tmp_path, rig)
    env.api.update_start()
    for bad in ("yes", 1, None, "true"):
        assert env.api.update_answer(bad)["code"] == "invalid_input"  # type: ignore[arg-type]
    assert env.fake.discarded == [] and env.fake.applier_calls == []
    assert env.api.update_answer(False)["ok"] is True


# ---- 確認の画面 ----


def test_the_confirm_screen_has_the_version_the_tab_count_and_the_ai_count(tmp_path: Path, rig):
    env = Env(tmp_path, rig)
    api = env.api
    open_tab = lambda: types.SimpleNamespace(close=lambda: None)  # noqa: E731
    api._live[1] = types.SimpleNamespace(gen=1, opened=open_tab(), closed=False)
    api._live[2] = types.SimpleNamespace(gen=2, opened=open_tab(), closed=True)  # 切れたタブは数えない
    api._live[3] = types.SimpleNamespace(gen=3, opened=None, closed=False)  # まだ開いていない
    api._live[4] = types.SimpleNamespace(gen=4, opened=open_tab(), closed=False)
    api._pane_running = lambda gen: gen in (4,)  # 動いている AI の欄は 1 つ
    api.update_start()
    event = env.of("update_ready")[-1]
    assert event["version"] == NEW and event["tabs"] == 2 and event["ai_runs"] == 1
    assert event["text"] == f"CommandPilot を閉じて {NEW} に入れ替えます"
    assert event["lines"] == ["接続中の端末のタブ（2）は切断されます", "実行中の AI の作業（1）は止まります", "入れ替えた後に新しい版が開きます"]
    assert event["yes"] == "入れ替える" and event["no"] == "やめる"


def test_the_confirm_screen_shows_zero_counts_too(tmp_path: Path, rig):
    env = Env(tmp_path, rig)
    env.api.update_start()
    event = env.of("update_ready")[-1]
    assert event["lines"][:2] == ["接続中の端末のタブ（0）は切断されます", "実行中の AI の作業（0）は止まります"]


def test_the_storage_notes_for_the_memory_mode_and_the_file_mode():
    assert storage_notes(None) == []
    assert storage_notes(types.SimpleNamespace(mode=STORAGE_PERSISTENT)) == []
    assert storage_notes(types.SimpleNamespace(mode=STORAGE_MEMORY)) == ["閉じると今の設定は消えます"]
    assert storage_notes(types.SimpleNamespace(mode=STORAGE_FILE, omitted_kinds=lambda: ())) == []
    notes = storage_notes(types.SimpleNamespace(mode=STORAGE_FILE, omitted_kinds=lambda: ("passwords", "devices")))
    assert len(notes) == 1 and notes[0].startswith("ファイルに入れていない種類（") and notes[0].endswith("）は、閉じると消えます")
    assert "機器一覧とフォルダの設定" in notes[0]


# ---- ［入れ替える］：①（ふつうの保存）----


def test_yes_starts_the_new_version_first_and_then_closes_the_screen(tmp_path: Path, rig):
    env = Env(tmp_path, rig)
    env.api.update_start()
    assert env.api.update_answer(True) == {"ok": True, "closing": True}
    assert env.closed.wait(5)
    assert env.fake.order == ["prepare", "applier", "close"]  # 新しい版を起動して準備ができた印を待ってから、今の版を閉じる
    assert env.fake.applier_calls == [env.fake.prepared] and env.fake.discarded == []
    assert wait_for(lambda: not env.rig.notifier.thread.is_alive())  # 閉じるときの後始末（画面への知らせを止める）も済む


def test_a_new_version_that_cannot_start_is_discarded_and_the_screen_stays_open(tmp_path: Path, rig):
    env = Env(tmp_path, rig, applier=False)
    env.api.update_start()
    result = env.api.update_answer(True)
    assert result == {"ok": False, "code": "update_not_started", "message": NOT_STARTED}
    assert env.fake.discarded == [env.fake.prepared] and not env.closed.is_set()
    assert env.fake.order == ["prepare", "applier", "discard"]


def test_an_exception_from_the_start_is_the_same_as_not_started(tmp_path: Path, rig):
    env = Env(tmp_path, rig)
    env.fake.start_applier = lambda prepared: (_ for _ in ()).throw(OSError("架空"))  # type: ignore[method-assign]
    env.rig.api._update._hooks.start_applier = env.fake.start_applier
    env.api.update_start()
    assert env.api.update_answer(True)["code"] == "update_not_started" and not env.closed.is_set()


# ---- ［入れ替える］：②（ファイルに書き戻す形）----

SECRETS = (LOGIN_SECRET, ENABLE_SECRET, PHRASE_SECRET, PASSPHRASE)


class Storage:
    """②（または③）の Api：1台のパソコン・覚え方の部品・偽の更新の部品。"""

    def __init__(self, tmp_path: Path, mode: str, last_file: Path | str = "") -> None:
        self.home = Home(tmp_path / "me")
        save_config(Config(), self.home.paths.config_file)
        self.secrets = SwitchableSecretStore(self.home.store.service)
        self.session = StorageSession(self.home.paths, self.home.audit("gui"), self.secrets, mode=mode, last_file=str(last_file),
                                      kdf=FAST_KDF, now=lambda: NOW)
        self.session.begin()
        self.fake = Fake(tmp_path)
        self.closed = threading.Event()
        self.screen_closing_dialogs = 0

        def closer() -> None:
            self.fake.order.append("close")
            self.closed.set()

        self.rig = Rig(tmp_path / "me", devices_file=self.home.paths.devices_file, credentials_file=self.home.credentials_file,
                       commands_file=self.home.commands_file, secret_store=self.secrets, storage_session=self.session,
                       window_closer=closer, update_checker=Checker(newer()), update_hooks=self.fake.hooks())
        self.api = self.rig.api
        assert self.api.update_check()["state"] == "newer"

    def of(self, kind: str) -> list[dict]:
        return flushed(self.rig, kind)

    def close(self) -> None:
        self.rig.close()
        self.session.end()


@pytest.fixture
def storage(tmp_path: Path):
    made: list[Storage] = []

    def factory(mode: str, last_file: Path | str = "") -> Storage:
        item = Storage(tmp_path, mode, last_file)
        made.append(item)
        return item

    yield factory
    for item in made:
        item.close()


def assert_no_secret(value: object) -> None:
    text = json.dumps(value, ensure_ascii=False, default=str)
    for secret in SECRETS:
        assert secret not in text


def test_the_file_mode_writes_back_first_then_starts_the_new_version_and_closes_without_the_dialog(tmp_path: Path, storage):
    last = make_file(tmp_path)
    item = storage(STORAGE_FILE, last)
    assert item.api.storage_unlock(PASSPHRASE)["ok"] is True
    assert item.api.folder_add("", "更新前に足した")["ok"] is True
    item.api.update_start()
    before = last.read_bytes()
    assert item.api.update_answer(True) == {"ok": True, "closing": True}
    assert item.closed.wait(5)
    assert item.fake.order == ["prepare", "applier", "close"]
    assert last.read_bytes() != before  # 最新の設定を書き戻した（ふつうに閉じるときと同じ処理）
    assert "更新前に足した" in json.dumps(cpconf.decode(last.read_bytes(), PASSPHRASE)[1]["devices"], ensure_ascii=False)
    assert wait_for(lambda: not item.rig.notifier.thread.is_alive())  # 閉じるときの後始末で、画面への知らせは止まった（届いた分は全部届いている）
    assert item.rig.screen.of("storage_closing") == []  # 閉じるときのダイアログで止まらない


def test_the_file_mode_that_cannot_write_back_installs_nothing_and_tells_the_usual_text(tmp_path: Path, storage, monkeypatch):
    last = make_file(tmp_path)
    item = storage(STORAGE_FILE, last)
    assert item.api.storage_unlock(PASSPHRASE)["ok"] is True
    item.api.update_start()

    def broken(reason):
        item.session._error = "書き込めませんでした（架空）"
        return False

    monkeypatch.setattr(item.session, "_write_back_now", broken)
    result = item.api.update_answer(True)
    assert result["ok"] is False and result["code"] == "update_save_failed"
    assert result["message"] == f"書き込めませんでした（架空）。{CLOSE_UNSAVED}"  # ふつうに閉じるときと同じ決まった文
    assert_no_secret(result)
    assert item.fake.applier_calls == [] and item.fake.discarded == [item.fake.prepared] and not item.closed.is_set()


def test_the_file_mode_without_a_write_target_installs_nothing(tmp_path: Path, storage):
    item = storage(STORAGE_FILE, tmp_path / "gone.cpconf")
    assert item.api.storage_start_empty()["ok"] is True
    item.api.update_start()
    result = item.api.update_answer(True)
    assert result["ok"] is False and result["code"] == "update_save_failed" and result["message"] == CLOSE_FORGET_NO_TARGET
    assert item.fake.applier_calls == [] and item.fake.discarded == [item.fake.prepared] and not item.closed.is_set()


def test_the_file_mode_that_has_not_read_the_file_yet_is_not_stopped_by_the_write_back(tmp_path: Path, storage):
    """合言葉の入力の前（何も読んでいない・書いていない）は、書き戻すものが無いので、ふつうに閉じるときと同じく止めない。"""
    item = storage(STORAGE_FILE, make_file(tmp_path))
    item.api.update_start()
    assert item.api.update_answer(True)["ok"] is True and item.closed.wait(5)


def test_the_memory_mode_closes_without_a_write_back_and_the_screen_says_the_settings_vanish(tmp_path: Path, storage):
    item = storage(STORAGE_MEMORY)
    item.api.update_start()
    event = item.of("update_ready")[-1]
    assert event["lines"][-1] == "閉じると今の設定は消えます"
    assert item.api.update_answer(True)["ok"] is True and item.closed.wait(5)


def test_the_persistent_mode_has_no_extra_note(tmp_path: Path, storage):
    item = storage(STORAGE_PERSISTENT)
    item.api.update_start()
    assert item.of("update_ready")[-1]["lines"] == [
        "接続中の端末のタブ（0）は切断されます", "実行中の AI の作業（0）は止まります", "入れ替えた後に新しい版が開きます"]


# ---- 起動のときの結果 ----


def test_the_launch_notice_after_an_update_is_given_once_and_writes_started_ok(tmp_path: Path, rig):
    fake = Fake(tmp_path)
    started = str(tmp_path / "app" / "_update" / NEW / "started-ok")
    r = rig(update_hooks=fake.hooks(), update_started=started)
    assert r.api.update_launch_notice() == {"ok": True, "notice": {"kind": "done", "text": f"{__version__} に更新しました"}}
    assert fake.started_ok == [started]
    assert r.api.update_launch_notice() == {"ok": True, "notice": None}  # 1回だけ
    assert fake.started_ok == [started]


def test_the_launch_notice_is_not_given_when_started_ok_cannot_be_written(tmp_path: Path, rig):
    fake = Fake(tmp_path)
    hooks = fake.hooks()
    hooks.write_started_ok = lambda path: False  # 決まった準備の場所でない
    r = rig(update_hooks=hooks, update_started="/elsewhere/started-ok")
    assert r.api.update_launch_notice() == {"ok": True, "notice": None}


def test_the_launch_notice_after_a_failed_update_shows_the_log_place_once(tmp_path: Path, rig):
    log = str(tmp_path / "app" / "_update" / "last-failed.log")
    r = rig(update_hooks=Fake(tmp_path).hooks(), update_failed=log)
    notice = r.api.update_launch_notice()["notice"]
    assert notice == {"kind": "failed", "text": f"更新できなかったので、元の版に戻しました。記録：{log}"}
    assert r.api.update_launch_notice()["notice"] is None


def test_the_launch_notice_ignores_a_log_argument_with_another_name(tmp_path: Path, rig):
    r = rig(update_hooks=Fake(tmp_path).hooks(), update_failed=str(tmp_path / "other.txt"))
    assert r.api.update_launch_notice() == {"ok": True, "notice": None}


def test_no_launch_arguments_means_no_notice(tmp_path: Path, rig):
    assert rig().api.update_launch_notice() == {"ok": True, "notice": None}


def test_the_real_started_ok_writer_is_used_by_default_and_checks_the_place(tmp_path: Path, rig):
    """既定の書く関数は、準備の場所でない場所には書かない（名前・場所の確かめは apply.write_started_ok）。"""
    outside = tmp_path / "x" / NEW
    outside.mkdir(parents=True)
    r = rig(update_started=str(outside / "started-ok"))
    assert r.api.update_launch_notice() == {"ok": True, "notice": None}
    assert not (outside / "started-ok").exists()
