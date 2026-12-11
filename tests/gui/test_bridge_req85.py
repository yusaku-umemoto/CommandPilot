"""端末ログの「ログを表示」（REQ-85 件18）の口 open_log_file：そのタブの今の生ログのファイルを、OS の既定のアプリで開く部品に渡す。
開くのは Python が持っている場所だけ（画面からパスは受けない）。偽の Telnet サーバー（127.0.0.1）。開く部品は偽物。値はすべて架空。"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from commandpilot.gui.bridge import PUBLIC_NAMES, Api
from commandpilot.terminal.open_terminal import OpenedTerminal
from tests.gui.helpers import Rig, telnet_params
from tests.terminal.test_session_open import FakeTelnetServer


@pytest.fixture
def telnet_server():
    servers: list[FakeTelnetServer] = []

    def make() -> FakeTelnetServer:
        server = FakeTelnetServer(b"", False)
        servers.append(server)
        return server

    yield make
    for server in servers:
        server.close()


@pytest.fixture
def rig(tmp_path: Path, telnet_server):
    # telnet_server を引数に取るのは後始末の順のため：偽のサーバーは、つないだ側（rig）が閉じるまで読み続けるので、
    # rig を先に閉じてからサーバーを閉じる（逆だと、サーバーの止まるのを join の上限の5秒まで待つ）
    made: list[Rig] = []

    def make(**options) -> Rig:
        r = Rig(tmp_path, **options)
        made.append(r)
        return r

    yield make
    for r in made:
        r.close()


def test_open_log_file_is_one_public_door_taking_only_the_session_number():
    assert "open_log_file" in PUBLIC_NAMES and len(PUBLIC_NAMES) == 138 and len(set(PUBLIC_NAMES)) == 138
    assert sorted(name for name in dir(Api) if not name.startswith("_")) == sorted(PUBLIC_NAMES)
    assert list(inspect.signature(Api.open_log_file).parameters) == ["self", "gen"]  # パスは受けない


def test_it_opens_the_current_raw_log_of_that_tab_and_nothing_else(rig, telnet_server):
    r = rig()
    result = r.api.connect(telnet_params(telnet_server().port))
    assert result["ok"] is True
    assert r.api.open_log_file(result["generation"]) == {"ok": True}
    assert r.opened_files == [r.log_directory / result["raw_log"]]  # 生ログだけ（注釈付きログは開かない）
    assert r.opened_folders == []


def test_after_switching_the_file_it_opens_the_new_raw_log(rig, telnet_server):
    r = rig()
    result = r.api.connect(telnet_params(telnet_server().port))
    gen = result["generation"]
    assert r.api.log_pause(gen)["ok"] is True
    switched = r.api.log_switch(gen, "after-switch", "")
    assert switched["ok"] is True
    assert r.api.open_log_file(gen) == {"ok": True}
    assert r.opened_files[-1].name == switched["log"]["raw_log"] and "after-switch" in r.opened_files[-1].name


def test_it_also_opens_while_the_log_is_paused(rig, telnet_server):
    r = rig()
    result = r.api.connect(telnet_params(telnet_server().port))
    gen = result["generation"]
    r.api.log_pause(gen)
    assert r.api.open_log_file(gen) == {"ok": True}
    assert r.opened_files == [r.log_directory / result["raw_log"]]


def test_a_tab_that_is_not_connected_or_a_bad_number_is_refused(rig):
    r = rig()
    assert r.api.open_log_file(99)["code"] == "not_connected"
    for bad in (True, "1", None, 1.5):
        assert r.api.open_log_file(bad)["ok"] is False  # type: ignore[arg-type]
    assert r.opened_files == []


def test_a_session_without_a_raw_log_yet_says_log_not_found(rig, telnet_server, monkeypatch: pytest.MonkeyPatch):
    r = rig()
    result = r.api.connect(telnet_params(telnet_server().port))
    monkeypatch.setattr(OpenedTerminal, "raw_log_path", property(lambda self: None))
    answer = r.api.open_log_file(result["generation"])
    assert answer["ok"] is False and answer["code"] == "log_not_found"
    assert answer["message"] == "ログファイルがまだありません"  # GUI の言葉：「ログのファイル」ではなく「ログファイル」
    assert r.opened_files == []


def test_a_raw_log_that_is_gone_shows_the_place_only_once_in_the_message(tmp_path: Path, telnet_server, monkeypatch: pytest.MonkeyPatch):
    from commandpilot.gui import folders

    r = Rig(tmp_path, file_opener=folders.open_file)  # 本物の部品（ファイルが無ければ OSError。OS のアプリは起動しない）
    try:
        result = r.api.connect(telnet_params(telnet_server().port))
        # 記録中のファイルは消さない（Windows では開いたままのファイルは消せない）。生ログの場所を「無い場所」に差し替える
        path = tmp_path / "removed" / "gone.log"
        monkeypatch.setattr(OpenedTerminal, "raw_log_path", property(lambda self: path))
        answer = r.api.open_log_file(result["generation"])
        assert answer["ok"] is False and answer["code"] == "open_file_failed"
        assert answer["message"].count(str(path)) == 1, answer["message"]
        assert "ファイルがありません" in answer["message"]
    finally:
        r.close()


def test_a_failed_launch_says_open_file_failed_with_the_place_and_the_reason(tmp_path: Path, telnet_server):
    def refuse(path: Path) -> None:
        raise OSError(13, "権限がありません")

    r = Rig(tmp_path, file_opener=refuse)
    try:
        result = r.api.connect(telnet_params(telnet_server().port))
        answer = r.api.open_log_file(result["generation"])
        assert answer["ok"] is False and answer["code"] == "open_file_failed"
        assert "ログファイルを開けませんでした" in answer["message"] and result["raw_log"] in answer["message"]
        assert "権限がありません" in answer["message"] or "Permission" in answer["message"]
    finally:
        r.close()


def test_opening_the_log_file_creates_nothing(rig, telnet_server):
    r = rig()
    result = r.api.connect(telnet_params(telnet_server().port))
    before = sorted(p.name for p in r.log_directory.iterdir())
    r.api.open_log_file(result["generation"])
    assert sorted(p.name for p in r.log_directory.iterdir()) == before


def test_the_secret_notice_is_in_no_answer_of_the_log_doors(rig, telnet_server):
    r = rig()
    assert "secret_notice" not in r.api.app_info()
    result = r.api.connect(telnet_params(telnet_server().port))
    gen = result["generation"]
    r.api.log_pause(gen)
    assert "secret_notice" not in r.api.log_switch_defaults(gen)
