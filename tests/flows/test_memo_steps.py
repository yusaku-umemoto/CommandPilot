"""調査メモの根拠を手順の番号で書く（2026-12-09。決定者が NAS で試して見つけた問題の直し）。

前は、事実ごとに根拠のコマンドの全文を付けて調査メモ（8,000文字）と引き継ぎ（4,000文字）を数えていた。長いコマンドだと
事実が20件ほどしか入らず、古い事実を省いた AI が同じコマンドを何度も打ち直した。今は：
- 打ったコマンドは「手順N：要約／原文：…」の形で1回だけ載せる（要約は次の一手の部品が返す理由）
- 事実は「（根拠：手順N）」と書く
- 上限に近づくと、古いコマンドから原文を省き（要約は残す）、それでも足りなければコマンド、最後に事実を省く
- 引き継ぎは、根拠のコマンドを調査メモに見せる長さ（80文字）で数える

偽の端末（機器）＋偽の LLM だけを使う。値はすべて架空。
"""

from __future__ import annotations

import re

import pytest

from commandpilot.flows import conversation as conv
from commandpilot.parts.memo import (
    MEMO_LIMIT,
    SOURCE_SHOWN_CHARS,
    FactSource,
    InvestigationMemo,
    add_command,
    add_fact,
    command_fact_chars,
    render_memo,
    steps_text,
)
from tests.flows.investigate_support import Brain, flow_profile, make_flow_world, plan, sufficient

BASE = {"hostname": {"output": "web01\r\n"}, "uname -a": {"output": "Linux web01 6.1.0 x86_64\r\n"}}
LONG = "sshd -T | grep -Ei '^(port|permitrootlogin|passwordauthentication|permitemptypasswords|pubkeyauthentication|kbdinteractiveauthentication|x11forwarding|maxauthtries|allowusers|allowgroups) ' ; grep -E '^[[:space:]]*(listen_addresses|port|ssl|password_encryption)' /etc/example/{n}.conf"


@pytest.fixture
def worlds(tmp_path):
    made = []

    def make(**kw):
        world = make_flow_world(tmp_path / f"w{len(made)}", **kw)
        made.append(world)
        return world

    yield make
    for world in made:
        world.device.close()


# --- 書き出しの形 ---


def test_a_fact_with_steps_shows_the_step_and_the_command_is_listed_once_with_its_summary():
    command = LONG.format(n=1)
    memo = add_command(InvestigationMemo(), command, step=12, summary="sshd の認証まわりの設定値を見る")
    memo, _ = add_fact(memo, "SSH の permitrootlogin は yes", FactSource.of_command(command), [12])
    memo, _ = add_fact(memo, "SSH の passwordauthentication は yes", FactSource.of_command(command), [12])
    text = render_memo(memo).text
    assert "1. SSH の permitrootlogin は yes（根拠：手順12）" in text
    assert "2. SSH の passwordauthentication は yes（根拠：手順12）" in text
    assert f"- 手順12：sshd の認証まわりの設定値を見る／原文：{command}" in text
    assert text.count(command) == 1  # 原文は1回だけ


def test_a_fact_without_steps_shows_the_command_cut_to_the_shown_length():
    command = "［前の依頼］ " + LONG.format(n=2)
    memo, _ = add_fact(InvestigationMemo(), "TCP 22 番ポートが待ち受けている", FactSource.of_command(command))
    text = render_memo(memo).text
    shown = re.search(r"（根拠：コマンド「(.*)」）", text).group(1)
    assert shown.startswith("［前の依頼］ sshd -T") and shown.endswith("…") and len(shown) == SOURCE_SHOWN_CHARS
    assert command not in text


def test_a_log_source_is_shown_as_before():
    memo, _ = add_fact(InvestigationMemo(), "502 が出ている", FactSource.of_log("error.log", 3, 5))
    assert "（根拠：error.log 3〜5行目）" in render_memo(memo).text


def test_steps_are_written_as_one_two_or_a_range():
    assert steps_text([5]) == "手順5"
    assert steps_text([5, 7]) == "手順5・7"
    assert steps_text([5, 6, 7]) == "手順5〜7"


