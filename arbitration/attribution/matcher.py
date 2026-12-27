"""Double-track attribution matcher (#ARB-... and #CONSENSUS) and manual trade binding."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal

from arbitration.audit.store import AuditStore
from arbitration.contracts.attribution import AttributionType, TradeAttributionRecord
from arbitration.providers.ledger_base import LedgerTradeSummary, PortfolioLedgerProvider

ARB_TAG_PATTERN: re.Pattern[str] = re.compile(r"#ARB-\d{2}W\d{2}-[A-Z0-9.\-]+-\d{2}")
CONSENSUS_TAG_PATTERN: re.Pattern[str] = re.compile(r"#CONSENSUS\b", re.IGNORECASE)


def extract_arb_tag(note: str | None) -> str | None:
    """Extract the first canonical #ARB-YYWww-TICKER-NN tag from a transaction note."""
    if not note:
        return None
    match = ARB_TAG_PATTERN.search(note.upper())
    return match.group(0) if match else None


def has_consensus_tag(note: str | None) -> bool:
    """Return True if a transaction note contains the #CONSENSUS manual-agreement tag."""
    if not note:
        return False
    return bool(CONSENSUS_TAG_PATTERN.search(note))


def _ensure_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(UTC)
    return dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _derive_unit_price(price_usd: Decimal, gross_amount_usd: Decimal, shares: Decimal) -> Decimal:
    if price_usd > 0:
        return price_usd
    if shares > 0 and gross_amount_usd > 0:
        return (gross_amount_usd / shares).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    return Decimal("0")


async def sync_attributions_from_ledger(
    audit_store: AuditStore,
    ledger_provider: PortfolioLedgerProvider,
    *,
    account_id: str | None = None,
    now_utc: datetime | None = None,
) -> dict[str, int]:
    """Scan raw ledger transaction notes (when supported) and match #ARB / #CONSENSUS trades."""
    counts = {
        "scanned": 0,
        "ai_arbitrated": 0,
        "manual_consensus": 0,
        "unmatched_arb_tags": 0,
    }
    if not getattr(ledger_provider, "supports_raw_notes", False):
        return counts

    now = _ensure_utc(now_utc)
    notes = await ledger_provider.list_raw_transaction_notes(account_id=account_id)
    counts["scanned"] = len(notes)

    for note_item in notes:
        arb_tag = extract_arb_tag(note_item.note)
        if arb_tag is not None:
            run = audit_store.get_run_by_arb_tag(arb_tag)
            if run is None:
                counts["unmatched_arb_tags"] += 1
                continue

            ticker = (note_item.ticker or str(run["ticker"])).strip().upper()
            entry_price = _derive_unit_price(
                note_item.price_usd,
                note_item.gross_amount_usd,
                note_item.shares,
            )
            record = TradeAttributionRecord(
                attribution_type="AI_ARBITRATED",
                run_id=str(run["run_id"]),
                arb_tag=arb_tag,
                pp_trade_external_id=note_item.tx_id,
                account_id=str(run["account_id"]),
                ticker=ticker,
                action=note_item.tx_type.strip().upper(),
                entry_date=note_item.executed_at_utc.astimezone(UTC).date(),
                entry_price_usd=entry_price,
                outcome_status="OPEN",
                updated_at_utc=now,
            )
            audit_store.upsert_attribution(record)
            counts["ai_arbitrated"] += 1
            continue

        if has_consensus_tag(note_item.note) and note_item.ticker:
            entry_price = _derive_unit_price(
                note_item.price_usd,
                note_item.gross_amount_usd,
                note_item.shares,
            )
            acct_label = note_item.account_name or note_item.account_id
            record = TradeAttributionRecord(
                attribution_type="MANUAL_CONSENSUS",
                run_id=None,
                arb_tag=None,
                pp_trade_external_id=note_item.tx_id,
                account_id=acct_label,
                ticker=note_item.ticker.strip().upper(),
                action=note_item.tx_type.strip().upper(),
                entry_date=note_item.executed_at_utc.astimezone(UTC).date(),
                entry_price_usd=entry_price,
                outcome_status="OPEN",
                updated_at_utc=now,
            )
            audit_store.upsert_attribution(record)
            counts["manual_consensus"] += 1

    return counts


def bind_trade_to_run(
    audit_store: AuditStore,
    trade: LedgerTradeSummary,
    run_id: str | None,
    attribution_type: AttributionType,
    *,
    now_utc: datetime | None = None,
) -> TradeAttributionRecord:
    """Manually bind a Portfolio Performance trade summary to an arbitration run or cohort."""
    if attribution_type == "AI_ARBITRATED" and not run_id:
        raise ValueError("run_id is required when attribution_type is 'AI_ARBITRATED'")

    run: dict[str, object] | None = None
    if run_id is not None:
        run = audit_store.get_run(run_id)
        if run is None:
            raise KeyError(f"Unknown arbitration run_id: {run_id}")

    now = _ensure_utc(now_utc)
    entry_price = _derive_unit_price(trade.price_usd, trade.gross_amount_usd, trade.shares)
    account_id = (
        str(run["account_id"])
        if run is not None and run.get("account_id")
        else (trade.account_id or trade.account_name)
    )
    arb_tag = str(run["arb_tag"]) if run is not None and run.get("arb_tag") else None

    record = TradeAttributionRecord(
        attribution_type=attribution_type,
        run_id=run_id,
        arb_tag=arb_tag,
        pp_trade_external_id=trade.trade_id,
        account_id=account_id,
        ticker=trade.ticker.strip().upper(),
        action=trade.tx_type.strip().upper(),
        entry_date=trade.executed_at_utc.astimezone(UTC).date(),
        entry_price_usd=entry_price,
        outcome_status="COUNTERFACTUAL" if attribution_type == "COUNTERFACTUAL_BLOCKED" else "OPEN",
        updated_at_utc=now,
    )
    return audit_store.upsert_attribution(record)
