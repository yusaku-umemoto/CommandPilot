"""語の前方一致（ADR-0003 決定9）。

写し元の test_words_and_time.py のうち、語に分ける試験と語の前方一致の試験だけを写した（待ち時間の読み取りの試験は、
写さない部品のものなので写さない）。
"""

import pytest

from commandpilot.terminal.completion.words import command_matches, split_words


def test_split_words():
    assert split_words("  copy  running-config\tstartup-config ") == ("copy", "running-config", "startup-config")
    assert split_words("") == ()


@pytest.mark.parametrize("command,definition,expected", [
    ("copy run start", "copy running-config", True),
    ("copy", "copy running-config", False),
    ("COPY RUN", "copy running-config", True),
    ("disa", "disable", True),
    ("disable", "disa", False),
    ("show clock", "", False),
    ("", "disable", False),
    (("copy", "run"), ("copy", "running-config"), True),
    ("conf t", "configure terminal", True),
])
def test_command_matches(command, definition, expected):
    assert command_matches(command, definition) is expected
