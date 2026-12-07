# HTTP API

Base path `/api/v1`. JSON in and out unless stated. The generated OpenAPI document is served at
`/api/openapi.json` (and interactive docs at `/api/docs` outside production); this page describes the
contract and the rules that hold across endpoints.

## Conventions

- **Authentication**: browser sessions use an HttpOnly cookie; writes must send the `X-CSRF-Token` header
  (value from the `almanac_csrf` cookie or from `GET /auth/session`). Machines use
  `Authorization: Bearer alm_<prefix>_<secret>` and need no CSRF token.
- **Errors**: `{"error": {"code", "message", "details", "request_id"}}` with codes `unauthenticated` (401),
  `mfa_required` (401), `forbidden` (403), `email_not_verified` (403), `plan_limit` (403), `not_found` (404),
  `conflict` (409), `invalid_input` (422, `details.fields` lists field errors), `rate_limited` (429, with
  `Retry-After`), `unavailable` (503), `internal_error` (500).
- **Tenancy**: every organization resource lives under `/orgs/{slug}`. An organization the caller does not
  belong to answers 404, never 403.
- **Permissions** (role / API-key scope): `read` (viewer and up, read keys), `write_data` (analyst and up,
  write keys: uploads, runs, activation, exports of forecasts), `manage_members`, `manage_api_keys`,
  `manage_settings`, `view_audit`, `view_billing` (admin and up), `manage_billing`, `delete_org` (owner).
- **Pagination**: list endpoints that can grow take `page` (from 1) and `page_size` (max 200) and return
  `{"items": [...], "total": n, "page": p, "page_size": s}`.
- **Dates**: `YYYY-MM-DD`; weeks are identified by their Monday. Timestamps are ISO 8601 UTC.

## Accounts and organizations (implemented)

| Method and path | Purpose |
|---|---|
| `POST /auth/register` | `{email, password, display_name}` → 202 always (no account enumeration) |
| `POST /auth/verify-email` | `{token, password}` |
| `POST /auth/resend-verification` | `{email}` → 202 |
| `POST /auth/login` | `{email, password}` → `{mfa_required, csrf_token}`, sets cookies |
| `POST /auth/login/mfa` | `{code}` (TOTP or recovery code) → rotates the session |
| `POST /auth/logout` | 204 |
| `GET /auth/session` | `{user: {id, email, display_name, mfa_enabled, recovery_codes_remaining}, organizations: [{slug, name, role, plan}], csrf_token}` |
| `POST /auth/password/forgot`, `POST /auth/password/reset` | reset by emailed link |
| `PATCH /account`, `POST /account/password`, `GET /account/sessions`, `DELETE /account/sessions/{id}` | profile, password, sessions |
| `POST /account/mfa/setup` → `{secret, otpauth_uri}`; `POST /account/mfa/enable` `{code}` → `{recovery_codes}`; `POST /account/mfa/disable` `{password, code}`; `POST /account/mfa/recovery-codes` `{code}` | two-factor |
| `POST /account/delete` | `{password}` |
| `POST /orgs` `{name}` → `{slug}`; `GET/PATCH /orgs/{slug}`; `POST /orgs/{slug}/delete` `{confirm_slug}` | organization; creating one is limited to 5 an hour per user (429) and 20 owned organizations (409); deleting one cancels its Stripe subscription |
| `GET /orgs/{slug}/members`; `PATCH/DELETE /orgs/{slug}/members/{user_id}` | members |
| `GET/POST /orgs/{slug}/invitations`; `DELETE .../{id}`; `POST /invitations/preview` `{token}`; `POST /invitations/accept` `{token}` | invitations |
| `GET/POST /orgs/{slug}/api-keys`; `DELETE .../{id}` | API keys (secret returned once) |
| `GET /orgs/{slug}/audit?before=&limit=` | audit log |

`GET /orgs/{slug}` returns `{id, slug, name, plan, billing_status, role, permissions[], default_service_level,
default_lead_time_weeks, default_review_period_weeks, forecast_horizon_weeks, currency, limits: {max_skus,
runs_per_month, max_members, max_api_keys}, usage: {skus, runs_this_month, members, pending_invitations,
api_keys}, created_at}`.

## Data

### `POST /orgs/{slug}/uploads` (write_data)

Multipart form: `file` (CSV, UTF-8, at most 50 MB) and `kind` (`sales` or `catalog`). Returns 201 with an
`Upload`, or 200 with the existing `Upload` when the same file was uploaded before (same SHA-256). The file
is validated and loaded by a background job; poll `GET /uploads/{id}`.

`Upload`: `{id, kind, filename, status: pending|processing|completed|failed, layout, row_count, size_bytes,
date_from, date_to, report, error, created_at, processed_at}`.

**Sales files.** Column names are matched case-insensitively with common aliases:

