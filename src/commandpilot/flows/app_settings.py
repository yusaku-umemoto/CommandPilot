"""AI の欄から頼む、登録コマンド・表示・接続とログの既定値の変更の「案」と「確かめ」（REQ-99。ADR-0046 決定1・2（区分 C）・4・6）。画面を知らない流れの層。
表を出して行うのは ``gui/app_settings.py``、ここは「何を、どう変えるか」を決めて確かめるところ（何も書かない）。

- **案を作る**（``build_plan``）：AI が返した値を、**利用者が依頼の文に書いた文字**と照らして確かめる（ADR-0046 決定1）。
  - 登録コマンドの中身（body）は、依頼の文に書かれた文字そのまま（1行は、ひとまとまりで同じ文字。複数行は、依頼の文の続いた行と行ごとに同じ）。外れたら使わない（表も出さない）。
    保存する中身は、依頼の文から取る（AI の綴りの違いを持ち込まない）。名前・説明は AI が付けてよい（画面と同じ確かめを通す）
  - 送り方（prompt・wait・continuous）と待つ秒数は、依頼の文に対応する言葉・同じ数があるときだけ使う（無ければ、画面の初めの値）
  - フォントは今の選べるフォントの一覧と比べる（当たらなければ使わず、一覧から人が選ぶ）。文字の大きさは 8〜48。配色は dark・light。接続の既定値は文字コード・改行・バックスペースだけ
  - ログのファイル名の形式は AI が案を作ってよい（画面と同じ確かめ）。保存先は、依頼の文に書かれた道そのまま
  - 画面と同じ確かめ（``check_command``・``parse_display_keys``・``parse_comfort_fields``）を通す。外れた値は使わず、理由を出す。使える値が1つも無ければ、表を出さずに理由を出して終わる
- **確かめ**（``evaluate``）：今の設定（``SettingsState``。config.toml・登録コマンドを読み直した写し）に当てて、行ごとに「今の値 → 新しい値」と、行えない理由を出す。選んだ行だけを、保存する1回の
  直し（``SaveStep``）にする。何も書かない。設定の変更は戻さない（ADR-0046 決定2：1回戻すは機器一覧の変更だけ）
- **確かめた時点の写し**（``snapshot_of``）：表を出したときと、［実行］の直前で、関わる設定の値（登録コマンドは全部の置き場所の一覧）が同じかを見る

LLM へ送るのは、見分けの部品に渡す依頼の文・タブ・機器・フォルダの一覧だけ（登録コマンドの一覧・フォントの一覧・設定の値は送らない）。この層は LLM を呼ばない。
"""

from __future__ import annotations

import difflib
import os
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from commandpilot.flows import app_action as app_flow
from commandpilot.flows import device_edit as de
from commandpilot.parts import app_ops
from commandpilot.parts.app_ops import AppAction
from commandpilot.settings.config import ConfigError, check_font_size, parse_comfort_fields, parse_display_keys
from commandpilot.settings.registered import editing as commands_editing
from commandpilot.settings.registered import model as registered
from commandpilot.settings.registered.model import CommandError, RegisteredCommand

PathT = tuple[str, ...]

TEXT_BODY_NOT_IN_REQUEST: Final = "「{value}」は依頼の文にありません。送る中身は依頼の文に書いてください"
TEXT_DIRECTORY_NOT_IN_REQUEST: Final = "「{value}」は依頼の文にありません。保存先は依頼の文に書いてください"
TEXT_FONT_NOT_LISTED: Final = "一覧に無いフォント名です。一覧から選んでください"
TEXT_NO_FONT_LIST: Final = "選べるフォントの一覧を読めないため、フォントは変えられません"
TEXT_PICK_PLACE: Final = "置き場所を選んでください"
TEXT_PICK_FONT: Final = "フォントを選んでください"
TEXT_PICK_COMMAND: Final = "編集する登録コマンドを1つ選んでください"
TEXT_NO_COMMAND: Final = "登録コマンド「{name}」が見つかりませんでした。何も行っていません"
TEXT_NO_CHANGE: Final = "変える値が1つもありません。何も行っていません"
TEXT_NO_PLACES: Final = "登録コマンドの一覧を読めないため、行いません。何も変更していません"
TEXT_NO_STATE: Final = "今の設定を読めないため、行いません。何も変更していません"
TEXT_NOT_THERE_FOLDER: Final = "フォルダ「{name}」が機器一覧に見つかりませんでした。置き場所を選んでください"
TEXT_FOLDER_AMBIGUOUS: Final = "フォルダ「{name}」に当たるフォルダが複数あります。置き場所を選んでください"
TEXT_PICK_ONE: Final = "1つだけ選んでください"
TEXT_BAD_ROWS: Final = "行えない行が選ばれています"
TEXT_UNCHANGED: Final = de.TEXT_UNCHANGED
TEXT_DEFAULT_MODE_NOTE: Final = "送り方・待つ秒数は依頼の文に書かれていないため、画面の初めの値（1行ずつ送信（プロンプトの表示を待つ））にしました"
TEXT_NEXT_CONNECTION: Final = "次の新しい機器・次の接続から効きます（今開いている接続は変わりません）"
TEXT_NEXT_LOG: Final = "次の接続から効きます（今開いている接続のログは変わりません）"
TEXT_NO_DIRECTORY: Final = "今は無いフォルダです（画面と同じく、そのまま保存します）"
TEXT_DEFAULT_FONT: Final = "（OS の既定）"
TEXT_DEFAULT_DIRECTORY: Final = "（既定の場所）"

