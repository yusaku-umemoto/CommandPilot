"""新しい版を取ってきて署名を確認し、展開する（REQ-90 / ADR-0043 決定3・4）。署名・SHA-256・取ってくる・zip の展開・dmg・準備。

DriftPilot の tests/test_req253_self_update.py（third_party_src/driftpilot-29bd154/tests/ に材料として置いた）の、update/ の部分を CommandPilot の値で書き直したもの。
本物のネットワークにはつながない（urlopen は偽物。tests/conftest.py の安全網も既定の接続を断る）。本物の CommandPilot・hdiutil・ditto は動かさない（起動・外のコマンドは偽物）。
鍵は一時の Ed25519 だけ（秘密の鍵は読まない・作らない。決定者が作った鍵の秘密の鍵は無い）。版・名前・中身はすべて架空。

1. keys.py の 2 つの鍵（決定者から受け取った値）
2. verify_signature
3. parse_sums
4. 確かめる順（署名 → 一覧 → 大きさ → SHA-256）
5. download
6. extract_zip
7. 準備（Windows・Mac）・始める前に止める場合
"""

import base64
import hashlib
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

from commandpilot import __version__
from commandpilot.update import apply, prepare, verify
from commandpilot.update import download as download_mod
from commandpilot.update import keys as keys_mod
from commandpilot.update.check import REASON_FAILED, REASON_NOT_FOUND, Asset, UpdateStatus, parse_version
from commandpilot.update.errors import (
    CONTENT_FAILED,
    INTEGRITY_FAILED,
    NO_ASSET,
    NO_ASSET_MAC,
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
    UpdateError,
    WrongLocationError,
    not_newer_text,
    not_writable_text,
)

OLD, NEW = __version__, "9.8.7"  # 今の版と、架空の新しい版
PREFIX = download_mod.DOWNLOAD_PREFIX
WIN_ASSET = f"CommandPilot-{NEW}-windows-x64.zip"
MAC_ASSET = f"CommandPilot-{NEW}-macos-arm64.dmg"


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
    ("CommandPilot/", b""),
    ("CommandPilot/CommandPilot.exe", b"new-exe"),
    ("CommandPilot/commandpilot-cli.exe", b"new-cli"),
    ("CommandPilot/_internal/base.dll", b"new-dll"),
    ("CommandPilot/README.txt", b"new-readme"),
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
    """架空の Release（配る物・一覧・署名）と、それを返す偽の urlopen。"""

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


def test_keys_are_32_bytes_and_marks_match_the_values_from_the_decider():
    """決定者から受け取った公開の鍵（REQ-90 §1。2026-12-03）。入れた base64 を解いた 32 バイトの SHA-256 の頭 16 桁が、受け取った印と一致する。"""
    assert [key.name for key in keys_mod.KEYS] == ["main", "backup"]
    for key in keys_mod.KEYS:
        raw = key.raw()
        assert len(raw) == 32
        assert hashlib.sha256(raw).hexdigest()[:16] == key.mark
    assert keys_mod.MAIN_KEY.mark == "27b32e3e13cac46a" and keys_mod.BACKUP_KEY.mark == "28773d3a84b344cc"
    assert keys_mod.MAIN_KEY.public_b64 == "A+H2XLrV7ecyM5+qfLcrjk+DLkYR/tbzkT7LbQja7+Q="
    assert keys_mod.BACKUP_KEY.public_b64 == "kfOhQn9Y5xTgLARUTnWsSpWS0uqFh+LWuyV2Or5MxCI="
    assert list(keys_mod.TRUSTED_KEYS) == ["main", "backup"]
    assert all(len(raw) == 32 for raw in keys_mod.TRUSTED_KEYS.values())
    assert keys_mod.key_mark(keys_mod.MAIN_KEY.raw()) == "27b32e3e13cac46a"


