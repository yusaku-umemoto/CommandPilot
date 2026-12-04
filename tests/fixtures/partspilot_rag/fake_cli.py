"""偽の PartsPilot の CLI（案件資料の検索 rag-status・rag-query・rag-index。REQ-74 の試験用。値はすべて架空）。

試験は ``make_cli(tmp_path, scenario)`` で、shebang に ``sys.executable`` を書いた実行ファイルを作る。実行ファイルの隣の
``<名前>.scenario.json`` が筋書き。動き（``scenario`` の欄）：

- ``product``・``operations``（capabilities に載せる操作の名前の並び。既定は rag の3つ）
- ``cases``：rag-status の ``cases`` の行
- ``hits``：``{案件: [rag-query の results の行]}``。``outcome``：rag-query の outcome（既定 ok）
- ``mode``：``{操作: 動き}``。動きは次のどれか
  ``sleep_until_stdin_closed``（標準入力が閉じるまで何もしない＝止めてほしい合図を待つ）・``hang``（標準入力が閉じても終わらない）・
  ``big_stdout``（標準出力に 1 MiB を超える行を出す）・``many_lines``（短い行を出し続ける）・``bad_json``（JSON でない行を出す）・
  ``wrong_cid``（accepted の相関 ID が違う）・``no_accepted``・``error:<code>``（error の行を出して終了コード 2）・``big_result``（result.json が 4 MiB を超える）・
  ``symlink_result``（result.json がシンボリックリンク）・``bad_result_json``・``deep_result_json``・``wrong_outcome``（result の outcome が終了コードと違う）・
  ``last_not_result``（最後の行が result でも error でもない）・``result_elsewhere``（result.json を output_dir の外へ書く）
- REQ-75：``features``（capabilities の各操作の features。操作の名前 → 並び。リストなら rag-status と rag-query に同じものを載せる。無ければ載せない＝古い PartsPilot）
- REQ-75：``cases`` の行に ``case_id``・``warnings`` を書ける。rag-query は ``params.case_id`` か ``params.case``（名前）で案件を決め、``params.allowed_cases`` があって
  案件がその中（識別子か名前）に無ければ ``case_not_allowed``（error の行・終了コード 2）。結果に ``case``（名前）と ``case_id`` を入れる
- REQ-75：``query_mode``：``{案件の名前: 動き}``（rag-query のとき、その案件にだけ ``mode`` と同じ動きをさせる）・``stale_cases``：[案件の名前]（rag-query の outcome を review にする）
- 受け取った依頼のファイルの中身は ``<名前>.requests.jsonl`` に1行ずつ書き足す。子の pid は ``<名前>.pid``
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

DEFAULT_OPERATIONS = ("rag-status", "rag-query", "rag-index")


def make_cli(directory: Path, scenario: dict, name: str = "partspilot-cli") -> Path:
    """試験用の実行ファイルを作る（筋書きの JSON を隣に置く）。"""
    directory.mkdir(parents=True, exist_ok=True)
    cli = directory / name
    here = Path(__file__).resolve().parent
    cli.write_text(
        f"#!{sys.executable}\nimport sys\nsys.path.insert(0, {str(here)!r})\nimport fake_cli\nraise SystemExit(fake_cli.main(sys.argv))\n",
        encoding="utf-8",
    )
    cli.chmod(0o755)
    write_scenario(cli, scenario)
    return cli


def scenario_path(cli: Path) -> Path:
    return cli.with_name(cli.name + ".scenario.json")


def write_scenario(cli: Path, scenario: dict) -> None:
    scenario_path(cli).write_text(json.dumps(scenario, ensure_ascii=False), encoding="utf-8")


def requests_of(cli: Path) -> list[dict]:
    path = cli.with_name(cli.name + ".requests.jsonl")
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def pid_of(cli: Path) -> int | None:
    path = cli.with_name(cli.name + ".pid")
    return int(path.read_text()) if path.exists() else None


def out(record: object) -> None:
    sys.stdout.write(json.dumps(record, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def capabilities(scenario: dict) -> int:
    names = scenario.get("operations", DEFAULT_OPERATIONS)
    operations = {name: {"protocol_versions": [1], "kind": "task", "llm": ["off"]} for name in names}
    features = scenario.get("features")
    if features is not None:
        for name, spec in operations.items():
            found = features.get(name) if isinstance(features, dict) else (features if name in ("rag-status", "rag-query") else None)
            if found is not None:
                spec["features"] = list(found)
    out({"product": scenario.get("product", "PartsPilot"), "version": "9.9.9-fake", "operations": operations})
    return 0


def main(argv: list[str]) -> int:
    cli = Path(argv[0])
    scenario = json.loads(scenario_path(cli).read_text(encoding="utf-8"))
    args = argv[1:]
    if args[:2] == ["pilot-call", "capabilities"]:
        return capabilities(scenario)
    operation = args[1]
    request_path = Path(args[args.index("--request") + 1])
    request = json.loads(request_path.read_text(encoding="utf-8"))
    with cli.with_name(cli.name + ".requests.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(request, ensure_ascii=False) + "\n")
    cli.with_name(cli.name + ".pid").write_text(str(os.getpid()))
    mode = scenario.get("mode", {}).get(operation, "")
    if operation == "rag-query" and not mode:
        mode = scenario.get("query_mode", {}).get(resolve_case(request.get("params", {}), scenario)[0] or "", "")
    cid = request["caller"]["correlation_id"]
    output_dir = Path(request["output_dir"])

    if mode == "no_accepted":
        pass
    elif mode == "wrong_cid":
        out({"type": "accepted", "correlation_id": "someone-else"})
    else:
        out({"type": "accepted", "correlation_id": cid})
    if mode.startswith("error:"):
        out({"type": "error", "code": mode.split(":", 1)[1], "message": "fake", "accepted": True})
        return 2
    if operation == "rag-query" and "allowed_cases" in request.get("params", {}):
        name, case_id = resolve_case(request["params"], scenario)
        allowed = request["params"]["allowed_cases"]
        if name is None:
            out({"type": "error", "code": "input_not_found", "message": "fake", "accepted": True})
            return 2
        if case_id not in allowed and name not in allowed:
            out({"type": "error", "code": "case_not_allowed", "message": "fake", "accepted": True})
            return 2
    if mode == "sleep_until_stdin_closed":
        sys.stdin.read()
        return 0
    if mode == "hang":
        time.sleep(60)
        return 0
    if mode == "big_stdout":
        sys.stdout.write("x" * (1024 * 1024 + 10) + "\n")
        sys.stdout.flush()
        time.sleep(30)
        return 0
    if mode == "many_lines":
        for _ in range(100_000):
            out({"type": "warning", "message": "y" * 200})
        return 0
    if mode == "bad_json":
        sys.stdout.write("これは JSON ではない\n")
        sys.stdout.flush()
        return 0
    if mode == "last_not_result":
        out({"type": "warning", "message": "no result"})
        return 0

    body = build_body(operation, request, scenario)
    result = output_dir / "result.json"
    if mode == "big_result":
        result.write_text(json.dumps({"outcome": body["outcome"], "pad": "z" * (4 * 1024 * 1024 + 10)}), encoding="utf-8")
    elif mode == "symlink_result":
        target = output_dir.parent / "elsewhere.json"
        target.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
        result.symlink_to(target)
    elif mode == "bad_result_json":
        result.write_text("{not json", encoding="utf-8")
    elif mode == "deep_result_json":
        result.write_text("[" * 200_000 + "]" * 200_000, encoding="utf-8")
    elif mode == "result_elsewhere":
        (output_dir.parent / "elsewhere.json").write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    else:
        result.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    outcome = body["outcome"]
    if mode == "wrong_outcome":
        outcome = "review" if outcome == "ok" else "ok"
    out({"type": "result", "outcome": outcome, "summary": {}, "files": [str(output_dir.parent / "elsewhere.json")]})
    return 0 if body["outcome"] == "ok" else 1


def build_body(operation: str, request: dict, scenario: dict) -> dict:
    params = request.get("params", {})
    cases = scenario.get("cases", [])
    if operation == "rag-status":
        review = any((not c.get("indexed")) or c.get("stale_files") or c.get("unreadable") for c in cases)
        return {"outcome": "review" if review else "ok", "cases": cases}
    if operation == "rag-index":
        return {"outcome": scenario.get("index_outcome", "ok"), "cases": [{"case": params.get("case"), "indexed": True}]}
    case, case_id = resolve_case(params, scenario)
    rows = scenario.get("hits", {}).get(case, [])
    limit = int(params.get("limit", 5))
    shown = rows if scenario.get("ignore_limit") else rows[:limit]
    outcome = "review" if case in scenario.get("stale_cases", []) else scenario.get("outcome", "ok")
    body = {"outcome": outcome, "case": case, "warnings": [], "text": params.get("text"), "results": shown, "conflicts": []}
    if case_id is not None:
        body["case_id"] = case_id
    return body


def resolve_case(params: dict, scenario: dict) -> tuple[str | None, str | None]:
    """依頼の params から、案件の名前と識別子を決める（params.case_id があれば識別子から、無ければ params.case）。"""
    rows = scenario.get("cases", [])
    case_id = params.get("case_id")
    if isinstance(case_id, str):
        for row in rows:
            if row.get("case_id") == case_id:
                return row.get("case"), case_id
        return None, case_id
    name = params.get("case")
    for row in rows:
        if row.get("case") == name:
            return name, row.get("case_id")
    return name, None
