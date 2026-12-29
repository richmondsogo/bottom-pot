"""Dynamic 1200x630 Open Graph PNG card renderer for shared Bottom Pot job pages."""

from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from src.core.countries import country_name_for_code
from src.core.models import JobListing, JobSalary

OG_WIDTH = 1200
OG_HEIGHT = 630

_FONTS_DIR = Path(__file__).resolve().parent / "assets" / "fonts"
_REGULAR_FONT_PATH = _FONTS_DIR / "Geist-Regular.ttf"
_SEMIBOLD_FONT_PATH = _FONTS_DIR / "Geist-SemiBold.ttf"

# Palette aligned with Bottom Pot's editorial paper + dark forest mark.
_BG = (250, 250, 249)         # #FAFAF9
_BORDER = (229, 229, 226)     # #E5E5E2
_INK = (12, 13, 12)           # #0C0D0C
_INK_SECONDARY = (55, 65, 81) # #374151
_INK_MUTED = (107, 114, 128)  # #6B7280
_BRAND_GREEN = (19, 46, 34)   # #132E22
_OPEN_BG = (220, 252, 231)    # #DCFCE7
_OPEN_INK = (20, 83, 45)      # #14532D
_OPEN_BORDER = (187, 247, 208)
_NEUTRAL_BG = (243, 244, 246) # #F3F4F6
_NEUTRAL_BORDER = (229, 231, 235)


@lru_cache(maxsize=16)
def _load_font(weight: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = _SEMIBOLD_FONT_PATH if weight == "semibold" else _REGULAR_FONT_PATH
    if path.is_file():
        try:
            return ImageFont.truetype(str(path), size=size)
        except OSError:
            pass
    return ImageFont.load_default()


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont | ImageFont.FreeTypeFont) -> float:
    return float(draw.textlength(text, font=font))


def _truncate_line(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.ImageFont | ImageFont.FreeTypeFont,
    max_width: float,
) -> str:
    clean = " ".join((text or "").split())
    if not clean or _text_width(draw, clean, font) <= max_width:
        return clean
    ellipsis = "..."
    lo, hi = 0, len(clean)
    best = ellipsis
    while lo <= hi:
        mid = (lo + hi) // 2
        candidate = clean[:mid].rstrip(" ,;:-") + ellipsis
        if _text_width(draw, candidate, font) <= max_width:
            best = candidate
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def _wrap_title(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.ImageFont | ImageFont.FreeTypeFont,
    max_width: float,
    max_lines: int = 2,
) -> list[str]:
    words = (text or "").split()
    if not words:
        return ["Open role"]
    lines: list[str] = []
    current = ""
    idx = 0
    while idx < len(words):
        word = words[idx]
        candidate = word if not current else f"{current} {word}"
        if _text_width(draw, candidate, font) <= max_width:
            current = candidate
            idx += 1
            continue
        if not current:
            lines.append(_truncate_line(draw, word, font, max_width))
            idx += 1
        else:
            lines.append(current)
            current = ""
        if len(lines) == max_lines - 1:
            break
    if current and len(lines) < max_lines:
        remainder = " ".join([current] + words[idx:])
        lines.append(_truncate_line(draw, remainder, font, max_width))
    elif idx < len(words) and len(lines) < max_lines:
        lines.append(_truncate_line(draw, " ".join(words[idx:]), font, max_width))
    elif idx < len(words) and lines:
        lines[-1] = _truncate_line(draw, f"{lines[-1]} {' '.join(words[idx:])}", font, max_width)
    return lines[:max_lines]


