"""ブリッジの資料の添付の口（REQ-72・REQ-75。gui/bridge.py の ai_attach_*・ai_start の札）。

偽の端末（機器）・偽の LLM だけを使う（窓は開かない）。値はすべて架空。資料は、依頼の欄へのドラッグ・貼り付けで足す（画面の JS が読んだ名前と中身〔base64〕を ai_attach_file へ。REQ-75）。
- ファイルのパスは、画面から受けず、画面へも返さない（読んだ中身だけを Python の側に持つ）
- 添付があると、始めるには確認の画面の札が要る。札は1回だけ・10分・出してから1秒は受けない・内容や送り先が変わると使えない
- 確認の画面の文・画像と、偽の LLM に届いたものが同じ。キャンセルしたら何も送らない
"""

from __future__ import annotations

import base64
import inspect
import json
from pathlib import Path

import pytest

from commandpilot.flows.attachments import confirm as cf
from commandpilot.gui import ai_view
from commandpilot.gui.bridge import PUBLIC_NAMES, Api
from commandpilot.safety.audit import read_audit_log
from commandpilot.llm.gateway.fake import _FakeKeyring, write_fake_profiles
from tests.flows.attachments.support import in_process
from tests.flows.investigate_support import Brain, plan, sufficient
from tests.gui.test_bridge_ai import World
from tests.pilot_attachments import builders as b

BODY = "UNIQUE-BODY-PHRASE-9921"
NAMES = ("ai_attach_file", "ai_attach_remove", "ai_attach_options", "ai_attach_preview", "ai_attach_cancel")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class AttachWorld(World):
    """World に、速い読み取り・動かせる時計を付ける。ファイルは、画面の JS の代わりに、ここで読んで名前と中身を ai_attach_file へ渡す。"""

    def __init__(self, tmp_path: Path, **options) -> None:
        super().__init__(tmp_path, **options)
        self.files_dir = tmp_path / "docs"
        self.files_dir.mkdir()
        self.clock = Clock()
        self.ai.hooks.attachment_extractor = in_process
        self.ai.hooks.confirm_clock = self.clock

    def use_api_profile(self) -> None:
        """偽のプロファイルを、画像を送れる API の形式にする（偽の接続を差し込むので、どこへも送らない）。"""
        write_fake_profiles(self.ai.root / "llm-profiles.json", "anthropic-messages")
        self.ai.hooks.key_loader = lambda: _FakeKeyring

    def file(self, name: str, data: bytes | str) -> str:
        path = self.files_dir / name
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        return str(path)

    def add(self, gen: int, *paths: str) -> dict:
        """ファイルを1つずつ ai_attach_file へ渡し、結果を1つにまとめる（画面の JS と同じ。最初の失敗の答え〔タブが無い・動いている最中〕は、そのまま返す）。"""
        results: list[dict] = []
        last: dict = {"ok": True, "attachments": []}
        for path in paths:
            place = Path(path)
            try:
                data = base64.b64encode(place.read_bytes()).decode("ascii")
            except OSError:
                results.append({"name": place.name, "ok": False, "text": "ファイルを読めませんでした", "code": "read_failed"})
                continue
            last = self.api.ai_attach_file(gen, place.name, data)
            if not last.get("ok"):
                return last
            results.extend(last["results"])
        return {"ok": True, "results": results, "attachments": last["attachments"]}

    def preview(self, gen: int, ask: str = "web01 を調べてください", **more) -> dict:
        result = self.api.ai_attach_preview(gen, ask, **more)
        self.clock.now += 2  # 出してから1秒はたった
        return result


@pytest.fixture
def attach(tmp_path):
    made: list[AttachWorld] = []

    def make(**options):
        item = AttachWorld(tmp_path / f"w{len(made)}", **options)
        made.append(item)
        return item

    yield make
    for item in made:
        item.close()


def doc(extra: str = "") -> str:
    return f"hostname web01\nenable secret 5 $1$abcd$fakehashfakehashfake\nnote {BODY}\n{extra}"


def brain() -> Brain:
    return Brain(plans=[plan("ls /var/log"), sufficient()])


# --- 口の形 ---


def test_the_five_doors_are_public_and_never_take_a_path_from_the_screen():
    for name in NAMES:
        assert name in PUBLIC_NAMES and callable(getattr(Api, name))
        parameters = inspect.signature(getattr(Api, name)).parameters
        assert not {"path", "paths", "file", "filename", "content"} & set(parameters), name
    assert list(inspect.signature(Api.ai_attach_file).parameters) == ["self", "gen", "name", "data"]  # 名前と中身（base64）だけ。パスは無い
    assert "ai_attach_add" not in PUBLIC_NAMES and not hasattr(Api, "ai_attach_add")  # 「資料を添付…」のファイルを選ぶ窓の口は無い
    assert len(PUBLIC_NAMES) == 132  # REQ-86：AI に戻す＋会話の4つの口を足した
    assert "token" in inspect.signature(Api.ai_start).parameters


