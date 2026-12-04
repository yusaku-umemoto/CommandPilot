"""REQ-63 の設定の土台：フォルダごとの「常に承認」・AI のシェルの2つの設定（環境変数の引き継ぎ・シェルの設定の読み込み）。値はすべて架空。

機器一覧の省ける欄・保護された設定（足すのは確認と監査ログ、外すのは確認なし）・効く値（ファイルと保存した値の共通部分）・手で書き足した値の検出・
設定の書き出しに載らない・取り込みで使われない・親から引き継ぐ、を確かめる。
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.safety.audit import AuditLog
from commandpilot.safety.protected import change, describe, detect, guard, operations, values
from commandpilot.safety.protected.change import ChangeError
from commandpilot.safety.protected.confirmed import human_confirmed
from commandpilot.settings.config import Config
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import AlwaysApprove, FieldError
from commandpilot.settings.devices.store import DevicesFileError, load_devices, save_devices, to_data
from commandpilot.settings.transfer import bundle as bundles
from commandpilot.safety.transfer import importing
from commandpilot.safety.transfer.common import current_bundle
from commandpilot.safety.transfer.exporting import export_config
from tests.protected_support import World, sample_devices
from tests.transfer_support import FAST_KDF, NOW, PASSPHRASE, Home

STATUS = AlwaysApprove(("systemctl", "status"), True)
EXACT = AlwaysApprove(("uptime",), False)
PLACE_TOKYO = values.folder_place(("東京",))
PLACE_HQ = values.folder_place(("東京", "本社"))


@pytest.fixture
def world(tmp_path: Path) -> World:
    w = World(tmp_path)
    w.write_devices()
    w.write_config(Config())
    w.confirm_everything()
    return w


def audit(world: World, entrance: str = "gui") -> AuditLog:
    return AuditLog(world.audit_file, entrance=entrance)


def add(world: World, folder: str, entry: AlwaysApprove) -> None:
    plan = operations.plan_always_add(world.paths, folder, entry)
    operations.write_plan(world.paths, plan, audit(world), confirmed=human_confirmed("screen"))


def changed(world: World) -> list[dict]:
    return [e["payload"] for e in world.audit_entries() if e["kind"] == "protected_setting_changed"]


# ---- 型 ----


def test_an_entry_has_a_fixed_text_form_and_reads_back():
    entry = AlwaysApprove(("systemctl", "status"), True, ("-l",))
    assert entry.to_text() == '{"words":["systemctl","status"],"rest":true,"options":["-l"]}'
    assert AlwaysApprove.from_text(entry.to_text()) == entry
    assert AlwaysApprove(("uptime",)).to_text() == '{"words":["uptime"],"rest":false,"options":[]}'


@pytest.mark.parametrize("make", [
    lambda: AlwaysApprove(()),
    lambda: AlwaysApprove(("a b",)),
    lambda: AlwaysApprove(("a\x00",)),
    lambda: AlwaysApprove(("",)),
    lambda: AlwaysApprove(("a",), True, ("not-an-option",)),
    lambda: AlwaysApprove(("a",), False, ("-x",)),  # この行だけ、にオプションは付かない
    lambda: AlwaysApprove(tuple("w" for _ in range(model.MAX_ALWAYS_WORDS + 1))),
    lambda: AlwaysApprove(("x" * (model.MAX_ALWAYS_WORD_CHARS + 1),)),
    lambda: AlwaysApprove.from_text("not json"),
    lambda: AlwaysApprove.from_text('{"words": "ls"}'),
    lambda: AlwaysApprove.from_text('{"words": ["ls"], "extra": 1}'),
    lambda: AlwaysApprove.from_text('{"words": ["ls"], "rest": 1}'),
    lambda: AlwaysApprove.from_text(5),
])
def test_a_bad_entry_is_refused(make):
    with pytest.raises(FieldError):
        make()


def test_the_boundary_makes_the_entry_without_guessing_the_code():
    line = ("systemctl", "status", "nginx", "-l", "--no-pager")
    assert AlwaysApprove.from_boundary(line) == AlwaysApprove(line, False)  # 既定は行の全部
    assert AlwaysApprove.from_boundary(line, 9) == AlwaysApprove(line, False)
    assert AlwaysApprove.from_boundary(line, 2) == AlwaysApprove(("systemctl", "status"), True, ("-l", "--no-pager"))
    with pytest.raises(FieldError):
        AlwaysApprove.from_boundary(line, 0)
    assert AlwaysApprove(("a", "b"), True).display() == "a b …" and AlwaysApprove(("a", "b")).display() == "a b"


# ---- 機器一覧のファイル ----


def test_the_defaults_are_off_and_not_written(world: World):
    folder = world.read_devices().folder(("東京",))
    assert folder is not None and folder.always_approve == () and folder.ai_shell_inherit_env == "inherit"
    raw = json.loads(world.devices_file.read_text("utf-8"))
    tokyo = raw["folders"][0]
    assert not {"always_approve", "ai_shell_inherit_env", "ai_shell_load_rc"} & set(tokyo)  # 既定のときは書かない
    assert raw["schema_version"] == "1"


def test_the_new_fields_are_optional_when_reading_and_round_trip(tmp_path: Path):
    devices = sample_devices()
    tokyo = devices.folder(("東京",))
    assert tokyo is not None
    tokyo.always_approve = (STATUS, EXACT)
    tokyo.ai_shell_inherit_env = True
    tokyo.ai_shell_load_rc = False
    path = tmp_path / "devices.json"
    save_devices(path, devices)
    raw = json.loads(path.read_text("utf-8"))
    assert raw["schema_version"] == "1"
    assert raw["folders"][0]["always_approve"][0] == {"words": ["systemctl", "status"], "rest": True, "options": []}
    assert raw["folders"][0]["ai_shell_inherit_env"] is True and raw["folders"][0]["ai_shell_load_rc"] is False
    assert load_devices(path) == devices


@pytest.mark.parametrize("patch, where", [
    ({"always_approve": "ls"}, "always_approve"),
    ({"always_approve": [{"words": []}]}, "always_approve[0]"),
    ({"always_approve": [{"words": ["ls"], "extra": 1}]}, "always_approve[0]"),
    ({"always_approve": [{"words": ["ls"]}, {"words": ["ls"]}]}, "always_approve"),  # 重なり
    ({"ai_shell_inherit_env": "yes"}, "ai_shell_inherit_env"),
    ({"ai_shell_load_rc": 1}, "ai_shell_load_rc"),
])
def test_a_bad_value_in_the_file_is_an_error_with_the_place(tmp_path: Path, patch: dict, where: str):
    data = to_data(sample_devices())
    data["folders"][0].update(patch)
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data), "utf-8")
    with pytest.raises(DevicesFileError) as caught:
        load_devices(path)
    assert "folders[0]." + where in str(caught.value)


def test_the_effective_values_add_up_through_the_parents():
    devices = sample_devices()
    tokyo, hq = devices.folder(("東京",)), devices.folder(("東京", "本社"))
    assert tokyo is not None and hq is not None
    tokyo.always_approve = (STATUS,)
    hq.always_approve = (EXACT, STATUS)  # 親と同じ中身でも、書いたフォルダが違えば別の件
    tokyo.ai_shell_inherit_env = True
    hq.ai_shell_load_rc = True
    core = devices.find_device("core1")
    assert core is not None
    found = devices.effective_always_approve(core)
    assert [(s.folder, s.entry) for s in found] == [(("東京",), STATUS), (("東京", "本社"), EXACT), (("東京", "本社"), STATUS)]
    assert devices.effective_ai_shell_inherit_env(core) is True and devices.effective_ai_shell_load_rc(core) is True
    osaka = devices.find_device("osaka1")
    assert osaka is not None
    assert devices.effective_always_approve(osaka) == () and not devices.effective_ai_shell_inherit_env(osaka)
    tokyo_device = devices.find_device("hq1")
    assert tokyo_device is not None and not devices.effective_ai_shell_inherit_env(replace(tokyo_device, folder=("大阪",)))


def test_a_child_can_turn_the_flag_off_over_the_parent():
    devices = sample_devices()
    tokyo, hq = devices.folder(("東京",)), devices.folder(("東京", "本社"))
    assert tokyo is not None and hq is not None
    tokyo.ai_shell_load_rc = True
    hq.ai_shell_load_rc = False
    assert model.effective_ai_shell_load_rc(devices.chain(("東京", "本社", "コア")) or []) is False
    assert model.effective_ai_shell_load_rc(devices.chain(("東京", "支社")) or []) is True
    assert model.ai_shell_load_rc_source(devices.chain(("東京", "本社", "コア")) or []) == ("東京", "本社")


def test_the_protected_setting_list_has_the_three_new_folder_values():
    found = {(p.owner, p.field) for p in model.PROTECTED_SETTINGS}
    assert {("folder", "always_approve"), ("folder", "ai_shell_inherit_env"), ("folder", "ai_shell_load_rc")} <= found
    assert all(p.reason for p in model.PROTECTED_SETTINGS)


# ---- 保護された設定：足す（確認と監査ログ）・外す（確認なし） ----


def test_adding_needs_a_confirmation_that_shows_an_example_and_the_folder(world: World):
    plan = operations.plan_always_add(world.paths, "東京/本社", STATUS)
    assert plan.needs_confirm and [item.setting for item in plan.lowerings] == ["always_approve"]
    view = operations.protected_confirm_view(plan)
    lowering = view["lowerings"][0]
    assert "systemctl status …" in lowering["examples"]
    assert lowering["folders"].startswith("東京/本社") and "許可リスト" in lowering["title"]  # 下のフォルダも、効く範囲として出る
    assert view["items"][0]["label"].startswith("フォルダ 東京/本社：")
    assert view["items"][0]["after"] == [STATUS.to_text()]
    # 計画では何も書かない
    assert world.read_devices().folder(("東京", "本社")).always_approve == ()  # type: ignore[union-attr]
    with pytest.raises(ChangeError) as caught:
        operations.write_plan(world.paths, plan, audit(world), confirmed=None)
    assert caught.value.code == "confirmation_required"


def test_adding_writes_the_audit_log_first_and_then_the_file(world: World):
    add(world, "東京/本社", STATUS)
    assert changed(world)[-1] == {"place": PLACE_HQ, "setting": "always_approve", "before": [], "after": [STATUS.to_text()]}
    assert world.read_devices().folder(("東京", "本社")).always_approve == (STATUS,)  # type: ignore[union-attr]
    effective = world.effective()
    core = effective.devices.find_device("core1")
    assert core is not None
    assert [(s.folder, s.entry) for s in effective.device(core).always_approve] == [(("東京", "本社"), STATUS)]
    assert effective.device(core).pending is False
    assert detect.find_manual_edits(effective) == []


def test_an_audit_log_that_cannot_be_written_leaves_the_file_alone(world: World, monkeypatch: pytest.MonkeyPatch):
    plan = operations.plan_always_add(world.paths, "東京", STATUS)
    before = world.devices_file.read_bytes()

    def broken(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        from commandpilot.safety.audit import AuditError

        raise AuditError("payload_invalid", "書けません")

    monkeypatch.setattr(AuditLog, "record", broken)
    with pytest.raises(ChangeError) as caught:
        operations.write_plan(world.paths, plan, audit(world), confirmed=human_confirmed("screen"))
    assert caught.value.code == "audit_error" and world.devices_file.read_bytes() == before


def test_adding_keeps_the_others_and_adding_the_same_entry_changes_nothing(world: World):
    add(world, "東京", STATUS)
    add(world, "東京", EXACT)
    assert world.read_devices().folder(("東京",)).always_approve == (STATUS, EXACT)  # type: ignore[union-attr]
    again = operations.plan_always_add(world.paths, "東京", STATUS)
    assert operations.is_noop(again) and not again.needs_confirm


def test_removing_needs_no_confirmation_and_is_recorded(world: World):
    add(world, "東京", STATUS)
    add(world, "東京", EXACT)
    plan = operations.plan_always_remove(world.paths, "東京", [0])
    assert not plan.needs_confirm and plan.lowerings == ()
    operations.write_plan(world.paths, plan, audit(world), confirmed=None)  # 確かめた印は要らない
    assert world.read_devices().folder(("東京",)).always_approve == (EXACT,)  # type: ignore[union-attr]
    assert changed(world)[-1]["before"] == [STATUS.to_text(), EXACT.to_text()] and changed(world)[-1]["after"] == [EXACT.to_text()]
    assert [s.entry for s in world.effective().device_by_name("core1").always_approve] == [EXACT]  # type: ignore[union-attr]
    for bad in ([], [5], [-1], [True]):
        with pytest.raises(ChangeError):
            operations.plan_always_remove(world.paths, "東京", bad)


def test_the_view_lists_own_inherited_and_waiting_entries(world: World):
    add(world, "東京", STATUS)
    add(world, "東京/本社", EXACT)
    view = operations.folder_settings_view(world.paths, None, "東京/本社")
    always = view["always_approve"]
    assert [item["text"] for item in always["own"]] == ["uptime"] and always["own"][0]["index"] == 0
    assert [(item["text"], item["source"]) for item in always["inherited"]] == [("systemctl status …", "東京")]
    assert [item["text"] for item in always["effective"]] == ["systemctl status …", "uptime"]
    assert always["waiting"] == [] and always["pending"] is False
    assert view["ai_shell_inherit_env"]["effective"] is False and view["ai_shell_inherit_env"]["source_label"] == "組み込みの初期値（オフ）"
    assert view["ai_shell_warning"] == "オンにするとユーザーのエイリアス・関数・スクリプトが有効になり、AI のコマンドで意図しないスクリプトが実行される可能性があります。"
    assert "LLM に送信するものではありません" in view["ai_shell_llm_note"]
    safety = operations.device_safety_view(world.effective(), world.effective().devices.find_device("core1"))  # type: ignore[arg-type]
    assert [(item["text"], item["source"]) for item in safety["always_approve"]] == [("systemctl status …", "東京"), ("uptime", "東京/本社")]
    assert safety["ai_shell_load_rc"] is False


@pytest.mark.parametrize("setting, label", [("ai_shell_inherit_env", "環境変数"), ("ai_shell_load_rc", "シェル設定")])
def test_turning_a_flag_on_needs_confirmation_and_turning_it_off_does_not(world: World, setting: str, label: str):
    on = operations.plan_ai_shell_flag(world.paths, "東京", setting, True)
    assert on.needs_confirm and [item.setting for item in on.lowerings] == [setting]
    text = operations.protected_confirm_view(on)["lowerings"][0]
    assert label in text["title"] and describe.AI_SHELL_WARNING in text["warning"]
    assert any("LLM に送信するものではありません" in note for note in text["notes"])
    with pytest.raises(ChangeError):
        operations.write_plan(world.paths, on, audit(world), confirmed=None)
    operations.write_plan(world.paths, on, audit(world), confirmed=human_confirmed("screen"))
    device = world.effective().device_by_name("core1")
    assert device is not None and getattr(device, setting) is True
    off = operations.plan_ai_shell_flag(world.paths, "東京", setting, False)
    assert not off.needs_confirm and off.lowerings == ()
    operations.write_plan(world.paths, off, audit(world), confirmed=None)
    assert getattr(world.effective().device_by_name("core1"), setting) is False
    with pytest.raises(ChangeError):
        operations.plan_ai_shell_flag(world.paths, "東京", "must_approve.unknown", True)


def test_the_flags_default_to_off_for_adhoc_connections_and_unregistered_places(world: World):
    adhoc = world.effective().adhoc()
    assert adhoc.always_approve == () and adhoc.ai_shell_inherit_env is False and adhoc.ai_shell_load_rc is False
    assert guard.DEFAULT_EFF.always_approve == () and guard.DEFAULT_EFF.ai_shell_load_rc is False


# ---- 手で書き足した値：効かず、見つけて知らせる ----


def test_a_hand_added_entry_does_not_take_effect_and_is_found(world: World):
    world.edit_devices(lambda d: setattr(d.folder(("東京",)), "always_approve", (STATUS,)))
    effective = world.effective()
    assert effective.device_by_name("core1").always_approve == ()  # type: ignore[union-attr]
    assert effective.device_by_name("core1").pending is True  # type: ignore[union-attr]
    edits = detect.find_manual_edits(effective)
    found = [e for e in edits if e.setting == "always_approve"]
    assert [(e.place, e.saved, e.found, e.lowered) for e in found] == [(PLACE_TOKYO, [], [STATUS.to_text()], True)]
    view = operations.folder_settings_view(world.paths, None, "東京")["always_approve"]
    assert [item["text"] for item in view["waiting"]] == ["systemctl status …"] and view["own"] == [] and view["pending"] is True
    # 画面で確かめると効く
    for edit in found:
        world.save_on_screen(edit.place, edit.setting, edit.found, before=edit.saved)
    assert [s.entry for s in world.effective().device_by_name("core1").always_approve] == [STATUS]  # type: ignore[union-attr]


def test_an_entry_removed_by_hand_stops_taking_effect_at_once_and_a_hand_added_flag_waits(world: World):
    add(world, "東京", STATUS)
    world.edit_devices(lambda d: setattr(d.folder(("東京",)), "always_approve", ()))
    assert [s.entry for s in world.effective().device_by_name("core1").always_approve] == []  # type: ignore[union-attr]
    world.edit_devices(lambda d: setattr(d.folder(("東京",)), "ai_shell_load_rc", True))
    effective = world.effective()
    assert effective.device_by_name("core1").ai_shell_load_rc is False  # type: ignore[union-attr]
    assert [e.setting for e in detect.find_manual_edits(effective) if e.lowered] == ["ai_shell_load_rc"]


def test_adding_another_entry_drops_the_unconfirmed_hand_added_one(world: World):
    add(world, "東京", STATUS)
    world.edit_devices(lambda d: setattr(d.folder(("東京",)), "always_approve", (STATUS, EXACT)))  # EXACT は確かめていない
    add(world, "東京", AlwaysApprove(("df",), True))
    assert world.read_devices().folder(("東京",)).always_approve == (STATUS, AlwaysApprove(("df",), True))  # type: ignore[union-attr]


def test_a_folder_that_is_moved_by_hand_to_another_parent_does_not_gain_entries(world: World):
    add(world, "東京/本社", STATUS)
    effective = world.effective()
    hq1 = effective.devices.find_device("hq1")
    assert hq1 is not None and len(effective.device(hq1).always_approve) == 1
    # 機器を大阪へ手で移すと、保存した置き場所は本社のまま。大阪には何も無いので効かない
    world.edit_devices(lambda d: d.devices.__setitem__(1, replace(d.devices[1], folder=("大阪",))))
    assert world.effective().device_by_name("hq1").always_approve == ()  # type: ignore[union-attr]


def test_removing_a_folder_resets_the_remembered_entries(world: World):
    from commandpilot.settings.devices import editing

    add(world, "東京/支社", STATUS)
    plan = operations.plan_edit(world.paths, lambda d: editing.remove_folder(d, ("東京", "支社")))
    operations.write_plan(world.paths, plan, audit(world), confirmed=human_confirmed("screen"))
    assert changed(world)[-1] == {"place": values.folder_place(("東京", "支社")), "setting": "always_approve",
                                  "before": [STATUS.to_text()], "after": []}
    # 同じ名前のフォルダを作り直しても、古い承認は効かない
    plan = operations.plan_edit(world.paths, lambda d: editing.add_folder(d, ("東京",), "支社"))
    operations.write_plan(world.paths, plan, audit(world), confirmed=human_confirmed("screen"))
    assert world.effective().folder_view(("東京", "支社")).effective.always_approve == ()  # type: ignore[union-attr]


def test_renaming_a_folder_carries_the_remembered_entries(world: World):
    from commandpilot.settings.devices import editing

    add(world, "東京/支社", STATUS)
    plan = operations.plan_edit(world.paths, lambda d: editing.rename_folder(d, ("東京", "支社"), "別館"))
    operations.write_plan(world.paths, plan, audit(world), confirmed=human_confirmed("screen"))
    effective = world.effective()
    view = effective.folder_view(("東京", "別館"))
    assert view is not None and [s.entry for s in view.effective.always_approve] == [STATUS]
    assert detect.find_manual_edits(effective) == []


# ---- 書き出し・取り込み ----


def entry_home(tmp_path: Path, name: str) -> Home:
    home = Home(tmp_path / name).fill()
    return home


def put_settings(home: Home) -> None:
    def edit(devices) -> None:
        hq = devices.folder(("東京", "本社"))
        hq.always_approve = (STATUS,)
        hq.ai_shell_inherit_env = True
        devices.folder(("大阪",)).ai_shell_load_rc = True

    home.world.edit_devices(edit)
    home.world.confirm_everything()


def export(home: Home, kinds=bundles.DEFAULT_KINDS, passphrase: str | None = PASSPHRASE, name: str = "out.cpconf") -> Path:
    return export_config(home.paths, home.root / name, kinds, passphrase, audit=home.audit("gui"), store=home.store, now=NOW,
                         kdf=FAST_KDF).path


def test_the_export_file_never_carries_the_three_fields(tmp_path: Path):
    from commandpilot.settings.transfer import cpconf

    source = entry_home(tmp_path, "a")
    put_settings(source)
    file = export(source, passphrase=None)
    content = cpconf.decode(file.read_bytes(), None)[1] if isinstance(cpconf.decode(file.read_bytes(), None), tuple) else None
    parsed = bundles.parse_content(content) if content is not None else None
    assert parsed is not None and parsed.devices is not None
    for path in parsed.devices.folder_paths():
        folder = parsed.devices.folder(path)
        assert folder is not None and folder.always_approve == () and folder.ai_shell_inherit_env == "inherit" and folder.ai_shell_load_rc == "inherit"
    raw = file.read_bytes().decode("utf-8", "ignore")
    assert "always_approve" not in raw and "ai_shell_inherit_env" not in raw and "ai_shell_load_rc" not in raw


def test_importing_keeps_the_local_values_and_ignores_the_file(tmp_path: Path):
    source, target = entry_home(tmp_path, "a"), Home(tmp_path / "b")
    put_settings(source)
    file = export(source)
    importing.apply_import(target.paths, importing.prepare_import(target.paths, file, PASSPHRASE), audit=target.audit("cli"),
                           store=target.store, confirmed=True, now=NOW)
    imported = load_devices(target.paths.devices_file)
    for path in imported.folder_paths():
        folder = imported.folder(path)
        assert folder is not None and folder.always_approve == () and folder.ai_shell_inherit_env == "inherit"  # 手元には何も無かった
    # 手元に値があるときは、そのまま残る
    local = entry_home(tmp_path, "c")
    put_settings(local)
    local.world.edit_devices(lambda d: setattr(d.folder(("東京", "本社")), "always_approve", (EXACT,)))
    local.world.confirm_everything()
    prepared = importing.prepare_import(local.paths, file, PASSPHRASE)
    importing.apply_import(local.paths, prepared, audit=local.audit("cli"), store=local.store, confirmed=True, now=NOW)
    kept = load_devices(local.paths.devices_file)
    assert kept.folder(("東京", "本社")).always_approve == (EXACT,)  # type: ignore[union-attr]
    assert kept.folder(("東京", "本社")).ai_shell_inherit_env is True and kept.folder(("大阪",)).ai_shell_load_rc is True  # type: ignore[union-attr]
    assert detect.find_manual_edits(local.world.effective()) == []


def test_a_file_with_the_fields_written_in_is_not_used(tmp_path: Path):
    """人から受け取ったファイルに欄を書き足されていても、取り込みでは使われない（手元の値が残る）。"""
    source, target = entry_home(tmp_path, "a"), Home(tmp_path / "b").fill()
    devices = source.world.read_devices()
    tokyo = devices.folder(("東京",))
    assert tokyo is not None
    tokyo.always_approve = (AlwaysApprove(("rm",), True),)
    tokyo.ai_shell_load_rc = True
    bundle = bundles.Bundle(("devices",), devices=devices)
    prepared = importing.prepare_from_bundle(target.paths, "x.cpconf", importing.inspect_file(export(source, passphrase=None)), bundle)
    assert prepared.devices is not None
    carried = prepared.devices.folder(("東京",))
    assert carried is not None and carried.always_approve == () and carried.ai_shell_load_rc == "inherit"
    assert all(item.setting not in ("always_approve", "ai_shell_load_rc", "ai_shell_inherit_env")
               for item in (prepared.plan.items if prepared.plan else ()))


def test_the_shared_content_builder_and_the_backup_keep_the_fields(tmp_path: Path):
    """モード②の保存のファイルと取り込み前の控えは、共通の部品を使うので 3 つの欄が残る。"""
    home = entry_home(tmp_path, "a")
    put_settings(home)
    bundle, _ = current_bundle(home.paths, ("devices",))
    content = bundles.build_content(bundle)
    hq = next(f for f in content["devices"]["folders"][0]["folders"] if f["name"] == "本社")
    assert hq["always_approve"][0]["words"] == ["systemctl", "status"] and hq["ai_shell_inherit_env"] is True
    backup = importing.write_backup(home.paths, now=NOW)
    assert backup.exists()
    assert b"always_approve" in backup.read_bytes() or backup.suffix == ".cpconf"
    restored = bundles.without_folder_ai_shell(bundle.devices)  # type: ignore[arg-type]
    assert restored.folder(("東京", "本社")).always_approve == () and bundle.devices.folder(("東京", "本社")).always_approve == (STATUS,)  # type: ignore[union-attr]


def test_importing_resets_the_remembered_entries_of_folders_the_file_does_not_have(tmp_path: Path):
    source, target = entry_home(tmp_path, "a"), entry_home(tmp_path, "b")
    put_settings(target)  # 手元の本社に常に承認がある
    # 取り込むファイルには本社が無い
    devices = source.world.read_devices()
    devices.folder(("東京",)).children = [f for f in devices.folder(("東京",)).children if f.name != "本社"]  # type: ignore[union-attr]
    devices.devices = [d for d in devices.devices if d.folder[:2] != ("東京", "本社")]
    bundle = bundles.Bundle(("devices",), devices=devices)
    prepared = importing.prepare_from_bundle(target.paths, "x.cpconf", importing.inspect_file(export(source, passphrase=None)), bundle)
    importing.apply_import(target.paths, prepared, audit=target.audit("cli"), store=target.store, confirmed=True, now=NOW)
    last = [e["payload"] for e in target.world.audit_entries() if e["kind"] == "protected_setting_changed"
            and e["payload"]["setting"] == "always_approve"]
    assert last and last[-1]["after"] == []
