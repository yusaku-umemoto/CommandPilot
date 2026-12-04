"""会話の欄の知らせ（REQ-86。flows/progress.py の ``NoticeProgress``）：進み具合の一覧の種類に入り、CLI の表示にも出る。"""

from __future__ import annotations

from commandpilot.cli.render_flow import CliProgress
from commandpilot.flows import progress as pg


def test_a_notice_is_a_progress_line_and_the_cli_prints_it():
    item = pg.NoticeProgress(pg.NOTICE_STAGE_CHANGED, "承認モードが「半自動」から「手動」に変わりました", before="semi_auto", after="manual")
    assert pg.section_of(item) == pg.SECTION_PROGRESS
    lines = CliProgress.lines(item)
    assert len(lines) == 1 and "承認モードが「半自動」から「手動」に変わりました" in lines[0]
    assert item.level == "info"


def test_the_notice_kinds_are_distinct():
    kinds = {pg.NOTICE_STAGE_CHANGED, pg.NOTICE_HUMAN_HANDED, pg.NOTICE_HUMAN_NOT_HANDED, pg.NOTICE_CONVERSATION}
    assert len(kinds) == 4