def _draw_pot_mark(canvas: Image.Image, x: int, y: int, height: int = 34) -> int:
    """Draw the crisp anti-aliased Bottom Pot geometric pot mark (4x supersampled)."""
    scale = 4
    w = int(height * 1.48)
    hi = Image.new("RGBA", (w * scale, height * scale), (0, 0, 0, 0))
    d = ImageDraw.Draw(hi)
    outer_d = height * scale
    stroke = int(outer_d * 0.21)
    d.ellipse((0, 0, outer_d, outer_d), fill=_BRAND_GREEN + (255,))
    inner_pad = stroke
    d.ellipse(
        (inner_pad, inner_pad, outer_d - inner_pad, outer_d - inner_pad),
        fill=_BG + (255,),
    )
    # Horizontal pan handle extending right.
    handle_h = int(outer_d * 0.20)
    hy = (outer_d - handle_h) // 2
    d.rectangle(
        (int(outer_d * 0.88), hy, w * scale, hy + handle_h),
        fill=_BRAND_GREEN + (255,),
    )
    mark = hi.resize((w, height), Image.Resampling.LANCZOS)
    canvas.paste(mark, (x, y), mark)
    return w


def _format_disclosed_salary(job: JobListing) -> str | None:
    sal = job.salary
    if isinstance(sal, JobSalary):
        if sal.minimum is None and sal.maximum is None:
            return None
        cur = (sal.currency or "").upper().strip()
        if not cur:
            return None
        per_map = {"year": "yr", "annual": "yr", "month": "mo", "week": "wk", "day": "day", "hour": "hr"}
        per = per_map.get((sal.period or "year").lower(), "yr")

        def _fmt(v: float) -> str:
            if cur == "NGN" and v >= 1000:
                return f"₦{int(round(v / 1000))}k" if v % 1000 == 0 else f"₦{int(round(v)):,}"
            if cur == "USD" and v >= 10000 and v % 1000 == 0:
                return f"${int(round(v / 1000))}k"
            prefix = {"USD": "$", "GBP": "£", "EUR": "€", "NGN": "₦"}.get(cur, f"{cur} ")
            return f"{prefix}{int(round(v)):,}"

        if sal.minimum is not None and sal.maximum is not None and sal.minimum != sal.maximum:
            return f"{_fmt(float(sal.minimum))}-{_fmt(float(sal.maximum))}/{per}"
        val = sal.minimum if sal.minimum is not None else sal.maximum
        assert val is not None
        return f"{_fmt(float(val))}/{per}"
    return None


def _build_pills(job: JobListing) -> list[tuple[str, bool]]:
    """Return up to 3 concise (label, highlight_green) pills; never include 'Not stated'."""
    pills: list[tuple[str, bool]] = []
    wm = (job.work_model or "").strip().lower()
    wm_label = {"remote": "Remote", "hybrid": "Hybrid", "onsite": "On-site", "in_person": "On-site"}.get(wm)
    if wm_label:
        pills.append((wm_label, False))

    elig = job.eligibility
    scope_label: str | None = None
    is_open = False
    if elig and (elig.classification == "worldwide" or elig.global_remote_explicit):
        scope_label = "Worldwide"
        is_open = True
    elif elig and elig.nigeria_eligible is True:
        scope_label = "Open to Nigeria"
        is_open = True
    elif elig and elig.allowed_country_codes:
        names = [country_name_for_code(c) or c for c in elig.allowed_country_codes[:2]]
        extra = len(elig.allowed_country_codes) - len(names)
        scope_label = ", ".join(names) + (f" +{extra}" if extra > 0 else "")
    elif job.location and job.location.strip().lower() not in ("remote", "anywhere"):
        scope_label = job.location.strip()
        if len(scope_label) > 28:
            scope_label = scope_label[:25].rstrip(" ,;-") + "..."

    if scope_label and scope_label.lower() != (wm_label or "").lower():
        pills.append((scope_label, is_open))

    sal_text = _format_disclosed_salary(job)
    if sal_text:
        pills.append((sal_text, False))
    elif len(pills) < 3 and job.location:
        loc_clean = job.location.strip()
        if (
            loc_clean
            and loc_clean.lower() not in ("remote", "anywhere")
            and all(loc_clean.lower() not in p[0].lower() for p in pills)
        ):
            if len(loc_clean) > 26:
                loc_clean = loc_clean[:23].rstrip(" ,;-") + "..."
            pills.append((loc_clean, False))

    return pills[:3]


