"""Unit tests for DeterministicArbiter, LangGraph workflow, prompt isolation, anti-reroll, and hash-chain."""

from __future__ import annotations

import asyncio
import sqlite3
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from arbitration.audit.store import AuditStore
from arbitration.config import RulesConfig, RuntimeConfig
from arbitration.contracts.request import ArbitrationRequest
from arbitration.contracts.verdict import CodeVetoResult, DebateDossier, DebateTurn
from arbitration.providers.openbb_market import OpenBBMarketProvider
from arbitration.providers.pp_mcp_ledger import PPMcpLedgerProvider
from arbitration.workflow.arbiter import DeterministicArbiter
from arbitration.workflow.consensus import build_judge_messages, serialize_debate_dossier
from arbitration.workflow.debate import assign_debate_roles, run_heterogeneous_debate
from arbitration.workflow.graph import ArbitrationWorkflow
from tests.conftest import (
    FakeOpenBBSdkAdapter,
    FakePPMcpToolCaller,
    FakeStructuredLLMClient,
    make_evidence_bundle,
    make_judge_verdict,
    make_run_record_dict,
)
from tradingagents.agents.researchers.bear_researcher import build_bear_messages
from tradingagents.agents.researchers.bull_researcher import build_bull_messages
from tradingagents.graph.trading_graph import TradingAgentsGraph

pytestmark = pytest.mark.unit


