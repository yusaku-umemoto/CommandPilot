"""配る形を作る道具（packaging/ の build.py・check_dist.py・third_party_licenses.py・commandpilot.spec）が共有する値と小さな関数（REQ-68）。

packaging/ は Python のパッケージにしない（``__init__.py`` を置かない）。pytest や pip が使う同じ名前のライブラリ（packaging）と名前がぶつかり、
テストの土台（tests/conftest.py がリポジトリの直下を import の探し先に足す）を壊すおそれがあるため。道具は ``python packaging/<名前>.py`` で動かし、
同じフォルダの道具どうしは、そのまま ``import`` で読み合う（スクリプトのフォルダが import の探し先に入るため）。
"""

from __future__ import annotations

import hashlib
import os
import platform as platform_module
import re
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Final, NamedTuple

PACKAGING_DIR: Final = Path(__file__).resolve().parent
REPO_ROOT: Final = PACKAGING_DIR.parent

APP_NAME: Final = "CommandPilot"
CLI_NAME: Final = "commandpilot-cli"
# シリーズの合意（docs/series/pilot-calling-proposal.md 10章）の bundle identifier
BUNDLE_IDENTIFIER: Final = "io.github.yusaku-umemoto.commandpilot"
# REQ-59：AI に頼む欄の音声入力。Mac は Info.plist にこの文が無いと、マイクを使おうとした時点でアプリが落とされる
MICROPHONE_USAGE_TEXT: Final = "AI に頼む欄の音声入力に使います"

# アプリに入れない物（PyInstaller の excludes）。実験室・試験・開発用の道具
EXCLUDED_MODULES: Final = ("lab", "tests", "conftest", "pytest", "_pytest", "xdist", "execnet", "pluggy", "iniconfig")
# ADR-0002 決定4：LGPL のライブラリは、改造せず、別ファイルのまま入れる（まとめの圧縮に入れず .py のまま。利用者が差し替えられる）
SEPARATE_PY_PACKAGES: Final = ("pyte", "paramiko")

LICENSE_FILES: Final = ("LICENSE", "NOTICE", "THIRD_PARTY_LICENSES.txt")

# 出力と作業の場所。環境変数で変えられる（試験が、リポジトリの中に書かずに作るため。PyInstaller の別プロセスにも伝わる）
DIST_DIR: Final = Path(os.environ.get("COMMANDPILOT_DIST_DIR") or REPO_ROOT / "dist")
WORK_DIR: Final = Path(os.environ.get("COMMANDPILOT_WORK_DIR") or REPO_ROOT / "build" / "pyinstaller")
LICENSES_TEXT_PATH: Final = WORK_DIR / "THIRD_PARTY_LICENSES.txt"
SPEC_PATH: Final = PACKAGING_DIR / "commandpilot.spec"

# REQ-76（ADR-0040 決定1）：配る物のアイコンは、いつもピクセル風（DesignSheet の CommandPilot_Business。バイトはそのまま）。
# Mac の .app は .icns、Windows の exe は .ico を spec が直接指す。期待する SHA-256 は DesignSheet で測った値（build.py が PyInstaller の前に、
# check_dist.py が ZIP の中で、同じ値と照らす）。キャラクター版（動いている間だけ使う）は、配る物の中に入っていることだけを確かめる
ICON_DIR: Final = REPO_ROOT / "src" / "commandpilot" / "gui" / "icons"
APP_ICON_MAC: Final = "CommandPilot_Business.icns"
APP_ICON_WINDOWS: Final = "CommandPilot_Business.ico"
APP_ICON_PNG: Final = "CommandPilot_Business_1024.png"
ICON_SHA256: Final = {
    APP_ICON_MAC: "c6931712efd7426a0aedb7c9809b4af0382a95c86a63af6b4e9e75f0b9e10d55",
    APP_ICON_WINDOWS: "4ff09b861ece6f3bc3345a16ab904c577c2934bf4813f08146aa43f731db9f59",
    APP_ICON_PNG: "dfb8a727496f5b8becfa50ebdc726ec7fdfab43d59ab7f525e17e83069ef1362",
}
# 動いている間に使うアイコン（配る物の中の commandpilot/gui/icons/ に入っているはずのもの）。
# REQ-95 件42：Mac の Dock は画像に余白と角丸をつけないので、Mac で動いている間は、ピクセル風は .icns（.app のアイコンと同じ物。読むだけ）、
# キャラクター版は新しい Mac 用の png（packaging/mac_running_icon.py が、元の絵から .icns と同じ余白と角丸で作った物）を使う
RUNNING_ICON_CHARACTER_PNG: Final = "CommandPilot_Character_1024.png"
RUNNING_ICON_CHARACTER_ICO: Final = "CommandPilot_Character.ico"
RUNNING_ICON_CHARACTER_MAC: Final = "CommandPilot_Character_Mac_1024.png"
RUNNING_ICON_FILES: Final = (APP_ICON_PNG, APP_ICON_WINDOWS, APP_ICON_MAC, RUNNING_ICON_CHARACTER_PNG, RUNNING_ICON_CHARACTER_ICO,
                             RUNNING_ICON_CHARACTER_MAC)
