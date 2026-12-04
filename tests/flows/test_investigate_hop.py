"""REQ-65：調査の流れで、AI がつないでいる機器から機器一覧の別の機器へ1段だけ乗り込む（ssh・telnet）。偽の端末・偽の LLM・偽の人だけを使う。値は架空。

偽の端末（FakeDevice）が、乗り込み元の Linux の機器と、乗り込み先（Linux の db01・Cisco の rtr1）の両方のまねをする。
乗り込みのコマンドを受けたら、元の AI 用のシェルの様子を預けて、行き先の画面を出す（戻るための exit で元へ戻す）。
"""

from __future__ import annotations

import json

import pytest

from commandpilot.flows import investigate as flow
from commandpilot.flows import progress as pg
from commandpilot.flows.hop_support import HopSupport
from commandpilot.safety.classify import load_rules
from commandpilot.safety.gate import port
from commandpilot.safety.gate.hop import HopLogin
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import DeviceList, Folder
from tests.flows import investigate_support as support
from tests.flows.investigate_support import Brain, make_flow_world, plan, sent_commands, sufficient
from tests.safety.gate.fake_device import Behavior, FakeDevice
from tests.safety.gate.support import FakeHuman, make_device

PASSWORD = "pw-fake-123"
USERNAME = "dbadmin-user"  # LLM に届いてはいけない（ssh に足すユーザー名）
NET_USER = "netadmin-user"
DB_DEST = "dbadmin@db01:~$ "
RTR_DEST = "router1#"
PASSWORD_CUE = "password: "
# REQ-79：「乗り込み」の区切りは、今の1行の後ろに、乗り込める機器の一覧（今の機器と、LLM を許していないフォルダの機器 lab1 は入らない）が続く
HOP_SECTION_AT_CORE1 = (
    "機器一覧にある別の機器へ1段だけ乗り込めます。今いる機器：core1\n乗り込める機器：名前（機種・ホスト）\n"
    "- db01（Linux・192.0.2.30）\n- rtr1（Cisco IOS・192.0.2.40）"
)
BASE = {"hostname": {"output": "core-sw01\r\n"}, "uname -a": {"output": "Linux core-sw01 6.1.0\r\n"}, "df -h": {"output": "Filesystem Size\r\n"}}


def hop_devices(profile_id: str, **_ignored) -> DeviceList:
    allowed = model.LlmPermission(model.LIST_MODE, (profile_id,))
    core = Folder("コア")
    prod = Folder("本番", children=[core], llm_profiles=allowed)
    lab = Folder("検証", llm_profiles=model.PERMISSION_NONE)
    return DeviceList(
        roots=[prod, lab],
        devices=[
            make_device("core1", ("本番", "コア"), host="192.0.2.11", hostname="core-sw01.example.local", platform="linux", username="ops"),
            make_device("db01", ("本番",), host="192.0.2.30", hostname="db01", platform="linux", username=USERNAME),
            make_device("rtr1", ("本番",), host="192.0.2.40", hostname="router1", platform="cisco-ios", username=NET_USER),
            make_device("lab1", ("検証",), host="198.51.100.5", hostname="lab-sw01", platform="linux", username="x"),
        ],
    )


def support_for(*, can_type: bool = False, credentials: bool = True) -> HopSupport:
    return HopSupport(
        rules_for=lambda device: load_rules(device.platform),
        login_for=lambda device: HopLogin(username=device.username, read_password=(lambda: PASSWORD) if credentials else None),
        username_for=lambda device: device.username,
        can_type=can_type,
    )


def leave_plan() -> dict:
    return {"sufficient": False, "condition_numbers": [], "commands": [], "send_together": False, "leave": True}