class TestDeterministicArbiterAll7Rules:
    def _risk_ok(
        self,
        *,
        max_order_usd: Decimal = Decimal("7500.00"),
        max_shares: Decimal = Decimal("60"),
    ) -> CodeVetoResult:
        return CodeVetoResult(
            veto_triggered=False,
            reasons=[],
            limit_only=True,
            max_order_usd=max_order_usd,
            max_shares=max_shares,
            estimated_commission_usd=Decimal("1.00"),
        )

    def test_rule_1_incomplete_error_when_either_judge_missing(
        self, sample_rules: RulesConfig
    ) -> None:
        bundle = make_evidence_bundle()
        v = make_judge_verdict()

        d1 = DeterministicArbiter.adjudicate(None, v, bundle, self._risk_ok(), sample_rules)
        d2 = DeterministicArbiter.adjudicate(v, None, bundle, self._risk_ok(), sample_rules)
        for d in (d1, d2):
            assert d.final_verdict == "INCOMPLETE_ERROR"
            assert d.final_position_cap_pct == Decimal("0")
            assert d.final_max_order_usd == Decimal("0.00")
            assert d.final_max_shares == Decimal("0")

    def test_rule_2_risk_veto_symmetric_a_or_b(self, sample_rules: RulesConfig) -> None:
        bundle = make_evidence_bundle()
        approve_v = make_judge_verdict(verdict="APPROVE", confidence=0.95)
        veto_v = make_judge_verdict(
            verdict="REJECT",
            confidence=0.90,
            risk_veto=True,
            risk_veto_reason="Tail litigation risk [N1]",
            recommended_position_cap_pct=Decimal("0"),
        )

        d_a = DeterministicArbiter.adjudicate(
            veto_v, approve_v, bundle, self._risk_ok(), sample_rules
        )
        d_b = DeterministicArbiter.adjudicate(
            approve_v, veto_v, bundle, self._risk_ok(), sample_rules
        )
        for d in (d_a, d_b):
            assert d.final_verdict == "RISK_VETO"
            assert d.final_position_cap_pct == Decimal("0")
            assert d.final_max_order_usd == Decimal("0.00")

    def test_rule_3_rejected_when_both_reject_without_veto(
        self, sample_rules: RulesConfig
    ) -> None:
        bundle = make_evidence_bundle()
        rej = make_judge_verdict(
            verdict="REJECT",
            confidence=0.88,
            risk_veto=False,
            recommended_position_cap_pct=Decimal("0"),
        )
        d = DeterministicArbiter.adjudicate(rej, rej, bundle, self._risk_ok(), sample_rules)
        assert d.final_verdict == "REJECTED"
        assert d.final_position_cap_pct == Decimal("0")

    def test_rule_4_no_action_on_direction_split(self, sample_rules: RulesConfig) -> None:
        bundle = make_evidence_bundle()
        rej = make_judge_verdict(
            verdict="REJECT",
            confidence=0.88,
            recommended_position_cap_pct=Decimal("0"),
        )
        for pos_verdict in ("APPROVE", "APPROVE_REDUCED"):
            pos = make_judge_verdict(verdict=pos_verdict, confidence=0.90)
            d1 = DeterministicArbiter.adjudicate(rej, pos, bundle, self._risk_ok(), sample_rules)
            d2 = DeterministicArbiter.adjudicate(pos, rej, bundle, self._risk_ok(), sample_rules)
            assert d1.final_verdict == "NO_ACTION"
            assert d2.final_verdict == "NO_ACTION"
            assert d1.final_position_cap_pct == Decimal("0")

    def test_rule_5_no_action_on_low_confidence(self, sample_rules: RulesConfig) -> None:
        bundle = make_evidence_bundle()
        high = make_judge_verdict(verdict="APPROVE", confidence=0.85)
        low = make_judge_verdict(verdict="APPROVE", confidence=0.74)

        d1 = DeterministicArbiter.adjudicate(low, high, bundle, self._risk_ok(), sample_rules)
        d2 = DeterministicArbiter.adjudicate(high, low, bundle, self._risk_ok(), sample_rules)
        assert d1.final_verdict == "NO_ACTION"
        assert d2.final_verdict == "NO_ACTION"

    def test_rule_6_approved_conservative_min_cap(self, sample_rules: RulesConfig) -> None:
        # effective_max_position_pct on ARBITRATION BUY IBKR = 7.5%
        bundle = make_evidence_bundle(
            mode="ARBITRATION",
            action="BUY",
            last_price=Decimal("100.00"),
            account_nav_usd=Decimal("100000.00"),
            available_cash_usd=Decimal("25000.00"),
        )
        va = make_judge_verdict(
            verdict="APPROVE",
            confidence=0.85,
            recommended_position_cap_pct=Decimal("12.0"),
        )
        vb = make_judge_verdict(
            verdict="APPROVE_REDUCED",
            confidence=0.80,
            recommended_position_cap_pct=Decimal("5.0"),
        )
        d = DeterministicArbiter.adjudicate(va, vb, bundle, self._risk_ok(), sample_rules)
        assert d.final_verdict == "APPROVED_CONSERVATIVE"
        # min(12.0, 5.0, 7.5) = 5.0% -> $5,000 -> 50 shares
        assert d.final_position_cap_pct == Decimal("5.0")
        assert d.final_max_order_usd == Decimal("5000.00")
        assert d.final_max_shares == Decimal("50")

    def test_rule_7_approved_capped_by_hard_cap(self, sample_rules: RulesConfig) -> None:
        bundle = make_evidence_bundle(
            mode="ARBITRATION",
            action="BUY",
            last_price=Decimal("100.00"),
            account_nav_usd=Decimal("100000.00"),
            available_cash_usd=Decimal("25000.00"),
        )
        va = make_judge_verdict(
            verdict="APPROVE",
            confidence=0.90,
            recommended_position_cap_pct=Decimal("10.0"),
        )
        vb = make_judge_verdict(
            verdict="APPROVE",
            confidence=0.82,
            recommended_position_cap_pct=Decimal("9.0"),
        )
        d = DeterministicArbiter.adjudicate(va, vb, bundle, self._risk_ok(), sample_rules)
        assert d.final_verdict == "APPROVED"
        # min(10.0, 9.0, 7.5) = 7.5% -> $7,500 -> 60 shares bounded by risk_result.max_shares=60
        assert d.final_position_cap_pct == Decimal("7.500")
        assert d.final_max_shares == Decimal("60")
        assert d.final_max_order_usd == Decimal("6000.00")


