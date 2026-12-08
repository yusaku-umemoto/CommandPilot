"""REQ-102：AI の一括登録で、表は送る前の確認の画面で送る列を選べる。画像の一覧も読める。LLM は偽、機器は偽の端末。値はすべて架空。

- 表（CSV・xlsx・貼り付けた表）：初めは全部の列が選ばれ、送る文に全部の列が入る。パスワード・ユーザー名らしい列に注意の印が出る
- 列を外すと、送る文・偽の LLM が受け取る文・登録の案のどれにも、その見出しも値も無い。選び直したら確認し直し（古い照合値・古いカードの［送る］は受けない）。全部外すと送れない
- 画像：確認の画面に画像・送り先・「画像には伏せ字が効きません」が出る。［送る］の後、偽の LLM が確認で見せたバイト列と同じ画像を1枚受け取る（メタデータは除かれている）。
  行の案は確かめの表に画像と一緒に出る。画像を送れない接続の形式では、理由を出して、確認も送信もしない
- 作業記録・監査ログに、一覧の値・画像の中身は無い。外した列の名前と、画像の名前・大きさ・SHA-256 はある
"""

from __future__ import annotations

import base64
import hashlib
import io
import json

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from commandpilot.gui import app_register
from tests.gui.register_support import RegWorld, device_list_reply, table_reading

PW_VALUES = ("hunter2-secret", "pw-zzz-top")
USER_VALUES = ("adm-Aa11", "adm-Bb22")
LIST_CSV = f"Hostname,IP,User,PW\nsw-u1,198.51.100.31,{USER_VALUES[0]},{PW_VALUES[0]}\nsw-u2,198.51.100.32,{USER_VALUES[1]},{PW_VALUES[1]}\n"
ALL_VALUES = (*PW_VALUES, *USER_VALUES)
READING = table_reading(columns=[{"role": "name", "column": 1}, {"role": "host", "column": 2}], platform_values=[], platform_default="linux")
METADATA = "TEST-META-Zq9-secret-comment"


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


def card_columns(card: dict) -> list[dict]:
    return [column for sheet in card["columns"] for column in sheet["columns"]]


def records_of(w: RegWorld) -> str:
    """作業記録と監査ログ（確認の画面以外に残る・出る文）。"""
    others = [e for e in w.rig.screen.events if e["type"] != "ai_ask"]
    return json.dumps({"task": w.task_text(), "audit": w.audit_rows(), "screen": others}, ensure_ascii=False)


def start_list(w: RegWorld, content: str = LIST_CSV, name: str = "devices.csv") -> tuple[int, dict]:
    w.script_list(lambda prompt: device_list_reply("table", reading=READING))
    pane = w.pane()
    w.attach(pane, name, content)
    assert w.start(pane, "登録して")["ok"] is True
    return pane, w.wait_ask(pane, "register_send")


# ---------------------------------------------------------------- 初めは全部の列・注意の印


def test_every_column_is_selected_at_first_and_the_whole_text_has_every_column_and_the_password_and_user_columns_have_marks(world):
    w = world()
    pane, card = start_list(w)
    columns = card_columns(card)
    assert [column["header"] for column in columns] == ["Hostname", "IP", "User", "PW"] and all(column["selected"] for column in columns)
    assert [column["example"] for column in columns] == ["sw-u1", "198.51.100.31", USER_VALUES[0], PW_VALUES[0]]
    assert [bool(column["warning"]) for column in columns] == [False, False, True, True]  # User・PW の列だけ、注意の印と1行の説明
    assert all(word in card["text"] for word in ("Hostname", "IP", "User", "PW", *ALL_VALUES))
    assert card["image"] is None and card["reason"] == "" and "チェックを外してください" in card["send_note"]
    w.send_ok(pane, card)
    w.wait_ask(pane, "register_table")
    [sent] = w.brain.of("device_list")
    assert sent["一覧の中身"] == card["text"]  # 確認で見せた文と、偽の LLM が受け取った一覧が同じ（全部の列）


