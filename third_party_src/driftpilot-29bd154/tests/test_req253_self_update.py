"""新しい版を取ってきて署名を確かめ、新しい版の DriftPilot がその場で入れ替える(REQ-253 / ADR-0188 決定3・4)。

本物のネットワークにはつながない(urlopen は偽物)。本物の DriftPilot・hdiutil・ditto は動かさない(起動・外のコマンドは偽物)。
鍵は一時の Ed25519 だけ(秘密の鍵は読まない・作らない)。窓は開かない(偽の窓)。版・名前・中身はすべて架空。

1. keys.py の 2 つの鍵
2. verify_signature
3. parse_sums
4. 確かめる順(署名 → 一覧 → 大きさ → 指紋)
5. download
6. extract_zip
7. Windows の入れ替え(判断の記録 1: 新しい中身は写す)
8. Mac の入れ替え(hdiutil・ditto は偽物)
9. 版
10. gui_main.py の --apply-update
11. sign_release.py
12. 画面(「更新する」。判断の記録 2)
13. 掃除
14. 自己診断の「署名の確かめ」(判断の記録 2)
15. 起動時の知らせと started-ok
"""

import base64
import hashlib
import importlib.util
import inspect
import io
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from email.message import Message
from functools import partial
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import driftpilot.gui_web as gui_web
from driftpilot import __version__
from driftpilot.cli import selfcheck
from driftpilot.gui_web import app, settings_api as settings_api_module
from driftpilot.gui_web.batch_api import BatchApi
from driftpilot.gui_web.compare_api import CompareApi
from driftpilot.gui_web.session import WebSession
from driftpilot.gui_web.settings_api import VIEW_EVENT, SettingsApi
from driftpilot.messages import (
    GUI_WEB_TEXTS,
    SELFCHECK_METADATA,
    SELFCHECK_SIGNATURE,
    UPDATE_CONTENT_FAILED,
    UPDATE_INTEGRITY_FAILED,
    UPDATE_NO_ASSET,
    UPDATE_NO_ASSET_MAC,
    UPDATE_NOT_STARTED,
    UPDATE_PREPARING,
    UPDATE_REASON_NOT_FOUND,
    UPDATE_REASON_UNREACHABLE,
    UPDATE_SIGNATURE_FAILED,
    UPDATE_VERIFYING,
    UPDATE_WRONG_LOCATION,
    update_apply_confirm,
    update_done_notice,
    update_downloading,
    update_failed_notice,
    update_is_latest,
    update_not_writable,
)
from driftpilot.update import apply, download as download_mod, keys as keys_mod, prepare, verify
from driftpilot.update.check import Asset, UpdateStatus, parse_version
from driftpilot.update.errors import (
    ContentError,
    DownloadError,
    IntegrityError,
    NoAssetError,
    NotNewerError,
    NotWritableError,
    SignatureError,
    UpdateCancelled,
    UpdateError,
    WrongLocationError,
)
from tests.test_gui_web_batch import (  # noqa: F401 - where は pytest の fixture
    FakeClient,
    FakeWindow,
    Opener,
    view_of,
    where,
)
from tests.test_gui_web_settings import form as settings_form

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "driftpilot" / "gui_web" / "static"
SETTINGS_HTML = (STATIC / "settings.html").read_text(encoding="utf-8")
SETTINGS_JS = (STATIC / "js" / "settings.js").read_text(encoding="utf-8")
GUI_MAIN = ROOT / "packaging" / "gui_main.py"
SIGN_RELEASE = ROOT / "tools" / "release" / "sign_release.py"

OLD, NEW = __version__, "9.8.7"  # 今の版と、架空の新しい版
PREFIX = download_mod.DOWNLOAD_PREFIX
WIN_ASSET = f"DriftPilot-{NEW}-windows-x64.zip"
MAC_ASSET = f"DriftPilot-{NEW}-macos-arm64.dmg"
PASSPHRASE = "passphrase-for-tests-0001"  # 架空の合言葉


def test_versions_are_what_these_tests_expect():
    assert parse_version(__version__) is not None
    assert parse_version(__version__) < parse_version(NEW)


# --- 共通の道具 ---


def new_key() -> tuple[Ed25519PrivateKey, bytes]:
    key = Ed25519PrivateKey.generate()
    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return key, raw


def signed(key: Ed25519PrivateKey, sums: bytes) -> bytes:
    return base64.b64encode(key.sign(sums)) + b"\n"


def sums_of(files: dict[str, bytes]) -> bytes:
    return "".join(f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in sorted(files.items())).encode()


def make_zip(entries) -> bytes:
    """entries は (名前, 中身) か ZipInfo と中身の組の並び。"""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in entries:
            archive.writestr(name, data)
    return buffer.getvalue()


GOOD_ZIP_ENTRIES = [
    ("DriftPilot/", b""),
    ("DriftPilot/DriftPilot.exe", b"new-exe"),
    ("DriftPilot/driftpilot-cli.exe", b"new-cli"),
    ("DriftPilot/_internal/base.dll", b"new-dll"),
    ("DriftPilot/README.txt", b"new-readme"),
]


class FakeResponse:
    def __init__(self, body: bytes, url: str, chunks: list[bytes] | None = None) -> None:
        self._chunks = list(chunks) if chunks is not None else [body[i : i + 7] for i in range(0, len(body), 7)]
        self.url = url

    def read(self, size: int = -1) -> bytes:
        return self._chunks.pop(0) if self._chunks else b""

    def geturl(self) -> str:
        return self.url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeUrlopen:
    """偽の urlopen。URL ごとの本文を返し、呼ばれた URL・ヘッダー・待ち時間を残す。"""

    def __init__(self, bodies: dict[str, bytes] | None = None, raises=None, final_url=None, during=None) -> None:
        self.bodies = dict(bodies or {})
        self.raises = raises
        self.final_url = final_url
        self.during = during
        self.calls: list[tuple[str, dict, float, str]] = []

    def __call__(self, request: urllib.request.Request, timeout: float):
        self.calls.append((request.full_url, dict(request.header_items()), timeout, request.get_method()))
        if self.during is not None:
            self.during(request.full_url)
        if self.raises is not None:
            raise self.raises
        return FakeResponse(self.bodies[request.full_url], self.final_url or request.full_url)

    def urls(self) -> list[str]:
        return [call[0] for call in self.calls]


def url_of(name: str) -> str:
    return f"{PREFIX}v{NEW}/{name}"


class Release:
    """架空の Release(配る物・一覧・署名)と、それを返す偽の urlopen。"""

    def __init__(self, package_name: str, package: bytes, *, key=None, sums=None, sig=None, sizes=None) -> None:
        self.key, self.public = key or new_key()
        self.package_name = package_name
        self.package = package
        self.sums = sums if sums is not None else sums_of({package_name: package, "other.txt": b"x"})
        self.sig = sig if sig is not None else signed(self.key, self.sums)
        sizes = sizes or {}
        self.bodies = {
            url_of(package_name): package,
            url_of(verify.SUMS_NAME): self.sums,
            url_of(verify.SIG_NAME): self.sig,
        }
        self.assets = (
            Asset(package_name, url_of(package_name), sizes.get("package", len(package))),
            Asset(verify.SUMS_NAME, url_of(verify.SUMS_NAME), sizes.get("sums", len(self.sums))),
            Asset(verify.SIG_NAME, url_of(verify.SIG_NAME), sizes.get("sig", len(self.sig))),
        )
        self.urlopen = FakeUrlopen(self.bodies)

    def status(self, latest: str = NEW) -> UpdateStatus:
        return UpdateStatus("newer", OLD, latest=latest, assets=self.assets)

    def keys(self) -> dict[str, bytes]:
        return {"main": self.public}


def windows_release(**kw) -> Release:
    return Release(WIN_ASSET, make_zip(GOOD_ZIP_ENTRIES), **kw)


def run_prepare(release: Release, kind: str, target: Path, **kw):
    options = {
        "kind": kind,
        "target": target,
        "pid": 4242,
        "keys": release.keys(),
        "download": partial(download_mod.download, urlopen=release.urlopen),
        "machine": "arm64",
    }
    options.update(kw)
    return prepare.prepare_update(release.status(), **options)


# --- 1. keys.py ---


def test_keys_are_32_bytes_and_marks_match():
    assert [key.name for key in keys_mod.KEYS] == ["main", "backup"]
    for key in keys_mod.KEYS:
        raw = key.raw()
        assert len(raw) == 32
        assert hashlib.sha256(raw).hexdigest()[:16] == key.mark
    assert keys_mod.MAIN_KEY.mark == "5c50466f5b7455a6" and keys_mod.BACKUP_KEY.mark == "80db1dccd1059a79"
    assert keys_mod.MAIN_KEY.public_b64 == "87mdqqFmD6/FrWg08mCph6qAOzlIJYCWGd50E0WL6rE="
    assert keys_mod.BACKUP_KEY.public_b64 == "tYTvYvSD5Si7CqWYvFy1RvKfDo2jCJd1ts11pc7mZPo="
    assert list(keys_mod.TRUSTED_KEYS) == ["main", "backup"]
    assert all(len(raw) == 32 for raw in keys_mod.TRUSTED_KEYS.values())


# --- 2. verify_signature ---


def test_signature_from_either_key_passes():
    main_key, main_pub = new_key()
    backup_key, backup_pub = new_key()
    table = {"main": main_pub, "backup": backup_pub}
    sums = sums_of({WIN_ASSET: b"abc"})
    assert verify.verify_signature(sums, signed(main_key, sums), table) == "main"
    assert verify.verify_signature(sums, signed(backup_key, sums), table) == "backup"
    assert verify.verify_signature(sums, signed(main_key, sums).rstrip(b"\n"), table) == "main"  # 改行なしも読める


def test_default_keys_are_the_trusted_keys():
    assert inspect.signature(verify.verify_signature).parameters["keys"].default is keys_mod.TRUSTED_KEYS
    key, _ = new_key()
    sums = sums_of({WIN_ASSET: b"abc"})
    with pytest.raises(SignatureError):
        verify.verify_signature(sums, signed(key, sums))  # 一時の鍵は本物の鍵の表では通らない


def test_changed_listing_other_key_and_bad_sig_fail():
    key, pub = new_key()
    other, _ = new_key()
    sums = sums_of({WIN_ASSET: b"abc"})
    sig = signed(key, sums)
    changed = bytearray(sums)
    changed[0] = ord("0") if changed[0] != ord("0") else ord("1")
    bad_sigs = [
        signed(other, sums),
        sig + b"\n",  # 改行が 2 つ
        b"not base64!\n",
        base64.b64encode(b"x" * 63) + b"\n",  # 63 バイト
        base64.b64encode(key.sign(sums)) + b"\r\n",
        b"",
        "署名".encode(),
    ]
    with pytest.raises(SignatureError) as caught:
        verify.verify_signature(bytes(changed), sig, {"main": pub})
    assert caught.value.message == UPDATE_SIGNATURE_FAILED
    for bad in bad_sigs:
        with pytest.raises(SignatureError):
            verify.verify_signature(sums, bad, {"main": pub})


