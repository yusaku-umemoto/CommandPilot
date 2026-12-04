"""見えない端末の画面の部品（REQ-21）。記録・代替画面・画面外の行・全角・読む口を、セッションなしで確かめる。値はすべて架空。"""

from __future__ import annotations

import threading

import pytest

from commandpilot.terminal.screen import (
    UNAVAILABLE_BEHIND,
    UNAVAILABLE_BROKEN,
    ScreenModel,
    ScreenSnapshot,
    ScreenUnavailable,
)
from tests.spike.screen_model_spike import load_transcripts, prompt_is_correct, read_with_pyte
from tests.terminal.fakes import wait_until

WAIT = 5.0
ESC = "\x1b"


@pytest.fixture
def models():
    made: list[ScreenModel] = []

    def make(columns: int = 80, rows: int = 24) -> ScreenModel:
        model = ScreenModel(columns, rows)
        made.append(model)
        return model

    yield make
    for model in made:
        model.close()


def snap(model: ScreenModel) -> ScreenSnapshot:
    got = model.snapshot(WAIT)
    assert isinstance(got, ScreenSnapshot), got
    return got


def feed_all(model: ScreenModel, *chunks: str) -> ScreenSnapshot:
    for chunk in chunks:
        model.feed(chunk)
    return snap(model)


class Gate:
    """流すスレッドを止める（`release` まで、取り出した塊を画面へ流さない）。"""

    def __init__(self, model: ScreenModel) -> None:
        self._open = threading.Event()
        original = model._apply

        def held(item):
            self._open.wait(WAIT)
            original(item)

        model._apply = held

    def release(self) -> None:
        self._open.set()


# ---------------------------------------------------------------- 記録（REQ-12 の12件）


TRANSCRIPTS = load_transcripts()


def test_there_are_twelve_transcripts():
    assert len(TRANSCRIPTS) == 12


@pytest.mark.parametrize("transcript", TRANSCRIPTS, ids=[t.name for t in TRANSCRIPTS])
def test_a_transcript_gives_the_expected_prompt_line_and_alternate_screen_flag(models, transcript):
    model = models(transcript.width, transcript.height)
    got = feed_all(model, *transcript.chunks)
    assert (got.columns, got.rows) == (transcript.width, transcript.height)
    assert got.in_alternate_screen is transcript.fullscreen
    prompt = None if got.in_alternate_screen else got.cursor_left_text.rstrip()
    assert prompt_is_correct(transcript.prompt_line, prompt), (transcript.prompt_line, prompt)


@pytest.mark.parametrize("transcript", TRANSCRIPTS, ids=[t.name for t in TRANSCRIPTS])
def test_the_snapshot_agrees_with_the_reading_of_the_spike(models, transcript):
    model = models(transcript.width, transcript.height)
    got = feed_all(model, *transcript.chunks)
    seen = read_with_pyte(transcript)
    assert got.in_alternate_screen is seen.fullscreen
    if not got.in_alternate_screen:
        assert got.lines[got.cursor_row] == seen.whole_line
        assert got.cursor_left_text.rstrip() == seen.prompt


def test_the_cursor_row_text_is_part_of_the_snapshot_lines(models):
    got = feed_all(models(), "show version\r\nswitch01# ")
    assert got.lines[0] == "show version"
    assert got.lines[1] == "switch01#"
    assert (got.cursor_row, got.cursor_column) == (1, 10)
    assert got.cursor_left_text == "switch01# "  # カーソルより左は右の空白を残す
    assert len(got.lines) == got.rows == 24
    assert all(line == line.rstrip() for line in got.lines)


# ---------------------------------------------------------------- 代替画面


ENTER = f"{ESC}[?1049h"
LEAVE = f"{ESC}[?1049l"


def test_entering_the_alternate_screen_inside_and_leaving_outside(models):
    model = models(20, 5)
    assert feed_all(model, "main line\r\n$ ").in_alternate_screen is False
    got = feed_all(model, f"{ENTER}{ESC}[H{ESC}[2J~\r\n~ vi screen")
    assert got.in_alternate_screen is True
    assert got.lines[:2] == ("~", "~ vi screen")
    assert "main line" not in got.lines  # 代替の画面には通常の画面の中身が無い
    got = feed_all(model, LEAVE)
    assert got.in_alternate_screen is False
    assert got.lines[0] == "main line" and got.lines[1] == "$"  # 入る前の行が戻る
    assert (got.cursor_row, got.cursor_column) == (1, 2)  # カーソルも入る前の位置
    got = feed_all(model, "ls")
    assert got.lines[1] == "$ ls"  # 出た後は元の画面の判定に戻る


