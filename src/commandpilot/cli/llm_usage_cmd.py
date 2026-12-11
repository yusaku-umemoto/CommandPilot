"""``commandpilot-cli llm usage``：精算されていない LLM の呼び出し（「送信中」のまま残った記録）を、人が確かめて精算する。

送っている最中にアプリが落ちた・強制終了したとき、記録が「送信中」のまま残り、その PC の LLM の呼び出しが
``settlement_pending``（精算が済んでいない呼び出しがある）で止まる。自動では外さない（使った分を数え落とさないため）。
ここで人が確かめて、次のどちらかにする。

- ``list``：残っている記録の一覧（送らない・直さない。TTY は要らない）
- ``settle <印>``：送った・送ったか分からないとして精算する。分かった使用量（``--input-tokens``・``--output-tokens``・``--cost-yen``）
  があれば渡す。何も渡さなければ、その月は上限に達したとみなす（安全側）
- ``release <印>``：送られていなかったと確かめたときだけ、数えずに外す

``settle``・``release`` は、人が端末（TTY）で yes と打ったときだけ行う。ほかの CommandPilot がいま送っている最中の
記録も一覧に並ぶ（記録からは見分けられない）ので、ほかに動いていないことを確かめる文を出す。

終了コード：0 できた／1 数えるファイルを読めない・書けない／2 断った（TTY でない・yes と打たなかった・その印が無い）
"""

from __future__ import annotations

import datetime
from typing import TextIO

from commandpilot.cli import confirm_tty
from commandpilot.cli.exit_codes import ExitCode
from commandpilot.cli.render import _dump

OTHER_PROCESS_NOTE = "ほかの CommandPilot（画面・CLI）がいま LLM に送っている最中の呼び出しも、この一覧に並びます。ほかに動いていないことを確認してから精算してください"
NOTHING_LEFT = "精算されていない呼び出しはありません"


def run(args, locations, out: TextIO, err: TextIO, *, term: confirm_tty.Terminal) -> int:  # noqa: ANN001
    """``llm usage`` を動かして終了コードを返す。"""
    from commandpilot.llm import limits_view
    from commandpilot.llm.gateway.usage import UsageFileError

    report = limits_view.unsettled_report(locations)
    if report["problem"]:
        print(report["problem"], file=err)
        return int(ExitCode.ANOMALY)
    calls = report["calls"]
    if args.llm_usage_command == "list":
        if args.json:
            print(_dump({"calls": calls}), file=out)
        elif not calls:
            print(NOTHING_LEFT, file=out)
        else:
            print("\n".join(_row(call) for call in calls), file=out)
            print(OTHER_PROCESS_NOTE, file=err)
        return int(ExitCode.OK)

    usage_id = args.usage_id
    call = next((c for c in calls if c["usage_id"] == usage_id), None)
    if call is None:
        print("その印の、精算されていない呼び出しはありません（llm usage list で確認してください）", file=err)
        return int(ExitCode.REJECTED)
    settle = args.llm_usage_command == "settle"
    amounts = {}
    if settle:
        amounts = {"input_tokens": args.input_tokens, "output_tokens": args.output_tokens, "cost_yen": args.cost_yen}
        if any(value is not None and value < 0 for value in amounts.values()):
            print("使用量に負の数は指定できません", file=err)
            return int(ExitCode.REJECTED)
    if not term.tty:
        return confirm_tty.refuse_without_tty("精算されていない呼び出しの精算", err)
    print(_row(call), file=err)
    print(OTHER_PROCESS_NOTE, file=err)
    if settle and all(value is None for value in amounts.values()):
        print("使用量を指定していないので、この呼び出しの月は上限に達したとみなします", file=err)
    question = ("この呼び出しを精算しますか？ yes と打つと精算します：" if settle
                else "この呼び出しは LLM に送られていませんでしたか？ yes と打つと、数えずに外します：")
    if confirm_tty.confirm_yes(term, question) is None:
        print("精算しませんでした。何も変えていません", file=err)
        return int(ExitCode.REJECTED)
    try:
        if settle:
            limits_view.settle_unsettled(locations, usage_id, **amounts)
        else:
            limits_view.release_unsettled(locations, usage_id)
    except UsageFileError as exc:
        print(f"{exc.path.name}：{exc.reason}", file=err)
        return int(ExitCode.ANOMALY)
    if args.json:
        print(_dump({"usage_id": usage_id, "done": args.llm_usage_command}), file=out)
    else:
        print("精算しました" if settle else "数えずに外しました", file=out)
    return int(ExitCode.OK)


def _row(call: dict) -> str:
    when = datetime.datetime.fromtimestamp(float(call["when"])).strftime("%Y-%m-%d %H:%M:%S")
    profile = call["profile_id"] or "（プロファイル不明）"
    return f"{call['usage_id']}  {when}  {profile}"