def test_missing_cryptography_is_a_signature_error(monkeypatch):
    key, pub = new_key()
    sums = sums_of({WIN_ASSET: b"abc"})
    monkeypatch.setitem(sys.modules, "cryptography.hazmat.primitives.asymmetric.ed25519", None)
    with pytest.raises(SignatureError):
        verify.verify_signature(sums, signed(key, sums), {"main": pub})


# --- 3. parse_sums ---


def test_parse_sums_reads_the_right_shape():
    digest = "a" * 64
    assert verify.parse_sums(f"{digest}  {WIN_ASSET}\n{'b' * 64}  {MAC_ASSET}\n".encode()) == {
        WIN_ASSET: digest,
        MAC_ASSET: "b" * 64,
    }


@pytest.mark.parametrize(
    "text",
    [
        b"",
        ("A" * 64 + "  x.zip\n").encode(),  # 大文字
        ("a" * 64 + " x.zip\n").encode(),  # 空白 1 つ
        ("a" * 64 + "  x.zip\n" + "b" * 64 + "  x.zip\n").encode(),  # 同じ名前 2 行
        ("a" * 64 + "  x.zip\n\n").encode(),  # 空の行
        ("\n" + "a" * 64 + "  x.zip\n").encode(),
        ("a" * 64 + "  x.zip").encode(),  # 最後の LF が無い
        ("a" * 64 + "  x.zip\r\n").encode(),  # CR
        ("a" * 63 + "  x.zip\n").encode(),
        ("a" * 64 + "  dir/x.zip\n").encode(),
        ("a" * 64 + "  ファイル.zip\n").encode(),
    ],
)
def test_parse_sums_refuses_wrong_shapes(text):
    with pytest.raises(IntegrityError) as caught:
        verify.parse_sums(text)
    assert caught.value.message == UPDATE_INTEGRITY_FAILED


def test_sha256_file(tmp_path):
    path = tmp_path / "a.bin"
    path.write_bytes(b"x" * (2 * 1024 * 1024 + 5))
    assert verify.sha256_file(path) == hashlib.sha256(path.read_bytes()).hexdigest()


# --- 4. 確かめる順 ---


def test_verify_listing_checks_the_signature_before_reading(monkeypatch):
    key, pub = new_key()
    other, _ = new_key()
    sums = sums_of({WIN_ASSET: b"abc"})
    read = []
    monkeypatch.setattr(verify, "parse_sums", lambda data: read.append(data) or {})
    with pytest.raises(SignatureError):
        verify.verify_listing(sums, signed(other, sums), WIN_ASSET, {"main": pub})
    assert read == []


def test_verify_listing_needs_the_name_and_verify_file_checks_size_then_digest(tmp_path, monkeypatch):
    key, pub = new_key()
    sums = sums_of({WIN_ASSET: b"abc"})
    assert verify.verify_listing(sums, signed(key, sums), WIN_ASSET, {"main": pub}) == (
        "main",
        hashlib.sha256(b"abc").hexdigest(),
    )
    with pytest.raises(IntegrityError):
        verify.verify_listing(sums, signed(key, sums), MAC_ASSET, {"main": pub})
    path = tmp_path / WIN_ASSET
    path.write_bytes(b"abc")
    verify.verify_file(path, 3, hashlib.sha256(b"abc").hexdigest())
    hashed = []
    monkeypatch.setattr(verify, "sha256_file", lambda p: hashed.append(p) or "0" * 64)
    with pytest.raises(IntegrityError):
        verify.verify_file(path, 4, "0" * 64)  # 大きさが違えば指紋を計算しない
    assert hashed == []
    with pytest.raises(IntegrityError):
        verify.verify_file(path, 3, "f" * 64)
    assert hashed == [path]


def test_wrong_signature_stops_before_the_package_and_extraction(tmp_path):
    other, _ = new_key()
    release = windows_release()
    release.bodies[url_of(verify.SIG_NAME)] = signed(other, release.sums)
    release.urlopen.bodies = release.bodies
    extracted = []
    target = tmp_path / "DriftPilot"
    target.mkdir()
    with pytest.raises(SignatureError):
        run_prepare(release, "windows_zip", target, extract_zip=lambda *a: extracted.append(a))
    assert url_of(WIN_ASSET) not in release.urlopen.urls()  # 大きい配る物は取ってこない
    assert extracted == []
    assert not (target / "_update" / NEW).exists()


def test_wrong_size_and_wrong_digest_stop_before_extraction(tmp_path):
    target = tmp_path / "DriftPilot"
    target.mkdir()
    extracted = []
    # 大きさが Release の size と違う
    release = windows_release(sizes={"package": len(make_zip(GOOD_ZIP_ENTRIES)) + 1})
    with pytest.raises(IntegrityError):
        run_prepare(release, "windows_zip", target, extract_zip=lambda *a: extracted.append(a))
    # 指紋が一覧と違う
    package = make_zip(GOOD_ZIP_ENTRIES)
    key, pub = new_key()
    sums = sums_of({WIN_ASSET: package + b"!"})
    release = Release(WIN_ASSET, package, key=(key, pub), sums=sums)
    with pytest.raises(IntegrityError):
        run_prepare(release, "windows_zip", target, extract_zip=lambda *a: extracted.append(a))
    # 一覧に名前が無い
    release = Release(WIN_ASSET, package, key=(key, pub), sums=sums_of({MAC_ASSET: b"x"}))
    with pytest.raises(IntegrityError):
        run_prepare(release, "windows_zip", target, extract_zip=lambda *a: extracted.append(a))
    assert extracted == []
    assert not (target / "_update" / NEW).exists()


# --- 5. download ---


def test_download_refuses_other_urls_without_calling_urlopen(tmp_path):
    fake = FakeUrlopen()
    for url in (
        "https://example.invalid/DriftPilot.zip",
        "http://github.com/yusaku-umemoto/DriftPilot/releases/download/v1/x.zip",
        "https://github.com/yusaku-umemoto/DriftPilot/releases/x.zip",
        PREFIX + "v1/x .zip",
        None,
    ):
        with pytest.raises(IntegrityError):
            download_mod.download(url, tmp_path / "x.zip", 3, urlopen=fake)
    assert fake.calls == []
    assert list(tmp_path.iterdir()) == []


def test_download_writes_via_part_and_reports_progress(tmp_path):
    body = b"0123456789" * 5
    fake = FakeUrlopen({url_of("a.zip"): body})
    seen = []
    dest = download_mod.download(url_of("a.zip"), tmp_path / "a.zip", len(body), urlopen=fake, progress=seen.append)
    assert dest.read_bytes() == body
    assert seen[-1] == len(body) and seen == sorted(seen)
    assert not (tmp_path / "a.zip.part").exists()
    [(url, headers, timeout, method)] = fake.calls
    assert method == "GET" and timeout == 30
    assert {k.lower(): v for k, v in headers.items()} == {
        "user-agent": f"DriftPilot/{__version__}",
        "accept": "application/octet-stream",
    }


@pytest.mark.parametrize("size_change", [-1, 1])
def test_download_with_a_different_size_does_not_create_dest(tmp_path, size_change):
    body = b"x" * 20
    fake = FakeUrlopen({url_of("a.zip"): body})
    with pytest.raises(IntegrityError):
        download_mod.download(url_of("a.zip"), tmp_path / "a.zip", len(body) + size_change, urlopen=fake)
    assert list(tmp_path.iterdir()) == []


def test_download_refuses_a_non_https_final_url(tmp_path):
    fake = FakeUrlopen({url_of("a.zip"): b"abc"}, final_url="http://objects.example.invalid/a.zip")
    with pytest.raises(DownloadError):
        download_mod.download(url_of("a.zip"), tmp_path / "a.zip", 3, urlopen=fake)
    assert list(tmp_path.iterdir()) == []


def test_https_only_redirect_refuses_http_targets():
    handler = download_mod.HttpsOnlyRedirect()
    request = urllib.request.Request(url_of("a.zip"))
    with pytest.raises(urllib.error.HTTPError):
        handler.redirect_request(request, io.BytesIO(), 302, "Found", Message(), "http://objects.example.invalid/a.zip")
    with pytest.raises(urllib.error.HTTPError):
        handler.redirect_request(request, io.BytesIO(), 302, "Found", Message(), "ftp://objects.example.invalid/a.zip")
    nxt = handler.redirect_request(request, io.BytesIO(), 302, "Found", Message(), "https://objects.example.invalid/a.zip")
    assert nxt.full_url == "https://objects.example.invalid/a.zip"


def test_default_opener_uses_https_only_redirect_and_the_ssl_context(monkeypatch):
    contexts = []
    real = download_mod.ssl_context
    monkeypatch.setattr(download_mod, "ssl_context", lambda: contexts.append(1) or real())
    opener = download_mod.build_opener()
    kinds = {type(handler) for handler in opener.handlers}
    assert download_mod.HttpsOnlyRedirect in kinds
    assert urllib.request.HTTPRedirectHandler not in kinds
    assert contexts == [1]


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (urllib.error.HTTPError(url_of("a"), 404, "nf", Message(), None), UPDATE_REASON_NOT_FOUND),
        (urllib.error.URLError("down"), UPDATE_REASON_UNREACHABLE),
        (TimeoutError(), UPDATE_REASON_UNREACHABLE),
    ],
)
def test_download_errors_become_reasons(tmp_path, error, message):
    with pytest.raises(DownloadError) as caught:
        download_mod.download(url_of("a.zip"), tmp_path / "a.zip", 3, urlopen=FakeUrlopen(raises=error))
    assert caught.value.message == message


def test_download_can_be_cancelled(tmp_path):
    cancel = threading.Event()
    body = b"y" * 70
    fake = FakeUrlopen({url_of("a.zip"): body})
    with pytest.raises(UpdateCancelled):
        download_mod.download(
            url_of("a.zip"), tmp_path / "a.zip", len(body), urlopen=fake, cancel=cancel, progress=lambda n: cancel.set()
        )
    assert list(tmp_path.iterdir()) == []
    assert not issubclass(UpdateCancelled, UpdateError)


# --- 6. extract_zip ---


def write_zip(tmp_path: Path, entries) -> Path:
    path = tmp_path / "pkg.zip"
    path.write_bytes(make_zip(entries))
    return path


def test_extract_zip_extracts_a_good_zip(tmp_path):
    dest = tmp_path / "new"
    download_mod.extract_zip(write_zip(tmp_path, GOOD_ZIP_ENTRIES), dest)
    assert (dest / "DriftPilot" / "DriftPilot.exe").read_bytes() == b"new-exe"
    assert (dest / "DriftPilot" / "_internal" / "base.dll").read_bytes() == b"new-dll"


def symlink_entry():
    info = zipfile.ZipInfo("DriftPilot/link")
    info.external_attr = (0o120777 << 16)
    return info, b"DriftPilot.exe"


