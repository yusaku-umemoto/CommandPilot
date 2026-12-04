"""credentials list / add / set-password / remove の CLI（REQ-23。ADR-0006）。値はすべて架空。keyring はメモリ。

入口の関数を直接呼ぶ。人の入力は、偽の端末（isatty が真の StringIO）と偽の伏せ読み（main の差し込み口。CLI の引数ではない）で渡す。
"""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from commandpilot.cli.main import main
from commandpilot.settings.credentials.book import CredentialBook
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import save_devices
from commandpilot.settings.paths import ENV_DATA

PASSWORD = "Fake-Login-Pass-1"
ENABLE = "Fake-Enable-Pass-2"
SERVICE = "CommandPilot-dev"
ROOT = Path(__file__).resolve().parent.parent


class FakeTty(io.StringIO):
    def isatty(self) -> bool:  # noqa: D401
        return True


class SecretScript:
    """伏せ読みの代わり。決めた答えを順に返し、聞かれた文を覚える。"""

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.answers.pop(0)


def run(argv: list[str], data: Path, *, typed: str = "", tty: bool = True, secrets: SecretScript | None = None):
    out, err = (FakeTty() if tty else io.StringIO()), io.StringIO()
    stdin = FakeTty(typed) if tty else io.StringIO(typed)
    code = main(argv, environ={ENV_DATA: str(data)}, stdout=out, stderr=err, stdin=stdin,
                secret_prompt=secrets if secrets is not None else SecretScript())
    return code, out.getvalue(), err.getvalue()


def _book(data: Path) -> CredentialBook:
    return CredentialBook.for_locations(_locations(data))


def _locations(data: Path):
    from commandpilot.settings.paths import resolve_locations

    return resolve_locations(environ={ENV_DATA: str(data)})


# ---- 端末でなければ、add・set-password・remove は終了コード2で、何も書かない ----


@pytest.mark.parametrize("argv", [["credentials", "add", "core"], ["credentials", "set-password", "core"],
                                  ["credentials", "set-password", "core", "--enable"], ["credentials", "remove", "core"]])
def test_without_a_tty_the_secret_commands_exit_2_and_write_nothing(tmp_path: Path, memory_keyring, argv):
    secrets = SecretScript(PASSWORD, PASSWORD)
    code, out, err = run(argv, tmp_path, typed="admin\npassword\ny\n", tty=False, secrets=secrets)
    assert code == 2 and out == ""
    assert "端末" in err and PASSWORD not in err
    assert not (tmp_path / "credentials.toml").exists()
    assert memory_keyring.calls == [] and memory_keyring.items == {}  # keyring に触れない
    assert secrets.prompts == []  # 秘密を聞きもしない


def test_one_side_being_a_tty_is_not_enough(tmp_path: Path):
    """標準入力と標準出力の両方が端末のときだけ（ADR-0006 決定4）。"""
    out, err = io.StringIO(), io.StringIO()  # 出力が端末でない
    code = main(["credentials", "add", "core"], environ={ENV_DATA: str(tmp_path)}, stdout=out, stderr=err,
                stdin=FakeTty("admin\n"), secret_prompt=SecretScript())
    assert code == 2 and not (tmp_path / "credentials.toml").exists()
    out2, err2 = FakeTty(), io.StringIO()  # 入力が端末でない
    code = main(["credentials", "add", "core"], environ={ENV_DATA: str(tmp_path)}, stdout=out2, stderr=err2,
                stdin=io.StringIO("admin\n"), secret_prompt=SecretScript())
    assert code == 2 and not (tmp_path / "credentials.toml").exists()


# ---- list：端末は要らない。秘密は出ない ----


def test_list_shows_name_username_and_kind_only(tmp_path: Path, memory_keyring):
    book = _book(tmp_path)
    book.add("本社コア用", "admin", "password", PASSWORD, enable=ENABLE)
    book.add("鍵用", "ops", "key_file", "fake-phrase-3", key_file="/keys/id_example")
    code, out, err = run(["credentials", "list"], tmp_path, tty=False)
    assert code == 0 and err == ""
    for secret in (PASSWORD, ENABLE, "fake-phrase-3"):
        assert secret not in out
    lines = out.splitlines()
    assert lines[0].split() == ["名前", "ユーザー名", "種類", "パスワード", "特権のパスワード"]
    assert "本社コア用" in lines[1] and "admin" in lines[1] and lines[1].split()[3:] == ["保存済み", "保存済み"]
    assert "鍵用" in lines[2] and "ops" in lines[2] and "鍵ファイル" in lines[2] and lines[2].split()[3:] == ["保存済み", "なし"]
    assert memory_keyring.calls and all(call[0] == "set" for call in memory_keyring.calls)  # 一覧は鍵を読まない（保存のときの書きだけ）


