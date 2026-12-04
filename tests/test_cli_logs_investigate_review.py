"""``logs investigate`` のレビューの指摘の回帰テスト：dry-run に出すプロファイルの名前・モデルにも伏せ字を当てる。値は架空。"""

from __future__ import annotations

import json
from pathlib import Path

from tests.test_cli_logs_investigate import investigate, root, run, server, write_profile  # noqa: F401  (fixture を使う)


def test_dry_run_masks_the_profile_name_and_model(root: Path, server):  # noqa: F811
    write_profile(root, server)
    path = root / "llm-profiles.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["profiles"][0]["name"] = "enable secret 5 PROFILE_SYNTHETIC_VALUE_123"
    data["profiles"][0]["model"] = "API_KEY=MODEL_SYNTHETIC_VALUE_123"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    for flags in (("--json",), ()):
        code, out, err = run(investigate("--dry-run", "--profile", "default", *flags), root)
        assert code == 0
        assert "PROFILE_SYNTHETIC_VALUE_123" not in out + err
        assert "MODEL_SYNTHETIC_VALUE_123" not in out + err


def test_dry_run_json_keeps_an_unset_model_as_null(root: Path):  # noqa: F811
    """CLI のプロファイルはモデルが空（読み込み後は None）。None のまま出し、伏せ字は文字のときだけ当てる。"""
    root.mkdir(parents=True)
    item = {
        "id": "default",
        "name": "偽の CLI",
        "api_format": "claude-code-cli",
        "model": "",
        "base_url": None,
        "cli_path": "/nonexistent/fake-cli",
    }
    data = {"schema_version": 1, "active": "default", "profiles": [item]}
    (root / "llm-profiles.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    code, out, err = run(investigate("--dry-run", "--profile", "default", "--json"), root)
    assert code == 0
    profile = json.loads(out)["result"]["profile"]
    assert profile["model"] is None and profile["id"] == "default" and profile["api_format"] == "claude-code-cli"
    code, out, _ = run(investigate("--dry-run", "--profile", "default"), root)
    assert code == 0 and "偽の CLI" in out
