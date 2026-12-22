"""PostgreSQL tsquery and ILIKE search plan builder for ``monitored_jobs``."""

from __future__ import annotations

import re
from typing import Any


def _esc_pg_token(tok: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_]", "", tok)


def _token_sql_variants(tok: str) -> list[str]:
    """Return surface variants for stemmed tokens (e.g. 'security' -> ['security', 'securities'])."""
    variants = [tok]
    if len(tok) > 3 and tok.endswith("y") and tok[-2] not in "aeiou":
        variants.append(tok[:-1] + "ies")
    return variants


def _related_role_pg_clauses(query: str) -> list[str]:
    """Return Postgres tsquery clauses mirroring Tier 2d specialization clusters."""
    norm = re.sub(r"[^\w\s]", " ", query.lower()).strip()
    norm = re.sub(r"\s+", " ", norm)
    if not norm:
        return []

    def _has_phrase(phrase: str) -> bool:
        return bool(re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", norm))

    clauses: list[str] = []
    if any(_has_phrase(q) for q in ("full stack", "fullstack", "software", "web developer", "developer")):
        clauses.extend(
            [
                "frontend:*",
                "(front:* & end:*)",
                "backend:*",
                "(back:* & end:*)",
                "developer:*",
                "android:*",
                "ios:*",
                "(platform:* & engineer:*)",
                "(systems:* & engineer:*)",
            ]
        )
    if any(_has_phrase(q) for q in ("machine learning", "ml", "ai", "artificial intelligence")):
        clauses.extend(
            [
                "(computer:* & vision:*)",
                "nlp:*",
                "(data:* & scientist:*)",
                "(deep:* & learning:*)",
                "(ai:* & engineer:*)",
                "(ai:* & systems:*)",
                "(machine:* & learning:*)",
            ]
        )
    if any(
        _has_phrase(q)
        for q in ("devops", "sre", "site reliability", "infrastructure", "platform engineer", "cloud engineer")
    ):
        clauses.extend(
            [
                "devops:*",
                "sre:*",
                "(site:* & reliability:*)",
                "infrastructure:*",
                "(platform:* & engineer:*)",
                "(cloud:* & engineer:*)",
                "kubernetes:*",
            ]
        )
    return list(dict.fromkeys(clauses))


def build_monitored_search_plan(
    query: str,
    query_units: list[tuple[str, tuple[str, ...]]],
    *,
    relevance_active: bool,
) -> dict[str, Any]:
    """Build PostgreSQL ordering, GIN tsquery expressions, and ILIKE fallback clauses."""
    clean_words = (
        []
        if relevance_active
        else [
            w
            for w in re.sub(r"[^\w\s-]", " ", query).split()
            if len(w) > 1 and not w.isdigit()
        ]
    )

    title_order_sql = "m.first_discovered_at DESC"
    title_order_params: list[Any] = []
    if relevance_active and query_units:
        score_terms: list[str] = []
        for idx_u, (collapsed, parts) in enumerate(query_units):
            unit_pats: list[str] = []
            for base_tok in [collapsed] + [p for p in parts if len(p) > 1]:
                for var in _token_sql_variants(base_tok):
                    if var not in unit_pats:
                        unit_pats.append(var)
            if idx_u + 1 < len(query_units) and len(parts) == 1 and len(query_units[idx_u + 1][1]) == 1:
                joined = f"{collapsed}{query_units[idx_u + 1][0]}"
                for var in _token_sql_variants(joined):
                    if var not in unit_pats:
                        unit_pats.append(var)
            conds = []
            for pat_tok in unit_pats:
                conds.append(
                    "REPLACE(REPLACE(m.title, '-', ''), ' ', '') ILIKE ? "
                    "OR REPLACE(REPLACE(m.company_name, '-', ''), ' ', '') ILIKE ?"
                )
                pat = f"%{pat_tok}%"
                title_order_params.extend([pat, pat])
            score_terms.append(f"(CASE WHEN ({' OR '.join(conds)}) THEN 1 ELSE 0 END)")
        if score_terms:
            title_order_sql = f"({' + '.join(score_terms)}) DESC, m.first_discovered_at DESC"

    def _pg_or_variants(tok: str) -> str:
        vars_pg = [_esc_pg_token(v) for v in _token_sql_variants(tok) if _esc_pg_token(v)]
        if not vars_pg:
            return ""
        if len(vars_pg) == 1:
            return f"{vars_pg[0]}:*"
        return "(" + " | ".join(f"{v}:*" for v in vars_pg) + ")"

    pg_tsquery = ""
    pg_or_tsquery = ""
    if relevance_active and query_units:
        pg_clauses: list[str] = []
        pg_unit_clauses: list[str] = []
        for u_collapsed, u_parts in query_units:
            u_c_pg = _pg_or_variants(u_collapsed)
            if len(u_parts) > 1:
                u_p_pg = [_pg_or_variants(p) for p in u_parts if _pg_or_variants(p)]
                if u_c_pg and len(u_p_pg) > 1:
                    pg_unit_clauses.append(f"({u_c_pg} | ({' & '.join(u_p_pg)}))")
                elif u_c_pg:
                    pg_unit_clauses.append(u_c_pg)
            elif u_c_pg:
                pg_unit_clauses.append(u_c_pg)
        if len(pg_unit_clauses) >= 2:
            combined_or = list(dict.fromkeys([*pg_unit_clauses, *_related_role_pg_clauses(query)]))
            pg_or_tsquery = " | ".join(combined_or)

        idx_u = 0
        while idx_u < len(query_units):
            collapsed, parts = query_units[idx_u]
            c_pg = _pg_or_variants(collapsed)
            if len(parts) > 1:
                p_pg = [_pg_or_variants(p) for p in parts if _pg_or_variants(p)]
                if c_pg and len(p_pg) > 1:
                    pg_clauses.append(f"({c_pg} | ({' & '.join(p_pg)}))")
                elif c_pg:
                    pg_clauses.append(c_pg)
                idx_u += 1
            elif idx_u + 1 < len(query_units) and len(query_units[idx_u + 1][1]) == 1:
                nxt = query_units[idx_u + 1][0]
                n_pg = _pg_or_variants(nxt)
                j_pg = _pg_or_variants(f"{collapsed}{nxt}")
                if c_pg and n_pg and j_pg:
                    pg_clauses.append(f"(({c_pg} & {n_pg}) | {j_pg})")
                    idx_u += 2
                else:
                    if c_pg:
                        pg_clauses.append(c_pg)
                    idx_u += 1
            else:
                if c_pg:
                    pg_clauses.append(c_pg)
                idx_u += 1
        pg_tsquery = " & ".join(pg_clauses)
    elif clean_words:
        pg_tokens = [tok for w in clean_words if (tok := _esc_pg_token(w))]
        pg_tsquery = " & ".join(f"{tok}:*" for tok in pg_tokens)

    def _word_like(word: str) -> tuple[str, list[str]]:
        exprs: list[str] = []
        w_params: list[str] = []
        for var in _token_sql_variants(word):
            pat = f"%{var}%"
            exprs.append("(m.title ILIKE ? OR m.company_name ILIKE ? OR m.description ILIKE ?)")
            w_params.extend([pat, pat, pat])
        if len(exprs) == 1:
            return exprs[0], w_params
        return "(" + " OR ".join(exprs) + ")", w_params

    like_clauses: list[str] = []
    like_params: list[str] = []
    compound_clauses: list[str] = []
    compound_params: list[str] = []
    if relevance_active:
        idx_u = 0
        while idx_u < len(query_units):
            collapsed, parts = query_units[idx_u]
            comp_exprs: list[str] = []
            for var in _token_sql_variants(collapsed):
                c_pat = f"%{var}%"
                comp_exprs.append(
                    "REPLACE(REPLACE(m.title, '-', ''), ' ', '') ILIKE ? "
                    "OR REPLACE(REPLACE(m.company_name, '-', ''), ' ', '') ILIKE ?"
                )
                compound_params.extend([c_pat, c_pat])
            compound_clauses.append("(" + " OR ".join(comp_exprs) + ")")
            if len(parts) > 1:
                c_expr, c_p = _word_like(collapsed)
                p_exprs, p_params = [], []
                for part in parts:
                    pe, pp = _word_like(part)
                    p_exprs.append(pe)
                    p_params.extend(pp)
                like_clauses.append(f"({c_expr} OR ({' AND '.join(p_exprs)}))")
                like_params.extend(c_p + p_params)
                idx_u += 1
            elif idx_u + 1 < len(query_units) and len(query_units[idx_u + 1][1]) == 1:
                e1, p1 = _word_like(collapsed)
                e2, p2 = _word_like(query_units[idx_u + 1][0])
                ej, pj = _word_like(f"{collapsed}{query_units[idx_u + 1][0]}")
                like_clauses.append(f"(({e1} AND {e2}) OR {ej})")
                like_params.extend(p1 + p2 + pj)
                idx_u += 2
            else:
                e1, p1 = _word_like(collapsed)
                like_clauses.append(e1)
                like_params.extend(p1)
                idx_u += 1
    else:
        for w in clean_words:
            e1, p1 = _word_like(w)
            like_clauses.append(e1)
            like_params.extend(p1)

    return {
        "has_terms": bool(query_units) if relevance_active else bool(clean_words),
        "title_order_sql": title_order_sql,
        "title_order_params": title_order_params,
        "pg_tsquery": pg_tsquery,
        "pg_or_tsquery": pg_or_tsquery,
        "like_clauses": like_clauses,
        "like_params": like_params,
        "compound_clauses": compound_clauses,
        "compound_params": compound_params,
    }
