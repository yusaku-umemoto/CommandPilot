"""AI の欄の「最初に選ぶプロファイル」（REQ-81 件32。flows/investigate_setup.py の ``Options.default_id``・gui/ai_pane.py の ``ai_options`` の ``default_id``）。

既定のプロファイル（llm-profiles.json の active）が、その機器のフォルダで使えればそれ。使えなければ、使えるものの先頭。空のままにしない。
偽の端末＋偽の LLM だけ（画面は開かない）。値はすべて架空。
"""

from __future__ import annotations

import json

import pytest

from commandpilot.flows import investigate_setup as setup
from tests.gui.ai_support import OTHER_PROFILE, make_ai_rig

THIRD = "c" * 32


@pytest.fixture
def make(tmp_path):
    made = []

    def build(**kw):
        rig = make_ai_rig(tmp_path / f"r{len(made)}", **kw)
        made.append(rig)
        return rig

    yield build
    for rig in made:
        rig.close()


def set_active(rig, profile_id: str, *, add_third: bool = False) -> None:
    path = rig.root / "llm-profiles.json"
    data = json.loads(path.read_text("utf-8"))
    if add_third:
        data["profiles"].append({**data["profiles"][0], "id": THIRD, "name": "3つ目の偽の LLM"})
    data["active"] = profile_id
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_the_default_profile_is_chosen_first_when_the_folder_allows_it(make):
    rig = make(profile_ids=("default", OTHER_PROFILE))
    set_active(rig, OTHER_PROFILE)  # 既定のプロファイルを2つ目にする
    _, target = rig.new_device()
    found = rig.panes.options(target)
    assert found["ok"] is True and [c["id"] for c in found["choices"]] == ["default", OTHER_PROFILE]
    assert found["default_id"] == OTHER_PROFILE  # 先頭ではなく、既定のもの


def test_the_first_allowed_profile_is_chosen_when_the_default_cannot_be_used_in_the_folder(make):
    rig = make(profile_ids=("default", OTHER_PROFILE))
    set_active(rig, THIRD, add_third=True)  # 既定のプロファイルは、このフォルダが許していない
    _, target = rig.new_device()
    found = rig.panes.options(target)
    assert [c["id"] for c in found["choices"]] == ["default", OTHER_PROFILE]
    assert found["default_id"] == "default"  # 使えるものの先頭（空にしない）


def test_a_single_allowed_profile_is_the_default_id_too(make):
    rig = make(profile_ids=("default",))
    _, target = rig.new_device()
    assert rig.panes.options(target)["default_id"] == "default"


def test_the_options_of_the_flow_carry_the_default_id_and_it_is_always_one_of_the_choices(make):
    rig = make(profile_ids=("default", OTHER_PROFILE))
    set_active(rig, OTHER_PROFILE)
    _, target = rig.new_device()
    found = setup.options(rig.locations, target.device_name)
    assert isinstance(found, setup.Options)
    assert found.default_id == OTHER_PROFILE and found.default_id in {choice.id for choice in found.choices}
