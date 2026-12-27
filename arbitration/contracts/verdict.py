from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

FinalVerdictType = Literal[
    "HARD_REJECT",
    "CODE_VETO",
    "RISK_VETO",
    "REJECTED",
    "NO_ACTION",
    "APPROVED_CONSERVATIVE",
    "APPROVED",
    "INCOMPLETE_ERROR",
]

ValidityStatusType = Literal[
    "OFFICIAL",
    "SELF_AUDIT",
    "INVALID_REROLL",
    "INCOMPLETE_ERROR",
    "QUOTA_EXCEEDED",
]


class DebateTurn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    stance: Literal["BULL", "BEAR"]
    round_index: int = Field(..., ge=0, le=1)
    core_thesis: str
    key_points: list[str]
    worst_case_scenario: str
    rebuttal_points: list[str] = Field(default_factory=list)
    cited_evidence_ids: list[str] = Field(..., min_length=1)


class DebateDossier(BaseModel):
    """Anonymized debate dossier containing zero model/provider identifiers."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    bull_case: DebateTurn
    bear_case: DebateTurn
    bull_rebuttal: DebateTurn | None = None
    bear_rebuttal: DebateTurn | None = None


class InvalidationCondition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric: Literal[
        "PRICE_BELOW",
        "PRICE_ABOVE",
        "DRAWDOWN_PCT",
        "FUNDAMENTAL_EVENT",
        "TIME_STOP_DAYS",
    ]
    threshold: str = Field(..., description="Quantifiable threshold, e.g. '118.50 USD'")
    rationale: str = Field(..., max_length=160)


class JudgeVerdict(BaseModel):
    """Strict structured verdict emitted independently by each heterogeneous judge model."""

    model_config = ConfigDict(extra="forbid")

    verdict: Literal["APPROVE", "APPROVE_REDUCED", "REJECT"]
    confidence: float = Field(..., ge=0.0, le=1.0)
    risk_veto: bool
    risk_veto_reason: str | None = Field(default=None, max_length=240)
    recommended_position_cap_pct: Decimal = Field(
        ...,
        ge=Decimal("0"),
        le=Decimal("100"),
    )
    core_thesis: str = Field(..., max_length=240)
    top_3_fatal_risks: list[str] = Field(..., min_length=3, max_length=3)
    invalidation_conditions: list[InvalidationCondition] = Field(
        ...,
        min_length=1,
        max_length=3,
    )
    cited_evidence_ids: list[str] = Field(..., min_length=1)

    @model_validator(mode="after")
    def _validate_veto_consistency(self) -> JudgeVerdict:
        if self.risk_veto and not self.risk_veto_reason:
            raise ValueError("risk_veto_reason is required when risk_veto=True")
        if self.risk_veto and self.verdict != "REJECT":
            raise ValueError("verdict must be 'REJECT' when risk_veto=True")
        return self


class GateResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    passed: bool
    reasons: list[str] = Field(default_factory=list)
    sell_side_exempt: bool = False
    effective_max_position_pct: Decimal


class CodeVetoResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    veto_triggered: bool
    reasons: list[str] = Field(default_factory=list)
    limit_only: bool = True
    max_order_usd: Decimal = Decimal("0")
    max_shares: Decimal = Decimal("0")
    estimated_commission_usd: Decimal = Decimal("0")


class FinalArbitrationResult(BaseModel):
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
    gate_result: GateResult | None = None
    code_veto_result: CodeVetoResult | None = None
    model_a_id: str | None = None
    model_b_id: str | None = None
    model_a_verdict: JudgeVerdict | None = None
    model_b_verdict: JudgeVerdict | None = None
    prior_7d_self_audit_count: int = 0
    monthly_official_used: int = 0
    monthly_official_limit: int = 3
    total_cost_usd: Decimal = Decimal("0")
    bundle_sha256: str | None = None
    prev_run_sha256: str | None = None
    run_sha256: str | None = None
    created_at_utc: datetime


class VerdictCardPayload(BaseModel):
    model_config = ConfigDict(frozen=True)

    run_id: str
    arb_tag: str | None = None
    mode: Literal["ARBITRATION", "SELF_AUDIT"]
    validity_status: ValidityStatusType
    final_verdict: FinalVerdictType
    monthly_official_used: int
    monthly_official_limit: int = 3
    prior_7d_self_audit_count: int = 0
    prior_7d_self_audit_last_utc: datetime | None = None
    ticker: str
    action: str
    horizon: str
    account_id: str
    limit_only: bool = True
    half_position_discount_applied: bool = False
    final_position_cap_pct: Decimal = Decimal("0")
    final_max_order_usd: Decimal = Decimal("0")
    final_max_shares: Decimal = Decimal("0")
    estimated_commission_usd: Decimal = Decimal("0")
    model_a_id: str | None = None
    model_b_id: str | None = None
    model_a_verdict: JudgeVerdict | None = None
    model_b_verdict: JudgeVerdict | None = None
    model_a_error: str | None = None
    model_b_error: str | None = None
    gate_reasons: list[str] = Field(default_factory=list)
    code_veto_reasons: list[str] = Field(default_factory=list)
    decision_summary: str = ""
    top_3_fatal_risks: list[str] = Field(default_factory=list)
    invalidation_conditions: list[InvalidationCondition] = Field(default_factory=list)
    frozen_at_utc: datetime | None = None
    bundle_sha256: str | None = None
    run_sha256: str | None = None
    warnings: list[str] = Field(default_factory=list)
