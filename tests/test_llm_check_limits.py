"""接続の確認でトークン数が返ったかを覚える・選べる縛り方を出す・手元のサーバーの読める量を読む（REQ-62）。

偽の接続と、127.0.0.1 の偽のサーバーだけを使う。値は架空。応答の文は、結果にも llm-usage.toml にも残さない。
"""

from __future__ import annotations

import http.client
import io
import json
from pathlib import Path

import pytest

from commandpilot.cli.main import main
from commandpilot.llm import check as llm_check
from commandpilot.llm.clients import LLMConnectionError, Reply
from commandpilot.settings import llm_limits as ll
from commandpilot.settings.llm_usage import ProfileLimit, load_llm_usage, save_profile_fields
from commandpilot.settings.paths import ENV_DATA, Locations
from tests.fake_llm_server import chat_body

SECRET_ANSWER = "UNIQUE-ANSWER-TEXT-91d3"
PID = "default"


class Client:
    model_name = "m"

    def __init__(self, reply: Reply | Exception) -> None:
        self.reply = reply
        self.sent = 0

    def ask(self, prompt: str) -> str:
        raise AssertionError("接続の確認は ask を使わない")

    def ask_typed(self, prompt, shape=None):  # noqa: ANN001
        self.sent += 1
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "root"


@pytest.fixture
def locations(root: Path) -> Locations:
    return Locations(root, root / "config.toml", root / "data")


def write_profile(root: Path, **more) -> None:
    root.mkdir(parents=True, exist_ok=True)
    item = {"id": PID, "name": "既定", "api_format": "claude-code-cli", "model": "", "base_url": None, "cli_path": "/nonexistent/fake-cli"}
    item.update(more)
    (root / "llm-profiles.json").write_text(
        json.dumps({"schema_version": 1, "active": PID, "profiles": [item]}, ensure_ascii=False), encoding="utf-8"
    )


def check(locations: Locations, reply: Reply | Exception, **more) -> tuple[llm_check.CheckResult, Client]:
    client = Client(reply)
    result = llm_check.run_llm_check(
        locations, PID, environ={}, client_factory=lambda profile, wire, custom, api_key, environ: client, **more
    )
    return result, client


def with_tokens(text: str = SECRET_ANSWER) -> Reply:
    return Reply(text, 12, 3, "stop", None)


def without_tokens(text: str = SECRET_ANSWER) -> Reply:
    return Reply(text, None, None, "stop", None)


# --- トークン数が返ったか・返らなかったかを覚える ---


def test_tokens_that_came_back_are_remembered_in_the_profile_table(root: Path, locations: Locations):
    write_profile(root)  # CLI の形式（形式から推すと「返らない」）
    result, client = check(locations, with_tokens())
    assert result.ok and client.sent == 1 and result.tokens_reported is True and result.remembered is True
    assert load_llm_usage(root / "llm-usage.toml").profile_limit(PID).tokens_reported is True
    assert result.limits.tokens_reported is True and result.limits.tokens_source == ll.SOURCE_CHECKED  # 確かめた結果が形式の推しに勝つ
    assert [c.kind for c in result.limits.choices if c.available] == ["tokens", "calls", "none"]  # モデルが無い（CLI）ので、単価が分からず費用は選べない


def test_tokens_that_did_not_come_back_are_remembered_too(root: Path, locations: Locations):
    write_profile(root, api_format="chat-completions", model="gpt-4o-mini", base_url=None, cli_path=None)
    result, _client = _check_api(locations, without_tokens())  # 形式は API でも、偽の接続と偽の保管庫を差し込む
    assert result.ok and result.tokens_reported is False and result.remembered is True
    assert load_llm_usage(root / "llm-usage.toml").profile_limit(PID).tokens_reported is False
    assert result.limits.tokens_source == ll.SOURCE_CHECKED
    choices = {c.kind: c for c in result.limits.choices}
    assert choices["yen"].available is False and choices["tokens"].available is False and choices["calls"].available is True


def _check_api(locations: Locations, reply: Reply | Exception):
    client = Client(reply)
    keyring = _Vault()
    result = llm_check.run_llm_check(
        locations, PID, environ={}, key_loader=lambda: keyring, client_factory=lambda profile, wire, custom, api_key, environ: client
    )
    return result, client


