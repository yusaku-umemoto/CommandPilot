"""AI の欄から頼む、今ある機器の編集・複製・移動・削除と、フォルダの作成・名前変更・移動・削除（REQ-98。ADR-0046 決定1・2（区分 C）・4・6、ADR-0005・0017）。
画面を知らない流れの層（計算だけ。ファイルにも監査ログにも書かない）。``gui/app_edit.py`` が呼ぶ。

1. **新しい値の確かめ**（``check_new_values``）：新しい名前・ホスト・ポート・ユーザー名・認証情報の名前・フォルダの名前は、**利用者が依頼の文に書いた文字そのまま**であること
   （ADR-0046 決定1：操作は利用者が書いた文からだけ作る）。依頼の文の中に、ひとまとまりの語として同じ文字があること（一括登録 REQ-97 と同じ語の当たり方。
   ``sw10`` の中の ``sw1``・``192.0.2.210`` の中の ``192.0.2.21`` には当たらない。大文字と小文字も同じ）。無ければ使わず、依頼の文に書くよう答える。
   接続方式・機種は、依頼の文に対応する言葉（ssh・telnet・シリアル／linux・cisco・ios）があるときだけ使う。認証情報の名前は、CommandPilot に登録された名前であることも確かめる。
2. **変更の案**（``build_plan``）：AI が選んだ番号・依頼の文の言葉（手元の照合）から、対象の行（機器・フォルダ）と、初めに選んでおく行・移す先の候補を作る。
3. **行ごとの確かめ**（``evaluate``）：画面で保存するときと同じ処理（``settings/devices/editing.py``）を、今の機器一覧の**写し**に当てる。何も書かない。重なる名前・使えない文字・踏み台に使われている・
   「シリアル」フォルダなどの断りは、画面と同じ文で、その行の理由にする（行えない行は選べない）。選んだ行だけを続けて当てた1回の直し（``operate``）が、共通の流れ（監査ログが先 → devices.json）へ渡す物。
4. **戻す**（``ListChange``・``plan_list_undo``）：直前の AI からの変更の1回。物ごとの「前」と「後」を覚え（メモリの中だけ）、今の物が実行した後の形と同じときだけ戻す。違えば残して理由を伝える。

画面のフォルダ削除（``editing.remove_folder``）は、中に機器・フォルダがあれば断る決まりのまま。AI 経由で人が表で確かめて押したときだけ、中身ごと消す（``editing.remove_folder_tree``。決定者 2026-12-07）。
"""

from __future__ import annotations

import copy
import dataclasses
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final

from commandpilot.flows import app_action as app_flow
from commandpilot.flows import device_register as reg
from commandpilot.flows.hop_devices import host_text, platform_text
from commandpilot.parts import app_ops
from commandpilot.parts.app_ops import AppAction
from commandpilot.safety.protected import describe, values
from commandpilot.settings.devices import editing, model
from commandpilot.settings.devices.editing import EditChange, EditError, EditResult, FolderSettingsChange
from commandpilot.settings.devices.model import Device, DeviceList, Folder

Path = tuple[str, ...]
Operate = Callable[[DeviceList], EditResult]

# ---- 文言（Claude の判断。決定者に未確認）
TEXT_NOT_IN_REQUEST: Final = "「{value}」は依頼の文にありません。新しい値は依頼の文に書いてください"
TEXT_ONE_BY_ONE: Final = "名前・ホストを変える頼みは、1台ずつ頼んでください（複数台に同じ名前・ホストは付けられません）"
TEXT_CREDENTIAL_UNKNOWN: Final = "認証情報「{value}」は、CommandPilot に登録されていません"
TEXT_CREDENTIAL_UNREADABLE: Final = "認証情報の名前の一覧を読めないため、認証情報は変えられません"
TEXT_NO_TARGET: Final = "対象の機器が見つかりませんでした。何も行っていません"
TEXT_NO_FOLDER: Final = "フォルダ「{name}」が機器一覧に見つかりませんでした。何も行っていません"
TEXT_UNCHANGED: Final = "変わる所がありません（今と同じです）"
TEXT_PICK_DEST: Final = "移す先のフォルダを選んでください"
TEXT_PICK_PARENT: Final = "親のフォルダを選んでください"
TEXT_PICK_ROW: Final = "対象を選んでください"
TEXT_TOP: Final = "（最上位）"
TEXT_FOLDER_GONE: Final = "機器一覧が変わったため、この行は行えません"
TEXT_DELETE_WHOLE: Final = "中身ごと消えます"

MARK_RULES: Final = "LLM の許可・承認の決まりが変わります（実行の後に確認が出ます）"
MARK_FOLDER_SETTINGS: Final = "フォルダの保護された設定が消えます（実行の後に確認が出ます）"
NOTE_CONFIRM: Final = "実行の後、保護された設定の確認が出ます。確認で［変更する］などを押さなければ、何も変わりません"

FIELD_LABELS: Final = {"name": "名前", "host": "ホスト", "port": "ポート", "kind": "接続方式", "platform": "機種", "username": "ユーザー名",
                       "credential": "認証情報の名前", "folder": "フォルダ"}

# 接続方式・機種を使ってよい、依頼の文の言葉（NFKC・小文字にしたあとの文に含まれるか）
KIND_WORDS: Final = {"ssh": ("ssh",), "telnet": ("telnet", "テルネット"), "serial": ("serial", "シリアル")}
PLATFORM_WORDS: Final = {"linux": ("linux", "リナックス"), "cisco-ios": ("cisco", "ios", "シスコ")}


# ---------------------------------------------------------------- 新しい値の確かめ


@dataclass(frozen=True)
class NewValues:
    """確かめ済みの新しい値（機器の編集・複製）。``updates`` は、機器の編集の処理に渡す（欄の名前, 値）。"""

    updates: tuple[tuple[str, Any], ...] = ()
    new_name: str = ""
    host: str = ""


