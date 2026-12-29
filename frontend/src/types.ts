export interface StructuredSalary {
  minimum?: number | null;
  maximum?: number | null;
  currency?: string | null;
  period?: string | null;
  raw_text?: string | null;
  source?: string | null;
}

export type JobSalary = StructuredSalary | string | null;

export interface EligibilityFact {
  dimension: string;
  value: string;
  raw_snippet?: string | null;
  method?: string | null;
  provider_field_name?: string | null;
}

export type EligibilityStatus =
  | 'eligible'
  | 'likely_open'
  | 'likely_restricted'
  | 'restricted'
  | 'unknown';

export type EligibilityFilterMode =
  | ''
  | 'eligible_or_likely'
  | 'eligible_and_unknown'
  | 'eligible'
  | 'likely_open'
  | 'likely_restricted'
  | 'unknown'
  | 'restricted';

export type FeedCategoryId =
  | 'all'
  | 'engineering'
  | 'data_ai'
  | 'design'
  | 'product'
  | 'ops_growth'
  | 'intern_junior'
  | 'saved';

export interface FeedFacets {
  categories: Record<string, number>;
  work_models: Record<string, number>;
  total_active_jobs: number;
  total_active_boards: number;
}

export interface ApplicantEligibilityAssessment {
  applicant_country_code: string;
  applicant_country_name: string;
  status: EligibilityStatus;
  reason?: string | null;
  work_arrangement?: 'remote' | 'hybrid' | 'onsite' | 'unknown' | string;
  summary_label?: string | null;
}

export interface JobEligibility {
  classification?: string | null;
  physical_location_country?: string | null;
  physical_location_country_code?: string | null;
  allowed_residence_countries?: string[] | null;
  allowed_country_codes?: string[] | null;
  excluded_residence_countries?: string[] | null;
  excluded_country_codes?: string[] | null;
  allowed_regions?: string[] | null;
  excluded_regions?: string[] | null;
  residence_restriction_confirmed?: boolean | null;
  global_remote_explicit?: boolean | null;
  pan_regional_remote_confirmed?: boolean | null;
  hybrid_attendance_confirmed?: boolean | null;
  citizenship_requirements?: string[] | null;
  security_clearance_required?: string | null;
  work_authorization_required?: string[] | null;
  visa_sponsorship_status?: 'available' | 'not_available' | 'conditional' | 'case_by_case' | 'undisclosed' | string | null;
  payroll_requirements?: string[] | null;
  relocation_required?: boolean | null;
  relocation_assistance?: boolean | null;
  employment_arrangement?: 'employee' | 'contractor' | 'eor' | string | null;
  timezone_requirements?: string | null;
  evidence_url?: string | null;
  evidence_excerpt?: string | null;
  source?: string | null;
  confidence?: number | null;
  verified_at?: string | null;
  objective_scope_label?: string | null;
  applicant_assessment?: ApplicantEligibilityAssessment | null;
  nigeria_eligible?: boolean | null;
  nigeria_eligibility_reason?: string | null;
  us_benefits_clues?: boolean | null;
  local_currency_code?: string | null;
  global_friendly_clues?: boolean | null;
  likely_country_lock?: string | null;
  facts?: EligibilityFact[];
}

export interface EligibilityDisplay {
  applicantCountryCode: string | null;
  applicantCountryName: string | null;
  status: EligibilityStatus | null;
  statusLabel: string | null;
  nigeriaStatusLabel: string | null;
  scopeLabel: string | null;
  combinedLabel: string | null;
  reason: string | null;
  evidenceExcerpt: string | null;
  evidenceUrl: string | null;
  items: Array<{ label: string; value: string }>;
}

export type FreshnessTier = 'fresh' | 'recent' | 'stale' | 'evergreen';

export interface JobListing {
  id: string;
  title: string;
  company: string;
  company_slug?: string | null;
  company_logo_url?: string | null;
  company_domain?: string | null;
  location?: string | null;
  raw_location?: string | null;
  is_remote?: boolean | null;
  work_model?: 'remote' | 'hybrid' | 'in_person' | string | null;
  work_model_source?: string | null;
  work_model_evidence?: string | null;
  work_model_inferred?: boolean | null;
  raw_workplace_type?: string | null;
  employment_type?: 'full_time' | 'part_time' | 'contract' | 'internship' | string | null;
  salary?: JobSalary;
  description?: string | null;
  requirements?: string | null;
  summary?: string | null;
  department?: string | null;
  category?: string | null;
  seniority?: string | null;
  posted_at?: string | null;
  scraped_at?: string | null;
  first_seen_at?: string | null;
  last_verified_at?: string | null;
  freshness?: FreshnessTier | null;
  apply_url: string;
  source_url: string;
  canonical_path?: string | null;
  provider: string;
  data_source: string;
  query_used?: string | null;
  ats_source?: string | null;
  source_record_id?: string | null;
  aliases?: string[];
  confidence?: number | null;
  description_ok?: boolean | null;
  eligibility?: JobEligibility | null;
  field_evidence?: Array<{
    field: string;
    normalized_value?: unknown;
    raw_value: unknown;
    method: string;
    provider?: string | null;
    source_url?: string | null;
    provider_field_name?: string | null;
    validation_status?: string;
    confidence_score?: number | null;
    reason?: string | null;
  }> | null;
}

export interface NormalizedJob extends JobListing {
  displayTitle: string;
  displayCompany: string;
  companyIsModified?: boolean;
  rawCompany: string;
  displayLocation: string;
  displaySalary: string;
  displayEmployment: string;
  displayLocationType: string;
  displayWorkModel: string | null;
  displayPostedDate: string;
  relativePostedDate: string;
  postingDateIso: string;
  postingDateFull: string;
  freshnessTier: FreshnessTier | 'unknown';
  ageBadgeLabel: string;
  ageDays: number | null;
  displayEligibility: EligibilityDisplay | null;
}

export interface ProviderOutcomeSummary {
  counts: Record<string, number>;
  partial: boolean;
}

export interface DoneMetrics {
  total: number;
  search_time_ms?: number;
  serper_queries_used?: number;
  serper_calls?: number;
  serper_cache_hits?: number;
  pages_fetched?: number;
  dropped_count?: Record<string, number>;
  budget_exhausted?: boolean;
  message?: string | null;
  providers_searched?: string[];
  providers_skipped?: string[];
  cached?: boolean;
  incomplete?: boolean;
  partial?: boolean;
  provider_outcomes?: Record<string, ProviderOutcomeSummary>;
}

export interface SearchParams {
  keywords: string;
  location: string;
  workModel: string;
  postAge: string;
}

export type SortField = 'title' | 'company' | 'salary' | 'date' | null;

export interface ColumnDef {
  id: string;
  label: string;
  defaultWidth: number;
  sortField?: SortField;
}

