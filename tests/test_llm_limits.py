"""縛り方・単価・読める量を決める部分（settings/llm_limits.py。REQ-62）。LLM には触れない（設定の値だけ）。値は架空。

見る：手元の LLM の判定／トークン数が返るか（確かめた結果 → 形式から推す）／単価（人が書いた値 → 手元は 0 → 製品の表×為替）／
選べる縛り方と理由／既定の縛り方（費用 → トークン → 回数）／読める量の決め方の順と1回の入力の上限／モデル名の当たり方／今月の使用量の文。
"""

from __future__ import annotations

import pytest

from commandpilot.settings import llm_limits as ll
from commandpilot.settings.llm_profiles import CustomSetting, LlmProfile
from commandpilot.settings.llm_usage import LlmUsageSettings, Limits, Price, ProfileLimit

PID = "b" * 32


def profile(api_format: str = "chat-completions", model: str | None = "gpt-4o-mini", base_url: str | None = None, **more) -> LlmProfile:
    return LlmProfile(id=PID, name="架空", api_format=api_format, model=model, base_url=base_url, **more)


def custom_profile(url: str) -> LlmProfile:
    return profile("custom-http-json", "m", custom=CustomSetting(url, "none", (), {"x": "{{prompt}}"}, "r.t"))


def settings(setting: ProfileLimit | None = None, **more) -> LlmUsageSettings:
    return LlmUsageSettings(profiles={PID: setting} if setting is not None else {}, **more)


# --- 手元の LLM ---


@pytest.mark.parametrize(
    ("url", "local"),
    [
        ("http://127.0.0.1:8080/v1", True),
        ("http://localhost:1234/v1", True),
        ("http://LOCALHOST/v1", True),
        ("https://api.example.invalid/v1", False),
        ("http://192.0.2.10:8080/v1", False),
        ("http://127.0.0.1.example.invalid/v1", False),
        (None, False),
    ],
)
def test_a_local_llm_is_a_127_0_0_1_or_localhost_destination(url, local):
    assert ll.is_local_llm(profile(base_url=url)) is local


def test_for_custom_http_json_the_url_of_the_destination_decides():
    assert ll.is_local_llm(custom_profile("http://127.0.0.1:9000/ask")) is True
    assert ll.is_local_llm(custom_profile("https://example.invalid/ask")) is False


def test_the_cli_formats_are_never_local():
    assert ll.is_local_llm(profile("claude-code-cli", None)) is False


# --- トークン数が返るか ---


@pytest.mark.parametrize(
    ("api_format", "reported"),
    [("chat-completions", True), ("responses", True), ("anthropic-messages", True), ("custom-http-json", False), ("codex-cli", False), ("claude-code-cli", False)],
)
def test_without_a_checked_result_the_format_decides_whether_tokens_come_back(api_format, reported):
    assert ll.tokens_reported(profile(api_format), ProfileLimit()) == (reported, ll.SOURCE_INFERRED)


def test_the_checked_result_wins_over_the_format():
    assert ll.tokens_reported(profile("chat-completions"), ProfileLimit(tokens_reported=False)) == (False, ll.SOURCE_CHECKED)
    assert ll.tokens_reported(profile("claude-code-cli"), ProfileLimit(tokens_reported=True)) == (True, ll.SOURCE_CHECKED)


# --- 単価 ---


def test_the_price_comes_from_the_written_value_then_the_table_times_the_rate():
    table = ll.effective_price(profile(model="gpt-4o-mini"), settings(yen_per_usd=100.0))
    assert table is not None and table.source == ll.SOURCE_TABLE
    assert table.price == Price(0.15 * 100.0, 0.6 * 100.0)
    written = ll.effective_price(profile(model="gpt-4o-mini"), settings(prices={"gpt-4o-mini": Price(1.0, 2.0)}))
    assert written is not None and written.source == ll.SOURCE_USER and written.price == Price(1.0, 2.0)


def test_a_model_not_in_the_table_has_no_price():
    assert ll.effective_price(profile(model="gpt-test"), settings()) is None
    assert ll.effective_price(profile(model=None), settings()) is None
    assert ll.effective_price(profile(model="claude-opus-5-5"), settings()) is None  # 単価を確かめられなかった値は空


def test_a_local_llm_has_a_zero_price_and_the_table_is_not_used_for_it():
    found = ll.effective_price(profile(model="gpt-4o-mini", base_url="http://127.0.0.1:8080/v1"), settings())
    assert found is not None and found.source == ll.SOURCE_LOCAL and found.price == Price(0.0, 0.0)
    written = ll.effective_price(profile(model="m", base_url="http://localhost:8080/v1"), settings(prices={"m": Price(5.0, 6.0)}))
    assert written is not None and written.source == ll.SOURCE_USER  # 人が書いた単価は、表示の計算に使う