def in_request(request: str, value: str, *, folder: bool = False) -> bool:
    """依頼の文の中に、その値が、ひとまとまりの語として書かれているか（別の語の一部は偽。大文字と小文字も同じ）。
    ``folder`` が真（フォルダの名前）のときは、名前に続く「フォルダ」という言葉を区切りとして見る（「旧拠点フォルダを消して」の「旧拠点」）。"""
    word = value.strip()
    if not word:
        return False
    text = request.replace("フォルダ", " ") if folder else request
    return reg.word_pattern(word).search(text) is not None


def _words_in(request: str, words: Sequence[str]) -> bool:
    """機種・接続方式の言葉が、依頼の文にあるか。英字の言葉は、ひとまとまりの語として（「cisco-core1」の cisco・「bios」の ios は数えない。
    公開前のレビューで見つけた：文字が含まれるだけで通っていた）。カタカナの言葉は、含まれていればよい（「シスコの」「シスコスイッチ」）。"""
    folded = app_flow.normalize(request)
    return any(reg.word_pattern(word).search(folded) is not None if word.isascii() else word in folded for word in words)


def check_new_values(request: str, action: AppAction, known_credentials: Sequence[str] | None) -> NewValues | str:
    """新しい値が、依頼の文に書かれた文字そのままか確かめる。外れたら理由の文（何も行わない）。"""
    updates: list[tuple[str, Any]] = []
    folder_style = action.op in (app_ops.ADD_FOLDER, app_ops.RENAME_FOLDER)
    new_name = (action.new_name or "").strip()
    host = (action.host or "").strip()
    if new_name and not in_request(request, new_name, folder=folder_style):
        return TEXT_NOT_IN_REQUEST.format(value=new_name)
    if host and not in_request(request, host):
        return TEXT_NOT_IN_REQUEST.format(value=host)
    if action.op == app_ops.EDIT_DEVICE:
        if new_name:
            updates.append(("name", new_name))
        if host:
            updates.append(("host", host))
        if action.port is not None:
            if not in_request(request, str(action.port)):
                return TEXT_NOT_IN_REQUEST.format(value=str(action.port))
            updates.append(("port", action.port))
        if action.kind is not None:
            if not _words_in(request, KIND_WORDS.get(action.kind, ())):
                return TEXT_NOT_IN_REQUEST.format(value=action.kind)
            updates.append(("kind", action.kind))
        if action.platform is not None:
            if not _words_in(request, PLATFORM_WORDS.get(action.platform, ())):
                return TEXT_NOT_IN_REQUEST.format(value=action.platform)
            updates.append(("platform", action.platform))
        username = (action.username or "").strip()
        if username:
            if not in_request(request, username):
                return TEXT_NOT_IN_REQUEST.format(value=username)
            updates.append(("username", username))
        credential = (action.credential or "").strip()
        if credential:
            if not in_request(request, credential):
                return TEXT_NOT_IN_REQUEST.format(value=credential)
            if known_credentials is None:
                return TEXT_CREDENTIAL_UNREADABLE
            if credential not in known_credentials:
                return TEXT_CREDENTIAL_UNKNOWN.format(value=credential)
            updates.append(("credential", credential))
        if not updates:
            return TEXT_NOT_IN_REQUEST.format(value="（新しい値）")
    for text in (action.folder_name, action.to_folder_name):
        if text is not None and text.strip() and not in_request(request, text, folder=True):
            return TEXT_NOT_IN_REQUEST.format(value=text.strip())
    return NewValues(tuple(updates), new_name, host)


# ---------------------------------------------------------------- 変更の案


@dataclass(frozen=True)
class Row:
    """表の行1つ。機器の操作なら device（名前）と device_folder（決めたときのフォルダ）、フォルダの操作なら path。"""

    index: int
    device: str = ""
    device_folder: Path = ()
    path: Path = ()


@dataclass(frozen=True)
class Plan:
    """変更の案（確かめの表の元）。rows は表の行（機器の操作は機器ごと、フォルダの操作はフォルダの候補ごと。``exclusive`` なら1つだけ選べる）、
    preselected は初めに選んでおく行、dest_candidates は移す先（親）の候補（``dest_label`` が見出し。決まっていれば dest_chosen が番号）。"""

    op: str
    rows: tuple[Row, ...]
    preselected: tuple[int, ...] = ()
    exclusive: bool = False
    dest_candidates: tuple[Path, ...] = ()
    dest_chosen: int | None = None
    dest_label: str = ""
    updates: tuple[tuple[str, Any], ...] = ()
    new_name: str = ""
    host: str = ""
    local_names: tuple[str, ...] = ()  # 手元で照らして足した（許可していないフォルダの）機器の名前


def _find_device(base: DeviceList, name: str) -> Device | None:
    return base.find_device(name)


def _resolve_folder(path: Path | None, name: str, request: str, base: DeviceList, folder_allowed: Callable[[Path], bool],
                    *, extra_local: bool = True) -> tuple[tuple[Path, ...], int | None] | str:
    """フォルダを決める。AI が番号で選んだ（path）→ そのフォルダ（決まっている）。依頼の文の名前（name）→ 手元で照らした候補（許可の有無は問わない）。
    候補が1つで、依頼の文がその道をそのまま書いているときだけ決めておく。それ以外は人が選ぶ。見つからなければ理由の文。"""
    folders = tuple(base.folder_paths())
    if path is not None:
        if base.folder(path) is None:
            return TEXT_NO_FOLDER.format(name=model.folder_text(path))
        return (path,), 0
    matches = app_flow.folder_matches(name, folders)
    found = list(matches)
    if extra_local:
        for candidate in app_flow.local_folder_candidates(request, folders, folder_allowed):
            if candidate not in found:
                found.append(candidate)
    if not found:
        return TEXT_NO_FOLDER.format(name=name)
    chosen = 0 if len(found) == 1 and app_flow.folder_named_exactly(request, found[0]) else None
    return tuple(found), chosen


