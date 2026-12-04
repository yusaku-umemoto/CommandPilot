"""版を 1 か所にし、新しい版を確かめる「更新」タブと起動時の知らせ(REQ-252 / ADR-0188 決定1・2)。

本物のネットワークにはつながない(つなぐ関数 fetch・urlopen・webbrowser.open は偽物。conftest の no_update_network も効く)。
窓は開かない(偽の窓)。設定は一時フォルダ。Release の中身(版・日付・変更の内容・配る物)はすべて架空。

1. pyproject.toml の版の書き方
2. parse_version
3. check_latest(偽の fetch)
4. 誤りの対応(§3 の表の文)
5. 既定の fetch のヘッダーと待ち時間
6. install_kind
7. 設定の窓の「更新」タブ
8. 起動したときの確かめと知らせ
9. 「Releases のページを開く」で開く URL
"""

import inspect
import json
import re
import ssl
import threading
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import driftpilot
from driftpilot import __version__
from driftpilot.gui_web import session as session_module
from driftpilot.gui_web.batch_api import CHANGED_EVENT as BATCH_CHANGED
from driftpilot.gui_web.batch_api import BatchApi
from driftpilot.gui_web.compare_api import CHANGED_EVENT as COMPARE_CHANGED
from driftpilot.gui_web.compare_api import CompareApi
from driftpilot.gui_web.session import WebSession
from driftpilot.gui_web.settings_api import VIEW_EVENT, SettingsApi
from driftpilot.llm_settings import CONFIG_TEMPLATE, auto_update_check_enabled, auto_update_check_of
from driftpilot.messages import (
    CONFIG_CHANGED_ELSEWHERE,
    CONFIG_NOT_CHANGED,
    CONFIG_SAVE_TITLE,
    GUI_WEB_TEXTS,
    UPDATE_SOURCE_NOTE,
    config_saved,
    gui_web_call_failed,
)
from driftpilot.update import check
from driftpilot.update.check import (
    RELEASE_PAGE_PREFIX,
    RELEASES_LATEST_URL,
    RELEASES_PAGE_URL,
    Asset,
    UpdateStatus,
    check_latest,
    default_fetch,  # モジュールを読んだときの本物(conftest はモジュールの default_fetch を差し替える)
    install_kind,
    open_release_page,
    parse_version,
)
from tests.test_gui_web_batch import (  # noqa: F401 - where・no_auto_compare は pytest の fixture
    FakeClient,
    FakeSettingsApi,
    FakeWindow,
    Opener,
    no_auto_compare,
    view_of,
    where,
)
from tests.test_gui_web_settings import form as settings_form
from tests.test_gui_web_settings import user_file, write
from tests.test_req227_settings_window import Page

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "driftpilot" / "gui_web" / "static"
SETTINGS_HTML = (STATIC / "settings.html").read_text(encoding="utf-8")
SETTINGS_JS = (STATIC / "js" / "settings.js").read_text(encoding="utf-8")
COMPARE_HTML = (STATIC / "compare.html").read_text(encoding="utf-8")
COMPARE_JS = (STATIC / "js" / "compare.js").read_text(encoding="utf-8")
BATCH_HTML = (STATIC / "batch.html").read_text(encoding="utf-8")
BATCH_JS = (STATIC / "js" / "batch.js").read_text(encoding="utf-8")

# HTML として読む書き方(static/js/dom.js の決まり。どれも使わない)
HTML_SINKS = ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "createContextualFragment")

TAG_URL = "https://github.com/yusaku-umemoto/DriftPilot/releases/tag/v0.2.0"
NEWER_TAG = "v9.8.7"  # 今の版よりずっと新しい、架空の版(版を上げても「新しい版がある」になる)
NOTES = "架空の変更の内容\n- 新しい版の確かめを足しました\n<b>太字にしない</b>"


def release(**changes) -> dict:
    """GitHub の releases/latest の答え(使う欄だけ。値は架空)。changes の値が ... の欄は消す。"""
    data = {
        "tag_name": "v0.2.0",
        "html_url": TAG_URL,
        "published_at": "2026-11-01T09:30:00Z",
        "body": NOTES,
        "assets": [
            {
                "name": "DriftPilot-0.2.0-windows-x64.zip",
                "browser_download_url": "https://github.com/yusaku-umemoto/DriftPilot/releases/download/v0.2.0/DriftPilot-0.2.0-windows-x64.zip",
                "size": 12345678,
            },
            {
                "name": "SHA256SUMS.txt",
                "browser_download_url": "https://github.com/yusaku-umemoto/DriftPilot/releases/download/v0.2.0/SHA256SUMS.txt",
                "size": 256,
            },
        ],
    }
    data.update(changes)
    return {key: value for key, value in data.items() if value is not ...}


class Fetch:
    """偽の fetch。呼ばれた URL を残し、answer(バイト列)を返すか、raises を上げる。"""

    def __init__(self, answer=None, raises: BaseException | None = None, during=None) -> None:
        self.answer = json.dumps(answer if answer is not None else release()).encode("utf-8") if not isinstance(answer, bytes) else answer
        self.raises = raises
        self.during = during  # 呼ばれている最中に動かす関数(確かめている最中の状態を見る)
        self.urls: list[str] = []

    def __call__(self, url: str) -> bytes:
        self.urls.append(url)
        if self.during is not None:
            self.during()
        if self.raises is not None:
            raise self.raises
        return self.answer


def refusing_fetch(calls: list):
    """呼ばれたら印を残して失敗する fetch(呼ばれないことを確かめる)。"""

    def fetch(url):
        calls.append(url)
        raise AssertionError(f"つないではいけない: {url}")

    return fetch


def http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(RELEASES_LATEST_URL, code, "架空の誤り", None, None)


# --- 1. pyproject.toml の版の書き方(決定1) ---


def test_version_is_written_only_in_the_package():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "version" not in data["project"]
    assert "version" in data["project"]["dynamic"]
    assert data["tool"]["setuptools"]["dynamic"]["version"]["attr"] == "driftpilot.__version__"
    # 版の値は固定しない(版を上げるたびに直さなくてよい形)。X.Y.Z の形で、v は付けない
    assert parse_version(driftpilot.__version__) is not None
    assert not driftpilot.__version__.startswith("v")
    # setuptools がコードを動かさずに読める、文字をそのまま書いた 1 行がちょうど 1 つあり、値が __version__ と同じ
    source = (ROOT / "src" / "driftpilot" / "__init__.py").read_text(encoding="utf-8")
    assert re.findall(r'^__version__ = "(\d+\.\d+\.\d+)"$', source, re.MULTILINE) == [driftpilot.__version__]


