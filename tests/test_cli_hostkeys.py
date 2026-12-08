"""hostkeys list / accept / replace / remove の CLI（REQ-34。ADR-0027 決定6・ADR-0006 決定4 の注記）。偽の SSH サーバーは 127.0.0.1。値はすべて架空。

- accept：TTY で yes を打ったときだけ記録し、入口 cli の host_key_accepted を監査ログに残す。打ち間違えると記録しない
- 踏み台の先：保管庫のパスワードで踏み台にログインする。パスワードが無ければ、端末で伏せて聞く（伏せる関数にだけ聞き、出力のどこにも出さない）
- 最後の機器にはログインしない（シェルも開かず、何も送らない）
- TTY でなければ、踏み台にも機器にも1回もつながずに終了コード 2
- replace：機器の名前を打ったときだけ差し替え、入口 cli の host_key_replaced を残す。3回間違えたら何も変えない
- remove：機器の名前を打ったときだけ消え、host_key_removed を残す。見せたあとに記録が変わっていたら消さない
"""

from __future__ import annotations

import getpass
import io
import json
from pathlib import Path

import pytest

from commandpilot.cli import confirm_tty
from commandpilot.cli.main import _build_parser, main
from commandpilot.safety.hostkeys import operations as ops
from commandpilot.settings.credentials.book import Credential, save_credentials
from commandpilot.settings.credentials.naming import credential_username
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import save_devices
from commandpilot.settings.paths import ENV_DATA
from commandpilot.terminal.known_hosts import KnownHostsError, load_known_hosts
from commandpilot.terminal.link import host_key_info_from_pkey
from tests.cli_edit_support import FakeTty, SecretScript, audit_entries, last_audit, run
from tests.terminal.fake_ssh_hosts import PASSWORD, USERNAME, FakeSshHost, make_key
from tests.transfer_support import Home

ENV_YES = {"COMMANDPILOT_YES": "yes", "COMMANDPILOT_CONFIRM": "yes", "YES": "yes"}


def device(name: str, server: FakeSshHost, **kw) -> Device:
    base = dict(kind="ssh", username=USERNAME, encoding="utf-8", hostname=None)
    base.update(kw)
    return Device(name=name, host="127.0.0.1", port=server.port, folder=("検証",), **base)


class Lab:
    """置き場所（CLI 用）と偽のサーバー（直接の機器・踏み台・踏み台の先の機器）。"""

    def __init__(self, tmp_path: Path, *, vault: bool = True, jump_methods: tuple[str, ...] = ("password",), **jump_options) -> None:
        self.home = Home(tmp_path / "me", cli=True)
        self.solo = FakeSshHost()
        self.jump = FakeSshHost(relay=True, methods=jump_methods, **jump_options)
        self.inner = FakeSshHost()
        self.servers = (self.solo, self.jump, self.inner)
        credential = "jump-cred" if vault else None
        devices = DeviceList(roots=[Folder("検証")], devices=[
            device("solo", self.solo),
            device("jump1", self.jump, credential=credential),
            device("inner", self.inner, jump_hosts=("jump1",)),
            Device(name="telnet1", host="192.0.2.30", kind="telnet", port=23, username=None, encoding="utf-8", hostname=None,
                   folder=("検証",)),
        ])
        save_devices(self.home.world.devices_file, devices)
        if vault:
            save_credentials(self.home.credentials_file, (Credential("jump-cred", USERNAME, "password", None, False),))
            self.home.store.set(credential_username("jump-cred", "login"), PASSWORD)
        self.known = self.home.known_hosts_file

    def close(self) -> None:
        for server in self.servers:
            server.close()

    def target(self, server: FakeSshHost) -> str:
        return f"127.0.0.1:{server.port}"

    def records(self) -> dict[str, dict]:
        return self.home.known_hosts()

    def connections(self) -> int:
        return sum(server.connections for server in self.servers)

    def record(self, server: FakeSshHost, name: str | None = None) -> None:
        """人が受け入れた状態を作る（既存の口。テストの準備）。"""
        from tests.terminal.fake_ssh_hosts import record_host_key

        record_host_key(self.known, server, device=name)


