"""Shared offline fixtures and fake adapters for folio-arbiter unit tests."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from arbitration.audit.store import AuditStore
from arbitration.config import (
    AccountConstraintProfile,
    AppSettings,
    CommissionConfig,
    RulesConfig,
    RuntimeConfig,
    load_accounts_config,
    load_rules_config,
)
from arbitration.contracts.evidence import (
    AccountPositionSnapshot,
    EvidenceBundle,
    FundamentalSnapshot,
    MarketSnapshot,
    NewsEvidenceItem,
)
from arbitration.contracts.request import ArbitrationRequest
from arbitration.contracts.sizing import compute_account_sizing_bounds
from arbitration.contracts.verdict import DebateTurn, InvalidationCondition, JudgeVerdict

REPO_ROOT = Path(__file__).resolve().parent.parent


def make_ohlcv_bars(
    *,
    count: int = 250,
    end_date: date = date(2026, 3, 20),
    base_price: Decimal = Decimal("100.00"),
    daily_step: Decimal = Decimal("0.10"),
    volume: Decimal = Decimal("1000000"),
    last_price_override: Decimal | None = None,
) -> list[dict[str, Any]]:
    """Generate deterministic daily OHLCV bars for offline OpenBB tests."""
    if count <= 0:
        return []

    bars: list[dict[str, Any]] = []
    cur_date = end_date - timedelta(days=int(count * 1.5))
    trading_dates: list[date] = []
    while len(trading_dates) < count:
        if cur_date.weekday() < 5:
            trading_dates.append(cur_date)
        cur_date += timedelta(days=1)

    # Shift so the final bar lands on or right before end_date
    shift_days = (end_date - trading_dates[-1]).days
    trading_dates = [d + timedelta(days=shift_days) for d in trading_dates]

    for idx, dt in enumerate(trading_dates):
        # Gentle oscillation around trend so Wilder RSI has both gains and losses
        wiggle = Decimal("0.20") if idx % 2 == 0 else Decimal("-0.10")
        close = base_price + (Decimal(idx) * daily_step) + wiggle
        if idx == count - 1 and last_price_override is not None:
            close = last_price_override
        close = max(Decimal("1.00"), close).quantize(Decimal("0.01"))
        high = (close * Decimal("1.01")).quantize(Decimal("0.01"))
        low = (close * Decimal("0.99")).quantize(Decimal("0.01"))
        bars.append(
            {
                "date": dt.isoformat(),
                "open": close,
                "high": high,
                "low": low,
                "close": close,
                "volume": volume,
            }
        )
    return bars


class FakeOpenBBSdkAdapter:
    """Offline deterministic fake implementing MarketSdkAdapter."""

    def __init__(
        self,
        *,
        bars_by_ticker: dict[str, list[dict[str, Any]]] | None = None,
        profiles: dict[str, dict[str, Any] | None] | None = None,
        etf_infos: dict[str, dict[str, Any] | None] | None = None,
        fundamentals: dict[str, dict[str, Any] | None] | None = None,
        earnings_dates: dict[str, date | None] | None = None,
        news: dict[str, list[dict[str, Any]]] | None = None,
        raise_on_prices: Exception | None = None,
    ) -> None:
        self.bars_by_ticker = bars_by_ticker or {}
        self.profiles = profiles or {}
        self.etf_infos = etf_infos or {}
        self.fundamentals = fundamentals or {}
        self.earnings_dates = earnings_dates or {}
        self.news = news or {}
        self.raise_on_prices = raise_on_prices
        self.profile_calls: list[str] = []

    def get_historical_prices(
        self, ticker: str, start_date: date, end_date: date
    ) -> list[dict[str, Any]]:
        if self.raise_on_prices is not None:
            raise self.raise_on_prices
        sym = ticker.upper()
        if sym in self.bars_by_ticker:
            return list(self.bars_by_ticker[sym])
        return make_ohlcv_bars(count=250, end_date=end_date)

    def get_profile(self, ticker: str) -> dict[str, Any] | None:
        sym = ticker.upper()
        self.profile_calls.append(sym)
        if sym in self.profiles:
            return self.profiles[sym]
        return {
            "name": f"{sym} Corp",
            "sector": "Technology",
            "industry": "Semiconductors",
            "issue_type": "EQUITY",
        }

    def get_etf_info(self, ticker: str) -> dict[str, Any] | None:
        return self.etf_infos.get(ticker.upper())

    def get_fundamentals(self, ticker: str) -> dict[str, Any] | None:
        sym = ticker.upper()
        if sym in self.fundamentals:
            return self.fundamentals[sym]
        return {
            "ttm_net_income_usd": Decimal("1000000000"),
            "ttm_diluted_eps": Decimal("3.50"),
            "pe_ttm": Decimal("28.5"),
            "revenue_yoy_pct": Decimal("18.2"),
            "data_sources": ["fake-openbb:metrics"],
        }

    def get_next_earnings_date(self, ticker: str, as_of_date: date) -> date | None:
        sym = ticker.upper()
        if sym in self.earnings_dates:
            return self.earnings_dates[sym]
        return as_of_date + timedelta(days=30)

    def get_news(self, ticker: str, limit: int = 30) -> list[dict[str, Any]]:
        sym = ticker.upper()
        if sym in self.news:
            return list(self.news[sym])
        return [
            {
                "title": f"{sym} expands data center roadmap",
                "source": "Reuters",
                "url": f"https://www.reuters.com/markets/{sym.lower()}-roadmap",
                "published_at_utc": "2026-03-19T14:00:00Z",
                "summary": f"{sym} announced capacity expansion for Q3.",
            },
            {
                "title": f"Why r/wallstreetbets loves {sym} calls",
                "source": "Reddit",
                "url": f"https://www.reddit.com/r/wallstreetbets/{sym.lower()}",
                "published_at_utc": "2026-03-19T15:00:00Z",
                "summary": "Social chatter.",
            },
        ]


class FakePPMcpToolCaller:
    """Offline PP MCP tool caller recording all invocations and serving read-only payloads."""

    def __init__(
        self,
        responses: dict[str, Any] | None = None,
        *,
        warnings_in_holdings: list[str] | None = None,
    ) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.responses: dict[str, Any] = responses or self._default_responses(
            warnings_in_holdings or []
        )

    @staticmethod
    def _default_responses(warnings: list[str]) -> dict[str, Any]:
        return {
            "pp_list_files": {"files": [{"file": "main.portfolio", "alias": "main"}]},
            "pp_list_investment_accounts": {
                "investmentAccounts": [
                    {
                        "uuid": "inv-ibkr-1",
                        "name": "IBKR Joint Securities",
                        "currencyCode": "USD",
                        "referenceCashAccount": "cash-ibkr-1",
                    },
                    {
                        "uuid": "inv-schwab-1",
                        "name": "Schwab Core",
                        "currencyCode": "USD",
                        "referenceCashAccount": {"uuid": "cash-schwab-1", "name": "Schwab Cash"},
                    },
                ]
            },
            "pp_list_cash_accounts": {
                "cashAccounts": [
                    {
                        "uuid": "cash-ibkr-1",
                        "name": "IBKR Joint Cash USD",
                        "currencyCode": "USD",
                        "balance": "89000.00",
                    },
                    {
                        "uuid": "cash-schwab-1",
                        "name": "Schwab Cash",
                        "currencyCode": "USD",
                        "balance": "15000.00",
                    },
                ]
            },
            "pp_get_cash_account": {
                "uuid": "cash-ibkr-1",
                "name": "IBKR Joint Cash USD",
                "balance": "89000.00",
            },
            "pp_list_holdings": {
                "warnings": warnings,
                "holdings": [
                    {
                        "investmentAccountUuid": "inv-ibkr-1",
                        "ticker": "AAPL",
                        "name": "Apple Inc.",
                        "shares": "30",
                        "price": "200.00",
                        "marketValue": "6000.00",
                        "weight": "0.0723",
                        "return": "0.1450",
                        "sector": "Technology",
                    },
                    {
                        "investmentAccountUuid": "inv-ibkr-1",
                        "ticker": "NVDA",
                        "name": "NVIDIA Corp",
                        "shares": "40",
                        "price": "125.00",
                        "marketValue": "5000.00",
                        "weight": "0.0602",
                        "return": "0.2200",
                        "sector": "Technology",
                    },
                ],
            },
            "pp_list_trades": {
                "trades": [
                    {
                        "uuid": "trade-1",
                        "investmentAccountUuid": "inv-ibkr-1",
                        "accountName": "IBKR Joint Securities",
                        "ticker": "AAPL",
                        "type": "BUY",
                        "date": "2026-03-10T14:30:00Z",
                        "shares": "10",
                        "price": "200.00",
                        "grossAmount": "2000.00",
                        "fees": "1.00",
                        "netAmount": "-2001.00",
                        "note": "#ARB-26W11-AAPL-01",
                    }
                ]
            },
            "pp_get_investment_account": {"uuid": "inv-ibkr-1", "name": "IBKR Joint Securities"},
            "pp_get_instrument": {"ticker": "NVDA", "name": "NVIDIA Corp"},
            "pp_get_instrument_performance": {"ticker": "NVDA", "return": "0.22"},
            "pp_get_overall_performance": {"ttwror": "0.18"},
            "pp_list_instruments": {"instruments": [{"ticker": "NVDA"}]},
            "pp_list_instrument_attribute_types": {"attributeTypes": []},
            "pp_list_instrument_performance": {"performances": []},
            "pp_list_instrument_trades": {"trades": []},
        }

    def __call__(self, tool_name: str, args: dict[str, Any]) -> Any:
        self.calls.append((tool_name, dict(args)))
        payload = self.responses.get(tool_name, {})
        if callable(payload):
            return payload(args)
        return payload


@dataclass
class RecordedLLMCall:
    model_id: str
    messages: list[dict[str, str]]
    response_model: type[Any]
    temperature: float


class FakeStructuredLLMClient:
    """Offline StructuredLLMClient recording all calls and simulating responses/errors."""

    def __init__(
        self,
        *,
        verdict_by_model: dict[str, JudgeVerdict | Exception] | None = None,
        debate_error_at: tuple[str, int] | None = None,  # (stance "BULL"/"BEAR", round_index)
        turn_overrides: dict[tuple[str, int], DebateTurn | Exception] | None = None,
        cost_per_call: Decimal = Decimal("0.0125"),
    ) -> None:
        self.verdict_by_model = verdict_by_model or {}
        self.debate_error_at = debate_error_at
        self.turn_overrides = turn_overrides or {}
        self.cost_per_call = cost_per_call
        self.calls: list[RecordedLLMCall] = []

    async def call_structured(
        self,
        model_id: str,
        messages: list[dict[str, str]],
        response_model: type[Any],
        temperature: float = 0.15,
        timeout: float = 45.0,
        max_retries: int = 2,
    ) -> tuple[Any, str, Decimal]:
        self.calls.append(
            RecordedLLMCall(
                model_id=model_id,
                messages=messages,
                response_model=response_model,
                temperature=temperature,
            )
        )
        if response_model is DebateTurn:
            user_text = messages[-1].get("content", "")
            first_line = user_text.splitlines()[0] if user_text else ""
            stance = "BULL" if "BULL" in first_line else "BEAR"
            round_index = 1 if "ROUND 1" in first_line else 0
            override = self.turn_overrides.get((stance, round_index))
            if isinstance(override, Exception):
                raise override
            if self.debate_error_at == (stance, round_index):
                raise TimeoutError(f"Simulated timeout for {stance} round {round_index}")
            if override is not None:
                return override, override.model_dump_json(), self.cost_per_call

            turn = DebateTurn(
                stance=stance,  # type: ignore[arg-type]
                round_index=round_index,
                core_thesis=f"{stance} round {round_index} thesis grounded in [MKT] and [FUND].",
                key_points=[
                    f"{stance} point citing [MKT]",
                    f"{stance} point citing [FUND]",
                ],
                worst_case_scenario=f"{stance} downside scenario citing [ACCT]",
                rebuttal_points=[f"{stance} rebuttal of OPPOSING_CASE [N1]"]
                if round_index == 1
                else [],
                cited_evidence_ids=["MKT", "FUND", "ACCT", "N1"],
            )
            return turn, turn.model_dump_json(), self.cost_per_call

        if response_model is JudgeVerdict:
            configured = self.verdict_by_model.get(model_id)
            if isinstance(configured, Exception):
                raise configured
            if configured is not None:
                return configured, configured.model_dump_json(), self.cost_per_call
            default_v = make_judge_verdict()
            return default_v, default_v.model_dump_json(), self.cost_per_call

        raise TypeError(f"Unsupported response_model: {response_model!r}")


def make_judge_verdict(
    *,
    verdict: str = "APPROVE",
    confidence: float = 0.85,
    risk_veto: bool = False,
    risk_veto_reason: str | None = None,
    recommended_position_cap_pct: Decimal = Decimal("10.0"),
    core_thesis: str = "Evidence-backed thesis citing [MKT] and [FUND].",
) -> JudgeVerdict:
    return JudgeVerdict(
        verdict=verdict,  # type: ignore[arg-type]
        confidence=confidence,
        risk_veto=risk_veto,
        risk_veto_reason=risk_veto_reason,
        recommended_position_cap_pct=recommended_position_cap_pct,
        core_thesis=core_thesis,
        top_3_fatal_risks=[
            "Valuation compression risk [FUND]",
            "Sector concentration cap [ACCT]",
            "Near-term supply chain disruption [N1]",
        ],
        invalidation_conditions=[
            InvalidationCondition(
                metric="PRICE_BELOW",
                threshold="110.00 USD",
                rationale="Break below 50-day support",
            )
        ],
        cited_evidence_ids=["MKT", "FUND", "ACCT", "N1"],
    )


SAMPLE_PP_XML_ID = b"""<?xml version="1.0" encoding="UTF-8"?>
<client id="1">
  <version>63</version>
  <baseCurrency>USD</baseCurrency>
  <securities id="2">
    <security id="3">
      <uuid>sec-nvda-1</uuid>
      <name>NVIDIA Corp</name>
      <currencyCode>USD</currencyCode>
      <isin>US67066G1040</isin>
      <tickerSymbol>NVDA</tickerSymbol>
      <prices id="4">
        <price t="2026-03-19" v="12500000000"/>
      </prices>
    </security>
  </securities>
  <accounts id="5">
    <account id="6">
      <uuid>cash-ibkr-1</uuid>
      <name>IBKR Joint Cash USD</name>
      <currencyCode>USD</currencyCode>
      <transactions id="7">
        <account-transaction id="8">
          <uuid>atx-dep-1</uuid>
          <date>2026-03-01T00:00</date>
          <currencyCode>USD</currencyCode>
          <amount>3000000</amount>
          <type>DEPOSIT</type>
        </account-transaction>
        <account-transaction id="9">
          <uuid>atx-buy-1</uuid>
          <date>2026-03-10T14:30</date>
          <currencyCode>USD</currencyCode>
          <amount>500100</amount>
          <type>BUY</type>
        </account-transaction>
      </transactions>
    </account>
  </accounts>
  <portfolios id="10">
    <portfolio id="11">
      <uuid>port-ibkr-1</uuid>
      <name>IBKR Joint Securities</name>
      <referenceAccount reference="6"/>
      <transactions id="12">
        <portfolio-transaction id="13">
          <uuid>ptx-buy-1</uuid>
          <date>2026-03-10T14:30</date>
          <currencyCode>USD</currencyCode>
          <amount>500100</amount>
          <shares>4000000000</shares>
          <security reference="3"/>
          <type>BUY</type>
          <note>Executed via limit #ARB-26W11-NVDA-01</note>
          <units id="14">
            <unit type="FEE">
              <amount currency="USD" amount="100"/>
            </unit>
          </units>
        </portfolio-transaction>
        <portfolio-transaction id="15">
          <uuid>ptx-buy-2</uuid>
          <date>2026-03-15T15:00</date>
          <currencyCode>USD</currencyCode>
          <amount>125000</amount>
          <shares>1000000000</shares>
          <security reference="3"/>
          <type>BUY</type>
          <note>Manual thesis #CONSENSUS</note>
        </portfolio-transaction>
      </transactions>
    </portfolio>
  </portfolios>
