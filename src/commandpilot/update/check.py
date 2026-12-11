"""新しい版を確認する（ADR-0043 決定2 / REQ-89 §3）。

DriftPilot の src/driftpilot/update/ から写した（コミット 29bd154。check.py）。直した点は vendor.toml の driftpilot-update-check に書いてある。

- 確認する先は公開用のリポジトリの最新の Release（RELEASES_LATEST_URL）だけ。送るのは GET の要求だけで、
  中身として送るのは CommandPilot の版（User-Agent）だけ。設定・機器の名前・キーは送らない。認証のトークンは使わない
- 接続するのは fetch（URL を受けて応答の本文のバイト列を返す関数）だけ。既定は default_fetch（urllib の GET。
  待ち時間 10 秒、TLS は ssl_context、プロキシは urllib の既定、本文は 1 MB まで、転送先は GitHub の API の中だけ）。
  テストは偽の fetch を渡す（本物のネットワークにはつながない）
- 結果は UpdateStatus の 3 つ：latest（最新）・newer（新しい版がある）・unavailable（確認できない。reason に理由の文）
- LLM の関所は通さない。作業記録・監査ログ・端末ログには残さない
- 取ってくる・入れ替える・署名を確認するのは REQ-90（ここではしない）。assets はそのために読んで持つだけ
- 開いてよい Releases のページは RELEASE_PAGE_PREFIX で始まる URL だけ（open_release_page）
- sys.frozen・sys.platform を読むのは _runtime だけ（テストはこの関数を差し替える）
"""

import http.client
import json
import re
import ssl
import sys
import urllib.error
import urllib.request
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from commandpilot import PRODUCT_NAME, __version__

# 決まった値（直書きしてよいのはここだけ。REQ-89 §3。設定では変えられない）
RELEASES_LATEST_URL = "https://api.github.com/repos/yusaku-umemoto/CommandPilot/releases/latest"
RELEASES_PAGE_URL = "https://github.com/yusaku-umemoto/CommandPilot/releases"
# 「Releases のページを開く」で開いてよい URL の頭
RELEASE_PAGE_PREFIX = "https://github.com/yusaku-umemoto/CommandPilot/"
# 既定の fetch が接続してよい URL の頭（GitHub の API だけ。転送先にも同じ決まりを当てる）
API_PREFIX = "https://api.github.com/"
TIMEOUT_SECONDS = 10
MAX_BODY_BYTES = 1024 * 1024  # 本文は 1 MB まで（上限より 1 バイト多く読み、超えていたら読めない扱い）
NOTES_MAX_CHARS = 2000  # 変更の内容は 2000 文字まで（長ければ 1999 文字と「…」）
NOTES_CUT_MARK = "…"
GITHUB_API_VERSION = "2022-11-28"
GITHUB_ACCEPT = "application/vnd.github+json"

# 理由の文（画面にそのまま出す決まった文。URL・例外の本文は入れない。画面の言葉の決まりに合わせてある）
REASON_NOT_FOUND = "公開されている版が見つかりません"
REASON_BUSY = "GitHub が混み合っています"
REASON_FAILED = "確認できませんでした"
REASON_BLOCKED_URL = "GitHub の API 以外には接続しません"

STATE_LATEST = "latest"
STATE_NEWER = "newer"
STATE_UNAVAILABLE = "unavailable"

INSTALL_WINDOWS_ZIP = "windows_zip"
INSTALL_MAC_APP = "mac_app"
INSTALL_SOURCE = "source"

# 半角の数字だけ・各 9 桁まで（全角の数字を読まない。桁の多い版で int() が長い数字の上限に当たらない）
_VERSION = re.compile(r"v?([0-9]{1,9})\.([0-9]{1,9})\.([0-9]{1,9})")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")

Fetch = Callable[[str], bytes]


class ResponseTooLarge(ValueError):
    """応答の本文が MAX_BODY_BYTES を超えた（読めない扱いにする）。"""


class BlockedUrl(ValueError):
    """接続してよい先（API_PREFIX）の外の URL。最初の URL でも、転送先でも使う。"""


@dataclass(frozen=True)
class Asset:
    """Release に置いてある配る物（REQ-90 で使う）。"""

    name: str
    browser_download_url: str
    size: int


