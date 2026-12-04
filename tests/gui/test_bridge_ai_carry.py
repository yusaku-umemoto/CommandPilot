"""前の依頼の資料の引き継ぎ（REQ-74。ADR-0037 決定9）：同じタブで、資料が届きうる送り先が前と全部同じなら、前に確認した資料の文字を次の依頼でも使える。

偽の端末・偽の LLM だけ（窓は開かない）。値はすべて架空。
- 画像は引き継がない。引き継いだ資料も確認の画面を通し、「伏せる／原文」をまた選ぶ（前の選択を既定にしない）
- メモリの中だけ：タブを閉じる・機器が変わると消える。作業記録・監査ログ・.cpconf には入らない
- 札は、使う選択（use_carry）にも結ぶ
"""

from __future__ import annotations

import json

import pytest

from commandpilot.flows.attachments import confirm as cf
from commandpilot.flows.attachments import texts
from commandpilot.flows.attachments.payload import DestinationKey
from commandpilot.gui.ai_pane import AiPane, AiPanes, Carry
from commandpilot.gui.ai_view import full as ai_view_full
from tests.gui.test_bridge_ai_attach import BODY, AttachWorld, attach, brain, doc  # noqa: F401
from tests.pilot_attachments import builders as b

OTHER = "b" * 32
ASK = "web01 を調べてください"
SECRET_FORM = "fakehashfakehashfake"  # doc() の中の、秘密の形の文字（伏せる選択のとき届かない）


def first_request(w: AttachWorld, gen: int, *, raw: bool = True, with_image: bool = True, profile: str | None = None) -> None:
    """資料（文字と画像）を添えて1回目の依頼を送り、終わるのを待つ。"""
    w.device_of(gen).script("ls /var/log", output="nginx\r\n")
    files = [w.file("設計.txt", doc())]
    if with_image:
        files.append(w.file("図.png", b.png()))
    w.add(gen, *files)
    shown = w.preview(gen, raw=raw, profile_id=profile)
    assert shown["ok"], shown
    started = w.api.ai_start(gen, ASK, profile, shown["token"])
    assert started["ok"], started
    w.wait_event("ai_finished")


def carry_of(w: AttachWorld, gen: int) -> list[dict]:
    return w.api._ai.attach_state(w.api._ai_live(gen))["carry"]


def test_the_text_of_the_sent_materials_is_carried_and_images_are_not(attach):
    w = attach(brain=brain())
    gen = w.connect()
    first_request(w, gen)
    rows = carry_of(w, gen)
    assert [row["name"] for row in rows] == ["設計.txt"]  # 画像だけの資料は文字を持たないので、持たない
    assert BODY not in json.dumps(rows, ensure_ascii=False) and rows[0]["chars"] > 0
    pane = w.api._ai.pane(gen)
    assert pane.carry is not None and all(m.carried for m in pane.carry.materials)
    assert not any(hasattr(m, "images") for m in pane.carry.materials)


def test_the_carried_material_can_be_used_in_the_next_request_with_a_new_confirmation(attach):
    w = attach(brain=brain())
    gen = w.connect()
    first_request(w, gen, raw=True)
    w.ai.client.prompts.clear()
    w.device_of(gen).script("ls /var/log", output="nginx\r\n")
    shown = w.preview(gen, use_carry=True)
    assert shown["ok"] and shown["use_carry"] is True
    assert [row["origin"] for row in shown["attachments"]] == ["carried"]
    assert shown["image_count"] == 0  # 画像は、もう一度添付しないと送れない
    assert shown["raw"] is False and shown["default_raw"] is False  # 前に原文を選んでも、既定は REQ-72 の決まり（外部は伏せる）
    assert SECRET_FORM not in shown["prompt"] and BODY in shown["prompt"]
    started = w.api.ai_start(gen, ASK, None, shown["token"], True)
    assert started["ok"], started
    w.wait_event("ai_finished", count=2)
    assert BODY in w.ai.client.prompts[0] and SECRET_FORM not in w.ai.client.prompts[0]
    assert [row["name"] for row in carry_of(w, gen)] == ["設計.txt"]  # 使った資料は、次にも使える