def test_a_vi_like_transcript_ends_inside_and_a_less_roundtrip_ends_outside(models):
    by_name = {t.name: t for t in TRANSCRIPTS}
    vi, less = by_name["bash_vi_fullscreen"], by_name["bash_less_roundtrip"]
    assert feed_all(models(vi.width, vi.height), *vi.chunks).in_alternate_screen is True
    assert feed_all(models(less.width, less.height), *less.chunks).in_alternate_screen is False


@pytest.mark.parametrize("number", [47, 1047])
def test_47_and_1047_keep_the_cursor_of_the_alternate_screen_when_leaving(models, number):
    model = models(20, 5)
    feed_all(model, "main line\r\n$ ")
    got = feed_all(model, f"{ESC}[?{number}h{ESC}[2J{ESC}[4;9Halt")
    assert got.in_alternate_screen and got.lines[3] == "alt".rjust(11)
    got = feed_all(model, f"{ESC}[?{number}l")
    assert not got.in_alternate_screen
    assert got.lines[0] == "main line" and got.lines[1] == "$"
    assert (got.cursor_row, got.cursor_column) == (3, 11)  # 代替の画面のカーソルを引き継ぐ（?1049 と違う）


def test_1049_returns_to_the_cursor_saved_on_entering_even_if_it_moved_inside(models):
    model = models(20, 5)
    feed_all(model, "a\r\nbb\r\n$ ")
    got = feed_all(model, f"{ENTER}{ESC}[1;1Hxyz{LEAVE}")
    assert (got.cursor_row, got.cursor_column) == (2, 2)


def test_1049_is_entered_with_an_empty_alternate_screen_each_time(models):
    model = models(20, 5)
    feed_all(model, f"{ENTER}first{LEAVE}")
    got = feed_all(model, ENTER)
    assert got.in_alternate_screen and got.lines == ("",) * 5


@pytest.mark.parametrize("sequence", [f"{ESC}[?1049;25h", f"{ESC}[?25;1049h", f"{ESC}[?47;1000h"])
def test_numbers_joined_with_semicolons_are_counted(models, sequence):
    assert feed_all(models(), sequence).in_alternate_screen is True


def test_numbers_joined_with_semicolons_also_leave(models):
    model = models()
    feed_all(model, f"{ESC}[?1049;25h")
    assert feed_all(model, f"{ESC}[?25;1049l").in_alternate_screen is False


@pytest.mark.parametrize("sequence", [f"{ESC}[?1048h", f"{ESC}[?1049", f"{ESC}[1049h", f"{ESC}[?104h", f"{ESC}[?10490h"])
def test_other_numbers_do_not_count(models, sequence):
    assert feed_all(models(), sequence).in_alternate_screen is False


def test_1048_alone_does_not_enter_or_leave(models):
    model = models()
    feed_all(model, ENTER)
    assert feed_all(model, f"{ESC}[?1048l").in_alternate_screen is True


@pytest.mark.parametrize("cut", range(1, len(f"{ESC}[?1049h")))
def test_a_sequence_split_between_chunks_gives_the_same_result_as_one_chunk(models, cut):
    body = "main\r\n$ "
    whole = feed_all(models(20, 5), body + ENTER + "~ alt")
    pieces = [body + ENTER[:cut], ENTER[cut:] + "~ alt"]
    assert feed_all(models(20, 5), *pieces) == whole
    assert whole.in_alternate_screen is True
    left = feed_all(models(20, 5), body + ENTER + "x" + LEAVE[:cut], LEAVE[cut:] + "$ ")
    assert left.in_alternate_screen is False and left.lines[0] == "main" and left.lines[1] == "$ $"


def test_a_sequence_split_into_single_characters(models):
    model = models(20, 5)
    got = feed_all(model, *("ab" + ENTER + "cd"))
    assert got.in_alternate_screen is True
    assert got.lines[0] == "  cd"  # 代替の画面へは、入る前のカーソルの桁（2）が引き継がれる


