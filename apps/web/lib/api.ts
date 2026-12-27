/**
 * Typed client for the research API.
 *
 * Money and probabilities arrive as **strings**, deliberately: the backend carries
 * them as Decimals and sending them as JSON numbers would convert them to IEEE
 * doubles in the browser. Nothing here does arithmetic on those strings — they are
 * parsed only for display formatting and for chart geometry, where a rounding error
 * in the fifth decimal cannot change a conclusion.
 */

export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";

export type DataMode = "live" | "demo" | "all";

export interface Envelope<T> {
  data: T;
  data_mode: DataMode;
  disclaimer: string;
  demo_notice?: string;
  [key: string]: unknown;
}

export interface Opportunity {
  id: number;
  rank: number;
  horizon: string;
  market_id: number;
  platform: string | null;
  platform_market_id: string | null;
  title: string;
  category: string | null;
  side: "yes" | "no";
  entry_price: string;
  current_price: string | null;
  total_cost_per_contract: string;
  executable_size: string;
  fair_probability: string;
  fair_probability_low: string;
  fair_probability_high: string;
  net_edge: string;
  conservative_net_ev: string;
  net_roi: string;
  expected_profit_10: string;
  expected_profit_50: string;
  expected_profit_100: string;
  expected_profit_per_100_usd: string;
  fractional_kelly: string;
  recommended_position_cap: string;
  composite_score: string;
  model_confidence: string;
  spread: string | null;
  liquidity_usd: string | null;
  expected_resolution_time: string | null;
  risk_flags: string[];
  cost_breakdown: Record<string, string>;
  model_version: string;
  state: string;
  created_at: string;
  evidence_updated_at: string | null;
  settlement_result: string | null;
  realized_profit_per_contract: string | null;
  provenance: string;
}

export interface WatchlistItem {
  market_id: number;
  platform: string;
  platform_market_id: string;
  title: string;
  category: string;
  best_yes_ask: string | null;
  best_no_ask: string | null;
  spread: string | null;
  liquidity_usd: string | null;
  volume_24h: string | null;
  expected_resolution_time: string | null;
  market_implied_probability: string | null;
  model_confidence: string;
  reason: string;
}

export interface ArbLeg {
  platform: string;
  platform_market_id: string;
  market_id: number | null;
  title: string;
  side: string;
  price: string;
  size_available: string;
  fee_per_contract: string;
  /**
   * The venue's own name for the outcome this leg buys, when it has one.
   *
   * A Polymarket game market's outcomes are two team names, so YES and NO denote
   * opposite teams - and half of all cross-venue fixture pairs are polarity
   * inverted, so the same market appears as YES in one opportunity and NO in
   * another. Empty for genuinely Yes/No markets.
   */
  outcome_label?: string;
}

export interface ArbitrageOpportunity {
  id: number;
  kind: string;
  label: string;
  label_meaning: string;
  title: string;
  legs: ArbLeg[];
  gross_edge_per_set: string;
  total_cost_per_set: string;
  net_profit_per_set: string;
  max_executable_sets: string;
  max_net_profit: string;
  capital_required: string;
  net_roi: string;
  rule_compatibility: string;
  risk_flags: string[];
  quote_age_seconds: number | null;
  expected_resolution_time: string | null;
  cost_breakdown: Record<string, unknown>;
  created_at: string;
  provenance: string;
}

export interface MarketRow {
  id: number;
  platform: string;
  platform_market_id: string;
  title: string;
  subtitle: string;
  category: string;
  status: string;
  accepting_orders: boolean;
  best_yes_bid: string | null;
  best_yes_ask: string | null;
  best_no_bid: string | null;
  best_no_ask: string | null;
  spread: string | null;
  orderbook_depth_usd: string | null;
  volume_24h: string | null;
  total_volume: string | null;
  open_interest: string | null;
  last_trade_price: string | null;
  tick_size: string;
  fee_rate: string;
  close_time: string | null;
  expected_resolution_time: string | null;
  horizon: string | null;
  quote_observed_at: string | null;
  result: string | null;
  provenance: string;
  venue_availability?: { venue: string; status: string; label: string }[];
  quote_source?: string;
  quote_is_stale_summary?: boolean;
  yes_ask_depth_usd?: string | null;
  no_ask_depth_usd?: string | null;
  total_displayed_depth_usd?: string | null;
}

export interface BookLevel {
  price: string;
  size: string;
}

