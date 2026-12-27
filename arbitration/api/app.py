"""Localhost FastAPI backend for the folio-arbiter Web Console."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from arbitration.api.schemas import (
    AccountOverviewItem,
    AccountsResponse,
    ArbitrationRunDetail,
    ArbitrationRunListResponse,
    ArbitrationRunSummary,
    AttributionSummaryResponse,
    BindTradeRequest,
    BindTradeResponse,
    HealthResponse,
    LedgerHoldingSummary,
    PostVerdictNoteCreate,
    PostVerdictNoteResponse,
    PPTradeItemResponse,
    PPTradesResponse,
    RefreshCounterfactualResponse,
)
from arbitration.attribution.matcher import bind_trade_to_run
from arbitration.attribution.report import build_attribution_report, refresh_counterfactuals
from arbitration.audit.langfuse_hook import LangfuseHook
from arbitration.audit.store import AuditStore
from arbitration.config import (
    AppSettings,
    RulesConfig,
    RuntimeConfig,
    load_accounts_config,
    load_rules_config,
    load_runtime_config,
    validate_distinct_providers,
)
from arbitration.contracts.attribution import AttributionType
from arbitration.contracts.request import ArbitrationRequest
from arbitration.contracts.verdict import (
    CodeVetoResult,
    GateResult,
    InvalidationCondition,
    JudgeVerdict,
    ValidityStatusType,
    VerdictCardPayload,
)
from arbitration.providers.ledger_base import PortfolioLedgerProvider
from arbitration.providers.openbb_market import OpenBBMarketProvider
from arbitration.providers.pp_mcp_ledger import PPMcpLedgerProvider
from arbitration.providers.pp_xml_ledger import PPXmlLedgerProvider
from arbitration.render.png_card import build_card_renderer
from arbitration.render.webhook import build_webhook_sender
from arbitration.workflow.graph import ArbitrationWorkflow
from arbitration.workflow.llm_client import StructuredLLMClient

logger = logging.getLogger(__name__)

_PACKAGE_ROOT = Path(__file__).resolve().parents[2]


def _resolve_default_runtime_config() -> RuntimeConfig:
    env_file: Path | None = None
    if not Path(".env").exists() and (_PACKAGE_ROOT / ".env").exists():
        env_file = _PACKAGE_ROOT / ".env"

    settings = AppSettings(_env_file=env_file) if env_file is not None else AppSettings()
    if not Path(settings.rules_path).exists() and (_PACKAGE_ROOT / settings.rules_path).exists():
        updates: dict[str, Any] = {
            "rules_path": str(_PACKAGE_ROOT / settings.rules_path),
        }
        if (
            not Path(settings.accounts_path).exists()
            and (_PACKAGE_ROOT / settings.accounts_path).exists()
        ):
            updates["accounts_path"] = str(_PACKAGE_ROOT / settings.accounts_path)
        if not Path(settings.db_path).is_absolute():
            updates["db_path"] = str(_PACKAGE_ROOT / settings.db_path)
        if not Path(settings.cards_dir).is_absolute():
            updates["cards_dir"] = str(_PACKAGE_ROOT / settings.cards_dir)
        if settings.pp_xml_path and not Path(settings.pp_xml_path).exists():
            candidate_xml = _PACKAGE_ROOT / settings.pp_xml_path
            if candidate_xml.exists():
                updates["pp_xml_path"] = str(candidate_xml)
        settings = settings.model_copy(update=updates)

    rules_file = Path(settings.rules_path)
    accounts_file = Path(settings.accounts_path)
    if rules_file.exists() and accounts_file.exists():
        return load_runtime_config(settings)

    rules = load_rules_config(rules_file) if rules_file.exists() else RulesConfig()
    accounts = load_accounts_config(accounts_file) if accounts_file.exists() else {}
    if rules.consensus.require_distinct_providers:
        validate_distinct_providers(settings.model_a, settings.model_b)
    return RuntimeConfig(settings=settings, rules=rules, accounts=accounts)


def _build_default_ledger_provider(runtime_config: RuntimeConfig) -> PortfolioLedgerProvider:
    settings = runtime_config.settings
    if settings.pp_xml_path:
        return PPXmlLedgerProvider(Path(settings.pp_xml_path))
    return PPMcpLedgerProvider(
        mcp_url=settings.pp_mcp_url,
        mcp_token=settings.pp_mcp_token,
        file_alias=settings.pp_file_alias,
    )


def _ledger_provider_label(provider: PortfolioLedgerProvider) -> str:
    if isinstance(provider, PPXmlLedgerProvider):
        return "pp_xml"
    if isinstance(provider, PPMcpLedgerProvider):
        return "pp_mcp"
    return type(provider).__name__


def _count_monthly_official(audit_store: AuditStore, now_utc: datetime | None = None) -> int:
    now = now_utc or datetime.now(UTC)
    now = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)

    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if month_start.month == 12:
        next_month = month_start.replace(year=month_start.year + 1, month=1)
    else:
        next_month = month_start.replace(month=month_start.month + 1)

    rows = audit_store.list_runs(mode="ARBITRATION", validity_status="OFFICIAL", limit=500)
    count = 0
    for row in rows:
        raw_dt = row.get("created_at_utc")
        if not raw_dt:
            continue
        try:
            dt = datetime.fromisoformat(str(raw_dt))
            dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
            if month_start <= dt < next_month:
                count += 1
        except Exception:
            continue
    return count


def _parse_json_list(raw: Any) -> list[Any]:
    if not raw:
        return []
    if isinstance(raw, list):
        return raw
    try:
        parsed = json.loads(str(raw))
        return parsed if isinstance(parsed, list) else []
    except Exception:
        return []


def _parse_json_dict(raw: Any) -> dict[str, Any]:
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(str(raw))
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _parse_judge_verdict(raw: Any) -> JudgeVerdict | None:
    if not raw:
        return None
    if isinstance(raw, JudgeVerdict):
        return raw
    try:
        if isinstance(raw, dict):
            return JudgeVerdict.model_validate(raw)
        return JudgeVerdict.model_validate_json(str(raw))
    except Exception:
        return None


def _build_run_payload(
    row: dict[str, Any],
    runtime_config: RuntimeConfig,
    *,
    monthly_official_used: int,
    notes: list[dict[str, Any]] | None = None,
    workflow_state: dict[str, Any] | None = None,
    include_detail: bool = False,
) -> ArbitrationRunSummary | ArbitrationRunDetail:
    account_id = str(row["account_id"])
    mode = str(row["mode"])
    action = str(row["action"])
    final_verdict = str(row["final_verdict"])

    profile = runtime_config.accounts.get(account_id)
    limit_only = (not profile.allow_market_order) if profile is not None else True
    half_discount_applied = (
        mode == "ARBITRATION"
        and action in runtime_config.rules.deterministic_gate.buy_side_actions
    )
    monthly_limit = runtime_config.rules.deterministic_gate.arbitration_quota.monthly_official_limit

    gate_passed = bool(row.get("gate_passed"))
    gate_reasons = [str(x) for x in _parse_json_list(row.get("gate_reasons_json"))]
    code_veto_triggered = bool(row.get("code_veto_triggered"))
    code_veto_reasons = [str(x) for x in _parse_json_list(row.get("code_veto_reasons_json"))]

    bundle_dict = _parse_json_dict(row.get("evidence_bundle_json"))
    bundle_acct = bundle_dict.get("account") if isinstance(bundle_dict.get("account"), dict) else {}
    frozen_at_utc = bundle_dict.get("frozen_at_utc")
    warnings = [str(w) for w in (bundle_dict.get("warnings") or [])]

    est_commission: Decimal | None = None
    if bundle_acct.get("estimated_commission_usd") is not None:
        try:
            est_commission = Decimal(str(bundle_acct["estimated_commission_usd"]))
        except Exception:
            est_commission = None

    eff_max_pos_pct = Decimal("0")
    if bundle_acct.get("effective_max_position_pct") is not None:
        try:
            eff_max_pos_pct = Decimal(str(bundle_acct["effective_max_position_pct"]))
        except Exception:
            eff_max_pos_pct = Decimal("0")
    elif profile is not None:
        eff_max_pos_pct = profile.max_single_position_pct

    gate_result: GateResult | None = None
    code_veto_result: CodeVetoResult | None = None
    model_a_error: str | None = None
    model_b_error: str | None = None
    decision_summary = ""

    if workflow_state is not None:
        gate_result = workflow_state.get("gate_result")
        code_veto_result = workflow_state.get("code_veto_result")
        decision_summary = str(workflow_state.get("decision_summary") or "")
        consensus = workflow_state.get("consensus_outcome")
        if consensus is not None:
            model_a_error = getattr(consensus, "model_a_error", None)
            model_b_error = getattr(consensus, "model_b_error", None)
        if code_veto_result is not None:
            est_commission = code_veto_result.estimated_commission_usd
            limit_only = code_veto_result.limit_only

    if gate_result is None and (gate_passed or gate_reasons):
        gate_result = GateResult(
            passed=gate_passed,
            reasons=gate_reasons,
            sell_side_exempt=action in runtime_config.rules.deterministic_gate.sell_side_exempt_actions,
            effective_max_position_pct=eff_max_pos_pct,
        )

    if code_veto_result is None and (code_veto_triggered or code_veto_reasons or gate_passed):
        code_veto_result = CodeVetoResult(
            veto_triggered=code_veto_triggered,
            reasons=code_veto_reasons,
            limit_only=limit_only,
            max_order_usd=Decimal(str(row.get("final_max_order_usd") or "0")),
            max_shares=Decimal(str(row.get("final_max_shares") or "0")),
            estimated_commission_usd=est_commission or Decimal("0"),
        )

    verdict_a = _parse_judge_verdict(row.get("model_a_verdict_json"))
    verdict_b = _parse_judge_verdict(row.get("model_b_verdict_json"))

    top_risks: list[str] = []
    seen_risks: set[str] = set()
    for v in (verdict_a, verdict_b):
        if v is None:
            continue
        for risk in v.top_3_fatal_risks:
            key = risk.strip().lower()
            if key not in seen_risks:
                seen_risks.add(key)
                top_risks.append(risk)
    if not top_risks:
        if gate_reasons:
            top_risks = [f"Deterministic gate blocked: {r}" for r in gate_reasons]
        elif code_veto_reasons:
            top_risks = [f"Account constraint veto: {r}" for r in code_veto_reasons]
        elif bundle_dict.get("error"):
            top_risks = [f"Evidence unavailable: {bundle_dict['error']}"]
        elif workflow_state is not None:
            debate_outcome = workflow_state.get("debate_outcome")
            consensus_outcome = workflow_state.get("consensus_outcome")
            if debate_outcome is not None and getattr(debate_outcome, "error", None):
                top_risks = [f"Debate failed: {debate_outcome.error}"]
            elif consensus_outcome is not None and getattr(
                consensus_outcome, "incomplete_error", None
            ):
                top_risks = [f"Consensus failed: {consensus_outcome.incomplete_error}"]
    top_risks = top_risks[:3]

    invalidation_conditions: list[InvalidationCondition] = []
    seen_inv: set[tuple[str, str]] = set()
    for v in (verdict_a, verdict_b):
        if v is None:
            continue
        for cond in v.invalidation_conditions:
            key = (cond.metric, cond.threshold.strip().lower())
            if key not in seen_inv:
                seen_inv.add(key)
                invalidation_conditions.append(cond)
    invalidation_conditions = invalidation_conditions[:3]

    if not decision_summary:
        if final_verdict == "HARD_REJECT" and gate_reasons:
            decision_summary = f"HARD_REJECT: {', '.join(gate_reasons)}"
        elif final_verdict == "CODE_VETO" and code_veto_reasons:
            decision_summary = f"CODE_VETO: {', '.join(code_veto_reasons)}"
        elif final_verdict == "INCOMPLETE_ERROR" and bundle_dict.get("error"):
            decision_summary = f"INCOMPLETE_ERROR: {bundle_dict['error']}"
        elif verdict_a is not None and verdict_b is not None:
            decision_summary = (
                f"{final_verdict}: {verdict_a.verdict} ({verdict_a.confidence:.2f}) / "
                f"{verdict_b.verdict} ({verdict_b.confidence:.2f})"
            )
        else:
            decision_summary = final_verdict

    sa_meta = _parse_json_list(row.get("prior_7d_self_audit_meta_json"))
    prior_7d_last_utc = str(sa_meta[-1]) if sa_meta else None

    proposed_notional = (
        Decimal(str(row["proposed_notional_usd"]))
        if row.get("proposed_notional_usd") is not None
        else None
    )
    proposed_shares = (
        Decimal(str(row["proposed_shares"])) if row.get("proposed_shares") is not None else None
    )

    common_kwargs: dict[str, Any] = {
        "run_id": str(row["run_id"]),
        "arb_tag": str(row["arb_tag"]) if row.get("arb_tag") else None,
        "mode": mode,
        "validity_status": str(row["validity_status"]),
        "superseded_by_run_id": (
            str(row["superseded_by_run_id"]) if row.get("superseded_by_run_id") else None
        ),
        "final_verdict": final_verdict,
        "final_position_cap_pct": Decimal(str(row.get("final_position_cap_pct") or "0")),
        "final_max_order_usd": Decimal(str(row.get("final_max_order_usd") or "0")),
        "final_max_shares": Decimal(str(row.get("final_max_shares") or "0")),
        "decision_summary": decision_summary,
        "account_id": account_id,
        "ticker": str(row["ticker"]),
        "action": action,
        "horizon": str(row["horizon"]),
        "proposed_notional_usd": proposed_notional,
        "proposed_shares": proposed_shares,
        "limit_only": limit_only,
        "half_position_discount_applied": half_discount_applied,
        "estimated_commission_usd": est_commission,
        "gate_result": gate_result,
        "gate_passed": gate_passed,
        "gate_reasons": gate_reasons,
        "code_veto_result": code_veto_result,
        "code_veto_triggered": code_veto_triggered,
        "code_veto_reasons": code_veto_reasons,
        "model_a_id": str(row["model_a_id"]) if row.get("model_a_id") else None,
        "model_b_id": str(row["model_b_id"]) if row.get("model_b_id") else None,
        "model_a_verdict": verdict_a,
        "model_b_verdict": verdict_b,
        "model_a_error": model_a_error,
        "model_b_error": model_b_error,
        "top_3_fatal_risks": top_risks,
        "invalidation_conditions": invalidation_conditions,
        "prior_7d_self_audit_count": int(row.get("prior_7d_self_audit_count") or 0),
        "prior_7d_self_audit_last_utc": prior_7d_last_utc,
        "monthly_official_used": monthly_official_used,
        "monthly_official_limit": monthly_limit,
        "total_cost_usd": Decimal(str(row.get("total_cost_usd") or "0")),
        "bundle_sha256": str(row["evidence_sha256"]) if row.get("evidence_sha256") else None,
        "evidence_sha256": str(row["evidence_sha256"]) if row.get("evidence_sha256") else None,
        "prev_run_sha256": str(row["prev_run_sha256"]) if row.get("prev_run_sha256") else None,
        "run_sha256": str(row["run_sha256"]) if row.get("run_sha256") else None,
        "frozen_at_utc": str(frozen_at_utc) if frozen_at_utc else None,
        "created_at_utc": str(row["created_at_utc"]),
        "verdict_card_png_path": (
            str(row["verdict_card_png_path"]) if row.get("verdict_card_png_path") else None
        ),
        "warnings": warnings,
    }

    if include_detail:
        parsed_notes = [
            PostVerdictNoteResponse(
                id=int(n["id"]),
                run_id=str(n["run_id"]),
                author_alias=str(n["author_alias"]),
                human_rationale=str(n["human_rationale"]),
                created_at_utc=str(n["created_at_utc"]),
            )
            for n in (notes or [])
        ]
        return ArbitrationRunDetail(
            **common_kwargs,
            verdict_card_md=str(row["verdict_card_md"]) if row.get("verdict_card_md") else None,
            post_verdict_notes=parsed_notes,
        )

    return ArbitrationRunSummary(**common_kwargs)


def create_app(
    *,
    runtime_config: RuntimeConfig | None = None,
    audit_store: AuditStore | None = None,
    ledger_provider: PortfolioLedgerProvider | None = None,
    market_provider: OpenBBMarketProvider | None = None,
    llm_client: StructuredLLMClient | None = None,
    langfuse_hook: LangfuseHook | None = None,
    card_renderer: Callable[[VerdictCardPayload, str], tuple[str, str | None]] | None = None,
    webhook_sender: Callable[[VerdictCardPayload, str, str | None], Any] | None = None,
    validate_providers_on_startup: bool = True,
) -> FastAPI:
    """Create and wire the localhost FastAPI application with injectable dependencies."""
    resolved_config = runtime_config or _resolve_default_runtime_config()
    settings = resolved_config.settings

    if validate_providers_on_startup and resolved_config.rules.consensus.require_distinct_providers:
        validate_distinct_providers(settings.model_a, settings.model_b)

    owns_store = audit_store is None
    resolved_store = audit_store or AuditStore(settings.db_path)
    resolved_ledger = ledger_provider or _build_default_ledger_provider(resolved_config)
    resolved_market = market_provider or OpenBBMarketProvider()
    resolved_langfuse = langfuse_hook or LangfuseHook(
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key,
        host=settings.langfuse_host,
    )
    resolved_card_renderer = card_renderer or build_card_renderer(settings.cards_dir)
    resolved_webhook = webhook_sender or build_webhook_sender(settings.webhook_url)

    workflow = ArbitrationWorkflow(
        resolved_config,
        market_provider=resolved_market,
        ledger_provider=resolved_ledger,
        audit_store=resolved_store,
        llm_client=llm_client,
        card_renderer=resolved_card_renderer,
        webhook_sender=resolved_webhook,
        langfuse_hook=resolved_langfuse,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if resolved_langfuse is not None:
                resolved_langfuse.flush()
            if owns_store:
                resolved_store.close()

    api_app = FastAPI(
        title="folio-arbiter API",
        version="0.7.1",
        description="Localhost pre-trade AI arbitration & attribution console API",
        lifespan=lifespan,
    )

    api_app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    api_app.state.runtime_config = resolved_config
    api_app.state.audit_store = resolved_store
    api_app.state.ledger_provider = resolved_ledger
    api_app.state.market_provider = resolved_market
    api_app.state.workflow = workflow

    @api_app.get("/api/v1/health", response_model=HealthResponse)
    async def get_health() -> HealthResponse:
        try:
            validate_distinct_providers(settings.model_a, settings.model_b)
            distinct_ok = True
        except ValueError:
            distinct_ok = False

        chain_res = resolved_store.verify_chain()
        monthly_used = _count_monthly_official(resolved_store)
        monthly_limit = (
            resolved_config.rules.deterministic_gate.arbitration_quota.monthly_official_limit
        )

        pp_ok = False
        ledger_warning: str | None = None
        try:
            await asyncio.wait_for(resolved_ledger.list_accounts(), timeout=2.0)
            pp_ok = True
        except Exception as exc:
            pp_ok = False
            ledger_warning = str(exc) or type(exc).__name__

        overall_status: Literal["ok", "degraded"] = (
            "ok" if (chain_res.ok and distinct_ok) else "degraded"
        )
        return HealthResponse(
            status=overall_status,
            distinct_providers_ok=distinct_ok,
            model_a=settings.model_a,
            model_b=settings.model_b,
            pp_mcp_ok=pp_ok,
            chain_ok=chain_res.ok,
            chain_checked_count=chain_res.checked_count,
            monthly_official_used=monthly_used,
            monthly_official_limit=monthly_limit,
            ledger_provider=_ledger_provider_label(resolved_ledger),
            ledger_warning=ledger_warning,
            db_path=settings.db_path,
        )

    @api_app.get("/api/v1/accounts", response_model=AccountsResponse)
    async def list_accounts() -> AccountsResponse:
        items: list[AccountOverviewItem] = []
        any_ledger_ok = False
        global_warning: str | None = None

        for account_id, profile in resolved_config.accounts.items():
            holdings_list: list[LedgerHoldingSummary] = []
            warnings: list[str] = []
            ledger_ok = False
            cash_balance_usd: Decimal | None = None
            holdings_value_usd: Decimal | None = None
            account_nav_usd: Decimal | None = None
            holdings_count: int | None = None

            try:
                holdings = await asyncio.wait_for(
                    resolved_ledger.get_account_holdings(
                        profile.pp_account_name, reporting_currency="USD"
                    ),
                    timeout=3.0,
                )
                ledger_ok = True
                any_ledger_ok = True
                cash_balance_usd = holdings.cash_balance_usd
                holdings_value_usd = holdings.holdings_value_usd
                account_nav_usd = holdings.account_nav_usd
                holdings_count = len(holdings.holdings)
                warnings.extend(holdings.warnings)
                holdings_list = [
                    LedgerHoldingSummary(
                        ticker=h.ticker,
                        name=h.name,
                        shares=h.shares,
                        price_usd=h.price_usd,
                        market_value_usd=h.market_value_usd,
                        weight_pct=h.weight_pct,
                        sector=h.sector,
                    )
                    for h in holdings.holdings
                ]
            except Exception as exc:
                err_text = f"Ledger unavailable: {type(exc).__name__}: {exc}"
                warnings.append(err_text)
                if global_warning is None:
                    global_warning = err_text

            items.append(
                AccountOverviewItem(
                    account_id=account_id,
                    pp_account_name=profile.pp_account_name,
                    pp_cash_account_name=profile.pp_cash_account_name,
                    allow_fractional=profile.allow_fractional,
                    allow_margin=profile.allow_margin,
                    allow_short=profile.allow_short,
                    allow_market_order=profile.allow_market_order,
                    commission=profile.commission,
                    max_single_position_pct=profile.max_single_position_pct,
                    max_sector_pct=profile.max_sector_pct,
                    min_order_notional_usd=profile.min_order_notional_usd,
                    ledger_available=ledger_ok,
                    cash_balance_usd=cash_balance_usd,
                    holdings_value_usd=holdings_value_usd,
                    account_nav_usd=account_nav_usd,
                    holdings_count=holdings_count,
                    holdings=holdings_list,
                    warnings=warnings,
                )
            )

        return AccountsResponse(
            accounts=items,
            ledger_available=any_ledger_ok,
            ledger_warning=None if any_ledger_ok else global_warning,
        )

    @api_app.post("/api/v1/arbitrations", response_model=ArbitrationRunDetail)
    async def submit_arbitration(request: ArbitrationRequest) -> ArbitrationRunDetail:
        if request.account_id not in resolved_config.accounts:
            raise HTTPException(
                status_code=422,
                detail=f"Unknown account_id: {request.account_id!r}",
            )

        try:
            final_state = await workflow.run_state(request)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        final_result = final_state.get("final_result")
        if final_result is None:
            raise HTTPException(
                status_code=500,
                detail="Arbitration workflow completed without final_result",
            )

        persisted_row = resolved_store.get_run(final_result.run_id)
        if persisted_row is None:
            raise HTTPException(
                status_code=500,
                detail=f"Persisted run {final_result.run_id} could not be retrieved",
            )

        notes = resolved_store.list_post_verdict_notes(final_result.run_id)
        detail = _build_run_payload(
            persisted_row,
            resolved_config,
            monthly_official_used=final_result.monthly_official_used,
            notes=notes,
            workflow_state=dict(final_state),
            include_detail=True,
        )
        assert isinstance(detail, ArbitrationRunDetail)
        return detail

    @api_app.get("/api/v1/arbitrations", response_model=ArbitrationRunListResponse)
    async def list_arbitrations(
        limit: Annotated[int, Query(ge=1, le=500)] = 50,
        mode: Annotated[Literal["ARBITRATION", "SELF_AUDIT"] | None, Query()] = None,
        ticker: Annotated[str | None, Query()] = None,
        validity_status: Annotated[ValidityStatusType | None, Query()] = None,
    ) -> ArbitrationRunListResponse:
        norm_ticker = ticker.strip().upper() if ticker and ticker.strip() else None
        rows = resolved_store.list_runs(
            mode=mode,
            validity_status=validity_status,
            ticker=norm_ticker,
            limit=limit,
        )
        monthly_used = _count_monthly_official(resolved_store)
        items = [
            _build_run_payload(
                row,
                resolved_config,
                monthly_official_used=monthly_used,
                include_detail=False,
            )
            for row in rows
        ]
        return ArbitrationRunListResponse(items=items, total=len(items))

    @api_app.get("/api/v1/arbitrations/{run_id}", response_model=ArbitrationRunDetail)
    async def get_arbitration(run_id: str) -> ArbitrationRunDetail:
        row = resolved_store.get_run(run_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"Arbitration run not found: {run_id}")

        monthly_used = _count_monthly_official(resolved_store)
        notes = resolved_store.list_post_verdict_notes(run_id)
        detail = _build_run_payload(
            row,
            resolved_config,
            monthly_official_used=monthly_used,
            notes=notes,
            include_detail=True,
        )
        assert isinstance(detail, ArbitrationRunDetail)
        return detail

    @api_app.get("/api/v1/arbitrations/{run_id}/card.png")
    async def get_arbitration_card_png(run_id: str) -> FileResponse:
        row = resolved_store.get_run(run_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"Arbitration run not found: {run_id}")

        png_raw = row.get("verdict_card_png_path")
        png_path = Path(str(png_raw)) if png_raw else Path(settings.cards_dir) / f"{run_id}.png"
        if not png_path.is_file():
            raise HTTPException(
                status_code=404,
                detail=f"Verdict PNG card not found for run: {run_id}",
            )

        return FileResponse(
            path=str(png_path),
            media_type="image/png",
            filename=f"verdict-{run_id}.png",
        )

    @api_app.post("/api/v1/arbitrations/{run_id}/notes", response_model=PostVerdictNoteResponse)
    async def add_post_verdict_note(
        run_id: str,
        body: PostVerdictNoteCreate,
    ) -> PostVerdictNoteResponse:
        try:
            saved = resolved_store.add_post_verdict_note(
                run_id,
                body.author_alias,
                body.human_rationale,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        return PostVerdictNoteResponse(
            id=int(saved["id"]),
            run_id=str(saved["run_id"]),
            author_alias=str(saved["author_alias"]),
            human_rationale=str(saved["human_rationale"]),
            created_at_utc=str(saved["created_at_utc"]),
        )

    @api_app.get("/api/v1/attributions/summary", response_model=AttributionSummaryResponse)
    async def get_attribution_summary() -> AttributionSummaryResponse:
        report = build_attribution_report(resolved_store)
        records = resolved_store.list_attributions()
        return AttributionSummaryResponse(
            **report.model_dump(mode="python"),
            records=records,
        )

    @api_app.get("/api/v1/attributions/pp-trades", response_model=PPTradesResponse)
    async def list_pp_trades() -> PPTradesResponse:
        try:
            trades = await asyncio.wait_for(
                resolved_ledger.list_matched_trades(),
                timeout=5.0,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail=f"Failed to fetch trades from ledger provider: {type(exc).__name__}: {exc}",
            ) from exc

        items = [
            PPTradeItemResponse(
                trade_id=t.trade_id,
                external_id=t.trade_id,
                account_id=t.account_id,
                account_name=t.account_name,
                ticker=t.ticker,
                action=t.tx_type,
                tx_type=t.tx_type,
                entry_date=t.executed_at_utc.astimezone(UTC).date().isoformat(),
                executed_at_utc=t.executed_at_utc,
                entry_price_usd=t.price_usd,
                price=t.price_usd,
                shares=t.shares,
                notional_usd=t.gross_amount_usd,
                net_amount_usd=t.net_amount_usd,
                currency=t.currency,
                note=t.note,
            )
            for t in trades
        ]
        return PPTradesResponse(trades=items)

    @api_app.post("/api/v1/attributions/bind", response_model=BindTradeResponse)
    async def bind_trade(body: BindTradeRequest) -> BindTradeResponse:
        try:
            trades = await asyncio.wait_for(
                resolved_ledger.list_matched_trades(),
                timeout=5.0,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail=f"Failed to fetch trades from ledger provider: {type(exc).__name__}: {exc}",
            ) from exc

        matched_trade = next(
            (t for t in trades if t.trade_id == body.pp_trade_external_id),
            None,
        )
        if matched_trade is None:
            raise HTTPException(
                status_code=404,
                detail=f"Portfolio Performance trade not found: {body.pp_trade_external_id}",
            )

        resolved_type: AttributionType
        if body.attribution_type is not None:
            resolved_type = body.attribution_type
        elif body.run_id is not None:
            run_row = resolved_store.get_run(body.run_id)
            if run_row is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"Unknown arbitration run_id: {body.run_id}",
                )
            resolved_type = (
                "SELF_AUDITED" if str(run_row.get("mode")) == "SELF_AUDIT" else "AI_ARBITRATED"
            )
        else:
            raise HTTPException(
                status_code=422,
                detail="Either run_id or attribution_type must be provided",
            )

        try:
            record = bind_trade_to_run(
                resolved_store,
                matched_trade,
                body.run_id,
                resolved_type,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        report = build_attribution_report(resolved_store)
        return BindTradeResponse(status="ok", record=record, report=report)

    @api_app.post(
        "/api/v1/attributions/refresh-counterfactual",
        response_model=RefreshCounterfactualResponse,
    )
    async def refresh_counterfactual() -> RefreshCounterfactualResponse:
        updated_count = await asyncio.to_thread(
            refresh_counterfactuals,
            resolved_store,
            resolved_market,
        )
        report = build_attribution_report(resolved_store)
        return RefreshCounterfactualResponse(updated_count=updated_count, report=report)

    return api_app


app = create_app()
