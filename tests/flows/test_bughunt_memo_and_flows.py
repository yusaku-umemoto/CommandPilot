"""バグ調査で見つかった、調査メモ・調査の流れ・ログの調査・乗り込み・記録の取り込みの直し（2026-12-09）の回帰の試験。

偽の端末（機器）＋偽の LLM ＋偽の人だけを使う。値はすべて架空（アドレスは 192.0.2.0/24）。
"""

from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path

import pytest

from commandpilot.flows import conversation as conv
from commandpilot.flows import investigate as flow
from commandpilot.flows import pilot_records
from commandpilot.flows import progress as pg
from commandpilot.flows.hop_route import REASON_SECRETS_UNAVAILABLE, REASON_TAB_LOG_PAUSED, HopRoute
from commandpilot.flows.hop_support import HopSecretsUnavailable, HopSupport
from commandpilot.flows.log_secrets import LogSecretJudge
from commandpilot.flows.logs_investigate import _Run
from commandpilot.parts.memo import (
    MEMO_LIMIT,
    FactSource,
    InvestigationMemo,
    add_command,
    add_fact,
    command_fact_chars,
    render_memo,
)
from commandpilot.safety.classify import load_rules
from commandpilot.safety.gate.hop import HopLogin
from commandpilot.safety.gate.hop_form import HopPlan
from commandpilot.safety.gate.hop_route import ACTION_STOP
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import DeviceList, Folder
from tests.flows.helpers import Clock, FakeHuman, LimitingGateway, read_records
from tests.flows.investigate_support import Brain, flow_profile, make_flow_world, plan, sufficient
from tests.flows.test_logs_investigate import run as run_logs
from tests.safety.gate.support import make_device

BASE = {"hostname": {"output": "web01\r\n"}, "uname -a": {"output": "Linux web01 6.1.0 x86_64\r\n"}}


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


# ---- 1. 事実が指す手順のコマンドは、事実が残る間は省かない ----


def test_commands_cited_by_remaining_facts_are_kept_while_facts_are_omitted():
    """1コマンドにつき約50文字の事実8件ずつ。前は手順16でコマンドが0件になり、事実の「手順N」が宙に浮いた。"""
    memo = InvestigationMemo()
    for step in range(1, 31):
        command = f"grep -E 'key{step:02d}' /etc/example/settings{step:02d}.conf"
        memo = add_command(memo, command, step=step, summary=f"設定ファイル {step} を見る")
        for k in range(8):
            memo, _ = add_fact(memo, f"設定ファイル {step} の項目 {k} の値は有効で、既定から変えてある（架空）", FactSource.of_command(command), [step])
    assert render_memo(memo).chars <= MEMO_LIMIT
    assert memo.omitted_fact_ids  # 古い事実は省かれている
    cited = {step for fact in memo.facts for step in fact.steps}
    listed = {command.step for command in memo.commands}
    assert cited <= listed  # 残っている事実が指す手順は、どれもコマンドの一覧にある
    text = render_memo(memo).text
    for step in cited:
        assert f"- 手順{step}：" in text


def test_commands_no_fact_cites_go_before_any_fact():
    long_summary = "使われていないコマンドの説明" * 8  # 要約は80文字で切る。原文が短いので、原文を省いても短くならない
    memo = InvestigationMemo()
    memo = add_command(memo, "x1", step=1, summary=long_summary)
    memo = add_command(memo, "y2", step=2, summary=long_summary)
    memo, _ = add_fact(memo, "あ" * 3000, FactSource.of_command("y2"), [2])
    memo, _ = add_fact(memo, "い" * 3000, FactSource.of_command("y2"), [2])
    probe = add_command(memo, "z", step=3)
    memo = add_command(memo, "z" * (1 + MEMO_LIMIT - render_memo(probe).chars + 30), step=3)  # 30文字超える
    assert [command.step for command in memo.commands] == [2, 3]  # 手順1（どの事実も指さない）が先に省かれ、事実は省かない
    assert memo.omitted_fact_ids == () and memo.omitted_commands == 1


def test_a_command_just_typed_is_kept_until_its_facts_come():
    memo = InvestigationMemo()
    memo = add_command(memo, "c1", step=1, summary="一つ目")
    memo, _ = add_fact(memo, "あ" * 3900, FactSource.of_command("c1"), [1])
    memo, _ = add_fact(memo, "い" * 3900, FactSource.of_command("c1"), [1])
    memo = add_command(memo, "c2", step=2, summary="二つ目")  # 超える。手順2はまだ事実が無いが、打った直後なので省かない
    assert 2 in [command.step for command in memo.commands]


