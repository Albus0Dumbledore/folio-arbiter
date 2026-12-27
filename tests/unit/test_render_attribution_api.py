"""Unit tests for M5 (renderers, attribution, Typer CLI) and M6-API (FastAPI)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from typer.testing import CliRunner

from arbitration.api.app import create_app
from arbitration.attribution.matcher import (
    bind_trade_to_run,
    extract_arb_tag,
    has_consensus_tag,
    sync_attributions_from_ledger,
)
from arbitration.attribution.report import build_attribution_report, refresh_counterfactuals
from arbitration.audit.store import AuditStore
from arbitration.cli.main import app as cli_app
from arbitration.config import RuntimeConfig
from arbitration.contracts.attribution import TradeAttributionRecord
from arbitration.contracts.verdict import InvalidationCondition, VerdictCardPayload
from arbitration.providers.ledger_base import (
    LedgerAccountHoldings,
    LedgerAccountSummary,
    LedgerTradeSummary,
    LedgerTransactionNote,
    PortfolioLedgerProvider,
)
from arbitration.providers.openbb_market import OpenBBMarketProvider
from arbitration.providers.pp_mcp_ledger import PPMcpLedgerProvider
from arbitration.providers.pp_xml_ledger import PPXmlLedgerProvider
from arbitration.render.markdown_card import render_markdown_card
from arbitration.render.png_card import build_card_renderer, render_png_card
from arbitration.render.webhook import send_webhook_notification
from tests.conftest import (
    REPO_ROOT,
    FakeOpenBBSdkAdapter,
    FakePPMcpToolCaller,
    FakeStructuredLLMClient,
    make_judge_verdict,
    make_ohlcv_bars,
    make_run_record_dict,
)

pytestmark = pytest.mark.unit


def _make_card_payload(
    *,
    run_id: str = "run-card-1",
    mode: str = "ARBITRATION",
    validity_status: str = "OFFICIAL",
    final_verdict: str = "APPROVED",
    arb_tag: str | None = "#ARB-26W12-NVDA-01",
    prior_7d_self_audit_count: int = 0,
    gate_reasons: list[str] | None = None,
    code_veto_reasons: list[str] | None = None,
    with_verdicts: bool = True,
) -> VerdictCardPayload:
    va = make_judge_verdict(verdict="APPROVE", confidence=0.88) if with_verdicts else None
    vb = (
        make_judge_verdict(
            verdict="APPROVE_REDUCED",
            confidence=0.82,
            recommended_position_cap_pct=Decimal("6.50"),
        )
        if with_verdicts
        else None
    )
    return VerdictCardPayload(
        run_id=run_id,
        arb_tag=arb_tag,
        mode=mode,  # type: ignore[arg-type]
        validity_status=validity_status,  # type: ignore[arg-type]
        final_verdict=final_verdict,  # type: ignore[arg-type]
        monthly_official_used=1,
        monthly_official_limit=3,
        prior_7d_self_audit_count=prior_7d_self_audit_count,
        prior_7d_self_audit_last_utc=(
            datetime(2026, 3, 18, 12, 0, tzinfo=UTC) if prior_7d_self_audit_count > 0 else None
        ),
        ticker="NVDA",
        action="BUY",
        horizon="CORE",
        account_id="IBKR-Joint-USD",
        limit_only=True,
        half_position_discount_applied=(mode == "ARBITRATION"),
        final_position_cap_pct=Decimal("6.50") if with_verdicts else Decimal("0"),
        final_max_order_usd=Decimal("6500.00") if with_verdicts else Decimal("0"),
        final_max_shares=Decimal("52") if with_verdicts else Decimal("0"),
        estimated_commission_usd=Decimal("1.00") if with_verdicts else Decimal("0"),
        model_a_id="gemini/gemini-2.5-pro",
        model_b_id="deepseek/deepseek-chat",
        model_a_verdict=va,
        model_b_verdict=vb,
        model_a_error=None if with_verdicts else "TimeoutError",
        model_b_error=None,
        gate_reasons=gate_reasons or [],
        code_veto_reasons=code_veto_reasons or [],
        decision_summary="Panel summary",
        top_3_fatal_risks=(
            ["Risk 1 [MKT]", "Risk 2 [FUND]", "Risk 3 [N1]"] if with_verdicts else []
        ),
        invalidation_conditions=(
            [
                InvalidationCondition(
                    metric="PRICE_BELOW",
                    threshold="110.00 USD",
                    rationale="Break below support",
                )
            ]
            if with_verdicts
            else []
        ),
        frozen_at_utc=datetime(2026, 3, 20, 15, 0, tzinfo=UTC),
        bundle_sha256="1234567890abcdef" * 4,
        run_sha256="fedcba0987654321" * 4,
    )


class TestRenderers:
    def test_markdown_card_7_blocks_self_audit_disclosure_and_short_circuits(self) -> None:
        approved_payload = _make_card_payload(prior_7d_self_audit_count=2)
        md = render_markdown_card(approved_payload)

        for section in (
            "1. Status Banner",
            "2. Final Verdict",
            "3. Execution Hard Boundaries",
            "4. Dual-Model Panel",
            "5. Top 3 Fatal Risks",
            "6. Invalidation Conditions",
            "7. Audit Watermark",
        ):
            assert section in md

        assert "SELF_AUDIT Disclosure" in md
        assert "**2** 次 `SELF_AUDIT`" in md
        assert "LIMIT_ONLY" in md
        assert "50% half-position discount" in md
        assert "2026-03-20 15:00 UTC" in md
        assert "sha256:12345678...abcdef" in md
        assert "#fedcba09...654321" in md
        assert "Decision support only" in md

        # Short-circuit: HARD_REJECT
        hr_md = render_markdown_card(
            _make_card_payload(
                final_verdict="HARD_REJECT",
                gate_reasons=["EARNINGS_WINDOW"],
                with_verdicts=False,
            )
        )
        assert "SHORT-CIRCUITED (0 LLM calls)" in hr_md
        assert "Blocked by Deterministic Gate (EARNINGS_WINDOW)" in hr_md

        # Short-circuit: CODE_VETO
        cv_md = render_markdown_card(
            _make_card_payload(
                final_verdict="CODE_VETO",
                code_veto_reasons=["SECTOR_CONCENTRATION_CAP_REACHED"],
                with_verdicts=False,
            )
        )
        assert "SHORT-CIRCUITED (0 LLM calls)" in cv_md
        assert "Blocked by Layer-1 Account Constraint (SECTOR_CONCENTRATION_CAP_REACHED)" in cv_md

        # Short-circuit: INCOMPLETE_ERROR
        inc_md = render_markdown_card(
            _make_card_payload(
                validity_status="INCOMPLETE_ERROR",
                final_verdict="INCOMPLETE_ERROR",
                arb_tag=None,
                with_verdicts=False,
            )
        )
        assert "INCOMPLETE_ERROR — Model A: FAILED" in inc_md
        assert "Incomplete Run (Quota Rolled Back; Safe to Retry)" in inc_md

    def test_png_card_and_builder_render_valid_1080px_png(self, tmp_path: Path) -> None:
        payload = _make_card_payload(run_id="png-run-1", prior_7d_self_audit_count=1)
        out_path = render_png_card(payload, output_dir=tmp_path)
        assert out_path.exists()
        raw = out_path.read_bytes()
        assert raw.startswith(b"\x89PNG\r\n\x1a\n")

        with Image.open(out_path) as img:
            assert img.size[0] == 1080
            assert img.size[1] > 400

        renderer = build_card_renderer(tmp_path / "cards")
        md_text, png_str = renderer(payload, None)
        assert "1. Status Banner" in md_text
        assert png_str is not None
        assert Path(png_str).exists()

    @pytest.mark.asyncio
    async def test_webhook_notification_noop_success_and_error_handling(self) -> None:
        payload = _make_card_payload()

        assert await send_webhook_notification(None, payload, "card") is False
        assert await send_webhook_notification("   ", payload, "card") is False

        seen_bodies: list[bytes] = []

        def ok_handler(request: httpx.Request) -> httpx.Response:
            seen_bodies.append(request.content)
            return httpx.Response(200, json={"ok": True})

        async with httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)) as ok_client:
            assert (
                await send_webhook_notification(
                    "https://hooks.example.test/arb",
                    payload,
                    "card markdown",
                    client=ok_client,
                )
                is True
            )
        assert len(seen_bodies) == 1

        def err_handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, text="Server Error")

        async with httpx.AsyncClient(transport=httpx.MockTransport(err_handler)) as err_client:
            assert (
                await send_webhook_notification(
                    "https://hooks.example.test/arb",
                    payload,
                    "card markdown",
                    client=err_client,
                )
                is False
            )


class TestAttributionEngine:
    def test_regex_tag_helpers(self) -> None:
        assert extract_arb_tag("Executed limit #ARB-26W11-NVDA-01") == "#ARB-26W11-NVDA-01"
        assert extract_arb_tag("Lowercase #arb-26w12-brk.b-02 ok") == "#ARB-26W12-BRK.B-02"
        assert extract_arb_tag("No tag here") is None
        assert extract_arb_tag(None) is None

        assert has_consensus_tag("Manual entry #CONSENSUS") is True
        assert has_consensus_tag("note #consensus check") is True
        assert has_consensus_tag("Unrelated note") is False
        assert has_consensus_tag(None) is False

    @pytest.mark.asyncio
    async def test_sync_attributions_xml_vs_mcp_and_manual_bind(
        self,
        tmp_audit_store: AuditStore,
        sample_xml_id_path: Path,
        fake_pp_mcp_caller: FakePPMcpToolCaller,
    ) -> None:
        # Persist OFFICIAL run matching #ARB-26W11-NVDA-01 in SAMPLE_PP_XML_ID
        run_rec = make_run_record_dict(
            run_id="run-nvda-w11",
            ticker="NVDA",
            created_at_utc=datetime(2026, 3, 10, 14, 0, tzinfo=UTC),
        )
        run_rec["arb_tag"] = "#ARB-26W11-NVDA-01"
        tmp_audit_store.persist_with_cards(run_rec)

        xml_provider = PPXmlLedgerProvider(sample_xml_id_path)
        counts_xml = await sync_attributions_from_ledger(tmp_audit_store, xml_provider)
        assert counts_xml["scanned"] == 2
        assert counts_xml["ai_arbitrated"] == 1
        assert counts_xml["manual_consensus"] == 1
        assert counts_xml["unmatched_arb_tags"] == 0

        # PPMcpLedgerProvider has supports_raw_notes == False -> clean zero counts
        mcp_provider = PPMcpLedgerProvider(tool_caller=fake_pp_mcp_caller)
        counts_mcp = await sync_attributions_from_ledger(tmp_audit_store, mcp_provider)
        assert counts_mcp == {
            "scanned": 0,
            "ai_arbitrated": 0,
            "manual_consensus": 0,
            "unmatched_arb_tags": 0,
        }

        # Manual binding
        trade = LedgerTradeSummary(
            trade_id="manual-trade-99",
            account_id="inv-ibkr-1",
            account_name="IBKR Joint Securities",
            ticker="NVDA",
            tx_type="BUY",
            executed_at_utc=datetime(2026, 3, 11, 15, 0, tzinfo=UTC),
            shares=Decimal("5"),
            price_usd=Decimal("130.00"),
            gross_amount_usd=Decimal("650.00"),
            net_amount_usd=Decimal("-651.00"),
        )
        bound = bind_trade_to_run(
            tmp_audit_store,
            trade,
            run_id="run-nvda-w11",
            attribution_type="AI_ARBITRATED",
        )
        assert bound.run_id == "run-nvda-w11"
        assert bound.arb_tag == "#ARB-26W11-NVDA-01"

        with pytest.raises(ValueError, match="run_id is required"):
            bind_trade_to_run(tmp_audit_store, trade, run_id=None, attribution_type="AI_ARBITRATED")

        with pytest.raises(KeyError):
            bind_trade_to_run(
                tmp_audit_store, trade, run_id="missing-run", attribution_type="AI_ARBITRATED"
            )

    def test_refresh_counterfactuals_and_report_metrics(
        self,
        tmp_audit_store: AuditStore,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # 1. Blocked run (BUY AAPL at $100 -> drops to $90 at T+30, $80 at T+90 => avoided loss!)
        blocked_rec = make_run_record_dict(
            run_id="run-blocked-1",
            ticker="AAPL",
            action="BUY",
            final_verdict="HARD_REJECT",
            gate_passed=False,
            gate_reasons=["CHASING_HIGH"],
            created_at_utc=datetime(2026, 1, 1, 15, 0, tzinfo=UTC),
        )
        tmp_audit_store.persist_with_cards(blocked_rec)
        tmp_audit_store.record_counterfactual_blocked(
            run_id="run-blocked-1",
            arb_tag=None,
            account_id="IBKR-Joint-USD",
            ticker="AAPL",
            action="BUY",
            entry_date=date(2026, 1, 1),
            entry_price_usd=Decimal("100.00"),
        )

        # 2. AI_ARBITRATED BUY NVDA at $100 -> rises to $110 at T+30, $120 at T+90 => win!
        tmp_audit_store.upsert_attribution(
            TradeAttributionRecord(
                attribution_type="AI_ARBITRATED",
                pp_trade_external_id="tx-ai-1",
                account_id="IBKR-Joint-USD",
                ticker="NVDA",
                action="BUY",
                entry_date=date(2026, 1, 1),
                entry_price_usd=Decimal("100.00"),
                outcome_status="OPEN",
                updated_at_utc=datetime(2026, 1, 1, 15, 0, tzinfo=UTC),
            )
        )

        # 3. MANUAL_CONSENSUS BUY MSFT at $100 -> $95 at T+30, $90 at T+90 => loss
        tmp_audit_store.upsert_attribution(
            TradeAttributionRecord(
                attribution_type="MANUAL_CONSENSUS",
                pp_trade_external_id="tx-man-1",
                account_id="IBKR-Joint-USD",
                ticker="MSFT",
                action="BUY",
                entry_date=date(2026, 1, 1),
                entry_price_usd=Decimal("100.00"),
                outcome_status="OPEN",
                updated_at_utc=datetime(2026, 1, 1, 15, 0, tzinfo=UTC),
            )
        )

        market_provider = OpenBBMarketProvider(sdk_adapter=FakeOpenBBSdkAdapter())

        def fake_close_lookup(ticker: str, target_date: date) -> tuple[date, Decimal] | None:
            prices = {
                ("AAPL", date(2026, 1, 31)): Decimal("90.00"),
                ("AAPL", date(2026, 4, 1)): Decimal("80.00"),
                ("NVDA", date(2026, 1, 31)): Decimal("110.00"),
                ("NVDA", date(2026, 4, 1)): Decimal("120.00"),
                ("MSFT", date(2026, 1, 31)): Decimal("95.00"),
                ("MSFT", date(2026, 4, 1)): Decimal("90.00"),
            }
            px = prices.get((ticker, target_date))
            return (target_date, px) if px is not None else None

        monkeypatch.setattr(
            market_provider, "fetch_historical_close_on_or_after", fake_close_lookup
        )

        # At 2026-02-05, only T+30 has elapsed
        updated_30 = refresh_counterfactuals(
            tmp_audit_store, market_provider, as_of_date=date(2026, 2, 5)
        )
        assert updated_30 == 3

        # At 2026-04-10, T+90 has elapsed
        updated_90 = refresh_counterfactuals(
            tmp_audit_store, market_provider, as_of_date=date(2026, 4, 10)
        )
        assert updated_90 == 3

        report = build_attribution_report(tmp_audit_store)
        assert report.ai_arbitrated.count == 1
        assert report.ai_arbitrated.win_rate_t30_pct == Decimal("100.00")
        assert report.ai_arbitrated.mean_return_t30_pct == Decimal("10.0000")
        assert report.ai_arbitrated.mean_return_t90_pct == Decimal("20.0000")

        assert report.manual_consensus.count == 1
        assert report.manual_consensus.win_rate_t30_pct == Decimal("0.00")
        assert report.manual_consensus.mean_return_t30_pct == Decimal("-5.0000")

        assert report.counterfactual_blocked_count == 1
        assert report.counterfactual_avoidance_rate_t30_pct == Decimal("100.00")
        assert report.counterfactual_avoidance_rate_t90_pct == Decimal("100.00")
        assert report.counterfactual_mean_return_t30_pct == Decimal("-10.0000")


class TestTyperCli:
    def test_cli_help_history_card_verify_chain_note_and_attribution_report(
        self, tmp_path: Path
    ) -> None:
        runner = CliRunner()
        db_path = tmp_path / "cli_arbiter.db"
        cards_dir = tmp_path / "cards"
        rules_path = (REPO_ROOT / "config" / "rules.yaml").as_posix()
        accounts_path = (REPO_ROOT / "config" / "accounts_constraints.yaml").as_posix()
        env_file = tmp_path / ".env.test"
        env_file.write_text(
            f"MODEL_A=gemini/gemini-2.5-pro\n"
            f"MODEL_B=deepseek/deepseek-chat\n"
            f"DB_PATH={db_path.as_posix()}\n"
            f"CARDS_DIR={cards_dir.as_posix()}\n"
            f"RULES_PATH={rules_path}\n"
            f"ACCOUNTS_PATH={accounts_path}\n",
            encoding="utf-8",
        )

        store = AuditStore(db_path)
        rec = make_run_record_dict(run_id="cli-run-1", ticker="NVDA")
        persisted = store.persist_with_cards(
            rec,
            lambda _r, _p, _c, _t: ("### 1. Status Banner\nCLI Card Body", None),
        )
        arb_tag = persisted["arb_tag"]
        store.close()

        wide_env = {"COLUMNS": "200"}

        help_res = runner.invoke(cli_app, ["--help"], env=wide_env)
        assert help_res.exit_code == 0
        assert "folio-arbiter" in help_res.output

        hist_res = runner.invoke(cli_app, ["history", "--env-file", str(env_file)], env=wide_env)
        assert hist_res.exit_code == 0
        assert "cli-run-1" in hist_res.output

        card_res = runner.invoke(
            cli_app, ["card", str(arb_tag), "--env-file", str(env_file)], env=wide_env
        )
        assert card_res.exit_code == 0
        assert "CLI Card Body" in card_res.output

        verify_res = runner.invoke(
            cli_app, ["verify-chain", "--env-file", str(env_file)], env=wide_env
        )
        assert verify_res.exit_code == 0
        assert "Verified 1 run(s)" in verify_res.output

        note_res = runner.invoke(
            cli_app,
            [
                "note",
                "cli-run-1",
                "--author",
                "tester",
                "--text",
                "Post-verdict rationale note",
                "--env-file",
                str(env_file),
            ],
            env=wide_env,
        )
        assert note_res.exit_code == 0
        assert "Saved note" in note_res.output

        bad_note = runner.invoke(
            cli_app,
            ["note", "nonexistent", "--text", "nope", "--env-file", str(env_file)],
            env=wide_env,
        )
        assert bad_note.exit_code == 1

        report_res = runner.invoke(
            cli_app, ["attribution", "report", "--env-file", str(env_file)], env=wide_env
        )
        assert report_res.exit_code == 0
        assert "Double-Track Attribution Comparison" in report_res.output

        # Tamper SQLite row and confirm verify-chain fails with exit code 1
        conn = sqlite3.connect(db_path)
        conn.execute("UPDATE arbitration_runs SET final_verdict = 'REJECTED' WHERE run_id = 'cli-run-1'")
        conn.commit()
        conn.close()

        broken_res = runner.invoke(
            cli_app, ["verify-chain", "--env-file", str(env_file)], env=wide_env
        )
        assert broken_res.exit_code == 1
        assert "CHAIN BROKEN" in broken_res.output


class TestFastAPIEndpoints:
    def test_distinct_provider_startup_validation_failure(
        self, sample_runtime_config: RuntimeConfig, tmp_audit_store: AuditStore
    ) -> None:
        bad_settings = sample_runtime_config.settings.model_copy(
            update={"model_a": "openai/gpt-4o", "model_b": "openai/o3-mini"}
        )
        bad_cfg = RuntimeConfig(
            settings=bad_settings,
            rules=sample_runtime_config.rules,
            accounts=sample_runtime_config.accounts,
        )
        with pytest.raises(ValueError, match="distinct providers"):
            create_app(
                runtime_config=bad_cfg,
                audit_store=tmp_audit_store,
                validate_providers_on_startup=True,
            )

    def test_accounts_graceful_degradation_when_ledger_offline(
        self,
        sample_runtime_config: RuntimeConfig,
        tmp_audit_store: AuditStore,
    ) -> None:
        class BrokenLedgerProvider(PortfolioLedgerProvider):
            supports_raw_notes = False

            async def list_accounts(self) -> list[LedgerAccountSummary]:
                raise ConnectionError("PP MCP offline")

            async def get_account_holdings(
                self, account_id: str, reporting_currency: str = "USD"
            ) -> LedgerAccountHoldings:
                raise ConnectionError("PP MCP offline")

            async def list_matched_trades(
                self, account_id: str | None = None
            ) -> list[LedgerTradeSummary]:
                raise ConnectionError("PP MCP offline")

            async def list_raw_transaction_notes(
                self, account_id: str | None = None
            ) -> list[LedgerTransactionNote]:
                return []

        api = create_app(
            runtime_config=sample_runtime_config,
            audit_store=tmp_audit_store,
            ledger_provider=BrokenLedgerProvider(),
            market_provider=OpenBBMarketProvider(sdk_adapter=FakeOpenBBSdkAdapter()),
            llm_client=FakeStructuredLLMClient(),
        )
        client = TestClient(api)

        health = client.get("/api/v1/health")
        assert health.status_code == 200
        assert health.json()["pp_mcp_ok"] is False

        accts = client.get("/api/v1/accounts")
        assert accts.status_code == 200
        data = accts.json()
        assert data["ledger_available"] is False
        assert "PP MCP offline" in (data["ledger_warning"] or "")
        assert len(data["accounts"]) == 2
        assert data["accounts"][0]["ledger_available"] is False

    def test_full_api_workflow_arbitrations_cards_notes_and_attributions(
        self,
        sample_runtime_config: RuntimeConfig,
        tmp_audit_store: AuditStore,
    ) -> None:
        sdk = FakeOpenBBSdkAdapter(
            bars_by_ticker={
                "MSFT": make_ohlcv_bars(count=250, end_date=datetime.now(UTC).date()),
            }
        )
        market_provider = OpenBBMarketProvider(sdk_adapter=sdk)
        ledger_provider = PPMcpLedgerProvider(tool_caller=FakePPMcpToolCaller())
        llm_client = FakeStructuredLLMClient()

        api = create_app(
            runtime_config=sample_runtime_config,
            audit_store=tmp_audit_store,
            ledger_provider=ledger_provider,
            market_provider=market_provider,
            llm_client=llm_client,
        )
        client = TestClient(api)

        # 1. Health & Accounts
        health = client.get("/api/v1/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"
        assert health.json()["distinct_providers_ok"] is True
        assert health.json()["pp_mcp_ok"] is True
        assert health.json()["chain_ok"] is True

        accts = client.get("/api/v1/accounts")
        assert accts.status_code == 200
        assert accts.json()["ledger_available"] is True
        assert len(accts.json()["accounts"]) == 2

        # 2. Blind-review 422 on extra rationale field
        bad_post = client.post(
            "/api/v1/arbitrations",
            json={
                "mode": "ARBITRATION",
                "account_id": "IBKR-Joint-USD",
                "ticker": "MSFT",
                "action": "BUY",
                "horizon": "CORE",
                "rationale": "Should be rejected by extra=forbid",
            },
        )
        assert bad_post.status_code == 422

        # 3. Valid POST /api/v1/arbitrations
        ok_post = client.post(
            "/api/v1/arbitrations",
            json={
                "mode": "ARBITRATION",
                "account_id": "IBKR-Joint-USD",
                "ticker": "MSFT",
                "action": "BUY",
                "horizon": "CORE",
            },
        )
        assert ok_post.status_code == 200
        run_detail = ok_post.json()
        run_id = run_detail["run_id"]
        assert run_detail["validity_status"] == "OFFICIAL"
        assert run_detail["final_verdict"] == "APPROVED"
        assert run_detail["arb_tag"] is not None
        assert "1. Status Banner" in run_detail["verdict_card_md"]

        # 4. List & Detail & PNG card
        list_res = client.get("/api/v1/arbitrations", params={"ticker": "MSFT"})
        assert list_res.status_code == 200
        assert list_res.json()["total"] == 1

        get_res = client.get(f"/api/v1/arbitrations/{run_id}")
        assert get_res.status_code == 200
        assert get_res.json()["run_id"] == run_id

        assert client.get("/api/v1/arbitrations/unknown-id").status_code == 404

        png_res = client.get(f"/api/v1/arbitrations/{run_id}/card.png")
        assert png_res.status_code == 200
        assert png_res.headers["content-type"] == "image/png"
        assert png_res.content.startswith(b"\x89PNG\r\n\x1a\n")

        # 5. Isolated post-verdict notes
        note_res = client.post(
            f"/api/v1/arbitrations/{run_id}/notes",
            json={"author_alias": "alice", "human_rationale": "Entered limit order at 120."},
        )
        assert note_res.status_code == 200
        assert note_res.json()["human_rationale"] == "Entered limit order at 120."

        assert (
            client.post(
                "/api/v1/arbitrations/unknown-id/notes",
                json={"author_alias": "alice", "human_rationale": "Missing run"},
            ).status_code
            == 404
        )

        refetched = client.get(f"/api/v1/arbitrations/{run_id}").json()
        assert len(refetched["post_verdict_notes"]) == 1

        # 6. Attributions endpoints (pp-trades, bind, refresh-counterfactual, summary)
        trades_res = client.get("/api/v1/attributions/pp-trades")
        assert trades_res.status_code == 200
        pp_trades = trades_res.json()["trades"]
        assert len(pp_trades) == 1
        assert pp_trades[0]["trade_id"] == "trade-1"

        bind_res = client.post(
            "/api/v1/attributions/bind",
            json={"run_id": run_id, "pp_trade_external_id": "trade-1"},
        )
        assert bind_res.status_code == 200
        assert bind_res.json()["record"]["attribution_type"] == "AI_ARBITRATED"

        refresh_res = client.post("/api/v1/attributions/refresh-counterfactual")
        assert refresh_res.status_code == 200
        assert "updated_count" in refresh_res.json()

        summary_res = client.get("/api/v1/attributions/summary")
        assert summary_res.status_code == 200
        summary_data = summary_res.json()
        assert summary_data["ai_arbitrated"]["count"] == 1
        assert len(summary_data["records"]) == 1
