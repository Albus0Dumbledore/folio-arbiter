"""Unit tests for Pydantic v2 blind-review contracts, provider checks, and SHA-256 determinism."""

from __future__ import annotations

import tomllib
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from arbitration.config import validate_distinct_providers
from arbitration.contracts.hashing import compute_canonical_sha256
from arbitration.contracts.request import ArbitrationRequest
from arbitration.contracts.verdict import InvalidationCondition, JudgeVerdict
from tests.conftest import REPO_ROOT, make_evidence_bundle, make_judge_verdict

pytestmark = pytest.mark.unit


class TestArbitrationRequest:
    @pytest.mark.parametrize(
        "extra_field",
        [
            {"rationale": "Strong AI cycle"},
            {"human_rationale": "Feels cheap"},
            {"stance": "BULL"},
            {"thesis": "Buy the dip"},
            {"post_verdict_notes": "Must buy"},
            {"notes": "Urgent"},
            {"unknown_key": 123},
        ],
    )
    def test_rejects_extra_or_rationale_fields(self, extra_field: dict[str, object]) -> None:
        payload = {
            "mode": "ARBITRATION",
            "account_id": "IBKR-Joint-USD",
            "ticker": "NVDA",
            "action": "BUY",
            "horizon": "CORE",
            **extra_field,
        }
        with pytest.raises(ValidationError):
            ArbitrationRequest.model_validate(payload)

    def test_frozen_immutable(self) -> None:
        req = ArbitrationRequest(
            mode="ARBITRATION",
            account_id="IBKR-Joint-USD",
            ticker="NVDA",
            action="BUY",
            horizon="CORE",
        )
        with pytest.raises(ValidationError):
            req.ticker = "AAPL"  # type: ignore[misc]

    def test_sizing_mutual_exclusion_and_positive_constraints(self) -> None:
        with pytest.raises(ValidationError, match="cannot both be set"):
            ArbitrationRequest(
                mode="ARBITRATION",
                account_id="IBKR-Joint-USD",
                ticker="NVDA",
                action="BUY",
                horizon="CORE",
                proposed_notional_usd=Decimal("1000.00"),
                proposed_shares=Decimal("8"),
            )

        with pytest.raises(ValidationError):
            ArbitrationRequest(
                mode="ARBITRATION",
                account_id="IBKR-Joint-USD",
                ticker="NVDA",
                action="BUY",
                horizon="CORE",
                proposed_notional_usd=Decimal("0"),
            )

        with pytest.raises(ValidationError):
            ArbitrationRequest(
                mode="ARBITRATION",
                account_id="IBKR-Joint-USD",
                ticker="NVDA",
                action="BUY",
                horizon="CORE",
                proposed_shares=Decimal("-1"),
            )

    def test_preserves_decimal_precision(self) -> None:
        req_notional = ArbitrationRequest(
            mode="SELF_AUDIT",
            account_id="Schwab-Personal-USD",
            ticker="BRK.B",
            action="ADD",
            horizon="SWING",
            proposed_notional_usd="1234.5678",  # type: ignore[arg-type]
        )
        assert isinstance(req_notional.proposed_notional_usd, Decimal)
        assert req_notional.proposed_notional_usd == Decimal("1234.5678")

        req_shares = ArbitrationRequest(
            mode="ARBITRATION",
            account_id="Schwab-Personal-USD",
            ticker="AAPL",
            action="TRIM",
            horizon="CORE",
            proposed_shares="3.14159265",  # type: ignore[arg-type]
        )
        assert isinstance(req_shares.proposed_shares, Decimal)
        assert req_shares.proposed_shares == Decimal("3.14159265")


class TestJudgeVerdict:
    def test_risk_veto_requires_reason_and_reject_verdict(self) -> None:
        base_kwargs = {
            "confidence": 0.90,
            "recommended_position_cap_pct": Decimal("0"),
            "core_thesis": "Tail risk too severe [FUND]",
            "top_3_fatal_risks": ["Risk 1 [MKT]", "Risk 2 [FUND]", "Risk 3 [N1]"],
            "invalidation_conditions": [
                InvalidationCondition(
                    metric="PRICE_BELOW",
                    threshold="100.00 USD",
                    rationale="Support breach",
                )
            ],
            "cited_evidence_ids": ["MKT", "FUND"],
        }

        with pytest.raises(ValidationError, match="risk_veto_reason"):
            JudgeVerdict(verdict="REJECT", risk_veto=True, risk_veto_reason=None, **base_kwargs)

        with pytest.raises(ValidationError, match="risk_veto_reason"):
            JudgeVerdict(verdict="REJECT", risk_veto=True, risk_veto_reason="", **base_kwargs)

        for non_reject in ("APPROVE", "APPROVE_REDUCED"):
            with pytest.raises(ValidationError, match="verdict must be 'REJECT'"):
                JudgeVerdict(
                    verdict=non_reject,  # type: ignore[arg-type]
                    risk_veto=True,
                    risk_veto_reason="Severe accounting risk [FUND]",
                    **base_kwargs,
                )

        valid_veto = JudgeVerdict(
            verdict="REJECT",
            risk_veto=True,
            risk_veto_reason="Severe liquidity crunch [N1]",
            **base_kwargs,
        )
        assert valid_veto.risk_veto is True
        assert valid_veto.verdict == "REJECT"

    def test_extra_forbid_and_list_cardinalities(self) -> None:
        v = make_judge_verdict()
        assert len(v.top_3_fatal_risks) == 3
        with pytest.raises(ValidationError):
            JudgeVerdict.model_validate({**v.model_dump(), "extra_field": "nope"})


