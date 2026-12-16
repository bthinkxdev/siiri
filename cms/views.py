"""HTTP views for the cms app; thin request parsing delegating to selectors/services."""

from __future__ import annotations

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from catalog.selectors import get_homepage_product_rails
from cms.selectors import get_active_homepage_sections
from cms.services import get_homepage_share_image, get_section_render_context
from core.seo import seo_context
from core.services import get_site_settings


@require_GET
def homepage_view(request: HttpRequest) -> HttpResponse:
    """Render the CMS-driven homepage with zero DB reads for section config."""
    sections = get_active_homepage_sections()
    product_rails = get_homepage_product_rails()
    section_contexts = [
        {
            "section_type": section["section_type"],
            "partial": f"cms/sections/{section['section_type']}.html",
            "context": get_section_render_context(section=section, product_rails=product_rails, request=request),
        }
        for section in sections
    ]
    context = seo_context(
        request=request,
        title=f"{get_site_settings().site_name} | Sarees",
        description=f"Shop sarees online at {get_site_settings().site_name}.",
        image=get_homepage_share_image(),
    )
    context["section_contexts"] = section_contexts
    response = render(request, "cms/homepage.html", context)
    response["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response["Pragma"] = "no-cache"
    return response