def test_a_tab_pasted_table_has_the_column_choice_too(world):
    w = world()
    w.script_list(lambda prompt: device_list_reply("table", reading=READING))
    pane = w.pane()
    pasted = "登録して\n" + LIST_CSV.replace(",", "\t")
    assert w.start(pane, pasted)["ok"] is True
    card = w.wait_ask(pane, "register_send")
    assert [column["header"] for column in card_columns(card)] == ["Hostname", "IP", "User", "PW"] and all(value in card["text"] for value in ALL_VALUES)
    w.reselect(pane, card, [[1, 4]])
    again = w.wait_ask(pane, "register_send", 2)
    assert "PW" not in again["text"] and not any(value in again["text"] for value in PW_VALUES) and USER_VALUES[0] in again["text"]


def test_an_xlsx_table_has_the_column_choice_too(world):
    from openpyxl import Workbook

    w = world()
    w.script_list(lambda prompt: device_list_reply("table", reading=READING))
    book = Workbook()
    for row in (["Hostname", "IP", "PW"], ["sw-x1", "198.51.100.41", PW_VALUES[0]], ["sw-x2", "198.51.100.42", PW_VALUES[1]]):
        book.active.append(row)
    buffer = io.BytesIO()
    book.save(buffer)
    pane = w.pane()
    w.attach(pane, "devices.xlsx", buffer.getvalue())
    assert w.start(pane, "登録して")["ok"] is True
    card = w.wait_ask(pane, "register_send")
    assert [column["header"] for column in card_columns(card)] == ["Hostname", "IP", "PW"] and PW_VALUES[0] in card["text"]
    w.reselect(pane, card, [[1, 3]])
    again = w.wait_ask(pane, "register_send", 2)
    assert PW_VALUES[0] not in again["text"] and "sw-x1" in again["text"]


# ---------------------------------------------------------------- 外した列は送らない・登録にも使わない


def test_an_excluded_column_is_in_none_of_the_text_the_llm_prompt_or_the_proposal_and_the_registered_devices(world):
    w = world()
    pane, first = start_list(w)
    w.reselect(pane, first, [[1, 3], [1, 4]])  # User・PW を外す
    card = w.wait_ask(pane, "register_send", 2)
    assert card["id"] != first["id"] and card["binding"] != first["binding"] and card["binding"]
    assert [column["selected"] for column in card_columns(card)] == [True, True, False, False]  # 外した列は、チェックなしで出る
    assert not any(word in card["text"] for word in ("User", "PW", *ALL_VALUES)) and "sw-u1" in card["text"] and "198.51.100.31" in card["text"]
    assert w.brain.of("device_list") == []  # 選び直しだけでは、何も送らない
    w.send_ok(pane, card)
    table = w.wait_ask(pane, "register_table")
    [sent] = w.brain.of("device_list")
    assert sent["一覧の中身"] == card["text"]  # 確認で見せた文と、偽の LLM が受け取った一覧が同じ
    prompts = json.dumps(w.brain.calls, ensure_ascii=False)
    assert not any(word in prompts for word in (*ALL_VALUES, "PW", "adm-")), "外した列の見出しも値も、偽の LLM へ渡らない"
    assert not any(value in json.dumps(table, ensure_ascii=False) for value in ALL_VALUES)  # 登録の案（確かめの表）にも無い
    assert sorted(row["name"] for row in table["rows"]) == ["sw-u1", "sw-u2"] and sorted(row["host"] for row in table["rows"]) == ["198.51.100.31", "198.51.100.32"]
    w.register(pane, table)
    w.finished(pane)
    assert w.device_names()[-2:] == ["sw-u1", "sw-u2"] or {"sw-u1", "sw-u2"} <= set(w.device_names())
    assert not any(value in w.devices_file.read_text("utf-8") for value in ALL_VALUES)
    assert not any(value in records_of(w) for value in ALL_VALUES)