def test_packaging_scripts_still_read_the_version_from_metadata():
    # 変えなくてよい所(importlib.metadata で読む。入れ直したときのメタデータの版は __version__ から決まる)
    assert "m.version('driftpilot')" in (ROOT / "packaging" / "build_windows.ps1").read_text(encoding="utf-8")
    assert "m.version(\"driftpilot\")" in (ROOT / "packaging" / "build_mac.sh").read_text(encoding="utf-8")


# --- 2. parse_version ---


@pytest.mark.parametrize(("text", "expected"), [("0.2.0", (0, 2, 0)), ("v0.2.0", (0, 2, 0)), ("v10.20.30", (10, 20, 30))])
def test_parse_version_reads_two_forms(text, expected):
    assert parse_version(text) == expected


@pytest.mark.parametrize("text", ["0.2", "v0.2.0-beta", "latest", "", "V0.2.0", " 0.2.0", "0.2.0\n", "0.2.0.1", None, 2, ["0.2.0"]])
def test_parse_version_rejects_the_rest(text):
    assert parse_version(text) is None


# --- 3. check_latest(偽の fetch) ---


def test_newer_release_is_reported_with_its_details():
    fetch = Fetch()
    status = check_latest("0.1.0", fetch)
    assert fetch.urls == [RELEASES_LATEST_URL]
    assert status == UpdateStatus(
        state="newer",
        current="0.1.0",
        latest="0.2.0",
        published="2026-11-01",
        notes=NOTES,
        page_url=TAG_URL,
        assets=(
            Asset(
                "DriftPilot-0.2.0-windows-x64.zip",
                "https://github.com/yusaku-umemoto/DriftPilot/releases/download/v0.2.0/DriftPilot-0.2.0-windows-x64.zip",
                12345678,
            ),
            Asset("SHA256SUMS.txt", "https://github.com/yusaku-umemoto/DriftPilot/releases/download/v0.2.0/SHA256SUMS.txt", 256),
        ),
        reason=None,
    )


@pytest.mark.parametrize(("tag", "current"), [("v0.1.0", "0.1.0"), ("0.1.0", "0.1.0"), ("v0.0.9", "0.1.0"), ("0.9.0", "0.10.0")])
def test_same_or_older_release_is_latest(tag, current):
    status = check_latest(current, Fetch(release(tag_name=tag)))
    assert status.state == "latest" and status.reason is None
    assert status.latest == tag.removeprefix("v") and status.current == current


def test_version_numbers_are_compared_as_numbers():
    assert check_latest("0.9.0", Fetch(release(tag_name="v0.10.0"))).state == "newer"
    assert check_latest("1.0.0", Fetch(release(tag_name="v0.99.99"))).state == "latest"


def test_notes_are_cut_at_2000_characters():
    long = "あ" * 1990 + "いうえおかきくけこさしすせそ"
    status = check_latest("0.1.0", Fetch(release(body=long)))
    assert len(status.notes) == 2000 and status.notes == long[:1999] + "…"
    exact = "x" * 2000
    assert check_latest("0.1.0", Fetch(release(body=exact))).notes == exact
    assert check_latest("0.1.0", Fetch(release(body=None))).notes == ""
    assert check_latest("0.1.0", Fetch(release(body=...))).notes == ""


@pytest.mark.parametrize("html_url", [..., "", None, 12])
def test_missing_html_url_falls_back_to_the_releases_page(html_url):
    assert check_latest("0.1.0", Fetch(release(html_url=html_url))).page_url == RELEASES_PAGE_URL


@pytest.mark.parametrize("published", [..., None, "", "yesterday", 20261101])
def test_unreadable_published_date_is_none(published):
    assert check_latest("0.1.0", Fetch(release(published_at=published))).published is None


def test_only_well_formed_assets_are_read():
    good = {"name": "a.dmg", "browser_download_url": "https://github.com/yusaku-umemoto/DriftPilot/releases/download/v0.2.0/a.dmg", "size": 7}
    assets = [
        good,
        {**good, "size": True},  # 真偽値は数にしない
        {**good, "size": "7"},
        {**good, "name": None},
        {key: value for key, value in good.items() if key != "browser_download_url"},
        "a.dmg",
        None,
    ]
    status = check_latest("0.1.0", Fetch(release(assets=assets)))
    assert status.assets == (Asset("a.dmg", good["browser_download_url"], 7),)
    for value in ({"name": "x"}, "x", None, ...):
        assert check_latest("0.1.0", Fetch(release(assets=value))).assets == ()


# --- 4. 誤りの対応(§3 の表) ---


NOT_FOUND = "公開されている版が見つかりません"
BUSY = "GitHub が混み合っています。しばらくしてから確かめてください"
UNREACHABLE = "GitHub につながりませんでした。ネットワークとプロキシの設定を確かめてください"
UNREADABLE = "GitHub の答えを読めませんでした"


@pytest.mark.parametrize(
    ("raises", "reason"),
    [
        (http_error(404), NOT_FOUND),
        (http_error(403), BUSY),
        (http_error(429), BUSY),
        (http_error(500), "GitHub から答えがありませんでした（HTTP 500）"),
        (http_error(502), "GitHub から答えがありませんでした（HTTP 502）"),
        (urllib.error.URLError("つながらない（架空）"), UNREACHABLE),
        (TimeoutError("時間切れ（架空）"), UNREACHABLE),
        (ConnectionResetError("切れた（架空）"), UNREACHABLE),
    ],
)
def test_errors_while_fetching_become_the_reason_texts(raises, reason):
    status = check_latest("0.1.0", Fetch(raises=raises))
    assert status == UpdateStatus(state="unavailable", current="0.1.0", reason=reason)
    assert status.latest is None and status.published is None and status.notes == "" and status.assets == ()
    assert status.page_url == RELEASES_PAGE_URL