</client>
"""

SAMPLE_PP_XML_XPATH = b"""<?xml version="1.0" encoding="UTF-8"?>
<client>
  <version>63</version>
  <baseCurrency>USD</baseCurrency>
  <securities>
    <security>
      <uuid>sec-aapl-1</uuid>
      <name>Apple Inc.</name>
      <currencyCode>USD</currencyCode>
      <isin>US0378331005</isin>
      <tickerSymbol>AAPL</tickerSymbol>
      <prices>
        <price t="2026-03-19" v="20000000000"/>
      </prices>
    </security>
  </securities>
  <accounts>
    <account>
      <uuid>cash-schwab-1</uuid>
      <name>Schwab Cash</name>
      <currencyCode>USD</currencyCode>
      <transactions>
        <account-transaction>
          <uuid>atx-schwab-dep</uuid>
          <date>2026-03-02T00:00</date>
          <currencyCode>USD</currencyCode>
          <amount>2000000</amount>
          <type>DEPOSIT</type>
        </account-transaction>
      </transactions>
    </account>
  </accounts>
  <portfolios>
    <portfolio>
      <uuid>port-schwab-1</uuid>
      <name>Schwab Core</name>
      <referenceAccount reference="../../../accounts/account[1]"/>
      <transactions>
        <portfolio-transaction>
          <uuid>ptx-schwab-buy</uuid>
          <date>2026-03-12T15:00</date>
          <currencyCode>USD</currencyCode>
          <amount>400000</amount>
          <shares>2000000000</shares>
          <security reference="../../../../../securities/security[1]"/>
          <type>BUY</type>
          <note>#CONSENSUS long-term hold</note>
        </portfolio-transaction>
      </transactions>
    </portfolio>
  </portfolios>
