"""画像の口を、127.0.0.1 の偽のサーバーで確かめる（REQ-72、ADR-0037 決定4）。

3つの API の形式（anthropic の messages・OpenAI の chat／responses。SDK の経路と api-key の経路の両方）で、
送った本文の画像の部分が正しい形で入ること、届いた画像にメタデータが無いことを見る。外のネットワークには触れない。値はすべて架空。
"""

from __future__ import annotations

import base64
import hashlib
import io

import pytest
from PIL import Image

from commandpilot.llm.gateway import Answered, AttachmentMark, DataBlock, GatewayRequest, ImagePart
from pilot_attachments import sanitize_image
from tests.test_gateway import GOOD, Env, Verdict
from tests.test_gateway import ask as gateway_ask
from tests.test_gateway_http import API_CASES, body_for, real_gateway, use


def exif_jpeg() -> bytes:
    """GPS らしい EXIF とコメントを持つ、架空の JPEG。"""
    image = Image.new("RGB", (40, 30), (200, 30, 30))
    exif = Image.Exif()
    exif[0x010F] = "SecretMaker"  # Make
    exif[0x0132] = "2026:11:27 10:00:00"
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", exif=exif, comment=b"private-comment")
    return buffer.getvalue()


def part_of(data: bytes, name: str = "写真.jpg") -> ImagePart:
    image = sanitize_image(data)
    return ImagePart(name, image.mime, image.data, image.width, image.height, hashlib.sha256(image.data).hexdigest())


def request_with(images: tuple[ImagePart, ...]) -> GatewayRequest:
    return GatewayRequest(
        part_name="intake",
        part_version="2",
        fragment_version="f1",
        instruction="次を調べてください。",
        data=(DataBlock("参考の資料：a.txt", "hello\n", attachment=AttachmentMark("a.txt", False)),),
        reply_model=Verdict,
        images=images,
    )


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path / "root")


def sent_images(case: str, payload: dict) -> tuple[str, list[str]]:
    """送った本文から（文, 画像の base64 の並び）を取り出す（形式ごと）。"""
    if case.startswith("chat"):
        content = payload["messages"][0]["content"]
        assert payload["messages"][0]["role"] == "user"
        assert content[0]["type"] == "text"
        urls = [item["image_url"]["url"] for item in content[1:]]
        assert all(item["type"] == "image_url" for item in content[1:])
        prefix = "data:image/"
        assert all(url.startswith(prefix) and ";base64," in url for url in urls)
        return content[0]["text"], [url.split(";base64,", 1)[1] for url in urls]
    if case.startswith("responses"):
        [message] = payload["input"]
        assert message["role"] == "user"
        content = message["content"]
        assert content[0]["type"] == "input_text"
        assert all(item["type"] == "input_image" for item in content[1:])
        urls = [item["image_url"] for item in content[1:]]
        assert all(url.startswith("data:image/") and ";base64," in url for url in urls)
        return content[0]["text"], [url.split(";base64,", 1)[1] for url in urls]
    content = payload["messages"][0]["content"]
    assert payload["messages"][0]["role"] == "user"
    assert content[-1]["type"] == "text"
    images = content[:-1]
    assert all(item["type"] == "image" and item["source"]["type"] == "base64" for item in images)
    assert all(item["source"]["media_type"].startswith("image/") for item in images)
    return content[-1]["text"], [item["source"]["data"] for item in images]


@pytest.mark.parametrize("case", API_CASES)
def test_images_are_in_the_body_in_the_format_of_each_api(case, env, llm_server):
    use(env, case, llm_server)
    llm_server.reply(200, body_for(case, GOOD))
    part = part_of(exif_jpeg())
    second = part_of(exif_jpeg(), "写真2.jpg")
    result = gateway_ask(env, request_with((part, second)), gateway=real_gateway(env))
    assert isinstance(result, Answered), result
    [received] = llm_server.requests
    text, images = sent_images(case, received.json)
    assert "参考の資料：a.txt" in text
    assert [base64.b64decode(item) for item in images] == [part.data, second.data]


@pytest.mark.parametrize("case", API_CASES)
def test_without_images_the_body_keeps_the_plain_text_form(case, env, llm_server):
    use(env, case, llm_server)
    llm_server.reply(200, body_for(case, GOOD))
    result = gateway_ask(env, request_with(()), gateway=real_gateway(env))
    assert isinstance(result, Answered), result
    [received] = llm_server.requests
    payload = received.json
    if case.startswith("responses"):
        assert isinstance(payload["input"], str)
    else:
        assert isinstance(payload["messages"][0]["content"], str)


@pytest.mark.parametrize("case", API_CASES)
def test_the_image_that_arrives_has_no_metadata(case, env, llm_server):
    use(env, case, llm_server)
    llm_server.reply(200, body_for(case, GOOD))
    original = exif_jpeg()
    assert b"SecretMaker" in original and b"private-comment" in original  # 元には入っている
    result = gateway_ask(env, request_with((part_of(original),)), gateway=real_gateway(env))
    assert isinstance(result, Answered), result
    [received] = llm_server.requests
    _text, images = sent_images(case, received.json)
    arrived = base64.b64decode(images[0])
    assert b"SecretMaker" not in arrived and b"private-comment" not in arrived and b"Exif" not in arrived
    with Image.open(io.BytesIO(arrived)) as opened:
        assert not opened.getexif()
        assert set(opened.info) <= {"progressive", "progression", "jfif", "jfif_version", "jfif_unit", "jfif_density", "dpi"}


@pytest.mark.parametrize("case", API_CASES)
def test_the_api_key_never_appears_in_the_body(case, env, llm_server):
    from tests.test_gateway import KEY

    use(env, case, llm_server)
    llm_server.reply(200, body_for(case, GOOD))
    gateway_ask(env, request_with((part_of(exif_jpeg()),)), gateway=real_gateway(env))
    assert KEY.encode() not in llm_server.requests[0].body