@pytest.mark.parametrize(
    "answer",
    [
        b"<html>not json</html>",
        b"\xff\xfe",
        b"",
        json.dumps(["v0.2.0"]).encode(),
        json.dumps(release(tag_name="latest")).encode(),
        json.dumps(release(tag_name="v0.2.0-beta")).encode(),
        json.dumps(release(tag_name=None)).encode(),
        json.dumps(release(tag_name=...)).encode(),
    ],
)
def test_unreadable_answers_become_the_reason_text(answer):
    status = check_latest("0.1.0", Fetch(answer))
    assert status.state == "unavailable" and status.reason == UNREADABLE


def test_unreadable_current_version_does_not_connect():
    fetch = Fetch()
    assert check_latest("0.1.0-dev", fetch).reason == UNREADABLE
    assert fetch.urls == []


def test_reason_texts_live_in_messages():
    from driftpilot import messages

    assert messages.UPDATE_REASON_NOT_FOUND == NOT_FOUND
    assert messages.UPDATE_REASON_BUSY == BUSY
    assert messages.UPDATE_REASON_UNREACHABLE == UNREACHABLE
    assert messages.UPDATE_REASON_UNREADABLE == UNREADABLE
    assert messages.update_reason_http(418) == "GitHub から答えがありませんでした（HTTP 418）"


def test_the_safety_net_keeps_tests_off_the_network():
    # conftest の no_update_network: fetch を省くと、つながずに「つながりませんでした」になる
    assert check.default_fetch is not default_fetch
    assert check_latest("0.1.0").reason == UNREACHABLE


# --- 5. 既定の fetch(urlopen は偽物。本物にはつながない) ---


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self.body = body
        self.asked: list[int] = []

    def read(self, amount: int = -1) -> bytes:
        self.asked.append(amount)
        return self.body if amount < 0 else self.body[:amount]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_default_fetch_sends_only_the_version_with_a_10_second_timeout(monkeypatch):
    calls = []
    response = FakeResponse(b'{"tag_name": "v0.1.0"}')
    context = ssl.create_default_context()
    monkeypatch.setattr(check, "ssl_context", lambda: context)

    def fake_urlopen(request, *, timeout, context):
        calls.append((request, timeout, context))
        return response

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    assert default_fetch(RELEASES_LATEST_URL) == b'{"tag_name": "v0.1.0"}'
    [(request, timeout, used)] = calls
    assert request.full_url == RELEASES_LATEST_URL and request.get_method() == "GET" and request.data is None
    headers = {name.lower(): value for name, value in request.header_items()}
    assert headers == {
        "accept": "application/vnd.github+json",
        "x-github-api-version": "2022-11-28",
        "user-agent": f"DriftPilot/{__version__}",
    }
    assert timeout == 10 and used is context
    assert response.asked == [1024 * 1024 + 1]  # 1 MB より 1 バイト多くだけ読む


def test_default_fetch_uses_the_shared_tls_context(monkeypatch):
    seen = []
    monkeypatch.setattr(urllib.request, "urlopen", lambda request, *, timeout, context: seen.append(context) or FakeResponse(b"{}"))
    default_fetch(RELEASES_LATEST_URL)
    assert isinstance(seen[0], ssl.SSLContext)
    assert "ssl_context()" in inspect.getsource(default_fetch)
    assert "Authorization" not in inspect.getsource(check)  # 認証のトークンは使わない


def test_default_fetch_rejects_a_body_over_1_mb(monkeypatch):
    big = b"x" * (1024 * 1024 + 1)
    monkeypatch.setattr(urllib.request, "urlopen", lambda request, *, timeout, context: FakeResponse(big))
    with pytest.raises(check.ResponseTooLarge):
        default_fetch(RELEASES_LATEST_URL)
    assert check_latest("0.1.0", default_fetch).reason == UNREADABLE
    exact = b"y" * (1024 * 1024)
    monkeypatch.setattr(urllib.request, "urlopen", lambda request, *, timeout, context: FakeResponse(exact))
    assert default_fetch(RELEASES_LATEST_URL) == exact


def test_default_fetch_connects_only_to_the_github_api(monkeypatch):
    calls = []
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: calls.append(a))
    for url in ("https://example.invalid/releases/latest", "http://api.github.com/repos/x", "https://api.github.com.example.invalid/"):
        with pytest.raises(ValueError):
            default_fetch(url)
    assert calls == []


def test_http_errors_from_urlopen_are_mapped(monkeypatch):
    def fail(request, *, timeout, context):
        raise http_error(404)

    monkeypatch.setattr(urllib.request, "urlopen", fail)
    assert check_latest("0.1.0", default_fetch).reason == NOT_FOUND


# --- 6. install_kind ---


@pytest.mark.parametrize(
    ("runtime", "kind"),
    [
        ((True, "win32"), "windows_zip"),
        ((True, "darwin"), "mac_app"),
        ((False, "win32"), "source"),
        ((False, "darwin"), "source"),
        ((True, "linux"), "source"),
    ],
)
def test_install_kind(monkeypatch, runtime, kind):
    monkeypatch.setattr(check, "_runtime", lambda: runtime)
    assert install_kind() == kind


def test_install_kind_in_tests_is_source():
    assert install_kind() == "source"


# --- 7. 設定の窓の「更新」タブ ---


UPDATE_ITEMS = (
    "update-current",
    "check-update",
    "update-result",
    "update-notes",
    # REQ-253 §7 の「更新する」「やめる」と進み具合(依頼書の許可で名前を足した)
    "start-update",
    "cancel-update",
    "update-progress",
    "open-releases",
    "update-source-note",
    "auto-update-check",
    "save-update",
)


def test_tabs_and_html_have_the_update_tab_last():
    assert 'const TABS = ["profiles", "prompt", "auto", "raw", "file", "display", "voice", "update"];' in SETTINGS_JS  # REQ-256 で display を file と update の間に足した
    parsed = Page()
    parsed.feed(SETTINGS_HTML)
    tabs = [attrs for _tag, attrs, _up in parsed.tags if attrs.get("role") == "tab"]
    # REQ-341 で「音声入力」を display と update の間に足した(許可の範囲)
    assert tabs[-1]["id"] == "settings-tab-update" and tabs[-2]["id"] == "settings-tab-voice"
    assert tabs[-3]["id"] == "settings-tab-display" and tabs[-4]["id"] == "settings-tab-file"
    assert tabs[-1]["aria-controls"] == "settings-panel-update" and tabs[-1]["data-text"] == "settings.tab.update"
    assert GUI_WEB_TEXTS["settings.tab.update"] == "更新"
    panels = [attrs for _tag, attrs, _up in parsed.tags if attrs.get("role") == "tabpanel"]
    assert panels[-1]["id"] == "settings-panel-update" and "hidden" in panels[-1]


