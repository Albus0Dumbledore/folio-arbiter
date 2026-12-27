from __future__ import annotations

import logging
import os
import re
import urllib.request
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Protocol
from urllib.parse import urlparse, urlunparse
from zoneinfo import ZoneInfo

from arbitration.config import RulesConfig
from arbitration.contracts.evidence import (
    FundamentalSnapshot,
    MarketSnapshot,
    NewsEvidenceItem,
)
from arbitration.contracts.store import SectorCacheEntry, SectorCacheStore

logger = logging.getLogger(__name__)

US_EASTERN = ZoneInfo("America/New_York")

_SOCIAL_NOISE_DOMAINS: tuple[str, ...] = (
    "reddit.com",
    "redd.it",
    "stocktwits.com",
    "twitter.com",
    "x.com",
    "threads.net",
    "tiktok.com",
    "discord.com",
    "discord.gg",
    "t.me",
    "4chan.org",
)

_SOCIAL_NOISE_KEYWORDS: tuple[str, ...] = (
    "reddit",
    "wallstreetbets",
    "stocktwits",
    "twitter",
    "tiktok",
    "discord",
)

_ETF_CATEGORY_HINTS: tuple[str, ...] = (
    "leveraged",
    "inverse",
    "trading--leveraged",
    "trading--inverse",
)

_FIXED_INCOME_SHORT_RE = re.compile(
    r"\b(?:ultra[\s-]*)?short[\s-]+(?:"
    r"term|duration|treasury|treasuries|bond|bonds|govt|government|"
    r"corp|corporate|muni|municipal|maturity|dated|end|"
    r"bill|bills|note|notes|tips|credit|income|fixed|yield|investment"
    r")\b",
    re.IGNORECASE,
)


class MarketDataUnavailableError(RuntimeError):
    """Raised when market OHLCV data is empty, invalid, or unreachable."""


class MarketSdkAdapter(Protocol):
    """Injectable adapter over OpenBB (`openbb-yfinance` / `openbb-sec`) for offline tests."""

    def get_historical_prices(
        self, ticker: str, start_date: date, end_date: date
    ) -> list[dict[str, Any]]: ...

    def get_profile(self, ticker: str) -> dict[str, Any] | None: ...

    def get_etf_info(self, ticker: str) -> dict[str, Any] | None: ...

    def get_fundamentals(self, ticker: str) -> dict[str, Any] | None: ...

    def get_next_earnings_date(self, ticker: str, as_of_date: date) -> date | None: ...

    def get_news(self, ticker: str, limit: int = 30) -> list[dict[str, Any]]: ...


def _to_decimal_or_none(val: Any) -> Decimal | None:
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        return None
    if isinstance(val, Decimal):
        return val if val.is_finite() else None
    try:
        dec = Decimal(str(val))
        return dec if dec.is_finite() else None
    except Exception:
        return None


def _to_date_or_none(val: Any) -> date | None:
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    if isinstance(val, str):
        clean = val.strip()
        if not clean:
            return None
        try:
            return date.fromisoformat(clean[:10])
        except ValueError:
            try:
                return datetime.fromisoformat(clean.replace("Z", "+00:00")).date()
            except ValueError:
                return None
    return None


def _to_utc_datetime(val: Any) -> datetime:
    if isinstance(val, datetime):
        return val.astimezone(UTC) if val.tzinfo is not None else val.replace(tzinfo=UTC)
    if isinstance(val, date):
        return datetime(val.year, val.month, val.day, 0, 0, tzinfo=UTC)
    if isinstance(val, (int, float)):
        return datetime.fromtimestamp(float(val), tz=UTC)
    if isinstance(val, str) and val.strip():
        clean = val.strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(clean)
            return dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
        except ValueError:
            pass
    return datetime.now(UTC)


