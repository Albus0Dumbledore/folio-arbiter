from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ArbitrationRequest(BaseModel):
    """Blind-review input contract: strictly forbids any free-text rationale or stance fields."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: Literal["ARBITRATION", "SELF_AUDIT"]
    account_id: str = Field(
        ...,
        min_length=1,
        max_length=120,
        description="Portfolio Performance / configured account identifier",
    )
    ticker: str = Field(
        ...,
        pattern=r"^[A-Z0-9.\-]{1,12}$",
        description="US Equity/ETF symbol, e.g. NVDA, BRK.B",
    )
    action: Literal["BUY", "ADD", "TRIM", "SELL", "SHORT"]
    horizon: Literal["CORE", "SWING"] = Field(
        ...,
        description="Objective holding horizon: CORE or SWING",
    )
    proposed_notional_usd: Decimal | None = Field(default=None, gt=0)
    proposed_shares: Decimal | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _validate_sizing_exclusive(self) -> ArbitrationRequest:
        if self.proposed_notional_usd is not None and self.proposed_shares is not None:
            raise ValueError("proposed_notional_usd and proposed_shares cannot both be set")
        return self
