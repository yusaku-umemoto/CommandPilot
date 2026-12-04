"""見えない画面をセッションの③の受け手につなぐ（REQ-21）。偽のリンクのセッション。値はすべて架空。"""

from __future__ import annotations

import threading

import pytest

from commandpilot.terminal.screen import ScreenModel, ScreenSnapshot, ScreenUnavailable
from commandpilot.terminal.session import RECEIVER_LOG, RECEIVER_SCREEN, RECEIVER_SCREEN_MODEL
from tests.terminal.fakes import Collector, make_session, wait_until

WAIT = 5.0
ESC = "\x1b"


@pytest.fixture
def kit():
    models: list[ScreenModel] = []
    sessions = []

    def build(chunks, size=(80, 24), **options):
        shared: list = []
        session, link, events = make_session(chunks, start=False, size=size, **options)
        sessions.append(session)
        model = ScreenModel(*size)
        models.append(model)
        screen, log = Collector("screen", shared), Collector("log", shared)
        session.add_receiver(RECEIVER_SCREEN, screen)
        session.add_receiver(RECEIVER_LOG, log)
        session.add_receiver(RECEIVER_SCREEN_MODEL, model.feed)
        session.add_resize_handler(model.resize)
        return session, link, events, model, screen, log

    yield build
    for session in sessions:
        session.close()
    for model in models:
        model.close()


def snap(model: ScreenModel) -> ScreenSnapshot:
    got = model.snapshot(WAIT)
    assert isinstance(got, ScreenSnapshot), got
    return got


# 順が入れ替わると合わない並び：2つ目の塊が先頭へ戻って X を書く
CHUNKS = [b"abc", f"{ESC}[1;1HX".encode(), b"def", f"{ESC}[2;1H".encode() + "日本".encode(), b"!"]


def test_the_received_text_reaches_the_model_in_the_same_order_as_the_screen_receiver(kit):
    session, _, _, model, screen, log = kit(CHUNKS)
    session.start()
    assert wait_until(lambda: screen.text == "".join(c.decode() for c in CHUNKS))
    got = snap(model)
    expected = ScreenModel(80, 24)
    try:
        expected.feed(screen.text)  # 画面の受け手が受け取った文字をつないで流したもの
        assert got.lines == snap(expected).lines
    finally:
        expected.close()
    assert got.lines[0] == "Xdef" and got.lines[1] == "日本!"
    assert log.text == screen.text  # 端末ログの受け手にも同じ順で届く


def test_the_model_receives_the_chunks_in_the_order_the_other_receivers_do(kit):
    """各受け手は同じ塊を同じ順に受ける（塊の区切りも同じ）。"""
    session, _, _, model, screen, log = kit([b"1", b"2", b"3", b"4"])
    seen: list[str] = []
    original = model.feed
    model.feed = lambda text: (seen.append(text), original(text))[1]
    session._receivers[RECEIVER_SCREEN_MODEL] = model.feed
    session.start()
    assert wait_until(lambda: len(screen.chunks) == 4 and len(seen) == 4)
    assert seen == screen.chunks == log.chunks == ["1", "2", "3", "4"]


def test_a_stuck_model_does_not_stop_the_other_receivers_and_catches_up_when_released(kit):
    session, link, events, model, screen, log = kit([])
    release = threading.Event()
    original = model._apply
    model._apply = lambda item: (release.wait(WAIT), original(item))[1]
    session.start()
    link.feed(b"first\r\n")
    link.feed(b"second\r\n")
    link.feed(b"third")
    assert wait_until(lambda: screen.text == "first\r\nsecond\r\nthird" and log.text == screen.text)  # 他は止まらない
    assert link.remaining == 0
    got = model.snapshot(0.05)
    assert isinstance(got, ScreenUnavailable) and got.pending == 3  # 古い画面は返さない
    release.set()
    done = snap(model)
    assert done.lines[:3] == ("first", "second", "third")
    assert events.count("receiver_failed") == 0


def test_a_failing_model_receiver_does_not_stop_the_others(kit):
    session, link, events, model, screen, log = kit([])
    model.close()  # 閉じた後の feed は何もしない（例外も出さない）
    session.start()
    link.feed(b"abc")
    assert wait_until(lambda: screen.text == "abc" and log.text == "abc")
    assert events.count("receiver_failed") == 0


