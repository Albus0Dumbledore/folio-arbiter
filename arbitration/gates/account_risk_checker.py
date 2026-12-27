from __future__ import annotations

from decimal import Decimal

from arbitration.config import AccountConstraintProfile
from arbitration.contracts.evidence import EvidenceBundle
from arbitration.contracts.sizing import compute_account_sizing_bounds
from arbitration.contracts.verdict import CodeVetoResult


def evaluate_account_constraints(
    bundle: EvidenceBundle,
    profile: AccountConstraintProfile,
    effective_max_position_pct: Decimal,
) -> CodeVetoResult:
    """Layer-1 pure-code account constraint & sizing validator."""
    req = bundle.request
    acct = bundle.account
    mkt = bundle.market
    limit_only = not profile.allow_market_order
    reasons: list[str] = []

    if req.action == "SHORT":
        return CodeVetoResult(
            veto_triggered=True,
            reasons=["SHORT_FORBIDDEN"],
            limit_only=limit_only,
            max_order_usd=Decimal("0.00"),
            max_shares=Decimal("0"),
            estimated_commission_usd=Decimal("0.00"),
        )

    if req.action in ("SELL", "TRIM"):
        if mkt.last_price <= 0:
            return CodeVetoResult(
                veto_triggered=True,
                reasons=["INVALID_MARKET_PRICE"],
                limit_only=limit_only,
                max_order_usd=Decimal("0.00"),
                max_shares=Decimal("0"),
                estimated_commission_usd=Decimal("0.00"),
            )

        bounds = compute_account_sizing_bounds(
            mode=req.mode,
            action=req.action,
            last_price=mkt.last_price,
            account_nav_usd=acct.account_nav_usd,
            available_cash_usd=acct.available_cash_usd,
            current_shares=acct.current_shares,
            current_market_value_usd=acct.current_market_value_usd,
            current_sector_value_usd=acct.current_sector_value_usd,
            profile=profile,
            effective_max_position_pct=effective_max_position_pct,
            proposed_notional_usd=req.proposed_notional_usd,
            proposed_shares=req.proposed_shares,
        )

        if acct.current_shares <= 0:
            reasons.append("INSUFFICIENT_HOLDINGS")

        if (
            not profile.allow_fractional
            and req.proposed_shares is not None
            and req.proposed_shares % Decimal("1") != 0
            and req.proposed_shares != acct.current_shares
        ):
            reasons.append("FRACTIONAL_SHARES_FORBIDDEN")

        if req.proposed_shares is not None and req.proposed_shares > acct.current_shares:
            reasons.append("PROPOSED_EXCEEDS_HOLDINGS")

        if (
            req.proposed_notional_usd is not None
            and req.proposed_notional_usd > acct.current_market_value_usd
        ):
            reasons.append("PROPOSED_EXCEEDS_HOLDINGS")

        return CodeVetoResult(
            veto_triggered=len(reasons) > 0,
            reasons=reasons,
            limit_only=limit_only,
            max_order_usd=bounds.effective_max_order_usd,
            max_shares=bounds.max_shares,
            estimated_commission_usd=bounds.estimated_commission_usd,
        )

    # BUY / ADD
    if mkt.last_price <= 0:
        return CodeVetoResult(
            veto_triggered=True,
            reasons=["INVALID_MARKET_PRICE"],
            limit_only=limit_only,
            max_order_usd=Decimal("0.00"),
            max_shares=Decimal("0"),
            estimated_commission_usd=Decimal("0.00"),
        )

    if acct.account_nav_usd <= 0:
        return CodeVetoResult(
            veto_triggered=True,
            reasons=["INVALID_OR_ZERO_ACCOUNT_NAV"],
            limit_only=limit_only,
            max_order_usd=Decimal("0.00"),
            max_shares=Decimal("0"),
            estimated_commission_usd=Decimal("0.00"),
        )

    bounds = compute_account_sizing_bounds(
        mode=req.mode,
        action=req.action,
        last_price=mkt.last_price,
        account_nav_usd=acct.account_nav_usd,
        available_cash_usd=acct.available_cash_usd,
        current_shares=acct.current_shares,
        current_market_value_usd=acct.current_market_value_usd,
        current_sector_value_usd=acct.current_sector_value_usd,
        profile=profile,
        effective_max_position_pct=effective_max_position_pct,
        proposed_notional_usd=req.proposed_notional_usd,
        proposed_shares=req.proposed_shares,
    )

    if bounds.pos_cap_usd <= 0:
        reasons.append("SINGLE_POSITION_CAP_REACHED")

    if bounds.sector_cap_usd <= 0:
        reasons.append("SECTOR_CONCENTRATION_CAP_REACHED")

    if (
        bounds.pos_cap_usd > 0
        and bounds.sector_cap_usd > 0
        and (
            bounds.effective_max_order_usd <= Decimal("0")
            or bounds.effective_max_order_usd < profile.min_order_notional_usd
            or (not profile.allow_fractional and bounds.max_shares < 1)
        )
    ):
        reasons.append("INSUFFICIENT_CASH_OR_BELOW_MIN_ORDER")

    if req.proposed_notional_usd is not None:
        if req.proposed_notional_usd < profile.min_order_notional_usd:
            reasons.append("PROPOSED_BELOW_MIN_ORDER_NOTIONAL")
        if (
            not profile.allow_fractional
            and (req.proposed_notional_usd / mkt.last_price) < Decimal("1")
        ):
            reasons.append("PROPOSED_BELOW_ONE_WHOLE_SHARE")
        if req.proposed_notional_usd > bounds.effective_max_order_usd:
            reasons.append(
                f"PROPOSED_NOTIONAL_EXCEEDS_CAP: max_order_usd={bounds.effective_max_order_usd}"
            )

    if req.proposed_shares is not None:
        proposed_notional = req.proposed_shares * mkt.last_price
        if proposed_notional < profile.min_order_notional_usd:
            reasons.append("PROPOSED_BELOW_MIN_ORDER_NOTIONAL")
        if not profile.allow_fractional and req.proposed_shares % Decimal("1") != 0:
            reasons.append("FRACTIONAL_SHARES_FORBIDDEN")
        if req.proposed_shares > bounds.max_shares:
            reasons.append(f"PROPOSED_SHARES_EXCEEDS_CAP: max_shares={bounds.max_shares}")

    return CodeVetoResult(
        veto_triggered=len(reasons) > 0,
        reasons=reasons,
        limit_only=limit_only,
        max_order_usd=bounds.effective_max_order_usd,
        max_shares=bounds.max_shares,
        estimated_commission_usd=bounds.estimated_commission_usd,
    )
