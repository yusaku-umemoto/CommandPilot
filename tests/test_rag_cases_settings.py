"""機器のフォルダに結ぶ「RAG で検索する案件」（REQ-75。ADR-0039 決定3）：値・保存・効く値・広げる変更の確認・取り込み。値はすべて架空。

- 値の型と名前の確かめ（1か所）・機器一覧（devices.json）への読み書き（省ける欄。schema_version は "1" のまま）
- 効く値：機器 → フォルダ → 親。いちばん上まで引き継ぐなら「なし」。ファイルの値と保存した値の共通部分
- 広げる変更（案件が増える・「なし」から変える）は確認の画面を通り、監査ログ protected_setting_changed を先に書く。狭める変更は確認なし
- 手での書き換えは画面で確かめるまで効かない
- 設定の書き出し・取り込み（.cpconf）：機器一覧の形のまま入り、取り込みの確認に「広げる変更」として出る
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.pilot_call import rag as rag_call
from commandpilot.safety.audit import AuditError, AuditLog
from commandpilot.safety.protected import change, describe, detect, guard, operations, values
from commandpilot.safety.protected.change import ChangeError
from commandpilot.safety.transfer import importing
from commandpilot.safety.transfer.exporting import export_config
from commandpilot.settings import rag_cases
from commandpilot.settings.config import Config
from commandpilot.settings.devices import editing, model
from commandpilot.settings.devices.store import DevicesFileError, load_devices, save_devices, to_data
from commandpilot.settings.rag_cases import CASES_INHERIT, CASES_NONE, RagCases
from commandpilot.settings.transfer import bundle as bundles
from tests.protected_support import World, sample_devices
from tests.transfer_support import FAST_KDF, NOW, PASSPHRASE, Home

CASE_A = "顧客A_本社"
CASE_B = "顧客B_データセンター"
CASE_C = "customer-c"
TOKYO = ("東京",)
HQ = ("東京", "本社")
CORE = ("東京", "本社", "コア")
OSAKA = ("大阪",)


def bind(devices: model.DeviceList, path: tuple[str, ...], *names: str) -> None:
    folder = devices.folder(path)
    assert folder is not None
    folder.rag_cases = rag_cases.cases_of(list(names))


@pytest.fixture
def world(tmp_path: Path) -> World:
    w = World(tmp_path)
    w.write_devices()
    w.write_config(Config())
    w.confirm_everything()
    return w


def folder_place(path: tuple[str, ...]) -> str:
    return values.folder_place(path)


def set_cases(world: World, path: tuple[str, ...], value) -> change.ChangePlan:
    return operations.plan_rag_cases(world.paths, model.folder_text(path), value)


def apply_cases(world: World, path: tuple[str, ...], value) -> change.ChangePlan:
    plan = set_cases(world, path, value)
    change.apply_plan(world.paths, plan, world.log())
    return plan


def effective_cases(world: World, device: str) -> tuple[str, ...]:
    safety = world.effective().device_by_name(device)
    assert safety is not None
    return safety.rag_cases


def rag_lines(world: World) -> list[dict]:
    return [e["payload"] for e in world.audit_entries()
            if e["kind"] == "protected_setting_changed" and e["payload"]["setting"] == values.F_RAG_CASES]


# ---- 値の型・名前の確かめ ----


def test_case_name_check_is_in_one_place_and_the_rag_call_uses_it():
    assert rag_call.valid_case_name is rag_cases.valid_case_name
    for name in ("顧客A", "a b", "x" * 240):
        assert rag_cases.valid_case_name(name)
    for name in ("", "   ", "x" * 241, "a/b", "a\\b", ".hidden", "_tmp", "a\nb", "a​b", None, 3):
        assert not rag_cases.valid_case_name(name)


def test_the_names_must_be_one_to_twenty_distinct_valid_names():
    assert rag_cases.check_case_names([CASE_A, CASE_B]) == (CASE_A, CASE_B)
    assert len(rag_cases.check_case_names([f"c{n}" for n in range(rag_cases.MAX_CASES)])) == 20
    for bad in ([], [f"c{n}" for n in range(21)], [CASE_A, CASE_A], ["a/b"], "none", None):
        with pytest.raises(ValueError):
            rag_cases.check_case_names(bad)


def test_the_value_type_has_three_modes_and_only_a_list_has_names():
    assert CASES_INHERIT.mode == "inherit" and CASES_NONE.mode == "none"
    with pytest.raises(ValueError):
        RagCases("none", (CASE_A,))
    with pytest.raises(ValueError):
        RagCases("list", ())
    with pytest.raises(ValueError):
        RagCases("all")
    assert rag_cases.cases_of([]) == CASES_NONE
    assert rag_cases.cases_value(rag_cases.cases_of([CASE_A])) == [CASE_A]
    assert rag_cases.cases_value(CASES_NONE) == "none" and rag_cases.cases_value(CASES_INHERIT) == "inherit"


def test_a_saved_value_that_cannot_be_read_is_inherit():
    assert rag_cases.cases_from_value("inherit") == CASES_INHERIT
    assert rag_cases.cases_from_value("none") == CASES_NONE
    assert rag_cases.cases_from_value([CASE_A, CASE_B]) == RagCases("list", (CASE_A, CASE_B))
    for bad in (None, 3, True, [], [CASE_A, CASE_A], ["a/b"], [1], "all", "x"):
        assert rag_cases.cases_from_value(bad) == CASES_INHERIT


# ---- devices.json ----


def test_the_file_keeps_schema_version_1_and_writes_the_field_only_when_not_inherit(tmp_path: Path):
    devices = sample_devices()
    bind(devices, TOKYO, CASE_A, CASE_B)
    devices.folder(OSAKA).rag_cases = CASES_NONE  # type: ignore[union-attr]
    data = to_data(devices)
    assert data["schema_version"] == "1"
    tokyo, osaka = data["folders"]
    assert tokyo["rag_cases"] == [CASE_A, CASE_B] and osaka["rag_cases"] == "none"
    assert "rag_cases" not in tokyo["folders"][0]  # 継承は書かない
    path = tmp_path / "devices.json"
    save_devices(path, devices)
    again = load_devices(path)
    assert again.folder(TOKYO).rag_cases == RagCases("list", (CASE_A, CASE_B))  # type: ignore[union-attr]
    assert again.folder(OSAKA).rag_cases == CASES_NONE  # type: ignore[union-attr]
    assert again.folder(HQ).rag_cases == CASES_INHERIT  # type: ignore[union-attr]


def test_an_old_file_without_the_field_reads_as_inherit(tmp_path: Path):
    path = tmp_path / "devices.json"
    save_devices(path, sample_devices())
    text = path.read_text("utf-8")
    assert "rag_cases" not in text
    assert load_devices(path).folder(TOKYO).rag_cases == CASES_INHERIT  # type: ignore[union-attr]


@pytest.mark.parametrize("bad", ["all", "x", 3, [], [CASE_A, CASE_A], ["a/b"], [f"c{n}" for n in range(21)], [CASE_A, 1], True])
def test_a_bad_value_in_the_file_is_refused_with_the_place(tmp_path: Path, bad):
    path = tmp_path / "devices.json"
    save_devices(path, sample_devices())
    data = json.loads(path.read_text("utf-8"))
    data["folders"][0]["rag_cases"] = bad
    path.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    with pytest.raises(DevicesFileError) as caught:
        load_devices(path)
    assert "rag_cases" in str(caught.value)


def test_the_protected_settings_table_lists_the_folder_field():
    assert ("folder", "rag_cases") in {(p.owner, p.field) for p in model.PROTECTED_SETTINGS}


# ---- 効く値の解決 ----


def test_the_effective_cases_follow_device_folder_parent_and_default_to_none():
    devices = sample_devices()
    core1 = devices.find_device("core1")
    assert core1 is not None and devices.effective_rag_cases(core1) == ()  # いちばん上まで継承：なし
    bind(devices, TOKYO, CASE_A, CASE_B)
    assert devices.effective_rag_cases(core1) == (CASE_A, CASE_B)  # 親から継承（結んだ順）
    bind(devices, HQ, CASE_C)
    assert devices.effective_rag_cases(core1) == (CASE_C,)  # 近いフォルダが勝つ（足し合わせない）
    devices.folder(CORE).rag_cases = CASES_NONE  # type: ignore[union-attr]
    assert devices.effective_rag_cases(core1) == ()  # 「なし」は親の案件を止める
    hq1 = devices.find_device("hq1")
    assert hq1 is not None and devices.effective_rag_cases(hq1) == (CASE_C,)
    osaka1 = devices.find_device("osaka1")
    assert osaka1 is not None and devices.effective_rag_cases(osaka1) == ()  # 別のフォルダの機器は、別の（ここでは無い）結びつけ


def test_the_source_folder_of_the_value_is_found():
    devices = sample_devices()
    chain = devices.chain(CORE)
    assert chain is not None and model.rag_cases_source(chain) is None
    bind(devices, TOKYO, CASE_A)
    assert model.rag_cases_source(chain) == TOKYO


def test_the_default_is_none_and_a_device_has_no_cases_of_its_own(world: World):
    for name in ("core1", "hq1", "osaka1"):
        assert effective_cases(world, name) == ()
    assert guard.DEFAULT_EFF.rag_cases == ()
    assert world.effective().adhoc().rag_cases == ()  # その場で打つ接続には結ばない


# ---- ファイルの値と保存した値の共通部分・手での書き換え ----


def test_a_hand_written_case_does_not_take_effect_until_it_is_confirmed_on_the_screen(world: World):
    world.edit_devices(lambda d: bind(d, TOKYO, CASE_A, CASE_B))  # 手で書き足した
    assert effective_cases(world, "core1") == ()  # 確かめるまで効かない
    edits = [e for e in detect.find_manual_edits(world.effective()) if e.setting == values.F_RAG_CASES]
    assert [(e.place, e.saved, e.found, e.lowered) for e in edits] == [(folder_place(TOKYO), "inherit", [CASE_A, CASE_B], True)]
    view = operations.folder_settings_view(world.paths, None, "東京")["rag_cases"]
    assert view["pending"] is True and view["effective"] == [] and view["file_effective"] == [CASE_A, CASE_B]
    world.confirm_everything()
    assert effective_cases(world, "core1") == (CASE_A, CASE_B)


def test_the_effective_cases_are_the_common_part_in_the_file_order(world: World):
    world.edit_devices(lambda d: bind(d, TOKYO, CASE_A, CASE_B, CASE_C))
    world.confirm_everything()
    world.edit_devices(lambda d: bind(d, TOKYO, CASE_C, CASE_A, "customer-d"))  # 手で並べ替え・足した・外した
    assert effective_cases(world, "core1") == (CASE_C, CASE_A)  # 両方にある案件だけ（ファイルの並び）


def test_narrowing_by_hand_takes_effect_at_once(world: World):
    world.edit_devices(lambda d: bind(d, TOKYO, CASE_A, CASE_B))
    world.confirm_everything()
    world.edit_devices(lambda d: bind(d, TOKYO, CASE_A))
    assert effective_cases(world, "core1") == (CASE_A,)
    edits = [e for e in detect.find_manual_edits(world.effective()) if e.setting == values.F_RAG_CASES]
    assert [e.lowered for e in edits] == [False]  # 上げる向き（すぐ効く）


def test_a_hand_written_value_can_be_adopted_only_through_the_confirmation(world: World):
    world.edit_devices(lambda d: bind(d, TOKYO, CASE_A))
    plan = operations.plan_adopt(world.paths, [(folder_place(TOKYO), values.F_RAG_CASES)])
    assert plan.needs_confirm and [item.title for item in map(describe.describe, plan.lowerings)] == ["RAG で検索する案件を広げる"]
    with pytest.raises(ChangeError) as refused:
        operations.write_plan(world.paths, plan, world.log(), confirmed=None)
    assert refused.value.code == "confirmation_required"
    operations.write_plan(world.paths, plan, world.log(), confirmed=_confirmed())
    assert effective_cases(world, "core1") == (CASE_A,)


def _confirmed():
    from commandpilot.safety.protected.confirmed import human_confirmed

    return human_confirmed("screen")


# ---- 広げる変更：確認の画面と監査ログ ----


def test_adding_a_case_needs_the_confirmation_and_writes_the_audit_record_before_the_file(world: World):
    before = (world.devices_file.read_bytes(), world.audit_file.read_bytes())
    plan = set_cases(world, TOKYO, [CASE_A])
    assert (world.devices_file.read_bytes(), world.audit_file.read_bytes()) == before  # 計画では何も書かない
    assert plan.needs_confirm and [item.setting for item in plan.lowerings] == [values.F_RAG_CASES]
    [lowering] = plan.lowerings
    assert lowering.added_cases == (CASE_A,) and lowering.added_profiles == ()
    assert set(lowering.devices) == {"core1", "hq1"} and "東京" in lowering.folders  # 継承して効く機器・フォルダ
    [text] = [describe.describe(item) for item in plan.lowerings]
    assert text.title == "RAG で検索する案件を広げる" and CASE_A in "".join(text.notes) and "警告" in text.warning
    with pytest.raises(ChangeError) as refused:  # 確かめた印が無ければ、何も書かない
        operations.write_plan(world.paths, plan, world.log(), confirmed=None)
    assert refused.value.code == "confirmation_required"
    assert world.devices_file.read_bytes() == before[0]
    operations.write_plan(world.paths, plan, world.log(), confirmed=_confirmed())
    assert rag_lines(world) == [{"place": folder_place(TOKYO), "setting": "rag_cases", "before": "inherit", "after": [CASE_A]}]
    assert world.read_devices().folder(TOKYO).rag_cases == RagCases("list", (CASE_A,))  # type: ignore[union-attr]
    assert effective_cases(world, "core1") == (CASE_A,) and effective_cases(world, "osaka1") == ()


def test_the_audit_record_is_first_and_a_failed_audit_leaves_the_file_unchanged(world: World, monkeypatch):
    plan = set_cases(world, TOKYO, [CASE_A])
    before = world.devices_file.read_bytes()

    def refuse(self, *args, **kwargs):
        raise AuditError("payload_invalid", "x")

    monkeypatch.setattr(AuditLog, "record", refuse)
    with pytest.raises(ChangeError) as raised:
        change.apply_plan(world.paths, plan, world.log())
    assert raised.value.code == "audit_error"
    assert world.devices_file.read_bytes() == before


def test_adding_one_more_case_and_changing_from_none_both_widen(world: World):
    apply_cases(world, TOKYO, [CASE_A])
    plan = set_cases(world, TOKYO, [CASE_A, CASE_B])
    assert plan.needs_confirm and plan.lowerings[0].added_cases == (CASE_B,)  # 足した案件だけ
    apply_cases(world, TOKYO, "none")
    plan = set_cases(world, TOKYO, [CASE_A])  # 「なし」から案件へ
    assert plan.needs_confirm and plan.lowerings[0].added_cases == (CASE_A,)


def test_narrowing_and_removing_need_no_confirmation_and_are_recorded(world: World):
    apply_cases(world, TOKYO, [CASE_A, CASE_B])
    for value in ([CASE_A], "none", "inherit"):
        plan = set_cases(world, TOKYO, value)
        assert not plan.needs_confirm and plan.lowerings == ()
        change.apply_plan(world.paths, plan, world.log())
    assert [line["after"] for line in rag_lines(world)] == [[CASE_A, CASE_B], [CASE_A], "none", "inherit"]
    assert effective_cases(world, "core1") == ()


def test_reordering_or_the_same_value_is_not_a_widening(world: World):
    apply_cases(world, TOKYO, [CASE_A, CASE_B])
    plan = set_cases(world, TOKYO, [CASE_B, CASE_A])
    assert not plan.needs_confirm and plan.lowerings == ()
    plan = set_cases(world, TOKYO, [CASE_A, CASE_B])
    assert not plan.items and operations.is_noop(plan)


def test_a_child_value_that_changes_nothing_effective_is_not_a_widening(world: World):
    apply_cases(world, TOKYO, [CASE_A])
    plan = set_cases(world, HQ, [CASE_A])  # 親から効いている案件と同じ
    assert not plan.needs_confirm


def test_a_child_that_inherits_a_widened_parent_is_named_in_the_lowering(world: World):
    apply_cases(world, HQ, [CASE_C])  # 本社は自分の値
    plan = set_cases(world, TOKYO, [CASE_A])
    [lowering] = plan.lowerings
    assert set(lowering.devices) == set()  # 本社の下は自分の値なので、東京の値は効かない（本社の機器は変わらない）
    assert "東京" in lowering.folders and "東京/本社" not in lowering.folders and "東京/支社" in lowering.folders


@pytest.mark.parametrize("value", [[], [CASE_A, CASE_A], ["a/b"], [f"c{n}" for n in range(21)], "all", "x", 3, [1], None])
def test_a_bad_value_is_refused_before_anything_is_written(world: World, value):
    before = (world.devices_file.read_bytes(), world.audit_file.read_bytes())
    with pytest.raises(ChangeError) as caught:
        set_cases(world, TOKYO, value)
    assert caught.value.code == "invalid_input"
    assert (world.devices_file.read_bytes(), world.audit_file.read_bytes()) == before


def test_twenty_cases_can_be_bound_and_the_confirmation_names_them_all(world: World):
    names = [f"case{n:02d}" for n in range(20)]
    plan = set_cases(world, TOKYO, names)
    assert plan.lowerings[0].added_cases == tuple(names)


def test_the_screen_request_path_carries_the_setting(world: World):
    plan = operations.plan_request(world.paths, {"mode": "set", "changes": [
        {"place": folder_place(TOKYO), "setting": "rag_cases", "value": [CASE_A]}]})
    assert plan.needs_confirm and plan.items[0].after == [CASE_A]
    view = operations.protected_confirm_view(plan)
    assert view["lowerings"][0]["title"] == "RAG で検索する案件を広げる"
    assert view["items"][0]["label"] == "フォルダ 東京：RAG で検索する案件" and view["items"][0]["after_text"] == CASE_A


# ---- 画面に出す値 ----


def test_the_folder_settings_view_has_the_cases_with_source_and_pending(world: World):
    apply_cases(world, TOKYO, [CASE_A, CASE_B])
    view = operations.folder_settings_view(world.paths, None, "東京/本社")["rag_cases"]
    assert view["setting"] == "rag_cases" and view["own"] == "inherit" and view["saved_own"] == "inherit"
    assert view["effective"] == [CASE_A, CASE_B] and view["source"] == "東京" and view["source_label"] == "東京"
    assert view["pending"] is False
    top = operations.folder_settings_view(world.paths, None, "大阪")["rag_cases"]
    assert top["effective"] == [] and top["source"] == "" and top["source_label"] == operations.SOURCE_RAG_DEFAULT
    own = operations.folder_settings_view(world.paths, None, "東京")["rag_cases"]
    assert own["own"] == [CASE_A, CASE_B] and own["saved_own"] == [CASE_A, CASE_B]


def test_the_device_safety_view_has_the_cases(world: World):
    apply_cases(world, TOKYO, [CASE_A])
    effective = world.effective()
    device = effective.devices.find_device("core1")
    assert device is not None
    view = operations.device_safety_view(effective, device)
    assert view["rag_cases"] == [CASE_A]
    other = effective.devices.find_device("osaka1")
    assert other is not None and operations.device_safety_view(effective, other)["rag_cases"] == []


def test_the_texts_for_values_and_labels():
    assert describe.setting_label(values.F_RAG_CASES) == "RAG で検索する案件"
    assert describe.value_text(values.F_RAG_CASES, "inherit") == "親フォルダから継承"
    assert describe.value_text(values.F_RAG_CASES, "none") == describe.RAG_CASES_NONE_TEXT
    assert describe.value_text(values.F_RAG_CASES, [CASE_A, CASE_B]) == f"{CASE_A}、{CASE_B}"


def test_moving_a_device_shows_the_cases_row_and_marks_a_widening(world: World):
    apply_cases(world, OSAKA, [CASE_A])
    plan = operations.plan_setting(world.paths, "device:core1", "folder", "大阪")
    [move] = plan.moves
    view = describe.move_view(move.device, move.old_folder, move.new_folder, move.before, move.after)
    [row] = [r for r in view["rows"] if r["label"] == "RAG で検索する案件"]  # type: ignore[index]
    assert row["before_text"] == describe.RAG_CASES_NONE_TEXT and row["after_text"] == CASE_A
    assert row["changed"] is True and row["lowered"] is True


# ---- 名前の引き継ぎ（フォルダの名前を変えても保存した値が付いていく） ----


def test_renaming_a_folder_carries_the_saved_binding(world: World):
    apply_cases(world, TOKYO, [CASE_A])
    plan = operations.plan_edit(world.paths, lambda devices: editing.rename_folder(devices, TOKYO, "東京本社"))
    operations.write_plan(world.paths, plan, world.log(), confirmed=_confirmed())
    assert world.read_devices().folder(("東京本社",)).rag_cases == RagCases("list", (CASE_A,))  # type: ignore[union-attr]
    assert effective_cases(world, "core1") == (CASE_A,)  # 記録も新しい名前に付いていく


# ---- 設定の書き出し・取り込み（.cpconf） ----


@pytest.fixture
def source(tmp_path: Path) -> Home:
    home = Home(tmp_path / "a").fill()
    home.world.edit_devices(lambda d: (bind(d, TOKYO, CASE_A, CASE_B), setattr(d.folder(OSAKA), "rag_cases", CASES_NONE)))
    home.world.confirm_everything()
    return home


@pytest.fixture
def target(tmp_path: Path) -> Home:
    home = Home(tmp_path / "b").fill()
    home.world.write_devices(sample_devices())  # 手元は全部「引き継ぐ」（案件は結んでいない）
    home.world.confirm_everything()
    return home


def export(home: Home, kinds=bundles.DEFAULT_KINDS, name: str = "out.cpconf") -> Path:
    return export_config(home.paths, home.root / name, kinds, PASSPHRASE, audit=home.audit("gui"), store=home.store, now=NOW,
                         kdf=FAST_KDF).path


def test_the_exported_file_carries_the_bindings_in_the_devices_shape(source: Home):
    from commandpilot.settings.transfer import cpconf

    header, content = cpconf.decode(export(source).read_bytes(), PASSPHRASE)
    del header
    tokyo, osaka = content["devices"]["folders"]
    assert tokyo["rag_cases"] == [CASE_A, CASE_B] and osaka["rag_cases"] == "none"
    assert content["devices"]["schema_version"] == "1"


def test_importing_shows_a_widening_in_the_confirmation_and_records_it(source: Home, target: Home):
    prepared = importing.prepare_import(target.paths, export(source), PASSPHRASE)
    assert prepared.needs_confirm
    titles = [item["title"] for item in prepared.preview.confirm["lowerings"]]
    assert "RAG で検索する案件を広げる" in titles
    [lowering] = [item for item in prepared.preview.confirm["lowerings"] if item["title"] == "RAG で検索する案件を広げる"]
    assert CASE_A in "".join(lowering["notes"]) and CASE_B in "".join(lowering["notes"])
    labels = [row["label"] for row in prepared.preview.confirm["items"]]
    assert "フォルダ 東京：RAG で検索する案件" in labels and "フォルダ 大阪：RAG で検索する案件" in labels
    with pytest.raises(importing.TransferError) as refused:  # 確認なしでは取り込まない
        importing.apply_import(target.paths, prepared, audit=target.audit("cli"), store=target.store, confirmed=False, now=NOW)
    assert refused.value.code == "confirm_required"
    importing.apply_import(target.paths, prepared, audit=target.audit("cli"), store=target.store, confirmed=True, now=NOW)
    assert target.world.read_devices().folder(TOKYO).rag_cases == RagCases("list", (CASE_A, CASE_B))  # type: ignore[union-attr]
    recorded = {(e["payload"]["place"], tuple(e["payload"]["after"]) if isinstance(e["payload"]["after"], list) else e["payload"]["after"])
                for e in target.world.audit_entries() if e["kind"] == "protected_setting_changed" and e["payload"]["setting"] == "rag_cases"}
    assert (folder_place(TOKYO), (CASE_A, CASE_B)) in recorded and (folder_place(OSAKA), "none") in recorded
    safety = guard.load_effective(target.world.paths).device_by_name("core1")
    assert safety is not None and safety.rag_cases == (CASE_A, CASE_B)  # 確認を通したので、すぐ効く


def test_importing_the_same_setup_again_asks_for_nothing_about_the_cases(source: Home, target: Home):
    file = export(source)
    prepared = importing.prepare_import(target.paths, file, PASSPHRASE)
    importing.apply_import(target.paths, prepared, audit=target.audit("cli"), store=target.store, confirmed=True, now=NOW)
    again = importing.prepare_import(target.paths, file, PASSPHRASE)
    assert not any(row["label"].endswith("RAG で検索する案件") for row in again.preview.confirm["items"])


def test_importing_a_narrower_binding_needs_no_widening_confirmation(source: Home, target: Home):
    importing.apply_import(target.paths, importing.prepare_import(target.paths, export(source), PASSPHRASE),
                           audit=target.audit("cli"), store=target.store, confirmed=True, now=NOW)
    source.world.edit_devices(lambda d: bind(d, TOKYO, CASE_A))
    prepared = importing.prepare_import(target.paths, export(source, name="narrow.cpconf"), PASSPHRASE)
    assert "RAG で検索する案件を広げる" not in [item["title"] for item in prepared.preview.confirm["lowerings"]]


def test_a_file_with_a_bad_binding_is_refused_and_nothing_changes(source: Home, target: Home, tmp_path: Path):
    from commandpilot.settings.transfer import cpconf

    _header, content = cpconf.decode(export(source).read_bytes(), PASSPHRASE)
    content["devices"]["folders"][0]["rag_cases"] = [CASE_A, CASE_A]
    bad = tmp_path / "bad.cpconf"
    bad.write_bytes(cpconf.encode(content, None, app_version="0.0.1", now=NOW))
    before = target.snapshot()
    with pytest.raises(importing.TransferError):
        importing.prepare_import(target.paths, bad, None)
    assert target.snapshot() == before


def test_the_backup_of_the_current_setup_keeps_the_bindings(source: Home, target: Home):
    importing.apply_import(target.paths, importing.prepare_import(target.paths, export(source), PASSPHRASE),
                           audit=target.audit("cli"), store=target.store, confirmed=True, now=NOW)
    backup = importing.write_backup(target.paths, now=NOW)
    from commandpilot.settings.transfer import cpconf

    _header, content = cpconf.decode(backup.read_bytes(), None)
    assert content["devices"]["folders"][0]["rag_cases"] == [CASE_A, CASE_B]
