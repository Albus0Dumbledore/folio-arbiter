from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .hashing import compute_canonical_sha256
from .request import ArbitrationRequest


class MarketSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    as_of_utc: datetime
    last_price: Decimal
    prev_close: Decimal
    ohlcv_bars_count: int = 0
    return_5d_pct: Decimal | None = None
    return_20d_pct: Decimal | None = None
    ma20: Decimal | None = None
    ma50: Decimal | None = None
    ma200: Decimal | None = None
    pct_above_ma20: Decimal | None = None
    rsi_14: Decimal | None = None
    high_52w: Decimal | None = None
    low_52w: Decimal | None = None
    avg_daily_dollar_vol_20d: Decimal | None = None


class FundamentalSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    security_type: Literal["EQUITY", "ETF"]
    sector: str | None = None
    industry: str | None = None
    is_leveraged_or_inverse_etf: bool = False
    etf_leverage_factor: Decimal | None = None
    ttm_net_income_usd: Decimal | None = None
    ttm_diluted_eps: Decimal | None = None
    pe_ttm: Decimal | None = None
    revenue_yoy_pct: Decimal | None = None
    next_earnings_date: date | None = None
    trading_days_to_earnings: int | None = None
    data_sources: list[str] = Field(default_factory=list)


class AccountPositionSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    account_id: str
    broker_profile_id: str
    account_nav_usd: Decimal
    available_cash_usd: Decimal
    current_shares: Decimal
    current_market_value_usd: Decimal
    current_position_pct: Decimal
    current_sector_value_usd: Decimal = Decimal("0")
    current_sector_pct: Decimal
    allow_fractional: bool
    allow_market_order: bool
    estimated_commission_usd: Decimal
    effective_max_position_pct: Decimal
    effective_max_order_usd: Decimal


class NewsEvidenceItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    evidence_id: str
    published_at_utc: datetime
    source: str
    title: str
    summary: str
    url: str | None = None


class EvidenceBundle(BaseModel):
    model_config = ConfigDict(frozen=True)

    bundle_version: str = "1.0"
    frozen_at_utc: datetime
    request: ArbitrationRequest
    market: MarketSnapshot
    fundamentals: FundamentalSnapshot
    account: AccountPositionSnapshot
    news_items: list[NewsEvidenceItem] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    bundle_sha256: str

    @classmethod
    def compute_sha256(
        cls,
        *,
        bundle_version: str,
        frozen_at_utc: datetime,
        request: ArbitrationRequest,
        market: MarketSnapshot,
        fundamentals: FundamentalSnapshot,
        account: AccountPositionSnapshot,
        news_items: list[NewsEvidenceItem],
        warnings: list[str],
    ) -> str:
        return compute_canonical_sha256(
            {
                "bundle_version": bundle_version,
                "frozen_at_utc": frozen_at_utc,
                "request": request,
                "market": market,
                "fundamentals": fundamentals,
                "account": account,
                "news_items": news_items,
                "warnings": warnings,
            }
        )

    def verify_sha256(self) -> bool:
        expected = self.compute_sha256(
            bundle_version=self.bundle_version,
            frozen_at_utc=self.frozen_at_utc,
            request=self.request,
            market=self.market,
            fundamentals=self.fundamentals,
            account=self.account,
            news_items=self.news_items,
            warnings=self.warnings,
        )
        return self.bundle_sha256 == expected
