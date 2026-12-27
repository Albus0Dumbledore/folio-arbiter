"""Clean wrapper delegating TradingAgentsGraph to arbitration.workflow.graph."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from arbitration.config import RuntimeConfig, load_runtime_config
from arbitration.contracts.request import ArbitrationRequest
from arbitration.contracts.verdict import FinalArbitrationResult
from arbitration.workflow.graph import ArbitrationWorkflow


class TradingAgentsGraph:
    """Thin delegation wrapper from legacy entrypoint to ArbitrationWorkflow."""

    def __init__(
        self,
        runtime_config: RuntimeConfig | None = None,
        **deps: Any,
    ) -> None:
        self.runtime_config = runtime_config or load_runtime_config()
        self.workflow = ArbitrationWorkflow(self.runtime_config, **deps)

    async def arbitrate(
        self,
        request: ArbitrationRequest,
        *,
        now_utc: datetime | None = None,
        run_id: str | None = None,
    ) -> FinalArbitrationResult:
        """Run blind pre-trade arbitration asynchronously."""
        return await self.workflow.run(request, now_utc=now_utc, run_id=run_id)
