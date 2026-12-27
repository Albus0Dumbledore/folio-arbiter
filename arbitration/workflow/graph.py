"""LangGraph StateGraph orchestrating the end-to-end pre-trade arbitration workflow."""

from __future__ import annotations

import hashlib
import inspect
import json
import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal, TypedDict

from langgraph.graph import END, StateGraph
from pydantic import BaseModel, ConfigDict

from arbitration.config import AccountConstraintProfile, RulesConfig, RuntimeConfig
from arbitration.contracts.attribution import TradeAttributionRecord
from arbitration.contracts.evidence import EvidenceBundle
from arbitration.contracts.request import ArbitrationRequest
from arbitration.contracts.verdict import (
    CodeVetoResult,
    FinalArbitrationResult,
    FinalVerdictType,
    GateResult,
    InvalidationCondition,
    JudgeVerdict,
    ValidityStatusType,
    VerdictCardPayload,
)
from arbitration.workflow.arbiter import ArbiterDecision, DeterministicArbiter
from arbitration.workflow.consensus import ConsensusOutcome, run_parallel_blind_judges
from arbitration.workflow.debate import DebateOutcome, run_heterogeneous_debate
from arbitration.workflow.llm_client import HeterogeneousLLMClient, StructuredLLMClient

logger = logging.getLogger(__name__)

BLOCKED_COUNTERFACTUAL_VERDICTS: frozenset[str] = frozenset(
    {"HARD_REJECT", "CODE_VETO", "RISK_VETO", "REJECTED", "NO_ACTION"}
)


class LockCheckSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    lock_key: str
    period_bucket: str
    is_reroll: bool = False
    official_run_id: str | None = None
    monthly_official_used: int = 0
    prior_7d_self_audit_count: int = 0
    prior_7d_self_audit_meta_json: str = "[]"
    prior_7d_self_audit_last_utc: datetime | None = None


class ArbitrationGraphState(TypedDict, total=False):
    request: ArbitrationRequest
    now_utc: datetime
    run_id: str
    lock_key: str
    period_bucket: str
    is_reroll: bool
    official_run_id: str | None
    monthly_official_used: int
    prior_7d_self_audit_count: int
    prior_7d_self_audit_meta_json: str
    prior_7d_self_audit_last_utc: datetime | None

    bundle: EvidenceBundle | None
    evidence_error: str | None
    gate_result: GateResult | None
    code_veto_result: CodeVetoResult | None
    debate_outcome: DebateOutcome | None
    consensus_outcome: ConsensusOutcome | None
    arbiter_decision: ArbiterDecision | None

    final_verdict: FinalVerdictType
    validity_status: ValidityStatusType
    arb_tag: str | None
    final_position_cap_pct: Decimal
    final_max_order_usd: Decimal
    final_max_shares: Decimal
    decision_summary: str
    total_cost_usd: Decimal

    verdict_card_md: str
    verdict_card_png_path: str | None
    prev_run_sha256: str | None
    run_sha256: str | None
    langfuse_trace_id: str | None
    final_result: FinalArbitrationResult | None


def compute_lock_key(request: ArbitrationRequest) -> str:
    if request.action in ("BUY", "ADD"):
        direction = "BUY_SIDE"
    elif request.action in ("TRIM", "SELL"):
        direction = "SELL_SIDE"
    else:
        direction = "SHORT_SIDE"
    return f"{request.account_id}:{request.ticker}:{direction}"


