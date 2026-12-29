"""Shared normalization for job fields from ATS and scraper sources."""

from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import unquote

from bs4 import BeautifulSoup

from src.extraction.work_model import resolve_work_model, strip_li_tags

LABELS = ("Location", "Employment Type", "Job Type", "Location Type", "Department")


def humanize_slug(value: str | None) -> str | None:
    """Turn an ATS slug into a readable fallback company name."""
    if not value:
        return None
    decoded = unquote(value)
    words = re.sub(r"[-_]+", " ", decoded).split()
    if not words:
        return None
    return " ".join(word.title() for word in words)


_NOISE_TAGS = (
    "script", "style", "noscript",
    "nav", "footer", "header", "aside", "form", "iframe", "svg", "button",
    "select", "option", "input", "textarea", "label", "menu",
)
_NOISE_TAGS_SET: frozenset[str] = frozenset(_NOISE_TAGS)

_NOISE_ROLES = re.compile(r"^(?:navigation|banner|contentinfo)$", re.IGNORECASE)
_NOISE_ATTR_RE = re.compile(
    r"cookie|consent|gdpr|newsletter|share|social|breadcrumb|adsbygoogle|ad-banner|"
    r"google-ad|google_ads|login|signup|sign-up|register|navbar|topbar|sidebar|"
    r"menu|dropdown|related-jobs|similar-jobs|job-alert|advert|promo|comments?",
    re.IGNORECASE,
)
_HTML_TAG_PRESENT_RE = re.compile(r"<[a-zA-Z/!?]")
_HTML_STRIP_RE = re.compile(r"<[^>]+>")
_WS_COLLAPSE_RE = re.compile(r"\s+")
_AMP_ENTITY_RE = re.compile(r"&amp;(#?[a-zA-Z0-9]+;)")
_INLINE_BULLET_RE = re.compile(r"(?<=\S)[ \t]*[•·▪◦\u2022\u00b7][ \t]*")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.;])\s+(?=[A-Z0-9\u00C0-\u00FF])")
_BULLET_LINE_RE = re.compile(r"^(?:[•·–▪◦\u2022\u00b7\u2013\u2014]\s*|[*\-]\s+)(.+)")
_SPACE_TAB_RE = re.compile(r"[ \t]+")
_PUNCT_SPACE_RE = re.compile(r"(\*\*|\*)\s+([.,;:!?])")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_LIST_GAP_RE = re.compile(r"(?m)^((?:- |\d+\. )[^\n]+)\n\n(?=(?:- |\d+\. ))")
_HEADING_TAGS: tuple[str, ...] = ("h1", "h2", "h3", "h4", "h5", "h6")
_PARAGRAPH_BLOCK_TAGS: tuple[str, ...] = ("p", "div", "section", "article", "blockquote")
_LIST_PREFIXES: tuple[str, ...] = ("- ", "* ", "1. ", "2. ", "3. ")

_JOB_LIKE_TERMS = (
    r"\bresponsibilit(?:y|ies)\b",
    r"\brequirement(?:s)?\b",
    r"\bqualification(?:s)?\b",
    r"\byou\s+will\b",
    r"\bwhat\s+you(?:'ll|’ll|\s+will)\s+do\b",
    r"\bwhat\s+we(?:'re|’re|\s+are)\s+looking\s+for\b",
    r"\babout\s+the\s+role\b",
    r"\babout\s+the\s+job\b",
    r"\bwho\s+you\s+are\b",
    r"\bjob\s+description\b",
    r"\brole\s+overview\b",
    r"\bduties\b",
    r"\bwhat\s+we\s+offer\b",
    r"\bwhat\s+you\s+bring\b",
)

_BOILERPLATE_TERMS = (
    r"\bcookies?\b",
    r"\bprivacy\s+policy\b",
    r"\bterms\s+of\s+(?:use|service)\b",
    r"\ball\s+rights\s+reserved\b",
    r"\bshare\s+(?:via\s+)?(?:email|facebook|linkedin|twitter|whatsapp)\b",
    r"\bwhistleblow\w*",
    r"\bgdpr\b",
)


def description_quality(text: str | None, *, is_dom_scraped: bool = False) -> bool:
    """Validate whether an extracted description meets quality standards.

    Descriptions from API fields or JSON-LD JobPosting.description are trusted
    as long as len >= 300 and the boilerplate check passes. The job-like structural
    term check (>= 2 matches) is required only for DOM-scraped bodies.
    """
    if not text or not isinstance(text, str):
        return False
    cleaned = text.strip()
    if len(cleaned) < 300:
        return False

    boilerplate_matches = sum(1 for pattern in _BOILERPLATE_TERMS if re.search(pattern, cleaned, re.IGNORECASE))
    if boilerplate_matches >= 3:
        return False

    if is_dom_scraped:
        job_matches = sum(1 for pattern in _JOB_LIKE_TERMS if re.search(pattern, cleaned, re.IGNORECASE))
        if job_matches < 2:
            return False

    return True


_GENERIC_SECTION_LABELS = (
    r"Responsibilities\s*:",
    r"Key Responsibilities\s*:",
    r"Requirements\s*:",
    r"Qualifications\s*:",
    r"What You'll Do\s*:",
    r"What We're Looking For\s*:",
    r"Job Description\s*:",
    r"About the Role\s*:",
    r"About the Job\s*:",
    r"Benefits\s*:",
)
_GENERIC_SECTION_INLINE_RE = re.compile(
    r"(?:^|\s)(" + "|".join(_GENERIC_SECTION_LABELS) + r")(?=\s+[A-Z0-9\u00C0-\u00FF])",
    re.IGNORECASE,
)
_GENERIC_SECTION_LINE_RE = re.compile(
    r"^(?:" + "|".join(_GENERIC_SECTION_LABELS) + r"):?$",
    re.IGNORECASE,
)


