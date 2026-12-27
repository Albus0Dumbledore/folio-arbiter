from __future__ import annotations

from decimal import ROUND_DOWN, ROUND_FLOOR, ROUND_HALF_UP, Decimal

from pydantic import BaseModel, ConfigDict

from arbitration.config import AccountConstraintProfile, CommissionConfig, RulesConfig


class SizingBounds(BaseModel):
    model_config = ConfigDict(frozen=True)

    effective_max_position_pct: Decimal
    pos_cap_usd: Decimal
    sector_cap_usd: Decimal
    cash_max_usd: Decimal
    effective_max_order_usd: Decimal
    max_shares: Decimal
    estimated_commission_usd: Decimal


def estimate_commission_usd(
    notional_usd: Decimal,
    shares: Decimal,
    commission: CommissionConfig,
) -> Decimal:
    """Compute estimated order commission in USD, quantized to cents."""
    safe_notional = max(Decimal("0"), notional_usd)
    safe_shares = max(Decimal("0"), shares)
    if safe_notional <= 0 or safe_shares <= 0:
        return Decimal("0.00")
    if commission.type == "zero":
        return Decimal("0.00")
    if commission.type == "flat":
        return max(Decimal("0"), commission.flat_usd).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    # per_share_with_min
    raw = max(safe_shares * commission.per_share_usd, commission.min_usd)
    cap = safe_notional * commission.max_pct_of_notional
    return min(raw, cap).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def compute_effective_max_position_pct(
    mode: str,
    action: str,
    profile: AccountConstraintProfile,
    rules: RulesConfig,
) -> Decimal:
    """Apply the 50% half-position discount only for BUY/ADD in ARBITRATION mode."""
    if mode == "ARBITRATION" and action in rules.deterministic_gate.buy_side_actions:
        return (
            profile.max_single_position_pct
            * rules.deterministic_gate.arbitration_quota.half_position_discount_ratio
        )
    return profile.max_single_position_pct


def _max_buy_cash_after_commission(
    available_cash_usd: Decimal,
    last_price: Decimal,
    allow_fractional: bool,
    commission: CommissionConfig,
) -> Decimal:
    cash = max(Decimal("0"), available_cash_usd)
    if cash <= 0 or last_price <= 0:
        return Decimal("0.00")

    if not allow_fractional:
        shares_int = int((cash / last_price).to_integral_value(rounding=ROUND_FLOOR))
        while shares_int > 0:
            notional = Decimal(shares_int) * last_price
            comm = estimate_commission_usd(notional, Decimal(shares_int), commission)
            if notional + comm <= cash:
                return notional.quantize(Decimal("0.01"), rounding=ROUND_DOWN)
            shares_int -= 1
        return Decimal("0.00")

    # Fractional shares: converge in a few fixed-point steps so notional + comm <= cash
    guess_notional = cash
    for _ in range(4):
        shares = guess_notional / last_price
        comm = estimate_commission_usd(guess_notional, shares, commission)
        guess_notional = max(Decimal("0"), cash - comm)
    final_comm = estimate_commission_usd(
        guess_notional, guess_notional / last_price, commission
    )
    if guess_notional + final_comm > cash:
        guess_notional = max(Decimal("0"), cash - final_comm)
    return guess_notional.quantize(Decimal("0.01"), rounding=ROUND_DOWN)


