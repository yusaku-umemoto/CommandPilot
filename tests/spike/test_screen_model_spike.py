"""REQ-12 の試し：①ConvoyPilot の読み方と、②pyte の見えない画面を、作った端末の記録で比べる。

確かめるのは「記録された結果」であって、「②が正しいこと」ではない（不合格の結果でも、この試験は通る作り）。
"""

from __future__ import annotations

import ipaddress
import json
import re

import pyte
import pytest

from tests.dev_tree import skip_module_unless_dev_tree
from tests.spike import screen_model_spike as spike
from tests.spike.screen_model_spike import Row, Transcript

skip_module_unless_dev_tree()  # 試しの記録の書き出し先（docs/notes/）が公開用の木に無い

TRANSCRIPTS = spike.load_transcripts()
BY_NAME = {t.name: t for t in TRANSCRIPTS}

# 依頼書の10種類（と、塊を切った形の2件）。名前は記録のファイル名の後ろ
EXPECTED_NAMES = {
    "bash_color",
    "bash_color_split",
    "bash_wrap_long_command",
    "zsh_rprompt",
    "fish_redraw",
    "busybox_ash",
    "ios_more",
    "ios_more_split",
    "bash_vi_fullscreen",
    "bash_less_roundtrip",
    "bash_narrow_40",
    "bash_sudo_i",
}

# 記録ごとの結果（実装のときに読み方を動かし、1件ずつ正しい答えと照らしてから書いた）。
# 並び：①プロンプト・②プロンプト・①エコー・②エコー・全画面（正しい答え）・全画面（②）
EXPECTED_TABLE = {
    "bash_color": (True, True, True, True, False, False),
    "bash_color_split": (True, True, True, True, False, False),
    "bash_wrap_long_command": (True, True, False, True, False, False),
    "zsh_rprompt": (False, True, True, True, False, False),
    "fish_redraw": (False, True, False, True, False, False),
    "busybox_ash": (True, True, True, True, False, False),
    "ios_more": (True, True, True, True, False, False),
    "ios_more_split": (True, True, True, True, False, False),
    "bash_vi_fullscreen": (False, True, True, True, True, True),
    "bash_less_roundtrip": (True, True, True, True, False, False),
    "bash_narrow_40": (True, True, True, True, False, False),
    "bash_sudo_i": (True, True, True, True, False, False),
}


def make_row(shell="bash", cp=True, pp=True, ce=True, pe=True, fs=False, fs2=False, name="x") -> Row:
    return Row(name, shell, cp, pp, ce, pe, fs, fs2)


# --- 記録の形 -------------------------------------------------------------------------------------


def test_there_are_at_least_ten_transcripts_and_they_are_the_agreed_ones():
    assert len(TRANSCRIPTS) >= 10
    assert {t.name for t in TRANSCRIPTS} == EXPECTED_NAMES
    assert {t.shell for t in TRANSCRIPTS} == {"bash", "zsh", "fish", "ash", "ios"}


def test_every_file_has_the_agreed_fields_and_one_file_per_transcript():
    files = sorted(spike.TRANSCRIPT_DIR.glob("*.json"))
    assert len(files) == len(TRANSCRIPTS)
    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        assert set(data) == {"name", "shell", "description", "width", "height", "chunks", "command_sent_at", "command", "answer"}
        assert set(data["answer"]) == {"prompt_line", "echo_text", "fullscreen"}
        assert path.stem.split("_", 1)[1] == data["name"]


@pytest.mark.parametrize("transcript", TRANSCRIPTS, ids=lambda t: t.name)
def test_each_transcript_is_well_formed(transcript: Transcript):
    assert transcript.width >= 20 and transcript.height >= 5
    assert all(isinstance(chunk, str) and chunk for chunk in transcript.chunks)
    assert 1 <= transcript.command_sent_at < len(transcript.chunks)  # 送る前と後の両方に塊がある
    assert transcript.command and transcript.echo_text
    assert transcript.fullscreen == (transcript.prompt_line is None)  # 全画面の中ならプロンプトの行は「無し」
    if transcript.prompt_line is not None:
        assert transcript.prompt_line == transcript.prompt_line.rstrip()
    # 送った後に、エコーの文字が届いている
    assert transcript.command[:3] in "".join(transcript.after_send)