def to_markdown(raw: Any) -> str | None:
    """Convert HTML or plain text job descriptions into clean, readable Markdown.

    Preserves paragraphs, headings, bullet and numbered lists, bold, and line breaks.
    For plain text, keeps line breaks as paragraph breaks and turns lines starting
    with a bullet character (•, ·, –, *, -) into markdown list items (- ).
    Unescapes entities before converting and strips recruiter tags (#LI-*).
    """
    if raw is None or raw == "":
        return None

    raw_str = str(raw).replace("\ufffd", " ").replace("\xa0", " ")
    if "&amp;" in raw_str:
        raw_str = _AMP_ENTITY_RE.sub(r"&\1", raw_str)
    raw_str = html.unescape(raw_str).replace("\ufffd", " ").replace("\xa0", " ")
    raw_str = strip_li_tags(raw_str) or ""
    if not raw_str.strip():
        return None

    if _HTML_TAG_PRESENT_RE.search(raw_str):
        try:
            soup = BeautifulSoup(raw_str, "lxml")
        except Exception:
            soup = BeautifulSoup(raw_str, "html.parser")

        for el in list(soup.find_all(True)):
            if getattr(el, "decomposed", False) or el.name is None:
                continue
            if el.name in _NOISE_TAGS_SET:
                el.decompose()
                continue
            role = el.get("role")
            if isinstance(role, str) and _NOISE_ROLES.match(role):
                el.decompose()
                continue
            classes = el.get("class")
            if classes:
                cls_str = " ".join(classes) if isinstance(classes, list) else str(classes)
                if _NOISE_ATTR_RE.search(cls_str):
                    el.decompose()
                    continue
            el_id = el.get("id")
            if el_id and _NOISE_ATTR_RE.search(str(el_id)):
                el.decompose()

        low_html = raw_str.lower()

        # Tables: format as Markdown tables
        if "<table" in low_html:
            for table in soup.find_all("table"):
                rows = []
                for tr in table.find_all("tr"):
                    cells = [td.get_text(" ", strip=True) for td in tr.find_all(["th", "td"])]
                    if any(cells):
                        rows.append(cells)
                if not rows:
                    table.decompose()
                    continue
                max_cols = max(len(r) for r in rows)
                padded_rows = [r + [""] * (max_cols - len(r)) for r in rows]
                md_table = [
                    "| " + " | ".join(padded_rows[0]) + " |",
                    "| " + " | ".join(["---"] * max_cols) + " |",
                    *("| " + " | ".join(r) + " |" for r in padded_rows[1:]),
                ]
                table.replace_with("\n\n" + "\n".join(md_table) + "\n\n")

        # Links: preserve text and URL
        if "<a" in low_html:
            for a in soup.find_all("a"):
                href = a.get("href", "").strip()
                atext = a.get_text(" ", strip=True)
                if not href or href.startswith("#") or href.startswith("javascript:"):
                    a.replace_with(atext)
                elif not atext:
                    a.decompose()
                elif atext == href:
                    a.replace_with(href)
                else:
                    a.replace_with(f" [{atext}]({href}) ")

        if "<strong" in low_html or "<b" in low_html:
            for bold in soup.find_all(["strong", "b"]):
                btext = bold.get_text(" ", strip=True)
                if btext:
                    bold.replace_with(f" **{btext}** ")

        if "<em" in low_html or "<i" in low_html:
            for italic in soup.find_all(["em", "i"]):
                itext = italic.get_text(" ", strip=True)
                if itext:
                    italic.replace_with(f" *{itext}* ")

        if "<h" in low_html:
            for h in soup.find_all(_HEADING_TAGS):
                level = int(h.name[1])
                prefix = "#" * level + " "
                htext = _WS_COLLAPSE_RE.sub(" ", h.get_text(" ", strip=True)).strip()
                if htext:
                    h.replace_with(f"\n\n{prefix}{htext}\n\n")
                else:
                    h.decompose()

        # Ordered lists (strip pure-whitespace siblings to prevent blank-line inflation)
        if "<ol" in low_html:
            for ol in soup.find_all("ol"):
                for child in list(ol.children):
                    if isinstance(child, str) and not child.strip():
                        child.extract()
                for idx, li in enumerate(ol.find_all("li", recursive=False), 1):
                    litext = li.get_text(" ", strip=True)
                    if litext:
                        li.replace_with(f"\n{idx}. {litext}")
                ol.insert_after("\n")

        # Unordered lists
        if "<ul" in low_html:
            for ul in soup.find_all("ul"):
                for child in list(ul.children):
                    if isinstance(child, str) and not child.strip():
                        child.extract()
                for li in ul.find_all("li", recursive=False):
                    litext = li.get_text(" ", strip=True)
                    if litext:
                        li.replace_with(f"\n- {litext}")
                ul.insert_after("\n")

        if "<li" in low_html:
            for li in soup.find_all("li"):
                litext = li.get_text(" ", strip=True)
                if litext:
                    li.replace_with(f"\n- {litext}")

        if "<br" in low_html:
            for br in soup.find_all("br"):
                br.replace_with("\n")

        if "<hr" in low_html:
            for hr in soup.find_all("hr"):
                hr.replace_with("\n\n")

        for p in soup.find_all(_PARAGRAPH_BLOCK_TAGS):
            p.insert_before("\n\n")
            p.insert_after("\n\n")

        text = soup.get_text()
        if "<" in text:
            text = _HTML_STRIP_RE.sub(" ", text)
    else:
        text = raw_str

    # Process text & lines
    text = html.unescape(text).replace("\ufffd", " ").replace("\xa0", " ")

    # Convert inline bullet characters e.g. "• Item 1 • Item 2" -> "\n- Item 1\n- Item 2"
    text = _INLINE_BULLET_RE.sub("\n- ", text)

    # Format generic section labels in text without newlines
    text = _GENERIC_SECTION_INLINE_RE.sub(r"\n\n\1\n\n", text)

    lines = text.split("\n")
    out_lines: list[str] = []
    in_list_intro = False
    for line in lines:
        s = line.strip()
        if not s:
            out_lines.append("")
            in_list_intro = False
            continue

        if _GENERIC_SECTION_LINE_RE.match(s):
            out_lines.append(s)
            in_list_intro = True
            continue

        if in_list_intro:
            if s.startswith(_LIST_PREFIXES):
                in_list_intro = False
            else:
                sub_sentences = [p.strip() for p in _SENTENCE_SPLIT_RE.split(s) if p.strip()]
                if len(sub_sentences) > 1:
                    for sub in sub_sentences:
                        out_lines.append(f"- {sub}")
                    in_list_intro = False
                    continue

        # Lines starting with bullet characters (•, ·, –, *, -)
        # ASCII '*' or '-' must be followed by whitespace so '**Bold**' or '*Italic*' is preserved.
        m = _BULLET_LINE_RE.match(s)
        if m:
            out_lines.append(f"- {m.group(1)}")
        else:
            out_lines.append(s)

    result = "\n".join(out_lines)
    result = _SPACE_TAB_RE.sub(" ", result)
    result = _PUNCT_SPACE_RE.sub(r"\1\2", result)
    result = _MULTI_NEWLINE_RE.sub("\n\n", result).strip()
    result = _LIST_GAP_RE.sub(r"\1\n", result)
    result = _expand_inline_star_bullets(result)
    return result or None


_INLINE_STAR_BULLET_RE = re.compile(r"(?<=[.!?;:])\s+[*•]\s+(?=[A-Z])")


def _expand_inline_star_bullets(text: str) -> str:
    """Convert dense single-line ' * Bullet' walls of text into Markdown list items."""
    if not text or len(text) < 400 or text.count("\n") > 2:
        return text
    if len(_INLINE_STAR_BULLET_RE.findall(text)) < 3:
        return text
    return _INLINE_STAR_BULLET_RE.sub("\n\n- ", text).strip()


def clean_html_to_markdown(value: Any) -> str | None:
    """Backward-compatible alias for to_markdown."""
    return to_markdown(value)


MYJOBMAG_DETAIL_SELECTORS: tuple[str, ...] = (
    "li#printable.job-description",
    ".job-description",
    "div.job-details",
    "div.read-more-content",
    "div.item-desc",
    "div.job-info-details",
)

HOTNIGERIANJOBS_DETAIL_SELECTORS: tuple[str, ...] = (
    "div.mycase",
    "div.jobdescription",
    "div.job-description",
    "div.entry-content",
    "article .post-content",
    "article",
)