def test_choosing_raw_again_sends_the_original_again(attach):
    w = attach(brain=brain())
    gen = w.connect()
    first_request(w, gen, raw=False)
    w.ai.client.prompts.clear()
    w.device_of(gen).script("ls /var/log", output="nginx\r\n")
    shown = w.preview(gen, raw=True, use_carry=True)
    assert shown["raw"] is True and SECRET_FORM in shown["prompt"]  # 伏せる資料の文字ではなく、確認した原文（伏せ字の前）を持っている
    assert w.api.ai_start(gen, ASK, None, shown["token"], True)["ok"]
    w.wait_event("ai_finished", count=2)
    assert SECRET_FORM in w.ai.client.prompts[0]


def test_starting_with_the_carry_needs_a_ticket_and_without_the_choice_sends_no_material(attach):
    w = attach(brain=brain())
    gen = w.connect()
    first_request(w, gen)
    w.ai.client.prompts.clear()
    refused = w.api.ai_start(gen, ASK, None, None, True)
    assert refused["ok"] is False and refused["code"] == "confirm_required"
    assert w.ai.client.prompts == []
    no_choice = w.api.ai_attach_preview(gen, ASK)  # 使う選択が無く、添付も無い：確認する資料が無い
    assert no_choice["ok"] is False and no_choice["code"] == "no_attachments"
    w.device_of(gen).script("ls /var/log", output="nginx\r\n")
    plain = w.api.ai_start(gen, ASK)  # 資料を使わない始め方（前の資料は消さない）
    assert plain["ok"], plain
    w.wait_event("ai_finished", count=2)
    assert BODY not in w.ai.client.prompts[0]
    assert len(carry_of(w, gen)) == 1  # 資料の無い依頼を送っても、持っている資料は消さない


def test_the_ticket_is_bound_to_the_choice_to_use_the_carry(attach):
    w = attach(brain=brain())
    gen = w.connect()
    first_request(w, gen)
    w.add(gen, w.file("追加.txt", "added body\n"))
    # 札に結んだ選択で作り直して照合する：確認したとおり（前の資料つき）に送られ、引数の use_carry は「札が要るか」だけを決める
    w.ai.client.prompts.clear()
    w.device_of(gen).script("ls /var/log", output="nginx\r\n")
    shown = w.preview(gen, use_carry=True)
    assert [row["origin"] for row in shown["attachments"]] == ["attachment", "carried"]
    assert w.api.ai_start(gen, ASK, None, shown["token"], False)["ok"] is True
    w.wait_event("ai_finished", count=2)
    assert ai_view_full(w.ai.client.prompts[0]) == shown["prompt"] and BODY in w.ai.client.prompts[0]
    # 前の資料を使わない確認の札では、引数が使うと言っても、前の資料は送られない
    w.add(gen, w.file("追加2.txt", "added body 2\n"))
    w.ai.client.prompts.clear()
    w.device_of(gen).script("ls /var/log", output="nginx\r\n")
    shown = w.preview(gen, use_carry=False)
    assert [row["origin"] for row in shown["attachments"]] == ["attachment"]
    assert w.api.ai_start(gen, ASK, None, shown["token"], True)["ok"] is True
    w.wait_event("ai_finished", count=3)
    assert BODY not in w.ai.client.prompts[0] and "added body 2" in w.ai.client.prompts[0]


def test_a_different_destination_profile_does_not_carry_and_says_why(attach):
    w = attach(brain=brain(), profile_ids=("default", OTHER))
    gen = w.connect()
    first_request(w, gen, profile="default")
    only = w.api.ai_attach_preview(gen, ASK, OTHER, use_carry=True)
    assert only["ok"] is False and only["code"] == "carry_unusable"
    assert "送り先（プロファイル・モデル）が前の依頼と違うので、前の資料は使いません" in only["message"] and "依頼の整理" in only["message"]
    assert only["carry_reason"] == only["message"] and len(only["carry"]) == 1
    w.add(gen, w.file("追加.txt", "added body\n"))
    mixed = w.preview(gen, profile_id=OTHER, use_carry=True)  # ほかの資料があれば、前の資料だけ使わずに確認の画面を作る
    assert mixed["ok"] and [row["origin"] for row in mixed["attachments"]] == ["attachment"]
    assert "前の依頼と違う" in mixed["carry_reason"] and mixed["use_carry"] is False
    assert len(carry_of(w, gen)) == 1  # 使わなかっただけ（捨てない）
    same = w.preview(gen, profile_id="default", use_carry=True)
    assert [row["origin"] for row in same["attachments"]] == ["attachment", "carried"] and same["carry_reason"] == ""


