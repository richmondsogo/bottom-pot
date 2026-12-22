"""Regex patterns, geo lookup tables, and context guards for eligibility extraction."""

from __future__ import annotations

import re

from src.core.countries import normalize_geo_label

NIGERIAN_BOARD_PROVIDERS: frozenset[str] = frozenset({
    "jobberman",
    "myjobmag",
    "hotnigerianjobs",
})
_NG_BOARD_ELIGIBLE_REASON = "Listed on a Nigerian job board (workable from Nigeria)."

_US_STATE_CODES: frozenset[str] = frozenset({
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA",
    "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA",
    "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY",
    "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX",
    "UT", "VT", "VA", "WA", "WV", "WI", "WY",
})

_CANADIAN_PROVINCE_TOKENS: frozenset[str] = frozenset({
    "ON", "BC", "QC", "AB", "MB", "SK", "NS", "NB", "PE", "NL", "YT", "NT", "NU",
    "ontario", "quebec", "british columbia", "alberta", "manitoba", "saskatchewan", "nova scotia", "new brunswick",
})

_PERKS_CULTURE_HEADING_RE = re.compile(
    r"(?:perks?|benefits?|our\s+(?:values|culture|benefits)|what['\u2019]?s\s+in\s+it\s+for\s+you|what\s+we\s+offer)",
    re.IGNORECASE,
)
_HEADING_SCAN_RE = re.compile(
    r"^\s*(?:#{1,6}\s+([^\n]+)|\*\*([^*\n]{2,80})\*\*[:\s]*|"
    r"((?:WHAT\s+WE\s+OFFER|PERKS(?:\s*&\s*BENEFITS)?|BENEFITS(?:\s*&\s*PERKS)?|OUR\s+(?:VALUES|CULTURE|BENEFITS)|WHAT['\u2019]?S\s+IN\s+IT\s+FOR\s+YOU))[:\s]*)\s*$",
    re.MULTILINE | re.IGNORECASE,
)


def _is_perks_or_culture_context(text: str, pos: int) -> bool:
    """Return True when pos sits on a culture/perks slogan or under a Perks/Benefits heading."""
    line_start = text.rfind("\n", 0, pos) + 1
    line_end = text.find("\n", pos)
    if line_end == -1:
        line_end = len(text)
    line_text = text[line_start:line_end]
    if re.search(r"\bremote[- ]first\s+culture\b", line_text, re.IGNORECASE):
        return True
    last_heading: str | None = None
    for hm in _HEADING_SCAN_RE.finditer(text[:pos]):
        last_heading = (hm.group(1) or hm.group(2) or hm.group(3) or "").strip()
    if last_heading and _PERKS_CULTURE_HEADING_RE.search(last_heading):
        return True
    return False


def _is_product_marketing_context(text: str, pos: int) -> bool:
    """Return True when pos refers to product/platform capabilities or mission delivery rather than job eligibility."""
    window = text[max(0, pos - 160):min(len(text), pos + 100)]
    return bool(
        re.search(
            r"\b(?:empowers?|enables?|allows?|helps?|supports?|platform|software|tools?|products?|customers?|users?|schools?|districts?|clients?|brands?|organizations?|disaster[- ]affected|communit(?:y|ies)|recipients?|beneficiar(?:y|ies)|crisis)\b[^.\n]{0,90}\b(?:teams?\s+to\s+)?(?:work\s+(?:together\s+)?(?:in\s+real\s+time\s+)?(?:from\s+)?)?",
            window,
            re.IGNORECASE,
        )
    )


def _is_privacy_or_legal_disclaimer(text: str, pos: int) -> bool:
    """Return True when pos sits inside privacy notices, candidate retention disclosures, or CCPA boilerplate."""
    window = text[max(0, pos - 200):min(len(text), pos + 200)]
    return bool(
        re.search(
            r"\b(?:privacy\s+policy|personal\s+information|ccpa|california\s+consumer|recording\s+of\s+your\s+interview|"
            r"evaluate\s+your\s+application\s+for\s+employment\s+or\s+an\s+independent\s+contractor|as\s+applicable)\b",
            window,
            re.IGNORECASE,
        )
    )


_EEO_SENTENCE_RE = re.compile(
    r"(?:equal\s+opportunity\s+employer|without\s+regard\s+to|non-?discriminatory\s+basis\s+without\s+regard\s+to|"
    r"regardless\s+of\s+(?:race|color|religion|sex|gender|national\s+origin|citizenship))",
    re.IGNORECASE,
)