def test_the_columns_are_renumbered_so_that_the_llm_reading_points_at_the_columns_that_were_sent(world):
    """元の2列目（PW）を外すと、AI の読み方の 2 列目は IP。パスワードの値が名前・ホストに入らない。"""
    w = world()
    content = f"Hostname,PW,IP\nsw-r1,{PW_VALUES[0]},198.51.100.51\nsw-r2,{PW_VALUES[1]},198.51.100.52\n"
    pane, first = start_list(w, content)
    w.reselect(pane, first, [[1, 2]])
    card = w.wait_ask(pane, "register_send", 2)
    w.send_ok(pane, card)
    table = w.wait_ask(pane, "register_table")
    assert sorted(row["host"] for row in table["rows"]) == ["198.51.100.51", "198.51.100.52"]
    assert not any(value in json.dumps(table, ensure_ascii=False) for value in PW_VALUES)


def test_the_selection_can_be_changed_back_and_forth_and_the_binding_follows_the_choice(world):
    w = world()
    pane, first = start_list(w)
    w.reselect(pane, first, [[1, 4]])
    second = w.wait_ask(pane, "register_send", 2)
    w.reselect(pane, second, [])  # 全部の列を送る形に戻す
    third = w.wait_ask(pane, "register_send", 3)
    assert third["text"] == first["text"] and third["binding"] == first["binding"] != second["binding"]  # 同じ選びなら、同じ文・同じ照合値
    assert all(column["selected"] for column in card_columns(third))


# ---------------------------------------------------------------- 選び直したら確認し直し


def test_a_send_with_the_old_card_or_the_old_binding_is_not_accepted_after_the_selection_changed(world):
    w = world()
    pane, first = start_list(w)
    w.reselect(pane, first, [[1, 4]])
    second = w.wait_ask(pane, "register_send", 2)
    old_card = w.send_ok(pane, first)  # 古いカードの［送る］
    assert old_card["ok"] is False
    old_binding = w.answer(pane, second, second["send_value"], first["binding"])  # 新しいカードに、古い照合値
    assert old_binding["ok"] is False
    none_binding = w.answer(pane, second, second["send_value"], None)
    assert none_binding["ok"] is False
    assert w.brain.of("device_list") == []  # どれも送らない
    assert w.send_ok(pane, second)["ok"] is True  # 新しい確認の［送る］だけが、送る
    w.wait_ask(pane, "register_table")
    [sent] = w.brain.of("device_list")
    assert "PW" not in sent["一覧の中身"] and PW_VALUES[0] not in sent["一覧の中身"]


def test_a_reselection_outside_the_shown_columns_is_refused_and_the_card_stays(world):
    w = world()
    pane, card = start_list(w)
    for bad in ([[1, 9]], [[2, 1]], [[1, 1], [1, 1]], [[True, 1]], [["1", 1]]):
        assert w.reselect(pane, card, bad)["ok"] is False
    assert w.brain.of("device_list") == [] and len(w.asks(pane, "register_send")) == 1


def test_a_fingerprint_that_does_not_match_the_confirmed_columns_is_not_sent(world, monkeypatch):
    """確認のあと、送る直前に作り直した指紋が、確認で見せた選び（外した列）と合わなければ送らない。"""
    from commandpilot.flows import device_register as reg

    w = world()
    w.script_list(lambda prompt: device_list_reply("table", reading=READING))
    real = reg.fingerprint
    seen: list[tuple] = []

    def watching(text, destination, **kwargs):
        seen.append((text, tuple(kwargs.get("excluded", ()))))
        return real(text, destination, **kwargs) if len(seen) <= 2 else real(text, destination)  # 送る直前（3回目）は、外した列を含めない指紋になってしまう（食い違い）

    monkeypatch.setattr(app_register.reg, "fingerprint", watching)
    pane = w.pane()
    w.attach(pane, "devices.csv", LIST_CSV)
    w.start(pane, "登録して")
    first = w.wait_ask(pane, "register_send")
    w.reselect(pane, first, [[1, 4]])
    second = w.wait_ask(pane, "register_send", 2)
    w.send_ok(pane, second)
    w.finished(pane)
    assert w.brain.of("device_list") == [] and any("変わった" in line for line in w.lines(pane))


