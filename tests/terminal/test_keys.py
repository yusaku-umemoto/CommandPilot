"""キーの判断（REQ-27。terminal/keys.py）：Ctrl+C・Ctrl+V・右クリック・選んだとき。設定の値の全部の組み合わせで、判断の表のとおりになること。"""

from __future__ import annotations

import itertools

import pytest

from commandpilot.terminal import keys
from commandpilot.terminal.keys import (
    ACTION_COPY,
    ACTION_NONE,
    ACTION_PASTE,
    ACTION_SEND,
    KEY_CTRL_C,
    KEY_CTRL_V,
    KEY_RIGHT_CLICK,
    KEY_SELECTION,
    decide,
)

BOOLS = (True, False)
CTRL_V_VALUES = ("paste", "send")


def expected(key: str, selected: bool, ctrl_v: str, copy_on_select: bool, right_click_paste: bool) -> str:
    """判断の表（keys.py の説明）を、実装とは別の書き方で写したもの。"""
    if key == KEY_CTRL_C:
        return ACTION_COPY if selected else ACTION_SEND
    if key == KEY_CTRL_V:
        return {"paste": ACTION_PASTE, "send": ACTION_SEND}[ctrl_v]
    if key == KEY_RIGHT_CLICK:
        return {True: ACTION_PASTE, False: ACTION_NONE}[right_click_paste]
    assert key == KEY_SELECTION
    return ACTION_COPY if (copy_on_select and selected) else ACTION_NONE


@pytest.mark.parametrize("key, selected, ctrl_v, copy_on_select, right_click_paste",
                         list(itertools.product(keys.KEYS, BOOLS, CTRL_V_VALUES, BOOLS, BOOLS)))
def test_every_combination_follows_the_table(key, selected, ctrl_v, copy_on_select, right_click_paste):
    assert decide(key, selected=selected, ctrl_v=ctrl_v, copy_on_select=copy_on_select,
                  right_click_paste=right_click_paste) == expected(key, selected, ctrl_v, copy_on_select, right_click_paste)


def test_the_defaults_are_paste_copy_on_select_and_right_click_paste():
    assert decide(KEY_CTRL_V, selected=False) == ACTION_PASTE
    assert decide(KEY_SELECTION, selected=True) == ACTION_COPY
    assert decide(KEY_RIGHT_CLICK, selected=False) == ACTION_PASTE


def test_ctrl_c_copies_when_selected_and_sends_when_not_whatever_the_other_settings_are():
    for ctrl_v, copy_on_select, right_click_paste in itertools.product(CTRL_V_VALUES, BOOLS, BOOLS):
        options = dict(ctrl_v=ctrl_v, copy_on_select=copy_on_select, right_click_paste=right_click_paste)
        assert decide(KEY_CTRL_C, selected=True, **options) == ACTION_COPY
        assert decide(KEY_CTRL_C, selected=False, **options) == ACTION_SEND


def test_selecting_nothing_is_never_a_copy():
    assert decide(KEY_SELECTION, selected=False) == ACTION_NONE
    assert decide(KEY_SELECTION, selected=False, copy_on_select=False) == ACTION_NONE


def test_the_characters_sent_to_the_device_are_ctrl_c_and_ctrl_v():
    assert keys.CTRL_C_CHAR == "\x03" and keys.CTRL_V_CHAR == "\x16"


@pytest.mark.parametrize("key", ["", "ctrl_x", "CTRL_C", "copy", None, 3])
def test_an_unknown_key_is_an_error(key):
    with pytest.raises(ValueError):
        decide(key, selected=True)  # type: ignore[arg-type]


@pytest.mark.parametrize("ctrl_v", ["", "copy", "PASTE", None])
def test_an_unknown_ctrl_v_value_is_an_error(ctrl_v):
    with pytest.raises(ValueError):
        decide(KEY_CTRL_V, selected=False, ctrl_v=ctrl_v)  # type: ignore[arg-type]
