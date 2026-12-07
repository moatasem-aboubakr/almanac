/*
 * Response and request shapes of the Almanac HTTP API (docs/architecture/API.md).
 * Dates are `YYYY-MM-DD` strings (weeks are named by their Monday); timestamps are ISO 8601 UTC strings.
 */

export type ISODate = string;
export type Timestamp = string;

export type Role = "owner" | "admin" | "analyst" | "viewer";
export type InvitableRole = Exclude<Role, "owner">;
export type PlanId = "free" | "team" | "business";
export type BillingStatus = "none" | "active" | "past_due" | "canceled";
export type Permission =
  | "read"
  | "write_data"
  | "manage_members"
  | "manage_api_keys"
  | "manage_settings"
  | "view_audit"
  | "view_billing"
  | "manage_billing"
  | "delete_org";

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export interface Accepted {
  status: string;
}

// --- accounts -------------------------------------------------------------------------------------

export interface RegisterRequest {
  email: string;
  password: string;
  display_name: string;
}

export interface LoginRequest {
  email: string;
  password: string;
}

export interface LoginResponse {
  mfa_required: boolean;
  csrf_token: string;
}

export interface SessionUser {
  id: string;
  email: string;
  display_name: string;
  mfa_enabled: boolean;
  recovery_codes_remaining: number;
}

export interface OrgSummary {
  slug: string;
  name: string;
  role: Role;
  plan: PlanId;
}

export interface Session {
  user: SessionUser;
  organizations: OrgSummary[];
  csrf_token: string;
}

export interface AccountSession {
  id: string;
  created_at: Timestamp;
  last_seen_at: Timestamp;
  ip_address: string | null;
  user_agent: string | null;
  current: boolean;
}

export interface MfaSetup {
  secret: string;
  otpauth_uri: string;
}

export interface RecoveryCodes {
  recovery_codes: string[];
}

// --- organizations ----------------------------------------------------------------------------------

export interface PlanLimits {
  max_skus: number;
  runs_per_month: number;
  max_members: number;
  max_api_keys: number;
}

export interface OrgUsage {
  skus: number;
  runs_this_month: number;
  members: number;
  pending_invitations: number;
  api_keys: number;
}

export interface Organization {
  id: string;
  slug: string;
  name: string;
  plan: PlanId;
  billing_status: BillingStatus;
  role: Role | null;
  permissions: Permission[];
  default_service_level: number;
  default_lead_time_weeks: number;
  default_review_period_weeks: number;
  forecast_horizon_weeks: number;
  currency: string;
  limits: PlanLimits;
  usage: OrgUsage;
  created_at: Timestamp;
}

export interface OrgSettingsUpdate {
  name?: string;
  default_service_level?: number;
  default_lead_time_weeks?: number;
  default_review_period_weeks?: number;
  forecast_horizon_weeks?: number;
  currency?: string;
}

export interface CreatedOrg {
  slug: string;
}

export interface Member {
  user_id: string;
  email: string;
  display_name: string;
  role: Role;
  joined_at: Timestamp;
}

export interface Invitation {
  id: string;
  email: string;
  role: InvitableRole;
  created_at: Timestamp;
  expires_at: Timestamp;
}

export interface InvitationPreview {
  org_name: string;
  role: InvitableRole;
  email: string;
  expires_at: Timestamp;
}

export type ApiKeyScope = "read" | "write";

export interface ApiKey {
  id: string;
  name: string;
  prefix: string;
  scope: ApiKeyScope;
  created_at: Timestamp;
  last_used_at: Timestamp | null;
  expires_at: Timestamp | null;
  revoked_at: Timestamp | null;
}

export interface ApiKeyCreated extends ApiKey {
  secret: string;
}

export interface ApiKeyCreateRequest {
  name: string;
  scope: ApiKeyScope;
  expires_in_days?: number;
}

export interface AuditEvent {
  id: string;
  action: string;
  actor_user_id: string | null;
  actor_email: string | null;
  actor_api_key_id: string | null;
  target_type: string | null;
  target_id: string | null;
  ip_address: string | null;
  details: Record<string, unknown>;
  created_at: Timestamp;
}

// --- data ---------------------------------------------------------------------------------------------

export type UploadKind = "sales" | "catalog";
export type UploadStatus = "pending" | "processing" | "completed" | "failed";
export type IssueSeverity = "error" | "warning" | "info";

/** Where an issue was seen: usually a row number (counting the header as row 1) and what was wrong there. */
export interface IssueExample {
  row?: number | null;
  message?: string;
  [key: string]: unknown;
}

export interface UploadIssue {
  severity: IssueSeverity;
  code: string;
  message: string;
  count: number;
  examples: IssueExample[];
}

export type SalesLayout = "order_lines" | "daily_totals" | "weekly_totals";

export interface SalesReport {
  layout: SalesLayout | null;
  rows_read: number;
  rows_used: number;
  skus: number;
  date_from: ISODate | null;
  date_to: ISODate | null;
  weeks_complete: number;
  cleaning: Record<string, number>;
  /** Plain-language remarks about how the file was read; returned in addition to API.md's fields. */
  notes?: string[];
  issues: UploadIssue[];
}