def build_plan(item: app_flow.Resolved, request: str, base: DeviceList, *, known_credentials: Sequence[str] | None,
               folder_allowed: Callable[[Path], bool]) -> Plan | str:
    """AI の答え（番号を直したもの）から変更の案を作る。作れなければ理由の文（何も行わない）。機器一覧は ``base``（読み直したもの）。"""
    action = item.action
    op = action.op
    checked = check_new_values(request, action, known_credentials)
    if isinstance(checked, str):
        return checked
    if op in app_flow.DEVICE_LIST_OPS:
        return _device_plan(item, request, base, checked, folder_allowed)
    if op == app_ops.ADD_FOLDER:
        if item.folder is None and not item.folder_name:
            dests, chosen = ((),), 0
        else:
            found = _resolve_folder(item.folder, item.folder_name, request, base, folder_allowed)
            if isinstance(found, str):
                return found
            dests, chosen = found
        return Plan(op, (Row(0),), (0,), False, dests, chosen, "親のフォルダ", new_name=checked.new_name)
    # 対象のフォルダの行（候補ごと。1つだけ選べる）
    found = _resolve_folder(item.folder, item.folder_name, request, base, folder_allowed)
    if isinstance(found, str):
        return found
    targets, chosen = found
    rows = tuple(Row(index, path=path) for index, path in enumerate(targets))
    preselected = (chosen,) if chosen is not None else ()
    if op == app_ops.MOVE_FOLDER:
        if item.to_folder is None and not item.to_folder_name:
            dests, dest_chosen = ((),), 0
        else:
            moved = _resolve_folder(item.to_folder, item.to_folder_name, request, base, folder_allowed)
            if isinstance(moved, str):
                return moved
            dests, dest_chosen = moved
        return Plan(op, rows, preselected, True, dests, dest_chosen, "移す先のフォルダ")
    return Plan(op, rows, preselected, True, new_name=checked.new_name)


def _device_plan(item: app_flow.Resolved, request: str, base: DeviceList, checked: NewValues, folder_allowed: Callable[[Path], bool]) -> Plan | str:
    action = item.action
    op = action.op
    count = action.count or app_ops.COUNT_ONE
    if op == app_ops.EDIT_DEVICE and count == app_ops.COUNT_MANY and any(key in ("name", "host") for key, _ in checked.updates):
        return TEXT_ONE_BY_ONE
    devices = [found for key in item.candidates if (found := app_flow.recheck_device(key, base.devices)) is not None]
    keys = tuple(app_flow.DeviceKey(device.name, tuple(device.folder)) for device in devices)
    decided = app_flow.connect_plan(keys, count if op != app_ops.DUPLICATE_DEVICE else app_ops.COUNT_ONE, request=request, devices_now=base.devices,
                                    local=item.local)
    if decided.kind == app_flow.PLAN_NONE:
        nearest = "。近い名前の機器：" + "、".join(decided.nearest) if decided.nearest else ""
        return TEXT_NO_TARGET + nearest
    rows = tuple(Row(index, key.name, key.folder) for index, key in enumerate(decided.candidates))
    preselected = tuple(range(len(rows))) if decided.kind == app_flow.PLAN_AUTO else decided.preselected
    dests: tuple[Path, ...] = ()
    dest_chosen: int | None = None
    if op == app_ops.MOVE_DEVICES:
        found = _resolve_folder(item.folder, item.folder_name, request, base, folder_allowed)
        if isinstance(found, str):
            return found
        dests, dest_chosen = found
    return Plan(op, rows, preselected, op == app_ops.DUPLICATE_DEVICE, dests, dest_chosen, "移す先のフォルダ" if dests else "",
                checked.updates, checked.new_name, checked.host, item.local)


# ---------------------------------------------------------------- 行ごとの確かめ


@dataclass(frozen=True)
class RowView:
    """確かめの表の1行の中身。lines は（見出し, 今の値, 新しい値）。今の値が空なら「見出し：新しい値」と出す。details は削除などで見せる中身の行。
    names は、この行で影響を受ける機器の名前（決まりが変わる印を付けるため）。error があれば、選べない（理由）。"""

    index: int
    title: str
    lines: tuple[tuple[str, str, str], ...] = ()
    details: tuple[str, ...] = ()
    note: str = ""
    error: str = ""
    names: tuple[str, ...] = ()
    settings_lost: bool = False  # フォルダの保護された設定が消える


@dataclass(frozen=True)
class DestView:
    index: int
    label: str


@dataclass(frozen=True)
class Evaluation:
    rows: tuple[RowView, ...]
    dests: tuple[DestView, ...] = ()
    problem: str = ""  # 実行できない全体の理由（移す先が未選択・選んだ行が無い・行えない行がある など）
    operate: Operate | None = field(default=None, compare=False)
    selected: tuple[int, ...] = ()
    dest: Path | None = None
    contents_deleted: bool = False  # 中身のあるフォルダを、中身ごと消す

    @property
    def can_run(self) -> bool:
        return self.operate is not None and not self.problem


def merge_changes(changes: Sequence[EditChange]) -> EditChange:
    """続けて行った直しの記述をつなぎ合わせる（どの欄も並び）。"""
    merged: dict[str, tuple[Any, ...]] = {}
    for item in dataclasses.fields(EditChange):
        if item.name == "imported":  # 取り込みだけが付ける件数（並びではない）。つなぎ合わせる直しには付かない
            continue
        merged[item.name] = tuple(value for change in changes for value in getattr(change, item.name))
    return EditChange(**merged)


def error_text(exc: EditError) -> str:
    """画面と同じ理由の文（欄ごとの理由があれば添える）。"""
    reasons = [text for text in exc.errors.values() if text and text not in exc.message]
    return exc.message + (f"（{'、'.join(reasons)}）" if reasons else "")


