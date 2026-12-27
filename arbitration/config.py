from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Literal

import yaml
from dotenv import dotenv_values
from pydantic import AliasChoices, BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def extract_provider(model_id: str) -> str:
    """Extract normalized provider prefix from '<provider>/<model>'."""
    if "/" not in model_id:
        raise ValueError(f"Model ID must use '<provider>/<model>' format, got: {model_id!r}")
    provider, model_name = model_id.split("/", 1)
    provider_clean = provider.strip().lower()
    if not provider_clean or not model_name.strip():
        raise ValueError(f"Model ID must have non-empty provider and model name, got: {model_id!r}")
    return provider_clean


def validate_distinct_providers(model_a: str, model_b: str) -> tuple[str, str]:
    """Assert MODEL_A and MODEL_B belong to distinct native model providers."""
    provider_a = extract_provider(model_a)
    provider_b = extract_provider(model_b)
    if provider_a == provider_b:
        raise ValueError(
            f"Heterogeneous panel requires distinct providers, got {provider_a!r} for both "
            f"{model_a!r} and {model_b!r}"
        )
    return provider_a, provider_b


class EtfBlacklistConfig(BaseModel):
    block_leveraged_or_inverse: bool = True
    explicit_symbols: list[str] = Field(
        default_factory=lambda: [
            "SQQQ",
            "TQQQ",
            "SOXL",
            "SOXS",
            "UVXY",
            "SVXY",
            "SPXU",
            "SPXS",
            "NVDL",
            "NVDS",
            "TSLL",
            "TSLQ",
        ]
    )
    name_keywords: list[str] = Field(
        default_factory=lambda: [
            "2x",
            "3x",
            "-1x",
            "-2x",
            "-3x",
            "UltraPro",
            "UltraShort",
            "Inverse",
            "Bear",
            "Leveraged",
            "Short",
        ]
    )


class NegativeEarningsConfig(BaseModel):
    enabled: bool = True
    exempt_normal_etf: bool = True
    require_positive_ttm_net_income: bool = True
    require_positive_ttm_eps: bool = True


class EarningsWindowConfig(BaseModel):
    enabled: bool = True
    exempt_normal_etf: bool = True
    block_trading_days_before: int = 5
    block_trading_days_after: int = 1


class ChasingHighConfig(BaseModel):
    enabled: bool = True
    return_20d_max_pct: Decimal = Decimal("15.0")
    above_ma20_max_pct: Decimal = Decimal("10.0")
    rsi_14_max: Decimal = Decimal("75.0")


class ArbitrationQuotaConfig(BaseModel):
    monthly_official_limit: int = 3
    self_audit_exempt_from_quota: bool = True
    half_position_discount_ratio: Decimal = Decimal("0.50")


class DeterministicGateConfig(BaseModel):
    fail_closed_on_missing_data: bool = True
    block_actions_always: list[str] = Field(default_factory=lambda: ["SHORT"])
    buy_side_actions: list[str] = Field(default_factory=lambda: ["BUY", "ADD"])
    sell_side_exempt_actions: list[str] = Field(default_factory=lambda: ["TRIM", "SELL"])
    etf_blacklist: EtfBlacklistConfig = Field(default_factory=EtfBlacklistConfig)
    negative_earnings: NegativeEarningsConfig = Field(default_factory=NegativeEarningsConfig)
    earnings_window: EarningsWindowConfig = Field(default_factory=EarningsWindowConfig)
    chasing_high: ChasingHighConfig = Field(default_factory=ChasingHighConfig)
    arbitration_quota: ArbitrationQuotaConfig = Field(default_factory=ArbitrationQuotaConfig)


class AntiRerollConfig(BaseModel):
    lock_window_days: int = 7
    self_audit_disclosure_lookback_days: int = 7


class ConsensusConfig(BaseModel):
    temperature: float = Field(default=0.15, ge=0.0, le=0.15)
    min_confidence_threshold: float = Field(default=0.75, ge=0.0, le=1.0)
    max_debate_rebuttal_rounds: int = Field(default=1, ge=0, le=1)
    require_distinct_providers: bool = True


class RulesConfig(BaseModel):
    deterministic_gate: DeterministicGateConfig = Field(default_factory=DeterministicGateConfig)
    anti_reroll: AntiRerollConfig = Field(default_factory=AntiRerollConfig)
    consensus: ConsensusConfig = Field(default_factory=ConsensusConfig)


class CommissionConfig(BaseModel):
    type: Literal["per_share_with_min", "zero", "flat"]
    per_share_usd: Decimal = Decimal("0")
    min_usd: Decimal = Decimal("0")
    max_pct_of_notional: Decimal = Decimal("1")
    flat_usd: Decimal = Decimal("0")


class AccountConstraintProfile(BaseModel):
    account_id: str
    pp_account_name: str
    pp_cash_account_name: str
    allow_fractional: bool
    allow_margin: bool = False
    allow_short: bool = False
    allow_market_order: bool = False
    commission: CommissionConfig
    max_single_position_pct: Decimal
    max_sector_pct: Decimal
    min_order_notional_usd: Decimal


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    model_a: str = "gemini/gemini-2.5-pro"
    model_b: str = "deepseek/deepseek-chat"
    gemini_api_key: str | None = None
    gemini_api_base: str | None = None
    deepseek_api_key: str | None = None
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None

    pp_mcp_url: str = "http://127.0.0.1:5712/mcp"
    pp_mcp_token: str | None = Field(
        default=None,
        validation_alias=AliasChoices("PP_MCP_TOKEN", "PP_MCP_FolioLab", "pp_mcp_token"),
    )
    pp_file_alias: str | None = None
    pp_xml_path: str | None = None

    db_path: str = "data/arbiter.db"
    cards_dir: str = "data/cards"
    rules_path: str = "config/rules.yaml"
    accounts_path: str = "config/accounts_constraints.yaml"

    langfuse_public_key: str | None = None
    langfuse_secret_key: str | None = None
    langfuse_host: str | None = None
    webhook_url: str | None = None


class RuntimeConfig(BaseModel):
    settings: AppSettings
    rules: RulesConfig
    accounts: dict[str, AccountConstraintProfile]


def load_rules_config(path: str | Path) -> RulesConfig:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return RulesConfig.model_validate(raw)


def load_accounts_config(path: str | Path) -> dict[str, AccountConstraintProfile]:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    accounts_raw = raw.get("accounts") or {}
    profiles: dict[str, AccountConstraintProfile] = {}
    for account_id, payload in accounts_raw.items():
        merged = {"account_id": account_id, **payload}
        profiles[account_id] = AccountConstraintProfile.model_validate(merged)
    return profiles


def load_runtime_config(
    settings: AppSettings | None = None,
    *,
    env_file: str | Path | None = None,
) -> RuntimeConfig:
    if settings is None:
        if env_file is not None:
            explicit_vals = {
                k.lower(): v
                for k, v in dotenv_values(env_file).items()
                if v is not None
            }
            settings = AppSettings(_env_file=env_file, **explicit_vals)
        else:
            settings = AppSettings()
    rules = load_rules_config(settings.rules_path)
    accounts = load_accounts_config(settings.accounts_path)
    if rules.consensus.require_distinct_providers:
        validate_distinct_providers(settings.model_a, settings.model_b)
    return RuntimeConfig(settings=settings, rules=rules, accounts=accounts)