@pytest.mark.parametrize(
    "extra",
    [
        [("DriftPilot/../evil.txt", b"x")],
        [("/DriftPilot/evil.txt", b"x")],
        [("DriftPilot\\evil.txt", b"x")],
        [("DriftPilot/C:evil.txt", b"x")],
        [symlink_entry()],
        [("Other/evil.txt", b"x")],
        [("evil.txt", b"x")],
        [("DriftPilot/settings/config.toml", b"x")],
        [("DriftPilot/Settings/", b"")],
        [("DriftPilot/_update/plan.json", b"x")],
        [("DriftPilot/driftpilot.EXE", b"dup")],  # 大文字と小文字だけ違う同じ名前
    ],
)
def test_extract_zip_refuses_bad_entries_without_writing(tmp_path, extra):
    dest = tmp_path / "new"
    with pytest.raises(ContentError) as caught:
        download_mod.extract_zip(write_zip(tmp_path, GOOD_ZIP_ENTRIES + extra), dest)
    assert caught.value.message == UPDATE_CONTENT_FAILED
    assert not dest.exists()


def test_extract_zip_needs_the_exe(tmp_path):
    entries = [entry for entry in GOOD_ZIP_ENTRIES if entry[0] != "DriftPilot/DriftPilot.exe"]
    with pytest.raises(ContentError):
        download_mod.extract_zip(write_zip(tmp_path, entries), tmp_path / "new")
    assert not (tmp_path / "new").exists()


def test_extract_zip_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(download_mod, "ZIP_MAX_ENTRIES", len(GOOD_ZIP_ENTRIES) - 1)
    with pytest.raises(ContentError):
        download_mod.extract_zip(write_zip(tmp_path, GOOD_ZIP_ENTRIES), tmp_path / "new")
    monkeypatch.setattr(download_mod, "ZIP_MAX_ENTRIES", 20000)
    monkeypatch.setattr(download_mod, "ZIP_MAX_TOTAL_BYTES", 10)
    with pytest.raises(ContentError):
        download_mod.extract_zip(write_zip(tmp_path, GOOD_ZIP_ENTRIES), tmp_path / "new")
    assert not (tmp_path / "new").exists()
    assert download_mod.ZIP_MAX_TOTAL_BYTES == 10 and 2 * 1024**3 == 2147483648


def test_extract_zip_refuses_a_broken_file(tmp_path):
    path = tmp_path / "pkg.zip"
    path.write_bytes(b"not a zip")
    with pytest.raises(ContentError):
        download_mod.extract_zip(path, tmp_path / "new")


def test_fixed_values():
    assert PREFIX == "https://github.com/yusaku-umemoto/DriftPilot/releases/download/"
    assert download_mod.ASSET_MAX_BYTES == 1024**3
    assert download_mod.SUMS_MAX_BYTES == 64 * 1024 and download_mod.SIG_MAX_BYTES == 1024
    assert download_mod.ZIP_MAX_ENTRIES == 20000 and download_mod.ZIP_MAX_TOTAL_BYTES == 2 * 1024**3
    assert download_mod.READ_TIMEOUT_SECONDS == 30
    assert apply.OLD_EXIT_WAIT_SECONDS == 60 and apply.NEW_START_WAIT_SECONDS == 120
    assert prepare.STALE_SECONDS == 600 and prepare.APPLIER_WAIT_SECONDS == 30
    assert download_mod.asset_name("windows_zip", "1.2.3") == "DriftPilot-1.2.3-windows-x64.zip"
    assert download_mod.asset_name("mac_app", "1.2.3") == "DriftPilot-1.2.3-macos-arm64.dmg"


# --- 準備(Windows・Mac) ---


def test_prepare_windows_writes_the_plan(tmp_path):
    target = tmp_path / "DriftPilot"
    target.mkdir()
    seen = []
    release = windows_release()
    prepared = run_prepare(release, "windows_zip", target, progress=lambda *a: seen.append(a))
    staging = target / "_update" / NEW
    assert prepared.staging == staging and prepared.plan_path == staging / "plan.json"
    assert (staging / "new" / "DriftPilot" / "DriftPilot.exe").read_bytes() == b"new-exe"
    plan = json.loads(prepared.plan_path.read_text(encoding="utf-8"))
    assert plan == {
        "from_version": OLD,
        "to_version": NEW,
        "kind": "windows_zip",
        "target": str(target),
        "staging": str(staging),
        "pid": 4242,
        "key": "main",
    }
    stages = [stage for stage, *_ in seen]
    assert stages[0] == "downloading" and "verifying" in stages and stages[-1] == "preparing"
    # 取ってきた順: 一覧 → 署名 → 配る物
    assert release.urlopen.urls() == [url_of(verify.SUMS_NAME), url_of(verify.SIG_NAME), url_of(WIN_ASSET)]


class FakeDmgRun:
    """偽の hdiutil・ditto。attach で mount に .app を作り、ditto は copytree で写す。"""

    def __init__(self, *, app=True, fail=None) -> None:
        self.calls: list[list[str]] = []
        self.app = app
        self.fail = fail
        self.kwargs: list[dict] = []

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        self.kwargs.append(kwargs)
        if self.fail is not None and self.fail in argv:
            return subprocess.CompletedProcess(argv, 1)
        if argv[1] == "attach":
            mount = Path(argv[argv.index("-mountpoint") + 1])
            if self.app:
                binary = mount / "DriftPilot.app" / "Contents" / "MacOS" / "DriftPilot"
                binary.parent.mkdir(parents=True)
                binary.write_bytes(b"new-mac")
        elif argv[0] == download_mod.DITTO:
            import shutil

            shutil.copytree(argv[1], argv[2])
        return subprocess.CompletedProcess(argv, 0)


def mac_place(tmp_path):
    apps = tmp_path / "Applications"
    target = apps / "DriftPilot.app"
    binary = target / "Contents" / "MacOS" / "DriftPilot"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"old-mac")
    home = tmp_path / "home"
    home.mkdir()
    return target, home


def test_prepare_mac_copies_the_app_from_the_dmg(tmp_path):
    target, home = mac_place(tmp_path)
    run = FakeDmgRun()
    mount = tmp_path / "mnt"
    release = Release(MAC_ASSET, b"dmg-bytes")
    prepared = run_prepare(
        release,
        "mac_app",
        target,
        home=home,
        copy_app_from_dmg=partial(download_mod.copy_app_from_dmg, run=run, mkdtemp=lambda: (mount.mkdir() or str(mount))),
    )
    staging = home / "Library" / "Caches" / "DriftPilot" / "update" / NEW
    assert prepared.staging == staging
    assert (staging / "new" / "DriftPilot.app" / "Contents" / "MacOS" / "DriftPilot").read_bytes() == b"new-mac"
    assert run.calls[0] == [
        "/usr/bin/hdiutil", "attach", "-nobrowse", "-noautoopen", "-readonly", "-mountpoint", str(mount), str(staging / MAC_ASSET)
    ]
    assert run.calls[1] == ["/usr/bin/ditto", str(mount / "DriftPilot.app"), str(staging / "new" / "DriftPilot.app")]
    assert run.calls[2] == ["/usr/bin/hdiutil", "detach", str(mount)]
    assert all(kwargs.get("shell", False) is False for kwargs in run.kwargs)
    assert json.loads(prepared.plan_path.read_text(encoding="utf-8"))["kind"] == "mac_app"


def test_copy_app_from_dmg_detaches_with_force_and_refuses_missing_app(tmp_path):
    mount = tmp_path / "mnt"
    run = FakeDmgRun(app=False)
    with pytest.raises(ContentError):
        download_mod.copy_app_from_dmg(tmp_path / "x.dmg", tmp_path / "out.app", run=run, mkdtemp=lambda: (mount.mkdir() or str(mount)))
    assert run.calls[-1][:2] == ["/usr/bin/hdiutil", "detach"]
    mount2 = tmp_path / "mnt2"
    run = FakeDmgRun(fail=str(mount2))  # detach が失敗する(attach も mount の名前を含むので attach から失敗)
    with pytest.raises(ContentError):
        download_mod.copy_app_from_dmg(tmp_path / "x.dmg", tmp_path / "out.app", run=run, mkdtemp=lambda: (mount2.mkdir() or str(mount2)))
    mount3 = tmp_path / "mnt3"

    class DetachFails(FakeDmgRun):
        def __call__(self, argv, **kwargs):
            if argv[1] == "detach" and "-force" not in argv:
                self.calls.append(list(argv))
                return subprocess.CompletedProcess(argv, 16)
            return super().__call__(argv, **kwargs)

    run = DetachFails()
    download_mod.copy_app_from_dmg(tmp_path / "x.dmg", tmp_path / "ok.app", run=run, mkdtemp=lambda: (mount3.mkdir() or str(mount3)))
    assert run.calls[-2:] == [
        ["/usr/bin/hdiutil", "detach", str(mount3)],
        ["/usr/bin/hdiutil", "detach", "-force", str(mount3)],
    ]


def test_prepare_mac_refuses_non_arm64(tmp_path):
    target, home = mac_place(tmp_path)
    with pytest.raises(NoAssetError) as caught:
        run_prepare(Release(MAC_ASSET, b"dmg"), "mac_app", target, home=home, machine="x86_64")
    assert caught.value.message == UPDATE_NO_ASSET_MAC


def test_prepare_refuses_missing_assets_and_oversized_assets(tmp_path):
    target = tmp_path / "DriftPilot"
    target.mkdir()
    release = Release(MAC_ASSET, b"dmg")  # Windows に合う配る物が無い
    with pytest.raises(NoAssetError) as caught:
        run_prepare(release, "windows_zip", target)
    assert caught.value.message == UPDATE_NO_ASSET
    release = windows_release()
    release.assets = release.assets[:2]  # 署名が無い
    with pytest.raises(NoAssetError):
        run_prepare(release, "windows_zip", target)
    for sizes in ({"package": 1024**3 + 1}, {"sums": 64 * 1024 + 1}, {"sig": 1025}):
        with pytest.raises(IntegrityError):
            run_prepare(windows_release(sizes=sizes), "windows_zip", target)
    # 名前が完全に同じものだけ(版が違う名前は使わない)
    release = Release(f"DriftPilot-{NEW}-windows-x64.zip.old", b"x")
    with pytest.raises(NoAssetError):
        run_prepare(release, "windows_zip", target)


def test_prepare_refuses_places_it_cannot_write(tmp_path, monkeypatch):
    target = tmp_path / "DriftPilot"
    target.mkdir()

    def refuse(*args, **kwargs):
        raise PermissionError("読み取り専用(架空)")

    monkeypatch.setattr(prepare.tempfile, "mkdtemp", refuse)
    release = windows_release()
    with pytest.raises(NotWritableError) as caught:
        run_prepare(release, "windows_zip", target)
    assert caught.value.message == update_not_writable(str(target))
    assert release.urlopen.calls == []
    target_mac, home = mac_place(tmp_path)
    monkeypatch.setattr(prepare.tempfile, "NamedTemporaryFile", refuse)
    with pytest.raises(NotWritableError):
        run_prepare(Release(MAC_ASSET, b"dmg"), "mac_app", target_mac, home=home)


