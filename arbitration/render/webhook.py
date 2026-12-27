"""Optional async webhook notification plugin (Feishu / WeCom / Discord / Slack)."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx

from arbitration.contracts.verdict import VerdictCardPayload

logger = logging.getLogger(__name__)


async def send_webhook_notification(
    webhook_url: str | None,
    payload: VerdictCardPayload,
    markdown_card: str,
    png_path: str | Path | None = None,
    *,
    timeout: float = 10.0,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Send an arbitration verdict notification to a webhook URL.

    No-ops returning False if webhook_url is empty/None.
    Logs and returns False on network/HTTP errors without interrupting arbitration.
    """
    if not webhook_url or not webhook_url.strip():
        return False

    url = webhook_url.strip()
    title = f"[{payload.final_verdict}] {payload.action} {payload.ticker} ({payload.arb_tag or payload.mode})"
    body: dict[str, Any] = {
        "title": title,
        "text": markdown_card,
        "content": markdown_card,
        "msg_type": "text",
        "msgtype": "markdown",
        "markdown": {"content": markdown_card},
        "meta": {
            "run_id": payload.run_id,
            "arb_tag": payload.arb_tag,
            "mode": payload.mode,
            "validity_status": payload.validity_status,
            "final_verdict": payload.final_verdict,
            "ticker": payload.ticker,
            "action": payload.action,
            "account_id": payload.account_id,
            "run_sha256": payload.run_sha256,
            "png_path": str(png_path) if png_path is not None else None,
        },
    }

    try:
        if client is not None:
            resp = await client.post(url, json=body, timeout=timeout)
            resp.raise_for_status()
            return True

        async with httpx.AsyncClient(timeout=timeout) as async_client:
            resp = await async_client.post(url, json=body)
            resp.raise_for_status()
            return True
    except Exception as exc:
        logger.warning("Webhook notification to %s failed: %s", url, exc)
        return False


def build_webhook_sender(
    webhook_url: str | None,
    *,
    timeout: float = 10.0,
) -> Callable[[VerdictCardPayload, str, str | None], Awaitable[bool]] | None:
    """Build a webhook_sender callback compatible with ArbitrationWorkflow."""
    if not webhook_url or not webhook_url.strip():
        return None
    url = webhook_url.strip()

    async def _sender(
        payload: VerdictCardPayload,
        markdown_card: str,
        png_path: str | None,
    ) -> bool:
        return await send_webhook_notification(
            url,
            payload,
            markdown_card,
            png_path=png_path,
            timeout=timeout,
        )

    return _sender
