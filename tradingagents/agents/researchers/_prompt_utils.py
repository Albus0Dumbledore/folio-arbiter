"""Pure, anonymized prompt/context serialization helpers for researchers."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from arbitration.contracts.evidence import EvidenceBundle
from arbitration.contracts.verdict import DebateTurn


def _fmt_val(value: object) -> str:
    if value is None:
        return "N/A"
    if isinstance(value, Decimal):
        if value == 0:
            return "0"
        return format(value.normalize(), "f")
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def serialize_evidence_bundle(bundle: EvidenceBundle) -> str:
    """Serialize a frozen EvidenceBundle into deterministic, tagged fact blocks.

    Strictly includes ONLY frozen market, fundamental, account, and news facts
    ([MKT], [FUND], [ACCT], [N1..N10]). Never includes human rationale,
    post_verdict_notes, or model/provider identities.
    """
    req = bundle.request
    mkt = bundle.market
    fund = bundle.fundamentals
    acct = bundle.account

    sizing_desc = "UNSPECIFIED"
    if req.proposed_notional_usd is not None:
        sizing_desc = f"proposed_notional_usd={_fmt_val(req.proposed_notional_usd)}"
    elif req.proposed_shares is not None:
        sizing_desc = f"proposed_shares={_fmt_val(req.proposed_shares)}"

    lines: list[str] = [
        "=== FROZEN ARBITRATION REQUEST ===",
        f"mode={req.mode} | ticker={req.ticker} | action={req.action} | horizon={req.horizon} | {sizing_desc}",
        f"frozen_at_utc={_fmt_val(bundle.frozen_at_utc)} | bundle_sha256={bundle.bundle_sha256}",
        "",
        "=== [MKT] MARKET SNAPSHOT ===",
        (
            f"[MKT] as_of_utc={_fmt_val(mkt.as_of_utc)} | last_price={_fmt_val(mkt.last_price)} | "
            f"prev_close={_fmt_val(mkt.prev_close)} | ohlcv_bars_count={mkt.ohlcv_bars_count}"
        ),
        (
            f"[MKT] return_5d_pct={_fmt_val(mkt.return_5d_pct)} | return_20d_pct={_fmt_val(mkt.return_20d_pct)} | "
            f"pct_above_ma20={_fmt_val(mkt.pct_above_ma20)} | rsi_14={_fmt_val(mkt.rsi_14)}"
        ),
        (
            f"[MKT] ma20={_fmt_val(mkt.ma20)} | ma50={_fmt_val(mkt.ma50)} | ma200={_fmt_val(mkt.ma200)} | "
            f"high_52w={_fmt_val(mkt.high_52w)} | low_52w={_fmt_val(mkt.low_52w)} | "
            f"avg_daily_dollar_vol_20d={_fmt_val(mkt.avg_daily_dollar_vol_20d)}"
        ),
        "",
        "=== [FUND] FUNDAMENTAL SNAPSHOT ===",
        (
            f"[FUND] security_type={fund.security_type} | sector={_fmt_val(fund.sector)} | "
            f"industry={_fmt_val(fund.industry)} | leveraged_or_inverse_etf={fund.is_leveraged_or_inverse_etf} | "
            f"etf_leverage_factor={_fmt_val(fund.etf_leverage_factor)}"
        ),
        (
            f"[FUND] ttm_net_income_usd={_fmt_val(fund.ttm_net_income_usd)} | "
            f"ttm_diluted_eps={_fmt_val(fund.ttm_diluted_eps)} | pe_ttm={_fmt_val(fund.pe_ttm)} | "
            f"revenue_yoy_pct={_fmt_val(fund.revenue_yoy_pct)}"
        ),
        (
            f"[FUND] next_earnings_date={_fmt_val(fund.next_earnings_date)} | "
            f"trading_days_to_earnings={_fmt_val(fund.trading_days_to_earnings)} | "
            f"data_sources={','.join(fund.data_sources) if fund.data_sources else 'N/A'}"
        ),
        "",
        "=== [ACCT] ACCOUNT & RISK SNAPSHOT ===",
        (
            f"[ACCT] account_id={acct.account_id} | broker_profile_id={acct.broker_profile_id} | "
            f"account_nav_usd={_fmt_val(acct.account_nav_usd)} | "
            f"available_cash_usd={_fmt_val(acct.available_cash_usd)}"
        ),
        (
            f"[ACCT] current_shares={_fmt_val(acct.current_shares)} | "
            f"current_market_value_usd={_fmt_val(acct.current_market_value_usd)} | "
            f"current_position_pct={_fmt_val(acct.current_position_pct)}%"
        ),
        (
            f"[ACCT] current_sector_value_usd={_fmt_val(acct.current_sector_value_usd)} | "
            f"current_sector_pct={_fmt_val(acct.current_sector_pct)}% | "
            f"allow_fractional={acct.allow_fractional} | allow_market_order={acct.allow_market_order}"
        ),
        (
            f"[ACCT] estimated_commission_usd={_fmt_val(acct.estimated_commission_usd)} | "
            f"effective_max_position_pct={_fmt_val(acct.effective_max_position_pct)}% | "
            f"effective_max_order_usd={_fmt_val(acct.effective_max_order_usd)}"
        ),
        "",
        "=== [N1..N10] NEWS EVIDENCE ===",
    ]

    if not bundle.news_items:
        lines.append("No recent verified news items available.")
    else:
        for item in bundle.news_items:
            lines.append(
                f"[{item.evidence_id}] {_fmt_val(item.published_at_utc)} | {item.source} | "
                f"{item.title} — {item.summary}"
            )

    if bundle.warnings:
        lines.append("")
        lines.append("=== DATA WARNINGS ===")
        for w in bundle.warnings:
            lines.append(f"[WARN] {w}")

    return "\n".join(lines)


def format_opposing_case(opposing_case: DebateTurn) -> str:
    """Format an opposing DebateTurn as anonymized OPPOSING_CASE without model identity."""
    points = "\n".join(f"  - {pt}" for pt in opposing_case.key_points) or "  - (none)"
    rebuttals = "\n".join(f"  - {rb}" for rb in opposing_case.rebuttal_points)
    cited = ", ".join(opposing_case.cited_evidence_ids)
    sections = [
        "OPPOSING_CASE:",
        f"- round_index: {opposing_case.round_index}",
        f"- core_thesis: {opposing_case.core_thesis}",
        "- key_points:",
        points,
        f"- worst_case_scenario: {opposing_case.worst_case_scenario}",
        f"- cited_evidence_ids: [{cited}]",
    ]
    if rebuttals:
        sections.extend(["- rebuttal_points:", rebuttals])
    return "\n".join(sections)