def test_update_panel_has_the_items_in_order():
    parsed = Page()
    parsed.feed(SETTINGS_HTML)
    inside = [attrs.get("id") for _tag, attrs, up in parsed.tags if "settings-panel-update" in up]
    assert [ident for ident in inside if ident in UPDATE_ITEMS] == list(UPDATE_ITEMS)
    texts = {attrs.get("data-text") for _tag, attrs, up in parsed.tags if "settings-panel-update" in up} - {None}
    assert texts == {
        "settings.tab.update",
        "settings.button.check_update",
        "settings.button.open_releases",
        "settings.config.auto_update_check",
        "settings.note.auto_update_check",
        "settings.button.save_config",
        # REQ-253 §7(依頼書の許可で名前を足した)
        "settings.button.start_update",
        "settings.button.cancel_update",
    }
    assert GUI_WEB_TEXTS["settings.button.check_update"] == "更新を確かめる"
    assert GUI_WEB_TEXTS["settings.button.open_releases"] == "Releases のページを開く"
    assert GUI_WEB_TEXTS["settings.config.auto_update_check"] == "起動したときに新しい版を確かめる（自動アップデートチェック）"
    assert GUI_WEB_TEXTS["settings.note.auto_update_check"] == (
        "オンにすると、起動のたびに GitHub（api.github.com）につなぎます。送るのは DriftPilot の版だけです"
    )
    assert GUI_WEB_TEXTS["settings.button.save_config"] == "保存"
    # 変更の内容は高さの決まった枠(.pilot-answer。8 行まで、超えると枠の中で送る)
    notes = next(attrs for _tag, attrs, _up in parsed.tags if attrs.get("id") == "update-notes")
    assert "pilot-answer" in notes["class"].split() and "hidden" in notes
    css = (STATIC / "pilot.css").read_text(encoding="utf-8")
    start = css.index("\n.pilot-answer {")
    rule = css[start : css.index("}", start)]
    assert "max-height" in rule and "overflow-y: auto" in rule


def test_update_texts_are_drawn_as_text_only():
    for sink in HTML_SINKS:
        assert sink not in SETTINGS_JS, sink
    start = SETTINGS_JS.index("function renderUpdate(update) {")
    body = SETTINGS_JS[start : SETTINGS_JS.index("\n}\n", start)]
    assert 'text($("update-notes"), update.notes);' in body
    assert 'text($("update-current"), update.current);' in body
    assert 'text($("update-source-note"), update.source_note);' in body
    assert '$("check-update").disabled = update.checking;' in body
    # 「保存」はほかの操作と同じく act で form() とチェックの値を渡す(打ちかけの欄を残すため)。開く URL は画面から渡さない
    assert 'bind("save-update", () => act("save_update_settings", $("auto-update-check").checked));' in SETTINGS_JS
    act_body = SETTINGS_JS[SETTINGS_JS.index("async function act(name, ...args) {") :]
    assert "await handle(await call(name, form(), ...args));" in act_body[: act_body.index("\n}\n")]
    assert 'call("open_releases_page")' in SETTINGS_JS and 'call("check_update")' in SETTINGS_JS
    form_body = SETTINGS_JS[SETTINGS_JS.index("function form() {") : SETTINGS_JS.index("\n}\n", SETTINGS_JS.index("function form() {"))]
    assert "update" not in form_body


def make_settings(where, **kw) -> tuple[SettingsApi, FakeWindow]:
    api = SettingsApi(**where, web_version="6.2.1", **kw)
    window = FakeWindow()
    api._attach(window)
    return api, window


def gui_section(where) -> dict:
    return tomllib.loads(user_file(where).read_text(encoding="utf-8")).get("gui", {})


def test_state_shows_the_current_version_and_reads_the_setting(where):
    api, _ = make_settings(where, install_kind_of=lambda: "windows_zip")
    update = view_of(api.state())["update"]
    assert update == {
        "current": f"今の版: {__version__}",
        "checking": False,
        "result": None,
        "notes": "",
        "source_note": None,
        "checked": False,
        "can_save": True,
        "fill": update["fill"],
        # REQ-253 §7 の「更新する」(依頼書の許可で名前を足した)
        "can_update": False,
        "preparing": False,
        "progress": "",
    }
    assert not user_file(where).exists()  # 開いただけでは作らない


def test_source_note_only_for_source_installs(where):
    for kind, expected in (("source", UPDATE_SOURCE_NOTE), ("windows_zip", None), ("mac_app", None)):
        api, _ = make_settings(where, install_kind_of=lambda kind=kind: kind)
        assert view_of(api.state())["update"]["source_note"] == expected
    assert UPDATE_SOURCE_NOTE == 'ソースから入れた場合は、git pull の後に pip install -e ".[gui,llm]" で新しくしてください'
    plain, _ = make_settings(where)  # 既定は install_kind(テストはソースから動いている)
    assert view_of(plain.state())["update"]["source_note"] == UPDATE_SOURCE_NOTE


def test_save_writes_only_auto_update_check_and_reads_it_back(where):
    original = '[llm]\nmax_diffs = 9\n\n[gui]\n# 残すコメント\nauto_compare = false\ncharacter = true\n'
    write(user_file(where), original)
    api, _ = make_settings(where)
    state = api.state()
    first = view_of(state)["update"]
    assert first["checked"] is False
    out = api.save_update_settings(settings_form(state), True)
    assert out["ok"] is True and out["notice"]["title"] == CONFIG_SAVE_TITLE
    assert out["notice"]["body"] == config_saved(user_file(where).absolute())
    assert out["view"]["update"]["checked"] is True and out["view"]["update"]["fill"] != first["fill"]
    assert gui_section(where) == {"auto_compare": False, "character": True, "auto_update_check": True}
    text = user_file(where).read_text(encoding="utf-8")
    assert text.startswith(original.rstrip("\n")) and "# 残すコメント" in text
    assert auto_update_check_enabled(**{k: where[k] for k in ("env", "platform", "home")}) is True
    fresh, _ = make_settings(where)
    fresh_state = fresh.state()
    assert view_of(fresh_state)["update"]["checked"] is True
    off = fresh.save_update_settings(settings_form(fresh_state), False)
    assert off["ok"] is True and gui_section(where)["auto_update_check"] is False
    same = fresh.save_update_settings(settings_form(off), False)
    assert same["notice"]["body"] == CONFIG_NOT_CHANGED


