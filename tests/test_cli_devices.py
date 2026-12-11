"""devices list / devices import の CLI（REQ-16）。値はすべて架空。入口の関数を直接呼ぶ。"""

from __future__ import annotations

import argparse
import io
import json
from pathlib import Path

import pytest

from commandpilot.cli import main as cli_main
from commandpilot.cli.main import main
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import devices_path, load_devices, save_devices
from commandpilot.settings.paths import ENV_DATA, audit_log_path, resolve_locations

HEADER = "名前\tホスト\t方式\tポート\tユーザー名\t文字コード\tフォルダ"
ID_A = "a" * 32


def run(argv: list[str], data: Path):
    out, err = io.StringIO(), io.StringIO()
    code = main(argv, environ={ENV_DATA: str(data)}, stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


def _tsv(path: Path, lines: list[str]) -> Path:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _good(path: Path) -> Path:
    return _tsv(
        path,
        [
            HEADER,
            "core1\t192.0.2.10\tssh\t22\tadmin\tutf-8\t東京/本社/コア",
            "old-sw\t198.51.100.5\ttelnet\t\t\tshift_jis\t大阪",
        ],
    )


def _saved(data: Path) -> None:
    core = Folder("コア", must_approve={**{i: "inherit" for i in model.MUST_APPROVE_ITEMS}, "dangerous": False})
    hq = Folder("本社", children=[core])
    tokyo = Folder("東京", llm_profiles=model.permission_of([ID_A]), children=[hq])
    save_devices(
        data / "devices.json",
        DeviceList(
            roots=[tokyo, Folder("大阪")],
            devices=[
                Device("core1", "192.0.2.10", "ssh", 22, "admin", "utf-8", "core-sw1", ("東京", "本社", "コア")),
                Device("old-sw", "sw.example.test", "telnet", 23, None, "shift_jis", None, ("大阪",)),
                Device("hq1", "198.51.100.7", "ssh", 2222, None, "utf-8", None, ("東京", "本社")),
            ],
        ),
    )


# ---- devices list ----
def test_list_empty(tmp_path: Path):
    code, out, err = run(["devices", "list"], tmp_path)
    assert code == 0 and out == "機器はありません\n" and err == ""
    assert not (tmp_path / "devices.json").exists()
    code, out, _ = run(["devices", "list", "--json"], tmp_path)
    assert code == 0 and json.loads(out) == {"folder": None, "devices": []}


def test_list_table(tmp_path: Path):
    _saved(tmp_path)
    code, out, err = run(["devices", "list"], tmp_path)
    assert code == 0 and err == ""
    lines = out.splitlines()
    assert lines[0].split() == ["フォルダ", "名前", "方式", "ホスト", "ポート"]
    assert [line.split()[:2] for line in lines[1:]] == [["大阪", "old-sw"], ["東京/本社", "hq1"], ["東京/本社/コア", "core1"]]
    assert lines[3].split() == ["東京/本社/コア", "core1", "ssh", "192.0.2.10", "22"]


def test_list_json_shape(tmp_path: Path):
    _saved(tmp_path)
    code, out, _ = run(["devices", "list", "--json"], tmp_path)
    assert code == 0 and out.count("\n") == 1
    data = json.loads(out)
    assert list(data) == ["folder", "devices"]
    assert [d["name"] for d in data["devices"]] == ["old-sw", "hq1", "core1"]  # フォルダのパス、名前の順
    core = data["devices"][2]
    assert core == {
        "folder": "東京/本社/コア",
        "name": "core1",
        "kind": "ssh",
        "host": "192.0.2.10",
        "port": 22,
        "username": "admin",
        "encoding": "utf-8",
        "hostname": "core-sw1",
        "credential": None,  # REQ-23：資格情報の名前（無ければ null）
        "hop_vrf": None, "hop_source": None,  # REQ-67：乗り込むときのオプション
        "effective_hostname": "core-sw1",
        "effective_llm_profiles": [ID_A],
        "effective_must_approve": {"unknown": True, "outbound": True, "disconnect_risk": True, "dangerous": False, "hop": True},
    }
    osaka = data["devices"][0]
    assert osaka["effective_llm_profiles"] == []  # 許可なし
    assert osaka["effective_must_approve"] == {i: True for i in model.MUST_APPROVE_ITEMS}
    assert osaka["effective_hostname"] == "sw.example.test"  # ホスト名の欄が空で、ホストが名前
    assert data["devices"][1]["effective_hostname"] is None  # IP アドレス


def test_list_json_flag_before_or_after_subcommand(tmp_path: Path):
    _saved(tmp_path)
    after = run(["devices", "list", "--json"], tmp_path)
    before = run(["--json", "devices", "list"], tmp_path)
    assert after == before


def test_list_folder_filter(tmp_path: Path):
    _saved(tmp_path)
    code, out, _ = run(["devices", "list", "--folder", "東京/本社", "--json"], tmp_path)
    data = json.loads(out)
    assert code == 0 and data["folder"] == "東京/本社"
    assert [d["name"] for d in data["devices"]] == ["hq1", "core1"]  # そのフォルダとその下
    code, out, _ = run(["devices", "list", "--folder", "東京"], tmp_path)
    assert code == 0 and "old-sw" not in out and "core1" in out


def test_list_missing_folder_is_exit_2(tmp_path: Path):
    _saved(tmp_path)
    code, out, err = run(["devices", "list", "--folder", "名古屋"], tmp_path)
    assert code == 2 and out == "" and "名古屋" in err
    code, _, err = run(["devices", "list", "--folder", "東京//本社"], tmp_path)
    assert code == 2


def test_list_with_broken_file_is_exit_2(tmp_path: Path):
    (tmp_path / "devices.json").write_text('{"schema_version": "9"}', encoding="utf-8")
    code, out, err = run(["devices", "list"], tmp_path)
    assert code == 2 and out == "" and "schema_version" in err


def test_devices_without_subcommand_is_exit_2(tmp_path: Path):
    code, out, err = run(["devices"], tmp_path)
    assert code == 2 and out == "" and "list" in err and "import" in err


# ---- devices import ----
def test_import_dry_run_writes_nothing(tmp_path: Path):
    source = _good(tmp_path / "in.tsv")
    data = tmp_path / "data"
    code, out, err = run(["devices", "import", str(source), "--dry-run"], data)
    assert code == 0 and err == ""
    assert not data.exists()  # フォルダも作らない
    assert "作るフォルダ（4）" in out and "足す機器（2）" in out
    assert "東京/本社/コア" in out and "core1" in out
    assert out.rstrip().endswith("dry-run のため書いていません")


def test_import_dry_run_json_does_not_change_existing_file(tmp_path: Path):
    _saved(tmp_path)
    before = (tmp_path / "devices.json").read_bytes()
    source = _tsv(tmp_path / "in.tsv", [HEADER, "new1\t192.0.2.50\tssh\t\t\t\t名古屋/本店"])
    code, out, _ = run(["devices", "import", str(source), "--dry-run", "--json"], tmp_path)
    data = json.loads(out)
    assert code == 0 and data["dry_run"] is True and data["written"] is False and data["exit_code"] == 0
    assert data["new_folders"] == ["名古屋", "名古屋/本店"]
    assert [d["name"] for d in data["add"]] == ["new1"]
    assert (tmp_path / "devices.json").read_bytes() == before


def test_import_writes_and_reports(tmp_path: Path):
    source = _good(tmp_path / "in.tsv")
    data = tmp_path / "data"
    code, out, err = run(["devices", "import", str(source)], data)
    assert code == 0 and err == ""
    assert out.rstrip().endswith("書きました")
    assert (data / "devices.json").is_file()
    code, listed, _ = run(["devices", "list", "--json"], data)
    assert [d["name"] for d in json.loads(listed)["devices"]] == ["old-sw", "core1"]


def test_import_json_has_all_sections(tmp_path: Path):
    _saved(tmp_path)
    source = _tsv(
        tmp_path / "in.tsv",
        [
            HEADER,
            "core1\t192.0.2.10\tssh\t22\tadmin\tutf-8\t東京/本社/コア",  # ホスト名の欄が表に無いので、ホスト名だけ違う
            "hq1\t198.51.100.7\tssh\t2222\t\t\t東京/本社",  # 変わらない
            "old-sw\tsw.example.test\ttelnet\t23\t\tshift_jis\t東京",  # フォルダが違う
            "new1\t192.0.2.50\tssh\t\t\t\t東京/支社",
        ],
    )
    code, out, _ = run(["devices", "import", str(source), "--json"], tmp_path)
    data = json.loads(out)
    assert code == 0 and data["written"] is True
    assert data["new_folders"] == ["東京/支社"]
    assert [d["name"] for d in data["add"]] == ["new1"]
    assert data["skipped"] == [{"folder": "東京/本社", "name": "hq1"}]
    existing = {e["name"]: e for e in data["existing"]}
    assert existing["core1"]["differing"] == ["プロンプトのホスト名"] and existing["core1"]["moved"] is False
    assert existing["old-sw"]["moved"] is True
    assert (existing["old-sw"]["folder"], existing["old-sw"]["requested_folder"]) == ("大阪", "東京")
    assert data["errors"] == []
    code, text, _ = run(["devices", "import", str(source)], tmp_path)  # 人向けの表示
    assert "既にある（変えない" in text and "別のフォルダ。移動しない" in text and "飛ばす機器" in text


def test_import_error_exits_2_and_writes_nothing(tmp_path: Path):
    source = _tsv(tmp_path / "in.tsv", [HEADER, "ok1\t192.0.2.1\tssh\t\t\t\t東京", "bad\t192.0.2.2\trsh\t\t\t\t東京"])
    data = tmp_path / "data"
    code, out, err = run(["devices", "import", str(source)], data)
    assert code == 2
    assert "エラー（1）" in out and "3 行目 接続方式" in out
    assert out.rstrip().endswith("エラーがあるため何も書いていません")
    assert not data.exists()
    code, out, _ = run(["devices", "import", str(source), "--json"], data)
    parsed = json.loads(out)
    assert code == 2 and parsed["exit_code"] == 2 and parsed["written"] is False
    assert parsed["errors"][0]["row"] == 3 and parsed["errors"][0]["column"] == "接続方式"


def test_import_error_leaves_existing_file_untouched(tmp_path: Path):
    _saved(tmp_path)
    before = (tmp_path / "devices.json").read_bytes()
    source = _tsv(tmp_path / "in.tsv", [HEADER, "bad\t192.0.2.2\tssh\t0\t\t\t東京"])
    code, _, _ = run(["devices", "import", str(source)], tmp_path)
    assert code == 2
    assert (tmp_path / "devices.json").read_bytes() == before


def test_import_missing_file_and_broken_devices_json_exit_2(tmp_path: Path):
    code, out, _ = run(["devices", "import", str(tmp_path / "none.tsv")], tmp_path / "data")
    assert code == 2 and "開けません" in out
    (tmp_path / "devices.json").write_text("[]", encoding="utf-8")
    code, out, _ = run(["devices", "import", str(_good(tmp_path / "in.tsv"))], tmp_path)
    assert code == 2 and "devices.json" in out


def test_import_with_folder_option(tmp_path: Path):
    source = _tsv(tmp_path / "in.tsv", [HEADER, "r1\t192.0.2.1\tssh\t\t\t\t"])
    code, out, _ = run(["devices", "import", str(source), "--folder", "東京/本社"], tmp_path / "data")
    assert code == 0
    code, listed, _ = run(["devices", "list", "--json"], tmp_path / "data")
    assert json.loads(listed)["devices"][0]["folder"] == "東京/本社"
    code, out, _ = run(["devices", "import", str(source)], tmp_path / "data2")  # フォルダの列も --folder も空
    assert code == 2


def test_import_does_not_change_folder_settings_through_cli(tmp_path: Path):
    _saved(tmp_path)
    source = _tsv(tmp_path / "in.tsv", [HEADER, "new1\t192.0.2.50\tssh\t\t\t\t東京/本社/コア"])
    code, _, _ = run(["devices", "import", str(source)], tmp_path)
    assert code == 0
    code, out, _ = run(["devices", "list", "--folder", "東京/本社/コア", "--json"], tmp_path)
    by_name = {d["name"]: d for d in json.loads(out)["devices"]}
    assert by_name["new1"]["effective_llm_profiles"] == [ID_A]  # 親の許可を引き継ぐ
    assert by_name["new1"]["effective_must_approve"]["dangerous"] is False  # コアのオフが効いたまま


# ---- 安全の設定を変える口が無い ----
def _devices_parsers() -> dict[str, argparse.ArgumentParser]:
    parser = cli_main._build_parser()
    top = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    devices = top.choices["devices"]
    sub = next(a for a in devices._actions if isinstance(a, argparse._SubParsersAction))
    return {"devices": devices, **{f"devices {name}": p for name, p in sub.choices.items()}}


def test_devices_has_the_documented_commands():
    """REQ-34：list・import（REQ-95 で template も）に、機器一覧の編集（add・edit・remove・copy・move・folder …・folder-settings・login-prompts）を足した。
    編集のコマンドの TTY の確かめは tests/test_cli_devices_edit.py、安全の名前を持つ引数の縛りは tests/test_protected_rules.py。"""
    parsers = _devices_parsers()
    assert set(parsers) == {"devices", "devices list", "devices import", "devices add", "devices edit", "devices remove", "devices copy",
                            "devices move", "devices folder", "devices folder-settings", "devices login-prompts", "devices template"}  # REQ-95：template を足した


def test_devices_options_are_only_the_documented_ones():
    parsers = _devices_parsers()

    def options(parser: argparse.ArgumentParser) -> set[str]:
        return {opt for action in parser._actions for opt in action.option_strings}

    assert options(parsers["devices list"]) == {"-h", "--help", "--folder", "--json"}
    assert options(parsers["devices import"]) == {"-h", "--help", "--folder", "--dry-run", "--json"}
    positionals = {
        name: [a.dest for a in p._actions if not a.option_strings and a.dest not in ("help", "devices_command")]
        for name, p in parsers.items()
    }
    assert positionals["devices list"] == [] and positionals["devices import"] == ["file"]


def test_no_safety_setting_names_in_devices_arguments():
    """devices list・import（読む・取り込む）には、安全の設定の名前を持つ引数が無い。安全の設定を変えるのは、TTY が要る別のコマンド（REQ-34）。"""
    banned = ("permission", "allow", "profile", "approve", "approval", "move", "must", "llm", "unknown", "outbound", "disconnect", "dangerous")
    for name, parser in _devices_parsers().items():
        if name not in ("devices list", "devices import"):
            continue
        names = [opt for action in parser._actions for opt in action.option_strings] + [a.dest for a in parser._actions]
        for item in names:
            assert not any(word in item.casefold() for word in banned), (name, item)


@pytest.mark.parametrize(
    "extra",
    [["--llm-profiles", ID_A], ["--must-approve", "dangerous=off"], ["--move", "大阪"], ["--allow", ID_A], ["--approve"]],
)
def test_safety_arguments_are_rejected(tmp_path: Path, extra):
    source = _good(tmp_path / "in.tsv")
    code, out, err = run(["devices", "import", str(source), *extra], tmp_path / "data")
    assert code == 2 and out == ""
    assert not (tmp_path / "data").exists()
    code, _, _ = run(["devices", "list", *extra], tmp_path)
    assert code == 2


# ---- REQ-25：取り込みで足した機器の置き場所を、監査ログに残す ----


def _audit_entries(data: Path) -> list[dict]:
    path = audit_log_path(resolve_locations(environ={ENV_DATA: str(data)}))
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()]