def test_a_lone_escape_at_the_end_waits_for_the_next_chunk(models):
    model = models(20, 5)
    feed_all(model, "abc\x1b")
    got = feed_all(model, "[2Jx")
    assert got.lines[0] == "   x"  # 画面を消す合図として実行され、カーソルの桁（3）に x が出る
    assert "[2J" not in "".join(got.lines)  # 合図の続きが文字として出ない


def test_the_alternate_screen_is_resized_with_the_normal_one(models):
    model = models(80, 24)
    feed_all(model, "main\r\n$ ")
    feed_all(model, ENTER)
    model.resize(100, 30)
    got = snap(model)
    assert (got.columns, got.rows, got.in_alternate_screen) == (100, 30, True)
    got = feed_all(model, LEAVE)
    assert (got.columns, got.rows, got.in_alternate_screen) == (100, 30, False)
    assert got.lines[0] == "main"


def test_a_remembered_cursor_outside_a_shrunk_screen_is_pulled_in(models):
    model = models(80, 24)
    feed_all(model, "\r\n" * 20 + "$ ")
    feed_all(model, ENTER)
    model.resize(40, 10)
    got = feed_all(model, LEAVE)
    assert 0 <= got.cursor_row < 10 and 0 <= got.cursor_column <= 40


def test_a_reset_of_the_terminal_wide_modes_is_shared_between_the_screens(models):
    model = models(20, 5)
    feed_all(model, f"{ESC}[?25l")  # カーソルを隠す
    feed_all(model, ENTER)
    feed_all(model, f"{ESC}[?25h")
    got = feed_all(model, LEAVE)
    assert got.in_alternate_screen is False
    assert model._normal.cursor.hidden is False  # 端末全体の設定は出たあとも引き継ぐ


# ---------------------------------------------------------------- 画面外の行は持たない


def test_lines_scrolled_off_the_screen_are_not_kept(models):
    model = models(20, 24)
    got = feed_all(model, "".join(f"line{i:03d}\r\n" for i in range(100)) + "$ ")
    assert got.lines == tuple(f"line{i:03d}" for i in range(77, 100)) + ("$",)  # 見えている最後の24行だけ
    text = "\n".join(got.lines)
    assert "line076" not in text and "line000" not in text
    public = {name for name in dir(model) if not name.startswith("_")}
    assert not public & {"history", "scrollback", "lines_above", "read_line", "line", "lines"}  # 流れた行を読む口は無い


# ---------------------------------------------------------------- 全角の文字の幅（xterm.js 6.0.0 の幅の表と同じ数え方）


@pytest.mark.parametrize(
    ("text", "column"),
    [
        ("日本語", 6),  # 漢字は2桁
        ("ひらがなカタカナ", 16),  # かな（全角）は2桁
        ("ＡＢＣ", 6),  # 全角の英字は2桁
        ("ｱｲｳ", 3),  # 半角カナは1桁
        ("ab日本", 6),
        ("±", 1),  # 幅があいまいな文字は1桁
        ("─", 1),
        ("①", 1),
        ("Ω", 1),
        ("→", 1),
        ("±─①Ω→", 5),
    ],
)
def test_the_cursor_column_counts_cells_like_xterm_js(models, text, column):
    got = feed_all(models(), text)
    assert got.cursor_column == column and got.cursor_row == 0


def test_a_japanese_prompt_line_is_read_in_characters_not_cells(models):
    got = feed_all(models(), "日本語# ")
    assert got.lines[0] == "日本語#"
    assert got.cursor_column == 8
    assert got.cursor_left_text == "日本語# "  # 全角の文字の右の空きマスは文字に数えない


def test_the_cursor_after_a_full_line_is_the_column_count(models):
    got = feed_all(models(10, 3), "0123456789")
    assert got.cursor_column == 10 and got.cursor_row == 0  # xterm.js と同じ（次の文字で折り返す）
    got = feed_all(models(10, 3), "01234567あ")
    assert got.cursor_column == 10 and got.lines[0] == "01234567あ"


# ---------------------------------------------------------------- 読む口


