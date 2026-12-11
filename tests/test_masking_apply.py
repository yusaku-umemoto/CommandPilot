"""伏せ字の口 mask_text のテスト（REQ-03、ADR-0017）。

値はすべて架空。アドレスは 192.0.2.0/24 など。伏せる表と判定は DriftPilot の写し（tests/vendor/ が写し元のテスト）。
ここで見るのは、CommandPilot が書いた口の動きと、Linux の出力向けの秘密の形が口を通して伏せられること。
"""

import pytest

from commandpilot.safety.masking import KNOWN_SECRET_MARK, MaskedText, mask_text, masking_fingerprint

SECRET = "Zq7Secret"

# 壊してはいけないもの（旧版の lab50 の教訓）。伏せずにそのまま残る
MUST_STAY = [
    "cat /etc/os-release",
    "/var/log/nginx/error.log",
    "https://example.com/path",
    "192.0.2.10",
    "198.51.100.7 203.0.113.9",
    "web01",
    "hostname web01",
]
KNOWN_SETS = [(), (SECRET,), (SECRET, "ubuntu", "my pass word")]


# --- 壊してはいけないもの ---


@pytest.mark.parametrize("known", KNOWN_SETS, ids=["既知の秘密なし", "既知の秘密あり", "既知の秘密3つ"])
@pytest.mark.parametrize("line", MUST_STAY)
def test_things_that_must_stay_are_not_masked(line, known):
    assert mask_text(line, known).text == line


@pytest.mark.parametrize("known", KNOWN_SETS, ids=["既知の秘密なし", "既知の秘密あり", "既知の秘密3つ"])
def test_things_that_must_stay_are_not_masked_in_one_text(known):
    text = "\n".join(MUST_STAY) + "\n"
    assert mask_text(text, known).text == text


# --- 返すもの ---


def test_it_returns_the_text_and_the_fingerprint_of_the_copied_table():
    result = mask_text("hostname web01\n")
    assert isinstance(result, MaskedText)
    # 写しの指紋（3bc1c0537251faaa・175件）に、足しの規則の版を合わせた指紋（REQ-72。2026-12-09 に attach-v2・12 件へ上げた）
    assert masking_fingerprint().digest == "3bc1c0537251faaa"
    assert result.fingerprint != masking_fingerprint()
    assert (result.fingerprint.digest, result.fingerprint.count) == ("6b2e32a0d086c870", 187)


def test_known_secrets_are_optional():
    assert mask_text("hostname web01") == mask_text("hostname web01", ())


# --- 伏せる表に当たる行・捨てる行 ---


def test_a_line_that_hits_the_table_gets_a_symbol_and_the_same_value_the_same_symbol():
    text = "enable secret 5 VALUE-1\nusername a secret 9 VALUE-2\nenable secret 5 VALUE-1\n"
    assert mask_text(text).text == (
        "enable secret 5 <secret:1>\nusername a secret 9 <secret:2>\nenable secret 5 <secret:1>\n"
    )


def test_the_symbol_numbers_start_again_in_each_call():
    assert mask_text("enable secret 5 VALUE-9").text == "enable secret 5 <secret:1>"
    assert mask_text("enable secret 5 VALUE-8").text == "enable secret 5 <secret:1>"


def test_a_password_line_not_in_the_table_becomes_its_shape_and_the_line_count_stays():
    text = "password: hunter2\nhostname web01\nip address 192.0.2.1\n"
    out = mask_text(text).text
    assert out == "[top] password …\nhostname web01\nip address 192.0.2.1\n"
    assert "hunter2" not in out
    assert len(out.splitlines()) == len(text.splitlines())


def test_the_line_count_is_kept_for_a_mixed_text():
    text = (
        "hostname web01\n"
        "enable secret 5 VALUE-1\n"
        "password: hunter2\n"
        "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA\n-----END RSA PRIVATE KEY-----\n"
        "hostname web02\n"
    )
    out = mask_text(text, [SECRET]).text
    assert len(out.splitlines()) == len(text.splitlines())
    assert "VALUE-1" not in out and "hunter2" not in out and "MIIEow" not in out


# --- 改行 ---


