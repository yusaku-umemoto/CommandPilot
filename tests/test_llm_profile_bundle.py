"""LLM のプロファイルの書き出し・取り込み（settings/llm_profile_bundle.py。REQ-91・ADR-0044）。値は架空。ネットワークにはつながない。使い捨てのフォルダだけを使う。

見る：書き出し → 取り込みで、入れない欄以外が同じ値になる（6形式すべて）／書き出しは保存したファイルだけを読み、キーらしいものは断る／
DriftPilot の形（prompts あり）を取り込め、指示文は足さず件数を返す／キーらしいもの・知らない欄・大きすぎる・UTF-8 でない・JSON でない・版違い・
入れ子が深すぎる・読む決まりの違反・名前の重なりは、全部断って llm-profiles.json を1バイトも変えず、断る文に値が出ない／
名前の重なり・ファイルが無いとき／確認の後の変更は断る／取り込みの前後で使用中・既存・設定・保管庫が変わらない／画面に出す文字／今の読む決まりの誤りの文が変わらない。
"""

from __future__ import annotations

import copy
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from commandpilot.llm.check import profile_checks
from commandpilot.settings import llm_profile_bundle as bundle
from commandpilot.settings import llm_profiles as lp
from commandpilot.settings.llm_profile_editor import NO_CHECKS, Checks
from commandpilot.settings.llm_profiles import CustomSetting, LlmProfile, ThinkingParamSetting, WireSetting

MARKER = "VALUE-MARKER-7f3a"  # 断る文に出てはいけない架空の値
FIELD_MARKER = "field_marker_9c1d"  # 断る文に出てはいけない、ファイルにある知らない欄の名前
CHECKS = profile_checks()


@pytest.fixture
def llm(tmp_path: Path) -> Path:
    return tmp_path / "settings" / "llm-profiles.json"


@pytest.fixture
def other(tmp_path: Path) -> Path:
    return tmp_path / "other" / "llm-profiles.json"


def seed_all_formats(path: Path) -> None:
    """6つの形式すべて（custom・CLI の timeout・thinking・query を含む）を保存する。"""
    lp.create_first(path)
    lp.add_profile(path, name="OpenAI", api_format=lp.CHAT_COMPLETIONS, model="gpt-x", base_url="https://api.example.invalid/v1",
                   auth_header=lp.AUTH_API_KEY,
                   wire=WireSetting(max_output_tokens=2048, max_tokens_name="max_tokens", thinking=lp.THINKING_ON,
                                    thinking_param=ThinkingParamSetting("enable_thinking", True, False), query=(("api-version", "2026-01"),)))
    lp.add_profile(path, name="Responses", api_format=lp.RESPONSES, model="resp-x")
    lp.add_profile(path, name="Claude", api_format=lp.ANTHROPIC_MESSAGES, model="claude-x", base_url="http://localhost:9999")
    lp.add_profile(
        path, name="独自", api_format=lp.CUSTOM_HTTP_JSON, model="m-c",
        custom=CustomSetting(url="https://llm.example.invalid/ask", auth="bearer", headers=(("X-Team", "net"),),
                             body={"q": "{{prompt}}", "nested": {"a": [1, 2]}}, answer_path="out.text"),
        timeout_seconds=30,
    )
    lp.add_profile(path, name="Codex", api_format=lp.CODEX_CLI, model="codex-x", cli_path="/opt/lab/codex", timeout_seconds=120, cli_effort="high")
    lp.add_profile(path, name="Claude Code", api_format=lp.CLAUDE_CODE_CLI, model="", cli_path="/opt/lab/claude", cli_effort="max")


def portable(profile: LlmProfile) -> LlmProfile:
    """書き出し・取り込みで持ち越さない欄（id・cli_path・env_suffix・cli_effort）を外した形。"""
    return replace(profile, id="", cli_path=None, env_suffix=None, cli_effort=None)


