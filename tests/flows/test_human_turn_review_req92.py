"""人の番：レビューの指摘の再現（REQ-92）。どれも、渡す量を減らす向きの直し。

- 確認できない行の後に別の機器へ移っても、「移った」になる（移った先の機器名が同じでも、exit で戻った後でも渡さない）
- 次の行が確認できない行のとき、前の行の出力の範囲が、その行の出力まで飲み込まない（python の中など）
- 「まとめて1件」に、人の番より前の文字が入らない

端末ログの書き手を通して作る。時計と、2秒の間を測る時計は差し替える。値はすべて架空。
"""

from __future__ import annotations

import pytest

from commandpilot.flows import human_turn as ht
from tests.flows.human_turn_support import HASH, OPTIONS, SHADOW, UP, Term, everything, handed_text

pytestmark = pytest.mark.parametrize("timestamps,plain", OPTIONS)

UNAME = "Linux web01 6.1.0 x86_64"


def hop_after_unverified(t: Term, remote_prompt: str) -> None:
    """続きの行（確認できない）→ ↑ で ssh（生ログのプロンプトの行には ssh が見える）→ 別の機器。"""
    t.manual("echo a\\\r", "echo a\\\r\n> ")
    t.manual("b\r", f"b\r\na\r\n{t.prompt}")
    t.type(UP + "\r")  # 人の番の前の ssh を呼び出して実行する
    t.run("Last login: from 192.0.2.1", prompt=remote_prompt)


def test_a_hop_typed_after_an_unverified_line_is_a_hop_even_if_the_new_host_has_the_same_name(tmp_path, timestamps, plain):
    t = Term(tmp_path, timestamps=timestamps, plain=plain)
    t.cmd("ssh -i k admin@192.0.2.5", "")
    before = t.snapshot()
    hop_after_unverified(t, t.prompt)  # 移った先のプロンプトが、最初の機器と同じ名前
    t.cmd("cat /etc/hostname", "REMOTE-HOSTNAME-OUTPUT")
    result = t.read(before)
    assert "REMOTE-HOSTNAME-OUTPUT" not in everything(result) and "Last login" not in everything(result)
    assert ht.NOTE_HOPPED in result.notes


def test_nothing_after_exit_is_handed_when_the_hop_was_typed_after_an_unverified_line(tmp_path, timestamps, plain):
    t = Term(tmp_path, timestamps=timestamps, plain=plain)
    t.cmd("ssh -i k admin@192.0.2.5", "")
    before = t.snapshot()
    remote = "admin@core02:~$ "
    hop_after_unverified(t, remote)
    t.manual("cat /etc/hostname\r", f"cat /etc/hostname\r\nREMOTE-ONLY\r\n{remote}")
    t.manual("exit\r", f"exit\r\nlogout\r\n{t.prompt}")
    t.cmd("uname -a", UNAME)
    result = t.read(before)
    assert "REMOTE-ONLY" not in everything(result) and UNAME not in handed_text(result)  # exit で戻った後も渡さない
    assert ht.NOTE_HOPPED in result.notes


def test_a_known_command_is_judged_as_a_hop_even_when_its_output_is_not_handed(tmp_path, timestamps, plain):
    t = Term(tmp_path, timestamps=timestamps, plain=plain)
    before = t.snapshot()
    t.manual("!!\r", f"!!\r\nsomething\r\n{t.prompt}")  # 確認できない行：その後は渡さない間
    t.cmd("ssh -o X=y admin@192.0.2.5", "")  # 分かっているコマンド：渡さない間でも移る形を見つける
    t.cmd("exit", "logout")
    t.cmd("uname -a", UNAME)  # 同じ機器名のプロンプトに戻っても、移った後なので渡さない
    result = t.read(before)
    assert UNAME not in handed_text(result) and ht.NOTE_HOPPED in result.notes


def test_the_output_of_a_line_in_a_repl_is_not_handed_as_the_output_of_the_previous_command(tmp_path, timestamps, plain):
    t = Term(tmp_path, timestamps=timestamps, plain=plain)
    before = t.snapshot()
    t.manual("python3\r", "python3\r\nPython 3.12 (fake)\r\n>>> ")
    t.manual(UP + "\r", f"print(open('/etc/shadow').read())\r\n{SHADOW}\r\n>>> ")  # REPL の中で ↑：確認できない行
    t.manual("\x04", f"\r\n{t.prompt}")  # Ctrl+D
    t.cmd("id", "uid=1000(user)")
    result = t.read(before)
    assert HASH not in everything(result) and "FAKEHASH" not in everything(result)
    assert "open('/etc/shadow')" not in everything(result)


def test_the_whole_fact_does_not_include_text_before_the_start_of_the_turn(tmp_path, timestamps, plain):
    t = Term(tmp_path, timestamps=timestamps, plain=plain)
    t.feed("hvs.FAKE-PRE-TURN-TOKEN ")  # 人の番の前：行の途中に、前の出力が残っている
    before = t.snapshot()
    t.manual("sh\r", "sh\r\n$ ")
    t.manual("ls\r", "ls\r\nfile1\r\n$ ")  # 2つ目はプロンプトが見分けられず、コマンドごとには分けられない
    result = t.read(before)
    assert "FAKE-PRE-TURN-TOKEN" not in everything(result)
    assert any("file1" in fact.statement for fact in result.facts)


def test_the_whole_fact_counts_a_hop_seen_in_the_prompt_lines_of_the_log(tmp_path, timestamps, plain):
    t = Term(tmp_path, timestamps=timestamps, plain=plain)
    before = t.snapshot()
    t.manual("alpha\r", "result-alpha\r\n")
    t.manual("beta\r", f"{t.prompt}ssh -i k admin@192.0.2.5\r\nREMOTE-BANNER\r\n")  # 打った文字と食い違う行が、生ログに見える
    result = t.read(before)
    assert "REMOTE-BANNER" not in everything(result) or not result.facts[0].handed