export interface CatalogReport {
  rows_read: number;
  skus_created: number;
  skus_updated: number;
  issues: UploadIssue[];
}

export interface Upload {
  id: string;
  kind: UploadKind;
  filename: string;
  status: UploadStatus;
  layout: SalesLayout | null;
  row_count: number | null;
  size_bytes: number;
  date_from: ISODate | null;
  date_to: ISODate | null;
  report: SalesReport | CatalogReport | null;
  error: string | null;
  created_at: Timestamp;
  processed_at: Timestamp | null;
}

export type DemandClass = "smooth" | "erratic" | "intermittent" | "lumpy" | "short";

export interface SkuRow {
  code: string;
  name: string | null;
  demand_class: DemandClass | null;
  on_hand: number;
  on_order: number;
  lead_time_weeks: number | null;
  unit_cost: number | null;
  weekly_mean_13w: number | null;
  order_qty: number | null;
  stockout_probability: number | null;
  /** Chance of running out in the cover window if nothing is ordered now; ranks urgency. */
  stockout_probability_without_order: number | null;
}

export interface SkuListQuery {
  search?: string | undefined;
  demand_class?: DemandClass | undefined;
  sort: "code" | "demand" | "risk";
  page: number;
}

export interface HistoryPoint {
  period: ISODate;
  y: number;
  stockout: boolean;
}

export interface ActualPoint {
  period: ISODate;
  y: number;
}

export interface ForecastPoint {
  period: ISODate;
  step: number;
  mean: number;
  /** One value per entry of `quantile_levels`, in the same order. */
  quantiles: number[];
}

export interface SkuForecast {
  run_id: string;
  /** The last week of history the forecast was made from. */
  origin: ISODate | null;
  quantile_levels: number[];
  points: ForecastPoint[];
}

export interface SkuModel {
  demand_class: DemandClass;
  model: string;
  fallback: string | null;
  history_weeks: number;
  backtest: Record<string, number | null> | null;
}

export interface Recommendation {
  sku: string;
  name: string | null;
  demand_class: DemandClass | null;
  model: string | null;
  order_qty: number;
  order_value: number | null;
  /** Stock on hand the run used (its snapshot), not the catalogue's current value. */
  on_hand: number;
  /** Stock on order the run used (its snapshot), not the catalogue's current value. */
  on_order: number;
  /** When the run that used `on_hand` and `on_order` finished. */
  stock_as_of: Timestamp | null;
  inventory_position: number;
  cover_demand_mean: number;
  cover_demand_target: number;
  stockout_probability: number;
  /** Chance of running out in the cover window if nothing is ordered now; ranks urgency. */
  stockout_probability_without_order: number;
  /** Chance of running out before an order placed now can arrive; ordering cannot change it. */
  stockout_probability_before_arrival: number;
  expected_fill_rate: number;
  lead_time_weeks: number;
  review_period_weeks: number;
  target_quantile: number;
  /** Mean stock expected on the shelf when an order placed now would arrive. */
  projected_on_hand_at_arrival: number;
  details: RecommendationDetails;
}

/** How the order was sized; returned by the backend in addition to the fields listed in API.md. */
export interface RecommendationDetails {
  method?: "quantile" | "cost";
  unrounded_order_qty?: number;
  expected_end_inventory?: number;
  lost_sales?: boolean;
  moq?: number;
  pack_size?: number;
}

/** A SKU of the run that got no recommendation, and why. */
export interface SkippedSku {
  sku: string;
  reason: string;
}

export interface RecommendationPage extends Page<Recommendation> {
  run_id: string | null;
  /** SKUs of the run that got no recommendation. */
  skipped: SkippedSku[];
  forecast: {
    run_id: string;
    /** The Monday of the last week of sales the run used. */
    data_end: ISODate | null;
    /** Whole weeks between the Sunday that ends the run's last week of sales and today (UTC). */
    weeks_since_data_end: number | null;
    /** Every sales upload is the bundled 2011 demo file, so dates are historical by design. */
    demo_data: boolean;
  } | null;
  /** The server's wording of the out-of-date warning, when the forecast's sales ended over 8 weeks ago. */
  warning?: string | null;
}

export interface SkuDetail {
  code: string;
  name: string | null;
  unit_cost: number | null;
  lead_time_weeks: number | null;
  review_period_weeks: number | null;
  service_level: number | null;
  on_hand: number;
  on_order: number;
  on_order_eta: ISODate | null;
  moq: number;
  pack_size: number;
  history: HistoryPoint[];
  forecast: SkuForecast | null;
  model: SkuModel | null;
  recommendation: Recommendation | null;
  actuals_since_forecast: ActualPoint[];
}

// --- forecast runs -------------------------------------------------------------------------------------

export type RunStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";

export interface StartRunRequest {
  horizon_weeks?: number;
  service_level?: number;
}

/** One backtest metric with its bootstrap confidence interval over series. */
export interface MetricEstimate {
  value: number | null;
  ci_low: number | null;
  ci_high: number | null;
  n_series: number | null;
}

