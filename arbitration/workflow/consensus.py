"""Parallel blind dual-judge consensus evaluator."""

from __future__ import annotations

import asyncio
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from arbitration.contracts.evidence import EvidenceBundle
from arbitration.contracts.verdict import DebateDossier, DebateTurn, JudgeVerdict
from arbitration.workflow.llm_client import StructuredLLMClient
from tradingagents.agents.researchers._prompt_utils import serialize_evidence_bundle


class ConsensusOutcome(BaseModel):
    model_config = ConfigDict(frozen=True)

    model_a_verdict: JudgeVerdict | None = None
    model_b_verdict: JudgeVerdict | None = None
    model_a_raw_response: str = ""
    model_b_raw_response: str = ""
    model_a_error: str | None = None
    model_b_error: str | None = None
    total_cost_usd: Decimal = Decimal("0")
    incomplete_error: str | None = None


def _format_turn_anonymized(label: str, turn: DebateTurn) -> str:
    points = "\n".join(f"  - {pt}" for pt in turn.key_points) or "  - (none)"
    rebuttals = "\n".join(f"  - {rb}" for rb in turn.rebuttal_points)
    cited = ", ".join(turn.cited_evidence_ids)
    lines = [
        f"[{label}]",
        f"- core_thesis: {turn.core_thesis}",
        "- key_points:",
        points,
        f"- worst_case_scenario: {turn.worst_case_scenario}",
    ]
    if rebuttals:
        lines.extend(["- rebuttal_points:", rebuttals])
    lines.append(f"- cited_evidence_ids: [{cited}]")
    return "\n".join(lines)


def serialize_debate_dossier(dossier: DebateDossier) -> str:
    """Serialize an anonymized DebateDossier with zero model/provider identities."""
    sections = [
        "=== ANONYMIZED DEBATE DOSSIER ===",
        _format_turn_anonymized("ROUND 0 — BULL CASE", dossier.bull_case),
        "",
        _format_turn_anonymized("ROUND 0 — BEAR CASE", dossier.bear_case),
    ]
    if dossier.bull_rebuttal is not None:
        sections.extend(["", _format_turn_anonymized("ROUND 1 — BULL REBUTTAL", dossier.bull_rebuttal)])
    if dossier.bear_rebuttal is not None:
        sections.extend(["", _format_turn_anonymized("ROUND 1 — BEAR REBUTTAL", dossier.bear_rebuttal)])
    return "\n".join(sections)


def build_judge_messages(
    bundle: EvidenceBundle,
    dossier: DebateDossier,
) -> list[dict[str, str]]:
    """Build blind judge prompt containing ONLY frozen EvidenceBundle + anonymized DebateDossier.

    Strictly excludes post_verdict_notes, human rationale, and model/provider identities.
    """
    system_prompt = (
        "You are an independent, risk-first Pre-Trade Investment Arbitration Judge.\n"
        "You operate in strict BLIND REVIEW mode: you have NO access to any human rationale or peer judge.\n"
        "Evaluate the proposed action solely from the frozen EvidenceBundle and the anonymized DebateDossier.\n\n"
        "Strict Judicial Rules:\n"
        "1. Capital preservation outweighs upside FOMO. If unmitigated tail risk, catalyst risk, liquidity risk, or thesis fragility is severe, set risk_veto=true, risk_veto_reason='<concise reason>', and verdict='REJECT'.\n"
        f"2. verdict MUST judge executing the SPECIFIC requested action ({bundle.request.action} {bundle.request.ticker}): "
        "'APPROVE' = execute the requested action; 'APPROVE_REDUCED' = execute a smaller/conservative version of the requested action; "
        "'REJECT' = do NOT execute the requested action (keep current holdings unchanged). "
        "Critically, for TRIM/SELL requests, if you believe the position should be held rather than trimmed/sold, you MUST output 'REJECT', never 'APPROVE'.\n"
        "3. confidence is a float in [0.0, 1.0]. Only assign >= 0.75 when frozen facts clearly support the action.\n"
        "4. recommended_position_cap_pct is a Decimal percentage in [0, 100] (never exceeding [ACCT] effective_max_position_pct on BUY/ADD).\n"
        "5. top_3_fatal_risks MUST contain EXACTLY 3 concise strings grounded in evidence IDs.\n"
        "6. invalidation_conditions MUST contain 1 to 3 quantifiable conditions using metric in "
        "{'PRICE_BELOW', 'PRICE_ABOVE', 'DRAWDOWN_PCT', 'FUNDAMENTAL_EVENT', 'TIME_STOP_DAYS'}.\n"
        "7. cited_evidence_ids MUST be a non-empty list of cited IDs (e.g. ['MKT', 'FUND', 'ACCT', 'N1']).\n"
        "8. Output ONLY a valid JSON object conforming strictly to JudgeVerdict."
    )

    evidence_text = serialize_evidence_bundle(bundle)
    dossier_text = serialize_debate_dossier(dossier)
    user_prompt = (
        f"ADJUDICATE REQUEST: {bundle.request.mode} | {bundle.request.action} {bundle.request.ticker} "
        f"| horizon={bundle.request.horizon}\n\n"
        f"{evidence_text}\n\n"
        f"{dossier_text}\n\n"
        "Return your independent JudgeVerdict JSON."
    )

    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


async def run_parallel_blind_judges(
    *,
    bundle: EvidenceBundle,
    dossier: DebateDossier,
    llm_client: StructuredLLMClient,
    model_a: str,
    model_b: str,
    temperature: float = 0.15,
    timeout: float = 45.0,
    max_retries: int = 2,
) -> ConsensusOutcome:
    """Run MODEL_A and MODEL_B in parallel with identical blind prompt."""
    messages = build_judge_messages(bundle, dossier)

    res_a, res_b = await asyncio.gather(
        llm_client.call_structured(
            model_a,
            messages,
            JudgeVerdict,
            temperature=temperature,
            timeout=timeout,
            max_retries=max_retries,
        ),
        llm_client.call_structured(
            model_b,
            messages,
            JudgeVerdict,
            temperature=temperature,
            timeout=timeout,
            max_retries=max_retries,
        ),
        return_exceptions=True,
    )

    total_cost = Decimal("0")
    verdict_a: JudgeVerdict | None = None
    verdict_b: JudgeVerdict | None = None
    raw_a = ""
    raw_b = ""
    err_a: str | None = None
    err_b: str | None = None

    if isinstance(res_a, BaseException):
        err_a = f"{type(res_a).__name__}: {res_a}"
    else:
        verdict_a, raw_a, cost_a = res_a
        total_cost += cost_a

    if isinstance(res_b, BaseException):
        err_b = f"{type(res_b).__name__}: {res_b}"
    else:
        verdict_b, raw_b, cost_b = res_b
        total_cost += cost_b

    errors: list[str] = []
    if err_a:
        errors.append(f"Model A ({model_a}) failed: {err_a}")
    if err_b:
        errors.append(f"Model B ({model_b}) failed: {err_b}")

    return ConsensusOutcome(
        model_a_verdict=verdict_a,
        model_b_verdict=verdict_b,
        model_a_raw_response=raw_a,
        model_b_raw_response=raw_b,
        model_a_error=err_a,
        model_b_error=err_b,
        total_cost_usd=total_cost,
        incomplete_error="; ".join(errors) if errors else None,
    )
