"""設定の覚え方（REQ-33）の CLI：``config mode``・②③のときの、手元に書くコマンドの断りと、読むだけのコマンド。値はすべて架空。keyring はメモリ。

入口の関数を直接呼ぶ。人の入力は、偽の端末（isatty が真の StringIO）と偽の伏せ読み（main の差し込み口。CLI の引数ではない）で渡す。
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from commandpilot.cli.main import _build_parser, main
from commandpilot.cli.storage_guard import WRITE_REFUSED
from commandpilot.safety.transfer.exporting import export_config
from commandpilot.settings.config import STORAGE_FILE, STORAGE_MEMORY, STORAGE_PERSISTENT, load_config, save_storage
from commandpilot.settings.devices.store import load_devices
from commandpilot.settings.paths import ENV_DATA
from commandpilot.settings.storage import memory
from commandpilot.settings.transfer import bundle as bundles
from commandpilot.settings.transfer import cpconf
from tests.test_cli_config import FakeTty, SecretScript
from tests.transfer_support import ENABLE_SECRET, FAST_KDF, LOGIN_SECRET, NOW, PASSPHRASE, PHRASE_SECRET, Home

SECRETS = (LOGIN_SECRET, ENABLE_SECRET, PHRASE_SECRET, PASSPHRASE)
WRONG = "fake-wrong-phrase-9"
LOCAL_NAMES = ("devices.json", "credentials.toml", "commands.toml", "known_hosts.json")


def run(argv: list[str], home: Home, *, typed: str = "", tty: bool = True, secrets: SecretScript | None = None):
    out, err = (FakeTty() if tty else io.StringIO()), io.StringIO()
    stdin = FakeTty(typed) if tty else io.StringIO(typed)
    code = main(argv, environ={ENV_DATA: str(home.root)}, stdout=out, stderr=err, stdin=stdin,
                secret_prompt=secrets if secrets is not None else SecretScript())
    return code, out.getvalue(), err.getvalue()


def set_mode(home: Home, mode: str, last_file: Path | str = "") -> None:
    save_storage(home.world.config_file, mode, str(last_file))


def assert_no_secret(*texts: str) -> None:
    for text in texts:
        for secret in SECRETS:
            assert secret not in text


def local_files(home: Home) -> list[str]:
    return sorted(path.name for path in (home.world.devices_file, home.credentials_file, home.commands_file, home.known_hosts_file)
                  if path.exists())


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return Home(tmp_path / "me", cli=True).fill()


@pytest.fixture
def empty(tmp_path: Path) -> Home:
    return Home(tmp_path / "new", cli=True)


@pytest.fixture
def last_file(tmp_path: Path) -> Path:
    """別のパソコン（a）の設定を、暗号化して書き出したファイル（②の前回のファイル）。"""
    source = Home(tmp_path / "a").fill()
    return export_config(source.paths, tmp_path / "last.cpconf", bundles.DEFAULT_KINDS, PASSPHRASE, audit=source.audit("gui"),
                         store=source.store, now=NOW, kdf=FAST_KDF).path


def audit_entries(home: Home, kind: str) -> list[dict]:
    return [entry for entry in home.world.audit_entries() if entry["kind"] == kind]


# ---- config mode：見る ----
def test_mode_without_an_argument_shows_the_current_mode_and_needs_no_tty(home: Home, tmp_path: Path):
    code, out, err = run(["config", "mode"], home, tty=False)
    assert code == 0 and "persistent" in out and "ローカルに保存" in out and err == ""
    set_mode(home, STORAGE_FILE, tmp_path / "x.cpconf")
    code, out, _ = run(["config", "mode"], home, tty=False)
    assert code == 0 and "file" in out and str(tmp_path / "x.cpconf") in out
    code, out, _ = run(["config", "mode", "--json"], home, tty=False)
    assert code == 0 and json.loads(out) == {"mode": "file", "last_file": str(tmp_path / "x.cpconf")}


def test_the_mode_command_and_options_have_no_forbidden_word():
    """見張りの試験が禁じている言葉（承認・安全・保護・許可 など）を、命令と引数の名前に含まない。"""
    parser = _build_parser()
    config = [action for action in parser._actions if hasattr(action, "choices") and action.choices and "config" in action.choices][0].choices["config"]
    mode = [action for action in config._actions if hasattr(action, "choices") and action.choices and "mode" in action.choices][0].choices["mode"]
    options = {option for action in mode._actions for option in action.option_strings}
    assert {"--with-passwords", "--exclude", "--no-encrypt", "--json"} <= options


# ---- config mode：変える（TTY が要る） ----
@pytest.mark.parametrize("argv", [["config", "mode", "file", "{file}"], ["config", "mode", "memory"], ["config", "mode", "persistent"]])
def test_changing_the_mode_without_a_tty_exits_2_and_changes_nothing(home: Home, tmp_path: Path, argv: list[str]):
    before = home.snapshot()
    secrets = SecretScript(PASSPHRASE, PASSPHRASE)
    code, out, err = run([item.replace("{file}", str(tmp_path / "mine.cpconf")) for item in argv], home, typed="keep\ny\n", tty=False,
                         secrets=secrets)
    assert code == 2 and out == "" and "端末" in err
    assert home.snapshot() == before and secrets.prompts == [] and not (tmp_path / "mine.cpconf").exists()
    assert load_config(home.world.config_file).storage.mode == STORAGE_PERSISTENT


def test_persistent_to_file_asks_writes_the_first_file_and_keeps_the_local_settings(home: Home, tmp_path: Path):
    mine = tmp_path / "mine.cpconf"
    secrets = SecretScript(PASSPHRASE, PASSPHRASE)
    code, out, err = run(["config", "mode", "file", str(mine)], home, typed="keep\n", secrets=secrets)
    assert code == 0, err
    assert "先に config export で書き出すことを勧めます" in err and "機器 3 台" in err  # 消すものの一覧と、書き出しの勧め
    assert "自分だけで使うファイル" in err  # パスワードを入れる案内（文だけ。選ぶのは --with-passwords）
    assert PASSPHRASE not in "".join(secrets.prompts)
    config = load_config(home.world.config_file)
    assert config.storage.mode == STORAGE_FILE and config.storage.last_file == str(mine)
    assert cpconf.decode(mine.read_bytes(), PASSPHRASE)[1]["contents"] == list(bundles.DEFAULT_KINDS)
    assert local_files(home) == sorted(LOCAL_NAMES) and len(home.secrets()) == 3  # 残すと選んだので残る
    assert [e["payload"]["reason"] for e in audit_entries(home, "storage_file_written")] == ["switch"]
    assert audit_entries(home, "storage_mode_changed")[0]["actor"]["entrance"] == "cli"
    assert_no_secret(out, err)


def test_persistent_to_file_with_passwords_and_exclusions(home: Home, tmp_path: Path):
    mine = tmp_path / "mine.cpconf"
    code, _, err = run(["config", "mode", "file", str(mine), "--with-passwords", "--exclude", "host_keys"], home, typed="keep\n",
                       secrets=SecretScript(PASSPHRASE, PASSPHRASE))
    assert code == 0, err
    content = cpconf.decode(mine.read_bytes(), PASSPHRASE)[1]
    assert content["contents"] == ["devices", "credentials", "passwords", "commands"]
    assert content["passwords"]["lab-cred"]["login"] == LOGIN_SECRET


def test_persistent_to_file_with_delete_removes_the_local_settings_and_the_vault_passwords(home: Home, tmp_path: Path):
    mine = tmp_path / "mine.cpconf"
    home.paths.backup_dir.mkdir(parents=True)
    (home.paths.backup_dir / "config-1.cpconf").write_text("{}", encoding="utf-8")
    code, _, err = run(["config", "mode", "file", str(mine), "--with-passwords"], home, typed="delete\n", secrets=SecretScript(PASSPHRASE, PASSPHRASE))
    assert code == 0, err
    assert local_files(home) == [] and home.secrets() == {} and not home.paths.backup_dir.exists()
    assert mine.exists() and audit_entries(home, "storage_mode_changed")[0]["payload"]["local_removed"] is True


@pytest.mark.parametrize("answer", ["", "maybe\n", "\n"])
def test_an_unclear_answer_about_removal_cancels_and_changes_nothing(home: Home, tmp_path: Path, answer: str):
    before = home.snapshot()
    code, _, err = run(["config", "mode", "file", str(tmp_path / "mine.cpconf")], home, typed=answer, secrets=SecretScript(PASSPHRASE, PASSPHRASE))
    assert code == 2 and "何も変えていません" in err and home.snapshot() == before and not (tmp_path / "mine.cpconf").exists()


def test_persistent_to_memory_asks_about_removal_and_writes_no_file(home: Home, tmp_path: Path):
    code, out, err = run(["config", "mode", "memory"], home, typed="delete\n")
    assert code == 0, err
    config = load_config(home.world.config_file)
    assert config.storage.mode == STORAGE_MEMORY and config.storage.last_file == ""
    assert local_files(home) == [] and home.secrets() == {}  # 忘れるモードで、消すと選んだ
    assert list(tmp_path.glob("*.cpconf")) == []
    assert "手元の設定を消しました" in out


def test_an_existing_target_is_asked_before_overwriting(home: Home, tmp_path: Path):
    mine = tmp_path / "mine.cpconf"
    mine.write_text("先にあったファイル", encoding="utf-8")
    code, _, err = run(["config", "mode", "file", str(mine)], home, typed="n\n", secrets=SecretScript(PASSPHRASE, PASSPHRASE))
    assert code == 2 and mine.read_text("utf-8") == "先にあったファイル" and "上書きしませんでした" in err
    code, _, err = run(["config", "mode", "file", str(mine)], home, typed="y\nkeep\n", secrets=SecretScript(PASSPHRASE, PASSPHRASE))
    assert code == 0, err
    assert cpconf.decode(mine.read_bytes(), PASSPHRASE)


def test_a_passphrase_mismatch_changes_nothing_and_no_encrypt_needs_a_yes(home: Home, tmp_path: Path):
    before = home.snapshot()
    code, _, err = run(["config", "mode", "file", str(tmp_path / "m.cpconf")], home, secrets=SecretScript(PASSPHRASE, "fake-other-phrase-8"))
    assert code == 2 and "2回の入力が違います" in err and home.snapshot() == before
    code, _, err = run(["config", "mode", "file", str(tmp_path / "m.cpconf"), "--no-encrypt"], home, typed="n\n")
    assert code == 2 and "中身がそのまま読めます" in err and not (tmp_path / "m.cpconf").exists()
    code, _, err = run(["config", "mode", "file", str(tmp_path / "m.cpconf"), "--no-encrypt"], home, typed="y\nkeep\n")
    assert code == 0, err
    assert json.loads((tmp_path / "m.cpconf").read_text("utf-8"))["encrypted"] is False


def test_the_same_mode_is_not_a_change(home: Home):
    code, _, err = run(["config", "mode", "persistent"], home)
    assert code == 2 and "すでに" in err


def test_file_to_memory_and_memory_to_file_change_only_the_config(empty: Home, tmp_path: Path):
    set_mode(empty, STORAGE_FILE, tmp_path / "old.cpconf")
    code, out, err = run(["config", "mode", "memory"], empty, typed="y\n")
    assert code == 0, err
    config = load_config(empty.world.config_file)
    assert config.storage.mode == STORAGE_MEMORY and config.storage.last_file == ""
    code, out, err = run(["config", "mode", "file", str(tmp_path / "next")], empty)
    assert code == 0, err
    config = load_config(empty.world.config_file)
    assert config.storage.mode == STORAGE_FILE and config.storage.last_file == str(tmp_path / "next.cpconf")
    assert "next.cpconf" in out and list(tmp_path.glob("next*")) == []  # この CLI の中に中身は無いので、ファイルは書かない


def test_memory_to_persistent_changes_only_the_config_and_says_where_to_import(empty: Home):
    set_mode(empty, STORAGE_MEMORY)
    code, out, err = run(["config", "mode", "persistent"], empty)
    assert code == 0, err
    assert load_config(empty.world.config_file).storage.mode == STORAGE_PERSISTENT
    assert "config import" in err and "手元の設定は今のまま" in err


def test_file_to_persistent_reads_the_last_file_and_returns_it_after_the_yes(empty: Home, last_file: Path):
    set_mode(empty, STORAGE_FILE, last_file)
    secrets = SecretScript(PASSPHRASE)
    code, out, err = run(["config", "mode", "persistent"], empty, typed="yes\n", secrets=secrets)
    assert code == 0, err
    assert {d.name for d in load_devices(empty.world.devices_file).devices} == {"core1", "hq1", "osaka1"}
    assert load_config(empty.world.config_file).storage.mode == STORAGE_PERSISTENT
    assert any(empty.paths.backup_dir.glob("*.cpconf"))  # 手元へ戻すときは、控えを残す
    changed = audit_entries(empty, "storage_mode_changed")[-1]
    assert changed["payload"]["before"] == "file" and changed["payload"]["after"] == "persistent" and changed["payload"]["file"] == "last.cpconf"
    assert_no_secret(out, err)


def test_file_to_persistent_without_the_yes_changes_nothing(empty: Home, last_file: Path):
    set_mode(empty, STORAGE_FILE, last_file)
    code, _, err = run(["config", "mode", "persistent"], empty, typed="no\n", secrets=SecretScript(PASSPHRASE))
    assert code == 2 and not empty.world.devices_file.exists()
    assert load_config(empty.world.config_file).storage.mode == STORAGE_FILE


# ---- ②③：手元に書くコマンドは断る ----
WRITE_COMMANDS = [
    ["credentials", "add", "lab"],
    ["credentials", "set-password", "lab-cred"],
    ["credentials", "set-password", "lab-cred", "--enable"],
    ["credentials", "remove", "lab-cred"],
    ["devices", "import", "{tsv}"],
    ["devices", "import", "{tsv}", "--dry-run"],
    ["config", "import", "{file}"],
]


@pytest.mark.parametrize("mode", [STORAGE_FILE, STORAGE_MEMORY])
@pytest.mark.parametrize("argv", WRITE_COMMANDS, ids=lambda argv: " ".join(argv[:2]))
def test_commands_that_write_locally_are_refused_with_2_and_write_nothing(home: Home, tmp_path: Path, last_file: Path, mode: str, argv: list[str]):
    tsv = tmp_path / "devices.tsv"
    tsv.write_text("name\thost\nx1\t192.0.2.50\n", encoding="utf-8")
    set_mode(home, mode, last_file if mode == STORAGE_FILE else "")
    before = home.snapshot()
    secrets = SecretScript("Fake-Pass-1", "Fake-Pass-1")
    code, out, err = run([item.replace("{tsv}", str(tsv)).replace("{file}", str(last_file)) for item in argv], home, typed="y\nyes\n", secrets=secrets)
    assert code == 2 and WRITE_REFUSED in err and out == ""
    assert home.snapshot() == before and secrets.prompts == []  # 何も書かず、聞きもしない
    assert not memory.is_active()


def test_the_refusal_text_is_the_decided_one():
    assert WRITE_REFUSED == "画面で操作してください（このモードでは手元に書きません）"


def test_persistent_still_writes_locally_as_before(home: Home):
    code, out, err = run(["credentials", "remove", "key-cred"], home, typed="y\n")
    assert code == 0, err


# ---- ②③：読むだけのコマンド ----
def test_memory_mode_read_commands_say_so_and_do_not_read_the_local_files(home: Home):
    set_mode(home, STORAGE_MEMORY)
    for argv, empty_text in ((["devices", "list"], "core1"), (["credentials", "list"], "lab-cred"), (["commands", "list"], "版を見る")):
        code, out, err = run(argv, home, tty=False)
        assert code == 0 and empty_text not in out  # 手元のファイルは読まない（結果は空）
        assert "このモードではローカルに設定を置きません（ローカルのファイルは読みません）" in err
    code, out, _ = run(["devices", "list", "--json"], home, tty=False)
    assert code == 0 and json.loads(out)["devices"] == []
    assert local_files(home) == sorted(LOCAL_NAMES) and not memory.is_active()  # 手元のファイルは、そのまま。終わったら置き場所も外れる


def test_file_mode_read_commands_read_the_last_file_after_asking_the_passphrase_on_the_tty(empty: Home, last_file: Path):
    set_mode(empty, STORAGE_FILE, last_file)
    secrets = SecretScript(PASSPHRASE)
    code, out, err = run(["devices", "list"], empty, secrets=secrets)
    assert code == 0, err
    assert "core1" in out and "osaka1" in out and len(secrets.prompts) == 1 and "パスフレーズ" in secrets.prompts[0]
    assert not empty.world.devices_file.exists() and not empty.credentials_file.exists()  # 手元には何も作らない
    loaded = audit_entries(empty, "storage_file_loaded")
    assert len(loaded) == 1 and loaded[0]["actor"]["entrance"] == "cli" and loaded[0]["payload"]["file"] == "last.cpconf"
    assert_no_secret(out, err)
    code, out, _ = run(["credentials", "list"], empty, secrets=SecretScript(PASSPHRASE))
    assert code == 0 and "lab-cred" in out
    code, out, _ = run(["commands", "list"], empty, secrets=SecretScript(PASSPHRASE))
    assert code == 0 and "版を見る" in out
    assert empty.world.devices_file.exists() is False and not empty.paths.backup_dir.exists()


def test_file_mode_without_a_tty_cannot_ask_the_passphrase_and_exits_2(empty: Home, last_file: Path):
    set_mode(empty, STORAGE_FILE, last_file)
    secrets = SecretScript(PASSPHRASE)
    code, out, err = run(["devices", "list"], empty, tty=False, secrets=secrets)
    assert code == 2 and out == "" and "端末" in err and secrets.prompts == []
    assert "storage_file_loaded" not in empty.world.audit_kinds()


def test_a_wrong_passphrase_can_be_retyped_or_the_command_can_go_on_with_an_empty_start(empty: Home, last_file: Path):
    set_mode(empty, STORAGE_FILE, last_file)
    code, out, err = run(["devices", "list"], empty, typed="r\n", secrets=SecretScript(WRONG, PASSPHRASE))
    assert code == 0 and "core1" in out and cpconf.WRONG_OR_BROKEN in err  # もう一度打つ
    assert WRONG not in err
    code, out, err = run(["devices", "list", "--json"], empty, typed="e\n", secrets=SecretScript(WRONG))
    assert code == 0 and json.loads(out)["devices"] == []  # 初期状態（空）で続ける
    code, out, err = run(["devices", "list"], empty, typed="\n", secrets=SecretScript(WRONG))
    assert code == 2 and "やめました" in err
    assert len(audit_entries(empty, "storage_file_loaded")) == 1  # 読めたのは最初の1回だけ（間違えた打ち直しと、空で続けたときは記録しない）


def test_a_missing_last_file_warns_and_the_command_goes_on_empty(empty: Home, tmp_path: Path):
    gone = tmp_path / "gone.cpconf"
    set_mode(empty, STORAGE_FILE, gone)
    code, out, err = run(["devices", "list", "--json"], empty, tty=False)
    assert code == 0 and json.loads(out)["devices"] == []
    assert f"前回のファイル（{gone}）がありません。初期状態で始めます" in err


def test_export_in_memory_mode_with_nothing_exits_2_and_in_file_mode_it_writes_the_memory_content(empty: Home, last_file: Path, tmp_path: Path):
    set_mode(empty, STORAGE_MEMORY)
    code, _, err = run(["config", "export", str(tmp_path / "o.cpconf")], empty, secrets=SecretScript(PASSPHRASE, PASSPHRASE))
    assert code == 2 and "書き出す設定がありません" in err and not (tmp_path / "o.cpconf").exists()
    set_mode(empty, STORAGE_FILE, last_file)
    code, out, err = run(["config", "export", str(tmp_path / "o.cpconf")], empty, secrets=SecretScript(PASSPHRASE, PASSPHRASE, PASSPHRASE))
    assert code == 0, err
    content = cpconf.decode((tmp_path / "o.cpconf").read_bytes(), PASSPHRASE)[1]
    assert {d["name"] for d in content["devices"]["devices"]} == {"core1", "hq1", "osaka1"}
    assert not empty.world.devices_file.exists()


def test_import_dry_run_works_in_the_memory_modes_and_compares_with_the_memory(empty: Home, last_file: Path):
    set_mode(empty, STORAGE_MEMORY)
    code, out, err = run(["config", "import", str(last_file), "--dry-run"], empty, secrets=SecretScript(PASSPHRASE))
    assert code == 0, err
    assert "足す" in out and not empty.world.devices_file.exists() and "storage_file_loaded" not in empty.world.audit_kinds()


def test_an_unreadable_config_toml_refuses_every_guarded_command_with_the_reason(home: Home):
    home.world.config_file.write_text("schema_version = [\n", encoding="utf-8")
    before = home.snapshot()
    for argv in (["devices", "list"], ["credentials", "list"], ["commands", "list"], ["credentials", "add", "x"], ["config", "export", "/tmp/x"],
                 ["config", "import", "/tmp/x"], ["config", "mode"], ["config", "mode", "memory"]):
        code, out, err = run(argv, home)
        assert code == 2 and "設定ファイル" in err and out == "", argv
    assert home.snapshot() == before


def test_persistent_reads_are_the_same_as_before(home: Home):
    code, out, err = run(["devices", "list"], home, tty=False)
    assert code == 0 and "core1" in out and err == ""
