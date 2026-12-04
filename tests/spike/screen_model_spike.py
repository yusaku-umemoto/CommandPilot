"""REQ-12 の試し：ConvoyPilot の読み方（①）と pyte の見えない画面（②）を、作った端末の記録で比べる試験用の部品。

製品のコードではない（見えない画面の製品の部品は REQ-21）。ここに書くのは次のものだけ：
- 記録（tests/fixtures/transcripts/*.json）の読み込み
- ①：受け取った文字をつなぎ、写した matching_copy → last_line で最後の行を読む
- ②：同じ幅・高さの pyte の画面に同じ順で流し、カーソルの行を読む（代替画面かどうかは受け取った文字から自分で数える）
- 正しいかどうかの判定、表・割合・合否の計算、Markdown の表の組み立て

表を作り直して notes に貼るときは、リポジトリの直下から
`.venv/bin/python -m tests.spike.screen_model_spike` で、貼る部分を標準出力に出す。
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import pyte

from commandpilot.terminal.normalize import last_line, matching_copy

ROOT = Path(__file__).resolve().parent.parent.parent
TRANSCRIPT_DIR = ROOT / "tests" / "fixtures" / "transcripts"
NOTES_PATH = ROOT / "docs" / "notes" / "screen-model-spike.md"
TABLE_START = "<!-- spike-table:start -->"
TABLE_END = "<!-- spike-table:end -->"

# 合格の目安（ADR-0009 決定1・claude-judgments 20）：②のプロンプトの正解が 95% 以上で、①より悪いシェルが無いこと
PASS_RATIO = 0.95

# 代替画面に入る・出る合図の番号（xterm の ?47・?1047・?1049）
ALT_SCREEN_MODES = frozenset({47, 1047, 1049})
_PRIVATE_MODE = re.compile(r"\x1b\[\?([0-9;]+)([hl])")

# 上へ流れて画面から消えた行も追えるように、履歴を多めに持つ（エコーを読むときだけ使う）
HISTORY_LINES = 10_000


# --- 記録 -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Transcript:
    """作った端末の記録1件。`chunks[command_sent_at:]` が、最後のコマンドを送った後に届いた塊。"""

    name: str
    shell: str
    description: str
    width: int
    height: int
    chunks: tuple[str, ...]
    command_sent_at: int
    command: str
    prompt_line: str | None  # 正しい答え：最後のプロンプトの行。全画面のアプリの中なら None
    echo_text: str  # 正しい答え：エコーされたコマンドの文字
    fullscreen: bool  # 正しい答え：全画面のアプリ（代替画面）の中か

    @property
    def after_send(self) -> tuple[str, ...]:
        return self.chunks[self.command_sent_at :]


def parse_transcript(data: dict) -> Transcript:
    answer = data["answer"]
    return Transcript(
        name=data["name"],
        shell=data["shell"],
        description=data["description"],
        width=data["width"],
        height=data["height"],
        chunks=tuple(data["chunks"]),
        command_sent_at=data["command_sent_at"],
        command=data["command"],
        prompt_line=answer["prompt_line"],
        echo_text=answer["echo_text"],
        fullscreen=answer["fullscreen"],
    )


def load_transcripts(directory: Path = TRANSCRIPT_DIR) -> list[Transcript]:
    return [parse_transcript(json.loads(path.read_text(encoding="utf-8"))) for path in sorted(directory.glob("*.json"))]


# --- 代替画面の数え方 ---------------------------------------------------------------------------


def alt_screen_state(text: str) -> bool:
    """受け取った文字（全部をつないだもの）の最後の合図で、代替画面に入っているかを決める。

    ESC[?1049h・ESC[?47h・ESC[?1047h で入り、同じ番号の l で出る。`;` で区切って並んだ番号（ESC[?1049;25h）も見る。
    つないだ全体から探すので、塊の境目で切れた合図も拾える。
    """
    inside = False
    for match in _PRIVATE_MODE.finditer(text):
        for number in match.group(1).split(";"):
            if number.isdigit() and int(number) in ALT_SCREEN_MODES:
                inside = match.group(2) == "h"
    return inside


# --- ①ConvoyPilot の読み方 -----------------------------------------------------------------------


@dataclass(frozen=True)
class ConvoyReading:
    prompt: str  # 最後の行（全画面かどうかは判定しないので、いつも何かを答える）
    echo_found: bool
    echo_line: str | None  # 取れたときの、エコーが見つかった行（右の空白を除く）


def convoy_echo_line(copy: str, command: str) -> str | None:
    """送ったコマンドの文字を、写しの先頭から順に拾っていき、全部そろった行を返す（ConvoyPilot の照合と同じ考え）。"""
    if not command:
        return None
    wanted = 0
    for position, char in enumerate(copy):
        if char == command[wanted]:
            wanted += 1
            if wanted == len(command):
                start = copy.rfind("\n", 0, position) + 1
                end = copy.find("\n", position)
                return copy[start : len(copy) if end == -1 else end].rstrip()
    return None


def read_with_convoypilot(transcript: Transcript) -> ConvoyReading:
    after = transcript.after_send
    echo_found = False
    echo_line: str | None = None
    for arrived in range(1, len(after) + 1):  # 塊が1つ届くたびに確かめる
        line = convoy_echo_line(matching_copy("".join(after[:arrived])), transcript.command)
        if line is not None and line.endswith(transcript.echo_text):
            echo_found, echo_line = True, line
            break
    return ConvoyReading(prompt=last_line(matching_copy("".join(after))), echo_found=echo_found, echo_line=echo_line)


# --- ②見えない画面（pyte） -------------------------------------------------------------------------


@dataclass(frozen=True)
class PyteReading:
    prompt: str | None  # カーソルの行のうち、カーソルより左を取り、右の空白を除いたもの。代替画面の中では None
    whole_line: str  # 比べるため：カーソルの行の全体から右の空白だけを除いたもの（右プロンプトが残る）
    fullscreen: bool  # 受け取った文字から自分で数えた、代替画面の中か
    pyte_mode_flag: bool  # pyte の印の一覧に、代替画面の番号が入っているか（pyte は画面を切り替えない）
    echo_found: bool


def _row_text(line, width: int) -> str:
    return "".join(line[x].data for x in range(width))


def _all_rows(screen: pyte.HistoryScreen) -> list[str]:
    """上へ流れて消えた行（履歴）に、今の画面の行を続けたもの。"""
    return [_row_text(line, screen.columns) for line in screen.history.top] + list(screen.display)


def _echo_from(screen: pyte.HistoryScreen, anchor: tuple[int, int], echo_text: str) -> bool:
    """送る直前のカーソルの位置から、その行の残りと続く行をつないだ文字の先頭が、正しいエコーと同じか。

    折り返した行は右端まで埋まっているので、空白を削らずにつなぐ。
    """
    row, column = anchor
    rows = _all_rows(screen)
    if row >= len(rows):
        return False
    return (rows[row][column:] + "".join(rows[row + 1 :])).startswith(echo_text)


def read_with_pyte(transcript: Transcript) -> PyteReading:
    plain = pyte.Screen(transcript.width, transcript.height)
    plain_stream = pyte.Stream(plain)
    history = pyte.HistoryScreen(transcript.width, transcript.height, history=HISTORY_LINES)
    history_stream = pyte.Stream(history)

    def feed(chunk: str) -> None:
        plain_stream.feed(chunk)
        history_stream.feed(chunk)

    for chunk in transcript.chunks[: transcript.command_sent_at]:
        feed(chunk)
    anchor = (len(history.history.top) + history.cursor.y, history.cursor.x)  # 送る直前のカーソルの位置
    echo_found = False
    for chunk in transcript.after_send:  # 塊が1つ届くたびに確かめる
        feed(chunk)
        if not echo_found and _echo_from(history, anchor, transcript.echo_text):
            echo_found = True

    fullscreen = alt_screen_state("".join(transcript.chunks))
    line = plain.display[plain.cursor.y]
    return PyteReading(
        prompt=None if fullscreen else line[: plain.cursor.x].rstrip(),
        whole_line=line.rstrip(),
        fullscreen=fullscreen,
        pyte_mode_flag=any((mode << 5) in plain.mode for mode in ALT_SCREEN_MODES),
        echo_found=echo_found,
    )


def pyte_alt_screen_facts() -> dict[str, bool]:
    """pyte 0.8.2 が代替画面を持たないことを、小さな流れで確かめた事実（notes に書く）。"""
    screen = pyte.Screen(20, 5)
    stream = pyte.Stream(screen)
    stream.feed("main line\r\n$ ")
    before = (screen.cursor.y, screen.cursor.x)
    stream.feed("\x1b[?1049h")
    flag_after_enter = (1049 << 5) in screen.mode
    stream.feed("\x1b[H\x1b[2Jalt")
    main_survives_enter = any("main line" in row for row in screen.display)
    stream.feed("\x1b[?1049l")
    flag_after_exit = (1049 << 5) in screen.mode
    main_restored = any("main line" in row for row in screen.display)
    cursor_restored = (screen.cursor.y, screen.cursor.x) == before
    return {
        "mode_flag_after_enter": flag_after_enter,
        "main_survives_enter": main_survives_enter,
        "mode_flag_after_exit": flag_after_exit,
        "main_restored_after_exit": main_restored,
        "cursor_restored_after_exit": cursor_restored,
    }


# --- 正しいかどうか・表・割合・合否 ---------------------------------------------------------------


def prompt_is_correct(expected: str | None, got: str | None) -> bool:
    """読み方が返した最後の行が、正しい答えのプロンプトの行と、右の空白を除いて一致する。

    全画面のアプリの中（expected が None）では、「プロンプトにいない」（got が None）と答えれば正しい。
    """
    if expected is None:
        return got is None
    return got is not None and got.rstrip() == expected.rstrip()


@dataclass(frozen=True)
class Row:
    name: str
    shell: str
    convoy_prompt_ok: bool
    pyte_prompt_ok: bool
    convoy_echo_ok: bool
    pyte_echo_ok: bool
    fullscreen_expected: bool
    fullscreen_pyte: bool


def judge(transcript: Transcript) -> tuple[Row, ConvoyReading, PyteReading]:
    convoy = read_with_convoypilot(transcript)
    seen = read_with_pyte(transcript)
    row = Row(
        name=transcript.name,
        shell=transcript.shell,
        convoy_prompt_ok=prompt_is_correct(transcript.prompt_line, convoy.prompt),
        pyte_prompt_ok=prompt_is_correct(transcript.prompt_line, seen.prompt),
        convoy_echo_ok=convoy.echo_found,
        pyte_echo_ok=seen.echo_found,
        fullscreen_expected=transcript.fullscreen,
        fullscreen_pyte=seen.fullscreen,
    )
    return row, convoy, seen


def build_rows(transcripts: Sequence[Transcript]) -> list[Row]:
    return [judge(transcript)[0] for transcript in transcripts]


@dataclass(frozen=True)
class Summary:
    total: int
    convoy_prompt: int
    pyte_prompt: int
    convoy_echo: int
    pyte_echo: int
    fullscreen_correct: int  # ②の全画面の判定が正しい件数
    worse_shells: tuple[str, ...]  # ②が①より悪いシェル（出てきた順）
    passed: bool

    @property
    def convoy_prompt_ratio(self) -> float:
        return self.convoy_prompt / self.total

    @property
    def pyte_prompt_ratio(self) -> float:
        return self.pyte_prompt / self.total

    @property
    def convoy_echo_ratio(self) -> float:
        return self.convoy_echo / self.total

    @property
    def pyte_echo_ratio(self) -> float:
        return self.pyte_echo / self.total


def worse_shells(rows: Sequence[Row]) -> tuple[str, ...]:
    """シェルごとに数え、②のプロンプトの正解の数か、エコーが取れた数のどちらかが①より少ないシェル。

    ADR-0009 の条件はプロンプトとエコーの両方に触れているので、厳しいほうに合わせる。
    """
    shells: dict[str, list[int]] = {}
    for row in rows:
        counts = shells.setdefault(row.shell, [0, 0, 0, 0])
        counts[0] += row.convoy_prompt_ok
        counts[1] += row.pyte_prompt_ok
        counts[2] += row.convoy_echo_ok
        counts[3] += row.pyte_echo_ok
    return tuple(shell for shell, c in shells.items() if c[1] < c[0] or c[3] < c[2])


def summarize(rows: Sequence[Row]) -> Summary:
    if not rows:
        raise ValueError("記録が0件では割合を出せません")
    worse = worse_shells(rows)
    pyte_prompt = sum(row.pyte_prompt_ok for row in rows)
    return Summary(
        total=len(rows),
        convoy_prompt=sum(row.convoy_prompt_ok for row in rows),
        pyte_prompt=pyte_prompt,
        convoy_echo=sum(row.convoy_echo_ok for row in rows),
        pyte_echo=sum(row.pyte_echo_ok for row in rows),
        fullscreen_correct=sum(row.fullscreen_pyte == row.fullscreen_expected for row in rows),
        worse_shells=worse,
        passed=pyte_prompt / len(rows) >= PASS_RATIO and not worse,
    )


def _mark(ok: bool) -> str:
    return "○" if ok else "×"


def percent(count: int, total: int) -> str:
    return f"{count / total * 100:.1f}%"


def render_table(rows: Sequence[Row]) -> str:
    lines = [
        "| 記録 | シェル | ①プロンプト | ②プロンプト | ①エコー | ②エコー | 全画面（正しい答え） | 全画面（②） |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        lines.append(
            f"| {row.name} | {row.shell} | {_mark(row.convoy_prompt_ok)} | {_mark(row.pyte_prompt_ok)} "
            f"| {_mark(row.convoy_echo_ok)} | {_mark(row.pyte_echo_ok)} "
            f"| {'全画面' if row.fullscreen_expected else '通常'} | {'全画面' if row.fullscreen_pyte else '通常'}"
            f"{'' if row.fullscreen_pyte == row.fullscreen_expected else '（誤り）'} |"
        )
    return "\n".join(lines)


def render_report(rows: Sequence[Row]) -> str:
    """notes に貼る部分：表・割合・②が①より悪かったシェル・合否。"""
    summary = summarize(rows)
    total = summary.total
    lines = [
        render_table(rows),
        "",
        f"- ①のプロンプトの正解：{summary.convoy_prompt}/{total}（{percent(summary.convoy_prompt, total)}）",
        f"- ②のプロンプトの正解：{summary.pyte_prompt}/{total}（{percent(summary.pyte_prompt, total)}）",
        f"- ①のエコーが取れた：{summary.convoy_echo}/{total}（{percent(summary.convoy_echo, total)}）",
        f"- ②のエコーが取れた：{summary.pyte_echo}/{total}（{percent(summary.pyte_echo, total)}）",
        f"- ②の全画面の判定が正しい：{summary.fullscreen_correct}/{total}（①は判定しない）",
        "- ②が①より悪いシェル：" + ("、".join(summary.worse_shells) if summary.worse_shells else "なし"),
        f"- 判定：{'合格' if summary.passed else '不合格'}"
        f"（②のプロンプトの正解 {percent(summary.pyte_prompt, total)}、目安 {PASS_RATIO * 100:.0f}% 以上"
        f"{'、①より悪いシェルあり' if summary.worse_shells else '、①より悪いシェルなし'}）",
    ]
    return "\n".join(lines)


def notes_block(text: str) -> str:
    """notes の中の、目印で挟んだ部分。"""
    start = text.index(TABLE_START) + len(TABLE_START)
    return text[start : text.index(TABLE_END)].strip("\n")


def main() -> None:
    rows = build_rows(load_transcripts())
    print(TABLE_START)
    print(render_report(rows))
    print(TABLE_END)


if __name__ == "__main__":
    main()
