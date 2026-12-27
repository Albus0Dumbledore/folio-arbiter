from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class LedgerAccountSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    account_id: str
    name: str
    currency: str = "USD"
    reference_cash_account_id: str | None = None
    reference_cash_account_name: str | None = None
    kind: Literal["SECURITIES", "CASH"] = "SECURITIES"


class LedgerHolding(BaseModel):
    model_config = ConfigDict(frozen=True)

    ticker: str
    name: str = ""
    isin: str | None = None
    currency: str = "USD"
    shares: Decimal
    price_usd: Decimal | None = None
    market_value_usd: Decimal
    weight_pct: Decimal = Decimal("0")
    return_pct: Decimal | None = None
    sector: str | None = None


class LedgerAccountHoldings(BaseModel):
    model_config = ConfigDict(frozen=True)

    account_id: str
    account_name: str
    reporting_currency: str = "USD"
    as_of_utc: datetime
    cash_balance_usd: Decimal
    holdings_value_usd: Decimal
    account_nav_usd: Decimal
    holdings: list[LedgerHolding] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class LedgerTradeSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    trade_id: str
    account_id: str
    account_name: str = ""
    ticker: str
    tx_type: str
    executed_at_utc: datetime
    shares: Decimal
    price_usd: Decimal
    gross_amount_usd: Decimal
    commission_usd: Decimal = Decimal("0")
    tax_usd: Decimal = Decimal("0")
    net_amount_usd: Decimal
    currency: str = "USD"
    note: str | None = None


class LedgerTransactionNote(BaseModel):
    model_config = ConfigDict(frozen=True)

    tx_id: str
    account_id: str
    account_name: str = ""
    ticker: str | None = None
    tx_type: str
    executed_at_utc: datetime
    shares: Decimal = Decimal("0")
    price_usd: Decimal = Decimal("0")
    gross_amount_usd: Decimal = Decimal("0")
    note: str


class PortfolioLedgerProvider(ABC):
    """Strictly read-only abstraction over Portfolio Performance MCP or XML."""

    supports_raw_notes: bool = False

    @abstractmethod
    async def list_accounts(self) -> list[LedgerAccountSummary]:
        """List available securities / cash accounts."""

    @abstractmethod
    async def get_account_holdings(
        self,
        account_id: str,
        reporting_currency: str = "USD",
    ) -> LedgerAccountHoldings:
        """Fetch cash balance, holdings, NAV, and any ledger warnings for an account."""

    @abstractmethod
    async def list_matched_trades(
        self,
        account_id: str | None = None,
    ) -> list[LedgerTradeSummary]:
        """List matched securities trades (optionally filtered to one account)."""

    @abstractmethod
    async def list_raw_transaction_notes(
        self,
        account_id: str | None = None,
    ) -> list[LedgerTransactionNote]:
        """List raw transaction notes (#ARB-... / #CONSENSUS) when supported."""
