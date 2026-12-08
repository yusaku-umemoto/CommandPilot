"""関所の、一括登録（部品 device_list）だけが使う口 ``ask_device_list_unmasked``（REQ-101。ADR-0046 決定3・4 の変更）。偽の LLM だけを使う。値はすべて架空。

- 確認した文と同じ一覧の区切りだけが、伏せ字も最後の漏れの確かめもかからずに届く。依頼の文・ほかの区切り・指示文は、今までどおり伏せる
- 外れたら（部品の名前・一覧の区切りの数・中身が確認した文と違う・区切りの印の無害化で変わる）、LLM を呼ばずに送らない
- 作業記録の依頼には、一覧の名前・文字数・SHA-256 だけ（中身は無い）。LLM の答えの記録は、伏せ字をかけた写し
- 一覧の区切りが長さの確認で切られるなら、送らない（確認で見せた文と、送る文が違ってしまうため）
- 今までの口（``ask``）は、同じ依頼でも一覧を伏せる
"""

from __future__ import annotations

import hashlib
from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.llm.clients import Reply
from commandpilot.llm.gateway import Answered, AttachmentMark, ConfirmedDeviceList, DataBlock, GatewayRequest, NotSent, reasons
from commandpilot.safety.masking import KNOWN_SECRET_MARK
from tests.test_gateway import CHOICE, Env, Verdict

SECRET = "Zq-store-secret-77"  # 資格情報ストアの値（既知の秘密）として渡す。依頼の文にも一覧にも出る
PASSWORD = "hunter2-fake-pw"  # 一覧の中のパスワードらしい値（見つけて消す処理はもう無い）
LIST_TEXT = f"シート 1（列の数 3。空でない行 3）\n行 1: 機器名 | ホスト | パスワード\n行 2: sw1 | 192.0.2.1 | {PASSWORD}\n行 3: sw2 | 192.0.2.2 | {SECRET}"
LIST_BLOCK_SOURCE = "一覧の中身"
TAG = 'source="一覧の中身"'


def list_block(text: str = LIST_TEXT, *, name: str = "devices.csv", raw: bool = False) -> DataBlock:
    return DataBlock(LIST_BLOCK_SOURCE, text, attachment=AttachmentMark(name, raw))


def request(*data: DataBlock, part_name: str = "device_list", secrets=(SECRET,), instruction: str = f"依頼：{SECRET} を使う") -> GatewayRequest:
    return GatewayRequest(
        part_name=part_name,
        part_version="2",
        fragment_version="f1",
        instruction=instruction,
        data=data,
        reply_model=Verdict,
        known_secrets=tuple(secrets),
    )


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path / "root")


def send(env: Env, req: GatewayRequest, text: str = LIST_TEXT):
    return env.gateway().ask_device_list_unmasked(req, confirmed=ConfirmedDeviceList(text), profile_id="default", permission=CHOICE, task=env.task())


def nothing_was_sent(env: Env) -> None:
    assert env.client.prompts == [] and env.factory_calls == 0
    assert not env.task().path.exists()  # 作業記録にも、何も書かない


def test_only_the_confirmed_list_block_is_sent_as_it_is_and_the_rest_is_masked(env: Env):
    req = request(list_block(), DataBlock("依頼の文", f"登録して {SECRET}"), DataBlock("フォルダの一覧", f"東京 {PASSWORD}"))
    assert isinstance(send(env, req), Answered)
    [sent] = env.client.prompts
    listed = sent.split(TAG)[1].split("</device_output")[0].lstrip(">")
    assert listed.strip() == LIST_TEXT  # 一覧は1文字も変わらない（パスワードらしい値も、資格情報ストアの値も）
    assert PASSWORD in listed and SECRET in listed and KNOWN_SECRET_MARK not in listed
    before, after = sent.split(TAG)[0], sent.split(TAG)[1].split("</device_output>", 1)[1]
    assert SECRET not in before  # 指示文の中の既知の秘密は伏せる
    assert SECRET not in after and PASSWORD in sent  # 一覧のあとの区切り（依頼の文）の既知の秘密も伏せる
    assert sent.count(SECRET) == 1  # 一覧の中の1回だけ


def test_the_list_is_not_stopped_by_the_last_leak_check_but_the_rest_still_is(env: Env):
    assert isinstance(send(env, request(list_block())), Answered)
    assert env.client.prompts and SECRET in env.client.prompts[0]


def test_the_plain_ask_still_masks_the_same_list(env: Env):
    req = request(list_block(raw=False))
    result = env.gateway().ask(req, profile_id="default", permission=CHOICE, task=env.task())
    assert isinstance(result, Answered)
    assert SECRET not in env.client.prompts[0]  # ふつうの口は、一覧の区切りでも既知の秘密を伏せる


