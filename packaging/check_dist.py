"""配布物（Mac は dmg、Windows は ZIP）の中身を確かめる（REQ-68・REQ-89）。``python packaging/check_dist.py <dmg か ZIP> [mac|windows]``。

- **入っていたら止める物**：実験室（``lab/``）・試験（``tests/``・conftest）・pytest・開発用の文書（AGENTS.md・CLAUDE.md・crewpilot.toml・docs/ など）
- **入っていなければ止める物**：2つの実行ファイル、LICENSE・NOTICE・THIRD_PARTY_LICENSES.txt、使い方の説明（``commandpilot/guide/ja/*.md``。REQ-99）、pyte と paramiko の ``.py`` のファイル
  （LGPL のライブラリを、まとめの圧縮に入れず別ファイルのまま入れる。ADR-0002 決定4）
- Mac は、``Info.plist`` の bundle identifier・マイクの文・版・実行ファイルの名前・アイコンのファイルの名前も確かめる
- アイコン（REQ-76）：配る物のアイコンはいつもピクセル風（Mac の ``Contents/Resources/CommandPilot_Business.icns``・Windows の
  ``_internal/commandpilot/gui/icons/CommandPilot_Business.ico`` の SHA-256 が、DesignSheet で測った値と同じ）。動いている間に使うアイコンのファイル（REQ-95 から、Mac の ``.icns`` と Mac 用のキャラクター版を含む）も入っていて、
  SHA-256 が ``release_common.RUNNING_ICON_SHA256`` と同じこと

``check_names`` は配る物の中の名前の並びだけを見る（偽の物で試せる）。中身（``Info.plist``・THIRD_PARTY_LICENSES.txt・アイコン）の確かめは
ZIP と dmg で同じ（``check_contents``）。``check_zip`` は Windows の ZIP を開いて確かめ、``check_tree`` はフォルダ（つないだ dmg の中）を、
リンクをたどらずに歩いて確かめ、``check_dmg`` は dmg を ``hdiutil attach -readonly -nobrowse`` でつないで ``check_tree`` で見て、必ず外す。
"""

from __future__ import annotations

import contextlib
import os
import plistlib
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from pathlib import Path, PurePosixPath
from typing import Final

try:
    import release_common as rc
except ImportError:  # pragma: no cover
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import release_common as rc

# 入っていなければ止める、外のライブラリの本体のファイル（REQ-71 の資料の読み取り）：(置かれるフォルダの名前, ファイルの名前の判定, 何の本体か)
REQUIRED_NATIVE: Final = (
    ("pypdfium2_raw", lambda n: n in ("libpdfium.dylib", "pdfium.dll", "libpdfium.so"), "PDFium の本体（PDF を読む。pypdfium2_raw の libpdfium / pdfium.dll）"),
    ("PIL", lambda n: n.startswith("_imaging.") and n.endswith((".so", ".pyd")), "Pillow の画像の部品（PIL の _imaging）"),
)

# どこにあっても入れない名前（フォルダ・ファイル）
FORBIDDEN_SEGMENTS: Final = ("lab", "tests", "_pytest", "pytest", "xdist", "old_CommandPilot", "prototype")
FORBIDDEN_FILES: Final = ("conftest.py", "AGENTS.md", "CLAUDE.md", "crewpilot.toml", "public-tree.toml", "vendor.toml")
# アプリの一番上（Mac は .app の外、Windows は CommandPilot/ の中）に置かない物
FORBIDDEN_TOP: Final = ("docs", "third_party_src", "packaging", "src", "build", "dist", "pyproject.toml", "README.md", "tools")

# Windows の zip の CommandPilot/ の直下に置かない名前（REQ-90。ADR-0005 決定2：exe の隣の settings・data と、更新の作業の場所 _update。
# 入れ替えるときに触らない名前なので、配る物に入っていると展開の段階で断られる。大文字と小文字は区別しない）
UPDATE_RESERVED_TOP: Final = ("settings", "data", "_update")

MAC_IS_DMG: Final = "Mac の配る物は dmg です（ZIP ではなく check_dmg で確かめます）"


def _parts(name: str) -> tuple[str, ...]:
    return PurePosixPath(name).parts


def _forbidden(name: str) -> str | None:
    parts = _parts(name)
    for segment in parts:
        if segment in FORBIDDEN_SEGMENTS:
            return f"入れてはいけない場所（{segment}/）が入っています：{name}"
    if parts and parts[-1] in FORBIDDEN_FILES:
        return f"入れてはいけないファイルが入っています：{name}"
    return None