@pytest.fixture
def lab(tmp_path: Path):
    made = Lab(tmp_path)
    yield made
    made.close()


def fingerprint(server: FakeSshHost) -> str:
    return host_key_info_from_pkey(server.host_key).fingerprint


def entries(lab: Lab, kind: str) -> list[dict]:
    return [e for e in audit_entries(lab.home.world) if e["kind"] == kind]


# ---- list ----
def test_list_shows_the_records_and_writes_nothing(lab: Lab):
    lab.record(lab.solo, "solo")
    before = lab.known.read_bytes()
    code, out, err = run(["hostkeys", "list"], lab.home, tty=False)
    assert code == 0 and lab.target(lab.solo) in out and "solo" in out and fingerprint(lab.solo) in out
    code, out, err = run(["hostkeys", "list", "--json"], lab.home, tty=False)
    data = json.loads(out)["hosts"]
    assert [h["target"] for h in data] == [lab.target(lab.solo)] and data[0]["fingerprint"] == fingerprint(lab.solo)
    assert lab.known.read_bytes() == before and lab.connections() == 0


def test_list_with_no_records(lab: Lab):
    code, out, err = run(["hostkeys", "list"], lab.home, tty=False)
    assert code == 0 and "記録はありません" in out


# ---- accept ----
def test_accept_records_the_key_only_after_yes_and_leaves_a_cli_audit_record(lab: Lab):
    code, out, err = run(["hostkeys", "accept", "solo"], lab.home, typed="yes\n")
    assert code == 0, err
    assert fingerprint(lab.solo) in err and lab.target(lab.solo) in err  # 場所・指紋を出して確かめる
    record = lab.records()[lab.target(lab.solo)]
    assert record["fingerprint"] == fingerprint(lab.solo) and record["device"] == "solo"
    entry = last_audit(lab.home.world, "host_key_accepted")
    assert entry["actor"]["entrance"] == "cli"
    assert entry["payload"]["target"] == lab.target(lab.solo) and entry["payload"]["fingerprint"] == fingerprint(lab.solo)
    assert entry["payload"]["device"] == "solo"


def test_accept_does_not_log_in_or_open_a_shell_on_the_last_device(lab: Lab):
    assert run(["hostkeys", "accept", "solo"], lab.home, typed="yes\n")[0] == 0
    assert lab.solo.auth_log == [] and lab.solo.pty_requests == [] and bytes(lab.solo.received) == b""
    assert lab.solo.wait_for(lambda: lab.solo.active_transports() == 0)  # 鍵交換だけの接続も閉じている


@pytest.mark.parametrize("typed", ["", "\n", "y\n", "no\n", "YES\n", "yes sir\n"])
def test_accept_with_a_wrong_answer_records_nothing(lab: Lab, typed: str):
    code, out, err = run(["hostkeys", "accept", "solo"], lab.home, typed=typed)
    assert code == 2 and out == ""
    assert not lab.known.exists() and entries(lab, "host_key_accepted") == []


def test_accept_without_a_tty_never_connects_and_changes_nothing(lab: Lab):
    for device_name in ("solo", "inner"):
        code, out, err = run(["hostkeys", "accept", device_name], lab.home, typed="yes\nyes\n", tty=False, environ=ENV_YES)
        assert code == 2 and out == "" and ("TTY" in err or "端末" in err)
    assert lab.connections() == 0  # 踏み台にも機器にも1回もつながない
    assert not lab.known.exists() and not lab.home.world.audit_file.exists()


def test_accept_with_only_one_side_a_tty_is_refused_without_connecting(lab: Lab):
    for stdin, out in ((FakeTty("yes\n"), io.StringIO()), (io.StringIO("yes\n"), FakeTty())):
        err = io.StringIO()
        code = main(["hostkeys", "accept", "solo"], environ={ENV_DATA: str(lab.home.root)}, stdout=out, stderr=err, stdin=stdin,
                    secret_prompt=SecretScript())
        assert code == 2
    assert lab.connections() == 0 and not lab.known.exists()