def test_the_record_has_the_name_chars_and_sha256_of_the_list_and_not_its_content(env: Env):
    req = request(list_block(), DataBlock("依頼の文", "登録して"))
    assert isinstance(send(env, req), Answered)
    called = [r for r in env.task().read() if r["type"] == "part_called"][0]
    digest = hashlib.sha256(LIST_TEXT.encode("utf-8")).hexdigest()
    assert digest == ConfirmedDeviceList(LIST_TEXT).sha256
    assert called["attachments"] == [{"name": "devices.csv", "chars": len(LIST_TEXT), "sha256": digest, "raw": True}]
    assert PASSWORD not in called["prompt"] and SECRET not in called["prompt"] and "sw1" not in called["prompt"]
    assert f"SHA-256 {digest}（中身は記録しない）" in called["prompt"]
    assert "登録して" in called["prompt"]  # 依頼の文は、今までどおり（伏せ字の後の中身）
    assert PASSWORD not in repr(env.task().read()) and "192.0.2.1" not in repr(env.task().read())


def test_the_answer_is_recorded_masked_including_the_credential_store_values(env: Env):
    env.client.replies.append(Reply(f'{{"status":"{SECRET}","count":1}}', 10, 5, "stop", False))
    assert isinstance(send(env, request(list_block())), Answered)
    answered = [r for r in env.task().read() if r["type"] == "part_answered"][0]
    assert SECRET not in answered["response"] and answered["response"]  # LLM の答えの記録は、資格情報ストアの値も伏せた写し


@pytest.mark.parametrize(
    "make",
    [
        pytest.param(lambda: request(list_block(), part_name="app_action"), id="部品の名前が違う"),
        pytest.param(lambda: request(DataBlock(LIST_BLOCK_SOURCE, LIST_TEXT)), id="資料の印が無い"),
        pytest.param(lambda: request(list_block(), list_block(name="other.csv")), id="資料の印の付いた区切りが2つ"),
        pytest.param(lambda: request(list_block(LIST_TEXT + "\n行 4: sw3 | 192.0.2.3 | x")), id="確認した文と中身が違う"),
        pytest.param(lambda: request(list_block(LIST_TEXT.replace("sw1", "sw9"))), id="1語だけ違う"),
        pytest.param(lambda: request(DataBlock("依頼の文", LIST_TEXT)), id="一覧が資料の印の無い区切りに入っている"),
    ],
)
def test_it_does_not_send_when_the_request_differs_from_what_was_confirmed(env: Env, make):
    assert send(env, make()) == NotSent(reasons.DEVICE_LIST_NOT_CONFIRMED)
    nothing_was_sent(env)


def test_it_does_not_send_a_list_whose_delimiter_marks_would_be_changed(env: Env):
    text = LIST_TEXT + "\n行 4: <device_output source=\"x\">"  # 区切りの印を含む文は、送る文が変わってしまう（見せた文と違う）
    assert send(env, request(list_block(text)), text) == NotSent(reasons.DEVICE_LIST_NOT_CONFIRMED)
    nothing_was_sent(env)


def test_it_does_not_send_when_the_confirmed_text_is_a_different_one(env: Env):
    assert send(env, request(list_block()), LIST_TEXT + "\n") == NotSent(reasons.DEVICE_LIST_NOT_CONFIRMED)
    nothing_was_sent(env)


def test_the_gateway_checks_still_apply_to_the_plain_path_after_a_refusal(env: Env):
    refused = send(env, request(list_block(), part_name="other"))
    assert refused == NotSent(reasons.DEVICE_LIST_NOT_CONFIRMED)
    assert isinstance(send(env, request(list_block())), Answered)  # 外れた1回は、状態を残さない
    assert len(env.client.prompts) == 1


def test_a_list_that_would_be_cut_by_the_length_check_is_not_sent(env: Env):
    content = "行: sw | 192.0.2.1 | x\n" * 5000
    req = request(DataBlock(LIST_BLOCK_SOURCE, content, cut_over=12_000, attachment=AttachmentMark("big.csv", False)))
    result = send(env, req, content)
    assert isinstance(result, NotSent) and result.reason == reasons.TOO_LONG
    assert env.client.prompts == []


def test_the_exact_flag_does_not_leak_into_the_next_plain_ask(env: Env):
    gateway = env.gateway()
    assert isinstance(gateway.ask_device_list_unmasked(request(list_block()), confirmed=ConfirmedDeviceList(LIST_TEXT), profile_id="default", permission=CHOICE, task=env.task()), Answered)
    assert isinstance(gateway.ask(request(list_block()), profile_id="default", permission=CHOICE, task=env.task()), Answered)
    assert SECRET in env.client.prompts[0] and SECRET not in env.client.prompts[1]  # 1回目だけ伏せず、2回目（ふつうの口）は伏せる


def test_the_request_type_is_unchanged(env: Env):
    req = request(list_block())
    assert replace(req, part_name="device_list") == req  # 依頼の型は変えていない（確認した文は別の型で渡す）