| Field | Accepted headers | Required |
|---|---|---|
| date | `date`, `order_date`, `invoice_date`, `timestamp`, `day`, `week` | yes |
| SKU | `sku`, `product`, `product_id`, `stock_code`, `stockcode`, `item`, `variant_sku` | yes |
| quantity | `quantity`, `qty`, `units`, `units_sold` | yes |
| order ID | `order_id`, `order`, `invoice`, `order_number` | no (its presence means order lines) |
| unit price | `unit_price`, `price` | no |
| revenue | `revenue`, `sales`, `amount` | no |
| stockout flag | `stockout`, `out_of_stock` (true/false) or `in_stock` | no |

Layouts: order lines (an order ID column, or several rows per SKU and day), daily totals, or weekly totals
(every date on the same weekday, seven days apart). Order lines go through cleaning (cancellations netted
against the orders they reverse, duplicates and non-product codes removed). A sales upload replaces the
stored demand of **every SKU** for the date range it covers (its first to its last date), not only of the
SKUs in the file: a correction file for one SKU erases the other SKUs' sales on those dates, so send every
SKU's sales for the dates being corrected. The report says how many stored rows were replaced and, as an
`info` issue (`replaced_other_skus`), how many SKUs not in the file lost their sales on those dates.

SKU codes are matched without regard to letter case, in sales and catalogue files alike: `abc-1` and
`ABC-1` are the same SKU, which keeps the spelling it was first stored with (a new code spelled in several
ways in one file takes the spelling of most of its rows). A catalogue that lists one SKU twice in different
case fails with `duplicate_sku`.

**Catalog files.** `sku` (required), `name`, `unit_cost`, `lead_time_weeks` or `lead_time_days`,
`review_period_weeks`, `service_level` (0.5-0.999 or 50-99.9), `on_hand`, `on_order`, `on_order_eta`,
`moq`, `pack_size`, `active`. Upserts by SKU; omitted columns keep their stored values.

`report` (sales): `{layout, rows_read, rows_used, skus, date_from, date_to, weeks_complete, cleaning:
{rule: count}, issues: [{severity: error|warning|info, code, message, count, examples}], replaced:
{rows_removed, skus_not_in_file}}` (`replaced` only on completed uploads); (catalog):
`{rows_read, skus_created, skus_updated, issues}`. Any `error` issue fails the upload and nothing is stored.

### Other data endpoints

| Method and path | Purpose |
|---|---|
| `GET /orgs/{slug}/uploads?page=` | uploads, newest first |
| `GET /orgs/{slug}/uploads/{id}` | one upload with its report |
| `POST /orgs/{slug}/demo` (write_data) | load the demo dataset (UCI Online Retail II subset, CC BY 4.0, with a clearly labelled synthetic catalogue) |
| `GET /orgs/{slug}/skus?search=&demand_class=&page=&sort=` | catalogue rows: `{code, name, demand_class, on_hand, on_order, lead_time_weeks, unit_cost, weekly_mean_13w, order_qty, stockout_probability, stockout_probability_without_order}` |
| `GET /orgs/{slug}/skus/{code}` | SKU detail: catalogue fields, `history` (weekly, up to 156 weeks: `{period, y, stockout}`), `forecast` (active run: `{quantile_levels, points: [{period, step, mean, quantiles[]}]}`), `model` (`{demand_class, model, fallback, backtest}`), `recommendation`, `actuals_since_forecast` |

## Forecast runs

| Method and path | Purpose |
|---|---|
| `POST /orgs/{slug}/runs` (write_data) `{horizon_weeks?, service_level?}` | start a run; 409 if one is queued or running; checks plan limits (runs per month, SKUs); 422 when the sales uploads leave a gap of more than 6 days, or cover no more complete weeks than the horizon |
| `GET /orgs/{slug}/runs?page=` | runs, newest first |
| `GET /orgs/{slug}/runs/{id}` | `Run` with full `report` |
| `POST /orgs/{slug}/runs/{id}/cancel` (write_data) | cancel a queued run, or one nothing is working on any more (its job died); a run a worker is computing gets `cancel_requested` and stops at its next checkpoint |
| `POST /orgs/{slug}/runs/{id}/activate` (write_data) | make a succeeded run the active one (also used to roll back) |

`Run`: `{id, status, progress, stage, is_active, n_series, data_end, config, error, created_at, started_at,
finished_at, summary: {rmsse, rmsse_ci, baseline, baseline_rmsse, skill, coverage_80, coverage_90,
class_counts} | null, report}`. `skill` is `1 - rmsse / baseline_rmsse` against the best baseline;
coverage is the out-of-sample share of actuals inside the 80% and 90% intervals during the backtest.

