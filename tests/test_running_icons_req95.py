"""REQ-95 件42：Mac の Dock のアイコンを、.app の .icns と同じ余白と角丸にする。

- Mac で使う2つの画像（ピクセル風の .icns・キャラクター版の新しい png）が、1024 で、四隅が透明で、絵が余白（100〜924）の内側にある
- 新しい png は、作り方の道具（packaging/mac_running_icon.py）でもう一度作った物と透明度が同じ（付帯情報なし）
- Windows の .ico と元の画像は変わっていない
- 動いている間に使うアイコンの SHA-256 の表を、作る前の確かめ（build.py）と配る物の中の確かめ（check_dist.py）が照らす
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from PIL import Image

from commandpilot.gui import app_icon
from tests.packaging_support import ROOT, load

rc = load("release_common.py", "release_common")
build = load("build.py")
check_dist = load("check_dist.py")
tool = load("mac_running_icon.py")

ICONS = ROOT / "src" / "commandpilot" / "gui" / "icons"
MAC_PNG = ICONS / "CommandPilot_Character_Mac_1024.png"
MAC_ICNS = ICONS / "CommandPilot_Business.icns"
SOURCE_PNG = ICONS / "CommandPilot_Character_1024.png"


def _alpha(path: Path) -> Image.Image:
    with Image.open(path) as image:
        image.load()
        return image.convert("RGBA").getchannel("A")


MAC_IMAGES = [pytest.param(MAC_ICNS, id="pixel-icns"), pytest.param(MAC_PNG, id="character-png")]


@pytest.mark.parametrize("path", MAC_IMAGES)
def test_the_mac_images_are_1024_with_transparent_corners_and_the_picture_inside_the_margin(path: Path) -> None:
    with Image.open(path) as image:
        image.load()
        assert image.size == (1024, 1024)
        assert "A" in image.convert("RGBA").getbands() and image.mode == "RGBA"
    alpha = _alpha(path)
    for corner in ((0, 0), (1023, 0), (0, 1023), (1023, 1023)):
        assert alpha.getpixel(corner) == 0, corner
    # 余白（0〜99・924〜1023）は完全に透明で、絵は 100〜924 の内側
    left, top, right, bottom = alpha.getbbox()
    assert (left, top, right, bottom) == (100, 100, 924, 924)
    # 角丸：絵の四角の角（100,100 など）はまだ透明で、辺の真ん中は不透明
    for corner in ((100, 100), (923, 100), (100, 923), (923, 923)):
        assert alpha.getpixel(corner) == 0, corner
    for edge in ((100, 512), (923, 512), (512, 100), (512, 923)):
        assert alpha.getpixel(edge) == 255, edge
    assert alpha.getpixel((512, 512)) == 255


def test_the_new_png_has_the_same_shape_as_the_icns_and_no_metadata() -> None:
    assert _alpha(MAC_PNG).tobytes() == _alpha(MAC_ICNS).tobytes()  # 型は .icns の透明度そのもの
    with Image.open(MAC_PNG) as image:
        assert image.format == "PNG" and image.info == {}  # ICC・テキスト・EXIF などの付帯情報は入れない


def test_the_new_png_is_the_same_as_one_made_again_by_the_tool(tmp_path: Path) -> None:
    again = tool.build(SOURCE_PNG, MAC_ICNS)
    assert again.getchannel("A").tobytes() == _alpha(MAC_PNG).tobytes()
    # 絵も、縮めて置いたところは同じ（透明でない画素の色が一致する）
    with Image.open(MAC_PNG) as saved:
        saved.load()
        inside = (300, 300, 700, 700)
        assert saved.convert("RGB").crop(inside).tobytes() == again.convert("RGB").crop(inside).tobytes()
    # 道具で書き出すと、同じ透明度の PNG になる（付帯情報なし）
    out = tmp_path / "out.png"
    tool.write(again, out)
    assert _alpha(out).tobytes() == _alpha(MAC_PNG).tobytes()
    with Image.open(out) as image:
        assert image.info == {}


def test_the_tool_main_writes_the_png_into_the_folder_and_leaves_the_sources_alone(tmp_path: Path) -> None:
    for name in (tool.SOURCE_NAME, tool.SHAPE_NAME):
        shutil.copy2(ICONS / name, tmp_path / name)
    before = {name: (tmp_path / name).read_bytes() for name in (tool.SOURCE_NAME, tool.SHAPE_NAME)}
    assert tool.main([str(tmp_path)]) == 0
    assert (tmp_path / tool.OUTPUT_NAME).is_file()
    assert {name: (tmp_path / name).read_bytes() for name in before} == before  # 元の画像と .icns は書き換えない


def test_the_tool_refuses_images_that_are_not_1024(tmp_path: Path) -> None:
    Image.new("RGB", (512, 512)).save(tmp_path / "small.png")
    with pytest.raises(ValueError, match="1024"):
        tool.build(tmp_path / "small.png", MAC_ICNS)


def test_windows_keeps_the_ico_and_the_original_pictures_are_unchanged() -> None:
    assert app_icon.icon_name(False, "win32") == "CommandPilot_Business.ico"
    assert app_icon.icon_name(True, "win32") == "CommandPilot_Character.ico"
    assert rc.sha256_hex((ICONS / "CommandPilot_Business.ico").read_bytes()) == "4ff09b861ece6f3bc3345a16ab904c577c2934bf4813f08146aa43f731db9f59"
    assert rc.sha256_hex((ICONS / "CommandPilot_Character.ico").read_bytes()) == "6b57ca92663b5af1d90a592bce9ed6033260913078c84840a0b8d94aec0e8024"
    assert rc.sha256_hex(SOURCE_PNG.read_bytes()) == "fc9133da21e32f095cfb440d0227ea551993aeea3c76cc4e78a6952182776a14"  # 元の画像（四角のまま）
    with Image.open(SOURCE_PNG) as image:
        assert image.mode == "RGB"  # 四角のまま（透明なところが無い）


def test_the_icons_the_mac_uses_are_the_files_in_the_running_icon_list() -> None:
    for character in (False, True):
        assert app_icon.icon_name(character, "darwin") in rc.RUNNING_ICON_FILES


# ---- 動いている間に使うアイコンの SHA-256 の表 ----


def test_the_running_icon_table_covers_every_running_icon_and_matches_the_repository() -> None:
    assert set(rc.RUNNING_ICON_SHA256) == set(rc.RUNNING_ICON_FILES)
    for name, expected in rc.RUNNING_ICON_SHA256.items():
        assert rc.sha256_hex((ICONS / name).read_bytes()) == expected, name
    # 配る物のアイコンの表は変えない（Business の3つのまま）。動いている間の表の Business は同じ値
    assert set(rc.ICON_SHA256) == {rc.APP_ICON_MAC, rc.APP_ICON_WINDOWS, rc.APP_ICON_PNG}
    for name, expected in rc.ICON_SHA256.items():
        assert rc.RUNNING_ICON_SHA256[name] == expected
    # アイコンの部品が選ぶ全部のファイルが、表に入っている
    for platform in ("darwin", "win32", "linux"):
        for character in (False, True):
            assert app_icon.icon_name(character, platform) in rc.RUNNING_ICON_SHA256


def test_the_readme_table_names_every_icon_with_its_hash() -> None:
    import re

    text = (ICONS / "README.md").read_text("utf-8")
    found = dict(re.findall(r"\|\s*`([^`]+)`\s*\|[^\n]*?\|\s*`([0-9a-f]{64})`\s*\|", text))
    assert found == dict(rc.RUNNING_ICON_SHA256)
    assert "/Users/" not in text


def _folder(tmp_path: Path) -> Path:
    folder = tmp_path / "icons"
    folder.mkdir()
    for name in rc.RUNNING_ICON_SHA256:
        shutil.copy2(ICONS / name, folder / name)
    for name in rc.ICON_SHA256:
        shutil.copy2(ICONS / name, folder / name)
    return folder


def test_the_build_check_passes_for_the_repository_icons(tmp_path: Path) -> None:
    build.check_app_icons()
    build.check_app_icons(_folder(tmp_path))


@pytest.mark.parametrize("name", [n for n in rc.RUNNING_ICON_SHA256 if n not in rc.ICON_SHA256])
def test_the_build_check_stops_for_a_missing_or_changed_running_icon(tmp_path: Path, name: str) -> None:
    folder = _folder(tmp_path)
    (folder / name).write_bytes(b"other bytes")
    with pytest.raises(build.BuildError, match="動いている間に使うアイコン") as caught:
        build.check_app_icons(folder)
    assert name in str(caught.value)
    (folder / name).unlink()
    with pytest.raises(build.BuildError, match="動いている間に使うアイコン") as caught:
        build.check_app_icons(folder)
    assert name in str(caught.value)


def _names(platform: str, prefix_changes: dict[str, bytes] | None = None) -> tuple[set[str], dict[str, bytes]]:
    base = (f"{rc.APP_NAME}.app/Contents/Resources/{rc.ICON_PACKAGE_PATH}" if platform == "mac"
            else f"{rc.APP_NAME}/_internal/{rc.ICON_PACKAGE_PATH}")
    files = {f"{base}/{name}": (ICONS / name).read_bytes() for name in rc.RUNNING_ICON_FILES}
    files.update(prefix_changes or {})
    return set(files), files


@pytest.mark.parametrize("platform", ["mac", "windows"])
def test_the_dist_check_passes_for_the_real_icons_and_stops_for_changed_bytes(platform: str) -> None:
    names, files = _names(platform)
    assert check_dist.check_running_icons(names, files.__getitem__) == []
    for name in rc.RUNNING_ICON_FILES:
        entry = next(n for n in names if n.endswith(f"/{name}"))
        changed = {**files, entry: b"changed"}
        problems = check_dist.check_running_icons(names, changed.__getitem__)
        assert len(problems) == 1 and entry in problems[0] and "期待のバイト" in problems[0], problems


def test_the_dist_check_ignores_icons_that_are_not_there_because_the_names_check_reports_them() -> None:
    names, files = _names("mac")
    entry = next(n for n in names if n.endswith(rc.RUNNING_ICON_CHARACTER_MAC))
    names.discard(entry)
    assert check_dist.check_running_icons(names, files.__getitem__) == []
    assert any(rc.RUNNING_ICON_CHARACTER_MAC in p for p in check_dist.check_names(sorted(names), "mac", rc.read_version()))
