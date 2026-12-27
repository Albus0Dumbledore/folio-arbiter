from __future__ import annotations

from decimal import Decimal

from arbitration.config import AccountConstraintProfile, RulesConfig
from arbitration.contracts.evidence import EvidenceBundle
from arbitration.contracts.sizing import compute_effective_max_position_pct
from arbitration.contracts.verdict import GateResult


def _is_leveraged_or_inverse_etf(bundle: EvidenceBundle, rules: RulesConfig) -> bool:
    blacklist = rules.deterministic_gate.etf_blacklist
    if not blacklist.block_leveraged_or_inverse:
        return False

    fundamentals = bundle.fundamentals
    if fundamentals.is_leveraged_or_inverse_etf:
        return True

    explicit_symbols = {symbol.strip().upper() for symbol in blacklist.explicit_symbols}
    if bundle.request.ticker.strip().upper() in explicit_symbols:
        return True

    return (
        fundamentals.etf_leverage_factor is not None
        and fundamentals.etf_leverage_factor != Decimal("1")
    )


def evaluate_deterministic_gate(
    bundle: EvidenceBundle,
    rules: RulesConfig,
    monthly_official_used: int,
    is_reroll: bool = False,
    profile: AccountConstraintProfile | None = None,
) -> GateResult:
    """Evaluate hard deterministic pre-trade rules with zero LLM calls."""
    req = bundle.request
    gate_cfg = rules.deterministic_gate
    market = bundle.market
    fundamentals = bundle.fundamentals

    reasons: list[str] = []
    sell_side_exempt = req.action in gate_cfg.sell_side_exempt_actions

    if profile is not None:
        effective_max_position_pct = compute_effective_max_position_pct(
            req.mode, req.action, profile, rules
        )
    else:
        effective_max_position_pct = bundle.account.effective_max_position_pct

    # 1. Unconditional block on prohibited actions (e.g. SHORT)
    if req.action in gate_cfg.block_actions_always:
        reasons.append("SHORT_FORBIDDEN")

    # 2. Monthly official quota check (ARBITRATION only, rerolls bypass to become INVALID_REROLL)
    if (
        req.mode == "ARBITRATION"
        and not is_reroll
        and monthly_official_used >= gate_cfg.arbitration_quota.monthly_official_limit
    ):
        reasons.append("MONTHLY_QUOTA_EXCEEDED")

    # 3. Buy-side filters (SELL / TRIM are strictly exempt)
    if req.action in gate_cfg.buy_side_actions:
        leveraged_or_inverse = _is_leveraged_or_inverse_etf(bundle, rules)
        if leveraged_or_inverse:
            reasons.append("LEVERAGED_OR_INVERSE_ETF")

        # Rolling price/indicator history check
        missing_price_history = (
            market.return_20d_pct is None
            or market.pct_above_ma20 is None
            or market.rsi_14 is None
            or (0 < market.ohlcv_bars_count < 50)
        )
        if gate_cfg.fail_closed_on_missing_data and missing_price_history:
            reasons.append("MISSING_REQUIRED_DATA:PRICE_HISTORY")

        is_equity = fundamentals.security_type == "EQUITY"

        # Equity sector requirement (prevents bypassing sector cap)
        if (
            is_equity
            and gate_cfg.fail_closed_on_missing_data
            and not (fundamentals.sector and fundamentals.sector.strip())
        ):
            reasons.append("MISSING_REQUIRED_DATA:SECTOR")

        # Equity negative earnings check (normal ETF exempt when configured)
        neg_cfg = gate_cfg.negative_earnings
        if neg_cfg.enabled and (is_equity or not neg_cfg.exempt_normal_etf):
            missing_net_income = (
                neg_cfg.require_positive_ttm_net_income
                and fundamentals.ttm_net_income_usd is None
            )
            missing_eps = (
                neg_cfg.require_positive_ttm_eps
                and fundamentals.ttm_diluted_eps is None
            )
            if gate_cfg.fail_closed_on_missing_data and (missing_net_income or missing_eps):
                reasons.append("MISSING_REQUIRED_DATA:EARNINGS")
            else:
                negative_net_income = (
                    neg_cfg.require_positive_ttm_net_income
                    and fundamentals.ttm_net_income_usd is not None
                    and fundamentals.ttm_net_income_usd < 0
                )
                negative_eps = (
                    neg_cfg.require_positive_ttm_eps
                    and fundamentals.ttm_diluted_eps is not None
                    and fundamentals.ttm_diluted_eps < 0
                )
                if negative_net_income or negative_eps:
                    reasons.append("NEGATIVE_EARNINGS")

        # Equity earnings window check (normal ETF exempt when configured)
        ew_cfg = gate_cfg.earnings_window
        if ew_cfg.enabled and (is_equity or not ew_cfg.exempt_normal_etf):
            if gate_cfg.fail_closed_on_missing_data and (
                fundamentals.next_earnings_date is None
                or fundamentals.trading_days_to_earnings is None
            ):
                reasons.append("MISSING_REQUIRED_DATA:EARNINGS_DATE")
            elif fundamentals.trading_days_to_earnings is not None and (
                -ew_cfg.block_trading_days_after
                <= fundamentals.trading_days_to_earnings
                <= ew_cfg.block_trading_days_before
            ):
                reasons.append("EARNINGS_WINDOW")

        # Chasing high check
        ch_cfg = gate_cfg.chasing_high
        if ch_cfg.enabled:
            momentum_chasing = (
                market.return_20d_pct is not None
                and market.pct_above_ma20 is not None
                and market.return_20d_pct > ch_cfg.return_20d_max_pct
                and market.pct_above_ma20 > ch_cfg.above_ma20_max_pct
            )
            rsi_chasing = (
                market.rsi_14 is not None
                and market.rsi_14 > ch_cfg.rsi_14_max
            )
            if momentum_chasing or rsi_chasing:
                reasons.append("CHASING_HIGH")

    return GateResult(
        passed=len(reasons) == 0,
        reasons=reasons,
        sell_side_exempt=sell_side_exempt,
        effective_max_position_pct=effective_max_position_pct,
    )