def test_list_does_not_read_the_keys_and_says_unknown_when_there_is_no_note(tmp_path: Path, memory_keyring):
    # この版より前に保存した鍵（控えが無い）：「分からない」と出し、勝手に読みに行かない
    book = _book(tmp_path)
    book.add("旧", "admin", "password", PASSWORD, enable=ENABLE)
    (tmp_path / "secret-index.json").unlink()
    memory_keyring.calls.clear()
    code, out, err = run(["credentials", "list"], tmp_path, tty=False)
    assert code == 0 and err == "" and memory_keyring.calls == []
    lines = out.splitlines()
    assert lines[1].split()[3:] == ["不明", "不明"]
    assert "credentials check <名前>" in lines[-1] and "使用時に確認します" in lines[-1]


def test_list_json_has_no_secret_and_the_expected_shape(tmp_path: Path, memory_keyring):
    book = _book(tmp_path)
    book.add("a", "admin", "password", PASSWORD, enable=ENABLE)
    code, out, _ = run(["credentials", "list", "--json"], tmp_path, tty=False)
    assert code == 0 and out.count("\n") == 1
    assert json.loads(out) == {"credentials": [
        {"name": "a", "username": "admin", "auth": "password", "key_file": None, "has_enable": True,
         "secrets": {"login": "saved", "enable": "saved"}}]}
    assert PASSWORD not in out and ENABLE not in out


# ---- check：その1つの資格情報の、当てはまる種類だけを読む（端末は要らない） ----


def test_check_reads_only_that_credential_and_repairs_the_note(tmp_path: Path, memory_keyring):
    book = _book(tmp_path)
    book.add("a", "admin", "password", PASSWORD, enable=ENABLE)
    book.add("b", "ops", "password", PASSWORD)
    (tmp_path / "secret-index.json").unlink()  # 古い鍵：控えが無い
    memory_keyring.calls.clear()
    code, out, err = run(["credentials", "check", "a"], tmp_path, tty=False)
    assert code == 0 and err == ""
    assert "ログインのパスワード：保存済み" in out and "enable パスワード：保存済み" in out
    assert PASSWORD not in out and ENABLE not in out
    assert sorted(memory_keyring.calls) == [("get", SERVICE, "cred/a/enable"), ("get", SERVICE, "cred/a/login")]  # b は読まない
    listed = run(["credentials", "list", "--json"], tmp_path, tty=False)[1]
    states = {row["name"]: row["secrets"] for row in json.loads(listed)["credentials"]}
    assert states == {"a": {"login": "saved", "enable": "saved"}, "b": {"login": "unknown"}}  # 読んだ分だけ控えが直る


def test_check_says_missing_when_the_key_was_deleted_elsewhere(tmp_path: Path, memory_keyring):
    book = _book(tmp_path)
    book.add("a", "admin", "password", PASSWORD)
    memory_keyring.items.clear()  # ほかのアプリで消した
    code, out, _ = run(["credentials", "check", "a"], tmp_path, tty=False)
    assert code == 0 and "ログインのパスワード：未設定" in out
    assert json.loads(run(["credentials", "list", "--json"], tmp_path, tty=False)[1])["credentials"][0]["secrets"] == {"login": "missing"}


def test_check_exit_codes(tmp_path: Path, memory_keyring):
    _book(tmp_path).add("a", "admin", "password", PASSWORD)
    code, out, err = run(["credentials", "check", "nothing"], tmp_path, tty=False)
    assert code == 2 and out == "" and "ありません" in err
    memory_keyring.fail_on.add("cred/a/login")
    code, out, err = run(["credentials", "check", "a"], tmp_path, tty=False)
    assert code == 1 and out == "" and PASSWORD not in err
    (tmp_path / "credentials.toml").write_text("not toml [[[", encoding="utf-8")
    assert run(["credentials", "check", "a"], tmp_path, tty=False)[0] == 1


