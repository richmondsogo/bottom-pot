"""SPA route shells, robots/sitemaps, leaf job pages, and company/role hub endpoints."""

from __future__ import annotations

import re
import secrets
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse

from src.api.crawler_seo import (
    build_ai_robots_txt,
    is_ai_crawler,
    render_crawler_markdown,
    render_crawler_page,
    render_llms_txt,
    resolve_site_origin,
)
from src.api.og_image import render_job_og_png
from src.api.rate_limit import limiter
from src.api.seo_pages import (
    MIN_HUB_INDEXABLE_JOBS,
    build_hubs_sitemap_xml,
    build_jobs_sitemap_xml,
    build_leaf_job_path,
    build_pages_sitemap_xml,
    build_sitemap_index_xml,
    find_similar_live_jobs,
    is_job_expired,
    parse_role_hub_slug,
    query_company_hub_jobs,
    query_role_hub_cohort_and_jobs,
    render_hub_page_html,
    render_hub_page_markdown,
    render_leaf_job_html,
    render_leaf_job_markdown,
    resolve_job_by_short_id,
    slugify,
)
from src.core.settings import settings
from src.discovery.search_resilience import call_storage_offload
from src.extraction.fx_rates import load_fx_rates
from src.extraction.ghost_detector import get_ghost_signals_for_job
from src.storage.companies_store import is_company_blocked
from src.storage.company_board_registry import company_board_registry

router = APIRouter()

dist_dir = Path(__file__).resolve().parents[2] / "frontend" / "dist"
frontend_dir = dist_dir if dist_dir.is_dir() else Path(__file__).resolve().parents[2] / "frontend"

_SAFE_TXT_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
PUBLIC_HTML_PATHS = frozenset(
    {"/", "/product", "/sources", "/about", "/changelog", "/takedown", "/contact", "/privacy", "/terms"}
)


def spa_index_response(route_slug: str | None = None) -> FileResponse:
    if route_slug:
        for candidate in (
            frontend_dir / "_spa" / f"{route_slug}.html",
            frontend_dir / route_slug / "index.html",
        ):
            if candidate.is_file():
                return FileResponse(candidate)
    for candidate in (frontend_dir / "_spa" / "home.html", frontend_dir / "index.html"):
        if candidate.is_file():
            return FileResponse(candidate)
    if route_slug:
        for candidate in (
            dist_dir / "_spa" / f"{route_slug}.html",
            dist_dir / route_slug / "index.html",
        ):
            if candidate.is_file():
                return FileResponse(candidate)
    spa_home = dist_dir / "_spa" / "home.html"
    if spa_home.is_file():
        return FileResponse(spa_home)
    return FileResponse(dist_dir / "index.html")


def _read_vite_shell_template() -> str | None:
    for candidate in (
        frontend_dir / "_spa" / "home.html",
        frontend_dir / "index.html",
        dist_dir / "_spa" / "home.html",
        dist_dir / "index.html",
    ):
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8")
    return None


def _wants_markdown(request: Request) -> bool:
    return "text/markdown" in request.headers.get("accept", "").lower()


def _public_static_file_response(filename: str) -> FileResponse:
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=404, detail="Not found")
    for base in (frontend_dir, frontend_dir / "public", dist_dir):
        try:
            base_resolved = base.resolve()
            candidate = (base_resolved / filename).resolve()
        except OSError:
            continue
        if candidate.is_relative_to(base_resolved) and candidate.is_file():
            return FileResponse(candidate)
    raise HTTPException(status_code=404, detail="Not found")


def _public_route_response(request: Request, route_slug: str | None = None) -> Response:
    if _wants_markdown(request):
        return PlainTextResponse(
            content=render_crawler_markdown(route_slug or "", resolve_site_origin(request)),
            media_type="text/markdown; charset=utf-8",
            headers={
                "Vary": "Accept, User-Agent",
                "Cache-Control": "public, max-age=300, s-maxage=3600",
            },
        )
    if is_ai_crawler(request.headers.get("user-agent")):
        return HTMLResponse(
            content=render_crawler_page(route_slug or "", resolve_site_origin(request)),
            headers={
                "Vary": "Accept, User-Agent",
                "Cache-Control": "public, max-age=300, s-maxage=3600",
            },
        )
    return spa_index_response(route_slug)


