"""機器一覧を画面で直したときに、監査ログへ残す中身を決める（REQ-28。ADR-0005 決定4）。**書き込みはしない**（書くのは change.py）。

機器一覧を直す処理（settings/devices/editing.py）が返す「何が起きたか」（``EditChange``）と、最後に画面で保存した値（history.py）から、
書く記録の並び（``AuditRecord``）を作る。

- 機器を足す・複製する：機器の置き場所の記録（``device_placed``。入口は画面、source は ``screen``）。確認の窓は出さない
  （REQ-25 の回答：取り込みと画面で足した機器は、置き場所を記録する）
- 機器のフォルダを移す：保護された設定の変更（場所 ``device:機器名``、名前 ``folder``、前は保存した置き場所、後は移す先）
- 機器の名前を変える：保存した置き場所を新しい名前へ引き継ぐ。**引き継ぐのは保存した値**（ファイルの値は使わない）ので、
  手で移されて確かめ待ちの機器は、名前を変えただけでは確かめ済みにならない。記録が無い機器は何も書かない。古い名前の記録は「無し」にする
- 機器を消す：置き場所の記録を「無し」にする（あとで同じ名前の機器を手で足しても、古い記録が使われないように）
- フォルダの名前を変える：下のフォルダを含めて、保存した値（許可・必ず承認の4つ・自動許可・REQ-63 の常に承認と AI のシェルの2つの設定）を
  新しいパスへ引き継ぎ、古いパスは「引き継ぐ」（常に承認は空の並び）に戻す。保存した置き場所が古いパスの下にある機器は、新しいパスへ引き継ぐ
- フォルダを足す・消す：そのパスに古い記録が残っていれば「引き継ぐ」に戻す（手で同じパスのフォルダを作ったときに、古い許可が使われないように）
- 古い置き場所の記録が効いてしまわないようにする：記録の無い機器の名前を、記録だけが残る名前（手で消した機器）に変えるときは、その名前の記録を
  「無し」にする。フォルダを足す・消す・名前を変えるときは、そのパス（とその下。名前を変えるときは新しいパス）を指す機器の置き場所の記録を
  「無し」にする（どれも今は効いていない記録なので、効く値は変わらず、確認は要らない）
- 聞く形：機器の聞く形の前と後が違えば、保護された設定の変更（名前は ``login_prompts.username``・``login_prompts.password``。
  値は形の並び）
- フォルダの聞く形（REQ-34。CLI の ``devices login-prompts --folder``。画面には無い操作）：取り込みと同じ「場所 ``folder:…``・名前 ``login_prompts.username`` /
  ``login_prompts.password``」の形で、前と後が違う分だけ書く（親を引き継ぐ値は ``"inherit"``）

名前の引き継ぎ・戻すための記録は、効く値を変えない（確認の窓は出さない）。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from commandpilot.safety.audit.kinds import REQUESTED_BY
from commandpilot.safety.protected import detect, values
from commandpilot.safety.protected.guard import Effective
from commandpilot.safety.protected.values import Key, Value
from commandpilot.settings.devices import model
from commandpilot.settings.devices.editing import EditChange, PromptChange
from commandpilot.settings.devices.model import INHERIT, DeviceList

SOURCE_SCREEN: Final = "screen"
SOURCE_IMPORT: Final = "import"  # REQ-78：画面の「機器一覧を取り込む…」で足した機器（入口は画面。CLI の取り込みと同じ出どころ）
D_LOGIN_USERNAME: Final = "login_prompts.username"
D_LOGIN_PASSWORD: Final = "login_prompts.password"

KIND_PLACED: Final = "device_placed"
KIND_IMPORTED: Final = "devices_imported"  # 機器一覧の取り込み（件数だけ。効く値の計算には使わない）
KIND_CHANGED: Final = "protected_setting_changed"
KIND_FOLDER_MOVED: Final = "folder_moved"  # REQ-30：フォルダを別のフォルダの中へ移した（記録するだけ。効く値の計算には使わない）


@dataclass(frozen=True)
class AuditRecord:
    """監査ログに書く1行（``kind`` と、表に合う欄）。"""

    kind: str
    payload: Mapping[str, Any] = field(default_factory=dict)


def _changed(place: str, setting: str, before: Value, after: Value) -> AuditRecord:
    return AuditRecord(KIND_CHANGED, {"place": place, "setting": setting, "before": before, "after": after})


def prompt_added(change: PromptChange) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """前に無かった形（ユーザー名用, パスワード用）。"""
    return (tuple(p for p in change.after.username if p not in change.before.username),
            tuple(p for p in change.after.password if p not in change.before.password))


def _placements_under(pre: Effective, root: tuple[str, ...]) -> list[tuple[str, str, tuple[str, ...]]]:
    """保存した置き場所が、そのパスかその下を指す機器（機器の場所の文字, 保存した値, そのパス）。ファイルの機器かどうかは問わない。"""
    found: list[tuple[str, str, tuple[str, ...]]] = []
    for (place, setting), value in pre.saved.recorded.items():
        name = values.parse_device_place(place)
        if name is None or setting != values.D_FOLDER or not isinstance(value, str):
            continue
        try:
            path = model.parse_folder_path(value)
        except model.FieldError:
            continue
        if path[: len(root)] == root:
            device = pre.devices.find_device(name)
            found.append((values.device_place(device.name if device is not None else name), value, path))
    return found


def build_records(pre: Effective, change: EditChange, new_devices: DeviceList,
                  source: str = SOURCE_SCREEN, requested_by: str | None = None) -> tuple[AuditRecord, ...]:
    """書く記録の並び。``pre`` は直す前の効く値（保存した値を含む）。``requested_by``（REQ-97）は、AI から頼まれた登録・戻しの印（``ai``）。
    あれば、置き場所の記録（device_placed）と保護された設定の変更の記録（protected_setting_changed）に、同じ名前の欄で入れる。無ければ欄を作らない。"""
    saved = pre.saved
    records: list[AuditRecord] = []
    if change.imported is not None:  # 機器一覧の取り込み：件数だけの記録を最初に1件（機器の名前は、下の device_placed が1台ずつ残す）
        added, folders_added, changed, skipped = change.imported
        records.append(AuditRecord(KIND_IMPORTED, {"added": added, "changed": changed, "folders_added": folders_added, "skipped": skipped}))
    old_of = {model.name_key(new): old for old, new in change.renamed}
    moved_names = {model.name_key(name) for name, _, _ in change.moved}

    # フォルダを別のフォルダの中へ移す（REQ-30）：最初に、フォルダ自体の移動を1件。そのあと、下のフォルダを含めて保存した値（許可・必ず承認・
    # 自動許可）を新しいパスへ引き継ぎ、古いパスは「引き継ぐ」に戻す（名前を変えるときと同じやり方）。中の機器は、下の「機器を移す」で
    # 1台ずつ記録する（置き場所の記録は1台につき1件。名前の引き継ぎの記録とは重ねない）
    if change.folders_moved:
        root_old, root_new = change.folders_moved[0]
        records.append(AuditRecord(KIND_FOLDER_MOVED, {"old_path": model.folder_text(root_old), "new_path": model.folder_text(root_new)}))
        for old, new in change.folders_moved:
            old_place, new_place = values.folder_place(old), values.folder_place(new)
            for setting in values.FOLDER_SETTINGS:
                carried, stale = saved.get(old_place, setting), saved.get(new_place, setting)
                if not detect.same_value(carried, stale):
                    records.append(_changed(new_place, setting, stale, carried))
                if saved.has(old_place, setting) and not values.is_neutral(setting, carried):
                    records.append(_changed(old_place, setting, carried, values.neutral_value(setting)))
        # 機器が一覧に無いまま、保存した置き場所だけが残っているもの（手で消した機器）：新しいパスへ引き継ぎ、新しいパスを指していた古い記録は「無し」にする
        for device_place, value, _ in _placements_under(pre, root_new):
            if model.name_key(values.parse_device_place(device_place) or "") not in moved_names:
                records.append(_changed(device_place, values.D_FOLDER, value, None))
        for device_place, value, path in _placements_under(pre, root_old):
            if model.name_key(values.parse_device_place(device_place) or "") not in moved_names:
                records.append(_changed(device_place, values.D_FOLDER, value, model.folder_text((*root_new, *path[len(root_old):]))))

    # フォルダの名前を変える
    for old, new in change.folders_renamed:
        old_place, new_place = values.folder_place(old), values.folder_place(new)
        for setting in values.FOLDER_SETTINGS:
            carried, stale = saved.get(old_place, setting), saved.get(new_place, setting)
            if not detect.same_value(carried, stale):
                records.append(_changed(new_place, setting, stale, carried))
            if saved.has(old_place, setting) and not values.is_neutral(setting, carried):
                records.append(_changed(old_place, setting, carried, values.neutral_value(setting)))
    if change.folders_renamed:
        root_old, root_new = change.folders_renamed[0]
        # 新しいパスを指したまま残っている古い置き場所の記録は「無し」にする（同じパスのフォルダを作り直しても、古い記録が効かないように）
        for device_place, value, _ in _placements_under(pre, root_new):
            records.append(_changed(device_place, values.D_FOLDER, value, None))
        for device_place, value, path in _placements_under(pre, root_old):
            records.append(_changed(device_place, values.D_FOLDER, value, model.folder_text((*root_new, *path[len(root_old):]))))

    # フォルダを足す・消す：古い記録が残っていれば「引き継ぐ」に戻す。そのパス（とその下）を指す機器の置き場所の記録は「無し」にする
    # （手で移された機器の記録が消したフォルダを指したまま残り、同じフォルダを足し直したときに効いてしまわないように）
    for path in (*change.folders_added, *change.folders_removed):
        place = values.folder_place(path)
        for setting in values.FOLDER_SETTINGS:
            if saved.has(place, setting) and not values.is_neutral(setting, saved.get(place, setting)):
                records.append(_changed(place, setting, saved.get(place, setting), values.neutral_value(setting)))
        for device_place, value, _ in _placements_under(pre, path):
            records.append(_changed(device_place, values.D_FOLDER, value, None))

    # REQ-98：中身ごと消したフォルダを戻すとき、上の「フォルダを足す」が「引き継ぐ」に戻した後に、消す前に保存した値（監査ログで確かめ済みの値）へ戻す記録を書く
    # （消す前と同じ値が効くようにするため。ファイルの値だけを戻して保存した値を戻さないと、手での書き換えと見なされて安全側の値で動く）
    for item in change.folder_settings:
        if not item.restored:
            continue
        place = values.folder_place(item.path)
        for setting, value in item.saved:
            if not values.is_neutral(setting, value):
                records.append(_changed(place, setting, values.neutral_value(setting), value))

    # 機器の名前を変える：保存した置き場所を新しい名前へ引き継ぐ（移すときは、移す記録が前の値に使う）
    for old, new in change.renamed:
        if model.name_key(old) == model.name_key(new):
            continue  # 大文字・小文字だけの違い。同じ記録を指す
        recorded = saved.get(values.device_place(old), values.D_FOLDER)
        if not isinstance(recorded, str):
            # 古い名前に記録が無い（手で足した機器）。新しい名前に古い記録が残っていれば「無し」にする（手で消した機器の記録が、
            # 名前を変えただけで確かめ済みとして効いてしまわないように）。残っていなければ何も書かない
            stale = saved.get(values.device_place(new), values.D_FOLDER)
            if isinstance(stale, str) and model.name_key(new) not in moved_names:
                records.append(_changed(values.device_place(new), values.D_FOLDER, stale, None))
            continue
        if model.name_key(new) not in moved_names:
            records.append(_changed(values.device_place(new), values.D_FOLDER,
                                    saved.get(values.device_place(new), values.D_FOLDER), recorded))
        records.append(_changed(values.device_place(old), values.D_FOLDER, recorded, None))

    # 機器を足す
    for name in change.added:
        device = new_devices.find_device(name)
        if device is not None:
            records.append(AuditRecord(KIND_PLACED, {"device": device.name, "folder": model.folder_text(device.folder),
                                                     "source": source}))

    # REQ-98：戻した機器のうち、消す前の置き場所が確かめ待ちだったもの：足したときの「確かめ済み」の記録は書かず、消す前に保存した値へ戻す記録だけを書く
    # （削除と戻しの2回押すだけで、確かめ待ちの機器が確かめ済みにならないようにする。記録が無かった機器は何も書かず、記録が無いまま戻る）
    for name, previous_value in change.restored_devices:
        if previous_value is None:
            continue
        place = values.device_place(name)
        current_value = saved.get(place, values.D_FOLDER)
        if current_value != previous_value:
            records.append(_changed(place, values.D_FOLDER, current_value, previous_value))

    # 機器を移す
    for name, _, to in change.moved:
        previous = old_of.get(model.name_key(name), name)
        records.append(_changed(values.device_place(name), values.D_FOLDER,
                                saved.get(values.device_place(previous), values.D_FOLDER), model.folder_text(to)))

    # 機器を消す：置き場所の記録を「無し」にする
    for name in change.removed:
        recorded = saved.get(values.device_place(name), values.D_FOLDER)
        if recorded is not None:
            records.append(_changed(values.device_place(name), values.D_FOLDER, recorded, None))

    # 聞く形
    for item in change.prompts:
        place = values.device_place(item.device)
        for setting, before, after in ((D_LOGIN_USERNAME, item.before.username, item.after.username),
                                       (D_LOGIN_PASSWORD, item.before.password, item.after.password)):
            if before != after:
                records.append(_changed(place, setting, list(before), list(after)))
    # フォルダの聞く形（REQ-34）。取り込み（REQ-32。change.plan_import）と同じ「場所・名前」の形で残す。親を引き継ぐときの値は "inherit"
    for path, before_prompts, after_prompts in change.folder_prompts:
        place = values.folder_place(path)
        for setting, part in ((D_LOGIN_USERNAME, "username"), (D_LOGIN_PASSWORD, "password")):
            before_value, after_value = folder_prompt_value(before_prompts, part), folder_prompt_value(after_prompts, part)
            if before_value != after_value:
                records.append(_changed(place, setting, before_value, after_value))
    if requested_by is not None:  # REQ-97：AI から頼まれた登録・戻しの記録だけに、印の欄を付ける（ほかの記録には欄を作らない）。REQ-98：フォルダの移動の記録にも付ける
        return tuple(
            AuditRecord(r.kind, {**r.payload, REQUESTED_BY: requested_by}) if r.kind in (KIND_PLACED, KIND_CHANGED, KIND_FOLDER_MOVED) else r for r in records)
    return tuple(records)


def folder_prompt_value(prompts: model.LoginPrompts | None, part: str) -> Value:
    """フォルダの聞く形の、監査ログに書く値（引き継ぐなら "inherit"、自分の形なら形の並び）。"""
    if prompts is None:
        return INHERIT
    return list(prompts.username if part == "username" else prompts.password)


def overlay(recorded: Mapping[Key, Value], records: tuple[AuditRecord, ...]) -> dict[Key, Value]:
    """保存した値に記録を重ねた表（書いたあとの保存した値）。"""
    result = dict(recorded)
    for record in records:
        payload = record.payload
        if record.kind == KIND_PLACED:
            result[values.key_of(values.device_place(str(payload["device"])), values.D_FOLDER)] = payload["folder"]
        elif record.kind == KIND_CHANGED:
            result[values.key_of(str(payload["place"]), str(payload["setting"]))] = payload["after"]
    return result
