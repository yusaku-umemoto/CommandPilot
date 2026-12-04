"""AI の欄（gui/ai_pane.py）で、役割ごとのプロファイル（config.toml の ``[llm]``。REQ-57 B-3）が動くこと。偽の端末・偽の LLM（画面は開かない）。値は架空。

見る：状態の帯に複数の送り先が出る（始めの知らせにも）／許可の無いプロファイルは主で代わりに呼び、「代わりに呼びました」が進み具合の知らせ（手の一覧とは別）と
報告のテキストに出る／主だけのときは今までと同じ。
"""

from __future__ import annotations

import json

import pytest

from commandpilot.settings.config import save_llm_roles
from tests.flows.investigate_support import Brain, plan, sufficient
from tests.gui.ai_support import OTHER_PROFILE, make_ai_rig


@pytest.fixture
def rigs(tmp_path):
    made = []

    def make(**kw):
        rig = make_ai_rig(tmp_path / f"r{len(made)}", **kw)
        made.append(rig)
        return rig

    yield make
    for rig in made:
        rig.close()


ASK = "web01 の nginx が 502 を返す原因を調べてください"


def run(rig, profile_id=None):
    device, target = rig.new_device({"ls /var/log": {"output": "nginx\r\n"}})
    assert rig.panes.start(target, ASK, profile_id)["ok"]
    return rig.events.wait("ai_finished", gen=1)[0]


def test_without_a_role_setting_nothing_changes_in_the_band(rigs):
    rig = rigs(brain=Brain(plans=[plan("ls /var/log"), sufficient()]))
    finished = run(rig)
    assert finished["outcome"]["exit_code"] == 0
    started = rig.events.of("ai_started")[0]
    assert started["targets"] == [] and started["targets_text"] == ""
    states = [e for e in rig.events.of("ai_progress") if e["section"] == "state"]
    assert states and all(e["targets"] == [] and e["targets_text"] == "" for e in states)
    assert not [e for e in rig.events.of("ai_progress") if e.get("kind") == "substituted"]


def test_a_role_setting_shows_every_destination_in_the_start_notice_and_in_every_state_band(rigs):
    rig = rigs(brain=Brain(plans=[plan("ls /var/log"), sufficient()]), profile_ids=("default", OTHER_PROFILE))
    save_llm_roles(rig.locations.config_file, OTHER_PROFILE, "", {})
    finished = run(rig, "default")
    assert finished["outcome"]["exit_code"] == 0
    started = rig.events.of("ai_started")[0]
    assert [(t["label"], t["name"], t["substituted"]) for t in started["targets"]] == [("strong", "偽の LLM", False), ("fast", "2つ目の偽の LLM", False)]
    assert started["targets_text"].startswith("strong 偽の LLM（") and "／fast 2つ目の偽の LLM（" in started["targets_text"]
    states = [e for e in rig.events.of("ai_progress") if e["section"] == "state"]
    assert states and all(e["targets_text"] == started["targets_text"] for e in states)
    assert "LLM：strong 偽の LLM" in finished["report_text"]


def test_a_profile_the_folder_does_not_allow_is_replaced_and_told_in_the_progress_notices_and_the_report(rigs):
    rig = rigs(brain=Brain(plans=[plan("ls /var/log"), sufficient()]), profile_ids=("default",))
    save_llm_roles(rig.locations.config_file, OTHER_PROFILE, "", {})
    # 許可の無いプロファイルは、設定に持っていても、送り先にしない
    path = rig.root / "llm-profiles.json"
    data = json.loads(path.read_text("utf-8"))
    data["profiles"].append({**data["profiles"][0], "id": OTHER_PROFILE, "name": "許可の無い LLM"})
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    finished = run(rig)
    assert finished["outcome"]["exit_code"] == 0
    notices = [e for e in rig.events.of("ai_progress") if e.get("kind") == "substituted"]
    assert notices and {e["part"] for e in notices} == {"intake", "read_output"} | ({"read_judge"} & {e["part"] for e in notices})
    assert all(e["text"].endswith("「偽の LLM」で代わりに使用しました") and "「許可の無い LLM」の許可がない" in e["text"] for e in notices)
    assert len({e["text"] for e in notices}) == len(notices)  # 同じ部品・同じ理由は1回
    steps = [e for e in rig.events.of("ai_progress") if e["section"] == "progress" and e.get("kind") != "substituted"]
    assert steps and all("number" in e for e in steps)  # 手の一覧には混ざらない
    state = [e for e in rig.events.of("ai_progress") if e["section"] == "state"][-1]
    assert any(t["substituted"] and t["label"] == "fast" for t in state["targets"]) and "（代わり）" in state["targets_text"]
    assert "代わりに使用しました" in finished["report_text"] and "（代わり）" in finished["report_text"]
    assert rig.client.prompts and len(rig.client.prompts) == len(rig.brain.calls)  # 送ったのは主の接続だけ（許可の無い先へは1回も送らない）
