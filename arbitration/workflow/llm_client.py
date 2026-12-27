"""Heterogeneous LiteLLM + Instructor structured output client."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any, Protocol, TypeVar, runtime_checkable

import instructor
import litellm
from pydantic import BaseModel

from arbitration.config import extract_provider, validate_distinct_providers

T = TypeVar("T", bound=BaseModel)


@runtime_checkable
class StructuredLLMClient(Protocol):
    """Protocol for structured async LLM calls (allows clean unit-test mocking)."""

    async def call_structured(
        self,
        model_id: str,
        messages: list[dict[str, str]],
        response_model: type[T],
        temperature: float = 0.15,
        timeout: float = 45.0,
        max_retries: int = 2,
    ) -> tuple[T, str, Decimal]: ...


def _extract_raw_response_text(completion: Any) -> str:
    """Safely extract raw text/JSON representation from a LiteLLM ModelResponse."""
    if completion is None:
        return ""
    try:
        choices = getattr(completion, "choices", None)
        if choices:
            message = getattr(choices[0], "message", None)
            content = getattr(message, "content", None)
            if isinstance(content, str) and content:
                return content
            tool_calls = getattr(message, "tool_calls", None)
            if tool_calls:
                return str(tool_calls)
        model_dump_json = getattr(completion, "model_dump_json", None)
        if callable(model_dump_json):
            return str(model_dump_json())
    except Exception:
        pass
    return str(completion)


def _compute_completion_cost_usd(completion: Any) -> Decimal:
    """Compute completion cost in USD via litellm, falling back safely to 0."""
    if completion is None:
        return Decimal("0")
    try:
        cost = litellm.completion_cost(completion_response=completion)
        dec = Decimal(str(cost))
        if dec.is_finite() and dec >= 0:
            return dec
    except Exception:
        pass
    return Decimal("0")


class HeterogeneousLLMClient:
    """LiteLLM + Instructor client enforcing distinct native providers and low temperature."""

    def __init__(
        self,
        model_a: str,
        model_b: str,
        *,
        require_distinct_providers: bool = True,
        default_temperature: float = 0.15,
        default_timeout: float = 45.0,
        default_max_retries: int = 2,
        completion_fn: Callable[..., Awaitable[Any]] | None = None,
        api_keys: dict[str, str | None] | None = None,
    ) -> None:
        if require_distinct_providers:
            validate_distinct_providers(model_a, model_b)
        if default_temperature < 0.0 or default_temperature > 0.15:
            raise ValueError(
                f"temperature must be within [0.0, 0.15], got {default_temperature}"
            )

        self.model_a = model_a
        self.model_b = model_b
        self.require_distinct_providers = require_distinct_providers
        self.default_temperature = default_temperature
        self.default_timeout = default_timeout
        self.default_max_retries = default_max_retries
        self._completion_fn = completion_fn or litellm.acompletion
        self._api_keys = {k.lower(): v for k, v in (api_keys or {}).items() if v}

    @staticmethod
    def _select_instructor_mode(model_id: str) -> instructor.Mode:
        lowered = model_id.lower()
        if "reasoner" in lowered or "r1" in lowered:
            return instructor.Mode.MD_JSON
        return instructor.Mode.JSON

    async def call_structured(
        self,
        model_id: str,
        messages: list[dict[str, str]],
        response_model: type[T],
        temperature: float | None = None,
        timeout: float | None = None,
        max_retries: int | None = None,
    ) -> tuple[T, str, Decimal]:
        eff_temp = self.default_temperature if temperature is None else temperature
        if eff_temp < 0.0 or eff_temp > 0.15:
            raise ValueError(f"temperature must be within [0.0, 0.15], got {eff_temp}")
        eff_timeout = self.default_timeout if timeout is None else timeout
        eff_retries = self.default_max_retries if max_retries is None else max_retries

        mode = self._select_instructor_mode(model_id)
        client = instructor.from_litellm(self._completion_fn, mode=mode)

        extra_kwargs: dict[str, Any] = {}
        try:
            provider = extract_provider(model_id)
        except ValueError:
            provider = ""
        if provider and provider in self._api_keys:
            extra_kwargs["api_key"] = self._api_keys[provider]

        parsed, completion = await client.chat.completions.create_with_completion(
            model=model_id,
            messages=messages,
            response_model=response_model,
            temperature=eff_temp,
            timeout=eff_timeout,
            max_retries=eff_retries,
            **extra_kwargs,
        )
        raw_text = _extract_raw_response_text(completion)
        cost_usd = _compute_completion_cost_usd(completion)
        return parsed, raw_text, cost_usd