def test_the_handoff_size_counts_what_the_memo_line_uses():
    command = "［前の依頼］ df -h"
    size = command_fact_chars("空きは 15G", command, 1)
    memo, _ = add_fact(InvestigationMemo(), "空きは 15G", FactSource.of_command(command))
    line = next(line for line in render_memo(memo).text.splitlines() if line.startswith("1. "))
    assert size == len(line) + 1  # 改行を含む


# ---- 2. 切って見せる値は、伏せ字を当ててから切る ----

SECRET = "Zq9SecretValue42"


def secret_command(n: int) -> str:
    head = f"grep -c key{n:02d} /etc/example/{n:02d}.conf ; printf '%s' "
    head = head + "a" * (72 - len(head))  # 秘密の語が、要約（コマンドの文＋「 を調べる」を 79文字で切る）の切れ目をまたぐ位置
    return head + SECRET + " ; " + "b" * 150 + f" /tmp/{n:02d}"


def test_a_known_secret_across_the_cut_never_leaves_its_head_in_the_memo(worlds):
    commands = [secret_command(n) for n in range(1, 25)]
    facts = {command: [(f"設定 {n} の値は yes", "yes")] for n, command in enumerate(commands, start=1)}
    brain = Brain(plans=[plan(command) for command in commands] + [sufficient(1, 2)], facts=facts)
    scripts = {**BASE, **{command: {"output": "yes\r\n"} for command in commands}}
    w = worlds(brain=brain, scripts=scripts, profile=flow_profile(max_rounds=30))
    w.run(known_secrets=(SECRET,))
    memos = [block["調査メモ"] for block in brain.of("next_step")]
    assert any("（原文は省いた）" in memo for memo in memos)  # 原文を省いた古いコマンドがある（切って見せている）
    for memo in memos:
        assert SECRET[:4] not in memo


# ---- 4・6. 引き継ぎの件数の知らせと、注記だけのときの「十分」 ----


def handoff(facts: tuple[tuple[str, str], ...], *, notes: tuple[str, ...] = ()) -> conv.Handoff:
    return conv.Handoff(
        "C20261209-100000-cc33", "T20261209-090000-aa11", 2, "core1",
        facts=tuple(conv.HandoffFact(statement, command) for statement, command in facts), notes=notes,
    )


def conversation_notices(w) -> list[str]:  # noqa: ANN001
    return [item.text for item in w.progress.of(pg.NoticeProgress) if item.kind == pg.NOTICE_CONVERSATION]


def test_the_handoff_notice_counts_what_actually_entered_the_memo(worlds):
    long_facts = tuple((f"前の事実 {n}：" + "あ" * 1500, f"{conv.MARK_PREVIOUS} df -h") for n in range(1, 8))  # 7件で上限を超える
    repeated = (("同じ事実", f"{conv.MARK_PREVIOUS} uptime"), ("同じ事実", f"{conv.MARK_PREVIOUS} uptime"))
    brain = Brain(plans=[sufficient(1, 2)])
    w = worlds(brain=brain, scripts=BASE)
    w.run(request_more={"conversation": handoff(long_facts + repeated), "conversation_id": "C20261209-100000-cc33"})
    text = conversation_notices(w)[-1]
    entered = int(re.search(r"事実 (\d+) 件を引き継ぎました", text).group(1))
    omitted = int(re.search(r"上限のため (\d+) 件", text).group(1))
    memo = brain.of("next_step")[0]["調査メモ"]
    in_memo = len(re.findall(r"^\d+\. ", memo.split("【わかった事実】")[1].split("【打ったコマンド】")[0], re.MULTILINE))
    assert entered == in_memo  # 知らせの数は、調査メモに実際に入った数
    assert entered + omitted == len(long_facts) + 1  # 重なった1件は、どちらにも数えない
    assert omitted >= 2


def test_a_sufficient_with_only_notes_in_the_memo_is_refused_once(worlds):
    brain = Brain(plans=[sufficient(1), plan("df -h"), sufficient(1)])
    w = worlds(brain=brain, scripts={**BASE, "df -h": {"output": "/dev/sda1 20G 5G 15G 25% /\r\n"}})
    w.run(request_more={"conversation": handoff((), notes=("前の依頼の事実のうち古い 3 件は引き継いでいません",)),
                        "conversation_id": "C20261209-100000-cc33"})
    assert len(w.of("sufficient_refused")) == 1


# ---- 5. まとめて送った手の、中に「 ; 」を含むコマンドも、事実の番号を引ける ----