def test_line_breaks_are_unified_to_lf_and_the_last_one_is_kept():
    assert mask_text("a\r\nb\rc").text == "a\nb\nc"
    assert mask_text("a\r\n").text == "a\n"
    assert mask_text("a\n\n").text == "a\n\n"
    assert mask_text("a").text == "a"
    assert mask_text("").text == ""
    assert mask_text("\n").text == "\n"


# --- 既知の秘密の語 ---


def test_a_known_secret_in_the_shape_is_replaced():
    out = mask_text(f"echo {SECRET}", [SECRET]).text
    assert out == f"[top] echo {KNOWN_SECRET_MARK}"
    assert SECRET.lower() not in out.lower()


def test_a_known_secret_does_not_remain_anywhere_in_a_multiline_output():
    text = f"hostname web01\necho {SECRET}\nhostname web02\nset token {SECRET}-x\n"
    out = mask_text(text, [SECRET]).text
    assert SECRET.lower() not in out.lower()
    assert len(out.splitlines()) == len(text.splitlines())


def test_a_known_secret_as_a_part_of_a_word_is_replaced_without_case():
    assert mask_text("ubuntu-01", ["ubuntu"]).text == f"{KNOWN_SECRET_MARK}-01"
    assert mask_text("Ubuntu-02", ["ubuntu"]).text == f"{KNOWN_SECRET_MARK}-02"
    assert mask_text("web-UBUNTU-x", ["ubuntu"]).text == f"web-{KNOWN_SECRET_MARK}-x"
    assert mask_text("ubuntu-01", ["Ubuntu"]).text == f"{KNOWN_SECRET_MARK}-01"


def test_a_known_secret_in_the_place_label_is_replaced():
    out = mask_text("config system ubuntu-x\n    set api-key\n", ["ubuntu"]).text
    assert "ubuntu" not in out.lower()


def test_the_same_word_as_password_and_hostname_masks_the_hostname_too():
    """決定どおりの動き: パスワードが外へ出ないことを、ホスト名を伏せないこと（ADR-0017）より優先する。
    ADR-0017 の「ホスト名は伏せない」との食い違いは、この場合だけ（パスワードを渡したときだけ）。"""
    assert mask_text("hostname ubuntu", ["ubuntu"]).text == f"[top] hostname {KNOWN_SECRET_MARK}"
    assert mask_text("hostname ubuntu-01", ["ubuntu"]).text == f"hostname {KNOWN_SECRET_MARK}-01"
    # 既知の秘密に渡さなければ、ホスト名は伏せない（ADR-0017）
    assert mask_text("hostname ubuntu").text == "hostname ubuntu"


def test_values_of_three_characters_or_less_are_not_replaced_as_a_part_of_a_word():
    """限界の記録: 3文字以下の値は部分の文字列を置き換えない（偶然の一致が多く、出力が読めなくなるため）。
    語が丸ごと同じときは、秘密語として行ごと捨てられ、印の中でも置き換わる。"""
    assert mask_text("xabcx", ["abc"]).text == "xabcx"
    assert mask_text("abc-01", ["abc"]).text == "abc-01"
    out = mask_text("abc", ["abc"]).text
    assert out == f"[top] {KNOWN_SECRET_MARK}"
    assert "abc" not in out


def test_the_four_character_value_is_the_smallest_one_replaced_as_a_part_of_a_word():
    assert mask_text("xabcdx", ["abcd"]).text == f"x{KNOWN_SECRET_MARK}x"
    assert mask_text("xabcx", ["abcd"]).text == "xabcx"


def test_a_value_with_spaces_is_replaced_in_the_last_step_only():
    assert mask_text("foo my pass word bar", ["my pass word"]).text == f"foo {KNOWN_SECRET_MARK} bar"
    assert mask_text("foo MY Pass WORD bar", ["my pass word"]).text == f"foo {KNOWN_SECRET_MARK} bar"
    # 1語ではないので、写し元の秘密語には足さない（足すとエラーになる）。空白を含まない語だけ足す
    assert mask_text("foo my bar", ["my pass word"]).text == "foo my bar"


