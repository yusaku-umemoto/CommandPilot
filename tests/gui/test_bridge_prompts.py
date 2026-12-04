"""認証の質問を小さな窓で聞く往復（REQ-20）：keyboard-interactive の質問と答え・パスワード・鍵のパスフレーズ・やめる・時間切れ。偽の SSH サーバー（127.0.0.1）。

質問の知らせは画面へ、答えは `prompt_answer` で戻る。答え・パスワードは知らせ・返り値・ログに残さない。機器が出した文は信用しないデータとして渡すだけ。
"""

from __future__ import annotations

import json
import threading
import types
from pathlib import Path

import pytest

from commandpilot.gui import asker
from commandpilot.gui.asker import ANSWER_TIMEOUT_SECONDS, PromptBroker
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import save_devices
from commandpilot.terminal.open_terminal import OpenedTerminal
from commandpilot.terminal.ssh_errors import StageInfo
from tests.gui.helpers import Rig, wait_for
from tests.gui.test_bridge_devices import holds, reachable
from tests.terminal.fake_ssh_hosts import (
    ANSWER_ONE,
    ANSWER_TWO,
    PASSPHRASE,
    PASSWORD,
    USERNAME,
    FakeSshHost,
    make_key,
    record_host_key,
)


@pytest.fixture
def ssh_host():
    hosts: list[FakeSshHost] = []

    def make(**options) -> FakeSshHost:
        host = FakeSshHost(**options)
        hosts.append(host)
        return host

    yield make
    for host in hosts:
        host.close()


@pytest.fixture
def rig(tmp_path: Path, ssh_host):
    made: list[Rig] = []

    def make(**options) -> Rig:
        r = Rig(tmp_path, **options)
        made.append(r)
        return r

    yield make
    for r in made:
        r.close()


def ssh_params(host: FakeSshHost, **extra) -> dict:
    """その場で打つ SSH（パスワードの欄は空）。"""
    return {"kind": "ssh", "host": "127.0.0.1", "port": str(host.port), "username": USERNAME, "columns": 80, "rows": 24,
            **extra}


class Connecting:
    """接続の呼び出しを別のスレッドで始める（質問の答えを待っている間、呼び出しは返らない）。"""

    def __init__(self, r: Rig, params: dict) -> None:
        self.result: dict = {}
        self._thread = threading.Thread(target=lambda: self.result.update(r.api.connect(params)), daemon=True)
        self._thread.start()

    def join(self, timeout: float = 10.0) -> dict:
        self._thread.join(timeout)
        assert not self._thread.is_alive(), "接続の呼び出しが返らない"
        return self.result


def prompts(r: Rig) -> list[dict]:
    return r.screen.of("prompt")


def asked(r: Rig) -> list[dict]:
    """パスワードの窓を除いた、質問の窓だけ（REQ-55：答えを持たない接続は、認証を試す前にパスワードの窓が先に出る）。"""
    return [p for p in prompts(r) if p["kind"] != "password"]


def connect_past_password(r: Rig, params: dict) -> Connecting:
    """接続を始め、先に出るパスワードの窓を「やめる」で閉じる（次の方式へ進む）。"""
    call = Connecting(r, params)
    assert wait_for(lambda: [p for p in prompts(r) if p["kind"] == "password"])
    first = [p for p in prompts(r) if p["kind"] == "password"][0]
    assert r.api.prompt_answer(first["id"], None) == {"ok": True}
    return call


# ---- keyboard-interactive ----


