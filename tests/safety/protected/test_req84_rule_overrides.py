"""REQ-84：コマンドの分類の上書き（user-rules/overrides.json）の保護された設定としての扱い。値はすべて架空。

確かめること：効く上書きの決め方（手で足した弱める上書きは効かず、手での書き換えとして見つかる・重くする上書きはすぐ効く）／確認が要るのは弱める向きだけ／
監査ログを先に書き、書けなければファイルを書かない／計画のあとにファイルが変われば断る／上書きを消す・「この値を使う」・「元に戻す」。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.safety.classify import Category, classify, load_rules
from commandpilot.safety.classify.overrides import OVERRIDES_LABEL, RuleOverride, dump_file_text, refs_for_reasons
from commandpilot.safety.protected.rules_file import read_file
from commandpilot.safety.protected import change, detect, guard, operations, values
from commandpilot.safety.protected.confirmed import HOW_SCREEN, human_confirmed
from commandpilot.safety.protected.history import read_saved
from commandpilot.settings.config import Config
from tests.protected_support import World

OS = "linux"
PLACE = values.rules_place(OS)


def _ref(command: str):
    rules = load_rules(OS)
    result = classify(command, rules=rules)
    refs = refs_for_reasons(rules, [reason.entry_id for reason in result.reasons if reason.entry_id])
    assert refs
    return refs[0]


def _override(command: str, new: str) -> RuleOverride:
    ref = _ref(command)
    return RuleOverride(OS, ref.file, ref.section, ref.ident, ref.item, ref.category, new)


@pytest.fixture
def world(tmp_path: Path) -> World:
    w = World(tmp_path)
    w.write_config(Config())
    w.write_devices()
    return w


def _write_file(world: World, *items: RuleOverride) -> Path:
    path = world.paths.overrides_file
    assert path is not None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_file_text({OS: items}), encoding="utf-8")
    return path


def _save_on_screen(world: World, *items: RuleOverride) -> None:
    world.log().record("rule_override_changed", place=PLACE, setting=values.R_OVERRIDES, before=[], after=values.overrides_value(items), os=OS,
                       changes=[])


def _apply(world: World, plan, *, confirmed: bool = True):
    return operations.write_plan(world.paths, plan, world.log(), confirmed=human_confirmed(HOW_SCREEN) if confirmed else None)


def test_a_hand_written_weakening_override_is_not_effective_and_is_found_as_a_manual_edit(world: World) -> None:
    _write_file(world, _override("apt-get install squid", "read"))
    effective = world.effective()
    assert effective.rule_overrides(OS) == ()  # 確かめるまで効かない
    assert effective.rule_override_count(OS) == 0
    edits = detect.find_manual_edits(effective)
    (edit,) = [item for item in edits if item.place == PLACE]
    assert edit.setting == values.R_OVERRIDES and edit.lowered is True
    assert [row.after for row in effective.rule_overrides_pending(OS)] == ["read"]


def test_a_hand_written_strengthening_override_is_effective_at_once(world: World) -> None:
    item = _override("ls -l", "danger")
    _write_file(world, item)
    effective = world.effective()
    assert effective.rule_overrides(OS) == (item,)
    assert effective.rule_override_count(OS) == 0  # 重くする上書きは「下げた設定」の件数に数えない
    (edit,) = [found for found in detect.find_manual_edits(effective) if found.place == PLACE]
    assert edit.lowered is False


def test_an_override_confirmed_on_screen_is_effective_and_counted(world: World) -> None:
    item = _override("apt-get install squid", "read")
    _write_file(world, item)
    _save_on_screen(world, item)
    effective = world.effective()
    assert effective.rule_overrides(OS) == (item,)
    assert effective.rule_override_count(OS) == 1
    assert not [edit for edit in detect.find_manual_edits(effective) if edit.place == PLACE]
    rules = load_rules(OS, overrides=effective.rule_overrides(OS))
    assert classify("apt-get install squid", rules=rules).category is Category.READ


def test_removing_a_confirmed_weakening_override_by_hand_takes_effect_at_once(world: World) -> None:
    item = _override("apt-get install squid", "read")
    _save_on_screen(world, item)  # 保存した値にはあるが、ファイルには無い（手で消した）
    effective = world.effective()
    assert effective.rule_overrides(OS) == ()


def test_removing_a_confirmed_strengthening_override_by_hand_waits_for_confirmation(world: World) -> None:
    item = _override("ls -l", "danger")
    _save_on_screen(world, item)
    effective = world.effective()
    assert effective.rule_overrides(OS) == (item,)  # 重いほう（保存した値）が効き続ける
    (edit,) = [found for found in detect.find_manual_edits(effective) if found.place == PLACE]
    assert edit.lowered is True


def test_confirmation_is_needed_only_for_the_weakening_direction(world: World) -> None:
    weaken = operations.plan_rule_override(world.paths, OS, _ref("apt-get install squid").ident, "read")
    assert weaken.needs_confirm and [item.setting for item in weaken.lowerings] == [values.R_OVERRIDES]
    view = operations.protected_confirm_view(weaken)
    (lowering,) = view["lowerings"]
    assert "承認なしで送られる" in lowering["warning"] and any(example.startswith("apt install") for example in lowering["examples"])
    assert any("変更 → 参照系" in note for note in lowering["notes"])
    strengthen = operations.plan_rule_override(world.paths, OS, _ref("ls -l").ident, "danger")
    assert strengthen.items and not strengthen.needs_confirm and not strengthen.lowerings


def test_a_weakening_plan_is_refused_without_the_human_mark_and_writes_nothing(world: World) -> None:
    plan = operations.plan_rule_override(world.paths, OS, _ref("apt-get install squid").ident, "read")
    with pytest.raises(change.ChangeError) as caught:
        _apply(world, plan, confirmed=False)
    assert caught.value.code == "confirmation_required"
    assert not world.paths.overrides_file.exists() and world.audit_kinds() == []


def test_the_audit_log_is_written_first_and_then_the_file(world: World) -> None:
    ident = _ref("apt-get install squid").ident
    plan = operations.plan_rule_override(world.paths, OS, ident, "read")
    _apply(world, plan)
    assert world.audit_kinds() == ["rule_override_changed"]
    entry = world.audit_entries()[0]
    assert entry["actor"]["entrance"] == "gui"
    payload = entry["payload"]
    assert payload["place"] == PLACE and payload["setting"] == values.R_OVERRIDES and payload["os"] == OS
    (row,) = payload["changes"]
    assert row["action"] == "add" and row["ident"] == ident and row["original"] == "change" and row["new"] == "read" and row["weakening"] is True
    data, errors = read_file(world.paths.overrides_file)
    assert not errors and [item.ident for item in data[OS]] == [ident]
    saved = read_saved(world.audit_file)
    assert values.overrides_from_value(saved.get(PLACE, values.R_OVERRIDES), OS) == data[OS]  # 「後」が保存した値になる
    effective = world.effective()
    assert effective.rule_override_count(OS) == 1 and not [e for e in detect.find_manual_edits(effective) if e.place == PLACE]


def test_when_the_audit_log_cannot_be_written_the_file_is_not_written(world: World, tmp_path: Path) -> None:
    plan = operations.plan_rule_override(world.paths, OS, _ref("apt-get install squid").ident, "read")
    blocker = tmp_path / "blocked"
    blocker.write_text("x", encoding="utf-8")
    from commandpilot.safety.audit import AuditLog

    broken = AuditLog(blocker / "audit.jsonl", entrance="gui")  # 親が普通のファイルなので書けない
    with pytest.raises(change.ChangeError) as caught:
        operations.write_plan(world.paths, plan, broken, confirmed=human_confirmed(HOW_SCREEN))
    assert caught.value.code == "audit_error"
    assert not world.paths.overrides_file.exists()


def test_a_file_changed_after_the_plan_is_refused(world: World) -> None:
    plan = operations.plan_rule_override(world.paths, OS, _ref("apt-get install squid").ident, "read")
    _write_file(world, _override("ls -l", "danger"))  # 確認を出したあとに、手で書き換えた
    with pytest.raises(change.ChangeError) as caught:
        _apply(world, plan)
    assert caught.value.code == "stale"
    assert world.audit_kinds() == []


def test_removing_an_override_returns_to_the_bundled_class_and_asks_when_that_is_lighter(world: World) -> None:
    ident = _ref("ls -l").ident
    _apply(world, operations.plan_rule_override(world.paths, OS, ident, "danger"))
    effective = world.effective()
    assert effective.rule_overrides(OS)
    removal = operations.plan_rule_override(world.paths, OS, ident, operations.RULE_REMOVE)
    assert removal.needs_confirm  # 元の分類（参照系）のほうが軽いので、確認が要る
    _apply(world, removal)
    data, _ = read_file(world.paths.overrides_file)
    assert data.get(OS, ()) == ()
    entry = world.audit_entries()[-1]["payload"]
    assert [row["action"] for row in entry["changes"]] == ["remove"] and entry["changes"][0]["weakening"] is True
    assert world.effective().rule_overrides(OS) == ()


def test_removing_a_weakening_override_needs_no_confirmation(world: World) -> None:
    ident = _ref("apt-get install squid").ident
    _apply(world, operations.plan_rule_override(world.paths, OS, ident, "read"))
    removal = operations.plan_rule_override(world.paths, OS, ident, "remove")
    assert not removal.needs_confirm
    _apply(world, removal, confirmed=False)
    assert world.effective().rule_overrides(OS) == ()


def test_a_missing_target_is_refused(world: World) -> None:
    with pytest.raises(change.ChangeError) as caught:
        operations.plan_rule_override(world.paths, OS, "0123456789abcdef", "read")
    assert caught.value.code == "not_found"
    with pytest.raises(change.ChangeError):
        operations.plan_rule_override(world.paths, OS, _ref("ls -l").ident, "bogus")


def test_the_same_class_as_the_bundled_one_is_no_override(world: World) -> None:
    plan = operations.plan_rule_override(world.paths, OS, _ref("apt-get install squid").ident, "change")
    assert operations.is_noop(plan)


def test_adopting_and_reverting_a_hand_written_override(world: World) -> None:
    item = _override("apt-get install squid", "read")
    path = _write_file(world, item)
    adopt = operations.plan_adopt(world.paths, [(PLACE, values.R_OVERRIDES)])
    assert adopt.needs_confirm  # 下げる値なので、確認の窓を通る
    _apply(world, adopt)
    assert world.effective().rule_override_count(OS) == 1
    assert world.audit_kinds()[-1] == "rule_override_changed"
    # 手で別の弱める上書きを足して、元に戻す
    second = _override("ls -l", "unknown")
    path.write_text(dump_file_text({OS: (item, second)}), encoding="utf-8")
    revert = operations.plan_revert(world.paths, [(PLACE, values.R_OVERRIDES)])
    _apply(world, revert, confirmed=revert.needs_confirm)
    data, _ = read_file(path)
    assert data[OS] == (item,)


def test_a_broken_file_is_not_used_and_cannot_be_overwritten(world: World) -> None:
    path = world.paths.overrides_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json", encoding="utf-8")
    effective = world.effective()
    assert effective.rule_overrides(OS) == () and effective.rules_file_errors
    assert effective.rules_file_errors[0].file == OVERRIDES_LABEL
    with pytest.raises(change.ChangeError) as caught:
        operations.plan_rule_override(world.paths, OS, _ref("ls -l").ident, "danger")
    assert caught.value.code == "config_error"


def test_the_generic_door_validates_the_value_shape(world: World) -> None:
    with pytest.raises(change.ChangeError):
        change.plan_change(world.paths, [change.SettingChange(PLACE, values.R_OVERRIDES, "not a list")])
    with pytest.raises(change.ChangeError):
        change.plan_change(world.paths, [change.SettingChange(PLACE, values.R_OVERRIDES, ['{"os":"linux"}'])])
    with pytest.raises(change.ChangeError):
        change.plan_change(world.paths, [change.SettingChange("rules:unknown-os", values.R_OVERRIDES, [])])
    item = _override("ls -l", "danger")
    with pytest.raises(change.ChangeError):  # 場所の機種と、上書きの機種が違う
        change.plan_change(world.paths, [change.SettingChange(values.rules_place("cisco-ios"), values.R_OVERRIDES, [item.canonical()])])


def test_the_file_text_is_in_a_fixed_shape(world: World) -> None:
    ident = _ref("ls -l").ident
    _apply(world, operations.plan_rule_override(world.paths, OS, ident, "danger"))
    raw = json.loads(world.paths.overrides_file.read_text("utf-8"))
    assert raw["version"] == 1 and list(raw["overrides"]) == [OS]
    (row,) = raw["overrides"][OS]
    assert set(row) == {"file", "section", "ident", "item", "original", "new"} and row["new"] == "danger"


def test_the_flows_load_the_effective_overrides(world: World) -> None:
    """調査の準備（prepare）と同じ道：効いている上書きを当てた一覧で分類する。手で足した弱める上書きは当たらない。"""
    item = _override("apt-get install squid", "read")
    _write_file(world, item)
    pending = world.effective()
    assert classify("apt-get install squid", rules=load_rules(OS, overrides=pending.rule_overrides(OS))).category is Category.CHANGE
    _save_on_screen(world, item)
    confirmed = world.effective()
    assert classify("apt-get install squid", rules=load_rules(OS, overrides=confirmed.rule_overrides(OS))).category is Category.READ
    assert guard.load_effective(world.paths).rule_override_count(OS) == 1