export interface MarketDetail {
  market: MarketRow & {
    description: string;
    settlement_source: string;
    settlement_rules_raw: string;
    settlement_rules_normalized: string;
    resolution_hash: string;
    open_time: string | null;
    actual_settlement_time: string | null;
    min_order_size: string;
    fee_type: string;
  };
  rule: {
    comparator: string;
    threshold_value: string | null;
    threshold_semantics: string;
    cutoff_time: string | null;
  } | null;
  // The API returns an empty object until a book has been captured.
  orderbook: {
    observed_at?: string;
    yes_asks?: BookLevel[];
    no_asks?: BookLevel[];
  };
  price_history: Array<{
    observed_at: string;
    yes_bid: string | null;
    yes_ask: string | null;
    mid: string | null;
  }>;
  predictions: Array<{
    created_at: string;
    fair_probability_mean: string;
    fair_probability_low: string;
    fair_probability_high: string;
    model_confidence: string;
    market_implied_probability: string | null;
    has_independent_prior: boolean;
    evidence_quality: string;
    data_freshness_seconds: number | null;
    model_version: string;
    explanation: string;
    components: Array<{
      name: string;
      probability: string | null;
      // Seeded demo rows include just the name and probability.
      weight?: string;
      confidence?: string;
      detail?: string;
    }>;
  }>;
  evidence: Array<{
    source_name: string;
    source_url: string;
    title: string;
    summary: string;
    stance: string;
    published_at: string | null;
    is_novel: boolean;
  }>;
  cross_platform_matches: Array<{
    other_market_id: number;
    other_platform: string | null;
    other_title: string | null;
    other_best_yes_ask: string | null;
    match_confidence: string;
    rule_compatibility: string;
    polarity_inverted: boolean;
    mismatch_reasons: string[];
  }>;
  recommendations: Array<Pick<Opportunity,
    | "created_at" | "horizon" | "rank" | "side" | "entry_price" | "current_price"
    | "state" | "settlement_result" | "realized_profit_per_contract"
  > & { net_ev_per_contract: string }>;
  settlement: {
    result: string;
    yes_payout: string;
    settled_at: string | null;
    disputed: boolean;
  } | null;
}

export interface Methodology {
  model_version: string;
  executable_price: {
    rule: string;
    yes_side: string;
    no_side: string;
    kalshi_note: string;
    polymarket_note: string;
  };
  fees: {
    kalshi_taker: string;
    kalshi_maker: string;
    polymarket_taker: string;
    polymarket_maker: string;
    note: string;
  };
  cost_stack: string[];
  value: {
    gross_expected_profit_per_contract: string;
    net_ev_per_contract: string;
    conservative_net_ev: string;
    admission_rule: string;
    no_side_bound: string;
    ranking: string;
  };
  probability: {
    combination: string;
    independence_rule: string;
    independent_components: string[];
    non_independent_components: string[];
    unmodelled_categories: string;
    interval: string;
  };
  arbitrage: {
    executable_definition: string[];
    other_labels: string;
    multi_outcome_guard: string;
    logical_constraints: string;
  };
  backtest: {
    look_ahead_prevention: string;
    data_quality: string;
    benchmark: string;
  };
  limitations: string[];
}

/* --------------------------------------------------------------- cost truth -- */

/**
 * Execution cost for one order size.
 *
 * Two totals, deliberately not merged. The compatibility field `measured_cost`
 * combines observed book/rule-derived inputs with disclosed transfer and capital
 * assumptions, and is what `breakeven_probability` is computed from. `all_in_cost`
 * adds a separate flat slippage pad that stands in for market impact — another
 * assumption, and on a cheap contract larger than every observed or rule-derived
 * component combined. A page that showed only the blend would present a config
 * default as a finding.
 */
export interface CostAtSize {
  size: string;
  filled_size: string;
  fully_filled: boolean;
  /** The venue would reject an order this small; the cost is arithmetic, not an option. */
  below_min_order_size: boolean;
  levels_consumed: number | null;
  nominal_price: string;
  entry_price: string;
  measured_cost: string;
  measured_premium: string;
  measured_premium_ratio: string | null;
  /** Break-even probability on measured cost. The headline figure. */
  breakeven_probability: string | null;
  modelled_slippage: string;
  all_in_cost: string;
  premium: string;
  premium_ratio: string | null;
  breakeven_probability_with_slippage: string | null;
  total_outlay: string;
  measured_components: {
    /** null when no book was observed: unknown impact is never reported as zero. */
    depth_impact: string | null;
    platform_fee: string;
    fee_rounding: string;
    transfer_cost: string;
    capital_cost: string;
  };
  modelled_components: { estimated_slippage: string };
}

export interface CostMarketIdentity {
  /** Absent on older API versions. */
  provenance?: string;
  id: number;
  platform: string;
  platform_market_id: string;
  title: string;
  subtitle: string | null;
  category: string | null;
  status: string;
  accepting_orders: boolean;
  tick_size: string;
  fee_rate: string;
  fee_type: string | null;
  min_order_size: string | null;
  expected_resolution_time: string | null;
  horizon: string | null;
  volume_24h: string | null;
}