class _Vault:
    def get_password(self, service, username):  # noqa: ANN001
        return "TEST-KEY-CHECK-LIMITS-0123456789"


def test_a_profile_not_checked_yet_is_guessed_from_its_format(root: Path, locations: Locations):
    write_profile(root, api_format="chat-completions", model="gpt-4o-mini", base_url=None, cli_path=None)
    from commandpilot.llm.limits_view import describe_limits
    from commandpilot.settings.llm_profiles import load_profiles, profiles_path

    profile = load_profiles(profiles_path(locations)).get(PID)
    view = describe_limits(locations, profile, load_llm_usage(root / "llm-usage.toml"))
    assert (view.tokens_reported, view.tokens_source) == (True, ll.SOURCE_INFERRED)  # API の3形式は返るとみなす
    write_profile(root)
    profile = load_profiles(profiles_path(locations)).get(PID)
    view = describe_limits(locations, profile, load_llm_usage(root / "llm-usage.toml"))
    assert (view.tokens_reported, view.tokens_source) == (False, ll.SOURCE_INFERRED)  # CLI は返らないとみなす
    assert not (root / "llm-usage.toml").exists()  # 見るだけでは書かない


def test_the_text_of_the_answer_is_kept_neither_in_the_result_nor_in_the_settings_file(root: Path, locations: Locations):
    write_profile(root)
    result, _client = check(locations, with_tokens())
    toml_text = (root / "llm-usage.toml").read_text(encoding="utf-8")
    assert SECRET_ANSWER not in toml_text and SECRET_ANSWER not in repr(result)
    out, err = io.StringIO(), io.StringIO()
    code = main(["llm", "check", "--json"], environ={ENV_DATA: str(root)}, stdout=out, stderr=err)
    assert SECRET_ANSWER not in out.getvalue() + err.getvalue() and code in (0, 1, 2)


def test_a_failed_check_remembers_nothing(root: Path, locations: Locations):
    write_profile(root)
    result, _client = check(locations, LLMConnectionError())
    assert not result.ok and result.tokens_reported is None and result.remembered is None
    assert not (root / "llm-usage.toml").exists()


def test_an_empty_answer_and_an_answer_without_text_keep_their_reasons_and_remember_nothing(root: Path, locations: Locations):
    write_profile(root)
    empty, _ = check(locations, Reply("   ", 1, 1, "stop", None))
    assert (empty.ok, empty.sent, empty.reason) == (False, True, "empty_answer")
    no_text, _ = check(locations, Reply("", 1, 1, "stop", None, has_text=False))
    assert (no_text.ok, no_text.sent, no_text.reason) == (False, True, "bad_response")
    assert not (root / "llm-usage.toml").exists()


def test_only_one_token_count_is_not_enough(root: Path, locations: Locations):
    write_profile(root)
    result, _ = check(locations, Reply(SECRET_ANSWER, 5, None, "stop", None))
    assert result.ok and result.tokens_reported is False  # 入力と出力の両方があったときだけ「返る」


def test_the_hand_written_items_stay_when_the_result_is_remembered(root: Path, locations: Locations):
    write_profile(root)
    (root / "llm-usage.toml").write_text(
        'schema_version = "1"\n[limits]\nper_task = 7\n[profiles."default"]\nlimit_kind = "calls"\nmonthly_calls = 11\n', encoding="utf-8"
    )
    check(locations, with_tokens())
    settings = load_llm_usage(root / "llm-usage.toml")
    assert settings.limits.per_task == 7 and settings.profile_limit(PID) == ProfileLimit("calls", None, None, 11, None, True, None)


# --- 覚えられなかった・選び直し ---


def test_when_it_cannot_be_remembered_the_check_is_still_a_success_with_a_notice(root: Path, locations: Locations):
    write_profile(root)
    (root / "llm-usage.toml.lock").mkdir()  # ロック用ファイルが開けない → 書けない
    result, _client = check(locations, with_tokens())
    assert result.ok and result.remembered is False and llm_check.REMEMBER_FAILED_NOTE in result.notes
    assert not (root / "llm-usage.toml").exists()


