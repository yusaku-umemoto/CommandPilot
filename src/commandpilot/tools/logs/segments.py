"""ログの区切り（ADR-0026 決定4）。

- 区切りはファイルごとに作る。ファイルの境目をまたがない
- コマンドのあるプロンプトの行から、次のコマンドのあるプロンプトの行の前までを、1つの「コマンドの区切り」にする
- コマンドが空のプロンプトの行（何も打たずに Enter を押した行）は、新しい区切りを始めず、今の区切りの最後に付ける
  （中身のない区切りが増えて、LLM を呼ぶ回数が無駄に増えるのを防ぐ）
- 最初のコマンドより前の行（ログインの案内など）は、決まった行数ずつの「塊」にする。
  コマンドのあるプロンプトの行が1つもないファイルは、全体を決まった行数ずつの塊にする
- 長い区切りは切らない（ADR-0019 決定5の切り方は関所が受け持つ）
- どの行も、ちょうど1つの区切りに入る。行を捨てない
"""

from __future__ import annotations

from collections.abc import Sequence

from commandpilot.tools.logs.model import KIND_CHUNK, KIND_COMMAND, LoadedLogs, LogFile, LogLine, Segment
from commandpilot.tools.logs.prompt import PromptMatch, detect_prompts

DEFAULT_CHUNK_LINES = 200


def split_segments(logs: LoadedLogs, chunk_lines: int = DEFAULT_CHUNK_LINES) -> tuple[Segment, ...]:
    """つないだログを区切る。ファイルは並べた順、区切りはファイルの中の行の順に返す。"""
    if chunk_lines < 1:
        raise ValueError("塊の行数は1以上にしてください")
    segments: list[Segment] = []
    for log_file in logs.files:
        segments.extend(_split_file(log_file, chunk_lines))
    return tuple(segments)


def _split_file(log_file: LogFile, chunk_lines: int) -> list[Segment]:
    prompts = detect_prompts([line.text for line in log_file.lines])
    before: list[LogLine] = []  # 最初のコマンドより前の行
    groups: list[tuple[PromptMatch, list[LogLine]]] = []
    for line, found in zip(log_file.lines, prompts):
        if found is not None and found.command:
            groups.append((found, [line]))
        elif groups:
            groups[-1][1].append(line)
        else:
            before.append(line)
    segments = _chunks(before, chunk_lines)
    for found, lines in groups:
        segments.append(_command_segment(found, lines))
    return segments


def _chunks(lines: Sequence[LogLine], chunk_lines: int) -> list[Segment]:
    result: list[Segment] = []
    for start in range(0, len(lines), chunk_lines):
        part = tuple(lines[start : start + chunk_lines])
        first, last = part[0], part[-1]
        result.append(
            Segment(
                kind=KIND_CHUNK,
                heading=f"{first.source} {first.line_no}〜{last.line_no}行目",
                prompt=None,
                command=None,
                source=first.source,
                file_index=first.file_index,
                first_line=first.line_no,
                last_line=last.line_no,
                lines=part,
                output="\n".join(line.text for line in part),
            )
        )
    return result


def _command_segment(found: PromptMatch, lines: list[LogLine]) -> Segment:
    first, last = lines[0], lines[-1]
    return Segment(
        kind=KIND_COMMAND,
        heading=found.command,
        prompt=found.prompt,
        command=found.command,
        source=first.source,
        file_index=first.file_index,
        first_line=first.line_no,
        last_line=last.line_no,
        lines=tuple(lines),
        output="\n".join(line.text for line in lines[1:]),
    )