@pytest.mark.parametrize(
    "place",
    [
        "/Volumes/DriftPilot/DriftPilot.app",
        "/private/var/folders/xx/T/AppTranslocation/1234-ABCD/d/DriftPilot.app",
    ],
)
def test_prepare_mac_refuses_dmg_and_translocation(tmp_path, place):
    release = Release(MAC_ASSET, b"dmg")
    with pytest.raises(WrongLocationError) as caught:
        run_prepare(release, "mac_app", Path(place), home=tmp_path)
    assert caught.value.message == UPDATE_WRONG_LOCATION
    assert release.urlopen.calls == []


def test_cancel_removes_the_staging_folder(tmp_path):
    target = tmp_path / "DriftPilot"
    target.mkdir()
    cancel = threading.Event()
    release = windows_release()
    release.urlopen.during = lambda url: cancel.set() if url.endswith(WIN_ASSET) else None
    with pytest.raises(UpdateCancelled):
        run_prepare(release, "windows_zip", target, cancel=cancel)
    assert not (target / "_update" / NEW).exists()


def test_unexpected_errors_become_content_errors_and_clean_up(tmp_path):
    target = tmp_path / "DriftPilot"
    target.mkdir()

    def boom(*args):
        raise RuntimeError("想定外(架空)")

    with pytest.raises(ContentError):
        run_prepare(windows_release(), "windows_zip", target, extract_zip=boom)
    assert not (target / "_update" / NEW).exists()


# --- 9. 版 ---


@pytest.mark.parametrize("latest", [OLD, "0.0.9"])
def test_same_or_older_versions_are_not_prepared(tmp_path, latest):
    target = tmp_path / "DriftPilot"
    target.mkdir()
    release = windows_release()
    status = UpdateStatus("newer", OLD, latest=latest, assets=release.assets)
    with pytest.raises(NotNewerError) as caught:
        prepare.prepare_update(status, kind="windows_zip", target=target, keys=release.keys(), machine="arm64")
    assert caught.value.message == update_is_latest(__version__)
    assert not (target / "_update").exists()
    latest_status = UpdateStatus("latest", OLD, latest=NEW, assets=release.assets)
    with pytest.raises(NotNewerError):
        prepare.prepare_update(latest_status, kind="windows_zip", target=target, keys=release.keys(), machine="arm64")


def test_source_installs_are_not_prepared(tmp_path):
    with pytest.raises(NoAssetError):
        prepare.prepare_update(windows_release().status(), kind="source", target=tmp_path)


# --- 7. Windows の入れ替え ---


OLD_TREE = {
    "DriftPilot.exe": b"old-exe",
    "driftpilot-cli.exe": b"old-cli",
    "_internal/base.dll": b"old-dll",
    "_internal/old-only.dll": b"old-only",
    "README.txt": b"old-readme",
    "settings/config.toml": b"[gui]\nuser = true\n",
    "settings/webview/state.bin": b"user-webview",
    "my-notes.txt": b"mine",
    "_update/last-failed.log": b"old log",
}
NEW_TREE = {
    "DriftPilot.exe": b"new-exe",
    "driftpilot-cli.exe": b"new-cli",
    "_internal/base.dll": b"new-dll",
    "_internal/new-only.dll": b"new-only",
    "README.txt": b"new-readme",
    "LICENSE.txt": b"new-license",
}


def write_tree(root: Path, files: dict[str, bytes]) -> None:
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def read_tree(root: Path, skip: tuple[str, ...] = ()) -> dict[str, bytes]:
    found = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if path.is_file() and not any(rel == s or rel.startswith(s + "/") for s in skip):
            found[rel] = path.read_bytes()
    return found


def write_plan(folder: Path, /, **plan) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "plan.json"
    path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    return path


def windows_place(tmp_path):
    target = tmp_path / "DriftPilot"
    write_tree(target, OLD_TREE)
    staging = target / "_update" / NEW
    write_tree(staging / "new" / "DriftPilot", NEW_TREE)
    plan = write_plan(
        staging,
        from_version=OLD,
        to_version=NEW,
        kind="windows_zip",
        target=str(target),
        staging=str(staging),
        pid=4242,
        key="main",
    )
    return target, staging, plan


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds


class FakeProcess:
    def __init__(self, code=None) -> None:
        self.code = code

    def poll(self):
        return self.code


class Launcher:
    """偽の起動。--update-started のとき、how が ok なら started-ok を書き、exit なら先に終わった物を返す。"""

    def __init__(self, how: str = "ok") -> None:
        self.how = how
        self.calls: list[tuple[list[str], str]] = []

    def __call__(self, argv, cwd):
        self.calls.append((list(argv), cwd))
        if argv[1] == "--update-started":
            if self.how == "ok":
                Path(argv[2]).write_bytes(b"")
                return FakeProcess()
            if self.how == "exit":
                return FakeProcess(3)
            if self.how == "raise":
                raise OSError("起動できない(架空)")
        return FakeProcess()


def make_ops(*, how="ok", alive=lambda pid: False, copy_in=None, clock=None):
    clock = clock or FakeClock()
    launcher = Launcher(how)
    ops = apply.Ops(
        is_alive=alive,
        launch=launcher,
        copy_in=copy_in,
        sleep=clock.sleep,
        clock=clock.now,
        now=lambda: "2026-11-11T10:00:00+09:00",
    )
    return ops, launcher, clock


def test_windows_apply_copies_the_new_contents_and_keeps_settings(tmp_path):
    target, staging, plan = windows_place(tmp_path)
    sources = []

    def copy_in(source, dest):
        sources.append(source)
        apply._copy_tree_or_file(source, dest)

    ops, launcher, _clock = make_ops(copy_in=copy_in)
    assert apply.main(plan, ops=ops, version=NEW) == 0
    tree = read_tree(target, skip=("_update",))
    assert tree == {
        "DriftPilot.exe": b"new-exe",
        "driftpilot-cli.exe": b"new-cli",
        "_internal/base.dll": b"new-dll",
        "_internal/new-only.dll": b"new-only",
        "README.txt": b"new-readme",
        "LICENSE.txt": b"new-license",
        # settings\ と利用者のファイルはそのまま(中身も)
        "settings/config.toml": b"[gui]\nuser = true\n",
        "settings/webview/state.bin": b"user-webview",
        "my-notes.txt": b"mine",
    }
    assert (target / "_update" / "last-failed.log").read_bytes() == b"old log"  # _update\ の中の物にも触らない
    # 写したので、準備のフォルダーの新しい中身は元のまま残る。写す元は確かめを通った new\DriftPilot\ の直下だけ
    assert read_tree(staging / "new" / "DriftPilot") == NEW_TREE
    assert sources and all(source.parent == staging / "new" / "DriftPilot" for source in sources)
    assert sorted(source.name for source in sources) == sorted({name.split("/")[0] for name in NEW_TREE})
    # started-ok が書かれたので控えは消えた
    assert not (target / "_update" / f"backup-{OLD}").exists()
    assert (staging / "applier-ready").exists()
    [(argv, cwd)] = launcher.calls
    assert argv == [str(target / "DriftPilot.exe"), "--update-started", str(staging / "started-ok")]
    assert cwd == str(target)
    log = (staging / "update.log").read_text(encoding="utf-8")
    assert "backup\tDriftPilot.exe" in log and "copy\t_internal" in log and "done" in log


def test_windows_apply_with_the_default_copy(tmp_path):
    target, staging, plan = windows_place(tmp_path)
    ops, _launcher, _clock = make_ops()
    assert apply.main(plan, ops=ops, version=NEW) == 0
    assert (target / "_internal" / "new-only.dll").read_bytes() == b"new-only"
    assert not (target / "_internal" / "old-only.dll").exists()
    assert (target / "my-notes.txt").read_bytes() == b"mine"


def test_windows_apply_rolls_back_a_failed_copy(tmp_path):
    target, staging, plan = windows_place(tmp_path)
    before = read_tree(target)
    attempts = []

    def copy_in(source, dest):
        if source.name == "_internal":
            attempts.append(dest)
            dest.mkdir()
            (dest / "half.dll").write_bytes(b"half")  # 写しかけ
            raise PermissionError("使用中(架空)")
        apply._copy_tree_or_file(source, dest)

    ops, launcher, clock = make_ops(copy_in=copy_in)
    assert apply.main(plan, ops=ops, version=NEW) == 1
    assert len(attempts) == 10 and clock.sleeps == [0.5] * 9
    last = target / "_update" / "last-failed.log"
    after = read_tree(target, skip=("_update",))
    assert after == {k: v for k, v in before.items() if not k.startswith("_update/")}
    assert not (target / "_update" / f"backup-{OLD}").exists()
    assert "PermissionError" in last.read_text(encoding="utf-8")
    [(argv, cwd)] = launcher.calls
    assert argv == [str(target / "DriftPilot.exe"), "--update-failed", str(last)]


def test_windows_apply_retries_a_temporary_failure(tmp_path):
    target, staging, plan = windows_place(tmp_path)
    failures = {"n": 0}
    real_move = apply._move

    def move(source, dest):
        if source.name == "DriftPilot.exe" and failures["n"] < 3:
            failures["n"] += 1
            raise PermissionError("ウイルス対策ソフト(架空)")
        real_move(source, dest)

    ops, _launcher, clock = make_ops()
    ops.move = move
    assert apply.main(plan, ops=ops, version=NEW) == 0
    assert clock.sleeps[:3] == [0.5, 0.5, 0.5]
    assert (target / "DriftPilot.exe").read_bytes() == b"new-exe"


def test_windows_apply_rolls_back_when_the_new_version_exits_early(tmp_path):
    target, staging, plan = windows_place(tmp_path)
    before = read_tree(target, skip=("_update",))
    ops, launcher, _clock = make_ops(how="exit")
    assert apply.main(plan, ops=ops, version=NEW) == 1
    assert read_tree(target, skip=("_update",)) == before
    last = target / "_update" / "last-failed.log"
    assert [argv for argv, _cwd in launcher.calls] == [
        [str(target / "DriftPilot.exe"), "--update-started", str(staging / "started-ok")],
        [str(target / "DriftPilot.exe"), "--update-failed", str(last)],
    ]
    assert "new-exited" in last.read_text(encoding="utf-8")


def test_windows_apply_rolls_back_when_the_new_version_cannot_start(tmp_path):
    target, staging, plan = windows_place(tmp_path)
    before = read_tree(target, skip=("_update",))
    ops, launcher, _clock = make_ops(how="raise")
    assert apply.main(plan, ops=ops, version=NEW) == 1
    assert read_tree(target, skip=("_update",)) == before
    assert launcher.calls[-1][0][1] == "--update-failed"