def write_bundle_file(path: Path, data: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def good(**more) -> dict:
    item = {"name": "取り込み1", "api_format": "chat-completions", "model": "m-1", "base_url": None, "auth_header": "bearer", "wire": {}}
    item.update(more)
    return {"format": "driftpilot-profiles", "version": 1, "connections": [item], "prompts": []}


def snapshot(path: Path) -> bytes | None:
    return path.read_bytes() if path.exists() else None


def read_and_plan(source: Path, target: Path):
    found = bundle.read_bundle(source, CHECKS)
    return found, bundle.plan_names(found, bundle.current_profiles(target))


def do_import(source: Path, target: Path):
    found, names = read_and_plan(source, target)
    return bundle.import_bundle(source, found.digest, names, target, CHECKS)


# --- 書き出し → 取り込み ---


def test_export_then_import_gives_the_same_values_except_the_fields_that_are_left_out(tmp_path: Path, llm: Path, other: Path):
    seed_all_formats(llm)
    lp.set_active(llm, lp.load_profiles(llm).profiles[2].id)
    target = tmp_path / "out" / "profiles.json"
    assert bundle.export_bundle(target, llm, CHECKS) == 7

    sent = lp.load_profiles(llm).profiles
    added = do_import(target, other)
    assert len(added) == 7
    stored = lp.load_profiles(other)
    assert [p.api_format for p in stored.profiles[1:]] == [p.api_format for p in sent]  # 先頭は、ファイルが無かったので作られた「既定」
    assert stored.profiles[0].id == "default" and stored.active == "default"
    for before, after in zip(sent, stored.profiles[1:], strict=True):
        expected = portable(before)
        if before.name == "既定":
            expected = replace(expected, name="既定 （取り込み）")  # 作られた「既定」と名前が重なる
        assert portable(after) == expected
        assert after.cli_path is None and after.env_suffix is None and after.cli_effort is None
    assert len({p.id for p in stored.profiles}) == 8 and all(lp.is_profile_id(p.id) for p in stored.profiles)


def test_the_exported_file_has_the_agreed_shape_and_no_left_out_field(tmp_path: Path, llm: Path):
    seed_all_formats(llm)
    raw = json.loads(llm.read_text("utf-8"))
    raw["profiles"][0]["env_suffix"] = "TEAM_A"
    llm.write_text(json.dumps(raw), encoding="utf-8")
    target = tmp_path / "profiles.json"
    bundle.export_bundle(target, llm, CHECKS)
    text = target.read_bytes()
    assert b"\r" not in text and text.endswith(b"\n")
    data = json.loads(text.decode("utf-8"))
    assert list(data) == ["format", "version", "connections", "prompts"]
    assert data["format"] == "driftpilot-profiles" and data["version"] == 1 and data["prompts"] == []
    allowed = {"name", "api_format", "model", "base_url", "auth_header", "wire", "custom", "timeout_seconds"}
    for item in data["connections"]:
        assert set(item) <= allowed and {"name", "api_format", "model", "base_url", "auth_header", "wire"} <= set(item)
    assert "env_suffix" not in text.decode() and "cli_path" not in text.decode() and "cli_effort" not in text.decode()
    assert "/opt/lab" not in text.decode() and "TEAM_A" not in text.decode()
    by_name = {item["name"]: item for item in data["connections"]}
    assert by_name["独自"]["custom"]["headers"] == {"X-Team": "net"} and by_name["独自"]["timeout_seconds"] == 30
    assert by_name["OpenAI"]["wire"]["wire_names"] == {"max_output_tokens": "max_tokens"}
    assert by_name["Claude Code"]["model"] == "" and "timeout_seconds" not in by_name["Claude Code"]


def test_export_reads_only_the_saved_file_and_never_the_vault_or_the_environment(tmp_path: Path, llm: Path, monkeypatch: pytest.MonkeyPatch):
    seed_all_formats(llm)
    import keyring  # noqa: F401 - 読むと落ちる偽物を差す

    from commandpilot.settings import llm_keys

    def boom(*args, **kwargs):
        raise AssertionError("書き出しが保管庫を読んだ")

    for name in ("load_api_key", "read_api_key", "get_api_key", "api_key_state", "key_status"):
        if hasattr(llm_keys, name):
            monkeypatch.setattr(llm_keys, name, boom)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env-never-read")
    target = tmp_path / "profiles.json"
    bundle.export_bundle(target, llm, CHECKS)
    assert "sk-env-never-read" not in target.read_text("utf-8")


def test_unsaved_edits_are_not_in_the_export(tmp_path: Path, llm: Path):
    seed_all_formats(llm)
    before = json.loads(llm.read_text("utf-8"))
    plan = bundle.prepare_export(llm, CHECKS)
    assert [c["name"] for c in plan.data["connections"]] == [p["name"] for p in before["profiles"]]  # 保存したファイルの内容だけ
    assert plan.count == 7


def test_export_with_nothing_saved_is_refused(tmp_path: Path, llm: Path):
    with pytest.raises(bundle.BundleError, match="書き出すプロファイルがありません"):
        bundle.export_bundle(tmp_path / "x.json", llm, CHECKS)
    assert not (tmp_path / "x.json").exists()


def test_export_refuses_a_target_inside_the_settings_folder(tmp_path: Path, llm: Path):
    seed_all_formats(llm)
    before = llm.read_bytes()
    for target in (llm, llm.parent / "config.toml", llm.parent / "sub" / "p.json"):
        with pytest.raises(bundle.BundleError, match="設定のフォルダの中"):
            bundle.export_bundle(target, llm, CHECKS)
    assert llm.read_bytes() == before and not (llm.parent / "sub").exists()


def test_a_failed_write_leaves_the_old_target_file_and_no_temp_file(tmp_path: Path, llm: Path, monkeypatch: pytest.MonkeyPatch):
    seed_all_formats(llm)
    target = tmp_path / "out" / "profiles.json"
    target.parent.mkdir()
    target.write_bytes(b"old content")

    def fail(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("commandpilot.settings.llm_profiles.os.replace", fail)
    with pytest.raises(bundle.BundleError):
        bundle.export_bundle(target, llm, CHECKS)
    assert target.read_bytes() == b"old content"
    assert [p.name for p in target.parent.iterdir()] == ["profiles.json"]


def test_export_changed_since_the_confirm_is_refused_when_a_digest_is_given(tmp_path: Path, llm: Path):
    seed_all_formats(llm)
    plan = bundle.prepare_export(llm, CHECKS)
    lp.add_profile(llm, name="後から", api_format=lp.RESPONSES, model="late")
    target = tmp_path / "profiles.json"
    with pytest.raises(bundle.BundleChanged):
        bundle.export_bundle(target, llm, CHECKS, digest=plan.digest)
    assert not target.exists()


@pytest.mark.parametrize("secret_name, secret_value", [("api_key", "x"), ("Authorization", "y"), ("apiKey", "z")])
def test_export_refuses_when_the_saved_file_holds_something_key_like(tmp_path: Path, llm: Path, secret_name: str, secret_value: str):
    seed_all_formats(llm)
    lp.update_profile(llm, lp.load_profiles(llm).profiles[4].id,
                      custom=CustomSetting(url="https://llm.example.invalid/ask", auth="none", headers=(),
                                           body={secret_name: secret_value}, answer_path="a"))
    target = tmp_path / "profiles.json"
    with pytest.raises(bundle.BundleError) as caught:
        bundle.export_bundle(target, llm, CHECKS)
    assert secret_value not in str(caught.value) and secret_name not in str(caught.value)
    assert not target.exists()


def test_export_refuses_a_key_like_value_and_a_key_like_header(tmp_path: Path, llm: Path):
    seed_all_formats(llm)
    first = lp.load_profiles(llm).profiles[0].id
    lp.update_profile(llm, first, model="sk-TEST-MODEL-01")
    with pytest.raises(bundle.BundleError, match="キーらしい値"):
        bundle.export_bundle(tmp_path / "a.json", llm, CHECKS)
    lp.update_profile(llm, first, model="gpt-x")
    custom = lp.load_profiles(llm).profiles[4]
    lp.update_profile(llm, custom.id, custom=CustomSetting(url="https://x.example.invalid/", auth="none", headers=(("X-Auth-Header", "v"),), body={}, answer_path="a"))
    # 見出しの名前が認証らしい（key・token・secret・password を含む）
    lp.update_profile(llm, custom.id, custom=CustomSetting(url="https://x.example.invalid/", auth="none", headers=(("My-Token", "v"),), body={}, answer_path="a"))
    with pytest.raises(bundle.BundleError, match="認証らしい名前の見出し"):
        bundle.export_bundle(tmp_path / "b.json", llm, CHECKS)
    assert not (tmp_path / "a.json").exists() and not (tmp_path / "b.json").exists()


def test_without_the_key_like_checks_export_and_import_refuse_instead_of_skipping(tmp_path: Path, llm: Path):
    seed_all_formats(llm)
    for checks in (NO_CHECKS, Checks(keylike_name=lambda name: False), Checks(keylike_header=lambda name: False)):
        with pytest.raises(bundle.BundleError, match="見分ける道具"):
            bundle.export_bundle(tmp_path / "p.json", llm, checks)
        with pytest.raises(bundle.BundleError, match="見分ける道具"):
            bundle.read_bundle(write_bundle_file(tmp_path / "in.json", good()), checks)
    assert not (tmp_path / "p.json").exists()


# --- DriftPilot の形 ---


def test_a_driftpilot_file_with_prompts_and_a_nested_wire_is_read_and_the_prompts_are_only_counted(tmp_path: Path, llm: Path):
    data = good(
        name="DP 接続", model="m-dp", base_url="https://api.example.invalid/v1", auth_header="api-key",
        wire={"max_output_tokens": 1000, "wire_names": {"max_output_tokens": "max_tokens"}, "thinking": "on",
              "thinking_param": {"name": "enable_thinking", "on": True, "off": False}, "query": {"api-version": "v1"}},
        timeout_seconds=45,
    )
    data["prompts"] = [{"name": "指示1", "template": "ログを要約して"}, {"name": "指示2", "template": "{input} を調べて"}]
    source = write_bundle_file(tmp_path / "dp.json", data)
    found = bundle.read_bundle(source, CHECKS)
    assert found.prompt_count == 2 and len(found.connections) == 1
    profile = found.connections[0]
    assert profile.wire.max_output_tokens == 1000 and profile.wire.max_tokens_name == "max_tokens" and profile.wire.thinking == "on"
    assert profile.wire.query == (("api-version", "v1"),) and profile.timeout_seconds == 45 and profile.auth_header == "api-key"
    added = do_import(source, llm)
    assert [p.name for p in added] == ["DP 接続"]
    assert not any("指示" in p for p in [llm.read_text("utf-8")])  # 指示文は足されない（保存先も作らない）
    assert {p.name for p in lp.load_profiles(llm).profiles} == {"既定", "DP 接続"}


def test_prompts_that_are_not_name_and_template_text_pairs_are_refused(tmp_path: Path):
    for prompts in ([{"name": "a"}], [{"name": "a", "template": 1}], ["x"], [{"name": "a", "template": "b", "extra": "c"}]):
        data = good()
        data["prompts"] = prompts
        with pytest.raises(bundle.BundleError, match="prompts"):
            bundle.read_bundle(write_bundle_file(tmp_path / "p.json", data), CHECKS)


def test_zero_connections_is_refused(tmp_path: Path):
    data = good()
    data["connections"] = []
    with pytest.raises(bundle.BundleError, match="取り込むプロファイルがありません"):
        bundle.read_bundle(write_bundle_file(tmp_path / "p.json", data), CHECKS)


# --- 断る：何も書かない・値が出ない ---


def refused_cases(tmp_path: Path) -> dict[str, Path]:
    cases: dict[str, Any] = {}
    cases["key_name_in_body"] = good(api_format="custom-http-json", custom={"url": "https://x.example.invalid/", "auth": "none", "headers": {}, "body": {"api_key": MARKER}, "answer_path": "a"})
    cases["sk_value"] = good(model="sk-TEST-" + MARKER)
    cases["bearer_value"] = good(model="Bearer " + MARKER)
    cases["auth_header_name"] = good(api_format="custom-http-json", custom={"url": "https://x.example.invalid/", "auth": "none", "headers": {"Authorization": MARKER}, "body": {}, "answer_path": "a"})
    cases["token_header_name"] = good(api_format="custom-http-json", custom={"url": "https://x.example.invalid/", "auth": "none", "headers": {"X-Session-Token": "v"}, "body": {}, "answer_path": "a"})
    for field in ("api_key", "cli_path", "env_suffix", "id", "active", "cli_effort", FIELD_MARKER):
        cases[f"unknown_{field}"] = good(**{field: MARKER})
    bad_top = good()
    bad_top[FIELD_MARKER] = MARKER
    cases["unknown_top"] = bad_top
    cases["format_other"] = {**good(), "format": "something-else"}
    cases["version_2"] = {**good(), "version": 2}
    cases["version_true"] = {**good(), "version": True}
    cases["missing_name"] = {**good(), "connections": [{"api_format": "chat-completions", "model": "m"}]}
    cases["base_url_query"] = good(base_url="https://x.example.invalid/v1?token=" + MARKER)
    cases["base_url_user"] = good(base_url="https://" + MARKER + "@x.example.invalid/v1")
    cases["bad_format_name"] = good(api_format="gpt-" + MARKER)
    cases["reserved_wire_name"] = good(wire={"wire_names": {"max_output_tokens": "model"}})
    cases["keylike_wire_query"] = good(wire={"query": {"sig": "v", "api-key": "v"}})
    cases["wire_unknown"] = good(wire={FIELD_MARKER: 1})
    cases["custom_missing_for_custom_format"] = good(api_format="custom-http-json")
    cases["custom_extra_field"] = good(api_format="custom-http-json", custom={"url": "u", "auth": "none", "headers": {}, "body": {}, "answer_path": "a", FIELD_MARKER: 1})
    cases["bad_timeout"] = good(timeout_seconds=0)
    cases["duplicate_names"] = {**good(), "connections": [good()["connections"][0], {**good()["connections"][0], "name": " 取り込み1 "}]}
    cases["duplicate_names_case"] = {**good(), "connections": [{**good()["connections"][0], "name": "Aa"}, {**good()["connections"][0], "name": "aA"}]}
    deep: Any = "leaf"
    for _ in range(80):
        deep = [deep]
    cases["too_deep_by_limit"] = good(api_format="custom-http-json", custom={"url": "https://x.example.invalid/", "auth": "none", "headers": {}, "body": {"x": deep}, "answer_path": "a"})
    paths: dict[str, Path] = {}
    for number, (name, data) in enumerate(cases.items()):  # ファイルの名前は、断る文に出てよいもの。値や欄の名前を入れない
        paths[name] = write_bundle_file(tmp_path / "cases" / f"case{number}.json", data)
    big = tmp_path / "cases" / "too_big.json"
    big.write_bytes(b" " * (bundle.MAX_BYTES + 1))
    paths["too_big"] = big
    exact = tmp_path / "cases" / "exact_limit_but_blank.json"
    exact.write_bytes(b" " * bundle.MAX_BYTES)
    paths["exact_limit_blank"] = exact
    not_utf8 = tmp_path / "cases" / "not_utf8.json"
    not_utf8.write_bytes(b'{"format": "\xff\xfe"}')
    paths["not_utf8"] = not_utf8
    not_json = tmp_path / "cases" / "not_json.json"
    not_json.write_text("{ this is not json " + MARKER, encoding="utf-8")
    paths["not_json"] = not_json
    nan = tmp_path / "cases" / "nan.json"
    nan.write_text('{"format": "driftpilot-profiles", "version": NaN, "connections": [], "prompts": []}', encoding="utf-8")
    paths["nan"] = nan
    recursion = tmp_path / "cases" / "recursion.json"
    recursion.write_text("[" * 200000 + "]" * 200000, encoding="utf-8")
    paths["recursion"] = recursion
    return paths


def test_every_refused_file_is_refused_with_no_value_in_the_message_and_nothing_written(tmp_path: Path, llm: Path):
    seed_all_formats(llm)
    before = snapshot(llm)
    entries = {p.name for p in llm.parent.iterdir()}
    for name, source in refused_cases(tmp_path).items():
        with pytest.raises(bundle.BundleError) as caught:
            bundle.read_bundle(source, CHECKS)
        message = str(caught.value)
        assert MARKER not in message and FIELD_MARKER not in message, name
        assert "sk-TEST" not in message, name
        if name == "exact_limit_blank":
            assert "JSON" in message
        # 取り込みの口からも同じ
        with pytest.raises(bundle.BundleError):
            bundle.import_bundle(source, "0" * 64, ("x",), llm, CHECKS)
    assert snapshot(llm) == before and {p.name for p in llm.parent.iterdir()} == entries


def test_a_refused_file_never_creates_llm_profiles_when_there_is_none(tmp_path: Path, llm: Path):
    for name, source in refused_cases(tmp_path).items():
        with pytest.raises(bundle.BundleError):
            do_import(source, llm)
        assert not llm.exists() and not llm.parent.exists(), name


def test_the_reasons_are_told_by_kind_and_place_only(tmp_path: Path):
    cases = refused_cases(tmp_path)

    def message(name: str) -> str:
        with pytest.raises(bundle.BundleError) as caught:
            bundle.read_bundle(cases[name], CHECKS)
        return str(caught.value)

    assert "connections[0].custom" in message("key_name_in_body") and "キーらしい名前" in message("key_name_in_body")
    assert "connections[0]" in message("sk_value") and "キーらしい値" in message("sk_value")
    assert "認証らしい名前の見出し" in message("auth_header_name") and "connections[0].custom.headers" in message("auth_header_name")
    assert "大きすぎます" in message("too_big") and "UTF-8" in message("not_utf8") and "JSON として読めません" in message("not_json")
    assert "JSON として読めません" in message("nan")
    assert "深すぎます" in message("recursion") and "深すぎます" in message("too_deep_by_limit")
    assert "format" in message("format_other") and "version" in message("version_2")
    assert "connections[0]" in message("unknown_api_key") and "取り込めない欄" in message("unknown_api_key")
    assert "connections[1].name" in message("duplicate_names")
    assert "base_url" in message("base_url_query") and "base_url" in message("base_url_user")
    assert "api_format" in message("bad_format_name")
    assert "wire" in message("reserved_wire_name") and "wire" in message("keylike_wire_query")


def test_the_current_profile_rules_are_the_ones_used_and_their_messages_are_unchanged(tmp_path: Path):
    """profile_from_item を外に出した後も、読むときの誤りの文は変わらない（場所は今までどおり ``<ファイル>: profiles[番号]``）。"""
    path = tmp_path / "llm-profiles.json"
    item = {"id": "default", "name": "既定", "api_format": "chat-completions", "model": "", "base_url": "https://x.example.invalid/v1?a=b"}
    path.write_text(json.dumps({"schema_version": 1, "active": "default", "profiles": [item]}), encoding="utf-8")
    with pytest.raises(lp.LlmProfilesError) as caught:
        lp.load_profiles(path)
    assert str(caught.value) == f"{path}: profiles[0].base_url に ? と # は書けません（問い合わせの値は query に書く）"
    item2 = {**item, "base_url": None, "id": "NOT-AN-ID"}
    path.write_text(json.dumps({"schema_version": 1, "active": "default", "profiles": [item2]}), encoding="utf-8")
    with pytest.raises(lp.LlmProfilesError) as caught:
        lp.load_profiles(path)
    assert str(caught.value) == f"{path}: profiles[0].id は default か 32 文字の小文字の 16 進数にしてください"
    parsed = lp.profile_from_item({"name": " A ", "api_format": "responses", "model": "m"}, "where")
    assert parsed.id == "" and parsed.name == "A" and parsed.model == "m"


# --- 名前 ---


def test_imported_names_get_the_import_mark_and_then_a_number():
    assert bundle.imported_profile_name("A", 1) == "A （取り込み）"
    assert bundle.imported_profile_name("A", 2) == "A （取り込み 2）"
    assert bundle.imported_profile_name("A", 5) == "A （取り込み 5）"


def test_name_clashes_are_resolved_against_existing_names_and_names_already_chosen(tmp_path: Path, llm: Path):
    lp.create_first(llm)  # 既定
    lp.add_profile(llm, name="既定 （取り込み）", api_format=lp.RESPONSES, model="x")
    data = good()
    data["connections"] = [{**good()["connections"][0], "name": name} for name in ("既定", "新しい名前", "Новый", "既定 （取り込み 3）")]
    source = write_bundle_file(tmp_path / "in.json", data)
    found = bundle.read_bundle(source, CHECKS)
    names = bundle.plan_names(found, lp.load_profiles(llm))
    assert names == ("既定 （取り込み 2）", "新しい名前", "Новый", "既定 （取り込み 3）")
    # 重なりは大文字・小文字を区別しない
    data["connections"] = [{**good()["connections"][0], "name": "ＡＢ"}, {**good()["connections"][0], "name": "x"}]
    lp.add_profile(llm, name="X", api_format=lp.RESPONSES, model="x")
    found = bundle.read_bundle(write_bundle_file(tmp_path / "in2.json", data), CHECKS)
    assert bundle.plan_names(found, lp.load_profiles(llm)) == ("ＡＢ", "x （取り込み）")


def test_when_there_is_no_file_the_first_profile_default_is_created_and_the_import_goes_after_it(tmp_path: Path, llm: Path):
    data = good()
    data["connections"] = [{**good()["connections"][0], "name": "既定"}, {**good()["connections"][0], "name": "既定 （取り込み）"}]
    source = write_bundle_file(tmp_path / "in.json", data)
    found, names = read_and_plan(source, llm)
    assert names == ("既定 （取り込み）", "既定 （取り込み） （取り込み）")  # 作られる「既定」と、先に決めた名前を避ける
    assert not llm.exists()  # 確かめと名前決めは何も書かない
    added = bundle.import_bundle(source, found.digest, names, llm, CHECKS)
    stored = lp.load_profiles(llm)
    assert stored.active == "default" and stored.profiles[0].id == "default" and stored.profiles[0].name == "既定"
    assert [p.name for p in stored.profiles[1:]] == list(names) and [p.id for p in added] == [p.id for p in stored.profiles[1:]]
    assert json.loads(llm.read_text("utf-8"))["profiles"][0] == {"id": "default", "name": "既定", "api_format": "chat-completions", "model": "", "base_url": None}


# --- 確認の後の変更 ---


def test_a_changed_file_or_changed_profiles_after_the_confirm_are_refused_and_nothing_is_written(tmp_path: Path, llm: Path):
    seed_all_formats(llm)
    source = write_bundle_file(tmp_path / "in.json", good(name="新規1"))
    found, names = read_and_plan(source, llm)

    # ファイルが差し替わった
    write_bundle_file(source, good(name="新規1", model="changed"))
    before = snapshot(llm)
    with pytest.raises(bundle.BundleChanged):
        bundle.import_bundle(source, found.digest, names, llm, CHECKS)
    assert snapshot(llm) == before

    # 名前に関わるプロファイルの変更があった（足そうとした名前が先に取られた）
    write_bundle_file(source, good(name="新規1"))
    found, names = read_and_plan(source, llm)
    assert names == ("新規1",)
    lp.add_profile(llm, name="新規1", api_format=lp.RESPONSES, model="x")
    before = snapshot(llm)
    with pytest.raises(bundle.BundleChanged):
        bundle.import_bundle(source, found.digest, names, llm, CHECKS)
    assert snapshot(llm) == before

    # 取り込むファイルが、確かめの後に壊れた
    found, names = read_and_plan(source, llm)
    source.write_text("{", encoding="utf-8")
    with pytest.raises(bundle.BundleError):
        bundle.import_bundle(source, found.digest, names, llm, CHECKS)
    assert snapshot(llm) == before


def test_the_import_after_the_confirm_succeeds_when_nothing_changed(tmp_path: Path, llm: Path):
    seed_all_formats(llm)
    source = write_bundle_file(tmp_path / "in.json", good(name="新規1"))
    found, names = read_and_plan(source, llm)
    added = bundle.import_bundle(source, found.digest, names, llm, CHECKS)
    assert [p.name for p in added] == ["新規1"] and added[0].id and lp.load_profiles(llm).get(added[0].id) is not None


# --- 取り込みで変わらないもの ---


def test_import_leaves_active_existing_profiles_config_devices_and_the_vault_alone(tmp_path: Path, llm: Path, monkeypatch: pytest.MonkeyPatch):
    seed_all_formats(llm)
    profiles = lp.load_profiles(llm)
    lp.set_active(llm, profiles.profiles[3].id)
    (llm.parent / "config.toml").write_text('[safety]\nllm_profiles_default = "all"\n', encoding="utf-8")
    (llm.parent / "devices.json").write_text('{"folders": []}', encoding="utf-8")
    config_before = (llm.parent / "config.toml").read_bytes()
    devices_before = (llm.parent / "devices.json").read_bytes()
    raw_before = json.loads(llm.read_text("utf-8"))

    from commandpilot.settings import llm_keys

    def boom(*args, **kwargs):
        raise AssertionError("取り込みが保管庫を触った")

    for name in dir(llm_keys):
        if name.endswith("_api_key") or name in ("load_api_key", "read_api_key"):
            monkeypatch.setattr(llm_keys, name, boom)
    data = good(name="新規1")
    data["connections"].append({**data["connections"][0], "name": "新規2", "api_format": "claude-code-cli", "model": ""})
    added = do_import(write_bundle_file(tmp_path / "in.json", data), llm)

    after = json.loads(llm.read_text("utf-8"))
    assert after["active"] == raw_before["active"] and after["schema_version"] == 1
    assert after["profiles"][: len(raw_before["profiles"])] == raw_before["profiles"]  # 既存の件はそのまま（並びも、知らない欄も）
    assert len(after["profiles"]) == len(raw_before["profiles"]) + 2 and [p.name for p in added] == ["新規1", "新規2"]
    assert (llm.parent / "config.toml").read_bytes() == config_before and (llm.parent / "devices.json").read_bytes() == devices_before
    for item in after["profiles"][len(raw_before["profiles"]):]:
        assert not ({"cli_path", "env_suffix", "cli_effort", "api_key"} & set(item))


def test_an_import_that_cannot_write_leaves_the_file_alone(tmp_path: Path, llm: Path, monkeypatch: pytest.MonkeyPatch):
    seed_all_formats(llm)
    source = write_bundle_file(tmp_path / "in.json", good(name="新規1"))
    found, names = read_and_plan(source, llm)
    before = snapshot(llm)

    def fail(*args, **kwargs):
        raise OSError(13, "Permission denied")

    monkeypatch.setattr("commandpilot.settings.llm_profiles.os.replace", fail)
    with pytest.raises(bundle.BundleError):
        bundle.import_bundle(source, found.digest, names, llm, CHECKS)
    assert snapshot(llm) == before and sorted(p.name for p in llm.parent.iterdir()) == [".llm-profiles.json.lock", "llm-profiles.json"]  # 排他のロックファイルだけが増える


# --- 確認の一覧と画面に出す文字 ---


def test_visible_text_shows_control_direction_and_zero_width_characters_as_codes():
    assert bundle.visible_text("a\nb") == "a⟨U+000A⟩b"
    assert bundle.visible_text("a\tb\r") == "a⟨U+0009⟩b⟨U+000D⟩"
    assert bundle.visible_text("x‮y") == "x⟨U+202E⟩y"  # 向きを変える文字
    assert bundle.visible_text("x​y﻿") == "x⟨U+200B⟩y⟨U+FEFF⟩"  # 幅の無い文字
    assert bundle.visible_text("x y ") == "x⟨U+2028⟩y⟨U+2029⟩"  # 行・段落の区切り
    assert bundle.visible_text("x y") == "x⟨U+00A0⟩y"  # ふつうでない空白
    assert bundle.visible_text("日本語 ABC <b>") == "日本語 ABC <b>"  # ふつうの文字・空白・HTML の記号はそのまま（描く側が文字として入れる）


def test_visible_text_cuts_long_values_with_the_total_length():
    shown = bundle.visible_text("x" * 301)
    assert shown == "x" * 300 + "…（全 301 文字）"
    assert bundle.visible_text("x" * 300) == "x" * 300
    assert bundle.visible_text("\n" * 400).endswith("…（全 400 文字）")


def test_the_import_rows_show_name_format_model_and_destination_with_the_http_mark(tmp_path: Path):
    data = good(name="a\nb")
    items = data["connections"]
    items.append({**items[0], "name": "既定の接続先", "model": ""})
    items.append({**items[0], "name": "自前", "base_url": "http://192.0.2.10:8000/v1"})
    items.append({**items[0], "name": "独自", "api_format": "custom-http-json", "model": "m", "custom": {
        "url": "http://localhost:9000/ask", "auth": "none", "headers": {}, "body": {"q": "{{prompt}}"}, "answer_path": "a"}})
    items.append({**items[0], "name": "CLI", "api_format": "codex-cli", "model": "c"})
    found = bundle.read_bundle(write_bundle_file(tmp_path / "in.json", data), CHECKS)
    rows = bundle.import_rows(found, bundle.plan_names(found, None))
    assert rows[0].name == "a⟨U+000A⟩b" and rows[0].api_format == "OpenAI 互換" and rows[0].model == "m-1"
    assert rows[1].destination == "既定（https://api.openai.com/v1）" and rows[1].model == "（未設定）" and rows[1].warning is None
    assert rows[2].destination == "http://192.0.2.10:8000/v1" and rows[2].warning and "http://" in rows[2].warning
    assert rows[3].destination == "http://localhost:9000/ask" and rows[3].warning and "暗号化されません" in rows[3].warning
    assert rows[4].destination == "手元の CLI" and rows[4].warning is None


# --- 部品の側の検査（Checks） ---


def test_profile_checks_carries_the_two_key_like_rules_and_they_answer_like_the_connection_parts():
    from commandpilot.llm.clients.custom_http import is_keylike_header
    from commandpilot.llm.clients.wire import is_keylike

    assert CHECKS.keylike_name is not None and CHECKS.keylike_header is not None and CHECKS.wire and CHECKS.custom
    for name in ("api_key", "apiKey", "Authorization", "x-api-key", "token", "password", "secret", "model", "name", "max_output_tokens", "query"):
        assert CHECKS.keylike_name(name) == is_keylike(name), name
    for name in ("Authorization", "api-key", "X-Api-Key", "Cookie", "My-Token", "X-Team", "Content-Type"):
        assert CHECKS.keylike_header(name) == is_keylike_header(name), name


def test_the_bundle_module_does_not_import_the_connection_parts():
    source = Path(bundle.__file__).read_text("utf-8")
    assert "commandpilot.llm" not in source and "third_party_src" not in source
    assert copy.copy(bundle.FORMAT) == "driftpilot-profiles" and bundle.VERSION == 1