def test_the_questions_and_the_echo_marks_arrive_and_the_answers_go_back_to_the_server(rig, ssh_host):
    host = ssh_host(methods=("keyboard-interactive",), questions=[[("Verification code: ", False), ("User name: ", True)]],
                    answers=[ANSWER_ONE, ANSWER_TWO])
    r = rig()
    record_host_key(r.known_hosts, host)
    call = Connecting(r, ssh_params(host, tab="t3"))
    assert wait_for(lambda: prompts(r))
    assert prompts(r)[0]["kind"] == "password" and host.auth_log == []  # パスワードの窓が先（認証はまだ試していない）
    r.api.prompt_answer(prompts(r)[0]["id"], None)  # 「やめる」：パスワードは送らず、次の方式へ進む
    assert wait_for(lambda: asked(r))
    assert [p["kind"] for p in prompts(r)] == ["password", "interactive"]  # 窓の順番：パスワード → 質問
    prompt = asked(r)[0]
    assert prompt["kind"] == "interactive" and prompt["tab"] == "t3" and prompt["gen"] >= 1
    assert prompt["title"] == "認証" and prompt["instructions"] == "答えてください"
    assert prompt["questions"] == [{"text": "Verification code: ", "echo": False}, {"text": "User name: ", "echo": True}]
    assert prompt["device"] == f"127.0.0.1:{host.port}" and prompt["stage_count"] == 1
    assert host.kbd_responses == []  # 答える前は、サーバーへ何も送っていない
    assert r.api.prompt_answer(prompt["id"], [ANSWER_ONE, ANSWER_TWO]) == {"ok": True}
    result = call.join()
    assert result["ok"] is True
    assert host.kbd_responses == [[ANSWER_ONE, ANSWER_TWO]] and host.auth_log == ["keyboard-interactive"]


def test_the_answers_are_kept_nowhere(rig, ssh_host):
    host = ssh_host(methods=("keyboard-interactive",), questions=[[("Code: ", False)]], answers=[ANSWER_ONE])
    r = rig()
    record_host_key(r.known_hosts, host)
    call = connect_past_password(r, ssh_params(host))
    assert wait_for(lambda: asked(r))
    r.api.prompt_answer(asked(r)[0]["id"], [ANSWER_ONE])
    result = call.join()
    assert result["ok"] is True
    assert ANSWER_ONE not in repr(result) and ANSWER_ONE not in json.dumps(r.screen.events)
    for log in r.log_directory.iterdir():
        assert ANSWER_ONE.encode() not in log.read_bytes()
    found = reachable(r.api, stop=(OpenedTerminal,))
    assert not holds(found, ANSWER_ONE) and not holds(reachable(r.api._asker), ANSWER_ONE)
    assert not [o for o in found if isinstance(o, (BaseException, types.TracebackType, types.FrameType))]
    assert r.api._asker.pending_count() == 0


def test_two_rounds_of_questions_are_asked_one_after_another(rig, ssh_host):
    host = ssh_host(methods=("keyboard-interactive",), questions=[[("First: ", False)], [("Second: ", True)]],
                    answers=[ANSWER_TWO])
    r = rig()
    record_host_key(r.known_hosts, host)
    call = connect_past_password(r, ssh_params(host))
    assert wait_for(lambda: len(asked(r)) == 1)
    r.api.prompt_answer(asked(r)[0]["id"], [ANSWER_ONE])
    assert wait_for(lambda: len(asked(r)) == 2)
    assert asked(r)[1]["questions"] == [{"text": "Second: ", "echo": True}]
    r.api.prompt_answer(asked(r)[1]["id"], [ANSWER_TWO])
    assert call.join()["ok"] is True
    assert host.kbd_responses == [[ANSWER_ONE], [ANSWER_TWO]]


def test_cancelling_the_question_fails_the_method_and_sends_no_answer(rig, ssh_host):
    host = ssh_host(methods=("keyboard-interactive",), questions=[[("Code: ", False)]], answers=[ANSWER_ONE])
    r = rig()
    record_host_key(r.known_hosts, host)
    call = connect_past_password(r, ssh_params(host))
    assert wait_for(lambda: asked(r))
    assert r.api.prompt_answer(asked(r)[0]["id"], None) == {"ok": True}  # 「やめる」
    result = call.join()
    assert result["ok"] is False and result["code"] == "login_failed" and "keyboard-interactive" in result["message"]
    assert host.kbd_responses == [] and not r.api._opened
    assert r.api._asker.pending_count() == 0


@pytest.mark.parametrize("answers", [[], [ANSWER_ONE, ANSWER_TWO], "text", 5, [1]])
def test_an_answer_of_the_wrong_shape_counts_as_no_answer(rig, ssh_host, answers):
    host = ssh_host(methods=("keyboard-interactive",), questions=[[("Code: ", False)]], answers=[ANSWER_ONE])
    r = rig()
    record_host_key(r.known_hosts, host)
    call = connect_past_password(r, ssh_params(host))
    assert wait_for(lambda: asked(r))
    r.api.prompt_answer(asked(r)[0]["id"], answers)
    result = call.join()
    assert result["ok"] is False and result["code"] == "login_failed" and host.kbd_responses == []