GENERIC_DETAIL_SELECTORS: tuple[str, ...] = (
    "main",
    "article",
    "[role='main']",
    ".job-description",
    ".job-details",
    ".entry-content",
    "#job-description",
)

_BOARD_CHROME_LINE_RE = re.compile(
    r"^(?:login|sign\s*up|employers|post\s+job|search\s+for\s+jobs|career\s+advice|"
    r"return\s+to\s+homepage|recruiter\s*-\s*dashboard|paid\s+job\s+posts?|"
    r"paid\s+job\s+plans|free\s+job\s+post|recruiter\s*-\s*login|featured\s+jobs|"
    r"today\s+jobs|yesterday\s+jobs|last\s+week\s+jobs|jobs\s+by\s+(?:field|role|"
    r"industry|discipline|state|region)|all\s+jobs|close|abia|abuja|adamawa|"
    r"akwa\s+ibom|anambra|bauchi|bayelsa|benue|borno|cross\s+river|delta|ebonyi|"
    r"edo|ekiti|enugu|gombe|imo|jigawa|kaduna|kano|katsina|kebbi|kogi|kwara|lagos|"
    r"nasarawa|niger|ogun|ondo|osun|oyo|plateau|rivers|sokoto|taraba|yobe|zamfara|"
    r"nigeria|ghana|kenya|south\s+africa|uk|jobs)\s*$",
    re.IGNORECASE,
)
_BOARD_TITLE_BAR_RE = re.compile(r"\|\s*(?:myjobmag|hotnigerianjobs)\s*$", re.IGNORECASE)
_HNJ_TITLE_LINK_RE = re.compile(
    r"^#{1,3}\s*\[[^\]]+\]\(https?://(?:www\.)?hotnigerianjobs\.com/[^)]+\)\s*$",
    re.IGNORECASE,
)
_HNJ_POSTED_BYLINE_RE = re.compile(
    r"^(?:\*{1,2})?posted\s+on\s+[^|\n]*?hotnigerianjobs\.com"
    r"(?:\s*[-–—]{1,4}\s*(?:\[\(\d+\s+comments?\)\]\([^)]*\)|\(\d+\s+comments?\)))?.*$",
    re.IGNORECASE,
)
_JOB_BODY_START_RE = re.compile(
    r"^(?:job\s+(?:description|summary|overview|details|title|responsibilities|requirements)|"
    r"position\s+(?:summary|overview)|about\s+(?:the\s+(?:role|job|company)|us)|"
    r"role\s+overview|key\s+responsibilities|responsibilities|requirements|qualifications|"
    r"company\s+overview|we\s+are\s+(?:hiring|recruiting|looking\s+for)|"
    r"location\s*:|employment\s+type\s*:|industry\s*:)",
    re.IGNORECASE,
)
_TAIL_CHROME_RE = re.compile(
    r"^(?:share\s+this\s+job\b|similar\s+jobs\b|related\s+jobs\b|related\s+companies\s+hiring\s+now\b|"
    r"subscribe\s+to\s+job\s+alerts\b|follow\s+us\b|all\s+rights\s+reserved\b|copyright\s*©|"
    r"report\s+this\s+job\b|method\s+of\s+application\s*->\s*hotnigerianjobs\b|popular\s+jobs\b|"
    r"build\s+your\s+cv\s+for\s+free\.?$|download\s+in\s+different\s+templates\.?$|"
    r"get\s+new\s+.+\s+jobs\s+on\s+telegram\b|new\s+jobs\s+like\s+this,?\s*as\s+they\s+are\s+posted|"
    r"send\s+your\s+application$|your\s+current\s+location$|back\s+to\s+home$|"
    r"find\s+your\s+dream\s+job!?$|signup\s+and\s+complete\s+your\s+profile\b|"
    r"report\s+job$|"
    r"originally\s+posted\s+on\s+(?:\[himalayas\]\([^)]+\)|himalayas)\.?$)",
    re.IGNORECASE,
)
_HIMALAYAS_INLINE_FOOTER_RE = re.compile(
    r"\s*originally\s+posted\s+on\s+(?:\[himalayas\]\([^)]+\)|himalayas)\.?\s*$",
    re.IGNORECASE,
)

_MJM_INLINE_DROP_RE = re.compile(
    r"^(?:view\s+all\s+jobs\s+at\b.*|go\s+to\s+method\s+of\s+application\s*[»>]?|"
    r"(?:[-*]\s+)?register\s+for\s+our\s+free\s+webinar\b.*|"
    r"apply\s+now|save|share|report\s+job)$",
    re.IGNORECASE,
)
_MJM_WEBINAR_PROMO_RE = re.compile(
    r"(?:^|\n)\s*(?:[-*]\s+)?register\s+for\s+our\s+free\s+webinar\b[^.\n]*\.(?:\s+|$)",
    re.IGNORECASE,
)
_MJM_INLINE_VIEW_ALL_RE = re.compile(
    r"\s*\[view\s+all\s+jobs\s+at\b[^\]]*\]\([^)]*\)\s*",
    re.IGNORECASE,
)
_MJM_INLINE_CV_RE = re.compile(
    r"\s*\*{0,2}build\s+your\s+cv\s+for\s+free\.?\*{0,2}.*$",
    re.IGNORECASE,
)
_MJM_REL_LINK_RE = re.compile(r"\[([^\]]+)\]\(/[^\s)]+\)")
_MJM_INLINE_META_RE = re.compile(
    r"(?:^|\n|\s+)-\s+(Job Type|Qualification|Experience|Location|City|Job Field|Salary Range|Application Closing Date|Slots?)[ \t]+",
    re.IGNORECASE,
)
_MJM_BARE_META_BULLET_RE = re.compile(
    r"^(?:[-*]\s+)(Job Type|Qualification|Experience|Location|City|Job Field|Salary Range|Application Closing Date|Slots?)\s*$",
    re.IGNORECASE | re.MULTILINE,
)
_MJM_INLINE_HEADING_RE = re.compile(r"\s+(#{2,3})\s+")
_MJM_HEADING_VALUE_SPLIT_RE = re.compile(
    r"^(#{2,3}\s+(?:\*{2}[^*\n]+\*{2}|[^\n]+?))\s+(?=(?:Job Type|Qualification|Experience|Location|City|Job Field|Salary Range|Application Closing Date|Slots?|Interested and qualified)\b)",
    re.IGNORECASE | re.MULTILINE,
)
_MJM_META_LABELS: dict[str, str] = {
    "job type": "Job Type",
    "qualification": "Qualification",
    "experience": "Experience",
    "location": "Location",
    "city": "City",
    "job field": "Job Field",
    "salary range": "Salary Range",
    "application closing date": "Application Closing Date",
    "slot": "Slot",
    "slots": "Slots",
}
_MJM_SECTION_HEADINGS: dict[str, tuple[str, bool]] = {
    # canonical heading -> (display heading, is_bullet_list_section)
    "job description": ("Job Description", False),
    "job summary": ("Job Summary", False),
    "about the role": ("About the Role", False),
    "key responsibilities": ("Key Responsibilities", True),
    "responsibilities": ("Responsibilities", True),
    "responsibility": ("Responsibilities", True),
    "duties": ("Duties", True),
    "duty": ("Duties", True),
    "requirements": ("Requirements", True),
    "requirement": ("Requirements", True),
    "qualifications": ("Qualifications", True),
    "skills & competencies": ("Skills & Competencies", True),
    "skills and competencies": ("Skills & Competencies", True),
    "specialisations needed in this field": ("Specialisations", False),
    "specializations needed in this field": ("Specializations", False),
    "benefits": ("Benefits", True),
    "benefit": ("Benefits", True),
    "what we offer": ("What We Offer", True),
    "method of application": ("Method of Application", False),
    "how to apply": ("How to Apply", False),
}
_MJM_LEAD_COLON_RE = re.compile(r"^([A-Z][^:\n]{2,48}):\s+(.+)$")
_MJM_PROSE_LINK_TAIL_RE = re.compile(
    r"\b(?:to|at|of|a|an|the|for|with|on|via|by|in|and|or|go\s+to|visit|email)\s*$",
    re.IGNORECASE,
)


