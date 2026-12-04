"""上限・単価の設定（settings/llm-usage.toml）、数えるファイル（data/llm-usage.json）、作業記録の最小の口（REQ-04）。"""

from __future__ import annotations

import errno
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

from commandpilot.llm.gateway import reasons
from commandpilot.llm.gateway.usage import USAGE_FILE_NAME, UsageFileError, UsageStore, month_key, usage_file_path
from commandpilot.settings.llm_usage import (
    LlmUsageError,
    LlmUsageSettings,
    Limits,
    Price,
    load_llm_usage,
    parse_llm_usage,
    usage_settings_path,
)
from commandpilot.settings.paths import resolve_locations
from commandpilot.tasks import record
from commandpilot.tasks.record import TaskRecord, TaskRecordError, is_task_id, new_task_id, task_log_path

ROOT = Path(__file__).resolve().parent.parent

# --- 設定 ---


def test_defaults_are_the_adr_values_and_there_are_no_prices():
    settings = LlmUsageSettings()
    # REQ-62：1分・1時間・1日の回数は既定では持たない（書いたときだけ効く）。1作業は 100 回。月の円は「費用」で縛るときの既定
    assert settings.limits == Limits(per_minute=None, per_hour=None, per_day=None, per_task=100, monthly_yen=3000)
    assert dict(settings.prices) == {}
    assert settings.price_of("m") is None and settings.price_of(None) is None


def test_a_missing_file_gives_the_defaults(tmp_path: Path):
    assert load_llm_usage(tmp_path / "llm-usage.toml") == LlmUsageSettings()


def test_the_file_is_in_the_settings_folder(tmp_path: Path):
    locations = resolve_locations(environ={"COMMANDPILOT_DATA": str(tmp_path)})
    assert usage_settings_path(locations) == tmp_path / "llm-usage.toml"
    assert usage_file_path(locations.data_dir) == tmp_path / "data" / "llm-usage.json" == tmp_path / "data" / USAGE_FILE_NAME


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "llm-usage.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_limits_and_prices_can_be_changed(tmp_path: Path):
    path = write(
        tmp_path,
        'schema_version = "1"\n[limits]\nper_minute = 2\nper_hour = 3\nper_day = 4\nper_task = 5\nmonthly_yen = 12.5\n'
        '[prices."model-a"]\ninput_yen_per_million = 100\noutput_yen_per_million = 400.5\n'
        '[prices."model.b"]\ninput_yen_per_million = 0\noutput_yen_per_million = 0\n',
    )
    settings = load_llm_usage(path)
    assert settings.limits == Limits(2, 3, 4, 5, 12.5)
    assert settings.price_of("model-a") == Price(100.0, 400.5)
    assert settings.price_of("model.b") == Price(0.0, 0.0)  # 0 を書けば使える


def test_cost_is_computed_per_million_tokens_with_input_and_output_separately():
    price = Price(input_yen_per_million=100, output_yen_per_million=400)
    assert price.cost_yen(1_000_000, 0) == 100 and price.cost_yen(0, 1_000_000) == 400
    assert price.cost_yen(2_000, 500) == pytest.approx(0.4)