def test_the_keys_of_driftpilot_are_not_included():
    """DriftPilot の鍵（印 5c50466f5b7455a6・80db1dccd1059a79）は入れない。"""
    marks = {key.mark for key in keys_mod.KEYS}
    assert marks.isdisjoint({"5c50466f5b7455a6", "80db1dccd1059a79"})
    for text in (keys_mod.MAIN_KEY.public_b64, keys_mod.BACKUP_KEY.public_b64):
        assert text not in ("87mdqqFmD6/FrWg08mCph6qAOzlIJYCWGd50E0WL6rE=", "tYTvYvSD5Si7CqWYvFy1RvKfDo2jCJd1ts11pc7mZPo=")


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
    assert caught.value.message == SIGNATURE_FAILED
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
    assert caught.value.message == INTEGRITY_FAILED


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
    target = tmp_path / "CommandPilot"
    target.mkdir()
    with pytest.raises(SignatureError):
        run_prepare(release, "windows_zip", target, extract_zip=lambda *a: extracted.append(a))
    assert url_of(WIN_ASSET) not in release.urlopen.urls()  # 大きい配る物は取ってこない
    assert extracted == []
    assert not (target / "_update" / NEW).exists()


def test_wrong_size_and_wrong_digest_stop_before_extraction(tmp_path):
    target = tmp_path / "CommandPilot"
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
        "https://example.invalid/CommandPilot.zip",
        "http://github.com/yusaku-umemoto/CommandPilot/releases/download/v1/x.zip",
        "https://github.com/yusaku-umemoto/CommandPilot/releases/x.zip",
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
        "user-agent": f"CommandPilot/{__version__}",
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
        (urllib.error.HTTPError(url_of("a"), 404, "nf", Message(), None), REASON_NOT_FOUND),
        (urllib.error.URLError("down"), REASON_FAILED),
        (TimeoutError(), REASON_FAILED),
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
    assert (dest / "CommandPilot" / "CommandPilot.exe").read_bytes() == b"new-exe"
    assert (dest / "CommandPilot" / "_internal" / "base.dll").read_bytes() == b"new-dll"


def symlink_entry():
    info = zipfile.ZipInfo("CommandPilot/link")
    info.external_attr = (0o120777 << 16)
    return info, b"CommandPilot.exe"


@pytest.mark.parametrize(
    "extra",
    [
        [("CommandPilot/../evil.txt", b"x")],
        [("/CommandPilot/evil.txt", b"x")],
        [("CommandPilot\\evil.txt", b"x")],
        [("CommandPilot/C:evil.txt", b"x")],
        [symlink_entry()],
        [("Other/evil.txt", b"x")],
        [("evil.txt", b"x")],
        [("CommandPilot/settings/config.toml", b"x")],
        [("CommandPilot/Settings/", b"")],
        [("CommandPilot/_update/plan.json", b"x")],
        [("CommandPilot/commandpilot.EXE", b"dup")],  # 大文字と小文字だけ違う同じ名前
    ],
)
def test_extract_zip_refuses_bad_entries_without_writing(tmp_path, extra):
    dest = tmp_path / "new"
    with pytest.raises(ContentError) as caught:
        download_mod.extract_zip(write_zip(tmp_path, GOOD_ZIP_ENTRIES + extra), dest)
    assert caught.value.message == CONTENT_FAILED
    assert not dest.exists()


def test_extract_zip_needs_the_exe(tmp_path):
    entries = [entry for entry in GOOD_ZIP_ENTRIES if entry[0] != "CommandPilot/CommandPilot.exe"]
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
    assert PREFIX == "https://github.com/yusaku-umemoto/CommandPilot/releases/download/"
    assert download_mod.ASSET_MAX_BYTES == 1024**3
    assert download_mod.SUMS_MAX_BYTES == 64 * 1024 and download_mod.SIG_MAX_BYTES == 1024
    assert download_mod.ZIP_MAX_ENTRIES == 20000 and download_mod.ZIP_MAX_TOTAL_BYTES == 2 * 1024**3
    assert download_mod.READ_TIMEOUT_SECONDS == 30
    assert apply.OLD_EXIT_WAIT_SECONDS == 60 and apply.NEW_START_WAIT_SECONDS == 120
    assert prepare.STALE_SECONDS == 600 and prepare.APPLIER_WAIT_SECONDS == 30
    assert download_mod.asset_name("windows_zip", "1.2.3") == "CommandPilot-1.2.3-windows-x64.zip"
    assert download_mod.asset_name("mac_app", "1.2.3") == "CommandPilot-1.2.3-macos-arm64.dmg"


