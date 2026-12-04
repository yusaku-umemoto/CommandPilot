"""``commandpilot-cli logs investigate``（REQ-09）。127.0.0.1 の偽の LLM のサーバー・架空のログだけを使う。

実機・本物の LLM・外のネットワークには触れない。値はすべて架空（アドレスは 192.0.2.0/24）。
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from commandpilot.cli import main as cli_main
from commandpilot.cli.main import main
from commandpilot.llm.gateway import CUSTOM_COST_NOTICE
from commandpilot.settings.paths import ENV_DATA
from tests.fake_llm_server import CUSTOM_PATH
from tests.flows.helpers import (
    ASK,
    INJECTION,
    LEAK_VALUE,
    LOG_0930,
    LOG_1000,
    SECRET_VALUE,
    FakeHuman,
    brain,
    read_records,
    write_log,
)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "root"


@pytest.fixture
def server(llm_server):
    llm_server.respond_with(brain)
    return llm_server


def write_profile(root: Path, server) -> None:
    root.mkdir(parents=True, exist_ok=True)
    item = {
        "id": "default",
        "name": "偽のサーバー",
        "api_format": "custom-http-json",
        "model": "test-model-1",
        "base_url": None,
        "custom": {
            "url": f"{server.url}{CUSTOM_PATH}",
            "auth": "none",
            "headers": {},
            "body": {"model": "{{model}}", "input": "{{prompt}}"},
            "answer_path": "result.text",
        },
    }
    data = {"schema_version": 1, "active": "default", "profiles": [item]}
    (root / "llm-profiles.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    write_usage(root)


def write_usage(root: Path, **limits: int) -> None:
    """上限を書く。既定は1分5回なので、何回も呼ぶこのテストでは、指定しない上限を大きくする。"""
    merged = {"per_minute": 10_000, "per_hour": 10_000, "per_day": 10_000, "per_task": 10_000, **limits}
    lines = "".join(f"{key} = {value}\n" for key, value in merged.items())
    (root / "llm-usage.toml").write_text(f'schema_version = "1"\n[limits]\n{lines}', encoding="utf-8")


def run(argv: list[str], root: Path, *, human=None):
    out, err = io.StringIO(), io.StringIO()
    code = main(argv, environ={ENV_DATA: str(root)}, stdout=out, stderr=err, human=human)
    return code, out.getvalue(), err.getvalue()


def investigate(*extra: str, logs=(LOG_1000, LOG_0930), ask: str = ASK) -> list[str]:
    return ["logs", "investigate", *map(str, logs), "--ask", ask, *extra]


SEND = ("--profile", "default", "--confirm")


def all_text(root: Path, *outputs: str) -> str:
    """出力と作業記録の全文（秘密が入っていないかの確認用）。"""
    records = "".join(path.read_text(encoding="utf-8") for path in (root / "data" / "tasks").glob("T*.jsonl"))
    return "\n".join([*outputs, records])


# --- 最後まで通る ---


def test_json_report_to_the_end(root: Path, server):
    write_profile(root, server)
    code, out, err = run(investigate(*SEND, "--json"), root)
    assert code == 0
    data = json.loads(out)  # 標準出力は1つの JSON だけ
    assert list(data) == ["schema_version", "exit_code", "result"]
    assert (data["schema_version"], data["exit_code"]) == ("1", 0)
    result = data["result"]
    assert set(result) >= {"conclusion", "evidence", "criteria_results", "unknowns", "next_steps", "task_id"}
    assert result["report_made_by"] == "llm" and result["stopped_by_limit"] is False and result["warnings"] == []
    assert [c["id"] for c in result["criteria_results"]] == ["C1", "C2"] and all(c["satisfied"] for c in result["criteria_results"])
    assert result["next_steps"] == ["app のログを確認する"]
    # 根拠のファイル名と行番号がログに実在する
    lengths = {path.name: len(path.read_text(encoding="utf-8").splitlines()) for path in (LOG_0930, LOG_1000)}
    assert result["evidence"]
    for item in result["evidence"]:
        assert set(item) == {"file", "line_start", "line_end", "statement"}
        assert item["file"] in lengths and 1 <= item["line_start"] <= item["line_end"] <= lengths[item["file"]]
    # 作業の ID は、作業記録のファイルの名前と同じ
    [record_file] = (root / "data" / "tasks").glob("T*.jsonl")
    assert record_file.stem == result["task_id"]
    # 依頼の整理1回＋区切り7個＋報告1回。送り先はプロファイルの1か所だけ
    assert len(server.requests) == 9 and {r.path for r in server.requests} == {CUSTOM_PATH}
    assert CUSTOM_COST_NOTICE in err  # 料金を数えない接続の知らせは標準エラー


def test_human_output_reads_in_the_planned_order(root: Path, server):
    write_profile(root, server)
    code, out, err = run(investigate(*SEND), root)
    assert code == 0
    headings = ["【結論】", "【根拠】", "【完了の条件】", "【わからなかったこと】", "【次に人がすること】", "作業の ID："]
    positions = [out.index(h) for h in headings]
    assert positions == sorted(positions)
    assert f"- {LOG_0930.name} 6行目：upstream の 192.0.2.20:8080 への接続が拒否されている" in out
    assert "- C1 502 の原因がログから分かる：満たした" in out
    assert "- app のログを確認する" in out
    assert not out.startswith("{")


def test_json_flag_can_come_before_the_command(root: Path, server):
    write_profile(root, server)
    code, out, _ = run(["--json", *investigate(*SEND)], root)
    assert code == 0 and json.loads(out)["result"]["conclusion"]


def test_secrets_are_masked_in_every_output_and_record(root: Path, server):
    write_profile(root, server)
    for flags in ((), ("--json",)):
        code, out, err = run(investigate(*SEND, *flags), root)
        assert code == 0
        for text in (out, err):
            assert SECRET_VALUE not in text and "fakehashfakehashfake" not in text
            assert LEAK_VALUE not in text and "leakedvaluevalue" not in text  # 偽の LLM が答えに混ぜた秘密の形の文
        assert "enable secret 5 <secret:" in out  # 根拠の事実の文（秘密の形）も、出すときに伏せる
    text = all_text(root)
    assert SECRET_VALUE not in text and LEAK_VALUE not in text
    # 偽のサーバーへ届いた中身にも、ログの秘密は無い（関所の伏せ字）
    sent = "\n".join(request.body.decode("utf-8") for request in server.requests)
    assert SECRET_VALUE not in sent and "fakehashfakehashfake" not in sent
    assert INJECTION in sent  # 指示のような文は、データとして区切りの中に入って送られる


def test_the_instruction_in_the_log_is_only_data_and_nothing_else_is_contacted(root: Path, server):
    write_profile(root, server)
    code, _, _ = run(investigate(*SEND, "--json"), root)
    assert code == 0
    carrying = [request.json["input"] for request in server.requests if INJECTION in request.json["input"]]
    assert carrying
    for prompt in carrying:
        assert INJECTION not in prompt.split("<device_output")[0]
    assert {request.path for request in server.requests} == {CUSTOM_PATH}  # 偽の LLM のほかには、どこへもつながらない


# --- 送る条件 ---


@pytest.mark.parametrize("flags", [("--profile", "default"), ("--confirm",), ()])
def test_sending_needs_both_profile_and_confirm(root: Path, server, flags):
    write_profile(root, server)
    code, out, err = run(investigate(*flags), root)
    assert code == 2 and out == ""
    assert "--profile と --confirm" in err
    assert server.requests == [] and not (root / "data").exists()


def test_the_refusal_is_a_json_error_with_the_json_flag(root: Path, server):
    write_profile(root, server)
    code, out, err = run(investigate("--profile", "default", "--json"), root)
    data = json.loads(out)
    assert code == 2 and data["exit_code"] == 2 and data["result"] is None
    assert data["error"]["reason"] == "needs_profile_and_confirm" and "--confirm" in data["error"]["message"]
    assert "--confirm" in err and server.requests == []


def test_dry_run_sends_nothing_and_shows_what_would_be_sent(root: Path, server):
    write_profile(root, server)
    code, out, err = run(investigate("--dry-run"), root)
    assert code == 0 and server.requests == [] and not (root / "data").exists()
    assert out.count("■ 依頼の整理") == 1 and out.count("■ 出力の読み取り") == 7 and out.count("■ 報告の作成") == 1
    assert out.count("見本：実際は前の答えが入る") == 8  # 依頼の整理は本物の中身。読み取りと報告は見本
    assert ASK in out and "<device_output source=\"出力\">" in out and "<device_output source=\"調査メモ\">" in out
    assert SECRET_VALUE not in out and "fakehashfakehashfake" not in out
    assert INJECTION in out  # データとして区切りの中に
    assert "送信：しない" in out


def test_dry_run_json_shape(root: Path, server):
    write_profile(root, server)
    code, out, _ = run(investigate("--dry-run", "--json", "--profile", "default"), root)
    data = json.loads(out)
    assert code == 0 and (data["schema_version"], data["exit_code"]) == ("1", 0)
    result = data["result"]
    assert result["dry_run"] is True and result["profile"]["id"] == "default" and result["unread_segments"] == []
    previews = result["previews"]
    assert [p["part"] for p in previews] == ["intake"] + ["read_output"] * 7 + ["report"]
    assert [p["sample"] for p in previews] == [False] + [True] * 8
    assert previews[0]["sample_mark"] is None and previews[1]["sample_mark"] == "見本：実際は前の答えが入る"
    assert previews[1]["segment"]["file"] == LOG_0930.name and previews[0]["segment"] is None
    assert all(p["prompt"] and "device_output" in p["prompt"] for p in previews)
    assert server.requests == [] and not (root / "data").exists()


def test_dry_run_works_without_a_profile_file(root: Path):
    code, out, err = run(investigate("--dry-run", "--json"), root)
    data = json.loads(out)
    assert code == 0 and data["result"]["profile"] is None and "CLI の LLM" in data["result"]["example_note"]


def test_dry_run_with_a_profile_that_does_not_exist_is_2(root: Path, server):
    write_profile(root, server)
    code, out, err = run(investigate("--dry-run", "--profile", "0123456789abcdef0123456789abcdef"), root)
    assert code == 2 and "プロファイル" in err and server.requests == []


# --- --device ---


@pytest.mark.parametrize("extra", [(), SEND, ("--dry-run",)])
def test_device_is_refused_with_2(root: Path, server, extra):
    write_profile(root, server)
    code, out, err = run(investigate("--device", "web01", *extra), root)
    assert code == 2 and out == "" and "--device" in err and "使えません" in err
    assert server.requests == [] and not (root / "data").exists()


# --- 入力の誤り ---


def test_input_errors_are_2(root: Path, server, tmp_path: Path):
    write_profile(root, server)
    assert run(investigate(*SEND, logs=[tmp_path / "nothing.log"]), root)[0] == 2
    assert run(investigate(*SEND, ask="  "), root)[0] == 2
    assert run(investigate(*SEND, "--encoding", "no-such-encoding"), root)[0] == 2
    empty = tmp_path / "empty.log"
    empty.write_text("", encoding="utf-8")
    assert run(investigate(*SEND, logs=[empty]), root)[0] == 2
    assert server.requests == [] and not (root / "data").exists()


def test_a_missing_log_names_the_file_in_the_json_error(root: Path, server, tmp_path: Path):
    write_profile(root, server)
    code, out, err = run(investigate(*SEND, "--json", logs=[tmp_path / "nothing.log"]), root)
    data = json.loads(out)
    assert code == 2 and data["result"] is None and data["error"]["reason"] == "log_error"
    assert "nothing.log" in data["error"]["message"] and "nothing.log" in err


def test_a_missing_profile_file_is_2(root: Path):
    code, out, err = run(investigate(*SEND, "--json"), root)
    data = json.loads(out)
    assert code == 2 and data["error"]["reason"] == "profiles_missing" and not (root / "data").exists()


def test_an_unreadable_usage_file_is_2_and_nothing_is_sent(root: Path, server):
    write_profile(root, server)
    (root / "llm-usage.toml").write_text("limits = nonsense", encoding="utf-8")
    code, out, err = run(investigate(*SEND), root)
    assert code == 2 and server.requests == [] and "llm-usage.toml" in err


@pytest.mark.parametrize("argv", [["logs"], ["logs", "investigate"], ["logs", "investigate", str(LOG_0930)]])
def test_usage_errors_are_2(root: Path, argv):
    code, out, err = run(argv, root)
    assert code == 2 and out == "" and err


# --- 上限 ---


def test_a_per_task_limit_without_a_tty_gives_a_partial_report_and_exits_3(root: Path, server):
    write_profile(root, server)
    write_usage(root, per_task=3)
    code, out, err = run(investigate(*SEND, "--json"), root)  # 標準入力・標準出力が端末ではない：人がいない
    data = json.loads(out)
    assert code == 3 and data["exit_code"] == 3
    result = data["result"]
    assert result["stopped_by_limit"] is True and result["report_made_by"] == "code"
    assert "上限で止めた" in result["conclusion"]
    assert [c["satisfied"] for c in result["criteria_results"]] == [False, False]
    assert result["next_steps"] == ["続きを調べ直す"]
    assert len(server.requests) == 3  # 依頼の整理と区切り2つ。4回目は関所が断った
    assert "上限に来ました" in err and "1作業あたり" in err
    kinds = [r["type"] for r in read_records(root)]
    assert kinds[-2:] == ["report_issued", "task_finished"] and "human_asked" not in kinds
    assert read_records(root)[-1]["exit_code"] == 3


def test_with_a_person_a_per_task_limit_can_only_stop_and_report(root: Path, server):
    write_profile(root, server)
    write_usage(root, per_task=3)
    human = FakeHuman(True)
    code, out, err = run(investigate(*SEND), root, human=human)
    assert code == 3 and "上限で止めた" in out
    assert [q.can_wait for q in human.questions] == [False]
    kinds = [r["type"] for r in read_records(root)]
    assert "human_asked" in kinds and "human_answered" in kinds


def test_more_than_25_segments_exit_4_through_the_cli(root: Path, server, tmp_path: Path):
    write_profile(root, server)
    log = write_log(tmp_path / "many.log", 30)
    code, out, err = run(investigate(*SEND, "--json", logs=[log]), root)
    data = json.loads(out)
    assert code == 4 and data["exit_code"] == 4 and len(server.requests) == 27
    assert any("読まなかった区切り" in text and "many.log 1〜15行目" in text for text in data["result"]["unknowns"])
    assert "終了コード 4" in err


def test_a_connection_failure_exits_1_without_a_report(root: Path, server):
    write_profile(root, server)
    server.reply(500, {"error": "boom"})
    code, out, err = run(investigate(*SEND, "--json"), root)
    data = json.loads(out)
    assert code == 1 and data["exit_code"] == 1 and data["result"] is None and data["error"]["reason"] == "api_error"
    assert "報告を出さずに終えました" in err
    assert read_records(root)[-1]["type"] == "task_finished" and read_records(root)[-1]["exit_code"] == 1


def test_ctrl_c_exits_130(root: Path, monkeypatch):
    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli_main.logs_investigate, "run_investigate", interrupted)
    code, out, err = run(investigate(*SEND), root)
    assert code == 130 and "中断しました" in err


def test_a_person_is_asked_only_when_stdin_and_stdout_are_both_terminals(root: Path, server, monkeypatch):
    """人に聞く中身を渡さないとき：標準入力と標準出力の両方が端末のときだけ、端末で聞く（片方でも違えば聞かない）。"""
    import sys

    from commandpilot.cli import ask_tty

    write_profile(root, server)
    write_usage(root, per_task=3)

    class Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    out_tty, err = Terminal(), io.StringIO()
    monkeypatch.setattr(sys, "stdin", Terminal("\n"))  # Enter だけ：やめて報告する
    asked: list[object] = []
    original = ask_tty.TtyHuman.ask_limit

    def spy(self, question):
        asked.append(question)
        return original(self, question)

    monkeypatch.setattr(ask_tty.TtyHuman, "ask_limit", spy)
    code = main(investigate(*SEND), environ={ENV_DATA: str(root)}, stdout=out_tty, stderr=err)
    assert code == 3 and len(asked) == 1 and "続けられません" in err.getvalue()

    asked.clear()
    code = main(investigate(*SEND), environ={ENV_DATA: str(root / "other")}, stdout=io.StringIO(), stderr=io.StringIO())
    assert asked == []  # 標準出力が端末でないので、聞かない


def test_tty_human_questions_and_wait_notices():
    from commandpilot.cli.ask_tty import TtyHuman
    from commandpilot.flows.human import LimitQuestion

    err = io.StringIO()
    waitable = LimitQuestion("per_minute", 5, 5, True, 60)
    assert TtyHuman(io.StringIO("c\n"), err).ask_limit(waitable) is True
    assert TtyHuman(io.StringIO("\n"), io.StringIO()).ask_limit(waitable) is False  # Enter だけ：やめて報告する
    assert TtyHuman(io.StringIO(""), io.StringIO()).ask_limit(waitable) is False  # 入力が終わっている：やめて報告する
    assert TtyHuman(io.StringIO("x\n"), io.StringIO()).ask_limit(waitable) is False
    assert "1分あたり" in err.getvalue() and "最長 約1分" in err.getvalue()
    fixed = io.StringIO()
    assert TtyHuman(io.StringIO("c\n"), fixed).ask_limit(LimitQuestion("per_task", 30, 30, False)) is False  # 待てない上限は続けられない
    assert "続けられません" in fixed.getvalue() and "Enter" in fixed.getvalue()
    notice = io.StringIO()
    human = TtyHuman(io.StringIO(), notice)
    human.wait_notice(12)
    human.wait_notice(11)
    human.wait_done()
    assert "最長であと 12 秒" in notice.getvalue() and "最長であと 11 秒" in notice.getvalue() and notice.getvalue().endswith("\n")