# ---------------------------------------------------------------- 全部外すと送れない


def test_excluding_every_column_shows_a_reason_and_cannot_be_sent(world):
    w = world()
    pane, first = start_list(w)
    w.reselect(pane, first, [[1, 1], [1, 2], [1, 3], [1, 4]])
    card = w.wait_ask(pane, "register_send", 2)
    assert "送る列がありません" in card["reason"] and card["binding"] == "" and card["text"] == ""
    assert w.send_ok(pane, card)["ok"] is False  # 照合値が空なので、［送る］は受けない
    assert w.answer(pane, card, card["send_value"], first["binding"])["ok"] is False  # 前の照合値でも受けない
    assert w.brain.of("device_list") == []
    w.reselect(pane, card, [[1, 3], [1, 4]])  # 選び直せば、また送れる
    again = w.wait_ask(pane, "register_send", 3)
    assert again["reason"] == "" and again["binding"] and "sw-u1" in again["text"]
    w.answer(pane, again, again["cancel_value"])
    w.finished(pane)
    assert w.brain.of("device_list") == []


# ---------------------------------------------------------------- 記録


def test_the_records_hold_the_excluded_column_names_but_no_values(world):
    w = world()
    pane, first = start_list(w)
    w.reselect(pane, first, [[1, 3], [1, 4]])
    card = w.wait_ask(pane, "register_send", 2)
    w.send_ok(pane, card)
    table = w.wait_ask(pane, "register_table")
    w.register(pane, table)
    w.finished(pane)
    sends = [r for r in w.audit_rows() if r.get("kind") == "ai_app_action" and r.get("phase") == "send_confirm"]
    assert len(sends) == 1 and sends[0]["outcome"] == "sent" and sends[0]["excluded_columns"] == ["シート 1・列 3「User」", "シート 1・列 4「PW」"]
    assert "image" not in sends[0]
    listed = [r for r in w.ai.task_files() for r in [json.loads(line) for line in r.read_text("utf-8").splitlines()] if r["type"] == "app_action_register_list"]
    assert listed and listed[0]["excluded_columns"] == ["シート 1・列 3「User」", "シート 1・列 4「PW」"] and listed[0]["sent"] is True
    assert not any(value in records_of(w) for value in ALL_VALUES)
    others = [r for r in w.audit_rows() if r.get("kind") == "ai_app_action" and r.get("phase") != "send_confirm"]
    assert others and all("excluded_columns" not in r and "image" not in r for r in others)  # 足すのは、送る前の確認の記録だけ


def test_a_value_in_a_headerless_table_is_never_recorded_as_the_name_of_an_excluded_column(world):
    w = world()
    content = f"sw-h1,{PW_VALUES[0]},198.51.100.61\nsw-h2,{PW_VALUES[1]},198.51.100.62\n"
    pane, first = start_list(w, content)
    w.reselect(pane, first, [[1, 2]])
    card = w.wait_ask(pane, "register_send", 2)
    w.answer(pane, card, card["cancel_value"])
    w.finished(pane)
    sends = [r for r in w.audit_rows() if r.get("kind") == "ai_app_action" and r.get("phase") == "send_confirm"]
    assert sends[0]["excluded_columns"] == ["シート 1・列 2"]
    assert not any(value in records_of(w) for value in (*PW_VALUES, "sw-h1"))


def test_the_excluded_column_name_is_masked_with_the_values_of_the_credential_store(world, monkeypatch):
    """見出しの文字にも、資格情報ストアの値を含めた伏せ字をかける（見出しに、ストアの値と同じ文字があっても、記録には残らない）。"""
    from commandpilot.gui.bridge import Api

    secret = "Zq-store-secret-77"
    monkeypatch.setattr(Api, "_app_known_secrets", lambda self: (secret,))  # 資格情報ストアの値（偽）。世界を作る前に差し替える（作るときに口が結ばれる）
    w = world()
    content = f"Hostname,IP,{secret}\nsw-m1,198.51.100.71,x\n"
    pane, first = start_list(w, content)
    w.reselect(pane, first, [[1, 3]])
    card = w.wait_ask(pane, "register_send", 2)
    w.answer(pane, card, card["cancel_value"])
    w.finished(pane)
    assert secret not in records_of(w)


