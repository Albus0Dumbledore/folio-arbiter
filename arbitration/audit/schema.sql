-- PG-compatible SQLite WAL schema for folio-arbiter audit persistence

CREATE TABLE IF NOT EXISTS arbitration_runs (
    run_id TEXT PRIMARY KEY,
    arb_tag TEXT UNIQUE,
    mode TEXT NOT NULL CHECK (mode IN ('ARBITRATION', 'SELF_AUDIT')),
    validity_status TEXT NOT NULL CHECK (
        validity_status IN (
            'OFFICIAL',
            'SELF_AUDIT',
            'INVALID_REROLL',
            'INCOMPLETE_ERROR',
            'QUOTA_EXCEEDED'
        )
    ),
    lock_key TEXT NOT NULL,
    period_bucket TEXT NOT NULL,
    superseded_by_run_id TEXT,
    account_id TEXT NOT NULL,
    ticker TEXT NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('BUY', 'ADD', 'TRIM', 'SELL', 'SHORT')),
    horizon TEXT NOT NULL CHECK (horizon IN ('CORE', 'SWING')),
    proposed_notional_usd TEXT,
    proposed_shares TEXT,
    prior_7d_self_audit_count INTEGER NOT NULL DEFAULT 0,
    prior_7d_self_audit_meta_json TEXT NOT NULL DEFAULT '[]',
    evidence_sha256 TEXT NOT NULL,
    evidence_bundle_json TEXT NOT NULL,
    gate_passed INTEGER NOT NULL CHECK (gate_passed IN (0, 1)),
    gate_reasons_json TEXT NOT NULL DEFAULT '[]',
    code_veto_triggered INTEGER NOT NULL DEFAULT 0 CHECK (code_veto_triggered IN (0, 1)),
    code_veto_reasons_json TEXT NOT NULL DEFAULT '[]',
    model_a_id TEXT,
    model_b_id TEXT,
    bull_model_id TEXT,
    bear_model_id TEXT,
    debate_dossier_json TEXT,
    model_a_raw_response TEXT,
    model_b_raw_response TEXT,
    model_a_verdict_json TEXT,
    model_b_verdict_json TEXT,
    final_verdict TEXT NOT NULL CHECK (
        final_verdict IN (
            'HARD_REJECT',
            'CODE_VETO',
            'RISK_VETO',
            'REJECTED',
            'NO_ACTION',
            'APPROVED_CONSERVATIVE',
            'APPROVED',
            'INCOMPLETE_ERROR'
        )
    ),
    final_position_cap_pct TEXT NOT NULL DEFAULT '0',
    final_max_order_usd TEXT NOT NULL DEFAULT '0',
    final_max_shares TEXT NOT NULL DEFAULT '0',
    total_cost_usd TEXT NOT NULL DEFAULT '0',
    verdict_card_md TEXT NOT NULL DEFAULT '',
    verdict_card_png_path TEXT,
    langfuse_trace_id TEXT,
    created_at_utc TEXT NOT NULL,
    prev_run_sha256 TEXT NOT NULL,
    run_sha256 TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_arb_lock_lookup
    ON arbitration_runs (lock_key, validity_status, created_at_utc);

CREATE INDEX IF NOT EXISTS idx_arb_monthly_quota
    ON arbitration_runs (mode, validity_status, created_at_utc);

CREATE INDEX IF NOT EXISTS idx_arb_ticker_created
    ON arbitration_runs (ticker, created_at_utc);

CREATE TABLE IF NOT EXISTS post_verdict_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES arbitration_runs (run_id) ON DELETE CASCADE,
    author_alias TEXT NOT NULL DEFAULT 'operator',
    human_rationale TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_notes_run_id
    ON post_verdict_notes (run_id, created_at_utc);

CREATE TABLE IF NOT EXISTS trade_attributions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    attribution_type TEXT NOT NULL CHECK (
        attribution_type IN (
            'AI_ARBITRATED',
            'MANUAL_CONSENSUS',
            'SELF_AUDITED',
            'COUNTERFACTUAL_BLOCKED'
        )
    ),
    run_id TEXT REFERENCES arbitration_runs (run_id) ON DELETE SET NULL,
    arb_tag TEXT,
    pp_trade_external_id TEXT UNIQUE,
    account_id TEXT NOT NULL,
    ticker TEXT NOT NULL,
    action TEXT NOT NULL,
    entry_date TEXT NOT NULL,
    entry_price_usd TEXT NOT NULL,
    price_t30_usd TEXT,
    return_t30_pct TEXT,
    price_t90_usd TEXT,
    return_t90_pct TEXT,
    realized_pnl_usd TEXT,
    realized_return_pct TEXT,
    outcome_status TEXT NOT NULL DEFAULT 'OPEN' CHECK (
        outcome_status IN ('OPEN', 'CLOSED', 'COUNTERFACTUAL')
    ),
    updated_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_attr_type_status
    ON trade_attributions (attribution_type, outcome_status);

CREATE INDEX IF NOT EXISTS idx_attr_run_id
    ON trade_attributions (run_id);

CREATE TABLE IF NOT EXISTS sector_cache (
    ticker TEXT PRIMARY KEY,
    sector TEXT,
    industry TEXT,
    security_type TEXT NOT NULL CHECK (security_type IN ('EQUITY', 'ETF')),
    updated_at_utc TEXT NOT NULL
);
