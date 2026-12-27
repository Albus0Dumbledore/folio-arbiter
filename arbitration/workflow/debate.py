"""Heterogeneous 1-round Bull/Bear debate orchestrator with deterministic role swap."""

from __future__ import annotations

import asyncio
import hashlib
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from arbitration.contracts.evidence import EvidenceBundle
from arbitration.contracts.verdict import DebateDossier, DebateTurn
from arbitration.workflow.llm_client import StructuredLLMClient
from tradingagents.agents.researchers.bear_researcher import build_bear_messages
from tradingagents.agents.researchers.bull_researcher import build_bull_messages


def assign_debate_roles(
    lock_key: str,
    period_bucket: str,
    model_a: str,
    model_b: str,
) -> tuple[str, str]:
    """Deterministically assign (bull_model, bear_model) via sha256 parity."""
    digest = hashlib.sha256(f"{lock_key}:{period_bucket}".encode()).hexdigest()
    parity = int(digest, 16) % 2
    if parity == 0:
        return model_a, model_b
    return model_b, model_a


class DebateOutcome(BaseModel):
    model_config = ConfigDict(frozen=True)

    bull_model_id: str
    bear_model_id: str
    dossier: DebateDossier | None = None
    total_cost_usd: Decimal = Decimal("0")
    raw_outputs: dict[str, str] = Field(default_factory=dict)
    error: str | None = None


def _validate_turn(turn: DebateTurn, expected_stance: str, expected_round: int) -> str | None:
    if turn.stance != expected_stance:
        return f"Expected stance={expected_stance}, got {turn.stance}"
    if turn.round_index != expected_round:
        return f"Expected round_index={expected_round}, got {turn.round_index}"
    return None