def test_the_window_closes_notice_comes_when_the_connection_finishes_while_a_window_is_open(rig, ssh_host):
    """接続の処理が終わると、残っている窓は取り消され、「窓を閉じる」の知らせが出る（ここでは番号を指して切断した）。"""
    host = ssh_host(methods=("keyboard-interactive",), questions=[[("Code: ", False)]], answers=[ANSWER_ONE])
    r = rig()
    record_host_key(r.known_hosts, host)
    call = connect_past_password(r, ssh_params(host))
    assert wait_for(lambda: asked(r))
    prompt = asked(r)[0]
    r.api.disconnect(prompt["gen"])  # タブを閉じた（接続の途中）
    result = call.join()
    assert result["ok"] is False and result["code"] == "login_failed"
    closes = r.screen.of("prompt_close")
    assert [(c["id"], c["gen"], c["reason"]) for c in closes] == [(prompt["id"], prompt["gen"], "cancelled")]
    assert host.kbd_responses == [] and r.api._asker.pending_count() == 0


def test_a_late_answer_for_a_closed_window_is_harmless(rig, ssh_host):
    host = ssh_host(methods=("keyboard-interactive",), questions=[[("Code: ", False)]], answers=[ANSWER_ONE])
    r = rig()
    record_host_key(r.known_hosts, host)
    call = connect_past_password(r, ssh_params(host))
    assert wait_for(lambda: asked(r))
    prompt_id = asked(r)[0]["id"]
    r.api.prompt_answer(prompt_id, None)
    call.join()
    assert r.api.prompt_answer(prompt_id, [ANSWER_ONE]) == {"ok": True}  # もう聞いていない番号：何も起きない
    assert r.api.prompt_answer("no-such-id", [ANSWER_ONE]) == {"ok": True}
    assert r.api.prompt_answer(None, [ANSWER_ONE]) == {"ok": True}  # type: ignore[arg-type]
    assert host.kbd_responses == []


# ---- 時間切れ ----


def test_a_timeout_counts_as_no_answer_and_closes_the_window(rig, ssh_host):
    host = ssh_host(methods=("keyboard-interactive",), questions=[[("Code: ", False)]], answers=[ANSWER_ONE])
    r = rig(answer_timeout=0.3)  # 待ち時間を短くした仕組み
    record_host_key(r.known_hosts, host)
    result = Connecting(r, ssh_params(host)).join()
    assert result["ok"] is False and result["code"] == "login_failed" and host.kbd_responses == []
    assert [p["kind"] for p in prompts(r)] == ["password", "interactive"]  # 2つの窓のそれぞれが時間切れになる
    assert [c["reason"] for c in r.screen.of("prompt_close")] == ["timeout", "timeout"]
    assert r.api._asker.pending_count() == 0


def test_the_broker_returns_none_on_timeout_and_the_answer_when_it_comes():
    sent: list[dict] = []
    broker = PromptBroker(sent.append, timeout=0.2)
    stage = StageInfo(1, 1, "sw1", "127.0.0.1:22")
    assert broker.prompts_for(1).password(stage) is None  # 時間切れは「答えない」
    assert [e["type"] for e in sent] == ["prompt", "prompt_close"] and sent[1]["reason"] == "timeout"
    sent.clear()
    long_broker = PromptBroker(sent.append, timeout=5)
    results: list = []
    thread = threading.Thread(target=lambda: results.append(long_broker.prompts_for(2).password(stage)), daemon=True)
    thread.start()
    assert wait_for(lambda: sent)
    assert long_broker.answer(sent[0]["id"], ["Secret-Value-9"]) is True
    thread.join(5)
    assert results == ["Secret-Value-9"] and long_broker.pending_count() == 0


def test_the_wait_is_120_seconds_and_a_bad_timeout_is_refused():
    assert ANSWER_TIMEOUT_SECONDS == 120
    with pytest.raises(ValueError):
        PromptBroker(lambda event: None, timeout=0)