# --- 準備(Windows・Mac) ---


def test_prepare_windows_writes_the_plan(tmp_path):
    target = tmp_path / "CommandPilot"
    target.mkdir()
    seen = []
    release = windows_release()
    prepared = run_prepare(release, "windows_zip", target, progress=lambda *a: seen.append(a))
    staging = target / "_update" / NEW
    assert prepared.staging == staging and prepared.plan_path == staging / "plan.json"
    assert (staging / "new" / "CommandPilot" / "CommandPilot.exe").read_bytes() == b"new-exe"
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
                binary = mount / "CommandPilot.app" / "Contents" / "MacOS" / "CommandPilot"
                binary.parent.mkdir(parents=True)
                binary.write_bytes(b"new-mac")
        elif argv[0] == download_mod.DITTO:
            import shutil

            shutil.copytree(argv[1], argv[2])
        return subprocess.CompletedProcess(argv, 0)


def mac_place(tmp_path):
    apps = tmp_path / "Applications"
    target = apps / "CommandPilot.app"
    binary = target / "Contents" / "MacOS" / "CommandPilot"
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
    staging = home / "Library" / "Caches" / "CommandPilot" / "update" / NEW
    assert prepared.staging == staging
    assert (staging / "new" / "CommandPilot.app" / "Contents" / "MacOS" / "CommandPilot").read_bytes() == b"new-mac"
    assert run.calls[0] == [
        "/usr/bin/hdiutil", "attach", "-nobrowse", "-noautoopen", "-readonly", "-mountpoint", str(mount), str(staging / MAC_ASSET)
    ]
    assert run.calls[1] == ["/usr/bin/ditto", str(mount / "CommandPilot.app"), str(staging / "new" / "CommandPilot.app")]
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
    assert caught.value.message == NO_ASSET_MAC


def test_prepare_refuses_missing_assets_and_oversized_assets(tmp_path):
    target = tmp_path / "CommandPilot"
    target.mkdir()
    release = Release(MAC_ASSET, b"dmg")  # Windows に合う配る物が無い
    with pytest.raises(NoAssetError) as caught:
        run_prepare(release, "windows_zip", target)
    assert caught.value.message == NO_ASSET
    release = windows_release()
    release.assets = release.assets[:2]  # 署名が無い
    with pytest.raises(NoAssetError):
        run_prepare(release, "windows_zip", target)
    for sizes in ({"package": 1024**3 + 1}, {"sums": 64 * 1024 + 1}, {"sig": 1025}):
        with pytest.raises(IntegrityError):
            run_prepare(windows_release(sizes=sizes), "windows_zip", target)
    # 名前が完全に同じものだけ(版が違う名前は使わない)
    release = Release(f"CommandPilot-{NEW}-windows-x64.zip.old", b"x")
    with pytest.raises(NoAssetError):
        run_prepare(release, "windows_zip", target)


def test_prepare_refuses_places_it_cannot_write(tmp_path, monkeypatch):
    target = tmp_path / "CommandPilot"
    target.mkdir()

    def refuse(*args, **kwargs):
        raise PermissionError("読み取り専用(架空)")

    monkeypatch.setattr(prepare.tempfile, "mkdtemp", refuse)
    release = windows_release()
    with pytest.raises(NotWritableError) as caught:
        run_prepare(release, "windows_zip", target)
    assert caught.value.message == not_writable_text(str(target))
    assert release.urlopen.calls == []
    target_mac, home = mac_place(tmp_path)
    monkeypatch.setattr(prepare.tempfile, "NamedTemporaryFile", refuse)
    with pytest.raises(NotWritableError):
        run_prepare(Release(MAC_ASSET, b"dmg"), "mac_app", target_mac, home=home)


