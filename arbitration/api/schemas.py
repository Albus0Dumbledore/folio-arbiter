"""Pydantic v2 request and response schemas for the localhost FastAPI console API."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from arbitration.config import CommissionConfig
from arbitration.contracts.attribution import (
    AttributionComparisonReport,
    AttributionType,
    TradeAttributionRecord,
)
from arbitration.contracts.verdict import (
    CodeVetoResult,
    FinalVerdictType,
    GateResult,
    InvalidationCondition,
    JudgeVerdict,
    ValidityStatusType,
)


class HealthResponse(BaseModel):
    """Health, provider validation, hash-chain integrity, and monthly quota summary."""

    model_config = ConfigDict(frozen=True)

    status: Literal["ok", "degraded"]
    service: str = "folio-arbiter"
    version: str = "0.7.1"
    distinct_providers_ok: bool
    model_a: str
    model_b: str
    pp_mcp_ok: bool
    chain_ok: bool
    chain_checked_count: int = 0
    monthly_official_used: int = 0
    monthly_official_limit: int = 3
    ledger_provider: str = "pp_mcp"
    ledger_warning: str | None = None
    db_path: str


class LedgerHoldingSummary(BaseModel):
    """Lightweight holding row exposed inside AccountOverviewItem."""

    model_config = ConfigDict(frozen=True)

    ticker: str
    name: str = ""
    shares: Decimal
    price_usd: Decimal | None = None
    market_value_usd: Decimal
    weight_pct: Decimal = Decimal("0")
    sector: str | None = None


class AccountOverviewItem(BaseModel):
    """Configured account constraint profile enriched with optional live/cached ledger summary."""

    model_config = ConfigDict(frozen=True)

    account_id: str
    pp_account_name: str
    pp_cash_account_name: str
    allow_fractional: bool
    allow_margin: bool = False
    allow_short: bool = False
    allow_market_order: bool = False
    commission: CommissionConfig
    max_single_position_pct: Decimal
    max_sector_pct: Decimal
    min_order_notional_usd: Decimal

    ledger_available: bool = False
    cash_balance_usd: Decimal | None = None
    holdings_value_usd: Decimal | None = None
    account_nav_usd: Decimal | None = None
    holdings_count: int | None = None
    holdings: list[LedgerHoldingSummary] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class AccountsResponse(BaseModel):
    """Envelope returned by GET /api/v1/accounts."""

    model_config = ConfigDict(frozen=True)

    accounts: list[AccountOverviewItem] = Field(default_factory=list)
    ledger_available: bool = False
    ledger_warning: str | None = None


class PostVerdictNoteCreate(BaseModel):
    """Strict input body for attaching an isolated post-verdict human note."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    author_alias: str = Field(default="operator", min_length=1, max_length=60)
    human_rationale: str = Field(..., min_length=1, max_length=4000)


class PostVerdictNoteResponse(BaseModel):
    """Serialized row from isolated post_verdict_notes table."""

    model_config = ConfigDict(frozen=True)

    id: int
    run_id: str
    author_alias: str
    human_rationale: str
    created_at_utc: str


class ArbitrationRunSummary(BaseModel):
    """Run summary matching `ArbitrationRunView` in web/src/api/types.ts."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    arb_tag: str | None = None
    mode: Literal["ARBITRATION", "SELF_AUDIT"]
    validity_status: ValidityStatusType
    superseded_by_run_id: str | None = None
    final_verdict: FinalVerdictType
    final_position_cap_pct: Decimal = Decimal("0")
    final_max_order_usd: Decimal = Decimal("0")
    final_max_shares: Decimal = Decimal("0")
    decision_summary: str = ""

    account_id: str
    ticker: str
    action: Literal["BUY", "ADD", "TRIM", "SELL", "SHORT"]
    horizon: Literal["CORE", "SWING"]
    proposed_notional_usd: Decimal | None = None
    proposed_shares: Decimal | None = None

    limit_only: bool = True
    half_position_discount_applied: bool = False
    estimated_commission_usd: Decimal | None = None

    gate_result: GateResult | None = None
    gate_passed: bool = False
    gate_reasons: list[str] = Field(default_factory=list)

    code_veto_result: CodeVetoResult | None = None
    code_veto_triggered: bool = False
    code_veto_reasons: list[str] = Field(default_factory=list)

    model_a_id: str | None = None
    model_b_id: str | None = None
    model_a_verdict: JudgeVerdict | None = None
    model_b_verdict: JudgeVerdict | None = None
    model_a_error: str | None = None
    model_b_error: str | None = None

    top_3_fatal_risks: list[str] = Field(default_factory=list)
    invalidation_conditions: list[InvalidationCondition] = Field(default_factory=list)

    prior_7d_self_audit_count: int = 0
    prior_7d_self_audit_last_utc: str | None = None
    monthly_official_used: int = 0
    monthly_official_limit: int = 3
    total_cost_usd: Decimal = Decimal("0")

    bundle_sha256: str | None = None
    evidence_sha256: str | None = None
    prev_run_sha256: str | None = None
    run_sha256: str | None = None
    frozen_at_utc: str | None = None
    created_at_utc: str

    verdict_card_png_path: str | None = None
    warnings: list[str] = Field(default_factory=list)


class ArbitrationRunDetail(ArbitrationRunSummary):
    """Full run detail including rendered Markdown card and isolated post-verdict notes."""

    verdict_card_md: str | None = None
    post_verdict_notes: list[PostVerdictNoteResponse] = Field(default_factory=list)


class ArbitrationRunListResponse(BaseModel):
    """List wrapper returned by GET /api/v1/arbitrations."""

    model_config = ConfigDict(frozen=True)

    items: list[ArbitrationRunSummary] = Field(default_factory=list)
    total: int = 0


class AttributionSummaryResponse(AttributionComparisonReport):
    """Attribution comparison report plus raw attribution records."""

    records: list[TradeAttributionRecord] = Field(default_factory=list)


class PPTradeItemResponse(BaseModel):
    """Portfolio Performance trade representation aligned with web `PPTradeItem`."""

    model_config = ConfigDict(frozen=True)

    trade_id: str
    external_id: str
    account_id: str
    account_name: str = ""
    ticker: str
    action: str
    tx_type: str
    entry_date: str
    executed_at_utc: datetime
    entry_price_usd: Decimal
    price: Decimal
    shares: Decimal
    notional_usd: Decimal
    net_amount_usd: Decimal
    currency: str = "USD"
    note: str | None = None


class PPTradesResponse(BaseModel):
    """Envelope returned by GET /api/v1/attributions/pp-trades."""

    model_config = ConfigDict(frozen=True)

    trades: list[PPTradeItemResponse] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class BindTradeRequest(BaseModel):
    """Request body for manually binding a PP trade to an arbitration run or cohort."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: str | None = None
    pp_trade_external_id: str = Field(..., min_length=1, max_length=200)
    attribution_type: AttributionType | None = None


class BindTradeResponse(BaseModel):
    """Response returned by POST /api/v1/attributions/bind."""

    model_config = ConfigDict(frozen=True)

    status: str = "ok"
    record: TradeAttributionRecord
    report: AttributionComparisonReport | None = None


class RefreshCounterfactualResponse(BaseModel):
    """Response returned by POST /api/v1/attributions/refresh-counterfactual."""

    model_config = ConfigDict(frozen=True)

    updated_count: int
    report: AttributionComparisonReport