def test_a_skipped_command_containing_a_semicolon_points_to_its_fact(worlds):
    command = "echo a ; echo b"
    brain = Brain(plans=[plan(command), plan(command, "uptime"), sufficient(1, 2)], facts={command: [("a と b が出た", "a")]})
    w = worlds(brain=brain, scripts={**BASE, command: {"output": "a\r\nb\r\n"}, "uptime": {"output": "up\r\n"}})
    w.run()
    notices = [block.get("前の案への知らせ", "") for block in brain.of("next_step")]
    assert any(f"「{command}」（結果は調査メモの事実 1 にあります）" in text for text in notices), notices


# ---- 10. まとまりが断られたときは、全部の行が「断った」 ----


def test_a_refused_batch_records_every_line_as_refused(worlds):
    brain = Brain(plans=[plan("echo a", "tail -f /var/log/syslog", together=True), sufficient(1, 2)])
    w = worlds(brain=brain, scripts={**BASE, "echo a": {"output": "a\r\n"}})
    outcome = w.run()
    batch = [step for step in outcome.steps if step.phase == "investigate"]
    assert len(batch) == 2 and all(step.sent == pg.REFUSED for step in batch), batch


# ---- 9. 確かめが例外のときは安全側 ----


def test_a_human_turn_check_that_raises_ends_the_flow_instead_of_ignoring_it(worlds):
    class BrokenPort:
        def requested(self) -> bool:
            raise RuntimeError("口の誤り")

        def enter(self, info) -> None:  # noqa: ANN001
            raise RuntimeError("口の誤り")

    w = worlds(brain=Brain(plans=[plan("df -h"), sufficient(1, 2)]), scripts={**BASE, "df -h": {"output": "x\r\n"}})
    outcome = w.run(human_turn=BrokenPort())
    assert outcome.exit_code == flow.EXIT_INTERRUPTED
    assert w.of("task_finished")[-1]["stop_reason"] == flow.STOP_INTERRUPTED


# ---- 8・9. 乗り込みの秘密が読めない・一時停止の確かめが例外 ----


def route_devices() -> DeviceList:
    return DeviceList(
        roots=[Folder("本番")],
        devices=[
            make_device("core1", ("本番",), host="192.0.2.11", hostname="core-sw01"),
            make_device("web01", ("本番",), host="192.0.2.20", hostname="web01"),
            make_device("ser01", ("本番",), host="/dev/ttyUSB0", kind=model.KIND_SERIAL, port=9600, hostname="ser01"),
        ],
    )


def route_plan(name: str) -> HopPlan:
    return HopPlan("core1", name, ("本番",), "linux", f"ssh {name}", f"ssh {name}", "ssh")


def test_route_stops_before_sending_when_the_destination_secrets_cannot_be_read():
    opened: list[str] = []

    def unreadable(device):  # noqa: ANN001, ANN202
        raise HopSecretsUnavailable("認証情報の秘密を読めません")

    support = HopSupport(
        rules_for=lambda device: load_rules(device.platform), login_for=lambda device: HopLogin(), username_for=lambda device: None,
        open_new=lambda device, request: opened.append(device.name),
    )
    route = HopRoute(support, route_devices(), origin=lambda: "core1", on_dest=unreadable)
    choice = route.choose(route_plan("web01"))
    assert choice.action == ACTION_STOP and choice.reason == REASON_SECRETS_UNAVAILABLE
    assert opened == []  # 新しい接続も開いていない


def test_a_paused_check_that_raises_is_treated_as_paused():
    def broken(device):  # noqa: ANN001, ANN202
        raise OSError("調べられない")

    support = HopSupport(
        rules_for=lambda device: load_rules(device.platform), login_for=lambda device: HopLogin(), username_for=lambda device: None,
        has_paused=broken,
    )
    choice = HopRoute(support, route_devices(), origin=lambda: "core1").choose(route_plan("ser01"))
    assert choice.action == ACTION_STOP and choice.reason == REASON_TAB_LOG_PAUSED


# ---- 7. ログの調査：上限の問いが例外・待つ間の中止 ----


def test_logs_a_limit_question_that_raises_means_stop_and_the_task_is_finished(tmp_path: Path):
    class BrokenHuman(FakeHuman):
        def ask_limit(self, question):  # noqa: ANN001, ANN201
            raise RuntimeError("聞く口の誤り")

    outcome, _, _ = run_logs(tmp_path, human=BrokenHuman(True), gateway=lambda g: LimitingGateway(g, {3: "per_minute"}))
    assert outcome.exit_code == 3
    assert read_records(tmp_path)[-1]["type"] == "task_finished"


