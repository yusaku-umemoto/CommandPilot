"""REQ-84：コマンドの分類ルールの窓の4つの口（rules_row・rules_search・rules_overrides・rules_override_plan）。値はすべて架空。

窓は開かず、口の関数を直接呼んで確かめる。確かめること：今の一覧に無い識別子は断る／画面から受けるのは機種・識別子・新しい分類だけ（一般の変更の口からは書けない）／
確認が要る計画は札だけ返して書かない（札を渡す protected_apply で初めて書く）／重くする上書きはすぐ書く。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.safety.classify import classify, load_rules
from commandpilot.safety.classify.overrides import refs_for_reasons
from commandpilot.safety.protected.rules_file import read_file
from commandpilot.safety.protected import values
from commandpilot.settings.config import Config
from tests.gui.helpers import Rig
from tests.protected_support import World

OS = "linux"


def _ident(command: str) -> str:
    rules = load_rules(OS)
    result = classify(command, rules=rules)
    return refs_for_reasons(rules, [reason.entry_id for reason in result.reasons if reason.entry_id])[0].ident


@pytest.fixture
def world(tmp_path: Path) -> World:
    w = World(tmp_path)
    w.write_devices()
    w.write_config(Config())
    w.confirm_everything()
    return w


@pytest.fixture
def rig(tmp_path: Path, world: World):
    r = Rig(tmp_path, devices_file=world.devices_file)
    yield r
    r.close()


def file_overrides(world: World) -> tuple:
    return read_file(world.paths.overrides_file)[0].get(OS, ())


def test_the_four_doors_are_public_and_take_no_confirmation_flag() -> None:
    import inspect

    from commandpilot.gui.bridge import PUBLIC_NAMES, Api

    for name in ("rules_row", "rules_search", "rules_overrides", "rules_override_plan"):
        assert name in PUBLIC_NAMES
        assert not {"confirmed", "approve", "token", "yes"} & set(inspect.signature(getattr(Api, name)).parameters)


def test_rules_row_opens_the_row_from_the_os_and_the_id(rig: Rig) -> None:
    result = rig.api.rules_row(OS, _ident("apt-get install squid"))
    assert result["ok"] is True and OS in result["oses"]
    row = result["row"]
    assert row["file"] == "linux.yaml" and row["category"] == "change" and row["original"] == "change"
    assert row["category_label"] == "変更" and "apt" in row["item"] and row["conditions"]
    assert row["section_label"] == "変更"


def test_rules_row_refuses_an_id_that_is_not_in_the_current_list(rig: Rig) -> None:
    result = rig.api.rules_row(OS, "0123456789abcdef")
    assert result["ok"] is False and result["code"] == "not_found"
    assert rig.api.rules_row("no-such-os", "0123456789abcdef")["ok"] is False
    assert rig.api.rules_row(OS, 5)["ok"] is False and rig.api.rules_row(None, "x")["ok"] is False


def test_rules_search_finds_the_row_a_command_hits(rig: Rig) -> None:
    result = rig.api.rules_search(OS, "apt-get install squid")
    assert result["ok"] is True and result["category"] == "change" and result["decision"] == "pattern"
    assert [row["ident"] for row in result["rows"]] == [_ident("apt-get install squid")]
    simulated = rig.api.rules_search(OS, "apt-get -s install squid")
    assert simulated["category"] == "read" and simulated["rows"][0]["category"] == "read"
    nothing = rig.api.rules_search(OS, "zzz-unknown-tool")
    assert nothing["rows"] == [] and nothing["decision"] == "unmatched"
    first = rig.api.rules_search(OS, "")
    assert first["ok"] is True and len(first["rows"]) > 0 and first["truncated"] is True
    assert rig.api.rules_search(OS, "x" * 5000)["ok"] is False


def test_a_weakening_plan_returns_only_a_token_and_writes_nothing(rig: Rig, world: World) -> None:
    result = rig.api.rules_override_plan(OS, _ident("apt-get install squid"), "read")
    assert result["ok"] is True and result["confirm"] is True and result["applied"] is False and result["token"]
    (lowering,) = result["lowerings"]
    assert "承認なしで送られる" in lowering["warning"]
    assert not world.paths.overrides_file.exists() and "rule_override_changed" not in world.audit_kinds()
    applied = rig.api.protected_apply(result["token"])
    assert applied["ok"] is True and applied["applied"] is True
    assert [item.new for item in file_overrides(world)] == ["read"]
    assert world.audit_kinds()[-1] == "rule_override_changed"
    assert rig.api.protected_apply(result["token"])["ok"] is False  # 札は1回だけ
    state = rig.api.rules_overrides(OS)
    assert state["ok"] is True and state["count"] == 1 and state["weakening_count"] == 1
    assert [row["state"] for row in state["overrides"]] == ["effective"] and state["pending"] == [] and state["errors"] == []
    row = rig.api.rules_row(OS, _ident("apt-get install squid"))["row"]
    assert row["category"] == "read" and row["original"] == "change"  # 今の分類と元の分類が分かれて出る


def test_a_strengthening_plan_is_written_at_once(rig: Rig, world: World) -> None:
    result = rig.api.rules_override_plan(OS, _ident("ls -l"), "danger")
    assert result["ok"] is True and result["applied"] is True and "confirm" not in result
    assert [item.new for item in file_overrides(world)] == ["danger"]
    assert world.audit_kinds()[-1] == "rule_override_changed"


def test_remove_and_no_change(rig: Rig, world: World) -> None:
    ident = _ident("ls -l")
    rig.api.rules_override_plan(OS, ident, "danger")
    noop = rig.api.rules_override_plan(OS, ident, "danger")
    assert noop["ok"] is True and noop["applied"] is True and noop["items"] == 0
    removal = rig.api.rules_override_plan(OS, ident, "remove")
    assert removal["confirm"] is True  # 元の分類（参照系）のほうが軽い
    rig.api.protected_apply(removal["token"])
    assert file_overrides(world) == ()


def test_bad_arguments_are_refused(rig: Rig, world: World) -> None:
    assert rig.api.rules_override_plan(OS, _ident("ls -l"), "bogus")["ok"] is False
    assert rig.api.rules_override_plan(OS, "0123456789abcdef", "read")["code"] == "not_found"
    assert rig.api.rules_override_plan(OS, 1, "read")["ok"] is False
    assert not world.paths.overrides_file.exists()


def test_the_general_door_does_not_take_a_rules_override(rig: Rig, world: World) -> None:
    item = {"os": OS, "file": "linux.yaml", "section": "change", "ident": _ident("apt-get install squid"), "item": "x", "original": "change", "new": "read"}
    import json

    result = rig.api.protected_plan({"mode": "set", "changes": [{"place": values.rules_place(OS), "setting": values.R_OVERRIDES,
                                                                  "value": [json.dumps(item, sort_keys=True)]}]})
    assert result["ok"] is False and result["code"] == "invalid_input"
    assert not world.paths.overrides_file.exists()


def test_a_hand_written_weakening_override_shows_as_pending_and_manual_edit(rig: Rig, world: World) -> None:
    from commandpilot.safety.classify.overrides import RuleOverride, dump_file_text

    rules = load_rules(OS)
    ref = refs_for_reasons(rules, [reason.entry_id for reason in classify("apt-get install squid", rules=rules).reasons if reason.entry_id])[0]
    item = RuleOverride(OS, ref.file, ref.section, ref.ident, ref.item, "change", "read")
    world.paths.overrides_file.parent.mkdir(parents=True, exist_ok=True)
    world.paths.overrides_file.write_text(dump_file_text({OS: (item,)}), encoding="utf-8")
    state = rig.api.rules_overrides(OS)
    assert state["count"] == 0 and len(state["pending"]) == 1
    edits = rig.api.settings_view()["manual_edits"]
    assert any(edit["place"] == values.rules_place(OS) and edit["lowered"] for edit in edits)