def test_windows_apply_keeps_the_backup_after_120_seconds(tmp_path):
    target, staging, plan = windows_place(tmp_path)
    ops, launcher, clock = make_ops(how="hang")
    assert apply.main(plan, ops=ops, version=NEW) == 0
    assert clock.t >= 120
    assert (target / "DriftPilot.exe").read_bytes() == b"new-exe"
    assert (target / "_update" / f"backup-{OLD}" / "DriftPilot.exe").read_bytes() == b"old-exe"
    assert len(launcher.calls) == 1


def test_apply_waits_for_the_old_version_to_exit(tmp_path):
    target, staging, plan = windows_place(tmp_path)
    calls = []

    def alive(pid):
        calls.append(pid)
        return len(calls) < 4

    ops, _launcher, clock = make_ops(alive=alive)
    assert apply.main(plan, ops=ops, version=NEW) == 0
    assert calls == [4242] * 4


def test_apply_gives_up_when_the_old_version_keeps_running(tmp_path):
    target, staging, plan = windows_place(tmp_path)
    before = read_tree(target)
    ops, launcher, clock = make_ops(alive=lambda pid: True)
    assert apply.main(plan, ops=ops, version=NEW) == 1
    assert 60 <= clock.t < 61
    assert launcher.calls == []  # 古い版はまだ動いているので起動し直さない
    after = read_tree(target)
    assert {k: v for k, v in after.items() if not k.startswith("_update/")} == {
        k: v for k, v in before.items() if not k.startswith("_update/")
    }
    assert "old-still-running" in (target / "_update" / "last-failed.log").read_text(encoding="utf-8")


# --- 8. Mac の入れ替え ---


def mac_apply_place(tmp_path):
    target, home = mac_place(tmp_path)
    staging = home / "Library" / "Caches" / "DriftPilot" / "update" / NEW
    binary = staging / "new" / "DriftPilot.app" / "Contents" / "MacOS" / "DriftPilot"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"new-mac")
    plan = write_plan(
        staging,
        from_version=OLD,
        to_version=NEW,
        kind="mac_app",
        target=str(target),
        staging=str(staging),
        pid=4242,
        key="backup",
    )
    return target, home, staging, plan


def fake_ditto(calls):
    import shutil

    def copy_in(source, dest):
        calls.append((source, dest))
        if dest.exists():
            raise FileExistsError(dest)
        shutil.copytree(source, dest, symlinks=True)

    return copy_in


def test_mac_apply_replaces_the_app(tmp_path):
    target, home, staging, plan = mac_apply_place(tmp_path)
    calls = []
    ops, launcher, _clock = make_ops(copy_in=fake_ditto(calls))
    assert apply.main(plan, ops=ops, version=NEW, home=home) == 0
    assert (target / "Contents" / "MacOS" / "DriftPilot").read_bytes() == b"new-mac"
    assert calls == [(staging / "new" / "DriftPilot.app", target)]
    assert not (target.parent / f".DriftPilot-{OLD}-backup.app").exists()
    [(argv, cwd)] = launcher.calls
    assert argv == [str(target / "Contents" / "MacOS" / "DriftPilot"), "--update-started", str(staging / "started-ok")]


def test_mac_apply_rolls_back_a_failed_copy(tmp_path):
    target, home, staging, plan = mac_apply_place(tmp_path)

    def copy_in(source, dest):
        dest.mkdir()
        raise OSError("ditto が 1 で終わりました")

    ops, launcher, clock = make_ops(copy_in=copy_in)
    assert apply.main(plan, ops=ops, version=NEW, home=home) == 1
    assert (target / "Contents" / "MacOS" / "DriftPilot").read_bytes() == b"old-mac"
    assert not (target.parent / f".DriftPilot-{OLD}-backup.app").exists()
    last = home / "Library" / "Caches" / "DriftPilot" / "update" / "last-failed.log"
    assert last.exists()
    assert launcher.calls[-1][0] == [str(target / "Contents" / "MacOS" / "DriftPilot"), "--update-failed", str(last)]


def test_mac_apply_keeps_the_backup_after_120_seconds_and_touches_it(tmp_path):
    target, home, staging, plan = mac_apply_place(tmp_path)
    backup = target.parent / f".DriftPilot-{OLD}-backup.app"
    os.utime(target, (1, 1))
    ops, _launcher, _clock = make_ops(how="hang", copy_in=fake_ditto([]))
    assert apply.main(plan, ops=ops, version=NEW, home=home) == 0
    assert (backup / "Contents" / "MacOS" / "DriftPilot").read_bytes() == b"old-mac"
    assert time.time() - backup.stat().st_mtime < 600  # 掃除の 10 分は控えに移した時から数える


def test_mac_default_copy_uses_ditto_with_a_list(tmp_path, monkeypatch):
    runs = []
    monkeypatch.setattr(apply.subprocess, "run", lambda argv, **kw: runs.append((argv, kw)) or subprocess.CompletedProcess(argv, 0))
    apply._ditto(tmp_path / "a.app", tmp_path / "b.app")
    assert runs == [(["/usr/bin/ditto", str(tmp_path / "a.app"), str(tmp_path / "b.app")], {"check": False, "capture_output": True})]
    assert apply._copier(apply.Ops(), "mac_app") is apply._ditto
    assert apply._copier(apply.Ops(), "windows_zip") is apply._copy_tree_or_file


# --- 9. 版(入れ替える側) と plan.json ---


def test_apply_refuses_a_plan_for_another_version(tmp_path):
    target, staging, plan = windows_place(tmp_path)
    ops, launcher, _clock = make_ops()
    before = read_tree(target)
    assert apply.main(plan, ops=ops, version="9.9.9") == 2  # 自分の版が to_version と違う
    assert apply.main(plan, ops=ops, version=OLD) == 2
    assert read_tree(target) == before and launcher.calls == []
    assert not (staging / "applier-ready").exists()


@pytest.mark.parametrize(
    "change",
    [
        {"to_version": "9.8.6"},  # 準備のフォルダーの名前と違う
        {"from_version": NEW},  # 新しくない
        {"from_version": "9.9.9"},
        {"kind": "source"},
        {"pid": 0},
        {"pid": True},
        {"pid": "4242"},
        {"key": None},
        {"staging": "relative/9.8.7"},
        {"target": "/elsewhere/DriftPilot"},
    ],
)
def test_apply_refuses_wrong_plans_without_writing(tmp_path, change):
    target, staging, plan = windows_place(tmp_path)
    data = json.loads(plan.read_text(encoding="utf-8"))
    data.update(change)
    plan.write_text(json.dumps(data), encoding="utf-8")
    ops, launcher, _clock = make_ops()
    before = read_tree(target)
    assert apply.main(plan, ops=ops, version=data["to_version"] if change.get("to_version") else NEW) == 2
    assert read_tree(target) == before and launcher.calls == []


def test_apply_refuses_a_plan_outside_its_staging_folder(tmp_path):
    target, staging, plan = windows_place(tmp_path)
    moved = tmp_path / "elsewhere" / "plan.json"
    moved.parent.mkdir()
    moved.write_bytes(plan.read_bytes())
    ops, launcher, _clock = make_ops()
    assert apply.main(moved, ops=ops, version=NEW) == 2
    for bad in (tmp_path / "missing" / "plan.json", staging / "other.json"):
        assert apply.main(bad, ops=ops, version=NEW) == 2
    plan.write_bytes(b"{not json")
    assert apply.main(plan, ops=ops, version=NEW) == 2
    plan.write_bytes(b" " * (64 * 1024 + 1))
    assert apply.main(plan, ops=ops, version=NEW) == 2
    assert launcher.calls == []


def test_apply_refuses_a_mac_plan_outside_the_cache_folder(tmp_path):
    target, home, staging, plan = mac_apply_place(tmp_path)
    ops, launcher, _clock = make_ops(copy_in=fake_ditto([]))
    assert apply.main(plan, ops=ops, version=NEW, home=tmp_path / "other-home") == 2
    assert launcher.calls == []


# --- 10. gui_main.py ---


def load_gui_main():
    spec = importlib.util.spec_from_file_location("req253_gui_main", GUI_MAIN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_gui_main_apply_update_calls_apply_main_and_not_the_screen(monkeypatch):
    calls = []
    monkeypatch.setattr(apply, "main", lambda path: calls.append(path) or 7)
    monkeypatch.setattr(gui_web, "main", lambda **kw: pytest.fail("画面を開いた"))
    monkeypatch.setitem(sys.modules, "webview", None)  # 読もうとしたら ImportError
    monkeypatch.setattr(prepare, "cleanup_stale", lambda **kw: pytest.fail("掃除した"))
    module = load_gui_main()
    assert module.main(show=lambda text: pytest.fail(text), argv=["--apply-update", "/x/plan.json"]) == 7
    assert calls == ["/x/plan.json"]


def test_gui_main_apply_update_does_not_import_pywebview(tmp_path):
    code = (
        "import importlib.util, sys\n"
        f"spec = importlib.util.spec_from_file_location('m', {str(GUI_MAIN)!r})\n"
        "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
        f"code = m.main(argv=['--apply-update', {str(tmp_path / 'missing' / 'plan.json')!r}])\n"
        "print(code, 'webview' in sys.modules)\n"
    )
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=120, check=True)
    assert out.stdout.split() == ["2", "False"]


def test_gui_main_routes_the_other_arguments(monkeypatch):
    seen = []
    cleaned = []
    monkeypatch.setattr(gui_web, "main", lambda **kw: seen.append(kw) or 0)
    monkeypatch.setattr(prepare, "cleanup_stale", lambda **kw: cleaned.append(1))
    module = load_gui_main()
    assert module.main(show=lambda text: None) == 0
    assert module.main(show=lambda text: None, argv=["--update-started", "/s/started-ok"]) == 0
    assert module.main(show=lambda text: None, argv=["--update-failed", "/u/last-failed.log"]) == 0
    assert module.main(show=lambda text: None, argv=["-psn_0_1234"]) == 0
    assert module.main(show=lambda text: None, argv=["--apply-update"]) == 0  # 引数が足りなければ今と同じ
    assert [{k: v for k, v in kw.items() if k != "report"} for kw in seen] == [
        {},
        {"update_started": "/s/started-ok"},
        {"update_failed": "/u/last-failed.log"},
        {},
        {},
    ]
    assert len(cleaned) == 4  # --update-started のときだけ掃除しない


def test_gui_main_ignores_cleanup_errors(monkeypatch):
    monkeypatch.setattr(gui_web, "main", lambda **kw: 0)

    def boom(**kw):
        raise OSError("消せない(架空)")

    monkeypatch.setattr(prepare, "cleanup_stale", boom)
    assert load_gui_main().main(show=lambda text: None) == 0


def test_gui_main_passes_sys_argv():
    text = GUI_MAIN.read_text(encoding="utf-8")
    assert "sys.exit(main(argv=sys.argv[1:]))" in text
    assert "shell=True" not in text


