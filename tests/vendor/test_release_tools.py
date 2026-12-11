"""署名の道具（tools/release/。DriftPilot の 29bd154 から写した。REQ-89 §6）の契約。

一時の Ed25519 の鍵だけを使う（本物の鍵・合言葉は使わない）。ネットワークにはつながない。
"""

from __future__ import annotations

import base64
import importlib.util
import os
import re
import stat
from pathlib import Path

import pytest

from tests.dev_tree import skip_module_unless_dev_tree

# 署名の道具（tools/）は公開の書き出しに入らない（packaging/public-tree.toml の never）。公開の木では、道具を読み込む前にこのファイルを外す
skip_module_unless_dev_tree()

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parent.parent.parent
PASSPHRASE = "test-passphrase-0123456789"


def _load(name: str):
    path = ROOT / "tools" / "release" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_cp_tools_{name}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


make_key = _load("make_signing_key")
sign_release = _load("sign_release")
common = sign_release.common
VERSION = common.read_version()


@pytest.fixture
def key_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "keys"
    make_key.generate(folder / "main-signing-key.pem", PASSPHRASE.encode())
    return folder


@pytest.fixture
def release(tmp_path: Path) -> Path:
    folder = tmp_path / "release"
    folder.mkdir()
    (folder / common.asset_name(VERSION, "mac")).write_bytes(b"dmg bytes")
    (folder / common.asset_name(VERSION, "windows")).write_bytes(b"zip bytes")
    return folder


def run(release: Path, key_dir: Path, *, answers: list[str] | None = None, extra: list[str] | None = None):
    asked: list[str] = []
    replies = list(answers if answers is not None else [PASSPHRASE])

    def ask(prompt: str) -> str:
        asked.append(prompt)
        return replies.pop(0)

    lines: list[str] = []
    # 組み込んだ公開の鍵の代わりに、一時の鍵の公開の鍵を「信じる鍵」として渡す（本物の鍵との照らし合わせは test_bughunt_release_keys.py）
    trusted = [
        serialization.load_pem_private_key(path.read_bytes(), PASSPHRASE.encode()).public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        for path in Path(key_dir).glob("*-signing-key.pem")
    ]
    code = sign_release.main([str(release), "--key-dir", str(key_dir), *(extra or [])], ask=ask, out=lines.append, trusted=trusted)
    return code, asked, lines


# ---- 鍵を作る道具 ----

def test_the_key_file_is_0600_encrypted_and_never_overwritten(tmp_path):
    out = tmp_path / "k" / "main-signing-key.pem"
    pub, mark = make_key.generate(out, PASSPHRASE.encode())
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert stat.S_IMODE(out.parent.stat().st_mode) == 0o700
    data = out.read_bytes()
    assert b"ENCRYPTED PRIVATE KEY" in data
    with pytest.raises(TypeError):
        serialization.load_pem_private_key(data, password=None)
    assert len(base64.b64decode(pub)) == 32 and re.fullmatch(r"[0-9a-f]{16}", mark)
    before = out.read_bytes()
    with pytest.raises(FileExistsError):
        make_key.generate(out, b"another-passphrase-123")
    assert out.read_bytes() == before


def test_the_key_tool_stops_without_key_dir():
    with pytest.raises(SystemExit) as stopped:
        make_key.main(["--name", "main"])
    assert stopped.value.code != 0


def test_the_key_tool_has_no_default_place_for_the_secret_key():
    for name in ("make_signing_key", "sign_release"):
        text = (ROOT / "tools" / "release" / f"{name}.py").read_text(encoding="utf-8")
        assert "Path.home()" not in text and "expanduser" not in text and "~/." not in text


def test_the_key_tool_writes_under_key_dir_and_prints_only_the_public_key(tmp_path, monkeypatch, capsys):
    answers = iter([PASSPHRASE, PASSPHRASE])
    monkeypatch.setattr(make_key.getpass, "getpass", lambda prompt="": next(answers))
    make_key.main(["--key-dir", str(tmp_path / "k"), "--name", "backup"])
    assert (tmp_path / "k" / "backup-signing-key.pem").is_file()
    shown = capsys.readouterr().out
    assert PASSPHRASE not in shown and "PRIVATE KEY" not in shown
    with pytest.raises(SystemExit):
        monkeypatch.setattr(make_key.getpass, "getpass", lambda prompt="": PASSPHRASE)
        make_key.main(["--key-dir", str(tmp_path / "k"), "--name", "backup"])