def test_accept_an_already_recorded_key_has_nothing_to_do(lab: Lab):
    lab.record(lab.solo, "solo")
    before = lab.known.read_bytes()
    code, out, err = run(["hostkeys", "accept", "solo"], lab.home, typed="yes\n")
    assert code == 0 and "受け入れるものはありません" in out
    assert lab.known.read_bytes() == before and entries(lab, "host_key_accepted") == []


def test_accept_for_a_changed_key_points_to_replace_and_writes_nothing(lab: Lab):
    lab.record(lab.solo, "solo")
    lab.solo.replace_host_key(make_key("ecdsa"))
    before = lab.known.read_bytes()
    code, out, err = run(["hostkeys", "accept", "solo"], lab.home, typed="yes\n")
    assert code == 2 and "hostkeys replace solo" in err
    assert lab.known.read_bytes() == before


def test_accept_refuses_telnet_and_unknown_devices_without_connecting(lab: Lab):
    code, out, err = run(["hostkeys", "accept", "telnet1"], lab.home, typed="yes\n")
    assert code == 2 and "SSH" in err
    code, out, err = run(["hostkeys", "accept", "no-such"], lab.home, typed="yes\n")
    assert code == 2
    assert lab.connections() == 0 and not lab.known.exists()


def test_accept_with_a_broken_known_hosts_file_reports_it(lab: Lab):
    lab.known.parent.mkdir(parents=True, exist_ok=True)
    lab.known.write_text("{broken", "utf-8")
    code, out, err = run(["hostkeys", "accept", "solo"], lab.home, typed="yes\n")
    assert code == 1 and lab.known.read_text("utf-8") == "{broken" and lab.connections() == 0


# ---- 踏み台の先 ----
def test_accept_walks_through_a_jump_host_one_stage_at_a_time(lab: Lab):
    secrets = SecretScript()
    # 1回目：踏み台（1/2段目）の鍵。まだログインしない
    code, out, err = run(["hostkeys", "accept", "inner"], lab.home, typed="yes\n", secrets=secrets)
    assert code == 0, err
    assert "1/2段目" in err and fingerprint(lab.jump) in err
    assert set(lab.records()) == {lab.target(lab.jump)} and lab.jump.auth_log == []
    assert "もう一度 hostkeys accept inner" in err
    # 2回目：踏み台に保管庫のパスワードでログインして、先の機器（2/2段目）の鍵を取る
    code, out, err = run(["hostkeys", "accept", "inner"], lab.home, typed="yes\n", secrets=secrets)
    assert code == 0, err
    assert "2/2段目" in err and fingerprint(lab.inner) in err
    assert "password" in lab.jump.auth_log  # 踏み台にはログインした
    assert set(lab.records()) == {lab.target(lab.jump), lab.target(lab.inner)}
    assert lab.records()[lab.target(lab.inner)]["device"] == "inner"
    assert secrets.prompts == []  # 保管庫にあったので、人には聞かない
    # 最後の機器にはログインしない・シェルも開かない・何も送らない
    assert lab.inner.auth_log == [] and lab.inner.pty_requests == [] and bytes(lab.inner.received) == b""
    assert lab.jump.pty_requests == [] and bytes(lab.jump.received) == b""  # 踏み台でもシェルは開かない
    assert ("127.0.0.1", lab.inner.port) in lab.jump.forwards  # 先の機器へは、踏み台を通って届いた
    # 3回目：全部の段が記録済み
    code, out, err = run(["hostkeys", "accept", "inner"], lab.home, typed="yes\n", secrets=secrets)
    assert code == 0 and "受け入れるものはありません" in out
    accepted = [e["payload"]["device"] for e in entries(lab, "host_key_accepted")]
    assert accepted == ["jump1", "inner"]
    assert all(e["actor"]["entrance"] == "cli" for e in entries(lab, "host_key_accepted"))
    for server in lab.servers:
        assert server.wait_for(lambda s=server: s.active_transports() == 0)  # 開いた分は全部閉じている


def test_the_vault_password_never_appears_in_any_output(lab: Lab):
    lab.record(lab.jump, "jump1")
    secrets = SecretScript()
    code, out, err = run(["hostkeys", "accept", "inner"], lab.home, typed="yes\n", secrets=secrets)
    assert code == 0, err
    assert PASSWORD not in out and PASSWORD not in err
    assert PASSWORD not in "".join(secrets.prompts)
    assert PASSWORD not in lab.home.audit(entrance="cli").path.read_text("utf-8")


