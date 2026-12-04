"""接続ごとの文字コード（ADR-0010 決定1）と、シリアルの受信の改行の補い（決定3）。

接続の文字コードの名前は `utf-8`・`shift_jis`・`euc-jp` の3つ。中で使う Python の名前は `utf-8`・`cp932`・`euc_jp`。
名前と中の名前の表は `ENCODINGS` の1か所だけに置く。
"""

from __future__ import annotations

import codecs
from typing import Final

DEFAULT_ENCODING: Final = "utf-8"
ENCODINGS: Final = {"utf-8": "utf-8", "shift_jis": "cp932", "euc-jp": "euc_jp"}
REPLACEMENT: Final = "�"


def codec_name(encoding: str) -> str:
    """接続の文字コードの名前から、中で使う Python の名前を返す。知らない名前は `ValueError`。"""
    try:
        return ENCODINGS[encoding]
    except (KeyError, TypeError):
        raise ValueError(f"文字コードが違う: {encoding!r}（{', '.join(ENCODINGS)} のどれか）") from None


class StreamDecoder:
    """受け取ったバイトを逐次に文字にする。読めないバイトは U+FFFD にして止まらない。

    塊の切れ目で割れた多バイトの文字は、覚えておいて次の塊で1文字に戻す。
    """

    def __init__(self, encoding: str) -> None:
        self._decoder = codecs.getincrementaldecoder(codec_name(encoding))(errors="replace")

    def decode(self, data: bytes) -> str:
        return self._decoder.decode(data)

    def finish(self) -> str:
        """切断・閉じるときに呼ぶ。途中で終わったバイトは U+FFFD として出す。"""
        return self._decoder.decode(b"", final=True)


def encode_for_send(text: str, encoding: str) -> bytes:
    """送る文字を接続の文字コードのバイトにする。できない文字があれば `UnicodeEncodeError`（黙って変えない）。"""
    return text.encode(codec_name(encoding), errors="strict")


class LfToCrLf:
    """受け取った LF の前に CR が無ければ CR を足す（シリアルの受信だけ）。

    CR と LF が別の塊で届いても CR を重ねないよう、直前の文字が CR だったかを塊をまたいで覚える。
    """

    def __init__(self) -> None:
        self._after_cr = False

    def reset(self) -> None:
        self._after_cr = False

    def convert(self, text: str) -> str:
        if not text:
            return text
        out: list[str] = []
        prev_cr = self._after_cr
        for ch in text:
            if ch == "\n" and not prev_cr:
                out.append("\r")
            out.append(ch)
            prev_cr = ch == "\r"
        self._after_cr = prev_cr
        return "".join(out)
