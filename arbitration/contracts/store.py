from __future__ import annotations

from datetime import datetime
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict


class SectorCacheEntry(BaseModel):
    model_config = ConfigDict(frozen=True)

    ticker: str
    sector: str | None = None
    industry: str | None = None
    security_type: Literal["EQUITY", "ETF"] = "EQUITY"
    updated_at_utc: datetime


@runtime_checkable
class SectorCacheStore(Protocol):
    def get_sector_cache(self, ticker: str, max_age_days: int = 30) -> SectorCacheEntry | None: ...

    def upsert_sector_cache(self, entry: SectorCacheEntry) -> None: ...
