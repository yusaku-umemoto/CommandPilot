"""部品 app_action 版6（REQ-99）：登録コマンド・表示・接続とログの既定値（区分 C）・画面を開く（区分 D）・使い方の質問（区分 A）。版・lock・送る区切りが版5と同じこと・cases。

偽の LLM だけを使う（本物の LLM・外のネットワークには接続しない）。値はすべて架空（アドレスは 192.0.2.0/24・198.51.100.0/24）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.llm.gateway.fake import fixed_response
from commandpilot.parts import app_ops
from commandpilot.parts.app_ops import SCREENS
from commandpilot.parts.loader import load_part_by_name
from commandpilot.parts.lock import check_lock
from commandpilot.parts.runtime import STOP_BAD_NUMBER, PartDone, PartHalted
from commandpilot.parts.spec import PRODUCT_PARTS_DIR
from tests.flows.helpers import blocks_of
from tests.parts.app_action_wire import flat
from tests.parts.helpers import read_json, run_cli
from tests.parts.test_app_action import PART, PRODUCT, action, input_of, reply, run_with

CASES_DIR = PRODUCT_PARTS_DIR / PART / "cases"


def test_the_version_is_pinned_in_the_lock():
    assert check_lock(PRODUCT) == []


def test_the_part_list_says_version_seven_and_the_usage_answer_part_exists(tmp_path: Path):
    code, out, _ = run_cli(["part", "list", "--json"], tmp_path / "root", PRODUCT)
    parts = {p["name"]: p for p in read_json(out)["parts"]}
    assert code == 0 and parts[PART]["version"] == 7 and parts["usage_answer"]["version"] == 1


def test_the_part_sends_the_same_blocks_as_version_five_and_nothing_about_commands_fonts_or_settings(tmp_path: Path):
    result, client = run_with(tmp_path, fixed_response(reply(actions=[action("set_display", font_size=16)])), input_of("文字を 16 にして"))
    assert isinstance(result, PartDone) and result.output.actions[0].op == "set_display"
    sources = blocks_of(client.prompts[0])
    assert set(sources) == {"依頼の文", "操作の一覧", "タブの一覧", "機器の一覧"}  # 版5と同じ区切り（登録コマンドの一覧・フォントの一覧・設定の値の区切りは無い）
    for word in ("Menlo", "Monaco", "commands.toml", "default_enter", "terminal_log_name_format"):
        assert word not in client.prompts[0], word
    part = load_part_by_name(PRODUCT, PART)
    assert set(part.input_model.model_fields) == {"request", "connected", "current_tab", "tabs", "devices", "devices_omitted", "folders", "folders_omitted",
                                                  "user_answers", "can_ask"}  # 入力の型は版5のまま（設定の値・フォント・登録コマンドの欄は足さない）


def test_the_operation_block_lists_the_new_operations_and_the_fifteen_screens(tmp_path: Path):
    _result, client = run_with(tmp_path, fixed_response(reply("investigate")), input_of())
    block = blocks_of(client.prompts[0])["操作の一覧"]
    for op in (app_ops.ADD_COMMAND, app_ops.EDIT_COMMAND, app_ops.SET_DISPLAY, app_ops.SET_CONNECT_DEFAULTS, app_ops.SET_LOG_DEFAULTS, app_ops.OPEN_SCREEN,
               app_ops.USAGE_QUESTION):
        assert f"- {op}（区分 {app_ops.OPS[op].category}" in block
    for name in SCREENS:
        assert f"- {name}：" in block
    assert len(SCREENS) == 15


def test_the_prompt_tells_the_body_must_be_the_request_text_and_the_screens_replace_the_cannot_texts():
    prompt = (PRODUCT_PARTS_DIR / PART / "prompt.md").read_text("utf-8")
    assert "依頼の文に書かれた文字をそのまま" in prompt and "show running-config" in prompt  # 中身は依頼の文のまま（補わない）
    assert "open_screen" in prompt and "usage_question" in prompt
    assert "ポートの既定という設定はありません" in prompt  # 無い設定は cannot
    assert "切断は AI に頼めません" not in prompt and "パスワードは AI では変えません" not in prompt  # 今の cannot の文は、画面を開く操作に直した


def test_the_body_a_model_returns_is_kept_as_returned_and_checked_later_by_the_code(tmp_path: Path):
    """部品は body を直さない（依頼の文と同じかを確かめるのは、画面の側のコード）。LLM の綴りの違い（show run → show running-config）も、そのまま出力に載る。"""
    result, _client = run_with(tmp_path, fixed_response(reply(actions=[action("add_command", new_name="設定表示", body="show running-config")])),
                               input_of("show run を送る登録コマンドを作って"))
    assert isinstance(result, PartDone) and result.output.actions[0].body == "show running-config"


def test_a_folder_number_for_an_added_command_or_for_the_folder_settings_must_be_in_the_list(tmp_path: Path):
    folders = [{"number": 1, "path": "東京/本社"}]
    for item in (action("add_command", new_name="x", body="show run", folder=2), action("open_screen", screen="folder_settings", folder=2)):
        result, _client = run_with(tmp_path, fixed_response(reply(actions=[item])), input_of("x", folders=folders))
        assert isinstance(result, PartHalted) and result.reason == STOP_BAD_NUMBER
    result, _client = run_with(tmp_path, fixed_response(reply(actions=[action("add_command", new_name="x", body="show run", folder=1)])),
                               input_of("x", folders=folders))
    assert isinstance(result, PartDone)


def test_the_three_old_cannot_cases_are_now_open_screen_cases():
    cases = {path.stem: json.loads(path.read_text("utf-8")) for path in CASES_DIR.glob("*.json")}
    for stem, screen in (("case18_open_screen_disconnect", "disconnect"), ("case19_open_screen_approval_mode", "approval_mode"),
                         ("case43_open_screen_password", "credentials")):
        response = cases[stem]["fake_response"]
        assert response["kind"] == "actions" and flat(response["actions"][0]) == {"op": "open_screen", "screen": screen}
    assert not any(stem.startswith(("case18_cannot", "case19_cannot", "case43_cannot")) for stem in cases)


def test_the_new_cases_cover_the_seven_operations_the_screens_and_the_investigation_requests():
    names = " ".join(path.stem for path in CASES_DIR.glob("*.json"))
    for word in ("add_command_one_line", "add_command_several_lines", "add_command_to_a_listed_folder", "add_command_with_waiting_seconds", "edit_command", "set_font_size",
                 "light_color_scheme", "enter_to_crlf", "log_name_format", "log_directory", "api_key", "folder_settings", "export", "update", "legacy_ssh",
                 "default_profile", "host_key", "registered_command", "usage_question", "default_port", "saving_the_device_config", "error_in_a_device_log"):
        assert word in names, word
    assert len(list(CASES_DIR.glob("*.json"))) >= 66


@pytest.mark.parametrize("path", sorted(CASES_DIR.glob("*.json")), ids=lambda p: p.stem)
def test_each_case_response_is_valid_for_the_current_types(path: Path, tmp_path: Path):
    data = json.loads(path.read_text("utf-8"))
    result, _client = run_with(tmp_path, fixed_response(data["fake_response"]), data["input"])
    assert isinstance(result, PartDone), path.stem


def test_every_case_passes_with_the_fake_llm(tmp_path: Path):
    code, out, err = run_cli(["part", "eval", PART, "--json"], tmp_path / "root", PRODUCT)
    result = read_json(out)
    assert code == 0, err
    assert result["ok"] is True and result["total"]["failed"] == 0 and result["total"]["passed"] == len(list(CASES_DIR.glob("*.json")))
