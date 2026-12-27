"""Pure-code Deterministic Arbiter (zero LLM calls) implementing SPEC.md §7.4."""

from __future__ import annotations

from decimal import ROUND_DOWN, ROUND_FLOOR, Decimal

from pydantic import BaseModel, ConfigDict

from arbitration.config import RulesConfig
from arbitration.contracts.evidence import EvidenceBundle
from arbitration.contracts.verdict import CodeVetoResult, FinalVerdictType, JudgeVerdict


class ArbiterDecision(BaseModel):
    model_config = ConfigDict(frozen=True)

    final_verdict: FinalVerdictType
    final_position_cap_pct: Decimal = Decimal("0")
    final_max_order_usd: Decimal = Decimal("0")
    final_max_shares: Decimal = Decimal("0")
    decision_summary: str


def _convert_cap_to_order_bounds(
    *,
    cap_pct: Decimal,
    bundle: EvidenceBundle,
    risk_result: CodeVetoResult,
) -> tuple[Decimal, Decimal]:
    """Convert winning cap % into final_max_order_usd & final_max_shares bounded by CodeVetoResult."""
    action = bundle.request.action
    if action in ("SELL", "TRIM"):
        return risk_result.max_order_usd, risk_result.max_shares

    last_price = bundle.market.last_price
    nav = bundle.account.account_nav_usd
    if cap_pct <= 0 or last_price <= 0 or nav <= 0:
        return Decimal("0.00"), Decimal("0")

    target_pos_usd = nav * (cap_pct / Decimal("100"))
    cap_room_usd = max(
        Decimal("0.00"),
        (target_pos_usd - bundle.account.current_market_value_usd).quantize(
            Decimal("0.01"), rounding=ROUND_DOWN
        ),
    )
    bounded_usd = min(cap_room_usd, risk_result.max_order_usd)
    if bounded_usd <= 0:
        return Decimal("0.00"), Decimal("0")

    if not bundle.account.allow_fractional:
        shares_int = (bounded_usd / last_price).to_integral_value(rounding=ROUND_FLOOR)
        max_shares = min(shares_int, risk_result.max_shares)
        max_order_usd = (max_shares * last_price).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
        return max_order_usd, max_shares

    max_shares = min(
        (bounded_usd / last_price).quantize(Decimal("0.00000001"), rounding=ROUND_DOWN),
        risk_result.max_shares,
    )
    max_order_usd = min(bounded_usd, risk_result.max_order_usd).quantize(
        Decimal("0.01"), rounding=ROUND_DOWN
    )
    return max_order_usd, max_shares


class DeterministicArbiter:
    """Pure-code deterministic adjudication of dual-judge verdicts (zero LLM Chairman)."""

    @classmethod
    def adjudicate(
        cls,
        verdict_a: JudgeVerdict | None,
        verdict_b: JudgeVerdict | None,
        bundle: EvidenceBundle,
        risk_result: CodeVetoResult,
        rules: RulesConfig,
    ) -> ArbiterDecision:
        # Rule 1: Either judge failed / missing -> INCOMPLETE_ERROR
        if verdict_a is None or verdict_b is None:
            return ArbiterDecision(
                final_verdict="INCOMPLETE_ERROR",
                final_position_cap_pct=Decimal("0"),
                final_max_order_usd=Decimal("0.00"),
                final_max_shares=Decimal("0"),
                decision_summary="INCOMPLETE_ERROR: One or both parallel judges failed; quota rolled back.",
            )

        # Rule 2: Any risk_veto -> RISK_VETO
        if verdict_a.risk_veto or verdict_b.risk_veto:
            reasons: list[str] = []
            if verdict_a.risk_veto and verdict_a.risk_veto_reason:
                reasons.append(f"Judge A: {verdict_a.risk_veto_reason}")
            if verdict_b.risk_veto and verdict_b.risk_veto_reason:
                reasons.append(f"Judge B: {verdict_b.risk_veto_reason}")
            return ArbiterDecision(
                final_verdict="RISK_VETO",
                final_position_cap_pct=Decimal("0"),
                final_max_order_usd=Decimal("0.00"),
                final_max_shares=Decimal("0"),
                decision_summary=f"RISK_VETO triggered ({'; '.join(reasons) or 'unspecified'}).",
            )

        # Rule 3: Both REJECT -> REJECTED
        if verdict_a.verdict == "REJECT" and verdict_b.verdict == "REJECT":
            return ArbiterDecision(
                final_verdict="REJECTED",
                final_position_cap_pct=Decimal("0"),
                final_max_order_usd=Decimal("0.00"),
                final_max_shares=Decimal("0"),
                decision_summary="REJECTED: Both heterogeneous judges independently voted REJECT.",
            )

        # Rule 4: Direction split (one REJECT, one APPROVE/APPROVE_REDUCED) -> NO_ACTION
        if (verdict_a.verdict == "REJECT") != (verdict_b.verdict == "REJECT"):
            return ArbiterDecision(
                final_verdict="NO_ACTION",
                final_position_cap_pct=Decimal("0"),
                final_max_order_usd=Decimal("0.00"),
                final_max_shares=Decimal("0"),
                decision_summary=(
                    f"NO_ACTION: Direction split between judges "
                    f"({verdict_a.verdict} vs {verdict_b.verdict})."
                ),
            )

        # Rule 5: Confidence below threshold -> NO_ACTION
        min_conf = rules.consensus.min_confidence_threshold
        if verdict_a.confidence < min_conf or verdict_b.confidence < min_conf:
            return ArbiterDecision(
                final_verdict="NO_ACTION",
                final_position_cap_pct=Decimal("0"),
                final_max_order_usd=Decimal("0.00"),
                final_max_shares=Decimal("0"),
                decision_summary=(
                    f"NO_ACTION: Confidence below threshold {min_conf:.2f} "
                    f"(A={verdict_a.confidence:.2f}, B={verdict_b.confidence:.2f})."
                ),
            )

        # Rule 6 & 7: Compute winning cap % bounded by effective_max_position_pct and risk_result
        winning_cap = min(
            verdict_a.recommended_position_cap_pct,
            verdict_b.recommended_position_cap_pct,
            bundle.account.effective_max_position_pct,
        )
        max_order_usd, max_shares = _convert_cap_to_order_bounds(
            cap_pct=winning_cap,
            bundle=bundle,
            risk_result=risk_result,
        )

        # Rule 6: At least one APPROVE_REDUCED -> APPROVED_CONSERVATIVE
        if "APPROVE_REDUCED" in (verdict_a.verdict, verdict_b.verdict):
            return ArbiterDecision(
                final_verdict="APPROVED_CONSERVATIVE",
                final_position_cap_pct=winning_cap,
                final_max_order_usd=max_order_usd,
                final_max_shares=max_shares,
                decision_summary=(
                    f"APPROVED_CONSERVATIVE: High-confidence approval with conservative sizing "
                    f"(cap={winning_cap}%, max_order_usd={max_order_usd}, max_shares={max_shares})."
                ),
            )

        # Rule 7: Both APPROVE with high confidence -> APPROVED
        return ArbiterDecision(
            final_verdict="APPROVED",
            final_position_cap_pct=winning_cap,
            final_max_order_usd=max_order_usd,
            final_max_shares=max_shares,
            decision_summary=(
                f"APPROVED: Unanimous high-confidence approval "
                f"(cap={winning_cap}%, max_order_usd={max_order_usd}, max_shares={max_shares})."
            ),
        )