def test_without_a_tty_a_jump_host_is_not_logged_in_to(lab: Lab):
    lab.record(lab.jump, "jump1")
    before = lab.connections()
    code, out, err = run(["hostkeys", "accept", "inner"], lab.home, typed="yes\n", tty=False)
    assert code == 2
    assert lab.connections() == before and lab.jump.auth_log == []  # 踏み台にログインする前に断る


def test_a_missing_vault_password_is_asked_hidden_through_the_secret_function_only(tmp_path: Path):
    lab = Lab(tmp_path, vault=False)
    try:
        lab.record(lab.jump, "jump1")
        secrets = SecretScript(PASSWORD)
        code, out, err = run(["hostkeys", "accept", "inner"], lab.home, typed="yes\n", secrets=secrets)
        assert code == 0, err
        assert len(secrets.prompts) == 1 and "1/2段目" in secrets.prompts[0] and "見えません" in secrets.prompts[0]
        assert PASSWORD not in out and PASSWORD not in err and PASSWORD not in secrets.prompts[0]
        assert "password" in lab.jump.auth_log and lab.inner.auth_log == []
        assert lab.target(lab.inner) in lab.records()
    finally:
        lab.close()


def test_a_typed_password_is_never_read_from_stdin(tmp_path: Path):
    """パスワードは標準入力の行としては読まない（伏せる関数にだけ聞く）。標準入力にパスワードを置いても使われない。"""
    lab = Lab(tmp_path, vault=False)
    try:
        lab.record(lab.jump, "jump1")
        secrets = SecretScript("not-the-password")
        code, out, err = run(["hostkeys", "accept", "inner"], lab.home, typed=f"{PASSWORD}\nyes\n", secrets=secrets)
        assert code == 1  # 踏み台の認証に失敗した
        assert lab.target(lab.inner) not in lab.records()
    finally:
        lab.close()


def test_the_default_secret_function_is_getpass(monkeypatch):
    asked: list[str] = []
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": asked.append(prompt) or "hidden-value")
    assert confirm_tty.default_secret_prompt("何か：") == "hidden-value" and asked == ["何か："]
    term = confirm_tty.Terminal(FakeTty(), FakeTty(), io.StringIO())
    assert term.secret("もう1つ：") == "hidden-value"
    assert asked[-1] == "もう1つ："


def test_without_the_override_the_cli_asks_through_getpass(tmp_path: Path, monkeypatch):
    lab = Lab(tmp_path, vault=False)
    try:
        lab.record(lab.jump, "jump1")
        asked: list[str] = []
        monkeypatch.setattr(getpass, "getpass", lambda prompt="": asked.append(prompt) or PASSWORD)
        out, err = FakeTty(), io.StringIO()
        code = main(["hostkeys", "accept", "inner"], environ={ENV_DATA: str(lab.home.root)}, stdout=out, stderr=err,
                    stdin=FakeTty("yes\n"))  # secret_prompt を渡さない（既定）
        assert code == 0, err.getvalue()
        assert len(asked) == 1 and PASSWORD not in out.getvalue() and PASSWORD not in err.getvalue()
    finally:
        lab.close()


def test_keyboard_interactive_hidden_questions_are_read_hidden(tmp_path: Path):
    lab = Lab(tmp_path, vault=False, jump_methods=("keyboard-interactive",), questions=[[("Verification code:", False)]],
              answers=["Fake-Answer-One"])
    try:
        lab.record(lab.jump, "jump1")
        # 保管庫に無いので、keyboard-interactive の前にパスワードも聞かれる（none を送らないため。REQ-55）。空で答えて次の方式へ進む
        secrets = SecretScript("", "Fake-Answer-One")
        code, out, err = run(["hostkeys", "accept", "inner"], lab.home, typed="yes\n", secrets=secrets)
        assert code == 0, err
        assert len(secrets.prompts) == 2 and "見えません" in secrets.prompts[0] and "Verification code:" in secrets.prompts[1]
        assert "Fake-Answer-One" not in out and "Fake-Answer-One" not in err
        assert lab.jump.kbd_responses == [["Fake-Answer-One"]]
    finally:
        lab.close()


