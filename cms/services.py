"""Write operations and business rules for the cms app."""

from __future__ import annotations

import hashlib
import logging
from typing import Any

from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.files.images import get_image_dimensions

from cms.models import HomepageSection
from cms.selectors import (
    HOMEPAGE_SECTIONS_CACHE_KEY,
    HOMEPAGE_SECTIONS_CACHE_TTL,
    get_hero_share_source,
)
from core.image_utils import to_jpeg_bytes

logger = logging.getLogger(__name__)

# WhatsApp often drops the preview for images over ~600 KB, so banners are shared as a smaller copy.
SHARE_IMAGE_MAX_EDGE = 1200
SHARE_IMAGE_QUALITY = 82


def get_homepage_share_image() -> tuple[str, int, int] | None:
    """
    Return (url, width, height) of the link-preview copy of the hero banner, or None.

    The copy is created on first use and named after its source file, so uploading
    a new banner produces a new URL.
    """
    image = get_hero_share_source()
    if not image:
        return None
    storage = image.storage
    digest = hashlib.sha256(image.name.encode()).hexdigest()[:16]
    name = f"cms/hero/share/{digest}.jpg"
    try:
        if not storage.exists(name):
            with image.open("rb") as source:
                data = to_jpeg_bytes(source, max_edge=SHARE_IMAGE_MAX_EDGE, quality=SHARE_IMAGE_QUALITY)
            name = storage.save(name, ContentFile(data))
        with storage.open(name) as copy:
            width, height = get_image_dimensions(copy)
    except Exception:  # noqa: BLE001 — a missing or unreadable banner must not break the homepage
        logger.warning("Could not build the homepage share image from %r", image.name, exc_info=True)
        return None
    return storage.url(name), width, height


def build_homepage_sections_snapshot() -> list[dict[str, Any]]:
    """
    Build a serializable snapshot of active homepage sections from the database.

    Query guarantee: exactly 1 SELECT on cms_homepagesection ordered by display_order.
    Returns:
        List of section dicts safe for Redis JSON serialization.
    """
    return [
        {
            "id": section.pk,
            "section_type": section.section_type,
            "title": section.title,
            "display_order": section.display_order,
            "config": section.config or {},
        }
        for section in HomepageSection.objects.filter(is_active=True).order_by(
            "display_order", "id"
        )
    ]


def refresh_homepage_cache() -> int:
    """
    Rebuild and store the homepage sections Redis snapshot.

    Returns:
        Number of sections written to cache.
    """
    snapshot = build_homepage_sections_snapshot()
    try:
        cache.set(HOMEPAGE_SECTIONS_CACHE_KEY, snapshot, timeout=HOMEPAGE_SECTIONS_CACHE_TTL)
    except Exception:
        pass
    return len(snapshot)


def get_section_render_context(
    *,
    section: dict[str, Any],
    product_rails: dict[str, Any] | None = None,
    request: Any = None,
) -> dict[str, Any]:
    """
    Build template context for a homepage section by dispatching to catalog selectors.

    Params:
        section: Serialized section dict from get_active_homepage_sections().
        request: Optional; only used by sections needing per-visitor state (e.g. product_spotlight).
    Returns:
        Context dict passed to cms/sections/<section_type>.html partials.
    """
    from cms.section_context import build_section_context

    return build_section_context(section=section, product_rails=product_rails, request=request)