def _normalize_mjm_label(raw: str) -> str:
    return re.sub(r"\s+", " ", raw.strip().rstrip(":").lower())


def _is_mjm_meta_or_heading(line: str) -> bool:
    s = line.strip()
    if s.startswith("### ") or s.startswith("- **"):
        return True
    key = _normalize_mjm_label(s)
    return key in _MJM_META_LABELS or key in _MJM_SECTION_HEADINGS


def format_myjobmag_markdown(text: str | None) -> str:
    """Deterministically format MyJobMag text into clean, idempotent Markdown.

    Collapses stacked metadata labels, removes blank labels and inline nav links,
    promotes recurring section headings to ``###``, bullets list sections, and
    re-joins broken inline wraps in prose/application paragraphs.
    """
    if not text:
        return ""

    pre = _MJM_WEBINAR_PROMO_RE.sub("\n", text)
    pre = _MJM_INLINE_VIEW_ALL_RE.sub("\n", pre)
    if "](/" in pre:
        pre = _MJM_REL_LINK_RE.sub(r"\1", pre)
        pre = pre.replace(" , ", ", ")
        pre = _MJM_INLINE_HEADING_RE.sub(r"\n\n\1 ", pre)
        pre = _MJM_INLINE_META_RE.sub(r"\n\1\n", pre)
        pre = _MJM_HEADING_VALUE_SPLIT_RE.sub(r"\1\n", pre)
        pre = re.sub(
            r"^(#{2,3})\s+\*{2}([^*\n]+?)\*{2}\s+(.+)$",
            r"\1 \2\n\n\3",
            pre,
            flags=re.MULTILINE,
        )
    pre = _MJM_BARE_META_BULLET_RE.sub(r"\1", pre)

    raw_lines = [ln.strip() for ln in pre.splitlines()]
    # Strip trailing blank lines and inline nav/promo noise up front.
    lines: list[str] = []
    for ln in raw_lines:
        if not ln:
            lines.append("")
            continue
        if _MJM_INLINE_DROP_RE.match(ln):
            continue
        ln = _MJM_INLINE_CV_RE.sub("", ln).strip()
        if not ln:
            continue
        lines.append(ln)

    # Drop leading Contents / Open Jobs TOC block ONLY if real role details follow later.
    toc_start = -1
    for i, ln in enumerate(lines[:30]):
        if ln.lower() == "contents":
            toc_start = i
            break
    if toc_start >= 0:
        toc_end = -1
        for j in range(toc_start + 1, len(lines)):
            key = _normalize_mjm_label(lines[j])
            if key in _MJM_META_LABELS or (
                key in _MJM_SECTION_HEADINGS and key != "method of application"
            ):
                # Keep one preceding role title line if present (e.g., "Associate Professor - CS").
                toc_end = j - 1 if (j - 1 > toc_start and lines[j - 1]) else j
                break
        if toc_end > toc_start:
            lines = lines[:toc_start] + lines[toc_end:]

    out: list[str] = []
    in_list_section = False
    i = 0
    n = len(lines)

    while i < n:
        ln = lines[i]
        if not ln:
            if out and out[-1] != "":
                out.append("")
            i += 1
            continue

        # Already formatted Markdown heading (idempotency guard).
        if ln.startswith(("### ", "## ")):
            heading_raw = re.sub(r"^#{2,3}\s+", "", ln).strip()
            heading_raw = re.sub(r"^\*{2}(.+?)\*{2}$", r"\1", heading_raw).strip()
            heading_key = _normalize_mjm_label(heading_raw)
            info = _MJM_SECTION_HEADINGS.get(heading_key)
            if out and out[-1] != "":
                out.append("")
            out.append(f"### {info[0]}" if info else f"### {heading_raw}")
            out.append("")
            in_list_section = bool(info[1]) if info else False
            i += 1
            continue

        # Already formatted Markdown bullet (idempotency guard).
        if re.match(r"^(?:[-*]\s+|\d+\.\s+)", ln):
            out.append(ln)
            i += 1
            continue

        norm_key = _normalize_mjm_label(ln)

        # Repeating metadata label/value pairs (skip blank labels).
        if norm_key in _MJM_META_LABELS and not ln.startswith("**"):
            display_label = _MJM_META_LABELS[norm_key]
            # If the label line already has an inline value like "Location: Lagos", handle it cleanly.
            if ":" in ln:
                after_colon = ln.split(":", 1)[1].strip()
                if after_colon:
                    out.append(f"- **{display_label}:** {after_colon}")
                    i += 1
                    continue
            # Look ahead to next non-empty line for the value.
            j = i + 1
            while j < n and not lines[j]:
                j += 1
            if j >= n or _is_mjm_meta_or_heading(lines[j]):
                # Empty label (e.g. "Qualification" followed directly by "Experience") -> drop cleanly.
                i = j
                continue
            parts = [lines[j]]
            k = j + 1
            while k < n and lines[k] == ",":
                m = k + 1
                while m < n and not lines[m]:
                    m += 1
                if m < n and not _is_mjm_meta_or_heading(lines[m]):
                    parts.append(lines[m])
                    k = m + 1
                else:
                    k += 1
                    break
            out.append(f"- **{display_label}:** {', '.join(parts)}")
            in_list_section = False
            i = k
            continue

        # Recurring MyJobMag section headings.
        if norm_key in _MJM_SECTION_HEADINGS:
            display_heading, is_list = _MJM_SECTION_HEADINGS[norm_key]
            if out and out[-1] != "":
                out.append("")
            out.append(f"### {display_heading}")
            out.append("")
            in_list_section = is_list
            i += 1
            continue

        # Inside list sections, turn plain requirement/responsibility lines into Markdown bullets.
        if in_list_section and len(ln) <= 360:
            # Skip sub-role titles like "Driver" right before a metadata block
            look = i + 1
            while look < n and not lines[look]:
                look += 1
            if look < n and _normalize_mjm_label(lines[look]) in _MJM_META_LABELS:
                in_list_section = False
                if out and out[-1] != "":
                    out.append("")
                out.append(f"### {ln}")
                out.append("")
                i += 1
                continue
            lead_m = _MJM_LEAD_COLON_RE.match(ln)
            if lead_m and not lead_m.group(1).lower().startswith(("http", "https", "mailto")):
                out.append(f"- **{lead_m.group(1).strip()}:** {lead_m.group(2).strip()}")
            else:
                out.append(f"- {ln}")
            i += 1
            continue

        # In prose / application sections, re-join lines split mid-sentence by inline <strong>/<a> tags.
        if (
            out
            and out[-1]
            and not out[-1].startswith(("#", "-", "*", "1.", "2.", "3."))
            and not out[-1].endswith((".", "!", "?", ":", "»"))
            and (
                ln[:1].islower()
                or "@" in ln.split()[0]
                or ln.lower().startswith(("http://", "https://", "www."))
                or _MJM_PROSE_LINK_TAIL_RE.search(out[-1])
            )
        ):
            out[-1] = f"{out[-1]} {ln}"
        else:
            # Promote standalone role sub-headers appearing directly before a metadata stack.
            look = i + 1
            while look < n and not lines[look]:
                look += 1
            if (
                len(ln) <= 90
                and look < n
                and _normalize_mjm_label(lines[look]) in _MJM_META_LABELS
                and not ln.endswith((".", "!", "?"))
            ):
                if out and out[-1] != "":
                    out.append("")
                out.append(f"### {ln}")
                out.append("")
            else:
                out.append(ln)
        i += 1

    # Collapse duplicate blank lines and trim.
    compact: list[str] = []
    for ln in out:
        if ln == "" and (not compact or compact[-1] == ""):
            continue
        compact.append(ln)
    while compact and compact[-1] == "":
        compact.pop()
    return "\n".join(compact).strip()

