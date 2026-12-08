"""関所の、一括登録（部品 device_list）だけが使う口 ``ask_device_list_unmasked`` と画像（REQ-102）。偽の LLM だけを使う。値はすべて架空。

- 確認した画像（SHA-256）と同じ1枚だけが届く。SHA-256 が合わない・画像が無い・画像が余計にある・SHA-256 の欄が偽（バイト列と違う）ときは、LLM を呼ばずに送らない
- 画像を確認していないのに画像が付いていたら送らない
- 合えば、偽の LLM が画像を1枚受け取る。作業記録には、画像の枚数と SHA-256 だけ（画像の中身は無い）
- 画像を送れない形式（CLI の2形式・custom-http-json）では、送らない
"""

from __future__ import annotations

import hashlib
import io
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image

from commandpilot.llm.clients import ImageInput, Reply, ReplyShape
from commandpilot.llm.gateway import Answered, AttachmentMark, ConfirmedDeviceList, DataBlock, GatewayRequest, ImagePart, NotSent, reasons
from tests.test_gateway import CHOICE, GOOD, Env, Verdict, profile_item

LIST_TEXT = "（この一覧は、添えた画像1枚です。幅 64 × 高さ 48 px。画像の中の機器の一覧を読んでください）"


class ImageClient:
    """画像も受け取る偽の接続。受け取った文と画像を残す。"""

    model_name = "test-model-1"

    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.images: list[tuple[ImageInput, ...]] = []

    def ask(self, prompt: str) -> str:
        raise AssertionError("関所は ask を使わない")

    def ask_typed(self, prompt: str, shape: ReplyShape | None = None, *, images=()) -> Reply:
        self.prompts.append(prompt)
        self.images.append(tuple(images))
        return Reply(GOOD, 10, 5, "stop", False)


def png(color=(10, 120, 200)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(buffer, "PNG")
    return buffer.getvalue()


def image_of(data: bytes | None = None, *, sha256: str | None = None) -> ImagePart:
    body = data if data is not None else png()
    return ImagePart("元の名前.png", "image/png", body, 64, 48, sha256 if sha256 is not None else hashlib.sha256(body).hexdigest())


def request(*images: ImagePart, extra_block: bool = False) -> GatewayRequest:
    blocks = [DataBlock("依頼の文", "登録して"), DataBlock("一覧の中身", LIST_TEXT, attachment=AttachmentMark("rack.png"))]
    if extra_block:
        blocks.append(DataBlock("許可しているフォルダ", "東京"))
    return GatewayRequest(part_name="device_list", part_version="3", fragment_version="f1", instruction="読み方を決めてください", data=tuple(blocks),
                          reply_model=Verdict, images=tuple(images))


@pytest.fixture
def env(tmp_path: Path) -> Env:
    made = Env(tmp_path / "root")
    made.client = ImageClient()  # type: ignore[assignment]
    return made


def send(env: Env, req: GatewayRequest, *, image_sha256: str = "", text: str = LIST_TEXT):
    return env.gateway().ask_device_list_unmasked(req, confirmed=ConfirmedDeviceList(text, image_sha256), profile_id="default", permission=CHOICE, task=env.task())


def nothing_was_sent(env: Env) -> None:
    assert env.client.prompts == [] and env.factory_calls == 0
    assert not env.task().path.exists()  # 作業記録にも、何も書かない


def test_the_image_that_was_confirmed_is_sent_as_one_image_and_only_its_sha256_is_recorded(env: Env):
    image = image_of()
    result = send(env, request(image), image_sha256=image.sha256)
    assert isinstance(result, Answered), result
    [sent] = env.client.images
    assert [(item.mime, item.data) for item in sent] == [("image/png", image.data)]  # 確認で見せたバイト列がそのまま届く
    called = [row for row in env.task().read() if row["type"] == "part_called"][0]
    assert called["images"] == {"count": 1, "sha256": [image.sha256]}
    dumped = str(env.task().read())
    assert image.data.hex()[:40] not in dumped and "元の名前.png" not in dumped  # 画像の中身も画像の元の名前も、作業記録に無い


def test_a_different_sha256_than_the_confirmed_one_is_not_sent(env: Env):
    shown, other = image_of(), image_of(png((200, 10, 10)))
    result = send(env, request(other), image_sha256=shown.sha256)
    assert result == NotSent(reasons.DEVICE_LIST_NOT_CONFIRMED)
    nothing_was_sent(env)


def test_a_missing_image_is_not_sent_when_an_image_was_confirmed(env: Env):
    image = image_of()
    assert send(env, request(), image_sha256=image.sha256) == NotSent(reasons.DEVICE_LIST_NOT_CONFIRMED)
    nothing_was_sent(env)


def test_an_extra_image_is_not_sent(env: Env):
    image = image_of()
    assert send(env, request(image, image_of(png((1, 2, 3)))), image_sha256=image.sha256) == NotSent(reasons.DEVICE_LIST_NOT_CONFIRMED)
    assert send(env, request(image, image), image_sha256=image.sha256) == NotSent(reasons.DEVICE_LIST_NOT_CONFIRMED)
    nothing_was_sent(env)


def test_an_image_that_was_not_confirmed_is_not_sent_with_a_text_list(env: Env):
    """画像を確認していない（文・表の一覧）のに、画像が付いた依頼は送らない。"""
    assert send(env, request(image_of())) == NotSent(reasons.DEVICE_LIST_NOT_CONFIRMED)
    nothing_was_sent(env)


def test_a_false_sha256_field_that_does_not_match_the_bytes_is_not_sent(env: Env):
    """画像が持つ SHA-256 の欄だけを確認した値に合わせても、バイト列から計算し直した値が違えば送らない。"""
    shown, other = image_of(), image_of(png((200, 10, 10)))
    forged = replace(other, sha256=shown.sha256)
    assert send(env, request(forged), image_sha256=shown.sha256) == NotSent(reasons.DEVICE_LIST_NOT_CONFIRMED)
    nothing_was_sent(env)


def test_the_text_of_the_list_block_must_still_be_the_confirmed_text_with_an_image(env: Env):
    image = image_of()
    assert send(env, request(image), image_sha256=image.sha256, text=LIST_TEXT + "（変えた）") == NotSent(reasons.DEVICE_LIST_NOT_CONFIRMED)
    nothing_was_sent(env)


@pytest.mark.parametrize("api_format", ["claude-code-cli", "codex-cli", "custom-http-json"])
def test_an_image_is_not_sent_to_a_format_that_cannot_send_images(env: Env, api_format: str):
    env.write_profiles(profile_item(api_format))
    image = image_of()
    result = send(env, request(image), image_sha256=image.sha256)
    assert isinstance(result, NotSent) and result.reason == reasons.IMAGES_NOT_SUPPORTED
    assert env.client.prompts == []
    assert not env.task().path.exists()


@pytest.mark.parametrize("api_format", ["chat-completions", "responses", "anthropic-messages"])
def test_an_image_is_sent_to_the_api_formats(env: Env, api_format: str):
    env.write_profiles(profile_item(api_format))
    image = image_of()
    assert isinstance(send(env, request(image), image_sha256=image.sha256), Answered)
    assert len(env.client.images) == 1 and len(env.client.images[0]) == 1