def test_a_short_or_mismatched_passphrase_stops_the_key_tool(tmp_path, monkeypatch):
    monkeypatch.setattr(make_key.getpass, "getpass", lambda prompt="": "short")
    with pytest.raises(SystemExit):
        make_key.main(["--key-dir", str(tmp_path / "k"), "--name", "main"])
    answers = iter([PASSPHRASE, PASSPHRASE + "x"])
    monkeypatch.setattr(make_key.getpass, "getpass", lambda prompt="": next(answers))
    with pytest.raises(SystemExit):
        make_key.main(["--key-dir", str(tmp_path / "k"), "--name", "main"])
    assert not (tmp_path / "k" / "main-signing-key.pem").exists()


# ---- 署名する道具 ----

def test_sums_has_the_agreed_form_in_name_order_with_lf(release, key_dir):
    code, _, _ = run(release, key_dir)
    assert code == 0
    sums = (release / "SHA256SUMS.txt").read_bytes()
    assert sums.endswith(b"\n") and b"\r" not in sums
    lines = sums.decode("ascii").split("\n")[:-1]
    assert len(lines) == 2
    names = [line.split("  ", 1)[1] for line in lines]
    assert names == sorted(names)
    assert names == [common.asset_name(VERSION, "mac"), common.asset_name(VERSION, "windows")]
    for line in lines:
        assert re.fullmatch(r"[0-9a-f]{64}  CommandPilot-\d+\.\d+\.\d+-(macos-arm64\.dmg|windows-x64\.zip)", line)
    digest = common.sha256_file(release / names[0])
    assert lines[0] == f"{digest}  {names[0]}"


def test_the_signature_verifies_against_the_key_and_the_listing_bytes(release, key_dir):
    run(release, key_dir)
    private = serialization.load_pem_private_key((key_dir / "main-signing-key.pem").read_bytes(), PASSPHRASE.encode())
    sig = (release / "SHA256SUMS.txt.sig").read_bytes()
    assert sig.endswith(b"\n") and sig.count(b"\n") == 1
    sums = (release / "SHA256SUMS.txt").read_bytes()
    private.public_key().verify(base64.b64decode(sig.strip()), sums)
    with pytest.raises(InvalidSignature):
        private.public_key().verify(base64.b64decode(sig.strip()), sums + b"x")


def test_it_asks_for_the_passphrase_once_and_does_not_print_it(release, key_dir):
    _, asked, lines = run(release, key_dir)
    assert len(asked) == 1
    shown = "\n".join(lines)
    assert PASSPHRASE not in shown and "PRIVATE KEY" not in shown
    assert "SHA256SUMS.txt" in shown and "SHA256SUMS.txt.sig" in shown and "バイト" in shown


def test_unversioned_copies_are_not_listed(release, key_dir):
    (release / "CommandPilot-macos-arm64.dmg").write_bytes(b"dmg bytes")
    (release / "CommandPilot-windows-x64.zip").write_bytes(b"zip bytes")
    run(release, key_dir)
    text = (release / "SHA256SUMS.txt").read_text(encoding="ascii")
    assert text.count("\n") == 2 and "CommandPilot-macos-arm64.dmg" not in text.replace(f"-{VERSION}-", "")


@pytest.mark.parametrize("existing", ["SHA256SUMS.txt", "SHA256SUMS.txt.sig"])
def test_it_stops_when_a_listing_or_signature_already_exists(release, key_dir, existing):
    (release / existing).write_bytes(b"old")
    with pytest.raises(SystemExit, match="上書きしません"):
        run(release, key_dir)
    assert (release / existing).read_bytes() == b"old"
    assert sorted(p.name for p in release.glob("SHA256SUMS*")) == [existing]