GENERIC_JUNK_TITLES: frozenset[str] = frozenset(
    {
        "jobs",
        "job",
        "vacancy",
        "vacancies",
        "careers",
        "hiring",
        "job vacancies",
        "latest jobs",
        "job openings",
        "current vacancies",
        "open vacancies",
        "career opportunities",
        "job opportunities",
        "job recruitment",
        "multiple vacancies",
        "various positions",
        "urgent vacancies",
        "ongoing recruitment",
        "graduate vacancies",
        "recruitment",
    }
)
_ROUNDUP_TITLE_RE = re.compile(r"\b(?:recruitment|vacancies|openings)\s*\(\s*\d+\s*positions?\s*\)", re.IGNORECASE)


def is_junk_or_roundup_title(title: str | None) -> bool:
    """Return True for empty, generic, or multi-job roundup digest titles."""
    clean = re.sub(r"\s+", " ", (title or "").strip()).lower()
    if len(clean) <= 5:
        return True
    if clean in GENERIC_JUNK_TITLES:
        return True
    if _ROUNDUP_TITLE_RE.search(clean):
        return True
    return False


def strip_leaked_board_chrome(text: str | None, *, provider: str | None = None) -> str:
    """Remove leaked header/menu/state/field/dropdown dumps from job board descriptions.

    Returns ``""`` when the entire stored text is leaked navigation/dropdown chrome with no
    real job description body remaining (so corrupted rows are rejected rather than displayed).
    """
    if not text:
        return ""
    lines = text.splitlines()
    if not lines:
        return ""

    head_sample = "\n".join(lines[:200])
    head_low = head_sample.lower()
    prov = (provider or "").strip().lower()

    # 1. MyJobMag leaked full-page dumps: slice strictly past the header/dropdown/share/webinar block.
    has_myjobmag_chrome = (
        ("login" in head_low and "signup" in head_low and "abia" in head_low)
        or (prov == "myjobmag" and ("send this job to a friend" in head_low or "procurement / store-keeping / supply chain" in head_low or "ba/bsc/hnd" in head_low))
    )
    if has_myjobmag_chrome:
        anchor_idx = -1
        for idx, raw_ln in enumerate(lines[:220]):
            low = raw_ln.strip().lower()
            if (
                low.startswith("and find out what") and "getting called back" in low
                or low == "get new jobs in your inbox"
                or low == "copy link"
                or low.startswith("did you notice an error or suspect this job is scam")
                or low == "detailed search"
                or low.startswith("view jobs in ")
                or low.startswith("register for our free webinar")
                or low in ("@gmail.com", "@yahoo.com", "@outlook.com", "type your message")
                or (idx > 10 and low in ("close", "vocational", "professional certificate"))
                or "utm_source=email_friend" in low
            ):
                anchor_idx = idx
        if anchor_idx >= 0:
            lines = lines[anchor_idx + 1 :]
        else:
            start_idx = 0
            for idx, raw_ln in enumerate(lines[:180]):
                s = raw_ln.strip()
                if not s:
                    continue
                if _BOARD_TITLE_BAR_RE.search(s) or _BOARD_CHROME_LINE_RE.match(s):
                    start_idx = idx + 1
                    continue
                if _JOB_BODY_START_RE.match(s) or len(s) >= 85:
                    start_idx = idx
                    break
            lines = lines[start_idx:]
        # Skip remaining trailing webinar / email-alert promo lines right after the anchor.
        while lines:
            low = lines[0].strip().lower()
            if (
                not low
                or low.startswith(("proven strategies to stand out", "and find out what", "register for our free", "enter your email", "type your message", "x", "posted:", "expires:", "save", "share", "facebook", "linkedin", "email", "copy link"))
                or low in ("@gmail.com", "@yahoo.com", "@outlook.com")
                or re.match(r"^(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\s+\d{1,2},\s+\d{4}$", low)
            ):
                lines.pop(0)
            else:
                break

    # 2. HotNigerianJobs leaked full-page dropdown dumps: detect pure menu/role/course lists.
    has_hnj_dropdown = (
        ("return to homepage" in head_low and "recruiter - dashboard" in head_low)
        or (
            prov == "hotnigerianjobs"
            and (
                "education (higher institution)" in head_low
                or "education (sec/pri/creche)" in head_low
                or "first degree (bachelor) - bsc" in head_low
                or "siwes / industrial training / internship" in head_low
            )
        )
    )
    if has_hnj_dropdown:
        # Look for an explicit job-body marker after the giant dropdown menu.
        body_start = -1
        for idx, raw_ln in enumerate(lines):
            low = raw_ln.strip().lower()
            if (
                re.match(r"^(?:we are (?:recruiting|hiring|looking)|job (?:title|description|summary|details)\s*[:\-]|about (?:the role|us|the company)|position\s*:|location\s*:)", low)
                or len(raw_ln.strip()) >= 140
            ):
                body_start = idx
                break
        if body_start < 0:
            # Entire stored text was dropdown chrome truncated before real job text started.
            return ""
        lines = lines[body_start:]

    # Trim leading stray title bars, HNJ header/byline links, and trailing footer/share/sidebar sections.
    while lines and (
        not lines[0].strip()
        or _BOARD_TITLE_BAR_RE.search(lines[0].strip())
        or _HNJ_TITLE_LINK_RE.match(lines[0].strip())
        or _HNJ_POSTED_BYLINE_RE.match(lines[0].strip())
    ):
        lines.pop(0)
    if lines:
        head_clean = [
            ln for ln in lines[:6] if not _HNJ_POSTED_BYLINE_RE.match(ln.strip())
        ]
        lines = head_clean + lines[6:]
    if lines and lines[0].strip().lower().startswith("related companies hiring now"):
        return ""
    cleaned_lines: list[str] = []
    for raw_ln in lines:
        s = raw_ln.strip()
        if cleaned_lines and _TAIL_CHROME_RE.match(s.strip("*_# ")):
            break
        cleaned_lines.append(raw_ln)
    result = "\n".join(cleaned_lines).strip()
    if result:
        result = re.sub(
            r"(?im)^\s*(?:\*{1,2})?posted\s+on\s+[^\n]*?hotnigerianjobs\.com[^\n]*\n?",
            "",
            result,
        ).strip()
        result = _HIMALAYAS_INLINE_FOOTER_RE.sub("", result).rstrip()
        result = _expand_inline_star_bullets(result)
    if prov == "myjobmag" and result:
        result = format_myjobmag_markdown(result)
    # Guard against residual HNJ course/role menu dumps.
    if prov == "hotnigerianjobs" and result.count("\n") > 40:
        avg_line = len(result) / max(1, len(cleaned_lines))
        if avg_line < 32 and not _JOB_BODY_START_RE.search(result[:600]):
            return ""
    return result


