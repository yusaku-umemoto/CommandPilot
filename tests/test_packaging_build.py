"""REQ-68：配布物を作る道具（packaging/build.py）。

- PyInstaller なしで確かめられる部分：ZIP にする・アイコンの確かめ・PyInstaller が無いときの止まり方
- 実際に PyInstaller で ``.app`` と ZIP を作り、展開した物から CLI を動かすテスト：PyInstaller が無い機械・Mac でない機械では skip する
  （印や検査の登録では外さない）。出力と作業の場所は一時フォルダにし、リポジトリの中には書かない
"""

from __future__ import annotations

from commandpilot import __version__

import platform
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from tests.packaging_support import ROOT, hdiutil_can_make_a_dmg, load

rc = load("release_common.py", "release_common")
build = load("build.py")
check_dist = load("check_dist.py")

HAS_PYINSTALLER = build.pyinstaller_available()


def fake_dist(dist: Path, platform: str) -> None:
    """``dist/`` の中に、PyInstaller が作った形の偽の物を置く。"""
    if platform == "windows":
        folder = dist / "CommandPilot"
        for name in ("CommandPilot.exe", "commandpilot-cli.exe", "_internal/pyte/screens.py", "_internal/paramiko/client.py", "_internal/base_library.zip",
                     "_internal/pypdfium2_raw/pdfium.dll", "_internal/PIL/_imaging.cp314-win_amd64.pyd"):
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(b"x")
        icons = folder / "_internal" / rc.ICON_PACKAGE_PATH  # 配る物のアイコン（REQ-76。本物のバイト）
        icons.mkdir(parents=True)
        for name in (*rc.RUNNING_ICON_FILES, rc.APP_ICON_WINDOWS):
            shutil.copy2(rc.ICON_DIR / name, icons / name)
        guide = folder / "_internal" / rc.GUIDE_PACKAGE_PATH  # 使い方の説明（REQ-99。リポジトリの guide/ja と同じ名前）
        guide.mkdir(parents=True)
        for name in rc.GUIDE_FILES:
            shutil.copy2(ROOT / "guide" / "ja" / name, guide / name)
        return
    macos = dist / "CommandPilot.app" / "Contents" / "MacOS"
    macos.mkdir(parents=True)
    for name in ("CommandPilot", "commandpilot-cli"):
        (macos / name).write_bytes(b"x")


@pytest.fixture
def fake_env(tmp_path: Path, monkeypatch):
    dist, work = tmp_path / "dist", tmp_path / "work"
    work.mkdir()
    licenses = work / "THIRD_PARTY_LICENSES.txt"
    licenses.write_text("pyte\nparamiko\nGNU LESSER GENERAL PUBLIC LICENSE\n", encoding="utf-8")
    monkeypatch.setattr(rc, "DIST_DIR", dist)
    monkeypatch.setattr(rc, "WORK_DIR", work)
    monkeypatch.setattr(rc, "LICENSES_TEXT_PATH", licenses)
    dist.mkdir()
    return dist


def test_the_windows_zip_has_the_folder_the_two_exes_and_the_three_documents(fake_env: Path):
    fake_dist(fake_env, "windows")
    out = build.zip_windows("0.1.0")
    assert out == fake_env / "CommandPilot-0.1.0-windows-x64.zip"
    with zipfile.ZipFile(out) as archive:
        names = set(archive.namelist())
        assert archive.read("CommandPilot/LICENSE") == (ROOT / "LICENSE").read_bytes()
        assert archive.read("CommandPilot/NOTICE") == (ROOT / "NOTICE").read_bytes()
    assert {"CommandPilot/CommandPilot.exe", "CommandPilot/commandpilot-cli.exe", "CommandPilot/THIRD_PARTY_LICENSES.txt", "CommandPilot/_internal/"} <= names
    assert all(name.startswith("CommandPilot/") for name in names)
    problems = check_dist.check_zip(out, "windows", "0.1.0")
    assert problems == [], problems


def test_the_zip_steps_stop_when_the_build_output_is_missing(fake_env: Path):
    with pytest.raises(build.BuildError, match="できていません"):
        build.zip_windows("0.1.0")
    with pytest.raises(build.BuildError, match="できていません"):
        build.make_dmg("0.1.0")