def test_a_reader_gets_unavailable_without_content_when_the_screen_model_is_behind(models):
    model = models(20, 5)
    gate = Gate(model)
    model.feed("secret screen text")
    model.feed("more")
    got = model.snapshot(0.05)
    assert isinstance(got, ScreenUnavailable)
    assert got.reason == UNAVAILABLE_BEHIND and got.pending == 2
    assert not hasattr(got, "lines") and not hasattr(got, "cursor_row")  # 古い画面を間違って使えない
    gate.release()
    latest = snap(model)
    assert latest.lines[0] == "secret screen textmo"  # 20桁で折り返す
    assert latest.lines[1] == "re"


def test_a_snapshot_with_nothing_pending_returns_even_with_zero_wait(models):
    model = models()
    model.feed("abc")
    assert wait_until(lambda: isinstance(model.snapshot(0), ScreenSnapshot))
    assert model.snapshot(0).lines[0] == "abc"


def test_a_zero_wait_while_behind_returns_unavailable(models):
    model = models()
    gate = Gate(model)
    model.feed("abc")
    assert isinstance(model.snapshot(0), ScreenUnavailable)
    gate.release()


@pytest.mark.parametrize("bad", [-1, True, None, "1"])
def test_the_wait_must_be_given_as_a_non_negative_number(models, bad):
    with pytest.raises(ValueError):
        models().snapshot(bad)


def test_the_snapshot_is_never_taken_in_the_middle_of_writing(models):
    """流している途中に読んでも、各回の写しは「ここまで流した」状態のどれか（半端な画面を返さない）。"""
    model = models(20, 3)
    rows = [f"{i:02d}" * 5 for i in range(30)]
    stop = threading.Event()
    seen: list[ScreenSnapshot] = []

    def reader():
        while not stop.is_set():
            got = model.snapshot(WAIT)
            if isinstance(got, ScreenSnapshot):
                seen.append(got)

    thread = threading.Thread(target=reader)
    thread.start()
    try:
        for row in rows:
            model.feed(f"{ESC}[H{row[:10]}{ESC}[2;1H{row[:10]}{ESC}[3;1H{row[:10]}")
    finally:
        snap(model)
        stop.set()
        thread.join(WAIT)
    for got in seen:
        top = got.lines[0]
        assert got.lines[1] == top and got.lines[2] == top  # 3行が同じ塊の途中で入れ替わった画面は無い


def test_pyte_failing_makes_every_later_read_unavailable_as_broken(models):
    model = models()
    model.feed("ok")
    assert snap(model).lines[0] == "ok"

    def boom(text):
        raise ValueError("画面の中の文字が入る例外の文")

    model._normal_stream.feed = boom
    model.feed("next")
    got = model.snapshot(WAIT)
    assert isinstance(got, ScreenUnavailable) and got.reason == UNAVAILABLE_BROKEN
    assert model.is_broken
    model.feed("after")
    again = model.snapshot(WAIT)
    assert isinstance(again, ScreenUnavailable) and again.reason == UNAVAILABLE_BROKEN
    assert "画面の中の文字" not in repr(got) and "画面の中の文字" not in repr(model._broken)  # 例外の文は持たない


def test_feeding_returns_at_once_even_when_the_model_is_stuck(models):
    model = models()
    gate = Gate(model)
    for _ in range(1000):
        model.feed("x")
    got = model.snapshot(0)
    assert isinstance(got, ScreenUnavailable) and got.pending == 1000
    gate.release()
    got = snap(model)
    assert got.lines[0] == "x" * 80 and got.lines[12] == "x" * 40 and got.lines[13] == ""  # 1000 文字は 80 桁で折り返す


def test_after_close_the_last_screen_can_still_be_read_and_the_thread_ends(models):
    model = models(20, 3)
    model.feed("abc")
    model.feed("def")
    model.close()
    assert not model.thread_alive
    assert snap(model).lines[0] == "abcdef"  # 閉じる前に入れた分は流し終えている
    model.feed("ignored")
    assert snap(model).lines[0] == "abcdef"
    model.close()  # 何度呼んでもよい


# ---------------------------------------------------------------- 大きさ


def test_resize_changes_the_size_of_the_snapshot(models):
    model = models(80, 24)
    got = snap(model)
    assert (got.columns, got.rows, len(got.lines)) == (80, 24, 24)
    model.resize(120, 40)
    assert model.size == (120, 40)
    got = snap(model)
    assert (got.columns, got.rows, len(got.lines)) == (120, 40, 40)


