"""起動時の、手での書き換えの検出（REQ-25。ADR-0005 決定4）。

ファイル（config.toml・devices.json）の保護された値と、最後に画面で保存した値（監査ログ。history.py）を比べて、違う所を挙げる。

- config とフォルダの値：違えばすべて挙げる
- 機器の置き場所：ファイルの置き場所で効く値が、保存した側より**下がるときだけ**挙げる（記録の無い機器・手で移した機器）。
  取り込み（CLI）と画面で置いた機器は ``device_placed`` が記録されているので、見つからない
- プロファイルごとの「PC 内の LLM」の印（REQ-72。llm-usage.toml の local_llm）：ファイルの値と保存した値が違えば挙げる。
  ファイルが真で保存した値が偽のときが「下げる書き換え」（画面・CLI で確かめるまで効かない）。ファイルに書いてあって保存した値が真のプロファイルが
  ファイルで偽になった（印を手で消した）ときは、上げる書き換え（すぐ効く）
- ファイルに無い場所（手で消したフォルダなど）は挙げない
- 1件ごとに ``protected_setting_manual_edit_found``（場所・名前・保存した値・見つけた値）を監査ログに書く。同じ内容を
  すでに書いてあれば、もう一度は書かない（起動のたびに行が増えないように）。**書けなくても、画面には知らせる**（書けなかったことを添える）
- 下げたのか上げたのかの印を付ける。下げた値は、画面で確かめるまで効かない（guard.py）。上げた値はすぐ効く
"""

from __future__ import annotations

from dataclasses import dataclass, field

from commandpilot.safety.audit import AuditError, AuditLog
from commandpilot.safety.protected import guard, values
from commandpilot.safety.protected.guard import Effective
from commandpilot.safety.protected.values import Value
from commandpilot.settings.devices import model


@dataclass(frozen=True)
class ManualEdit:
    place: str
    setting: str
    saved: Value  # 最後に画面で保存した値（記録が無ければ初期値）
    found: Value  # ファイルにあった値
    lowered: bool  # 安全を下げる書き換え（画面で確かめるまで効かない）

    def as_dict(self) -> dict[str, object]:
        return {"place": self.place, "setting": self.setting, "saved": self.saved, "found": self.found,
                "lowered": self.lowered}


@dataclass(frozen=True)
class Detection:
    edits: tuple[ManualEdit, ...] = ()
    write_error: str = ""  # 監査ログに書けなかったとき、その理由
    written: int = 0  # 今回書いた行の数
    notes: list[str] = field(default_factory=list)


def same_value(a: Value, b: Value) -> bool:
    """文字の並びは順を問わず同じとみなす（許可するプロファイルの並べ替えは書き換えではない）。"""
    if isinstance(a, list) and isinstance(b, list):
        return sorted(a) == sorted(b)
    if isinstance(a, bool) != isinstance(b, bool):  # True と 1 を同じにしない
        return False
    return a == b


