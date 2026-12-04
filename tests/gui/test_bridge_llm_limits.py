"""設定の窓の「AI」タブの「上限」の区切り（REQ-62。gui/bridge.py の ``llm_limits_save`` と、``llm_profiles_view`` の ``limits``）。

画面は開かない（画面の動きは dom_scenarios/ai_profiles.js、静的な確かめは test_static_*）。偽の接続だけを使う。値は架空。
見る：表示の中身（トークン数・単価・選べる縛り方と理由・読める量・今月の使用量）／保存（1つの口。コメントは消える注記・人の値は残る）／
選べない縛り方は core で断る／まだ保存していないプロファイルでは押せない／接続テストの後に読み直すと結果が出る。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.settings.llm_usage import ProfileLimit, load_llm_usage
from tests.gui.test_bridge_llm_check import KEY, Rigging

HEX = "e" * 32


@pytest.fixture
def rig(tmp_path: Path):
    made = Rigging(tmp_path, wide_limits=False)  # 保存した1件（OpenAI 互換・モデル gpt-test・キーあり）。llm-usage.toml はまだ無い
    yield made
    made.close()


def limits_of(rig: Rigging, selected: str = "default") -> dict:
    return rig.api.llm_profiles_view(selected)["view"]["limits"]


def usage(rig: Rigging):
    return load_llm_usage(rig.root / "llm-usage.toml")


def save(rig: Rigging, **request) -> dict:
    return rig.api.llm_limits_save("default", {"limit_kind": "", **request})


def kinds(limits: dict) -> dict[str, str | None]:
    return {c["kind"]: (None if c["available"] else c["reason"]) for c in limits["profile"]["choices"]}


# --- 表示 ---


def test_the_view_shows_tokens_price_kinds_context_and_the_usage(rig: Rigging):
    limits = limits_of(rig)
    profile = limits["profile"]
    assert limits["editable"] is True and limits["note"] == "" and limits["fx_default"] == 150
    assert profile["tokens"]["reported"] is True and profile["tokens"]["source"] == "inferred"  # まだ確かめていない：形式から推す
    assert profile["price"] is None and profile["price_text"] == "単価：不明"  # gpt-test は表に無い
    assert kinds(limits) == {"yen": "単価が不明のため", "tokens": None, "calls": None, "none": None}
    assert (profile["limit_kind"], profile["limit_kind_written"]) == ("tokens", False)  # 費用 → トークンの順で、最初に選べるもの
    assert profile["context"]["tokens"] is None and "60,000文字" in profile["context"]["text"]
    assert profile["usage"]["line"] == "今月 0トークン／2,000万トークン" and profile["usage"]["pc_line"].startswith("PC 全体：今月 0回")


def test_a_profile_not_saved_yet_cannot_be_edited_and_says_why(tmp_path: Path):
    from tests.gui.helpers import Rig
    from commandpilot.settings.paths import Locations

    root = tmp_path / "settings"
    locations = Locations(root, root / "config.toml", tmp_path / "data")
    made = Rig(tmp_path, locations=locations, config_file=locations.config_file)
    try:
        limits = made.api.llm_profiles_view()["view"]["limits"]
        assert limits["editable"] is False and limits["profile"] is None and "保存してから" in limits["note"]
        assert made.api.llm_limits_save("default", {"limit_kind": "calls"})["message_ok"] is False
        assert not (root / "llm-usage.toml").exists()
    finally:
        made.close()


def test_opening_the_view_never_writes_the_usage_file(rig: Rigging):
    limits_of(rig)
    assert not (rig.root / "llm-usage.toml").exists() and not (rig.data / "llm-usage.json").exists()


# --- 保存 ---


def test_saving_writes_the_kind_value_context_price_and_rate_in_one_call(rig: Rigging):
    result = save(rig, limit_kind="yen", limit_value="1,500", context_tokens="200000", price_input="100", price_output="400.5", yen_per_usd="155")
    assert result["ok"] and result["message_ok"] is True and result["keep_edits"] is True
    settings = usage(rig)
    assert settings.profile_limit("default") == ProfileLimit("yen", 1500.0, None, None, 200_000, None, None)
    assert (settings.price_of("gpt-test").input_yen_per_million, settings.price_of("gpt-test").output_yen_per_million) == (100.0, 400.5)
    assert settings.yen_per_usd == 155.0
    shown = result["view"]["limits"]["profile"]
    assert (shown["limit_kind"], shown["limit_kind_written"], shown["limit_value"]) == ("yen", True, 1500.0)
    assert shown["context"]["source"] == "user" and shown["context"]["max_input_chars"] == 100_000
    assert shown["price"]["source"] == "user" and shown["yen_per_usd"] == 155.0
    assert (rig.root / "llm-usage.toml").read_text(encoding="utf-8").splitlines()[0].startswith("# 画面や接続の確認から書き直すと")


def test_saving_keeps_the_values_a_person_wrote_and_empty_fields_go_back_to_the_defaults(rig: Rigging):
    (rig.root / "llm-usage.toml").write_text(
        'schema_version = "1"\n[limits]\nper_minute = 1000\nper_hour = 1000\nper_day = 1000\nper_task = 7\n'
        '[profiles."default"]\nlimit_kind = "calls"\nmonthly_calls = 5\ncontext_tokens = 1234\n', encoding="utf-8")
    result = save(rig, limit_kind="calls", limit_value="", context_tokens="")  # 空欄 → 既定・自動に戻す
    assert result["message_ok"] is True
    settings = usage(rig)
    assert settings.limits.per_task == 7 and settings.limits.per_minute == 1000  # 人の値は残る
    assert settings.profile_limit("default") == ProfileLimit(limit_kind="calls")
    assert save(rig, limit_kind="")["message_ok"] is True and usage(rig).profile_limit("default").limit_kind is None  # 自動に戻す


def test_each_kind_keeps_its_own_value(rig: Rigging):
    save(rig, limit_kind="tokens", limit_value="5000000")
    save(rig, limit_kind="calls", limit_value="42")
    assert usage(rig).profile_limit("default") == ProfileLimit("calls", None, 5_000_000, 42)  # 縛り方を変えても、別の縛り方の値は残る
    save(rig, limit_kind="none", limit_value="99")  # 縛らないは値を持たない（ほかの値は触らない）
    assert usage(rig).profile_limit("default").monthly_calls == 42


# --- 選べない縛り方は core で断る ---


def test_cost_cannot_be_saved_while_the_price_is_unknown_but_can_with_a_price_in_the_same_request(rig: Rigging):
    refused = save(rig, limit_kind="yen")
    assert refused["message_ok"] is False and "費用は選べません" in refused["message"] and "単価が不明" in refused["message"]
    assert refused["limits_location"] == "limit_kind" and not (rig.root / "llm-usage.toml").exists()
    accepted = save(rig, limit_kind="yen", price_input="1", price_output="2")
    assert accepted["message_ok"] is True and usage(rig).profile_limit("default").limit_kind == "yen"


def test_cost_and_tokens_cannot_be_saved_when_the_tokens_do_not_come_back(rig: Rigging):
    rig.client.input_tokens = rig.client.output_tokens = None  # 接続テストでトークン数が返らなかった
    rig.send()
    limits = limits_of(rig)
    assert limits["profile"]["tokens"] == {**limits["profile"]["tokens"], "reported": False, "source": "checked"}
    assert kinds(limits) == {"yen": "トークン数が応答に含まれないため", "tokens": "トークン数が応答に含まれないため", "calls": None, "none": None}
    for kind in ("yen", "tokens"):
        refused = save(rig, limit_kind=kind, price_input="1", price_output="2")
        assert refused["message_ok"] is False and "トークン数が応答に含まれないため" in refused["message"]
    assert "profiles" in (rig.root / "llm-usage.toml").read_text(encoding="utf-8")  # 確かめた結果だけが書いてある
    assert usage(rig).profile_limit("default").limit_kind is None
    assert save(rig, limit_kind="calls", limit_value="9")["message_ok"] is True


def test_a_check_that_got_tokens_back_makes_tokens_selectable_again_and_is_shown(rig: Rigging):
    rig.send()  # 偽の接続は入力 7・出力 1 を返す
    limits = limits_of(rig)
    assert limits["profile"]["tokens"]["reported"] is True and limits["profile"]["tokens"]["source"] == "checked"
    assert usage(rig).profile_limit("default").tokens_reported is True


def test_a_local_llm_cannot_use_cost_or_a_price(tmp_path: Path):
    made = Rigging(tmp_path, wide_limits=False)
    try:
        saved = made.save(base_url="http://127.0.0.1:8080/v1", model="gpt-4o-mini")
        assert saved["message_ok"]
        limits = limits_of(made)
        assert limits["profile"]["local_llm"] is True and kinds(limits)["yen"] == "ローカルの LLM は単価が 0 のため"
        assert limits["profile"]["price"]["source"] == "local" and limits["profile"]["price"]["input_yen_per_million"] == 0.0
        refused = save(made, limit_kind="yen")
        assert refused["message_ok"] is False and "ローカルの LLM" in refused["message"]
        priced = save(made, limit_kind="tokens", price_input="1", price_output="2")
        assert priced["message_ok"] is False and "ローカルの LLM は単価が 0 のため、単価を設定できません" in priced["message"]
        assert save(made, limit_kind="tokens", limit_value="1000")["message_ok"] is True
        assert usage(made).profile_limit("default").monthly_tokens == 1000
    finally:
        made.close()


@pytest.mark.parametrize(
    ("request_", "fragment"),
    [
        ({"limit_kind": "money"}, "上限の種類"),
        ({"limit_kind": "calls", "limit_value": "abc"}, "数値を入力してください"),
        ({"limit_kind": "calls", "limit_value": "1.5"}, "整数を入力してください"),
        ({"limit_kind": "calls", "limit_value": "0"}, "1以上"),
        ({"limit_kind": "tokens", "limit_value": "-5"}, "1以上"),
        ({"limit_kind": "yen", "limit_value": "-1", "price_input": "1", "price_output": "1"}, "0以上"),
        ({"context_tokens": "0"}, "1以上"),
        ({"context_tokens": "12.5"}, "整数を入力してください"),
        ({"price_input": "1"}, "両方"),
        ({"price_output": "1"}, "両方"),
        ({"yen_per_usd": "0"}, "0より大きい"),
        ({"yen_per_usd": "x"}, "数値を入力してください"),
        ({"surprise": "1"}, "不明な項目"),
    ],
)
def test_a_wrong_request_is_refused_and_nothing_is_written(rig: Rigging, request_: dict, fragment: str):
    result = rig.api.llm_limits_save("default", {"limit_kind": "", **request_} if "limit_kind" not in request_ else request_)
    assert result["ok"] is True and result["message_ok"] is False and fragment in result["message"]
    assert not (rig.root / "llm-usage.toml").exists()


def test_a_wrong_door_use_is_a_failure_and_a_missing_profile_is_refused(rig: Rigging):
    assert rig.api.llm_limits_save(3, {})["code"] == "invalid_input"  # type: ignore[arg-type]
    assert rig.api.llm_limits_save("default", "x")["code"] == "invalid_input"  # type: ignore[arg-type]
    assert rig.api.llm_limits_save(HEX, {"limit_kind": "calls"})["message_ok"] is False


def test_an_unreadable_usage_file_is_not_overwritten_and_the_view_says_so(rig: Rigging):
    path = rig.root / "llm-usage.toml"
    path.write_text("not = = toml", encoding="utf-8")
    result = save(rig, limit_kind="calls")
    assert result["message_ok"] is False and path.read_text(encoding="utf-8") == "not = = toml"
    limits = limits_of(rig)
    assert limits["editable"] is False and "読めません" in limits["note"]


def test_the_selected_other_profile_is_shown_and_saved_by_its_own_id(rig: Rigging):
    added = rig.api.llm_profile_add("default", rig.typed(), "openai")
    assert added["ok"]
    other = next(row["id"] for row in rig.api.llm_profiles_view()["view"]["profiles"] if row["id"] != "default")
    assert rig.api.llm_limits_save(other, {"limit_kind": "calls", "limit_value": "3"})["message_ok"] is True
    assert load_llm_usage(rig.root / "llm-usage.toml").profile_limit(other).monthly_calls == 3
    assert limits_of(rig, other)["profile"]["profile_id"] == other and limits_of(rig)["profile"]["profile_id"] == "default"


def test_no_key_value_goes_to_the_screen_or_the_file(rig: Rigging):
    save(rig, limit_kind="calls")
    rig.send()
    text = json.dumps(rig.api.llm_profiles_view()["view"], ensure_ascii=False) + (rig.root / "llm-usage.toml").read_text(encoding="utf-8")
    assert KEY not in text
