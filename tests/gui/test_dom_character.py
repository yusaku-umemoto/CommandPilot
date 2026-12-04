"""キャラクター（REQ-76。ADR-0040）の画面の動きを、窓を開かずに確かめる。本物の terminal.js・index.html を node の簡易の DOM
（tests/gui/dom_harness.js）で動かす。ブラウザの本物の描き方（動く絵・動きを減らす設定）は、窓を開くテストと持ち主の手での確認が見る。

- オフ：絵の要素がどれも見えず、起動の絵も出ない・見出しは「AI アシスタント：sw1」・保存の結果（オン）でその場に出てオフに戻すと消える
- オン：起動の絵が出て、押すと消える・見出しは「ルディで調査：sw1」・場面は welcome → progress → confirm → warning（引き継ぎ）→ success → warning（失敗）
- 起動の絵：1.2 秒で消える・キーで消えるがキーは止めない

見張りの確かめ：オフのとき場面を空にする行・顔を隠す行・起動の絵のキーの捕まえ方を壊した terminal.js では、シナリオの確かめで落ちる。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.gui.test_dom_behavior import assert_scenario_check_fails, run_scenario


def test_when_off_no_picture_is_visible_and_the_title_is_ai_assistant_and_it_turns_on_and_off_on_the_spot():
    assert run_scenario("character_off") == {"off": True, "states": True, "on": True, "backOff": True}


def test_when_on_the_splash_the_title_and_each_scene_show_and_it_turns_off_on_the_spot():
    assert run_scenario("character") == {
        "splashShown": True, "splashClick": True, "title": True, "welcome": True, "progress": True, "confirm": True, "handover": True,
        "success": True, "failed": True, "successAgain": True, "decorative": True, "off": True}


def test_a_key_closes_the_splash_but_is_not_stopped():
    assert run_scenario("character_key") == {"key": True}


def test_the_splash_closes_by_itself_after_a_moment():
    assert run_scenario("character_timer") == {"timer": True}


# ---- 見張りの確かめ（壊した terminal.js で落ちる） ----
def test_showing_a_scene_even_when_off_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("character_off", tmp_path, "    if (display.character !== true) return '';\n", "")


def test_showing_the_face_even_when_off_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("character_off", tmp_path, "$('ai-title-face').hidden = !characterOn;", "$('ai-title-face').hidden = false;")


def test_the_title_that_ignores_the_setting_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("character", tmp_path, "const headTitle = characterOn ? `${display.character_name || 'キャラクター'}で調査` : 'AI アシスタント';",
                                "const headTitle = 'AI アシスタント';")


def test_not_restarting_the_moving_picture_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("character", tmp_path, "if (shown && scene === 'success' && aiSceneShown !== 'success') restartAnimatedPicture(picture);", "")


def test_stopping_the_key_that_closes_the_splash_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("character_key", tmp_path, "document.addEventListener('keydown', hide, true);   // 捕まえるが、止めない（stopPropagation・preventDefault を呼ばない）",
                                "document.addEventListener('keydown', event => { event.preventDefault(); hide(); }, true);")


def test_a_splash_that_never_closes_by_itself_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("character_timer", tmp_path, "timer = setTimeout(hide, SPLASH_MS);", "")