@pytest.mark.parametrize(
    ("value", "text"),
    [
        ("Zq7  Phrase", "echo Zq7  Phrase password x"),  # 値の側に連続した空白（レビュー指摘の再現）
        ("Zq7\tPhrase", "echo Zq7\tPhrase password x"),  # 値の側にタブ
        ("Zq7 Phrase", "echo Zq7   Phrase password x"),  # 出力の側に連続した空白
        ("Zq7 Phrase", "echo Zq7\t\tPhrase password x"),  # 出力の側にタブ
        ("Zq7  \t Phrase", "echo Zq7 Phrase password x"),  # 値の側が空白とタブの混じり
        ("Zq7 Phrase", "foo Zq7 \t Phrase bar"),  # 秘密語の無い行（判定器は通さず、そのまま残る行）
        ("Zq7 Phrase", "foo ZQ7  phrase bar"),  # 大文字・小文字も区別しない
    ],
)
def test_a_value_with_spaces_is_found_even_if_the_spaces_were_normalized(value, text):
    """写した判定器は行の形を作るとき、空白・タブの連なりを1つの空白にそろえる。それで元の値と一致しなくならない。

    2026-12-09：送らない行（秘密語 password のある行）の形の印は、秘密語より前の値になりうる語を `…` にする（印も残らない）。"""
    out = mask_text(text, [value]).text
    assert KNOWN_SECRET_MARK in out or out == "[top] echo … password …"
    assert "zq7" not in out.lower() and "phrase" not in out.lower()


def test_a_value_with_spaces_does_not_remain_after_a_line_the_table_drops():
    out = mask_text("enable secret 5 VALUE-1  Zq7   Phrase", ["Zq7 Phrase"]).text
    assert "zq7" not in out.lower() and "phrase" not in out.lower() and "VALUE-1" not in out


def test_the_reported_case_returns_the_mark_in_place_of_the_phrase():
    # 2026-12-09：形の印は、行頭のコマンドの語と秘密語のほかは `…` にする（値の語は印にもせず残さない）
    out = mask_text("echo Zq7  Phrase password x", ["Zq7  Phrase"]).text
    assert out == "[top] echo … password …"


def test_a_value_with_spaces_and_a_longer_one_with_other_spacing_are_replaced_longest_first():
    out = mask_text("x my  pass\tword y", ["my pass", "my pass  word"]).text
    assert out == f"x {KNOWN_SECRET_MARK} y"


def test_whether_a_value_is_four_characters_or_more_is_judged_by_the_value_as_given():
    # 「a  b」は空白2個を含む4文字。空白を縮めると3文字になるが、渡された長さで判定する（4文字以上の条件を弱めない）。
    # 元の表記も、空白をそろえた表記も、タブも守る
    for text in ("x a  b y", "x a b y", "x a   b y", "x a\tb y"):
        assert mask_text(text, ["a  b"]).text == f"x {KNOWN_SECRET_MARK} y", text
    # 「a b」は3文字。3文字以下は部分の文字列を置き換えない限界のとおり
    assert mask_text("x a   b y", ["a b"]).text == "x a   b y"
    assert mask_text("x ab   cd y", ["ab cd"]).text == f"x {KNOWN_SECRET_MARK} y"


@pytest.mark.parametrize(
    "text",
    [
        "x ab\ncd y\nhostname web01\n",
        "x ab\n\ncd y\nhostname web01\n",
        "x ab\r\ncd y\nhostname web01\n",
        "x ab \n cd y\nhostname web01\n",
    ],
    ids=["改行", "空行", "CRLF", "改行の前後に空白"],
)
def test_the_replacement_never_removes_a_line_break(text):
    """値の語の間を探すとき、改行は空白として扱わない。改行を挟む並びは置き換えず、行の位置を保つ。"""
    out = mask_text(text, ["ab cd"]).text
    expected = text.replace("\r\n", "\n")
    assert out.count("\n") == expected.count("\n")
    assert len(out.split("\n")) == len(expected.split("\n"))
    assert out.endswith("hostname web01\n")


def test_a_value_with_a_line_break_is_replaced_line_by_line_and_the_line_count_stays():
    """改行を含む値は、行ごとの部分も別々に守る（1語になった行の部分は秘密語になり、その行は形の印になる）。"""
    text = "p abcd q\nr efgh s\nhostname web01\n"
    expected = f"[top] p {KNOWN_SECRET_MARK} …\n[top] r {KNOWN_SECRET_MARK} …\nhostname web01\n"
    assert mask_text(text, ["abcd\nefgh"]).text == expected
    assert mask_text(text, ["abcd\r\nefgh"]).text == expected
    # 行ごとの部分が空白を含む値なら、行の中で置き換わる（行の形は変わらない）
    text = "p ab cd q\nr ef gh s\nhostname web01\n"
    expected = f"p {KNOWN_SECRET_MARK} q\nr {KNOWN_SECRET_MARK} s\nhostname web01\n"
    assert mask_text(text, ["ab cd\nef gh"]).text == expected