def test_gui_web_main_passes_the_launch_notice_to_run(monkeypatch):
    runs = []
    monkeypatch.setattr(gui_web, "available", lambda: True)
    monkeypatch.setattr(app, "run", lambda **kw: runs.append(kw) or 0)
    assert gui_web.main(update_started="/s/9.8.7/started-ok") == 0
    assert gui_web.main(update_failed="/u/_update/last-failed.log") == 0
    assert gui_web.main(update_failed="/u/_update/other.txt") == 0
    assert gui_web.main() == 0
    assert runs[0]["launch"] == {"notice": update_done_notice(__version__), "started_marker": "/s/9.8.7/started-ok"}
    assert runs[1]["launch"] == {"notice": update_failed_notice("/u/_update/last-failed.log"), "started_marker": None}
    assert "launch" not in runs[2] and "launch" not in runs[3]


# --- 11. sign_release.py ---


def load_sign_release():
    spec = importlib.util.spec_from_file_location("req253_sign_release", SIGN_RELEASE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_key(key_dir: Path, name: str = "main") -> tuple[Ed25519PrivateKey, bytes]:
    key, pub = new_key()
    key_dir.mkdir(parents=True, exist_ok=True)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(PASSPHRASE.encode()),
    )
    (key_dir / f"{name}-signing-key.pem").write_bytes(pem)
    return key, pub


def release_folder(tmp_path, version=OLD) -> Path:
    folder = tmp_path / "dist"
    folder.mkdir(parents=True)
    (folder / f"DriftPilot-{version}-windows-x64.zip").write_bytes(b"zip-bytes")
    (folder / f"DriftPilot-{version}-macos-arm64.dmg").write_bytes(b"dmg-bytes")
    (folder / "notes.txt").write_bytes(b"not an asset")
    return folder


def test_sign_release_writes_sums_and_signature(tmp_path, capsys):
    tool = load_sign_release()
    _key, pub = write_key(tmp_path / "keys", "backup")
    folder = release_folder(tmp_path)
    asked, out = [], []
    code = tool.main(
        [str(folder), "--key", "backup"],
        ask=lambda prompt: asked.append(prompt) or PASSPHRASE,
        key_dir=tmp_path / "keys",
        out=out.append,
        keys={"backup": pub},
    )
    assert code == 0 and len(asked) == 1
    sums = (folder / "SHA256SUMS.txt").read_bytes()
    sig = (folder / "SHA256SUMS.txt.sig").read_bytes()
    dmg_digest, zip_digest = hashlib.sha256(b"dmg-bytes").hexdigest(), hashlib.sha256(b"zip-bytes").hexdigest()
    assert sums == (  # 名前の順
        f"{dmg_digest}  DriftPilot-{OLD}-macos-arm64.dmg\n" f"{zip_digest}  DriftPilot-{OLD}-windows-x64.zip\n"
    ).encode()
    assert verify.verify_signature(sums, sig, {"backup": pub}) == "backup"
    assert verify.parse_sums(sums).keys() == {f"DriftPilot-{OLD}-macos-arm64.dmg", f"DriftPilot-{OLD}-windows-x64.zip"}
    printed = "\n".join(out) + capsys.readouterr().out
    assert PASSPHRASE not in printed and PASSPHRASE not in "".join(asked)
    assert "BEGIN" not in printed
    assert f"合った鍵: backup（印 {keys_mod.key_mark(pub)}）" in out
    assert any(line.startswith("SHA256SUMS.txt.sig  ") for line in out)


def test_sign_release_build_sums_and_sign_functions(tmp_path):
    tool = load_sign_release()
    folder = release_folder(tmp_path)
    sums = tool.build_sums(folder)
    key, pub = new_key()
    sig = tool.sign(sums, key)
    assert sig.endswith(b"\n") and sig.count(b"\n") == 1
    assert verify.verify_signature(sums, sig, {"main": pub}) == "main"


def test_sign_release_stops_when_files_exist(tmp_path):
    tool = load_sign_release()
    _key, pub = write_key(tmp_path / "keys")
    folder = release_folder(tmp_path)
    (folder / "SHA256SUMS.txt.sig").write_bytes(b"old")
    with pytest.raises(SystemExit):
        tool.main([str(folder)], ask=lambda p: PASSPHRASE, key_dir=tmp_path / "keys", out=lambda s: None, keys={"main": pub})
    assert (folder / "SHA256SUMS.txt.sig").read_bytes() == b"old"
    assert not (folder / "SHA256SUMS.txt").exists()


def test_sign_release_stops_on_mixed_or_wrong_versions_or_no_assets(tmp_path):
    tool = load_sign_release()
    folder = release_folder(tmp_path)
    (folder / "DriftPilot-0.1.1-windows-x64.zip").write_bytes(b"other")
    with pytest.raises(SystemExit):
        tool.build_sums(folder)
    wrong = release_folder(tmp_path / "w", version="0.9.9")
    with pytest.raises(SystemExit):
        tool.build_sums(wrong)
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(SystemExit):
        tool.build_sums(empty)


def test_sign_release_wrong_passphrase_and_wrong_key(tmp_path, capsys):
    tool = load_sign_release()
    _key, pub = write_key(tmp_path / "keys")
    folder = release_folder(tmp_path)
    with pytest.raises(SystemExit) as caught:
        tool.main([str(folder)], ask=lambda p: "wrong-pass-phrase", key_dir=tmp_path / "keys", out=print, keys={"main": pub})
    assert "wrong-pass-phrase" not in str(caught.value.code)
    assert not (folder / "SHA256SUMS.txt").exists()
    # DriftPilot の公開の鍵と合わない鍵で署名したら、書いたファイルを消して止める
    _other, other_pub = new_key()
    with pytest.raises(SystemExit):
        tool.main([str(folder)], ask=lambda p: PASSPHRASE, key_dir=tmp_path / "keys", out=print, keys={"main": other_pub})
    assert not (folder / "SHA256SUMS.txt").exists() and not (folder / "SHA256SUMS.txt.sig").exists()
    assert PASSPHRASE not in capsys.readouterr().out


def test_sign_release_defaults():
    tool = load_sign_release()
    signature = inspect.signature(tool.main)
    assert signature.parameters["keys"].default is keys_mod.TRUSTED_KEYS
    assert tool.KEY_DIR == Path.home() / ".driftpilot-release"
    assert "getpass" in SIGN_RELEASE.read_text(encoding="utf-8")


# --- 12. 画面(「更新する」) ---


def newer_fetch():
    release = windows_release()
    data = {
        "tag_name": f"v{NEW}",
        "html_url": "https://github.com/yusaku-umemoto/DriftPilot/releases/tag/v9.8.7",
        "published_at": "2026-11-01T09:30:00Z",
        "body": "架空の変更",
        "assets": [{"name": a.name, "browser_download_url": a.browser_download_url, "size": a.size} for a in release.assets],
    }
    return lambda url: json.dumps(data).encode("utf-8")


def latest_fetch():
    return lambda url: json.dumps({"tag_name": f"v{OLD}", "assets": []}).encode("utf-8")


class FakeUpdater:
    """偽の prepare_update・start_applier・discard_update。"""

    def __init__(self, *, raises=None, started=True, during=None) -> None:
        self.raises = raises
        self.started = started
        self.during = during
        self.prepared: list = []
        self.applied: list = []
        self.discarded: list = []

    def prepare(self, status, *, cancel, progress):
        self.prepared.append(status)
        if self.during is not None:
            self.during(cancel, progress)
        if self.raises is not None:
            raise self.raises
        staging = Path("/架空/_update") / status.latest
        return prepare.PreparedUpdate(status.latest, "windows_zip", Path("/架空"), staging, staging / "plan.json")

    def start(self, prepared):
        self.applied.append(prepared)
        return self.started

    def discard(self, prepared):
        self.discarded.append(prepared)


def make_settings(where, kind="windows_zip", fetch=None, updater=None):
    updater = updater or FakeUpdater()
    api = SettingsApi(
        **where,
        web_version="6.2.1",
        install_kind_of=lambda: kind,
        update_fetch=fetch or newer_fetch(),
        prepare_update=updater.prepare,
        start_applier=updater.start,
        discard_update=updater.discard,
    )
    window = FakeWindow()
    api._attach(window)
    return api, window, updater


@pytest.mark.parametrize(("kind", "shown"), [("windows_zip", True), ("mac_app", True), ("source", False)])
def test_start_update_is_shown_only_for_newer_releases_of_built_installs(where, kind, shown):
    api, _window, _updater = make_settings(where, kind)
    assert view_of(api.state())["update"]["can_update"] is False
    update = view_of(api.check_update())["update"]
    assert update["can_update"] is shown
    assert update["preparing"] is False and update["progress"] == ""
    api2, _w, _u = make_settings(where, kind, fetch=latest_fetch())
    assert view_of(api2.check_update())["update"]["can_update"] is False


def test_start_and_cancel_take_no_arguments():
    assert list(inspect.signature(SettingsApi.start_update).parameters) == ["self"]
    assert list(inspect.signature(SettingsApi.cancel_update).parameters) == ["self"]


@pytest.mark.parametrize(("kind", "fetch"), [("source", newer_fetch()), ("windows_zip", latest_fetch()), ("windows_zip", None)])
def test_start_update_does_nothing_unless_newer_and_built(where, kind, fetch):
    api, _window, updater = make_settings(where, kind, fetch=fetch or newer_fetch())
    view_of(api.state())
    if fetch is not None:
        view_of(api.check_update())
    result = api.start_update()
    assert "confirm" not in result and updater.prepared == []


def test_start_update_returns_the_confirm_and_apply_starts_and_closes_all(where):
    api, window, updater = make_settings(where)
    closed = []
    api._set_close_all(lambda: closed.append(1))
    view_of(api.state())
    view_of(api.check_update())
    window.scripts.clear()
    result = api.start_update()
    assert result["ok"] is True
    [status] = updater.prepared
    assert status.latest == NEW  # 使うのは Python が持っている確かめの結果だけ
    assert result["confirm"] == {
        "title": "更新",
        "body": update_apply_confirm(NEW),
        "yes": "入れ替える",
        "no": "やめる",
        "action": "apply_update",
        "target": NEW,
    }
    assert update_apply_confirm(NEW) == (
        f"DriftPilot を閉じて {NEW} に入れ替えます。保存していない比較の結果は消えます。入れ替えた後に、新しい版が開きます。"
    )
    # 準備の間の状態を先に描かせた
    first = window.events_sent()[0]
    assert first["type"] == VIEW_EVENT and first["view"]["update"]["preparing"] is True
    assert first["view"]["update"]["progress"] == UPDATE_PREPARING
    assert updater.applied == [] and closed == []  # 確かめの前には入れ替えない
    out = api.answer(settings_form(result), "apply_update", NEW, True)
    assert out["ok"] is True and "notice" not in out
    assert len(updater.applied) == 1 and closed == [1] and updater.discarded == []


def test_answer_cancel_discards_and_does_not_start(where):
    api, _window, updater = make_settings(where)
    closed = []
    api._set_close_all(lambda: closed.append(1))
    view_of(api.state())
    view_of(api.check_update())
    result = api.start_update()
    api.answer(settings_form(result), "apply_update", NEW, False)
    assert updater.applied == [] and closed == [] and len(updater.discarded) == 1
    # もう待っている確かめは無い(同じ答えをもう一度送っても始まらない)
    api.answer(settings_form(result), "apply_update", NEW, True)
    assert updater.applied == []


