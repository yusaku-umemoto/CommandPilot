"""新しい版の確認（REQ-89 / ADR-0043 決定1・2）：版の書き場所・確認の部品（偽の応答）・送る要求・転送の断り・入れ方・開いてよいページ。

本物のネットワークには接続しない（接続する関数 fetch・開く部品・ブラウザーは偽物。tests/conftest.py の安全網も効く）。値はすべて架空。
"""

from __future__ import annotations

import http.client
import json
import re
import ssl
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import commandpilot
from commandpilot import __version__
from commandpilot.update import check
from commandpilot.update.check import (
    RELEASE_PAGE_PREFIX,
    RELEASES_LATEST_URL,
    RELEASES_PAGE_URL,
    UpdateStatus,
    check_latest,
    default_fetch,  # モジュールを読んだときの本物（conftest はモジュールの default_fetch を差し替える）
    install_kind,
    open_release_page,
    parse_version,
)

ROOT = Path(__file__).resolve().parent.parent

NEWER_TAG = "v9.8.7"  # 今の版よりずっと新しい、架空の版
TAG_URL = "https://github.com/yusaku-umemoto/CommandPilot/releases/tag/v9.8.7"


def release(**changes) -> dict:
    data = {"tag_name": NEWER_TAG, "html_url": TAG_URL, "published_at": "2026-12-01T09:30:00Z", "body": "架空の変更の内容", "assets": []}
    data.update(changes)
    return {key: value for key, value in data.items() if value is not ...}


def fetch_of(answer: bytes | dict | None = None, raises: BaseException | None = None):
    urls: list[str] = []
    body = answer if isinstance(answer, bytes) else json.dumps(answer if answer is not None else release()).encode("utf-8")

    def fetch(url: str) -> bytes:
        urls.append(url)
        if raises is not None:
            raise raises
        return body

    fetch.urls = urls  # type: ignore[attr-defined]
    return fetch


def http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(RELEASES_LATEST_URL, code, "架空の誤り", None, None)  # type: ignore[arg-type]


# --- 1. 版は1か所 ---


def test_the_version_is_written_only_in_the_package_and_pyproject_reads_it_from_there():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "version" not in data["project"]
    assert "version" in data["project"]["dynamic"]
    assert data["tool"]["setuptools"]["dynamic"]["version"]["attr"] == "commandpilot.__version__"
    assert parse_version(commandpilot.__version__) is not None and not commandpilot.__version__.startswith("v")
    source = (ROOT / "src" / "commandpilot" / "__init__.py").read_text(encoding="utf-8")
    assert re.findall(r'^__version__ = "(\d+\.\d+\.\d+)"$', source, re.MULTILINE) == [commandpilot.__version__]