def test_some_transcripts_are_cut_inside_an_escape_sequence_and_between_cr_and_lf():
    cut_in_escape = cr_then_lf = False
    for transcript in TRANSCRIPTS:
        for chunk, following in zip(transcript.chunks, transcript.chunks[1:]):
            cut_in_escape |= re.search(r"\x1b(\[[0-9;?]*)?$", chunk) is not None
            cr_then_lf |= chunk.endswith("\r") and following.startswith("\n")
    assert cut_in_escape and cr_then_lf
    # 切った形は、切っていない形と同じ文字の流れ
    assert "".join(BY_NAME["bash_color_split"].chunks) == "".join(BY_NAME["bash_color"].chunks)
    assert "".join(BY_NAME["ios_more_split"].chunks) == "".join(BY_NAME["ios_more"].chunks)
    assert len(BY_NAME["ios_more_split"].chunks) > len(BY_NAME["ios_more"].chunks)


def test_only_documentation_ip_addresses_appear_in_the_transcripts():
    allowed = [ipaddress.ip_network(net) for net in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")]
    for path in spike.TRANSCRIPT_DIR.glob("*.json"):
        for found in re.findall(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])", path.read_text(encoding="utf-8")):
            assert any(ipaddress.ip_address(found) in net for net in allowed), (path.name, found)


def test_the_transcripts_use_the_agreed_window_sizes_and_prompts():
    assert BY_NAME["bash_narrow_40"].width == 40
    assert BY_NAME["bash_wrap_long_command"].width == 80
    first = BY_NAME["bash_wrap_long_command"]
    assert len("user@web01:~$ ") + len(first.command) > first.width  # プロンプトとコマンドの合計が窓の幅を超える
    assert BY_NAME["ios_more"].prompt_line == "core-sw01#"
    assert BY_NAME["bash_sudo_i"].prompt_line == "root@web01:~#"
    assert BY_NAME["bash_vi_fullscreen"].fullscreen and BY_NAME["bash_vi_fullscreen"].prompt_line is None
    ios = "".join(BY_NAME["ios_more"].chunks)
    assert ios.count(" --More-- ") == 2 and ios.count("\b" * 9 + " " * 8 + "\b" * 9) == 2


# --- 記録ごとの①②の結果 ------------------------------------------------------------------------------


def test_the_results_per_transcript_are_the_recorded_table():
    rows = spike.build_rows(TRANSCRIPTS)
    got = {
        row.name: (
            row.convoy_prompt_ok,
            row.pyte_prompt_ok,
            row.convoy_echo_ok,
            row.pyte_echo_ok,
            row.fullscreen_expected,
            row.fullscreen_pyte,
        )
        for row in rows
    }
    assert got == EXPECTED_TABLE
    assert [row.name for row in rows] == [t.name for t in TRANSCRIPTS]


def test_convoypilot_reading_of_the_zsh_right_prompt_keeps_the_clock_and_stray_key_code():
    """zsh：右プロンプトの時刻が左のプロンプトの後ろに残る（カーソルを戻す制御は読み方が捨てる）。ESC = の「=」も残る。"""
    reading = spike.read_with_convoypilot(BY_NAME["zsh_rprompt"])
    assert reading.prompt.startswith("user@web01 ~ % ") and "10:42:09" in reading.prompt
    assert reading.echo_found and reading.echo_line == "ls"


def test_pyte_reading_of_the_zsh_right_prompt_drops_it_by_cutting_at_the_cursor():
    reading = spike.read_with_pyte(BY_NAME["zsh_rprompt"])
    assert reading.prompt == "user@web01 ~ %"
    assert reading.whole_line.startswith("user@web01 ~ %") and reading.whole_line.endswith("10:42:09")  # 行の全体には残っている