def test_import_records_device_placed_for_each_added_device(tmp_path: Path):
    source = _good(tmp_path / "in.tsv")
    data = tmp_path / "data"
    code, _, err = run(["devices", "import", str(source)], data)
    assert code == 0 and err == ""
    entries = _audit_entries(data)
    assert [e["kind"] for e in entries] == ["devices_imported", "device_placed", "device_placed"]  # 件数の記録が先に1件
    assert all(e["actor"]["entrance"] == "cli" for e in entries)
    placed = {e["payload"]["device"]: e["payload"] for e in entries if e["kind"] == "device_placed"}
    assert placed["core1"] == {"device": "core1", "folder": "東京/本社/コア", "source": "import"}
    assert placed["old-sw"] == {"device": "old-sw", "folder": "大阪", "source": "import"}


def test_an_imported_device_is_not_found_as_a_manual_edit_and_keeps_the_folder_values(tmp_path: Path):
    """取り込みで置いた機器は、起動時の検出で見つからない。緩いフォルダ（画面で確かめた値）の機器は、その値で動く。"""
    from commandpilot.safety.protected import detect, guard

    data = tmp_path / "data"
    locations = resolve_locations(environ={ENV_DATA: str(data)})
    paths = guard.ProtectedPaths(locations.config_file, devices_path(locations), audit_log_path(locations))
    first = _tsv(tmp_path / "first.tsv", [HEADER, "old-sw\t198.51.100.5\ttelnet\t\t\tshift_jis\t大阪"])
    assert run(["devices", "import", str(first)], data)[0] == 0
    # 画面で、大阪の必ず承認「危険」をオフにして確かめた（手で devices.json を直し、画面で保存した記録を足したのと同じ）
    devices = load_devices(paths.devices_file)
    devices.folder(("大阪",)).must_approve = {**devices.folder(("大阪",)).must_approve, "dangerous": False}  # type: ignore[union-attr]
    save_devices(paths.devices_file, devices)
    from commandpilot.safety.audit import AuditLog

    AuditLog(paths.audit_file, entrance="gui").record("protected_setting_changed", place="folder:大阪",
                                                      setting="must_approve.dangerous", before="inherit", after=False)
    second = _tsv(tmp_path / "second.tsv", [HEADER, "new-sw\t198.51.100.6\ttelnet\t\t\tutf-8\t大阪"])
    assert run(["devices", "import", str(second)], data)[0] == 0
    effective = guard.load_effective(paths)
    assert detect.find_manual_edits(effective) == []
    imported = effective.device_by_name("new-sw")
    assert imported is not None and imported.must_approve["dangerous"] is False and imported.pending is False


