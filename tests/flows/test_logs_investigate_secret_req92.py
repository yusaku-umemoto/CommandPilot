"""ログの調査（flows/logs_investigate.py）で、秘密のファイルを読むコマンドの出力を LLM に渡さない（REQ-92）。

- ``linux.yaml`` の ``secret_file`` の paths と commands の**全部**（一覧から自動で作る）と、利用者が足したルールの区切りが除かれる
- 今の仮の判定（``tools/secret_files.py``）で止まっていたものは、これからも止まる
- 壊れた利用者のルールは警告にして続ける（組み込みは効いたまま）。分類が例外になったコマンドは渡さない。組み込みの一覧が読めなければ終了コード 2
- 偽の LLM・架空のログだけ。値はすべて架空
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from commandpilot.flows import log_secrets
from commandpilot.flows import logs_investigate as flow
from commandpilot.flows.log_secrets import load_judge
from commandpilot.safety.classify import Mark, classify, load_rules
from commandpilot.safety.classify.loader import RULES_DIR
from commandpilot.tools.secret_files import reads_secret_file
from tests.flows.helpers import make_gateway
from tests.flows.test_logs_investigate import run

PROMPT = "user@web01:~$ "
MARKER = "HIDDEN-OUTPUT"  # 秘密のコマンドの出力に入れる、LLM に渡ってはいけない印（架空）

# check の項目は、対応表で例にする（表に無い項目があれば、下の試験が落ちる＝一覧が増えたら気づける）
CHECK_EXAMPLES = {
    "kubectl_get_shows_secret_data": "kubectl get secret db-credentials -o yaml",
    # 2026-12-09 のバグ調査の直しで足した
    "names_raw_device": "head -c 512 /dev/sda",
    "ps_shows_environment": "ps eww",
}


def _secret_section() -> dict[str, Any]:
    data = yaml.safe_load((RULES_DIR / "linux.yaml").read_text(encoding="utf-8"))
    return _find_secret(data)


def _find_secret(node: Any) -> dict[str, Any]:
    if isinstance(node, dict):
        if "secret_file" in node and isinstance(node["secret_file"], dict):
            return node["secret_file"]
        for value in node.values():
            found = _find_secret(value)
            if found:
                return found
    return {}


def _path_example(pattern: str) -> str:
    """paths の1項目から、その形に当たる架空のファイルを作る（* は架空の名前に置き換える）。"""
    return pattern.replace("*", "sample")


def _command_examples(entry: dict[str, Any]) -> list[str]:
    check = entry.get("check")
    if check is not None:
        assert check in CHECK_EXAMPLES, f"secret_file の commands に、試験の対応表に無い check がある：{check}（CHECK_EXAMPLES に例を足してください）"
        return [CHECK_EXAMPLES[check]]
    command = entry["command"]
    name = command[0] if isinstance(command, list) else command
    subcommands = str(entry["subcommand"]).split("|") if "subcommand" in entry else [""]  # 言い換え（shadow|gshadow）は全部を例にする
    options = " ".join(str(option).replace("*", "") for option in entry.get("with_any", [])[:1])
    return [" ".join(part for part in (name, sub, options, "sample") if part) for sub in subcommands]


def secret_examples() -> list[str]:
    section = _secret_section()
    assert section["paths"] and section["commands"], "linux.yaml の secret_file が読めない"
    examples = [f"cat {_path_example(path)}" for path in section["paths"]]
    for entry in section["commands"]:
        examples.extend(_command_examples(entry))
    return examples


def test_the_examples_cover_every_path_and_command_of_the_secret_file_list():
    section = _secret_section()
    examples = secret_examples()
    assert len(examples) >= len(section["paths"]) + len(section["commands"]) >= 20
    assert len(set(examples)) == len(examples)


def test_every_example_is_marked_secret_by_the_real_classification():
    rules = load_rules("linux")
    for example in secret_examples():
        assert classify(example, rules=rules).has(Mark.SECRET_FILE), example


@pytest.mark.parametrize("example", secret_examples())
def test_the_judge_withholds_every_example_of_the_secret_file_list(example):
    assert load_judge(None).withholds(example), example


def _write_log(path: Path, commands: list[str]) -> Path:
    lines: list[str] = []
    for number, command in enumerate(commands, start=1):
        lines.append(f"{PROMPT}{command}")
        lines.append(f"{MARKER}-{number} line")
    lines.append(f"{PROMPT}echo ok")
    lines.append("ok-output")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _chunks(items: list[str], size: int) -> list[list[str]]:
    return [items[start : start + size] for start in range(0, len(items), size)]


@pytest.mark.parametrize("dry", [True, False])
def test_every_secret_file_command_is_excluded_in_both_dry_run_and_sending(tmp_path: Path, dry: bool):
    examples = secret_examples()
    for number, chunk in enumerate(_chunks(examples, 20)):
        folder = tmp_path / f"run{number}"
        folder.mkdir()
        log = _write_log(folder / "app.log", chunk)
        more = {"dry_run": True, "profile_id": None, "confirm": False} if dry else {}
        outcome, client, _ = run(folder, log, **more)
        assert outcome.exit_code in (0, 4), (outcome.exit_code, outcome.reason, outcome.detail)
        if dry:
            assert len(outcome.dry_run.excluded) >= 1
            sent = "\n".join(item.prompt for item in outcome.dry_run.items)
        else:
            sent = "\n".join(client.prompts)
        assert MARKER not in sent, chunk  # どの秘密のコマンドの出力も、LLM へ送る中身に入らない
        assert "ok-output" in sent  # ふつうのコマンドの出力は渡る
        if dry:
            assert len(outcome.dry_run.excluded) == len(chunk)  # 除いた数が、秘密のコマンドの数と合う


def test_the_old_provisional_judgement_still_stops_what_it_stopped(tmp_path: Path):
    old = ["cat /etc/shadow", "cat ~/.ssh/id_rsa", "cat .e\"nv\"", "less /etc/./shadow", "cp /etc//shadow /tmp/x", "grep root --file=/etc/shadow", "cat ./prod/server.key"]
    assert all(reads_secret_file(command) for command in old)
    folder = tmp_path / "old"
    folder.mkdir()
    log = _write_log(folder / "app.log", old)
    outcome, client, _ = run(folder, log)
    assert MARKER not in "\n".join(client.prompts)
    folder2 = tmp_path / "old2"
    folder2.mkdir()
    outcome, _, _ = run(folder2, log, dry_run=True, profile_id=None, confirm=False)
    assert MARKER not in "\n".join(item.prompt for item in outcome.dry_run.items)


def test_a_command_the_old_judgement_misses_but_the_list_catches_is_excluded(tmp_path: Path):
    # 仮の判定の一覧には無い（linux.yaml の secret_file にはある）。ssh_host_*_key は 2026-12-09 のバグ調査の直しで仮の判定にも足したので、別の例にした
    command = "cat /etc/NetworkManager/system-connections/home.nmconnection"
    assert not reads_secret_file(command)
    folder = tmp_path / "new"
    folder.mkdir()
    log = _write_log(folder / "app.log", [command])
    outcome, client, _ = run(folder, log)
    assert MARKER not in "\n".join(client.prompts)


def _user_rule(folder: Path, name: str, text: str) -> None:
    directory = folder / "user-rules"
    directory.mkdir(exist_ok=True)
    (directory / name).write_text(text, encoding="utf-8")


def test_a_rule_added_by_the_user_is_applied(tmp_path: Path):
    _user_rule(
        tmp_path,
        "linux.yaml",
        "version: 1\nmarks:\n  secret_file:\n    paths:\n      - /srv/app/vault.dat\n      - \"*.corp-secret\"\n",
    )
    log = _write_log(tmp_path / "app.log", ["cat /srv/app/vault.dat", "less team.corp-secret", "df -h"])
    outcome, client, _ = run(tmp_path, log)
    sent = "\n".join(client.prompts)
    assert f"{MARKER}-1" not in sent and f"{MARKER}-2" not in sent
    assert f"{MARKER}-3" in sent  # ふつうのコマンドは渡る
    assert outcome.warnings == () or all("利用者のルール" not in text for text in outcome.warnings)


def test_a_broken_user_rule_file_is_a_warning_and_the_built_in_list_still_works(tmp_path: Path):
    _user_rule(tmp_path, "linux.yaml", "version: 1\nmarks: [this is not valid\n")
    log = _write_log(tmp_path / "app.log", ["cat /etc/shadow", "cat /etc/ssh/ssh_host_rsa_key", "df -h"])
    outcome, client, _ = run(tmp_path, log)
    assert outcome.exit_code in (0, 4)
    sent = "\n".join(client.prompts)
    assert f"{MARKER}-1" not in sent and f"{MARKER}-2" not in sent  # 組み込みは効いたまま
    assert any("利用者のルールを使っていません" in text for text in outcome.warnings)
    assert f"{MARKER}-3" in sent


def test_the_broken_user_rule_warning_is_also_shown_by_dry_run(tmp_path: Path):
    _user_rule(tmp_path, "common.yaml", "version: 1\nmarks: [broken\n")
    log = _write_log(tmp_path / "app.log", ["cat /etc/shadow", "df -h"])
    outcome, _, _ = run(tmp_path, log, dry_run=True, profile_id=None, confirm=False)
    assert outcome.exit_code == 0
    assert len([text for text in outcome.warnings if "利用者のルールを使っていません" in text]) == 1  # 機種ごとに重ねない
    assert len(outcome.dry_run.excluded) == 1


def test_a_command_that_cannot_be_classified_is_not_handed_over(tmp_path: Path, monkeypatch):
    def broken_classify(*_args, **_kwargs):
        raise RuntimeError("分類の失敗（試験）")

    monkeypatch.setattr(log_secrets, "classify_batch", broken_classify)
    log = _write_log(tmp_path / "app.log", ["df -h", "uptime"])
    outcome, client, _ = run(tmp_path, log)
    sent = "\n".join(client.prompts)
    assert f"{MARKER}-1" not in sent and f"{MARKER}-2" not in sent
    assert "ok-output" not in sent  # 分類できないものは、ふつうのコマンドも渡さない（迷うときは渡さない側）


def test_a_built_in_list_that_cannot_be_read_is_exit_2_even_for_dry_run(tmp_path: Path, monkeypatch):
    def broken_load(*_args, **_kwargs):
        raise log_secrets.JudgeError("組み込みの一覧が壊れている（試験）")

    monkeypatch.setattr(flow, "load_judge", broken_load)
    log = _write_log(tmp_path / "app.log", ["df -h"])
    for more in ({}, {"dry_run": True, "profile_id": None, "confirm": False}):
        outcome, client, _ = run(tmp_path, log, **more)
        assert outcome.exit_code == 2 and outcome.reason == flow.REASON_RULES
        assert client.prompts == []


def test_a_chunk_without_a_command_is_handled_as_before(tmp_path: Path):
    log = tmp_path / "app.log"
    log.write_text("plain line without any prompt\nanother line\n", encoding="utf-8")
    outcome, client, _ = run(tmp_path, log, dry_run=True, profile_id=None, confirm=False)
    assert outcome.exit_code == 0 and outcome.dry_run.excluded == ()


def test_the_flow_file_does_not_import_the_classification_directly():
    import ast

    tree = ast.parse(Path(flow.__file__).read_text(encoding="utf-8"))
    imported = {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert not [name for name in imported if name.startswith("commandpilot.safety.classify")]
    assert make_gateway  # 道具の取り込みを確かめる（import の整理で消えないように）