# --- モデル名の当たり方 ---


@pytest.mark.parametrize(
    ("model", "found"),
    [
        ("gpt-4o-mini", True),
        ("gpt-4o-mini-2024-07-18", True),
        ("claude-haiku-4-5-20251001", True),
        ("claude-haiku-4-5", True),
        ("gpt-4o", True),
        ("gpt-4o-2024-08-06", True),
        ("gpt-test", False),  # 似た架空の名前は当たらない
        ("gpt-4o-mini-extra", False),
        ("gpt-4o-minimal", False),
        ("my-gpt-4o", False),
        ("claude-haiku-4-5-latest", False),
        ("", False),
        (None, False),
    ],
)
def test_only_the_same_name_or_a_name_with_a_date_suffix_matches_the_table(model, found):
    assert (ll.table_info(model) is not None) is found


def test_the_table_has_the_values_from_the_request():
    assert ll.table_info("claude-haiku-5-5").context_tokens == 1_000_000
    assert ll.table_info("claude-haiku-4-5").context_tokens == 200_000
    assert ll.table_info("gpt-4o-mini").context_tokens == 128_000


# --- 選べる縛り方と既定 ---


def test_the_default_kind_is_cost_then_tokens_then_calls():
    # 単価が分かり、トークン数が返る → 費用
    assert ll.resolve_limit(profile(model="gpt-4o-mini"), settings()).kind == "yen"
    # 単価が分からず、トークン数が返る → トークン
    assert ll.resolve_limit(profile(model="gpt-test"), settings()).kind == "tokens"
    # トークン数が返らない → 回数
    assert ll.resolve_limit(profile("claude-code-cli", None), settings()).kind == "calls"
    assert ll.resolve_limit(profile("chat-completions", "gpt-4o-mini"), settings(ProfileLimit(tokens_reported=False))).kind == "calls"
    # 手元の LLM は費用を選べない → トークン
    assert ll.resolve_limit(profile(model="gpt-4o-mini", base_url="http://127.0.0.1:8080/v1"), settings()).kind == "tokens"


def test_the_default_values_of_the_limits():
    assert ll.resolve_limit(profile(model="gpt-4o-mini"), settings()).value == 3000  # 費用：[limits] の monthly_yen
    assert ll.resolve_limit(profile(model="gpt-4o-mini"), settings(limits=Limits(monthly_yen=77))).value == 77
    assert ll.resolve_limit(profile(model="gpt-test"), settings()).value == 20_000_000  # トークン（Claude の判断）
    assert ll.resolve_limit(profile("claude-code-cli", None), settings()).value == 3000  # 回数（Claude の判断）
    assert ll.resolve_limit(profile("claude-code-cli", None), settings(ProfileLimit(monthly_calls=9))).value == 9


def test_the_available_kinds_have_reasons_for_the_ones_that_cannot_be_chosen():
    no_tokens = ll.available_kinds(profile("claude-code-cli", None), settings())
    assert no_tokens == {"yen": ll.REASON_TEXT_NO_TOKENS, "tokens": ll.REASON_TEXT_NO_TOKENS, "calls": None, "none": None}
    local = ll.available_kinds(profile(model="gpt-4o-mini", base_url="http://localhost:1/v1"), settings())
    assert local["yen"] == ll.REASON_TEXT_LOCAL and local["tokens"] is None
    no_price = ll.available_kinds(profile(model="gpt-test"), settings())
    assert no_price["yen"] == ll.REASON_TEXT_NO_PRICE and no_price["tokens"] is None
    assert all(value is None for value in ll.available_kinds(profile(model="gpt-4o-mini"), settings()).values())


@pytest.mark.parametrize("kind", ["yen", "tokens"])
def test_a_written_kind_that_cannot_be_chosen_is_a_problem_when_tokens_do_not_come_back(kind):
    result = ll.resolve_limit(profile("claude-code-cli", None), settings(ProfileLimit(limit_kind=kind)))
    assert result.kind == kind and result.problem == ll.REASON_LIMIT_KIND_UNAVAILABLE and result.written is True


