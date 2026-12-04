"""プロファイルごとの縛り方（費用・トークン・回数・縛らない）と、プロファイルごとの月の合計（REQ-62）。偽の接続だけを使う。値は架空。

見る：4つの縛り方（上限に来たら聞く＝LimitReached。縛らないは止まらない）／既定の縛り方／プロファイルと PC 全体の月の合計が両方増える／
選べない縛り方は送らない（キーを読む前）／預けた分・送信中の分がプロファイルにも足される／古い計数ファイルも読める／精算の決まり。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.llm.gateway import Answered, Gateway, LimitReached, NotSent, UserChoice, reasons
from commandpilot.llm.gateway.usage import UsageFileError, UsageStore, usage_file_path
from commandpilot.settings.llm_usage import Limits, Price, ProfileLimit
from tests.test_gateway import BIG_PRICE, MODEL, Env, ask, profile_item, request

OTHER = "c" * 32
LOCAL = "d" * 32
WIDE = Limits(per_task=1000)


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path / "root")


def two_profiles(env: Env) -> None:
    env.write_profiles(profile_item(), profile_item("claude-code-cli", id=OTHER, name="別のプロファイル"))


def give_key(env: Env, profile_id: str) -> None:
    env.vault.store[(f"CommandPilot/LLM/{profile_id}/APIKey", "api_key")] = "TEST-KEY-GATEWAY-LIMITS-0123456789"


def ask_as(env: Env, gateway: Gateway, profile_id: str = "default", **more):
    return ask(env, gateway=gateway, permission=UserChoice(profile_id), profile_id=profile_id, **more)


def store_of(env: Env) -> UsageStore:
    return UsageStore(usage_file_path(env.data_dir), clock=env.clock)  # 関所と同じ（偽の）時計。月の区切りが合う


def pc_and_profile(env: Env, profile_id: str):
    store = store_of(env)
    return store.month_totals(), store.month_totals(profile_id=profile_id)


# --- 4つの縛り方 ---


def test_the_cost_limit_asks_when_the_month_cost_reaches_it(env: Env):
    # 1回 (10×100＋5×400)÷100万 ＝ 0.003 円
    gateway = env.gateway(limits=WIDE, profile_limits={"default": ProfileLimit(limit_kind="yen", monthly_yen=0.005)})
    assert isinstance(ask_as(env, gateway), Answered) and isinstance(ask_as(env, gateway), Answered)
    result = ask_as(env, gateway)
    assert isinstance(result, LimitReached)
    assert (result.limit, result.value) == (reasons.LIMIT_MONTHLY_YEN, 0.005) and result.current == pytest.approx(0.006)
    assert len(env.client.prompts) == 2  # 来たら送らない（呼ぶ側が人に聞く）


def test_the_token_limit_asks_when_the_month_tokens_reach_it(env: Env):
    gateway = env.gateway(limits=WIDE, profile_limits={"default": ProfileLimit(limit_kind="tokens", monthly_tokens=30)})
    assert isinstance(ask_as(env, gateway), Answered) and isinstance(ask_as(env, gateway), Answered)  # 1回 15 トークン
    result = ask_as(env, gateway)
    assert isinstance(result, LimitReached)
    assert (result.limit, result.value, result.current) == (reasons.LIMIT_MONTHLY_TOKENS, 30, 30)
    assert len(env.client.prompts) == 2


def test_the_call_limit_asks_when_the_month_calls_reach_it(env: Env):
    env.write_profiles(profile_item("claude-code-cli"))
    gateway = env.gateway(limits=WIDE, profile_limits={"default": ProfileLimit(limit_kind="calls", monthly_calls=3)})
    for _ in range(3):
        assert isinstance(ask_as(env, gateway), Answered)
    result = ask_as(env, gateway)
    assert isinstance(result, LimitReached)
    assert (result.limit, result.value, result.current) == (reasons.LIMIT_MONTHLY_CALLS, 3, 3) and len(env.client.prompts) == 3


def test_no_limit_never_asks_but_still_counts_and_shows_what_was_used(env: Env):
    gateway = env.gateway(limits=WIDE, profile_limits={"default": ProfileLimit(limit_kind="none")})
    for _ in range(12):
        assert isinstance(ask_as(env, gateway), Answered)
    summary = gateway.usage_summary("default")
    assert summary.kind == "none" and summary.limit_value is None
    assert (summary.calls, summary.input_tokens, summary.output_tokens) == (12, 120, 60)  # 使ったトークンは数える
    assert summary.cost_yen == pytest.approx(12 * 0.003)  # 単価が分かれば料金も数える


def test_no_limit_on_a_profile_without_tokens_counts_the_calls_and_says_tokens_are_unknown(env: Env):
    env.write_profiles(profile_item("claude-code-cli"))
    env.client.replies.extend([_no_tokens()] * 3)
    gateway = env.gateway(limits=WIDE, profile_limits={"default": ProfileLimit(limit_kind="none")})
    for _ in range(3):
        assert isinstance(ask_as(env, gateway), Answered)
    summary = gateway.usage_summary("default")
    assert (summary.calls, summary.tokens, summary.tokens_known) == (3, 0, False)


def _no_tokens():
    from tests.test_gateway import ok

    return ok(tokens=(None, None))


# --- 既定の縛り方 ---


def test_a_profile_without_a_table_uses_cost_then_tokens_then_calls(env: Env):
    assert env.gateway().usage_summary("default").kind == "yen"  # 単価が分かり、トークン数が返る
    assert env.gateway(prices={}).usage_summary("default").kind == "tokens"  # 単価が分からない
    env.write_profiles(profile_item("claude-code-cli"))
    assert env.gateway().usage_summary("default").kind == "calls"  # トークン数が返らない（CLI）
    env.write_profiles(profile_item("custom-http-json"))
    assert env.gateway().usage_summary("default").kind == "calls"
    summary = env.gateway().usage_summary("default")
    assert summary.kind_written is False and summary.problem is None and summary.limit_value == 3000


def test_the_default_values_are_used_when_the_table_has_no_value(env: Env):
    assert env.gateway(limits=Limits(monthly_yen=42)).usage_summary("default").limit_value == 42
    assert env.gateway(prices={}).usage_summary("default").limit_value == 20_000_000
    assert env.gateway(prices={}, profile_limits={"default": ProfileLimit(monthly_tokens=99)}).usage_summary("default").limit_value == 99


def test_an_unknown_profile_has_no_usage_summary(env: Env):
    assert env.gateway().usage_summary("e" * 32) is None


# --- プロファイルごとと PC 全体の月の合計 ---


def test_both_the_profile_and_the_pc_wide_totals_grow(env: Env):
    two_profiles(env)
    gateway = env.gateway(limits=WIDE)
    ask_as(env, gateway, "default")
    ask_as(env, gateway, "default")
    ask_as(env, gateway, OTHER)
    pc, mine = pc_and_profile(env, "default")
    other = store_of(env).month_totals(profile_id=OTHER)
    assert (pc.calls, mine.calls, other.calls) == (3, 2, 1)
    assert (pc.input_tokens, mine.input_tokens, other.input_tokens) == (30, 20, 10)
    assert pc.cost_yen == pytest.approx(mine.cost_yen + other.cost_yen)
    assert store_of(env).month_totals(profile_id="f" * 32).calls == 0  # 使っていないプロファイルは 0


def test_one_profile_reaching_its_limit_does_not_stop_the_other(env: Env):
    two_profiles(env)
    limits = {"default": ProfileLimit(limit_kind="calls", monthly_calls=1), OTHER: ProfileLimit(limit_kind="calls", monthly_calls=1)}
    gateway = env.gateway(limits=WIDE, profile_limits=limits)
    assert isinstance(ask_as(env, gateway, "default"), Answered)
    assert isinstance(ask_as(env, gateway, "default"), LimitReached)
    assert isinstance(ask_as(env, gateway, OTHER), Answered)  # 別のプロファイルは、まだ使える


def test_the_old_counting_file_without_profile_months_is_read(env: Env):
    path = usage_file_path(env.data_dir)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"schema_version": 1, "calls": [], "months": {}}), encoding="utf-8")
    gateway = env.gateway(limits=WIDE)
    assert isinstance(ask_as(env, gateway), Answered)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["schema_version"] == 1 and list(data["profile_months"]) == ["default"]  # 版は変えない。足したのは新しい欄だけ


def test_a_broken_profile_months_field_is_a_broken_file(env: Env):
    path = usage_file_path(env.data_dir)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"schema_version": 1, "calls": [], "months": {}, "profile_months": []}), encoding="utf-8")
    with pytest.raises(UsageFileError):
        UsageStore(path).month_totals()
    path.write_text(json.dumps({"schema_version": 1, "calls": [], "months": {}, "profile_months": {"p": {"2026-11": {"calls": -1}}}}), encoding="utf-8")
    with pytest.raises(UsageFileError):
        UsageStore(path).month_totals()


# --- 選べない縛り方は送らない ---


@pytest.mark.parametrize("kind", ["yen", "tokens"])
def test_a_kind_that_cannot_be_chosen_is_refused_before_the_key_is_read(env: Env, kind: str):
    env.write_profiles(profile_item("claude-code-cli"))  # トークン数が返らない形式
    gateway = env.gateway(profile_limits={"default": ProfileLimit(limit_kind=kind)})
    result = ask_as(env, gateway)
    assert isinstance(result, NotSent) and result.reason == reasons.LIMIT_KIND_UNAVAILABLE
    assert env.client.prompts == [] and env.vault.calls == [] and env.factory_calls == 0
    assert gateway.can_send("default", UserChoice("default"), check_key=False) == reasons.LIMIT_KIND_UNAVAILABLE  # 送れるかの確かめも同じ


def test_a_checked_result_that_tokens_do_not_come_back_makes_cost_and_tokens_unavailable(env: Env):
    gateway = env.gateway(profile_limits={"default": ProfileLimit(limit_kind="tokens", tokens_reported=False)})
    assert ask_as(env, gateway).reason == reasons.LIMIT_KIND_UNAVAILABLE


def test_cost_on_a_local_llm_is_refused_and_tokens_are_fine(env: Env):
    env.write_profiles(profile_item(id=LOCAL, base_url="http://127.0.0.1:8080/v1"), active=LOCAL)
    give_key(env, LOCAL)
    refused = env.gateway(profile_limits={LOCAL: ProfileLimit(limit_kind="yen")})
    assert ask_as(env, refused, LOCAL).reason == reasons.LIMIT_KIND_UNAVAILABLE and env.client.prompts == []
    assert env.gateway().usage_summary(LOCAL).kind == "tokens"  # 既定は費用を飛ばしてトークン
    assert isinstance(ask_as(env, env.gateway(profile_limits={LOCAL: ProfileLimit(limit_kind="tokens")}), LOCAL), Answered)


def test_a_zero_price_on_a_local_llm_gives_a_zero_cost(env: Env):
    env.write_profiles(profile_item(id=LOCAL, base_url="http://localhost:8080/v1"), active=LOCAL)
    give_key(env, LOCAL)
    gateway = env.gateway(prices={})
    result = ask_as(env, gateway, LOCAL)
    assert isinstance(result, Answered) and result.cost_yen == 0.0


# --- 精算の決まり ---


def test_cost_and_token_limits_mark_the_send_and_settle_it_each_time(env: Env):
    gateway = env.gateway(limits=WIDE)
    assert isinstance(ask_as(env, gateway), Answered)
    assert store_of(env).unsettled_calls() == []  # 精算して印を外した
    data = json.loads(usage_file_path(env.data_dir).read_text(encoding="utf-8"))
    assert data["inflight"] == {}


def test_calls_and_no_limit_do_not_mark_the_send(env: Env):
    env.write_profiles(profile_item("claude-code-cli"))
    gateway = env.gateway(limits=WIDE, profile_limits={"default": ProfileLimit(limit_kind="calls")})
    reply_text = '{"status":"ok","count":3}'
    env.client.replies.append(__import__("commandpilot.llm.clients", fromlist=["Reply"]).Reply(reply_text, None, None, "stop", None))
    assert isinstance(ask_as(env, gateway), Answered)
    data = json.loads(usage_file_path(env.data_dir).read_text(encoding="utf-8"))
    assert data["inflight"] == {} and data["profile_months"]["default"]


def test_a_failed_send_releases_the_mark_only_when_it_was_made(env: Env):
    from commandpilot.llm.clients import LLMConnectionError

    gateway = env.gateway(limits=WIDE)
    env.client.replies.append(LLMConnectionError())
    assert not isinstance(ask_as(env, gateway), Answered)
    assert json.loads(usage_file_path(env.data_dir).read_text(encoding="utf-8"))["inflight"] == {}
    assert isinstance(ask_as(env, gateway), Answered)  # 外してあるので、次を送れる


# --- 預けた分・送信中の分 ---


def test_a_deferred_usage_is_added_to_the_profile_and_the_pc_wide_total(tmp_path: Path):
    store = UsageStore(tmp_path / "data" / "llm-usage.json")
    store.defer_usage(5, 7, 0.25, profile_id="p1")
    store.defer_usage(1, 1, 0.1)  # 古い行（印が無い）は PC 全体にだけ足す
    assert store.reserve(Limits(), check_money=False) is None  # 次の確認で足す
    pc, mine = store.month_totals(), store.month_totals(profile_id="p1")
    assert (pc.input_tokens, pc.output_tokens, pc.cost_yen) == (6, 8, pytest.approx(0.35))
    assert (mine.input_tokens, mine.output_tokens, mine.cost_yen) == (5, 7, 0.25)
    assert store.pending_usage() == 0


def test_a_deferred_row_without_a_profile_id_is_read_from_an_old_pending_file(tmp_path: Path):
    store = UsageStore(tmp_path / "data" / "llm-usage.json")
    store.pending_path.parent.mkdir(parents=True)
    old = {"id": "old1", "input_tokens": 3, "output_tokens": 4, "cost_yen": 0.5, "when": 1_800_000_000.0, "release": False}
    store.pending_path.write_text(json.dumps(old) + "\n", encoding="utf-8")
    store.reserve(Limits(), check_money=False)
    month = store.month_totals(month=_month_of(1_800_000_000.0))
    assert (month.input_tokens, month.output_tokens) == (3, 4)


def _month_of(moment: float) -> str:
    import time

    return time.strftime("%Y-%m", time.localtime(moment))


def test_a_human_settlement_of_an_inflight_call_adds_to_the_profile_that_was_reserved(tmp_path: Path):
    store = UsageStore(tmp_path / "data" / "llm-usage.json")
    assert store.reserve(Limits(), check_money=True, usage_id="u1", profile_id="p1", limit_kind="yen", limit_value=100.0) is None
    store.resolve_inflight("u1", input_tokens=3, output_tokens=2, cost_yen=0.5)
    mine = store.month_totals(profile_id="p1")
    assert (mine.calls, mine.input_tokens, mine.output_tokens, mine.cost_yen) == (1, 3, 2, 0.5)
    assert store.month_totals().cost_yen == 0.5


def test_a_call_settled_as_unknown_counts_as_reaching_the_limit_for_cost_and_tokens(tmp_path: Path):
    store = UsageStore(tmp_path / "data" / "llm-usage.json")
    store.reserve(Limits(), check_money=True, usage_id="u1", profile_id="p1", limit_kind="tokens", limit_value=1000)
    store.resolve_inflight("u1")  # 料金もトークンも分からないまま精算
    hit = store.reserve(Limits(), check_money=True, usage_id="u2", profile_id="p1", limit_kind="tokens", limit_value=1000)
    assert hit is not None and hit.limit == reasons.LIMIT_MONTHLY_TOKENS
    assert store.reserve(Limits(), check_money=True, usage_id="u3", profile_id="p2", limit_kind="tokens", limit_value=1000) is None


def test_the_old_reserve_call_without_a_kind_still_checks_the_pc_wide_cost(tmp_path: Path):
    store = UsageStore(tmp_path / "data" / "llm-usage.json")
    limits = Limits(monthly_yen=1.0)
    assert store.reserve(limits, check_money=True, usage_id="u1") is None
    store.add_usage(10, 5, 2.0, usage_id="u1")
    hit = store.reserve(limits, check_money=True, usage_id="u2")
    assert hit is not None and hit.limit == reasons.LIMIT_MONTHLY_YEN and (hit.value, hit.current) == (1.0, 2.0)


def test_the_fake_llm_profile_is_never_limited(tmp_path: Path):
    """偽の LLM（part eval・部品のテスト・実験室の偽の LLM）は、今までどおり上限に来ない。偽のプロファイルは「縛らない」。"""
    from commandpilot.llm.gateway.fake import FakeClient, fake_gateway, fake_settings

    assert fake_settings().profile_limit("default").limit_kind == "none"
    gateway = fake_gateway(tmp_path, FakeClient(lambda prompt: '{"status":"ok","count":1}'))
    summary = gateway.usage_summary("default")
    assert summary is not None and summary.kind == "none" and summary.problem is None


# --- PC 全体の回数（書いたときだけ効く） ---


def test_the_pc_wide_counts_work_only_when_written(env: Env):
    gateway = env.gateway(limits=Limits(per_minute=2, per_task=1000))
    assert isinstance(ask_as(env, gateway), Answered) and isinstance(ask_as(env, gateway), Answered)
    result = ask_as(env, gateway)
    assert isinstance(result, LimitReached) and result.limit == reasons.LIMIT_PER_MINUTE


def test_usage_summary_reads_a_broken_counting_file_as_zero_and_does_not_write(env: Env):
    path = usage_file_path(env.data_dir)
    path.parent.mkdir(parents=True)
    path.write_text("{broken", encoding="utf-8")
    summary = env.gateway().usage_summary("default")
    assert summary is not None and summary.calls == 0
    assert path.read_text(encoding="utf-8") == "{broken"


def test_the_price_table_cost_is_computed_for_any_kind_when_the_price_is_known(env: Env):
    env.write_profiles(profile_item(model="gpt-4o-mini"))
    gateway = env.gateway(prices={}, limits=WIDE, profile_limits={"default": ProfileLimit(limit_kind="none")})
    result = ask_as(env, gateway)
    assert isinstance(result, Answered)
    expected = (10 * 0.15 * 150 + 5 * 0.6 * 150) / 1_000_000  # 製品の表×為替（既定 150）
    assert result.cost_yen == pytest.approx(expected)
    assert Price(1.0, 1.0).cost_yen(1, 1) == pytest.approx(2e-6) and MODEL and BIG_PRICE and request