def folder_settings_removed(devices: DeviceList, path: Path) -> tuple[FolderSettingsChange, ...]:
    """中身ごと消すフォルダ（下のフォルダを含む）の、保護された設定のうち「引き継ぐ」以外の値のもの（深いフォルダが先）。"""
    found: list[FolderSettingsChange] = []
    for sub in editing.folder_tree_paths(devices, path):
        folder = devices.folder(sub)
        if folder is None:
            continue
        items = _folder_items(folder)
        if items:
            found.append(FolderSettingsChange(sub, items))
    return tuple(found)


def _folder_items(folder: Folder) -> tuple[tuple[str, Any], ...]:
    items = [(setting, value) for setting, value in values.folder_values(folder).items() if not values.is_neutral(setting, value)]
    if folder.login_prompts is not None:
        items.append(("login_prompts.username", list(folder.login_prompts.username)))
        items.append(("login_prompts.password", list(folder.login_prompts.password)))
    return tuple(items)


def _delete_folder(devices: DeviceList, path: Path) -> EditResult:
    """空のフォルダは画面と同じ ``remove_folder``。中身があるときは、中身ごと消す（人が確かめた後だけ。保護された設定が消えるなら、その印を添える）。"""
    if editing.folder_contents(devices, path) == (0, 0):
        return editing.remove_folder(devices, path)
    result = editing.remove_folder_tree(devices, path)
    return EditResult(result.devices, replace(result.change, folder_settings=folder_settings_removed(devices, path)))


def _step(plan: Plan, row: Row, dest: Path | None) -> Operate:
    """行1つを、画面と同じ処理で行う関数（機器一覧の写しを受け取り、直した写しと記述を返す。誤りは ``EditError``）。"""
    op = plan.op
    if op == app_ops.EDIT_DEVICE:
        raw = dict(plan.updates)
        return lambda devices: editing.update_device(devices, row.device, raw)
    if op == app_ops.DUPLICATE_DEVICE:
        def duplicate(devices: DeviceList) -> EditResult:
            first = editing.duplicate_device(devices, row.device, plan.new_name)
            if not plan.host:
                return first
            second = editing.update_device(first.devices, plan.new_name, {"host": plan.host})  # 複製してから、足した機器のホストを直す（記述は「足した機器」1台のまま）
            return EditResult(second.devices, first.change)
        return duplicate
    if op == app_ops.MOVE_DEVICES:
        return lambda devices: editing.update_device(devices, row.device, {"folder": model.folder_text(dest if dest is not None else ())})
    if op == app_ops.DELETE_DEVICES:
        return lambda devices: editing.remove_device(devices, row.device)
    if op == app_ops.ADD_FOLDER:
        return lambda devices: editing.add_folder(devices, dest if dest is not None else (), plan.new_name)
    if op == app_ops.RENAME_FOLDER:
        return lambda devices: editing.rename_folder(devices, row.path, plan.new_name)
    if op == app_ops.MOVE_FOLDER:
        return lambda devices: editing.move_folder(devices, row.path, dest if dest is not None else ())
    return lambda devices: _delete_folder(devices, row.path)


def _needs_dest(plan: Plan) -> bool:
    return plan.op in (app_ops.MOVE_DEVICES, app_ops.ADD_FOLDER, app_ops.MOVE_FOLDER) and bool(plan.dest_candidates)


def _device_title(device: Device) -> str:
    return f"{device.name}（{model.folder_text(device.folder)}・{host_text(device)}）"


def _device_value(device: Device, key: str) -> str:
    if key == "name":
        return device.name
    if key == "host":
        return host_text(device)
    if key == "port":
        return str(device.port)
    if key == "kind":
        return device.kind
    if key == "platform":
        return platform_text(device.platform)
    if key == "username":
        return device.username or ""
    if key == "credential":
        return device.credential or ""
    return model.folder_text(device.folder)


def _folder_label(path: Path) -> str:
    return model.folder_text(path) if path else TEXT_TOP


def _view_of(plan: Plan, row: Row, base: DeviceList, result: EditResult | None, error: str, dest: Path | None) -> RowView:
    """行1つの表の中身。``result`` は、その行だけを今の機器一覧の写しに当てた結果（行えないときは None）。"""
    op = plan.op
    after = result.devices if result is not None else None
    if op in app_flow.DEVICE_LIST_OPS:
        device = _find_device(base, row.device)
        if device is None:
            return RowView(row.index, row.device, error=TEXT_FOLDER_GONE)
        title = _device_title(device)
        names = (device.name,)
        if op == app_ops.EDIT_DEVICE:
            new_name = dict(plan.updates).get("name", device.name)
            changed = after.find_device(str(new_name)) if after is not None else None
            lines = tuple((FIELD_LABELS[key], _device_value(device, key), _device_value(changed, key)) for key, _ in plan.updates
                          if changed is not None and _device_value(device, key) != _device_value(changed, key))
            if not lines and error:  # 行えない行：変えようとした値を見せる
                lines = tuple((FIELD_LABELS[key], _device_value(device, key), str(value) if key != "platform" else platform_text(str(value))) for key, value in plan.updates)
            return RowView(row.index, title, lines, error=error, names=names)
        if op == app_ops.DUPLICATE_DEVICE:
            new_host = plan.host or host_text(device)
            return RowView(row.index, f"元の機器：{title}", (("新しい機器", "", f"{plan.new_name}（{new_host}）"),), error=error, names=(plan.new_name,))
        if op == app_ops.MOVE_DEVICES:
            target = _folder_label(dest) if dest is not None else TEXT_PICK_DEST
            return RowView(row.index, title, (("フォルダ", model.folder_text(device.folder), target),), error=error, names=names)
        return RowView(row.index, title, note="機器一覧から削除します", error=error, names=names)
    # フォルダの操作
    if op == app_ops.ADD_FOLDER:
        parent = _folder_label(dest) if dest is not None else TEXT_PICK_PARENT
        shown = model.folder_text((*dest, plan.new_name)) if dest is not None else plan.new_name
        return RowView(row.index, "フォルダの作成", (("新しいフォルダ", "", shown), ("親のフォルダ", "", parent)), error=error)
    inside = editing.devices_in_folder(base, row.path)
    names = tuple(device.name for device in inside)
    title = f"フォルダ {model.folder_text(row.path)}"
    if op == app_ops.RENAME_FOLDER:
        new_path = (*row.path[:-1], plan.new_name)
        return RowView(row.index, title, (("フォルダの道", model.folder_text(row.path), model.folder_text(new_path)), ("中の機器", f"{len(inside)} 台", "")),
                       error=error, names=names)
    if op == app_ops.MOVE_FOLDER:
        target = _folder_label(dest) if dest is not None else TEXT_PICK_DEST
        new_path = (*(dest or ()), row.path[-1]) if dest is not None else ()
        return RowView(row.index, title, (("フォルダの道", model.folder_text(row.path), model.folder_text(new_path) if dest is not None else target),
                                          ("中の機器", f"{len(inside)} 台", "")), error=error, names=names)
    return _delete_folder_view(row, base, title, inside, error)