export type MetricSet = Record<string, MetricEstimate>;

export interface ClassCoverage {
  n_series: number;
  /** Keyed `q0.05` ... `q0.95` (share of actuals at or below the quantile) and `interval_<pct>`. */
  steps_mean: Record<string, number | null>;
  sums: Record<string, Record<string, number | null>>;
}

export interface RunReport {
  engine_version?: string;
  config?: Record<string, unknown>;
  data?: { fingerprint: string; series: number; rows: number; first_period: ISODate; last_period: ISODate };
  class_counts?: Record<string, number>;
  models_used?: Record<string, number>;
  fallbacks?: number;
  backtest?: {
    origins: ISODate[];
    models: string[];
    metrics: Record<string, MetricSet>;
    metrics_by_class: Record<string, Record<string, MetricSet>>;
  };
  calibration?: {
    coverage: Record<string, ClassCoverage> | null;
  };
  /** `skipped` maps SKU ids to the reason no order could be sized for them. */
  recommendations?: { computed: number; skipped: Record<string, string> };
}

/**
 * Headline numbers of a run, derived from its report: the recipe's backtest RMSSE with its bootstrap interval,
 * the best baseline and its RMSSE, skill = 1 - rmsse / baseline_rmsse, the out-of-sample coverage of the 80%
 * and 90% intervals over all SKUs, and the number of SKUs per demand class. API.md lists `coverage_95` and
 * `by_class`; the backend sends `coverage_90`, `rmsse_ci`, `baseline` and `class_counts`.
 */
export interface RunSummary {
  rmsse: number | null;
  rmsse_ci: [number | null, number | null];
  baseline: string | null;
  baseline_rmsse: number | null;
  skill: number | null;
  coverage_80: number | null;
  coverage_90: number | null;
  class_counts: Record<string, number>;
}

export interface RunConfig {
  horizon?: number;
  quantiles?: number[];
  service_level?: number;
  lead_time_weeks_default?: number;
  review_period_weeks_default?: number;
  backtest_windows?: number;
  [key: string]: unknown;
}

export interface Run {
  id: string;
  status: RunStatus;
  progress: number;
  stage: string | null;
  is_active: boolean;
  n_series: number | null;
  data_end: ISODate | null;
  config: RunConfig;
  error: string | null;
  created_at: Timestamp;
  started_at: Timestamp | null;
  finished_at: Timestamp | null;
  summary: RunSummary | null;
  /** Present on `GET /runs/{id}` only. */
  report?: RunReport | null;
}

// --- decisions and monitoring ------------------------------------------------------------------------

export type RecommendationFilter = "reorder" | "all";
export type RecommendationSort = "urgency" | "value" | "code";

export interface RecommendationQuery {
  run?: string;
  filter?: RecommendationFilter;
  search?: string;
  sort?: RecommendationSort;
  page?: number;
}

export interface Overview {
  has_data: boolean;
  data_end: ISODate | null;
  latest_upload: Pick<Upload, "id" | "kind" | "status" | "created_at"> | null;
  active_run: {
    id: string;
    finished_at: Timestamp | null;
    data_end: ISODate | null;
    /** Whole weeks between the Sunday that ends the run's last week of sales and today (UTC). */
    weeks_since_data_end: number | null;
    /** Every sales upload is the bundled 2011 demo file, so dates are historical by design. */
    demo_data: boolean;
    /** The server's wording of the out-of-date warning, when the forecast's sales ended over 8 weeks ago. */
    warning?: string | null;
    n_series: number | null;
    summary: RunSummary | null;
  } | null;
  /** The run-dependent counts are present only when there is an active run. */
  counts: { skus: number; reorder_now?: number; at_risk?: number; order_value?: number; skipped?: number };
  history: ActualPoint[];
  forecast: { period: ISODate; mean: number; lower?: number; upper?: number }[];
  top_recommendations: Recommendation[];
}

export interface MonitoringWeek {
  period: ISODate;
  actual: number;
  forecast: number;
  lower?: number;
  upper?: number;
}

export interface MonitoringAlert {
  sku: string;
  direction: "above" | "below";
  weeks_outside: number;
  actual: number;
  forecast: number;
  message: string;
}

export interface Monitoring {
  run_id: string | null;
  weeks_observed: number;
  weeks: MonitoringWeek[];
  accuracy: {
    wape: number | null;
    bias: number | null;
    coverage_80: number;
    coverage_90: number;
    pairs: number;
  } | null;
  alerts: MonitoringAlert[];
}

// --- billing ---------------------------------------------------------------------------------------------

export interface DemoLoad {
  uploads: Upload[];
}

export interface PlanOffer {
  id: PlanId;
  name: string;
  monthly_price_usd: number;
  limits: PlanLimits;
}

export interface Billing {
  plan: PlanId;
  billing_status: BillingStatus;
  renews_at: Timestamp | null;
  billing_enabled: boolean;
  limits: PlanLimits;
  usage: OrgUsage;
  plans: PlanOffer[];
}

export interface RedirectUrl {
  url: string;
}
