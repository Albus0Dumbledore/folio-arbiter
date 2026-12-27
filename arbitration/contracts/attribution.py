from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .verdict import FinalVerdictType

AttributionType = Literal[
    "AI_ARBITRATED",
    "MANUAL_CONSENSUS",
    "SELF_AUDITED",
    "COUNTERFACTUAL_BLOCKED",
]

OutcomeStatusType = Literal["OPEN", "CLOSED", "COUNTERFACTUAL"]


class TradeAttributionRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: int | None = None
    attribution_type: AttributionType
    run_id: str | None = None
    arb_tag: str | None = None
    pp_trade_external_id: str | None = None
    account_id: str
    ticker: str
    action: str
    entry_date: date
    entry_price_usd: Decimal
    price_t30_usd: Decimal | None = None
    return_t30_pct: Decimal | None = None
    price_t90_usd: Decimal | None = None
    return_t90_pct: Decimal | None = None
    realized_pnl_usd: Decimal | None = None
    realized_return_pct: Decimal | None = None
    outcome_status: OutcomeStatusType = "OPEN"
    updated_at_utc: datetime


class CounterfactualSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    run_id: str
    arb_tag: str | None = None
    ticker: str
    action: str
    final_verdict: FinalVerdictType
    entry_date: date
    entry_price_usd: Decimal
    price_t30_usd: Decimal | None = None
    return_t30_pct: Decimal | None = None
    price_t90_usd: Decimal | None = None
    return_t90_pct: Decimal | None = None
    avoided_loss_t30: bool | None = None
    avoided_loss_t90: bool | None = None


class CohortStats(BaseModel):
    model_config = ConfigDict(frozen=True)

    count: int = 0
    win_rate_t30_pct: Decimal | None = None
    mean_return_t30_pct: Decimal | None = None
    win_rate_t90_pct: Decimal | None = None
    mean_return_t90_pct: Decimal | None = None
    mean_realized_return_pct: Decimal | None = None


class AttributionComparisonReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    generated_at_utc: datetime
    ai_arbitrated: CohortStats = Field(default_factory=CohortStats)
    manual_consensus: CohortStats = Field(default_factory=CohortStats)
    self_audited: CohortStats = Field(default_factory=CohortStats)
    counterfactual_blocked_count: int = 0
    counterfactual_avoidance_rate_t30_pct: Decimal | None = None
    counterfactual_avoidance_rate_t90_pct: Decimal | None = None
    counterfactual_mean_return_t30_pct: Decimal | None = None
    counterfactual_mean_return_t90_pct: Decimal | None = None
    counterfactual_items: list[CounterfactualSnapshot] = Field(default_factory=list)