</client>
"""


def make_evidence_bundle(
    *,
    mode: str = "ARBITRATION",
    account_id: str = "IBKR-Joint-USD",
    ticker: str = "NVDA",
    action: str = "BUY",
    horizon: str = "CORE",
    proposed_notional_usd: Decimal | None = None,
    proposed_shares: Decimal | None = None,
    last_price: Decimal = Decimal("125.00"),
    ohlcv_bars_count: int = 250,
    return_20d_pct: Decimal | None = Decimal("5.0"),
    pct_above_ma20: Decimal | None = Decimal("2.5"),
    rsi_14: Decimal | None = Decimal("58.0"),
    ma20: Decimal | None = Decimal("121.95"),
    ma50: Decimal | None = Decimal("118.00"),
    security_type: str = "EQUITY",
    sector: str | None = "Technology",
    is_leveraged_or_inverse_etf: bool = False,
    etf_leverage_factor: Decimal | None = None,
    ttm_net_income_usd: Decimal | None = Decimal("1000000000"),
    ttm_diluted_eps: Decimal | None = Decimal("3.50"),
    next_earnings_date: date | None = date(2026, 5, 20),
    trading_days_to_earnings: int | None = 30,
    account_nav_usd: Decimal = Decimal("100000.00"),
    available_cash_usd: Decimal = Decimal("25000.00"),
    current_shares: Decimal = Decimal("0"),
    current_market_value_usd: Decimal = Decimal("0.00"),
    current_sector_value_usd: Decimal = Decimal("0.00"),
    profile: AccountConstraintProfile | None = None,
    rules: RulesConfig | None = None,
    frozen_at_utc: datetime | None = None,
    warnings: list[str] | None = None,
) -> EvidenceBundle:
    """Build a valid, SHA-256 committed EvidenceBundle for unit tests."""
    frozen_at = frozen_at_utc or datetime(2026, 3, 20, 15, 0, tzinfo=UTC)
    cfg_rules = rules or RulesConfig()
    cfg_profile = profile or AccountConstraintProfile(
        account_id=account_id,
        pp_account_name="IBKR Joint Securities",
        pp_cash_account_name="IBKR Joint Cash USD",
        allow_fractional=False,
        allow_margin=False,
        allow_short=False,
        allow_market_order=False,
        commission=CommissionConfig(
            type="per_share_with_min",
            per_share_usd=Decimal("0.005"),
            min_usd=Decimal("1.00"),
            max_pct_of_notional=Decimal("0.01"),
        ),
        max_single_position_pct=Decimal("15.0"),
        max_sector_pct=Decimal("35.0"),
        min_order_notional_usd=Decimal("500.0"),
    )

    request = ArbitrationRequest(
        mode=mode,  # type: ignore[arg-type]
        account_id=account_id,
        ticker=ticker,
        action=action,  # type: ignore[arg-type]
        horizon=horizon,  # type: ignore[arg-type]
        proposed_notional_usd=proposed_notional_usd,
        proposed_shares=proposed_shares,
    )

    market = MarketSnapshot(
        as_of_utc=frozen_at,
        last_price=last_price,
        prev_close=last_price - Decimal("1.00") if last_price > 1 else last_price,
        ohlcv_bars_count=ohlcv_bars_count,
        return_5d_pct=Decimal("1.5"),
        return_20d_pct=return_20d_pct,
        ma20=ma20,
        ma50=ma50,
        ma200=Decimal("110.00") if ohlcv_bars_count >= 200 else None,
        pct_above_ma20=pct_above_ma20,
        rsi_14=rsi_14,
        high_52w=Decimal("140.00"),
        low_52w=Decimal("85.00"),
        avg_daily_dollar_vol_20d=Decimal("500000000.00"),
    )

    fundamentals = FundamentalSnapshot(
        security_type=security_type,  # type: ignore[arg-type]
        sector=sector,
        industry="Semiconductors" if security_type == "EQUITY" else None,
        is_leveraged_or_inverse_etf=is_leveraged_or_inverse_etf,
        etf_leverage_factor=etf_leverage_factor,
        ttm_net_income_usd=ttm_net_income_usd,
        ttm_diluted_eps=ttm_diluted_eps,
        pe_ttm=Decimal("28.5") if security_type == "EQUITY" else None,
        revenue_yoy_pct=Decimal("18.2") if security_type == "EQUITY" else None,
        next_earnings_date=next_earnings_date,
        trading_days_to_earnings=trading_days_to_earnings,
        data_sources=["fake-openbb"],
    )

    sizing = compute_account_sizing_bounds(
        mode=mode,
        action=action,
        last_price=last_price,
        account_nav_usd=account_nav_usd,
        available_cash_usd=available_cash_usd,
        current_shares=current_shares,
        current_market_value_usd=current_market_value_usd,
        current_sector_value_usd=current_sector_value_usd,
        profile=cfg_profile,
        rules=cfg_rules,
        proposed_notional_usd=proposed_notional_usd,
        proposed_shares=proposed_shares,
    )

    cur_pos_pct = (
        (current_market_value_usd / account_nav_usd * Decimal("100")).quantize(Decimal("0.0001"))
        if account_nav_usd > 0
        else Decimal("0")
    )
    cur_sec_pct = (
        (current_sector_value_usd / account_nav_usd * Decimal("100")).quantize(Decimal("0.0001"))
        if account_nav_usd > 0
        else Decimal("0")
    )

    account = AccountPositionSnapshot(
        account_id=account_id,
        broker_profile_id=cfg_profile.account_id,
        account_nav_usd=account_nav_usd,
        available_cash_usd=available_cash_usd,
        current_shares=current_shares,
        current_market_value_usd=current_market_value_usd,
        current_position_pct=cur_pos_pct,
        current_sector_value_usd=current_sector_value_usd,
        current_sector_pct=cur_sec_pct,
        allow_fractional=cfg_profile.allow_fractional,
        allow_market_order=cfg_profile.allow_market_order,
        estimated_commission_usd=sizing.estimated_commission_usd,
        effective_max_position_pct=sizing.effective_max_position_pct,
        effective_max_order_usd=sizing.effective_max_order_usd,
    )

    news_items = [
        NewsEvidenceItem(
            evidence_id="N1",
            published_at_utc=frozen_at - timedelta(hours=3),
            source="Reuters",
            title=f"{ticker} announces quarterly capacity expansion",
            summary=f"{ticker} reported steady institutional demand.",
            url=f"https://www.reuters.com/{ticker.lower()}",
        )
    ]
    warn_list = list(warnings or [])
    sha = EvidenceBundle.compute_sha256(
        bundle_version="1.0",
        frozen_at_utc=frozen_at,
        request=request,
        market=market,
        fundamentals=fundamentals,
        account=account,
        news_items=news_items,
        warnings=warn_list,
    )
    return EvidenceBundle(
        bundle_version="1.0",
        frozen_at_utc=frozen_at,
        request=request,
        market=market,
        fundamentals=fundamentals,
        account=account,
        news_items=news_items,
        warnings=warn_list,
        bundle_sha256=sha,
    )


def make_run_record_dict(
    *,
    run_id: str,
    mode: str = "ARBITRATION",
    validity_status: str = "OFFICIAL",
    account_id: str = "IBKR-Joint-USD",
    ticker: str = "NVDA",
    action: str = "BUY",
    horizon: str = "CORE",
    final_verdict: str = "APPROVED",
    created_at_utc: datetime | None = None,
    superseded_by_run_id: str | None = None,
    prior_7d_self_audit_count: int = 0,
    prior_7d_self_audit_meta_json: list[str] | str = "[]",
    gate_passed: bool = True,
    gate_reasons: list[str] | None = None,
    final_position_cap_pct: Decimal = Decimal("7.5"),
    final_max_order_usd: Decimal = Decimal("7500.00"),
    final_max_shares: Decimal = Decimal("60"),
) -> dict[str, Any]:
    created = created_at_utc or datetime(2026, 3, 20, 15, 0, tzinfo=UTC)
    return {
        "run_id": run_id,
        "arb_tag": None,
        "mode": mode,
        "validity_status": validity_status,
        "superseded_by_run_id": superseded_by_run_id,
        "account_id": account_id,
        "ticker": ticker,
        "action": action,
        "horizon": horizon,
        "proposed_notional_usd": None,
        "proposed_shares": None,
        "prior_7d_self_audit_count": prior_7d_self_audit_count,
        "prior_7d_self_audit_meta_json": (
            json.dumps(prior_7d_self_audit_meta_json)
            if isinstance(prior_7d_self_audit_meta_json, list)
            else prior_7d_self_audit_meta_json
        ),
        "evidence_sha256": "a" * 64,
        "evidence_bundle_json": "{}",
        "gate_passed": gate_passed,
        "gate_reasons_json": json.dumps(gate_reasons or []),
        "code_veto_triggered": False,
        "code_veto_reasons_json": "[]",
        "model_a_id": "gemini/gemini-2.5-pro",
        "model_b_id": "deepseek/deepseek-chat",
        "bull_model_id": "gemini/gemini-2.5-pro",
        "bear_model_id": "deepseek/deepseek-chat",
        "debate_dossier_json": None,
        "model_a_raw_response": None,
        "model_b_raw_response": None,
        "model_a_verdict_json": None,
        "model_b_verdict_json": None,
        "final_verdict": final_verdict,
        "final_position_cap_pct": final_position_cap_pct,
        "final_max_order_usd": final_max_order_usd,
        "final_max_shares": final_max_shares,
        "total_cost_usd": Decimal("0.05"),
        "created_at_utc": created.isoformat(),
    }


@pytest.fixture
def sample_rules() -> RulesConfig:
    return load_rules_config(REPO_ROOT / "config" / "rules.yaml")


@pytest.fixture
def sample_accounts() -> dict[str, AccountConstraintProfile]:
    return load_accounts_config(REPO_ROOT / "config" / "accounts_constraints.yaml")


@pytest.fixture
def ibkr_profile(sample_accounts: dict[str, AccountConstraintProfile]) -> AccountConstraintProfile:
    return sample_accounts["IBKR-Joint-USD"]


@pytest.fixture
def schwab_profile(sample_accounts: dict[str, AccountConstraintProfile]) -> AccountConstraintProfile:
    return sample_accounts["Schwab-Personal-USD"]


@pytest.fixture
def sample_runtime_config(
    tmp_path: Path,
    sample_rules: RulesConfig,
    sample_accounts: dict[str, AccountConstraintProfile],
) -> RuntimeConfig:
    settings = AppSettings(
        _env_file=None,
        model_a="gemini/gemini-2.5-pro",
        model_b="deepseek/deepseek-chat",
        db_path=str(tmp_path / "arbiter.db"),
        cards_dir=str(tmp_path / "cards"),
        rules_path=str(REPO_ROOT / "config" / "rules.yaml"),
        accounts_path=str(REPO_ROOT / "config" / "accounts_constraints.yaml"),
    )
    return RuntimeConfig(settings=settings, rules=sample_rules, accounts=sample_accounts)


@pytest.fixture
def tmp_audit_store(tmp_path: Path) -> AuditStore:
    store = AuditStore(tmp_path / "arbiter.db")
    yield store
    store.close()


@pytest.fixture
def memory_audit_store() -> AuditStore:
    store = AuditStore(":memory:")
    yield store
    store.close()


@pytest.fixture
def fake_openbb_sdk() -> FakeOpenBBSdkAdapter:
    return FakeOpenBBSdkAdapter()


@pytest.fixture
def fake_pp_mcp_caller() -> FakePPMcpToolCaller:
    return FakePPMcpToolCaller()


@pytest.fixture
def sample_xml_id_path(tmp_path: Path) -> Path:
    path = tmp_path / "sample_id.xml"
    path.write_bytes(SAMPLE_PP_XML_ID)
    return path


@pytest.fixture
def sample_xml_xpath_path(tmp_path: Path) -> Path:
    path = tmp_path / "sample_xpath.portfolio.xml"
    path.write_bytes(SAMPLE_PP_XML_XPATH)
    return path


@pytest.fixture
def make_fake_llm() -> Callable[..., FakeStructuredLLMClient]:
    def _factory(**kwargs: Any) -> FakeStructuredLLMClient:
        return FakeStructuredLLMClient(**kwargs)

    return _factory
