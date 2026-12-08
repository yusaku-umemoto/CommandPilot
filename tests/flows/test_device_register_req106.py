"""REQ-106：入れるフォルダが決まらない行は、外さずに「フォルダを選べば登録できる行」にし、人が選んだフォルダで計画を作る。値はすべて架空
（アドレスは 192.0.2.0/24・198.51.100.0/24・203.0.113.0/24）。

- 文から作った行でフォルダが空 → 選べる行（機種が決まっていれば機種の選びは無い）。選ぶと、そのフォルダに入る（無いフォルダは作る）
- 機種もフォルダも空 → 両方を選べる行。機種だけ選んでも、フォルダを選ぶまで入らない
- 表で mode が none → 断らず、全部の行が選べる行。まとめて選ぶ対象（blank_folder_rows）に、行ごとに選んだ行は入らない
- フォルダが決まっている行は、選びの対象にならない
"""

from __future__ import annotations

from commandpilot.flows import device_register as reg
from commandpilot.parts.device_list import part as list_part
from commandpilot.settings.devices.model import DeviceList


def csv_source(*lines: str) -> reg.Source:
    made = reg.load_table_bytes("list.csv", ("\n".join(lines) + "\n").encode("utf-8"))
    assert isinstance(made, reg.Source), made
    return made


def reading(**more) -> list_part.TableReading:
    base = {
        "sheet": 1, "header_row": 1, "columns": [{"role": "name", "column": 1}, {"role": "host", "column": 2}],
        "fill_down_columns": [], "kind_values": [], "kind_default": "ssh", "platform_values": [],
        "platform_default": "linux", "folder_plan": {"mode": "none"}, "skip_rows": [], "skip_values": [],
    }
    base.update(more)
    return list_part.TableReading.model_validate(base)


def text_row(name: str, host: str, platform: str = "linux", folder: str = "") -> list_part.TextRow:
    return list_part.TextRow(name=name, host=host, kind="ssh", platform=platform, folder=folder)


def text_proposal(text: str, *rows: list_part.TextRow) -> reg.Proposal:
    return reg.proposal_from_text_rows(reg.load_text("a.txt", text), list(rows))


def evaluated(proposal: reg.Proposal, **more) -> reg.Evaluation:
    result = reg.evaluate(proposal, DeviceList(), None, None, **more)
    assert not result.problem, result.problem
    return result


def by_row(evaluation: reg.Evaluation) -> dict[int, reg.Excluded]:
    return {item.row: item for item in evaluation.excluded}


# ---------------------------------------------------------------- 文から作った行


def test_a_text_row_without_a_folder_is_a_row_you_can_pick_a_folder_for():
    evaluation = evaluated(text_proposal("sw01 192.0.2.21", text_row("sw01", "192.0.2.21")))
    assert evaluation.rows == ()
    item = by_row(evaluation)[1]
    assert item.needs_folder and not item.pickable and item.reason == reg.REASON_FOLDER_BLANK
    assert evaluation.can_pick and evaluation.blank_folder_rows == (1,)


def test_picking_a_folder_puts_the_row_in_that_folder_and_a_new_folder_is_planned():
    evaluation = evaluated(text_proposal("sw01 192.0.2.21", text_row("sw01", "192.0.2.21")), folder_picks={1: "検証/新しい"})
    assert [(card.device.name, card.device.folder) for card in evaluation.rows] == [("sw01", ("検証", "新しい"))]
    assert evaluation.excluded == () and evaluation.blank_folder_rows == ()
    assert [(item.row, item.needs_folder, item.reason) for item in evaluation.picked] == [(1, True, reg.TEXT_FOLDER_PICKED)]
    assert evaluation.folder_picks == {1: "検証/新しい"}
    assert ("検証",) in evaluation.plan.new_folders and ("検証", "新しい") in evaluation.plan.new_folders


def test_a_row_with_neither_platform_nor_folder_needs_both():
    proposal = text_proposal("sw01 192.0.2.21", text_row("sw01", "192.0.2.21", platform=""))
    first = by_row(evaluated(proposal))[1]
    assert first.pickable and first.needs_folder and first.blank_platform and first.reason == reg.REASON_PLATFORM_AND_FOLDER
    only_platform = evaluated(proposal, picks={1: "linux"})
    assert only_platform.rows == ()
    waiting = by_row(only_platform)[1]
    assert waiting.needs_folder and waiting.pickable and waiting.reason == reg.REASON_FOLDER_BLANK  # 機種を選んだ行は、機種の選びも残す
    both = evaluated(proposal, picks={1: "linux"}, folder_picks={1: "東京"})
    assert [(card.device.platform, card.device.folder) for card in both.rows] == [("linux", ("東京",))]
    assert [(item.pickable, item.needs_folder) for item in both.picked] == [(True, True)]


def test_a_row_whose_folder_is_known_is_not_a_folder_pick_target():
    evaluation = evaluated(text_proposal("sw01 192.0.2.21\nsw02 192.0.2.22", text_row("sw01", "192.0.2.21", folder="大阪"), text_row("sw02", "192.0.2.22")),
                           folder_picks={1: "東京", 2: "東京"})
    assert sorted((card.device.name, card.device.folder) for card in evaluation.rows) == [("sw01", ("大阪",)), ("sw02", ("東京",))]


def test_a_bad_folder_name_is_excluded_with_the_import_reason():
    evaluation = evaluated(text_proposal("sw01 192.0.2.21", text_row("sw01", "192.0.2.21")), folder_picks={1: "a\tb"})
    assert evaluation.rows == () and evaluation.excluded and not evaluation.excluded[0].needs_folder


# ---------------------------------------------------------------- 表の読み方


def test_a_table_with_an_undecided_folder_is_not_refused_and_every_row_can_be_picked():
    source = csv_source("name,host", "sw1,192.0.2.11", "sw2,192.0.2.12", "sw3,192.0.2.13")
    proposal = reg.proposal_from_reading(source, reading())
    assert isinstance(proposal, reg.Proposal)
    evaluation = evaluated(proposal)
    assert evaluation.rows == () and evaluation.blank_folder_rows == (2, 3, 4)
    one = evaluated(proposal, folder_picks={3: "大阪"})
    assert [(card.device.name, card.device.folder) for card in one.rows] == [("sw2", ("大阪",))]
    assert one.blank_folder_rows == (2, 4)  # 行ごとに選んだ行は、まとめての対象に入らない


def test_rows_outside_the_row_ranges_can_be_picked_instead_of_being_excluded():
    source = csv_source("name,host", "sw1,192.0.2.11", "sw2,192.0.2.12")
    proposal = reg.proposal_from_reading(source, reading(folder_plan={"mode": "rows", "ranges": [{"first_row": 2, "last_row": 2, "folder": "東京"}]}))
    assert isinstance(proposal, reg.Proposal)
    evaluation = evaluated(proposal)
    assert [card.device.name for card in evaluation.rows] == ["sw1"] and evaluation.blank_folder_rows == (3,)