def test_cost_on_a_local_llm_is_a_problem_but_without_a_price_it_is_the_old_price_missing():
    local = ll.resolve_limit(profile(model="gpt-4o-mini", base_url="http://127.0.0.1:1/v1"), settings(ProfileLimit(limit_kind="yen")))
    assert local.problem == ll.REASON_LIMIT_KIND_UNAVAILABLE
    no_price = ll.resolve_limit(profile(model="gpt-test"), settings(ProfileLimit(limit_kind="yen")))
    assert no_price.problem == ll.REASON_PRICE_MISSING


@pytest.mark.parametrize("kind", ["calls", "none"])
def test_calls_and_no_limit_can_always_be_chosen(kind):
    for item in (profile("claude-code-cli", None), profile(model="gpt-test"), profile(base_url="http://localhost/v1")):
        result = ll.resolve_limit(item, settings(ProfileLimit(limit_kind=kind)))
        assert result.problem is None and result.kind == kind


def test_no_limit_has_no_value():
    assert ll.resolve_limit(profile(), settings(ProfileLimit(limit_kind="none"))).value is None


# --- 読める量と1回の入力の上限 ---


def test_the_context_comes_from_the_person_then_the_server_then_the_table_then_nothing():
    item = profile(model="gpt-4o-mini")  # 表は 128K
    assert ll.resolve_context(item, settings()).source == ll.SOURCE_TABLE
    assert ll.resolve_context(item, settings(ProfileLimit(server_context_tokens=8192))) == ll.resolve_context(item, settings(ProfileLimit(server_context_tokens=8192)))
    server = ll.resolve_context(item, settings(ProfileLimit(server_context_tokens=8192)))
    assert (server.tokens, server.source) == (8192, ll.SOURCE_SERVER)
    person = ll.resolve_context(item, settings(ProfileLimit(context_tokens=50_000, server_context_tokens=8192)))
    assert (person.tokens, person.source) == (50_000, ll.SOURCE_USER)
    nothing = ll.resolve_context(profile(model="gpt-test"), settings())
    assert (nothing.tokens, nothing.source) == (None, None)


def test_the_input_limit_is_half_of_the_context_with_head_and_tail_one_to_two():
    limits = ll.resolve_context(profile(model="claude-haiku-5-5"), settings()).limits  # 1M
    assert limits.max_chars == 500_000
    assert (limits.head_chars, limits.tail_chars) == (500_000 // 15, 500_000 * 2 // 15)
    assert limits.tail_chars in (2 * limits.head_chars, 2 * limits.head_chars + 1)  # 比は 1:2
    small = ll.input_limits_for(4096)
    assert small.max_chars == 2048 < ll.DEFAULT_MAX_INPUT_CHARS  # 小さいモデルでは 60,000 より短くなる


def test_without_a_context_the_input_limit_stays_60000_4000_8000():
    limits = ll.resolve_context(profile(model="gpt-test"), settings()).limits
    assert (limits.max_chars, limits.head_chars, limits.tail_chars) == (60_000, 4_000, 8_000)
    assert limits.scale == 1.0
    assert ll.input_limits_for(120_000).max_chars == 60_000 and ll.input_limits_for(120_000).head_chars == 4_000
    assert ll.input_limits_for(120_000).tail_chars == 8_000  # 今の比と同じ


def test_the_input_limit_of_a_profile_follows_the_resolved_context():
    assert ll.input_limits_of(profile(model="gpt-4o-mini"), settings()).max_chars == 64_000
    assert ll.input_limits_of(profile(model="gpt-4o-mini"), settings(ProfileLimit(context_tokens=10_000))).max_chars == 5_000


# --- 今月の使用量の文 ---


def test_the_usage_line_has_four_forms():
    assert ll.usage_line("yen", 3000, 5, 100, 1234.4) == "今月 1,234円／3,000円"
    assert ll.usage_line("tokens", 20_000_000, 5, 1_200_000, 0.0) == "今月 120万トークン／2,000万トークン"
    assert ll.usage_line("calls", 3000, 42, 0, 0.0) == "今月 42回／3,000回"
    assert ll.usage_line("none", None, 42, 0, 0.0, tokens_known=False) == "上限なし（今月 42回・トークン不明）"
    assert ll.usage_line("none", None, 42, 1_200_000, 0.0, tokens_known=True) == "上限なし（今月 42回・120万トークン）"


@pytest.mark.parametrize(
    ("count", "text"),
    [(0, "0"), (1234, "1,234"), (9999, "9,999"), (10_000, "1万"), (1_200_000, "120万"), (20_000_000, "2,000万"), (150_000_000, "1.5億"), (200_000_000, "2億")],
)
def test_token_counts_are_written_in_japanese_units(count, text):
    assert ll.tokens_text(count) == text
