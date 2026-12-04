"""2回目のレビューの指摘（型定義の秘密の照合・未精算の料金の引き継ぎ・二重加算）の回帰テスト（REQ-04）。"""

from __future__ import annotations

import json
from datetime import datetime
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import BaseModel, Field

from commandpilot.llm.gateway import Answered, DataBlock, LimitReached, NotSent, reasons
from commandpilot.llm.gateway import usage as usage_module
from commandpilot.llm.clients import LLMResponseError
from commandpilot.llm.gateway.usage import UnsettledError, UsageFileError, UsageStore, usage_file_path
from commandpilot.settings.llm_usage import Limits, Price
from commandpilot.tasks.record import TaskRecord
from tests.test_gateway import MODEL, Env, ask, ok, request

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path / "root")


# --- 指摘1：型定義にも本文と同じ秘密の照合を適用する ---


def model_with_description(text: str) -> type[BaseModel]:
    return type("Described", (BaseModel,), {"__annotations__": {"status": str}, "status": Field(description=text)})


@pytest.mark.parametrize(
    ("secret", "description"),
    [
        ("ALPHA BETA", "値は ALPHA\t\tBETA です"),
        ("ALPHA BETA", "値は alpha   beta です"),
        ("ALPHA BETA", "値は ALPHA \t BETA です"),
        ("ALPHA BETA", "値は ALPHA BETA です"),
        ("first-line-secret\nsecond-line-secret", "ここに second-line-secret が入る"),
        ("first-line-secret\nsecond-line-secret", "ここに FIRST-LINE-SECRET が入る"),
        ("first-line-secret\nsecond-line-secret", "1行目 first-line-secret\n2行目 second-line-secret"),
        ("first-line-secret\nsecond-line-secret", "first-line-secret\n\n  second-line-secret"),
    ],
)
def test_the_type_definition_is_checked_like_the_body(env: Env, secret: str, description: str):
    result = ask(env, request(DataBlock("n", "x"), model=model_with_description(description), secrets=[secret]))
    assert isinstance(result, NotSent) and result.reason == reasons.SECRET_REMAINS
    assert env.client.prompts == [] and env.client.shapes == []  # 偽のクライアントに届かない
    assert not env.task().path.exists()  # 記録しない
    assert not usage_file_path(env.data_dir).exists()  # 数えない


def test_the_same_whitespace_variant_in_the_body_is_hidden_by_the_masking_so_the_body_is_sent(env: Env):
    """本文の側は伏せ字で隠れる（型定義は隠せないので止める）。"""
    result = ask(env, request(DataBlock("n", "値は ALPHA\t\tBETA です\n"), secrets=["ALPHA BETA"]))
    assert isinstance(result, Answered)
    assert "ALPHA" not in env.client.prompts[0] and "<既知の秘密>" in env.client.prompts[0]


def test_a_description_without_a_secret_is_sent(env: Env):
    result = ask(env, request(DataBlock("n", "x"), model=model_with_description("判定の文字"), secrets=["ALPHA BETA"]))
    assert isinstance(result, Answered)
    assert env.client.shapes[0].schema["properties"]["status"]["description"] == "判定の文字"


def test_a_short_secret_word_is_judged_like_the_body(env: Env):
    """3文字以下の語は、部分の文字列では探さない。ただし、その語だけの語を含む行は、本文の伏せ字でも行ごと隠れる。同じ照合で見る。"""
    refused = ask(env, request(DataBlock("n", "x"), model=model_with_description("abc を返す"), secrets=["abc"]))
    assert isinstance(refused, NotSent) and refused.reason == reasons.SECRET_REMAINS
    sent = ask(env, request(DataBlock("n", "x"), model=model_with_description("abcd を返す"), secrets=["abc"]))
    assert isinstance(sent, Answered)  # 部分の文字列（abcd の中の abc）は探さない


# --- 指摘2：未保存の料金を別プロセスと再起動後にも引き継ぐ ---


def money_limits() -> Limits:
    return Limits(per_minute=100, per_hour=100, per_day=100, per_task=100, monthly_yen=3000)