KIND_COMMANDS: Final = "commands"
KIND_DISPLAY: Final = "display"
KIND_EXTRA: Final = "extra"

SCHEME_LABELS: Final = {"dark": "暗い（dark）", "light": "明るい（light）"}
FIELD_LABELS: Final = {
    "font_family": "フォント", "font_size": "文字の大きさ", "color_scheme": "配色",
    "default_encoding": "文字コード", "default_enter": "改行（Enter）", "default_backspace": "バックスペース",
    "terminal_log_name_format": "ログのファイル名の形式", "terminal_log_dir": "ログの保存先",
}
# AppAction の欄 → config.toml の欄
DISPLAY_FIELDS: Final = {app_ops.FIELD_FONT_FAMILY: "font_family", app_ops.FIELD_FONT_SIZE: "font_size", app_ops.FIELD_COLOR_SCHEME: "color_scheme"}
CONNECT_FIELDS: Final = {app_ops.FIELD_ENCODING: "default_encoding", app_ops.FIELD_ENTER: "default_enter", app_ops.FIELD_BACKSPACE: "default_backspace"}
LOG_FIELDS: Final = {app_ops.FIELD_NAME_FORMAT: "terminal_log_name_format", app_ops.FIELD_DIRECTORY: "terminal_log_dir"}
SETTING_FIELDS_OF_OP: Final = {app_ops.SET_DISPLAY: DISPLAY_FIELDS, app_ops.SET_CONNECT_DEFAULTS: CONNECT_FIELDS, app_ops.SET_LOG_DEFAULTS: LOG_FIELDS}

RUN_LABELS: Final = {
    app_ops.ADD_COMMAND: "登録コマンドを追加",
    app_ops.EDIT_COMMAND: "登録コマンドを編集",
    app_ops.SET_DISPLAY: "表示を変更",
    app_ops.SET_CONNECT_DEFAULTS: "接続の既定値を変更",
    app_ops.SET_LOG_DEFAULTS: "ログの既定を変更",
}
TITLES: Final = {
    app_ops.ADD_COMMAND: "登録コマンドの追加の確認",
    app_ops.EDIT_COMMAND: "登録コマンドの編集の確認",
    app_ops.SET_DISPLAY: "表示の変更の確認",
    app_ops.SET_CONNECT_DEFAULTS: "接続の既定値の変更の確認",
    app_ops.SET_LOG_DEFAULTS: "端末ログの既定の変更の確認",
}

WAIT_WORDS: Final = ("秒", "待")
CONTINUOUS_WORDS: Final = ("連続", "まとめて送", "続けて送")
PROMPT_WORDS: Final = ("プロンプト", "1行ずつ")
MODE_WORDS: Final = {registered.MODE_WAIT: WAIT_WORDS, registered.MODE_CONTINUOUS: CONTINUOUS_WORDS, registered.MODE_PROMPT: PROMPT_WORDS}
MAX_NEAR_COMMANDS: Final = 5  # 名前が見つからないとき、候補として出す登録コマンドの数
NEAR_CUTOFF: Final = 0.5

_COMMAND_FIELD_LABELS: Final = {"name": "名前", "description": "説明", "mode": "送信方法", "body": "コマンド", "wait_seconds": "待ち時間",
                                "line_interval_ms": "行の間隔", "prompt_timeout_seconds": "プロンプト待ちのタイムアウト"}  # 画面（gui/bridge.py）と同じ言葉
_PATH_CHARS: Final = r"A-Za-z0-9._~/\\\-:"


# ---------------------------------------------------------------- 今の設定

@dataclass(frozen=True)
class CommandPlace:
    """登録コマンドの置き場所1つ（全体は place が空、フォルダはそのパスの文字）。"""

    place: str
    label: str
    commands: tuple[RegisteredCommand, ...] = ()
    path: PathT = ()