@pytest.mark.parametrize(
    ("text", "location"),
    [
        ('schema_version = "1"\nunknown = 1\n', "unknown"),
        ('schema_version = "1"\n[limits]\nper_second = 1\n', "limits.per_second"),
        ('schema_version = "1"\n[limits]\nper_minute = "5"\n', "limits.per_minute"),
        ('schema_version = "1"\n[limits]\nper_minute = 0\n', "limits.per_minute"),
        ('schema_version = "1"\n[limits]\nper_hour = true\n', "limits.per_hour"),
        ('schema_version = "1"\n[limits]\nper_day = 1.5\n', "limits.per_day"),
        ('schema_version = "1"\n[limits]\nmonthly_yen = -1\n', "limits.monthly_yen"),
        ('schema_version = "1"\n[limits]\nmonthly_yen = "3000"\n', "limits.monthly_yen"),
        ('schema_version = "1"\n[limits]\nmonthly_yen = nan\n', "limits.monthly_yen"),
        ('schema_version = "1"\n[prices.m]\ninput_yen_per_million = 1\n', "prices.m.output_yen_per_million"),
        ('schema_version = "1"\n[prices.m]\ninput_yen_per_million = -1\noutput_yen_per_million = 1\n', "prices.m.input_yen_per_million"),
        ('schema_version = "1"\n[prices.m]\ninput_yen_per_million = 1\noutput_yen_per_million = 1\nunit = "usd"\n', "prices.m.unit"),
        ('schema_version = "1"\nprices = 3\n', "prices"),
        ('schema_version = "2"\n', "schema_version"),
        ("schema_version = 1\n", "schema_version"),
        ("[limits]\nper_minute = 3\n", "schema_version"),
    ],
)
def test_wrong_files_are_errors_with_the_place(tmp_path: Path, text: str, location: str):
    path = write(tmp_path, text)
    with pytest.raises(LlmUsageError) as info:
        load_llm_usage(path)
    assert info.value.location == location
    assert str(path) in str(info.value) and f"[{location}]" in str(info.value)


def test_a_broken_toml_is_an_error_without_the_content(tmp_path: Path):
    path = write(tmp_path, 'schema_version = "1"\nsecret = [oops KEY-12345\n')
    with pytest.raises(LlmUsageError) as info:
        load_llm_usage(path)
    assert "KEY-12345" not in str(info.value) and "TOML" in str(info.value)


def test_parse_accepts_an_empty_limits_table():
    assert parse_llm_usage({"schema_version": "1", "limits": {}}) == LlmUsageSettings()


# --- 数えるファイル ---