def test_the_zip_steps_stop_when_a_license_document_is_missing(fake_env: Path):
    fake_dist(fake_env, "windows")
    rc.LICENSES_TEXT_PATH.unlink()
    with pytest.raises(build.BuildError, match="ライセンスの文書がありません"):
        build.zip_windows("0.1.0")


@pytest.mark.skipif(sys.platform != "darwin", reason="ditto・hdiutil は Mac にだけある")
def test_the_mac_dmg_is_made_with_hdiutil_and_has_the_app_and_the_three_documents(fake_env: Path):
    """本物の ditto・hdiutil で小さな dmg を作り、つないで中身を見る（作れない環境では skip）。"""
    fake_dist(fake_env, "mac")
    try:
        out = build.make_dmg("0.1.0")
    except build.BuildError as exc:  # hdiutil が使えない環境（権限の無い枠の中など）
        pytest.skip(f"dmg を作れない環境：{str(exc)[:200]}")
    assert out == fake_env / "CommandPilot-0.1.0-macos-arm64.dmg" and out.is_file()
    try:
        with check_dist.mount_dmg(out) as folder:
            names = {p.name for p in folder.iterdir()}
            assert {"LICENSE", "NOTICE", "THIRD_PARTY_LICENSES.txt", "CommandPilot.app"} <= names
            assert (folder / "CommandPilot.app/Contents/MacOS/CommandPilot").is_file()
            assert "Applications" not in names
    except check_dist.MountError as exc:
        pytest.skip(f"dmg をつなげない環境：{str(exc)[:200]}")


# ---- 配る物のアイコンの確かめの段（REQ-76。PyInstaller の前。アイコンは作らず、DesignSheet の Business 版のバイトと照らす） ----


def _icon_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "icons"
    folder.mkdir()
    for name in {**rc.ICON_SHA256, **rc.RUNNING_ICON_SHA256}:  # REQ-95：動いている間に使うアイコンの表の物も
        shutil.copy2(rc.ICON_DIR / name, folder / name)
    return folder


def test_the_repository_icons_pass_the_icon_check():
    build.check_app_icons()  # 例外が出ないこと


def test_the_icon_check_passes_for_the_pixel_icons(tmp_path: Path):
    build.check_app_icons(_icon_folder(tmp_path))


@pytest.mark.parametrize("name", list(rc.ICON_SHA256))
def test_a_missing_icon_stops_the_icon_check(tmp_path: Path, name: str):
    folder = _icon_folder(tmp_path)
    (folder / name).unlink()
    with pytest.raises(build.BuildError, match="アイコンのファイルがありません") as caught:
        build.check_app_icons(folder)
    assert name in str(caught.value)


@pytest.mark.parametrize("name", list(rc.ICON_SHA256))
def test_an_icon_with_other_bytes_stops_the_icon_check(tmp_path: Path, name: str):
    folder = _icon_folder(tmp_path)
    (folder / name).write_bytes((rc.ICON_DIR / "CommandPilot_Character.ico").read_bytes())  # キャラクター版など、別の絵
    with pytest.raises(build.BuildError, match="ピクセル風") as caught:
        build.check_app_icons(folder)
    assert name in str(caught.value)


def test_the_old_icon_making_step_is_gone():
    """png から .icns を作る段（sips と自前の書き込み）はやめた。spec が .icns を直接指す。"""
    assert not hasattr(build, "make_icns") and not hasattr(build, "icns_bytes")


def test_without_pyinstaller_the_build_says_how_to_install_it(monkeypatch):
    monkeypatch.setattr(build, "pyinstaller_available", lambda: False)
    with pytest.raises(build.BuildError) as caught:
        build.require_pyinstaller()
    assert "pip install -r packaging/requirements-build.txt" in str(caught.value)


def test_the_build_main_reports_a_stop_with_exit_code_1(monkeypatch, capsys):
    monkeypatch.setattr(build, "pyinstaller_available", lambda: False)
    assert build.main([]) == 1
    assert "作れませんでした" in capsys.readouterr().err
    assert build.main(["extra"]) == 2


def test_the_build_stops_before_anything_when_the_os_is_not_supported():
    with pytest.raises(RuntimeError, match="この OS では"):
        build.build("linux")


# ---- 実際に作る（PyInstaller が無ければ skip） ----