def install_hop(device: FakeDevice, command: str, *, dest_prompt: str, received: list[str], accept: bool = True, exit_text: str = "'exit'") -> None:
    """乗り込みのコマンドを受けたら、パスワードを聞く。受け取ったら行き先のプロンプトを出す。戻るための exit で元の画面（AI 用のシェルの様子ごと）へ戻す。"""
    saved: dict = {}

    def hop(dev, line, marker):  # noqa: ANN001
        saved["stack"], saved["prompt"] = list(dev.sh_stack), dev.prompt
        dev.sh_stack = []
        saved["waiting_password"] = True
        dev.say(line + "\r\n" + PASSWORD_CUE)

        def got(password_line: str) -> None:
            saved["waiting_password"] = False
            received.append(password_line.strip())
            if accept:
                dev.prompt = dest_prompt
                dev.say("\r\nLast login: Mon Nov 22 09:00:00 2026\r\n" + dest_prompt)
            else:
                dev.sh_stack, dev.prompt = saved["stack"], saved["prompt"]
                dev.say("\r\nPermission denied, please try again.\r\n" + dev.prompt)

        dev.next_line = got

    def leave(dev, line, marker):  # noqa: ANN001
        dev.sh_stack, dev.prompt = saved["stack"], saved["prompt"]
        dev.say(line + "\r\nlogout\r\nConnection closed.\r\n" + dev.prompt)

    def ctrl_c(text: str) -> None:  # ログインの途中の Ctrl+C：ssh が終わって、元の画面に戻る
        if "\x03" in text and saved.get("waiting_password"):
            saved["waiting_password"] = False
            device.sh_stack, device.prompt = saved["stack"], saved["prompt"]
            device.say("^C\r\n" + device.prompt)

    device.on_chars = ctrl_c
    device.script(command, handler=hop)
    device.script(exit_text, handler=leave)


@pytest.fixture
def worlds(tmp_path, monkeypatch):
    monkeypatch.setattr(support, "make_devices", lambda profile_id=support.FAKE_PROFILE_ID, **kw: hop_devices(profile_id))
    made = []

    def make(**kw):
        kw.setdefault("scripts", {**BASE, "show version": {"output": "Cisco IOS XE 17.9\r\n"}})
        world = make_flow_world(tmp_path / f"w{len(made)}", **kw)
        world.received = []
        made.append(world)
        return world

    yield make
    for world in made:
        world.device.close()


def all_prompts(w) -> str:
    return "\n".join(content for _part, sources in w.brain.calls for content in sources.values())


def lines_of(w, text: str) -> int:
    return sum(1 for line in w.device.link.all_lines if line == text)


# ---- 乗り込んで調べて戻る ----


def test_hop_investigate_and_leave_for_a_linux_destination(worlds):
    brain = Brain(plans=[plan("ssh db01"), plan("hostname"), leave_plan(), sufficient(1, 2)])
    w = worlds(brain=brain)
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received)
    outcome = w.run(hop=support_for())
    assert outcome.exit_code == 0 and outcome.end_kind == flow.END_COMPLETED
    assert w.received == [PASSWORD]
    # 機器に届いた順（固定の文を除く）：基本情報 → 乗り込み → 行き先で hostname → 乗り込みの exit
    assert sent_commands(w.device) == ["hostname", "uname -a", f"ssh -l {USERNAME} 192.0.2.30", PASSWORD, "hostname", "'exit'"]
    assert lines_of(w, "'exit'") == 3  # 行き先のまっさらな sh を閉じる exit・乗り込みの exit・元のまっさらな sh を閉じる exit（この順）
    assert w.device.prompt == "core-sw01# " and w.device.sh_stack == []
    kinds = w.kinds()
    order = ["hop_login", "hop_entered", "ai_shell_exit", "hop_exit", "hop_left"]  # 行き先の sh を閉じる → 乗り込みの exit → 戻れた
    positions = [kinds.index(kind) for kind in order]
    assert positions == sorted(positions) and kinds[-1] == "task_finished"
    last_shell_exit = len(kinds) - 1 - kinds[::-1].index("ai_shell_exit")
    assert kinds.index("hop_left") < last_shell_exit < kinds.index("report_issued") < kinds.index("task_finished")  # 戻ってから、元の sh を閉じる
    assert w.of("hop_entered")[0]["dest"] == "db01" and w.of("hop_left")[0]["ok"] is True
    assert [(row["what"], row["by"]) for row in w.of("hop_login")] == [("password", "auto")]
    # 作業記録には足した後の文。AI の文は並べて残る
    proposed = [row for row in w.of("command_proposed") if row.get("hop")]
    assert proposed[0]["commands"] == [f"ssh -l {USERNAME} 192.0.2.30"] and proposed[0]["ai_proposal"] == "ssh db01"
    assert [row["command"] for row in w.of("command_sent")][2] == f"ssh -l {USERNAME} 192.0.2.30"