def test_a_chosen_kind_that_became_unusable_is_not_changed_but_the_person_is_told(root: Path, locations: Locations):
    write_profile(root)
    save_profile_fields(root / "llm-usage.toml", PID, {"limit_kind": "tokens", "tokens_reported": True})  # 前は返った
    result, _client = check(locations, without_tokens())  # 今回は返らない
    assert result.ok and llm_check.RESELECT_NOTE in result.notes
    assert load_llm_usage(root / "llm-usage.toml").profile_limit(PID).limit_kind == "tokens"  # 勝手には変えない
    assert result.limits.problem and result.limits.kind == "tokens"


def test_the_cli_prints_the_limits_and_the_notice_on_stderr(root: Path):
    write_profile(root)
    (root / "llm-usage.toml").write_text('schema_version = "1"\n[profiles."default"]\nlimit_kind = "yen"\n', encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    # 本物の CLI は起動しない（claude の場所が無い → つながらない）。上限の表示は、つながらなくても出る
    code = main(["llm", "check"], environ={ENV_DATA: str(root)}, stdout=out, stderr=err)
    assert code in (1, 2)
    assert "縛り方の問題" in out.getvalue() and "選んだ上限の種類は使用できません" in out.getvalue()
    assert "トークン数" in out.getvalue() and "選べる縛り方" in out.getvalue()


# --- 手元のサーバーの読める量（/props） ---


def local_chat(root: Path, server, **more) -> None:
    write_profile(root, api_format="chat-completions", model="gpt-4o-mini", base_url=f"{server.url}/v1", cli_path=None, auth_header="api-key", **more)


def run_cli_check(root: Path) -> tuple[int, dict]:
    out, err = io.StringIO(), io.StringIO()
    code = main(["llm", "check", "--json"], environ={ENV_DATA: str(root)}, stdout=out, stderr=err)
    return code, json.loads(out.getvalue())


def test_a_local_chat_completions_server_is_asked_for_its_context_once(root: Path, vault_for_default, llm_server):
    local_chat(root, llm_server)
    llm_server.props = {"default_generation_settings": {"n_ctx": 8192}}
    llm_server.reply(200, chat_body("OK"))
    code, data = run_cli_check(root)
    assert code == 0
    assert [r.path for r in llm_server.get_requests] == ["/props"] and len(llm_server.requests) == 1  # 読むのは1回・LLM へも1回
    assert llm_server.get_requests[0].headers.get("authorization") is None and llm_server.get_requests[0].headers.get("api-key") is None  # キーは送らない
    context = data["profile_limits"]["context"]
    assert (context["tokens"], context["source"], context["max_input_chars"]) == (8192, "server", 4096)
    assert load_llm_usage(root / "llm-usage.toml").profile_limit(PID).server_context_tokens == 8192
    assert data["profile_limits"]["local_llm"] is True and data["profile_limits"]["tokens"]["reported"] is True  # 手元は単価 0（費用は選べない）
    assert [c["kind"] for c in data["profile_limits"]["choices"] if c["available"]] == ["tokens", "calls", "none"]


def test_when_the_server_does_not_return_it_nothing_is_used_and_the_old_value_is_forgotten(root: Path, vault_for_default, llm_server):
    local_chat(root, llm_server)
    save_profile_fields(root / "llm-usage.toml", PID, {"server_context_tokens": 4096})
    llm_server.reply(200, chat_body("OK"))  # /props は 404
    code, data = run_cli_check(root)
    assert code == 0 and [r.path for r in llm_server.get_requests] == ["/props"]
    assert load_llm_usage(root / "llm-usage.toml").profile_limit(PID).server_context_tokens is None
    # サーバーの値が無いので、次の候補（製品の表。gpt-4o-mini は 128K）になる
    context = data["profile_limits"]["context"]
    assert (context["tokens"], context["source"]) == (128_000, "table")


@pytest.mark.parametrize("bad", [{}, {"default_generation_settings": {}}, {"default_generation_settings": {"n_ctx": 0}},
                                 {"default_generation_settings": {"n_ctx": "8192"}}, {"default_generation_settings": {"n_ctx": True}}])
def test_a_wrong_props_answer_is_not_used(root: Path, vault_for_default, llm_server, bad):
    local_chat(root, llm_server)
    llm_server.props = bad
    llm_server.reply(200, chat_body("OK"))
    code, _data = run_cli_check(root)
    assert code == 0 and load_llm_usage(root / "llm-usage.toml").profile_limit(PID).server_context_tokens is None


def test_other_servers_and_other_formats_are_not_asked(root: Path, locations: Locations):
    calls: list[str | None] = []
    # 遠くの chat-completions：読まない
    write_profile(root, api_format="chat-completions", model="gpt-4o-mini", base_url="https://api.example.invalid/v1", cli_path=None)
    _check_api_spy(locations, calls)
    # 手元でも chat-completions 以外（responses・custom-http-json・CLI）：読まない
    write_profile(root, api_format="responses", model="gpt-4o-mini", base_url="http://127.0.0.1:1/v1", cli_path=None)
    _check_api_spy(locations, calls)
    write_profile(root)
    check(locations, with_tokens(), read_server_context=lambda url: calls.append(url) or 1)
    assert calls == []


def _check_api_spy(locations: Locations, calls: list):
    client = Client(with_tokens())
    return llm_check.run_llm_check(
        locations, PID, environ={}, key_loader=lambda: _Vault(),
        client_factory=lambda profile, wire, custom, api_key, environ: client,
        read_server_context=lambda url: calls.append(url) or 1,
    )


def test_a_local_chat_completions_profile_reads_through_the_replaceable_function(root: Path, locations: Locations):
    seen: list[str | None] = []
    write_profile(root, api_format="chat-completions", model="gpt-test", base_url="http://localhost:8080/v1", cli_path=None)
    client = Client(with_tokens())
    result = llm_check.run_llm_check(
        locations, PID, environ={}, key_loader=lambda: _Vault(),
        client_factory=lambda profile, wire, custom, api_key, environ: client,
        read_server_context=lambda url: seen.append(url) or 16384,
    )
    assert seen == ["http://localhost:8080/v1"] and result.limits.context_tokens == 16384 and result.limits.context_source == "server"
    assert result.limits.max_input_chars == 8192


@pytest.fixture
def vault_for_default(monkeypatch):
    from commandpilot.settings import llm_keys
    from tests.test_llm_keys import MemoryKeyring

    keyring = MemoryKeyring({("CommandPilot/LLM/default/APIKey", "api_key"): "TEST-KEY-CHECK-LIMITS-0123456789"})
    monkeypatch.setattr(llm_keys, "_load_keyring", lambda: keyring)
    return keyring


@pytest.mark.parametrize(
    "error",
    [http.client.IncompleteRead(b"abc", 5), http.client.BadStatusLine("garbage"), http.client.LineTooLong("status line"), http.client.RemoteDisconnected("closed")],
)
def test_a_broken_http_answer_from_the_server_gives_none_and_does_not_raise(monkeypatch, error):
    """応答が途中で切れた・状態の行が壊れている（http.client の例外。urllib は URLError に包まない）ときも、例外を出さず None を返す。"""
    from commandpilot.llm.clients import server_props

    class Opener:
        def open(self, request, timeout=None):  # noqa: ANN001
            raise error

    monkeypatch.setattr(server_props.urllib.request, "build_opener", lambda *handlers: Opener())
    assert server_props.read_server_context("http://127.0.0.1:8080/v1") is None


def test_a_check_still_succeeds_when_the_props_answer_is_broken(root: Path, locations: Locations):
    write_profile(root, api_format="chat-completions", model="gpt-test", base_url="http://localhost:8080/v1", cli_path=None)

    def broken(url):  # noqa: ANN001, ANN202 - 本物の読む関数と同じく、例外ではなく None を返す
        return None

    client = Client(with_tokens())
    result = llm_check.run_llm_check(
        locations, PID, environ={}, key_loader=lambda: _Vault(),
        client_factory=lambda profile, wire, custom, api_key, environ: client, read_server_context=broken,
    )
    assert result.ok and result.limits.context_source is None


def test_the_props_reader_only_accepts_local_http_urls():
    from commandpilot.llm.clients import server_props

    assert server_props.props_url("http://127.0.0.1:8080/v1") == "http://127.0.0.1:8080/props"
    assert server_props.props_url("http://localhost/v1") == "http://localhost/props"
    for url in ("https://127.0.0.1/v1", "http://192.0.2.1/v1", "http://example.invalid/v1", "", None, "http://[::1]:8080/v1"):
        assert server_props.props_url(url) is None
    assert server_props.read_server_context("http://192.0.2.1/v1") is None  # 問い合わせない（例外も出さない）