def test_convoypilot_loses_the_wrapped_command_echo_but_pyte_keeps_it():
    """窓の幅を超えるコマンド：「空白＋CR」の CR を、ConvoyPilot の読み方は行の頭へ戻す上書きとして扱う。"""
    transcript = BY_NAME["bash_wrap_long_command"]
    convoy = spike.read_with_convoypilot(transcript)
    assert not convoy.echo_found and convoy.prompt == "user@web01:~$"
    assert spike.read_with_pyte(transcript).echo_found


def test_convoypilot_does_not_read_the_charset_designation_that_fish_sends():
    reading = spike.read_with_convoypilot(BY_NAME["fish_redraw"])
    assert "(B" in reading.prompt  # ESC ( B の「(B」が残る
    assert spike.read_with_pyte(BY_NAME["fish_redraw"]).prompt == "user@web01 ~>"


def test_vi_is_fullscreen_for_pyte_reading_and_convoypilot_cannot_say_so():
    transcript = BY_NAME["bash_vi_fullscreen"]
    seen = spike.read_with_pyte(transcript)
    assert seen.fullscreen and seen.prompt is None
    assert seen.pyte_mode_flag  # pyte の印の一覧には番号が入っている（でも画面は切り替わらない）
    convoy = spike.read_with_convoypilot(transcript)
    assert convoy.prompt  # ①はいつも最後の行を答える
    assert not spike.prompt_is_correct(transcript.prompt_line, convoy.prompt)


def test_less_roundtrip_is_not_fullscreen_at_the_end_and_the_prompt_is_read():
    seen = spike.read_with_pyte(BY_NAME["bash_less_roundtrip"])
    assert not seen.fullscreen and seen.prompt == "user@web01:~$"
    assert not seen.pyte_mode_flag  # 出る合図で印は消える


def test_after_less_pyte_does_not_put_the_cursor_back_where_the_command_was():
    """pyte は 1049 でカーソルの位置を保存・復元しない：less を出た後のプロンプトは、コマンドの次の行ではなく画面の下に出る。"""
    transcript = BY_NAME["bash_less_roundtrip"]
    screen = pyte.Screen(transcript.width, transcript.height)
    stream = pyte.Stream(screen)
    for chunk in transcript.chunks[: transcript.command_sent_at]:
        stream.feed(chunk)
    before = screen.cursor.y
    for chunk in transcript.after_send:
        stream.feed(chunk)
    assert screen.cursor.y == transcript.height - 1 and screen.cursor.y != before + 1


def test_the_ios_more_erase_leaves_a_clean_line_for_pyte_and_the_copy():
    for name in ("ios_more", "ios_more_split"):
        transcript = BY_NAME[name]
        assert spike.read_with_pyte(transcript).prompt == "core-sw01#"
        assert spike.read_with_convoypilot(transcript).prompt == "core-sw01#"


# --- 読み方の部品 ----------------------------------------------------------------------------------


def test_convoy_echo_line_picks_the_command_characters_in_order():
    assert spike.convoy_echo_line("x\nls -l  \nout", "ls -l") == "ls -l"
    assert spike.convoy_echo_line("user@h:~$ ls -l\nout", "ls -l") == "user@h:~$ ls -l"
    assert spike.convoy_echo_line("l\ns\n", "ls") == "s"  # 順に拾うだけなので、行をまたいでも「そろった行」は最後の文字の行
    assert spike.convoy_echo_line("abc", "abd") is None
    assert spike.convoy_echo_line("abc", "") is None


def test_echo_is_found_even_when_the_line_has_scrolled_off_the_screen():
    """上へ流れて画面から消えた行も、履歴で追える。"""
    screen = pyte.HistoryScreen(10, 3, history=100)
    stream = pyte.Stream(screen)
    stream.feed("a\r\nb\r\n$ ")
    anchor = (len(screen.history.top) + screen.cursor.y, screen.cursor.x)
    assert anchor == (2, 2)
    stream.feed("ls\r\n1\r\n2\r\n3\r\n4\r\n$ ")
    assert len(screen.history.top) > 0
    assert spike._echo_from(screen, anchor, "ls")
    assert not spike._echo_from(screen, anchor, "pwd")
    assert not any("ls" in row for row in screen.display)  # 今の画面にはもう無い