@pytest.mark.parametrize(
    "place",
    [
        "/Volumes/CommandPilot/CommandPilot.app",
        "/private/var/folders/xx/T/AppTranslocation/1234-ABCD/d/CommandPilot.app",
    ],
)
def test_prepare_mac_refuses_dmg_and_translocation(tmp_path, place):
    release = Release(MAC_ASSET, b"dmg")
    with pytest.raises(WrongLocationError) as caught:
        run_prepare(release, "mac_app", Path(place), home=tmp_path)
    assert caught.value.message == WRONG_LOCATION
    assert release.urlopen.calls == []


def test_cancel_removes_the_staging_folder(tmp_path):
    target = tmp_path / "CommandPilot"
    target.mkdir()
    cancel = threading.Event()
    release = windows_release()
    release.urlopen.during = lambda url: cancel.set() if url.endswith(WIN_ASSET) else None
    with pytest.raises(UpdateCancelled):
        run_prepare(release, "windows_zip", target, cancel=cancel)
    assert not (target / "_update" / NEW).exists()


def test_unexpected_errors_become_content_errors_and_clean_up(tmp_path):
    target = tmp_path / "CommandPilot"
    target.mkdir()

    def boom(*args):
        raise RuntimeError("想定外(架空)")

    with pytest.raises(ContentError):
        run_prepare(windows_release(), "windows_zip", target, extract_zip=boom)
    assert not (target / "_update" / NEW).exists()


# --- 9. 版 ---


@pytest.mark.parametrize("latest", [OLD, "0.0.9"])
def test_same_or_older_versions_are_not_prepared(tmp_path, latest):
    target = tmp_path / "CommandPilot"
    target.mkdir()
    release = windows_release()
    status = UpdateStatus("newer", OLD, latest=latest, assets=release.assets)
    with pytest.raises(NotNewerError) as caught:
        prepare.prepare_update(status, kind="windows_zip", target=target, keys=release.keys(), machine="arm64")
    assert caught.value.message == not_newer_text(__version__)
    assert not (target / "_update").exists()
    latest_status = UpdateStatus("latest", OLD, latest=NEW, assets=release.assets)
    with pytest.raises(NotNewerError):
        prepare.prepare_update(latest_status, kind="windows_zip", target=target, keys=release.keys(), machine="arm64")


def test_source_installs_are_not_prepared(tmp_path):
    with pytest.raises(NoAssetError):
        prepare.prepare_update(windows_release().status(), kind="source", target=tmp_path)


# --- 7. CommandPilot 固有（REQ-90 の決まり） ---


@pytest.mark.parametrize("name", ["settings", "data", "_update", "Data", "DATA", "Settings"])
def test_a_zip_with_the_reserved_top_names_is_refused_without_writing(tmp_path, name):
    """CommandPilot/ の直下の settings・data・_update（大文字小文字は区別しない。ファイルでもフォルダーでも）を含む zip は、何も書かずに断る（ADR-0005 決定2）。"""
    for entry in ([(f"CommandPilot/{name}/x.bin", b"x")], [(f"CommandPilot/{name}", b"x")], [(f"CommandPilot/{name}/", b"")]):
        path = tmp_path / "bad.zip"
        path.write_bytes(make_zip([*GOOD_ZIP_ENTRIES, *entry]))
        dest = tmp_path / "new"
        with pytest.raises(ContentError) as caught:
            download_mod.extract_zip(path, dest)
        assert caught.value.message == CONTENT_FAILED
        assert not dest.exists()


def test_the_same_names_deeper_in_the_zip_are_allowed(tmp_path):
    """直下だけが対象。_internal の中の data は普通のフォルダー。"""
    path = tmp_path / "ok.zip"
    path.write_bytes(make_zip([*GOOD_ZIP_ENTRIES, ("CommandPilot/_internal/data/x.bin", b"x")]))
    dest = download_mod.extract_zip(path, tmp_path / "new")
    assert (dest / "CommandPilot" / "_internal" / "data" / "x.bin").read_bytes() == b"x"


