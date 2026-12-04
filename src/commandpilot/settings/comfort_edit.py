"""使い勝手の設定（表示とキー・接続・端末ログ・機器一覧の幅）を config.toml へ保存する（REQ-34）。画面（gui/bridge.py の ``comfort_save``・
``comfort_extra_save``）と CLI（``config set``）が、同じこの口を呼ぶ。

- 渡された欄だけを確かめ、config.toml のその欄だけを書き換える（安全の欄は、ファイルにある値のまま。ファイル全体を書き直すので、手で書いたコメントは消える）
- 保護された設定ではないので、監査ログには書かない（TTY の確認も要らない）。config.toml を書く鍵（``CONFIG_FILE_LOCK``）の中で書く
- CLI は値を文字で渡す。``from_text`` が欄の型（真偽・整数・列挙・文字）に直す（確かめは画面と同じ ``parse_*`` が行う）
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from commandpilot.settings.config import (
    CONFIG_FILE_LOCK,
    DISPLAY_KEY_FIELDS,
    COMFORT_EXTRA_FIELDS,
    GUI_FIELDS,
    VOICE_FIELDS,
    Comfort,
    Config,
    ConfigError,
    Gui,
    parse_comfort_fields,
    parse_display_keys,
    parse_voice_fields,
    save_comfort_fields,
    save_display_keys,
    save_voice_fields,
)

# 使い勝手の欄の型（CLI の文字を直すとき）
_BOOL_FIELDS: Final = frozenset({
    "copy_on_select", "right_click_paste", "paste_confirm", "default_legacy_ssh", "close_tab_on_disconnect",
    "resize_notice_after_connect", "terminal_log_timestamp", "terminal_log_omit_pager", "terminal_log_plain",
    "voice_enabled", "voice_llm_correct", "prompt_color_enabled",  # REQ-82 件33
    *GUI_FIELDS,  # character（REQ-76。[gui]）
})
_INT_FIELDS: Final = frozenset({"font_size", "devices_pane_width", "scrollback_lines", "paste_line_delay_ms", "paste_char_delay_ms"})
_TRUE: Final = frozenset({"true", "on", "yes", "1"})
_FALSE: Final = frozenset({"false", "off", "no", "0"})

# 保存できる欄の全部（画面の「表示とキー」と、「接続」「端末ログ」「機器一覧の幅」と、「音声入力」タブ。REQ-59。REQ-81 で AI タブから移した）
EDITABLE_FIELDS: Final = (*DISPLAY_KEY_FIELDS, *COMFORT_EXTRA_FIELDS, *VOICE_FIELDS)
# 上に、[gui] の欄（REQ-76。キャラクター）を足した、書ける欄の全部。EDITABLE_FIELDS の形は変えない（今の試験が一覧の形を確かめている）。保存は表示とキーの口で書く
WRITABLE_FIELDS: Final = (*EDITABLE_FIELDS, *GUI_FIELDS)


class ComfortEditError(Exception):
    """保存できない。``code`` は理由の種類（invalid_input・settings_error・config_error・write_error）。"""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


def from_text(name: str, text: str) -> Any:
    """CLI の文字を、欄の型の値にする。知らない欄・読めない文字は ``ComfortEditError``（invalid_input）。中身の確かめは保存のときの ``parse_*``。"""
    if name not in WRITABLE_FIELDS:
        raise ComfortEditError("invalid_input", f"{name} は知らない項目です（使えるのは {'・'.join(WRITABLE_FIELDS)}）")
    if name in _BOOL_FIELDS:
        folded = text.strip().lower()
        if folded in _TRUE:
            return True
        if folded in _FALSE:
            return False
        raise ComfortEditError("invalid_input", f"{name} は true か false（on・off も使えます）で渡してください")
    if name in _INT_FIELDS:
        try:
            return int(text.strip())
        except ValueError:
            raise ComfortEditError("invalid_input", f"{name} は整数で渡してください") from None
    return text


def comfort_fields(comfort: Comfort) -> dict[str, Any]:
    """保存できる欄の今の値（列挙は文字の値）。``config show`` が出す。"""
    result: dict[str, Any] = {}
    for name in EDITABLE_FIELDS:
        value = getattr(comfort, name)
        result[name] = getattr(value, "value", value)
    return result


def gui_fields(gui: Gui) -> dict[str, Any]:
    """``[gui]`` の欄の今の値（REQ-76）。``config show`` が出す。"""
    return {name: getattr(gui, name) for name in GUI_FIELDS}


def _check(config_file: Path | None, values: object) -> Path:
    if not isinstance(values, dict):
        raise ComfortEditError("invalid_input", "入力が読めません")
    if config_file is None:
        raise ComfortEditError("settings_error", "設定ファイルの場所が決まっていません")
    return config_file


def _save(config_file: Path, parsed: Mapping[str, Any], save) -> Config:  # noqa: ANN001
    with CONFIG_FILE_LOCK:  # 保護された設定の書き込みと同じ鍵で、順番に書く
        try:
            return save(config_file, parsed)
        except ConfigError as exc:
            raise ComfortEditError("config_error", f"設定ファイルを読めないので保存できません：{exc}") from None
        except OSError as exc:
            raise ComfortEditError("write_error", f"設定ファイルを書けませんでした（{exc.strerror or type(exc).__name__}）") from None


def save_display(config_file: Path | None, values: object) -> tuple[Config, dict[str, Any]]:
    """「表示とキー」の欄を保存する。（保存した Config, 確かめた値）を返す。誤りは ``ComfortEditError``（何も書かない）。"""
    path = _check(config_file, values)
    try:
        parsed = parse_display_keys(values)  # type: ignore[arg-type]
    except ConfigError as exc:
        raise ComfortEditError("invalid_input", str(exc)) from None
    if not parsed:
        raise ComfortEditError("invalid_input", "保存する欄がありません")
    return _save(path, parsed, save_display_keys), parsed


def save_extra(config_file: Path | None, values: object) -> tuple[Config, dict[str, Any]]:
    """「接続」「端末ログ」と機器一覧の幅の欄を保存する。（保存した Config, 確かめた値）を返す。誤りは ``ComfortEditError``（何も書かない）。"""
    path = _check(config_file, values)
    try:
        parsed = parse_comfort_fields(values)  # type: ignore[arg-type]
    except ConfigError as exc:
        raise ComfortEditError("invalid_input", str(exc)) from None
    if not parsed:
        raise ComfortEditError("invalid_input", "保存する欄がありません")
    return _save(path, parsed, save_comfort_fields), parsed


def save_voice(config_file: Path | None, values: object) -> tuple[Config, dict[str, Any]]:
    """「音声入力」タブの欄（REQ-59）を保存する。（保存した Config, 確かめた値）を返す。誤りは ``ComfortEditError``（何も書かない）。"""
    path = _check(config_file, values)
    try:
        parsed = parse_voice_fields(values)  # type: ignore[arg-type]
    except ConfigError as exc:
        raise ComfortEditError("invalid_input", str(exc)) from None
    if not parsed:
        raise ComfortEditError("invalid_input", "保存する欄がありません")
    return _save(path, parsed, save_voice_fields), parsed


def save_fields(config_file: Path | None, values: Mapping[str, Any]) -> tuple[Config, dict[str, Any]]:
    """欄の名前から、表示とキーか、接続・端末ログ・幅か、音声入力かを選んで保存する（CLI の ``config set``）。"""
    unknown = [name for name in values if name not in WRITABLE_FIELDS]
    if unknown:
        raise ComfortEditError("invalid_input", f"{unknown[0]} は知らない項目です")
    if all(name in (*DISPLAY_KEY_FIELDS, *GUI_FIELDS) for name in values):
        return save_display(config_file, dict(values))
    if all(name in VOICE_FIELDS for name in values):
        return save_voice(config_file, dict(values))
    return save_extra(config_file, dict(values))
