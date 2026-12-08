"""キャラクターの素材と画面の静的な確かめ（REQ-76。ADR-0040）。窓は開かない。

- 素材：static/character の絵は全部、HTML か app.css から使われている・README の SHA-256 と同じ・app.css の url の先がある
- 絵は飾り：alt が空・最初は hidden・tabindex なし・場面の箱は aria-hidden
- 動く絵と止まった絵は組で、pilot.css と app.css に動きを減らす決まりがある。pilot.css は写し元と同じバイトのまま（直さない）
- アイコン：Business の3つの SHA-256 が期待の値と同じ・README の値と同じ・古いキャラクターのアイコンはもう無い・使わない絵は写していない
- 名前「ルディ」は gui/character.py の1か所だけ
"""

from __future__ import annotations

import hashlib
import re
import tomllib
from pathlib import Path

import pytest

from tests.packaging_support import load

ROOT = Path(__file__).resolve().parents[2]
GUI = ROOT / "src" / "commandpilot" / "gui"
STATIC = GUI / "static"
CHARACTER = STATIC / "character"
ICONS = GUI / "icons"
HTML = (STATIC / "index.html").read_text("utf-8")
APP_CSS = (STATIC / "app.css").read_text("utf-8")
PILOT_CSS = (STATIC / "pilot.css").read_text("utf-8")
rc = load("release_common.py", "release_common")

PICTURES = {"splash.png", "welcome.png", "progress_sheet.png", "progress.png", "success_motion.png", "success.png", "warning.png", "confirm.png",
            "CommandPilot_05_icon.png"}
ICON_FILES = {"CommandPilot_Business.icns", "CommandPilot_Business.ico", "CommandPilot_Business_1024.png", "CommandPilot_Character.ico",
              "CommandPilot_Character_1024.png", "CommandPilot_Character_Mac_1024.png"}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def readme_hashes(folder: Path) -> dict[str, str]:
    found = dict(re.findall(r"\|\s*`([^`]+)`\s*\|[^\n]*?\|\s*`([0-9a-f]{64})`\s*\|", (folder / "README.md").read_text("utf-8")))
    return found


def img_tags() -> list[str]:
    return re.findall(r"<img\b[^>]*>", HTML)


# ---- 素材 ----
def test_the_character_folder_has_exactly_the_pictures_in_use_and_a_readme():
    assert {path.name for path in CHARACTER.iterdir()} == PICTURES | {"README.md"}
    assert {path.name for path in ICONS.iterdir()} == ICON_FILES | {"README.md"}


def test_every_picture_is_used_from_the_html_or_app_css():
    used = set(re.findall(r'src="character/([^"]+)"', HTML)) | set(re.findall(r'url\(["\']?character/([^"\')]+)', APP_CSS))
    assert used == PICTURES, (PICTURES - used, used - PICTURES)


def test_every_url_in_app_css_and_every_src_in_the_html_points_to_a_file_that_exists():
    for name in re.findall(r'url\(["\']?character/([^"\')]+)', APP_CSS) + re.findall(r'src="character/([^"]+)"', HTML):
        assert (CHARACTER / name).is_file(), name


def test_the_readme_hashes_are_the_hashes_of_the_files():
    assert readme_hashes(CHARACTER) == {name: sha(CHARACTER / name) for name in PICTURES}
    assert readme_hashes(ICONS) == {name: sha(ICONS / name) for name in ICON_FILES}


def test_the_readmes_say_the_source_with_the_placeholder_not_a_personal_path():
    for folder in (CHARACTER, ICONS):
        text = (folder / "README.md").read_text("utf-8")
        assert "<利用者のフォルダー>/…/Pilot-DesignSheet/DesignSheet/CommandPilot/" in text
        assert "/Users/" not in text and "C:\\" not in text


def test_the_pixel_icons_are_the_expected_bytes():
    """配る物のアイコン（ピクセル風）：DesignSheet で測った値（計画の値）と同じ。"""
    assert {name: sha(ICONS / name) for name in rc.ICON_SHA256} == {
        "CommandPilot_Business.icns": "c6931712efd7426a0aedb7c9809b4af0382a95c86a63af6b4e9e75f0b9e10d55",
        "CommandPilot_Business.ico": "4ff09b861ece6f3bc3345a16ab904c577c2934bf4813f08146aa43f731db9f59",
        "CommandPilot_Business_1024.png": "dfb8a727496f5b8becfa50ebdc726ec7fdfab43d59ab7f525e17e83069ef1362",
    }


def test_the_old_character_icons_are_gone_and_nothing_still_names_them():
    for name in ("CommandPilot.ico", "CommandPilot_Mac_Icon.png", "CommandPilot_small.png"):
        assert not (ICONS / name).exists(), name
    for path in [*(ROOT / "src").rglob("*.py"), *(ROOT / "packaging").glob("*.py"), ROOT / "packaging" / "commandpilot.spec"]:
        text = path.read_text("utf-8")
        for name in ("CommandPilot_Mac_Icon", "CommandPilot_small", "CommandPilot.ico"):
            assert name not in text, (path, name)


def test_the_unused_pictures_were_not_copied():
    names = {path.name for path in CHARACTER.iterdir()}
    assert not any(name.startswith(("spinner", "help", "loading", "flying", "progress_motion")) for name in names)


