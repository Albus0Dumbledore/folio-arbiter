"""Trade attribution matching, counterfactual T+30/T+90 refresh, and comparison reports."""

from .matcher import (
    ARB_TAG_PATTERN,
    CONSENSUS_TAG_PATTERN,
    bind_trade_to_run,
    extract_arb_tag,
    has_consensus_tag,
    sync_attributions_from_ledger,
)
from .report import build_attribution_report, refresh_counterfactuals

__all__ = [
    "ARB_TAG_PATTERN",
    "CONSENSUS_TAG_PATTERN",
    "bind_trade_to_run",
    "build_attribution_report",
    "extract_arb_tag",
    "has_consensus_tag",
    "refresh_counterfactuals",
    "sync_attributions_from_ledger",
]