def _delete_folder_view(row: Row, base: DeviceList, title: str, inside: Sequence[Device], error: str) -> RowView:
    """フォルダの削除の表の行。中に物があれば、消える機器・下のフォルダ・登録コマンドの数・保護された設定を全部出し、「中身ごと消えます」と書く。"""
    folder = base.folder(row.path)
    names = tuple(device.name for device in inside)
    if folder is None:
        return RowView(row.index, title, error=error or TEXT_FOLDER_GONE)
    subfolders = tuple(sub for sub in editing.folder_tree_paths(base, row.path) if sub != row.path)
    if not inside and not subfolders:
        return RowView(row.index, title, note="空のフォルダを削除します", error=error)
    details = [f"機器 {len(inside)} 台："]
    details.extend(f"　{_device_title(device)}" for device in inside)
    details.append(f"下のフォルダ {len(subfolders)} 個：")
    details.extend(f"　{model.folder_text(sub)}" for sub in sorted(subfolders))
    commands = sum(len(base.folder(sub).commands) for sub in editing.folder_tree_paths(base, row.path) if base.folder(sub) is not None)  # type: ignore[union-attr]
    details.append(f"登録コマンド {commands} 件（フォルダと一緒に消えます）")
    lost = folder_settings_removed(base, row.path)
    if lost:
        details.append("保護された設定（フォルダごと消えます）：")
        for change in lost:
            for setting, value in change.items:
                details.append(f"　フォルダ {model.folder_text(change.path)}：{describe.setting_label(setting)}＝{describe.value_text(setting, value)}")
    return RowView(row.index, title, details=tuple(details), note=TEXT_DELETE_WHOLE, error=error, names=names, settings_lost=bool(lost))


def _delete_order(base: DeviceList, rows: Sequence[Row]) -> list[Row]:
    """複数台の削除の順：選んだ機器どうしの踏み台の関係を見て、使う側から先に消す（選んでいない機器の踏み台なら、画面と同じ理由で断られる）。"""
    pending = list(rows)
    ordered: list[Row] = []
    while pending:
        names = {model.name_key(row.device) for row in pending}
        for row in pending:
            users = editing.jump_users(base, row.device)
            if not any(model.name_key(user) in names for user in users):
                ordered.append(row)
                pending.remove(row)
                break
        else:  # 踏み台の輪（起きないはず）：そのまま順に並べる
            ordered.extend(pending)
            break
    return ordered


def evaluate(plan: Plan, base: DeviceList, selected: Sequence[int], dest: int | None) -> Evaluation:
    """変更の案を、今の機器一覧の写し（``base``）に当てて確かめる（何も書かない）。行ごとに単独で確かめ（行えない行は理由つき）、
    選んだ行だけを続けて当てて1回の直し（``operate``）にする（続けて当てて断られる行があれば、その行の理由にする）。"""
    dest_path = plan.dest_candidates[dest] if dest is not None and 0 <= dest < len(plan.dest_candidates) else None
    needs_dest = _needs_dest(plan)
    views: list[RowView] = []
    picked = tuple(index for index in dict.fromkeys(selected) if 0 <= index < len(plan.rows))
    # 複数台の削除：踏み台にされている機器も、使っている機器を一緒に選んでいれば断らない（使う側から先に消す。続けて当てる確かめが、最後の守り）
    deleting_together = {model.name_key(plan.rows[index].device) for index in picked} if plan.op == app_ops.DELETE_DEVICES else set()
    for row in plan.rows:
        error = ""
        result: EditResult | None = None
        if not (needs_dest and dest_path is None):
            try:
                result = _step(plan, row, dest_path)(base)
                if result.change.empty:
                    error, result = TEXT_UNCHANGED, None
            except EditError as exc:
                users = exc.extra.get("used_by") or ()
                if exc.code == "in_use" and row.index in picked and users and all(model.name_key(user) in deleting_together for user in users):
                    result = None
                else:
                    error = error_text(exc)
        views.append(_view_of(plan, row, base, result, error, dest_path))
    chosen = tuple(index for index in dict.fromkeys(selected) if 0 <= index < len(plan.rows))
    problem = ""
    if not chosen:
        problem = TEXT_PICK_ROW
    elif plan.exclusive and len(chosen) > 1:
        problem = "1つだけ選んでください"
    elif needs_dest and dest_path is None:
        problem = TEXT_PICK_PARENT if plan.op == app_ops.ADD_FOLDER else TEXT_PICK_DEST
    elif any(views[index].error for index in chosen):
        problem = "行えない行が選ばれています"
    ordered_rows = [plan.rows[index] for index in chosen]
    if plan.op == app_ops.DELETE_DEVICES:
        ordered_rows = _delete_order(base, ordered_rows)
    dest_views = tuple(DestView(index, _folder_label(path)) for index, path in enumerate(plan.dest_candidates))
    operate: Operate | None = None
    if not problem:
        steps = [_step(plan, row, dest_path) for row in ordered_rows]

        def run_steps(devices: DeviceList, steps: list[Operate] = steps) -> EditResult:
            current = devices
            changes: list[EditChange] = []
            for step in steps:
                result = step(current)
                current = result.devices
                changes.append(result.change)
            return EditResult(current, merge_changes(changes))

        operate = run_steps
        # 続けて当てて、断られる行があれば、その行の理由にする（例：同じ名前を2台に付ける）
        scratch = base
        for row, step in zip(ordered_rows, steps, strict=True):
            try:
                scratch = step(scratch).devices
            except EditError as exc:
                views[row.index] = replace(views[row.index], error=error_text(exc))
                problem, operate = "行えない行が選ばれています", None
                break
    contents = plan.op == app_ops.DELETE_FOLDER and any(views[index].settings_lost or views[index].note == TEXT_DELETE_WHOLE for index in chosen)
    return Evaluation(tuple(views), dest_views, problem, operate, chosen, dest_path, contents)


