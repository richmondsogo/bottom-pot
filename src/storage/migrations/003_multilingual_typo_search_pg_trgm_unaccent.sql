-- Migration 003: Multilingual & Typo-Tolerant Search (pg_trgm + unaccent + weighted tsvector).
-- Enables Neon's built-in pg_trgm and unaccent extensions ($0) alongside a weighted
-- search vector (title 5x [A] > company 3x [B] > requirements 1x [C]) and trigram GIN indexes.
-- Run each statement outside a transaction block when creating CONCURRENTLY indexes.

CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS unaccent;

-- Immutable wrapper required for generated columns and functional GIN indexes in PostgreSQL.
CREATE OR REPLACE FUNCTION bp_unaccent(text)
RETURNS text
LANGUAGE sql
IMMUTABLE
PARALLEL SAFE
STRICT
AS $$
  SELECT public.unaccent('public.unaccent'::regdictionary, $1);
$$;

-- Weighted multilingual tsvector using 'simple' config (works across EN, FR, DE, ES, etc.):
--   A (weight 1.0 -> 5x relative) : title
--   B (weight 0.6 -> 3x relative) : company_name
--   C (weight 0.2 -> 1x relative) : requirements
ALTER TABLE monitored_jobs
  ADD COLUMN IF NOT EXISTS weighted_search_vector tsvector
  GENERATED ALWAYS AS (
    setweight(to_tsvector('simple', bp_unaccent(coalesce(title, ''))), 'A') ||
    setweight(to_tsvector('simple', bp_unaccent(coalesce(company_name, ''))), 'B') ||
    setweight(to_tsvector('simple', bp_unaccent(coalesce(requirements, ''))), 'C')
  ) STORED;

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_monitored_jobs_weighted_search_vec
  ON monitored_jobs USING GIN (weighted_search_vector);

-- Trigram GIN indexes for typo tolerance ("frontned" -> "frontend") and accent-folded prefixes.
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_monitored_jobs_title_trgm
  ON monitored_jobs USING GIN (lower(bp_unaccent(coalesce(title, ''))) gin_trgm_ops);

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_monitored_jobs_company_trgm
  ON monitored_jobs USING GIN (lower(bp_unaccent(coalesce(company_name, ''))) gin_trgm_ops);

ANALYZE monitored_jobs;