What a run is fitted on: the complete Monday-to-Sunday weeks between the first and last day the
organization's completed sales uploads cover. `data_end` is the Monday of the last of those weeks, even
when nothing sold in it, and the forecast starts the week after. Days between uploads that no upload covers
would read as days without demand: a gap of up to 6 days (a shop closed on Sundays, a file that ends the
day before the next one starts) is counted as days without sales and listed in `report.data.coverage_gaps`
(`[{from, to}]`); a longer gap fails the run (and `POST /runs` refuses to start one) with a message naming
the dates to upload. The horizon is the requested one, raised to cover the longest lead time plus review
period among the SKUs with sales, but never past 26 weeks or what the history allows; a SKU that needs more
gets no recommendation and is listed with its reason in `report.recommendations.skipped`. `config` records
the organization defaults (`lead_time_weeks_default`, `review_period_weeks_default`) the run used for SKUs
without their own. Stock on order without an expected date is assumed to arrive with an order placed now
(week lead time + 1); stock expected after the horizon counts in the stock position but never covers demand
inside it.

A run whose job dies (the worker failed on the last attempt, or was killed during it) ends `failed` (or
`cancelled` if cancellation was requested), so it no longer blocks new runs.

## Decisions and monitoring

| Method and path | Purpose |
|---|---|
| `GET /orgs/{slug}/recommendations?run=&filter=reorder\|all&search=&sort=urgency\|value\|code&page=` | recommendation rows for the active (or given) run: `{items, total, page, page_size, run_id, skipped: [{sku, reason}], forecast: {run_id, data_end, weeks_since_data_end, demo_data} \| null, warning}` |
| `POST /orgs/{slug}/recommendations/export.csv?run=&all=` (write_data; CSRF header required) | purchase list as CSV: the SKUs with something to order, or every recommendation with `all=true` |
| `POST /orgs/{slug}/forecasts/export.csv?run=` (write_data; CSRF header required) | forecasts in long format |
| `GET /orgs/{slug}/overview` | dashboard summary: data status, active run (with `weeks_since_data_end`, `demo_data` and `warning`), counts to reorder and at risk, order value, SKUs skipped (`counts.skipped`), top recommendations, total demand history and forecast band |
| `GET /orgs/{slug}/monitoring` | accuracy of the active run on weeks observed since it was made: totals, per-week series, coverage, and per-SKU alerts. `accuracy.bias` is (sales - forecast) / forecast over those weeks: 0.5 means sales ran 50% above the forecast; `wape` is the absolute error over units sold |

Monitoring coverage is the share of observed SKU-weeks with `lower <= actual <= upper`. Run reports use
the randomized PIT instead, which splits ties at a quantile (zero sales at a zero lower bound), so for
intermittent catalogues monitoring coverage reads higher than the run report's figure.

`skipped` lists the SKUs of the run that got no recommendation, with the reason. `weeks_since_data_end` is
the number of whole weeks between the Sunday that ends the run's last week of sales and today (UTC); when
it is more than 8, `warning` says so: the run nets today's stock against forecast demand for weeks that have
already passed, so the user should upload recent sales and run a new forecast before ordering. `demo_data`
is true when every completed sales upload is the bundled 2011 demo file; its dates are historical by design,
so no `warning` is given.

Recommendation row: `{sku, name, demand_class, model, order_qty, order_value, on_hand, on_order,
inventory_position, cover_demand_mean, cover_demand_target, stockout_probability,
stockout_probability_without_order, stockout_probability_before_arrival, expected_fill_rate,
lead_time_weeks, review_period_weeks, target_quantile, stock_as_of, details}`. `on_hand` and `on_order` are
the stock the run sized the order from, as of `stock_as_of` (the run's `finished_at`), not the catalogue's
current values; runs made before that was stored show the catalogue's values with `stock_as_of` null.
`details` holds the rest of the inputs (`moq`, `pack_size`, `service_level`, `on_order_eta`,
`on_order_arrival_week`, `lost_sales`) and how the order was sized. Urgency sorts by the risk without an
order: orders are sized to the service level, so the risk with the order is about the same for every SKU.

CSV exports neutralize spreadsheet formulas: any cell starting with `=`, `+`, `-`, `@`, tab or carriage
return is prefixed with a single quote.

## Billing and data rights

| Method and path | Purpose |
|---|---|
| `GET /orgs/{slug}/billing` (view_billing) | `{plan, billing_status, renews_at, billing_enabled, limits, usage, plans: [{id, name, monthly_price_usd, limits}]}` |
| `POST /orgs/{slug}/billing/checkout` (manage_billing) `{plan}` | `{url}` of a Stripe Checkout session |
| `POST /orgs/{slug}/billing/portal` (manage_billing) | `{url}` of the Stripe customer portal |
| `POST /billing/webhook` | Stripe events, verified by signature; idempotent by event ID |
| `POST /orgs/{slug}/export` (manage_settings; CSRF header required) | ZIP of all the organization's data as CSV files; 10 an hour per organization and 20 an hour per user (429) |

## Operations

`GET /healthz` (liveness), `GET /readyz` (database reachable and migrated), `GET /metrics` (Prometheus;
bearer token when `ALMANAC_METRICS_TOKEN` is set).