_GLOBAL_REMOTE_RE = re.compile(
    r"\b(?:work\s+(?:remotely\s+)?(?:from\s+)?anywhere(?:\s+in\s+the\s+world)?|anywhere\s+in\s+the\s+world|"
    r"can\s+be\s+executed\s+globally|can\s+be\s+executed\s+from\s+anywhere|"
    r"open\s+to\s+(?:remote\s+)?(?:candidates|applicants)\s+(?:worldwide|globally)|"
    r"engaged\s+globally|hir(?:e|ed|ing)\s+(?:globally|worldwide)|global\s+remote|"
    r"remote\s*[\(\[\-–,/\s]+\s*worldwide\s*[\)\]]?|"
    r"worldwide\s+(?:remote|applicants|candidates))\b",
    re.IGNORECASE,
)
_EXPLICIT_ROLE_GLOBAL_EXEC_RE = re.compile(
    r"\bthis\s+role\s+is\s+remote(?:[- ]first)?[^.\n]{0,40}\b"
    r"(?:can\s+be\s+executed\s+globally|"
    r"can\s+be\s+executed\s+from\s+anywhere(?![ \t]+(?:in|within|across|between|on)\b))",
    re.IGNORECASE,
)
_GLOBAL_NEGATIVE_RE = re.compile(
    r"\b(?:not\s+(?:available\s+)?(?:worldwide|global)|"
    r"based\s+in\s+one\s+of\s+the\s+(?:listed\s+|following\s+)?countries|"
    r"countries\s+on\s+(?:this|our)\s+list)\b",
    re.IGNORECASE,
)

_GEO_TOKEN = (
    r"United\s+States(?:\s+of\s+America)?|U\.S\.A?\.?|USA|(?-i:\bUS\b)|"
    r"United\s+Kingdom|U\.K\.?|(?-i:\bUK\b)|Great\s+Britain|"
    r"United\s+Arab\s+Emirates|(?-i:\bUAE\b)|Saudi\s+Arabia|South\s+Africa|South\s+Korea|New\s+Zealand|"
    r"Sub-Saharan\s+Africa|(?-i:\bSSA\b)|Latin\s+America|North\s+America|European\s+Union|Czech\s+Republic|"
    r"Canada|Germany|Deutschland|France|Spain|España|Tunisia|Nigeria|Ghana|Kenya|Egypt|Morocco|"
    r"Uganda|Rwanda|Tanzania|Senegal|Ethiopia|Cameroon|India|Ireland|Netherlands|"
    r"Poland|Brazil|Brasil|Sweden|Pakistan|Malaysia|Bulgaria|Thailand|Argentina|Malta|Denmark|"
    r"Estonia|Lithuania|Latvia|Norway|Finland|Switzerland|Iceland|Portugal|Italy|Austria|Belgium|"
    r"Singapore|Australia|Mexico|Colombia|Chile|Peru|Uruguay|Philippines|Vietnam|Indonesia|Japan|"
    r"Israel|Jordan|Czechia|Hungary|Romania|Greece|Croatia|Ukraine|"
    r"(?-i:\bEU\b|\bEEA\b|\bEMEA\b|\bAPAC\b|\bMENA\b|\bAMER\b|\bNAMER\b|\bNORAM\b)|LATAM|Europe|Africa|Americas"
)

_GEO_SCOPE = rf"(?:(?:{_GEO_TOKEN})(?:\s*(?:,?\s*\b(?:and|or)\b|[,/])\s*(?:the\s+)?(?:{_GEO_TOKEN}))*)"
_GEO_SCOPE_FOOTNOTE = rf"(?:(?:{_GEO_TOKEN})\*?(?:\s*(?:,?\s*\b(?:and|or)\b|[,/])\s*(?:the\s+)?(?:{_GEO_TOKEN})\*?)*)"

_WORK_ANYWHERE_SCOPED_RE = re.compile(
    rf"\b(?:work\s+(?:remotely\s+)?(?:from\s+)?anywhere|can\s+be\s+executed\s+(?:from\s+)?anywhere)\s+(?:in|within|across)\s+(?:the\s+)?(?P<scope>{_GEO_SCOPE})",
    re.IGNORECASE,
)