def test_the_destination_uses_its_own_shell_launch_and_a_name_check(worlds):
    brain = Brain(plans=[plan("ssh db01"), sufficient(1, 2)])
    w = worlds(brain=brain)
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received)
    w.run(hop=support_for())
    started = w.of("ai_shell_started")
    assert [row["device"] for row in started] == ["core1", "db01"]  # 行き先でも、まっさらな sh を立ち上げた
    checked = w.of("ai_shell_checked")
    assert [row["passed"] for row in checked] == [True, True]
    assert w.of("hop_entered")[0]["target"] == "match" and w.of("hop_entered")[0]["accepted"] is True


def test_the_destination_folder_settings_decide_the_shell_form(worlds, monkeypatch):
    def devices(profile_id, **_kw):
        book = hop_devices(profile_id)
        book.folder(("本番",)).ai_shell_inherit_env = True  # 本番フォルダ（db01 と core1 が入る）
        book.folder(("本番", "コア")).ai_shell_inherit_env = False  # core1 のフォルダは引き継がない
        return book

    monkeypatch.setattr(support, "make_devices", lambda profile_id=support.FAKE_PROFILE_ID, **kw: devices(profile_id))
    w = worlds(brain=Brain(plans=[plan("ssh db01"), sufficient(1, 2)]))
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received)
    w.run(hop=support_for())
    forms = [row["form"] for row in w.of("ai_shell_started")]
    assert forms == ["clean", "inherit_env"]  # 行き先のフォルダの設定が使われる（元と違う）


def test_the_approval_question_shows_source_destination_folder_and_both_texts(worlds):
    human = FakeHuman()
    w = worlds(brain=Brain(plans=[plan("ssh db01"), sufficient(1, 2)]), human=human)
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received)
    w.run(hop=support_for())
    question = next(q for q in human.of_type(port.ApprovalQuestion) if q.hop is not None)
    assert (question.hop.source, question.hop.dest, question.hop.dest_folder) == ("core1", "db01", "本番")
    assert question.hop.ai_proposal == "ssh db01" and question.hop.user_added is True
    assert question.commands == (f"ssh -l {USERNAME} 192.0.2.30",)


def test_what_the_llm_sees_has_the_destination_but_never_the_user_name_or_password(worlds):
    brain = Brain(plans=[plan("ssh db01"), plan("hostname"), leave_plan(), sufficient(1, 2)])
    w = worlds(brain=brain)
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received)
    w.run(hop=support_for())
    prompts = all_prompts(w)
    assert USERNAME not in prompts and PASSWORD not in prompts and "dbadmin" not in prompts
    assert "db01" in prompts
    memo = brain.of("next_step")[-1]["調査メモ"]
    assert "ssh db01" in memo  # AI が書いた文（ユーザーを足す前）
    assert "[db01] hostname" in memo  # 行き先で打ったコマンド
    assert "機器 db01 に乗り込みました" in memo and "機器 core1 に戻りました" in memo
    # 作業記録（LLM ではない）には足した文がある。パスワードはどこにも無い
    assert PASSWORD not in json.dumps(w.records(), ensure_ascii=False)
    assert PASSWORD not in "\n".join(f"{e.kind}|{e.reason}|{e.message}" for e in w.device.events.events)


