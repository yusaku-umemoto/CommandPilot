"""``commandpilot-cli pilot-call``（シリーズの他のソフトから呼ばれる入口。REQ-29、ADR-0025・シリーズの合意 v1.0）。

引数を読んで、部品をつなぐだけ。処理は ``flows/pilot_records.py``、依頼の確かめは ``pilot_call/records_request.py``、
標準出力の書き方は ``pilot_call/output.py``。``--json`` は無い（標準出力はいつも1行1つの JSON）。

- ``capabilities``：JSON 1行を出して 0
- ``records-*``（作業の記録の退避。PartsPilot が呼ぶ）：見張り役（標準入力が閉じたかを見る）を始める → 依頼を読む → 流れを呼ぶ →
  ``accepted`` → ``result`` か ``error``
- 機器の調査を頼まれる ``investigate`` は、公開版に入れない（ADR-0045）。呼ばれたら ``operation_not_supported``
- 使い方の誤り：使い方を標準エラーに出し、標準出力に ``error`` の1行を出して 2。code は、この CLI に無い操作で呼ばれたとき
  （``pilot-call probe --request …``）は ``operation_not_supported``、それ以外（副コマンドが無い・引数の誤り）は ``request_invalid``
- 止められ方は code で分かれる（どちらも 130）：人の Ctrl+C はここで受けて ``interrupted``、標準入力が閉じられたときは流れが
  ``stopped_by_caller`` を返す。思わぬ例外は ``error``（``internal_error``）＋ 2（標準出力に Python のエラーの表示は出さない）
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, TextIO

from commandpilot.pilot_call import capabilities as caps
from commandpilot.pilot_call import records_request
from commandpilot.pilot_call import request as request_file
from commandpilot.pilot_call.output import JsonLineWriter
from commandpilot.pilot_call.stdin_watch import StdinWatch
from commandpilot.safety.masking import mask_text
from commandpilot.settings.paths import resolve_locations
from commandpilot.tasks.in_use import process_alive

CODE_REQUEST_INVALID = request_file.CODE_REQUEST_INVALID
CODE_OPERATION_NOT_SUPPORTED = "operation_not_supported"
CODE_INTERNAL = "internal_error"
CODE_INTERRUPTED = "interrupted"  # 人の Ctrl+C。標準入力が閉じられたときの stopped_by_caller は流れが返す
EXIT_REJECTED = 2
EXIT_INTERRUPTED = 130
OPERATIONS = ("capabilities", *records_request.RECORDS_OPERATIONS)  # この CLI が持つ操作
OPERATION_NOT_SUPPORTED_TEXT = f"pilot-call にこの操作はありません（使える操作：{'・'.join(OPERATIONS)}）"  # 値は入れない
WatchFactory = Callable[[Any], StdinWatch]


def _mask(text: str) -> str:
    return mask_text(text, ()).text


def usage_error_code(args_list: list[str]) -> str:
    """使い方の誤りの code。pilot-call の直後の語が「-」で始まらず、この CLI にある操作でもなければ ``operation_not_supported``
    （例：``pilot-call probe --request …``）。副コマンドが無い・引数の誤りは ``request_invalid``。"""
    word = args_list[1] if len(args_list) > 1 else ""
    if word and not word.startswith("-") and word not in OPERATIONS:
        return CODE_OPERATION_NOT_SUPPORTED
    return CODE_REQUEST_INVALID


def usage_error(out: TextIO, message: str, args_list: list[str] | None = None) -> None:
    """使い方の誤りを、標準出力に ``error`` の1行で知らせる（標準エラーの使い方は呼ぶ側が出す）。"""
    code = usage_error_code(args_list or [])
    if code == CODE_OPERATION_NOT_SUPPORTED:
        JsonLineWriter(out).error(code, OPERATION_NOT_SUPPORTED_TEXT)
        return
    JsonLineWriter(out).error(code, _mask(message.strip().splitlines()[-1] if message.strip() else "使い方の誤り"))


def run(
    args: Any,
    environ: Mapping[str, str] | None,
    out: TextIO,
    err: TextIO,
    *,
    stdin: TextIO | None = None,
    watch_factory: WatchFactory | None = None,
) -> int:
    if args.pilot_command == "capabilities":
        JsonLineWriter(out).write(caps.capabilities())
        return 0
    return _records(args, environ, out, err, stdin, watch_factory or StdinWatch)


def _records(
    args: Any,
    environ: Mapping[str, str] | None,
    out: TextIO,
    err: TextIO,
    stdin: TextIO | None,
    watch_factory: WatchFactory,
) -> int:
    """作業の記録の退避の4つの操作（REQ-61）。ファイルの名前は何にも出さない。"""
    from commandpilot.flows import pilot_records  # noqa: PLC0415 - 監査ログの部品は、この操作を呼ぶときまで読み込まない
    from commandpilot.pilot_call import records_result  # noqa: PLC0415

    writer = JsonLineWriter(out)
    operation = args.pilot_command
    watch = watch_factory(stdin if stdin is not None else sys.stdin)
    watch.start()
    try:
        try:
            request = records_request.read_records_request(Path(args.request), operation)
        except request_file.RequestError as exc:
            writer.error(exc.code, _mask(exc.message))
            return EXIT_REJECTED
        locations = resolve_locations(environ=environ)

        def accepted() -> None:
            writer.write({"type": "accepted", "correlation_id": request.correlation_id})

        outcome = pilot_records.run_records(
            request, locations=locations, should_stop=watch.is_closed, on_accepted=accepted, trash_system=_trash_system, alive=_alive
        )
        for notice in outcome.notices:
            print(_mask(notice), file=err)
        if outcome.error_code is not None:
            print(f"pilot-call {operation}：{_mask(outcome.error_message or '')}", file=err)
            writer.error(outcome.error_code, _mask(outcome.error_message or ""))
            return outcome.exit_code
        writer.write(
            {
                "type": "result",
                "outcome": outcome.outcome,
                "summary": records_result.result_summary(outcome),
                "files": list(outcome.files),
            }
        )
        return outcome.exit_code
    except KeyboardInterrupt:
        writer.error(CODE_INTERRUPTED, "中断しました")
        return EXIT_INTERRUPTED
    except Exception as exc:  # noqa: BLE001 - 思わぬ例外。標準出力・標準エラーには Python のエラーの表示（ファイルの名前を含み得る）を出さない
        print(f"pilot-call {operation}：内部エラー（{type(exc).__name__}）", file=err)
        writer.error(CODE_INTERNAL, f"内部エラーが起きました（{type(exc).__name__}）")
        return EXIT_REJECTED


# 作業の記録の退避の、OS の口（テストは差し替える。CLI の引数にはしない）
_trash_system = None
_alive = process_alive
