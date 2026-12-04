"""人の番の間に人が打ったコマンドと結果を読む（REQ-86。ADR-0042 決定4。flows/human_turn.py）。

本物の端末ログの書き手（偽のリンクのセッションにつないだもの）が一時フォルダへ書いた2つのファイル（生ログ・操作記録）から読む。値はすべて架空。
- 人の番の間に足された分だけを読み、コマンドごとに結果を分ける
- 秘密の形の文字は伏せ字になる。パスワードの入力の文字は出ない
- 秘密のファイルを読む形のコマンドは出力を渡さない。別の機器へ乗り込む形のコマンドの後は出力を渡さない
- ログが一時停止・切り替えなら、何も渡さず注記を出す。20件の上限が効く
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.flows import human_turn as ht
from commandpilot.flows import investigate as flow
from commandpilot.terminal.logs import open_terminal_log
from tests.terminal.fakes import make_session, wait_until
from tests.terminal.logs.helpers import BIG, INFO

FAST = {"tick_seconds": 0.005, "retry_seconds": 0.05, "free_space": lambda _d: BIG}
SECRET = "s3cr3t-value-xyz"  # 架空の秘密
PROMPT = "core-sw01# "


@pytest.fixture
def rig(tmp_path: Path):
    made: list = []

    def build(*, timestamps: bool = True, **options):
        session, link, events = make_session([f"login ok\r\n{PROMPT}".encode()], start=False)
        logger = open_terminal_log(session, INFO, tmp_path / "logs", timestamps=timestamps, **{**FAST, **options})
        session.start()
        assert wait_until(lambda: logger.received_chars > 0)
        made.append((session, logger))
        return Rig(session, link, logger)

    yield build
    for session, logger in made:
        session.close()
        logger.close()


class Rig:
    def __init__(self, session, link, logger) -> None:
        self.session, self.link, self.logger = session, link, logger

    def info(self):
        return self.logger.files_info()

    def human(self, command: str, output: str, *, echo: bool = True) -> None:
        """人が1行打ち、機器が（打った文字のこだまと）出力とプロンプトを返す。"""
        before = self.logger.received_chars
        self.session.send_keys(command + "\r")
        assert wait_until(lambda: self.link.sent_bytes.endswith((command + "\r").encode()))
        reply = (f"{command}\r\n" if echo else "") + (output + "\r\n" if output else "") + PROMPT
        self.link.feed(reply.encode())
        assert wait_until(lambda: self.logger.received_chars >= before + len(reply))
        assert self.logger.wait_idle()


def read(rig: Rig, before, **options) -> ht.HumanTurnResult:
    options.setdefault("mask", lambda text: flow._mask(text, (SECRET,)))
    options.setdefault("cut", flow.cut_for_memo)
    options.setdefault("allowed_of", lambda _command: (True, ""))
    return ht.read_human_turn(before, rig.info(), **options)


@pytest.mark.parametrize("timestamps", [True, False])
def test_the_commands_and_results_typed_during_the_human_turn_are_read(rig, timestamps):
    r = rig(timestamps=timestamps)
    r.human("hostname", "web01")  # 人の番の前（読まない）
    before = ht.snapshot_logs(r.info())
    r.human("df -h", "/dev/sda1 20G 5G 15G 25% /")
    r.human("uptime", " 10:00:00 up 3 days")
    result = read(r, before)
    assert result.log_ok and result.total == 2 and result.handed == 2 and result.skipped == 0
    assert [fact.command for fact in result.facts] == [f"{ht.MARK_HUMAN} df -h", f"{ht.MARK_HUMAN} uptime"]
    assert "/dev/sda1 20G 5G 15G" in result.facts[0].statement and "web01" not in result.facts[0].statement  # 人の番の前の分は入らない
    assert "up 3 days" in result.facts[1].statement and "/dev/sda1" not in result.facts[1].statement  # コマンドごとに分けてある
    assert all(fact.handed for fact in result.facts) and result.notes == ()


def test_nothing_typed_is_an_empty_result(rig):
    r = rig()
    before = ht.snapshot_logs(r.info())
    result = read(r, before)
    assert result == ht.HumanTurnResult()


def test_secret_shaped_text_becomes_a_mask_in_the_command_and_the_result(rig):
    r = rig()
    before = ht.snapshot_logs(r.info())
    r.human(f"echo {SECRET}", f"token={SECRET}")
    result = read(r, before)
    assert len(result.facts) == 1
    fact = result.facts[0]
    assert SECRET not in fact.statement and SECRET not in fact.command
    assert fact.command.startswith(ht.MARK_HUMAN)


def test_the_password_typed_by_the_human_never_appears(rig):
    r = rig(password_prompts=("Password:",))
    before = ht.snapshot_logs(r.info())
    received = r.logger.received_chars
    r.link.feed(b"\r\nPassword: ")
    assert wait_until(lambda: r.logger.received_chars >= received + 12)
    assert r.logger.wait_idle()
    r.session.send_keys("hunter2-fake\r")
    assert wait_until(lambda: r.link.sent_bytes.endswith(b"hunter2-fake\r"))
    r.link.feed(f"\r\n{PROMPT}".encode())
    r.human("hostname", "web01")
    assert r.logger.wait_idle()
    result = read(r, before)
    joined = "\n".join(f"{fact.statement}\n{fact.command}" for fact in result.facts)
    assert "hunter2-fake" not in joined
    assert any(fact.statement == ht.NOTE_PASSWORD for fact in result.facts)  # 「パスワードを入力（記録しない）」とだけ扱う
    assert any("web01" in fact.statement for fact in result.facts)


def test_a_command_that_reads_a_secret_file_does_not_hand_over_its_output(rig):
    r = rig()
    before = ht.snapshot_logs(r.info())
    r.human("cat /etc/shadow", "root:$6$fakehash:19000:0:99999:7:::")
    r.human("hostname", "web01")

    def allowed(command: str) -> tuple[bool, str]:
        return (False, "秘密ファイルのフラグがあるため") if "shadow" in command else (True, "")

    result = read(r, before, allowed_of=allowed)
    assert result.total == 2 and result.handed == 1 and result.skipped == 1
    blocked, passed = result.facts
    assert not blocked.handed and "LLM に渡していません" in blocked.statement and "root:$6$" not in blocked.statement
    assert "web01" in passed.statement
    assert result.reasons == ("秘密ファイルのフラグがあるため",)


def test_after_a_hop_command_no_output_is_handed_over(rig):
    r = rig()
    before = ht.snapshot_logs(r.info())
    r.human("hostname", "web01")
    r.human("ssh admin@192.0.2.50", "other-host login:")
    r.human("show secrets", "inside the other device")
    result = read(r, before, is_hop=lambda command: command.startswith("ssh "))
    assert result.total == 3
    first, hopped, after = result.facts
    assert first.handed and "web01" in first.statement
    assert not hopped.handed and not after.handed
    assert "inside the other device" not in after.statement and "other-host" not in hopped.statement
    assert ht.NOTE_HOPPED in result.notes and result.skipped == 2 and ht.REASON_HOPPED in result.reasons


@pytest.mark.parametrize("how", ["pause", "switch"])
def test_a_log_that_did_not_continue_hands_over_nothing_and_says_so(rig, tmp_path, how):
    r = rig()
    before = ht.snapshot_logs(r.info())
    r.human("df -h", "x")
    if how == "pause":
        assert r.logger.pause() and r.logger.resume()
    else:
        (tmp_path / "other").mkdir()
        assert r.logger.pause()
        r.logger.switch_files("switched", tmp_path / "other")
    r.human("uptime", "y")
    result = read(r, before)
    assert not result.log_ok and result.facts == () and result.handed == 0
    assert result.notes == (ht.NOTE_NO_LOG,)


def test_no_log_at_all_hands_over_nothing(rig):
    r = rig()
    assert read(r, ht.snapshot_logs(None)).notes == (ht.NOTE_NO_LOG,)
    before = ht.snapshot_logs(r.info())
    result = ht.read_human_turn(before, None, mask=str, cut=str, allowed_of=lambda _c: (True, ""))
    assert result.notes == (ht.NOTE_NO_LOG,) and not result.log_ok


def test_the_limit_of_twenty_commands_is_applied(rig):
    r = rig()
    before = ht.snapshot_logs(r.info())
    for number in range(25):
        r.human(f"echo n{number:02d}", f"n{number:02d}")
    result = read(r, before)
    assert result.total == 25 and len(result.facts) == ht.MAX_COMMANDS + 1 == 21
    assert result.facts[-1].statement == "ほかに 5 個のコマンドを人が打ちました（省略）" and not result.facts[-1].handed
    assert result.skipped == 5 and ht.REASON_OVER_LIMIT in result.reasons
    assert result.handed == 20


def test_output_that_cannot_be_split_per_command_becomes_one_fact(rig):
    r = rig()
    before = ht.snapshot_logs(r.info())
    r.human("alpha", "result-a", echo=False)  # こだまが無く、コマンドを打った行が見つからない
    r.human("beta", "result-b", echo=False)
    result = read(r, before)
    assert len(result.facts) == 1 and result.handed == 2 and result.total == 2
    fact = result.facts[0]
    assert ht.NOT_SPLIT_NOTE in fact.statement and "result-a" in fact.statement and "result-b" in fact.statement
    assert "alpha" in fact.command and "beta" in fact.command


def test_a_whole_fact_hands_over_nothing_if_one_command_is_refused(rig):
    r = rig()
    before = ht.snapshot_logs(r.info())
    r.human("alpha", "result-a", echo=False)
    r.human("cat /etc/shadow", "root:fake", echo=False)
    result = read(r, before, allowed_of=lambda command: (False, "秘密ファイルのフラグがあるため") if "shadow" in command else (True, ""))
    assert len(result.facts) == 1 and not result.facts[0].handed
    assert "result-a" not in result.facts[0].statement and "root:fake" not in result.facts[0].statement
    assert result.handed == 0 and result.skipped == 2