# --- 足す・外す・範囲 ---


def test_adding_several_files_returns_a_summary_with_no_path_or_body(attach):
    w = attach(brain=brain())
    gen = w.connect()
    paths = [w.file("設計.txt", doc()), w.file("図.png", b.png()), w.file("memo.csv", "host,note\nsw1,x\n")]
    result = w.add(gen, *paths)
    assert result["ok"] and [row["ok"] for row in result["results"]] == [True, True, True]
    assert [row["name"] for row in result["attachments"]] == ["設計.txt", "図.png", "memo.csv"]
    dumped = json.dumps(result, ensure_ascii=False)
    assert str(w.files_dir) not in dumped and BODY not in dumped  # パスも本文も返さない
    first, image, csv = result["attachments"]
    assert (first["kind"], image["kind"], csv["kind"]) == ("text", "image", "csv")
    assert image["thumbnails"][0].startswith("data:image/")  # 縮小画像（data: の URL）
    again = w.add(gen, w.file("もう1つ.txt", "another\n"))  # 何回でも足せる
    assert len(again["attachments"]) == 4


def test_files_that_cannot_be_added_come_back_with_a_reason_and_the_others_are_added(attach):
    w = attach()
    gen = w.connect()
    good = w.file("a.txt", "good\n")
    result = w.add(gen, good, w.file("b.exe", b"MZ"), str(w.files_dir / "missing.txt"), w.file("empty.txt", b""), good)
    rows = result["results"]
    assert [row["ok"] for row in rows] == [True, False, False, False, False]
    assert all(row["text"] for row in rows if not row["ok"])
    assert rows[4]["code"] == "duplicate" and rows[2]["code"] == "read_failed"
    assert [row["name"] for row in result["attachments"]] == ["a.txt"]
    assert str(w.files_dir) not in json.dumps(result, ensure_ascii=False)


def test_a_file_over_the_size_limit_is_refused_before_it_is_read_by_the_extractor(attach, monkeypatch):
    w = attach()
    gen = w.connect()
    monkeypatch.setattr("commandpilot.gui.ai_pane.attach_reading.Limits", lambda: type("L", (), {"max_file_bytes": 10})())
    reads: list[str] = []
    original = w.ai.hooks.attachment_extractor
    w.ai.hooks.attachment_extractor = lambda *args: (reads.append("x"), original(*args))[1]
    result = w.add(gen, w.file("big.txt", "x" * 100))
    assert result["results"][0]["ok"] is False and result["results"][0]["text"]
    assert reads == []  # 読み取りの部品へ渡さずに断った


def test_remove_and_range_options(attach):
    w = attach()
    gen = w.connect()
    result = w.add(gen, w.file("a.pdf", b.pdf(["alpha", "beta", "gamma"])), w.file("b.txt", "x\ny\nz\n"))
    pdf, text = result["attachments"]
    changed = w.api.ai_attach_options(gen, pdf["id"], {"pdf_text_pages": "2"})
    assert changed["ok"] and changed["attachments"][0]["options"]["pdf_text_pages"] == "2" and changed["attachments"][0]["sections"] == 1
    bad = w.api.ai_attach_options(gen, text["id"], {"line_range": "5-1"})
    assert bad["ok"] is False and bad["message"]
    assert w.api.ai_attach_options(gen, text["id"], "not a dict")["ok"] is False
    assert w.api.ai_attach_options(gen, True, {})["ok"] is False
    removed = w.api.ai_attach_remove(gen, pdf["id"])
    assert removed["ok"] and [row["name"] for row in removed["attachments"]] == ["b.txt"]
    assert w.api.ai_attach_remove(gen, 9999)["ok"] is False
    assert w.api.ai_attach_remove(gen, "x")["ok"] is False


def test_attachments_cannot_be_changed_for_a_closed_or_unknown_tab(attach):
    w = attach()
    assert w.api.ai_attach_file(99, "a.txt", "")["code"] == "no_tab"
    assert w.api.ai_attach_remove(99, 1)["code"] == "no_tab"
    assert w.api.ai_attach_preview(99, "x")["code"] == "no_tab"


# --- 始める：札が要る ---


def test_starting_with_attachments_needs_the_confirmation_ticket(attach):
    w = attach(brain=brain())
    gen = w.connect()
    w.add(gen, w.file("a.txt", doc()))
    refused = w.api.ai_start(gen, "web01 を調べてください")
    assert refused["ok"] is False and refused["code"] == "confirm_required"
    assert w.ai.client.prompts == []  # 何も送らない
    for bad in ("", None, "made-up-token"):
        assert w.api.ai_start(gen, "web01 を調べてください", None, bad)["ok"] is False
    assert w.ai.client.prompts == []


