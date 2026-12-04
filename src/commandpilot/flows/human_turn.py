"""人の番（REQ-86。ADR-0042 決定4）：AI の作業を終わらせずに人に渡し、［AI に戻す］で同じ作業を続けるための部品。

AI の欄の［手動で操作］を押すと、作業は終わらず「人の番」で待つ（流れ ``investigate.py`` が、今の中止を見る所で人の番に入り、``HumanTurnPort`` の ``wait`` で待つ）。
［AI に戻す］で、人の番の間に人が打ったコマンドと結果を、端末ログ（生ログ・操作記録）から読み、調査メモの事実にして AI に渡す。このファイルは、その読み取りだけを持つ。

- **読むのは、人の番の間に足された分だけ**：人の番の始めに、2つのファイルの場所と大きさを覚える（``snapshot_logs``）。戻すときの今の大きさとの間だけを読む。
  生ログだけは、始めの位置がある行の頭から読む（最初のプロンプトを欠かさないため）
- **コマンド（REQ-92）**：判定に使うのは、**実際に実行された1行の全体**。操作記録（②）の「送った」（人の打鍵・貼り付け・登録コマンド）を、改行が来るまで順につなぐ（``human_lines.py``。
  2秒の間で分かれた ``cat /etc/`` ＋ ``shadow`` も1行に戻る）。パスワードの入力は、文字が記録に無いので「パスワードを入力（記録しない）」とだけ扱う
  - 文字とバックスペースだけの行は、打った文字がコマンド
  - Tab・矢印・Ctrl+R など、打った文字だけでは実行した行が決まらない行は、生ログのプロンプトの行に機器が返した（エコーした）コマンドを取る。
    取れない・数が合わない・打った文字と食い違うときは「確かめられない」
  - 人の番の前から打ちかけの文字がある・［AI に戻す］の時に改行がまだ・続きの行がある形・履歴の展開、なども「確かめられない」
- **結果**：生ログの足された分を、ログの調査が使っている「読める形に整える」部品で整える。コマンドの印は、**プロンプトの行のうち、コマンドが完全に同じ行**。
  出力は、印の次の行から、その後で最初に出るプロンプトの行の手前まで。印が見つからないときは、まとめて1件にする
- **安全**：LLM に渡してよいかは、呼ぶ側（流れ）が渡す判定（``allowed_of``。秘密のファイルを読む形・フォルダの許可）をコマンドごとに当てる。渡せないものは「渡していない」の注記だけにする。
  - ssh・telnet などで別の機器へ移る形のコマンド（``is_hop``）があれば、その後の出力は渡さない（別の機器のフォルダが LLM を許しているかを確かめられないため）
  - **「確かめられない」コマンドの出力は渡さない**。その後ろの出力も、次に確かめられるコマンド（ふつうに打った行で、プロンプトの機器名が最初と同じ行）がはっきり決まるまで渡さない。
    コマンドの文字も、LLM に渡す文には出さない（「確認できなかったコマンド」とだけ書く）
  - 端末ログが続いていない（一時停止・ファイルの切り替え・書けない・ログを取っていない）ときは、何も渡さず注記だけにする（人がログを止めた意図を守る）
- **上限**：20件まで。超えた分は「ほかに N 個のコマンドを人が打ちました（省略）」の1件にまとめる（省略する分も、まとめて1件にするときの判定には入る）
- 伏せ字（``mask``）と長さの切り方（``cut``）は呼ぶ側が渡す。このファイルは端末・作業記録・LLM を知らない（読むだけ。書かない）

``HumanTurnPort`` は、流れが画面とやり取りする口（画面の AI の欄が実体を作る）。承認を通す口ではない。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol

from commandpilot.flows import human_lines as hl
from commandpilot.tools.logs.prompt import PromptMatch, detect_prompts
from commandpilot.tools.logs.readable import make_readable
from commandpilot.tools.logs.timestamp import parse_timestamp

MARK_HUMAN: Final = "［人が打った］"  # 調査メモの事実の根拠のコマンドの先頭に付ける印
MAX_COMMANDS: Final = 20  # Claude の判断（決定者に未確認）：事実にする人のコマンドの数の上限（依頼書の 4-3）
MAX_RAW_BYTES: Final = 4_000_000  # 生ログから読む大きさの上限（人の番の間に足された分。超えたら、読めた分で作る）
EVENTS_LOOKBACK_BYTES: Final = 256 * 1024  # 人の番の前から打ちかけの文字があったかを見るために戻って読む操作記録の大きさ
RAW_LOOKBACK_BYTES: Final = 64 * 1024  # 始めの位置がある行の頭を探すために戻って読む生ログの大きさ
STATE_RECORDING: Final = "recording"

RESUME: Final = "resume"
ABORT: Final = "abort"

NOTE_NO_LOG: Final = "人の番の間の端末ログが無いため、人が打ったコマンドは AI に渡していません"
NOTE_HOPPED: Final = "人が別の機器へ移ったため、その後の出力は渡していません"
NOTE_UNVERIFIED: Final = (
    "人が打ったコマンドのうち、実行した行を端末ログから確認できないものがあったため、その出力と、次に確認できるコマンドまでの出力は渡していません"
)
NOTE_PASSWORD: Final = "人がパスワードを入力しました（入力した文字は記録していません）"
REASON_HOPPED: Final = "別の機器へ移った後のため"
REASON_UNVERIFIED: Final = "実行した行を端末ログから確認できなかったため"
REASON_AFTER_UNVERIFIED: Final = "確認できなかったコマンドの後で、次に確認できるコマンドまでの出力のため"
REASON_END_UNKNOWN: Final = "出力の終わりが決まらないため"
REASON_OVER_LIMIT: Final = "20件を超えたため省略"
NOT_SPLIT_NOTE: Final = "（コマンドごとには分けられなかったため、まとめて1件にしています）"
UNVERIFIED_LABEL: Final = "（確認できなかったコマンド）"


class HumanTurnPort(Protocol):
    """流れが人の番で使う、画面とのやり取りの口（実体は画面の AI の欄。CLI・実験室は渡さない＝今と同じ動き）。承認を通す口ではない。"""

    def requested(self) -> bool:
        """［手動で操作］が押されているか（流れが、今の中止を見る所で見る）。"""
        ...

    def enter(self, info: dict[str, Any]) -> None:
        """人の番に入った（info に round・task_id）。画面は端末を人に渡し、［AI に戻す］を出す。"""
        ...

    def wait(self) -> str:
        """［AI に戻す］（``RESUME``）か、中止・タブを閉じた・アプリを閉じた（``ABORT``）まで待つ。待つ時間は、どの上限にも数えない。"""
        ...

    def resumed(self, info: dict[str, Any]) -> None:
        """AI に戻した（info に handed・skipped・seconds）。画面は［手動で操作］に戻す。"""
        ...


@dataclass(frozen=True)
class LogSnapshot:
    """人の番の始めの端末ログの目印（``LogFilesInfo``。ログを取っていないときは None）。"""

    info: Any | None


def snapshot_logs(info: Any | None) -> LogSnapshot:
    """人の番の始めに、2つのファイルの場所と大きさを覚える（``GateLink.log_info()`` の値を渡す）。"""
    return LogSnapshot(info)


@dataclass(frozen=True)
class HumanFact:
    """調査メモの事実にする1件。command は印（［人が打った］）つきの根拠のコマンド（伏せ字の後）、handed は結果を AI に渡したか。"""

    statement: str
    command: str
    handed: bool = True


@dataclass(frozen=True)
class HumanTurnResult:
    """人の番の間に人が打ったコマンドの読み取りの結果。facts は事実にする並び（上限つき）、total は人が打ったコマンドの数。"""

    facts: tuple[HumanFact, ...] = ()
    handed: int = 0  # 事実として渡した数（結果つき・パスワードの注記）
    skipped: int = 0  # 渡さなかった数（理由は reasons）
    total: int = 0
    reasons: tuple[str, ...] = ()  # 渡さなかった理由（重ならない並び）
    notes: tuple[str, ...] = ()  # 人向けの注記（ログが続いていない・別の機器へ移った・確かめられないコマンドがあった）
    log_ok: bool = True


# --------------------------------------------------------------------------- ファイルの読み取り


def _read_added(path: Path | None, start: int, end: int, *, whole_lines: bool) -> str | None:
    """ファイルの start〜end のバイトを読む。読めない・場所が無いときは None。whole_lines が真なら、最後の改行までに切る（書きかけの行を読まない）。"""
    if path is None:
        return None
    if end <= start:
        return ""
    try:
        with path.open("rb") as handle:
            handle.seek(start)
            data = handle.read(min(end - start, MAX_RAW_BYTES))
    except OSError:
        return None
    if whole_lines and not data.endswith(b"\n"):
        data = data[: data.rfind(b"\n") + 1]
    return data.decode("utf-8", errors="replace")


def _read_raw(path: Path | None, start: int, end: int) -> tuple[str, str, bool, bool] | None:
    """生ログを、start がある行の頭から end まで読む。(start より前の文字, start から end までの文字, 行の頭を確かめられたか, start が行の頭そのものか)。読めないときは None。
    前の文字は、最初のプロンプトを見つけるためだけに使う（LLM に渡す本文には入れない）。
    行の頭が遠すぎて見つからないときは、確かめられたかを偽にする（最初の行のプロンプトを信用しない）。"""
    if path is None:
        return None
    try:
        with path.open("rb") as handle:
            back = min(start, RAW_LOOKBACK_BYTES)
            handle.seek(start - back)
            head = handle.read(back)
            cut = head.rfind(b"\n")
            reliable = cut >= 0 or start - back == 0
            prefix = head[cut + 1 :] if cut >= 0 else head
            data = handle.read(min(max(end - start, 0), MAX_RAW_BYTES)) if end > start else b""
    except OSError:
        return None
    return prefix.decode("utf-8", errors="replace"), data.decode("utf-8", errors="replace"), reliable, reliable and not prefix


def _pending_before(path: Path | None, start: int) -> bool:
    """人の番が始まる前から、打ちかけの文字（改行がまだ）があったか。読めないときは「あった」とする（確かめられない側）。"""
    if path is None:
        return True
    if start <= 0:
        return False
    begin = max(0, start - EVENTS_LOOKBACK_BYTES)
    text = _read_added(path, begin, start, whole_lines=True)
    if text is None:
        return True
    if begin > 0:  # 途中から読んだので、最初の欠けた行は捨てる
        text = text[text.find("\n") + 1 :] if "\n" in text else ""
    return hl.assemble(text).pending


def _continuous(before: Any | None, now: Any | None, events_text: str | None) -> bool:
    """人の番の間、端末ログが途切れず書かれていたか。"""
    if before is None or now is None:
        return False
    if before.state != STATE_RECORDING or now.state != STATE_RECORDING:
        return False
    if before.raw_path != now.raw_path or before.events_path != now.events_path or before.raw_path is None or before.events_path is None:
        return False
    if now.raw_size < before.raw_size or now.events_size < before.events_size:
        return False
    return events_text is not None


def _output_lines(raw_text: str) -> list[str]:
    """生ログの足された分を、読める形の行にする（行頭の時刻を除き、制御文字を処理する）。改行（LF）だけで行に分ける（行の中の CR は書き直しとして読む）。"""
    lines = raw_text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    result: list[str] = []
    for line in lines:
        _when, rest = parse_timestamp(line)
        result.append(make_readable(rest))
    return result


# --------------------------------------------------------------------------- コマンドごとに分ける


def _host_of(match: PromptMatch) -> str:
    """プロンプトの機器名（``user@web01:~`` → ``web01``。``su`` で root になっても同じ名前のまま）。"""
    name = match.device
    if "@" in name:
        name = name.split("@", 1)[1]
    return re.split(r"[:\s]", name, maxsplit=1)[0]


@dataclass
class _Row:
    line: hl.TypedLine
    status: str  # "ok"・"unsure"・"password"
    command: str = ""  # ok のとき、判定に使う実行された1行
    anchor: int = -1  # ok のとき、プロンプトの行の番号
    plain: bool = False  # ふつうに打った行（打った文字がそのままコマンド）か
    window: tuple[int, int] = (0, 0)  # 確認できない行のとき：この行が実行されたはずの、生ログの行の範囲（印の付いた前後の行の間。終わりは含まない）


def _echo_matches(expect: hl.Expect, echo: str) -> bool:
    if expect.kind == hl.EXPECT_EXACT:
        return echo == expect.text
    if expect.kind == hl.EXPECT_PREFIX:
        return echo.startswith(expect.text)
    return True


def _echo_is_complete(echo: str) -> bool:
    """エコーの1行が、続きの行のある形・履歴の展開・ヒアドキュメントでないか。"""
    return not (hl.needs_more(echo) or hl.has_history_expansion(echo) or hl.heredoc_delimiter(echo) is not None)


def _settle_gap(
    rows: Sequence[_Row], low: int, high: int, prompts: Sequence[PromptMatch | None], base: str | None
) -> None:
    """印の付いた2つの行（low と high。どちらも含まない）の間にある、エコーで決める行を、プロンプトの行の並びと順に当てる。合わなければ全部「確かめられない」のまま。"""
    for row in rows:
        row.window = (low + 1, high)
    if not rows or base is None or any(row.line.kind == hl.KIND_UNSURE for row in rows):
        return
    candidates = [
        index
        for index in range(low + 1, high)
        if (found := prompts[index]) is not None and found.command and _host_of(found) == base
    ]
    if len(candidates) != len(rows):
        return
    echoes = [prompts[index].command for index in candidates]  # type: ignore[union-attr]
    if not all(_echo_matches(row.line.expect, echo) for row, echo in zip(rows, echoes, strict=True)):
        return
    for row, index, echo in zip(rows, candidates, echoes, strict=True):
        if _echo_is_complete(echo):
            row.status, row.command, row.anchor = "ok", echo, index


def _resolve(
    typed: Sequence[hl.TypedLine], lines: Sequence[str], prompts: Sequence[PromptMatch | None], base: str | None, *, bare_first: bool = False
) -> list[_Row] | None:
    """打った行ごとに、実行された1行とプロンプトの行を決める。ふつうに打った行の印が見つからなければ None（まとめて1件にする）。

    印はプロンプトの行のうち、コマンドが完全に同じ行。ただし、人の番の始めが行の頭そのもので、最初の行がプロンプト無しにコマンドそのものだけのときは、その行も印にする
    （プロンプトを出さない端末・偽の端末の記録。この行に当たるのは最初のコマンドだけ）。"""
    rows = [_Row(line, "password" if line.kind == hl.KIND_PASSWORD else "unsure") for line in typed]
    position = 0
    for row in rows:
        if row.line.kind != hl.KIND_PLAIN:
            continue
        command = row.line.command
        found = next(
            (
                index
                for index in range(position, len(lines))
                if (prompts[index] is not None and prompts[index].command == command)  # type: ignore[union-attr]
                or (index == 0 and bare_first and prompts[0] is None and lines[0].strip() == command)
            ),
            None,
        )
        if found is None:
            return None
        row.status, row.command, row.anchor, row.plain = "ok", row.line.command, found, True
        position = found + 1
    previous = -1
    gap: list[_Row] = []
    for row in rows:
        if row.line.kind == hl.KIND_PASSWORD:
            continue
        if row.plain:
            _settle_gap(gap, previous, row.anchor, prompts, base)
            gap = []
            previous = row.anchor
        else:
            gap.append(row)
    _settle_gap(gap, previous, len(lines), prompts, base)
    return rows


def _output_of(lines: Sequence[str], prompts: Sequence[PromptMatch | None], anchor: int) -> tuple[str, bool]:
    """印の次の行から、その後で最初に出るプロンプトの行の手前までの出力と、プロンプトの行で終わっているか。"""
    end = next((index for index in range(anchor + 1, len(lines)) if prompts[index] is not None), len(lines))
    body = list(lines[anchor + 1 : end])
    while body and not body[-1].strip():
        body.pop()
    return "\n".join(body), end < len(lines)


def _window_hops(prompts: Sequence[PromptMatch | None], window: tuple[int, int], is_hop: Callable[[str], bool]) -> bool:
    """範囲の中の、生ログで検出したプロンプトの行のコマンドに、移る形が1つでもあるか（多めに見つける向き）。"""
    low, high = window
    return any(found is not None and found.command and is_hop(found.command) for found in prompts[low:high])


def _unverified_fact(reason: str) -> HumanFact:
    return HumanFact(
        f"人が打ったコマンド：{UNVERIFIED_LABEL}\n出力は（{reason}）のため LLM に渡していません", f"{MARK_HUMAN} {UNVERIFIED_LABEL}", handed=False
    )


def read_human_turn(
    before: LogSnapshot,
    now: Any | None,
    *,
    mask: Callable[[str], str],
    cut: Callable[[str], str],
    allowed_of: Callable[[str], tuple[bool, str]],
    is_hop: Callable[[str], bool] = lambda _command: False,
    limit: int = MAX_COMMANDS,
) -> HumanTurnResult:
    """人の番の間に人が打ったコマンドと結果を、事実の並びにして返す（読むだけ。記録は書かない）。

    now は戻すときの ``GateLink.log_info()``。mask は伏せ字（関所と同じ決まり）、cut は長さの切り方（基本情報と同じ：頭と尻を残して中略）、
    allowed_of はコマンド（伏せ字の前。実行された1行）→（出力を LLM に渡してよいか, 渡せない理由の文）、is_hop は別の機器へ乗り込む形か。
    """
    info_before = before.info
    if info_before is None or now is None:
        return HumanTurnResult(notes=(NOTE_NO_LOG,), log_ok=False)
    events_text = _read_added(info_before.events_path, info_before.events_size, now.events_size, whole_lines=True) if (
        info_before.events_path is not None and now.events_size >= info_before.events_size
    ) else None
    if not _continuous(info_before, now, events_text):
        return HumanTurnResult(notes=(NOTE_NO_LOG,), log_ok=False)
    assert events_text is not None
    assembled = hl.assemble(events_text, pending_before=_pending_before(info_before.events_path, info_before.events_size))
    if assembled.broken:
        return HumanTurnResult(notes=(NOTE_NO_LOG,), log_ok=False)
    typed = assembled.lines
    if not typed:
        return HumanTurnResult()

    raw = _read_raw(info_before.raw_path, info_before.raw_size, now.raw_size)
    head_text, raw_text, reliable, at_line_start = raw if raw is not None else ("", "", False, False)
    lines = _output_lines(head_text + raw_text)
    prompts = detect_prompts(lines)
    first = prompts[0] if (lines and reliable) else None
    base = _host_of(first) if first is not None else None
    rows = _resolve(typed, lines, prompts, base, bare_first=at_line_start)
    if rows is None:  # コマンドごとに分けられない：まとめて1件にする
        # 本文は、人の番の間に足された分だけ（始めの位置より前の文字は、プロンプトを見つけるためだけに読んだもの）
        prompt_commands = [found.command for found in prompts if found is not None and found.command]
        return _whole(typed, limit, _output_lines(raw_text), prompt_commands, mask=mask, cut=cut, allowed_of=allowed_of, is_hop=is_hop)

    shown = rows[:limit]
    over = rows[limit:]
    facts: list[HumanFact] = []
    reasons: list[str] = []
    notes: list[str] = []
    handed = skipped = 0
    hopped = False
    tainted = False  # 確かめられないコマンドの後で、次に確かめられるコマンドが出るまで
    unverified = any(row.status == "unsure" for row in rows)

    def refuse(command: str, reason: str) -> None:
        nonlocal skipped
        facts.append(HumanFact(f"人が打ったコマンド：{mask(command)}\n出力は（{mask(reason)}）のため LLM に渡していません", f"{MARK_HUMAN} {mask(command)}", handed=False))
        skipped += 1
        if reason not in reasons:
            reasons.append(reason)

    for number, row in enumerate(shown):
        if row.status == "password":
            facts.append(HumanFact(NOTE_PASSWORD, f"{MARK_HUMAN} （パスワードの入力）"))
            handed += 1
            continue
        if row.status == "unsure":
            tainted = True
            if not hopped and _window_hops(prompts, row.window, is_hop):  # 何を実行したか分からない行でも、生ログのプロンプトの行に移る形が見えていれば、移ったとみなす
                hopped = True
                if NOTE_HOPPED not in notes:
                    notes.append(NOTE_HOPPED)
            facts.append(_unverified_fact(REASON_UNVERIFIED))
            skipped += 1
            if REASON_UNVERIFIED not in reasons:
                reasons.append(REASON_UNVERIFIED)
            continue
        command = row.command
        hop_here = is_hop(command)  # 出力を渡すかどうかに関係なく、分かっているコマンドには必ず当てる
        if hopped:
            refuse(command, REASON_HOPPED)
            continue
        if hop_here:
            hopped = True
            if NOTE_HOPPED not in notes:
                notes.append(NOTE_HOPPED)
            refuse(command, allowed_of(command)[1] or REASON_HOPPED)
            continue
        if tainted:
            recovers = row.plain and 0 <= row.anchor < len(prompts) and prompts[row.anchor] is not None and _host_of(prompts[row.anchor]) == base  # type: ignore[arg-type]
            if not recovers:
                unverified = True
                if row.plain:
                    refuse(command, REASON_AFTER_UNVERIFIED)
                else:
                    facts.append(_unverified_fact(REASON_AFTER_UNVERIFIED))
                    skipped += 1
                    if REASON_AFTER_UNVERIFIED not in reasons:
                        reasons.append(REASON_AFTER_UNVERIFIED)
                continue
            tainted = False
        output, terminated = _output_of(lines, prompts, row.anchor)
        following = [item for item in rows[number + 1 :] if item.status != "password"]
        if following and (not terminated or (following[0].status != "ok" and not following[0].line.unfinished)):
            # 出力の終わり（次のプロンプトの行）が決まらない。次の行が確認できない行のときも、その行の出力を飲み込むおそれがあるので決まらないとする
            unverified = True
            refuse(command, REASON_END_UNKNOWN)
            continue
        allowed, reason = allowed_of(command)
        if allowed:
            body = cut(mask(output)) if output.strip() else "（出力なし）"
            marked = f"{MARK_HUMAN} {mask(command)}"
            facts.append(HumanFact(f"人が打ったコマンド：{mask(command)}\n結果：{body}", marked))
            handed += 1
        else:
            refuse(command, reason)
    if over:
        facts.append(HumanFact(f"ほかに {len(over)} 個のコマンドを人が打ちました（省略）", f"{MARK_HUMAN} （省略）", handed=False))
        skipped += len(over)
        reasons.append(REASON_OVER_LIMIT)
    if unverified:
        notes.append(NOTE_UNVERIFIED)
    return HumanTurnResult(tuple(facts), handed, skipped, len(typed), tuple(reasons), tuple(notes), True)


def _whole(
    typed: Sequence[hl.TypedLine], limit: int, lines: Sequence[str], prompt_commands: Sequence[str], *, mask: Callable[[str], str], cut: Callable[[str], str],
    allowed_of: Callable[[str], tuple[bool, str]], is_hop: Callable[[str], bool],
) -> HumanTurnResult:
    """コマンドごとに分けられなかったとき：全部のコマンドと全部の出力を、まとめて1件にする。

    渡すのは、全部のコマンドが確かめられ（ふつうに打った行だけ。エコーで決める行・確かめられない行が無い）、全部が渡してよく、別の機器へ移る行が無いときだけ。
    省略する分（上限の20件を超える分）も同じように判定する。
    """
    shown = typed[:limit]
    over = typed[limit:]
    items = [item for item in typed if item.kind != hl.KIND_PASSWORD]
    unverified = any(item.kind != hl.KIND_PLAIN for item in items)
    commands = [item.command for item in items if item.kind == hl.KIND_PLAIN]
    total = len(typed)
    labels = [mask(item.command) if item.kind == hl.KIND_PLAIN else UNVERIFIED_LABEL for item in shown if item.kind != hl.KIND_PASSWORD]
    marked = f"{MARK_HUMAN} " + " ; ".join(labels)
    refused = [allowed_of(command) for command in commands]
    blocked = next((reason for allowed, reason in refused if not allowed), "")
    hopped = any(is_hop(command) for command in commands) or any(is_hop(command) for command in prompt_commands)  # 生ログのプロンプトの行に見える移る形も数える
    names = "\n".join(f"・{label}" for label in labels)  # コマンドごとに改行する（伏せ字の型は空白までを隠すので、続く文を飲み込ませない）
    notes = ([NOTE_HOPPED] if hopped else []) + ([NOTE_UNVERIFIED] if unverified else [])
    if blocked or hopped or unverified:
        reason = blocked or (REASON_HOPPED if hopped else REASON_UNVERIFIED)
        fact = HumanFact(f"人が打ったコマンド：\n{names}\n出力は（{mask(reason)}）のため LLM に渡していません", marked, handed=False)
        return HumanTurnResult((fact,), 0, total, total, (reason,), tuple(notes), True)
    body = cut(mask("\n".join(lines).strip())) or "（出力なし）"
    fact = HumanFact(f"人が打ったコマンド：\n{names}\n結果{NOT_SPLIT_NOTE}：{body}", marked)
    skipped = len(over)
    return HumanTurnResult((fact,), len(shown), skipped, total, (REASON_OVER_LIMIT,) if over else (), tuple(notes), True)


__all__ = [
    "ABORT",
    "MARK_HUMAN",
    "MAX_COMMANDS",
    "NOTE_HOPPED",
    "NOTE_NO_LOG",
    "NOTE_PASSWORD",
    "NOTE_UNVERIFIED",
    "RESUME",
    "HumanFact",
    "HumanTurnPort",
    "HumanTurnResult",
    "LogSnapshot",
    "read_human_turn",
    "snapshot_logs",
]