class TestBlindPromptIsolationAndDebateRules:
    def test_prompts_exclude_post_verdict_notes_and_model_identities(
        self, tmp_audit_store: AuditStore
    ) -> None:
        bundle = make_evidence_bundle()
        sentinel_note = "SECRET_HUMAN_RATIONALE_DO_NOT_LEAK_42"

        # Store a prior run with post_verdict_notes in DB
        prior = make_run_record_dict(run_id="prior-run-1")
        tmp_audit_store.persist_with_cards(prior)
        tmp_audit_store.add_post_verdict_note("prior-run-1", "operator", sentinel_note)

        bull_r0 = build_bull_messages(bundle, round_index=0)
        bear_r0 = build_bear_messages(bundle, round_index=0)
        bull_turn = DebateTurn(
            stance="BULL",
            round_index=0,
            core_thesis="Strong demand [MKT]",
            key_points=["Margin expansion [FUND]"],
            worst_case_scenario="Demand slowdown [N1]",
            cited_evidence_ids=["MKT", "FUND", "N1"],
        )
        bear_turn = DebateTurn(
            stance="BEAR",
            round_index=0,
            core_thesis="Multiple compression [FUND]",
            key_points=["Elevated valuation [MKT]"],
            worst_case_scenario="Guide cut [N1]",
            cited_evidence_ids=["MKT", "FUND", "N1"],
        )
        bull_r1 = build_bull_messages(bundle, round_index=1, opposing_case=bear_turn)
        bear_r1 = build_bear_messages(bundle, round_index=1, opposing_case=bull_turn)

        dossier = DebateDossier(bull_case=bull_turn, bear_case=bear_turn)
        judge_msgs = build_judge_messages(bundle, dossier)

        all_serialized = "\n".join(
            m["content"]
            for msgs in (bull_r0, bear_r0, bull_r1, bear_r1, judge_msgs)
            for m in msgs
        )
        assert sentinel_note not in all_serialized
        assert "post_verdict_notes" not in all_serialized.lower() or (
            "no access to any human rationale" in all_serialized.lower()
        )
        for forbidden_identity in ("gemini", "deepseek", "openai", "anthropic"):
            assert forbidden_identity not in serialize_debate_dossier(dossier).lower()
            assert forbidden_identity not in all_serialized.lower()

    def test_role_swapping_determinism(self) -> None:
        model_a = "gemini/gemini-2.5-pro"
        model_b = "deepseek/deepseek-chat"

        pair_1 = assign_debate_roles("IBKR-Joint-USD:NVDA:BUY_SIDE", "2026-W12", model_a, model_b)
        pair_2 = assign_debate_roles("IBKR-Joint-USD:NVDA:BUY_SIDE", "2026-W12", model_a, model_b)
        assert pair_1 == pair_2
        assert set(pair_1) == {model_a, model_b}

        # Across multiple buckets/keys both role orders appear
        observed = {
            assign_debate_roles("IBKR-Joint-USD:NVDA:BUY_SIDE", f"2026-W{w:02d}", model_a, model_b)
            for w in range(1, 20)
        }
        assert (model_a, model_b) in observed
        assert (model_b, model_a) in observed

    @pytest.mark.asyncio
    async def test_debate_caps_at_one_rebuttal_round_and_fails_closed(self) -> None:
        bundle = make_evidence_bundle()
        llm_ok = FakeStructuredLLMClient()
        # Even if max_rebuttal_rounds > 1 is passed, debate caps at 1 rebuttal round (4 calls total)
        outcome = await run_heterogeneous_debate(
            bundle=bundle,
            llm_client=llm_ok,
            model_a="gemini/gemini-2.5-pro",
            model_b="deepseek/deepseek-chat",
            lock_key="IBKR-Joint-USD:NVDA:BUY_SIDE",
            period_bucket="2026-W12",
            max_rebuttal_rounds=5,
        )
        assert outcome.error is None
        assert outcome.dossier is not None
        assert len(llm_ok.calls) == 4  # 2 Round-0 + 2 Round-1

        # Failure in Round 1 returns structured error
        llm_fail = FakeStructuredLLMClient(debate_error_at=("BEAR", 1))
        failed = await run_heterogeneous_debate(
            bundle=bundle,
            llm_client=llm_fail,
            model_a="gemini/gemini-2.5-pro",
            model_b="deepseek/deepseek-chat",
            lock_key="IBKR-Joint-USD:NVDA:BUY_SIDE",
            period_bucket="2026-W12",
        )
        assert failed.dossier is None
        assert failed.error is not None
        assert "bear_r1" in failed.error


