"""Unit tests for DeterministicGate (Fail-Closed & sell exemption) and Layer-1 AccountConstraintChecker."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from arbitration.config import AccountConstraintProfile, CommissionConfig, RulesConfig
from arbitration.gates.account_risk_checker import evaluate_account_constraints
from arbitration.gates.deterministic_gate import evaluate_deterministic_gate
from arbitration.providers.openbb_market import OpenBBMarketProvider
from tests.conftest import FakeOpenBBSdkAdapter, make_evidence_bundle

pytestmark = pytest.mark.unit


class TestDeterministicGateBuyFilters:
    def test_clean_equity_buy_passes_with_half_position_discount(
        self, sample_rules: RulesConfig, ibkr_profile: AccountConstraintProfile
    ) -> None:
        bundle = make_evidence_bundle(mode="ARBITRATION", action="BUY")
        res = evaluate_deterministic_gate(
            bundle, sample_rules, monthly_official_used=0, profile=ibkr_profile
        )
        assert res.passed is True
        assert res.reasons == []
        assert res.sell_side_exempt is False
        # 15.0% * 0.50 = 7.50%
        assert res.effective_max_position_pct == Decimal("7.500")

    def test_self_audit_buy_does_not_apply_half_position_discount(
        self, sample_rules: RulesConfig, ibkr_profile: AccountConstraintProfile
    ) -> None:
        bundle = make_evidence_bundle(mode="SELF_AUDIT", action="BUY")
        res = evaluate_deterministic_gate(
            bundle, sample_rules, monthly_official_used=3, profile=ibkr_profile
        )
        assert res.passed is True
        assert res.effective_max_position_pct == Decimal("15.0")

    def test_short_unconditionally_rejected(self, sample_rules: RulesConfig) -> None:
        for mode in ("ARBITRATION", "SELF_AUDIT"):
            bundle = make_evidence_bundle(mode=mode, action="SHORT")
            res = evaluate_deterministic_gate(bundle, sample_rules, monthly_official_used=0)
            assert res.passed is False
            assert "SHORT_FORBIDDEN" in res.reasons

    @pytest.mark.parametrize("ticker", ["TQQQ", "SQQQ", "SOXL", "NVDL"])
    def test_leveraged_etf_explicit_symbols_rejected(
        self, ticker: str, sample_rules: RulesConfig
    ) -> None:
        bundle = make_evidence_bundle(
            ticker=ticker,
            action="BUY",
            security_type="ETF",
            sector=None,
            ttm_net_income_usd=None,
            ttm_diluted_eps=None,
            next_earnings_date=None,
            trading_days_to_earnings=None,
        )
        res = evaluate_deterministic_gate(bundle, sample_rules, monthly_official_used=0)
        assert res.passed is False
        assert "LEVERAGED_OR_INVERSE_ETF" in res.reasons

    def test_leveraged_etf_metadata_and_keyword_detection(
        self, sample_rules: RulesConfig
    ) -> None:
        # Metadata flag
        meta_bundle = make_evidence_bundle(
            ticker="CUSTOM2X",
            action="ADD",
            security_type="ETF",
            is_leveraged_or_inverse_etf=True,
            etf_leverage_factor=Decimal("2"),
            sector=None,
            ttm_net_income_usd=None,
            ttm_diluted_eps=None,
            next_earnings_date=None,
            trading_days_to_earnings=None,
        )
        res_meta = evaluate_deterministic_gate(meta_bundle, sample_rules, monthly_official_used=0)
        assert res_meta.passed is False
        assert "LEVERAGED_OR_INVERSE_ETF" in res_meta.reasons

        # Keyword detection via OpenBBMarketProvider -> FundamentalSnapshot
        sdk = FakeOpenBBSdkAdapter(
            profiles={
                "QLD": {"name": "ProShares Ultra QQQ 2x Shares", "issue_type": "ETF"},
            },
            etf_infos={
                "QLD": {"name": "ProShares Ultra QQQ 2x Shares", "category": "Trading--Leveraged"}
            },
        )
        market_provider = OpenBBMarketProvider(sdk_adapter=sdk)
        fund = market_provider.fetch_fundamentals(
            "QLD", sample_rules, as_of_utc=datetime(2026, 3, 20, 15, 0, tzinfo=UTC)
        )
        assert fund.security_type == "ETF"
        assert fund.is_leveraged_or_inverse_etf is True

    @pytest.mark.parametrize(
        ("ticker", "name", "category"),
        [
            ("SHV", "iShares Short Treasury Bond ETF", "Ultrashort Bond"),
            ("VGSH", "Vanguard Short-Term Treasury ETF", "Short Government"),
            ("BSV", "Vanguard Short-Term Bond ETF", "Short-Term Bond"),
            ("JPST", "JPMorgan Ultra-Short Income ETF", "Ultrashort Bond"),
        ],
    )
    def test_short_duration_fixed_income_etfs_not_falsely_flagged(
        self,
        ticker: str,
        name: str,
        category: str,
        sample_rules: RulesConfig,
    ) -> None:
        sdk = FakeOpenBBSdkAdapter(
            profiles={ticker: {"name": name, "issue_type": "ETF"}},
            etf_infos={ticker: {"name": name, "category": category}},
        )
        market_provider = OpenBBMarketProvider(sdk_adapter=sdk)
        fund = market_provider.fetch_fundamentals(
            ticker, sample_rules, as_of_utc=datetime(2026, 3, 20, 15, 0, tzinfo=UTC)
        )
        assert fund.security_type == "ETF"
        assert fund.is_leveraged_or_inverse_etf is False

        bundle = make_evidence_bundle(
            ticker=ticker,
            action="BUY",
            security_type="ETF",
            sector=category,
            is_leveraged_or_inverse_etf=fund.is_leveraged_or_inverse_etf,
            ttm_net_income_usd=None,
            ttm_diluted_eps=None,
            next_earnings_date=None,
            trading_days_to_earnings=None,
        )
        res = evaluate_deterministic_gate(bundle, sample_rules, monthly_official_used=0)
        assert res.passed is True

    @pytest.mark.parametrize(
        ("ticker", "name", "category"),
        [
            ("SH", "ProShares Short S&P500", "Trading--Inverse Equity"),
            ("PSQ", "ProShares Short QQQ", "Trading--Inverse Equity"),
            ("SDS", "ProShares UltraShort S&P500", "Trading--Inverse Equity"),
            ("SQQQ", "ProShares UltraPro Short QQQ", "Trading--Inverse Equity"),
            ("TQQQ", "ProShares UltraPro QQQ", "Trading--Leveraged Equity"),
            ("NVDS", "AXS 1.25X NVDA Bear Daily ETF", "Trading--Inverse Equity"),
        ],
    )
    def test_true_inverse_and_leveraged_etfs_flagged_and_hard_rejected(
        self,
        ticker: str,
        name: str,
        category: str,
        sample_rules: RulesConfig,
    ) -> None:
        sdk = FakeOpenBBSdkAdapter(
            profiles={ticker: {"name": name, "issue_type": "ETF"}},
            etf_infos={ticker: {"name": name, "category": category}},
        )
        market_provider = OpenBBMarketProvider(sdk_adapter=sdk)
        fund = market_provider.fetch_fundamentals(
            ticker, sample_rules, as_of_utc=datetime(2026, 3, 20, 15, 0, tzinfo=UTC)
        )
        assert fund.security_type == "ETF"
        assert fund.is_leveraged_or_inverse_etf is True

        bundle = make_evidence_bundle(
            ticker=ticker,
            action="BUY",
            security_type="ETF",
            sector=category,
            is_leveraged_or_inverse_etf=fund.is_leveraged_or_inverse_etf,
            ttm_net_income_usd=None,
            ttm_diluted_eps=None,
            next_earnings_date=None,
            trading_days_to_earnings=None,
        )
        res = evaluate_deterministic_gate(bundle, sample_rules, monthly_official_used=0)
        assert res.passed is False
        assert "LEVERAGED_OR_INVERSE_ETF" in res.reasons

    def test_negative_earnings_rejected_for_equity_but_exempt_for_normal_etf(
        self, sample_rules: RulesConfig
    ) -> None:
        neg_ni = make_evidence_bundle(
            action="BUY",
            ttm_net_income_usd=Decimal("-5000000"),
            ttm_diluted_eps=Decimal("0.20"),
        )
        res_ni = evaluate_deterministic_gate(neg_ni, sample_rules, monthly_official_used=0)
        assert res_ni.passed is False
        assert "NEGATIVE_EARNINGS" in res_ni.reasons

        neg_eps = make_evidence_bundle(
            action="ADD",
            ttm_net_income_usd=Decimal("1000000"),
            ttm_diluted_eps=Decimal("-0.15"),
        )
        res_eps = evaluate_deterministic_gate(neg_eps, sample_rules, monthly_official_used=0)
        assert res_eps.passed is False
        assert "NEGATIVE_EARNINGS" in res_eps.reasons

        normal_etf = make_evidence_bundle(
            ticker="QQQ",
            action="BUY",
            security_type="ETF",
            sector=None,
            is_leveraged_or_inverse_etf=False,
            ttm_net_income_usd=None,
            ttm_diluted_eps=None,
            next_earnings_date=None,
            trading_days_to_earnings=None,
        )
        res_etf = evaluate_deterministic_gate(normal_etf, sample_rules, monthly_official_used=0)
        assert res_etf.passed is True

    @pytest.mark.parametrize(
        ("days_to_earnings", "expected_passed"),
        [
            (6, True),
            (5, False),
            (1, False),
            (0, False),
            (-1, False),
            (-2, True),
        ],
    )
    def test_earnings_window_boundaries(
        self,
        days_to_earnings: int,
        expected_passed: bool,
        sample_rules: RulesConfig,
    ) -> None:
        bundle = make_evidence_bundle(
            action="BUY",
            next_earnings_date=date(2026, 3, 25),
            trading_days_to_earnings=days_to_earnings,
        )
        res = evaluate_deterministic_gate(bundle, sample_rules, monthly_official_used=0)
        assert res.passed is expected_passed
        if not expected_passed:
            assert "EARNINGS_WINDOW" in res.reasons

    @pytest.mark.parametrize(
        ("ret_20d", "above_ma20", "rsi_14", "expected_passed"),
        [
            (Decimal("16.0"), Decimal("11.0"), Decimal("65.0"), False),  # ret > 15 & ma20 > 10
            (Decimal("16.0"), Decimal("9.5"), Decimal("65.0"), True),   # ma20 <= 10 -> pass
            (Decimal("14.0"), Decimal("12.0"), Decimal("65.0"), True),  # ret <= 15 -> pass
            (Decimal("5.0"), Decimal("2.0"), Decimal("75.1"), False),   # RSI > 75 -> reject
            (Decimal("5.0"), Decimal("2.0"), Decimal("75.0"), True),    # RSI == 75 -> pass
        ],
    )
    def test_chasing_high_rules(
        self,
        ret_20d: Decimal,
        above_ma20: Decimal,
        rsi_14: Decimal,
        expected_passed: bool,
        sample_rules: RulesConfig,
    ) -> None:
        bundle = make_evidence_bundle(
            action="BUY",
            return_20d_pct=ret_20d,
            pct_above_ma20=above_ma20,
            rsi_14=rsi_14,
        )
        res = evaluate_deterministic_gate(bundle, sample_rules, monthly_official_used=0)
        assert res.passed is expected_passed
        if not expected_passed:
            assert "CHASING_HIGH" in res.reasons

    @pytest.mark.parametrize(
        ("overrides", "expected_reason"),
        [
            ({"ttm_net_income_usd": None}, "MISSING_REQUIRED_DATA:EARNINGS"),
            ({"ttm_diluted_eps": None}, "MISSING_REQUIRED_DATA:EARNINGS"),
            (
                {"next_earnings_date": None, "trading_days_to_earnings": None},
                "MISSING_REQUIRED_DATA:EARNINGS_DATE",
            ),
            ({"sector": None}, "MISSING_REQUIRED_DATA:SECTOR"),
            (
                {"ohlcv_bars_count": 30, "ma50": None},
                "MISSING_REQUIRED_DATA:PRICE_HISTORY",
            ),
        ],
    )
    def test_fail_closed_on_missing_equity_data(
        self,
        overrides: dict[str, object],
        expected_reason: str,
        sample_rules: RulesConfig,
    ) -> None:
        bundle = make_evidence_bundle(action="BUY", **overrides)  # type: ignore[arg-type]
        res = evaluate_deterministic_gate(bundle, sample_rules, monthly_official_used=0)
        assert res.passed is False
        assert expected_reason in res.reasons

    def test_monthly_quota_limit_3_and_reroll_bypass(
        self, sample_rules: RulesConfig
    ) -> None:
        bundle = make_evidence_bundle(mode="ARBITRATION", action="BUY")
        assert evaluate_deterministic_gate(bundle, sample_rules, monthly_official_used=2).passed
        at_limit = evaluate_deterministic_gate(bundle, sample_rules, monthly_official_used=3)
        assert at_limit.passed is False
        assert "MONTHLY_QUOTA_EXCEEDED" in at_limit.reasons

        # Rerolls bypass quota check so Store classifies them as INVALID_REROLL
        reroll_res = evaluate_deterministic_gate(
            bundle, sample_rules, monthly_official_used=3, is_reroll=True
        )
        assert reroll_res.passed is True


class TestSellSideExemptions:
    @pytest.mark.parametrize("action", ["SELL", "TRIM"])
    def test_sell_and_trim_exempt_from_all_buy_filters_and_half_discount(
        self,
        action: str,
        sample_rules: RulesConfig,
        ibkr_profile: AccountConstraintProfile,
    ) -> None:
        toxic_bundle = make_evidence_bundle(
            mode="ARBITRATION",
            ticker="TQQQ",
            action=action,
            security_type="EQUITY",
            is_leveraged_or_inverse_etf=True,
            ttm_net_income_usd=Decimal("-1000000"),
            ttm_diluted_eps=Decimal("-1.25"),
            next_earnings_date=date(2026, 3, 21),
            trading_days_to_earnings=1,
            return_20d_pct=Decimal("30.0"),
            pct_above_ma20=Decimal("18.0"),
            rsi_14=Decimal("82.0"),
            ohlcv_bars_count=30,
            ma50=None,
            sector=None,
            current_shares=Decimal("50"),
            current_market_value_usd=Decimal("6250.00"),
        )
        res = evaluate_deterministic_gate(
            toxic_bundle, sample_rules, monthly_official_used=0, profile=ibkr_profile
        )
        assert res.passed is True
        assert res.reasons == []
        assert res.sell_side_exempt is True
        # No 50% half-position discount for SELL/TRIM
        assert res.effective_max_position_pct == Decimal("15.0")


class TestAccountConstraintChecker:
    def test_whole_share_floor_rounding_commission_and_limit_only(
        self, ibkr_profile: AccountConstraintProfile
    ) -> None:
        # NAV = 100,000, effective_max_position_pct = 7.5% -> pos_cap = 7,500
        # Cash = 1,000, price = 100 -> 10 shares = $1000 + $1.00 min comm = $1001 > $1000 cash
        # Must floor to 9 shares ($900.00) + $1.00 comm = $901 <= $1000
        bundle = make_evidence_bundle(
            mode="ARBITRATION",
            action="BUY",
            last_price=Decimal("100.00"),
            account_nav_usd=Decimal("100000.00"),
            available_cash_usd=Decimal("1000.00"),
            profile=ibkr_profile,
        )
        res = evaluate_account_constraints(bundle, ibkr_profile, Decimal("7.5"))
        assert res.veto_triggered is False
        assert res.limit_only is True
        assert res.max_shares == Decimal("9")
        assert res.max_order_usd == Decimal("900.00")
        assert res.estimated_commission_usd == Decimal("1.00")

    def test_fractional_shares_and_zero_commission(
        self, schwab_profile: AccountConstraintProfile
    ) -> None:
        # Schwab: allow_fractional=True, zero commission, max_single=20% -> 10% after 50% discount
        # NAV = 10,000 -> pos_cap = 1,000, cash = 1,500, price = 300 -> max_shares = 3.33333333
        bundle = make_evidence_bundle(
            mode="ARBITRATION",
            account_id="Schwab-Personal-USD",
            action="BUY",
            last_price=Decimal("300.00"),
            account_nav_usd=Decimal("10000.00"),
            available_cash_usd=Decimal("1500.00"),
            profile=schwab_profile,
        )
        res = evaluate_account_constraints(bundle, schwab_profile, Decimal("10.0"))
        assert res.veto_triggered is False
        assert res.limit_only is True
        assert res.max_order_usd == Decimal("1000.00")
        assert res.max_shares == Decimal("3.33333333")
        assert res.estimated_commission_usd == Decimal("0.00")

    def test_min_order_notional_single_pos_and_sector_caps(
        self, ibkr_profile: AccountConstraintProfile
    ) -> None:
        # Below min_order_notional_usd ($500)
        low_cash = make_evidence_bundle(
            action="BUY",
            last_price=Decimal("100.00"),
            account_nav_usd=Decimal("100000.00"),
            available_cash_usd=Decimal("450.00"),
            profile=ibkr_profile,
        )
        res_cash = evaluate_account_constraints(low_cash, ibkr_profile, Decimal("7.5"))
        assert res_cash.veto_triggered is True
        assert "INSUFFICIENT_CASH_OR_BELOW_MIN_ORDER" in res_cash.reasons

        # Single position cap reached (current $8,000 >= 7.5% of $100,000 = $7,500)
        pos_full = make_evidence_bundle(
            action="ADD",
            last_price=Decimal("100.00"),
            account_nav_usd=Decimal("100000.00"),
            available_cash_usd=Decimal("20000.00"),
            current_shares=Decimal("80"),
            current_market_value_usd=Decimal("8000.00"),
            current_sector_value_usd=Decimal("8000.00"),
            profile=ibkr_profile,
        )
        res_pos = evaluate_account_constraints(pos_full, ibkr_profile, Decimal("7.5"))
        assert res_pos.veto_triggered is True
        assert "SINGLE_POSITION_CAP_REACHED" in res_pos.reasons

        # Sector cap reached (current sector $35,000 >= 35% of $100,000)
        sec_full = make_evidence_bundle(
            action="BUY",
            last_price=Decimal("100.00"),
            account_nav_usd=Decimal("100000.00"),
            available_cash_usd=Decimal("20000.00"),
            current_sector_value_usd=Decimal("35000.00"),
            profile=ibkr_profile,
        )
        res_sec = evaluate_account_constraints(sec_full, ibkr_profile, Decimal("7.5"))
        assert res_sec.veto_triggered is True
        assert "SECTOR_CONCENTRATION_CAP_REACHED" in res_sec.reasons

        # Proposed notional exceeds cap
        over_prop = make_evidence_bundle(
            action="BUY",
            proposed_notional_usd=Decimal("9000.00"),
            last_price=Decimal("100.00"),
            account_nav_usd=Decimal("100000.00"),
            available_cash_usd=Decimal("20000.00"),
            profile=ibkr_profile,
        )
        res_prop = evaluate_account_constraints(over_prop, ibkr_profile, Decimal("7.5"))
        assert res_prop.veto_triggered is True
        assert any("PROPOSED_NOTIONAL_EXCEEDS_CAP" in r for r in res_prop.reasons)

    def test_zero_or_negative_nav_triggers_code_veto(
        self, ibkr_profile: AccountConstraintProfile
    ) -> None:
        for nav in (Decimal("0"), Decimal("-500.00")):
            bundle = make_evidence_bundle(
                action="BUY",
                account_nav_usd=nav,
                available_cash_usd=Decimal("1000.00"),
                profile=ibkr_profile,
            )
            res = evaluate_account_constraints(bundle, ibkr_profile, Decimal("7.5"))
            assert res.veto_triggered is True
            assert "INVALID_OR_ZERO_ACCOUNT_NAV" in res.reasons

    def test_sell_trim_holdings_and_fractional_validation(
        self, ibkr_profile: AccountConstraintProfile
    ) -> None:
        # Zero holdings -> INSUFFICIENT_HOLDINGS
        no_pos = make_evidence_bundle(
            action="SELL",
            current_shares=Decimal("0"),
            current_market_value_usd=Decimal("0.00"),
            profile=ibkr_profile,
        )
        res_none = evaluate_account_constraints(no_pos, ibkr_profile, Decimal("15.0"))
        assert res_none.veto_triggered is True
        assert "INSUFFICIENT_HOLDINGS" in res_none.reasons

        # Proposed shares > current_shares -> PROPOSED_EXCEEDS_HOLDINGS
        too_many = make_evidence_bundle(
            action="TRIM",
            proposed_shares=Decimal("15"),
            current_shares=Decimal("10"),
            current_market_value_usd=Decimal("1250.00"),
            profile=ibkr_profile,
        )
        res_many = evaluate_account_constraints(too_many, ibkr_profile, Decimal("15.0"))
        assert res_many.veto_triggered is True
        assert "PROPOSED_EXCEEDS_HOLDINGS" in res_many.reasons

        # Partial fractional trim when allow_fractional=False -> FRACTIONAL_SHARES_FORBIDDEN
        partial_frac = make_evidence_bundle(
            action="TRIM",
            proposed_shares=Decimal("2.5"),
            current_shares=Decimal("10.5"),
            current_market_value_usd=Decimal("1312.50"),
            profile=ibkr_profile,
        )
        res_frac = evaluate_account_constraints(partial_frac, ibkr_profile, Decimal("15.0"))
        assert res_frac.veto_triggered is True
        assert "FRACTIONAL_SHARES_FORBIDDEN" in res_frac.reasons

        # Exact full liquidation of fractional holding IS allowed
        full_liq = make_evidence_bundle(
            action="SELL",
            proposed_shares=Decimal("10.5"),
            current_shares=Decimal("10.5"),
            current_market_value_usd=Decimal("1312.50"),
            profile=ibkr_profile,
        )
        res_full = evaluate_account_constraints(full_liq, ibkr_profile, Decimal("15.0"))
        assert res_full.veto_triggered is False

        # allow_market_order=True -> limit_only=False
        mkt_ok_profile = ibkr_profile.model_copy(update={"allow_market_order": True})
        ok_sell = make_evidence_bundle(
            action="SELL",
            current_shares=Decimal("10"),
            current_market_value_usd=Decimal("1250.00"),
            profile=mkt_ok_profile,
        )
        res_ok = evaluate_account_constraints(ok_sell, mkt_ok_profile, Decimal("15.0"))
        assert res_ok.veto_triggered is False
        assert res_ok.limit_only is False

    def test_flat_commission_config_path(self) -> None:
        flat_profile = AccountConstraintProfile(
            account_id="Flat-Acct",
            pp_account_name="Flat Securities",
            pp_cash_account_name="Flat Cash",
            allow_fractional=False,
            allow_market_order=False,
            commission=CommissionConfig(type="flat", flat_usd=Decimal("4.95")),
            max_single_position_pct=Decimal("20.0"),
            max_sector_pct=Decimal("40.0"),
            min_order_notional_usd=Decimal("100.0"),
        )
        bundle = make_evidence_bundle(
            account_id="Flat-Acct",
            action="BUY",
            last_price=Decimal("100.00"),
            account_nav_usd=Decimal("10000.00"),
            available_cash_usd=Decimal("1000.00"),
            profile=flat_profile,
        )
        res = evaluate_account_constraints(bundle, flat_profile, Decimal("10.0"))
        assert res.veto_triggered is False
        assert res.max_shares == Decimal("9")
        assert res.estimated_commission_usd == Decimal("4.95")

    def test_proposed_below_min_order_below_one_share_and_zero_cash_fractional(
        self,
        ibkr_profile: AccountConstraintProfile,
        schwab_profile: AccountConstraintProfile,
    ) -> None:
        # 1. Explicit proposed_notional_usd < min_order_notional_usd ($500)
        small_notional = make_evidence_bundle(
            action="BUY",
            proposed_notional_usd=Decimal("300.00"),
            last_price=Decimal("100.00"),
            account_nav_usd=Decimal("100000.00"),
            available_cash_usd=Decimal("20000.00"),
            profile=ibkr_profile,
        )
        res_small_notional = evaluate_account_constraints(
            small_notional, ibkr_profile, Decimal("7.5")
        )
        assert res_small_notional.veto_triggered is True
        assert "PROPOSED_BELOW_MIN_ORDER_NOTIONAL" in res_small_notional.reasons

        # 2. Explicit proposed_shares * last_price < min_order_notional_usd ($500)
        small_shares = make_evidence_bundle(
            action="BUY",
            proposed_shares=Decimal("4"),
            last_price=Decimal("100.00"),
            account_nav_usd=Decimal("100000.00"),
            available_cash_usd=Decimal("20000.00"),
            profile=ibkr_profile,
        )
        res_small_shares = evaluate_account_constraints(
            small_shares, ibkr_profile, Decimal("7.5")
        )
        assert res_small_shares.veto_triggered is True
        assert "PROPOSED_BELOW_MIN_ORDER_NOTIONAL" in res_small_shares.reasons

        # 3. Explicit proposed_notional_usd >= min_order_notional_usd ($500) but < 1 whole share
        sub_share_notional = make_evidence_bundle(
            action="BUY",
            proposed_notional_usd=Decimal("600.00"),
            last_price=Decimal("800.00"),
            account_nav_usd=Decimal("100000.00"),
            available_cash_usd=Decimal("20000.00"),
            profile=ibkr_profile,
        )
        res_sub_share = evaluate_account_constraints(
            sub_share_notional, ibkr_profile, Decimal("7.5")
        )
        assert res_sub_share.veto_triggered is True
        assert "PROPOSED_BELOW_ONE_WHOLE_SHARE" in res_sub_share.reasons

        # 4. $0.00 available cash when allow_fractional=True and min_order_notional_usd=0
        zero_min_profile = schwab_profile.model_copy(
            update={"min_order_notional_usd": Decimal("0")}
        )
        zero_cash = make_evidence_bundle(
            account_id="Schwab-Personal-USD",
            action="BUY",
            last_price=Decimal("100.00"),
            account_nav_usd=Decimal("50000.00"),
            available_cash_usd=Decimal("0.00"),
            profile=zero_min_profile,
        )
        res_zero_cash = evaluate_account_constraints(
            zero_cash, zero_min_profile, Decimal("10.0")
        )
        assert res_zero_cash.veto_triggered is True
        assert "INSUFFICIENT_CASH_OR_BELOW_MIN_ORDER" in res_zero_cash.reasons
