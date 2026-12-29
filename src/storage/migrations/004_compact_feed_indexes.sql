-- Migration 004: Compact Feed Indexes & Category/Seniority Columns.
-- Idempotent PostgreSQL migration for instant live-feed filtering with zero description egress.

ALTER TABLE monitored_jobs ADD COLUMN IF NOT EXISTS category TEXT;
ALTER TABLE monitored_jobs ADD COLUMN IF NOT EXISTS seniority TEXT;

CREATE INDEX IF NOT EXISTS idx_monitored_jobs_feed
  ON monitored_jobs (status, first_discovered_at DESC)
  WHERE status = 'active';

CREATE INDEX IF NOT EXISTS idx_monitored_jobs_active_cat
  ON monitored_jobs (category, work_model, first_discovered_at DESC)
  WHERE status = 'active';

CREATE INDEX IF NOT EXISTS idx_monitored_jobs_active_seniority
  ON monitored_jobs (seniority, first_discovered_at DESC)
  WHERE status = 'active';