class TestEndToEndWorkflowShortCircuitAndAuditStore:
    def _build_workflow(
        self,
        runtime_config: RuntimeConfig,
        audit_store: AuditStore,
        llm_client: FakeStructuredLLMClient,
        *,
        sdk: FakeOpenBBSdkAdapter | None = None,
        mcp_caller: FakePPMcpToolCaller | None = None,
    ) -> ArbitrationWorkflow:
        market = OpenBBMarketProvider(sdk_adapter=sdk or FakeOpenBBSdkAdapter())
        ledger = PPMcpLedgerProvider(tool_caller=mcp_caller or FakePPMcpToolCaller())
        return ArbitrationWorkflow(
            runtime_config,
            market_provider=market,
            ledger_provider=ledger,
            audit_store=audit_store,
            llm_client=llm_client,
        )

    @pytest.mark.asyncio
    async def test_short_circuits_hard_reject_and_code_veto_with_zero_llm_calls(
        self,
        sample_runtime_config: RuntimeConfig,
        tmp_audit_store: AuditStore,
    ) -> None:
        llm = FakeStructuredLLMClient()
        wf = self._build_workflow(sample_runtime_config, tmp_audit_store, llm)
        now = datetime(2026, 3, 20, 15, 0, tzinfo=UTC)

        # 1. HARD_REJECT on SHORT -> 0 LLM calls
        res_short = await wf.run(
            ArbitrationRequest(
                mode="ARBITRATION",
                account_id="IBKR-Joint-USD",
                ticker="NVDA",
                action="SHORT",
                horizon="SWING",
            ),
            now_utc=now,
        )
        assert res_short.final_verdict == "HARD_REJECT"
        assert res_short.validity_status == "OFFICIAL"
        assert res_short.arb_tag is not None
        assert len(llm.calls) == 0

        # 2. CODE_VETO on oversized notional -> 0 LLM calls
        res_veto = await wf.run(
            ArbitrationRequest(
                mode="ARBITRATION",
                account_id="IBKR-Joint-USD",
                ticker="MSFT",
                action="BUY",
                horizon="CORE",
                proposed_notional_usd=Decimal("50000.00"),
            ),
            now_utc=now,
        )
        assert res_veto.final_verdict == "CODE_VETO"
        assert res_veto.validity_status == "OFFICIAL"
        assert len(llm.calls) == 0

        # Blocked runs created COUNTERFACTUAL_BLOCKED records
        cfs = tmp_audit_store.list_attributions(attribution_type="COUNTERFACTUAL_BLOCKED")
        assert len(cfs) == 2

    @pytest.mark.asyncio
    async def test_incomplete_error_rolls_back_quota_and_skips_7d_lock(
        self,
        sample_runtime_config: RuntimeConfig,
        tmp_audit_store: AuditStore,
    ) -> None:
        now = datetime(2026, 3, 20, 15, 0, tzinfo=UTC)

        # Case A: 0-bar MarketDataUnavailableError -> INCOMPLETE_ERROR, 0 LLM calls, 0 quota, no lock
        sdk_empty = FakeOpenBBSdkAdapter(bars_by_ticker={"AAPL": []})
        llm_0 = FakeStructuredLLMClient()
        wf_empty = self._build_workflow(sample_runtime_config, tmp_audit_store, llm_0, sdk=sdk_empty)
        req_aapl = ArbitrationRequest(
            mode="ARBITRATION",
            account_id="IBKR-Joint-USD",
            ticker="AAPL",
            action="BUY",
            horizon="CORE",
        )
        res_empty = await wf_empty.run(req_aapl, now_utc=now)
        assert res_empty.final_verdict == "INCOMPLETE_ERROR"
        assert res_empty.validity_status == "INCOMPLETE_ERROR"
        assert res_empty.arb_tag is None
        assert res_empty.monthly_official_used == 0
        assert len(llm_0.calls) == 0

        # Case B: Single judge API error -> INCOMPLETE_ERROR, 0 quota, no lock
        llm_judge_fail = FakeStructuredLLMClient(
            verdict_by_model={"deepseek/deepseek-chat": RuntimeError("DeepSeek 503")}
        )
        wf_fail = self._build_workflow(sample_runtime_config, tmp_audit_store, llm_judge_fail)
        res_fail = await wf_fail.run(req_aapl, now_utc=now + timedelta(minutes=5))
        assert res_fail.final_verdict == "INCOMPLETE_ERROR"
        assert res_fail.validity_status == "INCOMPLETE_ERROR"
        assert res_fail.arb_tag is None
        assert res_fail.monthly_official_used == 0

        # Subsequent healthy retry on SAME lock_key is OFFICIAL (no 7-day lock was set)
        llm_ok = FakeStructuredLLMClient()
        wf_ok = self._build_workflow(sample_runtime_config, tmp_audit_store, llm_ok)
        res_ok = await wf_ok.run(req_aapl, now_utc=now + timedelta(minutes=10))
        assert res_ok.final_verdict == "APPROVED"
        assert res_ok.validity_status == "OFFICIAL"
        assert res_ok.arb_tag is not None
        assert res_ok.monthly_official_used == 1

    @pytest.mark.asyncio
    async def test_7d_reroll_lock_quota_exceeded_and_self_audit_disclosure(
        self,
        sample_runtime_config: RuntimeConfig,
        tmp_audit_store: AuditStore,
    ) -> None:
        llm = FakeStructuredLLMClient()
        graph_wrapper = TradingAgentsGraph(
            runtime_config=sample_runtime_config,
            market_provider=OpenBBMarketProvider(sdk_adapter=FakeOpenBBSdkAdapter()),
            ledger_provider=PPMcpLedgerProvider(tool_caller=FakePPMcpToolCaller()),
            audit_store=tmp_audit_store,
            llm_client=llm,
        )
        t0 = datetime(2026, 3, 1, 15, 0, tzinfo=UTC)

        # 1. SELF_AUDIT on MSFT (exempt from quota, creates no 7d lock)
        sa_res = await graph_wrapper.arbitrate(
            ArbitrationRequest(
                mode="SELF_AUDIT",
                account_id="IBKR-Joint-USD",
                ticker="MSFT",
                action="BUY",
                horizon="CORE",
            ),
            now_utc=t0,
        )
        assert sa_res.validity_status == "SELF_AUDIT"
        assert sa_res.arb_tag is None
        assert sa_res.monthly_official_used == 0

        # 2. OFFICIAL ARBITRATION on MSFT within 7d -> discloses prior_7d_self_audit_count == 1
        off1 = await graph_wrapper.arbitrate(
            ArbitrationRequest(
                mode="ARBITRATION",
                account_id="IBKR-Joint-USD",
                ticker="MSFT",
                action="BUY",
                horizon="CORE",
            ),
            now_utc=t0 + timedelta(days=2),
        )
        assert off1.validity_status == "OFFICIAL"
        assert off1.arb_tag is not None
        assert off1.prior_7d_self_audit_count == 1
        assert off1.monthly_official_used == 1

        # 3. Reroll on MSFT BUY_SIDE (ADD shares same BUY_SIDE lock_key) within 7d -> INVALID_REROLL
        reroll = await graph_wrapper.arbitrate(
            ArbitrationRequest(
                mode="ARBITRATION",
                account_id="IBKR-Joint-USD",
                ticker="MSFT",
                action="ADD",
                horizon="SWING",
            ),
            now_utc=t0 + timedelta(days=5),
        )
        assert reroll.validity_status == "INVALID_REROLL"
        assert reroll.superseded_by_run_id == off1.run_id
        assert reroll.arb_tag is None
        assert reroll.monthly_official_used == 1  # No quota consumed
        # Original OFFICIAL row was never overwritten
        orig_row = tmp_audit_store.get_run(off1.run_id)
        assert orig_row is not None
        assert orig_row["validity_status"] == "OFFICIAL"
        assert orig_row["arb_tag"] == off1.arb_tag

        # 4. Use remaining 2 monthly quota slots on other tickers (AAPL, GOOG)
        off2 = await graph_wrapper.arbitrate(
            ArbitrationRequest(
                mode="ARBITRATION",
                account_id="IBKR-Joint-USD",
                ticker="AAPL",
                action="BUY",
                horizon="CORE",
            ),
            now_utc=t0 + timedelta(days=6),
        )
        off3 = await graph_wrapper.arbitrate(
            ArbitrationRequest(
                mode="ARBITRATION",
                account_id="IBKR-Joint-USD",
                ticker="GOOG",
                action="BUY",
                horizon="CORE",
            ),
            now_utc=t0 + timedelta(days=7),
        )
        assert off2.monthly_official_used == 2
        assert off3.monthly_official_used == 3

        # 5. 4th new ticker at 3/3 quota -> QUOTA_EXCEEDED (not OFFICIAL, 0 LLM calls for this step)
        calls_before = len(llm.calls)
        quota_hit = await graph_wrapper.arbitrate(
            ArbitrationRequest(
                mode="ARBITRATION",
                account_id="IBKR-Joint-USD",
                ticker="AMZN",
                action="BUY",
                horizon="CORE",
            ),
            now_utc=t0 + timedelta(days=8),
        )
        assert quota_hit.final_verdict == "HARD_REJECT"
        assert quota_hit.validity_status == "QUOTA_EXCEEDED"
        assert quota_hit.arb_tag is None
        assert quota_hit.monthly_official_used == 3
        assert len(llm.calls) == calls_before

        # 6. Verify reroll on MSFT still becomes INVALID_REROLL even when monthly quota is 3/3
        reroll_at_cap = await graph_wrapper.arbitrate(
            ArbitrationRequest(
                mode="ARBITRATION",
                account_id="IBKR-Joint-USD",
                ticker="MSFT",
                action="BUY",
                horizon="CORE",
            ),
            now_utc=t0 + timedelta(days=8, hours=1),
        )
        assert reroll_at_cap.validity_status == "INVALID_REROLL"
        assert reroll_at_cap.superseded_by_run_id == off1.run_id

        # 7. Outside 7-day lock window (next month) -> MSFT becomes OFFICIAL again
        next_month = datetime(2026, 4, 1, 15, 0, tzinfo=UTC)
        off_apr = await graph_wrapper.arbitrate(
            ArbitrationRequest(
                mode="ARBITRATION",
                account_id="IBKR-Joint-USD",
                ticker="MSFT",
                action="BUY",
                horizon="CORE",
            ),
            now_utc=next_month,
        )
        assert off_apr.validity_status == "OFFICIAL"
        assert off_apr.monthly_official_used == 1

        # Entire multi-run chain verifies cleanly
        chain = tmp_audit_store.verify_chain()
        assert chain.ok is True
        assert chain.checked_count == 8

    @pytest.mark.asyncio
    async def test_concurrent_same_lock_key_commits_one_official_and_two_rerolls(
        self,
        sample_runtime_config: RuntimeConfig,
        tmp_audit_store: AuditStore,
    ) -> None:
        wf = self._build_workflow(
            sample_runtime_config, tmp_audit_store, FakeStructuredLLMClient()
        )
        now = datetime(2026, 3, 20, 15, 0, tzinfo=UTC)
        req = ArbitrationRequest(
            mode="ARBITRATION",
            account_id="IBKR-Joint-USD",
            ticker="MSFT",
            action="BUY",
            horizon="CORE",
        )

        results = await asyncio.gather(
            wf.run_state(req, now_utc=now, run_id="conc-lock-1"),
            wf.run_state(req, now_utc=now, run_id="conc-lock-2"),
            wf.run_state(req, now_utc=now, run_id="conc-lock-3"),
        )
        final_results = [s["final_result"] for s in results]
        officials = [r for r in final_results if r is not None and r.validity_status == "OFFICIAL"]
        rerolls = [
            r for r in final_results if r is not None and r.validity_status == "INVALID_REROLL"
        ]
        assert len(officials) == 1
        assert len(rerolls) == 2

        official_run = officials[0]
        assert official_run.arb_tag is not None
        assert official_run.monthly_official_used == 1

        for rr in rerolls:
            assert rr.arb_tag is None
            assert rr.superseded_by_run_id == official_run.run_id
            assert rr.monthly_official_used == 1

        for s in results:
            res = s["final_result"]
            assert res is not None
            if res.validity_status == "INVALID_REROLL":
                assert "INVALID_REROLL" in (s.get("verdict_card_md") or "")

        chain = tmp_audit_store.verify_chain()
        assert chain.ok is True
        assert chain.checked_count == 3

    @pytest.mark.asyncio
    async def test_concurrent_distinct_tickers_never_exceed_monthly_quota_3(
        self,
        sample_runtime_config: RuntimeConfig,
        tmp_audit_store: AuditStore,
    ) -> None:
        wf = self._build_workflow(
            sample_runtime_config, tmp_audit_store, FakeStructuredLLMClient()
        )
        now = datetime(2026, 3, 20, 15, 0, tzinfo=UTC)
        tickers = ("MSFT", "AAPL", "GOOG", "AMZN", "META")

        results = await asyncio.gather(
            *(
                wf.run(
                    ArbitrationRequest(
                        mode="ARBITRATION",
                        account_id="IBKR-Joint-USD",
                        ticker=sym,
                        action="BUY",
                        horizon="CORE",
                    ),
                    now_utc=now,
                    run_id=f"conc-quota-{sym}",
                )
                for sym in tickers
            )
        )

        officials = [r for r in results if r.validity_status == "OFFICIAL"]
        quota_exceeded = [r for r in results if r.validity_status == "QUOTA_EXCEEDED"]
        assert len(officials) == 3
        assert len(quota_exceeded) == 2
        for qe in quota_exceeded:
            assert qe.final_verdict == "HARD_REJECT"
            assert qe.arb_tag is None
            assert qe.monthly_official_used == 3

        chain = tmp_audit_store.verify_chain()
        assert chain.ok is True
        assert chain.checked_count == 5


