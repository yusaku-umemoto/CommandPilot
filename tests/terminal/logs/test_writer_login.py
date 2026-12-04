"""端末ログの書き手：自動ログイン・特権のパスワードの送信の記録（REQ-23）。値はすべて架空。

書くのは「何を送ったか」と「誰の判断か」だけ。送った秘密の文字は①②のどちらにも書かない。
"""

from __future__ import annotations

from pathlib import Path

from commandpilot.terminal.sendport import KEYS, KIND_AUTOLOGIN, KIND_PRIVILEGED, LOGIN, TerminalEvent
from tests.terminal.logs.helpers import Rig

SECRET = "Fake-Pw-9z!"


def of_kind(rig: Rig, kind: str) -> list[dict]:
    return [record for record in rig.events() if record["kind"] == kind]


def test_a_login_send_is_written_as_what_was_sent_and_who_decided(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.sent(LOGIN, "username")
    rig.writer.sent(LOGIN, "password")
    rig.writer.sent(LOGIN, "enable")
    records = of_kind(rig, "login_send")
    assert [(r["what"], r["by"], r["note"]) for r in records] == [
        ("username", "auto", "ユーザー名を送った（自動ログイン）"),
        ("password", "auto", "パスワードを送った（自動ログイン）"),
        ("enable", "human", "enable パスワードを送信した（ユーザーが選択）"),
    ]
    assert rig.kinds() == ["connect", "login_send", "login_send", "login_send"]
    assert not of_kind(rig, "send")


def test_the_secret_text_is_in_neither_log_even_if_the_device_never_echoes(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.receive("Password: ", 0)
    rig.writer.sent(LOGIN, "password")  # 受け口へ渡るのは名前だけ
    rig.writer.disconnect("user")
    assert SECRET not in rig.raw_text() and SECRET not in rig.writer.events_path.read_text(encoding="utf-8")


def test_a_login_send_ends_the_password_input_state(tmp_path: Path):
    """パスワードを聞かれている間の人の打鍵は記録しない状態に入るが、ログインの送信でその状態を終える。"""
    rig = Rig(tmp_path)
    rig.writer.receive("Password: ", 0)
    rig.writer.sent(LOGIN, "password")
    rig.writer.receive("\r\nswitch01> ", 10)
    for char in "show clock\r":
        rig.writer.sent(KEYS, char)
    sends = of_kind(rig, "send")
    assert [r["text"] for r in sends] == ["show clock\r"]  # password_input として隠されない
    assert not of_kind(rig, "password_input")


def test_a_pending_human_typing_is_written_before_the_login_send(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.sent(KEYS, "ab")
    rig.writer.sent(LOGIN, "username")
    assert [(r["kind"], r.get("text")) for r in rig.events()[1:]] == [("send", "ab"), ("login_send", None)]


def test_an_unknown_name_is_not_written(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.sent(LOGIN, SECRET)  # 名前でないもの（万一秘密が渡っても）は書かない
    assert rig.kinds() == ["connect"]
    assert SECRET not in rig.writer.events_path.read_text(encoding="utf-8")


def test_the_autologin_notice_is_kept_as_a_notice(tmp_path: Path):
    rig = Rig(tmp_path)
    rig.writer.event(TerminalEvent(KIND_AUTOLOGIN, "no_cue", "ログインの合図が見つかりませんでした。手で入力してください"))
    notices = of_kind(rig, "notice")
    assert [(n["event"], n["reason"], n["message"]) for n in notices] == [
        ("autologin", "no_cue", "ログインの合図が見つかりませんでした。手で入力してください")]


def test_the_privileged_question_events_are_not_written(tmp_path: Path):
    """確認の窓の知らせは②に写さない（送ったときの login_send だけが残る）。"""
    rig = Rig(tmp_path)
    rig.writer.event(TerminalEvent(KIND_PRIVILEGED, "ask", "特権のパスワードを送りますか？", ref=1))
    assert rig.kinds() == ["connect"]
