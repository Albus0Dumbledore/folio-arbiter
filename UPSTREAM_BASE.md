# Upstream Base & Provenance

- **Upstream Repository**: `https://github.com/TauricResearch/TradingAgents`
- **Upstream Tag**: `v0.7.1`
- **Upstream Commit**: `c4544913a14ed3df5f1ed7b9e8483270ce20682a`
- **License**: Apache License 2.0 (preserved verbatim in `LICENSE`)

## Modification Summary (`TradingAgents v0.7.1` -> `folio-arbiter`)

### Deleted Upstream Modules
- `tradingagents/agents/analysts/` (`fundamentals_analyst.py`, `market_analyst.py`, `news_analyst.py`, `sentiment_analyst.py`, `turn.py`, `__init__.py`) — replaced by deterministic `EvidenceBundle` freezing (`arbitration/providers/`).
- `tradingagents/agents/risk_mgmt/` (`aggressive_debator.py`, `conservative_debator.py`, `neutral_debator.py`, `__init__.py`) — replaced by two-layer symmetric risk controls (`arbitration/gates/` + `JudgeVerdict.risk_veto`).
- `tradingagents/agents/trader/` (`trader.py`, `__init__.py`) — removed (decision-support only, zero auto-trading).
- `tradingagents/agents/managers/` (`portfolio_manager.py`, `research_manager.py`, `__init__.py`) — replaced by pure-code `DeterministicArbiter`.
- `tradingagents/memory/` (`log.py`, `reflection.py`, `settlement.py`, `__init__.py`) — removed to prevent cross-run reflection bias.
- `tradingagents/dataflows/` — replaced by `arbitration/providers/`.
- `tradingagents/llm_clients/` — replaced by `arbitration/workflow/llm_client.py` (`LiteLLM` + `Instructor`).
- `tradingagents/agents/context.py`, `post_screen.py`, `rating.py`, `schemas.py`, `state.py`, `structured.py`, `tools.py`.
- `tradingagents/backtest.py`, `portfolio.py`, `reporting.py`, `report_html.py`, `default_config.py`.
- `tradingagents/graph/analyst_execution.py`, `checkpointer.py`, `conditional_logic.py`, `propagation.py`, `setup.py`.
- `cli/`, `main.py`, `requirements.txt`, `Dockerfile`, `docker-compose.yml`, `.dockerignore`, `.env.enterprise.example`, and obsolete upstream `tests/`.

### Retained & Refactored Upstream Modules
- `tradingagents/__init__.py` — stripped implicit `dotenv` side effects; exports `__version__ = "0.7.1-arb"`.
- `tradingagents/agents/__init__.py` — exports `researchers` only.
- `tradingagents/agents/researchers/` (`bull_researcher.py`, `bear_researcher.py`, `__init__.py`) — refactored for frozen `EvidenceBundle` consumption and structured `DebateTurn` outputs.
- `tradingagents/graph/__init__.py`, `tradingagents/graph/trading_graph.py` — refactored into the deterministic `ArbitrationGraphState` LangGraph workflow.

### Added `folio-arbiter` Modules
- `arbitration/contracts/` — strict Pydantic v2 blind-review `ArbitrationRequest`, `EvidenceBundle`, `JudgeVerdict`, `FinalArbitrationResult`, `attribution`, `store` protocol, `sizing`, and canonical `SHA-256` hashing.
- `arbitration/config.py` — typed `RulesConfig`, `AccountConstraintProfile`, `AppSettings`, and distinct-provider assertion (`validate_distinct_providers`).
- `arbitration/providers/` — `OpenBBMarketProvider`, read-only `PortfolioLedgerProvider`, `pp_mcp_ledger` (14-tool read-only whitelist), `pp_xml_ledger`, and `evidence_freezer`.
- `arbitration/gates/` — fail-closed `DeterministicGate` and Layer-1 `AccountConstraintChecker` (`CODE_VETO`).
- `arbitration/audit/` — SQLite WAL hash-chained `AuditStore`, 7-day anti-reroll lock, monthly quota accounting, isolated `post_verdict_notes`, and optional Langfuse hook.
- `arbitration/workflow/` — `HeterogeneousLLMClient`, role-swapped 1-round `debate`, parallel blind `consensus`, pure-code `DeterministicArbiter`, and LangGraph `graph`.
- `arbitration/render/`, `arbitration/attribution/`, `arbitration/cli/`, `arbitration/api/`, and `web/`.