def test_save_creates_the_file_when_missing(where):
    api, _ = make_settings(where)
    view_of(api.save_update_settings(settings_form(api.state()), True))
    assert gui_section(where) == {"auto_update_check": True}


def test_the_other_save_buttons_do_not_write_it(where):
    write(user_file(where), "[gui]\nauto_update_check = true\n")
    api, _ = make_settings(where)
    state = api.state()
    view_of(api.save_config(settings_form(state, max_diffs="33", auto_compare=False, character=True)))
    assert gui_section(where) == {"auto_update_check": True, "auto_compare": False, "character": True}
    write(user_file(where), "[llm]\n")
    api2, _ = make_settings(where)
    state2 = api2.state()
    view_of(api2.save_config(settings_form(state2, max_diffs="44", auto_compare=False)))
    assert "auto_update_check" not in gui_section(where)


@pytest.mark.parametrize(
    "text",
    [None, "[llm]\n", "[gui]\n", "[gui]\nauto_update_check = \"true\"\n", "[gui]\nauto_update_check = 1\n", "gui = 3\n", "[gui\n"],
)
def test_missing_or_unreadable_setting_is_off(where, text):
    if text is not None:
        write(user_file(where), text)
    data = None if text is None else text.encode("utf-8")
    assert auto_update_check_of(data) is False
    assert auto_update_check_enabled(**{k: where[k] for k in ("env", "platform", "home")}) is False


def test_template_line_and_template_file_are_off():
    assert CONFIG_TEMPLATE.splitlines()[-1] == (
        "# 起動したときに新しい版を確かめるか（[gui] の auto_update_check。書かなければ確かめません）は、設定画面の「更新」のタブで変えられます"
    )
    assert auto_update_check_of(CONFIG_TEMPLATE.encode("utf-8")) is False


@pytest.mark.parametrize("bad", [None, "true", 1, 0, [], {}])
def test_save_takes_only_a_boolean(where, bad):
    api, _ = make_settings(where)
    state = api.state()
    assert api.save_update_settings(settings_form(state), bad) == {"ok": False, "message": gui_web_call_failed()}
    assert not user_file(where).exists()


@pytest.mark.parametrize("bad", [None, "form", [], {}, {"name": "x"}])
def test_save_takes_only_a_well_formed_form(where, bad):
    api, _ = make_settings(where)
    api.state()
    assert api.save_update_settings(bad, True) == {"ok": False, "message": gui_web_call_failed()}
    assert not user_file(where).exists()


def test_save_does_not_overwrite_changes_made_elsewhere(where):
    write(user_file(where), "[gui]\ncharacter = true\n")
    api, _ = make_settings(where)
    state = api.state()
    first = view_of(state)["update"]
    write(user_file(where), "[gui]\ncharacter = false\n")  # ほかで書き換えた
    out = api.save_update_settings(settings_form(state), True)
    assert out["ok"] is True and out["notice"]["body"] == CONFIG_CHANGED_ELSEWHERE
    assert user_file(where).read_text(encoding="utf-8") == "[gui]\ncharacter = false\n"
    assert out["view"]["update"]["checked"] is False and out["view"]["update"]["fill"] != first["fill"]


def test_save_keeps_unsaved_input_on_the_other_tabs(where):
    # 画面の流れのとおり: ほかのタブで打つ → タブを「更新」に切り替える(Python は呼ばない) → チェックを入れて「保存」。
    # 打ちかけは「保存」の form だけで届く(focus などで先に渡さない)
    write(user_file(where), "[llm]\nmax_diffs = 5\n")
    api, _ = make_settings(where)
    state = api.state()
    typed = settings_form(state, max_diffs="77", words="typed-word", model="m-typed-REQ252", auto_compare=False)
    out = view_of(api.save_update_settings(typed, True))
    values = out["config"]["values"]
    assert values["max_diffs"] == "77" and values["words"] == "typed-word" and values["auto_compare"] is False
    assert out["fill_config"] == state["view"]["fill_config"]  # 設定ファイルの欄は入れ直さない(画面の打ちかけが残る)
    assert out["editor_values"]["model"] == "m-typed-REQ252"  # プロファイルの欄に入れ直す値も打ちかけのまま
    assert out["update"]["checked"] is True
    # 書いたのはチェックの 1 項目だけ(打ちかけの値は書かない)
    assert tomllib.loads(user_file(where).read_text(encoding="utf-8")) == {"llm": {"max_diffs": 5}, "gui": {"auto_update_check": True}}
    # 打ちかけは残ったまま、今までの「保存」で書ける
    view_of(api.save_config(settings_form({"view": out})))
    data = tomllib.loads(user_file(where).read_text(encoding="utf-8"))
    assert data["llm"]["max_diffs"] == 77 and data["gui"] == {"auto_update_check": True, "auto_compare": False}


def test_save_keeps_the_typed_premise(where):
    api, _ = make_settings(where)
    state = api.state()
    out = view_of(api.save_update_settings(settings_form(state, premise_text="打ちかけの前提（架空）"), True))
    assert out["premise"]["text"] == "打ちかけの前提（架空）" and out["fill_premise"] == state["view"]["fill_premise"]


def test_save_without_unsaved_input_refreshes_the_other_fields(where):
    write(user_file(where), "[llm]\nmax_diffs = 5\n")
    api, _ = make_settings(where)
    out = view_of(api.save_update_settings(settings_form(api.state()), True))
    assert out["config"]["values"]["max_diffs"] == "5"


def test_saving_calls_the_saved_hook_once(where):
    calls = []
    api, _ = make_settings(where)
    api._set_publish(lambda kinds, origin=None: calls.append("saved"))
    state = api.state()
    view_of(api.save_update_settings(settings_form(state), True))
    assert calls == ["saved"]
    api.save_update_settings(settings_form(state), "bad")
    api.save_update_settings(None, True)
    assert calls == ["saved"]