def check_company_blocked(slug: str | None, name: str | None = None) -> bool:
    candidates = [c for c in (slug, name) if c]
    if not candidates:
        return False
    with company_board_registry._get_connection() as conn:
        return any(is_company_blocked(conn, c) for c in candidates)


def _load_fx_rates_safe() -> dict[str, float]:
    with company_board_registry._get_connection() as conn:
        return load_fx_rates(conn)


@router.get("/")
async def serve_home(request: Request):
    return _public_route_response(request, None)


@router.get("/llms.txt")
async def serve_llms_txt(request: Request):
    return PlainTextResponse(
        content=render_llms_txt(resolve_site_origin(request)),
        media_type="text/markdown; charset=utf-8",
        headers={"Cache-Control": "public, max-age=300, s-maxage=3600"},
    )


@router.get("/robots.txt")
async def serve_robots(request: Request):
    return PlainTextResponse(
        content=build_ai_robots_txt(resolve_site_origin(request)),
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "public, max-age=300, s-maxage=3600"},
    )


@router.get("/sitemap.xml")
@limiter.limit("60/minute")
async def serve_sitemap(request: Request):
    xml = await call_storage_offload(
        company_board_registry,
        build_sitemap_index_xml,
        company_board_registry,
        resolve_site_origin(request),
    )
    return Response(
        content=xml,
        media_type="application/xml; charset=utf-8",
        headers={"Cache-Control": "public, max-age=300, s-maxage=3600"},
    )


@router.get("/sitemaps/pages.xml")
async def serve_pages_sitemap(request: Request):
    return Response(
        content=build_pages_sitemap_xml(resolve_site_origin(request)),
        media_type="application/xml; charset=utf-8",
        headers={"Cache-Control": "public, max-age=300, s-maxage=3600"},
    )


@router.get("/sitemaps/hubs.xml")
@limiter.limit("60/minute")
async def serve_hubs_sitemap(request: Request):
    xml = await call_storage_offload(
        company_board_registry,
        build_hubs_sitemap_xml,
        company_board_registry,
        resolve_site_origin(request),
    )
    return Response(
        content=xml,
        media_type="application/xml; charset=utf-8",
        headers={"Cache-Control": "public, max-age=300, s-maxage=3600"},
    )


@router.get("/sitemaps/jobs-{page}.xml")
@limiter.limit("60/minute")
async def serve_jobs_sitemap_shard(request: Request, page: int):
    if page < 1:
        raise HTTPException(status_code=404, detail="Not found")
    xml = await call_storage_offload(
        company_board_registry,
        build_jobs_sitemap_xml,
        company_board_registry,
        resolve_site_origin(request),
        page,
    )
    return Response(
        content=xml,
        media_type="application/xml; charset=utf-8",
        headers={"Cache-Control": "public, max-age=300, s-maxage=3600"},
    )


@router.get("/api/og/job/{short_id}.png")
@limiter.limit("120/minute")
async def serve_job_og_image(request: Request, short_id: str):
    """Render a cacheable 1200x630 Open Graph PNG card for a shared job link."""
    job, db_status = await call_storage_offload(
        company_board_registry, resolve_job_by_short_id, company_board_registry, short_id
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if db_status == "blocked" or await call_storage_offload(
        company_board_registry, check_company_blocked, job.company_slug, job.company
    ):
        raise HTTPException(status_code=410, detail="Listing removed at employer request")
    if db_status in ("flagged_review", "flagged_confirmed", "rejected"):
        raise HTTPException(status_code=404, detail="Job not found")

    origin = resolve_site_origin(request)
    site_host = urlsplit(origin).netloc or "bottom-pot-puce.vercel.app"
    import asyncio

    png_bytes = await asyncio.to_thread(render_job_og_png, job, site_host=site_host)
    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={
            "Cache-Control": "public, max-age=3600, s-maxage=86400, stale-while-revalidate=604800",
            "X-Robots-Tag": "noindex",
        },
    )