@dataclass(frozen=True)
class UpdateStatus:
    """確認した結果（REQ-89 §3）。

    state は "latest"・"newer"・"unavailable"。latest は最新の版の文字（「0.2.0」の形。v は付けない）か None。
    published は公開日（YYYY-MM-DD）か None。notes は変更の内容（プレーンテキストのまま。2000 文字まで）。
    page_url はその Release の html_url（無ければ RELEASES_PAGE_URL）。assets は配る物の一覧。
    reason は unavailable の理由の文（ほかは None）。
    """

    state: str
    current: str
    latest: str | None = None
    published: str | None = None
    notes: str = ""
    page_url: str = RELEASES_PAGE_URL
    assets: tuple[Asset, ...] = ()
    reason: str | None = None


def parse_version(text: Any) -> tuple[int, int, int] | None:
    """「0.2.0」と「v0.2.0」の形だけを読む（半角の数字、各 1〜9 桁）。ほか（文字でない・空・桁が多い・全角の数字も）は None。"""
    if not isinstance(text, str):
        return None
    match = _VERSION.fullmatch(text)
    if match is None:
        return None
    major, minor, patch = (int(part) for part in match.groups())
    return major, minor, patch


def _version_text(version: tuple[int, int, int]) -> str:
    return ".".join(str(part) for part in version)


def request_headers() -> dict[str, str]:
    """既定の fetch が付けるヘッダー。中身として送るのは CommandPilot の版（User-Agent）だけ。Authorization は付けない。"""
    return {
        "Accept": GITHUB_ACCEPT,
        "X-GitHub-Api-Version": GITHUB_API_VERSION,
        "User-Agent": f"{PRODUCT_NAME}/{__version__}",
    }


def ssl_context() -> ssl.SSLContext:
    """TLS の設定。truststore が入っていれば OS の証明書、無ければ ssl の既定（llm/clients/http_json.py の同じ名前の関数と同じ中身）。

    import の決まり（llm/clients を import してよいのは関所だけ）のため、小さな関数をここに置く。
    """
    try:
        import truststore
    except ImportError:
        return ssl.create_default_context()
    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


