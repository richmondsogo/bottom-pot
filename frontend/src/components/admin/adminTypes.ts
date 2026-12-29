export type AdminSectionId =
  | 'overview'
  | 'boards'
  | 'jobs'
  | 'companies'
  | 'reports'
  | 'controls'
  | 'audit';

export type BoardStatusTab = 'all' | 'due' | 'failing' | 'paused';
export type BoardSortKey = 'failures' | 'jobs' | 'name' | 'stale';

export type JobStatusTab = 'all' | 'active' | 'flagged_review' | 'closed';
export type JobWorkModelFilter = '' | 'remote' | 'hybrid' | 'onsite' | 'unstated';
export type JobEnrichmentFilter =
  | ''
  | 'published'
  | 'hydrated'
  | 'in_batch'
  | 'retryable'
  | 'dead_letter'
  | 'untracked';
export type JobSortKey = 'checked' | 'posted' | 'company' | 'title';
export type JobCategoryFilter =
  | ''
  | 'engineering'
  | 'data_ai'
  | 'design'
  | 'product'
  | 'operations'
  | 'marketing_sales'
  | 'finance'
  | 'other';
export type JobHygieneFilter =
  | ''
  | 'hollow'
  | 'leaked'
  | 'unknown'
  | 'eligible'
  | 'restricted';

export interface BoardTabCounts {
  all: number;
  due: number;
  failing: number;
  paused: number;
}

export interface HealthSummary {
  healthy: boolean;
  total_active_jobs: number;
  hydrated_jobs: number;
  hydration_pct: number;
  eligibility_resolved_count?: number;
  eligibility_unknown_count?: number;
  eligibility_resolved_pct?: number;
  eligibility_actionable_pct?: number;
  work_model_filled_count?: number;
  work_model_filled_pct?: number;
  hollow_shells_count?: number;
  leaked_chrome_count?: number;
  avg_row_kb?: number;
  category_counts?: Record<string, number>;
  slug_indexer_last_run?: { ran_at?: number; summary?: string } | null;
  llm_verified_count?: number;
  total_boards: number;
  due_boards: number;
  failing_boards_count?: number;
  db_size_bytes?: number;
  db_size_mb?: number;
  db_limit_mb?: number;
  db_usage_pct?: number;
  auto_discovery_paused?: boolean;
  auto_discovery_pause_reason?: string | null;
  auto_discovery_board_cap?: number;
  auto_discovery_db_pct_cap?: number;
  jobs_by_source: Record<string, number>;
  boards_by_source?: Record<string, number>;
  polled_boards_by_source?: Record<string, number>;
  zero_job_alarms: string[];
  mtd_gemini_spend_usd: number;
  month_cap_usd: number;
  day_gemini_spend_usd: number;
  day_cap_usd: number;
  thoughts_token_count: number;
  publish_gate_rejections: number;
  ghost_risk_count: number;
  open_reports_count: number;
  blocked_companies_count: number;
  fx_currencies_count: number;
  fx_last_synced_at: number;
  gemini_configured: boolean;
}

export interface BoardRow {
  id: number;
  company_name: string;
  company_slug: string;
  ats_provider: string;
  board_token: string;
  board_url: string;
  verification_status: string;
  monitoring_capability: string;
  last_successful_check: number | null;
  next_scheduled_check: number | null;
  failure_count: number;
  active_job_count: number;
  is_due: boolean;
}

export interface AdminJobRow {
  job_id: string;
  provider: string;
  company: string;
  title: string;
  location: string;
  work_model: string;
  salary: string;
  status: string;
  posted_at: string;
  first_discovered_at: number;
  last_checked_at: number;
  eligibility: string;
  llm_checked: boolean;
  enrichment_state: string;
  category?: string | null;
  seniority?: string | null;
  desc_len?: number;
}

export interface AdminJobDetail {
  job_id: string;
  provider: string;
  company: string;
  title: string;
  location: string;
  work_model: string;
  salary: string;
  status: string;
  source_url: string;
  posted_at: string;
  first_discovered_at: number;
  last_checked_at: number;
  description_preview: string;
  canonical: Record<string, unknown>;
}

export interface CompanyRow {
  slug: string;
  canonical_name: string;
  domain: string | null;
  ats_provider: string | null;
  sponsor_rate: number;
  remote_rate: number;
  ghost_rate?: number;
  active_job_count: number;
  is_blocked: boolean;
}

export interface ReportRow {
  job_id: string;
  status: string;
  report_count: number;
  latest_reason: string;
  latest_details: string;
  last_reported_at: number;
  title: string;
  company: string;
  job_status: string;
}

export interface RuntimeConfig {
  enforce_hard_publish_gate: boolean;
  gemini_free_tier_mode: boolean;
  gemini_model: string;
  gemini_fallback_models: string;
  gemini_free_call_interval_seconds: number;
  gemini_free_max_calls_per_run: number;
  gemini_monthly_budget_usd: number;
  gemini_daily_budget_usd: number;
  auto_discovery_max_boards?: number;
  auto_discovery_max_db_usage_pct?: number;
  per_board_max_active_jobs?: number;
  simplify_jobs_enabled: boolean;
  stapply_parquet_enabled: boolean;
  universal_feeds_enabled: boolean;
  serper_mode: 'fallback' | 'live' | 'cache_only';
  relevance_mode: 'filter' | 'off';
  block_ai_training_crawlers: boolean;
  gemini_configured: boolean;
  google_indexing_configured: boolean;
  indexnow_configured: boolean;
  discord_configured: boolean;
  telegram_configured: boolean;
}

export interface FxRateRow {
  currency: string;
  usd_per_unit: number;
  source: string;
  updated_at: number;
}

export interface AuditEntry {
  id: string;
  created_at: number;
  action: string;
  target: string;
  summary: string;
}

export function formatRelativeTs(ts: number | null | undefined): string {
  if (!ts || ts <= 0) return 'Never';
  const diffSec = Math.max(0, Math.floor(Date.now() / 1000 - ts));
  if (diffSec < 60) return `${diffSec}s ago`;
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`;
  return `${Math.floor(diffSec / 86400)}d ago`;
}
