"""バグ調査の直し：更新（update/）の穴。

版の読み・URL の素直さ・zip の Windows の名前・取ってくる全体の締め切り・掃除が動いている準備を消さない・HTTPError を閉じる・
Mac で別の CommandPilot が動いているときは入れ替えない。偽の値だけ。ネットワークにはつながない。
"""

from __future__ import annotations

import io
import json
import os
import time
import urllib.error
import zipfile
from email.message import Message
from pathlib import Path

import pytest

from commandpilot.update import apply, check, prepare
from commandpilot.update import download as dl
from commandpilot.update.errors import ContentError, DownloadError
from tests.test_update_apply_req90 import aged, make_ops, mac_apply_place
from tests.test_update_req90 import NEW, FakeResponse

# ---- 3. 版 ----


@pytest.mark.parametrize("text", ["1" * 10 + ".0.0", "0.0." + "9" * 5000, "１.２.３", "v١.0.0", "1.2.3\n"])
def test_odd_versions_are_unreadable_not_errors(text):
    assert check.parse_version(text) is None


def test_a_huge_tag_is_unavailable_not_a_crash():
    body = json.dumps({"tag_name": "9" * 5000 + ".0.0"}).encode()
    assert check.check_latest("0.1.0", lambda url: body).state == check.STATE_UNAVAILABLE
    assert check.parse_version("v123456789.1.2") == (123456789, 1, 2)


# ---- 4. URL ----

BASE = dl.DOWNLOAD_PREFIX + "v0.2.0/"


@pytest.mark.parametrize("url", [
    BASE + "CommandPilot-0.2.0-macos-arm64.dmg",
    BASE + "SHA256SUMS.txt",
])
def test_plain_download_urls_pass(url):
    assert dl.is_download_url(url)


@pytest.mark.parametrize("url", [
    dl.DOWNLOAD_PREFIX + "../../../evil/repo/releases/download/v1/x",
    dl.DOWNLOAD_PREFIX + "v1/./x", BASE + "%2e%2e/x", BASE + "%2E%2e/x", BASE + "a%2fb", BASE + "a%5cb", BASE + "a\\b",
    BASE + "x​y", BASE + "ｘ", BASE + "x?y=1", BASE + "x#frag", BASE + "a//b", BASE + "a b", BASE + "a\tb", None, 3,
])
def test_tricky_download_urls_are_refused(url):
    assert not dl.is_download_url(url)


def test_release_pages():
    assert check.is_release_page(check.RELEASES_PAGE_URL)
    assert check.is_release_page(check.RELEASES_PAGE_URL + "/tag/v0.2.0")
    for bad in (check.RELEASE_PAGE_PREFIX + "../evil/repo", check.RELEASE_PAGE_PREFIX + "releases/%2e%2e/x",
                check.RELEASE_PAGE_PREFIX + "releases/​", check.RELEASE_PAGE_PREFIX + "releases?x=1", check.RELEASE_PAGE_PREFIX + "a\\b"):
        assert not check.is_release_page(bad)


# ---- 5. zip の名前 ----


def infos(*names: str) -> list[zipfile.ZipInfo]:
    return [zipfile.ZipInfo(n) for n in ("CommandPilot/CommandPilot.exe", *names)]


@pytest.mark.parametrize("name", [
    "CommandPilot/settings./x", "CommandPilot/settings /x", "CommandPilot/_update./x", "CommandPilot/Data../x",
    "CommandPilot/CON", "CommandPilot/con.txt", "CommandPilot/_internal/NUL.dll", "CommandPilot/COM1", "CommandPilot/lpt9.x",
    "CommandPilot/Aux ", "CommandPilot/a.", "CommandPilot/x:y",
])
def test_windows_name_tricks_are_refused(name):
    with pytest.raises(ContentError):
        dl.check_zip_entries(infos(name))


def test_ordinary_names_still_pass():
    dl.check_zip_entries(infos("CommandPilot/_internal/console.py", "CommandPilot/_internal/comx.dll", "CommandPilot/_internal/a.b"))


# ---- 6. 全体の締め切り ----


def test_the_total_deadline_stops_a_slow_trickle(tmp_path, monkeypatch):
    clock = {"t": 0.0}
    monkeypatch.setattr(dl.time, "monotonic", lambda: clock["t"])

    class Slow(FakeResponse):
        def read(self, size=-1):
            clock["t"] += 100
            return b"x"

    url = BASE + "a.zip"
    dest = tmp_path / "a.zip"
    with pytest.raises(DownloadError):
        dl.download(url, dest, 10_000, urlopen=lambda req, timeout: Slow(b"", url), total_seconds=250)
    assert not dest.exists() and not Path(str(dest) + ".part").exists()