def test_answer_for_another_version_does_nothing(where):
    api, _window, updater = make_settings(where)
    view_of(api.state())
    view_of(api.check_update())
    result = api.start_update()
    api.answer(settings_form(result), "apply_update", "9.9.9", True)
    assert updater.applied == []
    api.answer(settings_form(result), "apply_update", NEW, True)
    assert len(updater.applied) == 1


def test_apply_without_close_all_destroys_the_settings_window(where):
    api, window, updater = make_settings(where)
    view_of(api.state())
    view_of(api.check_update())
    result = api.start_update()
    api.answer(settings_form(result), "apply_update", NEW, True)
    assert window.destroyed == 1


def test_new_version_that_does_not_start_shows_a_notice(where):
    api, window, updater = make_settings(where, updater=FakeUpdater(started=False))
    closed = []
    api._set_close_all(lambda: closed.append(1))
    view_of(api.state())
    view_of(api.check_update())
    result = api.start_update()
    out = api.answer(settings_form(result), "apply_update", NEW, True)
    assert out["notice"] == {"title": "更新", "body": UPDATE_NOT_STARTED, "ok": "OK"}
    assert closed == [] and window.destroyed == 0 and len(updater.discarded) == 1


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (SignatureError(), UPDATE_SIGNATURE_FAILED),
        (IntegrityError(), UPDATE_INTEGRITY_FAILED),
        (NoAssetError(), UPDATE_NO_ASSET),
        (WrongLocationError(), UPDATE_WRONG_LOCATION),
        (ContentError(), UPDATE_CONTENT_FAILED),
        (DownloadError(UPDATE_REASON_UNREACHABLE), UPDATE_REASON_UNREACHABLE),
        (NotWritableError(update_not_writable("C:\\架空\\DriftPilot")), update_not_writable("C:\\架空\\DriftPilot")),
        (RuntimeError("想定外 /秘密のパス(架空)"), UPDATE_CONTENT_FAILED),
    ],
)
def test_failures_show_the_fixed_texts(where, error, text):
    api, _window, updater = make_settings(where, updater=FakeUpdater(raises=error))
    view_of(api.state())
    view_of(api.check_update())
    out = api.start_update()
    assert out["notice"] == {"title": "更新", "body": text, "ok": "OK"}
    update = out["view"]["update"]
    assert update["result"] == {"text": text, "state": "failed", "kind": "update_failed"}
    assert update["preparing"] is False and update["can_update"] is True
    assert "confirm" not in out
    # 確かめ直すと失敗の文は消える
    assert view_of(api.check_update())["update"]["result"]["kind"] == "newer"


def test_cancel_update_stops_the_preparation_quietly(where):
    seen = {}

    def during(cancel, progress):
        seen["result"] = api.cancel_update()
        seen["set"] = cancel.is_set()
        raise UpdateCancelled

    updater = FakeUpdater(during=during)
    api, _window, _u = make_settings(where, updater=updater)
    view_of(api.state())
    view_of(api.check_update())
    out = api.start_update()
    assert seen["set"] is True and seen["result"]["view"]["update"]["preparing"] is True
    assert "notice" not in out and "confirm" not in out
    assert out["view"]["update"]["preparing"] is False and out["view"]["update"]["progress"] == ""


def test_second_press_while_preparing_does_nothing(where):
    nested = {}

    def during(cancel, progress):
        nested["start"] = api.start_update()
        nested["check"] = api.check_update()

    updater = FakeUpdater(during=during)
    api, _window, _u = make_settings(where, updater=updater)
    view_of(api.state())
    view_of(api.check_update())
    api.start_update()
    assert len(updater.prepared) == 1
    assert "confirm" not in nested["start"] and nested["check"]["view"]["update"]["checking"] is False


