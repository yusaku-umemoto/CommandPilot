"""人の番（流れ flows/investigate.py の ``_human_turn``）で、別の機器へ移る形を広く見つけること・確かめられないコマンドの注記が知らせに出ること（REQ-92）。

偽の端末（機器）＋偽の LLM＋偽の人の番の口。端末ログの2つのファイルは手で書いた一時フォルダのもの（読み取りそのものは test_human_turn_req92.py）。値はすべて架空。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.flows import human_turn as ht
from commandpilot.flows import progress as pg
from tests.flows.investigate_support import plan, sufficient
from tests.flows.test_investigate_human_turn_req86 import FakePort, Logs, press_on_first_plan, setup, worlds  # noqa: F401 - worlds は試験の道具（fixture）

PROMPT = "core-sw01# "


def type_lines(logs: Logs, *items: tuple[str, str, str | None]) -> None:
    """人が打った行（打った文字, 機器のこだま, 出力）を、端末ログの2つのファイルへ書く。こだまはプロンプトの行の続きに出る（プロンプトは人の番の前に出ている）。"""
    with logs.events.open("a", encoding="utf-8") as events, logs.raw.open("a", encoding="utf-8") as raw:
        for keys, echo, output in items:
            events.write(json.dumps({"kind": "send", "by": "human", "text": keys}, ensure_ascii=False) + "\n")
            raw.write(f"{echo}\r\n" + (f"{output}\r\n" if output else "") + PROMPT)


def start(logs: Logs) -> None:
    logs.raw.write_text(PROMPT, encoding="utf-8")  # 人の番の前：プロンプトの行の途中


def llm_text(w) -> str:
    return "\n".join(value for _name, sources in w.brain.calls for value in sources.values())


def not_handed_notices(w) -> list[pg.NoticeProgress]:
    return [item for item in w.progress.items if isinstance(item, pg.NoticeProgress) and item.kind == pg.NOTICE_HUMAN_NOT_HANDED]


@pytest.mark.parametrize(
    "hop",
    [
        "ssh -i ~/.ssh/key admin@192.0.2.50",
        "ssh -o StrictHostKeyChecking=no 192.0.2.50",
        "ssh -J jump01 192.0.2.50",
        "ssh -A 192.0.2.50",
        "sudo ssh 192.0.2.50",
        "/usr/bin/ssh 192.0.2.50",
        "cd /tmp; ssh 192.0.2.50",
        "telnet 192.0.2.50",
    ],
)
def test_the_flow_sees_any_ssh_form_as_a_hop_and_hands_over_nothing_after_it(worlds, monkeypatch, tmp_path: Path, hop):  # noqa: F811
    w, logs = setup(worlds, monkeypatch, tmp_path)
    start(logs)
    p = FakePort(
        on_wait=lambda: type_lines(
            logs,
            ("hostname\r", f"{PROMPT}hostname".removeprefix(PROMPT), "web01"),
            (hop + "\r", hop, "REMOTE-BANNER"),
            ("cat /etc/hostname\r", "cat /etc/hostname", "REMOTE-ONLY-OUTPUT"),
        )
    )
    press_on_first_plan(w, p, plan("df -h"), sufficient(1, 2))
    outcome = w.run(human_turn=p)
    assert outcome.exit_code == 0
    assert p.resumed_info[0]["handed"] == 1 and p.resumed_info[0]["skipped"] == 2
    assert "REMOTE-BANNER" not in llm_text(w) and "REMOTE-ONLY-OUTPUT" not in llm_text(w)
    ended = w.of("human_turn_ended")[0]
    assert ht.NOTE_HOPPED in ended["notes"]
    assert any(item.text == ht.NOTE_HOPPED and item.level == "warning" for item in not_handed_notices(w))


def test_the_flow_tells_the_human_when_a_command_could_not_be_verified(worlds, monkeypatch, tmp_path: Path):  # noqa: F811
    w, logs = setup(worlds, monkeypatch, tmp_path)
    start(logs)
    # Tab を押したのに、機器が返した行が打った文字と食い違う（書き直しなどで、実行した行が決まらない）
    p = FakePort(on_wait=lambda: type_lines(logs, ("cat /etc/sh\t\r", "ls -l /tmp", "HIDDEN-HASH-LINE"), ("uname -a\r", "uname -a", "Linux web01 6.1.0")))
    press_on_first_plan(w, p, plan("df -h"), sufficient(1, 2))
    outcome = w.run(human_turn=p)
    assert outcome.exit_code == 0
    assert "HIDDEN-HASH-LINE" not in llm_text(w)
    ended = w.of("human_turn_ended")[0]
    assert ht.NOTE_UNVERIFIED in ended["notes"] and ended["log_ok"] is True
    warnings = [item for item in not_handed_notices(w) if item.text == ht.NOTE_UNVERIFIED]
    assert len(warnings) == 1 and warnings[0].level == "warning"
    facts = [row for row in w.of("memo_added") if row["source"]["command"].startswith(ht.MARK_HUMAN)]
    assert any(ht.UNVERIFIED_LABEL in row["source"]["command"] for row in facts)  # 確かめられないコマンドの文字は出さない


def test_the_unverified_command_text_never_reaches_the_llm_or_the_records(worlds, monkeypatch, tmp_path: Path):  # noqa: F811
    w, logs = setup(worlds, monkeypatch, tmp_path)
    start(logs)
    p = FakePort(on_wait=lambda: type_lines(logs, ("cat /etc/sh\t\r", "UNRELATED-LINE", "HASH-OUTPUT-LINE")))
    press_on_first_plan(w, p, plan("df -h"), sufficient(1, 2))
    w.run(human_turn=p)
    assert "cat /etc/sh" not in llm_text(w) and "HASH-OUTPUT-LINE" not in llm_text(w)
    assert "cat /etc/sh" not in json.dumps(w.records(), ensure_ascii=False)