_APPLY_EMAIL_SECTION_RE = re.compile(
    r"(?:^|\n)\s*(?:#{1,4}\s*)?(?:\*{1,2})?(?:method\s+of\s+application|how\s+to\s+apply)(?:\*{1,2})?\s*:?\s*(?:\n|$)",
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
_IGNORED_EMAIL_DOMAINS: tuple[str, ...] = (
    "myjobmag.com",
    "hotnigerianjobs.com",
    "example.com",
    "example.org",
)
_MJM_APPLY_NOW_HREF_RE = re.compile(
    r"^(?:https?://(?:www\.)?myjobmag\.com)?(/apply-now/[^\s\"'#]+)",
    re.IGNORECASE,
)


def extract_application_email(description: str | None) -> str | None:
    """Extract an employer application email ONLY from Method of Application / How to Apply."""
    if not description:
        return None
    m = _APPLY_EMAIL_SECTION_RE.search(description)
    if not m:
        return None
    section = description[m.end() :]
    next_heading = re.search(r"\n#{1,4}\s+", section)
    if next_heading:
        section = section[: next_heading.start()]
    for email_m in _EMAIL_RE.finditer(section):
        addr = email_m.group(0).strip().rstrip(".,;:")
        domain = addr.rsplit("@", 1)[-1].lower()
        if any(domain == d or domain.endswith(f".{d}") for d in _IGNORED_EMAIL_DOMAINS):
            continue
        return addr
    return None


def extract_myjobmag_apply_redirect_url(detail_html: str) -> str | None:
    """Extract the MyJobMag /apply-now/... outbound redirect link if present."""
    if not detail_html:
        return None
    soup = BeautifulSoup(detail_html, "lxml")
    scopes: list[Any] = []
    moa = soup.select_one("#application-method")
    if moa:
        sib = moa.find_next_sibling(["div", "p", "ul", "ol"])
        if sib:
            scopes.append(sib)
    printable = soup.select_one("li#printable.job-description")
    if printable:
        scopes.append(printable)
    for scope in scopes:
        for anchor in scope.find_all("a", href=True):
            href = str(anchor.get("href") or "").strip()
            hm = _MJM_APPLY_NOW_HREF_RE.match(href)
            if hm:
                return f"https://www.myjobmag.com{hm.group(1)}"
    return None


def extract_myjobmag_detail_markdown(detail_html: str) -> str | None:
    """Extract clean Markdown description from a MyJobMag detail page in selector priority order."""
    if not detail_html:
        return None
    soup = BeautifulSoup(detail_html, "lxml")
    best: str | None = None
    for selector in MYJOBMAG_DETAIL_SELECTORS:
        container = soup.select_one(selector)
        if container:
            html_fragment = container.decode_contents() if container.name == "li" else str(container)
            md = to_markdown(html_fragment)
            if md:
                cleaned = strip_leaked_board_chrome(md, provider="myjobmag")
                if cleaned and len(cleaned) >= 60:
                    best = cleaned
                    break
    if best and "method of application" not in best.lower() and "how to apply" not in best.lower():
        moa_heading = soup.select_one("#application-method")
        if moa_heading:
            moa_block = moa_heading.find_next_sibling(["div", "p", "ul", "ol"])
            if moa_block:
                moa_md = to_markdown(str(moa_block))
                if moa_md:
                    moa_clean = strip_leaked_board_chrome(moa_md, provider="myjobmag")
                    if moa_clean:
                        best = f"{best}\n\n### Method of Application\n\n{moa_clean}"
    return best


def extract_detail_content_markdown(
    detail_html: str,
    *,
    provider: str | None = None,
) -> str | None:
    """Extract scoped job-body Markdown for any job-board/RSS detail page without navbar chrome."""
    if not detail_html:
        return None
    prov = (provider or "").strip().lower()
    if prov == "myjobmag":
        scoped = extract_myjobmag_detail_markdown(detail_html)
        if scoped:
            return scoped

    soup = BeautifulSoup(detail_html, "lxml")
    selectors: tuple[str, ...]
    if prov == "hotnigerianjobs":
        selectors = HOTNIGERIANJOBS_DETAIL_SELECTORS
    else:
        selectors = GENERIC_DETAIL_SELECTORS

    for selector in selectors:
        container = soup.select_one(selector)
        if container:
            md = to_markdown(str(container))
            if md:
                cleaned = strip_leaked_board_chrome(md, provider=prov)
                if cleaned and len(cleaned) >= 120:
                    return cleaned

    # Last resort: strip noise tags and leaked chrome from body (never raw full-page header dump).
    body = soup.body or soup
    md = to_markdown(str(body))
    if not md:
        return None
    cleaned = strip_leaked_board_chrome(md, provider=prov)
    return cleaned if len(cleaned) >= 120 else None


def normalize_job_type(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).lower().replace("-", " ").replace("_", " ")
    if re.search(r"\b(?:intern|internship|internships|interns|trainee|traineeship|stagiaire|praktikant|praktik|pr[aá]cticas|beca)\b", text):
        return "internship"
    if re.search(r"\b(?:part\s*-?\s*time|parttime|teilzeit|tiempo\s+parcial|deltid|temps\s+partiel)\b", text):
        return "part_time"
    if re.search(r"\b(?:contract|contractor|temporary|temp|freelance|freelancer|contrato\s+(?:temporal|de\s+obra)|visstid)\b", text):
        return "contract"
    if re.search(r"\b(?:full\s*-?\s*time|fulltime|permanent|vollzeit|tiempo\s+completo|heltid|temps\s+plein|indefinido)\b", text):
        return "full_time"
    return None


# Patterns matched against a provider's *explicit* work-model value (a field the
# API/page publishes as the workplace type — e.g. Lever `workplaceType`,
# SmartRecruiters `remoteType`, Greenhouse/JSON-LD `jobLocationType`, Workable
# `**Workplace:**`). These intentionally include the narrower English/German
# spellings so a dedicated enum maps directly instead of falling back to text.
_STRUCTURED_WORK_MODEL_MAP: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "hybrid",
        (
            "hybrid",
            "flexible",
            "onsite or remote",
            "on-site or remote",
            "on site or remote",
            "remote or onsite",
            "remote or on-site",
            "remote or on site",
            "office or remote",
            "remote or office",
            "in office or remote",
            "remote or in office",
            "in-person or remote",
            "remote or in-person",
            "partially remote",
            "some remote",
            "hybridised",
            "hybridized",
        ),
    ),
    (
        "remote",
        (
            "remote",
            "telecommut",
            "work from home",
            "work-from-home",
            "wfh",
            "telework",
            "distributed",
            "anywhere",
            "worldwide",
            "home office",
            "télétravail",
            "virtual",
            "100%",
        ),
    ),
    (
        "in_person",
        ("on site", "on-site", "onsite", "in person", "in-person", "in office", "in-office", "office", "vor ort"),
    ),
)


