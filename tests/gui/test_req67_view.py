"""REQ-67 の画面の文：題の「AI が開いた」・承認の画面の道の選び方・AI の欄の帯の文（新しいタブ・届かなかった・ホストキーの確認待ち・見失った）。画面は開かない。値は架空。"""

from __future__ import annotations

from dataclasses import replace

from commandpilot.flows import progress as pg
from commandpilot.gui import ai_view
from commandpilot.gui.title import make_title
from commandpilot.safety.gate import port
from tests.gui.test_req65_hop_view import hop_question


def test_the_ai_opened_mark_is_added_after_the_ai_mark_and_stays_after_the_ai_turn_ends():
    assert make_title("core2", "ssh", ai_opened=True) == "core2 - SSH [AI が開いた]"
    assert make_title("core2", "ssh", ai_turn=True, ai_opened=True) == "core2 - SSH [AI 実行中] [AI が開いた]"
    assert make_title("core2", "ssh", ai_opened=True, marks=("承認モード：自動",)) == "core2 - SSH [AI が開いた] [承認モード：自動]"
    assert make_title("core2", "ssh") == "core2 - SSH"  # 使い回したタブ・人が開いたタブには付かない


def test_the_approval_view_carries_the_route_order_the_host_key_note_and_what_was_added_or_left_out():
    hop = port.HopView(
        "core1", "db01", "本番/DB", "ssh db01", True, route_order="まず登録の経路で新しいタブを開きます。届かなければ、今の機器から乗り込みます",
        route_a="踏み台 jump1 → db01", hostkey_note="乗り込みでは、行き先のホストキーを CommandPilot が確認できません",
        added=("ユーザー", "VRF：MGMT"), skipped=("送り元：Loopback0（Cisco IOS の ssh には送り元を指定する形がありません）",),
    )
    view = ai_view.approval_view(replace(hop_question(), hop=hop))
    assert view["hop"]["route_order"].startswith("まず登録の経路") and view["hop"]["route_a"] == "踏み台 jump1 → db01"
    assert "確認できません" in view["hop"]["hostkey_note"]
    assert view["hop"]["added"] == ["ユーザー", "VRF：MGMT"] and len(view["hop"]["skipped"]) == 1
    assert view["commands"] == ["ssh -l dbadmin 192.0.2.30"]  # 承認の対象の文は足した後のもの（変えていない）


def test_the_band_shows_the_new_tab_the_fallback_the_host_key_wait_and_the_lost_text():
    entered = ai_view.progress_view(pg.HopProgress("entered", "core1", "db01", route="tab"))
    assert entered["lines"] == ["乗り込み中：db01（元：core1・新しいタブ）"] and entered["route"] == "tab" and entered["active"] is True
    in_session = ai_view.progress_view(pg.HopProgress("entered", "core1", "db01", route="in_session"))
    assert in_session["lines"] == ["乗り込み中：db01（元：core1）"]  # 今の機器から乗り込んだときは今までの文
    note = "登録の経路では届かなかったため、今の機器から乗り込みました（理由：接続を断られた）"
    fallback = ai_view.progress_view(pg.HopProgress("fallback", "core1", "db01", note, route="in_session"))
    assert fallback["lines"] == [note] and fallback["warning"] is True and fallback["section"] == "ai_hop"
    waiting = "新しいタブ db01 のホストキーの確認を待っています"
    hostkey = ai_view.progress_view(pg.HopProgress("hostkey", "core1", "", waiting, route="tab"))
    assert hostkey["lines"] == [waiting] and hostkey["active"] is True and hostkey["warning"] is True
    lost = ai_view.progress_view(pg.HopProgress(
        "lost", "core1", "db01", "db01 を見失いました（AI が開いたタブが閉じられたか、接続が切れました）。作業を止めました。元の機器 core1 に戻っています", route="tab"))
    assert "見失いました" in lost["lines"][0] and lost["active"] is False and lost["warning"] is True


def test_a_long_text_in_the_band_is_cut_like_the_other_machine_text():
    view = ai_view.progress_view(pg.HopProgress("fallback", "core1", "db01", "理由：" + "あ" * 5000, route="in_session"))
    assert len(view["lines"][0]) < 5000