# 動いている間に使うアイコンの SHA-256（REQ-95。配る物のアイコンの表 ICON_SHA256 とは別。build.py が PyInstaller の前に、check_dist.py が配る物の中で照らす）。
# Business の3つは ICON_SHA256 と同じ値（DesignSheet の物）。キャラクター版の3つは、リポジトリに入れた物のバイト
RUNNING_ICON_SHA256: Final = {
    APP_ICON_PNG: ICON_SHA256[APP_ICON_PNG],
    APP_ICON_WINDOWS: ICON_SHA256[APP_ICON_WINDOWS],
    APP_ICON_MAC: ICON_SHA256[APP_ICON_MAC],
    RUNNING_ICON_CHARACTER_PNG: "fc9133da21e32f095cfb440d0227ea551993aeea3c76cc4e78a6952182776a14",
    RUNNING_ICON_CHARACTER_ICO: "6b57ca92663b5af1d90a592bce9ed6033260913078c84840a0b8d94aec0e8024",
    RUNNING_ICON_CHARACTER_MAC: "b75d983531e253b57c3fecb5bff00352667f90eac1a4da4c202e87e9bc03fd4e",
}
ICON_PACKAGE_PATH: Final = "commandpilot/gui/icons"  # 配る物の中の、アイコンのフォルダ（Mac は Contents/Resources/、Windows は _internal/ の下）
# REQ-99：使い方の説明（guide）。AI の欄の「使い方の質問」が、配る物の中のこのフォルダから読む（``flows/usage_guide.py``）。ファイルの名前は、リポジトリの ``guide/ja/`` と同じ（試験が見張る）
GUIDE_PACKAGE_PATH: Final = "commandpilot/guide/ja"
GUIDE_FILES: Final = ("basics.md", "cli.md", "settings.md")

_VERSION_PATTERN: Final = re.compile(r'^__version__\s*=\s*"([^"]+)"\s*$', re.MULTILINE)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_version(root: Path = REPO_ROOT) -> str:
    """版は ``src/commandpilot/__init__.py`` の ``__version__`` の1か所だけ（文として読む。import はしない）。"""
    text = (root / "src" / "commandpilot" / "__init__.py").read_text(encoding="utf-8")
    found = _VERSION_PATTERN.search(text)
    if found is None:
        raise RuntimeError("src/commandpilot/__init__.py に __version__ が見つかりません")
    return found.group(1)


# 配る物の名前（REQ-89。シリーズの形：<名前>-<版>-<OS>-<機械>.<拡張子>）。署名の道具（tools/release/）もこの値を読み込んで使う
SUMS_NAME: Final = "SHA256SUMS.txt"
SIG_NAME: Final = "SHA256SUMS.txt.sig"
MAC_SUFFIX: Final = "macos-arm64.dmg"
WINDOWS_SUFFIX: Final = "windows-x64.zip"
# 版つきの名前だけに当たる（版なしの写しには当たらない）。fullmatch して group(1) が版
ASSET_NAME_PATTERN: Final = re.compile(
    rf"{re.escape(APP_NAME)}-(\d+\.\d+\.\d+)-(?:{re.escape(MAC_SUFFIX)}|{re.escape(WINDOWS_SUFFIX)})")
# 作る機械の種類（名前と中身が食い違う物を作らないため）。Mac は Apple シリコン、Windows は 64 ビット x86
MACHINES: Final = {"mac": ("arm64",), "windows": ("AMD64", "x86_64")}


def _suffix(platform: str) -> str:
    if platform == "mac":
        return MAC_SUFFIX
    if platform == "windows":
        return WINDOWS_SUFFIX
    raise ValueError(f"知らない OS です：{platform}")