export interface CostDetail {
  market: CostMarketIdentity;
  priced: boolean;
  /** Present only when `priced` is false. */
  reason?: string;
  side: string;
  quote_source: "orderbook" | "venue_summary";
  quote_observed_at: string | null;
  quote_age_seconds: number | null;
  is_stale: boolean;
  depth_known: boolean;
  nominal_price: string;
  available_depth_usd: string | null;
  max_fillable_size: string | null;
  requested: CostAtSize | null;
  ladder: CostAtSize[];
  caveats: string[];
  basis?: { measured: string; modelled: string; headline: string };
}

export interface CostByCategory {
  category: string;
  n: number;
  median_premium_ratio: string;
  p25_premium_ratio: string;
  p75_premium_ratio: string;
  priced_from_orderbook: number;
  /**
   * Fraction of the sample priced from a real ask ladder. Where this is low the
   * median excludes depth impact and is an incomplete floor with respect to that
   * component. Adding depth can only raise the estimate under the same assumptions.
   */
  depth_coverage: string;
}

export interface CostIndexRow {
  market: CostMarketIdentity;
  quote_source: "orderbook" | "venue_summary";
  depth_known: boolean;
  is_stale: boolean;
  quote_observed_at: string | null;
  nominal_price: string;
  measured_cost: string;
  measured_premium: string;
  measured_premium_ratio: string | null;
  breakeven_probability: string | null;
  filled_size: string;
  fully_filled: boolean;
}

export interface TrackRecordRow {
  id: number;
  snapshot_date: string;
  recommendation_created_at: string;
  market_id: number;
  platform: string;
  platform_market_id: string;
  market_title: string;
  horizon: string;
  rank: number;
  side: string;
  entry_price_at_recommendation: string;
  total_cost_at_recommendation: string;
  executable_size: string;
  fair_probability: string;
  confidence_interval: [string, string];
  expected_value: string;
  conservative_net_ev: string;
  model_confidence: string;
  model_version: string;
  expected_resolution_time: string | null;
  evidence_snapshot: Record<string, unknown>;
  orderbook_snapshot: Record<string, unknown>;
  risk_flags: string[];
  final_result: string | null;
  realized_profit_per_contract: string | null;
  realized_profit_at_100_usd: string | null;
  settled_at: string | null;
  provenance: string;
}

export interface Divergence {
  market_id: number;
  platform: string;
  platform_market_id: string;
  title: string;
  subtitle: string;
  category: string;
  market_implied_probability: string;
  model_probability: string;
  model_low: string | null;
  model_high: string | null;
  divergence: string;
  abs_divergence: string;
  direction: string;
  model_confidence: string;
  best_yes_ask: string | null;
  best_no_ask: string | null;
  spread: string | null;
  liquidity_usd: string | null;
  volume_24h: string | null;
  expected_resolution_time: string | null;
  explanation: string;
  model_version: string;
}

export interface CalibrationBin {
  bin_lower: number;
  bin_upper: number;
  n: number;
  mean_predicted: number;
  observed_frequency: number;
}

export interface BacktestMetrics {
  n_settled: number;
  wins?: number;
  win_rate?: number;
  avg_predicted_probability?: number;
  avg_market_probability?: number | null;
  total_stake?: string;
  total_pnl?: string;
  roi?: number | null;
  max_drawdown?: string;
  profit_factor?: number | null;
  sharpe_like_per_bet?: number | null;
  brier_score?: number | null;
  log_loss?: number | null;
  market_brier_score?: number | null;
  market_log_loss?: number | null;
  brier_improvement_vs_market?: number | null;
  calibration_curve?: CalibrationBin[];
  market_calibration_curve?: CalibrationBin[];
  note?: string;
}

export interface BacktestRun {
  run_id: string;
  strategy: string;
  description: string;
  model_version: string;
  window_start: string | null;
  window_end: string | null;
  walk_forward: boolean;
  data_quality: string;
  data_quality_meaning: string;
  n_recommendations: number;
  n_settled: number;
  metrics: BacktestMetrics;
  by_slice: Record<string, BacktestMetrics>;
  notes: string;
  created_at: string;
  provenance: string;
}

export interface JobStatusRow {
  job_name: string;
  status: string;
  started_at: string | null;
  finished_at: string | null;
  duration_seconds: number | null;
  records_written: number;
  error: string;
  details: Record<string, unknown>;
}