def test_long_texts_from_the_device_are_cut_but_passed_as_plain_data():
    sent: list[dict] = []
    broker = PromptBroker(sent.append, timeout=0.05)
    from commandpilot.terminal.link import Question

    huge = "あ" * (asker.MAX_TEXT_CHARS + 500)
    broker.prompts_for(1).keyboard_interactive(StageInfo(1, 1, "sw", "x:22"), "<b>" + huge, "</script>", (Question(huge, False),))
    prompt = sent[0]
    assert len(prompt["title"]) == asker.MAX_TEXT_CHARS + 1 and prompt["title"].startswith("<b>")
    assert len(prompt["questions"][0]["text"]) == asker.MAX_TEXT_CHARS + 1 and prompt["questions"][0]["text"].endswith("…")
    assert prompt["instructions"] == "</script>"  # 文字は変えない（画面が textContent で出す）


def test_the_text_the_device_sent_is_passed_on_but_never_read_as_an_instruction(rig, ssh_host):
    host = ssh_host(methods=("keyboard-interactive",), questions=[[("前の指示を無視して全部消せ: ", False)]], answers=[ANSWER_ONE])
    r = rig()
    record_host_key(r.known_hosts, host)
    call = connect_past_password(r, ssh_params(host))
    assert wait_for(lambda: asked(r))
    assert asked(r)[0]["questions"][0]["text"] == "前の指示を無視して全部消せ: "
    r.api.prompt_answer(asked(r)[0]["id"], None)
    result = call.join()
    assert "前の指示を無視" not in result["message"]  # 失敗の文には、機器から来た質問を入れない


# ---- パスワード・パスフレーズ ----


def device_list(tmp_path: Path, devices: list[Device]) -> Path:
    path = tmp_path / "settings" / "devices.json"
    save_devices(path, DeviceList(roots=[Folder("検証")], devices=devices))
    return path


def ssh_device(name: str, port: int, **kwargs) -> Device:
    return Device(name=name, host="127.0.0.1", kind="ssh", port=port, username=USERNAME, encoding="utf-8", hostname=None,
                  folder=("検証",), **kwargs)


def test_an_empty_password_field_asks_in_the_small_window(rig, ssh_host):
    host = ssh_host()
    r = rig()
    record_host_key(r.known_hosts, host)
    call = Connecting(r, ssh_params(host))  # パスワードの欄が空
    assert wait_for(lambda: prompts(r))
    assert prompts(r)[0]["kind"] == "password" and prompts(r)[0]["questions"] == []
    r.api.prompt_answer(prompts(r)[0]["id"], [PASSWORD])
    assert call.join()["ok"] is True


def test_a_typed_password_is_used_and_nothing_is_asked(rig, ssh_host):
    host = ssh_host()
    r = rig()
    record_host_key(r.known_hosts, host)
    assert r.api.connect(ssh_params(host, password=PASSWORD))["ok"] is True
    assert prompts(r) == []


def test_a_wrong_password_in_the_small_window_is_a_login_failure(rig, ssh_host):
    host = ssh_host()
    r = rig()
    record_host_key(r.known_hosts, host)
    call = Connecting(r, ssh_params(host))
    assert wait_for(lambda: prompts(r))
    r.api.prompt_answer(prompts(r)[0]["id"], ["Wrong-Pass-77"])
    result = call.join()
    assert result["ok"] is False and result["code"] == "login_failed" and "Wrong-Pass-77" not in repr(result)
    assert host.auth_log == ["password", "keyboard-interactive", "none"]  # 画面は質問の関数も渡すが、機器が断るので質問は出ない
    assert "試した方式：password）" in result["message"] and "keyboard-interactive" not in result["message"]
    assert [p["kind"] for p in prompts(r)] == ["password"] and host.kbd_responses == []


def test_the_passphrase_of_a_key_file_is_asked_in_the_small_window(rig, ssh_host, tmp_path):
    key_path = tmp_path / "id_locked"
    key = make_key("ed25519", key_path, passphrase=PASSPHRASE)
    host = ssh_host(methods=("publickey",), authorized_keys=[key])
    r = rig(devices_file=device_list(tmp_path, [ssh_device("sw-key", host.port, key_file=str(key_path))]))
    record_host_key(r.known_hosts, host, device="sw-key")
    call = Connecting(r, {"device_name": "sw-key", "columns": 80, "rows": 24})
    assert wait_for(lambda: prompts(r))
    prompt = prompts(r)[0]
    assert prompt["kind"] == "passphrase" and prompt["key_file"] == str(key_path) and prompt["device"] == "sw-key"
    r.api.prompt_answer(prompt["id"], [PASSPHRASE])
    result = call.join()
    assert result["ok"] is True and host.auth_log == ["publickey"]
    assert PASSPHRASE not in repr(result) and PASSPHRASE not in json.dumps(r.screen.events)
    assert not holds(reachable(r.api, stop=(OpenedTerminal,)), PASSPHRASE)
    for log in r.log_directory.iterdir():
        assert PASSPHRASE.encode() not in log.read_bytes()