def test_a_resize_applies_in_the_order_it_arrived_among_the_text(models):
    before = models(80, 24)
    before.feed("0123456789")
    before.resize(5, 3)
    after = models(80, 24)
    after.resize(5, 3)
    after.feed("0123456789")
    assert snap(before).lines[0] == "01234"
    assert snap(after).lines[:2] == ("01234", "56789")


@pytest.mark.parametrize("size", [(0, 24), (80, 0), (-1, 5), (True, 5), (80.0, 24), ("80", 24)])
def test_wrong_sizes_are_refused(models, size):
    with pytest.raises(ValueError):
        ScreenModel(*size)
    with pytest.raises(ValueError):
        models().resize(*size)


# ---------------------------------------------------------------- 途中で読んでも読まなくても、結果は同じ


def _final_snapshot(models, columns, rows, ops, read_between):
    """操作（文字の塊・大きさの変更）を順に入れ、最後の写しを返す。`read_between` なら、1つ入れるたびに写しを読む。"""
    model = models(columns, rows)
    for kind, *args in ops:
        getattr(model, kind)(*args)
        if read_between:
            snap(model)
    return snap(model)


def _same_with_and_without_reading(models, columns, rows, ops):
    quiet = _final_snapshot(models, columns, rows, ops, read_between=False)
    reading = _final_snapshot(models, columns, rows, ops, read_between=True)
    assert reading == quiet
    return quiet


def test_deleting_lines_gives_the_same_result_whether_or_not_the_snapshot_was_read_between(models):
    ops = [("feed", "r0\r\nr1\r\nr2"), ("feed", f"{ESC}[1;1H{ESC}[3M")]
    got = _same_with_and_without_reading(models, 20, 6, ops)
    assert got.lines == ("",) * 6  # 消した行は全部空（表に無い行も空として動かす）


def test_inserting_lines_gives_the_same_result_whether_or_not_the_snapshot_was_read_between(models):
    ops = [("feed", "a\r\nb\r\nc"), ("feed", f"{ESC}[1;1H{ESC}[2L"), ("feed", "x")]
    got = _same_with_and_without_reading(models, 20, 6, ops)
    assert got.lines == ("x", "", "a", "b", "c", "")


def test_shrinking_the_rows_gives_the_same_result_whether_or_not_the_snapshot_was_read_between(models):
    ops = [("feed", "a\r\nrouter# "), ("resize", 80, 24)]
    got = _same_with_and_without_reading(models, 80, 40, ops)
    assert got.lines[0] == "a" and got.lines[1] == "router#" and got.rows == 24


def test_reading_the_snapshot_does_not_add_rows_to_the_pyte_table(models):
    model = models(20, 6)
    feed_all(model, "a")
    before = dict(model._normal.buffer)
    snap(model)
    snap(model)
    assert set(model._normal.buffer) == set(before) == {0}


def test_a_random_mix_of_text_line_edits_resizes_and_alternate_screens_does_not_depend_on_reading(models):
    import random

    pieces = ["abc", "日本語", "\r\n", "\r\n\r\n", f"{ESC}[M", f"{ESC}[2M", f"{ESC}[L", f"{ESC}[3L", f"{ESC}[H",
              f"{ESC}[2;3H", f"{ESC}M", f"{ESC}[2J", f"{ESC}[K", ENTER, LEAVE, f"{ESC}[?47h", f"{ESC}[?47l", "$ "]
    for seed in range(40):
        rng = random.Random(seed)
        ops = []
        for _ in range(25):
            if rng.random() < 0.15:
                ops.append(("resize", rng.randint(5, 30), rng.randint(3, 12)))
            else:
                ops.append(("feed", "".join(rng.choice(pieces) for _ in range(rng.randint(1, 4)))))
        _same_with_and_without_reading(models, 20, 8, ops)


# ---------------------------------------------------------------- 行を減らすときは xterm.js と同じ規則（カーソルが同じ行に残る）


def test_shrinking_rows_keeps_a_screen_with_a_few_lines_and_the_cursor_as_they_are(models):
    ops = [("feed", "one\r\ntwo\r\n$ "), ("resize", 80, 24)]
    got = _same_with_and_without_reading(models, 80, 40, ops)
    assert (got.columns, got.rows) == (80, 24)
    assert got.lines[:3] == ("one", "two", "$")
    assert (got.cursor_row, got.cursor_column) == (2, 2) and got.cursor_left_text == "$ "


