"""Typer CLI entrypoint (`arb`) for folio-arbiter."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated, Literal

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

from arbitration.attribution.matcher import sync_attributions_from_ledger
from arbitration.attribution.report import build_attribution_report, refresh_counterfactuals
from arbitration.audit.langfuse_hook import LangfuseHook
from arbitration.audit.store import AuditStore
from arbitration.config import RuntimeConfig, load_runtime_config
from arbitration.contracts.request import ArbitrationRequest
from arbitration.contracts.verdict import (
    InvalidationCondition,
    JudgeVerdict,
    VerdictCardPayload,
)
from arbitration.providers.ledger_base import PortfolioLedgerProvider
from arbitration.providers.openbb_market import OpenBBMarketProvider
from arbitration.providers.pp_mcp_ledger import PPMcpLedgerProvider
from arbitration.providers.pp_xml_ledger import PPXmlLedgerProvider
from arbitration.render.markdown_card import render_markdown_card
from arbitration.render.png_card import build_card_renderer, render_png_card
from arbitration.render.webhook import build_webhook_sender
from arbitration.workflow.graph import ArbitrationWorkflow

app = typer.Typer(
    name="arb",
    help="folio-arbiter: local-first US Equities & ETFs pre-trade AI arbitration CLI",
    no_args_is_help=True,
)
attribution_app = typer.Typer(
    help="Double-track trade attribution (#ARB / #CONSENSUS) and counterfactual T+30/T+90 commands",
    no_args_is_help=True,
)
app.add_typer(attribution_app, name="attribution")

console = Console()
err_console = Console(stderr=True)


def _load_config_or_exit(env_file: Path | None = None) -> RuntimeConfig:
    try:
        return load_runtime_config(env_file=env_file)
    except Exception as exc:
        err_console.print(f"[red]Configuration error:[/red] {exc}")
        raise typer.Exit(code=1) from exc


def _build_ledger_provider(
    runtime_config: RuntimeConfig,
    *,
    xml_path_override: Path | None = None,
) -> PortfolioLedgerProvider:
    settings = runtime_config.settings
    candidate_xml = xml_path_override or (
        Path(settings.pp_xml_path) if settings.pp_xml_path else None
    )
    if candidate_xml is not None:
        if not candidate_xml.exists():
            err_console.print(f"[red]PP XML file not found:[/red] {candidate_xml}")
            raise typer.Exit(code=1)
        return PPXmlLedgerProvider(candidate_xml)
    return PPMcpLedgerProvider(
        mcp_url=settings.pp_mcp_url,
        mcp_token=settings.pp_mcp_token,
        file_alias=settings.pp_file_alias,
    )


def _parse_optional_decimal(raw: str | None, field_name: str) -> Decimal | None:
    if raw is None:
        return None
    try:
        return Decimal(raw.strip())
    except InvalidOperation as exc:
        err_console.print(f"[red]Invalid decimal for {field_name}:[/red] {raw!r}")
        raise typer.Exit(code=1) from exc


def _reconstruct_payload_from_row(
    row: dict[str, object],
    runtime_config: RuntimeConfig,
) -> VerdictCardPayload:
    def _parse_verdict(raw_json: object) -> JudgeVerdict | None:
        if not raw_json or not isinstance(raw_json, str):
            return None
        try:
            return JudgeVerdict.model_validate_json(raw_json)
        except Exception:
            return None

    verdict_a = _parse_verdict(row.get("model_a_verdict_json"))
    verdict_b = _parse_verdict(row.get("model_b_verdict_json"))
    gate_reasons = json.loads(str(row.get("gate_reasons_json") or "[]"))
    code_veto_reasons = json.loads(str(row.get("code_veto_reasons_json") or "[]"))
    sa_meta = json.loads(str(row.get("prior_7d_self_audit_meta_json") or "[]"))
    last_sa_dt: datetime | None = None
    if sa_meta:
        try:
            last_sa_dt = datetime.fromisoformat(str(sa_meta[-1]))
        except Exception:
            last_sa_dt = None

    risks: list[str] = []
    for v in (verdict_a, verdict_b):
        if v is not None:
            for r in v.top_3_fatal_risks:
                if r not in risks:
                    risks.append(r)
    if not risks and gate_reasons:
        risks = [f"Deterministic gate blocked: {r}" for r in gate_reasons]
    if not risks and code_veto_reasons:
        risks = [f"Account constraint veto: {r}" for r in code_veto_reasons]

    invals: list[InvalidationCondition] = []
    for v in (verdict_a, verdict_b):
        if v is not None:
            for cond in v.invalidation_conditions:
                if cond not in invals:
                    invals.append(cond)

    account_id = str(row["account_id"])
    profile = runtime_config.accounts.get(account_id)
    limit_only = (not profile.allow_market_order) if profile is not None else True
    mode = str(row["mode"])
    action = str(row["action"])
    half_discount = (
        mode == "ARBITRATION"
        and action in runtime_config.rules.deterministic_gate.buy_side_actions
    )
    created_raw = row.get("created_at_utc")
    frozen_dt = datetime.fromisoformat(str(created_raw)) if created_raw else None

    return VerdictCardPayload(
        run_id=str(row["run_id"]),
        arb_tag=str(row["arb_tag"]) if row.get("arb_tag") else None,
        mode=mode,  # type: ignore[arg-type]
        validity_status=str(row["validity_status"]),  # type: ignore[arg-type]
        final_verdict=str(row["final_verdict"]),  # type: ignore[arg-type]
        monthly_official_used=0,
        monthly_official_limit=runtime_config.rules.deterministic_gate.arbitration_quota.monthly_official_limit,
        prior_7d_self_audit_count=int(row.get("prior_7d_self_audit_count") or 0),
        prior_7d_self_audit_last_utc=last_sa_dt,
        ticker=str(row["ticker"]),
        action=action,
        horizon=str(row["horizon"]),
        account_id=account_id,
        limit_only=limit_only,
        half_position_discount_applied=half_discount,
        final_position_cap_pct=Decimal(str(row.get("final_position_cap_pct") or "0")),
        final_max_order_usd=Decimal(str(row.get("final_max_order_usd") or "0")),
        final_max_shares=Decimal(str(row.get("final_max_shares") or "0")),
        model_a_id=str(row["model_a_id"]) if row.get("model_a_id") else None,
        model_b_id=str(row["model_b_id"]) if row.get("model_b_id") else None,
        model_a_verdict=verdict_a,
        model_b_verdict=verdict_b,
        gate_reasons=gate_reasons,
        code_veto_reasons=code_veto_reasons,
        top_3_fatal_risks=risks[:3],
        invalidation_conditions=invals[:3],
        frozen_at_utc=frozen_dt,
        bundle_sha256=str(row.get("evidence_sha256") or ""),
        run_sha256=str(row.get("run_sha256") or ""),
    )


@app.command("run")
def run_arbitration(
    mode: Annotated[
        Literal["ARBITRATION", "SELF_AUDIT"],
        typer.Option("--mode", help="ARBITRATION (official) or SELF_AUDIT (exempt)"),
    ],
    account: Annotated[
        str,
        typer.Option("--account", help="Configured account ID from accounts_constraints.yaml"),
    ],
    ticker: Annotated[
        str,
        typer.Option("--ticker", help="US Equity/ETF symbol, e.g. NVDA, BRK.B"),
    ],
    action: Annotated[
        Literal["BUY", "ADD", "TRIM", "SELL", "SHORT"],
        typer.Option("--action", help="Proposed action: BUY, ADD, TRIM, SELL, SHORT"),
    ],
    horizon: Annotated[
        Literal["CORE", "SWING"],
        typer.Option("--horizon", help="Objective holding horizon: CORE or SWING"),
    ],
    notional: Annotated[
        str | None,
        typer.Option("--notional", help="Optional proposed order notional in USD"),
    ] = None,
    shares: Annotated[
        str | None,
        typer.Option("--shares", help="Optional proposed share quantity"),
    ] = None,
    env_file: Annotated[
        Path | None,
        typer.Option("--env-file", help="Optional .env override path"),
    ] = None,
) -> None:
    """Run blind pre-trade arbitration (strict structured inputs only)."""
    runtime_config = _load_config_or_exit(env_file)
    notional_dec = _parse_optional_decimal(notional, "--notional")
    shares_dec = _parse_optional_decimal(shares, "--shares")

    try:
        request = ArbitrationRequest(
            mode=mode,
            account_id=account,
            ticker=ticker.strip().upper(),
            action=action,
            horizon=horizon,
            proposed_notional_usd=notional_dec,
            proposed_shares=shares_dec,
        )
    except Exception as exc:
        err_console.print(f"[red]Invalid ArbitrationRequest:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    settings = runtime_config.settings
    store = AuditStore(settings.db_path)
    market_provider = OpenBBMarketProvider()
    ledger_provider = _build_ledger_provider(runtime_config)
    langfuse_hook = LangfuseHook(
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key,
        host=settings.langfuse_host,
    )
    workflow = ArbitrationWorkflow(
        runtime_config,
        market_provider=market_provider,
        ledger_provider=ledger_provider,
        audit_store=store,
        card_renderer=build_card_renderer(settings.cards_dir),
        webhook_sender=build_webhook_sender(settings.webhook_url),
        langfuse_hook=langfuse_hook,
    )

    try:
        final_state = asyncio.run(workflow.run_state(request))
    except Exception as exc:
        err_console.print(f"[red]Arbitration failed:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    finally:
        store.close()

    md_card = str(final_state.get("verdict_card_md") or "")
    png_path = final_state.get("verdict_card_png_path")
    result = final_state.get("final_result")

    if md_card:
        console.print(Markdown(md_card))
    if result is not None:
        console.print(
            Panel.fit(
                f"run_id: {result.run_id}\n"
                f"arb_tag: {result.arb_tag or 'N/A'}\n"
                f"validity_status: {result.validity_status}\n"
                f"final_verdict: {result.final_verdict}\n"
                f"run_sha256: {result.run_sha256 or 'N/A'}\n"
                f"png_card: {png_path or 'N/A'}",
                title="Run Summary",
            )
        )


@app.command("history")
def list_history(
    limit: Annotated[int, typer.Option("--limit", min=1, max=500, help="Max rows to display")] = 20,
    ticker: Annotated[str | None, typer.Option("--ticker", help="Filter by ticker")] = None,
    mode: Annotated[
        Literal["ARBITRATION", "SELF_AUDIT"] | None,
        typer.Option("--mode", help="Filter by mode"),
    ] = None,
    env_file: Annotated[
        Path | None,
        typer.Option("--env-file", help="Optional .env override path"),
    ] = None,
) -> None:
    """List persisted arbitration & self-audit runs from SQLite WAL store."""
    runtime_config = _load_config_or_exit(env_file)
    store = AuditStore(runtime_config.settings.db_path)
    try:
        rows = store.list_runs(mode=mode, ticker=ticker, limit=limit)
    finally:
        store.close()

    table = Table(title=f"Arbitration History (showing {len(rows)})")
    table.add_column("Created UTC", style="dim")
    table.add_column("Run ID")
    table.add_column("Tag")
    table.add_column("Mode")
    table.add_column("Validity")
    table.add_column("Ticker")
    table.add_column("Action")
    table.add_column("Verdict")
    table.add_column("Cap %", justify="right")

    for row in rows:
        table.add_row(
            str(row.get("created_at_utc", ""))[:19],
            str(row.get("run_id", "")),
            str(row.get("arb_tag") or "-"),
            str(row.get("mode", "")),
            str(row.get("validity_status", "")),
            str(row.get("ticker", "")),
            str(row.get("action", "")),
            str(row.get("final_verdict", "")),
            str(row.get("final_position_cap_pct", "0")),
        )

    console.print(table)


@app.command("card")
def show_card(
    run_id: Annotated[str, typer.Argument(help="Run ID (or #ARB-... tag)")],
    open_png: Annotated[
        bool,
        typer.Option("--open", help="Open rendered PNG verdict card with system viewer"),
    ] = False,
    env_file: Annotated[
        Path | None,
        typer.Option("--env-file", help="Optional .env override path"),
    ] = None,
) -> None:
    """Display the Markdown verdict card for a run and optionally open its PNG."""
    runtime_config = _load_config_or_exit(env_file)
    store = AuditStore(runtime_config.settings.db_path)
    try:
        row = (
            store.get_run_by_arb_tag(run_id)
            if run_id.upper().startswith("#ARB-")
            else store.get_run(run_id)
        )
    finally:
        store.close()

    if row is None:
        err_console.print(f"[red]Run not found:[/red] {run_id}")
        raise typer.Exit(code=1)

    md_text = str(row.get("verdict_card_md") or "").strip()
    if not md_text:
        payload = _reconstruct_payload_from_row(row, runtime_config)
        md_text = render_markdown_card(payload)

    console.print(Markdown(md_text))

    png_raw = row.get("verdict_card_png_path")
    png_path = Path(str(png_raw)) if png_raw else None
    if open_png:
        if png_path is None or not png_path.exists():
            payload = _reconstruct_payload_from_row(row, runtime_config)
            png_path = render_png_card(
                payload, Path(runtime_config.settings.cards_dir) / f"{row['run_id']}.png"
            )
        console.print(f"[cyan]Opening PNG card:[/cyan] {png_path}")
        if sys.platform.startswith("win"):
            os.startfile(str(png_path))  # type: ignore[attr-defined]
        else:
            typer.launch(str(png_path))
    elif png_path is not None:
        console.print(f"[dim]PNG card: {png_path}[/dim]")


@app.command("verify-chain")
def verify_chain(
    env_file: Annotated[
        Path | None,
        typer.Option("--env-file", help="Optional .env override path"),
    ] = None,
) -> None:
    """Verify the tamper-evident SHA-256 hash chain across all arbitration runs."""
    runtime_config = _load_config_or_exit(env_file)
    store = AuditStore(runtime_config.settings.db_path)
    try:
        res = store.verify_chain()
    finally:
        store.close()

    if res.ok:
        console.print(f"[green]OK[/green] — Verified {res.checked_count} run(s); hash chain intact.")
        return

    err_console.print(
        f"[red]CHAIN BROKEN[/red] at run_id={res.broken_run_id} "
        f"(checked={res.checked_count}): {res.reason}"
    )
    raise typer.Exit(code=1)


@app.command("note")
def add_note(
    run_id: Annotated[str, typer.Argument(help="Arbitration run_id to attach a post-verdict note")],
    author: Annotated[str, typer.Option("--author", help="Author alias")] = "operator",
    text: Annotated[str, typer.Option("--text", help="Post-verdict human rationale")] = ...,
    env_file: Annotated[
        Path | None,
        typer.Option("--env-file", help="Optional .env override path"),
    ] = None,
) -> None:
    """Attach an isolated post-verdict human rationale note to a persisted run."""
    runtime_config = _load_config_or_exit(env_file)
    store = AuditStore(runtime_config.settings.db_path)
    try:
        note = store.add_post_verdict_note(run_id, author, text)
    except KeyError as exc:
        err_console.print(f"[red]Run not found:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    except ValueError as exc:
        err_console.print(f"[red]Invalid note:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    finally:
        store.close()

    console.print(
        f"[green]Saved note #{note['id']}[/green] for run {note['run_id']} by {note['author_alias']}."
    )


@attribution_app.command("sync")
def attribution_sync(
    account: Annotated[
        str | None,
        typer.Option("--account", help="Optional account filter"),
    ] = None,
    xml_path: Annotated[
        Path | None,
        typer.Option("--xml-path", help="Optional Portfolio Performance XML path override"),
    ] = None,
    env_file: Annotated[
        Path | None,
        typer.Option("--env-file", help="Optional .env override path"),
    ] = None,
) -> None:
    """Scan ledger transaction notes (#ARB-... / #CONSENSUS) and sync trade attributions."""
    runtime_config = _load_config_or_exit(env_file)
    store = AuditStore(runtime_config.settings.db_path)
    ledger_provider = _build_ledger_provider(runtime_config, xml_path_override=xml_path)
    try:
        if not ledger_provider.supports_raw_notes:
            console.print(
                "[yellow]Current ledger provider does not expose raw transaction notes "
                "(configure PP_XML_PATH or pass --xml-path for automatic tag scanning).[/yellow]"
            )
        counts = asyncio.run(
            sync_attributions_from_ledger(store, ledger_provider, account_id=account)
        )
    finally:
        store.close()

    console.print(
        f"Scanned {counts['scanned']} note(s): "
        f"AI_ARBITRATED={counts['ai_arbitrated']}, "
        f"MANUAL_CONSENSUS={counts['manual_consensus']}, "
        f"unmatched_arb_tags={counts['unmatched_arb_tags']}"
    )


@attribution_app.command("report")
def attribution_report(
    refresh: Annotated[
        bool,
        typer.Option("--refresh", help="Refresh elapsed T+30/T+90 market closes via OpenBB first"),
    ] = False,
    env_file: Annotated[
        Path | None,
        typer.Option("--env-file", help="Optional .env override path"),
    ] = None,
) -> None:
    """Display AI_ARBITRATED vs MANUAL_CONSENSUS vs COUNTERFACTUAL_BLOCKED attribution report."""
    runtime_config = _load_config_or_exit(env_file)
    store = AuditStore(runtime_config.settings.db_path)
    try:
        if refresh:
            updated = refresh_counterfactuals(store, OpenBBMarketProvider())
            console.print(f"[cyan]Refreshed {updated} attribution row(s) with T+30/T+90 prices.[/cyan]")
        report = build_attribution_report(store)
    finally:
        store.close()

    cohort_table = Table(title="Double-Track Attribution Comparison")
    cohort_table.add_column("Cohort")
    cohort_table.add_column("Count", justify="right")
    cohort_table.add_column("T+30 Win %", justify="right")
    cohort_table.add_column("T+30 Mean %", justify="right")
    cohort_table.add_column("T+90 Win %", justify="right")
    cohort_table.add_column("T+90 Mean %", justify="right")
    cohort_table.add_column("Realized Mean %", justify="right")

    def _fmt_opt(val: Decimal | None) -> str:
        return f"{val}%" if val is not None else "-"

    for label, stats in (
        ("AI_ARBITRATED", report.ai_arbitrated),
        ("MANUAL_CONSENSUS", report.manual_consensus),
        ("SELF_AUDITED", report.self_audited),
    ):
        cohort_table.add_row(
            label,
            str(stats.count),
            _fmt_opt(stats.win_rate_t30_pct),
            _fmt_opt(stats.mean_return_t30_pct),
            _fmt_opt(stats.win_rate_t90_pct),
            _fmt_opt(stats.mean_return_t90_pct),
            _fmt_opt(stats.mean_realized_return_pct),
        )
    console.print(cohort_table)

    cf_panel = Panel.fit(
        f"Blocked Runs: {report.counterfactual_blocked_count}\n"
        f"T+30 Avoidance Rate: {_fmt_opt(report.counterfactual_avoidance_rate_t30_pct)} | "
        f"T+30 Mean Return: {_fmt_opt(report.counterfactual_mean_return_t30_pct)}\n"
        f"T+90 Avoidance Rate: {_fmt_opt(report.counterfactual_avoidance_rate_t90_pct)} | "
        f"T+90 Mean Return: {_fmt_opt(report.counterfactual_mean_return_t90_pct)}",
        title="Counterfactual Blocked Summary",
    )
    console.print(cf_panel)


@app.command("web")
def start_web(
    host: Annotated[str, typer.Option("--host", help="Bind host")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", min=1, max=65535, help="Bind port")] = 8010,
) -> None:
    """Start the local FastAPI backend (`uvicorn arbitration.api.app:app`)."""
    import uvicorn

    uvicorn.run("arbitration.api.app:app", host=host, port=port, reload=False)