def test_preview_then_start_sends_exactly_what_was_shown_and_writes_the_audit_record(attach):
    w = attach(brain=brain())
    w.use_api_profile()
    gen = w.connect()
    w.device_of(gen).script("ls /var/log", output="nginx\r\n")
    w.add(gen, w.file("設計.txt", doc()), w.file("図.png", b.png()))
    shown = w.preview(gen, send_images=True)
    assert shown["ok"] and shown["token"] and shown["images_selectable"] is True and shown["send_images"] is True
    assert shown["raw"] is False and shown["default_raw"] is False  # 外部のプロファイル：既定は伏せる
    assert {d["part"] for d in shown["destinations"]} == {"intake", "next_step", "report"} and not any(d["local"] for d in shown["destinations"])
    assert shown["thumbnails"] and shown["thumbnails"][0]["url"].startswith("data:image/")
    assert shown["raw_warning"] == "資料の中のパスワードや鍵も伏せずに送ります" and shown["image_warning"] == "画像には伏せ字が効きません"
    started = w.api.ai_start(gen, "web01 を調べてください", None, shown["token"])
    assert started["ok"] is True and started["attachments_cleared"] is True
    w.wait_event("ai_finished")
    sent = w.ai.client.prompts[0]
    assert ai_view.full(sent) == shown["prompt"]  # 確認の画面の文と、実際に届いた文が同じ
    assert "fakehashfakehashfake" not in sent and BODY in sent  # 伏せる：秘密の形は届かない
    assert [len(images) for images in w.ai.client.images][0] == 1  # 画像は、選んだとおり依頼の整理に届く
    rows = [e for e in read_audit_log(w.ai.root / "data" / "audit" / "audit.jsonl").entries if e.kind == "llm_attachments_sent"]
    assert len(rows) == 1 and rows[0].entrance == "gui"
    assert rows[0].payload["mode"] == "masked" and [d["name"] for d in rows[0].payload["documents"]] == ["設計.txt", "図.png"]
    assert w.api.ai_attach_cancel(gen)["ok"]
    assert w.api._ai.attach_state(w.api._ai_live(gen))["attachments"] == []  # 送った資料は持ち越さない


def test_the_ticket_is_used_once(attach):
    w = attach(brain=brain())
    gen = w.connect()
    path = w.file("a.txt", doc())
    w.add(gen, path)
    token = w.preview(gen)["token"]
    assert w.api.ai_start(gen, "web01 を調べてください", None, token)["ok"]
    w.wait_event("ai_finished")
    w.ai.client.prompts.clear()
    w.add(gen, path)  # 同じ資料をもう一度足しても、前の札では始められない
    reused = w.api.ai_start(gen, "web01 を調べてください", None, token)
    assert reused["ok"] is False and reused["code"] in ("missing", "confirm_required") and w.ai.client.prompts == []


def test_it_is_refused_within_the_first_second_and_after_ten_minutes(attach):
    w = attach(brain=brain())
    gen = w.connect()
    w.add(gen, w.file("a.txt", doc()))
    token = w.api.ai_attach_preview(gen, "web01 を調べてください")["token"]  # 時計を進めない
    soon = w.api.ai_start(gen, "web01 を調べてください", None, token)
    assert soon["ok"] is False and soon["code"] == "too_soon" and soon["confirm_again"] is True
    assert w.ai.client.prompts == []
    token = w.preview(gen)["token"]
    w.clock.now += cf.TICKET_TTL_SECONDS
    late = w.api.ai_start(gen, "web01 を調べてください", None, token)
    assert late["ok"] is False and late["code"] == "expired" and w.ai.client.prompts == []


@pytest.mark.parametrize("change", ["add_file", "remove_file", "range", "ask", "profile"])
def test_a_change_after_the_preview_makes_the_ticket_unusable(attach, change):
    w = attach(brain=brain(), profile_ids=("default", "b" * 32))
    gen = w.connect()
    result = w.add(gen, w.file("a.txt", doc("one\ntwo\nthree\n")), w.file("b.txt", "second\n"))
    token = w.preview(gen, profile_id="default")["token"]
    ask, profile = "web01 を調べてください", "default"
    if change == "add_file":
        w.add(gen, w.file("c.txt", "third\n"))
    elif change == "remove_file":
        w.api.ai_attach_remove(gen, result["attachments"][1]["id"])
    elif change == "range":
        w.api.ai_attach_options(gen, result["attachments"][0]["id"], {"line_range": "1-2"})
    elif change == "ask":
        ask += "（追記）"
    else:
        profile = "b" * 32
    refused = w.api.ai_start(gen, ask, profile, token)
    assert refused["ok"] is False and refused["code"] in ("changed", "missing", "confirm_required")
    assert w.ai.client.prompts == []  # 何も送らない


