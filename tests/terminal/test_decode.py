"""文字コード（utf-8・shift_jis・euc-jp）と、シリアルの受信の改行の補い（REQ-13）。"""

from __future__ import annotations

import pytest

from commandpilot.terminal.decode import (
    ENCODINGS,
    LfToCrLf,
    StreamDecoder,
    codec_name,
    encode_for_send,
)

TEXT = "ルーターの設定 show version テスト"


@pytest.mark.parametrize("encoding, python_name", [("utf-8", "utf-8"), ("shift_jis", "cp932"), ("euc-jp", "euc_jp")])
def test_japanese_is_read_in_each_encoding(encoding: str, python_name: str):
    assert codec_name(encoding) == python_name
    decoder = StreamDecoder(encoding)
    assert decoder.decode(TEXT.encode(python_name)) == TEXT


@pytest.mark.parametrize("encoding", list(ENCODINGS))
def test_multibyte_characters_split_at_every_byte_come_back_whole(encoding: str):
    data = TEXT.encode(codec_name(encoding))
    decoder = StreamDecoder(encoding)
    out = "".join(decoder.decode(data[i:i + 1]) for i in range(len(data)))
    assert out + decoder.finish() == TEXT


def test_unreadable_bytes_become_replacement_character_and_reading_goes_on():
    decoder = StreamDecoder("utf-8")
    assert decoder.decode(b"ab\xffcd") == "ab�cd"
    assert decoder.decode("日本".encode()) == "日本"


def test_unreadable_bytes_in_shift_jis_do_not_stop_reading():
    decoder = StreamDecoder("shift_jis")
    # 0x81 は2バイト文字の先頭。次が 0x20 では文字にならない
    out = decoder.decode(b"a\x81\x20b" + "語".encode("cp932"))
    assert "�" in out and out.startswith("a") and out.endswith("b語")


def test_unfinished_character_at_the_end_becomes_replacement_character_on_finish():
    decoder = StreamDecoder("utf-8")
    assert decoder.decode(b"ok\xe3\x81") == "ok"
    assert decoder.finish() == "�"
    assert decoder.finish() == ""


@pytest.mark.parametrize("name", ["utf8", "cp932", "latin-1", "", "UTF-8"])
def test_unknown_encoding_name_is_value_error(name: str):
    with pytest.raises(ValueError):
        codec_name(name)
    with pytest.raises(ValueError):
        StreamDecoder(name)


def test_encode_for_send_is_strict():
    assert encode_for_send("設定", "shift_jis") == "設定".encode("cp932")
    assert encode_for_send("設定", "euc-jp") == "設定".encode("euc_jp")
    with pytest.raises(UnicodeEncodeError):
        encode_for_send("😀", "shift_jis")
    with pytest.raises(ValueError):
        encode_for_send("a", "latin-1")


# ---- LF の前に CR を足す ----


def test_lf_gets_cr_in_front():
    assert LfToCrLf().convert("a\nb\n") == "a\r\nb\r\n"


def test_crlf_stays_as_it_is():
    assert LfToCrLf().convert("a\r\nb\r\n") == "a\r\nb\r\n"


def test_cr_and_lf_in_different_chunks_do_not_get_a_second_cr():
    conv = LfToCrLf()
    assert conv.convert("a\r") + conv.convert("\nb") == "a\r\nb"


def test_lone_cr_is_kept_and_next_lf_in_a_later_chunk_gets_cr_when_cr_was_not_last():
    conv = LfToCrLf()
    assert conv.convert("a\rb") == "a\rb"
    assert conv.convert("\n") == "\r\n"


def test_reset_forgets_the_previous_character():
    conv = LfToCrLf()
    conv.convert("a\r")
    conv.reset()
    assert conv.convert("\n") == "\r\n"


def test_empty_chunk_keeps_the_memory():
    conv = LfToCrLf()
    conv.convert("a\r")
    assert conv.convert("") == ""
    assert conv.convert("\n") == "\n"
