export type ArbitrationMode = "ARBITRATION" | "SELF_AUDIT";

export type TradeAction = "BUY" | "ADD" | "TRIM" | "SELL" | "SHORT";

export type TradeHorizon = "CORE" | "SWING";

export type FinalVerdictType =
  | "HARD_REJECT"
  | "CODE_VETO"
  | "RISK_VETO"
  | "REJECTED"
  | "NO_ACTION"
  | "APPROVED_CONSERVATIVE"
  | "APPROVED"
  | "INCOMPLETE_ERROR";

export type ValidityStatusType =
  | "OFFICIAL"
  | "SELF_AUDIT"
  | "INVALID_REROLL"
  | "INCOMPLETE_ERROR"
  | "QUOTA_EXCEEDED";

export interface HealthResponse {
  status: string;
  service?: string;
  version?: string;
  model_a?: string;
  model_b?: string;
  monthly_official_used?: number;
  monthly_official_limit?: number;
  chain_ok?: boolean;
  ledger_provider?: string;
  pp_mcp_ok?: boolean;
  ledger_warning?: string | null;
  db_path?: string;
}

export interface CommissionConfig {
  type: "per_share_with_min" | "zero" | "flat";
  per_share_usd?: string | number;
  min_usd?: string | number;
  max_pct_of_notional?: string | number;
  flat_usd?: string | number;
}

export interface AccountProfile {
  account_id: string;
  pp_account_name: string;
  pp_cash_account_name: string;
  allow_fractional: boolean;
  allow_margin: boolean;
  allow_short: boolean;
  allow_market_order: boolean;
  commission?: CommissionConfig;
  max_single_position_pct: string | number;
  max_sector_pct: string | number;
  min_order_notional_usd: string | number;
}

export interface ArbitrationSubmitPayload {
  mode: ArbitrationMode;
  account_id: string;
  ticker: string;
  action: TradeAction;
  horizon: TradeHorizon;
  proposed_notional_usd?: string | null;
  proposed_shares?: string | null;
}

export interface InvalidationCondition {
  metric:
    | "PRICE_BELOW"
    | "PRICE_ABOVE"
    | "DRAWDOWN_PCT"
    | "FUNDAMENTAL_EVENT"
    | "TIME_STOP_DAYS";
  threshold: string;
  rationale: string;
}

export interface JudgeVerdict {
  verdict: "APPROVE" | "APPROVE_REDUCED" | "REJECT";
  confidence: number;
  risk_veto: boolean;
  risk_veto_reason: string | null;
  recommended_position_cap_pct: string | number;
  core_thesis: string;
  top_3_fatal_risks: string[];
  invalidation_conditions: InvalidationCondition[];
  cited_evidence_ids: string[];
}

export interface GateResult {
  passed: boolean;
  reasons: string[];
  sell_side_exempt: boolean;
  effective_max_position_pct: string | number;
}

export interface CodeVetoResult {
  veto_triggered: boolean;
  reasons: string[];
  limit_only: boolean;
  max_order_usd: string | number;
  max_shares: string | number;
  estimated_commission_usd: string | number;
}

export interface PostVerdictNote {
  id?: number;
  run_id: string;
  author_alias: string;
  human_rationale: string;
  created_at_utc?: string;
}

export interface ArbitrationRunView {
  run_id: string;
  arb_tag: string | null;
  mode: ArbitrationMode;
  validity_status: ValidityStatusType;
  superseded_by_run_id?: string | null;
  final_verdict: FinalVerdictType;
  final_position_cap_pct: string | number;
  final_max_order_usd: string | number;
  final_max_shares: string | number;
  decision_summary?: string;

  account_id?: string;
  ticker?: string;
  action?: TradeAction;
  horizon?: TradeHorizon;
  proposed_notional_usd?: string | number | null;
  proposed_shares?: string | number | null;

  limit_only?: boolean;
  half_position_discount_applied?: boolean;
  estimated_commission_usd?: string | number | null;

  gate_result?: GateResult | null;
  gate_passed?: boolean;
  gate_reasons?: string[];

  code_veto_result?: CodeVetoResult | null;
  code_veto_triggered?: boolean;
  code_veto_reasons?: string[];

  model_a_id?: string | null;
  model_b_id?: string | null;
  model_a_verdict?: JudgeVerdict | null;
  model_b_verdict?: JudgeVerdict | null;
  model_a_error?: string | null;
  model_b_error?: string | null;

  top_3_fatal_risks?: string[];
  invalidation_conditions?: InvalidationCondition[];

  prior_7d_self_audit_count: number;
  prior_7d_self_audit_last_utc?: string | null;
  monthly_official_used?: number;
  monthly_official_limit?: number;
  total_cost_usd?: string | number;

  bundle_sha256?: string | null;
  evidence_sha256?: string | null;
  prev_run_sha256?: string | null;
  run_sha256?: string | null;
  frozen_at_utc?: string | null;
  created_at_utc: string;

  verdict_card_md?: string | null;
  verdict_card_png_path?: string | null;
  warnings?: string[];
  post_verdict_notes?: PostVerdictNote[];
}

export interface CohortStats {
  count: number;
  win_rate_t30_pct: string | number | null;
  mean_return_t30_pct: string | number | null;
  win_rate_t90_pct: string | number | null;
  mean_return_t90_pct: string | number | null;
  mean_realized_return_pct: string | number | null;
}

export interface CounterfactualSnapshot {
  run_id: string;
  arb_tag: string | null;
  ticker: string;
  action: string;
  final_verdict: FinalVerdictType;
  entry_date: string;
  entry_price_usd: string | number;
  price_t30_usd: string | number | null;
  return_t30_pct: string | number | null;
  price_t90_usd: string | number | null;
  return_t90_pct: string | number | null;
  avoided_loss_t30: boolean | null;
  avoided_loss_t90: boolean | null;
}

export interface AttributionComparisonReport {
  generated_at_utc: string;
  ai_arbitrated: CohortStats;
  manual_consensus: CohortStats;
  self_audited: CohortStats;
  counterfactual_blocked_count: number;
  counterfactual_avoidance_rate_t30_pct: string | number | null;
  counterfactual_avoidance_rate_t90_pct: string | number | null;
  counterfactual_mean_return_t30_pct: string | number | null;
  counterfactual_mean_return_t90_pct: string | number | null;
  counterfactual_items: CounterfactualSnapshot[];
}

export interface PPTradeItem {
  external_id?: string;
  trade_id?: string;
  id?: string;
  account_id?: string;
  account_name?: string;
  ticker?: string;
  symbol?: string;
  action?: string;
  type?: string;
  entry_date?: string;
  date?: string;
  entry_price_usd?: string | number;
  price?: string | number;
  shares?: string | number;
  notional_usd?: string | number;
  amount_usd?: string | number;
  note?: string | null;
}

export interface BindTradePayload {
  run_id: string;
  pp_trade_external_id: string;
}

export interface AddNotePayload {
  author_alias: string;
  human_rationale: string;
}
