"""Heterogeneous LiteLLM + Instructor structured output client (with native Gemini REST base URL support)."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any, Protocol, TypeVar, runtime_checkable

import httpx
import instructor
import litellm
from pydantic import BaseModel, ValidationError

from arbitration.config import extract_provider, validate_distinct_providers

T = TypeVar("T", bound=BaseModel)

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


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


def _compute_token_cost_usd(model_id: str, prompt_tokens: int, completion_tokens: int) -> Decimal:
    """Compute USD cost from token counts via litellm cost tables, safely falling back to 0."""
    if prompt_tokens <= 0 and completion_tokens <= 0:
        return Decimal("0")
    try:
        prompt_cost, completion_cost = litellm.cost_per_token(
            model=model_id,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )
        total = Decimal(str(prompt_cost)) + Decimal(str(completion_cost))
        if total.is_finite() and total >= 0:
            return total
    except Exception:
        pass
    return Decimal("0")


def _extract_json_payload(raw_text: str) -> str:
    cleaned = _CODE_FENCE_RE.sub("", raw_text.strip()).strip()
    if cleaned.startswith("{") or cleaned.startswith("["):
        return cleaned
    start_obj = cleaned.find("{")
    end_obj = cleaned.rfind("}")
    if start_obj != -1 and end_obj != -1 and end_obj > start_obj:
        return cleaned[start_obj : end_obj + 1]
    return cleaned


class HeterogeneousLLMClient:
    """LiteLLM + Instructor client enforcing distinct native providers and low temperature.

    When `api_bases["gemini"]` is configured, routes Gemini calls directly to the native
    Google Gemini REST endpoint `{api_base}/models/{model_name}:generateContent` with
    `x-goog-api-key` authentication, strict JSON mode, and Pydantic v2 validation retries.
    """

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
        api_bases: dict[str, str | None] | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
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
        self._has_custom_completion = completion_fn is not None
        self._completion_fn = completion_fn or litellm.acompletion
        self._api_keys = {k.lower(): v for k, v in (api_keys or {}).items() if v}
        self._api_bases = {k.lower(): v.rstrip("/") for k, v in (api_bases or {}).items() if v}
        self._http_transport = http_transport

    @staticmethod
    def _select_instructor_mode(model_id: str) -> instructor.Mode:
        lowered = model_id.lower()
        if "reasoner" in lowered or "r1" in lowered:
            return instructor.Mode.MD_JSON
        return instructor.Mode.JSON

    async def _call_gemini_native_rest(
        self,
        *,
        model_id: str,
        model_name: str,
        api_base: str,
        api_key: str,
        messages: list[dict[str, str]],
        response_model: type[T],
        temperature: float,
        timeout: float,
        max_retries: int,
    ) -> tuple[T, str, Decimal]:
        url = f"{api_base.rstrip('/')}/models/{model_name}:generateContent"
        schema_json = json.dumps(response_model.model_json_schema(), ensure_ascii=False)

        system_parts: list[str] = []
        contents: list[dict[str, Any]] = []
        for msg in messages:
            role = msg.get("role", "user").lower()
            text = str(msg.get("content", ""))
            if role == "system":
                system_parts.append(text)
            elif role == "assistant":
                contents.append({"role": "model", "parts": [{"text": text}]})
            else:
                contents.append({"role": "user", "parts": [{"text": text}]})

        system_parts.append(
            "Output ONLY one strictly valid JSON object (no markdown fences, no commentary) "
            f"conforming exactly to this JSON Schema:\n{schema_json}"
        )
        system_instruction = {"parts": [{"text": "\n\n".join(system_parts)}]}
        headers = {
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        }

        last_error: Exception | None = None
        total_cost = Decimal("0")
        attempts = max(1, max_retries + 1)

        client_kwargs: dict[str, Any] = {"timeout": timeout}
        if self._http_transport is not None:
            client_kwargs["transport"] = self._http_transport

        async with httpx.AsyncClient(**client_kwargs) as client:
            for attempt in range(attempts):
                body: dict[str, Any] = {
                    "systemInstruction": system_instruction,
                    "contents": contents,
                    "generationConfig": {
                        "temperature": temperature,
                        "maxOutputTokens": 4096,
                        "responseMimeType": "application/json",
                    },
                }
                resp = await client.post(url, headers=headers, json=body)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < attempts - 1:
                    await asyncio.sleep(min(2.0**attempt, 4.0))
                    continue
                resp.raise_for_status()
                payload = resp.json()

                usage = payload.get("usageMetadata") or {}
                prompt_tokens = int(usage.get("promptTokenCount") or 0)
                cand_tokens = int(usage.get("candidatesTokenCount") or 0)
                thought_tokens = int(usage.get("thoughtsTokenCount") or 0)
                total_cost += _compute_token_cost_usd(
                    model_id, prompt_tokens, cand_tokens + thought_tokens
                )

                candidates = payload.get("candidates") or []
                parts = (
                    ((candidates[0].get("content") or {}).get("parts") or [])
                    if candidates
                    else []
                )
                raw_text = "".join(
                    str(p.get("text", "")) for p in parts if isinstance(p, dict) and not p.get("thought")
                ).strip()
                if not raw_text:
                    raw_text = "".join(
                        str(p.get("text", "")) for p in parts if isinstance(p, dict)
                    ).strip()

                json_candidate = _extract_json_payload(raw_text)
                try:
                    parsed = response_model.model_validate_json(json_candidate)
                    return parsed, raw_text, total_cost
                except ValidationError as exc:
                    last_error = exc
                    if attempt < attempts - 1:
                        contents.append({"role": "model", "parts": [{"text": raw_text or "{}"}]})
                        contents.append(
                            {
                                "role": "user",
                                "parts": [
                                    {
                                        "text": (
                                            "Your previous JSON failed schema validation:\n"
                                            f"{exc}\n\n"
                                            "Return a corrected JSON object strictly matching the schema."
                                        )
                                    }
                                ],
                            }
                        )
                        continue
                    raise

        if last_error is not None:
            raise last_error
        raise RuntimeError(f"Gemini native REST call failed for {model_id}")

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

        try:
            provider = extract_provider(model_id)
            model_name = model_id.split("/", 1)[1].strip()
        except ValueError:
            provider = ""
            model_name = model_id

        if (
            not self._has_custom_completion
            and provider == "gemini"
            and "gemini" in self._api_bases
            and "gemini" in self._api_keys
        ):
            return await self._call_gemini_native_rest(
                model_id=model_id,
                model_name=model_name,
                api_base=self._api_bases["gemini"],
                api_key=self._api_keys["gemini"],
                messages=messages,
                response_model=response_model,
                temperature=eff_temp,
                timeout=eff_timeout,
                max_retries=eff_retries,
            )

        mode = self._select_instructor_mode(model_id)
        client = instructor.from_litellm(self._completion_fn, mode=mode)

        extra_kwargs: dict[str, Any] = {}
        if provider and provider in self._api_keys:
            extra_kwargs["api_key"] = self._api_keys[provider]
        if provider and provider in self._api_bases:
            extra_kwargs["api_base"] = self._api_bases[provider]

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