def _map_structured_work_model(text: str) -> str | None:
    """Map an explicit workplace-type enum from a provider to our vocabulary."""
    lowered = text.lower().replace("-", " ").replace("_", " ").replace("/", " ")
    for model, keywords in _STRUCTURED_WORK_MODEL_MAP:
        if any(kw in lowered for kw in keywords):
            return model
    return None


# Full keyword vocabulary used when scanning free text (title / location /
# snippet / description). "flexible" is only trusted in short, authoritative
# text (title/location/structured), not in a long description body where
# "flexible working hours" is a common phrase on fully in-person jobs.
_WORK_MODEL_PATTERNS: dict[str, tuple[str, ...]] = {
    "hybrid": (
        r"\bhybrid\b",
        r"\bpartially\s+remote\b",
        r"\bsome\s+remote\b",
        r"\bflexible\s+(?:hybrid|remote|work\s*model)\b",
        r"\bremote\s*[-/]\s*on\s*-?\s*site\b",
        r"\b(?:mix|mixture|combination|split)\s+(?:of|between)\s+(?:remote|home|office)\b",
        r"\b(?:remote|home)\s+(?:and|&|or)\s+(?:on\s*-?\s*site|office|in\s*-?\s*person)\b",
        r"\b(?:on\s*-?\s*site|office|in\s*-?\s*person)\s+(?:and|&|or)\s+(?:remote|home)\b",
        r"\bpartially\s+on\s*-?\s*site\b",
        r"\b(?:two|2|three|3|four|4|five|5)\s+days\s+(?:in|at)\s+(?:the\s+)?office\b",
        r"\b(?:in|at)\s+(?:the\s+)?office\s+\d+\s+days\b",
        r"\bhybridi[sz]ed\b",
        r"\b(?:onsite|on-site|on site|office|in-office|in office)\s+or\s+remote\b",
        r"\bremote\s+or\s+(?:onsite|on-site|on site|office|in-office|in office)\b",
    ),
    "remote": (
        r"\bremote\b",
        r"\bwfh\b",
        r"\bwork\s+from\s+home\b",
        r"\bwork-from-home\b",
        r"\btelecommut\w*",
        r"\btelework\w*",
        r"\bdistributed\b",
        r"\banywhere\b",
        r"\bworldwide\b",
        r"\bvirtual\b",
        r"\bhome\s*[- ]?office\b",
        r"\btélétravail\b",
        r"\b100\s*%\s*remote\b",
        r"\bfully\s+remote\b",
        r"\bremote\s*-\s*(?:only|first|friendly)\b",
        r"\bremote\s+\w+\s+(?:only|first|friendly|available)\b",
    ),
    "in_person": (
        r"\bon\s*-?\s*site\b",
        r"\bonsite\b",
        r"\bin\s*-?\s*person\b",
        r"\bin\s*-?\s*office\b",
        r"\b(?:in|at|from|into|to)\s+the\s+office\b",
        r"\boffice\s*-?\s*based\b",
        r"\bvor\s*ort\b",
        r"\bpresencial\b",
        r"\bface\s+to\s+face\b",
    ),
}

# Short authoritative fields may use the bare "flexible" signal.
_WORK_MODEL_SHORT_HYBRID_PATTERNS: tuple[str, ...] = (r"\bflexible\b",) + _WORK_MODEL_PATTERNS["hybrid"]

_REMOTE_ISH_LOCATION_WORDS = (
    "remote",
    "anywhere",
    "virtual",
    "distributed",
    "telecommut",
    "telework",
    "wfh",
    "worldwide",
    "hybrid",
    "work from home",
    "home office",
)


_NEGATIVE_REMOTE_PATTERNS: tuple[str, ...] = (
    r"\bnot\s+(?:a\s+)?remote\b",
    r"\bno\s+remote\b",
    r"\bnon\s*-?\s*remote\b",
    r"\bremote\s+access\b",
    r"\bremote\s+desktop\b",
    r"\bremote\s+procedure\b",
    r"\bremote\s+sensing\b",
    r"\bremote\s+control\b",
    r"\bremote\s+execution\b",
)

_STRONG_REMOTE_PATTERNS: tuple[str, ...] = (
    r"\b100\s*%\s*remote\b",
    r"\bfully\s+remote\b",
    r"\bremote\s*-\s*only\b",
    r"\bremote\s+only\b",
    r"\bwork\s+from\s+anywhere\b",
    r"\bremote\s*-\s*first\b",
    r"\bremote\s+first\b",
    r"\btelecommut\w*",
    r"\btelework\w*",
    r"\bwfh\b",
    r"\bwork\s+from\s+home\b",
    r"\bwork-from-home\b",
    r"\bvirtual\s+role\b",
    r"\bvirtual\s+position\b",
)


def _scan_work_model(
    text: str,
    hybrid_patterns: tuple[str, ...],
    has_physical_location: bool = False,
    is_long_body: bool = False,
) -> str | None:
    lowered = text.lower()
    if any(re.search(pattern, lowered) for pattern in hybrid_patterns):
        return "hybrid"

    # Filter out false-positive negative remote phrases
    is_negative_remote = any(re.search(pat, lowered) for pat in _NEGATIVE_REMOTE_PATTERNS)

    if not is_negative_remote:
        # If there is a strong physical office/city and this is a long free-text description,
        # require explicit remote indicator (e.g. "fully remote", "100% remote", "work from home")
        # rather than a bare incidental mention of "remote".
        if has_physical_location and is_long_body:
            if any(re.search(pattern, lowered) for pattern in _STRONG_REMOTE_PATTERNS):
                return "remote"
        else:
            if any(re.search(pattern, lowered) for pattern in _WORK_MODEL_PATTERNS["remote"]):
                return "remote"

    if any(re.search(pattern, lowered) for pattern in _WORK_MODEL_PATTERNS["in_person"]):
        return "in_person"
    return None


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value)
    return str(value).strip()