def test_unreadable_settings_file_is_not_written(where):
    write(user_file(where), "[llm\n")
    api, _ = make_settings(where)
    state = api.state()
    assert view_of(state)["update"]["can_save"] is False
    out = api.save_update_settings(settings_form(state), True)
    assert out["ok"] is True
    assert user_file(where).read_text(encoding="utf-8") == "[llm\n"


def test_check_update_shows_checking_first_then_the_newer_release(where):
    api, window = make_settings(where)
    api.state()
    seen = []
    fetch = Fetch(release(tag_name=NEWER_TAG), during=lambda: seen.append(api.check_update()))  # 確かめている最中の二度押し
    api._update_fetch = fetch
    out = view_of(api.check_update())
    assert fetch.urls == [RELEASES_LATEST_URL]  # 二度押しでもつなぐのは 1 回
    [checking] = [event["view"] for event in window.events_sent() if event["type"] == VIEW_EVENT]
    assert checking["update"]["checking"] is True
    assert checking["update"]["result"] == {"text": "確かめています…", "state": "neutral", "kind": "checking"}
    assert seen[0]["ok"] is True and seen[0]["view"]["update"]["checking"] is True
    update = out["update"]
    assert update["checking"] is False
    assert update["result"] == {"text": "新しい版 9.8.7 があります（2026-11-01 公開）", "state": "failed", "kind": "newer"}
    assert update["notes"] == NOTES  # 文字のまま(画面は textContent で描く)


def test_check_update_latest_and_unavailable(where):
    api, _ = make_settings(where, update_fetch=Fetch(release(tag_name=f"v{__version__}")))
    api.state()
    update = view_of(api.check_update())["update"]
    assert update["result"] == {"text": f"最新の版です（{__version__}）", "state": "ok", "kind": "latest"}
    assert update["notes"] == ""
    api._update_fetch = Fetch(raises=http_error(404))
    update = view_of(api.check_update())["update"]
    assert update["result"] == {"text": NOT_FOUND, "state": "failed", "kind": "unavailable"} and update["notes"] == ""


def test_newer_without_a_date_has_no_brackets(where):
    api, _ = make_settings(where, update_fetch=Fetch(release(tag_name=NEWER_TAG, published_at=None)))
    api.state()
    assert view_of(api.check_update())["update"]["result"]["text"] == "新しい版 9.8.7 があります"


def test_check_update_without_a_fetch_does_not_reach_the_network(where):
    api, _ = make_settings(where)
    api.state()
    assert view_of(api.check_update())["update"]["result"]["text"] == UNREACHABLE


def test_check_update_does_not_write_files(where, tmp_path):
    api, _ = make_settings(where, update_fetch=Fetch())
    api.state()
    view_of(api.check_update())
    assert not any(p.is_file() for p in tmp_path.rglob("*"))


def test_open_releases_page_always_opens_the_fixed_url(where):
    opened = []
    evil = "https://evil.example.invalid/DriftPilot/releases"
    api, _ = make_settings(where, browser=opened.append, update_fetch=Fetch(release(html_url=evil)))
    api.state()
    assert view_of(api.open_releases_page())  # 確かめる前
    view_of(api.check_update())
    assert api._update.page_url == evil  # 答えの URL は持つだけ(REQ-253 のため)
    view_of(api.open_releases_page())  # 確かめた後も、答えの URL は開かない
    api._update_fetch = Fetch(release(html_url=TAG_URL))
    view_of(api.check_update())
    view_of(api.open_releases_page())
    assert opened == [RELEASES_PAGE_URL] * 3
    assert list(inspect.signature(SettingsApi.open_releases_page).parameters) == ["self"]
    assert list(inspect.signature(SettingsApi.check_update).parameters) == ["self"]
    assert list(inspect.signature(SettingsApi.save_update_settings).parameters) == ["self", "form", "checked"]


def test_open_releases_page_uses_webbrowser_open_by_default(where, monkeypatch):
    opened = []
    monkeypatch.setattr("webbrowser.open", opened.append)
    api, _ = make_settings(where)
    view_of(api.open_releases_page())
    assert opened == [RELEASES_PAGE_URL]


def test_open_tab_is_drawn_once(where):
    api, window = make_settings(where)
    api._set_initial_tab("update")
    first = view_of(api.state())
    assert first["open_tab"] == "update"
    assert view_of(api.state())["open_tab"] is None
    api._show_tab("update")
    [event] = [event for event in window.events_sent() if event["type"] == VIEW_EVENT]
    assert event["view"]["open_tab"] == "update"
    api._show_tab("no-such-tab")
    api._set_initial_tab("no-such-tab")
    assert view_of(api.state())["open_tab"] is None
    assert len(window.events_sent()) == 1
    start = SETTINGS_JS.index("  renderUpdate(next.update);")
    assert "if (next.open_tab && TABS.includes(next.open_tab)) {\n    selectTab(next.open_tab);" in SETTINGS_JS[start:]


# --- 8. 起動したときの確かめと知らせ ---


class Background:
    """偽の run_in_background。渡された仕事を残し、now なら すぐ動かす。"""

    def __init__(self, now: bool = True) -> None:
        self.now = now
        self.works: list = []

    def __call__(self, work) -> None:
        self.works.append(work)
        if self.now:
            work()


def make_windows(where, fetch, *, compare=True, background=None, settings_api=FakeSettingsApi):
    """比較の窓(あれば)と一括比較の窓を偽物でつなぐ。どちらも state() はまだ呼ばない。"""
    opener = Opener()
    created: list[BatchApi] = []

    def batch_factory(session):
        api = BatchApi(session, **where, client_factory=FakeClient)
        created.append(api)
        return api

    background = background or Background()
    session = WebSession(
        create_window=opener,
        settings_api=settings_api,
        batch_api=batch_factory,
        update_fetch=fetch,
        run_in_background=background,
    )
    compare_api = compare_window = None
    if compare:
        compare_api = CompareApi(session, **where, client_factory=FakeClient)
        compare_window = FakeWindow()
        session.attach_compare(compare_api, compare_window)
    return session, compare_api, compare_window, opener, created, background


def open_batch(session, opener, created):
    session.open_batch()
    return created[-1], opener.windows[-1]


def turn_on(where):
    write(user_file(where), "[gui]\nauto_update_check = true\n")


