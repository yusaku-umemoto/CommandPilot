"""REQ-68：配る形（packaging/）・ライセンス・公開用の木の一覧。実際に PyInstaller で作るテストは ``tests/test_packaging_build.py``（PyInstaller が無ければ skip）。

- spec・共有の値：bundle identifier・マイクの文・名前・除く物・pyte と paramiko の集め方
- 中身の確かめの道具：偽の ZIP で、lab/ や tests/ を見つけて止まる・LICENSE や NOTICE が無いと止まる・Info.plist の誤りを見つける
- 依存のライセンスの一覧：今の .venv で pyte と paramiko の LGPL の全文を含む・全文が見つからない依存があれば止まる
- LICENSE は Apache-2.0 の全文・NOTICE に paramiko と CommandPilot の著作権の行
- 本物の一覧（public-tree.toml）が依頼書の「入れる」「入れない」の案と同じ・README のリンクが公開に入る物だけを指す
値はすべて架空。偽の ZIP は一時フォルダに作る。
"""

from __future__ import annotations

import ast
import plistlib
import re
import tempfile
import tomllib
import uuid
import zipfile
from pathlib import Path

import pytest

from tests.dev_tree import dev_tree_only
from tests.packaging_support import ROOT, load

rc = load("release_common.py", "release_common")
check_dist = load("check_dist.py")
licenses = load("third_party_licenses.py")
ex = load("export_public.py")

PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
README = (ROOT / "README.md").read_text(encoding="utf-8")  # 英語（主。決定者 2026-12-03）
README_JA = (ROOT / "README.ja.md").read_text(encoding="utf-8")
READER_PAGES = ["README.md", "README.ja.md", *sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "guide").rglob("*.md"))]


# ---- 共有の値・spec・入口 ----


def test_the_shared_values_follow_the_series_agreement_and_req59():
    assert rc.BUNDLE_IDENTIFIER == "io.github.yusaku-umemoto.commandpilot"
    assert rc.MICROPHONE_USAGE_TEXT == "AI に頼む欄の音声入力に使います"
    assert (rc.APP_NAME, rc.CLI_NAME) == ("CommandPilot", "commandpilot-cli")
    assert rc.SEPARATE_PY_PACKAGES == ("pyte", "paramiko")
    assert {"lab", "tests", "pytest"} <= set(rc.EXCLUDED_MODULES)
    assert rc.LICENSE_FILES == ("LICENSE", "NOTICE", "THIRD_PARTY_LICENSES.txt")


@dev_tree_only
def test_the_app_name_and_place_are_the_ones_in_the_series_agreement():
    series = (ROOT / "docs" / "series" / "pilot-calling-proposal.md").read_text(encoding="utf-8")
    assert f"`{rc.BUNDLE_IDENTIFIER}`" in series  # 合意の10章の表と同じ
    assert "CommandPilot.app/Contents/MacOS/commandpilot-cli" in series


def test_the_version_for_the_tools_is_read_as_text_from_the_one_place():
    import commandpilot

    assert rc.read_version() == commandpilot.__version__ == "0.1.1"
    assert rc.asset_name(rc.read_version(), "mac") == "CommandPilot-0.1.1-macos-arm64.dmg"
    assert rc.asset_name(rc.read_version(), "windows") == "CommandPilot-0.1.1-windows-x64.zip"
    assert rc.asset_name("9.9.9", "mac") == "CommandPilot-9.9.9-macos-arm64.dmg"
    with pytest.raises(ValueError):
        rc.asset_name("0.1.1", "linux")
    assert (rc.platform_of("darwin"), rc.platform_of("win32")) == ("mac", "windows")
    with pytest.raises(RuntimeError):
        rc.platform_of("linux")