def compute_account_sizing_bounds(
    *,
    mode: str,
    action: str,
    last_price: Decimal,
    account_nav_usd: Decimal,
    available_cash_usd: Decimal,
    current_shares: Decimal,
    current_market_value_usd: Decimal,
    current_sector_value_usd: Decimal,
    profile: AccountConstraintProfile,
    rules: RulesConfig | None = None,
    effective_max_position_pct: Decimal | None = None,
    proposed_notional_usd: Decimal | None = None,
    proposed_shares: Decimal | None = None,
) -> SizingBounds:
    """Single pure source of truth for position, sector, cash, lot, and commission bounds."""
    if effective_max_position_pct is not None:
        eff_pct = effective_max_position_pct
    elif rules is not None:
        eff_pct = compute_effective_max_position_pct(mode, action, profile, rules)
    else:
        ratio = Decimal("0.50") if (mode == "ARBITRATION" and action in ("BUY", "ADD")) else Decimal("1")
        eff_pct = profile.max_single_position_pct * ratio

    if action in ("SELL", "TRIM"):
        sell_value = max(Decimal("0.00"), current_market_value_usd).quantize(
            Decimal("0.01"), rounding=ROUND_DOWN
        )
        sell_shares = max(Decimal("0"), current_shares)
        if proposed_shares is not None and last_price > 0:
            est_shares = proposed_shares
            est_notional = (proposed_shares * last_price).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        elif proposed_notional_usd is not None and last_price > 0:
            est_notional = proposed_notional_usd
            est_shares = proposed_notional_usd / last_price
        else:
            est_notional = sell_value
            est_shares = sell_shares
        est_comm = estimate_commission_usd(est_notional, est_shares, profile.commission)
        return SizingBounds(
            effective_max_position_pct=eff_pct,
            pos_cap_usd=sell_value,
            sector_cap_usd=sell_value,
            cash_max_usd=sell_value,
            effective_max_order_usd=sell_value,
            max_shares=sell_shares,
            estimated_commission_usd=est_comm,
        )

    # BUY / ADD (or blocked SHORT returning zeroed bounds)
    if action == "SHORT" or account_nav_usd <= 0 or last_price <= 0:
        return SizingBounds(
            effective_max_position_pct=eff_pct,
            pos_cap_usd=Decimal("0.00"),
            sector_cap_usd=Decimal("0.00"),
            cash_max_usd=Decimal("0.00"),
            effective_max_order_usd=Decimal("0.00"),
            max_shares=Decimal("0"),
            estimated_commission_usd=Decimal("0.00"),
        )

    pos_target_usd = account_nav_usd * (eff_pct / Decimal("100"))
    pos_cap_usd = max(
        Decimal("0.00"),
        (pos_target_usd - current_market_value_usd).quantize(Decimal("0.01"), rounding=ROUND_DOWN),
    )

    sector_target_usd = account_nav_usd * (profile.max_sector_pct / Decimal("100"))
    sector_cap_usd = max(
        Decimal("0.00"),
        (sector_target_usd - current_sector_value_usd).quantize(
            Decimal("0.01"), rounding=ROUND_DOWN
        ),
    )

    cash_max_usd = _max_buy_cash_after_commission(
        available_cash_usd=available_cash_usd,
        last_price=last_price,
        allow_fractional=profile.allow_fractional,
        commission=profile.commission,
    )

    pre_lot_cap_usd = min(pos_cap_usd, sector_cap_usd, cash_max_usd)

    if not profile.allow_fractional:
        shares_int = int((pre_lot_cap_usd / last_price).to_integral_value(rounding=ROUND_FLOOR))
        while shares_int > 0:
            notional = Decimal(shares_int) * last_price
            comm = estimate_commission_usd(notional, Decimal(shares_int), profile.commission)
            if (
                notional <= pos_cap_usd
                and notional <= sector_cap_usd
                and notional + comm <= max(Decimal("0"), available_cash_usd)
            ):
                break
            shares_int -= 1
        max_shares = Decimal(max(0, shares_int))
        effective_max_order_usd = (max_shares * last_price).quantize(
            Decimal("0.01"), rounding=ROUND_DOWN
        )
    else:
        max_shares = (pre_lot_cap_usd / last_price).quantize(
            Decimal("0.00000001"), rounding=ROUND_DOWN
        )
        effective_max_order_usd = pre_lot_cap_usd.quantize(
            Decimal("0.01"), rounding=ROUND_DOWN
        )

    if proposed_shares is not None:
        est_shares = proposed_shares
        est_notional = (proposed_shares * last_price).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    elif proposed_notional_usd is not None:
        est_notional = proposed_notional_usd
        est_shares = proposed_notional_usd / last_price
    elif effective_max_order_usd > 0:
        est_notional = effective_max_order_usd
        est_shares = max_shares
    else:
        est_notional = Decimal("0")
        est_shares = Decimal("0")

    estimated_commission_usd = estimate_commission_usd(
        est_notional, est_shares, profile.commission
    )

    return SizingBounds(
        effective_max_position_pct=eff_pct,
        pos_cap_usd=pos_cap_usd,
        sector_cap_usd=sector_cap_usd,
        cash_max_usd=cash_max_usd,
        effective_max_order_usd=effective_max_order_usd,
        max_shares=max_shares,
        estimated_commission_usd=estimated_commission_usd,
    )
