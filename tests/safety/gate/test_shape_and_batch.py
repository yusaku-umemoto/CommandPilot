"""承認は人だけ・Break を送る口が無い（関数の形を調べる）・続けて送るまとまり（REQ-37）。"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

from commandpilot.safety.gate import approval, binding, exit_check, gate, llm_flag, port, reasons, result, screen, step, target
from commandpilot.safety.gate.gate import SendGate
from commandpilot.safety.gate.port import ApprovalQuestion
from commandpilot.safety.gate.step import SendMode, Step
from commandpilot.settings.config import ApprovalStage
from tests.safety.gate.support import FakeHuman, judge, make_gate

MANUAL, SEMI, AUTO = ApprovalStage.MANUAL, ApprovalStage.SEMI_AUTO, ApprovalStage.AUTO
GATE_DIR = Path(gate.__file__).parent

# 承認を渡せそうな名前（引数の名前に含まれてはいけない語）と、答えの型の名前（注釈に含まれてはいけない語）
FORBIDDEN_PARAM_WORDS = ("approv", "confirm", "yes", "verified", "checked", "consent", "answer", "permit", "authoriz", "granted", "ok")
FORBIDDEN_TYPE_WORDS = ("ApprovalChoice", "ApprovalQuestion", "Choice", "Answer", "Confirmed", "NoAnswer")


def _parameters(function) -> list[inspect.Parameter]:
    return [p for p in inspect.signature(function).parameters.values() if p.name not in ("self", "cls")]


def _check_parameters(function) -> None:
    for parameter in _parameters(function):
        lowered = parameter.name.lower()
        assert not any(word in lowered for word in FORBIDDEN_PARAM_WORDS), f"{function.__qualname__}: {parameter.name}"
        annotation = str(parameter.annotation)
        assert not any(word in annotation for word in FORBIDDEN_TYPE_WORDS), f"{function.__qualname__}: {parameter.name}: {annotation}"


# ---- 承認は人だけ ----


@pytest.mark.parametrize(
    "function",
    [
        SendGate.__init__, SendGate.evaluate, SendGate.run, SendGate.precheck_redone, SendGate.record_sent, SendGate.record_read_finished,
        Step.__init__, Step.single,
    ],
    ids=lambda f: f.__qualname__,
)
def test_no_function_of_the_gate_takes_an_approval(function):
    _check_parameters(function)


def test_the_public_surface_of_the_gate_is_judging_notice_and_bookkeeping_only():
    public = {name for name, member in inspect.getmembers(SendGate) if not name.startswith("_") and callable(member)}
    assert public == {"evaluate", "run", "precheck_redone", "record_sent", "record_read_finished"}  # REQ-42：run（送る処理）が増えた


def test_the_only_way_to_an_approval_is_the_human_port():
    assert [p.name for p in _parameters(SendGate.evaluate)] == ["step", "screen", "management"]
    assert [p.name for p in _parameters(SendGate.precheck_redone)] == ["device"]  # 知らせは機器名だけ
    assert [p.name for p in _parameters(SendGate.__init__)] == [
        "rules", "protected", "config", "human", "clock", "id_factory", "task_id", "record", "audit", "waiting", "known_secrets",
        "read_judge",  # 判定役の口（ADR-0030。判定の「結果」を渡す引数ではない。REQ-38）
        "ai_shell",  # AI 用のシェル（まっさらな sh）の部品（REQ-63。承認済みを渡す口ではない）
        "standing_reads",  # 「常に承認」の覚えた一覧を読み直す口（REQ-63。承認の答えを渡す口ではない。一覧は保護された設定の効く値）
        "hop",  # ほかの機器への乗り込みの設定（REQ-65。主のプロファイル・ユーザー名を引く口・行き先用か。承認済みを渡す口ではない）
        "stage_reader",  # 今の承認モードを読み直す口（REQ-86。モードの値を読むだけ。承認の答えを渡す口ではない。読むのは保護された設定の効く値）
        "on_stage_change",  # 読み直した値が変わったときの知らせの口（REQ-86。記録・画面の知らせ用。承認の答えを渡す口ではない）
    ]
    assert [p.name for p in _parameters(SendGate.run)] == ["step", "link", "management"]  # REQ-42：承認を渡す名前・型が無い


def test_the_ledger_cannot_be_reached_from_the_outside_of_the_gate():
    g, _, _ = make_gate()
    assert not any("ledger" in name and not name.startswith("_") for name in dir(g))
    # 帳面を作るとき、承認を渡す引数は無い（時計と分数だけ）
    assert [p.name for p in _parameters(binding.ApprovalLedger.__init__)] == ["clock", "reconfirm_minutes"]


def test_a_step_cannot_carry_an_approval():
    import dataclasses

    assert {f.name for f in dataclasses.fields(Step)} == {"device", "commands", "mode", "wait_seconds", "adhoc", "reply"}
    with pytest.raises(TypeError):
        Step("core1", ("ls",), approved=True)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        Step("core1", ("ls",), confirmed=True)  # type: ignore[call-arg]


def test_evaluate_rejects_extra_arguments_that_look_like_an_approval():
    from tests.safety.gate.support import screen as make_screen

    g, _, _ = make_gate(stage=MANUAL)
    for name in ("approved", "approval", "confirmed", "yes", "human_confirmed"):
        with pytest.raises(TypeError):
            g.evaluate(Step("core1", ("ls",)), make_screen(), **{name: True})  # type: ignore[arg-type]


def test_a_manual_stage_command_is_never_ready_without_an_ok_from_the_human_port():
    g, human, _ = make_gate(FakeHuman(approval=None), stage=MANUAL)
    assert not judge(g, "ls").ready and human.approvals_asked == 1


def test_a_stopped_result_never_carries_text_to_send():
    cases = [
        ("tail -f x", {}), ("ls\nls", {}), ("", {}), ("echo <secret:1>", {}), ("ls", {"typing": True}), ("ls", {"prompt": "x#", "last_line": "x"}),
        ("touch /tmp/x", {"decline": True}),
    ]
    for command, options in cases:
        human = FakeHuman(approval=None if options.get("decline") else FakeHuman().approval)
        if options.get("decline"):
            human.approval = port.ApprovalChoice.DECLINE
        g, _, _ = make_gate(human)
        extra = {k: v for k, v in options.items() if k != "decline"}
        r = judge(g, command, **extra)
        assert not r.ready and r.send == (), command


# ---- Break を送る口は無い ----


def _gate_sources():
    for path in sorted(GATE_DIR.glob("*.py")):
        yield path, ast.parse(path.read_text(encoding="utf-8"))


def test_there_is_no_name_about_break_in_the_gate():
    """AI は Break を送らない（ADR-0013 決定1）：ゲートに Break を送る口を作らない。関数・引数・属性・変数の名前に break が無い。"""
    for path, tree in _gate_sources():
        for node in ast.walk(tree):
            names = []
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.append(node.name)
            elif isinstance(node, ast.arg):
                names.append(node.arg)
            elif isinstance(node, ast.Attribute):
                names.append(node.attr)
            elif isinstance(node, ast.Name):
                names.append(node.id)
            for name in names:
                assert "break" not in name.lower(), f"{path.name}: {name}"


def _called_names(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            yield func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""


def test_only_the_link_calls_the_sending_functions_of_the_terminal():
    """REQ-42：機器へ文字を送る口を呼ぶのは、ゲートの中でも ``link.py`` だけ（送信の口の AI の口 ``send_ai`` と、中止の Ctrl+C だけ）。
    ほかのファイルは、送る・書く・切る口の名前を呼ばない。Break・DTR・RTS・人の打鍵・貼り付け・登録コマンドの口は、link.py も呼ばない。"""
    sending = {"send_ai", "send_keys", "send_paste", "send_break", "write", "sendall", "send", "send_registered", "send_login",
               "send_registered_line", "send_ctrl_c", "set_dtr", "set_rts", "abort"}
    for path, tree in _gate_sources():
        names = set(_called_names(tree))
        if path.name == "link.py":
            assert names & {"send_ai", "send_ctrl_c"} == {"send_ai", "send_ctrl_c"}
            assert not names & (sending - {"send_ai", "send_ctrl_c"}), (path.name, names & sending)
        else:
            assert not names & sending, (path.name, names & sending)


def test_the_gate_modules_have_no_terminal_session_or_sendport_import():
    """REQ-42：terminal の送信の口・セッション・つなぎを import してよいのは ``link.py`` だけ（端末へのつなぎ）。"""
    for path, tree in _gate_sources():
        for node in ast.walk(tree):
            modules = []
            if isinstance(node, ast.ImportFrom) and node.module:
                modules.append(node.module)
            elif isinstance(node, ast.Import):
                modules.extend(alias.name for alias in node.names)
            for module in modules:
                if path.name == "link.py":
                    continue
                assert not module.startswith(("commandpilot.terminal.sendport", "commandpilot.terminal.session", "commandpilot.terminal.link")), (path.name, module)


# ---- 続けて送るまとまり ----


def test_each_line_is_classified_and_the_heaviest_line_decides_the_approval():
    human = FakeHuman()
    g, _, _ = make_gate(human, stage=SEMI)
    r = judge(g, ["ls /var/log", "touch /tmp/x", "pwd"])
    assert [line.category.value for line in r.lines] == ["read", "change", "read"]
    assert r.batch is True and human.approvals_asked == 1
    (question,) = human.of_type(ApprovalQuestion)
    assert question.batch is True and question.commands == ("ls /var/log", "touch /tmp/x", "pwd")  # 全部の行を出す
    assert [view.category for view in question.lines] == ["read", "change", "read"]
    assert len(question.send_texts) == 3 and all("commandpilot-end" in text for text in question.send_texts)
    assert approval.heaviest(list(r.lines)).category.value == "change"


def test_the_heaviest_line_is_danger():
    human = FakeHuman()
    g, _, _ = make_gate(human, stage=AUTO)
    r = judge(g, ["ls", "reboot", "touch /tmp/x"])
    assert human.approvals_asked == 1 and approval.heaviest(list(r.lines)).category.value == "danger"


def test_a_batch_of_reads_is_sent_without_asking_in_semi_auto():
    human = FakeHuman()
    g, _, _ = make_gate(human, stage=SEMI)
    r = judge(g, ["ls", "pwd", "find /"])
    assert r.ready and human.questions == [] and r.approval.heavy_read is True
    assert len(r.send) == 3 and len({line.marker_id for line in r.send}) == 3  # 行ごとに別の目印の番号


def test_a_batch_in_manual_asks_once_for_all_lines():
    human = FakeHuman()
    g, _, _ = make_gate(human, stage=MANUAL)
    assert judge(g, ["ls", "pwd"]).ready and human.approvals_asked == 1


def test_changing_one_line_of_a_batch_asks_again_and_a_same_batch_does_not():
    human = FakeHuman()
    g, _, _ = make_gate(human, stage=SEMI)
    judge(g, ["ls", "touch /tmp/x"])
    judge(g, ["ls", "touch /tmp/x"])
    assert human.approvals_asked == 1
    judge(g, ["ls", "touch /tmp/y"])
    assert human.approvals_asked == 2
    judge(g, ["touch /tmp/x", "ls"])  # 順番が違うのも別の中身
    assert human.approvals_asked == 3


def test_a_batch_with_a_never_ending_line_is_refused_whole():
    human = FakeHuman()
    g, _, _ = make_gate(human, stage=AUTO)
    r = judge(g, ["touch /tmp/x", "ping 192.0.2.1"])
    assert r.stop.code == reasons.NEVER_ENDS and r.send == () and human.questions == []


def test_a_batch_that_marks_outbound_in_one_line_asks_in_auto():
    human = FakeHuman()
    g, _, _ = make_gate(human, stage=AUTO)
    r = judge(g, ["touch /tmp/x", "scp f 192.0.2.1:/tmp/f"])
    assert human.approvals_asked == 1 and r.approval.reason_codes[0] in ("must_outbound", "must_unknown")
    assert any(text.startswith("2行目：") for text in r.approval.reasons)


def test_a_non_batch_step_cannot_hold_several_commands():
    with pytest.raises(ValueError):
        Step("core1", ("ls", "pwd"), SendMode.PROMPT)
    with pytest.raises(ValueError):
        Step("core1", ("ls", "pwd"), SendMode.WAIT, wait_seconds=1)


# ---- ほかの部品の細部 ----


def test_modules_are_importable_and_documented():
    for module in (approval, binding, exit_check, gate, llm_flag, port, reasons, result, screen, step, target):
        assert module.__doc__ and module.__doc__.strip()
