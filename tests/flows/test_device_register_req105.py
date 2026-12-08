"""REQ-105：AI が文から作った行の名前・ホストが、元の文と大文字・小文字・全角・半角だけ違うときは、外さず、元の文の形を登録に使う。値はすべて架空
（アドレスは 192.0.2.0/24・198.51.100.0/24・203.0.113.0/24）。

- 元の文が sw01 で AI が SW01・全角の ｓｗ０１ → 案は sw01。元の文が全角の ｓｗ01 で AI が sw01 → ｓｗ01（元の文の形）。ホストのドメインの大文字・小文字も同じ
- 同じ形の語が元の文にあれば、それを優先する。違う形が複数あって決められないときは、理由つきで外す
- 別の語・足りない文字・多い文字・切れ目の違いは、今の理由で外れる（確かめは緩めない）
- 1行に2台あり、AI が両方大文字で返しても、取り違えの印は付かない。逆の組は今のとおり印が付く
- 全角の文字が入ったホストは、AI が半角で返しても全角で返しても、理由つきで外す
"""

from __future__ import annotations

from commandpilot.flows import device_register as reg
from commandpilot.parts.device_list import part as list_part


def text_row(name: str, host: str, platform: str = "cisco-ios", folder: str = "東京", kind: str = "ssh") -> list_part.TextRow:
    return list_part.TextRow(name=name, host=host, kind=kind, platform=platform, folder=folder)


def made(text: str, *rows: list_part.TextRow) -> reg.Proposal:
    return reg.proposal_from_text_rows(reg.load_text("a.txt", text), list(rows))


def used(proposal: reg.Proposal) -> list[tuple[str, str]]:
    return [(row.cells["name"], row.cells["host"]) for row in proposal.rows]


def reasons(proposal: reg.Proposal) -> dict[str, str]:
    return {item.name: item.reason for item in proposal.excluded}


# ---------------------------------------------------------------- 元の文の形を使う


def test_the_form_in_the_original_is_used_when_only_the_case_differs():
    proposal = made("sw01 192.0.2.21", text_row("SW01", "192.0.2.21"))
    assert used(proposal) == [("sw01", "192.0.2.21")] and not proposal.excluded and not proposal.flags


def test_a_fullwidth_name_from_the_ai_is_folded_to_the_original_form():
    proposal = made("sw01 192.0.2.21", text_row("ｓｗ０１", "192.0.2.21"))
    assert used(proposal) == [("sw01", "192.0.2.21")]


def test_a_fullwidth_name_in_the_original_is_kept_as_written():
    proposal = made("ｓｗ01 192.0.2.21", text_row("sw01", "192.0.2.21"))
    assert used(proposal) == [("ｓｗ01", "192.0.2.21")]
    proposal = made("ｓｗ01 192.0.2.21", text_row("SW01", "192.0.2.21"))
    assert used(proposal) == [("ｓｗ01", "192.0.2.21")]


def test_the_case_of_a_domain_host_follows_the_original():
    proposal = made("core-sw01 sw01.Example.test", text_row("Core-SW01", "SW01.example.TEST"))
    assert used(proposal) == [("core-sw01", "sw01.Example.test")]


def test_the_same_form_is_preferred_when_several_forms_are_in_the_original():
    proposal = made("sw01 192.0.2.21\nSW01 192.0.2.22", text_row("SW01", "192.0.2.22"), text_row("sw01", "192.0.2.21"))
    assert used(proposal) == [("SW01", "192.0.2.22"), ("sw01", "192.0.2.21")]


def test_different_forms_with_no_same_form_cannot_be_decided_and_are_excluded_with_a_reason():
    proposal = made("sw01 192.0.2.21\nSW01 192.0.2.22", text_row("Sw01", "192.0.2.21"))
    assert not proposal.rows
    assert reasons(proposal) == {"Sw01": reg.REASON_NAME_AMBIGUOUS}
    proposal = made("sw01 192.0.2.21\nsw01 ABC.test\nsw01 abc.test", text_row("sw01", "Abc.test"))
    assert reasons(proposal) == {"sw01": reg.REASON_HOST_AMBIGUOUS}


# ---------------------------------------------------------------- 確かめは緩めない


def test_other_words_and_wrong_boundaries_are_still_excluded():
    text = "sw01 192.0.2.21\nsw01x 192.0.2.22\nｘsw03 192.0.2.23"
    proposal = made(text, text_row("sw02", "192.0.2.21"), text_row("sw0", "192.0.2.21"), text_row("SW03", "192.0.2.23"), text_row("SW01X", "192.0.2.99"))
    assert not proposal.rows
    assert reasons(proposal) == {"sw02": reg.REASON_NAME_NOT_IN_TEXT, "sw0": reg.REASON_NAME_NOT_IN_TEXT, "SW03": reg.REASON_NAME_NOT_IN_TEXT, "sw01x": reg.REASON_HOST_NOT_IN_TEXT}  # 名前は元の文の形（sw01x）で出る
    assert reg.REASON_NAME_NOT_IN_TEXT.startswith("名前が元の文に") and reg.REASON_HOST_NOT_IN_TEXT.startswith("ホストが元の文に")


def test_a_host_that_is_not_in_the_original_even_after_folding_is_excluded():
    proposal = made("sw01 192.0.2.21", text_row("sw01", "192.0.2.2"), text_row("sw01", "192.0.2.211"))
    assert not proposal.rows and [item.reason for item in proposal.excluded] == [reg.REASON_HOST_NOT_IN_TEXT] * 2


def test_the_name_reason_comes_before_the_host_reason():
    proposal = made("sw01 192.0.2.21", text_row("sw02", "192.0.2.99"))
    assert reasons(proposal) == {"sw02": reg.REASON_NAME_NOT_IN_TEXT}


# ---------------------------------------------------------------- 取り違えの確かめ


def test_two_devices_on_one_line_with_an_uppercase_answer_get_no_swap_mark():
    text = "sw01 192.0.2.21 sw02 192.0.2.22"
    proposal = made(text, text_row("SW01", "192.0.2.21"), text_row("SW02", "192.0.2.22"))
    assert used(proposal) == [("sw01", "192.0.2.21"), ("sw02", "192.0.2.22")] and not proposal.flags


def test_swapped_pairs_on_one_line_still_get_the_mark():
    text = "sw01 192.0.2.21 sw02 192.0.2.22"
    proposal = made(text, text_row("SW01", "192.0.2.22"), text_row("SW02", "192.0.2.21"))
    assert set(proposal.flags) == {1, 2}


# ---------------------------------------------------------------- 全角のホスト


def test_a_fullwidth_host_is_excluded_whether_the_ai_wrote_it_in_halfwidth_or_fullwidth():
    text = "sw01 １９２．０．２．２１"
    for host in ("192.0.2.21", "１９２．０．２．２１"):
        proposal = made(text, text_row("sw01", host))
        assert not proposal.rows
        assert reasons(proposal) == {"sw01": reg.REASON_HOST_FULLWIDTH}
    assert "全角" in reg.REASON_HOST_FULLWIDTH


def test_fold_keeps_the_length_and_changes_only_fullwidth_ascii_and_uppercase():
    text = "ＡＢＣ１２３．ａｂｃ ABC あいう　ｱ"
    folded = reg._fold(text)
    assert len(folded) == len(text)
    assert folded == "abc123.abc abc あいう　ｱ"
