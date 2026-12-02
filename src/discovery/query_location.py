"""
Query location extraction for role-plus-location searches.

Separates unambiguous geographic location tokens (for example ``"Accountant Lagos"``
or ``"Software Engineer London"``) from role keywords prior to title-first relevance
scoring, while preserving ambiguous place/role/person names unless explicitly framed
with a location preposition alongside remaining role terms.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar

from src.core.countries import (
    COUNTRY_ALIASES,
    COUNTRY_NAME_TO_ISO2,
    ISO2_TO_COUNTRY,
    REGION_ALIASES,
)
from src.core.models import SearchParams
from src.core.settings import settings
from src.discovery.query_builder import NIGERIAN_LOCATION_KEYWORDS
from src.extraction.eligibility_extractor import (
    _CANADIAN_PROVINCE_TOKENS,
    _MAJOR_CITY_TO_COUNTRY_CODE,
)
from src.extraction.relevance_classifier import (
    RelevanceLevel,
    RelevanceResult,
    _extract_title_terms,
    _freshness_tiebreak_key,
    filter_and_rank_by_relevance,
    relevance_tier,
)

T = TypeVar("T")

_CONNECTOR_PREPOSITIONS: frozenset[str] = frozenset({"in", "at", "near"})
_WORK_ARRANGEMENT_IGNORE: frozenset[str] = frozenset({"worldwide", "global", "anywhere", "african", "american"})

# Explicit abbreviations accepted only when accompanied by non-location role terms.
_UNAMBIGUOUS_ABBREVIATIONS: dict[str, str] = {
    "uk": "UK",
    "usa": "USA",
    "uae": "UAE",
    "nyc": "New York",
}

# Location words that also function as programming languages, job roles, companies, or
# common personal names. Bare tokens here remain part of the role query unless preceded
# by an explicit location preposition ("in", "at", "near") with other role terms present.
_AMBIGUOUS_LOCATION_TOKENS: frozenset[str] = frozenset({
    "alaska",
    "alberta",
    "alexandria",
    "america",
    "austin",
    "baker",
    "bath",
    "brooklyn",
    "carolina",
    "chad",
    "charlotte",
    "chase",
    "chester",
    "china",
    "corona",
    "dakota",
    "dallas",
    "darwin",
    "florence",
    "georgia",
    "grant",
    "hamilton",
    "hunter",
    "indiana",
    "jackson",
    "java",
    "jersey",
    "jordan",
    "kent",
    "lead",
    "lincoln",
    "logan",
    "madison",
    "mali",
    "marshall",
    "mason",
    "mesa",
    "mobile",
    "montana",
    "morgan",
    "nice",
    "niger",
    "oman",
    "oracle",
    "parker",
    "phoenix",
    "reading",
    "ruby",
    "savannah",
    "sierra",
    "swift",
    "taylor",
    "togo",
    "turkey",
    "victoria",
    "virginia",
    "warren",
    "washington",
    "york",
})

# Subset of _AMBIGUOUS_LOCATION_TOKENS representing genuine geographic places (states,
# provinces, cities, countries). Excludes pure tech/role/person terms such as java, ruby,
# swift, lead, mobile, oracle, baker, chase, grant, hunter, mason, parker, taylor, warren.
_AMBIGUOUS_PLACE_TOKENS: frozenset[str] = frozenset({
    "alaska",
    "alberta",
    "alexandria",
    "america",
    "austin",
    "bath",
    "brooklyn",
    "carolina",
    "chad",
    "charlotte",
    "chester",
    "china",
    "dakota",
    "dallas",
    "darwin",
    "florence",
    "georgia",
    "hamilton",
    "indiana",
    "jackson",
    "jersey",
    "jordan",
    "kent",
    "lincoln",
    "madison",
    "mali",
    "mesa",
    "montana",
    "nice",
    "niger",
    "oman",
    "phoenix",
    "reading",
    "savannah",
    "sierra",
    "togo",
    "turkey",
    "victoria",
    "virginia",
    "washington",
    "york",
})

_US_STATE_TO_ABBR: dict[str, str] = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR",
    "california": "CA", "colorado": "CO", "connecticut": "CT", "delaware": "DE",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID",
    "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
    "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN", "mississippi": "MS",
    "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "ohio": "OH", "oklahoma": "OK", "oregon": "OR", "pennsylvania": "PA",
    "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT",
    "virginia": "VA", "washington": "WA", "wisconsin": "WI", "wyoming": "WY",
}

_EXTRA_MAJOR_CITIES: dict[str, str] = {
    "new york": "New York",
    "new york city": "New York",
    "san francisco": "San Francisco",
    "los angeles": "Los Angeles",
    "san diego": "San Diego",
    "san jose": "San Jose",
    "chicago": "Chicago",
    "seattle": "Seattle",
    "boston": "Boston",
    "miami": "Miami",
    "atlanta": "Atlanta",
    "houston": "Houston",
    "denver": "Denver",
    "philadelphia": "Philadelphia",
    "minneapolis": "Minneapolis",
    "portland": "Portland",
    "detroit": "Detroit",
    "pittsburgh": "Pittsburgh",
    "manchester": "Manchester",
    "birmingham": "Birmingham",
    "edinburgh": "Edinburgh",
    "glasgow": "Glasgow",
    "bristol": "Bristol",
    "leeds": "Leeds",
    "liverpool": "Liverpool",
    "belfast": "Belfast",
    "cardiff": "Cardiff",
    "kano": "Kano",
    "enugu": "Enugu",
    "port harcourt": "Port Harcourt",
    "ibadan": "Ibadan",
    "mexico city": "Mexico City",
    "cape town": "Cape Town",
    "new delhi": "New Delhi",
    "sao paulo": "São Paulo",
}


def _build_location_vocab() -> tuple[dict[str, str], dict[str, str]]:
    """Build normalized multi-word and single-token location lookup tables."""
    canonical_by_key: dict[str, str] = {}

    for raw_name in COUNTRY_NAME_TO_ISO2:
        canonical = raw_name.title()
        iso = COUNTRY_NAME_TO_ISO2[raw_name]
        canonical = ISO2_TO_COUNTRY.get(iso, canonical)
        canonical_by_key[raw_name.lower()] = canonical

    for alias, country in COUNTRY_ALIASES.items():
        low = alias.lower().strip(".")
        if len(low) <= 2 or low in _WORK_ARRANGEMENT_IGNORE:
            continue
        canonical_by_key.setdefault(low, country)

    for alias, region in REGION_ALIASES.items():
        low = alias.lower()
        if len(low) <= 2 or low in _WORK_ARRANGEMENT_IGNORE:
            continue
        canonical_by_key.setdefault(low, region)

    for city in _MAJOR_CITY_TO_COUNTRY_CODE:
        canonical_by_key.setdefault(city.lower(), city.title())

    for prov in _CANADIAN_PROVINCE_TOKENS:
        low = prov.lower()
        if len(low) > 2:
            canonical_by_key.setdefault(low, prov.title())

    for ng_loc in NIGERIAN_LOCATION_KEYWORDS:
        canonical_by_key.setdefault(ng_loc.lower(), ng_loc.title())

    for city_key, canonical_city in _EXTRA_MAJOR_CITIES.items():
        canonical_by_key.setdefault(city_key, canonical_city)

    for abbr, canonical_abbr in _UNAMBIGUOUS_ABBREVIATIONS.items():
        canonical_by_key.setdefault(abbr, canonical_abbr)

    multi_word: dict[str, str] = {}
    single_word: dict[str, str] = {}
    for key, val in canonical_by_key.items():
        norm = re.sub(r"[^\w\s-]", " ", key).strip().lower()
        norm = re.sub(r"\s+", " ", norm)
        if not norm:
            continue
        if " " in norm:
            multi_word[norm] = val
        elif len(norm) >= 3 or norm in _UNAMBIGUOUS_ABBREVIATIONS:
            single_word[norm] = val

    return multi_word, single_word


_MULTI_WORD_LOCATIONS, _SINGLE_WORD_LOCATIONS = _build_location_vocab()
_SORTED_MULTI_WORD_KEYS: tuple[str, ...] = tuple(
    sorted(_MULTI_WORD_LOCATIONS.keys(), key=lambda s: (-len(s.split()), -len(s)))
)


@dataclass(frozen=True)
class AmbiguousPlaceReading:
    """Alternative geographic reading when bare ambiguous place words appear in a query."""

    role_query: str
    location: str
    ambiguous_tokens: tuple[str, ...]
    is_location_only: bool = False


@dataclass(frozen=True)
class ParsedQueryLocation:
    """Result of separating location constraints from free-text role query strings."""

    original_query: str
    role_query: str
    extracted_location: str | None
    effective_location: str | None
    is_location_only: bool = False
    ambiguous_place_reading: AmbiguousPlaceReading | None = None


def extract_query_location(
    query: str,
    *,
    explicit_location: str | None = None,
) -> ParsedQueryLocation:
    """
    Extract trailing or embedded unambiguous location terms from *query*.

    Policy for ambiguous words (cities/countries that double as names or skills such as
    ``"Georgia"``, ``"Jordan"``, ``"Austin"``, ``"Java"``, ``"Reading"``, ``"Bath"``,
    ``"Turkey"`` or 2-letter codes like ``"Go"``, ``"IT"``, ``"AI"``, ``"QA"``):
    - Bare ambiguous words remain in ``role_query`` so role searches are never broken.
    - When genuine geographic place words (e.g. ``"Georgia"``, ``"Austin"``, ``"Jordan"``)
      appear bare without an explicit location filter, ``ambiguous_place_reading`` is
      populated so downstream relevance can accept either the role/company reading or the
      location reading.
    - Multi-word phrases (``"New York"``, ``"Port Harcourt"``) and unambiguous cities/
      countries (``"Lagos"``, ``"London"``, ``"Nigeria"``) extract cleanly.
    - Ambiguous tokens extract ONLY when immediately preceded by ``in``/``at``/``near``
      AND at least one non-location role token remains.
    - When every meaningful token is a location (e.g. ``"Lagos"``), ``role_query`` is
      ``""`` and ``is_location_only=True``.
    """
    raw_query = (query or "").strip()
    clean_explicit = explicit_location.strip() if isinstance(explicit_location, str) and explicit_location.strip() else None
    if not raw_query:
        return ParsedQueryLocation(
            original_query=query or "",
            role_query="",
            extracted_location=None,
            effective_location=clean_explicit,
            is_location_only=False,
        )

    cleaned = re.sub(r"[^\w\s-]", " ", raw_query)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    tokens = [t for t in cleaned.split(" ") if t]
    tokens_lower = [t.lower() for t in tokens]

    removed: list[bool] = [False] * len(tokens)
    extracted_parts: list[tuple[int, str]] = []

    # 1. Longest-first match for multi-word locations ("New York", "Port Harcourt", "United Kingdom")
    idx = 0
    while idx < len(tokens):
        if removed[idx]:
            idx += 1
            continue
        matched_phrase = False
        for phrase in _SORTED_MULTI_WORD_KEYS:
            p_tokens = phrase.split(" ")
            span = len(p_tokens)
            if idx + span <= len(tokens) and not any(removed[idx : idx + span]):
                if tokens_lower[idx : idx + span] == p_tokens:
                    canonical = _MULTI_WORD_LOCATIONS[phrase]
                    for j in range(idx, idx + span):
                        removed[j] = True
                    extracted_parts.append((idx, canonical))
                    if idx > 0 and tokens_lower[idx - 1] in _CONNECTOR_PREPOSITIONS:
                        removed[idx - 1] = True
                    idx += span
                    matched_phrase = True
                    break
        if not matched_phrase:
            idx += 1

    # 2. Match unambiguous single-word locations (and prepositional ambiguous locations)
    for i, tok_low in enumerate(tokens_lower):
        if removed[i]:
            continue
        if tok_low in _WORK_ARRANGEMENT_IGNORE:
            continue
        has_prep = i > 0 and not removed[i - 1] and tokens_lower[i - 1] in _CONNECTOR_PREPOSITIONS
        if tok_low in _AMBIGUOUS_LOCATION_TOKENS:
            # Ambiguous tokens only extract after an explicit preposition with other tokens remaining
            other_remaining = sum(
                1 for k in range(len(tokens))
                if not removed[k] and k != i and not (has_prep and k == i - 1)
            )
            if not (has_prep and other_remaining >= 1):
                continue
            canonical = tok_low.title()
            removed[i] = True
            removed[i - 1] = True
            extracted_parts.append((i, canonical))
            continue

        if tok_low in _UNAMBIGUOUS_ABBREVIATIONS:
            other_remaining = sum(
                1 for k in range(len(tokens))
                if not removed[k] and k != i and not (has_prep and k == i - 1)
            )
            if other_remaining < 1:
                continue

        if tok_low in _SINGLE_WORD_LOCATIONS:
            canonical = _SINGLE_WORD_LOCATIONS[tok_low]
            removed[i] = True
            if has_prep:
                removed[i - 1] = True
            extracted_parts.append((i, canonical))

    # Strip trailing dangling prepositions when a location was extracted right after them
    remaining_indices = [i for i, flag in enumerate(removed) if not flag]
    while remaining_indices and tokens_lower[remaining_indices[-1]] in _CONNECTOR_PREPOSITIONS:
        if any(removed[remaining_indices[-1] + 1 :]):
            removed[remaining_indices[-1]] = True
            remaining_indices.pop()
        else:
            break

    role_tokens = [tokens[i] for i, flag in enumerate(removed) if not flag]
    role_query = " ".join(role_tokens).strip()

    extracted_parts.sort(key=lambda item: item[0])
    extracted_location = ", ".join(dict.fromkeys(val for _, val in extracted_parts)) or None
    is_location_only = bool(extracted_location and not role_query)
    effective_location = clean_explicit or extracted_location

    ambiguous_place_reading: AmbiguousPlaceReading | None = None
    if clean_explicit is None and extracted_location is None and role_tokens:
        ambig_tokens = [tok for tok in role_tokens if tok.lower() in _AMBIGUOUS_PLACE_TOKENS]
        if ambig_tokens:
            non_ambig_tokens = [tok for tok in role_tokens if tok.lower() not in _AMBIGUOUS_PLACE_TOKENS]
            ambig_norm = tuple(dict.fromkeys(tok.lower() for tok in ambig_tokens))
            ambig_loc = ", ".join(dict.fromkeys(_SINGLE_WORD_LOCATIONS.get(tok.lower(), tok.title()) for tok in ambig_tokens))
            ambig_role = " ".join(non_ambig_tokens).strip()
            ambiguous_place_reading = AmbiguousPlaceReading(
                role_query=ambig_role,
                location=ambig_loc,
                ambiguous_tokens=ambig_norm,
                is_location_only=not bool(ambig_role),
            )

    return ParsedQueryLocation(
        original_query=raw_query,
        role_query=role_query,
        extracted_location=extracted_location,
        effective_location=effective_location,
        is_location_only=is_location_only,
        ambiguous_place_reading=ambiguous_place_reading,
    )


def _split_location_parts(location_query: str) -> list[str]:
    return [part.strip() for part in (location_query or "").split(",") if part and part.strip()]


def matches_ambiguous_place_location(item: Any, location_query: str) -> bool:
    """
    Return True when *item* matches *location_query* using structured location fields only.

    Never falls back to description text and never treats global remote eligibility as a
    wildcard match; supports case-sensitive uppercase US state postal codes (e.g. ``GA``
    for ``Georgia`` or ``IN`` for ``Indiana``).
    """
    parts = _split_location_parts(location_query)
    if not parts:
        return False

    raw_loc = str(getattr(item, "location", None) or "")
    haystacks: list[str] = [raw_loc.lower()] if raw_loc else []
    elig = getattr(item, "eligibility", None)
    if elig is not None:
        phys = getattr(elig, "physical_location_country", None)
        if phys:
            haystacks.append(str(phys).lower())
        for country in getattr(elig, "allowed_residence_countries", None) or []:
            haystacks.append(str(country).lower())
        for region in getattr(elig, "allowed_regions", None) or []:
            haystacks.append(str(region).lower())

    if not haystacks:
        return False
    combined_low = " ".join(haystacks)

    for part in parts:
        part_low = part.lower()
        name_matched = bool(re.search(rf"(?<!\w){re.escape(part_low)}(?!\w)", combined_low))
        if name_matched:
            continue
        abbr = _US_STATE_TO_ABBR.get(part_low)
        if abbr and raw_loc and re.search(rf"(?<![A-Za-z]){abbr}(?![A-Za-z])", raw_loc):
            continue
        return False
    return True


def ambiguous_place_sql_clause(location_query: str, *, use_pg: bool) -> tuple[str, list[str]]:
    """Build a structured ``m.location`` pre-filter SQL predicate for Reading B candidate fetch."""
    parts = _split_location_parts(location_query)
    like_op = "ILIKE" if use_pg else "LIKE"
    clauses: list[str] = []
    params: list[str] = []
    for part in parts:
        part_low = part.lower()
        abbr = _US_STATE_TO_ABBR.get(part_low)
        sub_clauses = [f"m.location {like_op} ?"]
        params.append(f"%{part}%")
        if abbr:
            if use_pg:
                sub_clauses.append("m.location ~ ?")
                params.append(rf"(^|[^A-Za-z]){abbr}([^A-Za-z]|$)")
            else:
                sub_clauses.append("m.location LIKE ?")
                params.append(f"%{abbr}%")
        clauses.append("(" + " OR ".join(sub_clauses) + ")")
    if not clauses:
        return "1=0", []
    return "(" + " AND ".join(clauses) + ")", params


def dual_reading_relevance_tier(
    parsed_loc: ParsedQueryLocation,
    item: Any,
) -> tuple[int | None, RelevanceResult]:
    """
    Evaluate *item* under EITHER reading of bare ambiguous place words:
    - Reading A: all query tokens function as role/company terms in title or company.
    - Reading B: ambiguous place word(s) match structured location and remaining role tokens
      pass standard title-first relevance unchanged.
    """
    title = getattr(item, "title", "") or ""
    company = getattr(item, "company", None)
    alt = parsed_loc.ambiguous_place_reading
    if alt is None:
        return relevance_tier(parsed_loc.role_query, title, company=company)

    # Reading A: require ambiguous tokens themselves to appear in title or company terms
    # so specialization Tier 2d ("software") cannot pass unrelated cities without location match.
    tier_a, res_a = relevance_tier(parsed_loc.role_query, title, company=company)
    if tier_a is not None:
        title_and_company_terms = _extract_title_terms(title) | _extract_title_terms(company or "")
        if not all(tok in title_and_company_terms for tok in alt.ambiguous_tokens):
            tier_a = None

    # Reading B: match ambiguous token(s) against structured location, and score remaining role tokens.
    tier_b: int | None = None
    res_b: RelevanceResult | None = None
    if matches_ambiguous_place_location(item, alt.location):
        if alt.is_location_only:
            tier_b = 2
            res_b = RelevanceResult(
                level=RelevanceLevel.RELATED,
                score=0.75,
                matched_tokens=list(alt.ambiguous_tokens),
                reason=f"Location match for '{alt.location}'",
            )
        else:
            tier_b, res_b = relevance_tier(alt.role_query, title, company=company)

    if tier_a is not None and tier_b is not None:
        return (tier_a, res_a) if tier_a <= tier_b else (tier_b, res_b)  # type: ignore[return-value]
    if tier_a is not None:
        return (tier_a, res_a)
    if tier_b is not None and res_b is not None:
        return (tier_b, res_b)
    return (None, res_a)


def filter_and_rank_with_location_reading(
    parsed_loc: ParsedQueryLocation,
    listings: Sequence[T],
    *,
    mode: str | None = None,
    on_drop: Callable[[T, RelevanceResult], None] | None = None,
) -> list[T]:
    """Filter and rank *listings* supporting dual title-or-location reading for ambiguous places."""
    effective_mode = (mode if mode is not None else settings.relevance_mode).strip().lower()
    if effective_mode == "off" or not parsed_loc.role_query.strip():
        return list(listings)
    if parsed_loc.ambiguous_place_reading is None:
        return filter_and_rank_by_relevance(
            parsed_loc.role_query,
            listings,
            mode=effective_mode,
            on_drop=on_drop,
        )

    ranked: list[tuple[int, int, float, T]] = []
    for job in listings:
        tier, res = dual_reading_relevance_tier(parsed_loc, job)
        if tier is None:
            if on_drop is not None:
                on_drop(job, res)
            continue
        f_tier, f_ts = _freshness_tiebreak_key(job)
        ranked.append((tier, f_tier, f_ts, job))
    ranked.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
    return [entry[3] for entry in ranked]


def prepare_search_params_with_location(
    params: SearchParams,
) -> tuple[ParsedQueryLocation, SearchParams, SearchParams]:
    """
    Build ``(parsed_loc, monitored_params, live_filter_params)`` without mutating caller input.

    - ``monitored_params`` uses ``role_query`` (empty string for location-only searches)
      and ``effective_location``.
    - ``live_filter_params`` keeps a non-empty ``job_title`` when location-only so ATS /
      Nigerian scrapers can still form outbound queries while enforcing ``effective_location``.
    """
    parsed = extract_query_location(params.job_title, explicit_location=params.location)
    monitored_params = params.model_copy(
        update={
            "job_title": parsed.role_query,
            "location": parsed.effective_location,
        }
    )
    live_title = parsed.role_query if parsed.role_query else parsed.original_query
    live_filter_params = params.model_copy(
        update={
            "job_title": live_title,
            "location": parsed.effective_location,
        }
    )
    return parsed, monitored_params, live_filter_params