def test_progress_texts_are_sent_when_they_change(where, monkeypatch):
    now = {"t": 100.0}
    monkeypatch.setattr(settings_api_module, "_clock", lambda: now["t"])
    mib = 1024 * 1024

    def during(cancel, progress):
        progress("downloading", 0, 2 * mib)
        progress("downloading", 0, 2 * mib)  # 同じ文は送らない
        now["t"] += 0.1
        progress("downloading", mib // 2, 2 * mib)  # 0.2 秒たっていないので送らない
        now["t"] += 0.2
        progress("downloading", mib, 2 * mib)
        progress("verifying", 2 * mib, 2 * mib)  # 段が変われば送る
        progress("preparing", 2 * mib, 2 * mib)

    api, window, _u = make_settings(where, updater=FakeUpdater(during=during))
    view_of(api.state())
    view_of(api.check_update())
    window.scripts.clear()
    api.start_update()
    texts = [event["view"]["update"]["progress"] for event in window.events_sent()]
    assert texts == [
        UPDATE_PREPARING,
        update_downloading(0, 2 * mib),
        update_downloading(mib, 2 * mib),
        UPDATE_VERIFYING,
        UPDATE_PREPARING,
    ]
    assert update_downloading(mib + mib // 2, 3 * mib) == "ダウンロード中… 1.5 / 3.0 MB"


def test_closing_the_window_cancels_and_discards(where):
    api, window, updater = make_settings(where)
    view_of(api.state())
    view_of(api.check_update())
    api.start_update()
    api.close()
    assert len(updater.discarded) == 1 and updater.applied == []


def settings_in_session(where, updater):
    """WebSession から設定の窓を開く(窓の上の × は、その窓の events.closed の知らせで表す)。"""
    opener = Opener()
    made = []

    def factory():
        api = SettingsApi(
            **where,
            web_version="6.2.1",
            install_kind_of=lambda: "windows_zip",
            update_fetch=newer_fetch(),
            prepare_update=updater.prepare,
            start_applier=updater.start,
            discard_update=updater.discard,
        )
        made.append(api)
        return api

    session = WebSession(create_window=opener, settings_api=factory)
    compare = CompareApi(session, **where, client_factory=FakeClient)
    session.attach_compare(compare, FakeWindow())
    session.open_settings()
    api, window = made[-1], opener.windows[-1]
    view_of(api.state())
    view_of(api.check_update())
    return session, api, window


def test_closing_the_window_with_x_while_preparing_stops_it(where):
    seen = {}

    def during(cancel, progress):
        window.events.closed.fire()  # 準備の途中に窓の上の × で閉じた(画面の「閉じる」は通らない)
        seen["cancelled"] = cancel.is_set()
        raise UpdateCancelled

    updater = FakeUpdater(during=during)
    session, api, window = settings_in_session(where, updater)
    out = api.start_update()
    assert seen["cancelled"] is True
    assert "confirm" not in out and "notice" not in out
    assert session._settings is None
    assert updater.applied == []


def test_closing_the_window_with_x_after_a_finished_preparation_discards_it(where):
    """準備が「やめる」の印を見ないまま終わっても、窓が閉じた後なら確かめを出さずに捨てる。"""
    updater = FakeUpdater(during=lambda cancel, progress: window.events.closed.fire())
    session, api, window = settings_in_session(where, updater)
    out = api.start_update()
    assert "confirm" not in out
    assert len(updater.discarded) == 1 and updater.applied == []


def test_closing_the_window_with_x_while_the_confirm_waits_discards_it(where):
    updater = FakeUpdater()
    session, api, window = settings_in_session(where, updater)
    result = api.start_update()
    assert result["confirm"]["action"] == "apply_update"
    window.events.closed.fire()
    assert len(updater.discarded) == 1 and session._settings is None
    api.answer(settings_form(result), "apply_update", NEW, True)  # 閉じた後の答えでは始まらない
    assert updater.applied == []
    assert "confirm" not in api.start_update() and len(updater.prepared) == 1  # 閉じた後は始めない


def test_on_closed_without_a_preparation_does_nothing(where):
    api, _window, updater = make_settings(where)
    view_of(api.state())
    api._on_closed()
    api._on_closed()
    assert updater.discarded == [] and updater.prepared == []


def test_settings_only_window_also_stops_the_preparation_on_close(monkeypatch):
    class Window:
        def __init__(self):
            from tests.test_gui_web_batch import FakeEvent

            self.events = type("Events", (), {})()
            self.events.closed = FakeEvent()

    class FakeWebviewModule:
        renderer = "cocoa"
        screens = []

        class WebViewException(Exception):
            pass

        def __init__(self):
            self.windows = []

        def create_window(self, *args, **kwargs):
            window = Window()
            self.windows.append((window, kwargs["js_api"]))
            return window

        def start(self, **kwargs):
            pass

    fake = FakeWebviewModule()
    monkeypatch.setitem(sys.modules, "webview", fake)
    monkeypatch.setattr(app.platform, "system", lambda: "Darwin")
    assert app.run(settings=True) == 0
    [(window, api)] = fake.windows
    assert api._on_closed in window.events.closed.handlers


def test_settings_html_and_js_have_the_update_buttons():
    assert 'id="start-update"' in SETTINGS_HTML and 'id="cancel-update"' in SETTINGS_HTML
    assert 'id="update-progress"' in SETTINGS_HTML
    assert GUI_WEB_TEXTS["settings.button.start_update"] == "更新する"
    assert GUI_WEB_TEXTS["settings.button.cancel_update"] == "やめる"
    assert 'call("start_update")' in SETTINGS_JS and 'call("cancel_update")' in SETTINGS_JS
    assert 'text($("update-progress"), update.progress);' in SETTINGS_JS
    assert '$("start-update").hidden = !update.can_update || update.preparing;' in SETTINGS_JS


def test_settings_api_still_has_no_file_writes():
    import ast

    tree = ast.parse((ROOT / "src" / "driftpilot" / "gui_web" / "settings_api.py").read_text(encoding="utf-8"))
    writes = {"open", "write_text", "write_bytes", "mkdir", "touch", "unlink", "rename", "replace", "rmtree", "copy2"}
    calls = {
        n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
    }
    assert not calls & writes


# --- 13. 掃除 ---


def aged(path: Path, seconds: float) -> Path:
    when = time.time() - seconds
    os.utime(path, (when, when))
    return path


def test_cleanup_removes_old_staging_and_backups_on_windows(tmp_path):
    target = tmp_path / "DriftPilot"
    root = target / "_update"
    old_stage = root / "0.1.5"
    new_stage = root / "0.2.0"
    old_backup = root / "backup-0.1.0"
    other = root / "notes"
    for folder in (old_stage, new_stage, old_backup, other):
        folder.mkdir(parents=True)
        (folder / "x").write_bytes(b"x")
    log = root / "last-failed.log"
    log.write_bytes(b"log")
    for path in (old_stage, old_backup, other, log):
        aged(path, 11 * 60)
    aged(new_stage, 5 * 60)
    removed = prepare.cleanup_stale(kind="windows_zip", target=target)
    assert sorted(p.name for p in removed) == ["0.1.5", "backup-0.1.0"]
    assert not old_stage.exists() and not old_backup.exists()
    assert new_stage.exists() and other.exists() and log.read_bytes() == b"log"


def test_cleanup_removes_old_staging_and_backups_on_mac(tmp_path):
    target, home = mac_place(tmp_path)
    root = home / "Library" / "Caches" / "DriftPilot" / "update"
    old_stage, new_stage = root / "0.1.5", root / "0.2.0"
    for folder in (old_stage, new_stage):
        folder.mkdir(parents=True)
    old_backup = target.parent / ".DriftPilot-0.1.0-backup.app"
    new_backup = target.parent / ".DriftPilot-0.1.1-backup.app"
    for folder in (old_backup, new_backup):
        (folder / "Contents").mkdir(parents=True)
    log = root / "last-failed.log"
    log.write_bytes(b"log")
    for path in (old_stage, old_backup, log):
        aged(path, 11 * 60)
    aged(target, 60 * 60)
    removed = prepare.cleanup_stale(kind="mac_app", target=target, home=home)
    assert sorted(p.name for p in removed) == [".DriftPilot-0.1.0-backup.app", "0.1.5"]
    assert new_stage.exists() and new_backup.exists() and log.exists() and target.exists()


def test_cleanup_does_nothing_for_source_installs(tmp_path):
    folder = tmp_path / "_update" / "0.1.5"
    folder.mkdir(parents=True)
    aged(folder, 3600)
    assert prepare.cleanup_stale() == []  # テストの中の入れ方は source
    assert prepare.cleanup_stale(kind="source", target=tmp_path) == []
    assert folder.exists()


def test_cleanup_ignores_failures(tmp_path, monkeypatch):
    target = tmp_path / "DriftPilot"
    folder = target / "_update" / "0.1.5"
    folder.mkdir(parents=True)
    aged(folder, 3600)
    monkeypatch.setattr(prepare.shutil, "rmtree", lambda path, ignore_errors=False: None)
    assert prepare.cleanup_stale(kind="windows_zip", target=target) == []


# --- 新しい版の起動(start_applier) ---


def prepared_in(tmp_path, kind="windows_zip"):
    staging = tmp_path / "DriftPilot" / "_update" / NEW
    staging.mkdir(parents=True)
    return prepare.PreparedUpdate(NEW, kind, tmp_path / "DriftPilot", staging, staging / "plan.json")


def test_start_applier_launches_detached_and_waits_for_ready(tmp_path):
    prepared = prepared_in(tmp_path)
    calls = []
    clock = FakeClock()

    def popen(argv, **kwargs):
        calls.append((argv, kwargs))
        return FakeProcess()

    def sleep(seconds):
        clock.sleep(seconds)
        if clock.t >= 1.0:
            (prepared.staging / "applier-ready").write_bytes(b"")

    assert prepare.start_applier(prepared, popen=popen, sleep=sleep, clock=clock.now) is True
    [(argv, kwargs)] = calls
    assert argv == [
        str(prepared.staging / "new" / "DriftPilot" / "DriftPilot.exe"),
        "--apply-update",
        str(prepared.plan_path),
    ]
    assert kwargs["creationflags"] == 0x00000008 | 0x00000200
    assert kwargs["cwd"] == str(prepared.staging) and "shell" not in kwargs
    mac = prepare.PreparedUpdate(NEW, "mac_app", tmp_path / "DriftPilot.app", prepared.staging, prepared.plan_path)
    calls.clear()
    assert prepare.start_applier(mac, popen=popen, sleep=sleep, clock=clock.now) is True
    assert calls[0][0][0] == str(prepared.staging / "new" / "DriftPilot.app" / "Contents" / "MacOS" / "DriftPilot")
    assert calls[0][1]["start_new_session"] is True


def test_start_applier_gives_up_after_30_seconds_or_early_exit(tmp_path):
    prepared = prepared_in(tmp_path)
    killed = []

    class Hanging(FakeProcess):
        def kill(self):
            killed.append(1)

    clock = FakeClock()
    assert prepare.start_applier(prepared, popen=lambda argv, **kw: Hanging(), sleep=clock.sleep, clock=clock.now) is False
    assert 30 <= clock.t < 30.5 and killed == [1]
    clock = FakeClock()
    assert prepare.start_applier(prepared, popen=lambda argv, **kw: FakeProcess(1), sleep=clock.sleep, clock=clock.now) is False

    def refuse(argv, **kw):
        raise OSError("起動できない(架空)")

    assert prepare.start_applier(prepared, popen=refuse, sleep=clock.sleep, clock=clock.now) is False


# --- 14. 自己診断 ---


def test_selfcheck_has_the_signature_line_after_metadata():
    checks = selfcheck.run_checks()
    names = [check.name for check in checks]
    assert names[names.index(SELFCHECK_METADATA) + 1] == SELFCHECK_SIGNATURE == "署名の確かめ"
    [line] = [check for check in checks if check.name == SELFCHECK_SIGNATURE]
    assert line.ok is True
    assert line.detail == "Ed25519・main 5c50466f5b7455a6・backup 80db1dccd1059a79"


def test_selfcheck_fails_when_a_key_mark_is_broken(monkeypatch):
    broken = keys_mod.TrustedKey("main", keys_mod.MAIN_KEY.public_b64, "0000000000000000")
    monkeypatch.setattr(keys_mod, "KEYS", (broken, keys_mod.BACKUP_KEY))
    check = selfcheck._guarded(SELFCHECK_SIGNATURE, selfcheck._check_signature)
    assert check.ok is False and "main" in check.detail


def test_selfcheck_fails_without_cryptography(monkeypatch):
    monkeypatch.setitem(sys.modules, "cryptography", None)
    check = selfcheck._guarded(SELFCHECK_SIGNATURE, selfcheck._check_signature)
    assert check.ok is False and "cryptography" in check.detail


def test_selfcheck_fails_when_verification_is_broken(monkeypatch):
    monkeypatch.setattr(verify, "verify_signature", lambda *a, **k: "rfc8032")  # 何でも通してしまう
    check = selfcheck._guarded(SELFCHECK_SIGNATURE, selfcheck._check_signature)
    assert check.ok is False


# --- 15. 起動時の知らせと started-ok ---


def launch_windows(where, *, notice, marker, written, compare=True):
    opener = Opener()
    created = []

    def batch_factory(session):
        api = BatchApi(session, **where, client_factory=FakeClient)
        created.append(api)
        return api

    session = WebSession(
        create_window=opener,
        batch_api=batch_factory,
        run_in_background=lambda work: work(),
        launch_notice=notice,
        started_marker=marker,
        write_started=written.append,
    )
    compare_api = None
    if compare:
        compare_api = CompareApi(session, **where, client_factory=FakeClient)
        session.attach_compare(compare_api, FakeWindow())
    return session, compare_api, opener, created


def test_update_started_shows_the_notice_and_writes_started_ok_once(where):
    written = []
    notice = update_done_notice(NEW)
    session, compare, opener, created = launch_windows(where, notice=notice, marker="/s/started-ok", written=written)
    assert view_of(compare.state())["update_notice"] == notice
    assert written == ["/s/started-ok"]
    view_of(compare.state())
    session.open_batch()
    assert view_of(created[-1].state())["update_notice"] == notice
    assert written == ["/s/started-ok"]  # 1 回だけ
    assert notice == f"{NEW} に更新しました"


def test_update_failed_notice_in_both_windows_and_dismiss(where):
    written = []
    notice = update_failed_notice("C:\\架空\\DriftPilot\\_update\\last-failed.log")
    session, compare, opener, created = launch_windows(where, notice=notice, marker=None, written=written)
    assert view_of(compare.state())["update_notice"] == notice
    session.open_batch()
    assert view_of(created[-1].state())["update_notice"] == notice
    assert written == []
    view_of(compare.dismiss_update_notice())
    assert view_of(created[-1].state())["update_notice"] is None
    assert notice == "更新できなかったので、元の版に戻しました。記録: C:\\架空\\DriftPilot\\_update\\last-failed.log"


def test_batch_window_alone_writes_started_ok(where):
    written = []
    session, _c, opener, created = launch_windows(where, notice="n", marker="/s/started-ok", written=written, compare=False)
    session.open_batch()
    view_of(created[-1].state())
    assert written == ["/s/started-ok"]


def test_launch_notice_wins_over_the_automatic_check(where):
    from tests.test_gui_web_settings import user_file, write

    write(user_file(where), "[gui]\nauto_update_check = true\n")
    session = WebSession(
        create_window=Opener(),
        update_fetch=newer_fetch(),
        run_in_background=lambda work: work(),
        launch_notice="起動の知らせ(架空)",
    )
    compare = CompareApi(session, **where, client_factory=FakeClient)
    session.attach_compare(compare, FakeWindow())
    assert view_of(compare.state())["update_notice"] == "起動の知らせ(架空)"
    assert session._update_notice is None


def test_close_all_destroys_every_window(where):
    session, compare, opener, created = launch_windows(where, notice=None, marker=None, written=[])
    compare_window = session._compare[0]
    session.open_batch()
    session.open_settings()
    session.close_all()
    assert compare_window.destroyed == 1
    assert all(window.destroyed >= 1 for window in opener.windows)


def test_session_passes_close_all_to_the_settings_window(where):
    session = WebSession(create_window=Opener(), settings_api=lambda: SettingsApi(**where))
    compare = CompareApi(session, **where, client_factory=FakeClient)
    session.attach_compare(compare, FakeWindow())
    session.open_settings()
    assert session._settings[1]._close_all == session.close_all


def test_write_started_ok_checks_the_place(tmp_path):
    target = tmp_path / "DriftPilot"
    staging = target / "_update" / NEW
    staging.mkdir(parents=True)
    assert apply.write_started_ok(staging / "started-ok", kind="windows_zip", target=target) is True
    assert (staging / "started-ok").exists()
    assert apply.write_started_ok(staging / "other", kind="windows_zip", target=target) is False
    elsewhere = tmp_path / "elsewhere" / NEW
    elsewhere.mkdir(parents=True)
    assert apply.write_started_ok(elsewhere / "started-ok", kind="windows_zip", target=target) is False
    assert not (elsewhere / "started-ok").exists()
    assert apply.write_started_ok(staging / "started-ok", kind="source", target=target) is False
    assert apply.write_started_ok(None) is False
    home = tmp_path / "home"
    mac_staging = home / "Library" / "Caches" / "DriftPilot" / "update" / NEW
    mac_staging.mkdir(parents=True)
    assert apply.write_started_ok(mac_staging / "started-ok", kind="mac_app", target=tmp_path / "A.app", home=home) is True


def test_read_failed_log_arg():
    assert apply.read_failed_log_arg("/x/_update/last-failed.log") == "/x/_update/last-failed.log"
    assert apply.read_failed_log_arg("/x/_update/update.log") is None
    assert apply.read_failed_log_arg("/x/last-failed.log\n") is None
    assert apply.read_failed_log_arg(None) is None