@pytest.mark.parametrize(
    ("text", "value", "expected"),
    [
        ("xab\ncdy", "ab\ncd", f"x{KNOWN_SECRET_MARK}\n{KNOWN_SECRET_MARK}y"),  # レビュー指摘の再現（断片は4文字未満）
        ("xab\ncdy", "ab\r\ncd", f"x{KNOWN_SECRET_MARK}\n{KNOWN_SECRET_MARK}y"),
        ("xab\r\ncdy", "ab\ncd", f"x{KNOWN_SECRET_MARK}\n{KNOWN_SECRET_MARK}y"),
        ("xab\n\ncdy", "ab\ncd", f"x{KNOWN_SECRET_MARK}\n\n{KNOWN_SECRET_MARK}y"),  # 空行を挟んでも行の数は同じ
        ("xAB \n  CDy", "ab\ncd", f"x{KNOWN_SECRET_MARK}\n{KNOWN_SECRET_MARK}y"),  # 大文字・小文字、行の前後の空白
    ],
)
def test_a_short_multiline_value_is_replaced_and_the_line_count_stays(text, value, expected):
    """複数行の値は、行ごとの断片が4文字未満でも、値全体の長さで守る。置き換えても改行は消さない。"""
    out = mask_text(text, [value]).text
    assert out == expected.replace("\r\n", "\n")
    assert len(out.split("\n")) == len(text.replace("\r\n", "\n").split("\n"))


def test_a_short_multiline_value_of_three_lines_keeps_the_line_count():
    # 真ん中の行が値の1行そのものなら、その行は秘密語になって形の印になる。どの場合も行の数は同じで、値は残らない
    text = "hostname web01\np a\nb\nc q\nhostname web02\n"
    out = mask_text(text, ["a\nb\nc"]).text
    assert len(out.split("\n")) == len(text.split("\n"))
    assert out.startswith("hostname web01\n") and out.endswith("hostname web02\n")
    assert "p a" not in out and "c q" not in out


def test_a_short_multiline_value_does_not_hide_the_lines_around_it():
    text = "hostname web01\nxab\ncdy\nhostname web02\n"
    out = mask_text(text, ["ab\ncd"]).text
    assert out == f"hostname web01\nx{KNOWN_SECRET_MARK}\n{KNOWN_SECRET_MARK}y\nhostname web02\n"


def test_a_multiline_value_of_three_characters_or_less_is_not_replaced():
    # 「a\nb」は3文字。3文字以下は置き換えない限界のとおり
    assert mask_text("xa\nby", ["a\nb"]).text == "xa\nby"


def test_a_long_candidate_with_many_spaces_does_not_leave_the_end_of_a_longer_value():
    """空白が多い候補（元の長さは長いが、出力では短い一致）が先でも、より長い値の末尾が残らない。"""
    short_but_wide = "my" + " " * 11 + "pass"
    for values in ([short_but_wide, "my pass word"], ["my pass word", short_but_wide]):
        out = mask_text("x my pass word y", values).text
        assert out == f"x {KNOWN_SECRET_MARK} y", values
        assert "word" not in out


def test_overlapping_values_are_replaced_as_one_range():
    assert mask_text("xabcdefy", ["abcd", "cdef"]).text == f"x{KNOWN_SECRET_MARK}y"
    assert mask_text("xabcdefy", ["cdef", "abcd"]).text == f"x{KNOWN_SECRET_MARK}y"
    # 同じ値が重なって現れても、端が残らない
    assert mask_text("xaaaaay", ["aaaa"]).text == f"x{KNOWN_SECRET_MARK}y"


