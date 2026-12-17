"""Decode local bytes only. Never open a supplied path or URL."""

from io import BytesIO

from PIL import Image, ImageOps


def clean_jpeg(data: bytes) -> bytes:
    if not isinstance(data, bytes) or not 0 < len(data) <= 8 * 1024 * 1024:
        raise ValueError
    with Image.open(BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as image:
        if image.width * image.height > 16_000_000 or getattr(
            image, "is_animated", False
        ):
            raise ValueError
        image.thumbnail((1536, 1536))
        rgb = ImageOps.exif_transpose(image).convert("RGB")
        rgb.info.clear()
        out = BytesIO()
        rgb.save(out, "JPEG", quality=85)
        return out.getvalue()