@pytest.mark.skipif(not HAS_PYINSTALLER, reason="PyInstaller が入っていない（pip install -r packaging/requirements-build.txt）")
@pytest.mark.skipif(sys.platform != "darwin", reason="この確かめは Mac で作る分（Windows で作る確かめは別）")
@pytest.mark.skipif(platform.machine() != "arm64", reason="Mac の配る物は Apple シリコンの機械で作る（名前が arm64）")
def test_the_real_mac_build_makes_an_app_in_a_dmg_that_starts(tmp_path: Path, monkeypatch):
    dist, work = tmp_path / "dist", tmp_path / "work"
    for name, value in (("COMMANDPILOT_DIST_DIR", dist), ("COMMANDPILOT_WORK_DIR", work)):
        monkeypatch.setenv(name, str(value))  # PyInstaller の別プロセス（spec）に伝える
    monkeypatch.setattr(rc, "DIST_DIR", dist)  # この中の build.build() が使う値
    monkeypatch.setattr(rc, "WORK_DIR", work)
    monkeypatch.setattr(rc, "LICENSES_TEXT_PATH", work / "THIRD_PARTY_LICENSES.txt")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    probe = tmp_path / "probe"
    probe.mkdir()
    if not hdiutil_can_make_a_dmg(probe):
        pytest.skip("この環境では hdiutil で dmg を作れない（枠の中など）")
    out = build.build()
    try:
        assert out.name == rc.asset_name(__version__, "mac") and out.is_file()
        assert (dist / "CommandPilot-macos-arm64.dmg").read_bytes() == out.read_bytes()  # 版なしの写し
        assert (dist / "SHA256SUMS.txt").read_bytes() == rc.sums_bytes({out.name: rc.sha256_file(out)})
        assert check_dist.check_dmg(out, __version__) == []
        extracted = tmp_path / "extracted"
        extracted.mkdir()
        with check_dist.mount_dmg(out) as mounted:  # dmg から .app を写して動かす（dmg を開いてアプリケーションへ移すのと同じ）
            subprocess.run(["ditto", str(mounted / "CommandPilot.app"), str(extracted / "CommandPilot.app")], check=True)
        cli = extracted / "CommandPilot.app" / "Contents" / "MacOS" / "commandpilot-cli"
        gui = extracted / "CommandPilot.app" / "Contents" / "MacOS" / "CommandPilot"
        assert cli.is_file() and gui.is_file()
        version = subprocess.run([str(cli), "--version"], check=True, capture_output=True, text=True, timeout=120)
        assert version.stdout == f"CommandPilot {__version__}\n"
        caps = subprocess.run([str(cli), "pilot-call", "capabilities"], check=True, capture_output=True, text=True, timeout=120)
        assert f'"version":"{__version__}"' in caps.stdout.replace(" ", "") and '"product":"CommandPilot"' in caps.stdout.replace(" ", "")
        plist = (extracted / "CommandPilot.app" / "Contents" / "Info.plist").read_bytes()
        assert rc.BUNDLE_IDENTIFIER.encode() in plist and rc.MICROPHONE_USAGE_TEXT.encode() in plist
        # REQ-99：使い方の説明（guide）が、作ったアプリの中（commandpilot/guide/ja）に入っていて、AI の欄の「使い方の質問」が読める
        found = [path.as_posix() for path in (extracted / "CommandPilot.app").rglob("*.md")]
        for guide_file in rc.GUIDE_FILES:
            assert any(path.endswith(f"/{rc.GUIDE_PACKAGE_PATH}/{guide_file}") for path in found), guide_file
        # 資料の読み取り（REQ-71）：実行ファイルの中のまとめ（PYZ）に pilot_attachments・pypdfium2・PIL が入っていること（PyInstaller の読み取り部品で見る）
        from PyInstaller.archive.readers import CArchiveReader

        for exe in (cli, gui):
            modules = set(CArchiveReader(str(exe)).open_embedded_archive("PYZ.pyz").toc)
            for needed in ("pilot_attachments", "pilot_attachments._sandbox", "pilot_attachments.readers.pdf", "pilot_attachments.readers.image", "pypdfium2", "PIL.Image"):
                assert needed in modules, (exe.name, needed)
    finally:
        shutil.rmtree(tmp_path / "extracted", ignore_errors=True)
