"""REQ-101：AI の一括登録は、確認の画面で一覧の全文（伏せ字なし）を見せてから、確認した文をそのまま送る。LLM は偽、機器は偽の端末。値はすべて架空。

- 確認の前には、見分けの部品にも一覧を読む部品にも、一覧の中身は1文字も渡らない（接続していないタブの短い一覧・添付と文・接続中のタブ）
- ［やめる］なら、何も送らず何も書かない。送り先・送る中身が確認のあとに変わったら、送らない。違う照合値の［送る］は受けない
- 作業記録・監査ログに、一覧の中身（パスワード・ユーザー名の値）は無い。登録した機器にも、パスワードの値は無い
- 一覧でない1行の頼み・調査の道は、今までどおり（一括登録の口を使わない）
"""

from __future__ import annotations

import json

import pytest

from commandpilot.flows import device_register as reg
from commandpilot.gui import app_register
from tests.gui.register_support import CSV_OTHER, OTHER_READING, SECRETS, RegWorld, device_list_reply, reply

USER_VALUES = ("adm-Aa11", "adm-Bb22")
LIST_WITH_USER = f"Hostname,IP,User,PW\nsw-u1,198.51.100.31,{USER_VALUES[0]},{SECRETS[0]}\nsw-u2,198.51.100.32,{USER_VALUES[1]},{SECRETS[1]}\n"
OTHER_VALUES = (*SECRETS, "sw-b1", "srv-b2", "198.51.100.11", "198.51.100.12")  # CSV_OTHER の値


@pytest.fixture
def world(tmp_path):
    made: list[RegWorld] = []

    def make(**options):
        item = RegWorld(tmp_path / f"w{len(made)}", **options)
        made.append(item)
        return item

    yield make
    for item in made:
        item.close()


def no_list_content_in(calls) -> bool:
    text = json.dumps(calls, ensure_ascii=False)
    assert not [value for value in OTHER_VALUES if value in text], [value for value in OTHER_VALUES if value in text]
    return True


def records_of(w: RegWorld) -> str:
    """作業記録と監査ログ（確認の画面以外に残る・出る文）。"""
    others = [e for e in w.rig.screen.events if e["type"] != "ai_ask"]
    return json.dumps({"task": w.task_text(), "audit": w.audit_rows(), "screen": others}, ensure_ascii=False)


# ---------------------------------------------------------------- 確認の前には、一覧の中身を1文字も送らない


@pytest.mark.parametrize(
    "pasted",
    [
        "sw-n1 192.0.2.61\nsw-n2 192.0.2.62",  # 空でない行が2行・アドレスの行が1行以上。依頼の言葉は無い
        "これを追加して\nsw-n1\t192.0.2.61\nsw-n2\t192.0.2.62",
        "Register these devices\nsw-n1,192.0.2.61,pw=Zq-pw-1\nsw-n2,192.0.2.62,pw=Zq-pw-2",
    ],
)
def test_an_unconnected_tab_with_a_short_list_shows_the_whole_text_and_sends_nothing_before_the_confirmation(world, pasted):
    w = world()
    pane = w.pane()
    assert w.start(pane, pasted)["ok"] is True
    card = w.wait_ask(pane, "register_send")
    assert w.brain.calls == []  # 見分けの部品も、一覧を読む部品も、まだ呼ばない
    assert "192.0.2.61" in card["text"] and "192.0.2.62" in card["text"] and "sw-n2" in card["text"]  # 全文が出る
    assert card["profile"] and card["destination"] and card["binding"]
    w.answer(pane, card, card["cancel_value"])
    w.finished(pane)
    assert w.brain.calls == []


def test_a_one_line_request_with_an_address_is_not_a_list_and_asks_no_confirmation_of_the_list(world):
    w = world()
    w.brain.respond["app_action"] = lambda prompt: reply("cannot", reason="接続の頼み")  # 見分けの部品が一括登録と答えないとき（一括登録と答えたときは、送る前の確認が出る）
    pane = w.pane()
    assert w.start(pane, "192.0.2.61 に ssh したい")["ok"] is True
    w.finished(pane)
    assert w.asks(pane, "register_send") == [] and w.brain.of("device_list") == []
    assert w.brain.parts() == ["app_action"]  # 1行の入力は一覧と見なさず、見分けの部品へ送る


