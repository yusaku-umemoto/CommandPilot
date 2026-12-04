"""REQ-79：CLI（``flow run investigate``）の乗り込みの記録と乗り込める機器の知らせ。--json に hops の一覧・文の報告に【乗り込みの記録】・進み具合に台数の知らせ。
端末ログが一時停止中の接続は使い回さない。偽の端末・偽の LLM だけを使う。値は架空。pilot-call の結果は変わらない。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from commandpilot.cli.hop_open import CliHopOpening, CliOpened
from commandpilot.flows.hop_support import OpenRequest
from commandpilot.safety.gate.link import LOG_PAUSED
from commandpilot.settings.devices.model import Device
from tests.flows.investigate_support import Brain, plan, sufficient
from tests.test_cli_flow_hop_route import leave_plan, two  # noqa: F401
from tests.test_cli_flow_investigate import investigate

STEPS = [plan("ssh web02"), plan("hostname"), leave_plan(), sufficient(1, 2)]


def test_the_json_result_has_the_hops_with_from_to_route_prompt_check_and_return(two):  # noqa: F811
    rig = two(Brain(plans=list(STEPS)))
    code, out, err = rig.run(investigate("--json"))
    assert code == 0, err
    result = json.loads(out)["result"]
    assert len(result["hops"]) == 1
    hop = result["hops"][0]
    assert (hop["source"], hop["dest"], hop["route"]) == ("core1", "web02", "tab")
    assert hop["route_text"] == "登録の経路で新しいタブ〈直接〉" and hop["prompt_check"] == "match" and hop["returned"] == "returned"
    assert hop["text"] == "機器 web02 に乗り込みました（元：core1。道：登録の経路で新しいタブ〈直接〉。プロンプトのホスト名が登録と一致）。元の機器に戻りました"
    for key in ("conclusion", "evidence", "criteria_results", "unknowns", "next_steps", "task_id", "report_made_by", "steps", "end_kind"):
        assert key in result, key  # 今の欄は変えない


def test_the_hops_list_is_empty_without_a_hop(two):  # noqa: F811
    rig = two(Brain(plans=[plan("ls /var/log"), sufficient(1, 2)]))
    rig.rig.device.script("ls /var/log", output="nginx\r\n")
    code, out, err = rig.run(investigate("--json"))
    assert code == 0, err
    assert json.loads(out)["result"]["hops"] == []


def test_the_human_report_has_the_hop_record_section_only_with_a_hop(two):  # noqa: F811
    rig = two(Brain(plans=list(STEPS)))
    code, out, err = rig.run(investigate())
    assert code == 0, err
    assert "【乗り込みの記録】" in out and "機器 web02 に乗り込みました（元：core1" in out and "元の機器に戻りました" in out
    assert out.index("【推奨する次の対応】") < out.index("【乗り込みの記録】") < out.index("【詳しい根拠】")


def test_the_human_report_has_no_hop_section_without_a_hop(two):  # noqa: F811
    rig = two(Brain(plans=[plan("ls /var/log"), sufficient(1, 2)]))
    rig.rig.device.script("ls /var/log", output="nginx\r\n")
    code, out, err = rig.run(investigate())
    assert code == 0, err
    assert "【乗り込みの記録】" not in out


def test_the_progress_tells_how_many_devices_were_told_to_the_ai(two):  # noqa: F811
    rig = two(Brain(plans=list(STEPS)))
    code, _out, err = rig.run(investigate())
    assert code == 0, err
    assert "乗り込める機器：1 台を AI に伝えました" in err


class _Link:
    def __init__(self, state: str | None) -> None:
        self.state = state
        self.is_closed = False

    def log_problem(self) -> str | None:
        return self.state


def _opening(link: _Link) -> tuple[CliHopOpening, Device]:
    device = Device("web02", "192.0.2.22", "ssh", 22, None, "utf-8", None, ("本番",))
    opened = SimpleNamespace(link=link, close=lambda: None)
    opening = CliHopOpening(None, opener=lambda devices, dev, **kwargs: opened, open_args={})  # type: ignore[arg-type]
    result = opening.open_new(device, OpenRequest("core1"))
    assert isinstance(result, CliOpened)
    return opening, device


def test_a_connection_with_a_paused_terminal_log_is_not_reused_and_is_reported_as_paused():
    link = _Link(LOG_PAUSED)
    opening, device = _opening(link)
    assert opening.find_open(device) is None and opening.has_paused(device) is True
    link.state = None  # 再開した
    assert opening.find_open(device) is not None and opening.has_paused(device) is False


def test_without_an_open_connection_nothing_is_paused():
    opening = CliHopOpening(None, open_args={})  # type: ignore[arg-type]
    device = Device("web02", "192.0.2.22", "ssh", 22, None, "utf-8", None, ("本番",))
    assert opening.has_paused(device) is False and opening.find_open(device) is None