def test_the_usage_error_lists_check(tmp_path: Path):
    code, _, err = run(["credentials"], tmp_path, tty=False)
    assert code == 2 and "list・check・add・set-password・remove" in err


def test_list_when_empty_and_when_the_file_is_broken(tmp_path: Path):
    assert run(["credentials", "list"], tmp_path, tty=False)[:2] == (0, "資格情報はありません\n")
    (tmp_path / "credentials.toml").write_text("not toml [[[", encoding="utf-8")
    code, out, err = run(["credentials", "list"], tmp_path, tty=False)
    assert code == 1 and out == "" and "credentials.toml" in err


# ---- 偽の端末と偽の伏せ読みで、足す・入れ直す・消すが動く ----


def test_add_asks_twice_and_writes_the_file_without_the_secret(tmp_path: Path, memory_keyring):
    secrets = SecretScript(PASSWORD, PASSWORD, ENABLE, ENABLE)
    code, out, err = run(["credentials", "add", "本社コア用"], tmp_path, typed="admin\n\n", secrets=secrets)
    assert code == 0 and out == "" and "追加しました：本社コア用" in err
    assert PASSWORD not in err and ENABLE not in err
    assert len(secrets.prompts) == 4  # パスワード・確かめ・特権・確かめ
    text = (tmp_path / "credentials.toml").read_text("utf-8")
    assert PASSWORD not in text and ENABLE not in text
    assert tomllib.loads(text)["credential"] == [
        {"name": "本社コア用", "username": "admin", "auth": "password", "has_enable": True}]
    assert memory_keyring.items == {(SERVICE, "cred/本社コア用/login"): PASSWORD, (SERVICE, "cred/本社コア用/enable"): ENABLE}


def test_add_without_enable_and_with_a_key_file(tmp_path: Path, memory_keyring):
    secrets = SecretScript(PASSWORD, PASSWORD, "")  # 特権のパスワードは Enter だけ
    code, _, _ = run(["credentials", "add", "a"], tmp_path, typed="admin\npassword\n", secrets=secrets)
    assert code == 0 and (SERVICE, "cred/a/enable") not in memory_keyring.items
    secrets = SecretScript("", "")  # パスフレーズなし・特権なし
    code, _, err = run(["credentials", "add", "k"], tmp_path, typed="ops\nkey_file\n/keys/id_example\n", secrets=secrets)
    assert code == 0, err
    item = [c for c in _book(tmp_path).list() if c.name == "k"][0]
    assert item.auth == "key_file" and item.key_file == "/keys/id_example"


def test_add_refuses_when_the_two_entries_differ_and_writes_nothing(tmp_path: Path, memory_keyring):
    secrets = SecretScript(PASSWORD, "Fake-Different-Pass")
    code, _, err = run(["credentials", "add", "a"], tmp_path, typed="admin\n\n", secrets=secrets)
    assert code == 2 and "違います" in err and PASSWORD not in err and "Fake-Different-Pass" not in err
    assert not (tmp_path / "credentials.toml").exists() and memory_keyring.items == {}
    secrets = SecretScript(PASSWORD, PASSWORD, ENABLE, "Fake-Different-Pass")  # 特権のパスワードが違う
    code, _, err = run(["credentials", "add", "a"], tmp_path, typed="admin\n\n", secrets=secrets)
    assert code == 2 and memory_keyring.items == {}


def test_add_refuses_bad_input_without_writing(tmp_path: Path, memory_keyring):
    cases = [
        (["credentials", "add", "a/b"], "admin\n\n", SecretScript(PASSWORD, PASSWORD, "")),  # 名前
        (["credentials", "add", "a"], "\n\n", SecretScript(PASSWORD, PASSWORD, "")),  # ユーザー名が空
        (["credentials", "add", "a"], "admin\n\n", SecretScript("", "")),  # パスワードが空
        (["credentials", "add", "a"], "admin\nbogus\n", SecretScript()),  # 認証の種類
        (["credentials", "add", "a"], "admin\n", SecretScript()),  # 入力が途中で終わる
    ]
    for argv, typed, secrets in cases:
        code, _, err = run(argv, tmp_path, typed=typed, secrets=secrets)
        assert code == 2, (argv, err)
    assert memory_keyring.items == {} and not (tmp_path / "credentials.toml").exists()