@dataclass(frozen=True)
class SettingsState:
    """今の設定の写し（呼ぶ側が config.toml・commands.toml・devices.json を**読み直して**作る。保存の処理もファイルを読み直すため）。
    values は config.toml の欄の今の値（``FIELD_LABELS`` の8つ）、places は登録コマンドの置き場所ごとの一覧、fonts は選べるフォント（画面だけが使う。LLM へは送らない）。
    log_example はログの名前の例を作る関数（試験では差し替える）。"""

    values: tuple[tuple[str, Any], ...] = ()
    places: tuple[CommandPlace, ...] = ()
    fonts: tuple[str, ...] = field(default=(), compare=False)
    log_example: Callable[[str], str] = field(default=lambda name_format: "", compare=False, repr=False)

    def value(self, key: str) -> Any:
        return dict(self.values).get(key)

    def place_of(self, place: str) -> CommandPlace | None:
        return next((item for item in self.places if item.place == place), None)


# ---------------------------------------------------------------- 依頼の文との照合


def split_body(body: str) -> list[str]:
    """中身を行に分ける（最後の改行で空の行は増やさない。画面と同じ ``split_lines``）。"""
    return list(registered.split_lines(body))


def body_from_request(request: str, body: str) -> str | None:
    """AI が返した中身が、依頼の文に書かれた文字そのままなら、**依頼の文から取った**中身を返す（外れたら None）。
    1行：依頼の文の中に、ひとまとまりで同じ文字があること（英数字の境目は REQ-98 の照合。大文字と小文字も同じ）。
    複数行：依頼の文の続いた行と、行ごとに同じであること（前後の空白は比べない）。保存する中身は、依頼の文の行から取る（行末の空白は除く）。"""
    lines = split_body(body)
    if not lines or not any(line.strip() for line in lines):
        return None
    if len(lines) == 1:
        text = lines[0].strip()
        return text if de.in_request(request, text) else None
    request_lines = request.splitlines()
    count = len(lines)
    for start in range(len(request_lines) - count + 1):
        if all(request_lines[start + offset].strip() == lines[offset].strip() for offset in range(count)):
            return "\n".join(line.rstrip() for line in request_lines[start:start + count])
    return None


def directory_in_request(request: str, directory: str) -> bool:
    """保存先が、依頼の文に、ひとまとまりで同じ文字として書かれているか（前後は、道に使う文字が続かないこと。日本語の助詞は続いてよい）。"""
    text = directory.strip()
    if not text:
        return False
    pattern = re.compile(rf"(?<![{_PATH_CHARS}])" + re.escape(text) + rf"(?![{_PATH_CHARS}])")
    return pattern.search(request) is not None


def _short(text: str, limit: int = 60) -> str:
    first = text.splitlines()[0] if text.splitlines() else text
    return first if len(first) <= limit and "\n" not in text else first[:limit] + "…"


def _has_words(request: str, words: Sequence[str]) -> bool:
    folded = app_flow.normalize(request)
    return any(word in folded for word in words)


def _number_in_request(request: str, number: float) -> bool:
    folded = app_flow.normalize(request)
    candidates = {f"{number:g}", str(number)}
    return any(re.search(rf"(?<![\d.]){re.escape(text)}(?!\d)", folded) for text in candidates)


def mode_from_request(request: str, action: AppAction) -> tuple[str | None, float | None]:
    """AI が返した送り方・待つ秒数のうち、依頼の文に対応する言葉・同じ数があるものだけを返す（無ければ None）。"""
    mode = action.mode
    wait = action.wait_seconds
    if mode is None and wait is not None and _has_words(request, WAIT_WORDS):
        mode = registered.MODE_WAIT
    if mode is not None and not _has_words(request, MODE_WORDS.get(mode, ())):
        mode = None
    if mode != registered.MODE_WAIT or wait is None or not _number_in_request(request, float(wait)):
        wait = None
    return mode, (float(wait) if wait is not None else None)


# ---------------------------------------------------------------- 案


@dataclass(frozen=True)
class Row:
    """表の行1つ。設定は field（config.toml の欄）と value（確かめ済みの新しい値。フォントで一覧から選ぶ行は None）、登録コマンドの編集は place と name（今の登録コマンド）。"""

    index: int
    field: str = ""
    value: Any = None
    needs_font: bool = False
    place: str = ""
    name: str = ""


@dataclass(frozen=True)
class Draft:
    """登録コマンドの案。add は全部が決まった値、edit は None の欄が「変えない」。mode_defaulted は、依頼の文に送り方が無く画面の初めの値にしたか（add のみ）。"""

    new_name: str | None = None
    description: str | None = None
    body: str | None = None
    mode: str | None = None
    wait_seconds: float | None = None
    mode_defaulted: bool = False