def test_a_failed_jump_login_stops_and_writes_nothing(lab: Lab):
    lab.record(lab.jump, "jump1")
    lab.jump.password = "Another-Pass9"  # 保管庫のパスワードが合わない
    before = lab.known.read_bytes()
    code, out, err = run(["hostkeys", "accept", "inner"], lab.home, typed="yes\n")
    assert code == 1 and "1/2段目" in err
    assert lab.known.read_bytes() == before and lab.inner.connections == 0


def test_a_jump_host_with_a_changed_key_is_reported_as_changed(lab: Lab):
    lab.record(lab.jump, "jump1")
    lab.record(lab.inner, "inner")
    lab.jump.replace_host_key(make_key("ecdsa"))
    code, out, err = run(["hostkeys", "accept", "inner"], lab.home, typed="yes\n")
    assert code == 2 and "hostkeys replace inner" in err and "1/2段目" in err
    # 差し替えは、その段（踏み台）の機器の名前を打つ
    code, out, err = run(["hostkeys", "replace", "inner"], lab.home, typed="inner\n")
    assert code == 2 and fingerprint(lab.jump) not in lab.records()[lab.target(lab.jump)]["fingerprint"]
    code, out, err = run(["hostkeys", "replace", "inner"], lab.home, typed="jump1\n")
    assert code == 0, err
    assert lab.records()[lab.target(lab.jump)]["fingerprint"] == fingerprint(lab.jump)
    assert last_audit(lab.home.world, "host_key_replaced")["payload"]["stage"].startswith("1/2段目")


# ---- replace ----
def changed_solo(lab: Lab) -> str:
    lab.record(lab.solo, "solo")
    old = lab.records()[lab.target(lab.solo)]["fingerprint"]
    lab.solo.replace_host_key(make_key("ecdsa"))
    return old


def test_replace_needs_the_device_name_and_leaves_a_cli_audit_record(lab: Lab):
    old = changed_solo(lab)
    code, out, err = run(["hostkeys", "replace", "solo"], lab.home, typed="  SOLO \n")  # 前後の空白と大文字・小文字は見ない
    assert code == 0, err
    assert old in err and fingerprint(lab.solo) in err  # 古い指紋と新しい指紋を並べる
    assert "なりすまし" in err  # 画面と同じ警告
    assert lab.records()[lab.target(lab.solo)]["fingerprint"] == fingerprint(lab.solo)
    entry = last_audit(lab.home.world, "host_key_replaced")
    assert entry["actor"]["entrance"] == "cli"
    assert entry["payload"]["old_fingerprint"] == old and entry["payload"]["fingerprint"] == fingerprint(lab.solo)
    assert entry["payload"]["device"] == "solo" and entry["payload"]["stage"].startswith("solo（")
    assert lab.solo.auth_log == [] and lab.solo.pty_requests == []  # ログインしない


def test_replace_allows_three_tries_then_changes_nothing(lab: Lab):
    old = changed_solo(lab)
    before = lab.known.read_bytes()
    code, out, err = run(["hostkeys", "replace", "solo"], lab.home, typed="a\nb\nc\nsolo\n")  # 3回間違えたので4回目は読まない
    assert code == 2 and lab.known.read_bytes() == before
    assert lab.records()[lab.target(lab.solo)]["fingerprint"] == old
    assert entries(lab, "host_key_replaced") == []


def test_replace_succeeds_on_the_third_try(lab: Lab):
    changed_solo(lab)
    code, out, err = run(["hostkeys", "replace", "solo"], lab.home, typed="a\nb\nsolo\n")
    assert code == 0, err
    assert lab.records()[lab.target(lab.solo)]["fingerprint"] == fingerprint(lab.solo)


@pytest.mark.parametrize("typed", ["", "\n", "yes\n", "\n\n\n"])
def test_replace_does_not_accept_yes_or_nothing(lab: Lab, typed: str):
    old = changed_solo(lab)
    code, out, err = run(["hostkeys", "replace", "solo"], lab.home, typed=typed)
    assert code == 2 and lab.records()[lab.target(lab.solo)]["fingerprint"] == old