@pytest.mark.parametrize(
    ("text", "value", "expected"),
    [
        ("xabc\ny", "abc\n", f"x{KNOWN_SECRET_MARK}\ny"),  # レビュー指摘の再現（末尾の改行）
        ("x\nabcy", "\nabc", f"x\n{KNOWN_SECRET_MARK}y"),  # 先頭の改行
        ("xabc\n\ny", "abc\n", f"x{KNOWN_SECRET_MARK}\n\ny"),  # 空行が続いても行の数は同じ
        ("xabc\r\ny", "abc\r\n", f"x{KNOWN_SECRET_MARK}\ny"),  # CRLF
        ("xabc\r\ny", "abc\n", f"x{KNOWN_SECRET_MARK}\ny"),  # 値は LF・出力は CRLF
        ("xabc\ny", "abc\r\n", f"x{KNOWN_SECRET_MARK}\ny"),  # 値は CRLF・出力は LF
        ("xabc \ny", "abc\n", f"x{KNOWN_SECRET_MARK}\ny"),  # 改行の前に空白
    ],
)
def test_a_value_with_a_leading_or_trailing_line_break_is_replaced_and_the_line_count_stays(text, value, expected):
    """先頭・末尾の改行も改行として探す。置き換えても改行は消さず、行の数は同じ。"""
    out = mask_text(text, [value]).text
    assert out == expected
    assert len(out.split("\n")) == len(text.replace("\r\n", "\n").split("\n"))
    assert "abc" not in out


@pytest.mark.parametrize(
    ("text", "value", "gone"),
    [
        ("x\nabc\ny", "\nabc\n", ("abc",)),  # 先頭と末尾（真ん中の行が値の行そのもの。その行は秘密語になって形の印になる）
        ("xab\ncd\ny", "ab\ncd\n", ("xab", "cd\ny")),  # 複数行＋末尾の改行
        ("x ab\ncd y\nz", "ab\ncd\n", ("ab\ncd",)),
    ],
)
def test_a_value_with_line_breaks_at_both_ends_does_not_remain_and_the_line_count_stays(text, value, gone):
    out = mask_text(text, [value]).text
    assert len(out.split("\n")) == len(text.split("\n"))
    assert all(piece not in out for piece in gone)
    assert "abc" not in out


# --- 既知の秘密を足しても、従来の伏せ字（秘密の行・PEM のブロックの判定）が外れない ---


def test_a_known_secret_made_of_the_words_of_a_secret_line_does_not_disable_the_normal_masking():
    """「enable secret」を既知の秘密に渡しても、行の値が伏せられる（判定に必要な語を先に消さない）。"""
    line = "enable secret 5 Zq7OtherValue"
    assert mask_text(line).text == "enable secret 5 <secret:1>"
    out = mask_text(line, ["enable secret"]).text
    assert "Zq7OtherValue" not in out
    assert out == f"{KNOWN_SECRET_MARK} 5 <secret:1>"


@pytest.mark.parametrize(
    "known",
    [["enable secret"], ["secret 5"], ["enable  secret"], ["enable\tsecret 5"], ["username admin"], ["secret 5 Zq7OtherValue"]],
)
def test_adding_a_known_secret_never_lets_a_value_of_the_table_through(known):
    text = "hostname web01\nenable secret 5 Zq7OtherValue\nusername admin secret 9 Zq7OtherValue2\nhostname web02\n"
    out = mask_text(text, known).text
    assert "Zq7OtherValue" not in out and "Zq7OtherValue2" not in out
    assert len(out.split("\n")) == len(text.split("\n"))
    assert out.startswith("hostname web01\n") and out.endswith("hostname web02\n")


@pytest.mark.parametrize("known", [["-----BEGIN "], ["-----BEGIN  PRIVATE"], ["PRIVATE KEY-----\nMIIE"], ["-----END "]])
def test_adding_a_known_secret_never_lets_the_body_of_a_pem_block_through(known):
    text = (
        "hostname web01\n"
        "-----BEGIN RSA PRIVATE KEY-----\n"
        "MIIEowIBAAKCAQEAZq7Body\n"
        "-----END RSA PRIVATE KEY-----\n"
        "hostname web02\n"
    )
    out = mask_text(text, known).text
    assert "MIIEow" not in out and "Zq7Body" not in out
    assert len(out.split("\n")) == len(text.split("\n"))
    assert out.startswith("hostname web01\n") and out.endswith("hostname web02\n")


def test_a_known_secret_with_spaces_does_not_change_the_lines_that_do_not_contain_it():
    text = "hostname web01\nenable secret 5 Zq7OtherValue\nip address 192.0.2.1 255.255.255.0\n"
    assert mask_text(text, ["my pass word"]).text == mask_text(text).text


