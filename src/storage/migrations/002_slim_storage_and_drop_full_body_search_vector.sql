-- Migration 002: Slim monitored_jobs & url_cache storage and drop legacy full-body search_vector.
-- PREREQUISITE: Migration 001 (title_search_vector + idx_monitored_jobs_title_search_vec) MUST already be applied,
-- and the deployed application MUST include the slim canonical_json reader before applying this migration.
-- Apply manually after explicit approval; never run automatically against an existing production database.
-- IMPORTANT: Run each statement individually in autocommit mode (outside BEGIN/COMMIT).
-- DROP/CREATE INDEX CONCURRENTLY and VACUUM FULL cannot execute inside a transaction block.

SET lock_timeout = '15s';

-- 1. Drop legacy full-body GIN index and generated column (~50 MB reclaimed after VACUUM FULL).
DROP INDEX CONCURRENTLY IF EXISTS idx_monitored_jobs_search_vec;
ALTER TABLE monitored_jobs DROP COLUMN IF EXISTS search_vector;

-- 2. Clear unused source_evidence and strip duplicated description/requirements/field_evidence/volatile timestamps
--    from canonical_json (description & requirements remain in their dedicated SQL columns).
UPDATE monitored_jobs
SET
    source_evidence = NULL,
    canonical_json = (
        canonical_json::jsonb
        - 'description'
        - 'requirements'
        - 'field_evidence'
        - 'scraped_at'
        - 'first_seen_at'
        - 'last_verified_at'
        - 'freshness'
    )::text
WHERE source_evidence IS NOT NULL
   OR (
       canonical_json IS NOT NULL
       AND (
           canonical_json::jsonb ? 'description'
           OR canonical_json::jsonb ? 'requirements'
           OR canonical_json::jsonb ? 'field_evidence'
           OR canonical_json::jsonb ? 'scraped_at'
       )
   );

-- 3. Purge expired url_cache/serper_cache rows and monitored-job duplicates from url_cache.
DELETE FROM url_cache WHERE expires_at <= EXTRACT(EPOCH FROM NOW());
DELETE FROM url_cache WHERE url IN (SELECT source_url FROM monitored_jobs);
DELETE FROM serper_cache WHERE expires_at <= EXTRACT(EPOCH FROM NOW());

-- 4. Index expires_at for fast periodic pruning during board-monitor runs.
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_url_cache_expires_at ON url_cache (expires_at);
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_serper_cache_expires_at ON serper_cache (expires_at);

-- 5. Physically reclaim TOAST and heap space (takes a brief ACCESS EXCLUSIVE lock per table; ~2-5s on ~20k rows).
VACUUM FULL monitored_jobs;
VACUUM FULL url_cache;

ANALYZE monitored_jobs;
ANALYZE url_cache;
ANALYZE serper_cache;