@pytest.mark.parametrize("connected", [False, True])
def test_an_attachment_with_a_request_text_is_not_sent_before_the_confirmation(world, connected):
    w = world()
    w.script_list(lambda prompt: device_list_reply("table", reading=OTHER_READING))
    gen = w.connect() if connected else w.pane()
    w.attach(gen, "devices.csv", CSV_OTHER)
    result = w.api.ai_start(gen, "登録して", "default") if connected else w.start(gen, "登録して")
    assert result["ok"] is True
    card = w.wait_ask(gen, "register_send")
    assert no_list_content_in(w.brain.calls) and w.brain.of("device_list") == []  # 添付の中身は、確認の前に1文字も渡らない（見分けには依頼の文だけ）
    assert all(secret in card["text"] for secret in SECRETS) and "パスワード" in card["warning"]  # 全文が出て、注意の1行が出る
    w.send_ok(gen, card)
    w.wait_ask(gen, "register_table")
    [sent] = w.brain.of("device_list")
    assert sent["一覧の中身"] == card["text"]  # 確認で見せた文と、偽の LLM が受け取った一覧が同じ
    assert w.brain.calls[-1][0] == "device_list"


def test_a_list_in_a_connected_tab_with_an_operation_word_shows_the_whole_text_and_sends_nothing_before(world):
    w = world()
    gen = w.connect()
    assert w.api.ai_start(gen, f"登録して\n{LIST_WITH_USER.replace(',', chr(9))}", "default")["ok"] is True
    card = w.wait_ask(gen, "register_send")
    assert w.brain.calls == [] and all(value in card["text"] for value in (*SECRETS, *USER_VALUES))
    w.answer(gen, card, card["cancel_value"])
    w.finished(gen)
    assert w.brain.calls == [] and not any(value in records_of(w) for value in (*SECRETS, *USER_VALUES))


# ---------------------------------------------------------------- やめる・変わった・違う照合値


def test_cancelling_sends_nothing_writes_nothing_and_leaves_no_value_in_the_records(world):
    w = world()
    pane = w.pane()
    before = w.device_names()
    w.attach(pane, "devices.csv", LIST_WITH_USER)
    w.start(pane, "登録して")
    card = w.wait_ask(pane, "register_send")
    assert all(value in card["text"] for value in (*SECRETS, *USER_VALUES))
    w.answer(pane, card, card["cancel_value"])
    w.finished(pane)
    assert w.brain.calls == [] or all(part == "app_action" for part, _ in w.brain.calls)
    assert w.brain.of("device_list") == [] and w.device_names() == before
    assert not any(value in records_of(w) for value in (*SECRETS, *USER_VALUES))
    sends = [r for r in w.audit_rows() if r.get("kind") == "ai_app_action" and r.get("phase") == "send_confirm"]
    assert len(sends) == 1 and sends[0]["outcome"] == "cancelled"


def test_a_send_with_another_binding_is_not_accepted_and_the_right_one_still_works(world):
    w = world()
    w.script_list(lambda prompt: device_list_reply("table", reading=OTHER_READING))
    pane = w.pane()
    w.attach(pane, "devices.csv", CSV_OTHER)
    w.start(pane, "登録して")
    card = w.wait_ask(pane, "register_send")
    wrong = w.answer(pane, card, card["send_value"], "0" * len(card["binding"]))
    assert wrong.get("ok") is not True or w.brain.of("device_list") == []  # 受けないか、受けても送らない
    assert w.brain.of("device_list") == []  # 違う照合値では、送らない
    assert w.send_ok(pane, card)["ok"] is True
    w.wait_ask(pane, "register_table")
    assert len(w.brain.of("device_list")) == 1