@dataclass(frozen=True)
class Plan:
    """案（確かめの表の元）。dests は選べる先（登録コマンドの置き場所か、フォント）、dest_chosen は初めに決めてある番号、dest_values は dests に対応する値（置き場所の文字・フォント名）。"""

    op: str
    rows: tuple[Row, ...]
    preselected: tuple[int, ...] = ()
    exclusive: bool = False
    dests: tuple[str, ...] = ()
    dest_values: tuple[str, ...] = ()
    dest_chosen: int | None = None
    dest_label: str = ""
    dest_problem: str = ""
    draft: Draft = field(default_factory=Draft)
    notes: tuple[str, ...] = ()  # 使わなかった値の理由など（表の上に出す）
    next_note: str = ""  # 「次の接続から効きます」


def _command_text(exc: CommandError) -> str:
    """登録コマンドの誤りを、画面の言葉の文にする（``gui/bridge.py`` の ``_command_problem`` と同じ。内部の名前は出さない）。"""
    field_name = exc.where.rsplit(".", 1)[-1]
    label = _COMMAND_FIELD_LABELS.get(field_name)
    if label is None:
        return "入力内容を読み取れません"
    if exc.reason.startswith("は空にできません") or exc.reason == "がありません":
        return f"{label}を入力してください"
    return f"「{label}」{exc.reason}"


def build_plan(item: app_flow.Resolved, request: str, state: SettingsState | None) -> Plan | str:
    """案を作る。外れたら人に見せる理由の文（何も行わない・表も出さない）。state は、案の中の照合（置き場所・フォント・今の登録コマンド）に使う。"""
    if state is None:
        return TEXT_NO_STATE
    action = item.action
    op = action.op
    if op == app_ops.ADD_COMMAND:
        return _add_command_plan(item, request, state)
    if op == app_ops.EDIT_COMMAND:
        return _edit_command_plan(action, request, state)
    if op == app_ops.SET_DISPLAY:
        return _display_plan(action, state)
    if op == app_ops.SET_CONNECT_DEFAULTS:
        return _connect_plan(action)
    if op == app_ops.SET_LOG_DEFAULTS:
        return _log_plan(action, request)
    return "設定を変える操作ではありません。何も行っていません"


def _final(op: str, rows: list[Row], dropped: list[str], **extra: Any) -> Plan | str:
    if not rows:
        return "。".join(dropped) + "。何も行っていません" if dropped else TEXT_NO_CHANGE
    return Plan(op, tuple(rows), preselected=tuple(row.index for row in rows), notes=tuple(dropped), **extra)


def _display_plan(action: AppAction, state: SettingsState) -> Plan | str:
    rows: list[Row] = []
    dropped: list[str] = []
    needs_font = False
    if action.font_family is not None:
        listed = _match_font(action.font_family, state.fonts)
        if listed is not None:
            rows.append(Row(len(rows), "font_family", listed))
        elif state.fonts:
            rows.append(Row(len(rows), "font_family", None, needs_font=True))
            needs_font = True
        else:
            dropped.append(f"フォント：{TEXT_NO_FONT_LIST}")
    if action.font_size is not None:
        try:
            rows.append(Row(len(rows), "font_size", check_font_size(action.font_size)))
        except ConfigError as exc:
            dropped.append(f"文字の大きさ：{exc.message}。使いません")
    if action.color_scheme is not None:
        rows.append(Row(len(rows), "color_scheme", action.color_scheme))
    extra: dict[str, Any] = {}
    if needs_font:
        extra.update(dests=state.fonts, dest_values=state.fonts, dest_label="フォント", dest_problem=TEXT_PICK_FONT)
        dropped.insert(0, f"フォント「{_short(action.font_family or '', 100)}」：{TEXT_FONT_NOT_LISTED}")
    return _final(app_ops.SET_DISPLAY, rows, dropped, **extra)


def _match_font(name: str, fonts: Sequence[str]) -> str | None:
    key = app_flow.normalize(name).strip()
    if not key:
        return None
    return next((font for font in fonts if app_flow.normalize(font).strip() == key), None)


def _connect_plan(action: AppAction) -> Plan | str:
    rows: list[Row] = []
    dropped: list[str] = []
    for source, key in CONNECT_FIELDS.items():
        value = getattr(action, source)
        if value is None:
            continue
        try:
            parsed = parse_comfort_fields({key: value})[key]
        except ConfigError as exc:
            dropped.append(f"{FIELD_LABELS[key]}：{exc.message}。使いません")
            continue
        rows.append(Row(len(rows), key, parsed))
    return _final(app_ops.SET_CONNECT_DEFAULTS, rows, dropped, next_note=TEXT_NEXT_CONNECTION)


