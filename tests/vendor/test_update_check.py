"""写した新しい版の確認（DriftPilot 29bd154 の src/driftpilot/update/check.py。vendor.toml の driftpilot-update-check）の契約の試験。

写し元の tests/test_req252_update_check.py の、確認の部品の部分（版の読み方・結果の3つ・本文の整え方・入れ方・開いてよいページ）を、
CommandPilot の値（URL・User-Agent・理由の文）で書いたもの。写し元の試験は DriftPilot の画面・設定に依存するので、そのままは写さない。
本物のネットワークには接続しない（接続する関数は偽物）。値はすべて架空。
"""

from __future__ import annotations

import json

import pytest

from commandpilot.update import check
from commandpilot.update.check import (
    RELEASES_LATEST_URL,
    RELEASES_PAGE_URL,
    Asset,
    UpdateStatus,
    check_latest,
    parse_version,
)

TAG_URL = "https://github.com/yusaku-umemoto/CommandPilot/releases/tag/v0.2.0"
NOTES = "架空の変更の内容\n- 新しい版の確認を足しました\n<b>太字にしない</b>"


def release(**changes) -> dict:
    data = {
        "tag_name": "v0.2.0",
        "html_url": TAG_URL,
        "published_at": "2026-11-01T09:30:00Z",
        "body": NOTES,
        "assets": [
            {"name": "CommandPilot-0.2.0-windows-x64.zip",
             "browser_download_url": "https://github.com/yusaku-umemoto/CommandPilot/releases/download/v0.2.0/CommandPilot-0.2.0-windows-x64.zip", "size": 12345678},
            {"name": "SHA256SUMS.txt",
             "browser_download_url": "https://github.com/yusaku-umemoto/CommandPilot/releases/download/v0.2.0/SHA256SUMS.txt", "size": 256},
        ],
    }
    data.update(changes)
    return {key: value for key, value in data.items() if value is not ...}


class Fetch:
    def __init__(self, answer=None) -> None:
        self.answer = answer if isinstance(answer, bytes) else json.dumps(answer if answer is not None else release()).encode("utf-8")
        self.urls: list[str] = []

    def __call__(self, url: str) -> bytes:
        self.urls.append(url)
        return self.answer


@pytest.mark.parametrize(("text", "expected"), [("0.2.0", (0, 2, 0)), ("v0.2.0", (0, 2, 0)), ("v10.20.30", (10, 20, 30))])
def test_parse_version_reads_two_forms(text, expected):
    assert parse_version(text) == expected


@pytest.mark.parametrize("text", ["0.2", "v0.2.0-beta", "latest", "", "V0.2.0", " 0.2.0", "0.2.0\n", "0.2.0.1", None, 2, ["0.2.0"]])
def test_parse_version_rejects_the_rest(text):
    assert parse_version(text) is None


def test_a_newer_release_is_reported_with_its_details():
    fetch = Fetch()
    status = check_latest("0.1.0", fetch)
    assert fetch.urls == [RELEASES_LATEST_URL]
    assert status == UpdateStatus(
        state="newer", current="0.1.0", latest="0.2.0", published="2026-11-01", notes=NOTES, page_url=TAG_URL,
        assets=(
            Asset("CommandPilot-0.2.0-windows-x64.zip",
                  "https://github.com/yusaku-umemoto/CommandPilot/releases/download/v0.2.0/CommandPilot-0.2.0-windows-x64.zip", 12345678),
            Asset("SHA256SUMS.txt", "https://github.com/yusaku-umemoto/CommandPilot/releases/download/v0.2.0/SHA256SUMS.txt", 256),
        ),
        reason=None,
    )


@pytest.mark.parametrize(("tag", "current"), [("v0.1.0", "0.1.0"), ("0.1.0", "0.1.0"), ("v0.0.9", "0.1.0"), ("0.9.0", "0.10.0")])
def test_the_same_or_an_older_release_is_the_latest(tag, current):
    status = check_latest(current, Fetch(release(tag_name=tag)))
    assert status.state == "latest" and status.reason is None
    assert status.latest == tag.removeprefix("v") and status.current == current


def test_version_numbers_are_compared_as_numbers():
    assert check_latest("0.9.0", Fetch(release(tag_name="v0.10.0"))).state == "newer"
    assert check_latest("1.0.0", Fetch(release(tag_name="v0.99.99"))).state == "latest"


def test_the_notes_are_cut_at_2000_characters():
    long = "あ" * 1990 + "いうえおかきくけこさしすせそ"
    status = check_latest("0.1.0", Fetch(release(body=long)))
    assert len(status.notes) == 2000 and status.notes == long[:1999] + "…"
    exact = "x" * 2000
    assert check_latest("0.1.0", Fetch(release(body=exact))).notes == exact
    assert check_latest("0.1.0", Fetch(release(body=None))).notes == ""
    assert check_latest("0.1.0", Fetch(release(body=...))).notes == ""


@pytest.mark.parametrize("html_url", [..., "", None, 12])
def test_a_missing_html_url_falls_back_to_the_releases_page(html_url):
    assert check_latest("0.1.0", Fetch(release(html_url=html_url))).page_url == RELEASES_PAGE_URL


@pytest.mark.parametrize("published", [..., None, "", "yesterday", 20261101])
def test_an_unreadable_published_date_is_none(published):
    assert check_latest("0.1.0", Fetch(release(published_at=published))).published is None


def test_only_well_formed_assets_are_read():
    good = {"name": "a.dmg", "browser_download_url": "https://github.com/yusaku-umemoto/CommandPilot/releases/download/v0.2.0/a.dmg", "size": 7}
    assets = [good, {**good, "size": True}, {**good, "size": "7"}, {**good, "name": None},
              {key: value for key, value in good.items() if key != "browser_download_url"}, "a.dmg", None]
    assert check_latest("0.1.0", Fetch(release(assets=assets))).assets == (Asset("a.dmg", good["browser_download_url"], 7),)
    for value in ({"name": "x"}, "x", None, ...):
        assert check_latest("0.1.0", Fetch(release(assets=value))).assets == ()


def test_the_default_fetch_is_read_when_called_so_a_test_can_replace_it(monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr(check, "default_fetch", lambda url: seen.append(url) or json.dumps(release()).encode())
    assert check_latest("0.1.0").state == "newer"
    assert seen == [RELEASES_LATEST_URL]


def test_the_copy_says_where_it_came_from():
    source = (check.__file__ and open(check.__file__, encoding="utf-8").read()) or ""
    assert "DriftPilot の src/driftpilot/update/ から写した（コミット 29bd154" in source