def test_the_hop_section_changes_with_the_state_and_the_model_section_follows_the_destination(worlds):
    brain = Brain(plans=[plan("ssh rtr1"), plan("show version"), leave_plan(), sufficient(1, 2)])
    w = worlds(brain=brain)
    install_hop(w.device, f"ssh -l {NET_USER} 192.0.2.40", dest_prompt=RTR_DEST, received=w.received, exit_text="exit")
    outcome = w.run(hop=support_for())
    assert outcome.exit_code == 0
    calls = brain.of("next_step")
    assert calls[0]["乗り込み"] == HOP_SECTION_AT_CORE1 and calls[0]["機種"] == "linux"
    assert calls[1]["乗り込み"] == "乗り込み中：rtr1（元：core1）。ここからさらに乗り込むことはできません" and calls[1]["機種"] == "cisco-ios"
    assert calls[3]["乗り込み"] == HOP_SECTION_AT_CORE1 and calls[3]["機種"] == "linux"
    assert lines_of(w, "exit") == 1  # Cisco は、かぎ括弧なしの exit
    assert [row["device"] for row in w.of("ai_shell_started")] == ["core1"]  # Cisco の行き先に、まっさらな sh は立ち上げない
    assert NET_USER not in all_prompts(w)


def test_a_cisco_destination_is_classified_with_the_cisco_list_and_judged_by_the_destination_settings(worlds):
    brain = Brain(plans=[plan("ssh rtr1"), plan("show version"), sufficient(1, 2)])
    w = worlds(brain=brain)
    install_hop(w.device, f"ssh -l {NET_USER} 192.0.2.40", dest_prompt=RTR_DEST, received=w.received, exit_text="exit")
    w.run(hop=support_for())
    steps = [step for step in flow_steps(w)]
    assert any(step["command"] == "show version" and step["category"] == "read" for step in steps)  # Cisco の一覧では show は読み取り


def flow_steps(w):  # noqa: ANN001, ANN202
    return [{"command": item.command, "category": item.category} for item in w.progress.of(pg.StepProgress)]


def test_a_command_that_was_typed_at_the_source_can_be_typed_again_at_the_destination(worlds):
    brain = Brain(plans=[plan("ssh db01"), plan("hostname"), sufficient(1, 2)])
    w = worlds(brain=brain)
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received)
    w.run(hop=support_for())
    typed = [line for line in sent_commands(w.device) if line == "hostname"]
    assert len(typed) == 2  # 基本情報で元に1回・行き先で1回（重なりの確かめは「[db01] hostname」で別のコマンド）


def test_finishing_while_hopped_goes_back_before_the_task_is_finished(worlds):
    brain = Brain(plans=[plan("ssh db01"), sufficient(1, 2)])
    w = worlds(brain=brain)
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received)
    outcome = w.run(hop=support_for())
    assert outcome.exit_code == 0
    kinds = w.kinds()
    assert kinds.index("hop_left") < kinds.index("report_issued") < kinds.index("task_finished")
    assert w.device.prompt == "core-sw01# "
    assert lines_of(w, "'exit'") == 3
    states = [item.phase for item in w.progress.of(pg.HopProgress) if item.phase != "devices"]
    assert states[0] == "entered" and states[-1] == "left"
    entered = [item for item in w.progress.of(pg.HopProgress) if item.phase != "devices"][0]
    assert entered.text == "乗り込み中：db01（元：core1）"


def test_leave_when_not_hopped_tells_the_next_step_and_sends_nothing(worlds):
    brain = Brain(plans=[leave_plan(), plan("df -h"), sufficient(1, 2)])
    w = worlds(brain=brain)
    outcome = w.run(hop=support_for())
    assert outcome.exit_code == 0
    notice = brain.of("next_step")[1]["前の案への知らせ"]
    assert "乗り込んでいないので戻れません" in notice
    assert "'exit'" not in sent_commands(w.device)


# ---- 送らないとき・止めるとき ----


@pytest.mark.parametrize(
    ("command", "title"),
    [
        ("ssh nobody", "乗り込み先が機器一覧にない"),
        ("ssh lab1", "行き先のフォルダが LLM の使用を許可していない"),
        ("ssh core1", "乗り込み先が今の機器そのもの"),
    ],
)
def test_destinations_that_cannot_be_used_are_refused_with_a_reason_for_the_next_step(worlds, command, title):
    brain = Brain(plans=[plan(command), plan("df -h"), sufficient(1, 2)])
    w = worlds(brain=brain)
    outcome = w.run(hop=support_for())
    assert outcome.exit_code == 0
    assert title in brain.of("next_step")[1]["前の案への知らせ"]
    assert not any(line.startswith(("ssh", "telnet")) for line in w.device.link.lines)
    assert w.of("hop_login") == [] and w.of("hop_entered") == []


