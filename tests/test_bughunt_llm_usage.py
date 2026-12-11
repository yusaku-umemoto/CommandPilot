"""バグ調査の直し（2026-12-09）：LLM の呼び出しの数え上げと精算（関所・llm-usage.json）。偽のクライアントだけを使う。値はすべて架空。

- 送信中の印が、部品の決まりの外の例外でも残らない。前のプロセスが残した印を、人が精算する口（limits_view）で外せる
- 費用・トークンで縛るのに使用量が返らないと、その月は上限に来たとみなす
- 桁の大きすぎるトークン数・料金で、料金の計算と数えるファイルが壊れない。壊れたファイルは UsageFileError
- 月の合計は予約した月に入る。時計が戻っても、上限をすり抜けず、永久にも止まらない
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from commandpilot.llm import limits_view
from commandpilot.llm.clients import Reply
from commandpilot.llm.gateway import Answered, Failed, LimitReached, NotSent, reasons
from commandpilot.llm.gateway import usage as usage_module
from commandpilot.llm.gateway.usage import UsageFileError, UsageStore, month_key, usage_file_path
from commandpilot.settings.llm_usage import Limits
from commandpilot.settings.paths import Locations
from tests.test_gateway import Env, ask, ok


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path / "root")


def store_of(env: Env) -> UsageStore:
    return UsageStore(usage_file_path(env.data_dir), clock=env.clock)


def leave_a_stuck_mark(env: Env, usage_id: str = "stuck") -> None:
    """前のプロセスが、予約したまま精算せずに終わった跡を作る（このプロセスの送信中の印からは外す）。"""
    store = store_of(env)
    assert store.reserve(Limits(), check_money=True, usage_id=usage_id, profile_id="default", limit_kind="yen", limit_value=3000) is None
    usage_module._live_remove(usage_id)


# --- 1(a)：部品の決まりの外の例外でも、送信中の印を残さない ---


@pytest.mark.parametrize("error", [UnicodeEncodeError("utf-8", "\ud800", 0, 1, "surrogates"), ValueError("embedded null byte"), RuntimeError("x")])
def test_an_unexpected_exception_from_the_client_does_not_leave_the_inflight_mark(env: Env, error: Exception):
    env.client.replies = [error, ok()]
    gateway = env.gateway()
    first = ask(env, gateway=gateway)
    assert isinstance(first, Failed) and first.reason == reasons.BAD_RESPONSE and first.calls == 1
    assert store_of(env).unsettled_calls() == []
    assert json.loads(usage_file_path(env.data_dir).read_text())["inflight"] == {}
    # 次の起動（別のプロセス）を写して：このプロセスの印を全部忘れても、止まらない
    usage_module._LIVE.clear()
    assert isinstance(ask(env, gateway=env.gateway()), Answered)
    answered = [r for r in env.task().read() if r.get("type") == "part_answered"]
    assert answered[0]["result"] == "send_failed"


def test_a_keyboard_interrupt_from_the_client_releases_the_mark_and_propagates(env: Env, monkeypatch):
    def interrupted(prompt, shape=None):
        raise KeyboardInterrupt

    monkeypatch.setattr(env.client, "ask_typed", interrupted)
    with pytest.raises(KeyboardInterrupt):
        ask(env)
    assert json.loads(usage_file_path(env.data_dir).read_text())["inflight"] == {}


def test_an_unexpected_error_while_settling_is_deferred_and_does_not_leave_the_mark(env: Env, monkeypatch):
    def broken(self, *args, **kwargs):
        raise ValueError("書けない（テスト）")

    monkeypatch.setattr(UsageStore, "add_usage", broken)
    env.client.replies = [ok(tokens=(1000, 500))]
    result = ask(env)
    assert isinstance(result, Answered) and result.usage_recorded is False
    monkeypatch.undo()
    usage_module._LIVE.clear()
    assert store_of(env).pending_usage() == 1
    assert isinstance(ask(env, gateway=env.gateway()), Answered)  # 預けた分を足してから送れる（止まり続けない）
    assert store_of(env).month_totals().input_tokens == 1000 + 10


# --- 1(b)：前のプロセスが残した印を、人が精算する口 ---


def locations_of(env: Env) -> Locations:
    return Locations(settings_dir=env.root, config_file=env.root / "config.toml", data_dir=env.data_dir)


def test_a_mark_left_by_a_previous_process_blocks_until_a_person_settles_it(env: Env):
    leave_a_stuck_mark(env)
    blocked = ask(env)
    assert isinstance(blocked, NotSent) and blocked.reason == reasons.SETTLEMENT_PENDING
    report = limits_view.unsettled_report(locations_of(env))
    assert report["problem"] is None
    assert report["calls"] == [{"usage_id": "stuck", "when": env.clock.now, "profile_id": "default"}]
    limits_view.settle_unsettled(locations_of(env), "stuck", input_tokens=100, output_tokens=50, cost_yen=2.5)
    assert limits_view.unsettled_report(locations_of(env))["calls"] == []
    assert store_of(env).month_totals(profile_id="default").cost_yen == pytest.approx(2.5)
    assert isinstance(ask(env), Answered)


def test_releasing_a_mark_that_was_not_sent_adds_nothing(env: Env):
    leave_a_stuck_mark(env)
    limits_view.release_unsettled(locations_of(env), "stuck")
    totals = store_of(env).month_totals()
    assert (totals.cost_yen, totals.unknown_usage_calls) == (0.0, 0)
    assert isinstance(ask(env), Answered)


def test_settling_without_any_amount_counts_the_month_as_at_the_limit(env: Env):
    leave_a_stuck_mark(env)
    limits_view.settle_unsettled(locations_of(env), "stuck")
    result = ask(env)
    assert isinstance(result, LimitReached) and result.limit == reasons.LIMIT_MONTHLY_YEN


def test_the_unsettled_report_says_when_the_file_is_broken(env: Env):
    path = usage_file_path(env.data_dir)
    path.parent.mkdir(parents=True)
    path.write_text("{broken", encoding="utf-8")
    report = limits_view.unsettled_report(locations_of(env))
    assert report["calls"] == [] and "llm-usage.json" in report["problem"]


# --- 2：使用量が返らないとき ---


@pytest.mark.parametrize("tokens", [(None, None), (10, None), (None, 5)])
def test_a_missing_usage_under_a_checked_yen_limit_makes_the_month_reach_the_limit(env: Env, tokens):
    from commandpilot.settings.llm_usage import ProfileLimit

    # 接続の確認で「トークン数が返る」と分かった接続先が、返さなかった → 費用を数えずに送り続けない
    gateway = env.gateway(profile_limits={"default": ProfileLimit(tokens_reported=True)})
    env.client.replies = [ok(tokens=tokens), ok()]
    first = ask(env, gateway=gateway)
    assert isinstance(first, Answered)
    second = ask(env, gateway=gateway)
    assert isinstance(second, LimitReached) and second.limit == reasons.LIMIT_MONTHLY_YEN


def test_a_missing_usage_under_a_token_limit_makes_the_month_reach_the_limit(env: Env):
    from commandpilot.settings.llm_usage import ProfileLimit

    gateway = env.gateway(profile_limits={"default": ProfileLimit(limit_kind="tokens", monthly_tokens=1_000_000)})
    env.client.replies = [ok(tokens=(None, None)), ok()]
    assert isinstance(ask(env, gateway=gateway), Answered)
    second = ask(env, gateway=gateway)
    assert isinstance(second, LimitReached) and second.limit == reasons.LIMIT_MONTHLY_TOKENS


@pytest.mark.parametrize("prices", [None, {}], ids=["default-yen", "default-tokens"])
def test_a_missing_usage_under_an_unchecked_default_limit_is_counted_as_unknown_and_does_not_stop(env: Env, prices):
    # 縛り方が既定で、トークン数が返ると形式から推しただけ → 推しが外れたとみて止めず、分からなかった呼び出しに数える
    gateway = env.gateway(prices=prices)
    env.client.replies = [ok(tokens=(None, None)), ok()]
    assert isinstance(ask(env, gateway=gateway), Answered)
    assert isinstance(ask(env, gateway=gateway), Answered)
    totals = store_of(env).month_totals()
    assert totals.unknown_usage_calls == 1 and totals.input_tokens == 10


def test_a_missing_usage_under_a_checked_token_limit_makes_the_month_reach_the_limit(env: Env):
    from commandpilot.settings.llm_usage import ProfileLimit

    # 接続の確認で「トークン数が返る」と分かっている → 既定のトークンでも、返らなければ上限に来たとみなす
    gateway = env.gateway(prices={}, profile_limits={"default": ProfileLimit(tokens_reported=True)})
    env.client.replies = [ok(tokens=(None, 5)), ok()]
    assert isinstance(ask(env, gateway=gateway), Answered)
    second = ask(env, gateway=gateway)
    assert isinstance(second, LimitReached) and second.limit == reasons.LIMIT_MONTHLY_TOKENS


def test_a_missing_usage_under_a_calls_limit_does_not_stop(env: Env):
    from commandpilot.settings.llm_usage import ProfileLimit

    gateway = env.gateway(profile_limits={"default": ProfileLimit(limit_kind="calls", monthly_calls=100)})
    env.client.replies = [ok(tokens=(None, None)), ok()]
    assert isinstance(ask(env, gateway=gateway), Answered)
    assert isinstance(ask(env, gateway=gateway), Answered)


def test_the_assume_worst_flag_survives_in_the_pending_file(tmp_path: Path):
    store = UsageStore(tmp_path / "u.json", clock=lambda: 1_800_000_000.0)
    store.reserve(Limits(), check_money=True, usage_id="a", profile_id="p", limit_kind="yen", limit_value=3000)
    store.defer_usage(None, None, None, usage_id="a", profile_id="p", assume_worst=True)
    assert json.loads(store.pending_path.read_text().splitlines()[0])["assume_worst"] is True
    hit = store.reserve(Limits(), check_money=True, usage_id="b", profile_id="p", limit_kind="yen", limit_value=3000)
    assert hit is not None and hit.limit == reasons.LIMIT_MONTHLY_YEN


# --- 3：桁の大きすぎる数 ---


def test_a_huge_token_count_is_unknown_and_never_breaks_the_file(env: Env):
    from commandpilot.llm.clients.reply import chat_reply

    reply = chat_reply({"choices": [{"message": {"content": "x"}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 10**400, "completion_tokens": 5}})
    assert reply is not None and reply.input_tokens is None and reply.output_tokens == 5
    from commandpilot.settings.llm_usage import ProfileLimit

    env.client.replies = [Reply('{"status":"ok","count":3}', 10**400, 10**400, "stop", False), ok()]
    gateway = env.gateway(profile_limits={"default": ProfileLimit(tokens_reported=True)})  # 確認で「トークン数が返る」と分かった
    result = ask(env, gateway=gateway)
    assert isinstance(result, Answered) and result.input_tokens is None and result.cost_yen is None
    totals = store_of(env).month_totals()  # 読める（OverflowError にならない）
    assert totals.input_tokens == 0 and totals.unknown_usage_calls == 1
    assert isinstance(ask(env, gateway=gateway), LimitReached)  # 確かめた費用の縛りなので、分からない回のあとは上限に来たとみなす


def test_a_file_with_a_huge_number_is_reported_as_broken(tmp_path: Path):
    path = tmp_path / "u.json"
    month = month_key(1_800_000_000.0)
    # 4,300 桁を越えると json が読まないので、それより短い大きな数（float にできない）
    path.write_text('{"schema_version":1,"calls":[],"months":{"%s":{"calls":1,"input_tokens":%s}}}' % (month, "9" * 400))
    store = UsageStore(path, clock=lambda: 1_800_000_000.0)
    with pytest.raises(UsageFileError):
        store.month_totals()
    with pytest.raises(UsageFileError):
        store.reserve(Limits(), check_money=False)


def test_an_infinite_cost_is_capped_and_the_file_stays_writable(tmp_path: Path):
    store = UsageStore(tmp_path / "u.json", clock=lambda: 1_800_000_000.0)
    store.add_usage(1, 1, float("inf"), usage_id="a")
    store.add_usage(1, 1, float("nan"), usage_id="b")
    store.add_usage(1, 1, 1e308, usage_id="c")
    totals = store.month_totals()
    assert totals.cost_yen == pytest.approx(2 * usage_module.MAX_COST_YEN)  # NaN の料金は足さない（「分からない」）
    assert totals.input_tokens == 3


def test_writing_a_non_finite_number_is_a_usage_file_error(tmp_path: Path):
    store = UsageStore(tmp_path / "u.json")
    with store._locked() as handle:
        data = store._read(handle)
        data["months"]["2026-12"] = {"cost_yen": float("inf")}
        with pytest.raises(UsageFileError):
            store._write(handle, data)


# --- 8：月をまたぐ・時計が戻る ---


def local_epoch(year: int, month: int, day: int, hour: int = 12) -> float:
    return time.mktime((year, month, day, hour, 0, 0, 0, 0, -1))


def test_the_cost_goes_into_the_month_of_the_reservation(tmp_path: Path):
    clock = {"now": local_epoch(2026, 11, 30, 23) + 3599}
    store = UsageStore(tmp_path / "u.json", clock=lambda: clock["now"])
    store.reserve(Limits(), check_money=True, usage_id="a", profile_id="p", limit_kind="yen", limit_value=3000)
    clock["now"] = local_epoch(2026, 12, 1, 0) + 5
    store.add_usage(10, 5, 7.0, usage_id="a", profile_id="p")
    nov = store.month_totals("2026-11", profile_id="p")
    dec = store.month_totals("2026-12", profile_id="p")
    assert (nov.calls, nov.cost_yen) == (1, 7.0) and (dec.calls, dec.cost_yen) == (0, 0.0)


def test_future_timestamps_count_now_and_age_out_after_a_day(tmp_path: Path):
    clock = {"now": 1_900_000_000.0}
    store = UsageStore(tmp_path / "u.json", clock=lambda: clock["now"])
    limits = Limits(per_minute=1)
    assert store.reserve(limits, check_money=False) is None
    clock["now"] = 1_800_000_000.0  # 時計が戻った
    hit = store.reserve(limits, check_money=False)
    assert hit is not None and hit.limit == reasons.LIMIT_PER_MINUTE  # 未来の記録は「今」として数える
    clock["now"] += 61
    assert store.reserve(limits, check_money=False) is None  # 永久には止まらない


def test_spending_in_a_future_month_still_counts_after_the_clock_goes_back(tmp_path: Path):
    clock = {"now": local_epoch(2027, 3, 15)}
    store = UsageStore(tmp_path / "u.json", clock=lambda: clock["now"])
    store.reserve(Limits(), check_money=True, usage_id="a", profile_id="p", limit_kind="yen", limit_value=3000)
    store.add_usage(10, 5, 3000.0, usage_id="a", profile_id="p")
    clock["now"] = local_epoch(2026, 12, 15)  # 時計が戻った
    hit = store.reserve(Limits(), check_money=True, usage_id="b", profile_id="p", limit_kind="yen", limit_value=3000)
    assert hit is not None and hit.limit == reasons.LIMIT_MONTHLY_YEN


# --- 14：Windows の O_BINARY ---


def test_the_files_are_opened_with_o_binary_when_it_exists(tmp_path: Path, monkeypatch):
    seen: list[int] = []
    real_open = usage_module.os.open

    def spy(path, flags, *args):
        seen.append(flags)
        return real_open(path, flags & ~0x10000000, *args)

    monkeypatch.setattr(usage_module, "_O_BINARY", 0x10000000)
    monkeypatch.setattr(usage_module.os, "open", spy)
    store = UsageStore(tmp_path / "u.json", clock=lambda: 1_800_000_000.0)
    store.reserve(Limits(), check_money=False)
    store.defer_usage(1, 1, 1.0, usage_id="z")
    assert seen and all(flags & 0x10000000 for flags in seen)
