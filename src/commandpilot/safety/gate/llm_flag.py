"""機器から受け取った出力を、LLM に渡してよいか（ADR-0017 決定2・6、ADR-0013 決定1。REQ-37）。

ゲートの結果に、この印を必ず付ける。**実際に関所で止めるのは REQ-38**（LLM の流れ）で、ここは「渡してよいか」と理由を返すだけ。
渡さない場合：
- 秘密ファイルの印（``/etc/shadow`` を読むコマンドなど）がある行を含む（ADR-0017 決定6）
- パスワードの入力中の画面（ADR-0013 決定1 の3つ目。判定の口だけここに作り、対話の答えを作る次の依頼で接続する）
- 機器のフォルダに LLM の許可が無い（ADR-0017 決定2。許可が無ければ、機器の出力は LLM に渡さない）
- その場で打つ接続（機器一覧に無い接続。許可の無い機器と同じ扱い）
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from commandpilot.safety.classify import Classification, Mark

SECRET_FILE: Final = "secret_file"
PASSWORD_SCREEN: Final = "password_screen"
NO_FOLDER_PERMISSION: Final = "no_folder_permission"
ADHOC_CONNECTION: Final = "adhoc_connection"

_TEXTS: Final = {
    SECRET_FILE: "秘密ファイルのフラグがあるため、出力は LLM に送信しません",
    PASSWORD_SCREEN: "パスワード入力中の画面のため、LLM に送信しません",
    NO_FOLDER_PERMISSION: "機器のフォルダに LLM の許可がないため、出力は LLM に送信しません",
    ADHOC_CONNECTION: "機器一覧にない接続（その場で入力した接続）のため、出力は LLM に送信しません",
}


@dataclass(frozen=True)
class LlmFlag:
    """``allowed`` が偽なら、出力は LLM に渡さない。``reasons`` は理由の名前、``texts`` は人が読む文。"""

    allowed: bool
    reasons: tuple[str, ...] = ()

    @property
    def texts(self) -> tuple[str, ...]:
        return tuple(_TEXTS[code] for code in self.reasons)

    def to_dict(self) -> dict[str, object]:
        return {"allowed": self.allowed, "reasons": list(self.reasons), "texts": list(self.texts)}


def llm_flag(
    lines: Sequence[Classification],
    *,
    has_folder_permission: bool,
    adhoc: bool = False,
    password_screen: bool = False,
) -> LlmFlag:
    """出力を LLM に渡してよいか。``has_folder_permission`` は、機器のフォルダで効いている LLM の許可（プロファイル）が1つ以上あるか。"""
    found: list[str] = []
    if any(line.has(Mark.SECRET_FILE) for line in lines):
        found.append(SECRET_FILE)
    if password_screen:
        found.append(PASSWORD_SCREEN)
    if adhoc:
        found.append(ADHOC_CONNECTION)
    elif not has_folder_permission:
        found.append(NO_FOLDER_PERMISSION)
    return LlmFlag(not found, tuple(found))