def initial_selection(plan: Plan, base: DeviceList, dest: int | None) -> tuple[int, ...]:
    """表を初めに出すときの選び方：``plan.preselected`` から、行えない行（今と同じ値で変わる所が無い・画面と同じ理由で断られる・続けて当てると断られる）を除く。
    除いた行が、ほかの行の断りの理由（例：同じ名前）だったときは、その行を除いた後でもう一度確かめる。チェックが外れて見える行を選んだままにしない。"""
    chosen = tuple(plan.preselected)
    for _ in range(len(plan.rows) + 1):
        evaluation = evaluate(plan, base, chosen, dest)
        kept = tuple(index for index in chosen if not evaluation.rows[index].error)
        if kept == chosen:
            return chosen
        chosen = kept
    return chosen


def execute_label(plan: Plan, evaluation: Evaluation, base: DeviceList) -> str:
    """［実行］ボタンの、何をするかの文（例：［3 台を移動］［2 台のホストを変更］［フォルダ「旧拠点」を中身ごと削除］）。"""
    count = max(1, len(evaluation.selected))
    op = plan.op
    if op == app_ops.EDIT_DEVICE:
        keys = [key for key, _ in plan.updates]
        if len(keys) == 1:
            return f"{count} 台の{FIELD_LABELS[keys[0]]}を変更"
        return f"{count} 台を編集"
    if op == app_ops.DUPLICATE_DEVICE:
        return "機器を複製"
    if op == app_ops.MOVE_DEVICES:
        return f"{count} 台を移動"
    if op == app_ops.DELETE_DEVICES:
        return f"{count} 台を削除"
    if op == app_ops.ADD_FOLDER:
        return "フォルダを作成"
    path = plan.rows[evaluation.selected[0]].path if evaluation.selected else ()
    shown = path[-1] if path else ""
    if op == app_ops.RENAME_FOLDER:
        return "フォルダの名前を変更"
    if op == app_ops.MOVE_FOLDER:
        return "フォルダを移動"
    if path and editing.folder_contents(base, path) != (0, 0):
        return f"フォルダ「{shown}」を中身ごと削除"
    return "フォルダを削除"


# ---------------------------------------------------------------- 戻すための記録


@dataclass(frozen=True)
class Touched:
    """直前の AI からの変更で触った物1つ（戻す計算の単位）。kind は device・folder。action は edited・moved・duplicated・deleted・added・renamed・folder_moved・folder_deleted。
    before・after は、実行の前と後の形（機器は全部の欄、フォルダは設定と登録コマンドを含み中の物を除いた形）。tree・tree_devices は、消したフォルダ全体（下のフォルダを含む元の形）と中の機器。
    device_saved・folder_saved は、消す前に保存した値（機器の置き場所・フォルダの設定。監査ログで確かめ済みの値）。"""

    kind: str
    action: str
    before_name: str = ""
    after_name: str = ""
    before: Device | None = None
    after: Device | None = None
    before_path: Path = ()
    after_path: Path = ()
    before_folder: Folder | None = None
    after_folder: Folder | None = None
    tree: Folder | None = None
    tree_devices: tuple[Device, ...] = ()
    device_saved: tuple[tuple[str, Any], ...] = ()
    folder_saved: tuple[tuple[Path, tuple[tuple[str, Any], ...]], ...] = ()


@dataclass(frozen=True)
class ListChange:
    """直前の AI からの機器一覧の変更（メモリの中だけ。アプリを終えると消える）。戻せるのは1回だけ。"""

    op: str
    touched: tuple[Touched, ...]
    task_id: str = ""


SavedLookup = Callable[[str, str], Any]


def _snapshot(folder: Folder | None) -> Folder | None:
    return reg.folder_snapshot(folder) if folder is not None else None


def _device_saved(devices: Sequence[Device], saved: SavedLookup) -> tuple[tuple[str, Any], ...]:
    return tuple((device.name, saved(values.device_place(device.name), values.D_FOLDER)) for device in devices)


def _folder_saved(base: DeviceList, path: Path, saved: SavedLookup) -> tuple[tuple[Path, tuple[tuple[str, Any], ...]], ...]:
    found = []
    for sub in editing.folder_tree_paths(base, path):
        place = values.folder_place(sub)
        pairs = tuple((setting, saved(place, setting)) for setting in values.FOLDER_SETTINGS if not values.is_neutral(setting, saved(place, setting)))
        if pairs:
            found.append((sub, pairs))
    return tuple(found)