class TestHashChainTamperDetection:
    def test_verify_chain_passes_and_detects_sqlite_row_tampering(
        self, tmp_path: Path, sample_rules: RulesConfig
    ) -> None:
        db_file = tmp_path / "tamper_test.db"
        store = AuditStore(db_file)

        r1 = make_run_record_dict(
            run_id="run-1",
            ticker="NVDA",
            created_at_utc=datetime(2026, 3, 1, 15, 0, tzinfo=UTC),
        )
        r2 = make_run_record_dict(
            run_id="run-2",
            ticker="AAPL",
            created_at_utc=datetime(2026, 3, 2, 15, 0, tzinfo=UTC),
        )
        r3 = make_run_record_dict(
            run_id="run-3",
            ticker="MSFT",
            created_at_utc=datetime(2026, 3, 3, 15, 0, tzinfo=UTC),
        )
        store.persist_with_cards(r1)
        store.persist_with_cards(r2)
        store.persist_with_cards(r3)

        ok_res = store.verify_chain()
        assert ok_res.ok is True
        assert ok_res.checked_count == 3

        # Tamper with middle row's final_verdict directly in SQLite
        conn = sqlite3.connect(db_file)
        conn.execute(
            "UPDATE arbitration_runs SET final_verdict = 'REJECTED' WHERE run_id = 'run-2'"
        )
        conn.commit()
        conn.close()

        broken = store.verify_chain()
        assert broken.ok is False
        assert broken.broken_run_id == "run-2"
        assert "run_sha256 mismatch" in (broken.reason or "")
        store.close()


