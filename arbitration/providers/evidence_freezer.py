from __future__ import annotations

from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal

from arbitration.config import AccountConstraintProfile, RulesConfig
from arbitration.contracts.evidence import AccountPositionSnapshot, EvidenceBundle
from arbitration.contracts.request import ArbitrationRequest
from arbitration.contracts.sizing import compute_account_sizing_bounds
from arbitration.contracts.store import SectorCacheStore
from arbitration.providers.ledger_base import PortfolioLedgerProvider
from arbitration.providers.openbb_market import OpenBBMarketProvider


async def freeze_evidence_bundle(
    request: ArbitrationRequest,
    market_provider: OpenBBMarketProvider,
    ledger_provider: PortfolioLedgerProvider,
    profile: AccountConstraintProfile,
    rules: RulesConfig,
    sector_cache: SectorCacheStore | None = None,
    now_utc: datetime | None = None,
) -> EvidenceBundle:
    """
    Snapshot and freeze all market, fundamental, news, and account evidence
    into an immutable, SHA-256 committed EvidenceBundle.
    """
    frozen_at = (now_utc or datetime.now(UTC)).astimezone(UTC)
    target_ticker = request.ticker.strip().upper()

    market = market_provider.fetch_market_snapshot(target_ticker, as_of_utc=frozen_at)
    fundamentals = market_provider.fetch_fundamentals(
        target_ticker,
        rules,
        sector_cache=sector_cache,
        as_of_utc=frozen_at,
    )
    news_items = market_provider.fetch_news(target_ticker, limit=10)

    ledger_holdings = await ledger_provider.get_account_holdings(
        profile.pp_account_name,
        reporting_currency="USD",
    )

    warnings_out: list[str] = list(ledger_holdings.warnings)

    matched_holding = next(
        (h for h in ledger_holdings.holdings if h.ticker.strip().upper() == target_ticker),
        None,
    )
    current_shares = matched_holding.shares if matched_holding is not None else Decimal("0")
    if matched_holding is not None:
        if matched_holding.market_value_usd > 0:
            current_market_value_usd = matched_holding.market_value_usd
        elif current_shares > 0:
            current_market_value_usd = (current_shares * market.last_price).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        else:
            current_market_value_usd = Decimal("0.00")
    else:
        current_market_value_usd = Decimal("0.00")

    target_sector = fundamentals.sector
    current_sector_value_usd = Decimal("0.00")

    for holding in ledger_holdings.holdings:
        h_ticker = holding.ticker.strip().upper()
        if h_ticker == target_ticker:
            h_sector = target_sector
        elif holding.sector:
            h_sector = holding.sector
        else:
            sec_entry = market_provider.resolve_sector_cached(
                h_ticker,
                sector_cache,
                now_utc=frozen_at,
            )
            h_sector = sec_entry.sector

        if not h_sector:
            warn_msg = f"UNKNOWN_SECTOR:{h_ticker}"
            if warn_msg not in warnings_out:
                warnings_out.append(warn_msg)
            continue

        if target_sector and h_sector.strip().lower() == target_sector.strip().lower():
            current_sector_value_usd += holding.market_value_usd

    current_sector_value_usd = current_sector_value_usd.quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )

    account_nav_usd = ledger_holdings.account_nav_usd
    if account_nav_usd <= 0:
        current_position_pct = Decimal("0")
        current_sector_pct = Decimal("0")
    else:
        current_position_pct = (
            (current_market_value_usd / account_nav_usd) * Decimal("100")
        ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        current_sector_pct = (
            (current_sector_value_usd / account_nav_usd) * Decimal("100")
        ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

    sizing = compute_account_sizing_bounds(
        mode=request.mode,
        action=request.action,
        last_price=market.last_price,
        account_nav_usd=account_nav_usd,
        available_cash_usd=ledger_holdings.cash_balance_usd,
        current_shares=current_shares,
        current_market_value_usd=current_market_value_usd,
        current_sector_value_usd=current_sector_value_usd,
        profile=profile,
        rules=rules,
        proposed_notional_usd=request.proposed_notional_usd,
        proposed_shares=request.proposed_shares,
    )

    account_snapshot = AccountPositionSnapshot(
        account_id=request.account_id,
        broker_profile_id=profile.account_id,
        account_nav_usd=account_nav_usd,
        available_cash_usd=ledger_holdings.cash_balance_usd,
        current_shares=current_shares,
        current_market_value_usd=current_market_value_usd,
        current_position_pct=current_position_pct,
        current_sector_value_usd=current_sector_value_usd,
        current_sector_pct=current_sector_pct,
        allow_fractional=profile.allow_fractional,
        allow_market_order=profile.allow_market_order,
        estimated_commission_usd=sizing.estimated_commission_usd,
        effective_max_position_pct=sizing.effective_max_position_pct,
        effective_max_order_usd=sizing.effective_max_order_usd,
    )

    bundle_version = "1.0"
    bundle_sha256 = EvidenceBundle.compute_sha256(
        bundle_version=bundle_version,
        frozen_at_utc=frozen_at,
        request=request,
        market=market,
        fundamentals=fundamentals,
        account=account_snapshot,
        news_items=news_items,
        warnings=warnings_out,
    )

    return EvidenceBundle(
        bundle_version=bundle_version,
        frozen_at_utc=frozen_at,
        request=request,
        market=market,
        fundamentals=fundamentals,
        account=account_snapshot,
        news_items=news_items,
        warnings=warnings_out,
        bundle_sha256=bundle_sha256,
    )
