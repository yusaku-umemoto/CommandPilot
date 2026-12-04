"""人の番で、秘密のファイルの出力と別の機器の出力を LLM に渡さない（REQ-92。flows/human_turn.py・human_lines.py）。

人の番の記録は、人工の1行ではなく、端末ログの書き手（``TerminalLogWriter``）を通して作る。時計と、2秒の間を測る時計は差し替える。
見えたとおりの形・元のままの形の生ログと、行頭の時刻ありとなしの全部で流す。値はすべて架空。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.flows import human_turn as ht
from tests.flows.human_turn_support import (
    BACKSPACE,
    CTRL_R,
    END,
    HASH,
    HOME,
    LEFT,
    OPTIONS,
    RIGHT,
    SHADOW,
    TAB,
    UP,
    Term,
    everything,
    handed_text,
)

pytestmark = pytest.mark.parametrize("timestamps,plain", OPTIONS)

UNAME = "Linux web01 6.1.0 x86_64"
COMPLETIONS = {"cat /etc/sh": "cat /etc/shadow", "unam": "uname"}


def term(tmp_path: Path, timestamps: bool, plain: bool, **more) -> Term:
    more.setdefault("completions", COMPLETIONS)
    return Term(tmp_path, timestamps=timestamps, plain=plain, **more)


def no_leak(result: ht.HumanTurnResult) -> None:
    assert HASH not in everything(result)
    assert "FAKEHASH" not in everything(result)


# --- 秘密のファイルが渡らない（打ち方いろいろ） ---


def test_a_pause_of_two_seconds_in_the_middle_does_not_hide_the_secret_file(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    before = t.snapshot()
    t.type("cat /etc/")
    t.pause(3)  # 2秒以上止まる：操作記録の「送った」が2つに分かれる
    t.type("shadow\r")
    t.run(SHADOW)
    t.cmd("uname -a", UNAME)
    kinds = [row["kind"] for row in t.rig.events()]
    assert kinds.count("send") >= 3  # 前半・後半・次のコマンドに分かれている
    result = t.read(before)
    no_leak(result)
    assert result.total == 2 and result.skipped == 1 and result.handed == 1
    assert UNAME in handed_text(result)
    assert result.facts[0].command == f"{ht.MARK_HUMAN} cat /etc/shadow" and not result.facts[0].handed


def test_tab_completion_is_judged_by_the_command_that_was_run(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    before = t.snapshot()
    t.type("cat /etc/sh" + TAB)
    t.type("\r")
    t.run(SHADOW)
    t.cmd("uname -a", UNAME)
    result = t.read(before)
    no_leak(result)
    assert result.facts[0].command == f"{ht.MARK_HUMAN} cat /etc/shadow" and not result.facts[0].handed
    assert UNAME in handed_text(result)


def test_a_command_recalled_with_the_up_arrow_is_judged_by_the_command_that_was_run(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    t.cmd("cat /etc/shadow", "root:$6$beforeturn$OLDHASH:19000::::::")  # 人の番の前
    before = t.snapshot()
    t.type(UP + "\r")
    t.run(SHADOW)
    t.cmd("uname -a", UNAME)
    result = t.read(before)
    no_leak(result)
    assert result.total == 2 and result.skipped == 1
    assert UNAME in handed_text(result)


def test_a_command_found_with_ctrl_r_is_judged_by_the_command_that_was_run(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    t.cmd("cat /etc/shadow", "root:$6$beforeturn$OLDHASH:19000::::::")
    before = t.snapshot()
    t.type(CTRL_R + "shad")
    t.type("\r")
    t.run(SHADOW)
    t.cmd("uname -a", UNAME)
    result = t.read(before)
    no_leak(result)
    assert UNAME in handed_text(result) and result.skipped == 1


def test_arrow_keys_and_an_insert_in_the_middle_are_judged_by_the_command_that_was_run(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    before = t.snapshot()
    t.type("cat /etc/hadow" + LEFT * 5 + "s\r")  # 左へ戻って s を差し込む：実際に実行されたのは cat /etc/shadow
    t.run(SHADOW)
    t.type("uname -x" + LEFT + BACKSPACE + RIGHT + "a\r")  # 左右の矢印とバックスペース
    t.run(UNAME)
    t.type(HOME + "uname" + END + " -a\r")
    t.run(UNAME)
    result = t.read(before)
    no_leak(result)
    assert result.total == 3 and result.skipped == 1 and result.handed == 2


def test_a_backspace_after_the_split_is_applied_to_the_joined_line(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    before = t.snapshot()
    t.type("cat /etc/shadoo")
    t.pause(3)
    t.type(BACKSPACE + "w\r")
    t.run(SHADOW)
    result = t.read(before)
    no_leak(result)
    assert result.facts[0].command == f"{ht.MARK_HUMAN} cat /etc/shadow" and not result.facts[0].handed


def test_normal_commands_typed_the_same_ways_are_handed_over(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    t.cmd("hostname", "web01")
    before = t.snapshot()
    t.type("uname -")
    t.pause(3)
    t.type("a\r")
    t.run(UNAME)  # 2秒の間
    t.type("unam" + TAB + " -a\r")
    t.run(UNAME + " (tab)")  # Tab の補完
    t.type(UP + "\r")
    t.run(UNAME + " (up)")  # ↑
    t.type(CTRL_R + "unam" + "\r")
    t.run(UNAME + " (ctrl-r)")
    result = t.read(before)
    assert result.total == 4 and result.handed == 4 and result.skipped == 0 and result.notes == ()
    texts = [fact.statement for fact in result.facts]
    assert all("uname -a" in text for text in texts)
    assert [UNAME in text for text in texts] == [True] * 4
    assert "(tab)" in texts[1] and "(up)" in texts[2] and "(ctrl-r)" in texts[3]  # コマンドごとに分かれている


def test_a_line_that_was_typed_before_the_human_turn_is_unverified(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    t.type("cat /etc/")
    t.pause(3)  # 人の番の前に、前半が操作記録に書かれている
    before = t.snapshot()
    t.type("shadow\r")
    t.run(SHADOW)
    t.cmd("uname -a", UNAME)
    result = t.read(before)
    no_leak(result)
    assert "cat /etc" not in everything(result)  # 確かめられないコマンドの文字は出さない
    assert ht.UNVERIFIED_LABEL in everything(result) and ht.NOTE_UNVERIFIED in result.notes
    assert UNAME in handed_text(result)  # 次の確かめられるコマンド（ふつうに打った行）から戻る


def test_a_line_typed_before_the_turn_and_finished_with_tab_is_unverified(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    t.type("cat /etc/sh")
    t.pause(3)
    before = t.snapshot()
    t.type(TAB + "\r")
    t.run(SHADOW)
    result = t.read(before)
    no_leak(result)
    assert result.handed == 0 and ht.NOTE_UNVERIFIED in result.notes


def test_a_line_not_finished_when_the_ai_comes_back_is_unverified(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    before = t.snapshot()
    t.cmd("uname -a", UNAME)
    t.type("cat /etc/sh")
    t.pause(3)  # 改行がまだの前半が書かれる
    result = t.read(before)
    assert result.total == 2 and result.handed == 1 and result.skipped == 1
    assert UNAME in handed_text(result)
    assert "cat /etc" not in everything(result) and ht.NOTE_UNVERIFIED in result.notes


def test_a_line_continued_with_a_backslash_is_unverified(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    before = t.snapshot()
    t.manual("cat /etc/sha\\\r", "cat /etc/sha\\\r\n> ")
    t.manual("dow\r", f"dow\r\n{SHADOW}\r\n{t.prompt}")
    t.cmd("uname -a", UNAME)
    result = t.read(before)
    no_leak(result)
    assert UNAME in handed_text(result) and ht.NOTE_UNVERIFIED in result.notes


def test_a_for_loop_over_several_lines_is_unverified(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    before = t.snapshot()
    t.manual("for f in /etc/shadow; do\r", "for f in /etc/shadow; do\r\n> ")
    t.manual("cat $f\r", "cat $f\r\n> ")
    t.manual("done\r", f"done\r\n{SHADOW}\r\n{t.prompt}")
    t.cmd("uname -a", UNAME)
    result = t.read(before)
    no_leak(result)
    assert result.total == 2 and UNAME in handed_text(result)


def test_history_expansion_is_unverified_and_the_commands_after_it_are_handed_again(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    t.cmd("cat /etc/shadow", "root:$6$beforeturn$OLDHASH:19000::::::")
    before = t.snapshot()
    t.manual("!!\r", f"!!\r\ncat /etc/shadow\r\n{SHADOW}\r\n{t.prompt}")
    t.cmd("uname -a", UNAME)
    result = t.read(before)
    no_leak(result)
    assert ht.UNVERIFIED_LABEL in everything(result)
    assert UNAME in handed_text(result)


def test_the_output_after_an_unverified_command_is_withheld_until_a_verified_one_on_the_same_host(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    before = t.snapshot()
    t.manual("!!\r", f"!!\r\nssh admin@192.0.2.50\r\nadmin@other02:~$ ")  # 何を実行したか分からない。機器の名前が変わった
    t.cmd("uname -a", "remote-secret-output")  # 別の機器の上で打った行：戻らない
    t.run("", prompt=None)
    result = t.read(before)
    assert "remote-secret-output" not in handed_text(result) and UNAME not in handed_text(result)


def test_back_on_the_first_host_the_handing_over_starts_again(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    before = t.snapshot()
    t.manual("!!\r", f"!!\r\nsomething\r\nadmin@other02:~$ ")
    t.manual("id\r", "id\r\nuid=1000(admin)\r\nadmin@other02:~$ ")  # 別の機器の上：渡さない
    t.manual("exit\r", f"exit\r\nlogout\r\n{t.prompt}")  # 戻った（最初の機器名のプロンプト）
    t.cmd("uname -a", UNAME)
    result = t.read(before)
    assert "uid=1000" not in handed_text(result)
    assert UNAME in handed_text(result)


def test_the_unverified_command_is_never_written_into_the_facts(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    before = t.snapshot()
    t.manual("echo hi!!\r", f"echo hi!!\r\nhi{HASH}\r\n{t.prompt}")  # ! を含む行：履歴の展開の疑い
    result = t.read(before)
    assert "hi!!" not in everything(result) and HASH not in everything(result)
    assert result.facts[0].statement.startswith("人が打ったコマンド：" + ht.UNVERIFIED_LABEL)


# --- 「まとめて1件」 ---


def test_the_whole_fact_hands_nothing_when_one_command_is_unverified(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    before = t.snapshot()
    t.manual("alpha\r", f"result-alpha\r\n")  # こだまもプロンプトも無い：コマンドごとには分けられない
    t.manual("cat /etc/sh" + TAB + "\r", f"{SHADOW}\r\n")
    result = t.read(before)
    no_leak(result)
    assert len(result.facts) == 1 and not result.facts[0].handed and "result-alpha" not in result.facts[0].statement
    assert ht.NOTE_UNVERIFIED in result.notes


def test_the_whole_fact_hands_nothing_when_the_omitted_part_has_a_secret_command(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    before = t.snapshot()
    for number in range(21):
        t.manual(f"echo n{number}\r", f"n{number}-output\r\n")  # 21個とも分けられない形
    t.manual("cat /etc/shadow\r", f"{SHADOW}\r\n")  # 22個目（上限の20個を超える分）
    result = t.read(before)
    no_leak(result)
    assert result.handed == 0 and len(result.facts) == 1 and "n0-output" not in everything(result)
    assert result.total == 22


def test_the_whole_fact_is_handed_when_everything_is_verified_and_allowed(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    before = t.snapshot()
    t.manual("alpha\r", "result-alpha\r\n")
    t.manual("beta\r", "result-beta\r\n")
    result = t.read(before)
    assert len(result.facts) == 1 and result.handed == 2
    assert "result-alpha" in result.facts[0].statement and "result-beta" in result.facts[0].statement


# --- 途切れ・一時停止・パスワード・貼り付け・登録コマンド・20件 ---


def test_a_paused_log_hands_nothing(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    before = t.snapshot()
    t.cmd("uname -a", UNAME)
    assert t.writer.pause() and t.writer.resume()
    t.cmd("hostname", "web01")
    result = t.read(before)
    assert not result.log_ok and result.facts == () and result.notes == (ht.NOTE_NO_LOG,)


def test_a_log_that_was_not_taken_hands_nothing(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    result = ht.read_human_turn(ht.snapshot_logs(None), t.info(), mask=str, cut=str, allowed_of=lambda _c: (True, ""))
    assert result.notes == (ht.NOTE_NO_LOG,) and not result.log_ok


def test_the_password_typed_is_never_in_the_facts_and_the_commands_after_it_work(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    before = t.snapshot()
    t.cmd("su -", "")
    t.feed("Password: ")  # 機器がパスワードを聞く（行の終わりの印は Password: ）
    t.writer.sent("keys", "hunter2-fake\r")  # 文字は返ってこない（エコーしない）
    t.feed(f"\r\n{t.prompt}")
    t.cmd("uname -a", UNAME)
    result = t.read(before)
    assert "hunter2-fake" not in everything(result)
    assert any(fact.statement == ht.NOTE_PASSWORD for fact in result.facts)
    assert UNAME in handed_text(result)


def test_a_command_in_the_pasted_text_and_a_registered_command_are_judged(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    before = t.snapshot()
    t.paste("cat /etc/shadow", SHADOW)
    t.registered("cat /etc/gshadow", "root:!::")
    t.paste("uname -a", UNAME)
    t.registered("hostname", "web01")
    result = t.read(before)
    no_leak(result)
    assert result.total == 4 and result.skipped == 2 and result.handed == 2
    assert UNAME in handed_text(result) and "web01" in handed_text(result) and "root:!::" not in everything(result)


def test_an_ai_send_in_the_middle_of_a_line_makes_that_line_unverified(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    before = t.snapshot()
    t.type("cat /etc/")
    t.ai("q")  # 人の打ちかけの行に AI の送信が入った
    t.type("shadow\r")
    t.run(SHADOW)
    t.cmd("uname -a", UNAME)
    result = t.read(before)
    no_leak(result)
    assert UNAME in handed_text(result)


def test_a_cancelled_line_is_not_a_command(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    before = t.snapshot()
    t.type("cat /etc/shadow\x03")
    t.feed(f"^C\r\n{t.prompt}")
    t.cmd("uname -a", UNAME)
    result = t.read(before)
    assert result.total == 1 and UNAME in handed_text(result)


def test_twenty_commands_are_the_limit_and_the_rest_are_judged_too(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    before = t.snapshot()
    for number in range(22):
        t.cmd(f"echo n{number:02d}", f"n{number:02d}")
    t.cmd("cat /etc/shadow", SHADOW)  # 23個目：省略される分
    result = t.read(before)
    no_leak(result)
    assert result.total == 23 and len(result.facts) == 21 and result.handed == 20
    assert result.facts[-1].statement == "ほかに 3 個のコマンドを人が打ちました（省略）"


def test_the_start_of_the_turn_in_the_middle_of_a_prompt_line_still_finds_the_first_command(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    before = t.snapshot()  # プロンプトの行の途中（打つ前）
    t.cmd("uname -a", UNAME)
    result = t.read(before)
    assert result.handed == 1 and UNAME in handed_text(result)


def test_an_end_that_cannot_be_decided_is_not_handed_over(tmp_path, timestamps, plain):
    t = term(tmp_path, timestamps, plain)
    before = t.snapshot()
    t.type("uname -a\r")  # 出力の途中（次のプロンプトがまだ）
    t.feed(UNAME + "\r\n")
    result = t.read(before)
    assert result.handed == 1 and UNAME in handed_text(result)  # 最後のコマンドは、読めたところまで渡す（今までどおり）