@router.get("/jobs/{short_id}.md")
@limiter.limit("60/minute")
async def serve_job_markdown(request: Request, short_id: str):
    job, db_status = await call_storage_offload(
        company_board_registry, resolve_job_by_short_id, company_board_registry, short_id
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if db_status == "blocked" or await call_storage_offload(
        company_board_registry, check_company_blocked, job.company_slug, job.company
    ):
        raise HTTPException(status_code=410, detail="Listing removed at employer request")
    if db_status in ("flagged_review", "flagged_confirmed", "rejected"):
        raise HTTPException(status_code=404, detail="Job not found")
    expired = is_job_expired(job, db_status=db_status)
    similar_jobs = (
        await call_storage_offload(
            company_board_registry, find_similar_live_jobs, company_board_registry, job, limit=5
        )
        if expired
        else []
    )
    md_headers = {"Cache-Control": "public, s-maxage=3600, stale-while-revalidate=86400"}
    if expired:
        md_headers["X-Robots-Tag"] = "noindex, follow"
    return PlainTextResponse(
        content=render_leaf_job_markdown(
            job,
            site_origin=resolve_site_origin(request),
            is_expired=expired,
            similar_jobs=similar_jobs,
        ),
        media_type="text/markdown; charset=utf-8",
        headers=md_headers,
    )


@router.get("/jobs/{company_slug}/{title_and_short_id}")
@limiter.limit("60/minute")
async def serve_leaf_job_page(request: Request, company_slug: str, title_and_short_id: str):
    short_id = title_and_short_id.rsplit("-", 1)[-1] if "-" in title_and_short_id else title_and_short_id
    job, db_status = await call_storage_offload(
        company_board_registry, resolve_job_by_short_id, company_board_registry, short_id
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if db_status == "blocked" or await call_storage_offload(
        company_board_registry, check_company_blocked, job.company_slug, job.company
    ):
        raise HTTPException(status_code=410, detail="Listing removed at employer request")
    if db_status in ("flagged_review", "flagged_confirmed", "rejected"):
        raise HTTPException(status_code=404, detail="Job not found")

    canonical_path = build_leaf_job_path(job)
    if f"/jobs/{company_slug}/{title_and_short_id}" != canonical_path:
        return RedirectResponse(url=canonical_path, status_code=301)

    origin = resolve_site_origin(request)
    expired = is_job_expired(job, db_status=db_status)
    similar_jobs = (
        await call_storage_offload(
            company_board_registry, find_similar_live_jobs, company_board_registry, job, limit=5
        )
        if expired
        else []
    )
    headers = {
        "Vary": "Accept",
        "Cache-Control": "public, s-maxage=3600, stale-while-revalidate=86400",
    }
    if expired:
        headers["X-Robots-Tag"] = "noindex, follow"

    if _wants_markdown(request):
        return PlainTextResponse(
            content=render_leaf_job_markdown(
                job, site_origin=origin, is_expired=expired, similar_jobs=similar_jobs
            ),
            media_type="text/markdown; charset=utf-8",
            headers=headers,
        )

    def _fetch_single_ghost():
        with company_board_registry._get_connection() as conn:
            return get_ghost_signals_for_job(conn, job)

    ghost_signals = await call_storage_offload(company_board_registry, _fetch_single_ghost)
    rendered = render_leaf_job_html(
        job,
        template_html=_read_vite_shell_template(),
        site_origin=origin,
        is_expired=expired,
        similar_jobs=similar_jobs,
        ghost_signals=ghost_signals,
    )
    return HTMLResponse(content=rendered, headers=headers)


@router.get("/roles/{hub_slug}")
@limiter.limit("60/minute")
async def serve_role_hub_page(request: Request, hub_slug: str):
    parsed = parse_role_hub_slug(hub_slug)
    if parsed is None:
        raise HTTPException(status_code=404, detail="Hub not found")
    cohort_jobs, jobs = await call_storage_offload(
        company_board_registry, query_role_hub_cohort_and_jobs, company_board_registry, parsed
    )
    prefix = "Remote " if parsed.remote_only else ""
    visa = "Visa-Sponsored " if parsed.visa_only else ""
    heading = f"{visa}{prefix}{parsed.category_label} Jobs in {parsed.geo_label}"
    subject = f"{visa.lower()}{prefix.lower()}{parsed.category_label.lower()} roles"
    canonical_path = f"/roles/{parsed.slug}"
    origin = resolve_site_origin(request)
    fx_rates = await call_storage_offload(company_board_registry, _load_fx_rates_safe)

    headers = {
        "Vary": "Accept",
        "Cache-Control": "public, s-maxage=3600, stale-while-revalidate=86400",
    }
    if _wants_markdown(request):
        if len(jobs) < MIN_HUB_INDEXABLE_JOBS:
            headers["X-Robots-Tag"] = "noindex, follow"
        return PlainTextResponse(
            content=render_hub_page_markdown(
                heading=heading,
                subject=subject,
                canonical_path=canonical_path,
                jobs=jobs,
                target_country=parsed.country_code,
                site_origin=origin,
                cohort_jobs=cohort_jobs,
                fx_rates=fx_rates,
            ),
            media_type="text/markdown; charset=utf-8",
            headers=headers,
        )

    rendered, is_thin = render_hub_page_html(
        heading=heading,
        subject=subject,
        canonical_path=canonical_path,
        jobs=jobs,
        target_country=parsed.country_code,
        template_html=_read_vite_shell_template(),
        site_origin=origin,
        cohort_jobs=cohort_jobs,
        fx_rates=fx_rates,
    )
    if is_thin:
        headers["X-Robots-Tag"] = "noindex, follow"
    return HTMLResponse(content=rendered, headers=headers)


@router.get("/companies/{company_slug}")
@limiter.limit("60/minute")
async def serve_company_hub_page(request: Request, company_slug: str):
    clean_slug = slugify(company_slug, fallback="")
    if not clean_slug:
        raise HTTPException(status_code=404, detail="Company not found")
    if await call_storage_offload(company_board_registry, check_company_blocked, clean_slug):
        raise HTTPException(status_code=410, detail="Company listings removed at employer request")
    jobs = await call_storage_offload(
        company_board_registry, query_company_hub_jobs, company_board_registry, clean_slug
    )
    company_name = jobs[0].company if jobs else clean_slug.replace("-", " ").title()
    heading = f"{company_name} Jobs"
    subject = f"open roles at {company_name}"
    canonical_path = f"/companies/{clean_slug}"
    origin = resolve_site_origin(request)
    fx_rates = await call_storage_offload(company_board_registry, _load_fx_rates_safe)

    headers = {
        "Vary": "Accept",
        "Cache-Control": "public, s-maxage=3600, stale-while-revalidate=86400",
    }
    if _wants_markdown(request):
        if len(jobs) < MIN_HUB_INDEXABLE_JOBS:
            headers["X-Robots-Tag"] = "noindex, follow"
        return PlainTextResponse(
            content=render_hub_page_markdown(
                heading=heading,
                subject=subject,
                canonical_path=canonical_path,
                jobs=jobs,
                target_country=None,
                site_origin=origin,
                fx_rates=fx_rates,
            ),
            media_type="text/markdown; charset=utf-8",
            headers=headers,
        )

    rendered, is_thin = render_hub_page_html(
        heading=heading,
        subject=subject,
        canonical_path=canonical_path,
        jobs=jobs,
        target_country=None,
        template_html=_read_vite_shell_template(),
        site_origin=origin,
        fx_rates=fx_rates,
    )
    if is_thin:
        headers["X-Robots-Tag"] = "noindex, follow"
    return HTMLResponse(content=rendered, headers=headers)


@router.get("/{key_candidate}.txt")
async def serve_indexnow_key_or_static_txt(key_candidate: str):
    if not _SAFE_TXT_KEY_RE.match(key_candidate):
        raise HTTPException(status_code=404, detail="Not found")
    configured = settings.indexnow_key.strip()
    if configured and secrets.compare_digest(key_candidate, configured):
        return PlainTextResponse(
            content=f"{configured}\n",
            media_type="text/plain; charset=utf-8",
            headers={"Cache-Control": "public, max-age=3600"},
        )
    return _public_static_file_response(f"{key_candidate}.txt")


@router.get("/app")
async def serve_app():
    return spa_index_response("app")


@router.get("/admin")
async def serve_admin():
    return spa_index_response("admin")


@router.get("/product")
async def serve_product(request: Request):
    return _public_route_response(request, "product")


@router.get("/sources")
async def serve_sources(request: Request):
    return _public_route_response(request, "sources")


@router.get("/about")
async def serve_about(request: Request):
    return _public_route_response(request, "about")


@router.get("/changelog")
async def serve_changelog(request: Request):
    return _public_route_response(request, "changelog")


@router.get("/takedown")
async def serve_takedown(request: Request):
    return _public_route_response(request, "takedown")


@router.get("/contact")
async def serve_contact(request: Request):
    return _public_route_response(request, "contact")


@router.get("/privacy")
async def serve_privacy(request: Request):
    return _public_route_response(request, "privacy")


@router.get("/terms")
async def serve_terms(request: Request):
    return _public_route_response(request, "terms")
