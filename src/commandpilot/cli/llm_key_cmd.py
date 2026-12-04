"""``commandpilot-cli llm key check``：LLM のプロファイルの API キーが OS の認証情報ストアにあるかを、その1つだけ読んで確かめる（REQ-69）。

- 画面の「確認」と同じ処理（``settings/llm_keys.py`` の ``check_api_key``）。読むのは指定した（無ければ使用中の）プロファイルのキー1つだけ。
  読んだ結果で、秘密でない控え（secret-index.json）を直す。LLM には何も送らない
- 出すのは「保存済み …末尾4文字」（12 文字未満のキーは末尾なし）か「未設定」だけ。キーの値は出さない
- キーを使わない形式（CLI の2形式）は、その旨を出して 0 で終わる。端末（TTY）は要らない（秘密を受け取らない）

終了コード：0 確かめた／1 OS の認証情報ストアやプロファイルのファイルを読めない／2 プロファイルが無い・id の形が違う
"""

from __future__ import annotations

from typing import TextIO

from commandpilot.cli.exit_codes import ExitCode
from commandpilot.cli.render import _dump, _pad, _width

CLI_FORMAT_NOTE = "この形式は CLI のログインを使用します。API キーは使用しません"


def run(args, locations, out: TextIO, err: TextIO, *, key_loader=None) -> int:  # noqa: ANN001
    """``llm key check`` を動かして終了コードを返す。``key_loader`` は keyring の代わり（テスト用）。"""
    from commandpilot.settings import llm_keys
    from commandpilot.settings.llm_profiles import CLI_FORMATS, LlmProfilesError, is_profile_id, load_profiles, profiles_path
    from commandpilot.settings.secret_index import SecretIndex

    path = profiles_path(locations)
    wanted = args.profile
    if wanted is not None and not is_profile_id(wanted):
        print("プロファイルの id の形が違います", file=err)
        return int(ExitCode.REJECTED)
    try:
        profiles = load_profiles(path)
    except LlmProfilesError as exc:
        print(f"LLM プロファイルのファイルを読み込めません：{exc}", file=err)
        return int(ExitCode.ANOMALY)
    if profiles is None:
        print("LLM プロファイルがまだありません", file=err)
        return int(ExitCode.REJECTED)
    profile = profiles.active_profile if wanted is None else profiles.get(wanted)
    if profile is None:
        print("そのプロファイルがありません", file=err)
        return int(ExitCode.REJECTED)

    head = {"id": profile.id, "name": profile.name, "api_format": profile.api_format}
    if profile.api_format in CLI_FORMATS:
        _print(args, out, head, status="not_used", text=CLI_FORMAT_NOTE, tail=None)
        return int(ExitCode.OK)
    display = llm_keys.check_api_key(profile.id, index=SecretIndex.beside(path), loader=key_loader)
    _print(args, out, head, status=display.status, text=display.text, tail=display.tail)
    return int(ExitCode.ANOMALY if display.status == "unavailable" else ExitCode.OK)


def _print(args, out: TextIO, head: dict, *, status: str, text: str, tail: str | None) -> None:  # noqa: ANN001
    if args.json:
        print(_dump({"profile": head, "key": {"status": status, "text": text, "tail": tail}}), file=out)
        return
    rows = [("プロファイル", f"{head['name']}（{head['id']}）"), ("API キー", text)]
    width = max(_width(label) for label, _ in rows)
    print("\n".join(f"{_pad(label, width)}  {value}" for label, value in rows), file=out)