def test_cancel_throws_the_ticket_away_and_nothing_is_sent(attach):
    w = attach(brain=brain())
    gen = w.connect()
    w.add(gen, w.file("a.txt", doc()))
    token = w.preview(gen)["token"]
    assert w.api.ai_attach_cancel(gen)["ok"]
    refused = w.api.ai_start(gen, "web01 を調べてください", None, token)
    assert refused["ok"] is False and refused["code"] == "missing"
    assert w.ai.client.prompts == [] and w.ai.task_files() == []  # 作業も始まらない


def test_a_new_preview_makes_the_old_ticket_unusable(attach):
    w = attach(brain=brain())
    gen = w.connect()
    w.add(gen, w.file("a.txt", doc()))
    old = w.preview(gen)["token"]
    new = w.preview(gen, raw=True)
    assert new["raw"] is True and new["token"] != old
    assert w.api.ai_start(gen, "web01 を調べてください", None, old)["ok"] is False
    assert w.ai.client.prompts == []


def test_preview_changes_with_the_choice_and_the_raw_text_reaches_the_llm(attach):
    w = attach(brain=brain())
    gen = w.connect()
    w.device_of(gen).script("ls /var/log", output="nginx\r\n")
    w.add(gen, w.file("設計.txt", doc()))
    masked = w.preview(gen, raw=False)
    raw = w.preview(gen, raw=True)
    assert "fakehashfakehashfake" not in masked["prompt"] and "fakehashfakehashfake" in raw["prompt"]
    assert masked["counts"]["total_lines"] >= 1 and raw["counts"]["total_lines"] == 0
    assert masked["token"] != raw["token"]
    assert w.api.ai_start(gen, "web01 を調べてください", None, raw["token"])["ok"]
    w.wait_event("ai_finished")
    assert "fakehashfakehashfake" in w.ai.client.prompts[0]  # 原文を選んだ：資料の中身はそのまま届く
    rows = [e for e in read_audit_log(w.ai.root / "data" / "audit" / "audit.jsonl").entries if e.kind == "llm_attachments_sent"]
    assert rows[0].payload["mode"] == "raw"


def test_images_are_selectable_only_when_the_destination_can_send_them(attach):
    w = attach()
    gen = w.connect()
    w.add(gen, w.file("図.png", b.png()))
    shown = w.preview(gen, send_images=True)
    # 偽のプロファイルは claude-code-cli（画像を送れない形式）：選べず、理由が出て、画像は送らない
    assert shown["images_selectable"] is False and shown["send_images"] is False
    assert "画像を送れない形式" in shown["images_reason"] and shown["thumbnails"] == []


def test_preview_needs_an_ask_and_an_attachment(attach):
    w = attach()
    gen = w.connect()
    assert w.api.ai_attach_preview(gen, "web01 を調べてください")["code"] == "no_attachments"
    w.add(gen, w.file("a.txt", "x\n"))
    assert w.api.ai_attach_preview(gen, "  ")["code"] == "bad_ask"


def test_starting_without_attachments_works_as_before(attach):
    w = attach(brain=brain())
    gen = w.connect()
    w.device_of(gen).script("ls /var/log", output="nginx\r\n")
    started = w.api.ai_start(gen, "nginx を調べてください")
    assert started["ok"] is True and "attachments_cleared" not in started
    w.wait_event("ai_finished")
    assert 'source="参考の資料：' not in w.ai.client.prompts[0]  # 資料の区切りは付かない（部品の指示文に説明の1文があるだけ）


def test_attachments_cannot_be_changed_while_the_ai_is_running(attach):
    w = attach(brain=Brain(plans=[plan("systemctl restart nginx"), sufficient()]))
    gen = w.connect()
    path = w.file("a.txt", doc())
    w.add(gen, path)
    token = w.preview(gen, "nginx を再起動してよいか調べて")["token"]
    assert w.api.ai_start(gen, "nginx を再起動してよいか調べて", None, token)["ok"]
    w.wait_event("ai_ask")  # 承認待ちで動いている
    blocked = w.add(gen, w.file("b.txt", "x\n"))
    assert blocked["ok"] is False and blocked["code"] == "attach_while_running"
    assert w.api.ai_attach_remove(gen, 1)["code"] == "attach_while_running"


def test_closing_the_tab_throws_the_attachments_and_the_ticket_away(attach):
    w = attach()
    gen = w.connect()
    w.add(gen, w.file("a.txt", doc()))
    token = w.preview(gen)["token"]
    w.api._ai.forget(gen)
    assert w.api._ai.pane(gen) is None
    assert w.api._ai.attach_state(w.api._ai_live(gen))["attachments"] == []
    assert token  # 札だけが残っても、タブごと捨てたので使えない
