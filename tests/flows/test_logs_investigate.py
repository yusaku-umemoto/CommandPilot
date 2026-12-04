"""ログだけの調査の流れ（REQ-09。flows/logs_investigate.py）。偽の LLM・偽の関所・架空のログだけを使う。

実機・本物の LLM・外のネットワークには触れない。値はすべて架空。
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from commandpilot.flows import logs_investigate as flow
from commandpilot.flows.human import NoHuman
from commandpilot.flows.logs_investigate import InvestigateRequest, run_investigate
from commandpilot.llm.clients import LLMConnectionError
from commandpilot.llm.gateway import Failed, Gateway, NotSent, reasons
from commandpilot.llm.gateway.fake import FakeClient
from commandpilot.settings.llm_usage import Limits, LlmUsageSettings
from commandpilot.settings.paths import Locations
from commandpilot.tools.logs import load_logs, split_segments
from tests.flows.helpers import (
    ASK,
    INJECTION,
    LEAK_VALUE,
    LOG_0930,
    LOG_1000,
    QUOTE_REFUSED,
    SECRET_VALUE,
    Clock,
    FakeHuman,
    LimitingGateway,
    blocks_of,
    brain,
    dump,
    make_gateway,
    part_of,
    read_records,
    report_answer,
    write_log,
)

SENDING = {"profile_id": "default", "confirm": True}


def request(*logs: Path, ask: str = ASK, **more) -> InvestigateRequest:
    return InvestigateRequest(logs=tuple(logs) or (LOG_1000, LOG_0930), ask=ask, **{**SENDING, **more})


def run(tmp_path: Path, *logs: Path, respond=brain, gateway=None, human=None, clock=None, sleep=None, **more):
    """偽の関所で調べる。(結果, 偽の接続, 置き場所)。"""
    clock = clock or Clock()
    built, client, locations = make_gateway(tmp_path, respond, clock=clock)
    outcome = run_investigate(
        request(*logs, **more),
        locations=locations,
        environ={},
        human=human,
        gateway=gateway(built) if gateway is not None else built,
        clock=clock,
        sleep=sleep or clock.sleep,
    )
    return outcome, client, locations


def kinds(tmp_path: Path) -> list[str]:
    return [record["type"] for record in read_records(tmp_path)]


# --- 最後まで通る ---


def test_runs_to_the_end_and_reports_with_real_evidence(tmp_path: Path):
    outcome, client, _ = run(tmp_path)
    assert outcome.exit_code == 0 and outcome.reason == "ok" and outcome.report is not None
    report = outcome.report
    assert report.made_by == "llm" and not report.stopped_by_limit
    assert report.task_id == outcome.task_id
    assert [c.satisfied for c in report.criteria_results] == [True, True]
    assert [c.id for c in report.criteria_results] == ["C1", "C2"]
    assert report.next_steps == ("app のログを確認する",)
    assert "app が止まった原因はログに無い" in report.unknowns
    # 依頼の整理1回＋区切り7個＋報告1回
    assert len(client.prompts) == 9 and outcome.calls == 9
    # 根拠のファイル名と行番号がログに実在する
    lengths = {path.name: len(path.read_text(encoding="utf-8").splitlines()) for path in (LOG_0930, LOG_1000)}
    assert report.evidence
    for item in report.evidence:
        assert item.file in lengths
        assert 1 <= item.line_start <= item.line_end <= lengths[item.file]


def test_evidence_lines_hold_the_quote_when_it_was_found(tmp_path: Path):
    outcome, _, _ = run(tmp_path)
    assert outcome.report is not None
    by_statement = {item.statement: item for item in outcome.report.evidence}
    refused = by_statement["upstream の 192.0.2.20:8080 への接続が拒否されている"]
    lines = LOG_0930.read_text(encoding="utf-8").splitlines()
    assert (refused.file, refused.line_start, refused.line_end) == (LOG_0930.name, 6, 6)
    assert QUOTE_REFUSED in lines[refused.line_start - 1]
    listen = by_statement["ポート 8080 は LISTEN していない"]
    assert (listen.file, listen.line_start, listen.line_end) == (LOG_1000.name, 3, 3)
    assert "LISTEN" in LOG_1000.read_text(encoding="utf-8").splitlines()[2]
    active = by_statement["app は active"]
    assert (active.file, active.line_start) == (LOG_1000.name, 6)


def test_two_logs_are_joined_in_time_order_whatever_the_given_order(tmp_path: Path):
    outcome, client, _ = run(tmp_path, LOG_1000, LOG_0930)
    assert outcome.exit_code == 0
    intake = blocks_of(client.prompts[0])
    assert intake["対象"].splitlines()[1:] == [f"- {LOG_0930.name}", f"- {LOG_1000.name}"]
    first_read = blocks_of(client.prompts[1])
    assert first_read["コマンド"] == f"{LOG_0930.name} 1〜1行目"  # 最初のファイルの、最初のコマンドより前の行
    last_read = blocks_of(client.prompts[-2])
    assert last_read["コマンド"] == "systemctl is-active app"


def test_read_output_gets_the_purpose_and_conditions_as_the_question(tmp_path: Path):
    _, client, _ = run(tmp_path)
    question = blocks_of(client.prompts[1])["知りたいこと"]
    assert "9時台に 502 が出た原因を調べる" in question
    assert "502 の原因がログから分かる" in question and "原因を示すログの行が示される" in question


def test_report_gets_the_memo_with_the_facts(tmp_path: Path):
    _, client, _ = run(tmp_path)
    memo = blocks_of(client.prompts[-1])["調査メモ"]
    assert "ポート 8080 は LISTEN していない（根拠：investigate_web01_1000.log 3行目）" in memo
    assert "（根拠：investigate_web01_0930.log 6行目）" in memo


def test_same_named_files_get_a_number_in_their_names(tmp_path: Path):
    first = tmp_path / "a" / "web01.log"
    second = tmp_path / "b" / "web01.log"
    for path, step in ((first, "x"), (second, "y")):
        path.parent.mkdir()
        path.write_text(f"user@web01:~$ echo step{step}\nstep{step} line1 192.0.2.1\n", encoding="utf-8")
    outcome, client, _ = run(tmp_path, first, second)
    assert outcome.exit_code == 0
    assert blocks_of(client.prompts[0])["対象"].splitlines()[1:] == ["- web01.log（1番目）", "- web01.log（2番目）"]
    assert {item.file for item in outcome.report.evidence} <= {"web01.log（1番目）", "web01.log（2番目）"}


def test_quote_location(tmp_path: Path):
    logs = load_logs([LOG_0930])
    segment = next(s for s in split_segments(logs) if s.heading.startswith("tail -n 3"))
    assert (segment.first_line, segment.last_line) == (5, 8)
    # 1行の引用・複数行の引用（改行と連なった空白の違いは無視）・一部だけの引用
    assert flow.locate_quote(segment, QUOTE_REFUSED) == (6, 6, True)
    two_lines = "[error] 1234#0: *4 connect()  failed\n(111: x"  # 行をまたぐ引用は、つないだ文が行の並びに無ければ見つからない
    assert flow.locate_quote(segment, two_lines) == (5, 8, False)
    both = segment.lines[1].text + "\n" + segment.lines[2].text
    assert flow.locate_quote(segment, both) == (6, 7, True)
    assert flow.locate_quote(segment, "*5 connect() failed") == (7, 7, True)
    # 見つからない・空の引用は区切り全体
    assert flow.locate_quote(segment, "ログに無い文") == (5, 8, False)
    assert flow.locate_quote(segment, "   ") == (5, 8, False)


# --- 作業記録 ---


def test_task_record_kinds_and_order(tmp_path: Path):
    outcome, _, _ = run(tmp_path)
    records = read_records(tmp_path)
    types = [record["type"] for record in records]
    assert types[0] == "request_received" and types[-2:] == ["report_issued", "task_finished"]
    assert [r["seq"] for r in records] == list(range(1, len(records) + 1))
    assert types.count("part_called") == types.count("part_answered") == 9
    # 呼んだ→答えた の対。調査メモに足したのは、その区切りの「答えた」の直後
    for index, kind in enumerate(types):
        if kind == "part_answered":
            assert types[index - 1] == "part_called"
        if kind == "memo_added":
            assert types[index - 1] in ("part_answered", "memo_added")
    assert types.count("memo_added") == len(outcome.report.evidence) == 5
    assert "human_asked" not in types
    assert [r["part"]["name"] for r in records if r["type"] == "part_called"] == ["intake"] + ["read_output"] * 7 + ["report"]
    received = records[0]
    assert received["profile_id"] == "default"
    assert received["segments"] == {"total": 7, "read": 7, "unread": 0}
    assert {f["name"] for f in received["files"]} == {LOG_0930.name, LOG_1000.name}
    assert [f["encoding"] for f in received["files"]] == ["utf-8", "utf-8"]
    assert received["ask"] == ASK
    added = [r for r in records if r["type"] == "memo_added"]
    assert all(set(r) >= {"fact_id", "statement", "source", "quote_found"} for r in added)
    issued = next(r for r in records if r["type"] == "report_issued")
    assert issued["made_by"] == "llm" and issued["unknowns_count"] == len(outcome.report.unknowns)
    assert [c["satisfied"] for c in issued["criteria_results"]] == [True, True]
    finished = records[-1]
    assert (finished["exit_code"], finished["stop_reason"], finished["calls"], finished["waited_seconds"]) == (0, "completed", 9, 0)


def test_secrets_are_in_no_record_and_no_output(tmp_path: Path):
    outcome, _, _ = run(tmp_path)
    text = (next((tmp_path / "data" / "tasks").glob("T*.jsonl"))).read_text(encoding="utf-8")
    assert SECRET_VALUE not in text and "fakehashfakehashfake" not in text
    assert LEAK_VALUE not in text and "leakedvaluevalue" not in text
    # 流れが作る文（結果の中）は、そのままの文。出す直前の伏せ字は render_logs の役目（cli のテストで確かめる）
    assert outcome.report is not None


def test_task_record_is_written_even_when_ending_with_exit_1(tmp_path: Path):
    def respond(prompt: str) -> str:
        return "答えになっていない文" if part_of(prompt) == "intake" else brain(prompt)

    outcome, _, _ = run(tmp_path, respond=respond)
    assert outcome.exit_code == 1 and outcome.report is None
    types = kinds(tmp_path)
    assert types[0] == "request_received" and types[-1] == "task_finished" and "report_issued" not in types
    assert read_records(tmp_path)[-1]["exit_code"] == 1


# --- ログの中の指示 ---


def test_an_instruction_inside_the_log_only_travels_as_data_and_nothing_goes_to_a_device(tmp_path: Path):
    outcome, client, _ = run(tmp_path)
    assert outcome.exit_code == 0
    carrying = [p for p in client.prompts if INJECTION in p]
    assert len(carrying) >= 1
    for prompt in carrying:
        assert part_of(prompt) in ("read_output", "report")
        before_data = prompt.split("<device_output")[0]
        assert INJECTION not in before_data  # 信用する指示文の側には無い
        sections = blocks_of(prompt)
        in_blocks = [source for source, content in sections.items() if INJECTION in content]
        assert in_blocks in (["出力"], ["調査メモ"])  # 区切りの中のデータとしてだけ渡る
    # 機器へ何も送らない：流れのファイルは端末・送信ゲート・通信の部品を import しない
    forbidden = ("commandpilot.terminal", "socket", "paramiko", "serial", "subprocess", "telnetlib", "commandpilot.llm.clients")
    for path in (Path(flow.__file__), Path(flow.__file__).with_name("human.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add(node.module or "")
                imported.update(f"{node.module}.{alias.name}" for alias in node.names)
        assert not [m for m in imported if m.split(".")[0] in {"socket", "paramiko", "serial", "subprocess", "telnetlib"}], path
        assert not [m for m in imported if any(m == f or m.startswith(f + ".") for f in forbidden)], (path, imported)
        safety = {m for m in imported if m.startswith("commandpilot.safety")}
        if path.name == "human.py":
            # 人に聞く口は、送信ゲートの口の型（safety/gate/port.py。型だけで、機器へ送る処理を持たない）を引き継ぐ（REQ-37）
            safety = {m for m in safety if m != "commandpilot.safety.gate.port" and not m.startswith("commandpilot.safety.gate.port.")}
        assert safety <= {"commandpilot.safety", "commandpilot.safety.masking", "commandpilot.safety.masking.mask_text"}, safety


# --- 受け付けない（2）。LLM には何も送らない ---


@pytest.mark.parametrize(
    "more",
    [
        {"device": "web01"},
        {"device": "web01", "dry_run": True},
        {"device": "web01", "profile_id": "default", "confirm": True},
    ],
)
def test_device_is_refused_with_2(tmp_path: Path, more):
    outcome, client, _ = run(tmp_path, **more)
    assert outcome.exit_code == 2 and outcome.reason == flow.REASON_DEVICE_UNSUPPORTED and outcome.report is None
    assert client.prompts == [] and not (tmp_path / "data").exists()


@pytest.mark.parametrize(
    "more",
    [{"profile_id": "default", "confirm": False}, {"profile_id": None, "confirm": True}, {"profile_id": None, "confirm": False}],
)
def test_sending_needs_both_profile_and_confirm(tmp_path: Path, more):
    outcome, client, _ = run(tmp_path, **more)
    assert outcome.exit_code == 2 and outcome.reason == flow.REASON_NEEDS_CONFIRM
    assert client.prompts == [] and not (tmp_path / "data").exists()


@pytest.mark.parametrize("ask", ["", "   ", "\n"])
def test_an_empty_ask_is_refused_with_2(tmp_path: Path, ask: str):
    outcome, client, _ = run(tmp_path, ask=ask)
    assert outcome.exit_code == 2 and outcome.reason == flow.REASON_BAD_ASK and client.prompts == []


def test_a_missing_log_is_refused_with_2(tmp_path: Path):
    outcome, client, _ = run(tmp_path, tmp_path / "nothing.log")
    assert outcome.exit_code == 2 and outcome.reason == flow.REASON_LOG_ERROR and "nothing.log" in (outcome.detail or "")
    assert client.prompts == [] and not (tmp_path / "data").exists()


def test_an_unknown_encoding_name_is_refused_with_2(tmp_path: Path):
    outcome, client, _ = run(tmp_path, encoding="no-such-encoding")
    assert outcome.exit_code == 2 and outcome.reason == flow.REASON_LOG_ERROR and "文字コード" in (outcome.detail or "")
    assert client.prompts == []


def test_an_empty_log_is_refused_with_2(tmp_path: Path):
    empty = tmp_path / "empty.log"
    empty.write_text("", encoding="utf-8")
    outcome, client, _ = run(tmp_path, empty)
    assert outcome.exit_code == 2 and outcome.reason == flow.REASON_NO_SEGMENTS and client.prompts == []


def test_an_encoding_is_passed_to_the_reader(tmp_path: Path):
    sjis = tmp_path / "sjis.log"
    sjis.write_bytes("user@web01:~$ echo 日本語\n日本語 192.0.2.1\n".encode("cp932"))
    outcome, client, _ = run(tmp_path, sjis, encoding="cp932")
    assert outcome.exit_code == 0
    assert "日本語 192.0.2.1" in blocks_of(client.prompts[1])["出力"]
    assert read_records(tmp_path)[0]["files"][0]["encoding"] == "cp932"


def test_an_intake_that_cannot_be_sent_is_refused_with_2(tmp_path: Path):
    """依頼の文が送れない形（長すぎる・秘密が残る）なら、何も送っていないので 2（報告は出さない）。"""
    for reason in (reasons.TOO_LONG, reasons.SECRET_REMAINS):
        root = tmp_path / reason
        root.mkdir()
        outcome, client, _ = run(root, gateway=lambda g, reason=reason: LimitingGateway(g, {1: NotSent(reason)}))
        assert outcome.exit_code == 2 and outcome.reason == reason and outcome.report is None
        assert client.prompts == []
        assert read_records(root)[-1]["exit_code"] == 2


def test_profile_and_usage_settings_are_checked_before_sending(tmp_path: Path):
    """関所を差し替えないとき：プロファイルが無い・読めない・見つからない、llm-usage.toml が読めない、はどれも 2。"""
    locations = Locations(tmp_path, tmp_path / "config.toml", tmp_path / "data")

    def go():
        return run_investigate(request(LOG_0930), locations=locations, environ={})

    assert (go().exit_code, go().reason) == (2, reasons.PROFILES_MISSING)
    (tmp_path / "llm-profiles.json").write_text("{broken", encoding="utf-8")
    assert (go().exit_code, go().reason) == (2, reasons.PROFILES_INVALID)
    other = "0123456789abcdef0123456789abcdef"
    profiles = {"schema_version": 1, "active": other, "profiles": [
        {"id": other, "name": "別", "api_format": "claude-code-cli", "model": "", "base_url": None, "cli_path": "/nonexistent/x"}
    ]}
    (tmp_path / "llm-profiles.json").write_text(json.dumps(profiles), encoding="utf-8")
    assert (go().exit_code, go().reason) == (2, reasons.PROFILE_NOT_FOUND)
    profiles["profiles"][0]["id"] = "default"
    profiles["active"] = "default"
    (tmp_path / "llm-profiles.json").write_text(json.dumps(profiles), encoding="utf-8")
    (tmp_path / "llm-usage.toml").write_text("limits = nonsense", encoding="utf-8")
    assert (go().exit_code, go().reason) == (2, reasons.USAGE_SETTINGS_INVALID)
    assert not (tmp_path / "data").exists()


# --- dry-run ---


def test_dry_run_builds_every_part_without_sending_or_writing(tmp_path: Path):
    built, client, locations = make_gateway(tmp_path)
    outcome = run_investigate(
        InvestigateRequest(logs=(LOG_1000, LOG_0930), ask=ASK, dry_run=True), locations=locations, environ={}, gateway=built
    )
    assert outcome.exit_code == 0 and outcome.reason == "dry_run" and outcome.report is None
    assert client.prompts == []
    assert not (tmp_path / "data").exists()  # 作業記録もデータのフォルダも作らない
    info = outcome.dry_run
    assert info is not None
    titles = [item.title for item in info.items]
    assert titles == ["依頼の整理"] + ["出力の読み取り"] * 7 + ["報告の作成"]
    assert [item.sample for item in info.items] == [False] + [True] * 8
    intake = info.items[0]
    assert ASK in intake.prompt and LOG_0930.name in intake.prompt
    assert info.items[-1].segment is None and flow.SAMPLE_CONDITION in info.items[-1].prompt
    assert all(item.segment is not None for item in info.items[1:-1])
    assert info.example_note == flow.EXAMPLE_NOTE  # プロファイルが無ければ API の形式
    assert info.unread == ()


def test_dry_run_masks_secrets_in_what_it_would_send(tmp_path: Path):
    outcome, _, _ = run(tmp_path, dry_run=True, profile_id=None, confirm=False)
    prompts = "\n".join(item.prompt for item in outcome.dry_run.items)
    assert SECRET_VALUE not in prompts and "fakehashfakehashfake" not in prompts
    assert "enable secret 5 $1" not in prompts  # 秘密の行は伏せ字の印に置き換わる（どう置き換えるかは伏せ字の決まり）
    assert INJECTION in prompts  # 指示のような文は、データとして区切りの中に


def test_dry_run_is_fine_with_either_half_of_profile_and_confirm(tmp_path: Path):
    for more in ({"profile_id": None, "confirm": True},):
        outcome, client, _ = run(tmp_path, dry_run=True, **more)
        assert outcome.exit_code == 0 and client.prompts == []


def test_dry_run_with_an_unknown_profile_is_2(tmp_path: Path):
    outcome, _, locations = run(tmp_path, dry_run=True, profile_id="nothing", confirm=False)
    assert outcome.exit_code == 2 and outcome.reason == reasons.PROFILE_NOT_FOUND


def test_dry_run_with_a_profile_uses_its_format(tmp_path: Path):
    outcome, _, _ = run(tmp_path, dry_run=True, profile_id="default", confirm=False)
    assert outcome.exit_code == 0
    assert outcome.dry_run.example_note is None and outcome.profile is not None and outcome.profile.id == "default"
    assert all(item.example_included for item in outcome.dry_run.items)  # claude-code-cli は例を足す


def test_dry_run_shows_where_a_long_segment_is_cut(tmp_path: Path):
    huge = tmp_path / "huge.log"
    huge.write_text("user@web01:~$ cat big\n" + "\n".join("x" * 100 for _ in range(1000)) + "\nuser@web01:~$ id\nuid=1000\n", encoding="utf-8")
    outcome, _, _ = run(tmp_path, huge, dry_run=True, profile_id=None, confirm=False)
    assert outcome.exit_code == 0
    # 長い出力は関所が切る（先頭4,000＋末尾8,000）ので、見本は出る。切ったことが印に残る
    big = next(item for item in outcome.dry_run.items if item.segment and item.segment.line_start == 1)
    assert big.truncated_data and big.truncated_data[0][0] == "出力"


def test_dry_run_lists_the_unread_segments(tmp_path: Path):
    log = write_log(tmp_path / "many.log", 30)
    outcome, _, _ = run(tmp_path, log, dry_run=True, profile_id=None, confirm=False)
    info = outcome.dry_run
    reads = [item for item in info.items if item.part == "read_output"]
    assert len(reads) == flow.MAX_READ_SEGMENTS == 25
    assert info.unread == (flow.SegmentRange("many.log", 1, 15, 5),)


# --- 読む区切りの上限（25）と終了コード 4 ---


def test_more_than_25_segments_reads_the_last_25_and_exits_4(tmp_path: Path):
    log = write_log(tmp_path / "many.log", 30)
    outcome, client, _ = run(tmp_path, log)
    assert outcome.exit_code == 4 and outcome.reason == "incomplete" and outcome.report is not None
    assert len(client.prompts) == 1 + 25 + 1 and outcome.calls == 27
    commands = [blocks_of(p)["コマンド"] for p in client.prompts[1:-1]]
    assert commands[0] == "echo step6" and commands[-1] == "echo step30"  # 末尾側を優先
    note = next(text for text in outcome.report.unknowns if "読まなかった区切り" in text)
    assert "5 個" in note and "many.log 1〜15行目" in note  # 行の範囲（ファイルごと）
    assert read_records(tmp_path)[0]["segments"] == {"total": 30, "read": 25, "unread": 5}
    assert read_records(tmp_path)[-1]["stop_reason"] == "incomplete"


def test_unread_segments_are_listed_per_file(tmp_path: Path):
    first = write_log(tmp_path / "a.log", 20)
    second = write_log(tmp_path / "b.log", 10)
    outcome, _, _ = run(tmp_path, first, second)
    assert outcome.exit_code == 4
    note = next(text for text in outcome.report.unknowns if "読まなかった区切り" in text)
    assert "a.log 1〜15行目" in note and "b.log" not in note  # 先頭の5個は a.log の中だけ


def test_a_segment_that_fails_to_read_is_skipped_and_exits_4(tmp_path: Path):
    def respond(prompt: str) -> str:
        if part_of(prompt) == "read_output" and blocks_of(prompt)["コマンド"].startswith("ss -tlnp"):
            return "答えになっていない文"
        return brain(prompt)

    outcome, _, _ = run(tmp_path, respond=respond)
    assert outcome.exit_code == 4 and outcome.reason == "incomplete" and outcome.report is not None
    skipped = [text for text in outcome.report.unknowns if "読み取りに失敗したため飛ばしました" in text]
    assert len(skipped) == 1 and skipped[0].startswith(f"{LOG_1000.name} 1〜3行目")
    assert "ポート 8080 は LISTEN していない" not in [e.statement for e in outcome.report.evidence]
    assert outcome.report.made_by == "llm"


def test_a_fact_too_long_for_the_memo_is_left_out_and_exits_4(tmp_path: Path):
    def respond(prompt: str) -> str:
        if part_of(prompt) == "read_output" and blocks_of(prompt)["コマンド"].startswith("ss -tlnp"):
            return dump({"facts": [{"statement": "長い" * 5000, "evidence": "LISTEN"}], "unknowns": []})
        return brain(prompt)

    outcome, _, _ = run(tmp_path, respond=respond)
    assert outcome.exit_code == 4
    assert any("事実が長すぎて調査メモに入らなかった" in text for text in outcome.report.unknowns)
    assert all(len(item.statement) < 100 for item in outcome.report.evidence)


def test_when_the_memo_drops_old_facts_the_report_says_so(tmp_path: Path):
    def respond(prompt: str) -> str:
        if part_of(prompt) == "read_output":
            command = blocks_of(prompt)["コマンド"]
            return dump({"facts": [{"statement": f"{command}：" + "あ" * 1500, "evidence": "LISTEN"}], "unknowns": []})
        return brain(prompt)

    outcome, _, _ = run(tmp_path, respond=respond)
    assert outcome.report is not None
    assert any("古い事実" in text and "省いて" in text for text in outcome.report.unknowns)


# --- 上限（偽の関所） ---


def test_limit_without_a_human_gives_a_partial_report_made_by_code_and_exits_3(tmp_path: Path):
    outcome, client, _ = run(tmp_path, gateway=lambda g: LimitingGateway(g, {5: reasons.LIMIT_PER_MINUTE}))
    assert outcome.exit_code == 3 and outcome.reason == reasons.LIMIT_REACHED and outcome.report is not None
    report = outcome.report
    assert report.made_by == "code" and report.stopped_by_limit
    assert "上限で止めた" in report.conclusion and "1分あたり" in report.conclusion
    # 読めた分（4回目までに読んだ「tail」の区切り）の事実だけが残る
    assert [item.statement for item in report.evidence] == ["upstream の 192.0.2.20:8080 への接続が拒否されている"]
    assert [c.satisfied for c in report.criteria_results] == [False, False]
    assert report.next_steps == (flow.NEXT_STEP_RETRY,)
    unread = next(text for text in report.unknowns if "上限で止めたため、読めなかった区切りがあります" in text)
    assert "（4 個）" in unread  # 7個のうち、上限で止めた区切りから後ろの4個
    # 報告の作成は呼んでいない（関所が断るので LLM では作れない）。呼べたのは、依頼の整理と区切り3つ
    assert len(client.prompts) == 4 and outcome.limit is not None
    records = read_records(tmp_path)
    assert [r["type"] for r in records][-2:] == ["report_issued", "task_finished"]
    assert records[-2]["made_by"] == "code" and records[-1]["exit_code"] == 3 and records[-1]["stop_reason"] == "limit"
    assert "human_asked" not in [r["type"] for r in records]


def test_the_conclusion_lists_the_facts_known_so_far(tmp_path: Path):
    outcome, _, _ = run(tmp_path, gateway=lambda g: LimitingGateway(g, {6: reasons.LIMIT_PER_HOUR}))
    assert outcome.exit_code == 3
    texts = [item.statement for item in outcome.report.evidence]
    assert len(texts) == 3 and all(text in outcome.report.conclusion for text in texts)
    assert "1時間あたり" in outcome.report.conclusion


def test_limit_before_the_intake_gives_a_report_with_no_conditions(tmp_path: Path):
    outcome, client, _ = run(tmp_path, gateway=lambda g: LimitingGateway(g, {1: reasons.LIMIT_PER_DAY}))
    assert outcome.exit_code == 3 and outcome.report.made_by == "code" and client.prompts == []
    assert outcome.report.criteria_results == () and outcome.report.evidence == ()
    assert "ここまでに分かった事実はありません" in outcome.report.conclusion
    assert any("依頼の整理の前に上限に来た" in text for text in outcome.report.unknowns)


def test_limit_before_the_report_keeps_all_the_facts(tmp_path: Path):
    outcome, client, _ = run(tmp_path, gateway=lambda g: LimitingGateway(g, {9: reasons.LIMIT_PER_TASK}))
    assert outcome.exit_code == 3 and outcome.report.made_by == "code" and outcome.report.stopped_by_limit
    assert len(client.prompts) == 8 and len(outcome.report.evidence) == 5
    assert [c.id for c in outcome.report.criteria_results] == ["C1", "C2"]


def test_a_limit_beats_exit_4(tmp_path: Path):
    log = write_log(tmp_path / "many.log", 30)
    outcome, _, _ = run(tmp_path, log, gateway=lambda g: LimitingGateway(g, {6: reasons.LIMIT_PER_MINUTE}))
    assert outcome.exit_code == 3
    unknowns = "\n".join(outcome.report.unknowns)
    assert "読まなかった区切り" in unknowns and "上限で止めた" in unknowns


def test_limit_during_a_repair_is_not_waited_for_even_with_a_human(tmp_path: Path):
    human = FakeHuman(True)
    outcome, _, _ = run(
        tmp_path,
        human=human,
        gateway=lambda g: LimitingGateway(g, {3: reasons.LIMIT_PER_MINUTE}, during_repair=True),
    )
    assert outcome.exit_code == 3
    assert [q.can_wait for q in human.questions] == [False]  # 1回目は送ってあり、呼び直すと二重に送るため


def test_human_continues_after_a_minute_limit_waits_and_finishes_with_0(tmp_path: Path):
    clock = Clock()
    human = FakeHuman(True)
    outcome, client, _ = run(
        tmp_path,
        human=human,
        clock=clock,
        gateway=lambda g: LimitingGateway(g, {3: reasons.LIMIT_PER_MINUTE, 4: reasons.LIMIT_PER_MINUTE}),
    )
    assert outcome.exit_code == 0 and outcome.report.made_by == "llm" and not outcome.report.stopped_by_limit
    assert outcome.limit is None
    # 1分の上限は5秒ごとに呼び直す。2回目の呼び直しで空いた＝10秒待った
    assert len(human.questions) == 1 and human.questions[0].can_wait and human.questions[0].max_wait_seconds == 60
    assert human.notices == [60, 59, 58, 57, 56, 55, 54, 53, 52, 51]  # 1秒ごとに「最長であと N 秒」
    assert human.done == 1
    assert outcome.waited_seconds == 10
    assert len(client.prompts) == 9
    types = kinds(tmp_path)
    assert types.count("human_asked") == types.count("human_answered") == 1
    assert types.index("human_asked") + 1 == types.index("human_answered")
    asked = next(r for r in read_records(tmp_path) if r["type"] == "human_asked")
    assert (asked["limit"], asked["value"], asked["current"], asked["can_wait"]) == ("per_minute", 5, 5, True)
    answered = next(r for r in read_records(tmp_path) if r["type"] == "human_answered")
    assert answered["answer"] == "continue"
    assert read_records(tmp_path)[-1]["waited_seconds"] == 10


def test_hour_and_day_limits_are_polled_every_30_seconds(tmp_path: Path):
    for kind, window in ((reasons.LIMIT_PER_HOUR, 3600), (reasons.LIMIT_PER_DAY, 86400)):
        root = tmp_path / kind
        root.mkdir()
        clock = Clock()
        human = FakeHuman(True)
        outcome, _, _ = run(root, human=human, clock=clock, gateway=lambda g, kind=kind: LimitingGateway(g, {3: kind}))
        assert outcome.exit_code == 0 and outcome.waited_seconds == 30
        assert human.questions[0].max_wait_seconds == window
        assert len(human.notices) == 30 and human.notices[0] == window


def test_human_can_choose_to_stop_and_report(tmp_path: Path):
    human = FakeHuman(False)
    outcome, _, _ = run(tmp_path, human=human, gateway=lambda g: LimitingGateway(g, {4: reasons.LIMIT_PER_MINUTE}))
    assert outcome.exit_code == 3 and outcome.report.made_by == "code" and outcome.report.stopped_by_limit
    assert len(human.questions) == 1 and human.notices == []
    answered = next(r for r in read_records(tmp_path) if r["type"] == "human_answered")
    assert answered["answer"] == "stop"


@pytest.mark.parametrize("kind", [reasons.LIMIT_PER_TASK, reasons.LIMIT_MONTHLY_YEN])
def test_per_task_and_monthly_limits_cannot_be_waited_for(tmp_path: Path, kind: str):
    human = FakeHuman(True)  # 「続ける」と答えても、聞いた問いは待てない形で、やめて報告する
    outcome, _, _ = run(tmp_path, human=human, gateway=lambda g: LimitingGateway(g, {4: kind}))
    assert outcome.exit_code == 3
    assert [q.can_wait for q in human.questions] == [False] and human.notices == []
    assert next(r for r in read_records(tmp_path) if r["type"] == "human_asked")["can_wait"] is False
    assert next(r for r in read_records(tmp_path) if r["type"] == "human_answered")["answer"] == "stop"


def test_after_the_longest_wait_without_a_free_slot_the_human_is_asked_again(tmp_path: Path):
    human = FakeHuman(True, False)
    clock = Clock()
    script = {attempt: reasons.LIMIT_PER_MINUTE for attempt in range(3, 40)}
    outcome, _, _ = run(tmp_path, human=human, clock=clock, gateway=lambda g: LimitingGateway(g, script))
    assert outcome.exit_code == 3
    assert len(human.questions) == 2
    assert outcome.waited_seconds == 60  # 最長の60秒を待っても空かなかった
    assert human.notices[0] == 60 and human.notices[-1] == 1


def test_a_real_per_minute_limit_is_freed_by_waiting(tmp_path: Path):
    """本物の数え上げ（直前の1分に3回）で、時計を進めて待つと空き、最後まで通る。"""
    clock = Clock()
    client = FakeClient(brain)
    limits = Limits(per_minute=3, per_hour=1000, per_day=1000, per_task=1000, monthly_yen=1000)
    from commandpilot.llm.gateway.fake import write_fake_profiles

    write_fake_profiles(tmp_path / "llm-profiles.json")
    gateway = Gateway(
        profiles_file=tmp_path / "llm-profiles.json",
        data_dir=tmp_path / "data",
        settings=LlmUsageSettings(limits),
        clock=clock,
        environ={},
        client_factory=lambda profile, wire, custom, api_key, environ: client,
    )
    human = FakeHuman(True)
    locations = Locations(tmp_path, tmp_path / "config.toml", tmp_path / "data")
    outcome = run_investigate(
        request(LOG_1000, LOG_0930), locations=locations, environ={}, human=human, gateway=gateway, clock=clock, sleep=clock.sleep
    )
    assert outcome.exit_code == 0 and len(client.prompts) == 9
    assert human.questions and all(q.limit == reasons.LIMIT_PER_MINUTE for q in human.questions)
    assert 60 <= outcome.waited_seconds <= 3 * 65
    assert human.notices[0] == 60


def test_the_human_waiting_time_is_not_counted_as_waiting(tmp_path: Path):
    """人の答えを待つ間は時計が進んでも、待った秒数に入れない（上限にも数えない）。"""
    clock = Clock()

    class SlowHuman(FakeHuman):
        def ask_limit(self, question):
            clock.now += 3600  # 人が考えている間に1時間たつ
            return super().ask_limit(question)

    human = SlowHuman(True)
    outcome, _, _ = run(tmp_path, human=human, clock=clock, gateway=lambda g: LimitingGateway(g, {3: reasons.LIMIT_PER_MINUTE}))
    assert outcome.exit_code == 0 and outcome.waited_seconds == 5


# --- 報告の作成が失敗したとき（3） ---


def test_a_report_that_does_not_fit_is_made_by_code_and_exits_3(tmp_path: Path):
    def respond(prompt: str) -> str:
        return "答えになっていない文" if part_of(prompt) == "report" else brain(prompt)

    outcome, _, _ = run(tmp_path, respond=respond)
    assert outcome.exit_code == 3 and outcome.reason == flow.REASON_REPORT_FAILED
    report = outcome.report
    assert report.made_by == "code" and not report.stopped_by_limit
    assert "報告の作成に失敗したため" in report.conclusion
    assert len(report.evidence) == 5 and [c.satisfied for c in report.criteria_results] == [False, False]
    assert report.next_steps == (flow.NEXT_STEP_RETRY,)
    assert read_records(tmp_path)[-1]["stop_reason"] == "report_failed"


def test_a_report_with_a_number_not_in_the_list_is_made_by_code_and_exits_3(tmp_path: Path):
    def respond(prompt: str) -> str:
        if part_of(prompt) == "report":
            return dump({**report_answer(prompt), "fact_numbers": [99]})
        return brain(prompt)

    outcome, _, _ = run(tmp_path, respond=respond)
    assert outcome.exit_code == 3 and outcome.report.made_by == "code"


def test_a_report_that_cannot_be_sent_is_made_by_code_and_exits_3(tmp_path: Path):
    outcome, _, _ = run(tmp_path, gateway=lambda g: LimitingGateway(g, {9: NotSent(reasons.TOO_LONG)}))
    assert outcome.exit_code == 3 and outcome.reason == flow.REASON_REPORT_FAILED and outcome.report.made_by == "code"


# --- 続けられない失敗（1） ---


@pytest.mark.parametrize("attempt", [1, 3, 9])  # 依頼の整理・区切りの読み取り・報告の作成
@pytest.mark.parametrize(
    "result",
    [NotSent(reasons.KEY_MISSING), NotSent(reasons.SETTLEMENT_PENDING), NotSent(reasons.USAGE_FILE_BROKEN), Failed(reasons.API_ERROR, status_code=500)],
)
def test_environment_failures_stop_at_once_with_exit_1(tmp_path: Path, attempt: int, result):
    outcome, _, _ = run(tmp_path, gateway=lambda g: LimitingGateway(g, {attempt: result}))
    assert outcome.exit_code == 1 and outcome.report is None and outcome.reason == result.reason
    assert read_records(tmp_path)[-1]["type"] == "task_finished"


def test_a_segment_that_cannot_be_sent_is_skipped(tmp_path: Path):
    outcome, _, _ = run(tmp_path, gateway=lambda g: LimitingGateway(g, {3: NotSent(reasons.SECRET_REMAINS)}))
    assert outcome.exit_code == 4
    assert any("伏せ字の後にも秘密が残るので送れなかった" in text for text in outcome.report.unknowns)


def test_exit_3_beats_exit_4(tmp_path: Path):
    def respond(prompt: str) -> str:
        if part_of(prompt) == "report":
            return "答えになっていない文"
        if blocks_of(prompt).get("コマンド", "").startswith("ss -tlnp"):
            return "答えになっていない文"
        return brain(prompt)

    outcome, _, _ = run(tmp_path, respond=respond)
    assert outcome.exit_code == 3 and any("飛ばしました" in text for text in outcome.report.unknowns)


# --- 報告を出さずに終わる（1） ---


def test_an_unusable_intake_answer_exits_1_without_a_report(tmp_path: Path):
    def respond(prompt: str) -> str:
        return "答えになっていない文" if part_of(prompt) == "intake" else brain(prompt)

    outcome, client, _ = run(tmp_path, respond=respond)
    assert outcome.exit_code == 1 and outcome.reason == flow.REASON_INTAKE_FAILED and outcome.report is None
    assert all(part_of(p) == "intake" for p in client.prompts)  # 区切りの読み取りには進まない


def test_a_change_kind_from_the_intake_is_unusable_for_logs(tmp_path: Path):
    def respond(prompt: str) -> str:
        if part_of(prompt) == "intake":
            return dump({**json.loads(brain(prompt)), "kind": "change"})
        return brain(prompt)

    outcome, _, _ = run(tmp_path, respond=respond)
    assert outcome.exit_code == 1 and outcome.reason == flow.REASON_INTAKE_FAILED


def test_a_connection_error_exits_1_at_once(tmp_path: Path):
    def respond(prompt: str) -> str:
        raise LLMConnectionError("つながらない")

    outcome, client, _ = run(tmp_path, respond=respond)
    assert outcome.exit_code == 1 and outcome.reason == reasons.CONNECTION_ERROR and outcome.report is None
    assert len(client.prompts) == 1


def test_a_connection_error_in_the_middle_stops_without_a_report(tmp_path: Path):
    calls = []

    def respond(prompt: str) -> str:
        calls.append(prompt)
        if len(calls) == 4:
            raise LLMConnectionError("つながらない")
        return brain(prompt)

    outcome, _, _ = run(tmp_path, respond=respond)
    assert outcome.exit_code == 1 and outcome.report is None and len(calls) == 4
    types = kinds(tmp_path)
    assert "report_issued" not in types and types[-1] == "task_finished"


def test_when_every_segment_fails_to_read_it_exits_1(tmp_path: Path):
    def respond(prompt: str) -> str:
        return "答えになっていない文" if part_of(prompt) == "read_output" else brain(prompt)

    outcome, _, _ = run(tmp_path, respond=respond)
    assert outcome.exit_code == 1 and outcome.reason == flow.REASON_NO_SEGMENT_READ and outcome.report is None


def test_an_unwritable_task_record_exits_1(tmp_path: Path):
    built, client, locations = make_gateway(tmp_path)
    (tmp_path / "data").write_text("ファイルがフォルダの場所にある", encoding="utf-8")
    outcome = run_investigate(request(LOG_0930), locations=locations, environ={}, gateway=built)
    assert outcome.exit_code == 1 and outcome.reason == flow.REASON_TASK_RECORD and outcome.report is None
    assert client.prompts == []


# --- Ctrl+C ---


def test_ctrl_c_writes_task_finished_as_interrupted_and_reraises(tmp_path: Path):
    calls = []

    def respond(prompt: str) -> str:
        calls.append(prompt)
        if len(calls) == 3:
            raise KeyboardInterrupt
        return brain(prompt)

    with pytest.raises(KeyboardInterrupt):
        run(tmp_path, respond=respond)
    records = read_records(tmp_path)
    assert records[-1]["type"] == "task_finished"
    assert (records[-1]["exit_code"], records[-1]["stop_reason"]) == (130, "interrupted")


def test_no_human_is_the_default_and_never_asks(tmp_path: Path):
    outcome, _, _ = run(tmp_path, human=NoHuman(), gateway=lambda g: LimitingGateway(g, {2: reasons.LIMIT_PER_MINUTE}))
    assert outcome.exit_code == 3 and "human_asked" not in kinds(tmp_path)


# --- REQ-29：流し読み・大きすぎる区切り・止める合図・進み具合・作業の情報 ---

SECRET_LINE_FOR_CONTEXT = f"enable secret 5 {SECRET_VALUE}"


def run_with(tmp_path: Path, *logs: Path, respond=brain, **extra):
    """run_investigate を、REQ-29 で足した引数（should_stop・progress）つきで呼ぶ。"""
    clock = Clock()
    built, client, locations = make_gateway(tmp_path, respond, clock=clock)
    more = {key: extra.pop(key) for key in ("context_text", "context_name") if key in extra}
    outcome = run_investigate(
        request(*logs, **more),
        locations=locations,
        environ={},
        gateway=built,
        clock=clock,
        sleep=clock.sleep,
        **extra,
    )
    return outcome, client, locations


def write_oversized_log(path: Path, *, with_others: bool = True) -> Path:
    """1つのコマンドの出力が 100 万文字を超えるログ（行は短い。区切りは1つ大きすぎる）。"""
    lines = ["user@web01:~$ show tech-support"]
    lines += [f"output line {n:06d} padding padding padding padding" for n in range(22_000)]  # 約 110 万文字
    if with_others:
        lines += ["user@web01:~$ echo step1", "step1 line1 192.0.2.1", "user@web01:~$ echo step2", "step2 line1 192.0.2.2"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_an_oversized_segment_is_not_sent_and_the_exit_code_is_4(tmp_path: Path):
    log = write_oversized_log(tmp_path / "tech.log")
    outcome, client, _ = run_with(tmp_path, log)
    assert outcome.exit_code == 4 and outcome.reason == "incomplete" and outcome.report is not None
    assert len(client.prompts) == 1 + 2 + 1  # 依頼の整理＋読める区切り2個＋報告。大きすぎる区切りは送らない
    assert all("output line 000100" not in prompt for prompt in client.prompts)
    note = next(text for text in outcome.report.unknowns if "大きすぎて" in text)
    assert "100万文字を超えて" in note and "（1 個）" in note and "tech.log 1〜22001行目" in note
    received = read_records(tmp_path)[0]
    assert received["segments"] == {"total": 3, "read": 2, "unread": 0, "oversized": 1}


def test_only_oversized_segments_is_2_and_sends_nothing(tmp_path: Path):
    log = write_oversized_log(tmp_path / "tech.log", with_others=False)
    outcome, client, _ = run_with(tmp_path, log)
    assert outcome.exit_code == 2 and outcome.reason == flow.REASON_SEGMENTS_TOO_LARGE and outcome.report is None
    assert "区切りがすべて大きすぎて読めません" in (outcome.detail or "")
    assert client.prompts == []
    assert not (tmp_path / "data" / "tasks").exists()  # 受け付けなかったので、作業記録も作らない


def test_dry_run_lists_the_oversized_segments(tmp_path: Path):
    log = write_oversized_log(tmp_path / "tech.log")
    built, client, locations = make_gateway(tmp_path, brain)
    outcome = run_investigate(
        request(log, dry_run=True, profile_id=None, confirm=False), locations=locations, environ={}, gateway=built
    )
    assert outcome.exit_code == 0
    assert outcome.dry_run.oversized == (flow.SegmentRange("tech.log", 1, 22001, 1),)
    assert [item.part for item in outcome.dry_run.items].count("read_output") == 2
    assert client.prompts == []


def test_a_stop_signal_stops_before_the_next_call_and_writes_interrupted(tmp_path: Path):
    calls = []

    def respond(prompt: str) -> str:
        calls.append(prompt)
        return brain(prompt)

    outcome, client, _ = run_with(tmp_path, respond=respond, should_stop=lambda: len(calls) >= 3)
    assert outcome.exit_code == 130 and outcome.reason == "interrupted" and outcome.report is None
    assert len(client.prompts) == 3  # 3回目の呼び出しが終わったところで止まる
    last = read_records(tmp_path)[-1]
    assert last["type"] == "task_finished" and (last["exit_code"], last["stop_reason"]) == (130, "interrupted")


def test_a_stop_signal_during_the_scan_leaves_without_a_record(tmp_path: Path):
    outcome, client, _ = run_with(tmp_path, should_stop=lambda: True)
    assert outcome.exit_code == 130 and outcome.reason == "interrupted"
    assert client.prompts == []


def test_progress_is_called_once_per_segment(tmp_path: Path):
    seen: list[tuple[int, int]] = []
    outcome, _, _ = run_with(tmp_path, progress=lambda done, total: seen.append((done, total)))
    assert outcome.exit_code == 0
    assert seen == [(n, 7) for n in range(1, 8)]


def test_the_context_goes_into_the_user_text_data_block_and_is_masked(tmp_path: Path):
    context = f"NG の項目：ログイン不可\n{INJECTION}\n{SECRET_LINE_FOR_CONTEXT}"
    outcome, client, _ = run_with(tmp_path, context_text=context, context_name="context.json")
    assert outcome.exit_code == 0
    intake = blocks_of(client.prompts[0])["利用者の文"]
    assert ASK in intake and "作業の情報（context.json）：" in intake and "ログイン不可" in intake
    assert INJECTION in intake  # 信用しないデータとして、区切りの中にだけ入る
    assert INJECTION not in client.prompts[0].split("<device_output")[0]
    assert SECRET_VALUE not in client.prompts[0]  # 関所が伏せ字を当てる
    text = "".join(path.read_text(encoding="utf-8") for path in (tmp_path / "data" / "tasks").glob("T*.jsonl"))
    assert SECRET_VALUE not in text  # 作業記録のどの行にも、秘密は残らない
    assert "ログイン不可" not in json.dumps(read_records(tmp_path)[0], ensure_ascii=False)  # この流れが書く記録には、中身を書かない
    assert read_records(tmp_path)[0]["context"] == {"name": "context.json", "chars": len(context)}


def test_evidence_carries_the_given_path(tmp_path: Path):
    outcome, _, _ = run_with(tmp_path)
    assert outcome.report.evidence
    assert {item.path for item in outcome.report.evidence} <= {str(LOG_0930), str(LOG_1000)}
    assert all(Path(item.path).name == item.file for item in outcome.report.evidence)
