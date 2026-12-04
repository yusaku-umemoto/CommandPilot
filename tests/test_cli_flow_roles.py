"""``commandpilot-cli flow run investigate --device`` が、役割ごとのプロファイル（config.toml の ``[llm]``。REQ-57 B-2）を、画面と同じ決め方で使うこと。

機器は偽の端末、LLM は偽の接続。値はすべて架空。見る：始めの知らせに送り先を全部出す／状態の行に全部出す／許可の無いプロファイルは主で代わりに呼び、
知らせを出して、許可の無い先へは送らない／``--dry-run`` は依頼の整理に決まったプロファイルを言う／役割の設定が無ければ今までと同じ。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.settings.config import save_llm_roles
from tests.flows.investigate_support import Brain, plan, sufficient
from tests.test_cli_flow_investigate import OTHER, investigate, make_rig


def add_second_profile(root: Path) -> None:
    path = root / "llm-profiles.json"
    data = json.loads(path.read_text("utf-8"))
    data["profiles"].append({**data["profiles"][0], "id": OTHER, "name": "速いほう"})
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def called_profiles(rig) -> set[str]:  # noqa: ANN001
    return {row["profile"]["id"] for row in rig.task_rows() if row["type"] == "part_called"}


@pytest.fixture
def make(tmp_path: Path):
    made = []

    def build(*, allowed: tuple[str, ...], fast: str = OTHER):
        rig = make_rig(tmp_path / f"r{len(made)}", profile_ids=allowed, brain=Brain(plans=[plan("ls /var/log"), sufficient()]), scripts={"ls /var/log": {"output": "nginx\r\n"}})
        made.append(rig)
        add_second_profile(rig.root)
        if fast:
            save_llm_roles(rig.root / "config.toml", fast, "", {})
        return rig

    yield build
    for rig in made:
        rig.device.close()


def test_without_a_role_setting_it_is_the_same_as_before(make):
    rig = make(allowed=("default",), fast="")
    code, out, err = rig.run(investigate())
    assert code == 0, err
    assert "役割ごとの送り先" not in err and called_profiles(rig) == {"default"} and "代わりに呼びました" not in err
    assert "LLM：偽の LLM" in err  # 状態の行は、主のプロファイルの名前だけ


def test_a_role_setting_shows_every_destination_at_the_start_and_in_the_state_line_and_calls_each_profile(make):
    rig = make(allowed=("default", OTHER))
    code, out, err = rig.run(investigate("--profile", "default"))
    assert code == 0, err
    assert "役割ごとの送り先：strong 偽の LLM（" in err and "／fast 速いほう（" in err  # 始めの知らせ
    assert "LLM：strong 偽の LLM（" in err and "／fast 速いほう（" in err.split("LLM：strong", 1)[1]  # 状態の行
    assert called_profiles(rig) == {"default", OTHER}  # fast の部品は速いほう、strong の部品は主
    calls = [row for row in rig.task_rows() if row["type"] == "part_called"]
    assert {(row["role"], row["profile"]["id"]) for row in calls} == {("fast", OTHER), ("strong", "default")}
    assert "代わりに呼びました" not in err


def test_a_profile_the_folder_does_not_allow_is_replaced_with_a_notice_and_never_sent_to(make):
    rig = make(allowed=("default",))
    code, out, err = rig.run(investigate())
    assert code == 0, err
    assert called_profiles(rig) == {"default"}  # 許可の無い先には送らない
    assert "fast（依頼の整理）は「速いほう」の許可がないので、「偽の LLM」で代わりに使用しました" in err
    assert "（代わり）" in err and "役割ごとの送り先：strong 偽の LLM（" in err
    events = [row for row in rig.task_rows() if row["type"] == "profile_substituted"]
    assert events and {row["reason"] for row in events} == {"folder_not_allowed"}
    assert all(row["decided_profile"]["id"] == OTHER and row["called_profile"]["id"] == "default" for row in events)


def test_the_dry_run_names_the_profile_that_the_role_decides_for_the_intake(make):
    rig = make(allowed=("default", OTHER))
    code, out, err = rig.run(investigate("--profile", "default", "--dry-run"))
    assert code == 0, err
    assert "依頼の整理に使うプロファイル：速いほう（" in out and rig.brain.calls == [] and rig.opened_calls == []  # 送らない・つながない


def test_the_dry_run_keeps_the_main_when_the_decided_profile_is_not_allowed(make):
    rig = make(allowed=("default",))
    code, out, err = rig.run(investigate("--dry-run"))
    assert code == 0, err
    assert "依頼の整理に使うプロファイル" not in out and rig.brain.calls == []