@pytest.mark.parametrize("text", [None, CONFIG_TEMPLATE, "[gui]\nauto_update_check = false\n", "[gui]\nauto_update_check = \"yes\"\n", "[gui\n"])
def test_off_never_calls_the_fetch(where, text):
    if text is not None:
        write(user_file(where), text)
    calls: list = []
    session, compare, _cw, opener, created, background = make_windows(where, refusing_fetch(calls))
    view = view_of(compare.state())
    batch, _bw = open_batch(session, opener, created)
    batch_view = view_of(batch.state())
    assert calls == [] and background.works == []
    assert view["update_notice"] is None and batch_view["update_notice"] is None


def test_off_on_the_batch_window_alone_never_calls_the_fetch(where):
    calls: list = []
    session, _c, _cw, opener, created, background = make_windows(where, refusing_fetch(calls), compare=False)
    batch, _bw = open_batch(session, opener, created)
    view_of(batch.state())
    assert calls == [] and background.works == []


def test_on_and_newer_shows_the_notice_in_both_windows(where):
    turn_on(where)
    fetch = Fetch(release(tag_name=NEWER_TAG))
    session, compare, compare_window, opener, created, background = make_windows(where, fetch)
    batch, batch_window = open_batch(session, opener, created)
    compare_window.scripts.clear()
    batch_window.scripts.clear()
    view_of(compare.state())
    assert fetch.urls == [RELEASES_LATEST_URL] and len(background.works) == 1
    text = f"新しい版 9.8.7 があります（今は {__version__}）"
    assert view_of(compare.state())["update_notice"] == text
    assert view_of(batch.state())["update_notice"] == text
    assert [e["type"] for e in compare_window.events_sent()] == [COMPARE_CHANGED]
    assert [e["type"] for e in batch_window.events_sent()] == [BATCH_CHANGED]
    assert GUI_WEB_TEXTS["update_notice.open"] == "更新…" and GUI_WEB_TEXTS["update_notice.dismiss"] == "閉じる"


@pytest.mark.parametrize("fetch", [Fetch(release(tag_name=f"v{__version__}")), Fetch(raises=http_error(404)), Fetch(raises=TimeoutError())])
def test_on_but_latest_or_unavailable_shows_nothing(where, fetch):
    turn_on(where)
    fetch.urls.clear()
    session, compare, compare_window, opener, created, _bg = make_windows(where, fetch)
    batch, batch_window = open_batch(session, opener, created)
    compare_window.scripts.clear()
    batch_window.scripts.clear()
    assert view_of(compare.state())["update_notice"] is None
    assert view_of(batch.state())["update_notice"] is None
    assert len(fetch.urls) == 1
    assert compare_window.events_sent() == [] and batch_window.events_sent() == []


def test_unexpected_errors_in_the_background_show_nothing(where):
    turn_on(where)
    session, compare, _cw, _o, _c, _bg = make_windows(where, Fetch(raises=RuntimeError("想定外（架空）")))
    assert view_of(compare.state())["update_notice"] is None
    assert session.update_notice_view() is None


def test_checked_only_once_per_start(where):
    turn_on(where)
    fetch = Fetch()
    session, compare, _cw, opener, created, background = make_windows(where, fetch)
    view_of(compare.state())
    view_of(compare.state())  # 2 回目の起動の処理(読み直し)
    batch, _bw = open_batch(session, opener, created)
    view_of(batch.state())
    session.start_update_check(lambda: True)
    assert len(fetch.urls) == 1 and len(background.works) == 1


def test_batch_window_alone_checks_once_and_shows_the_notice(where):
    turn_on(where)
    fetch = Fetch(release(tag_name=NEWER_TAG))
    session, _c, _cw, opener, created, _bg = make_windows(where, fetch, compare=False)
    batch, _bw = open_batch(session, opener, created)
    view_of(batch.state())
    assert view_of(batch.state())["update_notice"] == f"新しい版 9.8.7 があります（今は {__version__}）"
    assert len(fetch.urls) == 1


def test_the_window_opens_without_waiting_for_the_check(where):
    turn_on(where)
    fetch = Fetch(release(tag_name=NEWER_TAG))
    background = Background(now=False)
    session, compare, _cw, _o, _c, _bg = make_windows(where, fetch, background=background)
    view = view_of(compare.state())  # 確かめは裏に渡しただけで、まだつないでいない
    assert view["update_notice"] is None and fetch.urls == [] and len(background.works) == 1
    background.works[0]()
    assert view_of(compare.state())["update_notice"] is not None


def test_default_background_is_a_daemon_thread():
    seen = []
    done = threading.Event()

    def work():
        seen.append(threading.current_thread().daemon)
        done.set()

    session_module._in_daemon_thread(work)
    assert done.wait(10) and seen == [True]


def test_dismiss_hides_the_notice_in_both_windows_for_the_rest_of_the_start(where):
    turn_on(where)
    session, compare, compare_window, opener, created, _bg = make_windows(where, Fetch())
    batch, batch_window = open_batch(session, opener, created)
    view_of(compare.state())
    compare_window.scripts.clear()
    batch_window.scripts.clear()
    out = view_of(compare.dismiss_update_notice())
    assert out["update_notice"] is None
    assert view_of(batch.state())["update_notice"] is None
    assert [e["type"] for e in batch_window.events_sent()] == [BATCH_CHANGED]
    assert [e["type"] for e in compare_window.events_sent()] == [COMPARE_CHANGED]
    view_of(compare.state())
    assert view_of(compare.state())["update_notice"] is None
    view_of(batch.dismiss_update_notice())  # 一括比較の窓の「閉じる」も同じ
    assert session.update_notice_view() is None


def test_dismiss_before_the_answer_arrives_keeps_it_hidden(where):
    turn_on(where)
    background = Background(now=False)
    session, compare, _cw, _o, _c, _bg = make_windows(where, Fetch(), background=background)
    view_of(compare.state())
    view_of(compare.dismiss_update_notice())
    background.works[0]()
    assert view_of(compare.state())["update_notice"] is None