def test_a_destination_that_changes_after_the_confirmation_is_not_sent_to(world, monkeypatch):
    w = world()
    w.script_list(lambda prompt: device_list_reply("table", reading=OTHER_READING))
    real = app_register._destination
    state = {"calls": 0}

    def changing(ctx):  # noqa: ANN001, ANN202
        state["calls"] += 1
        found = real(ctx)
        return found if state["calls"] == 1 or found is None else [found[0], found[1], "other.example.test"]  # 確認のときだけ元の送り先。送る直前は別の送り先

    monkeypatch.setattr(app_register, "_destination", changing)
    pane = w.pane()
    w.attach(pane, "devices.csv", CSV_OTHER)
    w.start(pane, "登録して")
    card = w.wait_ask(pane, "register_send")
    w.send_ok(pane, card)
    w.finished(pane)
    assert w.brain.of("device_list") == []  # 確認した送り先と違うので、送らない
    assert any(app_register.TEXT_FINGERPRINT in line for line in w.lines(pane))
    assert w.asks(pane, "register_table") == []


def test_a_text_that_changes_after_the_confirmation_is_not_sent(world, monkeypatch):
    w = world()
    w.script_list(lambda prompt: device_list_reply("table", reading=OTHER_READING))
    real = reg.fingerprint
    state = {"calls": 0}

    def changing(text, destination):  # noqa: ANN001, ANN202
        state["calls"] += 1
        return real(text if state["calls"] == 1 else text + "\n追加の行", destination)  # 確認のときの文と、送る直前の文が違う

    monkeypatch.setattr(reg, "fingerprint", changing)
    pane = w.pane()
    w.attach(pane, "devices.csv", CSV_OTHER)
    w.start(pane, "登録して")
    card = w.wait_ask(pane, "register_send")
    w.send_ok(pane, card)
    w.finished(pane)
    assert w.brain.of("device_list") == []
    assert any(app_register.TEXT_FINGERPRINT in line for line in w.lines(pane))


# ---------------------------------------------------------------- 送ったあと：記録・登録した機器


def test_the_records_have_no_list_value_and_the_registered_devices_have_no_password(world):
    w = world()
    w.script_list(lambda prompt: device_list_reply("table", reading=OTHER_READING))
    pane = w.pane()
    w.attach(pane, "devices.csv", CSV_OTHER)
    w.start(pane, "登録して")
    card = w.wait_ask(pane, "register_send")
    w.send_ok(pane, card)
    table = w.wait_ask(pane, "register_table")
    assert [row["name"] for row in table["rows"]] == ["sw-b1", "srv-b2"]
    w.register(pane, table)
    w.finished(pane)
    text = records_of(w)
    assert not any(secret in text for secret in SECRETS)  # 作業記録・監査ログ・（確認以外の）画面に、パスワードの値は無い
    assert "sw-b1" not in w.task_text() and "198.51.100.11" not in w.task_text()  # 一覧の中身は、作業記録に無い
    saved = w.devices_file.read_text("utf-8")
    assert "sw-b1" in saved and not any(secret in saved for secret in SECRETS)  # 登録した機器に、パスワードの値は無い
    called = [json.loads(line) for path in w.ai.task_files() for line in path.read_text("utf-8").splitlines() if line.strip()]
    parts = [r for r in called if r.get("type") == "part_called" and r["part"]["name"] == "device_list"]
    assert parts and all(r["attachments"][0]["sha256"] and r["attachments"][0]["chars"] for r in parts)  # 名前・文字数・SHA-256 だけ
    audit = [r for r in called if r.get("type") == "app_action_register_list"]  # 一覧の記録（作業記録）
    assert audit and all(r["masked_lines"] == 0 for r in audit)  # 欄の名前は変えない。伏せた行は常に 0
    assert any("パスワード" in " ".join(r["secret_columns"]) or "password" in " ".join(r["secret_columns"]).casefold() for r in audit)  # 注意を出した語（値ではない）


# ---------------------------------------------------------------- 接続していないタブの一覧らしさの境目（空でない行2行以上・区切りかアドレスの行が1行以上）


def test_two_lines_with_exactly_one_line_that_has_a_delimiter_or_an_address_go_to_the_confirmation(world):
    for pasted in ("sw-n1\t192.0.2.61\nsw-n2", "sw-n1 core\nsw-n2 192.0.2.62", "sw-n1;core\nsw-n2"):
        w = world()
        pane = w.pane()
        assert w.start(pane, pasted)["ok"] is True
        card = w.wait_ask(pane, "register_send")
        assert w.brain.calls == [], pasted  # 区切りかアドレスの行がちょうど1行でも、確認の前に何も呼ばない
        assert "sw-n2" in card["text"]
        w.answer(pane, card, card["cancel_value"])
        w.finished(pane)
        assert w.brain.calls == []


