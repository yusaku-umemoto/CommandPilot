"""設定の窓の「AI 接続テスト」（gui/bridge.py の ``llm_check``。中身は gui/llm_settings.py と llm/check.py。REQ-57 A-4）。画面は開かない。値は架空。偽の接続（127.0.0.1 へも出ない）。

見る：確認なしでは送らない・「送らない」で送らない／確認に出す中身（接続先・モデル・送る文・キーの読み元・料金・1回だけ）／確認の後に中身が変わったら聞き直す／
1回だけ送る（再試行 0）／結果の種類ごとの文／作業記録を書かない／PC 全体の回数に数える／保存していない変更では断る／キーの値が出ない。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from commandpilot.gui.ai_pane import AiHooks
from commandpilot.llm import check as llm_check
from commandpilot.llm.clients import LLMClientUnavailable, LLMConnectionError, LLMResponseError
from commandpilot.llm.clients.reply import Reply
from commandpilot.llm.gateway import CONNECTION_CHECK_PROMPT
from commandpilot.llm.gateway.usage import UsageStore, usage_file_path
from commandpilot.settings import llm_profiles as lp
from commandpilot.settings.paths import Locations
from tests.gui.helpers import Rig

KEY = "sk-TEST-KEY-0123456789-WXYZ"
NOW = datetime(2026, 11, 21, 9, 5)
ANSWER_ONCE = "OK"


class CheckClient:
    """llm check の入口が呼ぶ偽の接続（ask_typed を型なしで）。送られた文と回数を残す。error があれば、その例外を出す。"""

    model_name = "fake-model"

    def __init__(self, answer: str = ANSWER_ONCE, error: Exception | None = None, *, tokens: bool = True) -> None:
        self.answer = answer
        self.error = error
        self.input_tokens = 7 if tokens else None
        self.output_tokens = 1 if tokens else None
        self.prompts: list[str] = []

    def ask(self, prompt: str) -> str:
        raise AssertionError("接続テストは ask を使わない（ask_typed を型なしで使う。REQ-62）")

    def ask_typed(self, prompt, shape=None):  # noqa: ANN001
        assert shape is None, "接続テストは型を渡さない"
        self.prompts.append(prompt)
        if self.error is not None:
            raise self.error
        return Reply(self.answer, self.input_tokens, self.output_tokens, "stop", None)


class Vault:
    def __init__(self, store=None) -> None:
        self.store = dict(store or {})

    def get_password(self, service, username):
        return self.store.get((service, username))


class Rigging:
    def __init__(
        self, tmp_path: Path, *, key: bool = True, threaded: bool = False, wide_limits: bool = True, per_minute: int | None = None
    ) -> None:
        self.root = tmp_path / "settings"
        self.data = tmp_path / "data"
        locations = Locations(self.root, self.root / "config.toml", self.data)
        if wide_limits:  # 回数の上限（既定は1分に5回）に来ないようにする。上限の確かめは別のテスト
            self.root.mkdir(parents=True)
            (self.root / "llm-usage.toml").write_text(
                'schema_version = "1"\n[limits]\nper_minute = 1000\nper_hour = 1000\nper_day = 1000\n', encoding="utf-8")
        if per_minute is not None:  # PC 全体の1分の回数は、書いたときだけ効く（既定は無し。REQ-62）
            self.root.mkdir(parents=True, exist_ok=True)
            (self.root / "llm-usage.toml").write_text(
                f'schema_version = "1"\n[limits]\nper_minute = {per_minute}\n', encoding="utf-8")
        self.vault = Vault({("CommandPilot/LLM/default/APIKey", "api_key"): KEY} if key else {})
        self.client = CheckClient()
        self.built: list[str] = []
        hooks = AiHooks(key_loader=lambda: self.vault, client_factory=self._factory, environ={}, start_thread=threaded)
        self.rig = Rig(tmp_path, locations=locations, config_file=locations.config_file, ai_hooks=hooks)
        self.api = self.rig.api
        self.api._llm._now = lambda: NOW
        # 保存した1件（OpenAI 互換・モデル入り）
        saved = self.api.llm_profile_save("default", {"name": "既定", "api_format": "chat-completions", "model": "gpt-test", "base_url": "", "wire": {}})
        assert saved["ok"] and saved["message_ok"]

    def _factory(self, profile, wire, custom, api_key, environ):  # noqa: ANN001
        self.built.append(profile.id)
        return self.client

    def typed(self, **more) -> dict:
        editor = self.api.llm_profiles_view("default")["view"]["editor"]
        base = {"name": editor["name"], "api_format": editor["api_format"], "model": editor["model"], "base_url": editor["base_url"], "wire": editor["wire"]}
        base.update(more)
        return base

    def save(self, **more) -> dict:
        """画面の「保存」。つなぐ先が変わるときの3択は「書き換える」で答える。"""
        typed = self.typed(**more)
        result = self.api.llm_profile_save("default", typed)
        if "confirm" in result:
            result = self.api.llm_profile_answer(result["confirm"]["token"], "overwrite", typed)
        assert result["ok"] and result["message_ok"], result
        return result

    def start(self) -> dict:
        return self.api.llm_check("default", self.typed())

    def send(self) -> dict:
        asked = self.start()
        return self.api.llm_profile_answer(asked["confirm"]["token"], "send")

    def close(self) -> None:
        self.rig.close()


@pytest.fixture
def rig(tmp_path: Path):
    made = Rigging(tmp_path)
    yield made
    made.close()


def test_nothing_is_sent_before_the_answer_and_the_question_comes_first(rig: Rigging):
    asked = rig.start()
    confirm = asked["confirm"]
    assert confirm["kind"] == "check" and confirm["title"] == "AI 接続テスト"
    assert [(c["value"], c["label"]) for c in confirm["choices"]] == [("send", "送信する"), ("dont_send", "送信しない")] and confirm["focus"] == "dont_send"
    assert rig.client.prompts == [] and rig.built == []  # 確認を出す前に、接続を作ることも、送ることもしない
    assert not usage_file_path(rig.data).exists()


def test_the_question_shows_the_destination_model_prompt_key_source_cost_and_once_without_the_key(rig: Rigging):
    body = rig.start()["confirm"]["body"].splitlines()
    assert body == [
        "AI 接続テスト: 次の内容で LLM に短い文を送信します",
        "接続先: 既定（https://api.openai.com/v1）",
        "モデル: gpt-test",
        f"送る文: {CONNECTION_CHECK_PROMPT}",
        f"キーの読み元: {llm_check.llm_keys.store_name()}（キーの値は表示しません）",
        "ごく少額ですが料金がかかることがあります",
        "1回だけ送信し、自動の再試行はしません。結果は保存しません",
    ]
    assert KEY not in json.dumps(rig.start(), ensure_ascii=False)


def test_the_destination_is_the_saved_base_url_and_the_key_source_is_not_shown_for_cli_or_no_auth(rig: Rigging):
    rig.save(base_url="http://127.0.0.1:8000/v1")
    assert "接続先: http://127.0.0.1:8000/v1" in rig.start()["confirm"]["body"]
    cli = rig.api.llm_profile_add("default", rig.typed(), "claude-code-cli")["view"]["selected_id"]
    editor = rig.api.llm_profiles_view(cli)["view"]["editor"]
    typed = {"name": editor["name"], "api_format": editor["api_format"], "model": editor["model"], "base_url": editor["base_url"], "wire": editor["wire"]}
    body = rig.api.llm_check(cli, typed)["confirm"]["body"]
    assert "接続先: PATH の claude" in body and "モデル: CLI の既定のモデル" in body and "キーの読み元: 使用しません（CLI のログイン）（キーの値は表示しません）" in body


def test_answering_dont_send_sends_nothing_and_says_so(rig: Rigging):
    token = rig.start()["confirm"]["token"]
    result = rig.api.llm_profile_answer(token, "dont_send")
    assert result == {"ok": True, "check_line": "送信しませんでした", "check_ok": False}
    assert rig.client.prompts == [] and rig.built == [] and not usage_file_path(rig.data).exists()
    assert rig.api.llm_profile_answer(token, "send")["code"] == "not_waiting"  # 札は1回だけ。あとから「送る」はできない
    assert rig.client.prompts == []


def test_answering_send_sends_the_fixed_line_once_with_no_retry_and_says_connected_with_the_time(rig: Rigging):
    result = rig.send()
    assert result["check_line"] == "接続できました（09:05）" and result["check_ok"] is None and result["sending"] is False
    assert rig.client.prompts == [CONNECTION_CHECK_PROMPT] and rig.built == ["default"]  # 固定の1行を1回だけ
    assert KEY not in json.dumps(result, ensure_ascii=False)


def test_a_failure_is_not_retried_and_each_kind_has_its_own_sentence(rig: Rigging):
    cases = [
        (LLMConnectionError(), "エンドポイントに接続できませんでした。ネットワークと、このプロファイルの「エンドポイント」を確認してください"),
        (LLMResponseError(401), "キーが受け付けられませんでした。キーが正しいか、そのキーにこのモデルを使う権限があるかを確認してください"),
        (LLMResponseError(403), "キーが受け付けられませんでした。キーが正しいか、そのキーにこのモデルを使う権限があるかを確認してください"),
        (LLMResponseError(404), "モデルまたはエンドポイントが見つかりませんでした（404）。「モデル」と「エンドポイント」を確認してください"),
        (LLMResponseError(429), "呼び出し回数の上限か、支払いの上限に達しています（429）。しばらく待つか、契約と支払いの状態を確認してください"),
        (LLMResponseError(503), "エンドポイントがエラーを返しました（状態コード 503）。しばらく待ってから、もう一度試してください"),
        (LLMResponseError(None), "レスポンスの形式が不正です。エンドポイントと API の形式を確認してください"),
        (LLMClientUnavailable(), "openai または CLI（Claude Code・Codex）が見つかりません。送信していません"),
    ]
    for error, text in cases:
        rig.client.prompts.clear()
        rig.client.error = error
        line = rig.send()["check_line"]
        assert line == f"{text}（09:05）", (error, line)
        assert len(rig.client.prompts) == 1  # 再試行は 0（1回だけ）


def test_an_empty_answer_is_a_failure_with_its_own_sentence(rig: Rigging):
    rig.client.answer = "  "
    assert rig.send()["check_line"] == "レスポンスが空でした。モデル名とエンドポイントを確認してください（09:05）"


def test_the_cli_formats_get_cli_sentences(tmp_path: Path):
    made = Rigging(tmp_path)
    try:
        cli = made.api.llm_profile_add("default", made.typed(), "claude-code-cli")["view"]["selected_id"]
        editor = made.api.llm_profiles_view(cli)["view"]["editor"]
        typed = {"name": editor["name"], "api_format": editor["api_format"], "model": editor["model"], "base_url": editor["base_url"], "wire": editor["wire"]}
        for error, text in (
            (LLMClientUnavailable(), "Claude Code CLI が見つかりません。設定の AI タブの『CLI のパス』に場所を入れ、［確認］を押してください。送信していません"),
            (LLMConnectionError(), "CLI がタイムアウトまでに終了しなかったため、停止しました"),
            (LLMResponseError(None), "CLI がエラーで終了したか、レスポンスが空でした。モデル名（Claude Code なら sonnet など）と CLI のログインを確認してください"),
        ):
            made.client.error = error
            token = made.api.llm_check(cli, typed)["confirm"]["token"]
            assert made.api.llm_profile_answer(token, "send")["check_line"] == f"{text}（09:05）"
    finally:
        made.close()


def test_the_content_is_built_again_at_the_answer_and_a_changed_question_is_asked_again(rig: Rigging):
    asked = rig.start()["confirm"]
    # 確認を見せた後に、プロファイルの中身（モデル）が変わった（別の窓・手での書き換え）
    lp.update_profile(rig.root / "llm-profiles.json", "default", model="gpt-changed")
    again = rig.api.llm_profile_answer(asked["token"], "send")
    assert rig.client.prompts == [] and rig.built == []  # 見せた文と違うので、送らない
    confirm = again["confirm"]
    assert again["changed"] is True and confirm["kind"] == "check" and "モデル: gpt-changed" in confirm["body"] and confirm["token"] != asked["token"]
    assert rig.api.llm_profile_answer(asked["token"], "send")["code"] == "not_waiting"  # 古い札では送れない
    done = rig.api.llm_profile_answer(confirm["token"], "send")
    assert done["check_line"].startswith("接続できました") and len(rig.client.prompts) == 1


def test_a_key_that_disappears_after_the_question_is_not_sent_and_says_why(rig: Rigging):
    asked = rig.start()["confirm"]
    rig.vault.store.clear()
    result = rig.api.llm_profile_answer(asked["token"], "send")
    assert result["check_line"] == "API キーがありません。送信していません。「OS の認証情報ストアに保存」でキーを保存してください（09:05）"
    assert rig.client.prompts == []


def test_not_sendable_profiles_are_refused_before_the_question_with_the_reason(tmp_path: Path):
    made = Rigging(tmp_path, key=False)
    try:
        result = made.start()
        assert "confirm" not in result and result["check_line"] == "API キーがありません。送信していません。「OS の認証情報ストアに保存」でキーを保存してください（09:05）"
        made.save(model="")
        assert made.start()["check_line"].startswith("モデルが設定されていません。送信していません。このプロファイルの「モデル」にモデル名を入れて「保存」を押してください")
        made.save(model="m", base_url="https://example.invalid/<リソース名>/v1")
        assert made.start()["check_line"] == "エンドポイントの <リソース名> を書き換えてください。送信していません（09:05）"
        assert made.client.prompts == [] and made.built == []
    finally:
        made.close()


def test_unsaved_changes_refuse_the_check_with_the_save_first_sentence_and_nothing_is_asked(rig: Rigging):
    result = rig.api.llm_check("default", rig.typed(model="打ちかけ"))
    assert result["message"] == "保存していない変更があります。先に「保存」を押してください" and result["message_ok"] is False and "confirm" not in result
    assert rig.client.prompts == []


def test_the_unsaved_stand_in_default_cannot_be_checked(tmp_path: Path):
    root = tmp_path / "settings"
    locations = Locations(root, root / "config.toml", tmp_path / "data")
    rig = Rig(tmp_path, locations=locations, config_file=locations.config_file, ai_hooks=AiHooks(start_thread=False))
    try:
        result = rig.api.llm_check("default", {"name": "既定", "api_format": "chat-completions", "model": "", "base_url": "", "wire": {}})
        assert result["message"] == "保存していない変更があります。先に「保存」を押してください" and not root.exists()
    finally:
        rig.close()


def test_the_check_writes_no_task_record_and_counts_the_pc_wide_usage_once(rig: Rigging):
    rig.send()
    assert not (rig.data / "tasks").exists()  # 作業記録は書かない
    assert UsageStore(usage_file_path(rig.data)).month_totals().calls == 1  # PC 全体の回数には数える
    rig.send()
    assert UsageStore(usage_file_path(rig.data)).month_totals().calls == 2


def test_the_pc_wide_limit_stops_the_check_and_the_blocked_one_is_not_sent(tmp_path: Path):
    made = Rigging(tmp_path, wide_limits=False, per_minute=5)  # llm-usage.toml に書いた1分5回
    try:
        lines = [made.send()["check_line"] for _ in range(6)]
        assert lines[:5] == ["接続できました（09:05）"] * 5
        assert lines[5] == "呼び出し回数の上限に来ました。送信していません（09:05）" and len(made.client.prompts) == 5
    finally:
        made.close()


def test_the_check_treats_the_screen_choice_as_the_users_explicit_choice(rig: Rigging, monkeypatch):
    seen: list = []
    real = llm_check.check_connection

    def spy(profile, **kwargs):
        seen.append(kwargs["permission"])
        return real(profile, **kwargs)

    monkeypatch.setattr(llm_check, "check_connection", spy)
    rig.send()
    assert [type(p).__name__ for p in seen] == ["UserChoice"] and seen[0].profile_id == "default"


def test_a_check_in_progress_refuses_a_second_start(rig: Rigging):
    rig.api._llm._checking = True
    result = rig.start()
    assert result["message"] == "接続テストの結果を待っています" and "confirm" not in result


def test_a_threaded_check_says_sending_first_and_the_result_comes_as_a_screen_event(tmp_path: Path):
    made = Rigging(tmp_path, threaded=True)
    try:
        asked = made.start()
        started = made.api.llm_profile_answer(asked["confirm"]["token"], "send")
        assert started["check_line"] == "送信中…" and started["sending"] is True
        from tests.gui.helpers import wait_for

        assert wait_for(lambda: made.rig.screen.of("llm_check_done"))
        event = made.rig.screen.of("llm_check_done")[0]
        assert event["line"] == "接続できました（09:05）" and event["ok"] is True and event["profile_id"] == "default"
        assert KEY not in json.dumps(made.rig.screen.events, ensure_ascii=False)
        assert made.api._llm._checking is False
    finally:
        made.close()


def test_an_unexpected_exception_is_told_by_its_type_only(rig: Rigging):
    rig.client.error = RuntimeError(f"boom {KEY}")  # 想定外の例外（本文にキーが入っても、文には出さない）
    line = rig.send()["check_line"]
    assert KEY not in line and "boom" not in line
    assert rig.api._llm._checking is False


def test_the_result_line_helpers_format_the_time_and_hide_nothing_else():
    from commandpilot.llm.check import CheckResult

    ok = CheckResult(True, True, "ok")
    assert llm_check.result_line(ok, NOW) == "接続できました（09:05）"
    failed = CheckResult(False, True, "api_error", status_code=429)
    assert llm_check.result_line(failed, datetime(2026, 11, 21, 21, 7)).endswith("（21:07）")
    assert llm_check.reason_text("something_new") == "送信できませんでした（something_new）"