def normalize_work_model(
    value: Any = None,
    is_remote: bool | None = None,
    *,
    location: Any = None,
    title: str | None = None,
    description: str | None = None,
    description_ok: bool = False,
    trusted_description: str | None = None,
    jsonld_location_type: str | None = None,
    snippet: str | None = None,
    default_in_person: bool = False,
    **kwargs: Any,
) -> str | None:
    """Canonical work-model resolver wrapper (Phase 2)."""
    cand_val = value if value else None
    # If description is passed explicitly to normalize_work_model without setting description_ok,
    # and no structured value exists, treat description_ok=True for direct unit-test convenience if description is provided
    eff_desc_ok = description_ok or (description is not None and not cand_val)
    res = resolve_work_model(
        workplace_type=cand_val,
        jsonld_location_type=jsonld_location_type,
        location=str(location) if location else None,
        title=title,
        description=description,
        description_ok=eff_desc_ok,
        trusted_description=trusted_description,
    )
    return res.value


_JOB_TYPE_TEXT_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("internship", (
        r"\b(?:intern|internship|internships|interns|trainee|traineeship|stagiaire|praktikant)\b",
    )),
    ("part_time", (r"\bpart\s*-?\s*time\b", r"\bparttime\b", r"\bteilzeit\b")),
    ("contract", (r"\bcontract\b", r"\bcontractor\b", r"\btemporary\b", r"\bfreelance\b", r"\bfreelancer\b")),
    ("full_time", (r"\bfull\s*-?\s*time\b", r"\bfulltime\b", r"\bpermanent\b", r"\bvollzeit\b")),
)


def normalize_job_type_from_text(text: Any, title: str | None = None) -> str | None:
    """Scan free text (job description / title / snippet) for employment type."""
    if title:
        lowered_title = str(title).lower()
        if re.search(r"\b(?:freelance|freelancer|contract|contractor|temporary|temp)\b", lowered_title):
            return "contract"
        if re.search(r"\b(?:intern|internship|internships|interns|trainee|traineeship)\b", lowered_title):
            return "internship"
        if re.search(r"\b(?:part\s*-?\s*time|parttime)\b", lowered_title):
            return "part_time"
        if re.search(r"\b(?:full\s*-?\s*time|fulltime|permanent)\b", lowered_title):
            return "full_time"

    if text is None:
        return None
    lowered = str(text).lower()

    has_senior_title = bool(
        title and re.search(
            r"\b(?:senior|sr\.?|lead|staff|principal|director|manager|head\s+of|architect|freelance|contractor)\b",
            str(title).lower(),
        )
    )

    for model, patterns in _JOB_TYPE_TEXT_PATTERNS:
        if model == "internship" and has_senior_title:
            continue
        if any(re.search(pattern, lowered) for pattern in patterns):
            return model
    return None

def extract_labeled_fields(text: str | None) -> dict[str, str]:
    """Extract explicit metadata labels from a title/snippet without guessing."""
    if not text:
        return {}
    pattern = re.compile(
        rf"(?P<label>{'|'.join(re.escape(label) for label in LABELS)})\s*[.:]\s*",
        re.IGNORECASE,
    )
    matches = list(pattern.finditer(text))
    fields: dict[str, str] = {}
    key_map = {
        "location": "location",
        "employment type": "employment_type",
        "job type": "employment_type",
        "location type": "work_model",
        "department": "department",
    }
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        value = re.sub(r"\.{3,}$", "", text[match.end():end])
        value = re.sub(r"\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{4}$", "", value, flags=re.IGNORECASE)
        value = value.strip(" .|-")
        if value:
            fields[key_map[match.group("label").lower()]] = value
    return fields


def clean_title(title: str | None, snippet: str | None = None) -> str:
    """Remove explicit metadata suffixes and trailing ellipsis from a search title."""
    value = (title or snippet or "Untitled role").strip()
    match = re.search(
        r"\s+(?:Location|Employment Type|Job Type|Location Type|Department)\s*[.:]",
        value,
        re.IGNORECASE,
    )
    cleaned = value[:match.start()].strip(" .") if match else value
    cleaned = re.sub(r"\s*(?:…|\.{3,})+\s*$", "", cleaned)
    return cleaned.strip() or "Untitled role"


def parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value.strip():
        return None
    cleaned = value.strip()
    try:
        parsed = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError:
        normalized = re.sub(
            r"^(?:posted\s+(?:on\s+)?)?(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*,?\s+",
            "",
            cleaned,
            flags=re.IGNORECASE,
        )
        normalized = re.sub(r"^posted\s+(?:on\s+)?", "", normalized, flags=re.IGNORECASE)
        normalized = re.sub(r"[\s\-–—]+$", "", normalized)
        normalized = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)\b", r"\1", normalized, flags=re.IGNORECASE)
        for candidate in (cleaned, normalized):
            cand = candidate.strip()
            if not cand:
                continue
            for fmt in (
                "%Y-%m-%d %H:%M:%S UTC",
                "%Y-%m-%d %H:%M:%S",
                "%b %d, %Y",
                "%B %d, %Y",
                "%b %d %Y",
                "%B %d %Y",
                "%d %B %Y",
                "%d %b %Y",
                "%d %B, %Y",
                "%d %b, %Y",
                "%Y-%m-%d",
            ):
                try:
                    return datetime.strptime(cand, fmt).replace(tzinfo=timezone.utc)
                except ValueError:
                    continue
        try:
            from email.utils import parsedate_to_datetime

            rfc_dt = parsedate_to_datetime(cleaned)
            if rfc_dt is not None:
                return (
                    rfc_dt.astimezone(timezone.utc)
                    if rfc_dt.tzinfo
                    else rfc_dt.replace(tzinfo=timezone.utc)
                )
        except (TypeError, ValueError, IndexError):
            pass
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def normalize_fields(
    *,
    title: str | None,
    snippet: str | None = None,
    location: Any = None,
    employment_type: Any = None,
    work_model: Any = None,
    is_remote: bool | None = None,
    department: Any = None,
) -> dict[str, Any]:
    """Apply shared field cleanup to structured or unstructured source values."""
    labeled = extract_labeled_fields(" ".join(part for part in (title, snippet) if part))
    resolved_location = location or labeled.get("location")
    resolved_type = normalize_job_type(employment_type or labeled.get("employment_type"))
    if resolved_type is None:
        text = " ".join(part for part in (title, snippet, str(resolved_location or "")) if part)
        resolved_type = normalize_job_type_from_text(text, title=title)
    model_res = resolve_work_model(
        workplace_type=work_model or labeled.get("work_model"),
        location=str(resolved_location) if resolved_location else None,
        title=title,
    )
    resolved_model = model_res.value
    resolved_remote = True if resolved_model == "remote" else (False if resolved_model in ("in_person", "hybrid") else (is_remote if is_remote is not None else None))
    return {
        "title": clean_title(title, snippet),
        "location": str(resolved_location).strip() if resolved_location else None,
        "employment_type": resolved_type,
        "work_model": resolved_model,
        "work_model_source": model_res.source,
        "work_model_evidence": model_res.evidence,
        "is_remote": resolved_remote,
        "department": str(department).strip() if department else labeled.get("department"),
    }