def test_shrinking_rows_removes_the_lines_below_the_cursor_first(models):
    ops = [("feed", f"{ESC}[36;1Hbottom text{ESC}[6;1Htop part"), ("resize", 80, 24)]
    got = _same_with_and_without_reading(models, 80, 40, ops)
    assert got.lines[5] == "top part" and "bottom text" not in "".join(got.lines)
    assert got.cursor_row == 5


def test_a_prompt_on_row_30_of_120x40_comes_to_the_last_row_when_shrunk_to_80x24(models):
    body = "".join(f"line{i:02d}\r\n" for i in range(29)) + "router# "
    ops = [("feed", body), ("resize", 80, 24)]
    got = _same_with_and_without_reading(models, 120, 40, ops)
    assert got.lines[23] == "router#" and got.lines[0] == "line06" and got.lines[22] == "line28"  # 上の6行が押し出される
    assert (got.cursor_row, got.cursor_column) == (23, 8)
    assert got.cursor_left_text == "router# "


def test_text_fed_after_shrinking_appears_on_the_prompt_row(models):
    model = models(120, 40)
    model.feed("".join(f"line{i:02d}\r\n" for i in range(29)) + "router# ")
    model.resize(80, 24)
    got = feed_all(model, "show ver")
    assert got.lines[23] == "router# show ver"
    assert got.cursor_left_text == "router# show ver" and (got.cursor_row, got.cursor_column) == (23, 16)


def test_the_alternate_screen_and_the_cursor_to_return_to_follow_the_same_rule(models):
    body = "".join(f"line{i:02d}\r\n" for i in range(29)) + "router# "
    model = models(120, 40)
    model.feed(body)
    model.feed(ENTER)
    model.feed(f"{ESC}[2J{ESC}[30;1Halt prompt")  # 代替の画面の30行目にカーソルがある
    model.resize(80, 24)
    got = snap(model)
    assert got.in_alternate_screen and got.lines[23] == "alt prompt" and got.cursor_row == 23
    got = feed_all(model, LEAVE)
    assert got.lines[23] == "router#" and got.lines[0] == "line06"
    assert (got.cursor_row, got.cursor_column) == (23, 8)  # 入る前のカーソルも同じ行に残る


def test_growing_the_rows_adds_empty_lines_below_and_keeps_the_cursor(models):
    got = feed_all(models(20, 5), "a\r\n$ ")
    model = models(20, 5)
    model.feed("a\r\n$ ")
    model.resize(30, 9)
    got = snap(model)
    assert (got.columns, got.rows, len(got.lines)) == (30, 9, 9)
    assert got.lines[:2] == ("a", "$") and (got.cursor_row, got.cursor_column) == (1, 2)


# ---------------------------------------------------------------- pyte が失敗した瞬間に、途中の画面を返さない


def test_a_reader_waiting_for_the_lock_never_gets_the_screen_of_a_failing_write(models):
    """流している途中で pyte が失敗しても、その間に入った読む口は写しを返さず「読めなかった」を返す。"""
    model = models(20, 5)
    model.feed("before")
    snap(model)
    entered = threading.Event()
    proceed = threading.Event()
    original = model._normal_stream.feed

    def half_then_fail(text):
        model._normal.draw("HALF")  # 途中まで流した状態
        entered.set()
        proceed.wait(WAIT)
        raise ValueError("失敗")

    model._normal_stream.feed = half_then_fail
    model.feed("next")
    assert entered.wait(WAIT)
    results: list = []
    reader = threading.Thread(target=lambda: results.append(model.snapshot(WAIT)))
    # 読む口は、流し終えた数が増えるのを待っている。失敗の印の前に画面のロックを外されても、途中の画面は返さない
    reader.start()
    proceed.set()
    reader.join(WAIT)
    model._normal_stream.feed = original
    assert len(results) == 1 and isinstance(results[0], ScreenUnavailable)
    assert results[0].reason == UNAVAILABLE_BROKEN


def test_the_screen_keeps_the_requested_size_even_if_the_device_asks_for_132_columns(models):
    got = feed_all(models(80, 24), f"{ESC}[?3h")
    assert (got.columns, got.rows) == (80, 24)