def _top_level_forbidden(name: str, platform: str) -> str | None:
    """ZIP の直下（Windows は CommandPilot/ の直下）にある、開発用の物。"""
    parts = _parts(name)
    index = 1 if platform == "windows" and parts[:1] == (rc.APP_NAME,) else 0
    if len(parts) > index and parts[index] in FORBIDDEN_TOP:
        return f"開発用の物が入っています：{name}"
    if platform == "windows" and len(parts) > index and index == 1 and parts[index].casefold() in UPDATE_RESERVED_TOP:
        return f"更新が触らない名前（settings・data・_update）が入っています：{name}"
    return None


def _has(names: set[str], wanted: str) -> bool:
    return wanted in names or any(n.startswith(wanted.rstrip("/") + "/") for n in names)


def check_names(names: list[str], platform: str, version: str | None = None) -> list[str]:
    """ZIP の中の名前の並びを確かめる。見つかった問題の文（日本語）の並びを返す（空なら合格）。"""
    problems: list[str] = []
    name_set = {n.rstrip("/") for n in names}
    app = rc.APP_NAME
    if platform == "mac":
        root = f"{app}.app"
        required_exe = [f"{root}/Contents/MacOS/{app}", f"{root}/Contents/MacOS/{rc.CLI_NAME}", f"{root}/Contents/Info.plist"]
        license_dir = ""
    elif platform == "windows":
        root = app
        required_exe = [f"{app}/{app}.exe", f"{app}/{rc.CLI_NAME}.exe", f"{app}/_internal"]
        license_dir = f"{app}/"
    else:
        raise ValueError(f"知らない OS です：{platform}")
    for name in sorted(name_set):
        message = _forbidden(name) or _top_level_forbidden(name, platform)
        if message is not None:
            problems.append(message)
    for wanted in required_exe:
        if not _has(name_set, wanted):
            problems.append(f"入っているはずのものが入っていません：{wanted}")
    for name in rc.LICENSE_FILES:
        if f"{license_dir}{name}" not in name_set:
            problems.append(f"入っているはずのライセンスの文書が ZIP の中にありません：{license_dir}{name}")
    for package, marker in (("pyte", "screens.py"), ("paramiko", "client.py")):
        if not any(PurePosixPath(n).name == marker and PurePosixPath(n).parent.name == package for n in name_set):
            problems.append(f"{package} の .py のファイルが別ファイルのまま入っていません（LGPL のライブラリは差し替えられる形で入れる）：{package}/{marker}")
    for icon in rc.RUNNING_ICON_FILES:  # REQ-76：動いている間に使うアイコン（ピクセル風の既定とキャラクター版）
        if not any(n.endswith(f"/{rc.ICON_PACKAGE_PATH}/{icon}") for n in name_set):
            problems.append(f"動いている間に使うアイコンのファイルが入っていません：{rc.ICON_PACKAGE_PATH}/{icon}")
    for guide in rc.GUIDE_FILES:  # REQ-99：使い方の説明（AI の欄の「使い方の質問」が読む）
        if not any(n.endswith(f"/{rc.GUIDE_PACKAGE_PATH}/{guide}") for n in name_set):
            problems.append(f"使い方の説明（guide）のファイルが入っていません：{rc.GUIDE_PACKAGE_PATH}/{guide}")
    for folder, is_native, what in REQUIRED_NATIVE:
        if not any(PurePosixPath(n).parent.name == folder and is_native(PurePosixPath(n).name) for n in name_set):
            problems.append(f"入っているはずの{what}が入っていません：{folder}/")
    return problems


def _icon_entry(platform: str, name: str) -> str:
    """配る物の中の、アイコンのファイルの名前（ZIP の中のパス）。Mac の .app のアイコンは Contents/Resources/ の直下、
    動いている間に使うアイコン（データ）は Mac が Contents/Resources/commandpilot/gui/icons/、Windows が CommandPilot/_internal/commandpilot/gui/icons/。"""
    if platform == "mac":
        return f"{rc.APP_NAME}.app/Contents/Resources/{name}"
    return f"{rc.APP_NAME}/_internal/{rc.ICON_PACKAGE_PATH}/{name}"


def check_icons(names: set[str], read, platform: str) -> list[str]:  # noqa: ANN001
    """配る物のアイコン（REQ-76）：ピクセル風の Business 版（Mac は .icns、Windows は .ico）の SHA-256 が期待の値と同じこと。
    ``read(name)`` は ZIP の中のファイルのバイトを返す。動いている間に使うアイコンのファイルが入っていることは ``check_names`` が見る。"""
    wanted = rc.APP_ICON_MAC if platform == "mac" else rc.APP_ICON_WINDOWS
    entry = _icon_entry(platform, wanted)
    if entry not in names:
        return [f"配る物のアイコン（ピクセル風）が入っていません：{entry}"]
    if rc.sha256_hex(read(entry)) != rc.ICON_SHA256[wanted]:
        return [f"配る物のアイコンが、ピクセル風（DesignSheet の Business 版）と違います：{entry}"]
    return []