# ---------------------------------------------------------------- 画像


def png_with_metadata() -> bytes:
    info = PngInfo()
    info.add_text("Comment", METADATA)
    info.add_text("Author", METADATA)
    buffer = io.BytesIO()
    Image.new("RGB", (80, 60), (30, 140, 90)).save(buffer, "PNG", pnginfo=info)
    return buffer.getvalue()


def jpeg_with_metadata() -> bytes:
    exif = Image.Exif()
    exif[0x010E] = METADATA  # ImageDescription
    exif[0x013B] = METADATA  # Artist
    buffer = io.BytesIO()
    Image.new("RGB", (80, 60), (30, 140, 90)).save(buffer, "JPEG", exif=exif, comment=METADATA.encode())
    return buffer.getvalue()


IMAGE_ROWS = [
    {"name": "sw-i1", "host": "198.51.100.81", "kind": "ssh", "platform": "linux", "folder": "東京/新館"},
    {"name": "", "host": "198.51.100.82", "kind": "ssh", "platform": "linux", "folder": "東京/新館"},
    {"name": "sw-i3", "host": "198.51.100.83", "kind": "ssh", "platform": "cisco-ios", "folder": "東京/新館"},
]


def decoded(url: str) -> bytes:
    assert url.startswith("data:image/") and ";base64," in url
    return base64.b64decode(url.split(";base64,", 1)[1])


@pytest.mark.parametrize("name, make", [("rack-front.png", png_with_metadata), ("rack-front.jpg", jpeg_with_metadata)])
def test_an_image_list_shows_the_image_and_sends_the_same_bytes_without_metadata_and_the_rows_come_back_in_the_table(world, name, make):
    original = make()
    assert METADATA.encode() in original  # 試験用のメタデータが、元の画像に入っている
    w = world(image_profile=True)
    w.script_list(lambda prompt: device_list_reply("rows", rows=IMAGE_ROWS))
    pane = w.pane()
    w.attach(pane, name, original)
    assert w.start(pane, "東京/新館 に登録して")["ok"] is True
    card = w.wait_ask(pane, "register_send")
    assert w.brain.of("device_list") == [] and not any(w.ai.client.images)  # 確認の前に、画像は1枚も送らない
    image = card["image"]
    assert image and image["warning"] == "画像には伏せ字が効きません。画像に写っているものはそのまま送ります"
    assert card["destination"] and card["profile"] and card["columns"] == [] and name not in card["text"] and "画像1枚" in card["text"]
    shown = decoded(image["data_url"])  # 確認の画面で見せるバイト列
    assert METADATA.encode() not in shown and shown != original  # メタデータを除いて作り直した後のもの
    assert hashlib.sha256(shown).hexdigest() == image["sha256"] and image["bytes"] == len(shown)
    w.send_ok(pane, card)
    table = w.wait_ask(pane, "register_table")
    [images] = [item for item in w.ai.client.images if item]
    assert len(images) == 1 and images[0].data == shown and METADATA.encode() not in images[0].data  # 偽の LLM が受け取った画像は、確認で見せたバイト列と同じ
    with Image.open(io.BytesIO(images[0].data)) as sent:
        assert not (set(sent.info) & {"Comment", "Author", "exif", "comment"})
    [list_part] = w.brain.of("device_list")
    assert list_part["一覧の中身"] == card["text"] and name not in json.dumps(list_part, ensure_ascii=False)
    # 行の案が、画像と一緒に確かめの表に出る。名前が空の行は登録しない行
    assert table["image"]["data_url"] == image["data_url"] and "画像から読んだ行です" in table["image_note"] and "見比べて" in table["image_note"]
    assert [row["name"] for row in table["rows"]] == ["sw-i1", "sw-i3"] and all(row["checked"] and not row["flagged"] for row in table["rows"])  # 初めから選んだ状態
    reasons = {item["row"]: item["reason"] for item in table["not_imported"]}
    assert list(reasons) == [2] and "名前が画像から読み取れなかった" in reasons[2]
    w.register(pane, table)
    w.finished(pane)
    assert "sw-i1" in w.device_names()