class Clock:
    def __init__(self, start: float = 1_800_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now


def test_reserve_counts_one_and_the_file_is_created_in_the_data_folder(tmp_path: Path):
    clock = Clock()
    store = UsageStore(tmp_path / "data" / "llm-usage.json", clock=clock)
    assert store.reserve(Limits(), check_money=False) is None
    data = json.loads((tmp_path / "data" / "llm-usage.json").read_text(encoding="utf-8"))
    assert data["schema_version"] == 1 and data["calls"] == [clock.now]
    assert data["months"][month_key(clock.now)]["calls"] == 1


def test_per_minute_hour_day_limits_use_the_window_looking_back_from_now(tmp_path: Path):
    clock = Clock()
    store = UsageStore(tmp_path / "u.json", clock=clock)
    limits = Limits(per_minute=5, per_hour=30, per_day=200, per_task=30, monthly_yen=3000)
    for _ in range(5):
        assert store.reserve(limits, check_money=False) is None
    hit = store.reserve(limits, check_money=False)
    assert (hit.limit, hit.value, hit.current) == (reasons.LIMIT_PER_MINUTE, 5, 5)
    clock.now += 59
    assert store.reserve(limits, check_money=False).limit == reasons.LIMIT_PER_MINUTE  # まだ 59 秒
    clock.now += 1  # 60 秒たった
    assert store.reserve(limits, check_money=False) is None  # また送れる


def test_a_refused_call_is_not_counted(tmp_path: Path):
    clock = Clock()
    store = UsageStore(tmp_path / "u.json", clock=clock)
    limits = Limits(per_minute=1)
    assert store.reserve(limits, check_money=False) is None
    for _ in range(3):
        assert store.reserve(limits, check_money=False) is not None
    assert len(json.loads((tmp_path / "u.json").read_text())["calls"]) == 1


def test_the_hour_and_day_limits(tmp_path: Path):
    clock = Clock()
    store = UsageStore(tmp_path / "u.json", clock=clock)
    limits = Limits(per_minute=100, per_hour=3, per_day=5)
    for _ in range(3):
        assert store.reserve(limits, check_money=False) is None
        clock.now += 61
    hit = store.reserve(limits, check_money=False)
    assert (hit.limit, hit.value, hit.current) == (reasons.LIMIT_PER_HOUR, 3, 3)
    clock.now += 3600  # 1時間後：1時間の枠は空く
    assert store.reserve(limits, check_money=False) is None
    clock.now += 61
    assert store.reserve(limits, check_money=False) is None  # 1日の枠：5 回目
    clock.now += 3601
    hit = store.reserve(limits, check_money=False)
    assert (hit.limit, hit.value, hit.current) == (reasons.LIMIT_PER_DAY, 5, 5)
    clock.now += 86_400
    assert store.reserve(limits, check_money=False) is None


def test_old_calls_are_dropped_from_the_file(tmp_path: Path):
    clock = Clock()
    store = UsageStore(tmp_path / "u.json", clock=clock)
    store.reserve(Limits(), check_money=False)
    clock.now += 90_000
    store.reserve(Limits(), check_money=False)
    assert json.loads((tmp_path / "u.json").read_text())["calls"] == [clock.now]


def test_monthly_money_limit_is_checked_only_when_asked(tmp_path: Path):
    clock = Clock()
    store = UsageStore(tmp_path / "u.json", clock=clock)
    limits = Limits(per_minute=100, monthly_yen=100)
    store.reserve(limits, check_money=True)
    store.add_usage(10, 20, 100.0)
    hit = store.reserve(limits, check_money=True)
    assert (hit.limit, hit.value, hit.current) == (reasons.LIMIT_MONTHLY_YEN, 100, 100.0)
    assert store.reserve(limits, check_money=False) is None  # 回数だけ数える形式は金額を見ない


def test_month_totals_and_unknown_usage(tmp_path: Path):
    clock = Clock()
    store = UsageStore(tmp_path / "u.json", clock=clock)
    assert store.month_totals().calls == 0 and not (tmp_path / "u.json").exists()  # 読むだけではファイルを作らない
    for _ in range(3):
        store.reserve(Limits(), check_money=True)
    store.add_usage(1000, 500, 1.5)
    store.add_usage(10, 5, 0.25)
    store.add_usage(None, None, None)  # 使用量を返さなかった：合計に足さない
    totals = store.month_totals()
    assert (totals.calls, totals.input_tokens, totals.output_tokens, totals.cost_yen, totals.unknown_usage_calls) == (
        3,
        1010,
        505,
        1.75,
        1,
    )
    assert store.month_totals("1999-01").calls == 0


def test_a_new_month_starts_from_zero(tmp_path: Path):
    clock = Clock(datetime(2026, 11, 30, 12, 0).timestamp())
    store = UsageStore(tmp_path / "u.json", clock=clock)
    store.reserve(Limits(per_day=1000, per_hour=1000, per_minute=1000), check_money=True)
    store.add_usage(1, 1, 3000.0)
    clock.now = datetime(2026, 12, 2, 12, 0).timestamp()
    assert store.reserve(Limits(per_day=1000, per_hour=1000, per_minute=1000), check_money=True) is None
    assert store.month_totals("2026-11").cost_yen == 3000.0 and store.month_totals("2026-12").calls == 1


@pytest.mark.parametrize(
    "content",
    [
        "{ not json",
        "[]",
        '{"schema_version": 2, "calls": [], "months": {}}',
        '{"schema_version": 1, "calls": "x", "months": {}}',
        '{"schema_version": 1, "calls": ["a"], "months": {}}',
        '{"schema_version": 1, "calls": [], "months": {"2026-11": {"calls": -1}}}',
        '{"schema_version": 1, "calls": [], "months": []}',
    ],
)
def test_a_broken_file_is_reported_with_the_place_and_is_not_rebuilt(tmp_path: Path, content: str):
    path = tmp_path / "u.json"
    path.write_text(content, encoding="utf-8")
    store = UsageStore(path, clock=Clock())
    with pytest.raises(UsageFileError) as info:
        store.reserve(Limits(), check_money=True)
    assert info.value.path == path and str(path) in str(info.value)
    assert path.read_text(encoding="utf-8") == content  # 作り直さない


_WORKER = (
    "import sys, time\n"
    "from pathlib import Path\n"
    "from commandpilot.llm.gateway.usage import UsageStore\n"
    "from commandpilot.settings.llm_usage import Limits\n"
    "store = UsageStore(Path(sys.argv[1]), clock=lambda: 1_800_000_000.0)\n"
    "limits = Limits(per_minute=10_000, per_hour=10_000, per_day=10_000)\n"
    "for _ in range(int(sys.argv[2])):\n"
    "    assert store.reserve(limits, check_money=False) is None\n"
    "    store.add_usage(1, 1, 0.5)\n"
)


def test_two_processes_counting_at_once_lose_no_count(tmp_path: Path):
    path = tmp_path / "data" / "llm-usage.json"
    per_process = 25
    worker = f"import sys\nsys.path.insert(0, {str(ROOT / 'src')!r})\n{_WORKER}"
    procs = [subprocess.Popen([sys.executable, "-c", worker, str(path), str(per_process)], cwd=tmp_path) for _ in range(3)]
    for proc in procs:
        assert proc.wait(timeout=60) == 0
    data = json.loads(path.read_text(encoding="utf-8"))
    assert len(data["calls"]) == 3 * per_process
    entry = data["months"][month_key(1_800_000_000.0)]
    assert entry["calls"] == 3 * per_process and entry["input_tokens"] == 3 * per_process
    assert entry["cost_yen"] == pytest.approx(0.5 * 3 * per_process)


# --- 作業記録 ---


def test_task_id_has_the_shape_t_datetime_and_four_characters():
    task_id = new_task_id(datetime(2026, 11, 15, 9, 30, 12), token=lambda: "a1b2")
    assert task_id == "T20261115-093012-a1b2" and is_task_id(task_id)
    assert is_task_id(new_task_id())
    assert len({new_task_id() for _ in range(50)}) > 40  # 乱数


@pytest.mark.parametrize(
    "bad",
    ["", "../x", "T20261115-093012-a1b", "T20261115-093012-A1B2", "t20261115-093012-a1b2", "T20261115-093012-a1b2/../x", "T20261115-093012-a1b2.jsonl", None, 5],
)
def test_a_task_id_with_a_wrong_shape_is_refused(tmp_path: Path, bad):
    assert not is_task_id(bad)
    with pytest.raises(TaskRecordError):
        TaskRecord(tmp_path, bad)  # type: ignore[arg-type]
    with pytest.raises(TaskRecordError):
        task_log_path(tmp_path, bad)  # type: ignore[arg-type]


def test_a_bad_random_part_is_refused():
    with pytest.raises(TaskRecordError):
        new_task_id(datetime(2026, 1, 1), token=lambda: "../..")


def test_records_are_appended_one_line_each_under_data_tasks(tmp_path: Path):
    clock = Clock(1_800_000_000.0)
    log = TaskRecord(tmp_path, "T20261115-093012-a1b2", clock=clock)
    assert log.read() == [] and not log.path.exists()
    first = log.append("part_called", {"call_index": 1, "prompt": "日本語"})
    clock.now += 5
    log.append("part_answered", {"call_index": 1})
    assert log.path == tmp_path / "tasks" / "T20261115-093012-a1b2.jsonl"
    lines = log.path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2 and "日本語" in lines[0]  # 日本語はそのまま書く
    rows = log.read()
    assert [r["seq"] for r in rows] == [1, 2] and [r["type"] for r in rows] == ["part_called", "part_answered"]
    assert rows[0] == first and rows[0]["at"] < rows[1]["at"] and datetime.fromisoformat(rows[0]["at"]).tzinfo


def test_the_log_is_append_only(tmp_path: Path):
    log = TaskRecord(tmp_path, "T20261115-093012-a1b2")
    log.append("a", {"x": 1})
    before = log.path.read_bytes()
    log.append("b", {"y": 2})
    assert log.path.read_bytes().startswith(before)
    again = TaskRecord(tmp_path, "T20261115-093012-a1b2")  # 開き直しても続きから
    assert again.append("c", {})["seq"] == 3


def test_reserved_field_names_and_empty_kinds_are_refused(tmp_path: Path):
    log = TaskRecord(tmp_path, "T20261115-093012-a1b2")
    for fields in ({"seq": 1}, {"at": "x"}, {"type": "x"}):
        with pytest.raises(TaskRecordError):
            log.append("k", fields)
    with pytest.raises(TaskRecordError):
        log.append("", {})
    assert not log.path.exists()


def test_an_unreadable_line_is_an_error_with_the_place(tmp_path: Path):
    log = TaskRecord(tmp_path, "T20261115-093012-a1b2")
    log.append("a", {})
    with log.path.open("a", encoding="utf-8") as handle:
        handle.write("not json\n")
    with pytest.raises(TaskRecordError) as info:
        log.read()
    assert "2 行目" in str(info.value)


def test_the_tasks_module_does_not_import_llm():
    source = Path(record.__file__).read_text(encoding="utf-8")
    assert "commandpilot.llm" not in source.replace("LLM の関所は", "")


# --- REQ-93 の9：ハードリンクの使えない場所（exFAT・FAT32 など） ---


def _no_link(error: int, winerror: int | None = None):
    def link(*_args, **_kwargs):
        exc = OSError(error, "not supported")
        if winerror is not None:
            exc.winerror = winerror  # type: ignore[attr-defined]
        raise exc

    return link


@pytest.mark.parametrize("error,winerror", [(errno.ENOTSUP, None), (errno.EPERM, None), (errno.EINVAL, 1), (errno.EINVAL, 50)])
def test_the_usage_file_is_made_where_hard_links_do_not_work(tmp_path: Path, monkeypatch, error, winerror):
    monkeypatch.setattr("commandpilot.llm.gateway.usage.os.link", _no_link(error, winerror))
    store = UsageStore(tmp_path / "data" / USAGE_FILE_NAME)
    with store._locked() as handle:
        assert store._read(handle)["calls"] == []
    assert sorted(p.name for p in (tmp_path / "data").iterdir()) == [".llm-usage.lock", USAGE_FILE_NAME]  # 一時ファイルを残さない


def test_other_link_failures_are_still_refused(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("commandpilot.llm.gateway.usage.os.link", _no_link(errno.ENOSPC))
    with pytest.raises(UsageFileError, match="作れません"):
        UsageStore(tmp_path / USAGE_FILE_NAME)._create_if_missing()
    assert list(tmp_path.iterdir()) == []


def test_without_hard_links_the_file_made_first_is_not_overwritten(tmp_path: Path, monkeypatch):
    path = tmp_path / USAGE_FILE_NAME
    first = b'{"schema_version": "1", "calls": [], "months": {"2026-12": {}}}'

    def link(*_args, **_kwargs):
        path.write_bytes(first)  # 「まだ無い」と見た後に、別のプロセスが先に作って書いた
        raise OSError(errno.ENOTSUP, "not supported")

    monkeypatch.setattr("commandpilot.llm.gateway.usage.os.link", link)
    UsageStore(path)._create_if_missing()
    assert path.read_bytes() == first


def test_many_threads_make_one_usage_file_without_hard_links(tmp_path: Path, monkeypatch):
    import threading

    monkeypatch.setattr("commandpilot.llm.gateway.usage.os.link", _no_link(errno.ENOTSUP))
    store = UsageStore(tmp_path / USAGE_FILE_NAME)
    errors: list[BaseException] = []

    def make() -> None:
        try:
            with store._locked() as handle:
                store._read(handle)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=make) for _ in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