def test_spaces_given_around_a_value_do_not_weaken_the_protection():
    # 前後の空白つきで渡された値は、空白を除いた形（4文字以上）でも守る
    out = mask_text("x abcd y", [" abcd "]).text
    assert "abcd" not in out and KNOWN_SECRET_MARK in out
    # 空白を除くと3文字以下になる値は、空白つきの形と語が丸ごと同じ形だけを置き換える（部分の文字列は置き換えない限界）
    assert mask_text("xabcx", [" abc "]).text == "xabcx"
    assert "abc" not in mask_text("x abc y", [" abc "]).text


def test_longer_values_are_replaced_first():
    # 短い値から置き換えると、長い値の一部だけが置き換わって `word` が残る
    out = mask_text("x my pass word y", ["my pass", "my pass word"]).text
    assert out == f"x {KNOWN_SECRET_MARK} y"
    out = mask_text("x my pass word y", ["my pass word", "my pass"]).text
    assert out == f"x {KNOWN_SECRET_MARK} y"


def test_empty_values_are_ignored():
    assert mask_text("hello", [""]).text == "hello"
    assert mask_text("hello", ["", "Zq7Secret"]).text == "hello"
    assert mask_text("hello", []).text == "hello"


@pytest.mark.parametrize("bad", [[1], [None], [b"abc"], [["abc"]], ["ok", 3]])
def test_values_that_are_not_strings_are_errors(bad):
    with pytest.raises(TypeError):
        mask_text("hello", bad)


def test_a_single_string_instead_of_a_list_is_an_error():
    """文字列を1つ渡すと1文字ずつの並びとして読まれ、全部の行が壊れる。誤りとして止める。"""
    with pytest.raises(TypeError):
        mask_text("hello", "ubuntu")  # type: ignore[arg-type]


def test_the_text_must_be_a_string():
    with pytest.raises(TypeError):
        mask_text(b"hello")  # type: ignore[arg-type]


# --- PEM の秘密鍵のブロック ---


def test_the_body_of_a_pem_private_key_block_does_not_come_out_and_the_line_count_stays():
    text = (
        "hostname web01\n"
        "-----BEGIN OPENSSH PRIVATE KEY-----\n"
        "b3BlbnNzaC1rZXktdjEAAAAABG5vbmU\n"
        "QyNTUxOQAAACD2q7Xw0Zk3m9v1a8e\n"
        "-----END OPENSSH PRIVATE KEY-----\n"
        "hostname web02\n"
    )
    out = mask_text(text).text
    assert out == (
        "hostname web01\n"
        "[top] -----BEGIN OPENSSH PRIVATE KEY----- …\n"
        "[top] …\n"
        "[top] …\n"
        "[top] …\n"
        "hostname web02\n"
    )
    assert "b3BlbnNz" not in out and "QyNTUx" not in out
    assert len(out.splitlines()) == len(text.splitlines())


# --- Linux の出力向けの秘密の形（DriftPilot REQ-291 を 41378b0 で取り込んだ）---
#
# 伏せる表の持ち主は DriftPilot。CommandPilot では表を直さない（ADR-0017）。ここで見るのは、口 mask_text を通した結果に
# 値が残らないこと。1行だけなら値が <secret:N> になる。続く行が新しい設定の行に見えない複数行の出力（shadow・.env・
# ヘッダーの並び）は、写し元の「折り返しの続きがある秘密の行」の判定で、かたまりごと送らないことがある（DriftPilot の決定。
# 値が残らない側に倒れる）。

LINUX_SINGLE_LINES = [
    ("root:$6$saltsalt$Zq7HashValueHashValue:19000:0:99999:7:::\n", "root:<secret:1>:19000:0:99999:7:::\n"),
    ("API_KEY=Zq7KeyValue\n", "API_KEY=<secret:1>\n"),
    ("DB_PASSWORD=Zq7PwValue\n", "DB_PASSWORD=<secret:1>\n"),
    ("export APP_SECRET=Zq7Sv\n", "export APP_SECRET=<secret:1>\n"),
    ('DB_TOKEN="Zq7Qv"\n', 'DB_TOKEN="<secret:1>"\n'),
    ("Authorization: Bearer Zq7TokenValue\n", "Authorization: Bearer <secret:1>\n"),
    ("mysql -uadmin -pZq7Pw -h 192.0.2.10\n", "mysql -uadmin -p<secret:1> -h 192.0.2.10\n"),
    ("mysqladmin --user=admin --password=Zq7Pw status\n", "mysqladmin --user=admin --password=<secret:1> status\n"),
]