def test_update_open_opens_the_settings_window_on_the_update_tab(where):
    session, compare, _cw, opener, _created, _bg = make_windows(
        where, Fetch(), settings_api=lambda: SettingsApi(**where)
    )
    view_of(compare.state())
    view_of(compare.open_settings("update"))
    settings_window = opener.windows[-1]
    settings = session._settings[1]
    assert view_of(settings.state())["open_tab"] == "update"
    assert view_of(settings.state())["open_tab"] is None
    # 開いているときは前に出してから、そのタブを選ばせる
    settings_window.scripts.clear()
    view_of(compare.open_settings("update"))
    assert len(opener.windows) == 1 and settings_window.shown == 1 and settings_window.restored == 1
    [event] = settings_window.events_sent()
    assert event["type"] == VIEW_EVENT and event["view"]["open_tab"] == "update"
    # 引数なしの「設定…」は今と同じ(前に出すだけで、タブは変えない)
    settings_window.scripts.clear()
    view_of(compare.open_settings())
    assert settings_window.shown == 2 and settings_window.events_sent() == []


def test_settings_without_a_tab_opens_as_before(where):
    session, compare, _cw, _opener, _created, _bg = make_windows(where, Fetch(), settings_api=lambda: SettingsApi(**where))
    view_of(compare.open_settings())
    assert view_of(session._settings[1].state())["open_tab"] is None


def test_open_settings_without_a_tab_calls_the_session_without_arguments(where, monkeypatch):
    session, compare, _cw, opener, created, _bg = make_windows(where, Fetch())
    batch, _bw = open_batch(session, opener, created)
    calls = []
    monkeypatch.setattr(session, "open_settings", lambda *args: calls.append(args))
    view_of(compare.open_settings())
    view_of(batch.open_settings())
    view_of(compare.open_settings("update"))
    view_of(batch.open_settings("update"))
    assert calls == [(), (), ("update",), ("update",)]


@pytest.mark.parametrize("bad", ["file", "profiles", "", "UPDATE", 1, ["update"], {"tab": "update"}])
def test_open_settings_takes_only_update(where, bad):
    session, compare, _cw, opener, created, _bg = make_windows(where, Fetch())
    batch, _bw = open_batch(session, opener, created)
    count = len(opener.windows)
    assert compare.open_settings(bad) == {"ok": False, "message": gui_web_call_failed()}
    assert batch.open_settings(bad) == {"ok": False, "message": gui_web_call_failed()}
    assert len(opener.windows) == count and session._settings is None


def test_batch_update_open_on_the_batch_window_alone(where):
    session, _c, _cw, opener, created, _bg = make_windows(where, Fetch(), compare=False, settings_api=lambda: SettingsApi(**where))
    batch, _bw = open_batch(session, opener, created)
    view_of(batch.open_settings("update"))
    assert view_of(session._settings[1].state())["open_tab"] == "update"


def test_session_tab_hooks_are_optional(where):
    # テストの偽物(FakeSettingsApi)には _set_initial_tab・_show_tab が無い。それでも開く・前に出す
    session, compare, _cw, opener, _created, _bg = make_windows(where, Fetch())
    view_of(compare.open_settings("update"))
    view_of(compare.open_settings("update"))
    assert session._settings is not None and opener.windows[-1].shown == 1


@pytest.mark.parametrize(("html", "js"), [(COMPARE_HTML, COMPARE_JS), (BATCH_HTML, BATCH_JS)])
def test_notice_band_in_both_windows(html, js):
    parsed = Page()
    parsed.feed(html)
    band = next(attrs for _tag, attrs, _up in parsed.tags if attrs.get("id") == "update-notice")
    assert "pilot-band--info" in band["class"].split() and "hidden" in band and band["role"] == "status"
    inside = {attrs.get("id"): attrs for _tag, attrs, up in parsed.tags if "update-notice" in up}
    assert set(inside) == {"update-notice-text", "update-open", "update-dismiss"}
    assert inside["update-open"]["data-text"] == "update_notice.open"
    assert inside["update-dismiss"]["data-text"] == "update_notice.dismiss"
    assert '$("update-notice").hidden = next.update_notice === null;' in js
    assert 'text($("update-notice-text"), next.update_notice);' in js
    assert 'bind("update-open", async () => handle(await call("open_settings", "update")));' in js
    assert 'bind("update-dismiss", async () => handle(await call("dismiss_update_notice")));' in js
    assert 'bind("open-settings", async () => handle(await call("open_settings")));' in js  # 今の「設定…」は変えない
    for sink in HTML_SINKS:
        assert sink not in js, sink


# --- 9. 「Releases のページを開く」で開く URL ---


def test_open_release_page_opens_only_the_project_pages(monkeypatch):
    opened = []
    monkeypatch.setattr("webbrowser.open", opened.append)
    assert RELEASE_PAGE_PREFIX == "https://github.com/yusaku-umemoto/DriftPilot/"
    assert open_release_page(RELEASES_PAGE_URL) is True
    assert open_release_page(TAG_URL) is True
    assert opened == [RELEASES_PAGE_URL, TAG_URL]


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/yusaku-umemoto/DriftPilot",  # 頭の / が無い
        "https://github.com/yusaku-umemoto/DriftPilotX/releases",
        "https://github.com/other/DriftPilot/releases",
        "http://github.com/yusaku-umemoto/DriftPilot/releases",
        "https://github.com.evil.example.invalid/yusaku-umemoto/DriftPilot/",
        "https://evil.example.invalid/?https://github.com/yusaku-umemoto/DriftPilot/",
        "javascript:alert(1)",
        "file:///etc/passwd",
        "https://github.com/yusaku-umemoto/DriftPilot/releases\nhttps://evil.example.invalid/",
        "https://github.com/yusaku-umemoto/DriftPilot/releases x",
        "",
        None,
        12,
    ],
)
def test_open_release_page_refuses_other_urls(monkeypatch, url):
    opened = []
    monkeypatch.setattr("webbrowser.open", opened.append)
    assert open_release_page(url) is False
    assert open_release_page(url, opened.append) is False
    assert opened == []


# --- 文書 ---


def test_readmes_mention_the_update_check():
    readme = (ROOT / "README.ja.md").read_text(encoding="utf-8")
    assert "- AI と更新の確かめを使わなければ、どこにも通信しません" in readme
    assert "AI を使わなければ、どこにも通信しません" not in readme
    assert "### 新しい版の確かめ" in readme
    english = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "Without AI and update checks, DriftPilot makes no network connections." in english
    assert "### Checking for new versions" in english
    first = (ROOT / "packaging" / "README-first.txt").read_text(encoding="utf-8")
    assert "「更新を確かめる」" in first
