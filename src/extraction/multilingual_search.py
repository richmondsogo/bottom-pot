"""Multilingual accent-folding (unaccent) and typo-tolerant trigram scoring ($0).

Complements Neon Postgres ``pg_trgm`` + ``unaccent`` + weighted ``tsvector``
(Migration 003) so French/German accents (``infirmière`` vs ``infirmier``,
``München`` vs ``munchen``) and typos (``frontned`` vs ``frontend``) work
cleanly alongside PostgreSQL ``pg_trgm`` + ``unaccent``.
"""

from __future__ import annotations

import re
import unicodedata

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

TITLE_WEIGHT = 5.0
COMPANY_WEIGHT = 3.0
REQUIREMENTS_WEIGHT = 1.0


def fold_accents(text: str | None) -> str:
    """Normalize Unicode accents/diacritics to lowercase ASCII (Postgres ``unaccent`` equivalent)."""
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", ascii_only).strip().lower()


def _tokenize(text: str | None) -> list[str]:
    folded = fold_accents(text)
    return [tok for tok in _NON_ALNUM_RE.split(folded) if len(tok) >= 2]


def trigrams(text: str) -> set[str]:
    """Generate Postgres ``pg_trgm``-style padded 3-grams for a single normalized token."""
    clean = _NON_ALNUM_RE.sub("", fold_accents(text))
    if not clean:
        return set()
    padded = f"  {clean} "
    return {padded[i : i + 3] for i in range(len(padded) - 2)}


def trigram_similarity(a: str, b: str) -> float:
    """Jaccard similarity over 3-grams (matches Postgres ``similarity(a, b)``)."""
    ta = trigrams(a)
    tb = trigrams(b)
    if not ta or not tb:
        return 0.0
    inter = len(ta & tb)
    union = len(ta | tb)
    return inter / union if union else 0.0


def _field_match_score(query_tokens: list[str], field_text: str | None) -> float:
    if not query_tokens or not field_text:
        return 0.0
    field_tokens = _tokenize(field_text)
    if not field_tokens:
        return 0.0

    total = 0.0
    for qtok in query_tokens:
        best = 0.0
        for ftok in field_tokens:
            if qtok == ftok:
                best = 1.0
                break
            if len(qtok) >= 4 and (ftok.startswith(qtok) or qtok.startswith(ftok)):
                # Accent-folded stem match (e.g. "infirmier" <-> "infirmiere")
                ratio = min(len(qtok), len(ftok)) / max(len(qtok), len(ftok))
                best = max(best, 0.85 * ratio)
            elif len(qtok) >= 4 and abs(len(qtok) - len(ftok)) <= 2:
                sim = trigram_similarity(qtok, ftok)
                if sim >= 0.30:
                    best = max(best, sim)
        total += best
    return total / len(query_tokens)


def weighted_multilingual_score(
    query: str,
    *,
    title: str | None,
    company: str | None = None,
    requirements: str | None = None,
) -> float:
    """Weighted multilingual/typo score: title (5x) > company (3x) > requirements (1x)."""
    q_tokens = _tokenize(query)
    if not q_tokens:
        return 0.0
    t_score = _field_match_score(q_tokens, title) * TITLE_WEIGHT
    c_score = _field_match_score(q_tokens, company) * COMPANY_WEIGHT
    r_score = _field_match_score(q_tokens, requirements) * REQUIREMENTS_WEIGHT
    return round(t_score + c_score + r_score, 4)