@pytest.mark.parametrize(("line", "expected"), LINUX_SINGLE_LINES, ids=[c[0].split("=")[0][:16] for c in LINUX_SINGLE_LINES])
def test_linux_secret_forms_are_masked(line, expected):
    out = mask_text(line).text
    assert "Zq7" not in out, "値が残った"
    assert out == expected


def test_a_shadow_field_without_a_hash_is_sent_as_it_is():
    assert mask_text("daemon:*:19000:0:99999:7:::\n").text == "daemon:*:19000:0:99999:7:::\n"


@pytest.mark.parametrize(
    "line",
    [
        'mysql -p"Zq7A Zq7B" -h 192.0.2.10\n',
        "mysql --password=$(printf Zq7A)\n",
        "cmd --password=Zq7A\\ Zq7B\n",
        "API_KEY=$(printf Zq7A Zq7B)\n",
    ],
)
def test_no_part_of_a_quoted_or_escaped_value_remains(line):
    """引用符・エスケープ・コマンド置換を含む値でも、値のどの部分も残らない（伏せるか、送らない側）。"""
    out = mask_text(line).text
    assert "Zq7" not in out


@pytest.mark.parametrize(
    "text",
    [
        "root:$6$Zq7Vsalt$Zq7Vhash:19000:0:99999:7:::\ndaemon:*:19000:0:99999:7:::\n"
        "admin:$y$Zq7Vsalt$Zq7Vhash:19000:0:99999:7:::\nbin:*:19000:0:99999:7:::\n",
        "API_KEY=Zq7Va\nDB_HOST=192.0.2.10\nDB_PASSWORD=Zq7Vb\nDEBUG=true\n",
        "GET /api HTTP/1.1\nHost: example.test\nAuthorization: Bearer Zq7Vtoken\nAccept: */*\n",
    ],
    ids=["shadow", "env", "header"],
)
def test_multi_line_linux_output_keeps_no_value_and_the_line_count(text):
    out = mask_text(text).text
    assert "Zq7" not in out, "値が残った"
    assert len(out.splitlines()) == len(text.splitlines())


@pytest.mark.parametrize("line", ["PASSWORD=Zq7P\n", "SECRET=Zq7P\n", "key=Zq7P\n"])
def test_a_line_named_only_by_a_secret_word_is_still_not_sent(line):
    """名前が秘密の語そのもの（PASSWORD=・SECRET=・key=）の行は、DriftPilot の決定で送らない側のまま（伏せる側に緩めない）。"""
    out = mask_text(line).text
    assert "Zq7" not in out and "<secret:" not in out
    assert out.startswith("[top] ") and out.rstrip("\n").endswith("…")


def test_a_url_with_a_password_is_dropped_to_its_shape():
    out = mask_text("https://admin:Zq7Pw@example.com/x\nhostname web01\n").text
    assert "Zq7Pw" not in out and "admin:" not in out
    assert out == "[top] UNS-09 …\nhostname web01\n"


def test_passwd_inside_a_path_is_sent_but_a_standalone_passwd_is_not():
    """passwd の語がパスの中だけにある行（cat /etc/passwd）は送る。passwd が独り立ちの語の行（getent passwd）は送らない。

    2026-11-15 の例外（passwd の語を含む行はパスでも丸ごと送らない。ADR-0017 の注記）は、DriftPilot 7921456（REQ-375・ADR-0247：
    パスの語・ファイル名の語の中だけの秘密語は数えない）に合わせて取り消した（決定者の決定 2026-11-19。ADR-0017 の注記）。
    /etc/passwd に秘密は無い。パスワードのハッシュは /etc/shadow で、秘密ファイルの一覧（ADR-0017 決定6）で守る。
    """
    assert mask_text("cat /etc/passwd").text == "cat /etc/passwd"
    assert mask_text("getent passwd labuser").text.startswith("[top] ")