class TestGeminiNativeRestAdapter:
    @pytest.mark.asyncio
    async def test_native_gemini_rest_endpoint_auth_and_validation_retry(self) -> None:
        import httpx

        from arbitration.contracts.verdict import JudgeVerdict
        from arbitration.workflow.llm_client import HeterogeneousLLMClient

        seen_requests: list[tuple[str, str | None]] = []
        valid_json = make_judge_verdict(verdict="APPROVE_REDUCED", confidence=0.84).model_dump_json()

        def handler(request: httpx.Request) -> httpx.Response:
            seen_requests.append((str(request.url), request.headers.get("x-goog-api-key")))
            if len(seen_requests) == 1:
                # First response intentionally fails Pydantic schema validation to exercise retry
                return httpx.Response(
                    200,
                    json={
                        "candidates": [{"content": {"parts": [{"text": '{"verdict": "BAD"}'}]}}],
                        "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 10},
                    },
                )
            return httpx.Response(
                200,
                json={
                    "candidates": [{"content": {"parts": [{"text": valid_json}]}}],
                    "usageMetadata": {
                        "promptTokenCount": 120,
                        "candidatesTokenCount": 80,
                        "thoughtsTokenCount": 0,
                    },
                },
            )

        base_url = "https://aiplatform.googleapis.com/v1/projects/demo-proj/locations/global/publishers/google"
        client = HeterogeneousLLMClient(
            "gemini/gemini-3.5-flash-lite",
            "deepseek/deepseek-chat",
            api_keys={"gemini": "test-vertex-key", "deepseek": "test-ds-key"},
            api_bases={"gemini": base_url},
            http_transport=httpx.MockTransport(handler),
        )

        verdict, raw_text, cost = await client.call_structured(
            "gemini/gemini-3.5-flash-lite",
            [
                {"role": "system", "content": "Judge neutrally."},
                {"role": "user", "content": "Evaluate BUY MSFT."},
            ],
            JudgeVerdict,
            temperature=0.1,
            max_retries=2,
        )

        assert len(seen_requests) == 2
        assert seen_requests[0][0] == f"{base_url}/models/gemini-3.5-flash-lite:generateContent"
        assert seen_requests[0][1] == "test-vertex-key"
        assert verdict.verdict == "APPROVE_REDUCED"
        assert verdict.confidence == 0.84
        assert raw_text == valid_json
        assert cost >= Decimal("0")