def check_running_icons(names: set[str], read) -> list[str]:  # noqa: ANN001
    """動いている間に使うアイコン（REQ-95）の SHA-256 が、期待の値（release_common.RUNNING_ICON_SHA256）と同じこと。
    入っていないことは ``check_names`` が見るので、ここでは入っている物だけを照らす（Mac は Contents/Resources/ の下、Windows は _internal/ の下のどちらか）。"""
    problems: list[str] = []
    for name, expected in rc.RUNNING_ICON_SHA256.items():
        for entry in sorted(n for n in names if n.endswith(f"/{rc.ICON_PACKAGE_PATH}/{name}")):
            if rc.sha256_hex(read(entry)) != expected:
                problems.append(f"動いている間に使うアイコンが、期待のバイトと違います：{entry}")
    return problems


def check_plist(data: bytes, version: str) -> list[str]:
    """Mac の ``Info.plist`` の中身（bundle identifier・マイクの文・版・実行ファイルの名前）。"""
    problems: list[str] = []
    try:
        plist = plistlib.loads(data)
    except Exception as exc:  # plistlib は形が違うと様々な例外を出す
        return [f"Info.plist を読めません：{exc}"]
    expect = {
        "CFBundleIdentifier": rc.BUNDLE_IDENTIFIER,
        "NSMicrophoneUsageDescription": rc.MICROPHONE_USAGE_TEXT,
        "CFBundleShortVersionString": version,
        "CFBundleVersion": version,
        "CFBundleExecutable": rc.APP_NAME,
        "CFBundleIconFile": rc.APP_ICON_MAC,  # REQ-76：.app のファイルのアイコンは、いつもピクセル風
    }
    for key, value in expect.items():
        if plist.get(key) != value:
            problems.append(f"Info.plist の {key} が違います：{plist.get(key)!r}（正しくは {value!r}）")
    if plist.get("LSBackgroundOnly"):  # True だと、画面のアプリなのに Dock にもウィンドウにも出ない
        problems.append("Info.plist の LSBackgroundOnly が True です（画面が出ません）")
    return problems


def check_licenses_text(text: str) -> list[str]:
    """THIRD_PARTY_LICENSES.txt に、LGPL の2つのライブラリの全文が入っていること。"""
    problems: list[str] = []
    for package in ("pyte", "paramiko"):
        if package not in text:
            problems.append(f"THIRD_PARTY_LICENSES.txt に {package} がありません")
    if "GNU LESSER GENERAL PUBLIC LICENSE" not in text.upper():
        problems.append("THIRD_PARTY_LICENSES.txt に LGPL の全文がありません")
    return problems


def check_contents(names: list[str], read: Callable[[str], bytes], platform: str, version: str) -> list[str]:
    """配る物の中身の確かめ（ZIP と dmg で共通）。名前の並び・THIRD_PARTY_LICENSES.txt の中身・アイコン・Mac は Info.plist。

    ``names`` は配る物の中のパス（Mac は dmg の直下、Windows は ZIP の直下から）。``read(name)`` はそのファイルのバイトを返す。"""
    problems = check_names(names, platform, version)
    name_set = {n.rstrip("/") for n in names}
    license_name = f"{rc.APP_NAME}/THIRD_PARTY_LICENSES.txt" if platform == "windows" else "THIRD_PARTY_LICENSES.txt"
    if license_name in name_set:
        problems += check_licenses_text(read(license_name).decode("utf-8", errors="replace"))
    problems += check_icons(name_set, read, platform)
    problems += check_running_icons(name_set, read)
    if platform == "mac":
        plist_name = f"{rc.APP_NAME}.app/Contents/Info.plist"
        if plist_name in name_set:
            problems += check_plist(read(plist_name), version)
    return problems


def check_zip(path: Path, platform: str = "windows", version: str | None = None) -> list[str]:
    """Windows の ZIP を開いて確かめる。Mac の配る物は dmg なので、Mac を渡されたら「dmg です」を返す。"""
    if platform == "mac":
        return [MAC_IS_DMG]
    version = version or rc.read_version()
    if path.name != rc.asset_name(version, platform):
        return [f"ZIP の名前が決まりと違います：{path.name}（正しくは {rc.asset_name(version, platform)}）"]
    try:
        archive = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as exc:
        return [f"ZIP を開けません：{exc}"]
    with archive:
        return check_contents(archive.namelist(), archive.read, platform, version)