def reserve_in_a_new_process(path: Path, now: float) -> str:
    code = (
        f"import sys\nsys.path.insert(0, {str(ROOT / 'src')!r})\n"
        "from pathlib import Path\n"
        "from commandpilot.llm.gateway.usage import UsageStore, UsageFileError\n"
        "from commandpilot.settings.llm_usage import Limits\n"
        f"store = UsageStore(Path({str(path)!r}), clock=lambda: {now!r})\n"
        "try:\n"
        "    hit = store.reserve(Limits(per_minute=100, per_hour=100, per_day=100, monthly_yen=3000), check_money=True)\n"
        "    print('OK' if hit is None else f'HIT {hit.limit} {hit.current}')\n"
        "except UsageFileError as exc:\n"
        "    print('BROKEN')\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, cwd=path.parent)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def test_an_unsettled_cost_blocks_a_send_from_another_process(tmp_path: Path):
    path = tmp_path / "data" / "llm-usage.json"
    now = 1_800_000_000.0
    store = UsageStore(path, clock=lambda: now)
    store.reserve(money_limits(), check_money=True)
    store.defer_usage(1_000_000, 0, 3000.0, usage_id="u1")  # 3,000円を預けた（計数ファイルには足していない）
    assert store.month_totals().cost_yen == 0 and store.pending_path.exists()
    assert reserve_in_a_new_process(path, now) == "HIT monthly_yen 3000.0"  # 別のプロセスでも、足してから確かめて止まる
    # 足し終えたので、預かりは空になり、月の記録に入っている（もう一度足されない）
    assert store.month_totals().cost_yen == pytest.approx(3000)
    assert store.pending_path.read_bytes() == b"" and store.pending_usage() == 0
    assert reserve_in_a_new_process(path, now) == "HIT monthly_yen 3000.0"
    assert store.month_totals().cost_yen == pytest.approx(3000)


def test_an_unsettled_cost_survives_a_restart(tmp_path: Path):
    """プロセスの中の控え（_DEFERRED）を捨てた状態（再起動の後）でも、預けた料金が見える。"""
    path = tmp_path / "u.json"
    now = 1_800_000_000.0
    UsageStore(path, clock=lambda: now).defer_usage(10, 20, 4000.0, usage_id="u1")
    usage_module._DEFERRED.clear()  # noqa: SLF001
    fresh = UsageStore(path, clock=lambda: now)
    assert fresh.pending_usage() == 1
    hit = fresh.reserve(money_limits(), check_money=True)
    assert hit is not None and hit.limit == reasons.LIMIT_MONTHLY_YEN and hit.current == pytest.approx(4000)


def test_the_gateway_blocks_the_next_send_in_another_process_after_a_failed_save(env: Env, monkeypatch):
    gateway = env.gateway(limits=money_limits(), prices={MODEL: Price(3000, 0)})
    env.client.replies = [ok(tokens=(1_000_000, 10))]
    with monkeypatch.context() as patch:
        patch.setattr(UsageStore, "add_usage", lambda self, *a, **k: (_ for _ in ()).throw(UsageFileError(self.path, "x")))
        first = ask(env, gateway=gateway)
    assert isinstance(first, Answered) and first.usage_recorded is False
    path = usage_file_path(env.data_dir)
    assert all(m["cost_yen"] == 0 for m in json.loads(path.read_text())["months"].values())  # 月の記録には入っていない
    assert reserve_in_a_new_process(path, env.clock.now) == "HIT monthly_yen 3000.0"


def test_an_unreadable_pending_record_stops_the_send_and_is_not_discarded(tmp_path: Path):
    path = tmp_path / "u.json"
    store = UsageStore(path, clock=lambda: 1_800_000_000.0)
    store.reserve(money_limits(), check_money=True)
    store.pending_path.write_text('{"id":"a","input_tokens":1}\nnot json\n', encoding="utf-8")
    with pytest.raises(UsageFileError) as info:
        store.reserve(money_limits(), check_money=True)
    assert str(store.pending_path) in str(info.value) and store.pending_path.read_text().endswith("not json\n")


def test_a_pending_record_with_a_non_finite_cost_is_refused(tmp_path: Path):
    path = tmp_path / "u.json"
    store = UsageStore(path, clock=lambda: 1_800_000_000.0)
    store.reserve(money_limits(), check_money=True)
    store.pending_path.write_text('{"id":"a","input_tokens":1,"output_tokens":1,"cost_yen":NaN,"when":1}\n', encoding="utf-8")
    with pytest.raises(UsageFileError):
        store.reserve(Limits(monthly_yen=0), check_money=True)


def break_the_pending_file(patch) -> None:
    """預かりファイルへの書き込み（作る・追記する）だけを失敗させる。読む・外すのは動く。"""
    original = UsageStore._pending_locked

    def broken(self, *, create):
        if create:
            raise UsageFileError(self.pending_path, "書けません（テスト）")
        return original(self, create=create)

    patch.setattr(UsageStore, "_pending_locked", broken)


# --- 3回目の指摘1：預かりファイルにも書けないときも、別プロセス・再起動の後に未精算と分かる ---


def test_when_the_pending_file_cannot_be_written_the_second_file_keeps_the_cost(tmp_path: Path, monkeypatch):
    path = tmp_path / "data" / "llm-usage.json"
    now = 1_800_000_000.0
    store = UsageStore(path, clock=lambda: now)
    store.reserve(money_limits(), check_money=True)
    with monkeypatch.context() as patch:
        break_the_pending_file(patch)
        store.defer_usage(1_000_000, 0, 3000.0, usage_id="u1")
    assert len(unsettled_files(store)) == 1 and not store.pending_path.exists()
    assert usage_module._DEFERRED.get(store._key) is None  # noqa: SLF001 - プロセスの中の控えには入れていない
    usage_module._DEFERRED.clear()  # noqa: SLF001 - 再起動の後を想定
    assert reserve_in_a_new_process(path, now) == "HIT monthly_yen 3000.0"  # 別のプロセスでも、足してから確かめて止まる
    assert store.month_totals().cost_yen == pytest.approx(3000)
    assert not unsettled_files(store) and store.pending_usage() == 0  # 足し終えたので外れた
    assert reserve_in_a_new_process(path, now) == "HIT monthly_yen 3000.0"
    assert store.month_totals().cost_yen == pytest.approx(3000)  # 二重には足されない


def test_the_gateway_blocks_another_process_when_both_the_add_and_the_pending_file_fail(env: Env, monkeypatch):
    gateway = env.gateway(limits=money_limits(), prices={MODEL: Price(3000, 0)})
    env.client.replies = [ok(tokens=(1_000_000, 10))]
    with monkeypatch.context() as patch:
        patch.setattr(UsageStore, "add_usage", lambda self, *a, **k: (_ for _ in ()).throw(UsageFileError(self.path, "x")))
        break_the_pending_file(patch)
        first = ask(env, gateway=gateway)
    assert isinstance(first, Answered) and first.usage_recorded is False
    usage_module._DEFERRED.clear()  # noqa: SLF001 - 再起動の後を想定
    assert reserve_in_a_new_process(usage_file_path(env.data_dir), env.clock.now) == "HIT monthly_yen 3000.0"


def test_an_empty_second_file_means_an_unknown_unsettled_cost_and_blocks_every_process(tmp_path: Path, monkeypatch):
    """2つ目のファイルを作れたが、中身を書けなかった：金額が分からない未精算として、確かめて消すまで送らない。"""
    path = tmp_path / "data" / "llm-usage.json"
    now = 1_800_000_000.0
    store = UsageStore(path, clock=lambda: now)
    store.reserve(money_limits(), check_money=True)

    def create_but_not_write(self, item):
        self.unsettled_dir.mkdir(parents=True, exist_ok=True)
        self._unsettled_file(item.usage_id).touch()
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        break_the_pending_file(patch)
        patch.setattr(UsageStore, "_write_unsettled", create_but_not_write)
        store.defer_usage(1, 1, 5000.0, usage_id="u1")
    usage_module._DEFERRED.clear()  # noqa: SLF001 - 再起動の後を想定
    assert reserve_in_a_new_process(path, now) == "BROKEN"
    with pytest.raises(UsageFileError) as info:
        store.reserve(Limits(), check_money=False)
    assert "金額が分かりません" in str(info.value) and str(unsettled_files(store)[0]) in str(info.value)
    unsettled_files(store)[0].unlink()  # 人が確かめて消したら、また送れる
    assert store.reserve(Limits(per_minute=100), check_money=False) is None


def test_when_no_file_can_be_made_the_cost_is_kept_in_the_process_only(tmp_path: Path, monkeypatch):
    """どのファイルも作れないときだけ、プロセスの中の控え（同じプロセスの中でだけ止められる限界）。"""
    path = tmp_path / "u.json"
    store = UsageStore(path, clock=lambda: 1_800_000_000.0)
    store.reserve(money_limits(), check_money=True)

    def cannot(self, item):
        raise OSError("read-only")

    with monkeypatch.context() as patch:
        break_the_pending_file(patch)
        patch.setattr(UsageStore, "_write_unsettled", cannot)
        store.defer_usage(1, 1, 5000.0, usage_id="mem")
    assert [item.usage_id for item in usage_module._DEFERRED[store._key]] == ["mem"]  # noqa: SLF001
    hit = store.reserve(money_limits(), check_money=True)  # 書けるようになったら、控えを足してから確かめる
    assert hit is not None and hit.limit == reasons.LIMIT_MONTHLY_YEN
    assert store.pending_usage() == 0


def test_a_corrupt_second_file_stops_the_send(tmp_path: Path):
    store = UsageStore(tmp_path / "u.json", clock=lambda: 1_800_000_000.0)
    store.reserve(money_limits(), check_money=True)
    store.unsettled_dir.mkdir()
    (store.unsettled_dir / "x.json").write_text("not json\n", encoding="utf-8")
    with pytest.raises(UsageFileError):
        store.reserve(money_limits(), check_money=True)
    assert (store.unsettled_dir / "x.json").read_text() == "not json\n"


def unsettled_files(store: UsageStore) -> list[Path]:
    return sorted(store.unsettled_dir.glob("*.json"))


def test_each_unsettled_usage_is_its_own_file_and_only_the_added_ones_are_removed(tmp_path: Path):
    store = UsageStore(tmp_path / "u.json", clock=lambda: 1_800_000_000.0)
    store.reserve(money_limits(), check_money=True)
    from commandpilot.llm.gateway.usage import _Deferred  # noqa: PLC0415

    for usage_id, cost in (("a", 10.0), ("b/odd id", 20.0)):  # ファイル名に使えない印は、別の名前になる
        store._write_unsettled(_Deferred(1, 1, cost, 1_800_000_000.0, usage_id))  # noqa: SLF001
    assert len(unsettled_files(store)) == 2
    store._remove_unsettled({"a"})  # noqa: SLF001
    assert [r.usage_id for r in store._read_unsettled()] == ["b/odd id"]  # noqa: SLF001
    store._remove_unsettled({"b/odd id"})  # noqa: SLF001
    assert not unsettled_files(store)


# --- 4回目の指摘1：未精算の回収と追記が競合しても、料金が消えない ---


def test_an_unsettled_usage_added_after_the_read_but_before_the_removal_is_not_lost(tmp_path: Path, monkeypatch):
    """回収（読む→足す→消す）の途中で、別のプロセスが新しい未精算を預けても、その行は消えない。"""
    path = tmp_path / "u.json"
    now = 1_800_000_000.0
    store = UsageStore(path, clock=lambda: now)
    store.reserve(money_limits(), check_money=True)
    with monkeypatch.context() as patch:
        break_the_pending_file(patch)
        store.defer_usage(1, 1, 1500.0, usage_id="first")
        original = UsageStore._pending_items
        injected = {"done": False}

        def read_then_another_process_defers(self):
            items = original(self)  # 読んだ後
            if not injected["done"]:
                injected["done"] = True
                UsageStore(path, clock=lambda: now).defer_usage(1, 1, 3000.0, usage_id="second")  # 消す前に、別のプロセスが預ける
            return items

        patch.setattr(UsageStore, "_pending_items", read_then_another_process_defers)
        assert store.reserve(money_limits(), check_money=True) is None  # 1,500円を足した
    assert [f.stem for f in unsettled_files(store)] == ["second"]  # 新しい3,000円は残っている
    assert store.month_totals().cost_yen == pytest.approx(1500)
    hit = store.reserve(money_limits(), check_money=True)  # 次の確認で足す：1,500 + 3,000 = 4,500円
    assert hit is not None and hit.limit == reasons.LIMIT_MONTHLY_YEN and hit.current == pytest.approx(4500)
    assert not unsettled_files(store)


def test_an_unsettled_usage_added_to_the_pending_file_during_the_removal_is_not_lost(tmp_path: Path, monkeypatch):
    """預かりファイルの側は、追記と書き直しが同じロックなので、書き直しの間の追記は待たされて、後に残る。"""
    import threading

    path = tmp_path / "u.json"
    now = 1_800_000_000.0
    store = UsageStore(path, clock=lambda: now)
    store.reserve(money_limits(), check_money=True)
    store.defer_usage(1, 1, 1500.0, usage_id="first")
    original = UsageStore._read_pending
    appended = threading.Event()

    def slow_read(self, handle):
        rows = original(self, handle)
        if rows and not appended.is_set():
            appended.set()
            thread = threading.Thread(target=lambda: UsageStore(path, clock=lambda: now).defer_usage(1, 1, 3000.0, usage_id="second"))
            thread.start()  # 書き直しの途中（ロックを持っている間）に、別のスレッドが追記しようとする
            slow_read.thread = thread
        return rows

    with monkeypatch.context() as patch:
        patch.setattr(UsageStore, "_read_pending", slow_read)
        assert store.reserve(money_limits(), check_money=True) is None
    slow_read.thread.join(timeout=30)
    assert [item.usage_id for item in store._pending_items()] == ["second"]  # noqa: SLF001
    hit = store.reserve(money_limits(), check_money=True)
    assert hit is not None and hit.current == pytest.approx(4500)


# --- 4回目の指摘2：どの預け先も使えなくても、送る前の予約で未精算と分かる ---


def test_inflight_is_recorded_in_the_reservation_and_cleared_by_the_settlement(tmp_path: Path):
    path = tmp_path / "u.json"
    store = UsageStore(path, clock=lambda: 1_800_000_000.0)
    assert store.reserve(money_limits(), check_money=True, usage_id="call1") is None
    assert "call1" in json.loads(path.read_text())["inflight"]  # 予約と同じ書き込みで「送信中」が残る
    store.add_usage(1, 1, 10.0, usage_id="call1")
    assert json.loads(path.read_text())["inflight"] == {}
    assert store.reserve(money_limits(), check_money=True, usage_id="call2") is None
    store.release("call2")
    assert json.loads(path.read_text())["inflight"] == {}
    assert store.month_totals().cost_yen == pytest.approx(10)  # 外しただけで、金額は足していない


def test_a_cost_that_could_not_be_saved_anywhere_still_blocks_other_processes_and_a_restart(env: Env, monkeypatch):
    """料金を足せず、預かりファイルも2つ目のファイルも作れず、プロセスの中にしか残らない。控えを捨てても止まる。"""
    gateway = env.gateway(limits=money_limits(), prices={MODEL: Price(5000, 0)})
    env.client.replies = [ok(tokens=(1_000_000, 10))]  # 5,000円
    with monkeypatch.context() as patch:
        patch.setattr(UsageStore, "add_usage", lambda self, *a, **k: (_ for _ in ()).throw(UsageFileError(self.path, "x")))
        break_the_pending_file(patch)
        patch.setattr(UsageStore, "_write_unsettled", lambda self, item: (_ for _ in ()).throw(OSError("read-only")))
        first = ask(env, gateway=gateway)
    assert isinstance(first, Answered) and first.usage_recorded is False and first.cost_yen == pytest.approx(5000)
    path = usage_file_path(env.data_dir)
    assert len(json.loads(path.read_text())["inflight"]) == 1  # 送る前の予約で、「送信中」が計数ファイルに残っている
    assert len(usage_module._DEFERRED) == 1  # noqa: SLF001 - 今は、プロセスの中の控えだけ
    usage_module._DEFERRED.clear()  # noqa: SLF001 - 控えを捨てる（再起動の後を想定）
    assert reserve_in_a_new_process(path, env.clock.now) == "BROKEN"  # 別のプロセス：止まる
    store = UsageStore(path, clock=lambda: env.clock.now)
    with pytest.raises(UnsettledError):  # 再起動の後の同じ処理：止まる
        store.reserve(money_limits(), check_money=True)
    result = ask(env, gateway=gateway)  # ゲートウェイ経由でも、送らない
    assert isinstance(result, NotSent) and result.reason == reasons.SETTLEMENT_PENDING
    assert len(env.client.prompts) == 1


def test_the_unsettled_block_does_not_stop_calls_that_do_not_count_money(tmp_path: Path):
    path = tmp_path / "u.json"
    store = UsageStore(path, clock=lambda: 1_800_000_000.0)
    store.reserve(money_limits(), check_money=True, usage_id="stuck")
    usage_module._LIVE.discard("stuck")  # noqa: SLF001 - 別のプロセスの送信中・止まった送信と同じ見え方
    assert store.reserve(Limits(per_minute=100), check_money=False) is None  # llm check・CLI の LLM は止めない
    with pytest.raises(UnsettledError):
        store.reserve(money_limits(), check_money=True, usage_id="next")


def test_a_call_running_in_this_process_does_not_block_another_thread_of_this_process(tmp_path: Path):
    store = UsageStore(tmp_path / "u.json", clock=lambda: 1_800_000_000.0)
    assert store.reserve(money_limits(), check_money=True, usage_id="a") is None
    assert store.reserve(money_limits(), check_money=True, usage_id="b") is None  # a は、このプロセスで送信中
    store.add_usage(1, 1, 1.0, usage_id="a")
    store.add_usage(1, 1, 1.0, usage_id="b")
    assert json.loads(store.path.read_text())["inflight"] == {}


LONG_TIMES = [3_599, 3_601, 86_400 * 3, 86_400 * 400]  # 1時間の前後・数日・1年以上


@pytest.mark.parametrize("elapsed", LONG_TIMES)
def test_an_unsettled_inflight_record_is_never_released_by_the_passing_of_time(tmp_path: Path, elapsed: int):
    clock = {"now": 1_800_000_000.0}
    path = tmp_path / "u.json"
    store = UsageStore(path, clock=lambda: clock["now"])
    store.reserve(money_limits(), check_money=True, usage_id="stuck")
    usage_module._LIVE.discard("stuck")  # noqa: SLF001 - 別のプロセスの送信中・止まった送信と同じ見え方
    clock["now"] += elapsed
    limits = Limits(per_minute=100, per_hour=100, per_day=100, monthly_yen=3000)
    with pytest.raises(UnsettledError):
        store.reserve(limits, check_money=True)
    assert "stuck" in json.loads(path.read_text())["inflight"]  # 印は残っている
    assert store.month_totals().unknown_usage_calls == 0
    assert not hasattr(usage_module, "INFLIGHT_STALE_SECONDS")  # 自動解除の期限は無い


@pytest.mark.parametrize("elapsed", LONG_TIMES)
def test_a_cost_that_could_not_be_saved_anywhere_keeps_blocking_after_the_time_passes(env: Env, monkeypatch, elapsed: int):
    """全保存先への保存失敗で控えに残した5,000円。控えを捨て（再起動を想定）、時間が経っても、送信を止め続ける。"""
    gateway = env.gateway(limits=money_limits(), prices={MODEL: Price(5000, 0)})
    env.client.replies = [ok(tokens=(1_000_000, 10))]
    with monkeypatch.context() as patch:
        patch.setattr(UsageStore, "add_usage", lambda self, *a, **k: (_ for _ in ()).throw(UsageFileError(self.path, "x")))
        break_the_pending_file(patch)
        patch.setattr(UsageStore, "_write_unsettled", lambda self, item: (_ for _ in ()).throw(OSError("read-only")))
        assert isinstance(ask(env, gateway=gateway), Answered)
    usage_module._DEFERRED.clear()  # noqa: SLF001 - 再起動の後を想定
    path = usage_file_path(env.data_dir)
    env.clock.now += elapsed
    assert reserve_in_a_new_process(path, env.clock.now) == "BROKEN"  # 別のプロセス
    result = ask(env, gateway=gateway)
    assert isinstance(result, NotSent) and result.reason == reasons.SETTLEMENT_PENDING and len(env.client.prompts) == 1
    assert UsageStore(path, clock=lambda: env.clock.now).month_totals().cost_yen == 0  # 月額は 0円のまま（だから止め続ける）


def test_the_unsettled_calls_can_be_listed_and_settled_by_a_person(env: Env, monkeypatch):
    """自動では外れない代わりに、人の確認で精算できる（実際の料金を渡す）。精算すると月額に入り、上限が効く。"""
    gateway = env.gateway(limits=money_limits(), prices={MODEL: Price(5000, 0)})
    env.client.replies = [ok(tokens=(1_000_000, 10))]
    with monkeypatch.context() as patch:
        patch.setattr(UsageStore, "add_usage", lambda self, *a, **k: (_ for _ in ()).throw(UsageFileError(self.path, "x")))
        break_the_pending_file(patch)
        patch.setattr(UsageStore, "_write_unsettled", lambda self, item: (_ for _ in ()).throw(OSError("read-only")))
        ask(env, gateway=gateway)
    usage_module._DEFERRED.clear()  # noqa: SLF001
    store = UsageStore(usage_file_path(env.data_dir), clock=lambda: env.clock.now)
    [(usage_id, _when)] = store.unsettled_calls()
    store.resolve_inflight(usage_id, input_tokens=1_000_000, output_tokens=10, cost_yen=5000.0)
    assert store.unsettled_calls() == [] and store.month_totals().cost_yen == pytest.approx(5000)
    result = ask(env, gateway=gateway)  # 精算で止まりは解けたが、月額の上限（3,000円）に来ている
    assert isinstance(result, LimitReached) and result.limit == reasons.LIMIT_MONTHLY_YEN
    assert len(env.client.prompts) == 1


def test_an_unsettled_call_confirmed_as_not_sent_is_released_without_adding_money(tmp_path: Path):
    store = UsageStore(tmp_path / "u.json", clock=lambda: 1_800_000_000.0)
    store.reserve(money_limits(), check_money=True, usage_id="stuck")
    usage_module._LIVE.discard("stuck")  # noqa: SLF001
    assert [pair[0] for pair in store.unsettled_calls()] == ["stuck"]
    store.release("stuck")
    assert store.unsettled_calls() == [] and store.month_totals().cost_yen == 0 and store.month_totals().unknown_usage_calls == 0
    assert store.reserve(money_limits(), check_money=True) is None


def test_an_unsettled_call_with_an_unknown_cost_can_be_settled_as_unknown(tmp_path: Path):
    store = UsageStore(tmp_path / "u.json", clock=lambda: 1_800_000_000.0)
    store.reserve(money_limits(), check_money=True, usage_id="stuck")
    usage_module._LIVE.discard("stuck")  # noqa: SLF001
    store.resolve_inflight("stuck")  # 人が「金額は分からない」と判断した
    assert store.month_totals().unknown_usage_calls == 1 and store.unsettled_calls() == []


def stuck_call(tmp_path: Path) -> UsageStore:
    store = UsageStore(tmp_path / "u.json", clock=lambda: 1_800_000_000.0)
    store.reserve(money_limits(), check_money=True, usage_id="stuck")
    usage_module._LIVE.discard("stuck")  # noqa: SLF001 - 別のプロセスの送信中・止まった送信と同じ見え方
    return store


def test_a_cost_given_without_tokens_is_added_to_the_month(tmp_path: Path):
    """人が確認した料金だけを渡しても、料金は月の合計に入り、上限の判定に効く（トークンとは別々に足す）。"""
    store = stuck_call(tmp_path)
    store.resolve_inflight("stuck", cost_yen=5000.0)
    totals = store.month_totals()
    assert totals.cost_yen == pytest.approx(5000) and (totals.input_tokens, totals.output_tokens) == (0, 0)
    assert store.unsettled_calls() == []
    hit = store.reserve(money_limits(), check_money=True)  # 月額 3,000円の上限
    assert hit is not None and hit.limit == reasons.LIMIT_MONTHLY_YEN and hit.current == pytest.approx(5000)


def test_a_cost_given_without_tokens_is_not_counted_as_unknown_usage(tmp_path: Path):
    store = stuck_call(tmp_path)
    store.resolve_inflight("stuck", cost_yen=100.0)
    assert store.month_totals().unknown_usage_calls == 0
    assert store.reserve(money_limits(), check_money=True) is None  # 100円 < 3,000円


def test_tokens_given_without_a_cost_are_added_separately(tmp_path: Path):
    store = stuck_call(tmp_path)
    store.resolve_inflight("stuck", input_tokens=10, output_tokens=20)
    totals = store.month_totals()
    assert (totals.input_tokens, totals.output_tokens, totals.cost_yen) == (10, 20, 0.0)


def test_only_one_side_of_the_tokens_given_is_added_and_the_missing_cost_is_noted_as_unknown(tmp_path: Path):
    store = stuck_call(tmp_path)
    store.resolve_inflight("stuck", input_tokens=7)
    totals = store.month_totals()
    assert (totals.input_tokens, totals.output_tokens, totals.unknown_usage_calls) == (7, 0, 1)


def test_cost_and_tokens_given_together_are_both_added(tmp_path: Path):
    store = stuck_call(tmp_path)
    store.resolve_inflight("stuck", input_tokens=1_000, output_tokens=500, cost_yen=250.0)
    totals = store.month_totals()
    assert (totals.input_tokens, totals.output_tokens, totals.cost_yen, totals.unknown_usage_calls) == (1_000, 500, 250.0, 0)


def test_when_neither_the_cost_nor_the_tokens_are_known_the_month_is_treated_as_at_the_limit(tmp_path: Path):
    """料金もトークンも不明：加算せず「不明」と記録し、月の上限の判定では安全側（上限に来た）に倒す。"""
    store = stuck_call(tmp_path)
    store.resolve_inflight("stuck")
    totals = store.month_totals()
    assert (totals.cost_yen, totals.input_tokens, totals.unknown_usage_calls) == (0, 0, 1)  # 加算しない・「不明」に数える
    hit = store.reserve(money_limits(), check_money=True)
    assert hit is not None and hit.limit == reasons.LIMIT_MONTHLY_YEN
    assert hit.current >= money_limits().monthly_yen  # 上限に来たとみなす
    assert store.reserve(Limits(per_minute=100), check_money=False) is None  # 金額を見ない呼び出し（llm check・CLI）は止めない


def test_the_unknown_settlement_only_affects_its_own_month(tmp_path: Path):
    clock = {"now": datetime(2026, 11, 20, 12, 0).timestamp()}
    store = UsageStore(tmp_path / "u.json", clock=lambda: clock["now"])
    store.reserve(money_limits(), check_money=True, usage_id="stuck")
    usage_module._LIVE.discard("stuck")  # noqa: SLF001
    store.resolve_inflight("stuck")
    assert store.reserve(money_limits(), check_money=True) is not None  # 同じ月は止まる
    clock["now"] = datetime(2026, 12, 2, 12, 0).timestamp()
    assert store.reserve(money_limits(), check_money=True) is None  # 次の月は、また送れる


def test_the_gateway_style_unknown_usage_does_not_use_the_safe_side_rule(tmp_path: Path):
    """API が使用量を返さなかった普通の呼び出し（add_usage の None・None・None）は、従来どおり「不明」に数えるだけ。"""
    store = UsageStore(tmp_path / "u.json", clock=lambda: 1_800_000_000.0)
    store.reserve(money_limits(), check_money=True, usage_id="a")
    store.add_usage(None, None, None, usage_id="a")
    assert store.month_totals().unknown_usage_calls == 1
    assert store.reserve(money_limits(), check_money=True) is None


def test_an_old_month_entry_without_the_new_field_is_readable(tmp_path: Path):
    path = tmp_path / "u.json"
    path.write_text(
        '{"schema_version":1,"calls":[],"months":{"2027-01":{"calls":1,"cost_yen":2}}}', encoding="utf-8"
    )
    assert UsageStore(path, clock=lambda: 1_800_000_000.0).reserve(money_limits(), check_money=True) is None


def test_unsettled_calls_does_not_list_calls_running_in_this_process(tmp_path: Path):
    store = UsageStore(tmp_path / "u.json", clock=lambda: 1_800_000_000.0)
    assert store.unsettled_calls() == [] and not store.path.exists()  # 読むだけでは作らない
    store.reserve(money_limits(), check_money=True, usage_id="running")
    assert store.unsettled_calls() == []
    store.add_usage(1, 1, 1.0, usage_id="running")




def test_a_refused_send_clears_its_inflight_record(env: Env):
    """送れなかった（API のエラー）呼び出しは、金額を足さずに「送信中」を外す。次の送信を止めない。"""
    gateway = env.gateway(limits=money_limits(), prices={MODEL: Price(100, 0)})
    env.client.replies = [LLMResponseError(429)]
    assert ask(env, gateway=gateway).reason == reasons.API_ERROR
    assert json.loads(usage_file_path(env.data_dir).read_text())["inflight"] == {}
    assert isinstance(ask(env, gateway=gateway), Answered)


def test_an_inflight_that_cannot_be_released_is_deferred_and_cleared_later(env: Env, monkeypatch):
    gateway = env.gateway(limits=money_limits(), prices={MODEL: Price(100, 0)})
    env.client.replies = [LLMResponseError(500)]
    with monkeypatch.context() as patch:
        patch.setattr(UsageStore, "release", lambda self, *a, **k: (_ for _ in ()).throw(UsageFileError(self.path, "x")))
        assert ask(env, gateway=gateway).reason == reasons.API_ERROR
    store = UsageStore(usage_file_path(env.data_dir), clock=lambda: env.clock.now)
    assert store.pending_usage() == 1 and len(json.loads(store.path.read_text())["inflight"]) == 1
    assert isinstance(ask(env, gateway=gateway), Answered)  # 預かった「外す」を先に処理するので、止まらない
    assert store.pending_usage() == 0 and store.month_totals().unknown_usage_calls == 0


def test_a_failure_to_write_the_part_called_line_releases_the_inflight_record(env: Env, monkeypatch):
    gateway = env.gateway(limits=money_limits(), prices={MODEL: Price(100, 0)})
    real_append = TaskRecord.append

    def broken(self, kind, fields):
        if kind == "part_called":
            raise OSError("disk full")
        return real_append(self, kind, fields)

    monkeypatch.setattr(TaskRecord, "append", broken)
    with pytest.raises(OSError):
        ask(env, gateway=gateway)
    assert json.loads(usage_file_path(env.data_dir).read_text())["inflight"] == {}
    assert env.client.prompts == []


def test_an_old_file_without_inflight_is_readable_and_a_wrong_inflight_is_broken(tmp_path: Path):
    path = tmp_path / "u.json"
    path.write_text('{"schema_version":1,"calls":[],"months":{}}', encoding="utf-8")
    store = UsageStore(path, clock=lambda: 1_800_000_000.0)
    assert store.reserve(money_limits(), check_money=True) is None
    path.write_text('{"schema_version":1,"calls":[],"months":{},"inflight":{"a":{"when":"x"}}}', encoding="utf-8")
    with pytest.raises(UsageFileError):
        store.reserve(money_limits(), check_money=True)




# --- 3回目の指摘2：預かりに残っている使用量の印を捨てない ---


def test_applied_marks_of_rows_still_in_the_pending_file_are_kept_beyond_the_cap(tmp_path: Path, monkeypatch):
    path = tmp_path / "u.json"
    store = UsageStore(path, clock=lambda: 1_800_000_000.0)
    store.reserve(money_limits(), check_money=True)
    store.defer_usage(1_000_000, 0, 1500.0, usage_id="held")  # 1,500円
    with monkeypatch.context() as patch:
        def fail(self, ids):
            raise UsageFileError(self.pending_path, "切り詰められません（テスト）")

        patch.setattr(UsageStore, "_rewrite_pending", fail)  # 精算済みの行を、預かりから外せない
        assert store.reserve(money_limits(), check_money=True) is None  # 1,500円を足した（3,000円には届かない）
        for index in range(usage_module.MAX_APPLIED_IDS + 10):  # 印の上限を超えるほど足す
            store.add_usage(None, None, None, usage_id=f"n{index}")
        assert "held" in json.loads(path.read_text())["applied"]  # 預かりに残る行の印は、古くても捨てない
        assert store.pending_usage() == 1  # 行は残ったまま
    # 外せるようになった後の確認でも、同じ 1,500円を足し直さない
    assert store.reserve(money_limits(), check_money=True) is None
    assert store.month_totals().cost_yen == pytest.approx(1500)
    assert store.pending_usage() == 0


def test_without_pending_rows_the_applied_marks_are_still_capped(tmp_path: Path):
    store = UsageStore(tmp_path / "u.json", clock=lambda: 1_800_000_000.0)
    store.reserve(money_limits(), check_money=True)
    for index in range(usage_module.MAX_APPLIED_IDS + 20):
        store.add_usage(None, None, None, usage_id=f"id{index}")
    assert len(json.loads(store.path.read_text())["applied"]) == usage_module.MAX_APPLIED_IDS


def test_a_pending_row_kept_in_the_second_file_also_keeps_its_mark(tmp_path: Path, monkeypatch):
    store = UsageStore(tmp_path / "u.json", clock=lambda: 1_800_000_000.0)
    store.reserve(money_limits(), check_money=True)
    with monkeypatch.context() as patch:
        break_the_pending_file(patch)
        store.defer_usage(1_000_000, 0, 1500.0, usage_id="held2")
        patch.setattr(UsageStore, "_remove_unsettled", lambda self, ids: (_ for _ in ()).throw(OSError("x")))
        assert store.reserve(money_limits(), check_money=True) is None
        for index in range(usage_module.MAX_APPLIED_IDS + 5):
            store.add_usage(None, None, None, usage_id=f"n{index}")
        assert "held2" in json.loads(store.path.read_text())["applied"]
    assert store.reserve(money_limits(), check_money=True) is None
    assert store.month_totals().cost_yen == pytest.approx(1500)


# --- 指摘3：保存エラー後に反映済みの料金を二重加算しない ---


def test_a_failure_after_the_write_does_not_add_the_cost_twice(env: Env, monkeypatch):
    gateway = env.gateway(limits=money_limits(), prices={MODEL: Price(1500, 0)})
    env.client.replies = [ok(tokens=(1_000_000, 10)), ok(tokens=(1_000_000, 10))]
    real_write = UsageStore._write
    calls = {"n": 0}

    def write_then_fail(self, handle, data):
        calls["n"] += 1
        real_write(self, handle, data)  # ファイルには書けている
        if calls["n"] == 2:  # 1回目は予約、2回目が料金の加算：書いた後の同期の失敗を差し込む
            raise UsageFileError(self.path, "同期できません（テスト）")

    with monkeypatch.context() as patch:
        patch.setattr(UsageStore, "_write", write_then_fail)
        first = ask(env, gateway=gateway)
    assert isinstance(first, Answered) and first.usage_recorded is False  # 保存できたか確認できなかった
    store = UsageStore(usage_file_path(env.data_dir), clock=env.clock)
    assert store.month_totals().cost_yen == pytest.approx(1500)  # ファイルには既に 1,500円
    assert store.pending_usage() == 1
    second = ask(env, gateway=gateway)  # 預け直した分は、反映済みと分かるので足さない（1,500円のまま。月額 3,000円には届かない）
    assert isinstance(second, Answered), second
    assert store.pending_usage() == 0
    assert store.month_totals().cost_yen == pytest.approx(3000)  # 2回分の実際の合計（二重には足していない：1回目 1,500 + 2回目 1,500）
    assert store.month_totals().input_tokens == 2_000_000


def test_the_same_usage_id_is_added_once_whatever_the_route(tmp_path: Path):
    path = tmp_path / "u.json"
    store = UsageStore(path, clock=lambda: 1_800_000_000.0)
    store.reserve(money_limits(), check_money=True)
    store.add_usage(100, 50, 1500.0, usage_id="same")
    store.defer_usage(100, 50, 1500.0, usage_id="same")  # 預け直し
    store.add_usage(100, 50, 1500.0, usage_id="same")  # 足し直し
    assert store.reserve(money_limits(), check_money=True) is None  # 1,500円 < 3,000円
    totals = store.month_totals()
    assert (totals.input_tokens, totals.cost_yen) == (100, pytest.approx(1500))
    assert json.loads(path.read_text())["applied"] == ["same"]


def test_different_usage_ids_are_each_added(tmp_path: Path):
    store = UsageStore(tmp_path / "u.json", clock=lambda: 1_800_000_000.0)
    store.reserve(money_limits(), check_money=True)
    store.add_usage(1, 1, 1000.0, usage_id="a")
    store.add_usage(1, 1, 1000.0, usage_id="b")
    store.add_usage(1, 1, 1000.0)  # 印を渡さない呼び方も、毎回別の印
    store.add_usage(1, 1, 1000.0)
    assert store.month_totals().cost_yen == pytest.approx(4000)
    hit = store.reserve(money_limits(), check_money=True)
    assert hit is not None and hit.limit == reasons.LIMIT_MONTHLY_YEN


def test_the_applied_marks_are_bounded(tmp_path: Path):
    store = UsageStore(tmp_path / "u.json", clock=lambda: 1_800_000_000.0)
    store.reserve(money_limits(), check_money=True)
    for index in range(usage_module.MAX_APPLIED_IDS + 20):
        store.add_usage(None, None, None, usage_id=f"id{index}")
    applied = json.loads(store.path.read_text())["applied"]
    assert len(applied) == usage_module.MAX_APPLIED_IDS and applied[-1] == f"id{usage_module.MAX_APPLIED_IDS + 19}"


def test_an_old_file_without_applied_marks_is_still_readable(tmp_path: Path):
    path = tmp_path / "u.json"
    path.write_text('{"schema_version":1,"calls":[],"months":{}}', encoding="utf-8")
    store = UsageStore(path, clock=lambda: 1_800_000_000.0)
    assert store.reserve(money_limits(), check_money=True) is None
    assert json.loads(path.read_text())["applied"] == []


def test_a_wrong_applied_field_is_a_broken_file(tmp_path: Path):
    path = tmp_path / "u.json"
    path.write_text('{"schema_version":1,"calls":[],"months":{},"applied":[1]}', encoding="utf-8")
    with pytest.raises(UsageFileError):
        UsageStore(path, clock=lambda: 1.0).reserve(money_limits(), check_money=False)