def test_add_refuses_a_name_that_exists(tmp_path: Path, memory_keyring):
    _book(tmp_path).add("a", "admin", "password", PASSWORD)
    code, _, err = run(["credentials", "add", "A"], tmp_path, typed="admin\n\n",
                       secrets=SecretScript("Fake-Other-Pass-9", "Fake-Other-Pass-9", ""))
    assert code == 2 and "同じ名前" in err
    assert memory_keyring.items == {(SERVICE, "cred/a/login"): PASSWORD}  # 元のまま


def test_set_password_replaces_the_login_password_and_enable(tmp_path: Path, memory_keyring):
    _book(tmp_path).add("a", "admin", "password", PASSWORD)
    code, _, err = run(["credentials", "set-password", "a"], tmp_path, secrets=SecretScript("Fake-New-Pass-4", "Fake-New-Pass-4"))
    assert code == 0 and "入れ直しました" in err and "Fake-New-Pass-4" not in err
    assert memory_keyring.items[(SERVICE, "cred/a/login")] == "Fake-New-Pass-4"
    code, _, _ = run(["credentials", "set-password", "a", "--enable"], tmp_path, secrets=SecretScript(ENABLE, ENABLE))
    assert code == 0 and memory_keyring.items[(SERVICE, "cred/a/enable")] == ENABLE
    assert _book(tmp_path).get("a").has_enable
    code, _, _ = run(["credentials", "set-password", "a", "--enable"], tmp_path, secrets=SecretScript(""))  # 空で、持たない状態へ
    assert code == 0 and not _book(tmp_path).get("a").has_enable and (SERVICE, "cred/a/enable") not in memory_keyring.items


def test_set_password_refuses_differing_entries_an_empty_login_password_and_unknown_names(tmp_path: Path, memory_keyring):
    _book(tmp_path).add("a", "admin", "password", PASSWORD)
    code, _, _ = run(["credentials", "set-password", "a"], tmp_path, secrets=SecretScript("Fake-New-Pass-4", "x"))
    assert code == 2
    code, _, _ = run(["credentials", "set-password", "a"], tmp_path, secrets=SecretScript(""))
    assert code == 2  # ログインのパスワードは空にできない
    code, _, err = run(["credentials", "set-password", "none"], tmp_path, secrets=SecretScript())
    assert code == 2 and "ありません" in err
    assert memory_keyring.items == {(SERVICE, "cred/a/login"): PASSWORD}


def test_remove_needs_y_and_shows_the_devices_that_use_it(tmp_path: Path, memory_keyring):
    book = _book(tmp_path)
    book.add("a", "admin", "password", PASSWORD, enable=ENABLE)
    save_devices(tmp_path / "devices.json", DeviceList(roots=[Folder("本社")], devices=[
        Device("sw1", "192.0.2.10", "ssh", 22, None, "utf-8", None, ("本社",), credential="a")]))
    code, _, err = run(["credentials", "remove", "a"], tmp_path, typed="n\n")
    assert code == 2 and "sw1" in err and "消しませんでした" in err
    assert [c.name for c in book.list()] == ["a"]
    code, _, err = run(["credentials", "remove", "a"], tmp_path, typed="")  # 答えが読めない
    assert code == 2 and [c.name for c in book.list()] == ["a"]
    code, _, err = run(["credentials", "remove", "a"], tmp_path, typed="y\n")
    assert code == 0 and "消しました" in err
    assert book.list() == () and memory_keyring.items == {}


def test_remove_says_when_it_cannot_check_the_devices_in_use(tmp_path: Path, memory_keyring):
    _book(tmp_path).add("a", "admin", "password", PASSWORD)
    (tmp_path / "devices.json").write_text("not json", encoding="utf-8")
    code, _, err = run(["credentials", "remove", "a"], tmp_path, typed="n\n")
    assert code == 2 and "確認できません" in err and "使っている機器はありません" not in err
    assert "使っている機器があるかもしれません" in err