def test_the_records_of_an_image_list_hold_only_the_name_the_size_and_the_sha256(world):
    original = png_with_metadata()
    w = world(image_profile=True)
    w.script_list(lambda prompt: device_list_reply("rows", rows=IMAGE_ROWS))
    pane = w.pane()
    w.attach(pane, "rack-front.png", original)
    w.start(pane, "東京/新館 に登録して")
    card = w.wait_ask(pane, "register_send")
    shown = decoded(card["image"]["data_url"])
    w.send_ok(pane, card)
    table = w.wait_ask(pane, "register_table")
    w.register(pane, table)
    w.finished(pane)
    digest = hashlib.sha256(shown).hexdigest()
    sends = [r for r in w.audit_rows() if r.get("kind") == "ai_app_action" and r.get("phase") == "send_confirm"]
    assert sends[0]["image"] == [{"name": "rack-front.png", "bytes": len(shown), "width": card["image"]["width"], "height": card["image"]["height"], "sha256": digest}]
    assert "excluded_columns" not in sends[0]
    listed = [row for path in w.ai.task_files() for row in [json.loads(line) for line in path.read_text("utf-8").splitlines()] if row["type"] == "app_action_register_list"]
    assert listed[0]["image"] == {"name": "rack-front.png", "bytes": len(shown), "width": card["image"]["width"], "height": card["image"]["height"], "sha256": digest}
    everything = records_of(w)
    assert METADATA not in everything and base64.b64encode(shown).decode()[:40] not in everything and shown.hex()[:40] not in everything  # 画像の中身は残らない
    part_called = [row for path in w.ai.task_files() for row in [json.loads(line) for line in path.read_text("utf-8").splitlines()] if row["type"] == "part_called"]
    assert any(row.get("images") == {"count": 1, "sha256": [digest]} for row in part_called)  # 関所の記録：枚数と SHA-256 だけ


def test_an_image_is_not_sent_to_a_connection_format_that_cannot_send_images_and_nothing_is_confirmed_or_sent(world):
    w = world()  # 既定の偽のプロファイルは CLI の形式（画像を送れない）
    w.script_list(lambda prompt: device_list_reply("rows", rows=IMAGE_ROWS))
    pane = w.pane()
    w.attach(pane, "rack-front.png", png_with_metadata())
    before = w.device_names()
    assert w.start(pane, "東京/新館 に登録して")["ok"] is True
    w.finished(pane)
    lines = w.lines(pane)
    assert any("画像を送れない形式" in line and "何も送っていません" in line and "偽の LLM" in line for line in lines), lines
    assert w.asks(pane, "register_send") == [] and w.asks(pane, "register_table") == []  # 確認も出さない
    assert w.brain.of("device_list") == [] and not any(w.ai.client.images) and w.device_names() == before
    assert not [r for r in w.audit_rows() if r.get("phase") == "send_confirm"]
    refused = [row for path in w.ai.task_files() for row in [json.loads(line) for line in path.read_text("utf-8").splitlines()] if row["type"] == "app_action_register_result"]
    assert refused and refused[-1]["outcome"] == "refused"
    assert not any(row["type"] == "app_action_register_list" for path in w.ai.task_files() for row in [json.loads(line) for line in path.read_text("utf-8").splitlines()])  # 「断った」とだけ残す


def test_an_unreadable_image_is_refused_and_nothing_is_sent(world):
    w = world(image_profile=True)
    pane = w.pane()
    result = w.api.ai_attach_file(pane, "broken.png", base64.b64encode(b"not an image at all").decode("ascii"))
    assert result["ok"] is True and result["results"][0]["ok"] is False  # 読めない画像は、添付の段階で断られる
    w.start(pane, "登録して")
    w.finished(pane)
    assert w.asks(pane, "register_send") == [] and w.brain.of("device_list") == []
