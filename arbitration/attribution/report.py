"""Counterfactual T+30/T+90 backfiller and double-track cohort attribution report."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from arbitration.audit.store import AuditStore
from arbitration.contracts.attribution import (
    AttributionComparisonReport,
    CohortStats,
    CounterfactualSnapshot,
    TradeAttributionRecord,
)
from arbitration.contracts.verdict import FinalVerdictType
from arbitration.providers.openbb_market import OpenBBMarketProvider

_BUY_SIDE_ACTIONS: frozenset[str] = frozenset({"BUY", "ADD", "DELIVERY_INBOUND"})
_SELL_SIDE_ACTIONS: frozenset[str] = frozenset({"SELL", "TRIM", "DELIVERY_OUTBOUND"})

_VALID_FINAL_VERDICTS: frozenset[str] = frozenset(
    {
        "HARD_REJECT",
        "CODE_VETO",
        "RISK_VETO",
        "REJECTED",
        "NO_ACTION",
        "APPROVED_CONSERVATIVE",
        "APPROVED",
        "INCOMPLETE_ERROR",
    }
)


def _compute_return_pct(entry_price: Decimal, future_price: Decimal) -> Decimal:
    return (
        ((future_price - entry_price) / entry_price) * Decimal("100")
    ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _is_trade_win(action: str, ret_pct: Decimal) -> bool:
    upper = action.strip().upper()
    if upper in _BUY_SIDE_ACTIONS:
        return ret_pct > 0
    if upper in _SELL_SIDE_ACTIONS:
        return ret_pct < 0
    return False


def _avoided_loss(action: str, ret_pct: Decimal | None) -> bool | None:
    if ret_pct is None:
        return None
    upper = action.strip().upper()
    if upper in _BUY_SIDE_ACTIONS:
        return ret_pct < 0
    # Blocked SELL/TRIM avoided missing upside if price rose; blocked SHORT avoided loss if price rose
    return ret_pct > 0


def refresh_counterfactuals(
    audit_store: AuditStore,
    market_provider: OpenBBMarketProvider,
    as_of_date: date | None = None,
) -> int:
    """Backfill T+30 and T+90 closes/returns for elapsed attribution & counterfactual rows."""
    ref_date = as_of_date or datetime.now(UTC).date()
    now_utc = datetime.now(UTC)

    candidates = [
        rec
        for rec in audit_store.list_attributions()
        if rec.price_t30_usd is None or rec.price_t90_usd is None
    ]

    updated_count = 0
    for rec in candidates:
        if rec.id is None or rec.entry_price_usd <= 0:
            continue

        new_p30: Decimal | None = None
        new_r30: Decimal | None = None
        new_p90: Decimal | None = None
        new_r90: Decimal | None = None

        t30_target = rec.entry_date + timedelta(days=30)
        if rec.price_t30_usd is None and ref_date >= t30_target:
            res_30 = market_provider.fetch_historical_close_on_or_after(rec.ticker, t30_target)
            if res_30 is not None and res_30[1] > 0:
                new_p30 = res_30[1].quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
                new_r30 = _compute_return_pct(rec.entry_price_usd, new_p30)

        t90_target = rec.entry_date + timedelta(days=90)
        if rec.price_t90_usd is None and ref_date >= t90_target:
            res_90 = market_provider.fetch_historical_close_on_or_after(rec.ticker, t90_target)
            if res_90 is not None and res_90[1] > 0:
                new_p90 = res_90[1].quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
                new_r90 = _compute_return_pct(rec.entry_price_usd, new_p90)

        if new_p30 is not None or new_p90 is not None:
            audit_store.update_counterfactual_metrics(
                rec.id,
                price_t30_usd=new_p30,
                return_t30_pct=new_r30,
                price_t90_usd=new_p90,
                return_t90_pct=new_r90,
                updated_at_utc=now_utc,
            )
            updated_count += 1

    return updated_count


def _build_cohort_stats(records: list[TradeAttributionRecord]) -> CohortStats:
    if not records:
        return CohortStats(count=0)

    t30_recs = [r for r in records if r.return_t30_pct is not None]
    t90_recs = [r for r in records if r.return_t90_pct is not None]
    realized_recs = [r for r in records if r.realized_return_pct is not None]

    win_rate_t30: Decimal | None = None
    mean_ret_t30: Decimal | None = None
    if t30_recs:
        wins_30 = sum(
            1 for r in t30_recs if r.return_t30_pct is not None and _is_trade_win(r.action, r.return_t30_pct)
        )
        win_rate_t30 = (
            (Decimal(wins_30) / Decimal(len(t30_recs))) * Decimal("100")
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        mean_ret_t30 = (
            sum((r.return_t30_pct for r in t30_recs if r.return_t30_pct is not None), Decimal("0"))
            / Decimal(len(t30_recs))
        ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

    win_rate_t90: Decimal | None = None
    mean_ret_t90: Decimal | None = None
    if t90_recs:
        wins_90 = sum(
            1 for r in t90_recs if r.return_t90_pct is not None and _is_trade_win(r.action, r.return_t90_pct)
        )
        win_rate_t90 = (
            (Decimal(wins_90) / Decimal(len(t90_recs))) * Decimal("100")
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        mean_ret_t90 = (
            sum((r.return_t90_pct for r in t90_recs if r.return_t90_pct is not None), Decimal("0"))
            / Decimal(len(t90_recs))
        ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

    mean_realized: Decimal | None = None
    if realized_recs:
        mean_realized = (
            sum(
                (r.realized_return_pct for r in realized_recs if r.realized_return_pct is not None),
                Decimal("0"),
            )
            / Decimal(len(realized_recs))
        ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

    return CohortStats(
        count=len(records),
        win_rate_t30_pct=win_rate_t30,
        mean_return_t30_pct=mean_ret_t30,
        win_rate_t90_pct=win_rate_t90,
        mean_return_t90_pct=mean_ret_t90,
        mean_realized_return_pct=mean_realized,
    )


def build_attribution_report(
    audit_store: AuditStore,
    *,
    now_utc: datetime | None = None,
) -> AttributionComparisonReport:
    """Aggregate AI_ARBITRATED vs MANUAL_CONSENSUS vs SELF_AUDITED vs COUNTERFACTUAL_BLOCKED."""
    all_records = audit_store.list_attributions()

    ai_recs = [r for r in all_records if r.attribution_type == "AI_ARBITRATED"]
    manual_recs = [r for r in all_records if r.attribution_type == "MANUAL_CONSENSUS"]
    self_recs = [r for r in all_records if r.attribution_type == "SELF_AUDITED"]
    cf_recs = [r for r in all_records if r.attribution_type == "COUNTERFACTUAL_BLOCKED"]

    cf_items: list[CounterfactualSnapshot] = []
    for r in cf_recs:
        final_verdict: FinalVerdictType = "HARD_REJECT"
        if r.run_id:
            run_row = audit_store.get_run(r.run_id)
            if run_row is not None:
                raw_verdict = str(run_row.get("final_verdict") or "")
                if raw_verdict in _VALID_FINAL_VERDICTS:
                    final_verdict = raw_verdict  # type: ignore[assignment]

        cf_items.append(
            CounterfactualSnapshot(
                run_id=r.run_id or "",
                arb_tag=r.arb_tag,
                ticker=r.ticker,
                action=r.action,
                final_verdict=final_verdict,
                entry_date=r.entry_date,
                entry_price_usd=r.entry_price_usd,
                price_t30_usd=r.price_t30_usd,
                return_t30_pct=r.return_t30_pct,
                price_t90_usd=r.price_t90_usd,
                return_t90_pct=r.return_t90_pct,
                avoided_loss_t30=_avoided_loss(r.action, r.return_t30_pct),
                avoided_loss_t90=_avoided_loss(r.action, r.return_t90_pct),
            )
        )

    cf_t30 = [item for item in cf_items if item.avoided_loss_t30 is not None and item.return_t30_pct is not None]
    cf_t90 = [item for item in cf_items if item.avoided_loss_t90 is not None and item.return_t90_pct is not None]

    avoid_rate_t30: Decimal | None = None
    mean_cf_t30: Decimal | None = None
    if cf_t30:
        avoided_30 = sum(1 for item in cf_t30 if item.avoided_loss_t30 is True)
        avoid_rate_t30 = (
            (Decimal(avoided_30) / Decimal(len(cf_t30))) * Decimal("100")
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        mean_cf_t30 = (
            sum((item.return_t30_pct for item in cf_t30 if item.return_t30_pct is not None), Decimal("0"))
            / Decimal(len(cf_t30))
        ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

    avoid_rate_t90: Decimal | None = None
    mean_cf_t90: Decimal | None = None
    if cf_t90:
        avoided_90 = sum(1 for item in cf_t90 if item.avoided_loss_t90 is True)
        avoid_rate_t90 = (
            (Decimal(avoided_90) / Decimal(len(cf_t90))) * Decimal("100")
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        mean_cf_t90 = (
            sum((item.return_t90_pct for item in cf_t90 if item.return_t90_pct is not None), Decimal("0"))
            / Decimal(len(cf_t90))
        ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

    generated_at = now_utc or datetime.now(UTC)
    if generated_at.tzinfo is None:
        generated_at = generated_at.replace(tzinfo=UTC)

    return AttributionComparisonReport(
        generated_at_utc=generated_at.astimezone(UTC),
        ai_arbitrated=_build_cohort_stats(ai_recs),
        manual_consensus=_build_cohort_stats(manual_recs),
        self_audited=_build_cohort_stats(self_recs),
        counterfactual_blocked_count=len(cf_recs),
        counterfactual_avoidance_rate_t30_pct=avoid_rate_t30,
        counterfactual_avoidance_rate_t90_pct=avoid_rate_t90,
        counterfactual_mean_return_t30_pct=mean_cf_t30,
        counterfactual_mean_return_t90_pct=mean_cf_t90,
        counterfactual_items=cf_items,
    )