def capture(plan: Plan, evaluation: Evaluation, base: DeviceList, saved: SavedLookup) -> tuple[Touched, ...]:
    """実行の前に、触る物の「前」を覚える（「後」は ``complete`` が、実行の後の機器一覧から足す）。"""
    touched: list[Touched] = []
    op = plan.op
    dest = evaluation.dest
    new_name_of = dict(plan.updates).get("name")
    for index in evaluation.selected:
        row = plan.rows[index]
        device = _find_device(base, row.device) if row.device else None
        if op == app_ops.EDIT_DEVICE and device is not None:
            touched.append(Touched("device", "edited", device.name, str(new_name_of or device.name), before=device))
        elif op == app_ops.MOVE_DEVICES and device is not None:
            touched.append(Touched("device", "moved", device.name, device.name, before=device))
        elif op == app_ops.DUPLICATE_DEVICE and device is not None:
            touched.append(Touched("device", "duplicated", device.name, plan.new_name))
        elif op == app_ops.DELETE_DEVICES and device is not None:
            touched.append(Touched("device", "deleted", device.name, "", before=device, device_saved=_device_saved((device,), saved)))
        elif op == app_ops.ADD_FOLDER:
            touched.append(Touched("folder", "added", after_path=(*(dest or ()), plan.new_name)))
        elif op == app_ops.RENAME_FOLDER:
            touched.append(Touched("folder", "renamed", before_path=row.path, after_path=(*row.path[:-1], plan.new_name), before_folder=_snapshot(base.folder(row.path))))
        elif op == app_ops.MOVE_FOLDER:
            touched.append(Touched("folder", "folder_moved", before_path=row.path, after_path=(*(dest or ()), row.path[-1]),
                                   before_folder=_snapshot(base.folder(row.path))))
        elif op == app_ops.DELETE_FOLDER:
            tree = base.folder(row.path)
            inside = editing.devices_in_folder(base, row.path)
            touched.append(Touched("folder", "folder_deleted", before_path=row.path, before_folder=_snapshot(tree), tree=copy.deepcopy(tree), tree_devices=inside,
                                   device_saved=_device_saved(inside, saved), folder_saved=_folder_saved(base, row.path, saved)))
    return tuple(touched)


def complete(touched: Sequence[Touched], after: DeviceList) -> tuple[Touched, ...]:
    """実行の後の機器一覧から、「後」の形を足す。"""
    done: list[Touched] = []
    for item in touched:
        if item.kind == "device":
            device = after.find_device(item.after_name) if item.after_name else None
            done.append(replace(item, after=device))
        else:
            folder = _snapshot(after.folder(item.after_path)) if item.after_path else None
            done.append(replace(item, after_folder=folder))
    return tuple(done)


# ---------------------------------------------------------------- 戻す計算


@dataclass(frozen=True)
class UndoStep:
    """戻す1つ（戻す物の種類と、その物の記録）。行う処理は ``apply_step``。line は、カードに出す「戻す変更の行」。"""

    kind: str
    line: str
    touched: Touched


@dataclass(frozen=True)
class ListUndoPlan:
    """戻す物（戻す変更の行と、行う手順）と、残す物（理由つきの文）。"""

    steps: tuple[UndoStep, ...] = ()
    keep: tuple[str, ...] = ()

    @property
    def lines(self) -> tuple[str, ...]:
        return tuple(step.line for step in self.steps)

    @property
    def empty(self) -> bool:
        return not self.steps


def _diff_line(before: Device, after: Device) -> str:
    """実行の後の機器を、前の値へ戻す変更の行（例：「sw1 のホスト 192.0.2.21 → 192.0.2.11」）。"""
    pieces = []
    for key in ("name", "host", "port", "kind", "platform", "username", "credential", "folder"):
        now, then = _device_value(after, key), _device_value(before, key)
        if now != then:
            pieces.append(f"{FIELD_LABELS[key]} {now} → {then}")
    return f"{after.name} の" + "、".join(pieces) if pieces else f"{after.name}（変わる所なし）"


def _restore_devices_step(devices: DeviceList, items: Sequence[Device], saved: Mapping[str, Any]) -> EditResult:
    """消した機器を戻す。消す前に保存した置き場所が、その機器のフォルダと同じ（確かめ済み）だった機器は、今と同じ置き場所の記録を書く。確かめ待ちだった機器は、
    消す前に保存した値へ戻す記録だけを書く（確かめ待ちのまま戻す。削除と戻しの2回押すだけで、確かめ済みにならないようにする）。"""
    result = editing.restore_devices(devices, items)
    confirmed: list[str] = []
    unconfirmed: list[tuple[str, Any]] = []
    for device in items:
        recorded = saved.get(model.name_key(device.name))
        if recorded == model.folder_text(device.folder):
            confirmed.append(device.name)
        else:
            unconfirmed.append((device.name, recorded))
    return EditResult(result.devices, replace(result.change, added=tuple(confirmed), restored_devices=tuple(unconfirmed)))


def apply_step(step: UndoStep, devices: DeviceList) -> EditResult:
    """戻す1つを、画面と同じ処理で行う（機器一覧の写しを受け取り、直した写しと記述を返す。誤りは ``EditError``）。"""
    item = step.touched
    if step.kind == "revert_device":
        assert item.before is not None
        return editing.update_device(devices, item.after_name, editing.device_to_raw(item.before))
    if step.kind == "remove_device":
        return editing.remove_device(devices, item.after_name)
    if step.kind == "restore_device":
        assert item.before is not None
        return _restore_devices_step(devices, (item.before,), {model.name_key(name): value for name, value in item.device_saved})
    if step.kind == "remove_folder":
        return editing.remove_folder(devices, item.after_path)
    if step.kind == "rename_back":
        return editing.rename_folder(devices, item.after_path, item.before_path[-1])
    if step.kind == "move_back":
        return editing.move_folder(devices, item.after_path, item.before_path[:-1])
    assert step.kind == "restore_folder" and item.tree is not None
    folder_result = editing.restore_folder_tree(devices, item.before_path[:-1], item.tree)
    saved_map = {model.name_key(name): value for name, value in item.device_saved}
    device_result = _restore_devices_step(folder_result.devices, _in_restore_order(item.tree_devices), saved_map)
    saved_folders = dict(item.folder_saved)
    settings: list[FolderSettingsChange] = []
    scratch = DeviceList(roots=[item.tree], devices=[])
    for sub in sorted(scratch.folder_paths(), key=lambda path: (-len(path), path)):
        folder = scratch.folder(sub)
        full = (*item.before_path[:-1], *sub)
        shown = _folder_items(folder) if folder is not None else ()
        saved_items = tuple((setting, value) for setting, value in saved_folders.get(full, ()) if setting in values.FOLDER_SETTINGS)
        if shown or saved_items:
            settings.append(FolderSettingsChange(full, shown, True, saved_items))
    change = merge_changes([folder_result.change, device_result.change])
    return EditResult(device_result.devices, replace(change, folder_settings=tuple(settings)))