async def run_heterogeneous_debate(
    *,
    bundle: EvidenceBundle,
    llm_client: StructuredLLMClient,
    model_a: str,
    model_b: str,
    lock_key: str,
    period_bucket: str,
    temperature: float = 0.15,
    max_rebuttal_rounds: int = 1,
    timeout: float = 45.0,
    max_retries: int = 2,
) -> DebateOutcome:
    """Run Round 0 opening theses + max 1 anonymized Round 1 rebuttal concurrently.

    Fail-closed: any timeout, exception, or schema failure returns a DebateOutcome
    with `error` set so the workflow short-circuits to INCOMPLETE_ERROR.
    """
    bull_model, bear_model = assign_debate_roles(lock_key, period_bucket, model_a, model_b)
    total_cost = Decimal("0")
    raw_outputs: dict[str, str] = {}

    # Round 0: Concurrent independent opening theses
    bull_r0_msgs = build_bull_messages(bundle, round_index=0)
    bear_r0_msgs = build_bear_messages(bundle, round_index=0)

    r0_results = await asyncio.gather(
        llm_client.call_structured(
            bull_model,
            bull_r0_msgs,
            DebateTurn,
            temperature=temperature,
            timeout=timeout,
            max_retries=max_retries,
        ),
        llm_client.call_structured(
            bear_model,
            bear_r0_msgs,
            DebateTurn,
            temperature=temperature,
            timeout=timeout,
            max_retries=max_retries,
        ),
        return_exceptions=True,
    )

    bull_r0_res, bear_r0_res = r0_results
    r0_errors: list[str] = []

    bull_case: DebateTurn | None = None
    if isinstance(bull_r0_res, BaseException):
        r0_errors.append(f"bull_r0 ({bull_model}): {type(bull_r0_res).__name__}: {bull_r0_res}")
    else:
        bull_turn, bull_raw, bull_cost = bull_r0_res
        total_cost += bull_cost
        raw_outputs["bull_r0"] = bull_raw
        mismatch = _validate_turn(bull_turn, "BULL", 0)
        if mismatch:
            r0_errors.append(f"bull_r0 ({bull_model}): {mismatch}")
        else:
            bull_case = bull_turn

    bear_case: DebateTurn | None = None
    if isinstance(bear_r0_res, BaseException):
        r0_errors.append(f"bear_r0 ({bear_model}): {type(bear_r0_res).__name__}: {bear_r0_res}")
    else:
        bear_turn, bear_raw, bear_cost = bear_r0_res
        total_cost += bear_cost
        raw_outputs["bear_r0"] = bear_raw
        mismatch = _validate_turn(bear_turn, "BEAR", 0)
        if mismatch:
            r0_errors.append(f"bear_r0 ({bear_model}): {mismatch}")
        else:
            bear_case = bear_turn

    if r0_errors or bull_case is None or bear_case is None:
        return DebateOutcome(
            bull_model_id=bull_model,
            bear_model_id=bear_model,
            dossier=None,
            total_cost_usd=total_cost,
            raw_outputs=raw_outputs,
            error="; ".join(r0_errors) or "Debate Round 0 failed",
        )

    bull_rebuttal: DebateTurn | None = None
    bear_rebuttal: DebateTurn | None = None

    # Round 1: Hard maximum 1 rebuttal round against anonymized OPPOSING_CASE
    effective_rebuttals = min(max(max_rebuttal_rounds, 0), 1)
    if effective_rebuttals >= 1:
        bull_r1_msgs = build_bull_messages(
            bundle, round_index=1, opposing_case=bear_case
        )
        bear_r1_msgs = build_bear_messages(
            bundle, round_index=1, opposing_case=bull_case
        )

        r1_results = await asyncio.gather(
            llm_client.call_structured(
                bull_model,
                bull_r1_msgs,
                DebateTurn,
                temperature=temperature,
                timeout=timeout,
                max_retries=max_retries,
            ),
            llm_client.call_structured(
                bear_model,
                bear_r1_msgs,
                DebateTurn,
                temperature=temperature,
                timeout=timeout,
                max_retries=max_retries,
            ),
            return_exceptions=True,
        )

        bull_r1_res, bear_r1_res = r1_results
        r1_errors: list[str] = []

        if isinstance(bull_r1_res, BaseException):
            r1_errors.append(
                f"bull_r1 ({bull_model}): {type(bull_r1_res).__name__}: {bull_r1_res}"
            )
        else:
            b_reb, b_reb_raw, b_reb_cost = bull_r1_res
            total_cost += b_reb_cost
            raw_outputs["bull_r1"] = b_reb_raw
            mismatch = _validate_turn(b_reb, "BULL", 1)
            if mismatch:
                r1_errors.append(f"bull_r1 ({bull_model}): {mismatch}")
            else:
                bull_rebuttal = b_reb

        if isinstance(bear_r1_res, BaseException):
            r1_errors.append(
                f"bear_r1 ({bear_model}): {type(bear_r1_res).__name__}: {bear_r1_res}"
            )
        else:
            r_reb, r_reb_raw, r_reb_cost = bear_r1_res
            total_cost += r_reb_cost
            raw_outputs["bear_r1"] = r_reb_raw
            mismatch = _validate_turn(r_reb, "BEAR", 1)
            if mismatch:
                r1_errors.append(f"bear_r1 ({bear_model}): {mismatch}")
            else:
                bear_rebuttal = r_reb

        if r1_errors or bull_rebuttal is None or bear_rebuttal is None:
            return DebateOutcome(
                bull_model_id=bull_model,
                bear_model_id=bear_model,
                dossier=None,
                total_cost_usd=total_cost,
                raw_outputs=raw_outputs,
                error="; ".join(r1_errors) or "Debate Round 1 failed",
            )

    # Strip all model/provider identifiers into DebateDossier
    dossier = DebateDossier(
        bull_case=bull_case,
        bear_case=bear_case,
        bull_rebuttal=bull_rebuttal,
        bear_rebuttal=bear_rebuttal,
    )
    return DebateOutcome(
        bull_model_id=bull_model,
        bear_model_id=bear_model,
        dossier=dossier,
        total_cost_usd=total_cost,
        raw_outputs=raw_outputs,
        error=None,
    )