def test_echo_joins_the_wrapped_rows_without_trimming_spaces():
    screen = pyte.HistoryScreen(10, 4, history=100)
    stream = pyte.Stream(screen)
    stream.feed("$ ")
    stream.feed("echo a b c d e f")  # 10桁で折り返す
    assert spike._echo_from(screen, (0, 2), "echo a b c d e f")


def test_prompt_is_correct_rules():
    assert spike.prompt_is_correct("a$", "a$")
    assert spike.prompt_is_correct("a$", "a$   ")  # 右の空白を除いて一致
    assert not spike.prompt_is_correct("a$", " a$")  # 左の空白は除かない
    assert not spike.prompt_is_correct("a$", "a$ 10:42")
    assert not spike.prompt_is_correct("a$", None)
    assert spike.prompt_is_correct(None, None)  # 全画面のアプリの中では「プロンプトにいない」が正しい
    assert not spike.prompt_is_correct(None, "a$")


# --- 代替画面の数え方 -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        ("", False),
        ("\x1b[?1049h", True),
        ("\x1b[?1049h...\x1b[?1049l", False),
        ("\x1b[?1049h...\x1b[?1049l\x1b[?1049h", True),
        ("\x1b[?47h", True),
        ("\x1b[?47h\x1b[?47l", False),
        ("\x1b[?1047h", True),
        ("\x1b[?1047h\x1b[?1047l", False),
        ("\x1b[?1049;25h", True),  # ; で区切って並んだ合図
        ("\x1b[?25;1049h", True),
        ("\x1b[?1049h\x1b[?25;1049l", False),
        ("\x1b[?2004h\x1b[?25h", False),  # ほかの私的な設定は数えない
        ("\x1b[1049h", False),  # ? が無いものは別の設定
        ("\x1b[?1048h", False),  # 1048 はカーソルの保存だけ
    ],
)
def test_alt_screen_state(text, expected):
    assert spike.alt_screen_state(text) is expected


def test_alt_screen_state_counts_a_signal_cut_at_the_chunk_boundary_because_the_text_is_joined():
    chunks = ["abc\x1b[?10", "49h", "vi screen"]
    assert spike.alt_screen_state("".join(chunks))
    assert not any(spike.alt_screen_state(chunk) for chunk in chunks)  # 塊を1つずつ見ていたら拾えない
    cut = Transcript("t", "bash", "", 20, 5, ("$ ", "vi", "\x1b[?10", "49h"), 1, "vi", None, "vi", True)
    assert spike.read_with_pyte(cut).fullscreen


def test_pyte_has_no_alt_screen_it_only_records_the_mode_number():
    """pyte 0.8.2：1049 の合図は印の一覧に番号を入れるだけ。画面は切り替わらず、出ても元の画面もカーソルも戻らない。"""
    facts = spike.pyte_alt_screen_facts()
    assert facts == {
        "mode_flag_after_enter": True,
        "main_survives_enter": False,  # 画面を消す操作で、元の画面の文字が消える（別の画面に切り替わっていない）
        "mode_flag_after_exit": False,
        "main_restored_after_exit": False,
        "cursor_restored_after_exit": False,
    }


# --- 割合・合否の計算 ----------------------------------------------------------------------------------


def rows_with(total: int, pyte_wrong: int, shell: str = "bash") -> list[Row]:
    return [make_row(shell, cp=index >= pyte_wrong, pp=index >= pyte_wrong, name=str(index)) for index in range(total)]


def test_summary_19_of_20_is_95_percent_and_passes():
    summary = spike.summarize(rows_with(20, 1))
    assert summary.total == 20 and summary.pyte_prompt == 19
    assert summary.pyte_prompt_ratio == pytest.approx(0.95)
    assert summary.passed


def test_summary_18_of_20_fails():
    summary = spike.summarize(rows_with(20, 2))
    assert summary.pyte_prompt_ratio == pytest.approx(0.90)
    assert not summary.passed


def test_summary_12_of_12_passes_and_11_of_12_fails():
    assert spike.summarize(rows_with(12, 0)).passed
    assert not spike.summarize(rows_with(12, 1)).passed  # 91.7%