def _log_plan(action: AppAction, request: str) -> Plan | str:
    rows: list[Row] = []
    dropped: list[str] = []
    if action.name_format is not None:
        try:
            rows.append(Row(len(rows), "terminal_log_name_format", parse_comfort_fields({"terminal_log_name_format": action.name_format})["terminal_log_name_format"]))
        except ConfigError as exc:
            dropped.append(f"ログのファイル名の形式：{exc.message}。使いません")
    if action.directory is not None:
        directory = action.directory.strip()
        if not directory_in_request(request, directory):
            return TEXT_DIRECTORY_NOT_IN_REQUEST.format(value=_short(directory, 100))
        try:
            rows.append(Row(len(rows), "terminal_log_dir", parse_comfort_fields({"terminal_log_dir": directory})["terminal_log_dir"]))
        except ConfigError as exc:
            dropped.append(f"ログの保存先：{exc.message}。使いません")
    return _final(app_ops.SET_LOG_DEFAULTS, rows, dropped, next_note=TEXT_NEXT_LOG)


def _check_body(request: str, body: str | None) -> tuple[str | None, str]:
    """（依頼の文から取った中身, 外れたときの理由）。body が None なら（None, ""）。"""
    if body is None:
        return None, ""
    taken = body_from_request(request, body)
    if taken is None:
        return None, TEXT_BODY_NOT_IN_REQUEST.format(value=_short(body))
    return taken, ""


def _add_command_plan(item: app_flow.Resolved, request: str, state: SettingsState) -> Plan | str:
    action = item.action
    if not state.places:
        return TEXT_NO_PLACES
    body, reason = _check_body(request, action.body)
    if body is None:
        return reason or TEXT_BODY_NOT_IN_REQUEST.format(value="")
    mode, wait = mode_from_request(request, action)
    draft = Draft((action.new_name or "").strip(), (action.description or "").strip(), body, mode or registered.MODE_PROMPT, wait, mode_defaulted=mode is None)
    dests = tuple(place.label for place in state.places)
    values = tuple(place.place for place in state.places)
    chosen, notes = _initial_place(item, state)
    return Plan(app_ops.ADD_COMMAND, (Row(0),), (0,), False, dests, values, chosen, "置き場所", TEXT_PICK_PLACE, draft, tuple(notes))


def _initial_place(item: app_flow.Resolved, state: SettingsState) -> tuple[int | None, list[str]]:
    """置き場所の初めの選び方：AI が番号で選んだとき・folder_name が1つに当たるとき・指定が無いとき（全体）は決めておく。それ以外は人が選ぶ。"""
    values = [place.place for place in state.places]
    if item.folder is not None:
        text = "/".join(item.folder)
        if text in values:
            return values.index(text), []
        return None, [TEXT_NOT_THERE_FOLDER.format(name=_short(text, 100))]
    if item.folder_name:
        folders = [place.path for place in state.places if place.place]
        matches = app_flow.folder_matches(item.folder_name, folders)
        if len(matches) == 1 and "/".join(matches[0]) in values:
            return values.index("/".join(matches[0])), []
        name = _short(item.folder_name, 100)
        return None, [(TEXT_FOLDER_AMBIGUOUS if len(matches) > 1 else TEXT_NOT_THERE_FOLDER).format(name=name)]
    return values.index("") if "" in values else None, []


def _edit_command_plan(action: AppAction, request: str, state: SettingsState) -> Plan | str:
    if not state.places:
        return TEXT_NO_PLACES
    body, reason = _check_body(request, action.body)
    if action.body is not None and body is None:
        return reason
    mode, wait = mode_from_request(request, action)
    new_name = (action.new_name or "").strip() or None
    description = action.description.strip() if action.description is not None else None
    if new_name is None and description is None and body is None and mode is None and wait is None:
        return TEXT_NO_CHANGE
    wanted = registered.name_key(action.command or "")
    found = [(place, command) for place in state.places for command in place.commands if registered.name_key(command.name) == wanted]
    notes: list[str] = []
    if not found:  # 名前が決まらない：近い名前を候補に出して、人が選ぶ（AI へは送らない手元の照合）
        everything = [(place, command) for place in state.places for command in place.commands]
        names = {registered.name_key(command.name): command.name for _place, command in everything}
        close = difflib.get_close_matches(wanted, list(names), n=MAX_NEAR_COMMANDS, cutoff=NEAR_CUTOFF)
        found = [(place, command) for key in close for place, command in everything if registered.name_key(command.name) == key]
        if not found:
            return TEXT_NO_COMMAND.format(name=_short(action.command or "", 100))
        notes.append(f"登録コマンド「{_short(action.command or '', 100)}」は見つかりませんでした。近い名前の候補から選んでください")
    rows = tuple(Row(index, place=place.place, name=command.name) for index, (place, command) in enumerate(found))
    unique = len(rows) == 1 and not notes
    if len(rows) > 1 and not notes:
        notes.append("同じ名前の登録コマンドが複数あります。編集する1つを選んでください")
    draft = Draft(new_name, description, body, mode, wait)
    return Plan(app_ops.EDIT_COMMAND, rows, (0,) if unique else (), True, (), (), None, "", "", draft, tuple(notes))


