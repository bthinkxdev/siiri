"""Shared image helpers: HEIC detection and JPEG conversion.

Browsers (and WhatsApp/Facebook link previews) cannot show HEIC, so every HEIC
photo is converted to JPEG before it is stored.
"""

from __future__ import annotations

import io
import os
from typing import BinaryIO

from django.core.exceptions import ImproperlyConfigured

HEIC_EXTENSIONS = {".heic", ".heif"}
HEIC_CONTENT_TYPES = {"image/heic", "image/heif", "image/heic-sequence", "image/heif-sequence"}

MAX_IMAGE_EDGE = 2000
JPEG_QUALITY = 90

_heif_registered = False


def is_heic(name: str | None, content_type: str | None = None) -> bool:
    """True when the file name or declared MIME type says HEIC/HEIF."""
    extension = os.path.splitext(name or "")[1].lower()
    return extension in HEIC_EXTENSIONS or (content_type or "").lower() in HEIC_CONTENT_TYPES


def register_heif() -> None:
    """Teach Pillow to open HEIC/HEIF (idempotent)."""
    global _heif_registered
    if _heif_registered:
        return
    try:
        from pillow_heif import register_heif_opener
    except ImportError as exc:
        raise ImproperlyConfigured(
            "pillow-heif is required for HEIC images: pip install -r requirements.txt"
        ) from exc
    register_heif_opener()
    _heif_registered = True


def to_jpeg_bytes(
    source: str | os.PathLike | BinaryIO,
    *,
    max_edge: int = MAX_IMAGE_EDGE,
    quality: int = JPEG_QUALITY,
) -> bytes:
    """Open any supported image (path or file object) and return it as a JPEG.

    The photo is shrunk to ``max_edge`` first and rotated per its EXIF
    orientation afterwards, so the full-size decode is the only large allocation.
    """
    from PIL import Image, ImageOps

    register_heif()
    with Image.open(source) as img:
        img.thumbnail((max_edge, max_edge))
        img = ImageOps.exif_transpose(img).convert("RGB")
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=quality, optimize=True)
    return buf.getvalue()