def test_the_ratio_is_not_enough_when_a_shell_is_worse_than_convoypilot():
    rows = [make_row("bash", name=str(i)) for i in range(19)] + [make_row("zsh", cp=True, pp=True, ce=True, pe=False, name="z")]
    # プロンプトは 20/20 で割合は満たすが、zsh は②のエコーが①より少ない
    summary = spike.summarize(rows)
    assert summary.pyte_prompt_ratio == 1.0
    assert summary.worse_shells == ("zsh",)
    assert not summary.passed


def test_worse_shells_counts_per_shell_prompt_or_echo():
    rows = [
        make_row("bash", cp=True, pp=True, ce=True, pe=True),
        make_row("bash", cp=False, pp=True, ce=False, pe=True),  # ②が良い分は他の記録の悪さを埋めない（シェルの合計で比べる）
        make_row("zsh", cp=True, pp=False, ce=True, pe=True),  # プロンプトが悪い
        make_row("fish", cp=False, pp=True, ce=True, pe=False),  # エコーが悪い
        make_row("ash", cp=True, pp=True, ce=True, pe=True),
    ]
    assert spike.worse_shells(rows) == ("zsh", "fish")
    # 同じシェルの中では合計で比べる：①が1件悪く②が別の1件悪ければ同じ数なので「悪い」とはしない
    even = [make_row("ios", cp=False, pp=True), make_row("ios", cp=True, pp=False)]
    assert spike.worse_shells(even) == ()


def test_summary_counts_the_other_numbers_and_rejects_zero_rows():
    rows = [
        make_row("bash", cp=False, pp=True, ce=False, pe=True, fs=True, fs2=True, name="a"),
        make_row("bash", cp=True, pp=True, ce=True, pe=True, fs=False, fs2=True, name="b"),  # 全画面の判定が誤り
    ]
    summary = spike.summarize(rows)
    assert (summary.convoy_prompt, summary.pyte_prompt, summary.convoy_echo, summary.pyte_echo) == (1, 2, 1, 2)
    assert summary.fullscreen_correct == 1
    assert summary.convoy_prompt_ratio == 0.5 and summary.pyte_echo_ratio == 1.0 and summary.convoy_echo_ratio == 0.5
    with pytest.raises(ValueError):
        spike.summarize([])


def test_render_report_has_the_table_the_ratios_and_the_verdict_in_the_last_line():
    report = spike.render_report(rows_with(20, 1))
    assert "| 記録 | シェル |" in report and report.count("\n| ") >= 20
    assert "②のプロンプトの正解：19/20（95.0%）" in report
    assert report.splitlines()[-1].startswith("- 判定：合格")
    assert spike.render_report(rows_with(20, 2)).splitlines()[-1].startswith("- 判定：不合格")
    assert "（誤り）" in spike.render_table([make_row(fs=False, fs2=True)])


# --- notes との一致 ----------------------------------------------------------------------------------


NOTES = spike.NOTES_PATH.read_text(encoding="utf-8")


def test_the_notes_table_ratios_and_verdict_are_the_computed_ones():
    rows = spike.build_rows(TRANSCRIPTS)
    assert spike.notes_block(NOTES) == spike.render_report(rows)


def test_the_notes_end_with_the_verdict_and_it_matches_the_computation():
    summary = spike.summarize(spike.build_rows(TRANSCRIPTS))
    last = NOTES.rstrip().splitlines()[-1]
    assert last.startswith("**合格**：" if summary.passed else "**不合格**：")


def test_the_notes_state_the_facts_about_pyte_and_the_limits():
    for word in (
        "ESC[?1049h",
        "印の一覧",
        "カーソルより右を捨てる",
        "折り返し",
        "作り物",
        "UTF-8",
        "Windows",
        "②が①より悪かったシェル",
        "pyte==0.8.2",
    ):
        assert word in NOTES, word
    # 記録の一覧：全部の記録の名前が書いてある
    for name in EXPECTED_NAMES:
        assert name in NOTES, name