def test_the_default_deadline_scales_with_size():
    assert dl.deadline_seconds(0) == dl.TOTAL_BASE_SECONDS
    assert dl.deadline_seconds(dl.MIN_BYTES_PER_SECOND * 1000) == dl.TOTAL_BASE_SECONDS + 1000


# ---- 11. HTTPError を閉じる ----


def test_the_http_error_is_closed():
    closed = []
    error = urllib.error.HTTPError("https://api.github.com/x", 404, "nf", Message(), io.BytesIO(b"x"))
    error.close = lambda: closed.append(1)  # type: ignore[method-assign]

    def fetch(url):
        raise error

    assert check.check_latest("0.1.0", fetch).reason == check.REASON_NOT_FOUND
    assert closed == [1]


# ---- 2. 掃除は動いている準備を消さない ----


def staged(tmp_path: Path, pid: int | None) -> tuple[Path, Path]:
    target = tmp_path / "CommandPilot"
    folder = target / "_update" / "0.2.0"
    folder.mkdir(parents=True)
    (folder / "x.part").write_bytes(b"x")
    if pid is not None:
        (folder / prepare.OWNER_PID_NAME).write_text(f"{pid}\n")
    aged(folder, 3600)
    return target, folder


def test_a_stale_folder_whose_owner_is_alive_is_kept(tmp_path, monkeypatch):
    target, folder = staged(tmp_path, os.getpid())
    monkeypatch.setattr(prepare, "_process_alive", lambda pid: True)
    assert prepare.cleanup_stale(kind="windows_zip", target=target) == []
    assert folder.exists()


def test_a_stale_folder_whose_plan_pid_is_alive_is_kept(tmp_path, monkeypatch):
    target, folder = staged(tmp_path, None)
    (folder / prepare.PLAN_NAME).write_text(json.dumps({"pid": 777}))
    aged(folder, 3600)
    monkeypatch.setattr(prepare, "_process_alive", lambda pid: pid == 777)
    assert prepare.cleanup_stale(kind="windows_zip", target=target) == []


def test_a_stale_folder_whose_owner_is_gone_is_removed(tmp_path, monkeypatch):
    target, folder = staged(tmp_path, 31337)
    monkeypatch.setattr(prepare, "_process_alive", lambda pid: False)
    assert prepare.cleanup_stale(kind="windows_zip", target=target) == [folder]


def test_garbage_pid_files_do_not_keep_a_folder(tmp_path, monkeypatch):
    target, folder = staged(tmp_path, None)
    (folder / prepare.OWNER_PID_NAME).write_text("not a number")
    (folder / prepare.PLAN_NAME).write_text("{")
    aged(folder, 3600)
    monkeypatch.setattr(prepare, "_process_alive", lambda pid: True)
    assert prepare.cleanup_stale(kind="windows_zip", target=target) == [folder]


# ---- 10. Mac:別の CommandPilot が動いているとき ----


def test_mac_does_not_swap_while_another_instance_runs(tmp_path):
    target, home, staging, plan = mac_apply_place(tmp_path)
    (target / "Contents" / "MacOS").mkdir(parents=True, exist_ok=True)
    (target / "Contents" / "MacOS" / "CommandPilot").write_bytes(b"old")
    ops, launcher, _clock = make_ops()
    ops.other_running = lambda app: True
    assert apply.main(plan, ops=ops, version=NEW, home=home) == apply.EXIT_FAILED
    assert (target / "Contents" / "MacOS" / "CommandPilot").read_bytes() == b"old"
    assert not list(target.parent.glob(".CommandPilot-*-backup.app"))
    assert any("--update-failed" in " ".join(call[0]) for call in launcher.calls)


def test_the_real_check_finds_a_process_under_the_app(monkeypatch, tmp_path):
    app = tmp_path / "CommandPilot.app"

    class Done:
        returncode = 0
        stdout = f"/usr/bin/x\n{app}/Contents/MacOS/commandpilot-cli\n".encode()

    monkeypatch.setattr(apply.subprocess, "run", lambda *a, **k: Done())
    assert apply._other_running_in(app)
    assert not apply._other_running_in(tmp_path / "Other.app")