def test_the_version_reader_stops_without_a_version(tmp_path: Path):
    (tmp_path / "src" / "commandpilot").mkdir(parents=True)
    (tmp_path / "src" / "commandpilot" / "__init__.py").write_text("PRODUCT_NAME = 'x'\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="__version__"):
        rc.read_version(tmp_path)


def test_packaging_is_not_a_python_package():
    """pytest や pip が使う同じ名前のライブラリ（packaging）とぶつからないよう、``__init__.py`` を置かない。"""
    assert not (ROOT / "packaging" / "__init__.py").exists()
    import packaging.markers  # ライブラリのほうが読めること（リポジトリの直下が import の探し先に入っていても）

    assert "site-packages" in packaging.markers.__file__


def test_the_spec_is_valid_python_and_uses_the_shared_values():
    text = (ROOT / "packaging" / "commandpilot.spec").read_text(encoding="utf-8")
    ast.parse(text)
    for needed in ("rc.BUNDLE_IDENTIFIER", "rc.MICROPHONE_USAGE_TEXT", "NSMicrophoneUsageDescription", "CFBundleShortVersionString", "CFBundleVersion",
                   "bundle_identifier=", "module_collection_mode=", "rc.SEPARATE_PY_PACKAGES", "excludes=EXCLUDES", "rc.EXCLUDED_MODULES",
                   "console=False", "console=True", "name=rc.APP_NAME", "name=rc.CLI_NAME", "BUNDLE(", "COLLECT(", "collect_data_files(\"commandpilot\")",
                   "rc.LICENSE_FILES", "rc.LICENSES_TEXT_PATH", "entry_gui.py", "entry_cli.py", "rc.APP_ICON_MAC", "rc.APP_ICON_WINDOWS", "rc.ICON_DIR"):
        assert needed in text, needed
    assert "{name: \"py\" for name in rc.SEPARATE_PY_PACKAGES}" in text  # pyte と paramiko は .py のまま（圧縮に入れない）
    assert "MERGE(" not in text.replace("MERGE は使わない", "")
    assert "codesign" not in text and "entitlements" not in text  # 署名は build.py が codesign で行う（REQ-69）。spec には入れない（公証はしない。決定者 2026-11-22）


def test_the_entry_scripts_call_the_same_functions_as_the_development_entries():
    gui = (ROOT / "packaging" / "entry_gui.py").read_text(encoding="utf-8")
    cli = (ROOT / "packaging" / "entry_cli.py").read_text(encoding="utf-8")
    assert "from commandpilot.gui.launch import main" in gui and "sys.exit(main())" in gui
    assert "from commandpilot.cli.main import main" in cli and "sys.exit(main())" in cli
    assert PYPROJECT["project"]["scripts"] == {"commandpilot-cli": "commandpilot.cli.main:main"}


def test_pyinstaller_is_only_in_the_build_requirements_not_in_the_package_dependencies():
    requirements = (ROOT / "packaging" / "requirements-build.txt").read_text(encoding="utf-8")
    lines = [line for line in requirements.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    assert len(lines) == 1 and lines[0].lower().startswith("pyinstaller")
    dependencies = " ".join(PYPROJECT["project"]["dependencies"]).lower()
    assert "pyinstaller" not in dependencies
    assert "pyinstaller" not in " ".join(sum(PYPROJECT["project"].get("optional-dependencies", {}).values(), [])).lower()


def test_the_real_build_test_is_skipped_without_pyinstaller_and_is_not_hidden_by_a_marker():
    """実際に作るテストは、印や検査の登録では外さない。PyInstaller が無い機械では skip する（tests/test_packaging_build.py）。"""
    ini = PYPROJECT["tool"]["pytest"]["ini_options"]
    assert "packaging" not in ini["addopts"] and not any(m.startswith("packaging:") for m in ini["markers"])
    text = (ROOT / "tests" / "test_packaging_build.py").read_text(encoding="utf-8")
    assert "skipif(not HAS_PYINSTALLER" in text and "pytest.mark.packaging" not in text


@dev_tree_only
def test_the_build_check_is_the_not_required_second_check_with_a_plain_pytest_command():
    """決定者の了承（2026-11-23）：crewpilot.toml の検査は python と packaging の2つ。packaging は必須にせず、argv は Python・-m・pytest の3つだけ。"""
    toml = tomllib.loads((ROOT / "crewpilot.toml").read_text(encoding="utf-8"))
    checks = {c["id"]: c for c in toml["checks"]["commands"]}
    assert list(checks) == ["python", "packaging"]
    assert checks["python"]["required"] is True
    assert checks["packaging"]["required"] is False
    assert len(checks["packaging"]["argv"]) == 3 and checks["packaging"]["argv"][1:] == ["-m", "pytest"]


# ---- 配布物の中身の確かめ ----

APP = "CommandPilot"
PLIST = {
    "CFBundleIdentifier": rc.BUNDLE_IDENTIFIER,
    "NSMicrophoneUsageDescription": rc.MICROPHONE_USAGE_TEXT,
    "CFBundleShortVersionString": "0.1.1",
    "CFBundleVersion": "0.1.1",
    "CFBundleExecutable": APP,
    "CFBundleIconFile": rc.APP_ICON_MAC,
}
LICENSE_TEXT = "pyte\nGNU LESSER GENERAL PUBLIC LICENSE\nparamiko\n"
COMMON = ["pyte/screens.py", "paramiko/client.py"]
# 資料の読み取り（REQ-71）が使う、PDFium の本体と Pillow の画像の部品
NATIVE_MAC = ["pypdfium2_raw/libpdfium.dylib", "PIL/_imaging.cpython-314-darwin.so"]
NATIVE_WINDOWS = ["pypdfium2_raw/pdfium.dll", "PIL/_imaging.cp314-win_amd64.pyd"]


def icon_bytes(name: str) -> bytes:
    """リポジトリの本物のアイコンのバイト（偽の ZIP に入れる。配る物のアイコンの SHA-256 の確かめを通すため）。"""
    return (ROOT / "src" / "commandpilot" / "gui" / "icons" / name).read_bytes()


def mac_files() -> dict[str, bytes | str]:
    base = f"{APP}.app/Contents"
    files: dict[str, bytes | str] = {
        "LICENSE": "license", "NOTICE": "notice", "THIRD_PARTY_LICENSES.txt": LICENSE_TEXT,
        f"{base}/Info.plist": plistlib.dumps(PLIST), f"{base}/MacOS/{APP}": "bin", f"{base}/MacOS/commandpilot-cli": "bin",
    }
    files.update({f"{base}/Frameworks/{name}": "py" for name in COMMON})
    files.update({f"{base}/Frameworks/{name}": "bin" for name in NATIVE_MAC})
    files[f"{base}/Resources/{rc.APP_ICON_MAC}"] = icon_bytes(rc.APP_ICON_MAC)  # .app のアイコン（ピクセル風）
    files.update({f"{base}/Resources/{rc.ICON_PACKAGE_PATH}/{name}": icon_bytes(name) for name in rc.RUNNING_ICON_FILES})
    files.update({f"{base}/Resources/{rc.GUIDE_PACKAGE_PATH}/{name}": "guide" for name in rc.GUIDE_FILES})  # REQ-99：使い方の説明
    return files


def windows_files() -> dict[str, bytes | str]:
    files: dict[str, bytes | str] = {
        f"{APP}/{APP}.exe": "bin", f"{APP}/commandpilot-cli.exe": "bin", f"{APP}/_internal/base_library.zip": "z",
        f"{APP}/LICENSE": "license", f"{APP}/NOTICE": "notice", f"{APP}/THIRD_PARTY_LICENSES.txt": LICENSE_TEXT,
    }
    files.update({f"{APP}/_internal/{name}": "py" for name in COMMON})
    files.update({f"{APP}/_internal/{name}": "bin" for name in NATIVE_WINDOWS})
    files.update({f"{APP}/_internal/{rc.ICON_PACKAGE_PATH}/{name}": icon_bytes(name) for name in (*rc.RUNNING_ICON_FILES, rc.APP_ICON_WINDOWS)})
    files.update({f"{APP}/_internal/{rc.GUIDE_PACKAGE_PATH}/{name}": "guide" for name in rc.GUIDE_FILES})  # REQ-99：使い方の説明
    return files


def make_zip(path: Path, files: dict[str, bytes | str]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, body in files.items():
            archive.writestr(name, body)
    return path


def make_tree(root: Path, files: dict[str, bytes | str]) -> Path:
    """Mac の配る物（dmg をつないだ中と同じ形）を、フォルダに作る。"""
    root.mkdir(parents=True)
    for name, body in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(body if isinstance(body, bytes) else body.encode("utf-8"))
    return root


def run_check(tmp_path: Path, platform: str, files: dict[str, bytes | str]) -> list[str]:
    """配る物の中身の確かめ。Windows は ZIP、Mac は dmg の中（フォルダ）。呼ぶたびに新しい場所に作る。"""
    work = Path(tempfile.mkdtemp(dir=tmp_path))
    if platform == "windows":
        return check_dist.check_zip(make_zip(work / rc.asset_name("0.1.1", platform), files), platform)
    return check_dist.check_tree(make_tree(work / "tree", files), platform)


@pytest.mark.parametrize("platform, files", [("mac", mac_files), ("windows", windows_files)])
def test_a_good_distribution_passes(tmp_path: Path, platform: str, files):
    assert run_check(tmp_path, platform, files()) == []


@pytest.mark.parametrize("platform, files, extra", [
    ("mac", mac_files, f"{APP}.app/Contents/Resources/lab/run.py"),
    ("mac", mac_files, f"{APP}.app/Contents/Resources/tests/test_a.py"),
    ("mac", mac_files, f"{APP}.app/Contents/Resources/commandpilot/conftest.py"),
    ("mac", mac_files, f"{APP}.app/Contents/Frameworks/_pytest/main.py"),
    ("mac", mac_files, "docs/adr/0001.md"),
    ("mac", mac_files, "AGENTS.md"),
    ("mac", mac_files, "tools/release/sign_release.py"),
    ("windows", windows_files, f"{APP}/tools/release/sign_release.py"),
    ("windows", windows_files, f"{APP}/_internal/lab/run.py"),
    ("windows", windows_files, f"{APP}/_internal/tests/test_a.py"),
    ("windows", windows_files, f"{APP}/docs/adr/0001.md"),
    ("windows", windows_files, f"{APP}/_internal/CLAUDE.md"),
    ("windows", windows_files, f"{APP}/_internal/crewpilot.toml"),
    ("windows", windows_files, f"{APP}/_internal/pytest/__init__.py"),
])
def test_development_things_in_a_distribution_stop_the_check(tmp_path: Path, platform: str, files, extra: str):
    body = files()
    body[extra] = "x"
    problems = run_check(tmp_path, platform, body)
    assert any(extra in problem for problem in problems), problems


@pytest.mark.parametrize("platform, files, missing", [
    ("mac", mac_files, "LICENSE"), ("mac", mac_files, "NOTICE"), ("mac", mac_files, "THIRD_PARTY_LICENSES.txt"),
    ("mac", mac_files, f"{APP}.app/Contents/MacOS/commandpilot-cli"), ("mac", mac_files, f"{APP}.app/Contents/MacOS/{APP}"),
    ("windows", windows_files, f"{APP}/LICENSE"), ("windows", windows_files, f"{APP}/NOTICE"),
    ("windows", windows_files, f"{APP}/commandpilot-cli.exe"), ("windows", windows_files, f"{APP}/{APP}.exe"),
    ("windows", windows_files, f"{APP}/_internal/pyte/screens.py"), ("windows", windows_files, f"{APP}/_internal/paramiko/client.py"),
])
def test_a_missing_required_file_stops_the_check(tmp_path: Path, platform: str, files, missing: str):
    body = files()
    del body[missing]
    problems = run_check(tmp_path, platform, body)
    assert problems, missing


def test_the_lgpl_libraries_must_be_separate_py_files(tmp_path: Path):
    body = mac_files()
    for name in [n for n in body if n.endswith("pyte/screens.py")]:
        del body[name]
    problems = run_check(tmp_path, "mac", body)
    assert any("pyte" in problem and "別ファイル" in problem for problem in problems)


@pytest.mark.parametrize("key, value", [
    ("CFBundleIdentifier", "com.example.other"), ("NSMicrophoneUsageDescription", "x"), ("CFBundleShortVersionString", "0.0.1"),
    ("CFBundleExecutable", "other")])
def test_a_wrong_info_plist_value_is_found(tmp_path: Path, key: str, value: str):
    body = mac_files()
    body[f"{APP}.app/Contents/Info.plist"] = plistlib.dumps({**PLIST, key: value})
    problems = run_check(tmp_path, "mac", body)
    assert any(key in problem for problem in problems), problems


def test_a_background_only_app_is_found(tmp_path: Path):
    body = mac_files()
    body[f"{APP}.app/Contents/Info.plist"] = plistlib.dumps({**PLIST, "LSBackgroundOnly": True})
    problems = run_check(tmp_path, "mac", body)
    assert any("LSBackgroundOnly" in p for p in problems)


def test_a_missing_info_plist_key_is_found(tmp_path: Path):
    partial = {k: v for k, v in PLIST.items() if k != "NSMicrophoneUsageDescription"}
    body = mac_files()
    body[f"{APP}.app/Contents/Info.plist"] = plistlib.dumps(partial)
    assert any("NSMicrophoneUsageDescription" in p for p in run_check(tmp_path, "mac", body))


def test_an_unreadable_info_plist_is_found(tmp_path: Path):
    body = mac_files()
    body[f"{APP}.app/Contents/Info.plist"] = b"not a plist"
    assert any("Info.plist を読めません" in p for p in run_check(tmp_path, "mac", body))


@pytest.mark.parametrize("platform, files, entry", [
    ("mac", mac_files, f"{APP}.app/Contents/Resources/{rc.APP_ICON_MAC}"),
    ("windows", windows_files, f"{APP}/_internal/{rc.ICON_PACKAGE_PATH}/{rc.APP_ICON_WINDOWS}"),
])
def test_req76_the_distribution_icon_must_be_the_pixel_one(tmp_path: Path, platform: str, files, entry: str):
    """配る物のアイコン（ピクセル風）：バイトが違うとき（キャラクター版など）・無いときは、問題として出る。"""
    body = files()
    body[entry] = icon_bytes("CommandPilot_Character.ico")  # 別のアイコンのバイト
    problems = run_check(tmp_path, platform, body)
    assert any("ピクセル風" in p and entry in p for p in problems), problems
    del body[entry]
    problems = run_check(tmp_path, platform, body)
    assert any("入っていません" in p and entry in p for p in problems), problems


@pytest.mark.parametrize("platform, files, prefix", [
    ("mac", mac_files, f"{APP}.app/Contents/Resources/{rc.ICON_PACKAGE_PATH}/"),
    ("windows", windows_files, f"{APP}/_internal/{rc.ICON_PACKAGE_PATH}/"),
])
@pytest.mark.parametrize("name", rc.RUNNING_ICON_FILES)
def test_req76_the_running_icons_must_be_in_the_distribution(tmp_path: Path, platform: str, files, prefix: str, name: str):
    body = files()
    del body[prefix + name]
    problems = run_check(tmp_path, platform, body)
    assert any("動いている間に使うアイコン" in p and name in p for p in problems), problems


def test_req76_the_info_plist_must_name_the_pixel_icns(tmp_path: Path):
    body = mac_files()
    body[f"{APP}.app/Contents/Info.plist"] = plistlib.dumps({**PLIST, "CFBundleIconFile": "CommandPilot_Character.icns"})
    problems = run_check(tmp_path, "mac", body)
    assert any("CFBundleIconFile" in p for p in problems), problems


def test_req76_the_expected_sha256_values_match_the_repository_icons_and_design_sheet_values():
    """リポジトリの Business の3つが、DesignSheet で測った値（計画に書いた値）と同じ。値は1か所（release_common）。"""
    assert rc.ICON_SHA256 == {
        "CommandPilot_Business.icns": "c6931712efd7426a0aedb7c9809b4af0382a95c86a63af6b4e9e75f0b9e10d55",
        "CommandPilot_Business.ico": "4ff09b861ece6f3bc3345a16ab904c577c2934bf4813f08146aa43f731db9f59",
        "CommandPilot_Business_1024.png": "dfb8a727496f5b8becfa50ebdc726ec7fdfab43d59ab7f525e17e83069ef1362",
    }
    for name, expected in rc.ICON_SHA256.items():
        assert rc.sha256_hex(icon_bytes(name)) == expected, name


def test_the_license_list_must_name_pyte_and_paramiko_with_the_lgpl_text(tmp_path: Path):
    body = mac_files()
    body["THIRD_PARTY_LICENSES.txt"] = "nothing useful"
    problems = run_check(tmp_path, "mac", body)
    assert sum("THIRD_PARTY_LICENSES.txt" in p for p in problems) == 3


def test_a_wrong_zip_name_or_a_broken_zip_is_refused(tmp_path: Path):
    wrong = make_zip(tmp_path / "CommandPilot-0.0.1-windows-x64.zip", windows_files())
    assert "ZIP の名前" in check_dist.check_zip(wrong, "windows")[0]
    broken = tmp_path / rc.asset_name("0.1.1", "windows")
    broken.write_bytes(b"not a zip")
    assert "ZIP を開けません" in check_dist.check_zip(broken, "windows")[0]


def test_a_mac_zip_is_refused_because_the_mac_distribution_is_a_dmg(tmp_path: Path):
    zipped = make_zip(tmp_path / "CommandPilot-0.1.1-mac.zip", mac_files())
    assert check_dist.check_zip(zipped, "mac") == [check_dist.MAC_IS_DMG]


def test_the_check_main_returns_codes(tmp_path: Path, capsys):
    good = make_zip(tmp_path / rc.asset_name("0.1.1", "windows"), windows_files())
    assert check_dist.main([str(good)]) == 0
    body = windows_files()
    body[f"{APP}/_internal/lab/x.py"] = "x"
    (tmp_path / "bad").mkdir()
    bad = make_zip(tmp_path / "bad" / rc.asset_name("0.1.1", "windows"), body)
    assert check_dist.main([str(bad), "windows"]) == 1
    assert "NG：" in capsys.readouterr().err
    assert check_dist.main([]) == 2


# ---- 依存のライセンスの一覧 ----


def test_the_license_list_for_this_venv_contains_the_lgpl_texts_and_the_notes():
    text = licenses.build_text()
    for needed in ("pyte", "paramiko", "GNU LESSER GENERAL PUBLIC LICENSE", "Version 2.1", "Version 3, 29 June 2007", "xterm.js 6.0.0",
                   "Permission is hereby granted", "PSF", "PyInstaller", "pydantic", "openai", "cryptography"):
        assert needed in text, needed
    assert "Version 2.1, February 1999" in text  # paramiko（LGPL-2.1）の全文
    assert text.count("GNU LESSER GENERAL PUBLIC LICENSE") >= 2


def test_the_dependencies_are_followed_with_the_conditions_of_the_os(tmp_path: Path):
    pyproject = ROOT / "pyproject.toml"
    darwin = {d.metadata["Name"].lower() for d in licenses.runtime_distributions(pyproject, {"sys_platform": "darwin", "platform_system": "Darwin"})}
    assert {"pyte", "paramiko", "pyserial", "pyyaml", "openpyxl", "pyobjc-framework-cocoa", "pywebview"} <= darwin
    assert "pytest" not in darwin  # テスト用の依存は連れてこない
    fake = tmp_path / "pyproject.toml"
    fake.write_text('[project]\nname = "x"\nversion = "1"\ndependencies = ["pyserial; sys_platform == \'darwin\'", "pyyaml; sys_platform == \'win32\'"]\n',
                    encoding="utf-8")
    names = lambda env: {d.metadata["Name"].lower() for d in licenses.runtime_distributions(fake, env)}  # noqa: E731
    assert names({"sys_platform": "darwin"}) == {"pyserial"} and names({"sys_platform": "win32"}) == {"pyyaml"}


def test_a_dependency_without_a_license_text_stops_the_list(monkeypatch):
    monkeypatch.setattr(licenses, "FALLBACKS", {})
    with pytest.raises(licenses.LicenseError, match="ライセンスの全文が見つかりません"):
        licenses.build_text()


def test_a_fallback_is_written_in_the_list_with_a_note():
    text = licenses.build_text()
    assert "宣言されたライセンスの種類（BSD-3-Clause）の標準の文面" in text  # pyserial（配布物にライセンスの文が入っていない）
    assert "Redistribution and use in source and binary forms" in text


def test_the_list_is_not_written_when_it_cannot_be_built(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(licenses, "FALLBACKS", {})
    out = tmp_path / "out" / "THIRD_PARTY_LICENSES.txt"
    with pytest.raises(licenses.LicenseError):
        licenses.write(out)
    assert not out.exists()


def test_a_dependency_that_is_not_installed_stops_the_list(tmp_path: Path):
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nname = "x"\nversion = "1"\ndependencies = ["no-such-library-zz>=1"]\n', encoding="utf-8")
    with pytest.raises(licenses.LicenseError, match="入っていません"):
        licenses.runtime_distributions(pyproject)


# ---- LICENSE・NOTICE ----


def test_license_is_the_apache_2_text_and_the_same_as_the_copied_projects():
    text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert text.lstrip().startswith("Apache License") and "Version 2.0, January 2004" in text
    assert "TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION" in text and "END OF TERMS AND CONDITIONS" in text
    assert "APPENDIX: How to apply the Apache License to your work." in text
    assert "Apache-2.0" in PYPROJECT["project"]["license"]["text"]
    body = text.split("END OF TERMS AND CONDITIONS")[0]
    copies = sorted((ROOT / "third_party_src").glob("*/LICENSE"))
    assert len(copies) == 6  # REQ-89 で third_party_src/driftpilot-29bd154/ を足した（5 → 6）
    for copy in copies:
        assert copy.read_text(encoding="utf-8").split("END OF TERMS AND CONDITIONS")[0] == body, copy


def test_notice_names_the_product_the_copied_projects_and_the_lgpl_libraries():
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    assert notice.splitlines()[:2] == ["CommandPilot", "Copyright 2026 Yusaku Umemoto"]
    for needed in ("DriftPilot (Apache License, Version 2.0)", "ConvoyPilot (Apache License, Version 2.0)", "UnisonPilot (Apache License, Version 2.0)",
                   "pyte (GNU Lesser General Public License, version 3: LGPL-3.0)", "paramiko (GNU Lesser General Public License, version 2.1: LGPL-2.1)",
                   "xterm.js (MIT License)", "THIRD_PARTY_LICENSES.txt", "separate .py", "vendor.toml"):
        assert needed in notice, needed
    assert "No code is copied from PartsPilot" in notice and "third_party_src/partspilot-a1ef5d5/" in notice
    assert "paramiko 5.1.0" in notice and "paramiko==5.1.0" in " ".join(PYPROJECT["project"]["dependencies"])
    vendor = tomllib.loads((ROOT / "vendor.toml").read_text(encoding="utf-8"))
    assert not any("partspilot" in str(part.get("owner", "")).lower() for part in vendor["part"])  # 写しの材料ではなく参照用の写し
    assert sorted(p.name for p in (ROOT / "third_party_src").iterdir() if p.is_dir() and "partspilot" in p.name) == ["partspilot-a1ef5d5"]
    assert not any(p.suffix == ".py" for p in (ROOT / "third_party_src" / "partspilot-a1ef5d5").rglob("*"))  # コードは入っていない


# ---- 公開用の木の一覧 ----

# 依頼書の案
# 決定者 2026-11-23「ADRとかの設計文章は公開すべきでない」：docs は丸ごと入れない（docs/adr・docs/series も入れない）
REQUEST_INCLUDE = {"src/", "tests/", "packaging/", "pyproject.toml", "LICENSE", "NOTICE", "README.md", "README.ja.md", "guide/", "vendor.toml", "third_party_src/"}
REQUEST_NEVER = {"docs/", "lab/", "tests/lab_frame/", "old_CommandPilot/", "prototype/", "build/", "docs/history/", "docs/crewpilot/", "docs/requests/", "docs/notes/",
                 "docs/reviews/", "docs/remaining-work.md", "docs/open-questions.md", "docs/claude-judgments.md", "CLAUDE.md", "AGENTS.md", "crewpilot.toml"}


def test_the_public_tree_list_is_the_one_in_the_request():
    config = ex.load_config()
    assert set(config.include) == REQUEST_INCLUDE
    assert REQUEST_NEVER <= set(config.never)
    assert "tests/lab_frame/" in config.exclude  # 入れる物（tests/）の中から除く
    assert {"yusaku-umemoto", "Yusaku Umemoto"} == set(config.allowed_words)
    assert config.words_file == ".public-export/scan-words.txt"


def test_nothing_in_the_never_list_is_selected_and_the_list_says_what_is_allowed():
    config = ex.load_config()
    samples = ["lab/run.py", "tests/lab_frame/test_x.py", "old_CommandPilot/x.py", "prototype/README.md", "prototype/src/a.py", "build/x", "dist/x.zip",
               "docs/history/a.md", "docs/crewpilot/t/plan.md", "docs/requests/REQ-01.md", "docs/notes/n.md", "docs/reviews/r.md",
               "docs/remaining-work.md", "docs/open-questions.md", "docs/claude-judgments.md", "CLAUDE.md", "AGENTS.md", "crewpilot.toml",
               ".public-export/scan-words.txt", "tools/release/sign_release.py", "tools/release/make_signing_key.py", "CHANGELOG.md", "docs/README.md", "docs/adr/README.md", "docs/series/pilot-calling-proposal.md",
               "third_party_src/driftpilot-3eaf224/docs/adr/0033-x.md", "third_party_src/partspilot-a1ef5d5/docs/voice/calling.md", "unknown.txt", "src/commandpilot/__pycache__/x.cpython-314.pyc", "src/x.egg-info/PKG-INFO"]
    assert ex.selected(samples, config) == []
    wanted = ["src/commandpilot/__init__.py", "tests/test_a.py", "packaging/build.py", "pyproject.toml", "LICENSE", "NOTICE", "README.md", "README.ja.md", "guide/ja/cli.md", "guide/images/report.webp", "vendor.toml",
              "third_party_src/driftpilot-7921456/LICENSE", "packaging/public-tree.toml"]
    assert ex.selected(wanted, config) == wanted


def test_the_copied_signing_tools_in_the_driftpilot_material_are_not_published():
    """REQ-89：写しの材料 third_party_src/driftpilot-29bd154/ のうち、署名の道具（tools/release/。秘密の鍵の既定の場所が書いてある）は公開の書き出しに入らない。
    材料のほかのファイル（LICENSE・NOTICE・update/・tests/）は今までどおり入る。"""
    config = ex.load_config()
    tools = ["third_party_src/driftpilot-29bd154/tools/release/make_signing_key.py", "third_party_src/driftpilot-29bd154/tools/release/sign_release.py"]
    assert ex.selected(tools, config) == []
    kept = ["third_party_src/driftpilot-29bd154/LICENSE", "third_party_src/driftpilot-29bd154/NOTICE", "third_party_src/driftpilot-29bd154/README.md",
            "third_party_src/driftpilot-29bd154/src/driftpilot/update/check.py", "third_party_src/driftpilot-29bd154/tests/test_req252_update_check.py"]
    assert ex.selected(kept, config) == kept
    assert "third_party_src/driftpilot-29bd154/tools/" in config.exclude


def test_the_sources_of_the_unpublished_products_are_not_exported_but_their_notices_are():
    """決定者 2026-12-03：ConvoyPilot・UnisonPilot の元のソースは公開しない。表記（LICENSE・NOTICE）だけ残す。"""
    config = ex.load_config()
    for name in ("convoypilot-2e09088", "unisonpilot-bc5574b"):
        base = f"third_party_src/{name}"
        assert ex.selected([f"{base}/README.md", f"{base}/src/a/b.py", f"{base}/src/a/c.yaml"], config) == []
        assert ex.selected([f"{base}/LICENSE", f"{base}/NOTICE"], config) == [f"{base}/LICENSE", f"{base}/NOTICE"]
    assert ex.selected(["third_party_src/convoypilot-2e09088/tests/test_a.py"], config) == []


@dev_tree_only
def test_the_real_repository_exports_cleanly_and_matches_the_list(tmp_path: Path):
    """本物のリポジトリを書き出す（まだ git に入れていないファイルも含めて）。手元の環境の情報が1つでも入ると、ここで落ちる。"""
    words_file = ROOT / ex.load_config().words_file
    words = words_file if words_file.is_file() else tmp_path / "words.txt"
    if not words_file.is_file():
        words.write_text(f"zz{uuid.uuid4().hex}\n", encoding="utf-8")  # どのファイルにも出てこない、毎回変わる架空の語
    out = tmp_path / "public"
    done = ex.export(out, words_file=words, include_untracked=True)
    written = ex.listed_in(out)
    assert written == sorted(done.files)
    assert "README.md" in written and "LICENSE" in written and "packaging/public-tree.toml" in written
    assert not any(name.startswith(("lab/", "tests/lab_frame/", "docs/requests/", "docs/notes/", "prototype/", "old_CommandPilot/")) for name in written)
    assert not {"CLAUDE.md", "AGENTS.md", "crewpilot.toml"} & set(written)
    assert not (out / ".git").exists()
    # 要らなくなった名指しの例外は消す。手元の語の一覧が無い機械では、語の例外（実際の語の一覧でだけ当たる）は使われないので数えない
    assert all(entry.kind == "word" for entry in done.unused_exceptions) if not words_file.is_file() else done.unused_exceptions == ()


# ---- README ----


def _links(markdown: str) -> list[str]:
    found = []
    for target in re.findall(r"\]\(([^)\s]+)\)", markdown):
        if target.startswith(("http://", "https://", "#", "mailto:")):
            continue
        found.append(target.split("#")[0])
    return found


@pytest.mark.parametrize("page", READER_PAGES)
def test_the_readme_links_only_point_to_things_that_go_into_the_public_tree(page: str):
    config = ex.load_config()
    links = _links((ROOT / page).read_text(encoding="utf-8"))
    assert links, f"{page} に相対リンクが1つもない"
    for target in links:
        full = (ROOT / page).parent / target
        assert full.exists(), target
        path = full.resolve().relative_to(ROOT.resolve()).as_posix()
        probe = f"{path}/x" if full.is_dir() else path
        assert ex.selected([probe], config) == [probe], f"公開に入らない物を指しています：{target}"


def test_the_readme_is_written_for_public_readers():
    common = ("0.x.y", "io.github.yusaku-umemoto.commandpilot", "SmartScreen", "WebView2", "/Applications", "App Translocation", "Apache License",
              "CommandPilot-0.1.1-macos-arm64.dmg", "CommandPilot-0.1.1-windows-x64.zip", "packaging/README.md", "guide/images/investigation.webp")
    for needed in (*common, "互換が壊れる変更では x を上げ", "右クリック", "「開く」", "プライバシーとセキュリティ", "LLM のプロファイルを登録する",
                   "何が承認なしで送られるか", "伏せ字", "調べるだけ", "(README.md)"):
        assert needed in README_JA, needed
    for needed in (*common, "The screen is in Japanese only", "only investigates", "Open Anyway", "What is sent without approval", "masked", "(README.ja.md)"):
        assert needed in README, needed
    for page in READER_PAGES:
        text = (ROOT / page).read_text(encoding="utf-8")
        for gone in ("open-questions", "docs/history", "old_CommandPilot", "prototype", "試作", "REQ-", "ADR-", "SCREENSHOT", "target_check_mode", "接続先確認モード"):
            assert gone not in text, (page, gone)


@pytest.mark.parametrize("platform", ["linux", "cisco-ios"])
def test_the_readme_lists_the_commands_sent_at_the_start_of_an_investigation(platform: str):
    """調査の始めに自動で送るコマンド（profiles/<機種>.toml）を変えたら、README も直す（決定者 2026-12-04）。"""
    from commandpilot.profiles.loader import load_profile

    for command in load_profile(platform).base_info:
        assert f"`{command}`" in README and f"`{command}`" in README_JA, command


def test_the_packaging_readme_explains_both_oses_and_the_export():
    text = (ROOT / "packaging" / "README.md").read_text(encoding="utf-8")
    for needed in ("python packaging/build.py", "pip install -r packaging/requirements-build.txt", "CommandPilot-0.1.1-macos-arm64.dmg", "CommandPilot-0.1.1-windows-x64.zip",
                   "SmartScreen", "WebView2", "公証はしない", "自分で作った証明書で署名する", "python packaging/export_public.py", ".public-export/scan-words.txt",
                   "NSMicrophoneUsageDescription", "pyte", "paramiko", "git に入れない"):
        assert needed in text, needed


def test_the_screen_has_no_target_check_mode_field():
    html = (ROOT / "src" / "commandpilot" / "gui" / "static" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "src" / "commandpilot" / "gui" / "static" / "terminal.js").read_text(encoding="utf-8")
    assert "settings-target-check" not in html and "接続先確認モード" not in html
    assert "target_check_mode" not in js and "settings-target-check" not in js and "settings-note-target" not in js


# ---- REQ-71：資料の読み取り（pilot_attachments）を配る形に入れる ----


def test_the_spec_collects_pilot_attachments_for_the_child_process():
    text = (ROOT / "packaging" / "commandpilot.spec").read_text(encoding="utf-8")
    assert 'collect_submodules("pilot_attachments")' in text
    dependencies = PYPROJECT["project"]["dependencies"]
    assert any(d.startswith("pypdfium2") for d in dependencies) and any(d.startswith("Pillow") for d in dependencies)


def license_section(text: str, name: str) -> str:
    """一覧の中の、依存 1 つの節の頭（名前の行）から後ろ全部。ライセンスの文の中にも罫線のような行があるので、終わりは決めない。"""
    rule = "=" * 78
    match = re.search(rf"^{rule}\n{re.escape(name)}\n{rule}\n", text, re.MULTILINE | re.IGNORECASE)
    assert match, name
    return text[match.end() :]


def test_the_license_list_for_this_venv_has_pypdfium2_and_pillow_with_full_texts():
    text = licenses.build_text()
    section = license_section(text, "pypdfium2")
    head = section[: section.index("\n\n")]
    assert "Version: 5." in head and "Apache-2.0" in head
    assert "Apache-2.0.txt" in section and "Version 2.0, January 2004" in section
    assert "BUILD_LICENSES/zlib.txt" in section  # 名前に LICENSE を含まないファイル（配布情報の License-File）も載る
    assert "BUILD_LICENSES/freetype.txt" in section
    assert "MIT-CMU" in license_section(text, "pillow")[:300]


def make_dist_info(root: Path, name: str, declared: list[str], files: dict[str, str]):
    """配布情報（.dist-info）だけの偽の依存を作る。"""
    import importlib.metadata as md

    info = root / f"{name}-1.0.dist-info"
    info.mkdir(parents=True)
    meta = "Metadata-Version: 2.4\nName: " + name + "\nVersion: 1.0\n" + "".join(f"License-File: {d}\n" for d in declared)
    (info / "METADATA").write_text(meta, encoding="utf-8")
    record = []
    for rel, body in files.items():
        path = info / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        record.append(f"{name}-1.0.dist-info/{rel},,")
    (info / "RECORD").write_text("\n".join(record) + "\n", encoding="utf-8")
    return md.PathDistribution(info)


def test_license_files_declared_in_the_metadata_are_read_even_without_license_in_the_name(tmp_path: Path):
    text = "Apache License text. " * 20
    dist = make_dist_info(
        tmp_path, "demo", ["LICENSES/Apache-2.0.txt", "BUILD_LICENSES/zlib.txt", "LICENSES/Copy.txt"],
        {
            "licenses/LICENSES/Apache-2.0.txt": text,
            "licenses/BUILD_LICENSES/zlib.txt": "zlib license text. " * 20,
            "licenses/LICENSES/Copy.txt": text,  # 同じ文は 1 つにまとめる
            "licenses/not-declared.txt": "this file is not declared " * 10,
            "licenses/LICENSE": "A license named in the usual way. " * 10,
        },
    )
    found = dict(licenses._license_files(dist))
    names = " | ".join(found)
    assert "BUILD_LICENSES/zlib.txt" in names and "licenses/LICENSE" in names
    assert "not-declared" not in names  # 宣言も名前の決まりも無いファイルは拾わない
    assert sum(1 for body in found.values() if body == text.strip()) == 1  # 二重に書かない
    merged = [label for label, body in found.items() if body == text.strip()][0]
    assert "Apache-2.0.txt" in merged and "Copy.txt" in merged  # まとめた名前を並べる


def test_a_dependency_with_only_declared_license_files_does_not_need_a_fallback(tmp_path: Path):
    dist = make_dist_info(tmp_path, "demo", ["LICENSES/Only.txt"], {"licenses/LICENSES/Only.txt": "License body. " * 20})
    entry = licenses.entry_of(dist)
    assert entry.note == "" and entry.texts


@pytest.mark.parametrize("platform, files, missing", [
    ("mac", mac_files, f"{APP}.app/Contents/Frameworks/pypdfium2_raw/libpdfium.dylib"),
    ("mac", mac_files, f"{APP}.app/Contents/Frameworks/PIL/_imaging.cpython-314-darwin.so"),
    ("windows", windows_files, f"{APP}/_internal/pypdfium2_raw/pdfium.dll"),
    ("windows", windows_files, f"{APP}/_internal/PIL/_imaging.cp314-win_amd64.pyd"),
])
def test_a_distribution_without_pdfium_or_the_pillow_core_stops_the_check(tmp_path: Path, platform: str, files, missing: str):
    body = files()
    del body[missing]
    problems = run_check(tmp_path, platform, body)
    assert any("PDFium" in p or "Pillow" in p for p in problems), problems
