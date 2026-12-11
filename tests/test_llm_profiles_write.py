"""llm-profiles.json を書く口（settings/llm_profiles.py。REQ-57 A-1）。値は架空。実際の設定のフォルダには触れない（使い捨てのフォルダだけ）。

見る：作る・直す・複製・消す・使用中にする／知らない欄と env_suffix が残る／省ける欄は既定のとき書かない／一時ファイルから置き換える／
名前の重なり・正の整数・接続先の ? # 利用者名を断る／誤りの文に値が入らない／最初の保存で default・「既定」／②③のモードでも手元に書く。
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

from commandpilot.llm.clients import openai_client
from commandpilot.llm.clients.anthropic_client import DEFAULT_ANTHROPIC_BASE_URL
from commandpilot.settings import llm_profiles as lp
from commandpilot.settings.llm_profiles import (
    CustomSetting,
    LlmProfilesError,
    ThinkingParamSetting,
    WireSetting,
    load_profiles,
)

MARKER = "VALUE-MARKER-7f3a"  # 誤りの文に出てはいけない架空の値
UUID_HEX = re.compile(r"[0-9a-f]{32}")


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "settings" / "llm-profiles.json"


def raw(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def seeded(path: Path, **more) -> str:
    """最初の1件（default）を作り、足した1件の id を返す。"""
    lp.create_first(path)
    return lp.add_profile(path, name="二つ目", api_format="chat-completions", model="m-2", **more).id


# --- 最初の保存 ---


def test_the_first_save_creates_default_named_kizon_and_makes_it_active(path: Path):
    assert not path.exists()
    profiles = lp.create_first(path)
    assert profiles.active == "default" and [p.id for p in profiles.profiles] == ["default"]
    assert profiles.profiles[0].name == "既定" and profiles.profiles[0].api_format == "chat-completions"
    assert raw(path)["profiles"][0] == {"id": "default", "name": "既定", "api_format": "chat-completions", "model": "", "base_url": None}


def test_the_first_save_refuses_when_the_file_already_exists(path: Path):
    lp.create_first(path)
    with pytest.raises(LlmProfilesError):
        lp.create_first(path)


def test_ensure_saved_reads_the_file_or_makes_the_first_one(path: Path):
    assert not path.exists()
    assert lp.ensure_saved(path).profiles[0].id == "default" and path.exists()
    before = path.read_bytes()
    assert lp.ensure_saved(path).profiles[0].id == "default" and path.read_bytes() == before


def test_reading_alone_never_creates_the_file(path: Path):
    assert load_profiles(path) is None
    assert not path.exists() and not path.parent.exists()


# --- 作る・直す・複製・消す・使用中 ---


def test_add_makes_a_uuid4_hex_id_and_keeps_the_others(path: Path):
    other = seeded(path)
    assert UUID_HEX.fullmatch(other) and other != "default"
    assert [p.id for p in load_profiles(path).profiles] == ["default", other]
    assert load_profiles(path).active == "default"  # 足しても使用中は変わらない


def test_update_changes_only_the_given_fields_and_keeps_the_id(path: Path):
    other = seeded(path)
    updated = lp.update_profile(path, other, name="名前を変えた", model="m-3", base_url="https://example.invalid/v1")
    assert updated.id == other and updated.name == "名前を変えた" and updated.model == "m-3"
    assert load_profiles(path).get(other).base_url == "https://example.invalid/v1"
    assert load_profiles(path).get("default").name == "既定"


def test_update_an_empty_model_is_written_as_an_empty_string_and_read_as_unset(path: Path):
    other = seeded(path)
    lp.update_profile(path, other, model=None)
    assert raw(path)["profiles"][1]["model"] == "" and load_profiles(path).get(other).model is None


def test_duplicate_copies_the_fields_but_not_env_suffix_and_gets_a_new_id(path: Path):
    other = seeded(path, base_url="https://example.invalid/v1")
    data = raw(path)
    data["profiles"][1]["env_suffix"] = "LAB"
    data["profiles"][1]["future_field"] = {"keep": 1}
    path.write_text(json.dumps(data), encoding="utf-8")
    copy = lp.duplicate_profile(path, other, name="二つ目 のコピー")
    assert copy.id != other and UUID_HEX.fullmatch(copy.id) and copy.name == "二つ目 のコピー"
    item = raw(path)["profiles"][2]
    assert item["model"] == "m-2" and item["base_url"] == "https://example.invalid/v1"
    assert "env_suffix" not in item and item["future_field"] == {"keep": 1}


def test_set_active_changes_only_active(path: Path):
    other = seeded(path)
    before = raw(path)["profiles"]
    lp.set_active(path, other)
    assert raw(path)["active"] == other and raw(path)["profiles"] == before


def test_delete_removes_the_profile_but_refuses_the_active_one_and_the_last_one(path: Path):
    other = seeded(path)
    with pytest.raises(LlmProfilesError):
        lp.delete_profile(path, "default")  # 使用中
    lp.delete_profile(path, other)
    assert [p.id for p in load_profiles(path).profiles] == ["default"]
    with pytest.raises(LlmProfilesError):
        lp.delete_profile(path, "default")  # 最後の1件


def test_a_write_on_a_missing_profile_or_a_missing_file_is_refused(path: Path):
    with pytest.raises(LlmProfilesError):
        lp.add_profile(path, name="x", api_format="chat-completions")  # ファイルが無い（最初の保存を先にする）
    seeded(path)
    for call in (
        lambda: lp.update_profile(path, "f" * 32, name="x"),
        lambda: lp.duplicate_profile(path, "f" * 32, name="x"),
        lambda: lp.set_active(path, "f" * 32),
        lambda: lp.delete_profile(path, "f" * 32),
    ):
        with pytest.raises(LlmProfilesError):
            call()


# --- 書き方 ---


def test_the_file_is_utf8_lf_indent_2_with_a_trailing_newline(path: Path):
    lp.create_first(path)
    lp.add_profile(path, name="日本語の名前", api_format="chat-completions")
    data = path.read_bytes()
    assert b"\r" not in data and data.endswith(b"\n")
    text = data.decode("utf-8")
    assert "日本語の名前" in text  # ASCII に逃がさない
    assert text == json.dumps(json.loads(text), ensure_ascii=False, indent=2) + "\n"


def test_default_valued_fields_are_not_written_and_non_default_ones_are(path: Path):
    other = seeded(path)
    item = raw(path)["profiles"][1]
    assert set(item) == {"id", "name", "api_format", "model", "base_url"}  # auth_header・送り方・cli_path・timeout などは既定なので書かない
    lp.update_profile(
        path,
        other,
        auth_header="api-key",
        wire=WireSetting(
            max_output_tokens=500, max_tokens_name="max_tokens", thinking="on",
            thinking_param=ThinkingParamSetting("thinking", {"type": "enabled"}, {"type": "disabled"}), query=(("api-version", "2024-10-21"),),
        ),
        timeout_seconds=90,
    )
    item = raw(path)["profiles"][1]
    assert item["auth_header"] == "api-key" and item["max_output_tokens"] == 500 and item["wire_names"] == {"max_output_tokens": "max_tokens"}
    assert item["thinking"] == "on" and item["thinking_param"]["on"] == {"type": "enabled"} and item["query"] == {"api-version": "2024-10-21"}
    assert item["timeout_seconds"] == 90
    # 既定に戻せば、また書かない
    lp.update_profile(path, other, auth_header="bearer", wire=WireSetting(), timeout_seconds=None)
    assert set(raw(path)["profiles"][1]) == {"id", "name", "api_format", "model", "base_url"}


def test_custom_and_cli_fields_round_trip(path: Path):
    other = seeded(path)
    custom = CustomSetting("https://example.invalid/ask", "bearer", (("x-lab", "1"),), {"model": "{{model}}", "input": "{{prompt}}"}, "result.text")
    lp.update_profile(path, other, api_format="custom-http-json", custom=custom)
    read = load_profiles(path).get(other)
    assert read.custom == custom
    lp.update_profile(path, other, api_format="claude-code-cli", cli_path="/opt/fake/claude", timeout_seconds=30, cli_effort="high")
    read = load_profiles(path).get(other)
    assert read.cli_path == "/opt/fake/claude" and read.timeout_seconds == 30 and read.cli_effort == "high"
    assert read.custom == custom  # 形式を変えても custom は残す（使わないだけ）


def test_unknown_fields_and_env_suffix_stay_when_the_profile_is_saved(path: Path):
    other = seeded(path)
    data = raw(path)
    data["note_from_a_future_version"] = {"a": [1, 2]}
    data["profiles"][1]["env_suffix"] = "LAB_KEY"
    data["profiles"][1]["unknown_inside"] = "keep-me"
    path.write_text(json.dumps(data), encoding="utf-8")
    lp.update_profile(path, other, name="書き換えた", model="m-9")
    lp.add_profile(path, name="三つ目", api_format="chat-completions")
    lp.set_active(path, other)
    after = raw(path)
    assert after["note_from_a_future_version"] == {"a": [1, 2]}
    assert after["profiles"][1]["env_suffix"] == "LAB_KEY" and after["profiles"][1]["unknown_inside"] == "keep-me"
    assert after["profiles"][1]["name"] == "書き換えた"
    assert load_profiles(path).get(other).env_suffix == "LAB_KEY"  # 保存しても残る（画面には出さない）


def test_every_write_reads_the_file_again_first(path: Path):
    other = seeded(path)
    data = raw(path)
    data["profiles"].append({"id": "a" * 32, "name": "外で足した", "api_format": "chat-completions", "model": "", "base_url": None})
    path.write_text(json.dumps(data), encoding="utf-8")  # 画面の外（手）で足された
    lp.update_profile(path, other, model="m-4")
    assert [p.name for p in load_profiles(path).profiles] == ["既定", "二つ目", "外で足した"]


def test_the_write_goes_through_a_temp_file_in_the_same_folder_and_a_failure_keeps_the_old_file(path: Path, monkeypatch):
    other = seeded(path)
    before = path.read_bytes()
    seen: list[tuple[str, str]] = []
    real_replace = os.replace

    def fail_replace(src, dst):
        seen.append((str(src), str(dst)))
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", fail_replace)
    with pytest.raises(LlmProfilesError) as info:
        lp.update_profile(path, other, name="書けない")
    assert seen and Path(seen[0][0]).parent == path.parent and Path(seen[0][1]) == path  # 同じフォルダの一時ファイルから置き換える
    assert path.read_bytes() == before  # 元のファイルは残る
    assert [p.name for p in path.parent.iterdir() if p.name not in (path.name, f".{path.name}.lock")] == []  # 一時ファイルは残さない（排他のロックファイルだけが増える）
    assert "書けません" in str(info.value)
    monkeypatch.setattr(os, "replace", real_replace)
    lp.update_profile(path, other, name="書ける")
    assert load_profiles(path).get(other).name == "書ける"


def test_the_write_syncs_the_temp_file_before_replacing(path: Path, monkeypatch):
    other = seeded(path)
    order: list[str] = []
    real_fsync, real_replace = os.fsync, os.replace
    monkeypatch.setattr(os, "fsync", lambda fd: (order.append("fsync"), real_fsync(fd))[1])
    monkeypatch.setattr(os, "replace", lambda a, b: (order.append("replace"), real_replace(a, b))[1])
    lp.update_profile(path, other, name="順番")
    assert order == ["fsync", "replace"]


# --- 確かめ ---


def test_a_name_must_exist_and_must_not_repeat_case_insensitively(path: Path):
    other = seeded(path)
    with pytest.raises(LlmProfilesError):
        lp.add_profile(path, name="   ", api_format="chat-completions")
    with pytest.raises(LlmProfilesError):
        lp.add_profile(path, name="  既定  ", api_format="chat-completions")  # 前後の空白を落として重なる
    lp.update_profile(path, "default", name="Same-Name")
    with pytest.raises(LlmProfilesError):
        lp.update_profile(path, other, name="same-name")  # 大文字小文字を無視して重なる
    with pytest.raises(LlmProfilesError):
        lp.duplicate_profile(path, other, name="SAME-NAME")
    lp.update_profile(path, "default", name="  前後の空白  ")
    assert load_profiles(path).get("default").name == "前後の空白"  # 前後の空白は落として書く


@pytest.mark.parametrize("field", ["max_output_tokens", "timeout_seconds"])
@pytest.mark.parametrize("value", [0, -1])
def test_limits_must_be_positive_integers(path: Path, field: str, value: int):
    other = seeded(path)
    wire = WireSetting(max_output_tokens=value) if field == "max_output_tokens" else WireSetting()
    kwargs = {"wire": wire} if field == "max_output_tokens" else {"timeout_seconds": value}
    before = path.read_bytes()
    with pytest.raises(LlmProfilesError):
        lp.update_profile(path, other, **kwargs)
    assert path.read_bytes() == before


@pytest.mark.parametrize("url", ["https://example.invalid/v1?x=1", "https://example.invalid/v1#frag", "https://user:pw@example.invalid/v1"])
def test_a_base_url_with_query_fragment_or_user_info_is_refused(path: Path, url: str):
    other = seeded(path)
    before = path.read_bytes()
    with pytest.raises(LlmProfilesError):
        lp.update_profile(path, other, base_url=url)
    with pytest.raises(LlmProfilesError):
        lp.add_profile(path, name="別の名前", api_format="chat-completions", base_url=url)
    assert path.read_bytes() == before


def test_error_messages_carry_the_place_and_field_but_never_the_value(path: Path):
    other = seeded(path)
    for call in (
        lambda: lp.update_profile(path, other, base_url=f"https://{MARKER}:{MARKER}@example.invalid/v1?k={MARKER}"),
        lambda: lp.update_profile(path, other, name=" "),
        lambda: lp.update_profile(path, other, wire=WireSetting(max_output_tokens=-5), model=MARKER),
        lambda: lp.add_profile(path, name=MARKER, api_format="not-a-format"),
        lambda: lp.add_profile(path, name="既定", api_format="chat-completions", model=MARKER),
    ):
        with pytest.raises(LlmProfilesError) as info:
            call()
        assert MARKER not in str(info.value)
    with pytest.raises(LlmProfilesError) as info:
        lp.update_profile(path, other, base_url="https://example.invalid/v1?x=1")
    assert "base_url" in str(info.value) and "profiles[1]" in str(info.value)  # 場所と欄の名前


def test_a_broken_existing_file_is_not_overwritten_by_a_write(path: Path):
    path.parent.mkdir(parents=True)
    path.write_text("{ this is not json " + MARKER, encoding="utf-8")
    before = path.read_bytes()
    for call in (lambda: lp.add_profile(path, name="x", api_format="chat-completions"), lambda: lp.ensure_saved(path)):
        with pytest.raises(LlmProfilesError) as info:
            call()
        assert MARKER not in str(info.value)
    assert path.read_bytes() == before


# --- 形式ごとの既定の接続先 ---


def test_the_default_base_urls_match_the_connection_parts():
    assert lp.default_base_url("chat-completions") == openai_client.DEFAULT_BASE_URL
    assert lp.default_base_url("responses") == openai_client.DEFAULT_BASE_URL
    assert lp.default_base_url("anthropic-messages") == DEFAULT_ANTHROPIC_BASE_URL
    assert lp.default_base_url("custom-http-json") is None and lp.default_base_url("codex-cli") is None


# --- 覚え方のモード（②③）にかかわらず、手元の llm-profiles.json に書く（決定者の回答 2026-11-21） ---


def test_the_profiles_are_written_to_the_local_file_in_every_storage_mode(tmp_path: Path):
    from commandpilot.gui.llm_settings import LlmSettings
    from commandpilot.settings.paths import Locations

    for mode in ("persistent", "file", "memory"):
        root = tmp_path / mode
        locations = Locations(root / "settings", root / "settings" / "config.toml", root / "data")
        settings = LlmSettings(locations, storage_mode=lambda mode=mode: mode)
        view = settings.view()
        assert (not (root / "settings").exists()) and view["profiles_saved"] is False  # 開いただけでは作らない
        assert bool(view["storage_note"]) is (mode != "persistent")  # ②③のときだけ、1行の知らせ
        done = settings.add("default", {"name": "既定", "api_format": "chat-completions", "model": "", "base_url": "", "wire": {}}, "openai")
        assert done["ok"] and (root / "settings" / "llm-profiles.json").is_file()
        assert [row["name"] for row in settings.view()["profiles"]] == ["既定", "OpenAI"]
        # ほかの置き場（機器一覧など）には触れない。足したプロファイルには、キーが無いことを秘密でない控えに書く（REQ-69。控えと排他のファイルだけが増える。プロファイルの排他のファイルも）
        assert sorted(item.name for item in (root / "settings").iterdir()) == [".llm-profiles.json.lock", ".secret-index.lock", "llm-profiles.json", "secret-index.json"]