def _easter_sunday(year: int) -> date:
    """Anonymous Gregorian Easter algorithm."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    el = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * el) // 451
    month = (h + el - 7 * m + 114) // 31
    day = ((h + el - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _observed_holiday(d: date) -> date:
    if d.weekday() == 5:  # Saturday -> Friday
        return d - timedelta(days=1)
    if d.weekday() == 6:  # Sunday -> Monday
        return d + timedelta(days=1)
    return d


def _nth_weekday_of_month(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + (n - 1) * 7)


def _last_weekday_of_month(year: int, month: int, weekday: int) -> date:
    next_month = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    last_day = next_month - timedelta(days=1)
    offset = (last_day.weekday() - weekday) % 7
    return last_day - timedelta(days=offset)


def _us_market_holidays(year: int) -> set[date]:
    holidays: set[date] = set()
    # Include Dec 31 observed New Year's for next year if Jan 1 of year+1 is Saturday
    for y in (year - 1, year, year + 1):
        holidays.add(_observed_holiday(date(y, 1, 1)))
        holidays.add(_nth_weekday_of_month(y, 1, 0, 3))  # MLK Day
        holidays.add(_nth_weekday_of_month(y, 2, 0, 3))  # Presidents' Day
        holidays.add(_easter_sunday(y) - timedelta(days=2))  # Good Friday
        holidays.add(_last_weekday_of_month(y, 5, 0))  # Memorial Day
        if y >= 2022:
            holidays.add(_observed_holiday(date(y, 6, 19)))  # Juneteenth
        holidays.add(_observed_holiday(date(y, 7, 4)))  # Independence Day
        holidays.add(_nth_weekday_of_month(y, 9, 0, 1))  # Labor Day
        holidays.add(_nth_weekday_of_month(y, 11, 3, 4))  # Thanksgiving
        holidays.add(_observed_holiday(date(y, 12, 25)))  # Christmas
    return holidays


def is_us_trading_day(d: date) -> bool:
    if d.weekday() >= 5:
        return False
    return d not in _us_market_holidays(d.year)


def compute_trading_days_between(ref_date: date, target_date: date) -> int:
    """Return signed US equity trading days from ref_date to target_date."""
    if target_date == ref_date:
        return 0
    if target_date > ref_date:
        count = 0
        cur = ref_date + timedelta(days=1)
        while cur <= target_date:
            if is_us_trading_day(cur):
                count += 1
            cur += timedelta(days=1)
        return count
    count = 0
    cur = target_date + timedelta(days=1)
    while cur <= ref_date:
        if is_us_trading_day(cur):
            count += 1
        cur += timedelta(days=1)
    return -count


def _scrub_fixed_income_short(text: str) -> str:
    """Remove unleveraged fixed-income short-duration phrases before inverse matching."""
    return _FIXED_INCOME_SHORT_RE.sub(" ", text)


def _matches_etf_keyword(scrubbed_lower: str, keyword: str) -> bool:
    kw = keyword.strip().lower()
    if not kw:
        return False
    if kw in ("short", "bear"):
        return re.search(rf"\b{re.escape(kw)}\b", scrubbed_lower) is not None
    if kw.startswith("-") or kw in ("2x", "3x"):
        return (
            re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", scrubbed_lower)
            is not None
        )
    return kw in scrubbed_lower


def _extract_leverage_factor(text: str) -> Decimal | None:
    lower = _scrub_fixed_income_short(text).lower()
    if "-3x" in lower or "3x bear" in lower or "3x short" in lower or "ultrapro short" in lower:
        return Decimal("-3")
    if "-2x" in lower or "2x bear" in lower or "2x short" in lower or "ultrashort" in lower:
        return Decimal("-2")
    if "-1x" in lower or "inverse" in lower or re.search(r"\bshort\b", lower) or re.search(
        r"\bbear\b", lower
    ):
        return Decimal("-1")
    if "3x" in lower or "ultrapro" in lower:
        return Decimal("3")
    if "2x" in lower or re.search(r"\bultra\b", lower):
        return Decimal("2")
    return None


def _normalize_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def _normalize_url(url: str | None) -> str:
    if not url:
        return ""
    parsed = urlparse(url.strip())
    clean_path = parsed.path.rstrip("/")
    return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), clean_path, "", "", ""))


def _is_social_noise(source: str, url: str | None, title: str) -> bool:
    source_l = source.lower()
    url_l = (url or "").lower()
    title_l = title.lower()
    if any(dom in url_l for dom in _SOCIAL_NOISE_DOMAINS):
        return True
    if any(kw in source_l for kw in _SOCIAL_NOISE_KEYWORDS):
        return True
    return "r/wallstreetbets" in title_l or "reddit.com" in title_l


def _model_to_dict(obj: Any) -> dict[str, Any]:
    if isinstance(obj, dict):
        return dict(obj)
    if hasattr(obj, "model_dump"):
        return dict(obj.model_dump())
    if hasattr(obj, "__dict__"):
        return dict(vars(obj))
    return {}


class DefaultOpenBBSdkAdapter:
    """Production adapter calling `openbb>=4.3` (`openbb-yfinance`, `openbb-sec`)."""

    def __init__(self) -> None:
        self._obb: Any = None

    @staticmethod
    def _ensure_system_proxy_env() -> None:
        """Propagate OS/WinINET proxy settings to curl_cffi while keeping localhost unproxied."""
        proxies = urllib.request.getproxies()
        http_p = proxies.get("http")
        https_p = proxies.get("https") or http_p
        if http_p and not os.environ.get("HTTP_PROXY") and not os.environ.get("http_proxy"):
            os.environ["HTTP_PROXY"] = http_p
        if https_p and not os.environ.get("HTTPS_PROXY") and not os.environ.get("https_proxy"):
            os.environ["HTTPS_PROXY"] = https_p
        if http_p or https_p:
            existing_no = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
            parts = [p.strip() for p in existing_no.split(",") if p.strip()]
            for local_host in ("127.0.0.1", "localhost"):
                if local_host not in parts:
                    parts.append(local_host)
            os.environ["NO_PROXY"] = ",".join(parts)

    def _get_obb(self) -> Any:
        if self._obb is None:
            self._ensure_system_proxy_env()
            from openbb import obb

            self._obb = obb
        return self._obb

    def get_historical_prices(
        self, ticker: str, start_date: date, end_date: date
    ) -> list[dict[str, Any]]:
        obb = self._get_obb()
        res = obb.equity.price.historical(
            symbol=ticker,
            start_date=start_date.isoformat(),
            end_date=end_date.isoformat(),
            provider="yfinance",
        )
        rows = getattr(res, "results", None) or []
        return [_model_to_dict(r) for r in rows]

    def get_profile(self, ticker: str) -> dict[str, Any] | None:
        obb = self._get_obb()
        try:
            res = obb.equity.profile(symbol=ticker, provider="yfinance")
            rows = getattr(res, "results", None) or []
            if rows:
                return _model_to_dict(rows[0])
        except Exception as exc:
            logger.debug("OpenBB profile failed for %s: %s", ticker, exc)
        return None

    def get_etf_info(self, ticker: str) -> dict[str, Any] | None:
        obb = self._get_obb()
        try:
            res = obb.etf.info(symbol=ticker, provider="yfinance")
            rows = getattr(res, "results", None) or []
            if rows:
                return _model_to_dict(rows[0])
        except Exception as exc:
            logger.debug("OpenBB etf.info failed for %s: %s", ticker, exc)
        return None

    def get_fundamentals(self, ticker: str) -> dict[str, Any] | None:
        obb = self._get_obb()
        out: dict[str, Any] = {}
        sources: list[str] = []

        try:
            m_res = obb.equity.fundamental.metrics(symbol=ticker, provider="yfinance")
            m_rows = getattr(m_res, "results", None) or []
            if m_rows:
                m = _model_to_dict(m_rows[0])
                sources.append("openbb-yfinance:metrics")
                if m.get("eps_ttm") is not None:
                    out["ttm_diluted_eps"] = m["eps_ttm"]
                if m.get("pe_ratio") is not None:
                    out["pe_ttm"] = m["pe_ratio"]
                if m.get("revenue_growth") is not None:
                    rg = _to_decimal_or_none(m["revenue_growth"])
                    if rg is not None:
                        out["revenue_yoy_pct"] = rg * Decimal("100")
        except Exception as exc:
            logger.debug("OpenBB metrics failed for %s: %s", ticker, exc)

        for prov in ("yfinance", "sec"):
            if out.get("ttm_net_income_usd") is not None and out.get("ttm_diluted_eps") is not None:
                break
            try:
                inc_res = obb.equity.fundamental.income(
                    symbol=ticker, limit=4, period="quarter", provider=prov
                )
                inc_rows = [_model_to_dict(r) for r in (getattr(inc_res, "results", None) or [])]
                if not inc_rows:
                    inc_res = obb.equity.fundamental.income(
                        symbol=ticker, limit=2, period="annual", provider=prov
                    )
                    inc_rows = [_model_to_dict(r) for r in (getattr(inc_res, "results", None) or [])]
                if inc_rows:
                    sources.append(f"openbb-{prov}:income")
                    net_incomes: list[Decimal] = []
                    eps_vals: list[Decimal] = []
                    for row in inc_rows[:4]:
                        ni = _to_decimal_or_none(
                            row.get("net_income")
                            or row.get("net_income_common_stockholders")
                            or row.get("consolidated_net_income")
                        )
                        if ni is not None:
                            net_incomes.append(ni)
                        eps = _to_decimal_or_none(
                            row.get("diluted_earnings_per_share")
                            or row.get("diluted_eps")
                            or row.get("basic_earnings_per_share")
                        )
                        if eps is not None:
                            eps_vals.append(eps)
                    is_annual = any(
                        str(r.get("fiscal_period") or "").upper() in ("FY", "ANNUAL")
                        for r in inc_rows[:1]
                    )
                    if out.get("ttm_net_income_usd") is None and net_incomes:
                        if is_annual:
                            out["ttm_net_income_usd"] = net_incomes[0]
                        elif len(net_incomes) == 4:
                            out["ttm_net_income_usd"] = sum(net_incomes, Decimal("0"))
                    if out.get("ttm_diluted_eps") is None and eps_vals:
                        if is_annual:
                            out["ttm_diluted_eps"] = eps_vals[0]
                        elif len(eps_vals) == 4:
                            out["ttm_diluted_eps"] = sum(eps_vals, Decimal("0"))
            except Exception as exc:
                logger.debug("OpenBB income (%s) failed for %s: %s", prov, ticker, exc)

        out["data_sources"] = sources
        return out if out else None

    def get_next_earnings_date(self, ticker: str, as_of_date: date) -> date | None:
        candidate_dates: list[date] = []
        try:
            import yfinance as yf

            tk = yf.Ticker(ticker)
            cal = getattr(tk, "calendar", None)
            if isinstance(cal, dict):
                raw_dates = cal.get("Earnings Date") or cal.get("earningsDate")
                if isinstance(raw_dates, (list, tuple)):
                    for item in raw_dates:
                        d = _to_date_or_none(item)
                        if d is not None:
                            candidate_dates.append(d)
                elif raw_dates is not None:
                    d = _to_date_or_none(raw_dates)
                    if d is not None:
                        candidate_dates.append(d)

            if not candidate_dates:
                df = tk.get_earnings_dates(limit=8)
                if df is not None and not df.empty:
                    for idx in df.index:
                        d = _to_date_or_none(idx)
                        if d is not None:
                            candidate_dates.append(d)
        except Exception as exc:
            logger.debug("Earnings date lookup failed for %s: %s", ticker, exc)

        if not candidate_dates:
            return None

        # Prefer any earnings date inside or near T-5..T+1 so a recent T+1 event isn't masked
        for d in sorted(set(candidate_dates)):
            delta = compute_trading_days_between(as_of_date, d)
            if -1 <= delta <= 5:
                return d

        future = [d for d in sorted(set(candidate_dates)) if d >= as_of_date]
        if future:
            return future[0]
        return max(candidate_dates)

    def get_news(self, ticker: str, limit: int = 30) -> list[dict[str, Any]]:
        obb = self._get_obb()
        try:
            res = obb.news.company(symbol=ticker, limit=limit, provider="yfinance")
            rows = getattr(res, "results", None) or []
            return [_model_to_dict(r) for r in rows]
        except Exception as exc:
            logger.debug("OpenBB news failed for %s: %s", ticker, exc)
            return []


class OpenBBMarketProvider:
    """OpenBB-backed market, fundamentals, sector cache, and news provider (pure Decimal)."""

    def __init__(self, sdk_adapter: MarketSdkAdapter | None = None) -> None:
        self._sdk: MarketSdkAdapter = sdk_adapter or DefaultOpenBBSdkAdapter()

    def _normalized_bars(
        self,
        ticker: str,
        start_date: date,
        end_date: date,
    ) -> list[tuple[date, Decimal, Decimal, Decimal, Decimal]]:
        try:
            raw_rows = self._sdk.get_historical_prices(ticker, start_date, end_date)
        except Exception as exc:
            raise MarketDataUnavailableError(
                f"Failed to fetch price history for {ticker}: {exc}"
            ) from exc

        parsed: dict[date, tuple[date, Decimal, Decimal, Decimal, Decimal]] = {}
        for row in raw_rows or []:
            d = _to_date_or_none(row.get("date") or row.get("trading_date"))
            close = _to_decimal_or_none(row.get("close") or row.get("close_price"))
            if d is None or close is None or close <= 0:
                continue
            high = _to_decimal_or_none(row.get("high")) or close
            low = _to_decimal_or_none(row.get("low")) or close
            vol = _to_decimal_or_none(row.get("volume")) or Decimal("0")
            parsed[d] = (d, high, low, close, max(Decimal("0"), vol))

        return [parsed[k] for k in sorted(parsed)]

    def fetch_market_snapshot(
        self,
        ticker: str,
        *,
        as_of_utc: datetime | None = None,
    ) -> MarketSnapshot:
        sym = ticker.strip().upper()
        now_dt = (as_of_utc or datetime.now(UTC)).astimezone(UTC)
        end_date = now_dt.astimezone(US_EASTERN).date()
        start_date = end_date - timedelta(days=400)

        bars = self._normalized_bars(sym, start_date, end_date)
        if not bars:
            raise MarketDataUnavailableError(f"No OHLCV price bars returned for {sym}")

        closes = [b[3] for b in bars]
        last_price = closes[-1]
        if last_price <= 0:
            raise MarketDataUnavailableError(f"Non-positive last price for {sym}: {last_price}")

        prev_close = closes[-2] if len(closes) >= 2 else last_price
        count = len(bars)

        return_5d_pct: Decimal | None = None
        if count >= 6 and closes[-6] > 0:
            return_5d_pct = (
                ((last_price / closes[-6]) - Decimal("1")) * Decimal("100")
            ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

        return_20d_pct: Decimal | None = None
        if count >= 21 and closes[-21] > 0:
            return_20d_pct = (
                ((last_price / closes[-21]) - Decimal("1")) * Decimal("100")
            ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

        ma20: Decimal | None = None
        if count >= 20:
            ma20 = (sum(closes[-20:], Decimal("0")) / Decimal("20")).quantize(
                Decimal("0.0001"), rounding=ROUND_HALF_UP
            )

        ma50: Decimal | None = None
        if count >= 50:
            ma50 = (sum(closes[-50:], Decimal("0")) / Decimal("50")).quantize(
                Decimal("0.0001"), rounding=ROUND_HALF_UP
            )

        ma200: Decimal | None = None
        if count >= 200:
            ma200 = (sum(closes[-200:], Decimal("0")) / Decimal("200")).quantize(
                Decimal("0.0001"), rounding=ROUND_HALF_UP
            )

        pct_above_ma20: Decimal | None = None
        if ma20 is not None and ma20 > 0:
            pct_above_ma20 = (((last_price - ma20) / ma20) * Decimal("100")).quantize(
                Decimal("0.0001"), rounding=ROUND_HALF_UP
            )

        rsi_14: Decimal | None = None
        if count >= 15:
            deltas = [closes[i] - closes[i - 1] for i in range(1, count)]
            avg_gain = sum((max(d, Decimal("0")) for d in deltas[:14]), Decimal("0")) / Decimal("14")
            avg_loss = sum((max(-d, Decimal("0")) for d in deltas[:14]), Decimal("0")) / Decimal("14")
            for d in deltas[14:]:
                gain = max(d, Decimal("0"))
                loss = max(-d, Decimal("0"))
                avg_gain = (avg_gain * Decimal("13") + gain) / Decimal("14")
                avg_loss = (avg_loss * Decimal("13") + loss) / Decimal("14")
            if avg_loss == 0:
                rsi_14 = Decimal("100.0000") if avg_gain > 0 else Decimal("50.0000")
            else:
                rs = avg_gain / avg_loss
                rsi_14 = (Decimal("100") - (Decimal("100") / (Decimal("1") + rs))).quantize(
                    Decimal("0.0001"), rounding=ROUND_HALF_UP
                )

        window_52w = bars[-252:]
        high_52w = max(b[1] for b in window_52w).quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )
        low_52w = min(b[2] for b in window_52w).quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )

        avg_daily_dollar_vol_20d: Decimal | None = None
        if count >= 20:
            dollar_vols = [b[3] * b[4] for b in bars[-20:]]
            avg_daily_dollar_vol_20d = (
                sum(dollar_vols, Decimal("0")) / Decimal("20")
            ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        return MarketSnapshot(
            as_of_utc=now_dt,
            last_price=last_price,
            prev_close=prev_close,
            ohlcv_bars_count=count,
            return_5d_pct=return_5d_pct,
            return_20d_pct=return_20d_pct,
            ma20=ma20,
            ma50=ma50,
            ma200=ma200,
            pct_above_ma20=pct_above_ma20,
            rsi_14=rsi_14,
            high_52w=high_52w,
            low_52w=low_52w,
            avg_daily_dollar_vol_20d=avg_daily_dollar_vol_20d,
        )

    def resolve_sector_cached(
        self,
        ticker: str,
        sector_cache: SectorCacheStore | None = None,
        *,
        now_utc: datetime | None = None,
        _profile: dict[str, Any] | None = None,
        _etf_info: dict[str, Any] | None = None,
    ) -> SectorCacheEntry:
        sym = ticker.strip().upper()
        if sector_cache is not None:
            cached = sector_cache.get_sector_cache(sym, max_age_days=30)
            if cached is not None:
                return cached

        profile = _profile if _profile is not None else self._sdk.get_profile(sym)
        etf_info = _etf_info
        if etf_info is None and (
            profile is None
            or str(profile.get("issue_type") or profile.get("security_type") or "").upper()
            in ("ETF", "")
        ):
            etf_info = self._sdk.get_etf_info(sym)

        issue_type = str(
            (profile or {}).get("issue_type")
            or (profile or {}).get("security_type")
            or ""
        ).upper()
        is_etf = (
            issue_type == "ETF"
            or bool((profile or {}).get("is_etf"))
            or (
                etf_info is not None
                and bool(
                    etf_info.get("fund_type")
                    or etf_info.get("category")
                    or etf_info.get("fund_family")
                    or etf_info.get("total_assets") is not None
                    or etf_info.get("nav_price") is not None
                )
            )
        )
        security_type = "ETF" if is_etf else "EQUITY"

        sector_raw = (profile or {}).get("sector") or (etf_info or {}).get("sector")
        if not sector_raw and is_etf:
            sector_raw = (etf_info or {}).get("category")
        industry_raw = (
            (profile or {}).get("industry")
            or (profile or {}).get("industry_group")
            or (profile or {}).get("industry_category")
        )

        entry = SectorCacheEntry(
            ticker=sym,
            sector=str(sector_raw).strip() if sector_raw else None,
            industry=str(industry_raw).strip() if industry_raw else None,
            security_type=security_type,
            updated_at_utc=(now_utc or datetime.now(UTC)).astimezone(UTC),
        )
        if sector_cache is not None:
            sector_cache.upsert_sector_cache(entry)
        return entry

    def fetch_fundamentals(
        self,
        ticker: str,
        rules: RulesConfig,
        *,
        sector_cache: SectorCacheStore | None = None,
        as_of_utc: datetime | None = None,
    ) -> FundamentalSnapshot:
        sym = ticker.strip().upper()
        now_dt = (as_of_utc or datetime.now(UTC)).astimezone(UTC)
        ref_date = now_dt.astimezone(US_EASTERN).date()

        profile = self._sdk.get_profile(sym)
        etf_info = self._sdk.get_etf_info(sym)

        sector_entry = self.resolve_sector_cached(
            sym,
            sector_cache,
            now_utc=now_dt,
            _profile=profile,
            _etf_info=etf_info,
        )

        explicit_set = {s.upper() for s in rules.deterministic_gate.etf_blacklist.explicit_symbols}
        security_type = sector_entry.security_type
        if sym in explicit_set:
            security_type = "ETF"

        sec_name = str(
            (etf_info or {}).get("name")
            or (profile or {}).get("name")
            or (profile or {}).get("legal_name")
            or ""
        )
        category_str = " ".join(
            str(x)
            for x in (
                (etf_info or {}).get("category") or "",
                (etf_info or {}).get("fund_type") or "",
                (etf_info or {}).get("description") or "",
                (profile or {}).get("long_description") or "",
            )
            if x
        )

        is_lev_or_inv = False
        leverage_factor: Decimal | None = None

        if sym in explicit_set:
            is_lev_or_inv = True
            leverage_factor = _extract_leverage_factor(f"{sec_name} {category_str}")

        if not is_lev_or_inv and (etf_info is not None):
            if bool(etf_info.get("is_leveraged_or_inverse_etf")):
                is_lev_or_inv = True
            etf_cat_l = _scrub_fixed_income_short(
                f"{etf_info.get('category') or ''} {etf_info.get('fund_type') or ''}"
            ).lower()
            if any(hint in etf_cat_l for hint in _ETF_CATEGORY_HINTS):
                is_lev_or_inv = True
                leverage_factor = leverage_factor or _extract_leverage_factor(
                    f"{sec_name} {etf_cat_l}"
                )

        if not is_lev_or_inv and security_type == "ETF":
            scrubbed_name_l = _scrub_fixed_income_short(sec_name).lower()
            for kw in rules.deterministic_gate.etf_blacklist.name_keywords:
                if _matches_etf_keyword(scrubbed_name_l, kw):
                    is_lev_or_inv = True
                    leverage_factor = leverage_factor or _extract_leverage_factor(sec_name)
                    break

        fund_data = self._sdk.get_fundamentals(sym) if security_type == "EQUITY" else None
        data_sources: list[str] = list((fund_data or {}).get("data_sources") or [])
        if profile is not None and "openbb-yfinance:profile" not in data_sources:
            data_sources.append("openbb-yfinance:profile")
        if etf_info is not None and "openbb-yfinance:etf" not in data_sources:
            data_sources.append("openbb-yfinance:etf")

        next_earnings_date: date | None = None
        trading_days_to_earnings: int | None = None
        if security_type == "EQUITY":
            next_earnings_date = self._sdk.get_next_earnings_date(sym, ref_date)
            if next_earnings_date is not None:
                trading_days_to_earnings = compute_trading_days_between(
                    ref_date, next_earnings_date
                )

        return FundamentalSnapshot(
            security_type=security_type,
            sector=sector_entry.sector,
            industry=sector_entry.industry,
            is_leveraged_or_inverse_etf=is_lev_or_inv,
            etf_leverage_factor=leverage_factor,
            ttm_net_income_usd=_to_decimal_or_none((fund_data or {}).get("ttm_net_income_usd")),
            ttm_diluted_eps=_to_decimal_or_none((fund_data or {}).get("ttm_diluted_eps")),
            pe_ttm=_to_decimal_or_none((fund_data or {}).get("pe_ttm")),
            revenue_yoy_pct=_to_decimal_or_none((fund_data or {}).get("revenue_yoy_pct")),
            next_earnings_date=next_earnings_date,
            trading_days_to_earnings=trading_days_to_earnings,
            data_sources=data_sources,
        )

    def fetch_news(self, ticker: str, *, limit: int = 10) -> list[NewsEvidenceItem]:
        sym = ticker.strip().upper()
        raw_items = self._sdk.get_news(sym, limit=max(limit * 3, 30)) or []

        candidates: list[tuple[datetime, str, str, str, str | None]] = []
        seen_pairs: set[tuple[str, str]] = set()
        seen_titles_without_url: set[str] = set()

        for row in raw_items:
            title = str(row.get("title") or "").strip()
            if not title:
                continue
            source = str(row.get("source") or row.get("publisher") or "unknown").strip()
            url_raw = row.get("url") or row.get("link")
            url_str = str(url_raw).strip() if url_raw else None

            if _is_social_noise(source, url_str, title):
                continue

            norm_title = _normalize_title(title)
            norm_url = _normalize_url(url_str)
            if not norm_title:
                continue
            if (norm_title, norm_url) in seen_pairs:
                continue
            if not norm_url and norm_title in seen_titles_without_url:
                continue
            if norm_url and norm_title in seen_titles_without_url:
                continue

            seen_pairs.add((norm_title, norm_url))
            if not norm_url:
                seen_titles_without_url.add(norm_title)

            pub_dt = _to_utc_datetime(
                row.get("published_at_utc") or row.get("date") or row.get("published_at")
            )
            summary = str(
                row.get("summary") or row.get("excerpt") or row.get("body") or title
            ).strip()
            candidates.append((pub_dt, source, title, summary, url_str))

        candidates.sort(key=lambda item: item[0], reverse=True)
        capped = candidates[: min(limit, 10)]

        return [
            NewsEvidenceItem(
                evidence_id=f"N{idx}",
                published_at_utc=pub_dt,
                source=source,
                title=title,
                summary=summary,
                url=url_str,
            )
            for idx, (pub_dt, source, title, summary, url_str) in enumerate(capped, start=1)
        ]

    def fetch_historical_close_on_or_after(
        self,
        ticker: str,
        target_date: date,
    ) -> tuple[date, Decimal] | None:
        """Fetch first available trading-day close on or after `target_date` (for T+30/T+90)."""
        sym = ticker.strip().upper()
        try:
            bars = self._normalized_bars(sym, target_date, target_date + timedelta(days=10))
        except MarketDataUnavailableError:
            return None
        for bar_date, _, _, close_px, _ in bars:
            if bar_date >= target_date:
                return bar_date, close_px
        return None
