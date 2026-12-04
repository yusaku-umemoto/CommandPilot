"""ログだけの調査（REQ-09）のレビューの指摘の回帰テスト：秘密ファイルの出力を送らない・整形の前に伏せ字を当てる・不明点の引き継ぎ。

偽の LLM・偽の関所・架空のログだけを使う。値はすべて架空。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.cli import render_logs
from commandpilot.flows import logs_investigate as flow
from commandpilot.llm.gateway import reasons
from commandpilot.tools.secret_files import reads_secret_file
from tests.flows.helpers import (
    LOG_0930,
    QUOTE_REFUSED,
    LimitingGateway,
    blocks_of,
    brain,
    dump,
    part_of,
    read_records,
)
from tests.flows.test_logs_investigate import run

ENV_VALUE = "ENV_SYNTHETIC_VALUE_123"
INTAKE_VALUE = "INTAKE_SYNTHETIC_VALUE_123"
FALLBACK_VALUE = "FALLBACK_SYNTHETIC_VALUE_123"


def record_text(root: Path) -> str:
    return next((root / "data" / "tasks").glob("T*.jsonl")).read_text(encoding="utf-8")


# --- 秘密ファイルを読むコマンドの出力は LLM に渡さない（ADR-0017 決定6） ---


@pytest.mark.parametrize(
    "command",
    [
        "cat /etc/app/.env",
        "cat /etc/shadow",
        "less ~/.ssh/id_rsa",
        "cat server.key",
        "tail -n 3 /tmp/x.pem",
        "cat ~/.aws/credentials",
        "cat ~/.netrc",
        "cat ~/.pgpass",
        "grep DB '/srv/app/.env'",
        "cat .env.production | head",
        "cat --file=/etc/gshadow",
        # 引用符・パスの別表記
        'cat /etc/app/.e"nv"',
        "cat /etc/app/.e'n'v",
        "cat /etc/app/.e\\nv",
        'cat "/etc/app/.env"',
        "cat /etc/./shadow",
        "cat /etc//shadow",
        "cat /etc/app/../shadow",
        'cat /etc/sha"dow"',
        "cat /etc/app/.e\"nv",  # 引用符が閉じていない
        "cat<.env",
        "echo $(cat /etc/app/.env)",
        "cat ~/./.ssh//id_ed25519",
    ],
)
def test_reads_secret_file_matches_the_adr_list(command: str):
    assert reads_secret_file(command)


@pytest.mark.parametrize(
    "command",
    [
        "cat /etc/os-release",
        "cat ~/.ssh/id_rsa.pub",
        "cat /etc/passwd",
        "ls -la .envrc",
        "cat shadow",
        "systemctl status nginx",
        "cat /etc/app/shadow",
    ],
)
def test_reads_secret_file_leaves_other_commands(command: str):
    assert not reads_secret_file(command)


def secret_file_log(path: Path, command: str = "cat /etc/app/.env") -> Path:
    path.write_text(
        f"user@web01:~$ {command}\nDB_DSN={ENV_VALUE}\nuser@web01:~$ echo done\ndone 192.0.2.1\n", encoding="utf-8"
    )
    return path


def test_the_output_of_a_secret_file_read_is_not_sent_to_the_llm(tmp_path: Path):
    log = secret_file_log(tmp_path / "env.log")
    outcome, client, _ = run(tmp_path, log)
    assert outcome.exit_code == 4 and outcome.report is not None
    assert all(ENV_VALUE not in prompt for prompt in client.prompts)
    assert len(client.prompts) == 3  # 依頼の整理・「echo done」の読み取り・報告。秘密ファイルの区切りは呼ばない
    assert blocks_of(client.prompts[1])["コマンド"] == "echo done"
    note = next(text for text in outcome.report.unknowns if "秘密ファイルを読むコマンドの出力" in text)
    assert "env.log 1〜2行目" in note
    assert read_records(tmp_path)[0]["excluded_segments"] == 1
    assert ENV_VALUE not in record_text(tmp_path)


def test_the_dry_run_leaves_out_the_secret_file_output_too(tmp_path: Path):
    log = secret_file_log(tmp_path / "env.log")
    outcome, client, _ = run(tmp_path, log, dry_run=True, profile_id=None, confirm=False)
    assert outcome.exit_code == 0 and client.prompts == []
    assert all(ENV_VALUE not in item.prompt for item in outcome.dry_run.items)
    assert [item.title for item in outcome.dry_run.items] == ["依頼の整理", "出力の読み取り", "報告の作成"]
    assert outcome.dry_run.excluded == (flow.SegmentRange("env.log", 1, 2),)
    text = render_logs.render_human(outcome) + render_logs.render_json(outcome)
    assert ENV_VALUE not in text and "env.log 1〜2行目" in text


# --- 値は整形する前に伏せ字を当てる ---


def test_intake_values_are_masked_before_they_are_formatted_into_the_question(tmp_path: Path):
    def respond(prompt: str) -> str:
        if part_of(prompt) == "intake":
            return dump(
                {
                    "purpose": f"API_KEY={INTAKE_VALUE}",
                    "conditions": [f"Authorization: Bearer {INTAKE_VALUE}", "原因が分かる"],
                    "kind": "investigate",
                }
            )
        return brain(prompt)

    outcome, client, _ = run(tmp_path, respond=respond)
    assert outcome.exit_code == 0
    later = [p for p in client.prompts if part_of(p) in ("read_output", "report")]
    assert later and all(INTAKE_VALUE not in p for p in later)
    assert "原因が分かる" in blocks_of(later[0])["知りたいこと"]


def fact_with_secret(prompt: str) -> str:
    if part_of(prompt) == "read_output" and blocks_of(prompt)["コマンド"].startswith("tail -n 3"):
        return dump({"facts": [{"statement": f"API_KEY={FALLBACK_VALUE}", "evidence": QUOTE_REFUSED}], "unknowns": []})
    return brain(prompt)


@pytest.mark.parametrize("how", ["limit", "report_failed"])
def test_a_report_made_by_code_masks_each_fact_before_joining(tmp_path: Path, how: str):
    if how == "limit":
        outcome, _, _ = run(
            tmp_path, respond=fact_with_secret, gateway=lambda g: LimitingGateway(g, {9: reasons.LIMIT_PER_TASK})
        )
    else:

        def respond(prompt: str) -> str:
            return "答えになっていない文" if part_of(prompt) == "report" else fact_with_secret(prompt)

        outcome, _, _ = run(tmp_path, respond=respond)
    assert outcome.exit_code == 3 and outcome.report.made_by == "code"
    assert FALLBACK_VALUE not in outcome.report.conclusion
    assert all(FALLBACK_VALUE not in item.statement for item in outcome.report.evidence)
    rendered = render_logs.render_human(outcome) + render_logs.render_json(outcome)
    assert FALLBACK_VALUE not in rendered
    # 作業記録の全行（応答の全文を書く part_answered も含む）に残らない
    assert FALLBACK_VALUE not in record_text(tmp_path)
    assert all(FALLBACK_VALUE not in str(record) for record in read_records(tmp_path))


def test_the_answers_in_the_task_record_have_json_values_masked_one_by_one(tmp_path: Path):
    """応答が JSON のとき、文字の値の中ほどの秘密も、part_answered の応答に残さない（全文に当てるだけでは残る）。"""
    outcome, _, _ = run(tmp_path, respond=fact_with_secret)
    assert outcome.exit_code == 0
    answered = [r for r in read_records(tmp_path) if r["type"] == "part_answered"]
    assert len(answered) == 9
    assert all(FALLBACK_VALUE not in (r["response"] or "") for r in answered)
    assert any("API_KEY=<secret" in (r["response"] or "") for r in answered)  # 値だけが伏せられ、ほかは読める


def test_mask_response_keeps_plain_text_and_unchanged_json_as_they_are():
    from commandpilot.llm.gateway.gateway import mask_response

    assert mask_response("OK-FROM-FAKE-SERVER", ()) == "OK-FROM-FAKE-SERVER"
    original = '{"status": "ok",  "count": 3}'
    assert mask_response(original, ()) == original  # 変わらない JSON は書式も変えない
    fenced = f'```json\n{{"facts": ["API_KEY={FALLBACK_VALUE}"]}}\n```'
    assert FALLBACK_VALUE not in mask_response(fenced, ())
    assert FALLBACK_VALUE not in mask_response(f'[{{"a": {{"b": "API_KEY={FALLBACK_VALUE}"}}}}]', ())
    assert "日本語" in mask_response(f'{{"x": "日本語", "y": "API_KEY={FALLBACK_VALUE}"}}', ())  # 日本語は読める形のまま


# --- 読み取りで分かった不明点を最終報告へ引き継ぐ ---


def unknowns_answer(prompt: str) -> str:
    if part_of(prompt) == "read_output":
        command = blocks_of(prompt)["コマンド"]
        if command.startswith("tail -n 3"):
            return dump({"facts": [], "unknowns": ["固有の不明点XYZ"]})
        if command.startswith("ss -tlnp"):  # 21件を返す：部品が20件で切り、省いた知らせを足す
            return dump({"facts": [{"statement": f"事実{n}", "evidence": "LISTEN"} for n in range(21)], "unknowns": []})
    return brain(prompt)


def test_unknowns_from_the_reading_reach_the_final_report(tmp_path: Path):
    outcome, _, _ = run(tmp_path, respond=unknowns_answer)
    assert outcome.exit_code == 0
    texts = "\n".join(outcome.report.unknowns)
    assert f"{LOG_0930.name} 5〜8行目：固有の不明点XYZ" in texts
    assert "事実が20件を超えたため残りを省いた" in texts


def test_unknowns_from_the_reading_reach_a_report_stopped_by_the_limit(tmp_path: Path):
    outcome, _, _ = run(
        tmp_path, respond=unknowns_answer, gateway=lambda g: LimitingGateway(g, {9: reasons.LIMIT_PER_TASK})
    )
    assert outcome.exit_code == 3
    texts = "\n".join(outcome.report.unknowns)
    assert "固有の不明点XYZ" in texts and "事実が20件を超えたため残りを省いた" in texts