# ---------------------------------------------------------------- 行ごとの確かめ


@dataclass(frozen=True)
class RowView:
    """確かめの表の1行。lines は（見出し, 今の値, 新しい値）。error があれば選べない。"""

    index: int
    title: str
    lines: tuple[tuple[str, str, str], ...] = ()
    details: tuple[str, ...] = ()
    note: str = ""
    error: str = ""


@dataclass(frozen=True)
class SaveStep:
    """保存する1回の直し。kind は commands（place・original・values は登録コマンドの表）か display・extra（values は config.toml の欄の新しい値）。"""

    kind: str
    values: tuple[tuple[str, Any], ...] = ()
    place: str = ""
    original: str | None = None

    def mapping(self) -> dict[str, Any]:
        return dict(self.values)


@dataclass(frozen=True)
class Evaluation:
    rows: tuple[RowView, ...]
    problem: str = ""
    save: SaveStep | None = field(default=None, compare=False)
    selected: tuple[int, ...] = ()
    dest: int | None = None
    fields: tuple[str, ...] = ()  # 選んだ行の設定の名前（監査ログに残す。値ではない）
    place: str = ""  # 選んだ登録コマンドの置き場所

    @property
    def can_run(self) -> bool:
        return self.save is not None and not self.problem


def _show(key: str, value: Any) -> str:
    if key == "font_family":
        return str(value) if value else TEXT_DEFAULT_FONT
    if key == "color_scheme":
        return SCHEME_LABELS.get(str(value), str(value))
    if key == "terminal_log_dir":
        return str(value) if value else TEXT_DEFAULT_DIRECTORY
    return str(value)


def _command_mapping(command: RegisteredCommand) -> dict[str, Any]:
    data: dict[str, Any] = {"name": command.name, "body": command.body, "description": command.description, "mode": command.mode}
    if command.wait_seconds is not None:
        data["wait_seconds"] = command.wait_seconds
    if command.line_interval_ms is not None:
        data["line_interval_ms"] = command.line_interval_ms
    if command.prompt_timeout_seconds is not None:
        data["prompt_timeout_seconds"] = command.prompt_timeout_seconds
    return data


def _mode_text(command: RegisteredCommand) -> str:
    text = registered.MODE_LABELS.get(command.mode, command.mode)
    return f"{text}・{command.wait_seconds:g} 秒" if command.mode == registered.MODE_WAIT and command.wait_seconds is not None else text


def _body_details(body: str) -> tuple[str, ...]:
    return tuple(f"{number}: {line}" for number, line in enumerate(split_body(body), start=1))


def _probe(command: RegisteredCommand) -> RegisteredCommand:
    """画面と同じ確かめ（``check_command``）に加えて、変数を試しに置き換えて、不明な変数（{{device}}・{{host}} 以外）があれば画面と同じ文で断る。"""
    checked = registered.check_command(command)
    registered.render_body(checked.body, device_name="device", host="host")
    return checked


