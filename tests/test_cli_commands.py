"""commands list の CLI（REQ-26）。値はすべて架空。入口の関数を直接呼ぶ。読むだけで、ファイルを作らない・書かない。"""

from __future__ import annotations

import io
import json
from pathlib import Path

from commandpilot.cli.main import main
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import save_devices
from commandpilot.settings.paths import ENV_DATA
from commandpilot.settings.registered.model import RegisteredCommand
from commandpilot.settings.registered.store import save_commands


def run(argv: list[str], data: Path):
    out, err = io.StringIO(), io.StringIO()
    code = main(argv, environ={ENV_DATA: str(data)}, stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


def c(name: str, body: str = "show version", **kw) -> RegisteredCommand:
    return RegisteredCommand(name=name, body=body, **kw)


def setup(data: Path) -> None:
    save_commands(data / "commands.toml", (
        c("全体だけ", description="全体の説明"), c("共通", "show global", mode="wait", wait_seconds=2),
        c("続けて", "a\nb", mode="continuous", line_interval_ms=100)))
    core = Folder("コア", commands=(c("共通", "show core"), c("コアだけ", description="コアの説明")))
    hq = Folder("本社", commands=(c("本社だけ"),), children=[core])
    save_devices(data / "devices.json", DeviceList(
        roots=[Folder("東京", children=[hq]), Folder("大阪", commands=(c("大阪だけ"),))],
        devices=[Device("core1", "192.0.2.10", "ssh", 22, "admin", "utf-8", None, ("東京", "本社", "コア")),
                 Device("osaka1", "198.51.100.5", "telnet", 23, None, "utf-8", None, ("大阪",))]))


def test_without_a_device_only_the_global_list_is_shown(tmp_path):
    setup(tmp_path)
    code, out, err = run(["commands", "list"], tmp_path)
    assert code == 0 and err == ""
    lines = out.splitlines()
    assert lines[0].split()[:4] == ["名前", "送り方", "出どころ", "説明"]
    assert "全体だけ" in out and "共通" in out and "続けて" in out
    assert "コアだけ" not in out and "本社だけ" not in out and "大阪だけ" not in out
    assert "全体の説明" in out and "指定秒数待つ" in out and "連続して送信" in out and "プロンプトの表示を待つ" in out


def test_with_a_device_the_folder_lists_are_inherited_with_their_origin(tmp_path):
    setup(tmp_path)
    code, out, _err = run(["commands", "list", "--device", "core1"], tmp_path)
    assert code == 0
    rows = {line.split()[0]: line for line in out.splitlines()[1:] if line.strip() and not line.startswith("（")}
    assert set(rows) == {"全体だけ", "続けて", "本社だけ", "コアだけ", "共通"}
    assert "東京/本社/コア" in rows["共通"] and "東京/本社" in rows["本社だけ"] and "全体" in rows["全体だけ"]
    assert "大阪だけ" not in out  # 兄弟のフォルダは漏れない
    assert "隠れた件が 1 件" in out  # 全体の「共通」が、コアの「共通」に隠れた（表には出さず、件数だけ。中身は --json）


def test_json_has_the_body_the_origin_and_the_hidden_ones(tmp_path):
    setup(tmp_path)
    code, out, _err = run(["--json", "commands", "list", "--device", "core1"], tmp_path)
    assert code == 0
    data = json.loads(out)
    assert data["device"] == "core1"
    by_name = {item["name"]: item for item in data["commands"]}
    assert by_name["共通"]["origin"] == "東京/本社/コア" and by_name["共通"]["body"] == "show core"
    assert by_name["続けて"]["body"] == "a\nb" and by_name["続けて"]["line_interval_ms"] == 100
    assert by_name["全体だけ"]["prompt_timeout_seconds"] == 30 and by_name["全体だけ"]["hidden_by"] is None
    hidden = data["hidden"]
    assert [(h["origin"], h["hidden_by"], h["body"]) for h in hidden] == [("全体", "東京/本社/コア", "show global")]
    assert hidden[0]["wait_seconds"] == 2


def test_json_without_a_device_has_only_the_global_list(tmp_path):
    setup(tmp_path)
    code, out, _err = run(["commands", "list", "--json"], tmp_path)
    data = json.loads(out)
    assert code == 0 and data["device"] is None
    assert [item["name"] for item in data["commands"]] == ["全体だけ", "共通", "続けて"]
    assert all(item["origin"] == "全体" for item in data["commands"])


def test_an_unknown_device_is_refused_like_devices_list(tmp_path):
    setup(tmp_path)
    code, out, err = run(["commands", "list", "--device", "nosuch"], tmp_path)
    assert code == 2 and out == "" and "nosuch" in err
    code2, _out2, err2 = run(["devices", "list", "--folder", "無い/フォルダ"], tmp_path)
    assert code2 == 2 and err2  # devices list も、知らないものは終了コード 2


def test_an_unreadable_file_is_refused_with_the_place(tmp_path):
    (tmp_path / "commands.toml").write_text('schema_version = "1"\n[[command]]\nname = "a"\n', encoding="utf-8")
    code, out, err = run(["commands", "list"], tmp_path)
    assert code == 2 and out == "" and "command[0].body" in err
    (tmp_path / "commands.toml").unlink()
    (tmp_path / "devices.json").write_text("{", encoding="utf-8")
    code, _out, err = run(["commands", "list", "--device", "x"], tmp_path)
    assert code == 2 and "devices.json" in err


def test_it_creates_and_writes_no_file(tmp_path):
    data = tmp_path / "fresh"
    code, out, _err = run(["commands", "list"], data)
    assert code == 0 and out.strip() == "登録コマンドはありません"
    assert not data.exists()
    setup(tmp_path)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}
    run(["commands", "list", "--device", "core1"], tmp_path)
    run(["commands", "list", "--json"], tmp_path)
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()} == before


def test_a_device_without_any_command_says_so_and_the_subcommand_is_required(tmp_path):
    save_devices(tmp_path / "devices.json", DeviceList(
        roots=[Folder("東京")], devices=[Device("d", "192.0.2.1", "ssh", 22, "u", "utf-8", None, ("東京",))]))
    code, out, _err = run(["commands", "list", "--device", "D"], tmp_path)  # 機器名は大文字・小文字を区別しない
    assert code == 0 and out.strip() == "登録コマンドはありません"
    code, _out, err = run(["commands"], tmp_path)
    assert code == 2 and "list" in err


def test_the_cli_has_no_command_that_sends_registered_commands():
    from commandpilot.cli import main as cli_main

    parser = cli_main._build_parser()
    commands = next(a for a in parser._actions if getattr(a, "choices", None) and "commands" in a.choices).choices["commands"]
    sub = next(a for a in commands._actions if getattr(a, "choices", None))
    # REQ-34：list（読むだけ）に、足す・直す・消すを足した（TTY は要らない。tests/test_cli_commands_edit.py）。機器へ送る口は無い（送るのは画面の確認だけ）
    assert set(sub.choices) == {"list", "add", "edit", "remove"}
    for name in sub.choices:
        assert "send" not in name and "run" not in name