def test_a_second_hop_from_the_destination_is_stopped_like_a_shell_change(worlds):
    human = FakeHuman(approval=[port.ApprovalChoice.APPROVE, port.ApprovalChoice.DECLINE, port.ApprovalChoice.APPROVE, port.ApprovalChoice.APPROVE])
    brain = Brain(plans=[plan("ssh db01"), plan("ssh rtr1"), plan("hostname"), sufficient(1, 2)])
    w = worlds(brain=brain, human=human)
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received)
    w.run(hop=support_for())
    questions = human.of_type(port.ApprovalQuestion)
    second = next(q for q in questions[1:] if "rtr1" in " ".join(q.commands))
    assert second.hop is None  # 行き先用のゲートは、乗り込みとして扱わない（1段だけ）
    assert any("さらに別の機器へ乗り込むことはできません" in text for line in second.lines for text in line.reasons)
    assert not any("rtr1" in line for line in w.device.link.lines)  # 人が断ったので、送っていない


def test_a_login_failure_goes_back_to_the_source_and_stops_with_code_3(worlds):
    brain = Brain(plans=[plan("ssh db01"), plan("df -h"), sufficient(1, 2)])
    w = worlds(brain=brain)
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received, accept=False)
    outcome = w.run(hop=support_for())
    assert outcome.exit_code == 3 and outcome.end_kind == flow.END_NEEDS_HUMAN
    assert outcome.stop_reason == flow.STOP_HOP_FAILED
    assert w.of("hop_failed")[0]["reason"] == "login_failed" and w.of("hop_failed")[0]["back"] is True
    assert w.device.prompt == "core-sw01# " and w.device.sh_stack == []  # 元のまっさらな sh も、作業の終わりに閉じている
    assert w.of("hop_entered") == []
    assert PASSWORD not in all_prompts(w)


def test_the_hop_output_is_not_given_to_the_llm(worlds):
    brain = Brain(plans=[plan("ssh db01"), plan("hostname"), sufficient(1, 2)])
    w = worlds(brain=brain)
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received)
    w.run(hop=support_for())
    assert "Last login" not in all_prompts(w)
    # 出力を読み取りに渡したのは、行き先の hostname の1回だけ（乗り込みの1手のログインのやり取りは渡さない）
    assert [sources["コマンド"].strip() for sources in brain.of("read_output")] == ["[db01] hostname"]


def test_a_cli_style_call_without_credentials_fails_instead_of_waiting_for_a_human(worlds):
    brain = Brain(plans=[plan("ssh db01"), sufficient(1, 2)])
    w = worlds(brain=brain)
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received)
    outcome = w.run(hop=support_for(can_type=False, credentials=False))
    assert outcome.exit_code == 3
    assert w.of("hop_failed")[0]["reason"] == "cannot_type"
    assert w.received == []  # CommandPilot はパスワードを送らない
    assert w.device.prompt == "core-sw01# "


def test_the_llm_permission_of_both_folders_is_needed_after_a_hop(worlds):
    """乗り込んだ後は、元と先のフォルダ全部が許すプロファイルにだけ送る。"""
    brain = Brain(plans=[plan("ssh db01"), sufficient(1, 2)])
    w = worlds(brain=brain)
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received)
    w.run(hop=support_for())
    # 主のプロファイルは両方のフォルダが許しているので、乗り込んだ後も LLM を呼べる（報告まで進んだ）
    assert w.of("report_issued")


def test_the_scope_adds_the_destination_and_the_gateway_checks_every_device():
    from commandpilot.flows.llm_scope import LlmScope
    from commandpilot.llm.gateway.permission import FolderGrant, check_permission

    class Allows:
        def __init__(self, ok: dict[str, bool]) -> None:
            self.ok = ok

        def allows(self, device: str, profile_id: str) -> bool:
            return self.ok.get(device, False)

    scope = LlmScope("core1")
    assert scope.grant("p") == FolderGrant("core1", "p")
    scope.add("db01")
    scope.add("db01")
    scope.add("core1")
    assert scope.grant("p") == FolderGrant("core1", "p", also=("db01",))
    assert check_permission(scope.grant("p"), "p", Allows({"core1": True, "db01": True})) is None
    assert check_permission(scope.grant("p"), "p", Allows({"core1": True, "db01": False})) is not None
    assert check_permission(scope.grant("p"), "p", Allows({"core1": False, "db01": True})) is not None
    assert check_permission(FolderGrant("core1", "p"), "p", Allows({"core1": True, "db01": False})) is None  # 乗り込んでいなければ今までどおり