def test_the_install_target_on_windows_is_the_folder_of_the_executable(tmp_path, monkeypatch):
    """Windows の入れ替える場所は、実行ファイルのフォルダー（exe の隣に settings\\・data\\ がある場所。ADR-0005 決定2）。"""
    exe = tmp_path / "CommandPilot" / "CommandPilot.exe"
    monkeypatch.setattr(prepare, "_executable", lambda: str(exe))
    assert prepare.install_target("windows_zip") == exe.parent
    assert prepare.staging_root("windows_zip", exe.parent) == exe.parent / "_update"


def test_the_install_target_on_mac_is_the_running_app_and_the_cache_is_under_library(tmp_path, monkeypatch):
    app = tmp_path / "Applications" / "CommandPilot.app"
    binary = app / "Contents" / "MacOS" / "CommandPilot"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"x")
    monkeypatch.setattr(prepare, "_executable", lambda: str(binary))
    assert prepare.install_target("mac_app") == app.resolve()
    home = tmp_path / "home"
    assert prepare.staging_root("mac_app", app, home) == home / "Library" / "Caches" / "CommandPilot" / "update"
    with pytest.raises(NoAssetError):
        prepare.install_target("source")


def test_the_asset_names_and_the_user_agent_are_commandpilot_ones():
    assert download_mod.asset_name("windows_zip", "1.2.3") == "CommandPilot-1.2.3-windows-x64.zip"
    assert download_mod.asset_name("mac_app", "1.2.3") == "CommandPilot-1.2.3-macos-arm64.dmg"
    assert download_mod.request_headers()["User-Agent"] == f"CommandPilot/{__version__}"
    assert download_mod.ASSET_NAME_PATTERN.fullmatch(WIN_ASSET) and download_mod.ASSET_NAME_PATTERN.fullmatch(MAC_ASSET)
    assert not download_mod.ASSET_NAME_PATTERN.fullmatch(f"DriftPilot-{NEW}-windows-x64.zip")


def test_the_texts_of_the_errors_follow_the_screen_word_rules():
    """画面の言葉の決まり（確かめ・窓・つなぐ・知らせ・控え・鍵・印 などを使わない）。"""
    import re

    texts = [SIGNATURE_FAILED, INTEGRITY_FAILED, NO_ASSET, NO_ASSET_MAC, WRONG_LOCATION, CONTENT_FAILED,
             not_writable_text("/x"), not_newer_text("1.0.0"), REASON_FAILED]
    for text in texts:
        assert not re.search("確かめ|窓|つな(?:ぐ|い|が)|知らせ|控え|鍵|指紋|印", text), text
    assert not_writable_text("/x/y") == "この場所の CommandPilot は入れ替えられません（/x/y に書き込めません）。Releases のページから入れ直してください"
    assert DownloadError().message == REASON_FAILED


def test_a_failed_signature_does_not_fetch_the_package_and_leaves_nothing(tmp_path):
    """署名が合わなければ、配る物（zip）は取ってこない。準備のフォルダーも残らない。"""
    target = tmp_path / "CommandPilot"
    target.mkdir()
    other, _ = new_key()
    release = windows_release()
    release.keys = lambda: {"main": new_key()[1], "backup": new_key()[1]}  # どちらの鍵とも合わない
    with pytest.raises(SignatureError) as caught:
        run_prepare(release, "windows_zip", target)
    assert caught.value.message == SIGNATURE_FAILED
    assert release.urlopen.urls() == [url_of(verify.SUMS_NAME), url_of(verify.SIG_NAME)]
    assert not (target / "_update" / NEW).exists()
    del other


def test_the_backup_key_passes_too(tmp_path):
    """backup の位置の鍵の署名でも通る（plan.json に合った鍵の名前が入る）。"""
    target = tmp_path / "CommandPilot"
    target.mkdir()
    key, public = new_key()
    release = windows_release(key=(key, public))
    prepared = run_prepare(release, "windows_zip", target, keys={"main": new_key()[1], "backup": public})
    assert json.loads(prepared.plan_path.read_text(encoding="utf-8"))["key"] == "backup"