@pytest.mark.parametrize("pasted", ["sw-n1 192.0.2.61", "sw-n1\t192.0.2.61", "sw-n1 core\nsw-n2 edge", "登録 core\nsw-n2 edge"])
def test_a_single_line_and_two_lines_without_any_delimiter_or_address_are_not_a_list(world, pasted):
    w = world()
    w.brain.respond["app_action"] = lambda prompt: reply("cannot", reason="一括登録ではない")  # 一括登録と答えたときは、送る前の確認が出る（test_ai_register_one_line.py）
    pane = w.pane()
    assert w.start(pane, pasted)["ok"] is True
    w.finished(pane)
    assert w.asks(pane, "register_send") == []  # 一覧として確認には入らない
    assert [part for part, _ in w.brain.calls][:1] == ["app_action"]  # 今までどおり、見分けの部品へ（そこでは伏せ字がかかる）
    assert w.brain.of("device_list") == []


# ---------------------------------------------------------------- 資格情報ストアの値：一覧には出る・依頼の文と記録には出ない


STORE_SECRET = "Zq-store-secret-77"


def test_a_credential_store_value_is_sent_in_the_list_but_masked_in_the_request_and_in_every_record(world):
    w = world()
    w.script_list(lambda prompt: device_list_reply("table", reading=OTHER_READING))
    assert w.api.credentials_add({"name": "lab", "username": "admin", "auth": "password", "key_file": "", "secret": STORE_SECRET, "enable": ""})["ok"] is True
    pane = w.pane()
    w.attach(pane, "devices.csv", f"装置名,管理IP,機種,備考\nsw-s1,198.51.100.71,IOS,{STORE_SECRET}\nsrv-s2,198.51.100.72,Linux,x\n")
    request = f"登録して（メモ：{STORE_SECRET}）"
    assert w.start(pane, request)["ok"] is True
    card = w.wait_ask(pane, "register_send")
    assert STORE_SECRET in card["text"]  # 一覧の中の値は、確認の文にそのまま出る
    w.send_ok(pane, card)
    table = w.wait_ask(pane, "register_table")
    [sent] = w.brain.of("device_list")
    assert STORE_SECRET in sent["一覧の中身"] and sent["一覧の中身"] == card["text"]  # 偽の LLM が受け取る一覧にも、そのまま入る
    assert STORE_SECRET not in sent["依頼の文"] and "既知の秘密" in sent["依頼の文"]  # 依頼の文は、同じ値を伏せる（資格情報ストアの値を伏せる段が働いている）
    for part, args in w.brain.calls:  # 見分けの部品に送った依頼の文も、同じ値を伏せる（添付つきの頼みは、一括登録かもしれないので、資格情報ストアの値を読む）
        assert STORE_SECRET not in json.dumps(args, ensure_ascii=False) or part == "device_list", part  # 一覧は、device_list の「一覧の中身」にだけ入る
    w.register(pane, table)
    w.finished(pane)
    called = [json.loads(line) for path in w.ai.task_files() for line in path.read_text("utf-8").splitlines() if line.strip()]
    requested = [r for r in called if r.get("type") == "app_action_requested"]
    assert requested and all("既知の秘密" in r["ask"] and STORE_SECRET not in r["ask"] for r in requested)  # 作業記録の依頼の記録
    audited = [r for r in w.audit_rows() if r.get("kind") == "ai_app_action" and r.get("request")]
    assert audited and all(STORE_SECRET not in r["request"] for r in audited)  # 監査ログの依頼の文
    assert STORE_SECRET not in w.task_text() and STORE_SECRET not in json.dumps(w.audit_rows(), ensure_ascii=False)  # 作業記録・監査ログのどこにも無い（LLM の答えの記録も）
    assert STORE_SECRET not in w.devices_file.read_text("utf-8")