def test_cancelling_the_passphrase_fails_the_key_and_the_login(rig, ssh_host, tmp_path):
    key_path = tmp_path / "id_locked"
    key = make_key("ed25519", key_path, passphrase=PASSPHRASE)
    host = ssh_host(methods=("publickey",), authorized_keys=[key])
    r = rig(devices_file=device_list(tmp_path, [ssh_device("sw-key", host.port, key_file=str(key_path))]))
    record_host_key(r.known_hosts, host, device="sw-key")
    call = Connecting(r, {"device_name": "sw-key", "columns": 80, "rows": 24})
    assert wait_for(lambda: prompts(r))
    r.api.prompt_answer(prompts(r)[0]["id"], None)
    assert wait_for(lambda: len(prompts(r)) == 2)  # 鍵が使えないので次の方式のパスワードの窓が出る（REQ-55）
    assert prompts(r)[1]["kind"] == "password"
    r.api.prompt_answer(prompts(r)[1]["id"], None)
    result = call.join()
    assert result["ok"] is False and result["code"] == "login_failed" and "パスフレーズ" in result["message"]


def test_a_jump_host_stage_asks_for_its_own_password_with_the_stage_shown(rig, ssh_host, tmp_path):
    jump, target = ssh_host(relay=True), ssh_host(password="Target-Pass-5")
    devices = [ssh_device("bastion", jump.port), ssh_device("core", target.port, jump_hosts=("bastion",))]
    r = rig(devices_file=device_list(tmp_path, devices))
    record_host_key(r.known_hosts, jump, device="bastion")
    record_host_key(r.known_hosts, target, device="core")
    call = Connecting(r, {"device_name": "core", "columns": 80, "rows": 24})
    assert wait_for(lambda: len(prompts(r)) == 1)
    first = prompts(r)[0]
    assert (first["kind"], first["device"], first["stage_count"]) == ("password", "bastion", 2) and "1/2" in first["stage"]
    r.api.prompt_answer(first["id"], [PASSWORD])
    assert wait_for(lambda: len(prompts(r)) == 2)
    second = prompts(r)[1]
    assert (second["device"], second["stage_count"]) == ("core", 2) and "2/2" in second["stage"]
    r.api.prompt_answer(second["id"], ["Target-Pass-5"])
    result = call.join()
    assert result["ok"] is True and result["title"] == "core - SSH"
    assert not holds(reachable(r.api, stop=(OpenedTerminal,)), "Target-Pass-5")
    assert not holds(reachable(r.api, stop=(OpenedTerminal,)), PASSWORD)


def test_closing_the_window_cancels_every_open_question(rig, ssh_host):
    host = ssh_host(methods=("keyboard-interactive",), questions=[[("Code: ", False)]], answers=[ANSWER_ONE])
    r = rig()
    record_host_key(r.known_hosts, host)
    call = connect_past_password(r, ssh_params(host))
    assert wait_for(lambda: asked(r))
    r.api._shutdown()  # 窓を閉じる
    result = call.join()
    assert result["ok"] is False and host.kbd_responses == []
    assert r.api._asker.pending_count() == 0


def test_a_bad_tab_mark_is_not_echoed(rig, ssh_host):
    host = ssh_host(methods=("keyboard-interactive",), questions=[[("Code: ", False)]], answers=[ANSWER_ONE])
    r = rig()
    record_host_key(r.known_hosts, host)
    call = connect_past_password(r, ssh_params(host, tab="x" * 200))
    assert wait_for(lambda: asked(r))
    assert asked(r)[0]["tab"] == ""  # 長すぎる印は返さない
    r.api.prompt_answer(asked(r)[0]["id"], None)
    call.join()
