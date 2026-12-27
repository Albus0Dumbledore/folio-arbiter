"""Unit tests for read-only PP MCP whitelist, PP XML parser, and OpenBB market provider."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from arbitration.audit.store import AuditStore
from arbitration.config import AccountConstraintProfile, RulesConfig
from arbitration.contracts.request import ArbitrationRequest
from arbitration.contracts.store import SectorCacheEntry
from arbitration.providers.evidence_freezer import freeze_evidence_bundle
from arbitration.providers.openbb_market import (
    MarketDataUnavailableError,
    OpenBBMarketProvider,
)
from arbitration.providers.pp_mcp_ledger import (
    READ_ONLY_TOOL_WHITELIST,
    PPMcpLedgerProvider,
)
from arbitration.providers.pp_xml_ledger import (
    CENTS_SCALE,
    SHARE_SCALE,
    PPXmlLedgerProvider,
)
from tests.conftest import (
    FakeOpenBBSdkAdapter,
    FakePPMcpToolCaller,
    make_ohlcv_bars,
)

pytestmark = pytest.mark.unit


EXPECTED_14_WHITELISTED_TOOLS = frozenset(
    {
        "pp_get_cash_account",
        "pp_get_instrument",
        "pp_get_instrument_performance",
        "pp_get_investment_account",
        "pp_get_overall_performance",
        "pp_list_cash_accounts",
        "pp_list_files",
        "pp_list_holdings",
        "pp_list_instruments",
        "pp_list_instrument_attribute_types",
        "pp_list_instrument_performance",
        "pp_list_instrument_trades",
        "pp_list_investment_accounts",
        "pp_list_trades",
    }
)


class TestPPMcpWhitelistAndMapping:
    def test_whitelist_exact_14_tools(self) -> None:
        assert len(READ_ONLY_TOOL_WHITELIST) == 14
        assert READ_ONLY_TOOL_WHITELIST == EXPECTED_14_WHITELISTED_TOOLS

    @pytest.mark.asyncio
    @pytest.mark.parametrize("tool_name", sorted(EXPECTED_14_WHITELISTED_TOOLS))
    async def test_all_14_whitelisted_tools_are_permitted(self, tool_name: str) -> None:
        caller = FakePPMcpToolCaller()
        provider = PPMcpLedgerProvider(tool_caller=caller)

        await provider._call_tool_safe(tool_name, {"file": "main.portfolio"})
        assert caller.calls == [(tool_name, {"file": "main.portfolio"})]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "forbidden_tool",
        [
            "pp_update_instrument",
            "pp_delete_instrument",
            "pp_create_transaction",
            "pp_save_file",
            "pp_delete_transaction",
            "pp_write_anything",
            "arbitrary_shell_exec",
            "",
        ],
    )
    async def test_non_whitelisted_tool_raises_permission_error_before_transport(
        self, forbidden_tool: str
    ) -> None:
        caller = FakePPMcpToolCaller()
        provider = PPMcpLedgerProvider(tool_caller=caller)

        with pytest.raises(PermissionError, match="Forbidden non-read-only PP MCP tool"):
            await provider._call_tool_safe(forbidden_tool, {"any": "payload"})

        # Must fail BEFORE touching transport / tool_caller
        assert caller.calls == []

    @pytest.mark.asyncio
    async def test_weight_scaling_reference_cash_mapping_warnings_and_raw_notes(
        self,
        ibkr_profile: AccountConstraintProfile,
        sample_rules: RulesConfig,
        tmp_audit_store: AuditStore,
    ) -> None:
        caller = FakePPMcpToolCaller(
            warnings_in_holdings=["STALE_FX_QUOTE:USD", "INCOMPLETE_PRICE:AAPL"]
        )
        provider = PPMcpLedgerProvider(tool_caller=caller)

        assert provider.supports_raw_notes is False
        assert await provider.list_raw_transaction_notes() == []

        holdings = await provider.get_account_holdings("IBKR Joint Securities")
        # referenceCashAccount "cash-ibkr-1" mapped to cash_balance_usd 89000.00
        assert holdings.cash_balance_usd == Decimal("89000.00")
        assert holdings.holdings_value_usd == Decimal("11000.00")
        assert holdings.account_nav_usd == Decimal("100000.00")

        # 0.0723 * 100 -> 7.2300 (== Decimal("7.23"))
        aapl = next(h for h in holdings.holdings if h.ticker == "AAPL")
        assert aapl.weight_pct == Decimal("7.23")
        assert aapl.return_pct == Decimal("14.50")

        # Warnings propagated from PP MCP into LedgerAccountHoldings and EvidenceBundle
        assert "STALE_FX_QUOTE:USD" in holdings.warnings
        assert "INCOMPLETE_PRICE:AAPL" in holdings.warnings

        sdk = FakeOpenBBSdkAdapter()
        market_provider = OpenBBMarketProvider(sdk_adapter=sdk)
        req = ArbitrationRequest(
            mode="ARBITRATION",
            account_id="IBKR-Joint-USD",
            ticker="NVDA",
            action="BUY",
            horizon="CORE",
        )
        bundle = await freeze_evidence_bundle(
            request=req,
            market_provider=market_provider,
            ledger_provider=provider,
            profile=ibkr_profile,
            rules=sample_rules,
            sector_cache=tmp_audit_store,
            now_utc=datetime(2026, 3, 20, 15, 0, tzinfo=UTC),
        )
        assert "STALE_FX_QUOTE:USD" in bundle.warnings
        assert "INCOMPLETE_PRICE:AAPL" in bundle.warnings
        assert bundle.account.available_cash_usd == Decimal("89000.00")
        assert bundle.account.current_shares == Decimal("40")
        assert bundle.verify_sha256() is True

    @pytest.mark.asyncio
    async def test_reference_cash_fallback_to_pp_get_cash_account(self) -> None:
        caller = FakePPMcpToolCaller(
            responses={
                "pp_list_files": {"files": [{"file": "main.portfolio"}]},
                "pp_list_investment_accounts": {
                    "investmentAccounts": [
                        {
                            "uuid": "inv-1",
                            "name": "IBKR Joint Securities",
                            "referenceCashAccount": "cash-missing-from-list",
                        }
                    ]
                },
                "pp_list_cash_accounts": {"cashAccounts": []},
                "pp_get_cash_account": {
                    "uuid": "cash-missing-from-list",
                    "name": "IBKR Joint Cash USD",
                    "balanceReportingCurrency": "12345.67",
                },
                "pp_list_holdings": {"holdings": []},
            }
        )
        provider = PPMcpLedgerProvider(tool_caller=caller)
        holdings = await provider.get_account_holdings("IBKR Joint Securities")
        assert holdings.cash_balance_usd == Decimal("12345.67")
        assert any(name == "pp_get_cash_account" for name, _ in caller.calls)

    @pytest.mark.asyncio
    async def test_live_pp_mcp_v089_multiblock_nested_money_and_instrument_lookup(self) -> None:
        """Regression test matching real Portfolio Performance v0.89+ MCP payload structure."""
        from types import SimpleNamespace

        holdings_json = (
            '{"date":"2026-12-27","reportingCurrency":"USD",'
            '"totalAssets":{"value":55000.0,"currency":"USD"},"items":['
            '{"type":"instrument","uuid":"inst-googl","name":"Alphabet Inc.","shares":50,'
            '"price":{"value":200.0,"currency":"USD","date":"2026-12-26"},'
            '"valuation":{"value":10000.0,"currency":"USD"},"weight":0.1818},'
            '{"type":"cash-account","uuid":"cash-ibkr","name":"IBKR_USD",'
            '"valuation":{"value":15000.5,"currency":"USD"},"weight":0.2727}'
            "]}"
        )
        trades_json = (
            '{"reportingCurrency":"USD","items":['
            '{"status":"open","direction":"long",'
            '"instrument":{"uuid":"inst-googl","name":"Alphabet Inc.","currencyCode":"USD"},'
            '"investmentAccount":{"uuid":"inv-ibkr","name":"IBKR"},'
            '"start":"2026-11-15T10:30:00","end":null,"shares":50,'
            '"entryValue":{"value":9500.0,"currency":"USD"}}]}'
        )

        def _mcp_result(primary_json: str, trailing_note: str) -> Any:
            return SimpleNamespace(
                isError=False,
                structuredContent=None,
                content=[
                    SimpleNamespace(text=primary_json),
                    SimpleNamespace(text=trailing_note),
                ],
            )

        responses: dict[str, Any] = {
            "pp_list_files": {"items": [{"id": "file-1", "alias": "main"}]},
            "pp_list_investment_accounts": {
                "items": [
                    {"uuid": "inv-ibkr", "name": "IBKR", "referenceCashAccount": "cash-ibkr"}
                ]
            },
            "pp_list_cash_accounts": {
                "items": [{"uuid": "cash-ibkr", "name": "IBKR_USD", "currencyCode": "USD"}]
            },
            "pp_list_instruments": {
                "items": [
                    {
                        "uuid": "inst-googl",
                        "name": "Alphabet Inc.",
                        "currencyCode": "USD",
                        "tickerSymbol": "GOOGL",
                    }
                ]
            },
            "pp_list_holdings": _mcp_result(
                holdings_json, "Note: rates and weights are fractions."
            ),
            "pp_list_trades": _mcp_result(
                trades_json, "Note: trades are recomputed on each call."
            ),
        }
        provider = PPMcpLedgerProvider(tool_caller=FakePPMcpToolCaller(responses=responses))

        holdings = await provider.get_account_holdings("IBKR")
        assert holdings.cash_balance_usd == Decimal("15000.50")
        assert holdings.holdings_value_usd == Decimal("10000.00")
        assert holdings.account_nav_usd == Decimal("25000.50")
        assert len(holdings.holdings) == 1
        assert holdings.holdings[0].ticker == "GOOGL"
        assert holdings.holdings[0].price_usd == Decimal("200.0")
        assert holdings.holdings[0].weight_pct == Decimal("18.1800")

        trades = await provider.list_matched_trades("IBKR")
        assert len(trades) == 1
        assert trades[0].ticker == "GOOGL"
        assert trades[0].gross_amount_usd == Decimal("9500.0")
        assert trades[0].tx_type == "BUY"


class TestPPXmlLedgerProvider:
    @pytest.mark.asyncio
    async def test_id_format_scaling_notes_and_readonly_guarantee(
        self, sample_xml_id_path: Path
    ) -> None:
        assert int(SHARE_SCALE) == 100_000_000
        assert int(CENTS_SCALE) == 100

        before_bytes = sample_xml_id_path.read_bytes()
        provider = PPXmlLedgerProvider(xml_path=sample_xml_id_path)
        assert provider.supports_raw_notes is True

        accounts = await provider.list_accounts()
        assert len(accounts) == 1
        assert accounts[0].name == "IBKR Joint Securities"
        assert accounts[0].reference_cash_account_id == "cash-ibkr-1"

        holdings = await provider.get_account_holdings("IBKR Joint Securities")
        # 30000.00 deposit - 5001.00 buy = 24999.00 cash
        assert holdings.cash_balance_usd == Decimal("24999.00")
        assert len(holdings.holdings) == 1
        nvda = holdings.holdings[0]
        assert nvda.ticker == "NVDA"
        # 4000000000 + 1000000000 = 5000000000 / 10^8 = 50 shares
        assert nvda.shares == Decimal("50")
        # price v=12500000000 / 10^8 = 125
        assert nvda.price_usd == Decimal("125")
        assert nvda.market_value_usd == Decimal("6250.00")

        trades = await provider.list_matched_trades("IBKR Joint Securities")
        assert len(trades) == 2
        assert trades[0].commission_usd == Decimal("1.00")

        notes = await provider.list_raw_transaction_notes("IBKR Joint Securities")
        assert len(notes) == 2
        note_texts = [n.note for n in notes]
        assert any("#ARB-26W11-NVDA-01" in txt for txt in note_texts)
        assert any("#CONSENSUS" in txt for txt in note_texts)

        # Strictly read-only: source file bytes untouched
        assert sample_xml_id_path.read_bytes() == before_bytes

    @pytest.mark.asyncio
    async def test_xpath_reference_resolution(self, sample_xml_xpath_path: Path) -> None:
        provider = PPXmlLedgerProvider(xml_path=sample_xml_xpath_path)
        holdings = await provider.get_account_holdings("Schwab Core")
        assert holdings.cash_balance_usd == Decimal("20000.00")
        assert len(holdings.holdings) == 1
        aapl = holdings.holdings[0]
        assert aapl.ticker == "AAPL"
        assert aapl.shares == Decimal("20")
        assert aapl.price_usd == Decimal("200")

        notes = await provider.list_raw_transaction_notes("Schwab Core")
        assert len(notes) == 1
        assert "#CONSENSUS" in notes[0].note


class TestOpenBBMarketProvider:
    def test_250_bar_vs_30_bar_vs_0_bar_and_social_noise_filter(
        self, tmp_audit_store: AuditStore
    ) -> None:
        now_utc = datetime(2026, 3, 20, 15, 0, tzinfo=UTC)
        bars_250 = make_ohlcv_bars(count=250, end_date=date(2026, 3, 20))
        bars_30 = make_ohlcv_bars(count=30, end_date=date(2026, 3, 20))

        sdk = FakeOpenBBSdkAdapter(
            bars_by_ticker={
                "NVDA": bars_250,
                "NEWIPO": bars_30,
                "DEAD": [],
            },
            news={
                "NVDA": [
                    {
                        "title": "NVDA announces GPU architecture",
                        "source": "Bloomberg",
                        "url": "https://www.bloomberg.com/nvda-gpu",
                        "published_at_utc": "2026-03-20T12:00:00Z",
                    },
                    {
                        "title": "NVDA announces GPU architecture",
                        "source": "Bloomberg",
                        "url": "https://www.bloomberg.com/nvda-gpu/",
                        "published_at_utc": "2026-03-20T12:00:00Z",
                    },
                    {
                        "title": "YOLO NVDA calls on r/wallstreetbets",
                        "source": "Reddit",
                        "url": "https://www.reddit.com/r/wallstreetbets/nvda",
                        "published_at_utc": "2026-03-20T13:00:00Z",
                    },
                    {
                        "title": "StockTwits trend alert",
                        "source": "StockTwits",
                        "url": "https://stocktwits.com/symbol/NVDA",
                        "published_at_utc": "2026-03-20T13:30:00Z",
                    },
                ]
            },
        )
        provider = OpenBBMarketProvider(sdk_adapter=sdk)

        mkt_250 = provider.fetch_market_snapshot("NVDA", as_of_utc=now_utc)
        assert mkt_250.ohlcv_bars_count == 250
        assert isinstance(mkt_250.last_price, Decimal)
        assert mkt_250.ma20 is not None
        assert mkt_250.ma50 is not None
        assert mkt_250.ma200 is not None
        assert mkt_250.rsi_14 is not None

        mkt_30 = provider.fetch_market_snapshot("NEWIPO", as_of_utc=now_utc)
        assert mkt_30.ohlcv_bars_count == 30
        assert mkt_30.ma20 is not None
        assert mkt_30.ma50 is None
        assert mkt_30.ma200 is None

        with pytest.raises(MarketDataUnavailableError):
            provider.fetch_market_snapshot("DEAD", as_of_utc=now_utc)

        news = provider.fetch_news("NVDA", limit=10)
        assert len(news) == 1
        assert news[0].evidence_id == "N1"
        assert news[0].source == "Bloomberg"

        # Sector cache 30-day TTL: second call hits cache without touching SDK profile
        cache_now = datetime.now(UTC)
        sdk.profile_calls.clear()
        entry1 = provider.resolve_sector_cached("NVDA", tmp_audit_store, now_utc=cache_now)
        assert entry1.sector == "Technology"
        assert sdk.profile_calls == ["NVDA"]

        entry2 = provider.resolve_sector_cached("NVDA", tmp_audit_store, now_utc=cache_now)
        assert entry2.sector == "Technology"
        assert sdk.profile_calls == ["NVDA"]

        # Expired entry (>30 days) returns None from AuditStore
        stale_entry = SectorCacheEntry(
            ticker="OLD",
            sector="Energy",
            industry="Oil",
            security_type="EQUITY",
            updated_at_utc=cache_now - timedelta(days=31),
        )
        tmp_audit_store.upsert_sector_cache(stale_entry)
        assert tmp_audit_store.get_sector_cache("OLD", max_age_days=30, now_utc=cache_now) is None