class _ApiOnlyRedirects(urllib.request.HTTPRedirectHandler):
    """転送先が API_PREFIX で始まらないときは断る（GitHub の API の外には行かない）。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        if not newurl.startswith(API_PREFIX):
            raise BlockedUrl(REASON_BLOCKED_URL)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def build_opener(https_handler: urllib.request.BaseHandler | None = None) -> urllib.request.OpenerDirector:
    """プロキシは urllib の既定（OS の設定・環境変数）。https の部品と転送の部品だけ差し替える（https_handler はテスト用）。"""
    return urllib.request.build_opener(
        https_handler or urllib.request.HTTPSHandler(context=ssl_context()),
        _ApiOnlyRedirects,
    )


def default_fetch(url: str) -> bytes:
    """GitHub の API に GET して本文を返す。待ち時間 10 秒、TLS は ssl_context、プロキシは urllib の既定（OS の設定・環境変数）。

    本文は MAX_BODY_BYTES まで（超えていれば ResponseTooLarge）。HTTP の誤りは urllib の HTTPError のまま上げる。
    GitHub の API でない URL には接続しない（BlockedUrl）。転送先が API の外のときも同じ。
    """
    if not url.startswith(API_PREFIX):
        raise BlockedUrl(REASON_BLOCKED_URL)
    request = urllib.request.Request(url, headers=request_headers(), method="GET")
    with build_opener().open(request, timeout=TIMEOUT_SECONDS) as response:
        body = response.read(MAX_BODY_BYTES + 1)
    if len(body) > MAX_BODY_BYTES:
        raise ResponseTooLarge
    return body


def _http_reason(code: int) -> str:
    if code == 404:
        return REASON_NOT_FOUND
    if code in (403, 429):
        return REASON_BUSY
    return REASON_FAILED


def _notes(body: Any) -> str:
    if not isinstance(body, str):
        return ""
    if len(body) <= NOTES_MAX_CHARS:
        return body
    return body[: NOTES_MAX_CHARS - len(NOTES_CUT_MARK)] + NOTES_CUT_MARK


def _published(value: Any) -> str | None:
    if isinstance(value, str) and _DATE.match(value):
        return value[:10]
    return None


def _assets(value: Any) -> tuple[Asset, ...]:
    """形の合う要素だけを読む（name・browser_download_url は文字、size は真偽値でない整数）。リストでなければ空。"""
    if not isinstance(value, list):
        return ()
    found = []
    for item in value:
        if not isinstance(item, dict):
            continue
        name, url, size = item.get("name"), item.get("browser_download_url"), item.get("size")
        if isinstance(name, str) and isinstance(url, str) and isinstance(size, int) and not isinstance(size, bool):
            found.append(Asset(name, url, size))
    return tuple(found)


def check_latest(current: str, fetch: Fetch | None = None) -> UpdateStatus:
    """最新の Release を確認する。最新が今の版より新しいときだけ newer。同じか古いときは latest。

    fetch を省くと、そのときの default_fetch を使う（呼ぶときに読むので、テストはモジュールの default_fetch を差し替えられる）。

    確認できないとき（HTTP の誤り・接続できない・時間切れ・JSON でない・欄が無い・版が読めない・転送を断った）は unavailable。
    """

    def unavailable(reason: str) -> UpdateStatus:
        return UpdateStatus(STATE_UNAVAILABLE, current, reason=reason)

    current_version = parse_version(current)
    if current_version is None:
        return unavailable(REASON_FAILED)
    try:
        body = (fetch or default_fetch)(RELEASES_LATEST_URL)
    except urllib.error.HTTPError as exc:  # URLError の子なので先に見る
        reason = _http_reason(exc.code)
        exc.close()  # 応答の本文の口を閉じる
        return unavailable(reason)
    except (urllib.error.URLError, OSError, http.client.HTTPException):  # 時間切れ（TimeoutError）も OSError
        return unavailable(REASON_FAILED)
    except ValueError:  # 本文が大きすぎる・転送を断った
        return unavailable(REASON_FAILED)
    try:
        data = json.loads(body)
    except (ValueError, TypeError):  # JSON でない・UTF-8 でない（UnicodeDecodeError も ValueError）
        return unavailable(REASON_FAILED)
    if not isinstance(data, dict):
        return unavailable(REASON_FAILED)
    latest_version = parse_version(data.get("tag_name"))
    if latest_version is None:
        return unavailable(REASON_FAILED)
    html_url = data.get("html_url")
    return UpdateStatus(
        STATE_NEWER if latest_version > current_version else STATE_LATEST,
        current,
        latest=_version_text(latest_version),
        published=_published(data.get("published_at")),
        notes=_notes(data.get("body")),
        page_url=html_url if isinstance(html_url, str) and html_url else RELEASES_PAGE_URL,
        assets=_assets(data.get("assets")),
    )


def _runtime() -> tuple[bool, str]:
    """動いている形（PyInstaller で作った実行ファイルか, OS の名前）。sys.frozen・sys.platform を読むのはここだけ。"""
    return bool(getattr(sys, "frozen", False)), sys.platform


def install_kind() -> str:
    """入れ方。"windows_zip"（固めた exe で Windows）・"mac_app"（固めたアプリで Mac）・"source"（ほか）。"""
    frozen, platform = _runtime()
    if frozen and platform.startswith("win"):
        return INSTALL_WINDOWS_ZIP
    if frozen and platform == "darwin":
        return INSTALL_MAC_APP
    return INSTALL_SOURCE


def is_plain_url_under(url: Any, prefix: str) -> bool:
    """``prefix`` で始まり、その下が素直なパスだけの URL か（開く・取ってくる先を、頭の一致だけで決めない）。

    断る形：ASCII の見える文字（! から ~）以外（空白・制御文字・ゼロ幅の文字・全角など）、``\\``、``%``（``%2e`` ``%2f`` の迂回を許さない）、
    ``?`` ``#``（問い合わせ・断片）、パスの中の ``.`` ``..`` の区切り、途中の空の区切り（``//``）。末尾の ``/`` は許す。
    """
    if not isinstance(url, str) or not url.startswith(prefix):
        return False
    if any(not (0x21 <= ord(ch) <= 0x7E) or ch in "\\%?#" for ch in url):
        return False
    segments = url[len(prefix):].split("/")
    return not any(segment in (".", "..") for segment in segments) and "" not in segments[:-1]


def is_release_page(url: Any) -> bool:
    """開いてよい Releases のページか（RELEASE_PAGE_PREFIX の下の素直なパス。is_plain_url_under）。"""
    return is_plain_url_under(url, RELEASE_PAGE_PREFIX)


def open_release_page(url: Any, opener: Callable[[str], Any] | None = None) -> bool:
    """url が開いてよい Releases のページのときだけ既定のブラウザーで開き、真を返す。ほかは何も開かずに偽。

    opener は開く関数（省くとそのときの webbrowser.open。テストで差し替える）。
    """
    if not is_release_page(url):
        return False
    (opener or webbrowser.open)(url)
    return True
