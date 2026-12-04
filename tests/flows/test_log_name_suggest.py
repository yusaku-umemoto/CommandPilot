"""端末ログのファイル名の規則を LLM に考えてもらう（2026-11-20）。偽の LLM で。送るのは希望の文だけで、関所を通る。"""

from __future__ import annotations

import json
from pathlib import Path

from commandpilot.flows.log_name_suggest import suggest
from commandpilot.llm.gateway.fake import FakeClient, fixed_response, write_fake_profiles
from commandpilot.settings.paths import Locations


def _locations(tmp_path: Path) -> Locations:
    root = tmp_path / "settings"
    write_fake_profiles(root / "llm-profiles.json")
    (root / "llm-usage.toml").write_text('schema_version = "1"\n', encoding="utf-8")
    return Locations(settings_dir=root, config_file=root / "config.toml", data_dir=tmp_path / "data")


def _run(tmp_path: Path, answer: object, wish: str = "年月日と登録名") -> tuple[dict, FakeClient]:
    client = FakeClient(fixed_response(answer))
    result = suggest(_locations(tmp_path), wish, environ={}, client_factory=lambda profile, wire, custom, api_key, environ: client)
    return result, client


def test_a_good_rule_comes_back_and_only_the_wish_is_sent(tmp_path: Path) -> None:
    result, client = _run(tmp_path, {"rule": "%Y%m%d_{device}", "explanation": "年月日_登録名 の形です。"})
    assert result["ok"] and result["rule"] == "%Y%m%d_{device}" and "年月日" in result["explanation"]
    assert len(client.prompts) == 1 and "年月日と登録名" in client.prompts[0]


def test_the_task_record_is_finished(tmp_path: Path) -> None:
    _run(tmp_path, {"rule": "%Y%m%d_{device}", "explanation": "x"})
    files = list((tmp_path / "data" / "tasks").glob("*.jsonl"))
    assert files and all(json.loads(path.read_text(encoding="utf-8").splitlines()[-1])["type"] == "task_finished" for path in files)


def test_a_bad_rule_is_not_used(tmp_path: Path) -> None:
    result, _ = _run(tmp_path, {"rule": "logs/%Y", "explanation": "x"})
    assert not result["ok"]


def test_an_empty_wish_sends_nothing(tmp_path: Path) -> None:
    result, client = _run(tmp_path, {"rule": "%Y", "explanation": "x"}, wish="  ")
    assert not result["ok"] and client.prompts == []