def test_the_packaging_tool_reads_the_same_version():
    import importlib.util

    spec = importlib.util.spec_from_file_location("release_common_for_update_test", ROOT / "packaging" / "release_common.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.read_version() == __version__


# --- 2. 確認の結果（偽の応答） ---


def test_the_constants_are_the_decided_ones():
    assert RELEASES_LATEST_URL == "https://api.github.com/repos/yusaku-umemoto/CommandPilot/releases/latest"
    assert RELEASES_PAGE_URL == "https://github.com/yusaku-umemoto/CommandPilot/releases"
    assert RELEASE_PAGE_PREFIX == "https://github.com/yusaku-umemoto/CommandPilot/"
    assert check.API_PREFIX == "https://api.github.com/" and check.TIMEOUT_SECONDS == 10 and check.MAX_BODY_BYTES == 1024 * 1024


def test_a_newer_release_is_reported_with_its_details():
    fetch = fetch_of()
    status = check_latest("0.1.0", fetch)
    assert fetch.urls == [RELEASES_LATEST_URL]
    assert status == UpdateStatus(state="newer", current="0.1.0", latest="9.8.7", published="2026-12-01", notes="架空の変更の内容", page_url=TAG_URL)


def test_the_same_version_is_the_latest():
    status = check_latest("9.8.7", fetch_of())
    assert status.state == "latest" and status.reason is None and status.latest == "9.8.7"


NOT_FOUND = "公開されている版が見つかりません"
BUSY = "GitHub が混み合っています"
FAILED = "確認できませんでした"


@pytest.mark.parametrize(
    ("raises", "reason"),
    [
        (http_error(404), NOT_FOUND),
        (http_error(403), BUSY),
        (http_error(429), BUSY),
        (http_error(500), FAILED),
        (http_error(502), FAILED),
        (urllib.error.URLError("接続できない（架空）"), FAILED),
        (TimeoutError("時間切れ（架空）"), FAILED),
        (ConnectionResetError("切れた（架空）"), FAILED),
        (http.client.IncompleteRead(b"x"), FAILED),
        (check.ResponseTooLarge(), FAILED),
        (check.BlockedUrl("外（架空）"), FAILED),
    ],
)
def test_errors_while_fetching_become_the_decided_reason_texts(raises, reason):
    status = check_latest("0.1.0", fetch_of(raises=raises))
    assert status == UpdateStatus(state="unavailable", current="0.1.0", reason=reason)


@pytest.mark.parametrize(
    "answer",
    [b"<html>not json</html>", b"\xff\xfe", b"", json.dumps(["v9.8.7"]).encode(), json.dumps(release(tag_name="latest")).encode(),
     json.dumps(release(tag_name="v9.8.7-beta")).encode(), json.dumps(release(tag_name=None)).encode(), json.dumps(release(tag_name=...)).encode()],
)
def test_answers_in_a_wrong_shape_become_the_failed_reason(answer):
    status = check_latest("0.1.0", fetch_of(answer))
    assert status.state == "unavailable" and status.reason == FAILED


def test_the_reason_texts_follow_the_screen_wording_rule():
    for text in (check.REASON_NOT_FOUND, check.REASON_BUSY, check.REASON_FAILED, check.REASON_BLOCKED_URL):
        assert not re.search("確かめ|つな(?:ぐ|い|が)|知らせ|窓|部品|鍵", text), text
    assert (check.REASON_NOT_FOUND, check.REASON_BUSY, check.REASON_FAILED) == (NOT_FOUND, BUSY, FAILED)


def test_an_unreadable_current_version_does_not_connect():
    fetch = fetch_of()
    assert check_latest("0.1.0-dev", fetch).reason == FAILED
    assert fetch.urls == []


def test_the_safety_net_keeps_tests_off_the_network():
    assert check.default_fetch is not default_fetch  # conftest の no_update_network が差し替えている
    assert check_latest("0.1.0").reason == FAILED


# --- 3. 既定の接続（開く部品は偽物。本物には接続しない） ---


class FakeResponse:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self.body = body
        self.status = status
        self.asked: list[int] = []
        self.headers: dict = {}

    def read(self, amount: int = -1) -> bytes:
        self.asked.append(amount)
        return self.body if amount < 0 else self.body[:amount]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeHttps(urllib.request.HTTPSHandler):
    """HTTPS の部品の偽物：本物に接続せず、決めた応答を返す。送られた要求と待ち時間を残す。応答は (状態コード, ヘッダー, 本文) の並びで順に返す。"""

    def __init__(self, answers: list[tuple[int, dict, bytes]]) -> None:
        super().__init__()
        self.answers = list(answers)
        self.requests: list[urllib.request.Request] = []

    def https_open(self, req):  # noqa: ANN001
        self.requests.append(req)
        code, headers, body = self.answers.pop(0)
        import email.message
        import io

        message = email.message.Message()
        for name, value in headers.items():
            message[name] = value
        response = urllib.response.addinfourl(io.BytesIO(body), message, req.full_url, code)
        response.msg = "架空"  # type: ignore[attr-defined]
        return response


@pytest.fixture
def fake_https(monkeypatch):
    def make(answers):
        handler = FakeHttps(answers)
        monkeypatch.setattr(check, "build_opener", lambda https_handler=None: urllib.request.build_opener(handler, check._ApiOnlyRedirects))
        return handler

    return make


def test_the_default_fetch_sends_a_get_with_three_headers_and_only_the_version(fake_https):
    handler = fake_https([(200, {}, b'{"tag_name": "v0.1.0"}')])
    assert default_fetch(RELEASES_LATEST_URL) == b'{"tag_name": "v0.1.0"}'
    [request] = handler.requests
    assert request.full_url == RELEASES_LATEST_URL and request.get_method() == "GET" and request.data is None
    headers = {name.lower(): value for name, value in request.header_items()}
    assert headers.pop("host") == "api.github.com"  # Host は urllib が付ける（送り先の名前そのもの）
    assert headers == {"accept": "application/vnd.github+json", "x-github-api-version": "2022-11-28", "user-agent": f"CommandPilot/{__version__}"}
    assert "authorization" not in headers and "cookie" not in headers


def test_nothing_but_the_version_can_get_into_the_request(fake_https, tmp_path, monkeypatch):
    # 設定・機器の名前・環境変数の値があっても、送る要求には入らない
    monkeypatch.setenv("COMMANDPILOT_DATA", str(tmp_path / "秘密のデータ"))
    handler = fake_https([(200, {}, b"{}")])
    default_fetch(RELEASES_LATEST_URL)
    [request] = handler.requests
    sent = repr(request.header_items()) + request.full_url + repr(request.data)
    assert "秘密のデータ" not in sent and str(tmp_path) not in sent


def test_the_default_fetch_reads_at_most_one_megabyte_plus_one_and_refuses_a_bigger_body(monkeypatch):
    response = FakeResponse(b"x" * (1024 * 1024 + 1))

    class Opener:
        def open(self, request, timeout=None):  # noqa: ANN001
            self.timeout = timeout
            return response

    opener = Opener()
    monkeypatch.setattr(check, "build_opener", lambda https_handler=None: opener)
    with pytest.raises(check.ResponseTooLarge):
        default_fetch(RELEASES_LATEST_URL)
    assert response.asked == [1024 * 1024 + 1] and opener.timeout == 10  # 待ちは 10 秒
    assert check_latest("0.1.0", default_fetch).reason == FAILED
    exact = FakeResponse(b"y" * (1024 * 1024))
    monkeypatch.setattr(check, "build_opener", lambda https_handler=None: type("O", (), {"open": lambda self, r, timeout=None: exact})())
    assert default_fetch(RELEASES_LATEST_URL) == b"y" * (1024 * 1024)


def test_the_default_fetch_connects_only_to_the_github_api(fake_https):
    handler = fake_https([])
    for url in ("https://example.invalid/releases/latest", "http://api.github.com/repos/x", "https://api.github.com.example.invalid/", ""):
        with pytest.raises(ValueError):
            default_fetch(url)
    assert handler.requests == []


def test_a_redirect_to_outside_the_github_api_is_refused(fake_https):
    handler = fake_https([(302, {"Location": "https://example.invalid/evil"}, b""), (200, {}, b"{}")])
    with pytest.raises(check.BlockedUrl):
        default_fetch(RELEASES_LATEST_URL)
    assert [r.full_url for r in handler.requests] == [RELEASES_LATEST_URL]  # 外へは1回も送っていない
    status = check_latest("0.1.0", default_fetch)
    assert status.state == "unavailable" and status.reason == FAILED


def test_a_redirect_that_stays_inside_the_github_api_is_followed(fake_https):
    inside = "https://api.github.com/repositories/1/releases/latest"
    handler = fake_https([(302, {"Location": inside}, b""), (200, {}, b'{"tag_name": "v0.1.0"}')])
    assert default_fetch(RELEASES_LATEST_URL) == b'{"tag_name": "v0.1.0"}'
    assert [r.full_url for r in handler.requests] == [RELEASES_LATEST_URL, inside]
    assert all(r.get_method() == "GET" for r in handler.requests)


def test_a_redirect_to_a_lookalike_host_is_refused(fake_https):
    for target in ("https://api.github.com.example.invalid/x", "http://api.github.com/x", "https://github.com/yusaku-umemoto/CommandPilot/releases"):
        handler = fake_https([(302, {"Location": target}, b"")])
        with pytest.raises(check.BlockedUrl):
            default_fetch(RELEASES_LATEST_URL)
        assert len(handler.requests) == 1


def test_the_real_opener_uses_the_tls_context_and_no_token():
    opener = check.build_opener()
    handlers = [type(h).__name__ for h in opener.handlers]
    assert "HTTPSHandler" in handlers and "_ApiOnlyRedirects" in handlers and "HTTPRedirectHandler" not in handlers
    assert isinstance(check.ssl_context(), ssl.SSLContext)
    source = (ROOT / "src" / "commandpilot" / "update" / "check.py").read_text(encoding="utf-8")
    assert "Authorization" not in source.replace("Authorization は付けない", "")


# --- 4. 入れ方・開いてよいページ ---


@pytest.mark.parametrize(
    ("frozen", "platform", "kind"),
    [(True, "win32", "windows_zip"), (True, "darwin", "mac_app"), (False, "darwin", "source"), (False, "win32", "source"), (True, "linux", "source")],
)
def test_install_kind(monkeypatch, frozen, platform, kind):
    monkeypatch.setattr(check, "_runtime", lambda: (frozen, platform))
    assert install_kind() == kind


def test_only_pages_under_the_prefix_are_opened():
    opened: list[str] = []
    assert open_release_page(RELEASES_PAGE_URL + "/tag/v9.8.7", opened.append) is True
    assert open_release_page(TAG_URL, opened.append) is True
    for url in ("https://github.com/yusaku-umemoto/DriftPilot/releases", "https://example.invalid/", "http://github.com/yusaku-umemoto/CommandPilot/",
                RELEASE_PAGE_PREFIX + "x y", RELEASE_PAGE_PREFIX + "x\n", "file:///etc/passwd", None, 12, ""):
        assert open_release_page(url, opened.append) is False
    assert opened == [RELEASES_PAGE_URL + "/tag/v9.8.7", TAG_URL]


# --- 5. 何も残さない・関所を通さない ---


def test_checking_leaves_no_file_behind(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    check_latest("0.1.0", fetch_of())
    assert list(tmp_path.rglob("*")) == []


def test_the_check_does_not_use_the_llm_gateway_or_the_logs():
    source = (ROOT / "src" / "commandpilot" / "update" / "check.py").read_text(encoding="utf-8")
    for word in ("commandpilot.llm", "commandpilot.safety", "audit", "logging", "print("):
        assert word not in source, word