def compute_period_bucket(now_utc: datetime) -> str:
    dt = now_utc if now_utc.tzinfo is not None else now_utc.replace(tzinfo=UTC)
    iso = dt.astimezone(UTC).isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _read_field(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


def _is_market_data_unavailable(exc: BaseException) -> bool:
    if type(exc).__name__ == "MarketDataUnavailableError":
        return True
    try:
        from arbitration.providers.openbb_market import MarketDataUnavailableError

        return isinstance(exc, MarketDataUnavailableError)
    except Exception:
        return False


def _default_freeze_evidence_fn():
    from arbitration.providers.evidence_freezer import freeze_evidence_bundle

    return freeze_evidence_bundle


def _default_gate_evaluator_fn():
    from arbitration.gates.deterministic_gate import evaluate_deterministic_gate

    return evaluate_deterministic_gate


def _default_risk_evaluator_fn():
    from arbitration.gates.account_risk_checker import evaluate_account_constraints

    return evaluate_account_constraints


def _default_card_renderer(payload: VerdictCardPayload, cards_dir: str) -> tuple[str, str | None]:
    """Render Markdown + PNG verdict cards via M5 renderers if available, else minimal fallback."""
    md_text: str
    png_path: str | None = None
    try:
        from arbitration.render.markdown_card import render_markdown_card

        md_text = render_markdown_card(payload)
    except Exception:
        md_text = (
            f"# {payload.final_verdict} — {payload.action} {payload.ticker}\n\n"
            f"- Run ID: `{payload.run_id}`\n"
            f"- Mode: `{payload.mode}` | Status: `{payload.validity_status}` | Tag: `{payload.arb_tag or 'N/A'}`\n"
            f"- Quota: `{payload.monthly_official_used}/{payload.monthly_official_limit}`\n"
            f"- Summary: {payload.decision_summary}\n"
            f"- Bundle SHA-256: `{payload.bundle_sha256 or 'N/A'}` | Run SHA-256: `{payload.run_sha256 or 'N/A'}`\n"
            f"- 仅决策辅助，严禁自动下单 / Decision support only\n"
        )

    try:
        from arbitration.render.png_card import render_png_card

        rendered_png = render_png_card(payload, output_dir=cards_dir)
        png_path = str(rendered_png) if rendered_png is not None else None
    except Exception:
        png_path = None

    return md_text, png_path


def _resolve_validity_status(
    *,
    mode: Literal["ARBITRATION", "SELF_AUDIT"],
    final_verdict: FinalVerdictType,
    is_reroll: bool,
    gate_result: GateResult | None,
) -> ValidityStatusType:
    if final_verdict == "INCOMPLETE_ERROR":
        return "INCOMPLETE_ERROR"
    if (
        mode == "ARBITRATION"
        and final_verdict == "HARD_REJECT"
        and gate_result is not None
        and "MONTHLY_QUOTA_EXCEEDED" in gate_result.reasons
    ):
        return "QUOTA_EXCEEDED"
    if mode == "ARBITRATION" and is_reroll:
        return "INVALID_REROLL"
    if mode == "ARBITRATION":
        return "OFFICIAL"
    return "SELF_AUDIT"


def _merge_panel_risks(
    verdict_a: JudgeVerdict | None,
    verdict_b: JudgeVerdict | None,
    gate_result: GateResult | None,
    code_veto_result: CodeVetoResult | None,
    evidence_error: str | None,
    debate_error: str | None,
    consensus_error: str | None,
) -> list[str]:
    if evidence_error:
        return [f"Evidence unavailable: {evidence_error}"]
    if gate_result is not None and not gate_result.passed:
        return [f"Deterministic gate blocked: {r}" for r in gate_result.reasons]
    if code_veto_result is not None and code_veto_result.veto_triggered:
        return [f"Account constraint veto: {r}" for r in code_veto_result.reasons]
    if debate_error:
        return [f"Debate failed: {debate_error}"]
    if consensus_error:
        return [f"Consensus failed: {consensus_error}"]

    merged: list[str] = []
    seen: set[str] = set()
    for v in (verdict_a, verdict_b):
        if v is None:
            continue
        for risk in v.top_3_fatal_risks:
            key = risk.strip().lower()
            if key not in seen:
                seen.add(key)
                merged.append(risk)
    return merged[:3]


def _merge_invalidation_conditions(
    verdict_a: JudgeVerdict | None,
    verdict_b: JudgeVerdict | None,
) -> list[InvalidationCondition]:
    merged: list[InvalidationCondition] = []
    seen: set[tuple[str, str]] = set()
    for v in (verdict_a, verdict_b):
        if v is None:
            continue
        for cond in v.invalidation_conditions:
            key = (cond.metric, cond.threshold.strip().lower())
            if key not in seen:
                seen.add(key)
                merged.append(cond)
    return merged[:3]


def _build_run_record_dict(
    *,
    state: ArbitrationGraphState,
    validity_status: ValidityStatusType,
    superseded_by_run_id: str | None,
    model_a_id: str,
    model_b_id: str,
) -> dict[str, Any]:
    req = state["request"]
    now_utc = state["now_utc"]
    bundle = state.get("bundle")
    gate_result = state.get("gate_result")
    code_veto_result = state.get("code_veto_result")
    debate_outcome = state.get("debate_outcome")
    consensus_outcome = state.get("consensus_outcome")

    dossier_json = (
        debate_outcome.dossier.model_dump_json()
        if debate_outcome is not None and debate_outcome.dossier is not None
        else None
    )
    verdict_a = consensus_outcome.model_a_verdict if consensus_outcome else None
    verdict_b = consensus_outcome.model_b_verdict if consensus_outcome else None

    evidence_sha256 = (
        bundle.bundle_sha256
        if bundle is not None
        else hashlib.sha256(
            f"UNAVAILABLE:{state.get('evidence_error') or 'unknown'}".encode()
        ).hexdigest()
    )
    evidence_bundle_json = (
        bundle.model_dump_json()
        if bundle is not None
        else json.dumps({"error": state.get("evidence_error") or "unavailable"})
    )

    return {
        "run_id": state["run_id"],
        "arb_tag": None,  # Allocated atomically inside persist_with_cards if OFFICIAL
        "mode": req.mode,
        "validity_status": validity_status,
        "lock_key": state["lock_key"],
        "period_bucket": state["period_bucket"],
        "superseded_by_run_id": superseded_by_run_id,
        "account_id": req.account_id,
        "ticker": req.ticker,
        "action": req.action,
        "horizon": req.horizon,
        "proposed_notional_usd": (
            str(req.proposed_notional_usd) if req.proposed_notional_usd is not None else None
        ),
        "proposed_shares": str(req.proposed_shares) if req.proposed_shares is not None else None,
        "prior_7d_self_audit_count": state.get("prior_7d_self_audit_count", 0),
        "prior_7d_self_audit_meta_json": state.get("prior_7d_self_audit_meta_json", "[]"),
        "evidence_sha256": evidence_sha256,
        "evidence_bundle_json": evidence_bundle_json,
        "gate_passed": gate_result.passed if gate_result is not None else False,
        "gate_reasons_json": json.dumps(gate_result.reasons if gate_result is not None else []),
        "code_veto_triggered": (
            code_veto_result.veto_triggered if code_veto_result is not None else False
        ),
        "code_veto_reasons_json": json.dumps(
            code_veto_result.reasons if code_veto_result is not None else []
        ),
        "model_a_id": model_a_id,
        "model_b_id": model_b_id,
        "bull_model_id": debate_outcome.bull_model_id if debate_outcome is not None else None,
        "bear_model_id": debate_outcome.bear_model_id if debate_outcome is not None else None,
        "debate_dossier_json": dossier_json,
        "model_a_raw_response": (
            consensus_outcome.model_a_raw_response if consensus_outcome is not None else None
        ),
        "model_b_raw_response": (
            consensus_outcome.model_b_raw_response if consensus_outcome is not None else None
        ),
        "model_a_verdict_json": verdict_a.model_dump_json() if verdict_a is not None else None,
        "model_b_verdict_json": verdict_b.model_dump_json() if verdict_b is not None else None,
        "final_verdict": state["final_verdict"],
        "final_position_cap_pct": str(state.get("final_position_cap_pct", Decimal("0"))),
        "final_max_order_usd": str(state.get("final_max_order_usd", Decimal("0.00"))),
        "final_max_shares": str(state.get("final_max_shares", Decimal("0"))),
        "total_cost_usd": str(state.get("total_cost_usd", Decimal("0"))),
        "created_at_utc": now_utc.astimezone(UTC).isoformat(),
    }


def _fallback_sha256(payload: dict[str, Any]) -> str:
    serialized = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


class ArbitrationWorkflow:
    """Compiled LangGraph orchestration for pre-trade blind arbitration."""

    def __init__(
        self,
        runtime_config: RuntimeConfig,
        *,
        market_provider: Any = None,
        ledger_provider: Any = None,
        audit_store: Any = None,
        llm_client: StructuredLLMClient | None = None,
        card_renderer: Callable[[VerdictCardPayload, str], tuple[str, str | None]] | None = None,
        webhook_sender: Callable[[VerdictCardPayload, str, str | None], Any] | None = None,
        langfuse_hook: Any | None = None,
        evidence_freezer_fn: Callable[..., Any] | None = None,
        gate_evaluator_fn: Callable[..., GateResult] | None = None,
        risk_evaluator_fn: Callable[..., CodeVetoResult] | None = None,
    ) -> None:
        self.runtime_config = runtime_config
        self.market_provider = market_provider
        self.ledger_provider = ledger_provider
        self.audit_store = audit_store
        self._llm_client = llm_client
        self.card_renderer = card_renderer or _default_card_renderer
        self.webhook_sender = webhook_sender
        self.langfuse_hook = langfuse_hook
        self.evidence_freezer_fn = evidence_freezer_fn
        self.gate_evaluator_fn = gate_evaluator_fn
        self.risk_evaluator_fn = risk_evaluator_fn
        self.graph = self._compile_graph()

    @property
    def rules(self) -> RulesConfig:
        return self.runtime_config.rules

    def _get_profile(self, account_id: str) -> AccountConstraintProfile:
        if account_id not in self.runtime_config.accounts:
            raise ValueError(f"Unknown account_id in request: {account_id!r}")
        return self.runtime_config.accounts[account_id]

    def _get_llm_client(self) -> StructuredLLMClient:
        if self._llm_client is None:
            settings = self.runtime_config.settings
            self._llm_client = HeterogeneousLLMClient(
                model_a=settings.model_a,
                model_b=settings.model_b,
                require_distinct_providers=self.rules.consensus.require_distinct_providers,
                default_temperature=self.rules.consensus.temperature,
                api_keys={
                    "gemini": settings.gemini_api_key,
                    "deepseek": settings.deepseek_api_key,
                    "openai": settings.openai_api_key,
                    "anthropic": settings.anthropic_api_key,
                },
                api_bases={
                    "gemini": settings.gemini_api_base,
                },
            )
        return self._llm_client

    def _compile_graph(self):
        workflow = StateGraph(ArbitrationGraphState)

        workflow.add_node("check_lock", self._node_check_lock)
        workflow.add_node("freeze_evidence", self._node_freeze_evidence)
        workflow.add_node("deterministic_gate", self._node_deterministic_gate)
        workflow.add_node("account_risk_check", self._node_account_risk_check)
        workflow.add_node("heterogeneous_debate", self._node_heterogeneous_debate)
        workflow.add_node("parallel_consensus", self._node_parallel_consensus)
        workflow.add_node("deterministic_arbiter", self._node_deterministic_arbiter)
        workflow.add_node("persist_and_render", self._node_persist_and_render)

        workflow.set_entry_point("check_lock")
        workflow.add_edge("check_lock", "freeze_evidence")
        workflow.add_conditional_edges(
            "freeze_evidence",
            self._route_after_freeze,
            {
                "deterministic_gate": "deterministic_gate",
                "persist_and_render": "persist_and_render",
            },
        )
        workflow.add_conditional_edges(
            "deterministic_gate",
            self._route_after_gate,
            {
                "account_risk_check": "account_risk_check",
                "persist_and_render": "persist_and_render",
            },
        )
        workflow.add_conditional_edges(
            "account_risk_check",
            self._route_after_risk,
            {
                "heterogeneous_debate": "heterogeneous_debate",
                "persist_and_render": "persist_and_render",
            },
        )
        workflow.add_conditional_edges(
            "heterogeneous_debate",
            self._route_after_debate,
            {
                "parallel_consensus": "parallel_consensus",
                "persist_and_render": "persist_and_render",
            },
        )
        workflow.add_edge("parallel_consensus", "deterministic_arbiter")
        workflow.add_edge("deterministic_arbiter", "persist_and_render")
        workflow.add_edge("persist_and_render", END)

        return workflow.compile()

    async def _node_check_lock(self, state: ArbitrationGraphState) -> dict[str, Any]:
        req = state["request"]
        self._get_profile(req.account_id)

        now_utc = state.get("now_utc") or datetime.now(UTC)
        if now_utc.tzinfo is None:
            now_utc = now_utc.replace(tzinfo=UTC)
        run_id = state.get("run_id") or str(uuid.uuid4())
        lock_key = compute_lock_key(req)
        period_bucket = compute_period_bucket(now_utc)

        is_reroll = False
        official_run_id: str | None = None
        monthly_official_used = 0
        prior_7d_count = 0
        prior_7d_meta_json = "[]"
        prior_7d_last_utc: datetime | None = None

        if self.audit_store is not None and hasattr(self.audit_store, "check_lock_and_self_audit"):
            check_fn = self.audit_store.check_lock_and_self_audit
            check_params = inspect.signature(check_fn).parameters
            if "rules" in check_params:
                lock_info = await _maybe_await(check_fn(req, self.rules, now_utc))
            else:
                lock_info = await _maybe_await(check_fn(req, now_utc))

            lock_key = _read_field(lock_info, "lock_key", lock_key) or lock_key
            period_bucket = _read_field(lock_info, "period_bucket", period_bucket) or period_bucket
            is_reroll = bool(_read_field(lock_info, "is_reroll", False))
            official_run_id = _read_field(lock_info, "official_run_id", None) or _read_field(
                lock_info, "superseded_by_run_id", None
            )
            monthly_official_used = int(_read_field(lock_info, "monthly_official_used", 0) or 0)
            prior_7d_count = int(_read_field(lock_info, "prior_7d_self_audit_count", 0) or 0)

            timestamps = _read_field(lock_info, "prior_7d_self_audit_timestamps", None)
            if timestamps is not None:
                prior_7d_meta_json = json.dumps(list(timestamps))
                if timestamps:
                    try:
                        parsed_last = datetime.fromisoformat(str(timestamps[-1]))
                        prior_7d_last_utc = (
                            parsed_last if parsed_last.tzinfo else parsed_last.replace(tzinfo=UTC)
                        )
                    except Exception:
                        prior_7d_last_utc = None
            else:
                prior_7d_meta_json = (
                    _read_field(lock_info, "prior_7d_self_audit_meta_json", "[]") or "[]"
                )
                prior_7d_last_utc = _read_field(lock_info, "prior_7d_self_audit_last_utc", None)

        return {
            "now_utc": now_utc,
            "run_id": run_id,
            "lock_key": lock_key,
            "period_bucket": period_bucket,
            "is_reroll": is_reroll,
            "official_run_id": official_run_id,
            "monthly_official_used": monthly_official_used,
            "prior_7d_self_audit_count": prior_7d_count,
            "prior_7d_self_audit_meta_json": prior_7d_meta_json,
            "prior_7d_self_audit_last_utc": prior_7d_last_utc,
            "total_cost_usd": Decimal("0"),
        }

    async def _node_freeze_evidence(self, state: ArbitrationGraphState) -> dict[str, Any]:
        req = state["request"]
        profile = self._get_profile(req.account_id)
        freezer = self.evidence_freezer_fn or _default_freeze_evidence_fn()

        try:
            freezer_params = inspect.signature(freezer).parameters
            freezer_kwargs: dict[str, Any] = {
                "request": req,
                "market_provider": self.market_provider,
                "ledger_provider": self.ledger_provider,
                "profile": profile,
                "rules": self.rules,
                "now_utc": state["now_utc"],
            }
            if "sector_cache" in freezer_params:
                freezer_kwargs["sector_cache"] = self.audit_store
            elif "store" in freezer_params:
                freezer_kwargs["store"] = self.audit_store
            bundle = await _maybe_await(freezer(**freezer_kwargs))
            return {"bundle": bundle, "evidence_error": None}
        except Exception as exc:
            if not _is_market_data_unavailable(exc):
                logger.exception("Evidence freezing failed unexpectedly: %s", exc)
            err_msg = f"{type(exc).__name__}: {exc}"
            return {
                "bundle": None,
                "evidence_error": err_msg,
                "final_verdict": "INCOMPLETE_ERROR",
                "final_position_cap_pct": Decimal("0"),
                "final_max_order_usd": Decimal("0.00"),
                "final_max_shares": Decimal("0"),
                "decision_summary": f"INCOMPLETE_ERROR: {err_msg}",
            }

    def _route_after_freeze(
        self, state: ArbitrationGraphState
    ) -> Literal["deterministic_gate", "persist_and_render"]:
        if state.get("bundle") is None or state.get("evidence_error"):
            return "persist_and_render"
        return "deterministic_gate"

    async def _node_deterministic_gate(self, state: ArbitrationGraphState) -> dict[str, Any]:
        bundle = state["bundle"]
        assert bundle is not None
        profile = self._get_profile(state["request"].account_id)
        evaluator = self.gate_evaluator_fn or _default_gate_evaluator_fn()

        sig = inspect.signature(evaluator)
        kwargs: dict[str, Any] = {
            "bundle": bundle,
            "rules": self.rules,
            "monthly_official_used": state.get("monthly_official_used", 0),
            "is_reroll": state.get("is_reroll", False),
        }
        if "profile" in sig.parameters:
            kwargs["profile"] = profile

        gate_result = evaluator(**kwargs)
        if not gate_result.passed:
            return {
                "gate_result": gate_result,
                "final_verdict": "HARD_REJECT",
                "final_position_cap_pct": Decimal("0"),
                "final_max_order_usd": Decimal("0.00"),
                "final_max_shares": Decimal("0"),
                "decision_summary": f"HARD_REJECT: {', '.join(gate_result.reasons)}",
            }
        return {"gate_result": gate_result}

    def _route_after_gate(
        self, state: ArbitrationGraphState
    ) -> Literal["account_risk_check", "persist_and_render"]:
        gate_result = state.get("gate_result")
        if gate_result is None or not gate_result.passed:
            return "persist_and_render"
        return "account_risk_check"

    async def _node_account_risk_check(self, state: ArbitrationGraphState) -> dict[str, Any]:
        bundle = state["bundle"]
        gate_result = state["gate_result"]
        assert bundle is not None and gate_result is not None
        profile = self._get_profile(state["request"].account_id)
        evaluator = self.risk_evaluator_fn or _default_risk_evaluator_fn()

        risk_result = evaluator(
            bundle,
            profile,
            gate_result.effective_max_position_pct,
        )
        if risk_result.veto_triggered:
            return {
                "code_veto_result": risk_result,
                "final_verdict": "CODE_VETO",
                "final_position_cap_pct": Decimal("0"),
                "final_max_order_usd": risk_result.max_order_usd,
                "final_max_shares": risk_result.max_shares,
                "decision_summary": f"CODE_VETO: {', '.join(risk_result.reasons)}",
            }
        return {"code_veto_result": risk_result}

    def _route_after_risk(
        self, state: ArbitrationGraphState
    ) -> Literal["heterogeneous_debate", "persist_and_render"]:
        risk_result = state.get("code_veto_result")
        if risk_result is None or risk_result.veto_triggered:
            return "persist_and_render"
        return "heterogeneous_debate"

    async def _node_heterogeneous_debate(self, state: ArbitrationGraphState) -> dict[str, Any]:
        bundle = state["bundle"]
        assert bundle is not None
        settings = self.runtime_config.settings
        llm_client = self._get_llm_client()

        outcome = await run_heterogeneous_debate(
            bundle=bundle,
            llm_client=llm_client,
            model_a=settings.model_a,
            model_b=settings.model_b,
            lock_key=state["lock_key"],
            period_bucket=state["period_bucket"],
            temperature=self.rules.consensus.temperature,
            max_rebuttal_rounds=self.rules.consensus.max_debate_rebuttal_rounds,
        )
        total_cost = state.get("total_cost_usd", Decimal("0")) + outcome.total_cost_usd

        if outcome.error or outcome.dossier is None:
            return {
                "debate_outcome": outcome,
                "total_cost_usd": total_cost,
                "final_verdict": "INCOMPLETE_ERROR",
                "final_position_cap_pct": Decimal("0"),
                "final_max_order_usd": Decimal("0.00"),
                "final_max_shares": Decimal("0"),
                "decision_summary": f"INCOMPLETE_ERROR: Debate failed ({outcome.error})",
            }
        return {"debate_outcome": outcome, "total_cost_usd": total_cost}

    def _route_after_debate(
        self, state: ArbitrationGraphState
    ) -> Literal["parallel_consensus", "persist_and_render"]:
        outcome = state.get("debate_outcome")
        if outcome is None or outcome.error or outcome.dossier is None:
            return "persist_and_render"
        return "parallel_consensus"

    async def _node_parallel_consensus(self, state: ArbitrationGraphState) -> dict[str, Any]:
        bundle = state["bundle"]
        debate_outcome = state["debate_outcome"]
        assert bundle is not None and debate_outcome is not None and debate_outcome.dossier is not None

        settings = self.runtime_config.settings
        llm_client = self._get_llm_client()

        consensus = await run_parallel_blind_judges(
            bundle=bundle,
            dossier=debate_outcome.dossier,
            llm_client=llm_client,
            model_a=settings.model_a,
            model_b=settings.model_b,
            temperature=self.rules.consensus.temperature,
        )
        total_cost = state.get("total_cost_usd", Decimal("0")) + consensus.total_cost_usd
        return {"consensus_outcome": consensus, "total_cost_usd": total_cost}

    async def _node_deterministic_arbiter(self, state: ArbitrationGraphState) -> dict[str, Any]:
        bundle = state["bundle"]
        risk_result = state["code_veto_result"]
        consensus = state["consensus_outcome"]
        assert bundle is not None and risk_result is not None and consensus is not None

        decision = DeterministicArbiter.adjudicate(
            consensus.model_a_verdict,
            consensus.model_b_verdict,
            bundle,
            risk_result,
            self.rules,
        )
        return {
            "arbiter_decision": decision,
            "final_verdict": decision.final_verdict,
            "final_position_cap_pct": decision.final_position_cap_pct,
            "final_max_order_usd": decision.final_max_order_usd,
            "final_max_shares": decision.final_max_shares,
            "decision_summary": decision.decision_summary,
        }

    async def _node_persist_and_render(self, state: ArbitrationGraphState) -> dict[str, Any]:
        req = state["request"]
        settings = self.runtime_config.settings
        profile = self._get_profile(req.account_id)
        now_utc = state["now_utc"]

        final_verdict = state["final_verdict"]
        is_reroll = bool(state.get("is_reroll", False))
        gate_result = state.get("gate_result")
        code_veto_result = state.get("code_veto_result")
        bundle = state.get("bundle")
        debate_outcome = state.get("debate_outcome")
        consensus_outcome = state.get("consensus_outcome")

        validity_status = _resolve_validity_status(
            mode=req.mode,
            final_verdict=final_verdict,
            is_reroll=is_reroll,
            gate_result=gate_result,
        )
        superseded_by = state.get("official_run_id") if validity_status == "INVALID_REROLL" else None

        monthly_used_before = int(state.get("monthly_official_used", 0))
        monthly_used_display = (
            monthly_used_before + 1 if validity_status == "OFFICIAL" else monthly_used_before
        )
        monthly_limit = self.rules.deterministic_gate.arbitration_quota.monthly_official_limit

        half_discount_applied = (
            req.mode == "ARBITRATION"
            and req.action in self.rules.deterministic_gate.buy_side_actions
        )

        verdict_a = consensus_outcome.model_a_verdict if consensus_outcome else None
        verdict_b = consensus_outcome.model_b_verdict if consensus_outcome else None

        merged_risks = _merge_panel_risks(
            verdict_a=verdict_a,
            verdict_b=verdict_b,
            gate_result=gate_result,
            code_veto_result=code_veto_result,
            evidence_error=state.get("evidence_error"),
            debate_error=debate_outcome.error if debate_outcome else None,
            consensus_error=consensus_outcome.incomplete_error if consensus_outcome else None,
        )
        merged_invalidations = _merge_invalidation_conditions(verdict_a, verdict_b)

        def _resolve_commit_summary(
            *,
            commit_validity: ValidityStatusType,
            commit_superseded_by: str | None,
            fallback_summary: str,
        ) -> str:
            if commit_validity == "INVALID_REROLL" and validity_status != "INVALID_REROLL":
                return (
                    f"INVALID_REROLL: Concurrent commit superseded this run by "
                    f"{commit_superseded_by or 'prior OFFICIAL run'} within "
                    f"{self.rules.anti_reroll.lock_window_days}-day lock window "
                    f"({fallback_summary})."
                )
            if commit_validity == "QUOTA_EXCEEDED" and validity_status != "QUOTA_EXCEEDED":
                return (
                    f"HARD_REJECT (QUOTA_EXCEEDED): Monthly official quota "
                    f"({monthly_limit}/{monthly_limit}) reached before commit."
                )
            return fallback_summary

        def _make_card_payload(
            *,
            arb_tag: str | None,
            run_sha256: str | None,
            commit_validity: ValidityStatusType = validity_status,
            commit_final_verdict: FinalVerdictType = final_verdict,
            commit_monthly_used: int = monthly_used_display,
            commit_gate_reasons: list[str] | None = None,
            commit_cap_pct: Decimal | None = None,
            commit_max_order_usd: Decimal | None = None,
            commit_max_shares: Decimal | None = None,
            commit_summary: str | None = None,
        ) -> VerdictCardPayload:
            eff_gate_reasons = (
                commit_gate_reasons
                if commit_gate_reasons is not None
                else (gate_result.reasons if gate_result else [])
            )
            eff_risks = (
                [f"Deterministic gate blocked: {r}" for r in eff_gate_reasons]
                if commit_validity == "QUOTA_EXCEEDED" and eff_gate_reasons
                else merged_risks
            )
            return VerdictCardPayload(
                run_id=state["run_id"],
                arb_tag=arb_tag,
                mode=req.mode,
                validity_status=commit_validity,
                final_verdict=commit_final_verdict,
                monthly_official_used=commit_monthly_used,
                monthly_official_limit=monthly_limit,
                prior_7d_self_audit_count=int(state.get("prior_7d_self_audit_count", 0)),
                prior_7d_self_audit_last_utc=state.get("prior_7d_self_audit_last_utc"),
                ticker=req.ticker,
                action=req.action,
                horizon=req.horizon,
                account_id=req.account_id,
                limit_only=not profile.allow_market_order,
                half_position_discount_applied=half_discount_applied,
                final_position_cap_pct=(
                    commit_cap_pct
                    if commit_cap_pct is not None
                    else state.get("final_position_cap_pct", Decimal("0"))
                ),
                final_max_order_usd=(
                    commit_max_order_usd
                    if commit_max_order_usd is not None
                    else state.get("final_max_order_usd", Decimal("0.00"))
                ),
                final_max_shares=(
                    commit_max_shares
                    if commit_max_shares is not None
                    else state.get("final_max_shares", Decimal("0"))
                ),
                estimated_commission_usd=(
                    code_veto_result.estimated_commission_usd
                    if code_veto_result is not None
                    else (
                        bundle.account.estimated_commission_usd
                        if bundle is not None
                        else Decimal("0.00")
                    )
                ),
                model_a_id=settings.model_a,
                model_b_id=settings.model_b,
                model_a_verdict=verdict_a,
                model_b_verdict=verdict_b,
                model_a_error=consensus_outcome.model_a_error if consensus_outcome else None,
                model_b_error=consensus_outcome.model_b_error if consensus_outcome else None,
                gate_reasons=eff_gate_reasons,
                code_veto_reasons=code_veto_result.reasons if code_veto_result else [],
                decision_summary=(
                    commit_summary
                    if commit_summary is not None
                    else state.get("decision_summary", "")
                ),
                top_3_fatal_risks=eff_risks,
                invalidation_conditions=merged_invalidations,
                frozen_at_utc=bundle.frozen_at_utc if bundle is not None else now_utc,
                bundle_sha256=bundle.bundle_sha256 if bundle is not None else None,
                run_sha256=run_sha256,
                warnings=bundle.warnings if bundle is not None else [],
            )

        arb_tag: str | None = None
        prev_run_sha256: str | None = None
        run_sha256: str | None = None
        verdict_card_md = ""
        verdict_card_png_path: str | None = None
        rendered_payload: VerdictCardPayload | None = None
        final_validity_status: ValidityStatusType = validity_status
        final_verdict_out: FinalVerdictType = final_verdict
        final_cap_pct = state.get("final_position_cap_pct", Decimal("0"))
        final_max_order_usd = state.get("final_max_order_usd", Decimal("0.00"))
        final_max_shares = state.get("final_max_shares", Decimal("0"))
        final_monthly_used = monthly_used_display
        final_decision_summary = state.get("decision_summary", "")
        final_gate_result = gate_result

        run_record = _build_run_record_dict(
            state=state,
            validity_status=validity_status,
            superseded_by_run_id=superseded_by,
            model_a_id=settings.model_a,
            model_b_id=settings.model_b,
        )

        if self.audit_store is not None and hasattr(self.audit_store, "persist_with_cards"):
            def _render_cb(
                record: dict[str, Any],
                prev_sha: str,
                cur_sha: str,
                allocated_tag: str | None,
            ) -> tuple[str, str | None]:
                nonlocal rendered_payload
                commit_validity: ValidityStatusType = record.get(
                    "validity_status", validity_status
                )
                commit_final_verdict: FinalVerdictType = record.get(
                    "final_verdict", final_verdict
                )
                commit_superseded_by: str | None = record.get(
                    "superseded_by_run_id", superseded_by
                )
                commit_arb_tag = allocated_tag if allocated_tag is not None else record.get("arb_tag")
                raw_gate_reasons = record.get("gate_reasons_json")
                if isinstance(raw_gate_reasons, str):
                    try:
                        commit_gate_reasons = list(json.loads(raw_gate_reasons))
                    except Exception:
                        commit_gate_reasons = gate_result.reasons if gate_result else []
                else:
                    commit_gate_reasons = gate_result.reasons if gate_result else []

                commit_cap_pct = (
                    Decimal(str(record["final_position_cap_pct"]))
                    if record.get("final_position_cap_pct") is not None
                    else final_cap_pct
                )
                commit_max_order_usd = (
                    Decimal(str(record["final_max_order_usd"]))
                    if record.get("final_max_order_usd") is not None
                    else final_max_order_usd
                )
                commit_max_shares = (
                    Decimal(str(record["final_max_shares"]))
                    if record.get("final_max_shares") is not None
                    else final_max_shares
                )
                if record.get("monthly_official_used") is not None:
                    commit_monthly_used = int(record["monthly_official_used"])
                else:
                    commit_monthly_used = (
                        monthly_used_before + 1
                        if commit_validity == "OFFICIAL"
                        else monthly_used_before
                    )
                commit_summary = _resolve_commit_summary(
                    commit_validity=commit_validity,
                    commit_superseded_by=commit_superseded_by,
                    fallback_summary=state.get("decision_summary", ""),
                )

                rendered_payload = _make_card_payload(
                    arb_tag=commit_arb_tag,
                    run_sha256=cur_sha,
                    commit_validity=commit_validity,
                    commit_final_verdict=commit_final_verdict,
                    commit_monthly_used=commit_monthly_used,
                    commit_gate_reasons=commit_gate_reasons,
                    commit_cap_pct=commit_cap_pct,
                    commit_max_order_usd=commit_max_order_usd,
                    commit_max_shares=commit_max_shares,
                    commit_summary=commit_summary,
                )
                return self.card_renderer(rendered_payload, settings.cards_dir)

            persist_fn = self.audit_store.persist_with_cards
            persist_params = inspect.signature(persist_fn).parameters
            accepts_var_kw = any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in persist_params.values()
            )
            persist_kwargs: dict[str, Any] = {}
            if accepts_var_kw or "lock_window_days" in persist_params:
                persist_kwargs["lock_window_days"] = self.rules.anti_reroll.lock_window_days
            if accepts_var_kw or "monthly_official_limit" in persist_params:
                persist_kwargs["monthly_official_limit"] = monthly_limit

            persisted = await _maybe_await(
                persist_fn(run_record, _render_cb, **persist_kwargs)
            )
            arb_tag = _read_field(persisted, "arb_tag", None)
            prev_run_sha256 = _read_field(persisted, "prev_run_sha256", None)
            run_sha256 = _read_field(persisted, "run_sha256", None)
            verdict_card_md = _read_field(persisted, "verdict_card_md", "") or ""
            verdict_card_png_path = _read_field(persisted, "verdict_card_png_path", None)

            final_validity_status = _read_field(persisted, "validity_status", validity_status)
            final_verdict_out = _read_field(persisted, "final_verdict", final_verdict)
            superseded_by = _read_field(persisted, "superseded_by_run_id", superseded_by)

            persisted_cap = _read_field(persisted, "final_position_cap_pct", None)
            if persisted_cap is not None:
                final_cap_pct = Decimal(str(persisted_cap))
            persisted_max_usd = _read_field(persisted, "final_max_order_usd", None)
            if persisted_max_usd is not None:
                final_max_order_usd = Decimal(str(persisted_max_usd))
            persisted_max_shares = _read_field(persisted, "final_max_shares", None)
            if persisted_max_shares is not None:
                final_max_shares = Decimal(str(persisted_max_shares))

            persisted_monthly_used = _read_field(persisted, "monthly_official_used", None)
            if persisted_monthly_used is not None:
                final_monthly_used = int(persisted_monthly_used)
            else:
                final_monthly_used = (
                    monthly_used_before + 1
                    if final_validity_status == "OFFICIAL"
                    else monthly_used_before
                )

            raw_persisted_reasons = _read_field(persisted, "gate_reasons_json", None)
            if isinstance(raw_persisted_reasons, str):
                try:
                    persisted_gate_reasons = list(json.loads(raw_persisted_reasons))
                except Exception:
                    persisted_gate_reasons = (
                        gate_result.reasons if gate_result is not None else []
                    )
            else:
                persisted_gate_reasons = (
                    gate_result.reasons if gate_result is not None else []
                )
            persisted_gate_passed = bool(
                _read_field(
                    persisted,
                    "gate_passed",
                    gate_result.passed if gate_result is not None else False,
                )
            )
            if gate_result is not None and (
                gate_result.passed != persisted_gate_passed
                or gate_result.reasons != persisted_gate_reasons
            ):
                final_gate_result = GateResult(
                    passed=persisted_gate_passed,
                    reasons=persisted_gate_reasons,
                    sell_side_exempt=gate_result.sell_side_exempt,
                    effective_max_position_pct=gate_result.effective_max_position_pct,
                )

            final_decision_summary = (
                rendered_payload.decision_summary
                if rendered_payload is not None
                else _resolve_commit_summary(
                    commit_validity=final_validity_status,
                    commit_superseded_by=superseded_by,
                    fallback_summary=state.get("decision_summary", ""),
                )
            )
        else:
            prev_run_sha256 = "GENESIS"
            run_sha256 = _fallback_sha256({**run_record, "prev_run_sha256": prev_run_sha256})
            rendered_payload = _make_card_payload(arb_tag=arb_tag, run_sha256=run_sha256)
            verdict_card_md, verdict_card_png_path = self.card_renderer(
                rendered_payload, settings.cards_dir
            )

        # Create COUNTERFACTUAL_BLOCKED attribution for blocked runs (exclude INCOMPLETE_ERROR / QUOTA_EXCEEDED)
        if (
            final_verdict_out in BLOCKED_COUNTERFACTUAL_VERDICTS
            and final_validity_status != "QUOTA_EXCEEDED"
            and bundle is not None
            and bundle.market.last_price > 0
            and self.audit_store is not None
        ):
            entry_dt = now_utc.astimezone(UTC).date()
            try:
                if hasattr(self.audit_store, "record_counterfactual_blocked"):
                    await _maybe_await(
                        self.audit_store.record_counterfactual_blocked(
                            run_id=state["run_id"],
                            arb_tag=arb_tag,
                            account_id=req.account_id,
                            ticker=req.ticker,
                            action=req.action,
                            entry_date=entry_dt,
                            entry_price_usd=bundle.market.last_price,
                            updated_at_utc=now_utc.astimezone(UTC),
                        )
                    )
                else:
                    cf_record = TradeAttributionRecord(
                        attribution_type="COUNTERFACTUAL_BLOCKED",
                        run_id=state["run_id"],
                        arb_tag=arb_tag,
                        account_id=req.account_id,
                        ticker=req.ticker,
                        action=req.action,
                        entry_date=entry_dt,
                        entry_price_usd=bundle.market.last_price,
                        outcome_status="COUNTERFACTUAL",
                        updated_at_utc=now_utc.astimezone(UTC),
                    )
                    for method_name in (
                        "upsert_attribution",
                        "upsert_trade_attribution",
                        "insert_trade_attribution",
                        "add_trade_attribution",
                    ):
                        if hasattr(self.audit_store, method_name):
                            await _maybe_await(getattr(self.audit_store, method_name)(cf_record))
                            break
            except Exception as exc:
                logger.warning("Counterfactual attribution write failed: %s", exc)

        if self.webhook_sender is not None and rendered_payload is not None:
            try:
                await _maybe_await(
                    self.webhook_sender(rendered_payload, verdict_card_md, verdict_card_png_path)
                )
            except Exception as exc:
                logger.warning("Webhook notification failed: %s", exc)

        langfuse_trace_id: str | None = None
        if self.langfuse_hook is not None:
            try:
                if hasattr(self.langfuse_hook, "start_trace"):
                    trace_handle = self.langfuse_hook.start_trace(
                        "arbitration_run",
                        run_id=state["run_id"],
                        metadata={
                            "mode": req.mode,
                            "ticker": req.ticker,
                            "action": req.action,
                            "validity_status": final_validity_status,
                            "final_verdict": final_verdict_out,
                            "run_sha256": run_sha256,
                        },
                    )
                    trace_handle.span(
                        "final_verdict",
                        output_data={
                            "final_verdict": final_verdict_out,
                            "validity_status": final_validity_status,
                            "arb_tag": arb_tag,
                            "total_cost_usd": str(state.get("total_cost_usd", Decimal("0"))),
                        },
                    )
                    trace_handle.score("final_verdict", final_verdict_out)
                    langfuse_trace_id = trace_handle.trace_id
                    if hasattr(self.langfuse_hook, "flush"):
                        self.langfuse_hook.flush()
                else:
                    for hook_method in ("log_run", "record_run", "trace_run"):
                        if hasattr(self.langfuse_hook, hook_method):
                            langfuse_trace_id = await _maybe_await(
                                getattr(self.langfuse_hook, hook_method)(state, run_sha256)
                            )
                            break
            except Exception as exc:
                logger.warning("Langfuse hook failed: %s", exc)

        final_result = FinalArbitrationResult(
            run_id=state["run_id"],
            arb_tag=arb_tag,
            mode=req.mode,
            validity_status=final_validity_status,
            superseded_by_run_id=superseded_by,
            final_verdict=final_verdict_out,
            final_position_cap_pct=final_cap_pct,
            final_max_order_usd=final_max_order_usd,
            final_max_shares=final_max_shares,
            decision_summary=final_decision_summary,
            gate_result=final_gate_result,
            code_veto_result=code_veto_result,
            model_a_id=settings.model_a,
            model_b_id=settings.model_b,
            model_a_verdict=verdict_a,
            model_b_verdict=verdict_b,
            prior_7d_self_audit_count=int(state.get("prior_7d_self_audit_count", 0)),
            monthly_official_used=final_monthly_used,
            monthly_official_limit=monthly_limit,
            total_cost_usd=state.get("total_cost_usd", Decimal("0")),
            bundle_sha256=bundle.bundle_sha256 if bundle is not None else None,
            prev_run_sha256=prev_run_sha256,
            run_sha256=run_sha256,
            created_at_utc=now_utc.astimezone(UTC),
        )

        return {
            "final_verdict": final_verdict_out,
            "validity_status": final_validity_status,
            "arb_tag": arb_tag,
            "final_position_cap_pct": final_cap_pct,
            "final_max_order_usd": final_max_order_usd,
            "final_max_shares": final_max_shares,
            "decision_summary": final_decision_summary,
            "gate_result": final_gate_result,
            "verdict_card_md": verdict_card_md,
            "verdict_card_png_path": verdict_card_png_path,
            "prev_run_sha256": prev_run_sha256,
            "run_sha256": run_sha256,
            "langfuse_trace_id": langfuse_trace_id,
            "final_result": final_result,
        }

    async def run_state(
        self,
        request: ArbitrationRequest,
        *,
        now_utc: datetime | None = None,
        run_id: str | None = None,
    ) -> ArbitrationGraphState:
        init_state: ArbitrationGraphState = {
            "request": request,
            "now_utc": now_utc or datetime.now(UTC),
            "run_id": run_id or str(uuid.uuid4()),
        }
        return await self.graph.ainvoke(init_state)

    async def run(
        self,
        request: ArbitrationRequest,
        *,
        now_utc: datetime | None = None,
        run_id: str | None = None,
    ) -> FinalArbitrationResult:
        final_state = await self.run_state(request, now_utc=now_utc, run_id=run_id)
        result = final_state.get("final_result")
        if result is None:
            raise RuntimeError("Arbitration graph finished without producing final_result")
        return result


def build_arbitration_graph(
    runtime_config: RuntimeConfig,
    **deps: Any,
) -> ArbitrationWorkflow:
    """Factory returning a compiled ArbitrationWorkflow."""
    return ArbitrationWorkflow(runtime_config, **deps)