def test_the_newest_command_keeps_its_original_and_older_ones_keep_their_summary():
    memo = InvestigationMemo()
    for n in range(1, 40):
        memo = add_command(memo, LONG.format(n=n), step=n, summary=f"{n} 番目の設定を見る")
    text = render_memo(memo).text
    assert len(text) <= MEMO_LIMIT
    assert f"- 手順39：39 番目の設定を見る／原文：{LONG.format(n=39)}" in text
    assert "番目の設定を見る（原文は省いた）" in text  # 古いものは要約だけ残る


def test_many_long_command_facts_fit_now():
    # NAS の調査と同じ形：長いコマンド（約250文字）1つから事実が3件。前は事実が20件ほどで古いものが省かれた
    memo = InvestigationMemo()
    for n in range(1, 21):
        command = LONG.format(n=n)
        memo = add_command(memo, command, step=n, summary=f"{n} 番目の設定を見る")
        for k in range(3):
            memo, _ = add_fact(memo, f"設定 {n}-{k} の値は yes である", FactSource.of_command(command), [n])
    assert len(memo.facts) == 60 and memo.omitted_fact_ids == ()


# --- 調査の流れ ---


def test_the_next_step_sees_steps_with_reasons_and_facts_point_to_the_step(worlds):
    brain = Brain(plans=[plan("df -h"), sufficient(1, 2)], facts={"df -h": [("/ の空きは 15G", "/dev/sda1 20G 5G 15G")]})
    w = worlds(brain=brain, scripts={**BASE, "df -h": {"output": "/dev/sda1 20G 5G 15G 25% /\r\n"}})
    outcome = w.run()
    assert outcome.exit_code == 0
    memo = brain.of("next_step")[-1]["調査メモ"]
    assert "- 手順1：機器の基本情報／原文：hostname" in memo
    assert "- 手順2：機器の基本情報／原文：uname -a" in memo
    assert "- 手順3：df -h を調べる／原文：df -h" in memo
    assert "/ の空きは 15G（根拠：手順3）" in memo
    assert "コマンド「df -h」" not in memo


def test_a_long_investigation_keeps_its_facts(worlds):
    commands = [LONG.format(n=n) for n in range(1, 13)]
    facts = {command: [(f"設定 {n}-{k} の値は yes である", "yes") for k in range(3)] for n, command in enumerate(commands, start=1)}
    brain = Brain(plans=[plan(command) for command in commands] + [sufficient(1, 2)], facts=facts)
    scripts = {**BASE, **{command: {"output": "yes\r\n"} for command in commands}}
    w = worlds(brain=brain, scripts=scripts, profile=flow_profile(max_rounds=20))
    outcome = w.run()
    assert outcome.exit_code == 0
    memo = brain.of("next_step")[-1]["調査メモ"]
    facts_part = memo.split("【わかった事実】")[1].split("【打ったコマンド】")[0]
    assert len(re.findall(r"^\d+\. ", facts_part, re.MULTILINE)) == 36
    assert "古い事実を" not in memo  # 事実は1件も省かれていない


# --- 引き継ぎ ---


def test_the_handoff_counts_the_command_at_the_shown_length(worlds):
    commands = [LONG.format(n=n) for n in range(1, 13)]
    facts = {command: [(f"設定 {n}-{k} の値は yes である", "yes") for k in range(3)] for n, command in enumerate(commands, start=1)}
    brain = Brain(plans=[plan(command) for command in commands] + [sufficient(1, 2)], facts=facts)
    scripts = {**BASE, **{command: {"output": "yes\r\n"} for command in commands}}
    w = worlds(brain=brain, scripts=scripts, profile=flow_profile(max_rounds=20))
    w.task = w.next_task("T20261209-100000-aa11")
    assert w.run(request_more={"conversation_id": "C20261209-100000-cc33"}).exit_code == 0
    handoff = conv.build_handoff(w.root / "data", "T20261209-100000-aa11", device="core1")
    # 事実36件。全文で数えると 4,000文字に13件ほどしか入らなかった。見せる長さで数えると、ほぼ全部入る
    # （2026-12-09 の直し：メモの整形の文（番号・「（根拠：コマンド「…」）」・改行）も数えるので、36件のうち35件）
    assert len(handoff.facts) == 35 and handoff.omitted == 1
    sizes = [command_fact_chars(fact.statement, fact.command, number) for number, fact in enumerate(handoff.facts, start=1)]
    assert sum(sizes) <= conv.MAX_FACT_CHARS