# ---------------------------------------------------------------- 大きさ


def test_a_session_resize_reaches_the_model_and_still_reaches_the_link(kit):
    session, link, _, model, _, _ = kit([], size=(80, 24))
    session.start()
    got = snap(model)
    assert (got.columns, got.rows) == (80, 24)
    session.resize(120, 40)
    got = snap(model)
    assert (got.columns, got.rows, len(got.lines)) == (120, 40, 40)
    assert session.size == (120, 40)
    assert link.resizes == [(120, 40)]  # 接続の部品へも今までどおり伝わる


def test_text_before_and_after_a_session_resize_is_read_in_the_size_of_its_time(kit):
    session, link, _, model, screen, _ = kit([b"0123456789"], size=(80, 24))
    session.start()
    assert wait_until(lambda: screen.text == "0123456789")
    session.resize(5, 3)
    link.feed(b"\r\nabcdefgh")
    assert wait_until(lambda: screen.text.endswith("abcdefgh"))
    got = snap(model)
    assert got.lines[0] == "01234"  # 前の大きさで流した文字は、大きさの変更で右が切れる
    assert got.lines[1] == "abcde" and got.lines[2] == "fgh"  # 後の文字は新しい大きさで折り返す


def test_a_failing_resize_handler_does_not_stop_the_others_or_the_link(kit):
    session, link, _, model, _, _ = kit([], size=(80, 24))

    def failing(columns, rows):
        raise RuntimeError("受け口の失敗")

    session._resize_handlers.insert(0, failing)  # 先に呼ばれる受け口が失敗する
    session.start()
    session.resize(100, 30)
    assert link.resizes == [(100, 30)]
    got = snap(model)
    assert (got.columns, got.rows) == (100, 30)
    assert session.size == (100, 30)


def test_a_wrong_size_is_refused_before_any_handler_is_called(kit):
    session, link, _, model, _, _ = kit([])
    called: list = []
    session.add_resize_handler(lambda c, r: called.append((c, r)))
    session.start()
    with pytest.raises(ValueError):
        session.resize(0, 10)
    assert called == [] and link.resizes == [] and session.size == (80, 24)


def test_a_removed_resize_handler_is_no_longer_called(kit):
    session, link, _, _, _, _ = kit([])
    called: list = []
    handler = lambda c, r: called.append((c, r))  # noqa: E731
    session.add_resize_handler(handler)
    session.resize(90, 20)
    session.remove_resize_handler(handler)
    session.remove_resize_handler(handler)  # 無くても何もしない
    session.resize(91, 21)
    assert called == [(90, 20)]


def test_a_resize_handler_must_be_callable(kit):
    session, *_ = kit([])
    with pytest.raises(TypeError):
        session.add_resize_handler("not callable")  # type: ignore[arg-type]


def test_the_alternate_screen_flag_follows_what_the_device_sends(kit):
    session, link, _, model, screen, _ = kit([b"$ vi\r\n"], size=(40, 10))
    session.start()
    link.feed(f"{ESC}[?1049h{ESC}[H~".encode())
    assert wait_until(lambda: screen.text.endswith("~"))
    assert snap(model).in_alternate_screen is True
    link.feed(f"{ESC}[?1049l$ ".encode())
    assert wait_until(lambda: screen.text.endswith("$ "))
    got = snap(model)
    assert got.in_alternate_screen is False and got.lines[0] == "$ vi" and got.cursor_left_text == "$ "
    assert (got.cursor_row, got.cursor_column) == (1, 2)


def test_the_model_does_not_import_the_session():
    """見えない画面の部品は、セッションを import しない（pyte と標準ライブラリだけ。ADR-0004 決定4）。"""
    import ast
    from pathlib import Path

    folder = Path(__file__).resolve().parents[2] / "src" / "commandpilot" / "terminal" / "screen"
    for path in sorted(folder.glob("*.py")):
        tree = ast.parse(path.read_text("utf-8"))
        names = {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        names |= {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        assert not any(name.startswith("commandpilot.terminal.session") or name.startswith("commandpilot.gui") for name in names), path