# dmg をつないだとき、macOS が自分で置くことがある物（配る物の中身ではない）
_VOLUME_NOISE: Final = (".fseventsd", ".Trashes", ".Spotlight-V100", ".DS_Store", ".VolumeIcon.icns", ".TemporaryItems")


def _tree_names(root: Path) -> list[str]:
    """フォルダの中のパスを、リンクをたどらずに全部並べる（フォルダ・ファイル・リンクのどれも。リンクの先のフォルダの中には入らない）。"""
    names: list[str] = []
    for current, dirs, files in os.walk(root, followlinks=False):
        base = Path(current).relative_to(root)
        for entry in (*dirs, *files):
            relative = base / entry
            if relative.parts[0] in _VOLUME_NOISE:
                continue
            names.append(relative.as_posix())
    return names


def _tree_reader(root: Path) -> Callable[[str], bytes]:
    resolved_root = root.resolve()

    def read(name: str) -> bytes:
        path = root / name
        # リンクを読むときは、先がフォルダの中に収まるときだけ（フォルダの外の物を読んで「入っている」と思わない）
        if not path.resolve().is_relative_to(resolved_root):
            raise OSError(f"リンクの先がフォルダの外です：{name}")
        return path.read_bytes()

    return read


def check_tree(root: Path, platform: str = "mac", version: str | None = None) -> list[str]:
    """フォルダ（つないだ dmg の中）を、リンクをたどらずに歩いて確かめる。名前・中身は ZIP と同じ決まり。"""
    version = version or rc.read_version()
    root = Path(root)
    if not root.is_dir():
        return [f"フォルダがありません：{root}"]
    try:
        return check_contents(_tree_names(root), _tree_reader(root), platform, version)
    except OSError as exc:
        return [f"配る物の中のファイルを読めません：{exc}"]


class MountError(RuntimeError):
    """dmg をつなげない・外せない。"""


def _hdiutil(args: list[str]) -> subprocess.CompletedProcess[str]:
    """``hdiutil`` を引数の一覧で呼ぶ（shell は使わない）。失敗しても例外にせず、結果を返す。"""
    try:
        return subprocess.run(["hdiutil", *args], check=False, capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MountError(f"hdiutil を動かせません：{type(exc).__name__}") from None


@contextlib.contextmanager
def mount_dmg(path: Path) -> Iterator[Path]:
    """dmg を読み取りだけでつなぎ（``hdiutil attach -readonly -nobrowse``）、つないだ場所を渡す。出るときは必ず外す。
    外れなければ ``-force`` でもう一度だけ外す。"""
    mountpoint = Path(tempfile.mkdtemp(prefix="commandpilot-dmg-"))
    attached = False
    try:
        done = _hdiutil(["attach", "-readonly", "-nobrowse", "-noautoopen", "-mountpoint", str(mountpoint), str(path)])
        if done.returncode != 0:
            raise MountError(f"dmg をつなげません（終了コード {done.returncode}）：{(done.stderr or done.stdout or '').strip()}")
        attached = True
        yield mountpoint
    finally:
        if attached:
            detached = _hdiutil(["detach", str(mountpoint)])
            if detached.returncode != 0:
                _hdiutil(["detach", "-force", str(mountpoint)])
        with contextlib.suppress(OSError):
            mountpoint.rmdir()


def check_dmg(path: Path, version: str | None = None, *,
              mount: Callable[[Path], AbstractContextManager[Path]] = mount_dmg) -> list[str]:
    """dmg をつないで中身を確かめる（名前が決まりと違えば、つながずに止める）。``mount`` はつなぐ処理（試験で差し替える）。"""
    version = version or rc.read_version()
    expected = rc.asset_name(version, "mac")
    if path.name != expected:
        return [f"dmg の名前が決まりと違います：{path.name}（正しくは {expected}）"]
    try:
        with mount(path) as folder:
            return check_tree(folder, "mac", version)
    except MountError as exc:
        return [str(exc)]


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or len(args) > 2:
        print("使い方：python packaging/check_dist.py <dmg か ZIP> [mac|windows]", file=sys.stderr)
        return 2
    path = Path(args[0])
    platform = args[1] if len(args) == 2 else ("mac" if path.suffix == ".dmg" else "windows")
    problems = check_dmg(path) if path.suffix == ".dmg" and platform == "mac" else check_zip(path, platform)
    for problem in problems:
        print(f"NG：{problem}", file=sys.stderr)
    if problems:
        print(f"配布物の確かめに通りません（{len(problems)} 件）：{path}", file=sys.stderr)
        return 1
    print(f"配布物の確かめに通りました：{path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