_RESIDENCE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        rf"\bcan\s+be\s+executed\s+(?:from\s+)?(?:anywhere\s+(?:in|within|across)|from)\s+(?:the\s+)?(?P<geo>{_GEO_SCOPE})(?![ \t]+(?:East|West)\s+Coast\b)\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b(?:successful\s+)?(?:candidates?|applicants?)\s+(?:must\s+|should\s+|currently\s+)?(?:reside|live|be\s+located|be\s+based)\s+in\s+(?:the\s+)?(?P<geo>{_GEO_SCOPE})\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\brequire\s+(?:successful\s+)?(?:candidates?|applicants?)\s+to\s+(?:reside|live|be\s+located|be\s+based)\s+in\s+(?:the\s+)?(?P<geo>{_GEO_SCOPE})\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\bopen\s+(?:only\s+)?to\s+(?:remote\s+)?(?:candidates|applicants)\s+(?:who\s+are\s+)?(?:(?:based|located|residing|living)\s+in|in|within|across|from)\s+(?:the\s+)?(?P<geo>{_GEO_SCOPE})\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\bresiding\s+in\s+(?:the\s+)?(?P<geo>{_GEO_SCOPE})(?=\s+(?:only|with\s+full\s+working\s+rights)\b|[.,;)\n]|$)",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b(?:must|required\s+to)\s+(?:reside|live|be\s+located|be\s+based)\s+(?:in|within)\s+(?:the\s+)?(?P<geo>{_GEO_SCOPE})\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b(?:remote\s+(?:role|position|job)?\s*(?:only\s+)?(?:based|located|available)?\s*(?:in|within|across)|work\s+(?:remotely\s+)?from\s+(?:anywhere\s+in|within|across)|open\s+only\s+to\s+residents\s+of)\s+(?:the\s+)?(?P<geo>{_GEO_SCOPE})\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?:100%\s+)?\bremote\s*\(\s*(?P<geo>{_GEO_SCOPE})\s*\)",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?:\bcurrently\s+able\s+to\s+hire\s+in\s+the\s+following[^:\n]*:[^\n]*\n\s*|^\s*\*{{0,2}}Countries(?:\s*:\s*\*{{0,2}}|\*{{0,2}}\s*:)\s*)(?P<geo>{_GEO_SCOPE_FOOTNOTE})",
        re.IGNORECASE | re.MULTILINE,
    ),
    re.compile(
        r"^\s*\*{0,2}(?P<geo>US)\s+States(?:\s*:\s*\*{0,2}|\*{0,2}\s*:)\s*",
        re.IGNORECASE | re.MULTILINE,
    ),
    re.compile(
        rf"\b(?:residents|citizens\s+or\s+permanent\s+residents|permanent\s+residents)\s+of\s+(?:the\s+)?(?P<geo>{_GEO_SCOPE})(?:\s+only)?\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\blimited\s+to\s+(?:permanent\s+)?residents\s+of\s+(?:the\s+)?(?P<geo>{_GEO_SCOPE})\b",
        re.IGNORECASE,
    ),
)

_PAN_REGIONAL_REMOTE_RE = re.compile(
    r"\b(?:work\s+(?:remotely\s+)?(?:from\s+)?anywhere\s+(?:in|within|across)|"
    r"open\s+to\s+(?:remote\s+)?(?:candidates|applicants)\s+(?:in|within|across|from)|"
    r"remote\s+(?:across|throughout|anywhere\s+in|within)|"
    r"remotely\s+(?:from|in|across|within))\s+(?:the\s+)?(?:[A-Za-z]+\s+(?:and|or)\s+(?:the\s+)?)?"
    r"(?:Africa|Sub-Saharan\s+Africa|EU|European\s+Union|EEA)\b",
    re.IGNORECASE,
)

_LOCATION_HEADER_LINE_RE = re.compile(
    r"^\s*\*{0,2}(?:job\s+)?location\*{0,2}\s*[:\-–]\s*(?P<line>[^\n]{3,160})$",
    re.IGNORECASE | re.MULTILINE,
)

_EXCLUDED_RESIDENCE_RE = re.compile(
    rf"\b(?:unable\s+to\s+hire|cannot\s+hire|excludes?|not\s+available|not\s+hiring)\s+(?:candidates\s+|applicants\s+)?in\s+(?:the\s+)?(?P<geo>{_GEO_SCOPE})\b",
    re.IGNORECASE,
)

