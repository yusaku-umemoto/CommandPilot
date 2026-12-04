"""画像のメタデータ（EXIF の位置情報・XMP・コメント・ICC・PNG の文）が、作り直した画像に残らないこと。"""

from __future__ import annotations

import io
import os

import pytest
from PIL import Image as PilImage

from pilot_attachments import AttachmentError, Limits, sanitize_image

from . import builders as b

SECRETS = (b"ExampleCamera", b"Exif", b"xmpmeta", b"secret-comment", b"ICC_PROFILE", b"secret-note", b"adobe")


def opened(data: bytes):
    return PilImage.open(io.BytesIO(data))


def test_exif_gps_is_removed_from_a_jpeg():
    source = b.jpeg(exif=b.exif_with_gps())
    before = opened(source)
    assert before.getexif().get_ifd(0x8825)  # 元には位置情報がある
    image = sanitize_image(source)
    after = opened(image.data)
    assert len(after.getexif()) == 0
    assert not after.getexif().get_ifd(0x8825)
    assert "exif" not in after.info
    for secret in (b"ExampleCamera", b"Exif"):
        assert secret not in image.data


def test_xmp_comment_and_icc_are_removed():
    source = b.jpeg(xmp=b"<x:xmpmeta xmlns:x='adobe:ns:meta/'>secret-xmp</x:xmpmeta>", comment=b"secret-comment")
    assert b"secret-comment" in source and b"xmpmeta" in source
    image = sanitize_image(source)
    assert b"secret-comment" not in image.data and b"xmpmeta" not in image.data and b"secret-xmp" not in image.data
    after = opened(image.data)
    assert not ({"comment", "xmp", "icc_profile", "exif"} & set(after.info))


def test_png_text_chunks_are_removed():
    source = b.png(text={"Comment": "secret-note", "Author": "secret-author"})
    assert b"secret-note" in source
    for alpha in (False, True):
        image = sanitize_image(b.png(alpha=alpha, text={"Comment": "secret-note"}))
        assert b"secret-note" not in image.data and b"tEXt" not in image.data
        assert image.mime == ("image/png" if alpha else "image/jpeg")
        assert not opened(image.data).info.get("Comment")


def test_orientation_is_applied_then_dropped():
    source = b.jpeg(40, 20, exif=b.exif_with_gps(orientation=6))  # 90 度回して表示する印
    image = sanitize_image(source)
    assert (image.width, image.height) == (20, 40)
    assert 0x0112 not in opened(image.data).getexif()


def test_long_edge_is_shrunk_and_aspect_kept():
    image = sanitize_image(b.png(4000, 1000))
    assert (image.width, image.height) == (2048, 512)
    small = sanitize_image(b.png(400, 100), Limits(image_max_edge=100))
    assert (small.width, small.height) == (100, 25)
    assert opened(small.data).size == (100, 25)


def test_image_is_rebuilt_under_the_byte_limit():
    noise = PilImage.frombytes("RGB", (600, 600), os.urandom(600 * 600 * 3))
    buffer = io.BytesIO()
    noise.save(buffer, "PNG")
    image = sanitize_image(buffer.getvalue(), Limits(image_max_bytes=60_000))
    assert len(image.data) <= 60_000


def test_sanitize_returns_an_image_record():
    image = sanitize_image(b.webp())
    assert image.id == "i1" and image.mime == "image/jpeg" and image.source.file == ""
    assert (image.width, image.height) == (32, 32)


def test_sanitize_refuses_bad_input():
    for data, code in ((b"", "empty_file"), (b"not an image", "broken_file"), (b.png(10_001, 1), "image_too_large")):
        with pytest.raises(AttachmentError) as caught:
            sanitize_image(data)
        assert caught.value.code == code
    with pytest.raises(AttachmentError) as caught:
        sanitize_image(b.png(), Limits(max_file_bytes=10))
    assert caught.value.code == "file_too_large"


def test_max_image_pixels_is_set_from_the_limits():
    sanitize_image(b.png(), Limits(image_source_pixels=1_000_000))
    assert PilImage.MAX_IMAGE_PIXELS == 1_000_000
    sanitize_image(b.png())
    assert PilImage.MAX_IMAGE_PIXELS == 40_000_000