def test_import_dry_run_and_a_rejected_import_record_nothing(tmp_path: Path):
    source = _good(tmp_path / "in.tsv")
    data = tmp_path / "data"
    assert run(["devices", "import", str(source), "--dry-run"], data)[0] == 0
    assert _audit_entries(data) == []
    bad = _tsv(tmp_path / "bad.tsv", [HEADER, "x\t\tssh\t22\tadmin\tutf-8\t東京"])  # ホストが空
    assert run(["devices", "import", str(bad)], data)[0] == 2
    assert _audit_entries(data) == []


def test_import_records_only_the_devices_that_were_added(tmp_path: Path):
    _saved(tmp_path)
    source = _tsv(
        tmp_path / "in.tsv",
        [HEADER,
         "hq1\t198.51.100.7\tssh\t2222\t\t\t東京/本社",  # 変わらない：飛ばす
         "old-sw\tsw.example.test\ttelnet\t23\t\tshift_jis\t東京",  # フォルダが違う：変えない（移さない）
         "new1\t192.0.2.50\tssh\t\t\t\t東京/支社"],
    )
    assert run(["devices", "import", str(source)], tmp_path)[0] == 0
    entries = _audit_entries(tmp_path)
    assert [e["payload"]["device"] for e in entries if e["kind"] == "device_placed"] == ["new1"]
    assert run(["devices", "import", str(source)], tmp_path)[0] == 0  # もう一度：足す機器が無いので、書かない
    assert len(_audit_entries(tmp_path)) == 2  # 件数の記録 + new1 の置き場所


