-- Migration 001: Add narrow title/company search vector and partial GIN index on monitored_jobs.
-- Apply manually after explicit approval; never run automatically against an existing production database.
-- IMPORTANT: Run each statement individually in autocommit mode (outside BEGIN/COMMIT).
-- CREATE INDEX CONCURRENTLY cannot execute inside a transaction block.

SET lock_timeout = '15s';

ALTER TABLE monitored_jobs
ADD COLUMN IF NOT EXISTS title_search_vector tsvector GENERATED ALWAYS AS (
    to_tsvector(
        'simple',
        coalesce(title, '') || ' ' ||
        coalesce(company_name, '') || ' ' ||
        replace(coalesce(title, ''), '-', '') || ' ' ||
        replace(coalesce(company_name, ''), '-', '')
    )
) STORED;

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_monitored_jobs_title_search_vec
    ON monitored_jobs USING GIN (title_search_vector)
    WHERE status = 'active';

ANALYZE monitored_jobs;
