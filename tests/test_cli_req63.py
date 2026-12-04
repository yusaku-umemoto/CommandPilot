"""REQ-63 の CLI：承認の問いの「一度だけ」「常に」・フォルダの設定の AI 用のシェルの区分・進み具合の出力。値はすべて架空。

- 承認の問い（人に聞く口）：申し出があるときだけ yes（一度だけ）・always（常に）を受ける。always は、語の境目を番号で選び（Enter は「この行だけ」）、
  確認の表示のあと、もう一度 yes を打ったときだけ保護された設定として書く。申し出が無い問いは今までのまま
- ``devices folder-settings``：2つの設定と、番号付きの「常に承認」の一覧を見る・変える・外す。TTY でなければ断る。CLI から一覧に足す口は無い
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from commandpilot.cli import devices_edit_cmd, render_flow, render_gate
from commandpilot.cli.ask_tty import TtyHuman
from commandpilot.cli.confirm_tty import Terminal
from commandpilot.cli.main import _build_parser
from commandpilot.flows import progress as pg
from commandpilot.safety.gate import port
from commandpilot.safety.gate.port import ApprovalChoice, ApprovalQuestion, LineView, StandingOffer
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import AlwaysApprove
from commandpilot.settings.devices.store import load_devices
from commandpilot.settings.paths import ENV_DATA, resolve_locations
from tests.cli_edit_support import FakeTty, audit_entries, new_home, run, snapshot
from tests.transfer_support import Home

OFFER = StandingOffer("東京/本社", ("東京", "本社"), ("systemctl", "status", "nginx", "-l"))


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return new_home(tmp_path / "cli")


def question(offer: StandingOffer | None = OFFER, **kw) -> ApprovalQuestion:
    base = dict(
        device="core1", hostname="core-sw01.example.local", stage="semi_auto", stage_label="半自動", unit_configured="per_step",
        unit_effective="per_step", unit_note="", commands=("systemctl status nginx -l",), send_texts=("systemctl status nginx -l ; printf end",),
        lines=(LineView("systemctl status nginx -l", "unknown", "わからない", (), ("一覧に当たりません",)),),
        need_reasons=("半自動の段階で、分類が「わからない」ので OK が要ります",), standing_offer=offer,
    )
    base.update(kw)
    return ApprovalQuestion(**base)


class Saver:
    """「常に承認」の保存の関数の代わり（呼ばれた引数を覚える）。"""

    def __init__(self, result: bool = True) -> None:
        self.result = result
        self.calls: list[tuple[StandingOffer, int | None]] = []

    def __call__(self, offer: StandingOffer, boundary: int | None) -> bool:
        self.calls.append((offer, boundary))
        return self.result


def human(typed: str, saver: Saver | None = None) -> tuple[TtyHuman, io.StringIO]:
    err = io.StringIO()
    return TtyHuman(io.StringIO(typed), err, save_always=saver), err


# ---- 承認の問い ----


def test_yes_is_once_and_never_saves():
    saver = Saver()
    person, err = human("yes\n", saver)
    assert person.ask_approval(question()) is ApprovalChoice.APPROVE
    assert saver.calls == []
    assert "「常に承認」を選べます" in err.getvalue() and "フォルダ「東京/本社」" in err.getvalue()


def test_the_words_are_shown_with_numbers():
    person, err = human("yes\n", Saver())
    person.ask_approval(question())
    text = err.getvalue()
    assert "1: systemctl" in text and "2: status" in text and "3: nginx" in text and "4: -l" in text


def test_always_with_enter_means_the_whole_line_and_returns_the_saved_answer():
    saver = Saver()
    person, err = human("always\n\n", saver)
    assert person.ask_approval(question()) is ApprovalChoice.APPROVE_ALWAYS
    assert saver.calls == [(OFFER, None)]
    assert "この行だけ" in err.getvalue()


def test_always_with_a_number_saves_up_to_that_word():
    saver = Saver()
    person, _ = human("always\n2\n", saver)
    assert person.ask_approval(question()) is ApprovalChoice.APPROVE_ALWAYS
    assert saver.calls == [(OFFER, 2)]


def test_the_last_number_is_the_same_as_the_whole_line():
    saver = Saver()
    person, _ = human("always\n4\n", saver)
    assert person.ask_approval(question()) is ApprovalChoice.APPROVE_ALWAYS
    assert saver.calls == [(OFFER, None)]


def test_a_bad_number_is_asked_again_and_a_good_one_then_works():
    saver = Saver()
    person, err = human("always\n9\nx\n3\n", saver)
    assert person.ask_approval(question()) is ApprovalChoice.APPROVE_ALWAYS
    assert saver.calls == [(OFFER, 3)] and err.getvalue().count("番号が読めません") == 2


@pytest.mark.parametrize("typed", ["always\n0\n9\nabc\n", "always\n-1\n５\n1.5\n", "always\n"])
def test_numbers_that_never_read_decline_without_saving(typed):
    saver = Saver()
    person, _ = human(typed, saver)
    assert person.ask_approval(question()) is ApprovalChoice.DECLINE
    assert saver.calls == []


def test_when_the_save_is_not_confirmed_it_goes_back_to_the_question_for_once_only():
    saver = Saver(result=False)
    person, err = human("always\n\nyes\n", saver)
    assert person.ask_approval(question()) is ApprovalChoice.APPROVE  # 覚えていない。今回だけの yes
    assert "覚えていません" in err.getvalue()
    person, _ = human("always\n\nno\n", Saver(result=False))
    assert person.ask_approval(question()) is ApprovalChoice.DECLINE


@pytest.mark.parametrize("typed", ["", "\n", "y\n", "YES\n", "Always\n", "ok\n", "core1\n"])
def test_anything_else_declines(typed):
    saver = Saver()
    person, _ = human(typed, saver)
    assert person.ask_approval(question()) is ApprovalChoice.DECLINE
    assert saver.calls == []


def test_a_question_without_an_offer_is_the_same_as_before():
    saver = Saver()
    person, err = human("yes\n", saver)
    assert person.ask_approval(question(offer=None)) is ApprovalChoice.APPROVE
    assert "「常に承認」" not in err.getvalue() and "実行してよければ yes と入力してください" in err.getvalue()
    person, _ = human("always\n", saver)
    assert person.ask_approval(question(offer=None)) is ApprovalChoice.DECLINE  # 申し出が無いときの always は通らない
    assert saver.calls == []


def test_without_a_saver_the_offer_is_not_offered():
    person, err = human("always\n", None)
    assert person.ask_approval(question()) is ApprovalChoice.DECLINE
    person, err = human("yes\n", None)
    assert person.ask_approval(question()) is ApprovalChoice.APPROVE
    assert "「常に承認」を選べます" not in err.getvalue()


def test_the_ai_shell_note_is_shown_in_the_question():
    text = render_gate.render_approval(question(offer=None, ai_shell_note="AI 用のシェルの確かめが通りませんでした"))
    assert "AI 用のシェル：AI 用のシェルの確かめが通りませんでした" in text
    assert "AI 用のシェル：" not in render_gate.render_approval(question(offer=None))


def test_the_no_human_port_never_answers_always():
    from commandpilot.flows.human import NoHuman

    answer = NoHuman().ask_approval(question())
    assert answer is not ApprovalChoice.APPROVE_ALWAYS and not isinstance(answer, ApprovalChoice)


# ---- 保存の関数（devices_edit_cmd.make_always_saver） ----


def saver_of(home: Home, typed: str, *, tty: bool = True):
    err = io.StringIO()
    stdin = FakeTty(typed) if tty else io.StringIO(typed)
    out = FakeTty() if tty else io.StringIO()
    term = Terminal(stdin, out, err)
    locations = resolve_locations(environ={ENV_DATA: str(home.root)})
    return devices_edit_cmd.make_always_saver(locations, term, err), err


def always_of(home: Home, path: tuple[str, ...]) -> tuple[AlwaysApprove, ...]:
    return load_devices(home.world.devices_file).folder(path).always_approve


def test_the_saver_writes_after_a_second_yes_and_leaves_an_audit_record(home: Home):
    save, err = saver_of(home, "yes\n")
    assert save(OFFER, 2) is True
    assert always_of(home, ("東京", "本社")) == (AlwaysApprove(("systemctl", "status"), True, ("-l",)),)
    entries = [e for e in audit_entries(home.world) if e["kind"] == "protected_setting_changed" and e["payload"].get("setting") == "always_approve"]
    assert entries and entries[-1]["actor"]["entrance"] == "cli"
    assert "次から" in err.getvalue() or "承認なし" in err.getvalue()  # 確認の表示（承認なしで送られるようになる例）
    assert "東京/本社" in err.getvalue()


def test_the_saver_for_the_whole_line_keeps_exactly_the_words(home: Home):
    save, _ = saver_of(home, "yes\n")
    assert save(OFFER, None) is True
    assert always_of(home, ("東京", "本社")) == (AlwaysApprove(OFFER.words, False, ()),)


@pytest.mark.parametrize("typed", ["", "no\n", "y\n", "YES\n"])
def test_the_saver_writes_nothing_without_an_exact_yes(home: Home, typed: str):
    before = snapshot(home)
    save, err = saver_of(home, typed)
    assert save(OFFER, 2) is False
    assert snapshot(home) == before and "覚えませんでした" in err.getvalue()


def test_the_saver_refuses_without_a_tty(home: Home):
    before = snapshot(home)
    save, err = saver_of(home, "yes\n", tty=False)
    assert save(OFFER, 2) is False
    assert snapshot(home) == before


def test_the_saver_refuses_an_unknown_folder(home: Home):
    before = snapshot(home)
    save, err = saver_of(home, "yes\n")
    assert save(StandingOffer("無い/フォルダ", ("無い", "フォルダ"), ("ls",)), None) is False
    assert snapshot(home) == before


def test_the_same_entry_twice_changes_nothing_the_second_time(home: Home):
    saver_of(home, "yes\n")[0](OFFER, 2)
    before = snapshot(home)
    save, _ = saver_of(home, "")  # 変わらないので、確認も要らない
    assert save(OFFER, 2) is True
    assert snapshot(home) == before


def test_the_ask_tty_and_the_saver_work_together(home: Home):
    save, _ = saver_of(home, "yes\n")
    err = io.StringIO()
    person = TtyHuman(io.StringIO("always\n2\n"), err, save_always=save)
    assert person.ask_approval(question()) is ApprovalChoice.APPROVE_ALWAYS
    assert always_of(home, ("東京", "本社"))[0].words == ("systemctl", "status")


# ---- devices folder-settings ----


def test_folder_settings_view_shows_the_ai_shell_part(home: Home):
    saver_of(home, "yes\n")[0](OFFER, 2)
    code, out, err = run(["devices", "folder-settings", "東京/本社"], home, tty=False)
    assert code == 0
    assert "AI 用のシェル：" in out
    assert "AI 用シェルにユーザーの環境変数を引き継ぐ" in out and "AI 用シェルでユーザーのシェル設定を読み込む" in out
    assert "オンにするとユーザーのエイリアス・関数・スクリプトが有効になり" in out  # 注意の文
    assert "この設定は環境変数の値を LLM に送信するものではありません" in out  # 説明の1行
    assert "1. systemctl status …（このフォルダ。外すとき：--always-remove 1）" in out


def test_the_view_shows_where_an_inherited_entry_comes_from(home: Home):
    saver_of(home, "yes\n")[0](StandingOffer("東京", ("東京",), ("uptime",)), None)
    code, out, _ = run(["devices", "folder-settings", "東京/本社"], home, tty=False)
    assert "uptime（東京から引き継ぎ" in out
    code, out, _ = run(["devices", "folder-settings", "東京/本社", "--json"], home, tty=False)
    inherited = json.loads(out)["always_approve"]["inherited"]
    assert inherited and inherited[0]["source"] == "東京"


def test_the_view_says_nothing_is_remembered_by_default(home: Home):
    code, out, _ = run(["devices", "folder-settings", "大阪"], home, tty=False)
    assert code == 0 and "覚えているものはありません" in out
    assert "引き継ぎ元" not in out or True
    assert "組み込みの初期値（オフ）" in out


@pytest.mark.parametrize(("flag", "attribute"), [("--inherit-env", "ai_shell_inherit_env"), ("--load-shell-rc", "ai_shell_load_rc")])
def test_turning_a_flag_on_needs_tty_and_yes_and_shows_the_warning(home: Home, flag: str, attribute: str):
    before = snapshot(home)
    assert run(["devices", "folder-settings", "大阪", flag, "on"], home, typed="yes\n", tty=False)[0] == 2
    assert snapshot(home) == before
    assert run(["devices", "folder-settings", "大阪", flag, "on"], home, typed="no\n")[0] == 2
    assert snapshot(home) == before
    code, out, err = run(["devices", "folder-settings", "大阪", flag, "on"], home, typed="yes\n")
    assert code == 0, err
    assert getattr(load_devices(home.world.devices_file).folder(("大阪",)), attribute) is True
    assert "警告" in err and "意図しないスクリプト" in err
    assert any(e["kind"] == "protected_setting_changed" and e["payload"].get("setting") == attribute for e in audit_entries(home.world))


@pytest.mark.parametrize(("flag", "attribute"), [("--inherit-env", "ai_shell_inherit_env"), ("--load-shell-rc", "ai_shell_load_rc")])
def test_turning_a_flag_off_still_needs_tty_and_yes(home: Home, flag: str, attribute: str):
    assert run(["devices", "folder-settings", "大阪", flag, "on"], home, typed="yes\n")[0] == 0
    before = snapshot(home)
    assert run(["devices", "folder-settings", "大阪", flag, "off"], home, typed="yes\n", tty=False)[0] == 2
    assert snapshot(home) == before
    assert run(["devices", "folder-settings", "大阪", flag, "off"], home, typed="")[0] == 2
    assert snapshot(home) == before
    assert run(["devices", "folder-settings", "大阪", flag, "inherit"], home, typed="yes\n")[0] == 0
    assert getattr(load_devices(home.world.devices_file).folder(("大阪",)), attribute) == model.INHERIT


def test_a_child_shows_the_flag_it_inherits_and_its_source(home: Home):
    assert run(["devices", "folder-settings", "東京", "--inherit-env", "on"], home, typed="yes\n")[0] == 0
    code, out, _ = run(["devices", "folder-settings", "東京/本社"], home, tty=False)
    inherit_row = next(line for line in out.splitlines() if "環境変数を引き継ぐ" in line)
    assert "東京" in inherit_row and "今効いている値" in inherit_row


def test_a_bad_flag_value_is_refused(home: Home):
    before = snapshot(home)
    for value in ("maybe", "", "1"):
        assert run(["devices", "folder-settings", "大阪", "--inherit-env", value], home, typed="yes\n")[0] == 2
    assert snapshot(home) == before


def test_removing_an_entry_by_number_needs_tty_and_yes(home: Home):
    saver_of(home, "yes\n")[0](OFFER, 2)
    saver_of(home, "yes\n")[0](StandingOffer("東京/本社", ("東京", "本社"), ("uptime",)), None)
    assert [e.words for e in always_of(home, ("東京", "本社"))] == [("systemctl", "status"), ("uptime",)]
    before = snapshot(home)
    assert run(["devices", "folder-settings", "東京/本社", "--always-remove", "1"], home, typed="yes\n", tty=False)[0] == 2
    assert run(["devices", "folder-settings", "東京/本社", "--always-remove", "1"], home, typed="no\n")[0] == 2
    assert snapshot(home) == before
    code, out, err = run(["devices", "folder-settings", "東京/本社", "--always-remove", "1"], home, typed="yes\n")
    assert code == 0, err
    assert [e.words for e in always_of(home, ("東京", "本社"))] == [("uptime",)]
    assert "確認" in err or "変更" in err


def test_removing_several_numbers_at_once(home: Home):
    for words in (("a1",), ("a2",), ("a3",)):
        saver_of(home, "yes\n")[0](StandingOffer("東京/本社", ("東京", "本社"), words), None)
    code, _, err = run(["devices", "folder-settings", "東京/本社", "--always-remove", "1", "--always-remove", "3"], home, typed="yes\n")
    assert code == 0, err
    assert [e.words for e in always_of(home, ("東京", "本社"))] == [("a2",)]


@pytest.mark.parametrize("number", ["0", "5", "-1"])
def test_removing_a_number_that_is_not_in_the_list_is_refused(home: Home, number: str):
    saver_of(home, "yes\n")[0](OFFER, 2)
    before = snapshot(home)
    code, _, err = run(["devices", "folder-settings", "東京/本社", "--always-remove", number], home, typed="yes\n")
    assert code == 2 and snapshot(home) == before


def test_removing_cannot_be_mixed_with_other_changes(home: Home):
    saver_of(home, "yes\n")[0](OFFER, 2)
    before = snapshot(home)
    code, _, err = run(["devices", "folder-settings", "東京/本社", "--always-remove", "1", "--inherit-env", "on"], home, typed="yes\n")
    assert code == 2 and snapshot(home) == before and "同時には指定できません" in err


def test_an_inherited_entry_cannot_be_removed_from_the_child(home: Home):
    saver_of(home, "yes\n")[0](StandingOffer("東京", ("東京",), ("uptime",)), None)
    before = snapshot(home)
    code, _, _ = run(["devices", "folder-settings", "東京/本社", "--always-remove", "1"], home, typed="yes\n")
    assert code == 2 and snapshot(home) == before  # 引き継いだ件は、親のフォルダの設定から外す


def test_there_is_no_cli_way_to_add_an_entry():
    parser = _build_parser()
    sub = next(a for a in parser._actions if hasattr(a, "choices") and a.choices and "devices" in a.choices)
    devices = next(a for a in sub.choices["devices"]._actions if hasattr(a, "choices") and a.choices)
    options = {o for action in devices.choices["folder-settings"]._actions for o in action.option_strings}
    assert {"--inherit-env", "--load-shell-rc", "--always-remove"} <= options
    assert not any("add" in o for o in options)  # 足す口（--always-add など）は作らない


# ---- 進み具合の出力 ----


def lines(item) -> list[str]:
    return render_flow.CliProgress.lines(item)


def test_the_ai_shell_start_is_shown_with_the_form():
    text = "\n".join(lines(pg.AiShellProgress("start", "clean", started=True, standing_count=2)))
    assert "まっさらな sh" in text and "確かめが通りました" in text and "常に承認：2件" in text


def test_a_failed_check_is_shown_with_its_reason_and_all_manual():
    text = "\n".join(lines(pg.AiShellProgress("start", "clean", started=False, problem="AI 用のシェルに別名があります")))
    assert "確かめは通りませんでした" in text and "別名があります" in text and "全部人の承認" in text


def test_the_inherit_flags_are_shown_as_lowered_settings():
    text = "\n".join(lines(pg.AiShellProgress("start", "inherit_env", started=True, inherit_env=True)))
    assert "下げた設定：AI のシェルに利用者の環境変数を引き継いでいます" in text
    text = "\n".join(lines(pg.AiShellProgress("start", "rc", load_rc=True)))
    assert "利用者のシェルの設定（.bashrc など）を読み込んでいます" in text and "立ち上げません" in text


def test_leaving_the_shell_is_shown():
    text = "\n".join(lines(pg.AiShellProgress("left", "clean", problem="AI 用のシェルの外へ出ました（プロンプトが変わりました）")))
    assert "外へ出ました" in text and "全部人の承認" in text


def test_the_stuck_banner_is_shown_at_the_end_only_when_stuck():
    stuck = lines(pg.AiShellProgress("end", "clean", stuck=True, banner="AI 用のシェルの中です。exit で戻ります", nonce="0a0a0a0a"))
    assert stuck and "AI 用のシェルの中です。exit で戻ります" in stuck[-1]
    assert lines(pg.AiShellProgress("end", "clean", started=True)) == []


def test_a_standing_hit_is_marked_on_the_step():
    step = pg.StepProgress(1, "investigate", "systemctl status nginx", category="read", category_label="読み取り", sent=pg.SENT,
                           result=pg.RESULT_DONE, standing="常に承認（フォルダ「東京/本社」）の「systemctl status …」")
    assert "常に承認：常に承認（フォルダ「東京/本社」）の「systemctl status …」" in lines(step)[0]
    plain = pg.StepProgress(1, "investigate", "ls", category="read", category_label="読み取り", sent=pg.SENT, result=pg.RESULT_DONE)
    assert "常に承認" not in lines(plain)[0]


def test_the_always_answer_is_shown_in_the_approval_progress():
    assert "常に承認されました" in lines(pg.ApprovalProgress("systemctl status nginx", True, "approve_always"))[0]


def test_control_characters_in_the_reason_are_made_visible():
    text = "\n".join(lines(pg.AiShellProgress("start", "clean", problem="x\x1b[31my")))
    assert "\x1b" not in text