def _command_row(plan: Plan, row: Row, state: SettingsState, dest: int | None) -> tuple[RowView, SaveStep | None, str]:
    """登録コマンドの追加・編集の行：（表の行, 保存の直し, 置き場所）。"""
    draft = plan.draft
    if plan.op == app_ops.ADD_COMMAND:
        place = plan.dest_values[dest] if dest is not None and 0 <= dest < len(plan.dest_values) else None
        new = RegisteredCommand(draft.new_name or "", draft.body or "", draft.description or "", draft.mode or registered.MODE_PROMPT,
                                draft.wait_seconds if draft.mode == registered.MODE_WAIT else None)
        label = plan.dests[dest] if place is not None and dest is not None else "（未選択）"
        title = f"登録コマンド「{draft.new_name}」を追加"
        lines: list[tuple[str, str, str]] = [("名前", "", draft.new_name or ""), ("説明", "", draft.description or "（なし）"), ("置き場所", "", label)]
        error, step = "", None
        try:
            checked = _probe(new)
            lines.append(("送り方", "", _mode_text(checked)))
            lines.append(("中身", "", f"{len(split_body(checked.body))} 行"))
            if place is not None:
                current = state.place_of(place)
                if current is None:
                    error = TEXT_NO_PLACES
                else:
                    items = commands_editing.replace_command(current.commands, None, checked)  # 重なる名前などの断りは、画面と同じ文
                    del items
                    step = SaveStep(KIND_COMMANDS, tuple(_command_mapping(checked).items()), place, None)
        except CommandError as exc:
            error = _command_text(exc)
        note = TEXT_DEFAULT_MODE_NOTE if draft.mode_defaulted else ""
        return RowView(row.index, title, tuple(lines), _body_details(draft.body or ""), note, error), step if not error else None, place or ""
    # 編集：今の登録コマンドを置き場所から探す
    current_place = state.place_of(row.place)
    old = next((command for command in (current_place.commands if current_place else ()) if command.name == row.name), None)
    place_label = current_place.label if current_place else row.place or "全体"
    title = f"{place_label}：{row.name}"
    if old is None:
        return RowView(row.index, title, error="登録コマンドが見つかりません（設定が変わりました）"), None, row.place
    mode = draft.mode or old.mode
    wait = draft.wait_seconds if draft.wait_seconds is not None else (old.wait_seconds if mode == registered.MODE_WAIT else None)
    new = RegisteredCommand(draft.new_name if draft.new_name is not None else old.name, draft.body if draft.body is not None else old.body,
                            draft.description if draft.description is not None else old.description, mode, wait if mode == registered.MODE_WAIT else None,
                            old.line_interval_ms if mode == registered.MODE_CONTINUOUS else None,
                            old.prompt_timeout_seconds if mode == registered.MODE_PROMPT else None)
    lines = []
    error = ""
    step = None
    try:
        checked = _probe(new)
        if checked.name != old.name:
            lines.append(("名前", old.name, checked.name))
        if checked.description != old.description:
            lines.append(("説明", old.description or "（なし）", checked.description or "（なし）"))
        if (checked.mode, checked.wait_seconds) != (old.mode, old.wait_seconds):
            lines.append(("送り方", _mode_text(old), _mode_text(checked)))
        details: tuple[str, ...] = ()
        if checked.body != old.body:
            lines.append(("中身", f"{len(split_body(old.body))} 行", f"{len(split_body(checked.body))} 行"))
            details = _body_details(checked.body)
        if checked == old:
            error = TEXT_UNCHANGED
        else:
            assert current_place is not None
            commands_editing.replace_command(current_place.commands, old.name, checked)
            step = SaveStep(KIND_COMMANDS, tuple(_command_mapping(checked).items()), row.place, old.name)
    except CommandError as exc:
        error, details = _command_text(exc), ()
    return RowView(row.index, title, tuple(lines), details, "", error), step if not error else None, row.place


def _setting_row(plan: Plan, row: Row, state: SettingsState, dest: int | None) -> RowView:
    key = row.field
    label = FIELD_LABELS[key]
    value = row.value
    if row.needs_font:
        value = plan.dest_values[dest] if dest is not None and 0 <= dest < len(plan.dest_values) else None
    before = _show(key, state.value(key))
    if value is None:
        return RowView(row.index, label, ((label, before, "（一覧から選んでください）"),), note="")
    error = ""
    details: tuple[str, ...] = ()
    note = ""
    try:  # 画面の保存と同じ確かめ（保存のときにも、もう一度確かめる）
        if key in ("font_family", "font_size", "color_scheme"):
            parse_display_keys({key: value})
        else:
            parse_comfort_fields({key: value})
    except ConfigError as exc:
        error = exc.message
    if not error and value == state.value(key):
        error = TEXT_UNCHANGED
    if key == "terminal_log_name_format":
        example = state.log_example(str(value))
        details = (f"ファイル名の例：{example}",) if example else ()
    elif key == "terminal_log_dir" and not error and not Path(os.path.expanduser(str(value))).is_dir():
        note = TEXT_NO_DIRECTORY
    return RowView(row.index, label, ((label, before, _show(key, value)),), details, note, error)