class TestProviderValidationAndDependencies:
    @pytest.mark.parametrize(
        ("model_a", "model_b"),
        [
            ("openai/gpt-4o", "openai/o3-mini"),
            ("gemini/gemini-2.5-pro", "gemini/gemini-2.5-flash"),
            ("GEMINI/gemini-2.5-pro", "gemini/gemini-2.5-flash"),
            ("deepseek/deepseek-chat", "deepseek/deepseek-reasoner"),
        ],
    )
    def test_validate_distinct_providers_rejects_same_provider(
        self, model_a: str, model_b: str
    ) -> None:
        with pytest.raises(ValueError, match="distinct providers"):
            validate_distinct_providers(model_a, model_b)

    @pytest.mark.parametrize(
        ("model_a", "model_b"),
        [
            ("gpt-4o", "deepseek/deepseek-chat"),
            ("gemini/gemini-2.5-pro", "deepseek-chat"),
            ("/gemini-2.5-pro", "deepseek/deepseek-chat"),
            ("gemini/", "deepseek/deepseek-chat"),
        ],
    )
    def test_validate_distinct_providers_rejects_missing_prefix(
        self, model_a: str, model_b: str
    ) -> None:
        with pytest.raises(ValueError):
            validate_distinct_providers(model_a, model_b)

    def test_validate_distinct_providers_accepts_heterogeneous_pair(self) -> None:
        pa, pb = validate_distinct_providers("gemini/gemini-2.5-pro", "deepseek/deepseek-chat")
        assert (pa, pb) == ("gemini", "deepseek")

    def test_pp_mcp_token_supports_foliolab_env_alias(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from arbitration.config import AppSettings

        monkeypatch.delenv("PP_MCP_TOKEN", raising=False)
        monkeypatch.setenv("PP_MCP_FolioLab", "alias-token-demo")
        settings = AppSettings(_env_file=None)
        assert settings.pp_mcp_token == "alias-token-demo"

        monkeypatch.setenv("PP_MCP_TOKEN", "primary-token-demo")
        settings_primary = AppSettings(_env_file=None)
        assert settings_primary.pp_mcp_token == "primary-token-demo"

    def test_pyproject_contains_zero_broker_trading_sdks(self) -> None:
        pyproject_path: Path = REPO_ROOT / "pyproject.toml"
        data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        project = data["project"]

        all_deps: list[str] = list(project.get("dependencies", []))
        for group_deps in (project.get("optional-dependencies") or {}).values():
            all_deps.extend(group_deps)

        dep_blob = "\n".join(all_deps).lower()
        forbidden_sdks = (
            "alpaca",
            "ib_insync",
            "ibapi",
            "schwab",
            "ccxt",
            "robin_stocks",
            "tradier",
            "etrade",
            "webull",
        )
        for sdk in forbidden_sdks:
            assert sdk not in dep_blob, f"Forbidden broker SDK {sdk!r} found in pyproject.toml"


class TestEvidenceBundleCanonicalSha256:
    def test_canonical_sha256_deterministic_and_scale_invariant(self) -> None:
        b1 = make_evidence_bundle(
            last_price=Decimal("125.00"),
            available_cash_usd=Decimal("25000.0"),
            frozen_at_utc=datetime(2026, 3, 20, 15, 0, tzinfo=UTC),
        )
        b2 = make_evidence_bundle(
            last_price=Decimal("125"),
            available_cash_usd=Decimal("25000.0000"),
            frozen_at_utc=datetime(2026, 3, 20, 15, 0, tzinfo=UTC),
        )
        assert b1.bundle_sha256 == b2.bundle_sha256
        assert b1.verify_sha256() is True
        assert b2.verify_sha256() is True

        # Canonical hashing treats -0 and 0 identically and avoids exponent notation
        assert compute_canonical_sha256({"x": Decimal("-0.00")}) == compute_canonical_sha256(
            {"x": Decimal("0")}
        )
        assert compute_canonical_sha256({"x": Decimal("1.5000")}) == compute_canonical_sha256(
            {"x": Decimal("1.5")}
        )

    def test_verify_sha256_detects_tampering(self) -> None:
        bundle = make_evidence_bundle()
        assert bundle.verify_sha256() is True

        tampered_market = bundle.market.model_copy(update={"last_price": Decimal("999.99")})
        tampered_bundle = bundle.model_copy(update={"market": tampered_market})
        assert tampered_bundle.verify_sha256() is False

        tampered_hash = bundle.model_copy(update={"bundle_sha256": "0" * 64})
        assert tampered_hash.verify_sha256() is False
