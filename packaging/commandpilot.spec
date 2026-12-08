# -*- mode: python ; coding: utf-8 -*-
"""CommandPilot の配る形（PyInstaller の onedir。REQ-68・ADR-0005）。

``python packaging/build.py`` が呼ぶ（直接動かすなら
``python -m PyInstaller --noconfirm --clean --distpath dist --workpath build/pyinstaller packaging/commandpilot.spec``）。

- 入口は2つを1つのフォルダ ``CommandPilot`` にまとめる：画面 ``CommandPilot``（コンソールなし）と CLI ``commandpilot-cli``（コンソールあり）
- Mac は ``CommandPilot.app``（中は ``Contents/MacOS/CommandPilot`` と ``commandpilot-cli``。シリーズの合意の10章）。署名・公証はしない（決定者 2026-11-22）
- 値（名前・bundle identifier・マイクの文・除く物・別ファイルで入れる物）は ``release_common.py`` の1か所
- 実験室（``lab``）・試験・pytest は入れない。pyte と paramiko（LGPL）は、まとめの圧縮に入れず ``.py`` のまま入れる（ADR-0002 決定4）
- LICENSE・NOTICE・THIRD_PARTY_LICENSES.txt はアプリの中にも入れる。Mac の ``.app`` は PyInstaller が作る途中で仮の署名をするので、
  作った後に中身を足すと署名が壊れる。だから作る前に入れる（THIRD_PARTY_LICENSES.txt は build.py が先に作っておく）
"""

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

HERE = Path(SPECPATH).resolve()  # noqa: F821 （SPECPATH は PyInstaller が入れる）
sys.path.insert(0, str(HERE))
import release_common as rc  # noqa: E402

ROOT = rc.REPO_ROOT
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))

VERSION = rc.read_version()
PACKAGE_DIR = SRC / "commandpilot"

# アプリのデータ：画面の静的ファイル・アイコン・部品・分類の規則（yaml）・断片・プロファイル。
# collect_data_files は .py を集めないので、部品の part.py（ファイルの場所を指定して読み込む）は別に足す
DATAS = collect_data_files("commandpilot")
DATAS += [(str(path), f"commandpilot/parts/{path.parent.name}") for path in sorted((PACKAGE_DIR / "parts").glob("*/part.py"))]
# REQ-99：使い方の説明（guide/ja/*.md）を commandpilot/guide/ja として入れる（AI の欄の「使い方の質問」が読む。check_dist.py が入っていることを確かめる）
DATAS += [(str(path), rc.GUIDE_PACKAGE_PATH) for path in sorted((ROOT / "guide" / "ja").glob("*.md"))]
for name in rc.LICENSE_FILES:
    source = rc.LICENSES_TEXT_PATH if name == "THIRD_PARTY_LICENSES.txt" else ROOT / name
    DATAS.append((str(source), "."))

HIDDEN_IMPORTS = collect_submodules("commandpilot")
# 共通部品 pilot_attachments（資料の読み取り。REQ-71）。子のプロセス（spawn）が名前で import する中身（_sandbox・readers）も含める。
# pypdfium2（PDFium 本体）と Pillow（_imaging）は、PyInstaller の既存のフック（pypdfium2_raw・PIL）が集める。
# 入ったことは check_dist.py（PDFium の本体と PIL の _imaging）と、tests/test_packaging_build.py（まとめの中）で確かめる
HIDDEN_IMPORTS += collect_submodules("pilot_attachments")
# ADR-0002 決定4：pyte・paramiko は .py のまま別ファイルで入れる（利用者が差し替えられる）
MODULE_COLLECTION_MODE = {name: "py" for name in rc.SEPARATE_PY_PACKAGES}
EXCLUDES = list(rc.EXCLUDED_MODULES)


def analysis(entry):
    return Analysis(  # noqa: F821
        [str(HERE / entry)],
        pathex=[str(SRC)],
        binaries=[],
        datas=DATAS,
        hiddenimports=HIDDEN_IMPORTS,
        hookspath=[],
        runtime_hooks=[],
        excludes=EXCLUDES,
        module_collection_mode=MODULE_COLLECTION_MODE,
        noarchive=False,
    )


gui_analysis = analysis("entry_gui.py")
cli_analysis = analysis("entry_cli.py")
# 2つの入口は、それぞれ自分の分析と圧縮（PYZ）を持つ。集める物（binaries・datas）は同じ名前が1つにまとまる（MERGE は使わない：配る形を単純にするため）

# 配る物のアイコンは、いつもピクセル風（REQ-76。ADR-0040 決定1）。DesignSheet の Business 版を、そのまま直接指す
# （PyInstaller は .icns に手を加えずに Contents/Resources へ写す。build.py が PyInstaller の前に、SHA-256 が期待の値と同じことを確かめる）
if sys.platform == "darwin":
    ICON = str(rc.ICON_DIR / rc.APP_ICON_MAC)
elif sys.platform == "win32":
    ICON = str(rc.ICON_DIR / rc.APP_ICON_WINDOWS)
else:
    ICON = None

gui_exe = EXE(  # noqa: F821
    PYZ(gui_analysis.pure),  # noqa: F821
    gui_analysis.scripts,
    [],
    exclude_binaries=True,
    name=rc.APP_NAME,
    debug=False,
    strip=False,
    upx=False,
    console=False,
    icon=ICON,
)
cli_exe = EXE(  # noqa: F821
    PYZ(cli_analysis.pure),  # noqa: F821
    cli_analysis.scripts,
    [],
    exclude_binaries=True,
    name=rc.CLI_NAME,
    debug=False,
    strip=False,
    upx=False,
    console=True,
)

collected = COLLECT(  # noqa: F821
    gui_exe,
    gui_analysis.binaries,
    gui_analysis.datas,
    cli_exe,
    cli_analysis.binaries,
    cli_analysis.datas,
    strip=False,
    upx=False,
    name=rc.APP_NAME,
)

if sys.platform == "darwin":
    app = BUNDLE(  # noqa: F821
        collected,
        name=f"{rc.APP_NAME}.app",
        icon=ICON,
        bundle_identifier=rc.BUNDLE_IDENTIFIER,
        version=VERSION,
        info_plist={
            "CFBundleName": rc.APP_NAME,
            "CFBundleDisplayName": rc.APP_NAME,
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "NSMicrophoneUsageDescription": rc.MICROPHONE_USAGE_TEXT,
            "NSHighResolutionCapable": True,
            "LSBackgroundOnly": False,  # PyInstaller が、入口に CLI（コンソールあり）を含むと True にしてしまうので、画面のアプリとして明示する
            "LSMinimumSystemVersion": "12.0",
        },
    )