def test_a_different_model_does_not_carry(attach):
    w = attach(brain=brain())
    gen = w.connect()
    first_request(w, gen)
    path = w.ai.root / "llm-profiles.json"
    data = json.loads(path.read_text("utf-8"))
    data["profiles"][0]["model"] = "another-model-9"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    result = w.api.ai_attach_preview(gen, ASK, None, use_carry=True)
    assert result["ok"] is False and result["code"] == "carry_unusable" and "前の依頼と違う" in result["message"]


def test_removing_a_carried_material_throws_it_away_at_once(attach):
    w = attach(brain=brain())
    gen = w.connect()
    w.device_of(gen).script("ls /var/log", output="nginx\r\n")
    w.add(gen, w.file("a.txt", doc()), w.file("b.txt", "second body\n"))
    shown = w.preview(gen, raw=False)
    assert w.api.ai_start(gen, ASK, None, shown["token"])["ok"]
    w.wait_event("ai_finished")
    rows = carry_of(w, gen)
    assert [row["name"] for row in rows] == ["a.txt", "b.txt"]
    removed = w.api.ai_carry_remove(gen, rows[0]["key"])
    assert removed["ok"] and [row["name"] for row in removed["carry"]] == ["b.txt"]
    assert w.api.ai_carry_remove(gen, rows[0]["key"])["ok"] is False
    assert w.api.ai_carry_remove(gen, 5)["ok"] is False
    preview = w.preview(gen, use_carry=True)
    assert [row["source"] for row in preview["attachments"]] == [""] and BODY not in preview["prompt"] and "second body" in preview["prompt"]
    last = w.api.ai_carry_remove(gen, removed["carry"][0]["key"])
    assert last["carry"] == [] and w.api._ai.pane(gen).carry is None
    assert w.api.ai_attach_preview(gen, ASK, None, use_carry=True)["code"] == "no_attachments"


def test_closing_the_tab_throws_the_carry_away(attach):
    w = attach(brain=brain())
    gen = w.connect()
    first_request(w, gen)
    assert carry_of(w, gen)
    w.api._ai.forget(gen)  # タブを閉じる・切れる
    assert w.api._ai.pane(gen) is None
    again = w.connect()
    assert carry_of(w, again) == []


def test_a_different_device_throws_the_carry_away_and_says_why(attach):
    w = attach(brain=brain())
    gen = w.connect()
    first_request(w, gen)
    pane = w.api._ai.pane(gen)
    pane.carry = Carry(pane.carry.materials, pane.carry.destinations, "another-device")
    result = w.api.ai_attach_preview(gen, ASK, None, use_carry=True)
    assert result["ok"] is False and result["code"] == "carry_unusable" and texts.CARRY_DEVICE_CHANGED in result["message"]
    assert pane.carry is None and carry_of(w, gen) == []