_CITIZENSHIP_RE = re.compile(
    rf"\bmust\s+be\s+(?:a\s+)?(?P<geo>{_GEO_TOKEN})\s+citizen(?:\s+or\s+national)?\b|"
    rf"\b(?P<geo2>{_GEO_TOKEN})\s+citizenship\s+(?:is\s+)?required\b",
    re.IGNORECASE,
)

_CLEARANCE_RE = re.compile(
    r"\b(?:TS/SCI(?:\s+clearance)?(?:\s+with\s+(?:a\s+)?polygraph)?|"
    r"Top\s+Secret(?:/SCI)?\s+clearance|"
    r"(?:active|current|ability\s+to\s+obtain\s+(?:a\s+)?)(?:security|secret|public\s+trust)\s+clearance|"
    r"security\s+clearance\s+(?:is\s+)?required)\b",
    re.IGNORECASE,
)

_WORK_AUTH_RE = re.compile(
    rf"\b(?:legally\s+)?(?:authorized|authorised|eligible|eligibility)\s+to\s+work\s+in\s+(?:the\s+)?(?P<geo>{_GEO_TOKEN})\b|"
    rf"\bright\s+to\s+work\s+in\s+(?:the\s+)?(?P<geo2>{_GEO_TOKEN})\b|"
    rf"\bwork\s+authori[sz]ation\s+(?:in|for)\s+(?:the\s+)?(?P<geo3>{_GEO_TOKEN})\b",
    re.IGNORECASE,
)

_SPONSORSHIP_UNAVAILABLE_RE = re.compile(
    r"\b(?:visa\s+sponsorship\s+(?:is\s+)?not\s+available|"
    r"without\s+(?:visa\s+)?sponsorship|"
    r"no\s+visa\s+sponsorship|"
    r"(?:unable|not\s+able|will\s+not|does\s+not|cannot)\s+to?\s*sponsor(?:\s+(?:work\s+)?visas?)?)\b",
    re.IGNORECASE,
)
_SPONSORSHIP_CONDITIONAL_RE = re.compile(
    r"\b(?:limited\s+(?:visa\s+)?sponsorship|may\s+(?:consider\s+)?sponsor(?:ing)?\s+case[-\s]by[-\s]case)\b",
    re.IGNORECASE,
)
_SPONSORSHIP_AVAILABLE_RE = re.compile(
    r"\b(?:(?:work\s+)?visa\s+sponsorship\s+(?:is\s+)?available|will\s+consider\s+sponsoring|offer(?:s|ing)?\s+(?:work\s+)?visa\s+sponsorship)\b",
    re.IGNORECASE,
)

_PAYROLL_RE = re.compile(
    rf"\b(?:must\s+be\s+(?:on|hired\s+on)|hired\s+on|paid\s+(?:via|through|on)\s+(?:a\s+)?|require[sd]?\s+(?:to\s+be\s+on\s+)?)\s*(?P<geo>{_GEO_TOKEN})\s*(?:W-?2\s+)?payroll\b",
    re.IGNORECASE,
)

_RELOCATION_REQUIRED_RE = re.compile(
    r"\b(?:must\s+relocate|relocation\s+(?:is\s+)?required|required\s+to\s+relocate|willingness\s+to\s+relocate\s+(?:is\s+)?required)\b",
    re.IGNORECASE,
)
_RELOCATION_ASSISTANCE_RE = re.compile(
    r"\b(?:relocation\s+(?:assistance|support|package|stipend)\s+(?:is\s+)?(?:available|provided|offered)|assistance\s+with\s+relocation)\b",
    re.IGNORECASE,
)

_CONTRACTOR_RE = re.compile(
    r"\b(?:independent\s+contractor|contractor\s+arrangement|b2b\s+contract|\bb2b\s+(?:contract|agreement|invoicing|arrangements?)\b|\b1099\b|\bc2c\b|consultancy\s+contract)\b",
    re.IGNORECASE,
)
_EOR_RE = re.compile(
    r"\b(?:employer\s+of\s+record|\beor\b|(?:via|through|using)\s+(?:Deel|Remote\.com|Oyster|Papaya\s+Global))\b",
    re.IGNORECASE,
)
_EMPLOYEE_PAYROLL_RE = re.compile(r"\b(?:w-?2\s+employee|direct\s+fte\s+employee)\b", re.IGNORECASE)

