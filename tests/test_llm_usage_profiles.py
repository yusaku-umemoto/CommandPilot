"""llm-usage.toml の新しい表（REQ-62）：[pricing]・[profiles."<id>"] の読み込みと誤りの場所、書き出し。値は架空。

書き出しは自前の短い書き出し（標準ライブラリには TOML を書く機能が無い）。読み直すと同じ中身になる・先頭に注記・人の値が残る・既定を書き足さない。
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from commandpilot.settings.llm_usage import (
    DEFAULT_PER_TASK,
    DEFAULT_YEN_PER_USD,
    WRITTEN_NOTE,
    LlmUsageError,
    LlmUsageSettings,
    Price,
    ProfileLimit,
    load_llm_usage,
    save_price,
    save_profile_fields,
    save_yen_per_usd,
    update_llm_usage,
)

PID = "a" * 32


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "llm-usage.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_the_old_file_without_the_new_tables_is_read_as_before(tmp_path: Path):
    settings = load_llm_usage(write(tmp_path, 'schema_version = "1"\n[limits]\nper_minute = 5\nmonthly_yen = 100\n'))
    assert settings.limits.per_minute == 5 and settings.limits.per_hour is None and settings.limits.per_task == DEFAULT_PER_TASK
    assert settings.yen_per_usd == DEFAULT_YEN_PER_USD and dict(settings.profiles) == {}
    assert settings.profile_limit("default") == ProfileLimit()


def test_the_new_tables_are_read(tmp_path: Path):
    path = write(
        tmp_path,
        'schema_version = "1"\n[pricing]\nyen_per_usd = 160\n'
        f'[profiles."{PID}"]\nlimit_kind = "tokens"\nmonthly_yen = 12.5\nmonthly_tokens = 1000\nmonthly_calls = 7\n'
        'context_tokens = 8192\ntokens_reported = true\nserver_context_tokens = 4096\n'
        '[profiles."default"]\nlimit_kind = "none"\n',
    )
    settings = load_llm_usage(path)
    assert settings.yen_per_usd == 160.0
    assert settings.profile_limit(PID) == ProfileLimit("tokens", 12.5, 1000, 7, 8192, True, 4096)
    assert settings.profile_limit("default").limit_kind == "none"


@pytest.mark.parametrize(
    ("body", "location"),
    [
        ('[profiles."default"]\nlimit_kind = "money"\n', "profiles.default.limit_kind"),
        ('[profiles."default"]\nlimit_kind = 3\n', "profiles.default.limit_kind"),
        ('[profiles."default"]\nmonthly_tokens = 0\n', "profiles.default.monthly_tokens"),
        ('[profiles."default"]\nmonthly_calls = 1.5\n', "profiles.default.monthly_calls"),
        ('[profiles."default"]\ncontext_tokens = "big"\n', "profiles.default.context_tokens"),
        ('[profiles."default"]\nmonthly_yen = -1\n', "profiles.default.monthly_yen"),
        ('[profiles."default"]\ntokens_reported = "yes"\n', "profiles.default.tokens_reported"),
        ('[profiles."default"]\nunknown_item = 1\n', "profiles.default.unknown_item"),
        ('[profiles."not-an-id"]\nlimit_kind = "none"\n', "profiles.not-an-id"),
        ('[pricing]\nyen_per_usd = 0\n', "pricing.yen_per_usd"),
        ('[pricing]\nrate = 1\n', "pricing.rate"),
    ],
)
def test_a_wrong_new_table_is_an_error_with_the_place(tmp_path: Path, body: str, location: str):
    with pytest.raises(LlmUsageError) as raised:
        load_llm_usage(write(tmp_path, f'schema_version = "1"\n{body}'))
    assert raised.value.location == location


def test_the_profile_table_names_must_be_profile_ids(tmp_path: Path):
    for good in ("default", "0123456789abcdef0123456789abcdef"):
        load_llm_usage(write(tmp_path, f'schema_version = "1"\n[profiles."{good}"]\nlimit_kind = "calls"\n'))
    with pytest.raises(LlmUsageError):
        load_llm_usage(write(tmp_path, 'schema_version = "1"\n[profiles."0123456789ABCDEF0123456789ABCDEF"]\nlimit_kind = "calls"\n'))


# --- 書き出し ---


def test_writing_a_profile_makes_a_file_with_the_note_and_reads_back_the_same(tmp_path: Path):
    path = tmp_path / "s" / "llm-usage.toml"
    settings = save_profile_fields(path, PID, {"limit_kind": "calls", "monthly_calls": 50, "tokens_reported": False})
    text = path.read_text(encoding="utf-8")
    assert text.splitlines()[0] == WRITTEN_NOTE and 'schema_version = "1"' in text
    assert load_llm_usage(path) == settings
    assert settings.profile_limit(PID) == ProfileLimit(limit_kind="calls", monthly_calls=50, tokens_reported=False)
    assert tomllib.loads(text)["profiles"][PID] == {"limit_kind": "calls", "monthly_calls": 50, "tokens_reported": False}


def test_the_values_a_person_wrote_stay_and_defaults_are_not_added(tmp_path: Path):
    path = write(
        tmp_path,
        'schema_version = "1"\n# 架空の目印コメントXYZ\n[limits]\nper_minute = 9\nmonthly_yen = 12.5\n'
        '[prices."m-1"]\ninput_yen_per_million = 1\noutput_yen_per_million = 2\n',
    )
    save_profile_fields(path, "default", {"tokens_reported": True})
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    assert data["limits"] == {"per_minute": 9, "monthly_yen": 12.5}  # 人の値は残り、per_task などの既定は書き足さない
    assert data["prices"]["m-1"] == {"input_yen_per_million": 1, "output_yen_per_million": 2}
    assert "pricing" not in data and data["profiles"] == {"default": {"tokens_reported": True}}
    assert "目印コメントXYZ" not in path.read_text(encoding="utf-8")  # コメントは消える（先頭の注記がその旨を言う）
    assert path.read_text(encoding="utf-8").splitlines()[0] == WRITTEN_NOTE


def test_a_none_value_removes_the_item_and_an_empty_table_disappears(tmp_path: Path):
    path = tmp_path / "llm-usage.toml"
    save_profile_fields(path, "default", {"limit_kind": "none", "context_tokens": 100})
    save_profile_fields(path, "default", {"context_tokens": None})
    assert load_llm_usage(path).profile_limit("default") == ProfileLimit(limit_kind="none")
    save_profile_fields(path, "default", {"limit_kind": None})
    assert "profiles" not in tomllib.loads(path.read_text(encoding="utf-8"))


def test_price_and_exchange_rate_writers(tmp_path: Path):
    path = tmp_path / "llm-usage.toml"
    save_price(path, 'モデル "x"\\y', Price(100.0, 400.5))
    save_yen_per_usd(path, 155.5)
    settings = load_llm_usage(path)
    assert settings.price_of('モデル "x"\\y') == Price(100.0, 400.5) and settings.yen_per_usd == 155.5
    save_price(path, 'モデル "x"\\y', None)
    save_yen_per_usd(path, None)
    settings = load_llm_usage(path)
    assert dict(settings.prices) == {} and settings.yen_per_usd == DEFAULT_YEN_PER_USD
    assert "[pricing]" not in path.read_text(encoding="utf-8")


def test_a_wrong_value_is_refused_before_anything_is_written(tmp_path: Path):
    path = write(tmp_path, 'schema_version = "1"\n[limits]\nper_minute = 3\n')
    before = path.read_text(encoding="utf-8")
    with pytest.raises(LlmUsageError):
        save_profile_fields(path, "default", {"limit_kind": "money"})
    with pytest.raises(LlmUsageError):
        save_profile_fields(path, "not-an-id", {"limit_kind": "none"})
    with pytest.raises(LlmUsageError):
        save_profile_fields(path, "default", {"nonsense": 1})
    assert path.read_text(encoding="utf-8") == before
    assert not list(tmp_path.glob(".llm-usage.toml.*.tmp"))


def test_a_file_that_cannot_be_read_is_not_overwritten(tmp_path: Path):
    path = write(tmp_path, "this is = = not toml")
    with pytest.raises(LlmUsageError):
        save_profile_fields(path, "default", {"limit_kind": "none"})
    assert path.read_text(encoding="utf-8") == "this is = = not toml"
    path.write_text('schema_version = "1"\n[limits]\nbogus = 1\n', encoding="utf-8")
    with pytest.raises(LlmUsageError):  # 知らない項目があるファイルも上書きしない（直せない形を消さない）
        save_profile_fields(path, "default", {"limit_kind": "none"})
    assert "bogus" in path.read_text(encoding="utf-8")


def test_strings_with_quotes_are_written_safely(tmp_path: Path):
    path = tmp_path / "llm-usage.toml"
    model = 'a"b\\c\nd'
    update_llm_usage(path, lambda data: data.setdefault("prices", {}).update({model: {"input_yen_per_million": 1, "output_yen_per_million": 2}}))
    assert model in load_llm_usage(path).prices


def test_writes_are_taken_in_turn_with_a_lock_file_next_to_the_file(tmp_path: Path):
    path = tmp_path / "llm-usage.toml"
    save_profile_fields(path, "default", {"limit_kind": "calls"})
    assert (tmp_path / "llm-usage.toml.lock").exists()
    assert LlmUsageSettings().limits.per_task == DEFAULT_PER_TASK
