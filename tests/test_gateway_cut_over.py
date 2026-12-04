"""関所のデータごとの上限（DataBlock.cut_over）：伏せ字を当てた後の中身が上限を超えたときだけ、そのデータを切る。

送らずに見るだけの口（preview_request）で確かめる。ネットワークには接続しない。値はすべて架空。
"""

from __future__ import annotations

import re

from commandpilot.llm.gateway import DataBlock, GatewayRequest, Preview, cut_middle, preview_request
from commandpilot.safety.masking import mask_text
from pydantic import BaseModel


class Reply(BaseModel):
    answer: str


def request_with(*data: DataBlock) -> GatewayRequest:
    return GatewayRequest("sample", "1", "", "指示文", tuple(data), Reply)


def lines(count: int) -> str:
    return "".join(f"{i:04d} web01 app: status ok, nothing to report for job" + " ok" * 15 + "\n" for i in range(count))


def preview(*data: DataBlock) -> Preview:
    result = preview_request(request_with(*data), typed_api=True)
    assert isinstance(result, Preview)
    return result


def test_a_block_without_cut_over_is_not_cut_below_the_total_limit():
    content = lines(200)  # 約19,000文字。全体の上限（60,000）より小さい
    result = preview(DataBlock("出力", content))
    assert content.rstrip("\n") in result.prompt and result.truncated_data == ()


def test_a_block_over_its_cut_over_is_cut_with_the_gateway_rule_and_recorded():
    content = lines(200)
    expected = cut_middle(content)
    assert expected is not None
    result = preview(DataBlock("出力", content, cut_over=12_000))
    assert expected[0].rstrip("\n") in result.prompt
    assert [(t.source, t.omitted_lines) for t in result.truncated_data] == [("出力", expected[1])]


def test_a_block_at_or_under_its_cut_over_is_not_cut():
    content = lines(10)
    result = preview(DataBlock("出力", content, cut_over=len(content)))
    assert content.rstrip("\n") in result.prompt and result.truncated_data == ()


def test_the_cut_is_decided_after_masking_so_the_length_that_counts_is_the_masked_one():
    secret = "-----BEGIN RSA PRIVATE KEY-----\n" + "".join(f"EXAMPLEONLYKEYBODY{i:03d}abcDEF123456/+xyz\n" for i in range(150))
    content = lines(20) + secret
    assert len(content) > 6_000 and len(mask_text(content, ()).text) < 6_000
    result = preview(DataBlock("出力", content, cut_over=6_000))
    assert result.truncated_data == () and "EXAMPLEONLYKEYBODY" not in result.prompt  # 伏せ字の後は短いので切らない


def test_only_the_block_with_cut_over_is_cut():
    long = lines(200)
    result = preview(DataBlock("知りたいこと", long), DataBlock("出力", long, cut_over=12_000))
    assert [t.source for t in result.truncated_data] == ["出力"]
    assert len(re.findall(r"^（中略：", result.prompt, re.MULTILINE)) == 1