# ---- 乗り込みを渡さない呼び出しは、今までと同じ ----


def test_without_the_hop_support_there_is_no_hop_section_and_nothing_changes(worlds):
    brain = Brain(plans=[plan("df -h"), sufficient(1, 2)])
    w = worlds(brain=brain)
    outcome = w.run()
    assert outcome.exit_code == 0
    assert all("乗り込み" not in sources for sources in brain.of("next_step"))
    assert [item for item in w.progress.of(pg.HopProgress) if item.phase != "devices"] == []
    assert not any(kind.startswith("hop_") for kind in w.kinds())


def test_old_style_plan_answers_without_leave_still_work(worlds):
    brain = Brain(plans=[{"sufficient": False, "condition_numbers": [], "commands": [{"command": "df -h", "reason": "r"}], "send_together": False}, sufficient(1, 2)])
    w = worlds(brain=brain)
    outcome = w.run(hop=support_for())
    assert outcome.exit_code == 0
    assert all("leave" not in answer for answer in [brain.plans])  # 台本の答えに leave が無くても読める（版 5 の leave は既定が偽）


# ---- 乗り込み中に止まったとき：終わりに決まった文で戻り、元のプロンプトを確かめる ----


def back_at_source(w) -> None:
    """元に戻っている：行き先の sh を閉じる exit・乗り込みの exit・元の sh を閉じる exit が、この順に届き、画面は元のプロンプト。"""
    assert lines_of(w, "'exit'") == 3
    assert w.device.prompt == "core-sw01# " and w.device.sh_stack == []
    kinds = w.kinds()
    assert w.of("hop_left")[0]["ok"] is True
    assert kinds.index("hop_left") < kinds.index("task_finished")
    states = [item.phase for item in w.progress.of(pg.HopProgress) if item.phase != "devices"]
    assert states[0] == "entered" and states[-1] == "left"


def test_a_stop_mark_while_hopped_goes_back_at_the_end_and_checks_the_source_prompt(worlds):
    w = worlds(brain=Brain(plans=[plan("ssh db01"), plan("hostname"), sufficient(1, 2)]))
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received)
    outcome = w.run(hop=support_for(), should_stop=lambda: bool(w.of("hop_entered")))
    assert outcome.exit_code == flow.EXIT_INTERRUPTED and outcome.end_kind == flow.END_INTERRUPTED
    back_at_source(w)
    assert sent_commands(w.device).count("hostname") == 1  # 行き先では、何も打たずに止まった（基本情報の1回だけ）
    assert [row["ok"] for row in w.of("hop_left")] == [True]


def test_a_manual_switch_while_hopped_sends_no_exit_and_shows_the_banner(worlds):
    w = worlds(brain=Brain(plans=[plan("ssh db01"), plan("hostname"), sufficient(1, 2)]))
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received)

    def manual() -> bool:
        if w.of("hop_entered"):
            w.device.gate_link.switch_to_manual()  # 画面の「手動に切り替え」：人が引き取る
            return True
        return False

    outcome = w.run(hop=support_for(), should_stop=manual)
    assert outcome.exit_code == flow.EXIT_INTERRUPTED
    assert lines_of(w, "'exit'") == 0  # 人が打っている最中に、exit を混ぜない（行き先の sh にも、乗り込みの exit にも）
    stuck = [item for item in w.progress.of(pg.HopProgress) if item.phase == "stuck"]
    assert stuck and stuck[0].banner == "db01 に乗り込んだままです。exit で戻ります"
    assert w.of("hop_left")[0]["ok"] is False
    assert w.device.prompt.startswith("CPSH")  # 行き先のまっさらな sh の中のまま（人に任せた）


