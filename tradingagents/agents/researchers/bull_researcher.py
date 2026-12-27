"""Pure Bull Researcher prompt/context builder consuming frozen EvidenceBundle facts."""

from __future__ import annotations

from arbitration.contracts.evidence import EvidenceBundle
from arbitration.contracts.verdict import DebateTurn

from ._prompt_utils import format_opposing_case, serialize_evidence_bundle


def build_bull_messages(
    bundle: EvidenceBundle,
    *,
    round_index: int = 0,
    opposing_case: DebateTurn | None = None,
) -> list[dict[str, str]]:
    """Build structured Bull Researcher prompt messages from frozen EvidenceBundle only."""
    if round_index not in (0, 1):
        raise ValueError(f"round_index must be 0 or 1, got {round_index}")
    if round_index == 1 and opposing_case is None:
        raise ValueError("opposing_case is required for rebuttal round_index=1")

    system_prompt = (
        "You are an objective Bull Equity/ETF Researcher in a strict blind pre-trade arbitration.\n"
        "Your mandate:\n"
        "1. Build the strongest fact-grounded BULL case based ONLY on the frozen EvidenceBundle below.\n"
        "2. Ground every claim in explicit evidence IDs from [MKT], [FUND], [ACCT], or [N1..N10].\n"
        "3. Do NOT fabricate external metrics, dates, news, or human opinions.\n"
        "4. Even as the Bull Researcher, state a concrete, honest worst_case_scenario.\n"
        "5. Output ONLY a valid JSON object matching the DebateTurn schema with:\n"
        f"   - stance: \"BULL\"\n"
        f"   - round_index: {round_index}\n"
        "   - core_thesis: concise 1-2 sentence bull thesis\n"
        "   - key_points: list of concise evidence-backed bullish arguments\n"
        "   - worst_case_scenario: concrete downside risk if thesis breaks\n"
        "   - rebuttal_points: empty list [] in round 0; direct refutations of OPPOSING_CASE in round 1\n"
        "   - cited_evidence_ids: non-empty list of cited IDs (e.g. [\"MKT\", \"FUND\", \"N1\"])\n"
    )

    evidence_text = serialize_evidence_bundle(bundle)
    if round_index == 0:
        user_prompt = (
            f"ROUND 0 — OPENING BULL CASE\n"
            f"Target: {bundle.request.action} {bundle.request.ticker} ({bundle.request.horizon} horizon)\n\n"
            f"{evidence_text}\n\n"
            "Produce your structured DebateTurn (stance='BULL', round_index=0)."
        )
    else:
        assert opposing_case is not None
        opposing_text = format_opposing_case(opposing_case)
        user_prompt = (
            f"ROUND 1 — BULL REBUTTAL\n"
            f"Target: {bundle.request.action} {bundle.request.ticker} ({bundle.request.horizon} horizon)\n\n"
            f"{evidence_text}\n\n"
            f"{opposing_text}\n\n"
            "Directly address and refute the OPPOSING_CASE using ONLY the frozen EvidenceBundle facts.\n"
            "Populate rebuttal_points with your specific counter-arguments.\n"
            "Produce your structured DebateTurn (stance='BULL', round_index=1)."
        )

    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


class BullResearcher:
    """Stateless prompt builder for the Bull Researcher role."""

    stance = "BULL"

    def build_messages(
        self,
        bundle: EvidenceBundle,
        *,
        round_index: int = 0,
        opposing_case: DebateTurn | None = None,
    ) -> list[dict[str, str]]:
        return build_bull_messages(
            bundle,
            round_index=round_index,
            opposing_case=opposing_case,
        )
