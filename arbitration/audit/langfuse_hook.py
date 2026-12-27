from __future__ import annotations

from typing import Any


class TraceHandle:
    """Safe trace handle that degrades to a no-op when Langfuse is unavailable."""

    def __init__(self, trace: Any | None = None, trace_id: str | None = None) -> None:
        self._trace = trace
        self._trace_id = trace_id

    @property
    def trace_id(self) -> str | None:
        if self._trace_id:
            return self._trace_id
        if self._trace is not None:
            return getattr(self._trace, "id", None)
        return None

    def span(
        self,
        name: str,
        *,
        input_data: Any = None,
        output_data: Any = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if self._trace is None:
            return
        try:
            span_obj = self._trace.span(
                name=name,
                input=input_data,
                output=output_data,
                metadata=metadata or {},
            )
            if hasattr(span_obj, "end"):
                span_obj.end()
        except Exception:
            return

    def score(
        self,
        name: str,
        value: float | int | str,
        *,
        comment: str | None = None,
    ) -> None:
        if self._trace is None:
            return
        try:
            self._trace.score(name=name, value=value, comment=comment)
        except Exception:
            return


class LangfuseHook:
    """Optional Langfuse observability wrapper with clean no-op fallback."""

    def __init__(
        self,
        *,
        public_key: str | None = None,
        secret_key: str | None = None,
        host: str | None = None,
    ) -> None:
        self._client: Any | None = None
        self.enabled: bool = False

        if not (public_key and secret_key):
            return

        try:
            from langfuse import Langfuse  # type: ignore[import-not-found]

            kwargs: dict[str, Any] = {
                "public_key": public_key,
                "secret_key": secret_key,
            }
            if host:
                kwargs["host"] = host
            self._client = Langfuse(**kwargs)
            self.enabled = True
        except Exception:
            self._client = None
            self.enabled = False

    def start_trace(
        self,
        name: str,
        *,
        run_id: str,
        metadata: dict[str, Any] | None = None,
    ) -> TraceHandle:
        if not self.enabled or self._client is None:
            return TraceHandle(trace=None, trace_id=None)
        try:
            trace = self._client.trace(
                id=run_id,
                name=name,
                metadata=metadata or {},
            )
            trace_id = getattr(trace, "id", None) or run_id
            return TraceHandle(trace=trace, trace_id=str(trace_id))
        except Exception:
            return TraceHandle(trace=None, trace_id=None)

    def flush(self) -> None:
        if not self.enabled or self._client is None:
            return
        try:
            self._client.flush()
        except Exception:
            return