export interface SystemInfo {
  environment: string;
  runtime_mode?: string;
  worker_status?: string;
  deployment?: {
    commit_sha?: string | null;
    commit_ref?: string | null;
    deployment_url?: string | null;
    vercel_env?: string | null;
  };
  model_version: string;
  row_counts: Record<string, number>;
  provenance_split: Record<string, Record<string, number>>;
  jobs: JobStatusRow[];
  freshest_quote_observed_at: string | null;
  venue_quote_coverage?: Array<{
    platform: "kalshi" | "polymarket";
    market_count: number;
    latest_observed_at: string | null;
  }>;
  deployment_mode?: string | null;
  /** Configured cadence AND whether anything executes it. Rendering the cadence
      without `cadence_notice` states something the deployment cannot back up. */
  pipeline?: {
    deployment_mode: string;
    runs_scheduled_jobs: boolean;
    scheduler_status: string;
    cadence_notice: string | null;
    jobs: {
      job_name: string;
      description: string;
      configured_cadence: string;
      active_cadence: string | null;
      scheduler_status: string;
      last_success_at: string | null;
      last_failure_at: string | null;
      last_error: string;
      next_expected_run: string | null;
    }[];
  } | null;
  update_frequencies_notice?: string | null;
  /** Never render the field above without this: it is one observation, not a
      capture time for the dataset. */
  freshest_quote_observed_at_note?: string | null;
  snapshot_timing?: {
    market_ingest_started_at: string | null;
    market_ingest_finished_at: string | null;
    freshest_quote_observed_at: string | null;
    oldest_quote_observed_at: string | null;
    median_quote_observed_at: string | null;
    arbitrage_scan_at: string | null;
    /** Not recorded anywhere; see `unavailable` for why. */
    snapshot_artifact_built_at: string | null;
    /** Not exposed to the running process; see `unavailable` for why. */
    deployment_created_at: string | null;
    unavailable: Record<string, string>;
    note: string;
  } | null;
  data_sources: Array<{
    name: string;
    base_url: string;
    auth_required: boolean;
    configured?: boolean;
    enabled?: boolean;
    used_for: string;
    docs: string;
  }>;
  update_frequencies: Record<string, string>;
  trading_execution_enabled: boolean;
}

/**
 * Fetch a JSON envelope.
 *
 * Never throws on a failed request: pages must render an explicit "data
 * unavailable" state rather than a crash, because an empty page is
 * indistinguishable from "there are no opportunities today" and that ambiguity is
 * exactly what this platform must not create.
 */
export async function apiGet<T>(
  path: string,
  init?: RequestInit,
): Promise<Envelope<T> | null> {
  try {
    const base = typeof window === "undefined" ? process.env.API_INTERNAL_BASE || API_BASE : API_BASE;
    const res = await fetch(`${base}${path}`, {
      // Opportunity and arbitrage data is time-sensitive; never serve it from cache.
      cache: "no-store",
      ...init,
    });
    if (!res.ok) return null;
    return (await res.json()) as Envelope<T>;
  } catch {
    return null;
  }
}

export function qs(params: Record<string, string | number | boolean | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") search.set(key, String(value));
  }
  const out = search.toString();
  return out ? `?${out}` : "";
}

export interface FunnelStage {
  label: string;
  count: number;
  note: string;
}

export interface CostComponent {
  key: string;
  label: string;
  amount: string | null;
  applicable: boolean;
}

export interface CaseStudy {
  market: {
    snapshot_id: number;
    market_id: number;
    title: string;
    platform: string;
    platform_market_id: string;
    category: string | null;
    side: "yes" | "no";
    horizon: string;
    rank: number;
    published_at: string;
    expected_resolution_time: string | null;
    settled_at: string | null;
    final_result: string | null;
    settlement_rules: string;
    settlement_source: string;
    provenance: string;
  };
  execution: {
    best_ask: string | null;
    best_no_ask: string | null;
    entry_vwap: string;
    reference_size: string;
    spread: string | null;
    depth_usd: string | null;
    quote_observed_at: string | null;
    levels: Array<{ price: string; size: string }>;
  };
  probability: {
    market_implied: string | null;
    fair_probability_yes: string;
    win_probability_for_side: string;
    conservative_bound: string;
    conservative_bound_label: string;
    interval_low: string;
    interval_high: string;
    model_confidence: string;
    model_version: string;
    has_independent_prior: boolean | null;
    components: Array<Record<string, unknown>>;
    explanation: string;
    evidence_items: Array<Record<string, unknown>>;
  };
  costs: {
    components: CostComponent[];
    total_cost_per_contract: string;
    cost_above_entry: string;
  };
  decision: {
    raw_edge: string;
    net_edge: string;
    conservative_net_ev: string;
    net_roi: string | null;
    expected_profit_per_100_usd: string | null;
    position_cap: string | null;
    risk_flags: string[];
    state: string | null;
    qualified: boolean;
    verdict: string;
  };
  outcome: {
    settled: boolean;
    final_result: string | null;
    yes_payout: string | null;
    payout_for_side: string | null;
    realized_profit_per_contract: string | null;
    realized_profit_at_100_usd: string | null;
    trade_won: boolean | null;
    model_brier: string | null;
    market_brier: string | null;
    forecast_beat_market: boolean | null;
    summary: string | null;
  };
}
