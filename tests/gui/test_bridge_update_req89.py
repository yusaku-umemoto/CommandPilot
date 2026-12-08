"""ブリッジ（REQ-89）：設定の「更新」タブの口（update_check・update_open_releases）と、起動時の確認（update_startup_check）。

本物のネットワークには接続しない（確認する関数は偽物）。ブラウザーも開かない（開く関数は偽物）。窓は開かない。値はすべて架空。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot import __version__
from commandpilot.gui.bridge import PUBLIC_NAMES
from commandpilot.settings.config import Gui, load_config
from commandpilot.update import check
from commandpilot.update.check import RELEASES_PAGE_URL, UpdateStatus
from tests.gui.helpers import Rig

TAG_URL = "https://github.com/yusaku-umemoto/CommandPilot/releases/tag/v9.8.7"


class Checker:
    """偽の確認。呼ばれた回数を数え、答え（UpdateStatus）を返すか、例外を上げる。"""

    def __init__(self, status: UpdateStatus | None = None, raises: BaseException | None = None) -> None:
        self.status = status
        self.raises = raises
        self.calls = 0

    def __call__(self) -> UpdateStatus:
        self.calls += 1
        if self.raises is not None:
            raise self.raises
        assert self.status is not None
        return self.status


def newer(page_url: str = TAG_URL) -> UpdateStatus:
    return UpdateStatus("newer", __version__, latest="9.8.7", published="2026-12-01", notes="架空の変更の内容", page_url=page_url)


LATEST = UpdateStatus("latest", __version__, latest=__version__, published="2026-11-01")
UNAVAILABLE = UpdateStatus("unavailable", __version__, reason="GitHub が混み合っています")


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


def test_the_three_doors_are_public_and_nothing_else_of_the_update_part_is(rig):
    for name in ("update_check", "update_open_releases", "update_startup_check"):
        assert name in PUBLIC_NAMES
    assert len(PUBLIC_NAMES) == 137 and len(set(PUBLIC_NAMES)) == 137


def test_the_settings_window_value_has_the_version_the_source_flag_and_the_auto_setting(rig, monkeypatch):
    monkeypatch.setattr(check, "_runtime", lambda: (False, "darwin"))
    state = rig().api.settings_view()
    assert state["update"] == {"version": __version__, "source": True, "auto_update_check": False}
    monkeypatch.setattr(check, "_runtime", lambda: (True, "darwin"))
    assert rig(gui=Gui(auto_update_check=True)).api.settings_view()["update"] == {"version": __version__, "source": False, "auto_update_check": True}


def test_update_check_returns_the_result_and_remembers_the_page(rig):
    opened: list[str] = []
    r = rig(update_checker=Checker(newer()), release_opener=opened.append)
    result = r.api.update_check()
    assert result == {"ok": True, "state": "newer", "current": __version__, "latest": "9.8.7", "published": "2026-12-01", "notes": "架空の変更の内容", "reason": None}
    assert r.api.update_open_releases() == {"ok": True}
    assert opened == [TAG_URL]


@pytest.mark.parametrize(("status", "state"), [(LATEST, "latest"), (UNAVAILABLE, "unavailable")])
def test_update_check_for_the_latest_and_the_unavailable(rig, status, state):
    result = rig(update_checker=Checker(status)).api.update_check()
    assert result["ok"] is True and result["state"] == state and result["reason"] == status.reason


def test_update_check_turns_an_unexpected_exception_into_an_unavailable_answer(rig):
    result = rig(update_checker=Checker(raises=RuntimeError("架空の想定外"))).api.update_check()
    assert result["ok"] is True and result["state"] == "unavailable" and result["reason"] == check.REASON_FAILED
    assert "架空の想定外" not in str(result)


def test_update_open_releases_opens_only_the_decided_pages_and_takes_no_url(rig):
    opened: list[str] = []
    r = rig(update_checker=Checker(newer("https://example.invalid/evil")), release_opener=opened.append)
    assert r.api.update_open_releases() == {"ok": True}  # まだ確認していない：決まった Releases のページ
    r.api.update_check()  # 外のページの URL は覚えない
    assert r.api.update_open_releases() == {"ok": True}
    assert opened == [RELEASES_PAGE_URL, RELEASES_PAGE_URL]
    with pytest.raises(TypeError):
        r.api.update_open_releases("https://example.invalid/")  # type: ignore[call-arg]


def test_update_open_releases_reports_a_browser_that_cannot_open(rig):
    def broken(url: str) -> None:
        raise OSError("開けない（架空）")

    result = rig(release_opener=broken).api.update_open_releases()
    assert result["ok"] is False and result["code"] == "open_failed"


def test_the_auto_setting_is_saved_by_comfort_save_and_read_back(rig):
    r = rig()
    assert r.api.comfort_save({"auto_update_check": True})["ok"] is True
    assert load_config(r.config_file).gui.auto_update_check is True
    assert r.api.settings_view()["update"]["auto_update_check"] is True
    assert r.api.comfort_save({"auto_update_check": False})["ok"] is True
    assert load_config(r.config_file).gui.auto_update_check is False


@pytest.mark.parametrize("value", ["true", 1, None, "on"])
def test_the_auto_setting_refuses_a_value_that_is_not_a_boolean_and_writes_nothing(rig, value):
    r = rig()
    result = r.api.comfort_save({"auto_update_check": value})
    assert result["ok"] is False and not r.config_file.exists()


def test_saving_only_the_auto_setting_does_not_switch_the_icon(rig):
    follows: list[bool] = []
    r = rig(icon_follow=follows.append)
    assert r.api.comfort_save({"auto_update_check": True})["ok"] is True
    assert follows == []


# ---- 起動時の確認 ----


def test_when_the_setting_is_off_the_startup_check_never_calls_the_checker(rig):
    checker = Checker(raises=AssertionError("オフなのに確認した"))
    r = rig(update_checker=checker)
    for _ in range(3):
        assert r.api.update_startup_check() == {"ok": True, "state": "off"}
    assert checker.calls == 0


def test_when_the_setting_is_off_the_default_checker_never_reaches_the_network(rig, monkeypatch):
    called: list[str] = []
    monkeypatch.setattr(check, "default_fetch", lambda url: called.append(url) or b"{}")
    r = rig()  # 確認する関数を渡さない：本物の check_latest（接続する関数は上の偽物）
    assert r.api.update_startup_check() == {"ok": True, "state": "off"}
    assert called == []


def test_when_on_and_newer_it_returns_the_version_and_checks_only_once_per_start(rig):
    checker = Checker(newer())
    r = rig(update_checker=checker, gui=Gui(auto_update_check=True))
    assert r.api.update_startup_check() == {"ok": True, "state": "newer", "latest": "9.8.7"}
    assert r.api.update_startup_check() == {"ok": True, "state": "done"}
    assert r.api.update_startup_check() == {"ok": True, "state": "done"}
    assert checker.calls == 1


def test_the_startup_check_uses_the_fake_fetch_of_the_checker_and_not_the_network(rig, monkeypatch):
    fetched: list[str] = []

    def fetch(url: str) -> bytes:
        fetched.append(url)
        return b'{"tag_name": "v9.8.7", "html_url": "' + TAG_URL.encode() + b'", "published_at": "2026-12-01T00:00:00Z"}'

    monkeypatch.setattr(check, "default_fetch", fetch)
    r = rig(gui=Gui(auto_update_check=True))
    assert r.api.update_startup_check() == {"ok": True, "state": "newer", "latest": "9.8.7"}
    assert fetched == [check.RELEASES_LATEST_URL]


@pytest.mark.parametrize("status", [LATEST, UNAVAILABLE])
def test_the_startup_check_does_not_notify_for_the_latest_or_when_it_could_not_check(rig, status):
    checker = Checker(status)
    r = rig(update_checker=checker, gui=Gui(auto_update_check=True))
    assert r.api.update_startup_check() == {"ok": True, "state": "none"}
    assert checker.calls == 1
    assert r.api.update_startup_check() == {"ok": True, "state": "done"}


def test_the_startup_check_does_not_notify_for_an_unexpected_exception(rig):
    r = rig(update_checker=Checker(raises=RuntimeError("架空")), gui=Gui(auto_update_check=True))
    assert r.api.update_startup_check() == {"ok": True, "state": "none"}


def test_saving_the_setting_turns_the_startup_check_on_for_the_next_asking(rig):
    checker = Checker(newer())
    r = rig(update_checker=checker)
    assert r.api.update_startup_check()["state"] == "off"
    r.api.comfort_save({"auto_update_check": True})
    assert r.api.update_startup_check() == {"ok": True, "state": "newer", "latest": "9.8.7"}
    assert checker.calls == 1


def test_a_check_leaves_no_file_in_the_data_folder_and_no_line_in_the_audit_log(rig, tmp_path):
    r = rig(update_checker=Checker(newer()), gui=Gui(auto_update_check=True))
    r.api.update_startup_check()
    r.api.update_check()
    assert not r.audit_file.exists()
    assert not (tmp_path / "data").exists() or not any(p.is_file() for p in (tmp_path / "data").rglob("*") if "known_hosts" not in p.name)