def test_remove_unknown_name(tmp_path: Path):
    code, _, err = run(["credentials", "remove", "none"], tmp_path, typed="y\n")
    assert code == 2 and "ありません" in err


def test_keyring_failure_is_exit_1_and_the_message_has_no_secret(tmp_path: Path, memory_keyring):
    memory_keyring.fail_on = {"cred/a/login"}
    memory_keyring.fail_on_ops = {"set"}
    code, _, err = run(["credentials", "add", "a"], tmp_path, typed="admin\n\n",
                       secrets=SecretScript(PASSWORD, PASSWORD, ""))
    assert code == 1 and PASSWORD not in err and "cred/a/login" in err
    assert not (tmp_path / "credentials.toml").exists()


# ---- 秘密を受ける口は無い ----


@pytest.mark.parametrize("argv", [
    ["credentials", "add", "a", "--password", PASSWORD],
    ["credentials", "add", "a", "--secret", PASSWORD],
    ["credentials", "set-password", "a", PASSWORD],
    ["credentials", "set-password", "a", "--value", PASSWORD],
    ["credentials", "add", "a", "--enable-password", ENABLE],
])
def test_there_is_no_argument_that_takes_a_secret(tmp_path: Path, memory_keyring, argv):
    code, _, _ = run(argv, tmp_path)
    assert code == 2 and memory_keyring.items == {} and memory_keyring.calls == []  # 使い方の誤りで止まり、keyring に触れない
    assert not (tmp_path / "credentials.toml").exists()


def test_environment_variables_are_not_read_for_secrets(tmp_path: Path, memory_keyring):
    environ = {ENV_DATA: str(tmp_path), "COMMANDPILOT_PASSWORD": PASSWORD, "PASSWORD": PASSWORD}
    out, err = FakeTty(), io.StringIO()
    secrets = SecretScript("Fake-Typed-Pass-8", "Fake-Typed-Pass-8", "")
    code = main(["credentials", "add", "a"], environ=environ, stdout=out, stderr=err, stdin=FakeTty("admin\n\n"),
                secret_prompt=secrets)
    assert code == 0 and memory_keyring.items == {(SERVICE, "cred/a/login"): "Fake-Typed-Pass-8"}  # 打った値だけが入る


def test_the_default_secret_reader_is_getpass(monkeypatch):
    from commandpilot.cli import credentials_cmd

    seen: list[str] = []
    monkeypatch.setattr(credentials_cmd.getpass, "getpass", lambda prompt="": seen.append(prompt) or "typed")
    assert credentials_cmd.default_secret_prompt("パスワード：") == "typed" and seen == ["パスワード："]


# ---- 読み込み ----


def test_loading_the_cli_does_not_load_keyring():
    """CLI を読み込んだだけでは keyring を読み込まない（資格情報のサブコマンドを使うときだけ）。別のプロセスで確かめる。"""
    code = ("import sys\nimport commandpilot.cli.main\n"
            "assert 'keyring' not in sys.modules, 'keyring'\n"
            "assert 'commandpilot.settings.credentials.book' not in sys.modules\n"
            "assert 'commandpilot.settings.credentials.store' not in sys.modules\nprint('clean')")
    result = subprocess.run([sys.executable, "-I", "-c", code], cwd=ROOT, capture_output=True, text=True,
                            env={"PYTHONPATH": str(ROOT / "src"), "PATH": ""}, timeout=60)
    assert result.returncode == 0 and "clean" in result.stdout, result.stderr


def test_devices_list_does_not_load_keyring_either():
    code = ("import sys, io\nfrom commandpilot.cli.main import main\n"
            "main(['devices', 'list'], environ={'COMMANDPILOT_DATA': sys.argv[1]}, stdout=io.StringIO(), stderr=io.StringIO())\n"
            "assert 'keyring' not in sys.modules\nprint('clean')")
    import tempfile

    with tempfile.TemporaryDirectory() as folder:
        result = subprocess.run([sys.executable, "-I", "-c", code, folder], cwd=ROOT, capture_output=True, text=True,
                                env={"PYTHONPATH": str(ROOT / "src"), "PATH": ""}, timeout=60)
    assert result.returncode == 0 and "clean" in result.stdout, result.stderr
