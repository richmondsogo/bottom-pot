"""
Query location extraction for role-plus-location searches.

Separates unambiguous geographic location tokens (for example ``"Accountant Lagos"``
or ``"Software Engineer London"``) from role keywords prior to title-first relevance
scoring, while preserving ambiguous place/role/person names unless explicitly framed
with a location preposition alongside remaining role terms.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from src.core.countries import (
    COUNTRY_ALIASES,
    COUNTRY_NAME_TO_ISO2,
    ISO2_TO_COUNTRY,
    REGION_ALIASES,
)
from src.core.models import SearchParams
from src.discovery.query_builder import NIGERIAN_LOCATION_KEYWORDS
from src.extraction.eligibility_extractor import (
    _CANADIAN_PROVINCE_TOKENS,
    _MAJOR_CITY_TO_COUNTRY_CODE,
)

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
class ParsedQueryLocation:
    """Result of separating location constraints from free-text role query strings."""

    original_query: str
    role_query: str
    extracted_location: str | None
    effective_location: str | None
    is_location_only: bool = False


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

    return ParsedQueryLocation(
        original_query=raw_query,
        role_query=role_query,
        extracted_location=extracted_location,
        effective_location=effective_location,
        is_location_only=is_location_only,
    )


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