def find_manual_edits(effective: Effective) -> list[ManualEdit]:
    """ファイルの値と保存した値の違い（書き込みはしない）。"""
    saved = effective.saved
    edits: list[ManualEdit] = []

    # config.toml
    lowered_config = set(guard.lowered_global(effective.saved_global, effective.file_global))
    for name, found in values.config_values(effective.config.safety).items():
        before = saved.get(values.CONFIG_PLACE, name)
        if not same_value(before, found):
            edits.append(ManualEdit(values.CONFIG_PLACE, name, before, found, name in lowered_config))

    # フォルダ（ファイルにあるフォルダだけ）
    for path in effective.devices.folder_paths():
        folder = effective.devices.folder(path)
        assert folder is not None
        place = values.folder_place(path)
        lowered_here = _lowered_in_subtree(effective, path)
        for name, found in values.folder_values(folder).items():
            before = saved.get(place, name)
            if not same_value(before, found):
                edits.append(ManualEdit(place, name, before, found, name in lowered_here))

    # プロファイルごとの「PC 内の LLM」の印（ファイルと、保存した記録の両方にある id）
    local_ids = set(effective.llm_local_file)
    for key in effective.saved.recorded:
        profile_id = values.parse_llm_profile_place(key[0])
        if profile_id is not None and key[1] == values.P_LOCAL:
            local_ids.add(profile_id)
    for profile_id in sorted(local_ids):
        place = values.llm_profile_place(profile_id)
        before = effective.saved.get(place, values.P_LOCAL)
        found = effective.llm_local_file.get(profile_id, False) is True
        if not same_value(before, found):
            edits.append(ManualEdit(place, values.P_LOCAL, before, found, found and before is not True))

    # コマンドの分類の上書き（REQ-84。user-rules/overrides.json。ファイルと、保存した記録のどちらかにある機種）。ファイルの値が保存した値より軽くなる
    # （弱める上書きを手で足した・重くする上書きを手で消した）ときが「下げる書き換え」（画面・CLI で確かめるまで効かない）
    rule_oses = set(effective.rules_file)
    for key in effective.saved.recorded:
        os_kind = values.parse_rules_place(key[0])
        if os_kind is not None and key[1] == values.R_OVERRIDES:
            rule_oses.add(os_kind)
    for os_kind in sorted(rule_oses):
        place = values.rules_place(os_kind)
        before = saved.get(place, values.R_OVERRIDES)
        found_items = effective.rule_overrides_file(os_kind)
        found = values.overrides_value(found_items)
        if not same_value(before, found):
            edits.append(ManualEdit(place, values.R_OVERRIDES, before, found, bool(effective.rule_overrides_pending(os_kind))))

    # 機器の置き場所（下がるときだけ）
    for device in effective.devices.devices:
        recorded = saved.get(values.device_place(device.name), values.D_FOLDER)
        if _is_same_folder(recorded, device.folder):
            continue
        file_eff, saved_eff, _ = effective.device_effs(device)
        if guard.lowered_dimensions(saved_eff, file_eff):
            edits.append(ManualEdit(values.device_place(device.name), values.D_FOLDER,
                                    recorded if isinstance(recorded, str) else None,
                                    model.folder_text(device.folder), True))
    return edits


def _is_same_folder(recorded: Value, path: tuple[str, ...]) -> bool:
    if not isinstance(recorded, str):
        return False
    try:
        return model.parse_folder_path(recorded) == path
    except model.FieldError:
        return False


def _lowered_in_subtree(effective: Effective, path: tuple[str, ...]) -> set[str]:
    """そのフォルダの値の書き換えで、そのフォルダかその下のどこかで効く値が下がる項目。"""
    lowered: set[str] = set()
    for sub in values.iter_subtree(effective.devices, path):
        view = effective.folder_view(sub)
        if view is not None:
            lowered.update(guard.lowered_dimensions(view.saved_eff, view.file_eff))
    return lowered


def detect_and_record(effective: Effective, audit: AuditLog | None) -> Detection:
    """手での書き換えを見つけて、監査ログに記録する。書けなくても見つけた分は返す（``write_error`` に理由）。"""
    edits = find_manual_edits(effective)
    if not edits:
        return Detection()
    pending = [edit for edit in edits if not _already_reported(effective, edit)]
    written = 0
    error = ""
    if pending:
        if audit is None:
            error = "監査ログの場所が決まっていないので、手での書き換えを記録できませんでした"
        else:
            for edit in pending:
                try:
                    audit.record("protected_setting_manual_edit_found", place=edit.place, setting=edit.setting,
                                 saved=edit.saved, found=edit.found)
                except AuditError as exc:
                    error = f"手での書き換えを監査ログに記録できませんでした（{exc}）"
                    break
                written += 1
    return Detection(edits=tuple(edits), write_error=error, written=written)


def _already_reported(effective: Effective, edit: ManualEdit) -> bool:
    reported = effective.saved.reported.get(values.key_of(edit.place, edit.setting))
    return reported is not None and same_value(reported[0], edit.saved) and same_value(reported[1], edit.found)