def test_logs_a_stop_while_waiting_for_a_free_slot_ends_with_130(tmp_path: Path):
    from tests.flows.helpers import make_gateway, brain as logs_brain
    from tests.flows.test_logs_investigate import request as logs_request
    from commandpilot.flows.logs_investigate import run_investigate as run_logs_investigate

    clock = Clock()
    flag = {"stop": False}

    class WaitingHuman(FakeHuman):
        def wait_notice(self, remaining: int) -> None:
            super().wait_notice(remaining)
            flag["stop"] = True  # 待っている最中に中止が押された

    built, _client, locations = make_gateway(tmp_path, logs_brain, clock=clock)
    outcome = run_logs_investigate(
        logs_request(), locations=locations, environ={}, human=WaitingHuman(True),
        gateway=LimitingGateway(built, {attempt: "per_minute" for attempt in range(3, 40)}), clock=clock, sleep=clock.sleep,
        should_stop=lambda: flag["stop"],
    )
    assert outcome.exit_code == 130
    assert outcome.waited_seconds <= 2  # 60秒待ち切らずに止まった
    rows = read_records(tmp_path)
    assert rows[-1]["type"] == "task_finished" and rows[-1]["exit_code"] == 130


def test_logs_a_stop_signal_that_raises_stops(tmp_path: Path):
    run = _Run.__new__(_Run)
    run.should_stop = lambda: (_ for _ in ()).throw(RuntimeError("見張りの誤り"))
    assert run._stop_requested() is True


# ---- 12. 改行・制御文字の入ったコマンドは、出力を渡さない ----


@pytest.mark.parametrize("command", ["ls -l\ncat /etc/shadow", "ls\r-l", "ls\x1b[2J", "ls\u2028cat x"])
def test_the_log_judge_withholds_a_command_with_line_breaks_or_control_characters(command: str):
    assert LogSecretJudge(rules=()).withholds(command)
    assert not LogSecretJudge(rules=()).withholds("ls -l\t/var/log")  # タブだけは今までどおり


# ---- 11. 取り込む作業記録の中身を確かめる ----

TASK_ID = "T20261121-093000-ab12"


@pytest.mark.parametrize(
    "body",
    [
        b"not json\n",
        b"[1, 2]\n",
        b'{"seq":1}\n',
        b'{"seq":1,"type":"Bad Type!"}\n',
        b'{"seq":"1","type":"request_received"}\n',
        ('{"seq":1,"type":"memo_added","statement":"' + "あ" * 9000 + '"}\n').encode("utf-8"),
        b'{"seq":1,"type":"memo_added","statement":"x","source":"show run"}\n',
        b'{"seq":1,"type":"memo_added","statement":["x"]}\n',
        b'{"seq":1,"type":"device_info_text","items":"x"}\n',
        b'{"seq":1,"type":"intake_done","conditions":[{"id":1,"text":"x"}]}\n',
        b"\xff\xfe\n",
    ],
)
def test_a_task_record_of_the_wrong_shape_is_not_accepted(body: bytes):
    assert not pilot_records.task_content_ok(body)


def test_a_normal_task_record_is_accepted():
    rows = [
        {"seq": 1, "type": "request_received", "device": "core1"},
        {"seq": 2, "type": "memo_added", "statement": "空きは 15G", "source": {"command": "df -h"}, "fact_id": "F1"},
        {"seq": 3, "type": "memo_added", "statement": "502 が出ている", "source": {"file": "error.log", "line_start": 3, "line_end": 5}},
        {"seq": 4, "type": "device_info_text", "items": [{"key": "hostname", "text": "web01"}]},
        {"seq": 5, "type": "intake_done", "purpose": "原因を調べる", "conditions": [{"id": "C1", "text": "原因が分かる"}]},
        {"seq": 6, "type": "task_finished"},
    ]
    assert pilot_records.task_content_ok("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode("utf-8"))


def test_an_imported_task_record_of_the_wrong_shape_is_skipped(tmp_path: Path):
    from tests.pilot_call.records_helpers import Env, work_records, write_zip

    env = Env(tmp_path)
    body = ('{"seq":1,"type":"memo_added","statement":"' + "あ" * 9000 + '"}\n').encode("utf-8")
    part = write_zip(env.tmp / "part.zip", {f"data/tasks/{TASK_ID}.jsonl": body})
    code, lines, _err, _out = env.import_zip(part)
    assert work_records(lines)["skipped"] == 1 and work_records(lines)["restored"] == 0
    assert not (env.tasks / f"{TASK_ID}.jsonl").exists()
    assert zipfile.is_zipfile(part)