def test_replace_without_a_tty_never_connects_and_changes_nothing(lab: Lab):
    changed_solo(lab)
    connections, before = lab.connections(), lab.known.read_bytes()
    code, out, err = run(["hostkeys", "replace", "solo"], lab.home, typed="solo\nsolo\n", tty=False, environ=ENV_YES)
    assert code == 2 and out == ""
    assert lab.connections() == connections and lab.known.read_bytes() == before


def test_replace_with_nothing_changed_or_not_yet_recorded(lab: Lab):
    lab.record(lab.solo, "solo")
    code, out, err = run(["hostkeys", "replace", "solo"], lab.home, typed="solo\n")
    assert code == 0 and "ありません" in out
    code, out, err = run(["hostkeys", "replace", "jump1"], lab.home, typed="jump1\n")  # まだ記録が無い段
    assert code == 2 and "hostkeys accept jump1" in err
    assert lab.target(lab.jump) not in lab.records()


def test_replace_writes_the_audit_record_before_the_known_hosts_file(lab: Lab):
    changed_solo(lab)
    before = lab.known.read_bytes()
    lab.home.world.audit_file.parent.mkdir(parents=True, exist_ok=True)
    lab.home.world.audit_file.write_text("broken line\n", "utf-8")  # 監査ログに書けない（鎖が切れている）
    code, out, err = run(["hostkeys", "replace", "solo"], lab.home, typed="solo\n")
    assert code == 1 and lab.known.read_bytes() == before  # 監査ログに書けなければ、記録は書かない


# ---- remove ----
def test_remove_needs_the_device_name_and_leaves_a_cli_audit_record(lab: Lab):
    lab.record(lab.solo, "solo")
    record = lab.records()[lab.target(lab.solo)]
    code, out, err = run(["hostkeys", "remove", "solo"], lab.home, typed="Solo\n")
    assert code == 0, err
    assert record["fingerprint"] in err and "警告が働かなくなります" in err
    assert lab.records() == {}
    entry = last_audit(lab.home.world, "host_key_removed")
    assert entry["actor"]["entrance"] == "cli"
    assert entry["payload"] == {"target": lab.target(lab.solo), "device": "solo", "key_type": record["key_type"],
                                "fingerprint": record["fingerprint"]}
    assert lab.connections() == 0  # つながない


def test_remove_by_host_and_port(lab: Lab):
    lab.record(lab.solo, None)  # 機器一覧を通さない接続の記録（機器名なし）
    target = lab.target(lab.solo)
    code, out, err = run(["hostkeys", "remove", target], lab.home, typed=f"{target}\n")
    assert code == 0, err
    assert lab.records() == {}
    assert last_audit(lab.home.world, "host_key_removed")["payload"]["device"] is None


@pytest.mark.parametrize("typed", ["", "\n", "yes\n", "other\n", "a\nb\nc\n"])
def test_remove_with_a_wrong_name_removes_nothing(lab: Lab, typed: str):
    lab.record(lab.solo, "solo")
    before = lab.known.read_bytes()
    code, out, err = run(["hostkeys", "remove", "solo"], lab.home, typed=typed)
    assert code == 2 and lab.known.read_bytes() == before and entries(lab, "host_key_removed") == []


def test_remove_without_a_tty_changes_nothing(lab: Lab):
    lab.record(lab.solo, "solo")
    before = lab.known.read_bytes()
    code, out, err = run(["hostkeys", "remove", "solo"], lab.home, typed="solo\n", tty=False, environ=ENV_YES)
    assert code == 2 and out == "" and lab.known.read_bytes() == before
    assert not lab.home.world.audit_file.exists() or entries(lab, "host_key_removed") == []


def test_remove_of_an_unknown_name_or_an_ambiguous_one_is_refused(lab: Lab):
    lab.record(lab.solo, "shared")
    lab.record(lab.inner, "shared")
    before = lab.known.read_bytes()
    assert run(["hostkeys", "remove", "nobody"], lab.home, typed="nobody\n")[0] == 2
    code, out, err = run(["hostkeys", "remove", "shared"], lab.home, typed="shared\n")
    assert code == 2 and lab.target(lab.solo) in err and lab.target(lab.inner) in err
    assert lab.known.read_bytes() == before