def render_job_og_png(job: JobListing, *, site_host: str = "bottom-pot-puce.vercel.app") -> bytes:
    """Render a crisp 1200x630 PNG preview card for a single Bottom Pot job listing."""
    img = Image.new("RGB", (OG_WIDTH, OG_HEIGHT), _BG)
    draw = ImageDraw.Draw(img)

    # Subtle outer frame inset for crisp contrast on white and dark chat feeds.
    draw.rectangle((1, 1, OG_WIDTH - 2, OG_HEIGHT - 2), outline=_BORDER, width=2)

    pad_x = 76
    content_w = OG_WIDTH - pad_x * 2

    # Header row: geometric pot mark + brand wordmark on left, understated label on right.
    f_brand = _load_font("semibold", 26)
    f_tag = _load_font("regular", 19)
    mark_w = _draw_pot_mark(img, pad_x, 66, height=32)
    draw.text((pad_x + mark_w + 14, 67), "Bottom Pot", font=f_brand, fill=_INK)
    tag = "Direct employer listing"
    tag_w = _text_width(draw, tag, f_tag)
    draw.text((OG_WIDTH - pad_x - tag_w, 72), tag, font=f_tag, fill=_INK_MUTED)

    # Main hierarchy: Company -> Title -> Concise soft-square pills.
    f_company = _load_font("semibold", 28)
    company_line = _truncate_line(draw, job.company or "Company", f_company, content_w)
    draw.text((pad_x, 186), company_line, font=f_company, fill=_INK_SECONDARY)

    raw_title = " ".join((job.title or "Open role").split())
    title_size = 54 if len(raw_title) <= 44 else 46
    f_title = _load_font("semibold", title_size)
    title_lines = _wrap_title(draw, raw_title, f_title, content_w, max_lines=2)
    line_step = int(title_size * 1.18)
    y_title = 236
    for idx, line in enumerate(title_lines):
        draw.text((pad_x, y_title + idx * line_step), line, font=f_title, fill=_INK)

    # Soft-square metadata pills (radius=6, max 3 pills, never 'Not stated').
    pills = _build_pills(job)
    f_pill = _load_font("semibold", 21)
    pill_y = y_title + len(title_lines) * line_step + 34
    pill_x = pad_x
    pill_h = 44
    for label, is_green in pills:
        tw = _text_width(draw, label, f_pill)
        pw = int(tw + 32)
        if pill_x + pw > OG_WIDTH - pad_x:
            break
        fill = _OPEN_BG if is_green else _NEUTRAL_BG
        outline = _OPEN_BORDER if is_green else _NEUTRAL_BORDER
        ink = _OPEN_INK if is_green else _INK_SECONDARY
        draw.rounded_rectangle(
            (pill_x, pill_y, pill_x + pw, pill_y + pill_h),
            radius=6,
            fill=fill,
            outline=outline,
            width=1,
        )
        draw.text((pill_x + 16, pill_y + 10), label, font=f_pill, fill=ink)
        pill_x += pw + 12

    # Footer hairline + clean domain & positioning.
    foot_y = OG_HEIGHT - 96
    draw.line((pad_x, foot_y, OG_WIDTH - pad_x, foot_y), fill=_BORDER, width=1)
    f_foot = _load_font("regular", 20)
    host_clean = (site_host or "bottom-pot-puce.vercel.app").strip()
    draw.text((pad_x, foot_y + 28), host_clean, font=f_foot, fill=_INK_MUTED)
    right_copy = "Apply straight at the company"
    rw = _text_width(draw, right_copy, f_foot)
    draw.text((OG_WIDTH - pad_x - rw, foot_y + 28), right_copy, font=f_foot, fill=_INK_MUTED)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
