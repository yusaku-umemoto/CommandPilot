"""REQ-95：``devices template <ファイル>``。入口の関数を直接呼ぶ。"""

from __future__ import annotations

import io
import json
from pathlib import Path

from commandpilot.cli.main import _build_parser as build_parser, main
from commandpilot.settings.devices.table import COLUMNS, LABELS, read_table
from commandpilot.settings.paths import ENV_DATA


def run(argv: list[str], data: Path):
    out, err = io.StringIO(), io.StringIO()
    code = main(argv, environ={ENV_DATA: str(data)}, stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


def test_writes_then_refuses_to_overwrite(tmp_path: Path) -> None:
    data = tmp_path / "data"
    target = tmp_path / "t.xlsx"
    code, out, err = run(["devices", "template", str(target)], data)
    assert code == 0, err
    assert str(target) in out
    assert read_table(target).columns == COLUMNS
    before = target.read_bytes()
    code, out, err = run(["devices", "template", str(target)], data)
    assert code == 2
    assert "上書きしません" in err
    assert out == ""
    assert target.read_bytes() == before


def test_csv_works(tmp_path: Path) -> None:
    target = tmp_path / "t.csv"
    code, _, err = run(["devices", "template", str(target)], tmp_path / "data")
    assert code == 0, err
    assert target.read_bytes().startswith(b"\xef\xbb\xbf")
    assert target.read_bytes()[3:].decode("utf-8").split("\r\n")[0] == ",".join(LABELS[c] for c in COLUMNS)


def test_wrong_suffix_and_unwritable_place_are_exit_2(tmp_path: Path) -> None:
    code, out, err = run(["devices", "template", str(tmp_path / "t.txt")], tmp_path / "data")
    assert (code, out) == (2, "")
    assert "xlsx" in err
    assert not (tmp_path / "t.txt").exists()
    code, out, err = run(["devices", "template", str(tmp_path / "nope" / "t.csv")], tmp_path / "data")
    assert (code, out) == (2, "")
    assert "保存先のフォルダがありません" in err


def test_json_output(tmp_path: Path) -> None:
    target = tmp_path / "t.csv"
    code, out, err = run(["devices", "template", str(target), "--json"], tmp_path / "data")
    assert code == 0, err
    payload = json.loads(out)
    assert payload == {"written": True, "kind": "csv", "path": str(target), "devices": 0}


def test_does_not_touch_the_data_folder(tmp_path: Path) -> None:
    data = tmp_path / "data"
    run(["devices", "template", str(tmp_path / "t.xlsx")], data)
    assert not data.exists()


def test_listed_in_help_and_usage(tmp_path: Path, capsys) -> None:  # noqa: ANN001
    code, out, err = run(["devices"], tmp_path / "data")
    assert code == 2
    assert "template" in err
    assert "template" in build_parser()._subparsers._group_actions[0].choices["devices"].format_help()
    assert run(["devices", "--help"], tmp_path / "data")[0] == 0
    assert "template" in capsys.readouterr().out


def test_template_takes_only_a_file_and_json_and_no_safety_names() -> None:
    parser = build_parser()._subparsers._group_actions[0].choices["devices"]._subparsers._group_actions[0].choices["template"]
    options = {opt for action in parser._actions for opt in action.option_strings}
    assert options == {"-h", "--help", "--json"}
    assert [a.dest for a in parser._actions if not a.option_strings and a.dest != "help"] == ["file"]
    banned = ("permission", "allow", "profile", "approve", "approval", "move", "must", "llm", "unknown", "outbound", "disconnect", "dangerous", "yes", "force", "overwrite")
    assert not [word for word in banned if any(word in opt for opt in options)]



def test_the_current_devices_are_in_the_template_and_a_broken_list_is_refused(tmp_path: Path) -> None:
    data = tmp_path / "data"
    (tmp_path / "in.csv").write_text("機器名,ホスト,接続方式,フォルダ\ncore-sw01,192.0.2.1,ssh,東京/本社\n", encoding="utf-8")
    assert run(["devices", "import", str(tmp_path / "in.csv")], data)[0] == 0
    devices_file = next(data.rglob("devices.json"))
    before = devices_file.read_bytes()
    code, out, err = run(["devices", "template", str(tmp_path / "t.xlsx")], data)
    assert code == 0, err
    assert "1 台" in out
    assert [row.cells["name"] for row in read_table(tmp_path / "t.xlsx").rows] == ["core-sw01"]
    assert devices_file.read_bytes() == before
    devices_file.write_text("{", encoding="utf-8")
    code, out, err = run(["devices", "template", str(tmp_path / "u.xlsx")], data)
    assert (code, out) == (2, "") and "devices.json" in err
    assert not (tmp_path / "u.xlsx").exists()