def test_remove_does_not_remove_a_record_that_changed_after_it_was_shown(lab: Lab):
    lab.record(lab.solo, "solo")
    shown = load_known_hosts(lab.known).get(lab.target(lab.solo))
    # 見せたあとで、記録が別の鍵に変わった（別のプロセス・人が差し替えた）
    from commandpilot.terminal.host_key_accept import _write
    from commandpilot.terminal.known_hosts import KnownHost, KnownHosts

    other = host_key_info_from_pkey(make_key("rsa"))
    changed = KnownHost(shown.target, other.key_type, other.key_base64, other.fingerprint, shown.accepted_at, shown.device)
    _write(lab.known, KnownHosts({shown.target: changed}))
    before = lab.known.read_bytes()
    from commandpilot.safety.protected.confirmed import HOW_TTY
    from commandpilot.safety.protected.confirmed import human_confirmed as make_mark

    with pytest.raises(KnownHostsError):
        ops.remove(lab.known, shown, lab.home.audit("cli"), confirmed=make_mark(HOW_TTY))
    assert lab.known.read_bytes() == before and entries(lab, "host_key_removed") == []


def test_the_core_refuses_to_write_without_the_human_mark(lab: Lab):
    """中核の書く口は、確かめた印が無ければ何も書かない（印の形だけを真似た値でも通らない）。"""
    lab.record(lab.solo, "solo")
    shown = load_known_hosts(lab.known).get(lab.target(lab.solo))
    before = lab.known.read_bytes()
    from commandpilot.safety.protected.confirmed import Confirmed

    for mark in (None, "yes", True, Confirmed("tty"), Confirmed("tty", object())):
        with pytest.raises(ops.HostKeyOperationError) as raised:
            ops.remove(lab.known, shown, lab.home.audit("cli"), confirmed=mark)  # type: ignore[arg-type]
        assert raised.value.code == "confirmation_required"
    assert lab.known.read_bytes() == before and entries(lab, "host_key_removed") == []


# ---- モード②③・引数 ----
def test_modes_two_and_three_refuse_the_writing_commands(lab: Lab):
    from commandpilot.settings.config import STORAGE_MEMORY, save_storage

    save_storage(lab.home.world.config_file, STORAGE_MEMORY, "")
    for argv in (["hostkeys", "accept", "solo"], ["hostkeys", "replace", "solo"], ["hostkeys", "remove", "solo"]):
        code, out, err = run(argv, lab.home, typed="yes\nsolo\n")
        assert code == 2 and "画面で操作してください" in err
    assert lab.connections() == 0


def _names(parser) -> dict[str, set[str]]:
    import argparse

    action = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    hostkeys = action.choices["hostkeys"]
    sub = next(a for a in hostkeys._actions if isinstance(a, argparse._SubParsersAction))
    return {name: {opt for a in leaf._actions for opt in (*a.option_strings, a.dest) if opt not in ("help", "-h", "--help")}
            for name, leaf in sub.choices.items()}


def test_the_writing_commands_have_no_argument_for_a_fingerprint_a_name_or_a_yes():
    names = _names(_build_parser())
    assert set(names) == {"list", "accept", "replace", "remove"}
    assert names["accept"] == {"device"} and names["replace"] == {"device"}
    assert names["remove"] == {"ref"}
    for leaf in names.values():
        for name in leaf:
            for word in ("yes", "force", "confirm", "token", "fingerprint", "passcode", "password", "typed", "name"):
                assert word not in name.lower(), name


def test_the_help_says_a_tty_is_required():
    parser = _build_parser()
    import argparse

    action = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    hostkeys = action.choices["hostkeys"]
    sub = next(a for a in hostkeys._actions if isinstance(a, argparse._SubParsersAction))
    for name in ("accept", "replace", "remove"):
        text = sub.choices[name].format_help().replace("\n", "")
        assert "TTY" in text and "終了コード2" in text, name