def test_it_stops_when_the_version_differs_from_the_series_version(release, key_dir):
    wrong = "9.9.9"
    for path in list(release.iterdir()):
        path.rename(release / path.name.replace(VERSION, wrong))
    with pytest.raises(SystemExit, match="版"):
        run(release, key_dir)
    assert not list(release.glob("SHA256SUMS*"))


def test_it_stops_when_the_versions_are_mixed_or_there_is_nothing(release, key_dir, tmp_path):
    (release / common.asset_name(VERSION, "windows")).rename(release / common.asset_name("9.9.9", "windows"))
    with pytest.raises(SystemExit, match="そろっていません"):
        run(release, key_dir)
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(SystemExit, match="見つかりません"):
        run(empty, key_dir)


@pytest.mark.parametrize("platform", ["windows", "mac"])
def test_it_stops_before_asking_when_one_platform_is_missing(release, key_dir, platform):
    (release / common.asset_name(VERSION, platform)).unlink()
    asked: list[str] = []
    with pytest.raises(SystemExit, match=re.escape(common.asset_name(VERSION, platform))):
        sign_release.main([str(release), "--key-dir", str(key_dir)], ask=lambda prompt: asked.append(prompt) or PASSPHRASE,
                          out=lambda line: None)
    assert asked == []
    assert not list(release.glob("SHA256SUMS*"))


def test_a_wrong_passphrase_stops_and_writes_nothing(release, key_dir):
    with pytest.raises(SystemExit, match="合言葉"):
        run(release, key_dir, answers=["wrong-passphrase-0000"])
    assert not list(release.glob("SHA256SUMS*"))


def test_it_stops_without_key_dir_or_without_the_key_file(release, key_dir, tmp_path):
    with pytest.raises(SystemExit) as stopped:
        sign_release.main([str(release)], ask=lambda prompt: PASSPHRASE, out=lambda line: None)
    assert stopped.value.code != 0
    with pytest.raises(SystemExit, match="秘密の鍵がありません"):
        run(release, tmp_path / "no-keys")
    with pytest.raises(SystemExit, match="秘密の鍵がありません"):
        run(release, key_dir, extra=["--key", "backup"])
    assert not list(release.glob("SHA256SUMS*"))


def test_it_stops_when_the_folder_is_missing(key_dir, tmp_path):
    with pytest.raises(SystemExit, match="フォルダー"):
        run(tmp_path / "nothing", key_dir)


def test_the_backup_key_can_be_chosen(release, tmp_path):
    keys = tmp_path / "keys2"
    make_key.generate(keys / "backup-signing-key.pem", PASSPHRASE.encode())
    code, _, lines = run(release, keys, extra=["--key", "backup"])
    assert code == 0 and "backup" in lines[-1]


def test_a_signature_that_does_not_match_the_files_is_removed(release, key_dir, monkeypatch):
    """書いた後の確かめ直しで合わなければ、2 つのファイルを消して止める。"""
    other = Ed25519PrivateKey.generate().public_key()
    real = sign_release.check_written
    monkeypatch.setattr(sign_release, "check_written", lambda folder, public: real(folder, other))
    with pytest.raises(SystemExit, match="確かめられませんでした"):
        run(release, key_dir)
    assert not list(release.glob("SHA256SUMS*"))


def test_the_tool_does_not_import_the_product_or_use_the_network():
    for name in ("make_signing_key", "sign_release"):
        text = (ROOT / "tools" / "release" / f"{name}.py").read_text(encoding="utf-8")
        assert "urllib" not in text and "socket" not in text and "http" not in text.replace("https://", "")
        assert "import commandpilot" not in text and "from commandpilot" not in text


def test_key_files_are_created_with_o_excl_so_a_race_cannot_overwrite(tmp_path, monkeypatch):
    out = tmp_path / "k" / "main-signing-key.pem"
    out.parent.mkdir()
    flags: list[int] = []
    real_open = os.open

    def spy(path, flag, mode=0o777, **kw):
        flags.append(flag)
        return real_open(path, flag, mode, **kw)

    monkeypatch.setattr(make_key.os, "open", spy)
    make_key.generate(out, PASSPHRASE.encode())
    assert flags and flags[0] & os.O_EXCL