def test_when_the_audit_log_cannot_be_written_the_list_is_kept_the_exit_code_is_zero_and_the_error_says_so(tmp_path: Path):
    data = tmp_path / "data"
    locations = resolve_locations(environ={ENV_DATA: str(data)})
    audit_dir = audit_log_path(locations).parent
    audit_dir.parent.mkdir(parents=True)
    audit_dir.write_text("x")  # 監査ログのフォルダの場所にファイルがある：書けない
    source = _good(tmp_path / "in.tsv")
    code, out, err = run(["devices", "import", str(source)], data)
    assert code == 0 and out.rstrip().endswith("書きました")
    assert "監査ログに記録できませんでした" in err and "画面で確かめるまで" in err and "初期値" in err
    assert sorted(d.name for d in load_devices(devices_path(locations)).devices) == ["core1", "old-sw"]  # 機器一覧は書けている


def test_devices_list_still_shows_the_file_values(tmp_path: Path):
    """devices list は、これまでどおりファイルの値を出す（今効いている値ではない。画面で確かめる前の手での書き換えもそのまま見える）。"""
    _saved(tmp_path)
    code, out, _ = run(["devices", "list", "--json"], tmp_path)
    core = next(d for d in json.loads(out)["devices"] if d["name"] == "core1")
    assert code == 0 and core["effective_must_approve"]["dangerous"] is False  # 画面で確かめた記録は無いが、ファイルの値を出す