def asset_name(version: str, platform: str) -> str:
    """版つきの配る物の名前。platform は ``mac`` か ``windows``（``CommandPilot-<版>-macos-arm64.dmg``・``CommandPilot-<版>-windows-x64.zip``）。"""
    return f"{APP_NAME}-{version}-{_suffix(platform)}"


def latest_asset_name(platform: str) -> str:
    """版なしの写しの名前（``CommandPilot-macos-arm64.dmg``・``CommandPilot-windows-x64.zip``）。"""
    return f"{APP_NAME}-{_suffix(platform)}"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sums_bytes(entries: Mapping[str, str] | Iterable[tuple[str, str]]) -> bytes:
    """SHA256SUMS.txt の中身。名前の順に「64 桁の小文字の 16 進 + 空白 2 つ + 名前」を1行ずつ、行の終わりは LF（CR なし）、ASCII。

    ``entries`` は名前→指紋の辞書、または (名前, 指紋) の並び。指紋が 64 桁の小文字の 16 進でなければ ``ValueError``。"""
    lines = []
    for name, digest in sorted(dict(entries).items()):
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError(f"指紋が 64 桁の小文字の 16 進ではありません：{name}")
        if not re.fullmatch(r"[A-Za-z0-9._-]+", name):
            raise ValueError(f"名前に使えない文字があります：{name}")
        lines.append(f"{digest}  {name}\n")
    return "".join(lines).encode("ascii")


# 配布物を作るときの依存の版の固定（決定者 2026-12-09）。pip install -c で使い、build.py が PyInstaller の前に入っている版と照らす
CONSTRAINTS_PATH: Final = PACKAGING_DIR / "constraints.txt"
# 1行の形：「名前==版」、OS を限るときだけ「 ; sys_platform == "darwin"」（"win32" も可）。ほかの書き方（範囲・ほかの印・-e・--hash）は読まない
_CONSTRAINT_LINE: Final = re.compile(
    r'([A-Za-z0-9][A-Za-z0-9._-]*)==([0-9][A-Za-z0-9.+!-]*)(?:\s*;\s*sys_platform\s*==\s*"(darwin|win32)")?')


class Pin(NamedTuple):
    """固定した依存の1つ。name は pip の正規化した名前（小文字、``-`` 区切り）、platform は限る OS（``sys.platform`` の値）か None（どの OS も）。

    dataclass にしないのは、sys.modules に入れずにファイルの場所で読み込む使い方（tests/test_update_req89.py など）でも読めるようにするため。"""

    name: str
    version: str
    platform: str | None = None

    def applies(self, sys_platform: str | None = None) -> bool:
        return self.platform is None or self.platform == (sys_platform or sys.platform)


def canonical_name(name: str) -> str:
    """pip と同じ名前の正規化（``jaraco.classes`` と ``jaraco-classes`` を同じに見る）。"""
    return re.sub(r"[-_.]+", "-", name).lower()


def read_constraints(path: Path = CONSTRAINTS_PATH) -> list[Pin]:
    """constraints.txt を読む。空の行と ``#`` の行は飛ばす。読めない形の行・同じ名前の2行は ``ValueError``（行の番号つき）。"""
    pins: list[Pin] = []
    seen: set[str] = set()
    for number, raw in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        found = _CONSTRAINT_LINE.fullmatch(line)
        if found is None:
            raise ValueError(f"{Path(path).name} の {number} 行目は「名前==版」（OS を限るときだけ ; sys_platform == \"darwin\"）の形ではありません")
        name = canonical_name(found.group(1))
        if name in seen:
            raise ValueError(f"{Path(path).name} の {number} 行目：{name} が2回あります")
        seen.add(name)
        pins.append(Pin(name, found.group(2), found.group(3)))
    return pins


def check_machine(platform: str, machine: str | None = None) -> None:
    """作る機械の種類が名前（arm64・x64）と合うかを確かめる。違えば ``RuntimeError``（PyInstaller の前に止める）。"""
    found = machine if machine is not None else platform_module.machine()
    if found not in MACHINES[platform]:
        raise RuntimeError(f"この機械（{found}）では {_suffix(platform)} の配る物を作れません"
                           f"（名前と中身が食い違うため。{' か '.join(MACHINES[platform])} の機械で作ります）")


def platform_of(sys_platform: str) -> str:
    """``sys.platform`` から配布物の OS 名（``mac``・``windows``）へ。ほかは未対応。"""
    if sys_platform == "darwin":
        return "mac"
    if sys_platform == "win32":
        return "windows"
    raise RuntimeError(f"この OS では配る形を作れません：{sys_platform}（Mac と Windows だけ）")