def test_an_approval_wait_at_the_destination_stops_with_5_and_goes_back(worlds):
    human = FakeHuman(approval=[port.ApprovalChoice.APPROVE, None])  # 乗り込みは承認。行き先の次のコマンドは、答える人がいない
    w = worlds(brain=Brain(plans=[plan("ssh db01"), plan("touch /tmp/x"), sufficient(1, 2)]), human=human)
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received)
    outcome = w.run(hop=support_for())
    assert outcome.exit_code == flow.EXIT_AWAITING_APPROVAL
    back_at_source(w)
    assert "touch /tmp/x" not in sent_commands(w.device)


def test_a_command_declined_twice_at_the_destination_stops_and_goes_back(worlds):
    human = FakeHuman(approval=[port.ApprovalChoice.APPROVE, port.ApprovalChoice.DECLINE, port.ApprovalChoice.DECLINE])
    w = worlds(brain=Brain(plans=[plan("ssh db01"), plan("touch /tmp/a"), plan("touch /tmp/b"), sufficient(1, 2)]), human=human)
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received)
    outcome = w.run(hop=support_for())
    assert outcome.exit_code == flow.EXIT_NEEDS_HUMAN and outcome.stop_reason in (flow.STOP_REPLAN_AGAIN, flow.STOP_NO_NEW_FACTS)
    back_at_source(w)
    assert not any(line.startswith("touch") for line in sent_commands(w.device))


# ---- 戻れなかったとき ----


def break_exit(w) -> None:
    """乗り込みの exit を送っても、行き先のプロンプトのまま（戻れない）。"""
    w.device.script("'exit'", handler=lambda dev, line, marker: dev.say(line + "\r\nbash: logout: not login shell\r\n" + DB_DEST))


def test_a_failed_leave_in_the_middle_stops_with_3_shows_the_banner_and_leaves_the_source_shell_alone(worlds):
    w = worlds(brain=Brain(plans=[plan("ssh db01"), leave_plan(), plan("df -h"), sufficient(1, 2)]))
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received)
    break_exit(w)
    outcome = w.run(hop=support_for())
    assert outcome.exit_code == flow.EXIT_NEEDS_HUMAN and outcome.stop_reason == flow.STOP_HOP_FAILED
    stuck = [item for item in w.progress.of(pg.HopProgress) if item.phase == "stuck"]
    assert len(stuck) == 1 and stuck[0].banner == "db01 に乗り込んだままです。exit で戻ります"  # 帯は1回だけ
    assert lines_of(w, "'exit'") == 2  # 行き先の sh を閉じる exit と、戻れなかった乗り込みの exit。元の sh へは送らない
    assert "df -h" not in sent_commands(w.device)  # 止まったので、次の案は打っていない


def test_a_failed_leave_tells_the_screen_the_source_shell_nonce_as_stuck(worlds):
    w = worlds(brain=Brain(plans=[plan("ssh db01"), sufficient(1, 2)]))
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received)
    break_exit(w)
    w.run(hop=support_for())
    ends = [item for item in w.progress.of(pg.AiShellProgress) if item.phase == "end"]
    assert ends and ends[-1].stuck is True and ends[-1].banner  # 乱数つき：次の作業で画面が覚える
    assert ends[-1].nonce == w.of("ai_shell_started")[0]["nonce"]  # 乗り込み元のシェルの乱数（行き先のものではない）
    assert lines_of(w, "'exit'") == 2
    assert w.of("hop_left")[0]["ok"] is False


def test_leaving_cleanly_tells_the_screen_the_destination_shell_has_ended(worlds):
    w = worlds(brain=Brain(plans=[plan("ssh db01"), leave_plan(), sufficient(1, 2)]))
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received)
    w.run(hop=support_for())
    items = w.progress.of(pg.AiShellProgress)
    phases = [(item.phase, item.stuck) for item in items]
    assert phases[0] == ("start", False) and phases[1] == ("start", False)  # 元・行き先
    assert phases[2] == ("end", False)  # 戻る前に、行き先のシェルの終わりを知らせる
    assert phases[-1] == ("end", False) and all(not stuck for _phase, stuck in phases)
