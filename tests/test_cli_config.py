"""config export / config import の CLI（REQ-32。ADR-0006 決定4 の注記：画面と CLI に差を作らない）。値はすべて架空。keyring はメモリ。

入口の関数を直接呼ぶ。人の入力は、偽の端末（isatty が真の StringIO）と偽の伏せ読み（main の差し込み口。CLI の引数ではない）で渡す。
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from commandpilot.cli.main import _build_parser, main
from commandpilot.safety.transfer.exporting import export_config
from commandpilot.settings.credentials.book import load_credentials
from commandpilot.settings.devices import serial_folder
from commandpilot.settings.devices.store import load_devices
from commandpilot.settings.paths import ENV_DATA
from commandpilot.settings.transfer import bundle as bundles
from commandpilot.settings.transfer import cpconf
from tests.protected_support import sample_devices
from tests.transfer_support import (
    ENABLE_SECRET,
    FAST_KDF,
    LOGIN_SECRET,
    NOW,
    PASSPHRASE,
    PHRASE_SECRET,
    Home,
)

SECRETS = (LOGIN_SECRET, ENABLE_SECRET, PHRASE_SECRET, PASSPHRASE)


class FakeTty(io.StringIO):
    def isatty(self) -> bool:
        return True


class SecretScript:
    """伏せ読みの代わり。決めた答えを順に返し、聞かれた文を覚える。"""

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.answers.pop(0)


def run(argv: list[str], home: Home, *, typed: str = "", tty: bool = True, secrets: SecretScript | None = None,
        environ: dict[str, str] | None = None):
    out, err = (FakeTty() if tty else io.StringIO()), io.StringIO()
    stdin = FakeTty(typed) if tty else io.StringIO(typed)
    code = main(argv, environ={ENV_DATA: str(home.root), **(environ or {})}, stdout=out, stderr=err, stdin=stdin,
                secret_prompt=secrets if secrets is not None else SecretScript())
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return Home(tmp_path / "me", cli=True).fill()


@pytest.fixture
def exported(tmp_path: Path) -> Path:
    """別のパソコン（a）で書き出したファイル（パスワードなし・暗号化あり。速い強さ）。"""
    source = Home(tmp_path / "a").fill()
    return export_config(source.paths, tmp_path / "from-a.cpconf", bundles.DEFAULT_KINDS, PASSPHRASE,
                         audit=source.audit("gui"), store=source.store, now=NOW, kdf=FAST_KDF).path


@pytest.fixture
def exported_plain(tmp_path: Path) -> Path:
    source = Home(tmp_path / "a").fill()
    return export_config(source.paths, tmp_path / "plain-a.cpconf", bundles.DEFAULT_KINDS, None,
                         audit=source.audit("gui"), store=source.store, now=NOW).path


@pytest.fixture
def empty(tmp_path: Path) -> Home:
    return Home(tmp_path / "new", cli=True)


def assert_no_secret(*texts: str) -> None:
    for text in texts:
        for secret in SECRETS:
            assert secret not in text


# ---- 書き出し：端末でなければ 2 で、何も書かない ----
def test_export_without_a_tty_exits_2_and_writes_nothing(home: Home, tmp_path: Path, memory_keyring):
    secrets = SecretScript(PASSPHRASE, PASSPHRASE)
    target = tmp_path / "out.cpconf"
    calls = len(memory_keyring.calls)
    code, out, err = run(["config", "export", str(target)], home, typed="y\ny\n", tty=False, secrets=secrets)
    assert code == 2 and out == "" and "端末" in err
    assert not target.exists() and secrets.prompts == []  # 合言葉を聞きもしない
    assert len(memory_keyring.calls) == calls  # 保管庫にも触れない
    assert "config_exported" not in home.world.audit_kinds()


def test_export_with_only_one_side_a_tty_is_refused(home: Home, tmp_path: Path):
    out, err = io.StringIO(), io.StringIO()
    code = main(["config", "export", str(tmp_path / "o.cpconf")], environ={ENV_DATA: str(home.root)}, stdout=out, stderr=err,
                stdin=FakeTty(""), secret_prompt=SecretScript(PASSPHRASE, PASSPHRASE))
    assert code == 2 and not (tmp_path / "o.cpconf").exists()


def test_the_passphrase_cannot_be_given_by_argument_environment_or_pipe(home: Home, tmp_path: Path):
    names = _config_names()
    assert not any("phrase" in name or "secret" in name or "key" in name for name in names)  # 合言葉を受ける引数は無い
    assert {name for name in names if "pass" in name} == {"--with-passwords", "with_passwords"}  # パスワードを入れるかどうかの印だけ
    target = tmp_path / "env.cpconf"
    environ = {"COMMANDPILOT_PASSPHRASE": PASSPHRASE, "COMMANDPILOT_CONFIG_PASSPHRASE": PASSPHRASE, "PASSPHRASE": PASSPHRASE}
    code, _, err = run(["config", "export", str(target)], home, typed=f"{PASSPHRASE}\n{PASSPHRASE}\n", tty=False, environ=environ)
    assert code == 2 and not target.exists()  # パイプ・環境変数では受けない
    assert_no_secret(err)


def _config_names() -> set[str]:
    import argparse

    for action in _build_parser()._actions:
        if isinstance(action, argparse._SubParsersAction):
            return {name.lower() for name in _all_names(action.choices["config"])}
    raise AssertionError


def _all_names(parser) -> set[str]:
    import argparse

    names: set[str] = set()
    for action in parser._actions:
        names.update(action.option_strings)
        if action.dest and action.dest != "help":
            names.add(action.dest)
        if isinstance(action, argparse._SubParsersAction):
            for name, sub in action.choices.items():
                names.add(name)
                names |= _all_names(sub)
    return names


# ---- 書き出し：TTY ----
def test_export_with_a_tty_writes_an_encrypted_file_without_passwords(home: Home, tmp_path: Path):
    target = tmp_path / "out.cpconf"
    secrets = SecretScript(PASSPHRASE, PASSPHRASE)
    code, out, err = run(["config", "export", str(target)], home, secrets=secrets)
    assert code == 0 and target.exists() and "書き出しました" in out
    assert "パスフレーズを忘れると" in err  # 忘れると開けないことを、書き出す前に知らせる
    assert len(secrets.prompts) == 2 and "入力は見えません" in secrets.prompts[0]
    header, content = cpconf.decode(target.read_bytes(), PASSPHRASE)
    assert header.encrypted and content["contents"] == ["devices", "credentials", "host_keys", "commands"]
    assert "passwords" not in content
    assert_no_secret(out, err, json.dumps(content, ensure_ascii=False))
    last = home.world.audit_entries()[-1]
    assert last["kind"] == "config_exported" and last["actor"]["entrance"] == "cli"
    assert last["payload"] == {"file": "out.cpconf", "contents": ["devices", "credentials", "host_keys", "commands"],
                               "encrypted": True}


def test_export_with_passwords_and_exclude(home: Home, tmp_path: Path):
    target = tmp_path / "pw.cpconf"
    code, out, err = run(["config", "export", str(target), "--with-passwords", "--exclude", "host_keys", "--exclude", "commands"],
                         home, secrets=SecretScript(PASSPHRASE, PASSPHRASE))
    assert code == 0
    content = cpconf.decode(target.read_bytes(), PASSPHRASE)[1]
    assert content["contents"] == ["devices", "credentials", "passwords"]
    assert content["passwords"]["lab-cred"]["login"] == LOGIN_SECRET
    assert_no_secret(out, err)  # 画面には出さない


def test_passwords_without_credentials_is_exit_2(home: Home, tmp_path: Path):
    code, _, err = run(["config", "export", str(tmp_path / "x.cpconf"), "--with-passwords", "--exclude", "credentials"], home,
                       secrets=SecretScript(PASSPHRASE, PASSPHRASE))
    assert code == 2 and not (tmp_path / "x.cpconf").exists() and "資格情報" in err


@pytest.mark.parametrize("answers", [(PASSPHRASE, "fake-different-phrase"), ("", ), ("short", "short"), ("bad\nphrase-long", "bad\nphrase-long")])
def test_a_wrong_or_empty_passphrase_exits_2_and_writes_nothing(home: Home, tmp_path: Path, answers):
    target = tmp_path / "w.cpconf"
    code, out, err = run(["config", "export", str(target)], home, secrets=SecretScript(*answers))
    assert code == 2 and not target.exists() and out == ""
    assert_no_secret(out, err)
    assert "config_exported" not in home.world.audit_kinds()


def test_no_encrypt_warns_and_needs_y(home: Home, tmp_path: Path):
    target = tmp_path / "plain.cpconf"
    secrets = SecretScript()
    code, out, err = run(["config", "export", str(target), "--no-encrypt"], home, typed="y\n", secrets=secrets)
    assert code == 0 and "中身がそのまま読めます" in err and secrets.prompts == []
    document = json.loads(target.read_text("utf-8"))
    assert document["encrypted"] is False and document["data"]["contents"][0] == "devices"
    assert home.world.audit_entries()[-1]["payload"]["encrypted"] is False
    other = tmp_path / "plain2.cpconf"
    code, _, err = run(["config", "export", str(other), "--no-encrypt"], home, typed="n\n")
    assert code == 2 and not other.exists() and "何も書いていません" in err


def test_an_existing_file_needs_y_to_be_overwritten(home: Home, tmp_path: Path):
    target = tmp_path / "keep.cpconf"
    target.write_text("old content", encoding="utf-8")
    code, _, err = run(["config", "export", str(target)], home, typed="n\n", secrets=SecretScript(PASSPHRASE, PASSPHRASE))
    assert code == 2 and target.read_text("utf-8") == "old content" and "もうあります" in err
    code, _, _ = run(["config", "export", str(target)], home, typed="y\n", secrets=SecretScript(PASSPHRASE, PASSPHRASE))
    assert code == 0 and target.read_text("utf-8") != "old content"


def test_export_json_shape(home: Home, tmp_path: Path):
    target = tmp_path / "j.cpconf"
    code, out, _ = run(["config", "export", str(target), "--json"], home, secrets=SecretScript(PASSPHRASE, PASSPHRASE))
    data = json.loads(out)
    assert code == 0 and set(data) == {"file", "contents", "encrypted", "missing_secrets", "size"}
    assert data["encrypted"] is True and data["contents"] == ["devices", "credentials", "host_keys", "commands"]
    assert Path(data["file"]).name == "j.cpconf"


# ---- 取り込み：端末でなければ 2 ----
def test_import_with_an_encrypted_file_without_a_tty_exits_2_and_changes_nothing(empty: Home, exported: Path):
    secrets = SecretScript(PASSPHRASE)
    code, out, err = run(["config", "import", str(exported)], empty, typed=f"{PASSPHRASE}\nyes\n", tty=False, secrets=secrets)
    assert code == 2 and out == "" and "端末" in err and secrets.prompts == []
    assert not empty.paths.devices_file.exists() and not empty.world.audit_file.exists()


def test_a_dry_run_of_an_encrypted_file_without_a_tty_exits_2(empty: Home, exported: Path):
    code, _, err = run(["config", "import", str(exported), "--dry-run"], empty, tty=False)
    assert code == 2 and "パスフレーズは端末でだけ" in err


def test_import_without_a_tty_exits_2_even_for_a_file_that_changes_safety_values(empty: Home, exported_plain: Path):
    """取り込みはいつも端末が要る（保護された設定が変わるファイルでも、環境変数・パイプで通せない）。"""
    environ = {"COMMANDPILOT_APPROVAL_STAGE": "auto", "COMMANDPILOT_HOST_KEY_AUTO_ACCEPT": "1", "COMMANDPILOT_YES": "yes",
               "COMMANDPILOT_CONFIRM": "yes"}
    code, out, err = run(["config", "import", str(exported_plain)], empty, typed="yes\nyes\n", tty=False, environ=environ)
    assert code == 2 and out == "" and "端末" in err
    assert not empty.paths.devices_file.exists() and not empty.world.audit_file.exists() and not empty.paths.backup_dir.exists()


def test_a_dry_run_of_a_plain_file_needs_no_tty_and_writes_nothing(home: Home, exported_plain: Path):
    before = home.snapshot()
    code, out, err = run(["config", "import", str(exported_plain), "--dry-run"], home, tty=False)
    assert code == 0 and "ファイル：plain-a.cpconf" in out and "機器：" in out
    assert home.snapshot() == before and err == ""


def test_a_dry_run_of_an_encrypted_file_with_a_tty_shows_the_preview_and_writes_nothing(empty: Home, exported: Path):
    code, out, err = run(["config", "import", str(exported), "--dry-run"], empty, secrets=SecretScript(PASSPHRASE))
    assert code == 0 and "足す 3" in out and "core1" in out and "ホスト鍵の記録：足す 2" in out
    assert not empty.paths.devices_file.exists() and not empty.world.audit_file.exists() and not empty.paths.backup_dir.exists()
    assert_no_secret(out, err)


def test_dry_run_json_shape(home: Home, exported: Path):
    code, out, _ = run(["config", "import", str(exported), "--dry-run", "--json"], home, secrets=SecretScript(PASSPHRASE))
    data = json.loads(out)
    assert code == 0 and data["imported"] is False
    assert {"file", "encrypted", "contents", "devices", "folders", "credentials", "commands", "host_keys", "needs_confirm",
            "confirm"} <= set(data["preview"])
    assert data["preview"]["host_keys"]["same"] == 2 and data["preview"]["devices"]["unchanged"] == 3


# ---- 取り込み：TTY で yes ----
def test_import_with_a_tty_and_yes_imports_and_the_audit_entrance_is_cli(empty: Home, exported: Path):
    code, out, err = run(["config", "import", str(exported)], empty, typed="yes\n", secrets=SecretScript(PASSPHRASE))
    assert code == 0 and "取り込みました" in out
    assert load_devices(empty.paths.devices_file) == serial_folder.with_serial_folder(load_devices(Home(exported.parent / "a").paths.devices_file))  # REQ-80：「シリアル」は作り直される
    assert [c.name for c in load_credentials(empty.credentials_file)] == ["lab-cred", "key-cred"]
    assert "パスワードの無い資格情報" in out and "lab-cred" in out  # パスワード無しのファイル
    entries = empty.world.audit_entries()
    assert entries[0]["kind"] == "config_imported"
    assert {e["actor"]["entrance"] for e in entries} == {"cli"}
    assert "protected_setting_changed" in {e["kind"] for e in entries}
    assert list(empty.paths.backup_dir.glob("config-*.cpconf"))
    # 画面の確認の窓と同じ中身が、端末に出ている
    assert "変わる安全の設定" in err and "承認必須「危険」" in err and "足すホスト鍵の記録" in err
    assert_no_secret(out, err)


def test_the_confirmation_text_shows_before_and_after_and_the_warning(home: Home, exported: Path):
    # 手元は厳しい（全部「引き継ぐ」）。ファイルは緩い（東京の危険は承認しない・大阪は自動許可）
    home.world.write_devices(sample_devices())
    home.world.confirm_everything()
    code, out, err = run(["config", "import", str(exported)], home, typed="no\n", secrets=SecretScript(PASSPHRASE))
    assert code == 2 and "取り込みませんでした" in err
    assert "承認必須「危険」をオフにする" in err and "警告：" in err and "reload" in err  # 例と警告
    assert "承認必須にする（オン）" not in err or "承認必須にしない（オフ）" in err
    assert "SSH ホストキーが登録済みのものと異なっても自動で受け入れる" in err


@pytest.mark.parametrize("typed", ["", "y\n", "no\n", "YES\n", "yes please\n", "はい\n"])
def test_anything_but_yes_changes_nothing(home: Home, exported: Path, typed: str):
    before = home.snapshot()
    code, out, err = run(["config", "import", str(exported)], home, typed=typed, secrets=SecretScript(PASSPHRASE))
    assert code == 2 and "何も変えていません" in err
    assert home.snapshot() == before


def test_a_wrong_passphrase_exits_2_and_changes_nothing(home: Home, exported: Path):
    before = home.snapshot()
    code, out, err = run(["config", "import", str(exported)], home, typed="yes\n", secrets=SecretScript("fake-wrong-phrase"))
    assert code == 2 and "パスフレーズが違うか" in err and home.snapshot() == before
    assert "fake-wrong-phrase" not in err and "fake-wrong-phrase" not in out


def test_a_tampered_file_exits_2_and_changes_nothing(home: Home, exported: Path):
    document = json.loads(exported.read_bytes())
    document["data"] = ("B" if document["data"][0] != "B" else "C") + document["data"][1:]
    exported.write_text(json.dumps(document), encoding="utf-8")
    before = home.snapshot()
    code, _, err = run(["config", "import", str(exported)], home, typed="yes\n", secrets=SecretScript(PASSPHRASE))
    assert code == 2 and home.snapshot() == before and "書き換えられて" in err


def test_a_missing_or_broken_file_exits_2(home: Home, tmp_path: Path):
    code, _, err = run(["config", "import", str(tmp_path / "nothing.cpconf")], home, typed="yes\n")
    assert code == 2 and "ファイルがありません" in err
    broken = tmp_path / "broken.cpconf"
    broken.write_text("{not json", encoding="utf-8")
    code, _, err = run(["config", "import", str(broken)], home, typed="yes\n")
    assert code == 2 and "JSON" in err


def test_import_json_after_yes(empty: Home, exported: Path):
    code, out, err = run(["config", "import", str(exported), "--json"], empty, typed="yes\n", secrets=SecretScript(PASSPHRASE))
    data = json.loads(out)
    assert code == 0 and data["imported"] is True and data["outcome"]["steps"] == [
        "backup", "devices", "credentials", "commands", "host_keys"]
    assert {m["name"] for m in data["outcome"]["missing_passwords"]} == {"lab-cred"}
    assert "足す 3" in err  # 人が見る中身は標準エラーへ


def test_the_command_and_option_names_avoid_the_forbidden_words():
    """見張りの試験（保護された設定・ホスト鍵）が禁じている言葉を、config の命令・引数の名前に使っていない。"""
    names = _config_names()
    assert {"export", "import", "--dry-run", "--no-encrypt", "--with-passwords", "--exclude"} <= names
    for name in names:
        for word in ("approval", "approve", "stage", "safety", "protected", "auto-accept", "must", "permission", "allow", "trust",
                     "settings", "accept", "known", "host-key", "hostkey", "fingerprint", "replace"):
            assert word not in name.replace("_", "-"), (name, word)


@pytest.mark.parametrize("with_commands", [False, True])
@pytest.mark.parametrize("depth", [200, 900])
def test_a_deeply_nested_file_exits_2_with_a_reason_and_no_traceback(home: Home, tmp_path: Path, depth: int, with_commands: bool):
    from tests.transfer_support import write_deep_file

    file = write_deep_file(tmp_path / "deep.cpconf", depth, with_commands=with_commands)
    before = home.snapshot()
    for argv in (["config", "import", str(file), "--dry-run"], ["config", "import", str(file)]):
        code, out, err = run(argv, home, typed="yes\n")
        assert code == 2 and out == "" and "Traceback" not in err and "RecursionError" not in err
        assert err.strip() and ("深すぎ" in err or "読めません" in err)
    assert home.snapshot() == before


def test_error_texts_from_the_file_do_not_put_control_characters_on_the_terminal(empty: Home, tmp_path: Path):
    """ファイルの欄の名前に端末の制御文字（ESC など）があっても、誤りの文には出さない（合言葉を知らなくても読める見出しの検査で出る文）。"""
    hostile = tmp_path / "hostile.cpconf"
    hostile.write_text(json.dumps({"format": "commandpilot-config", "version": 1, "encrypted": True,
                                   "\u001b[2J\u001b[31mred": 1}), encoding="utf-8")
    for argv in (["config", "import", str(hostile), "--dry-run"], ["config", "import", str(hostile)]):
        code, out, err = run(argv, empty, typed="yes\n")
        assert code == 2 and "\x1b" not in err and "\x1b" not in out and "\\x1b[2J" in err


def test_the_help_of_config_set_lists_every_item_it_can_write(capsys):
    """案内に書いた項目と、本当に変えられる項目を食い違わせない（REQ-94 の件21）。"""
    from commandpilot.settings.comfort_edit import WRITABLE_FIELDS

    assert main(["config", "set", "--help"]) == 0
    text = "".join(capsys.readouterr().out.split())
    assert [name for name in WRITABLE_FIELDS if name not in text] == []