_TIMEZONE_RE = re.compile(
    r"(?:\b\d+\+?\s+hours?\s+(?:of\s+)?overlap\s+with\s+(?:[A-Z]{2,5}|US\s+(?:Eastern|Pacific|Central|Mountain)|EMEA|Americas)\b(?:\s+business\s+hours)?|"
    r"\bmust\s+work\s+(?:within\s+)?(?:[A-Z]{2,5}|EMEA|Americas)\s+(?:business\s+hours|time\s*zones?)\b|"
    r"\b(?:within\s+)?UTC\s*[+-]\s*\d{1,2}\s*(?:to|[-–])\s*UTC\s*[+-]\s*\d{1,2}\b(?:\s*time\s*zones?)?)",
    re.IGNORECASE,
)

_HYBRID_ATTENDANCE_RE = re.compile(
    r"(?:\b(?:expected|required)\s+to\s+(?:report|come|be)\s+(?:to|in)\s+(?:(?:the|our|an|[A-Za-zÀ-ÖØ-öø-ÿ-]+)\s+){0,3}office\b|"
    r"\bcategori[sz]ed\s+as\s+on[- ]?site\b|"
    r"\b\d+\s*(?:days?|d)\s*(?:per\s+week|a\s+week|/wk|/week)?\s*(?:worked\s+)?(?:in[- ]office|(?:from|in|at)\s+(?:the\s+|our\s+)?(?:[A-Za-zÀ-ÖØ-öø-ÿ-]+\s+){0,3}office|on[- ]?site|onsite)\b|"
    r"\boffice[- ]based\s+in\s+[^.\n]+\d+\s*days?\b|"
    r"\bregular\s+(?:in[- ]person|on[- ]?site)\s+(?:attendance|presence|collaboration)\b|"
    r"\bcollaboration\s+(?:at|with)\s+(?:[^.\n]+facilities|regional\s+teams)\b)",
    re.IGNORECASE,
)

_NON_COUNTRY_REGIONS: frozenset[str] = frozenset({
    "Worldwide", "Africa", "Sub-Saharan Africa", "EMEA", "Europe",
    "EU", "EEA", "LATAM", "APAC", "North America", "Americas", "MENA",
})


def normalize_country_name(raw_country: str | None) -> str | None:
    """Normalize known country/region strings into canonical display names."""
    return normalize_geo_label(raw_country)


def _strip_eeo_sentences(text: str) -> str:
    """Remove standard non-discrimination EEO statements before scanning requirements."""
    kept: list[str] = []
    for line in text.splitlines():
        if _EEO_SENTENCE_RE.search(line):
            sentences = re.split(r"(?<=[.!?])\s+", line)
            kept.extend(s for s in sentences if s.strip() and not _EEO_SENTENCE_RE.search(s))
        else:
            kept.append(line)
    return "\n".join(kept)



_MORE_SUFFIX_RE = re.compile(r"\s*\(\+\d+\s+more\)\s*$", re.IGNORECASE)
_LOCAL_MODE_PREFIX_RE = re.compile(r"^(?:hybrid|on[- ]?site|in[- ]?person)\s*[-–:,/]\s*", re.IGNORECASE)
_LOCAL_MODE_PARENS_RE = re.compile(r"\s*\((?:hybrid|on[- ]?site|in[- ]?person)\)\s*$", re.IGNORECASE)

_MAJOR_CITY_TO_COUNTRY_CODE: dict[str, str] = {
    "london": "GB",
    "berlin": "DE",
    "munich": "DE",
    "münchen": "DE",
    "paris": "FR",
    "amsterdam": "NL",
    "dublin": "IE",
    "brussels": "BE",
    "barcelona": "ES",
    "madrid": "ES",
    "milan": "IT",
    "vienna": "AT",
    "zurich": "CH",
    "zürich": "CH",
    "stockholm": "SE",
    "warsaw": "PL",
    "lagos": "NG",
    "abuja": "NG",
    "nairobi": "KE",
    "accra": "GH",
    "cairo": "EG",
    "cape town": "ZA",
    "johannesburg": "ZA",
    "toronto": "CA",
    "montreal": "CA",
    "vancouver": "CA",
    "singapore": "SG",
    "bengaluru": "IN",
    "bangalore": "IN",
    "mumbai": "IN",
    "new delhi": "IN",
    "hyderabad": "IN",
    "sydney": "AU",
    "melbourne": "AU",
    "tokyo": "JP",
    "dubai": "AE",
    "amman": "JO",
    "riyadh": "SA",
    "doha": "QA",
    "são paulo": "BR",
    "sao paulo": "BR",
    "mexico city": "MX",
}


