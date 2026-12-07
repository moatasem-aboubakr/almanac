import type { Billing, Organization, Recommendation } from "../api/types";

export function testOrg(overrides: Partial<Organization> = {}): Organization {
  return {
    id: "o1",
    slug: "acme",
    name: "Acme",
    plan: "free",
    billing_status: "none",
    role: "owner",
    permissions: ["read", "write_data", "manage_members", "view_billing", "manage_billing"],
    default_service_level: 0.95,
    default_lead_time_weeks: 2,
    default_review_period_weeks: 1,
    forecast_horizon_weeks: 12,
    currency: "USD",
    limits: { max_skus: 200, runs_per_month: 10, max_members: 2, max_api_keys: 1 },
    usage: { skus: 0, runs_this_month: 0, members: 1, pending_invitations: 0, api_keys: 0 },
    created_at: "2024-01-01T00:00:00Z",
    ...overrides,
  };
}

export function testBilling(overrides: Partial<Billing> = {}): Billing {
  const org = testOrg();
  return {
    plan: "free",
    billing_status: "none",
    renews_at: null,
    billing_enabled: true,
    limits: org.limits,
    usage: org.usage,
    plans: [
      { id: "free", name: "Free", monthly_price_usd: 0, limits: org.limits },
      {
        id: "team",
        name: "Team",
        monthly_price_usd: 49,
        limits: { max_skus: 2000, runs_per_month: 100, max_members: 10, max_api_keys: 5 },
      },
      {
        id: "business",
        name: "Business",
        monthly_price_usd: 199,
        limits: { max_skus: 20000, runs_per_month: 500, max_members: 50, max_api_keys: 20 },
      },
    ],
    ...overrides,
  };
}

export function testRecommendation(overrides: Partial<Recommendation> = {}): Recommendation {
  return {
    sku: "MUG-BLUE",
    name: "Blue mug",
    demand_class: "erratic",
    model: "auto_ets",
    order_qty: 120,
    order_value: 480,
    on_hand: 30,
    on_order: 10,
    stock_as_of: "2026-11-30T09:15:00Z",
    inventory_position: 40,
    cover_demand_mean: 90,
    cover_demand_target: 140,
    stockout_probability: 0.04,
    stockout_probability_without_order: 0.4,
    stockout_probability_before_arrival: 0.0,
    expected_fill_rate: 0.98,
    lead_time_weeks: 4,
    review_period_weeks: 2,
    target_quantile: 0.95,
    projected_on_hand_at_arrival: 5,
    details: { unrounded_order_qty: 113.4, pack_size: 12, moq: 0 },
    ...overrides,
  };
}