def _in_restore_order(items: Sequence[Device]) -> tuple[Device, ...]:
    """踏み台にされている機器を先に戻す（踏み台の確認が、戻す先に先に要るため）。"""
    pending = list(items)
    ordered: list[Device] = []
    while pending:
        names = {model.name_key(device.name) for device in pending}
        for device in pending:
            if not any(model.name_key(jump) in names and model.name_key(jump) != model.name_key(device.name) for jump in device.jump_hosts):
                ordered.append(device)
                pending.remove(device)
                break
        else:
            ordered.extend(pending)
            break
    return tuple(ordered)


def _gone(name: str) -> str:
    return f"機器「{name}」は、もう機器一覧にありません（戻す物がありません）"


def _changed(name: str) -> str:
    return f"機器「{name}」は、実行の後に直されているため、残します"


def _folder_changed(path: Path) -> str:
    return f"フォルダ「{model.folder_text(path)}」は、実行の後に直されているため、残します"


def _plan_step(item: Touched, scratch: DeviceList) -> UndoStep | str:
    """物1つを戻せるか。戻せるなら戻す1つ、残すなら理由の文。"""
    if item.kind == "device":
        current = scratch.find_device(item.after_name) if item.after_name else None
        if item.action in ("edited", "moved"):
            if current is None:
                return _gone(item.after_name)
            if current != item.after or item.before is None:
                return _changed(item.after_name)
            return UndoStep("revert_device", _diff_line(item.before, current), item)
        if item.action == "duplicated":
            if current is None:
                return _gone(item.after_name)
            if current != item.after:
                return _changed(item.after_name)
            return UndoStep("remove_device", f"複製した機器 {item.after_name} を削除", item)
        assert item.before is not None
        if scratch.find_device(item.before_name) is not None:
            return f"機器「{item.before_name}」と同じ名前の機器が今あるため、戻しません"
        return UndoStep("restore_device", f"削除した機器 {item.before_name} を戻す（{model.folder_text(item.before.folder)}）", item)
    if item.action == "folder_deleted":
        if scratch.folder(item.before_path) is not None:
            return f"フォルダ「{model.folder_text(item.before_path)}」と同じ道のフォルダが今あるため、戻しません"
        text = (f"削除したフォルダ {model.folder_text(item.before_path)} を、中の機器 {len(item.tree_devices)} 台・"
                f"下のフォルダ {max(0, len(list(DeviceList(roots=[item.tree], devices=[]).folder_paths())) - 1) if item.tree is not None else 0} 個ごと戻す")
        return UndoStep("restore_folder", text, item)
    folder = scratch.folder(item.after_path)
    if folder is None:
        return f"フォルダ「{model.folder_text(item.after_path)}」は、もう機器一覧にありません（戻す物がありません）"
    if _snapshot(folder) != item.after_folder:
        return _folder_changed(item.after_path)
    if item.action == "added":
        if folder.children or editing.devices_in_folder(scratch, item.after_path):
            return f"フォルダ「{model.folder_text(item.after_path)}」は、中にほかの機器かフォルダがあるため、残します"
        return UndoStep("remove_folder", f"作成したフォルダ {model.folder_text(item.after_path)} を削除", item)
    if item.action == "renamed":
        return UndoStep("rename_back", f"フォルダ {model.folder_text(item.after_path)} の名前を {item.before_path[-1]} に戻す", item)
    return UndoStep("move_back", f"フォルダ {model.folder_text(item.after_path)} を {_folder_label(item.before_path[:-1])} へ戻す", item)


def plan_list_undo(change: ListChange, current: DeviceList) -> ListUndoPlan:
    """直前の AI からの変更で触った物のうち、今も実行した後の形のままの物だけを戻す物にする。実行の後に人の手で変わっていた物は残す（何を残したかを理由と一緒に返す）。
    戻す順は、触った順の逆。戻す1つごとに、今の機器一覧の写しに当てて確かめ、画面と同じ理由で断られる物も残す。"""
    scratch = copy.deepcopy(current)
    steps: list[UndoStep] = []
    keep: list[str] = []
    for item in reversed(change.touched):
        decided = _plan_step(item, scratch)
        if isinstance(decided, str):
            keep.append(decided)
            continue
        try:
            scratch = apply_step(decided, scratch).devices
        except EditError as exc:
            keep.append(f"{decided.line}：戻せないため、残します（{error_text(exc)}）")
            continue
        steps.append(decided)
    return ListUndoPlan(tuple(steps), tuple(keep))


def undo_operate(plan: ListUndoPlan) -> Operate:
    """戻す物を、画面と同じ処理をまとめた1回の直しにする（共通の流れ：監査ログが先 → devices.json）。"""

    def operate(devices: DeviceList) -> EditResult:
        current = devices
        changes: list[EditChange] = []
        for step in plan.steps:
            result = apply_step(step, current)
            current = result.devices
            changes.append(result.change)
        return EditResult(current, merge_changes(changes))

    return operate


__all__ = [
    "MARK_FOLDER_SETTINGS",
    "MARK_RULES",
    "NOTE_CONFIRM",
    "TEXT_NOT_IN_REQUEST",
    "DestView",
    "Evaluation",
    "ListChange",
    "ListUndoPlan",
    "NewValues",
    "Plan",
    "Row",
    "RowView",
    "Touched",
    "UndoStep",
    "apply_step",
    "build_plan",
    "capture",
    "check_new_values",
    "complete",
    "error_text",
    "evaluate",
    "execute_label",
    "folder_settings_removed",
    "in_request",
    "initial_selection",
    "merge_changes",
    "plan_list_undo",
    "undo_operate",
]