# ---- 絵は飾り ----
def test_every_picture_is_decorative_hidden_at_first_and_not_focusable():
    tags = img_tags()
    assert len(tags) == 8  # 起動・顔・場面の6つ（welcome・progress の止まった絵・success の2つ・warning・confirm）
    for tag in tags:
        assert re.search(r'\balt=""', tag), tag  # 飾り（alt は空）
        assert "tabindex" not in tag and "onclick" not in tag and "role=" not in tag, tag
    assert 'id="ai-title-face"' in HTML and re.search(r'<img id="ai-title-face"[^>]*\bhidden\b', HTML)
    assert re.search(r'<div id="cp-splash"[^>]*\bhidden\b', HTML)
    box = re.search(r'<div id="ai-character"[^>]*>', HTML)
    assert box is not None and 'aria-hidden="true"' in box.group(0) and re.search(r"\bhidden\b", box.group(0))
    for scene in re.findall(r'<div data-scene="[a-z]+"[^>]*>', HTML):
        assert re.search(r"\bhidden\b", scene), scene


def test_the_scenes_in_the_html_are_the_ones_the_script_knows():
    scenes = set(re.findall(r'data-scene="([a-z]+)"', HTML))
    assert scenes == {"welcome", "progress", "success", "warning", "confirm"}
    script = (STATIC / "terminal.js").read_text("utf-8")
    aiscene = script[script.index("const aiScene = "):script.index("let aiSceneShown")]
    for scene in scenes:
        assert f"'{scene}'" in aiscene, scene


def test_the_moving_pictures_come_with_a_still_one_and_the_reduced_motion_rules_exist():
    for scene in ("progress", "success"):
        block = re.search(rf'<div data-scene="{scene}"[^>]*>(.*?)\n        </div>', HTML, re.S)
        assert block is not None
        body = block.group(1)
        assert "pilot-character--motion" in body and "pilot-character--still" in body, scene  # 組
    # pilot.css：動きを減らす設定では、動く絵を隠して止まった絵を見せる（pilot.css は直さない。写し元と同じ）
    assert re.search(r"@media \(prefers-reduced-motion: reduce\) \{\s*\.pilot-character--motion \{\s*display: none;\s*\}\s*"
                     r"\.pilot-character--still \{\s*display: block;", PILOT_CSS)
    assert re.search(r"\.pilot-character--still \{\s*display: none;", PILOT_CSS)
    # app.css：スプライトの動きも、動きを減らす設定では止める
    assert re.search(r"@media \(prefers-reduced-motion: reduce\) \{\s*#ai-char-progress-motion \{ animation: none; \}", APP_CSS)
    assert "steps(6)" in APP_CSS and "steps(4)" in APP_CSS  # 横6コマと縦4段を別々に進める


def test_the_sprite_sheet_has_6_by_4_frames_that_the_css_steps_through():
    data = (CHARACTER / "progress_sheet.png").read_bytes()
    width, height = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    assert (width, height) == (2304, 1024)
    frame_w, frame_h = width // 6, height // 4
    assert (frame_w, frame_h) == (384, 256)
    scale = 96 / frame_h  # 高さ 96px に縮める
    assert (round(width * scale), round(height * scale), round(frame_w * scale)) == (864, 384, 144)
    assert "0 0 / 864px 384px" in APP_CSS and "background-position-x: -864px" in APP_CSS and "background-position-y: -384px" in APP_CSS


def test_success_motion_is_an_apng_that_plays_once():
    data = (CHARACTER / "success_motion.png").read_bytes()
    assert b"acTL" in data  # アニメーション（APNG）
    plays = int.from_bytes(data[data.index(b"acTL") + 8:data.index(b"acTL") + 12], "big")
    assert plays == 1  # 1回だけ動く（だから場面に入るたびに要素を作り直す）


def test_pilot_css_has_the_character_rules_and_the_csp_allows_local_pictures():
    assert "img-src 'self' data:" in HTML  # file:// のページで、自分のフォルダの絵（'self'）が読める形（実際の読み込みは手での確認）
    assert ".pilot-splash" in PILOT_CSS and ".pilot-character" in PILOT_CSS


# ---- 名前は1か所 ----
def test_the_name_is_only_in_character_py_inside_the_source():
    holders = []
    for path in sorted((ROOT / "src" / "commandpilot").rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts and path.suffix in {".py", ".js", ".html", ".css", ".md", ".toml", ".json", ".txt", ".yaml", ".yml"}:
            if "ルディ" in path.read_text("utf-8", errors="ignore"):
                holders.append(path.relative_to(ROOT).as_posix())
    assert holders == ["src/commandpilot/gui/character.py"]


def test_the_visible_ai_pane_wording_is_ai_assistant_and_not_ai_investigation():
    for text in (HTML,):
        assert 'aria-label="AI 調査"' not in text and ">AI 調査<" not in text
    assert 'aria-label="AI アシスタント"' in HTML and 'id="ai-title" class="cp-section-title">AI アシスタント<' in HTML


def test_the_character_setting_check_is_in_the_display_tab():
    block = re.search(r'id="settings-panel-display".*?id="settings-panel-connect"', HTML, re.S)
    assert block is not None and 'id="display-character"' in block.group(0) and 'id="display-character-label"' in block.group(0)
    assert "ルディ" not in HTML  # 札の文字の名前は JS が入れる（Python の1か所から届く）


def test_the_config_toml_template_in_the_docs_is_not_needed_but_the_default_config_has_the_gui_table(tmp_path: Path):
    from commandpilot.settings.config import Config, render_config

    parsed = tomllib.loads(render_config(Config()))
    assert parsed["gui"] == {"character": False, "auto_update_check": False}
