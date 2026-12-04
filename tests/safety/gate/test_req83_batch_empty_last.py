"""REQ-83：まとめて送った最後のコマンドが何も出さないとき、終わりを見落とさない（再現の試験）。値は架空。

AI 用のシェル（dash）は、先に打った行を受け取った時点で画面に出す（端末のエコー）。そのうえで最後のコマンドが
何も出さない（``grep`` が何も見つけず終了コード 1）と、最後の行は「プロンプト プロンプト」と同じ行に2つ並ぶ。
今までは、プロンプト1つちょうどの行しか認めなかったので、終わりが「分からない」になり、30秒後に
「出力が長時間止まっています」が出ていた。
"""

from __future__ import annotations

from commandpilot.safety.gate import port
from commandpilot.safety.gate.run_result import RunStatus
from commandpilot.safety.gate.step import SendMode, Step
from tests.safety.gate.fake_device import FakeDevice, signal

PROMPT = "core-sw01$ "  # 本物では AI 用のシェルのプロンプト（CPSH…$）。ここでは接続先の確認に通る名前にする
FIRST = "tail -n 20 /var/log/unattended-upgrades/unattended-upgrades.log"
SECOND = "ss -tln | grep 3128"
LOG_TEXT = "2026-11-28 12:00:00 No packages found that can be upgraded unattended\r\n"


def _batch() -> Step:
    return Step("core1", (FIRST, SECOND), SendMode.BATCH)


def _script_dash(device: FakeDevice) -> None:
    """dash の先打ちのまね：2行を受け取ってから、1つ目の出力 → プロンプト → 2つ目（何も出さない）→ プロンプト。"""
    held: dict[str, str | None] = {}

    def first(dev: FakeDevice, line: str, marker: str | None) -> None:
        held["marker"] = marker
        dev.say(line + "\r\n")  # 端末のエコー（シェルが読む前に出る）

    def second(dev: FakeDevice, line: str, marker: str | None) -> None:
        dev.say(line + "\r\n")
        parts = [LOG_TEXT]
        if held.get("marker"):
            parts.append(signal(held["marker"], 0))
        parts.append(PROMPT)  # 2つ目を読む前のプロンプト
        if marker:
            parts.append(signal(marker, 1))  # grep は何も出さず、終了コードは 1
        parts.append(PROMPT)
        dev.say("".join(parts))

    device.script(FIRST, handler=first)
    device.script(SECOND, handler=second)


def test_an_unmarked_batch_whose_last_command_prints_nothing_is_seen_to_finish(make_device_world):
    w = make_device_world(prompt=PROMPT, device_options={"shell": "other"}, long_stall=0.4)
    _script_dash(w.device)
    result = w.run(_batch())
    assert result.status is RunStatus.FINISHED
    assert w.human.of_type(port.LongStallQuestion) == []
    assert [line.exit_code for line in result.lines] == [None, None]
    assert [line.marker_id for line in result.lines] == [None, None]
    assert "No packages found" in result.output


def test_an_unmarked_batch_can_be_followed_by_the_next_step(make_device_world):
    w = make_device_world(prompt=PROMPT, device_options={"shell": "other"}, long_stall=0.4)
    _script_dash(w.device)
    first = w.run(_batch())
    assert first.status is RunStatus.FINISHED
    w.device.script("pwd", output="/home\r\n", marker=False)
    second = w.run(Step.single("core1", "pwd"))
    assert second.status is RunStatus.FINISHED and "/home" in second.output


def test_a_marked_batch_whose_last_command_prints_nothing_gets_its_exit_codes(make_device_world):
    w = make_device_world(prompt=PROMPT, long_stall=0.4)
    _script_dash(w.device)
    result = w.run(_batch())
    assert [line.exit_code for line in result.lines] == [0, 1]
    assert w.human.of_type(port.LongStallQuestion) == []
    assert result.status is RunStatus.FINISHED  # grep の 1 は想定内


def test_a_marked_batch_is_followed_by_the_next_step_without_a_refusal(make_device_world):
    w = make_device_world(prompt=PROMPT, long_stall=0.4)
    _script_dash(w.device)
    assert w.run(_batch()).status is RunStatus.FINISHED
    w.device.script("pwd", output="/home\r\n")
    second = w.run(Step.single("core1", "pwd"))
    assert second.status is RunStatus.FINISHED and second.lines[0].exit_code == 0