def evaluate(plan: Plan, state: SettingsState, selected: Sequence[int], dest: int | None) -> Evaluation:
    """案を、今の設定（``state``）に当てて確かめる（何も書かない）。行ごとに単独で確かめ（行えない行は理由つき）、選んだ行だけを保存する1回の直しにする。"""
    chosen = tuple(index for index in dict.fromkeys(selected) if 0 <= index < len(plan.rows))
    views: list[RowView] = []
    steps: dict[int, SaveStep | None] = {}
    places: dict[int, str] = {}
    for row in plan.rows:
        if plan.op in app_ops.SETTINGS_OPS and plan.op not in (app_ops.ADD_COMMAND, app_ops.EDIT_COMMAND):
            views.append(_setting_row(plan, row, state, dest))
            steps[row.index] = None
        else:
            view, step, place = _command_row(plan, row, state, dest)
            views.append(view)
            steps[row.index] = step
            places[row.index] = place
    problem = ""
    if not chosen:
        problem = TEXT_PICK_COMMAND if plan.op == app_ops.EDIT_COMMAND else de.TEXT_PICK_ROW
    elif plan.exclusive and len(chosen) > 1:
        problem = TEXT_PICK_ONE
    elif plan.dest_problem and dest is None and any(plan.op == app_ops.ADD_COMMAND or plan.rows[index].needs_font for index in chosen):
        problem = plan.dest_problem
    elif any(views[index].error for index in chosen):
        problem = TEXT_BAD_ROWS
    save: SaveStep | None = None
    fields: tuple[str, ...] = ()
    place = ""
    if not problem:
        if plan.op in (app_ops.ADD_COMMAND, app_ops.EDIT_COMMAND):
            save = steps[chosen[0]]
            place = places.get(chosen[0], "")
            if save is None:
                problem = TEXT_BAD_ROWS
        else:
            values: dict[str, Any] = {}
            for index in chosen:
                row = plan.rows[index]
                values[row.field] = plan.dest_values[dest] if row.needs_font and dest is not None and 0 <= dest < len(plan.dest_values) else row.value
            fields = tuple(values)
            save = SaveStep(KIND_DISPLAY if plan.op == app_ops.SET_DISPLAY else KIND_EXTRA, tuple(values.items()))
    return Evaluation(tuple(views), problem, save, chosen, dest, fields, place)


def initial_selection(plan: Plan, state: SettingsState, dest: int | None) -> tuple[int, ...]:
    """表を初めに出すときの選び方：``plan.preselected`` から、行えない行（今と同じ値・画面と同じ理由で断られる）を除く。"""
    ev = evaluate(plan, state, plan.preselected, dest)
    return tuple(index for index in plan.preselected if not ev.rows[index].error)


# ---------------------------------------------------------------- 確かめた時点の写し・文


def snapshot_of(plan: Plan, state: SettingsState) -> tuple[Any, ...]:
    """関わる設定の値の写し（表を出したときと、［実行］の直前を比べる）。設定の変更は関わる欄の今の値、登録コマンドは全部の置き場所の一覧。"""
    if plan.op in (app_ops.ADD_COMMAND, app_ops.EDIT_COMMAND):
        return tuple(state.places)
    fields = {row.field for row in plan.rows}
    return tuple((key, state.value(key)) for key in sorted(fields))


def execute_label(plan: Plan) -> str:
    """［実行］ボタンの、何をするかの文。"""
    return RUN_LABELS.get(plan.op, "変更を行う")


def audit_target(plan: Plan, ev: Evaluation) -> str:
    """監査ログ・作業記録に残す対象の文：設定の名前だけ（値は入れない）。例：``settings=font_size,color_scheme``・``commands place=global``。"""
    if plan.op in (app_ops.ADD_COMMAND, app_ops.EDIT_COMMAND):
        return f"commands place={'global' if not ev.place else 'folder'}"
    return "settings=" + ",".join(ev.fields)


def summary_lines(plan: Plan, ev: Evaluation) -> list[str]:
    """行った変更の行（題：見出し 今 → 新）。会話に出す（文字は呼ぶ側が ``shown`` を通す）。"""
    lines: list[str] = []
    for index in ev.selected:
        row = ev.rows[index]
        if row.lines:
            for label, before, after in row.lines:
                head = row.title if label == row.title else f"{row.title}：{label}"  # 題と見出しが同じなら1回だけ（「文字の大きさ：文字の大きさ 14 → 16」にしない）
                if label == row.title:
                    lines.append(f"{head}：{before} → {after}" if before else f"{head}：{after}")
                else:
                    lines.append(f"{head} {before} → {after}" if before else f"{head} {after}")
        else:
            lines.append(row.title)
    return lines


__all__ = [
    "KIND_COMMANDS",
    "KIND_DISPLAY",
    "KIND_EXTRA",
    "TEXT_BODY_NOT_IN_REQUEST",
    "TEXT_NO_STATE",
    "CommandPlace",
    "Draft",
    "Evaluation",
    "Plan",
    "Row",
    "RowView",
    "SaveStep",
    "SettingsState",
    "audit_target",
    "body_from_request",
    "build_plan",
    "directory_in_request",
    "evaluate",
    "execute_label",
    "initial_selection",
    "mode_from_request",
    "snapshot_of",
    "summary_lines",
]