def test_the_carry_is_in_no_record_no_audit_log_and_no_config_file(attach):
    w = attach(brain=brain())
    gen = w.connect()
    first_request(w, gen)
    w.ai.client.prompts.clear()
    w.device_of(gen).script("ls /var/log", output="nginx\r\n")
    shown = w.preview(gen, use_carry=True)
    started = w.api.ai_start(gen, ASK, None, shown["token"], True)
    assert started["ok"]
    task_id = started["task_id"]  # 2回目の作業の ID（作業の ID は秒＋乱数なので、同じ秒の2つの作業は並びで見分けられない）
    w.wait_event("ai_finished", count=2)  # 流れが終わり、作業記録・監査ログを書き終えてから送る知らせ
    # 設定の書き出し（.cpconf）の材料は、設定のフォルダのファイル（config.toml・devices.json など）だけ。そこにも、データのフォルダにも、本文は無い
    texts_found = {str(p): p.read_bytes() for p in w.ai.root.rglob("*") if p.is_file()}
    assert any(name.endswith("config.toml") for name in texts_found) and any(name.endswith("devices.json") for name in texts_found)
    for name, data in texts_found.items():
        assert BODY.encode() not in data, name  # 作業記録・監査ログ・設定のどこにも、本文は入らない
        assert SECRET_FORM.encode() not in data, name
    rows = [json.loads(line) for line in (w.ai.root / "data" / "audit" / "audit.jsonl").read_text("utf-8").splitlines() if "llm_attachments_sent" in line]
    [row] = [row for row in rows if row["task_id"] == task_id]  # 2回目の作業の行（最後の行ではなく、作業の ID で特定する）
    documents = row["payload"]["documents"]
    assert documents[0]["carried"] is True and documents[0]["origin"] == "attachment"  # 引き継ぎで送ったことは、名前・SHA-256 と一緒に残る
    record = w.ai.locations.data_dir / "tasks" / f"{task_id}.jsonl"
    received = [line for line in record.read_text("utf-8").splitlines() if "attachments_received" in line]
    assert len(received) == 1 and json.loads(received[0])["documents"][0]["carried"] is True


# --- 送り先の比べ方（確認の画面を作る前の確かめ）---


def destination(part: str, profile: str = "default", model: str = "m1") -> cf.Destination:
    return cf.Destination(DestinationKey(part, profile, model), "fast", profile, "anthropic-messages", False, True)


def pane_with_carry(materials, destinations, device="core1") -> AiPane:
    pane = AiPane(1, lambda event: None)
    pane.carry = Carry(tuple(materials), tuple(destinations), device)
    return pane


class T:
    device_name = "core1"
    gen = 1


@pytest.fixture
def material():
    from commandpilot.flows.attachments.payload import Material

    return Material("a:x", "attachment", "メモ.txt", "text", "0" * 64, "raw", "masked", 1, "", 0, "", "", True)


def test_same_destinations_are_usable_and_any_difference_is_not(material):
    panes = AiPanes(lambda event: None, None, None)
    base = [destination("intake"), destination("next_step"), destination("report")]
    pane = pane_with_carry([material], [d.key for d in base])
    carried, reason = panes._carry_extra(pane, T(), base, True)  # noqa: SLF001
    assert carried == (material,) and reason == ""
    carried, reason = panes._carry_extra(pane, T(), base, False)  # noqa: SLF001 - 使う選択でなければ足さない（理由も空）
    assert carried == () and reason == "" and pane.carry is not None
    changes = {
        "profile": ([destination("intake", "other"), base[1], base[2]], "依頼の整理"),
        "model": ([base[0], destination("next_step", model="m2"), base[2]], "次のコマンド選定"),
        "part": ([base[0], base[2]], "次のコマンド選定"),  # 部品ごとの設定で、送り先の部品が減った・増えた
        "more": ([*base, destination("read_output")], "出力の読み取り"),
    }
    for name, (now, label) in changes.items():
        carried, reason = panes._carry_extra(pane, T(), now, True)  # noqa: SLF001
        assert carried == () and texts.CARRY_DESTINATION_CHANGED in reason, name
        assert "違う処理" in reason and pane.carry is not None, name
    assert pane.carry_reason.startswith(texts.CARRY_DESTINATION_CHANGED)
    carried, reason = panes._carry_extra(pane, T(), base, True)  # noqa: SLF001 - また同じ送り先に戻れば使える（理由は消える）
    assert carried == (material,) and reason == "" and pane.carry_reason == ""


def test_the_names_of_the_differing_parts_are_in_the_reason(material):
    from commandpilot.flows.role_profiles import part_label

    panes = AiPanes(lambda event: None, None, None)
    base = [destination("intake"), destination("next_step"), destination("report")]
    pane = pane_with_carry([material], [d.key for d in base])
    _carried, reason = panes._carry_extra(pane, T(), [destination("intake", "x"), base[1], destination("report", "y")], True)  # noqa: SLF001
    assert f"「{part_label('intake')}」" in reason and f"「{part_label('report')}」" in reason and f"「{part_label('next_step')}」" not in reason
