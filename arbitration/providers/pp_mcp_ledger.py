from __future__ import annotations

import inspect
import json
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from arbitration.providers.ledger_base import (
    LedgerAccountHoldings,
    LedgerAccountSummary,
    LedgerHolding,
    LedgerTradeSummary,
    LedgerTransactionNote,
    PortfolioLedgerProvider,
)

READ_ONLY_TOOL_WHITELIST: frozenset[str] = frozenset(
    {
        "pp_get_cash_account",
        "pp_get_instrument",
        "pp_get_instrument_performance",
        "pp_get_investment_account",
        "pp_get_overall_performance",
        "pp_list_cash_accounts",
        "pp_list_files",
        "pp_list_holdings",
        "pp_list_instruments",
        "pp_list_instrument_attribute_types",
        "pp_list_instrument_performance",
        "pp_list_instrument_trades",
        "pp_list_investment_accounts",
        "pp_list_trades",
    }
)

_SCALE_100 = Decimal("100")


def _to_decimal(value: Any, default: Decimal = Decimal("0")) -> Decimal:
    if isinstance(value, dict):
        value = _first_present(value, "value", "amount")
    if value is None or value == "":
        return default
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        return default
    try:
        return Decimal(str(value))
    except Exception:
        return default


def _to_decimal_or_none(value: Any) -> Decimal | None:
    if isinstance(value, dict):
        value = _first_present(value, "value", "amount")
    if value is None or value == "":
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


def _parse_dt(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    if isinstance(value, str) and value.strip():
        clean = value.strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(clean)
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
        except ValueError:
            pass
    return datetime.now(UTC)


def _extract_items(payload: Any, *candidate_keys: str) -> list[dict[str, Any]]:
    if payload is None:
        return []
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in candidate_keys:
            nested = payload.get(key)
            if isinstance(nested, list):
                return [item for item in nested if isinstance(item, dict)]
        for fallback_key in ("items", "data", "results"):
            nested = payload.get(fallback_key)
            if isinstance(nested, list):
                return [item for item in nested if isinstance(item, dict)]
    return []


def _collect_warnings(payload: Any, warnings_out: list[str]) -> None:
    if not isinstance(payload, dict):
        return
    raw_warnings = payload.get("warnings")
    if isinstance(raw_warnings, list):
        for w in raw_warnings:
            text = str(w).strip()
            if text and text not in warnings_out:
                warnings_out.append(text)
    elif isinstance(raw_warnings, str) and raw_warnings.strip():
        text = raw_warnings.strip()
        if text not in warnings_out:
            warnings_out.append(text)


def _first_present(mapping: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def _parse_mcp_call_result(result: Any) -> Any:
    """Normalize an MCP CallToolResult into Python dict/list/scalar data."""
    if isinstance(result, (dict, list, str, int, float)):
        return result

    is_error = getattr(result, "isError", False)
    structured = getattr(result, "structuredContent", None)
    content = getattr(result, "content", None)

    text_chunks: list[str] = []
    if isinstance(content, list):
        for block in content:
            text_val = getattr(block, "text", None)
            if text_val is not None:
                text_chunks.append(str(text_val))
            elif isinstance(block, dict) and "text" in block:
                text_chunks.append(str(block["text"]))

    if is_error:
        msg = "\n".join(text_chunks) if text_chunks else str(result)
        raise RuntimeError(f"PP MCP tool call failed: {msg}")

    if structured is not None:
        return structured

    decoder = json.JSONDecoder()
    for chunk in text_chunks:
        raw = chunk.strip()
        if raw.startswith("{") or raw.startswith("["):
            try:
                parsed_obj, _ = decoder.raw_decode(raw)
                return parsed_obj
            except json.JSONDecodeError:
                continue

    if len(text_chunks) == 1:
        return text_chunks[0].strip()

    if text_chunks:
        joined = "\n".join(text_chunks).strip()
        if joined.startswith("{") or joined.startswith("["):
            try:
                parsed_obj, _ = decoder.raw_decode(joined)
                return parsed_obj
            except json.JSONDecodeError:
                return joined
        return joined

    return {}


class PPMcpLedgerProvider(PortfolioLedgerProvider):
    """Read-only Portfolio Performance MCP client with strict 14-tool whitelist."""

    supports_raw_notes: bool = False

    def __init__(
        self,
        mcp_url: str = "http://127.0.0.1:5712/mcp",
        *,
        mcp_token: str | None = None,
        file_alias: str | None = None,
        tool_caller: Callable[[str, dict[str, Any]], Any] | None = None,
        timeout_seconds: float = 20.0,
    ) -> None:
        self.mcp_url = mcp_url
        self.mcp_token = mcp_token
        self.file_alias = file_alias
        self._tool_caller = tool_caller
        self.timeout_seconds = timeout_seconds

    async def _call_tool_safe(self, tool_name: str, args: dict[str, Any] | None = None) -> Any:
        if tool_name not in READ_ONLY_TOOL_WHITELIST:
            raise PermissionError(f"Forbidden non-read-only PP MCP tool: {tool_name}")

        payload_args = dict(args or {})
        if self._tool_caller is not None:
            res = self._tool_caller(tool_name, payload_args)
            if inspect.isawaitable(res):
                res = await res
            return _parse_mcp_call_result(res)

        headers: dict[str, str] = {}
        if self.mcp_token:
            headers["Authorization"] = f"Bearer {self.mcp_token}"

        async with (
            httpx.AsyncClient(headers=headers, timeout=self.timeout_seconds) as http_client,
            streamable_http_client(self.mcp_url, http_client=http_client) as (
                read_stream,
                write_stream,
            ),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            result = await session.call_tool(tool_name, payload_args)
            return _parse_mcp_call_result(result)

    async def _resolve_file(self, warnings_out: list[str] | None = None) -> str:
        raw = await self._call_tool_safe("pp_list_files", {})
        if warnings_out is not None:
            _collect_warnings(raw, warnings_out)

        if isinstance(raw, dict) and isinstance(raw.get("files"), list):
            entries = raw["files"]
        elif isinstance(raw, list):
            entries = raw
        else:
            entries = _extract_items(raw, "files", "openFiles")

        if not entries:
            raise LookupError("No open Portfolio Performance files returned by pp_list_files")

        candidates: list[tuple[str, list[str]]] = []
        for entry in entries:
            if isinstance(entry, str):
                candidates.append((entry, [entry]))
            elif isinstance(entry, dict):
                file_id = str(
                    _first_present(entry, "file", "id", "alias", "name", "path") or ""
                ).strip()
                aliases = [
                    str(entry[k]).strip()
                    for k in ("file", "id", "alias", "name", "path", "filename")
                    if entry.get(k) is not None
                ]
                if file_id:
                    candidates.append((file_id, aliases))

        if not candidates:
            raise LookupError("Unable to extract file identifier from pp_list_files response")

        if self.file_alias:
            target = self.file_alias.strip()
            for file_id, aliases in candidates:
                if target in aliases or any(a.lower() == target.lower() for a in aliases):
                    return file_id
            raise LookupError(f"Configured PP file alias {self.file_alias!r} not found in open files")

        return candidates[0][0]

    async def _load_instrument_index(
        self, file_id: str, warnings_out: list[str]
    ) -> dict[str, dict[str, Any]]:
        try:
            inst_raw = await self._call_tool_safe("pp_list_instruments", {"file": file_id})
            _collect_warnings(inst_raw, warnings_out)
        except Exception:
            return {}
        index: dict[str, dict[str, Any]] = {}
        for item in _extract_items(inst_raw, "instruments", "securities"):
            uid = str(_first_present(item, "uuid", "id") or "").strip()
            if uid:
                index[uid] = item
        return index

    async def list_accounts(self) -> list[LedgerAccountSummary]:
        warnings_out: list[str] = []
        file_id = await self._resolve_file(warnings_out)
        inv_raw = await self._call_tool_safe("pp_list_investment_accounts", {"file": file_id})
        cash_raw = await self._call_tool_safe("pp_list_cash_accounts", {"file": file_id})

        cash_by_id: dict[str, dict[str, Any]] = {}
        cash_by_name: dict[str, dict[str, Any]] = {}
        for c_item in _extract_items(cash_raw, "cashAccounts", "accounts", "cash_accounts"):
            cid = str(_first_present(c_item, "uuid", "id") or "").strip()
            cname = str(_first_present(c_item, "name") or "").strip()
            if cid:
                cash_by_id[cid] = c_item
            if cname:
                cash_by_name[cname.lower()] = c_item

        summaries: list[LedgerAccountSummary] = []
        for inv in _extract_items(
            inv_raw, "investmentAccounts", "portfolios", "accounts", "investment_accounts"
        ):
            acc_id = str(_first_present(inv, "uuid", "id", "name") or "").strip()
            name = str(_first_present(inv, "name") or acc_id).strip()
            ref_raw = _first_present(
                inv,
                "referenceCashAccount",
                "referenceCashAccountUuid",
                "referenceAccount",
                "cashAccount",
                "cashAccountUuid",
            )
            ref_id: str | None = None
            ref_name: str | None = None
            if isinstance(ref_raw, dict):
                ref_id = str(_first_present(ref_raw, "uuid", "id") or "").strip() or None
                ref_name = str(_first_present(ref_raw, "name") or "").strip() or None
            elif ref_raw is not None:
                ref_id = str(ref_raw).strip() or None

            matched_cash = cash_by_id.get(ref_id or "") or (
                cash_by_name.get(ref_name.lower()) if ref_name else None
            )
            if matched_cash is not None:
                ref_id = str(_first_present(matched_cash, "uuid", "id") or ref_id or "") or None
                ref_name = str(_first_present(matched_cash, "name") or ref_name or "") or None

            ccy = str(
                _first_present(inv, "currency", "currencyCode")
                or (matched_cash or {}).get("currency")
                or (matched_cash or {}).get("currencyCode")
                or "USD"
            ).upper()
            summaries.append(
                LedgerAccountSummary(
                    account_id=acc_id,
                    name=name,
                    currency=ccy,
                    reference_cash_account_id=ref_id,
                    reference_cash_account_name=ref_name,
                    kind="SECURITIES",
                )
            )
        return summaries

    async def get_account_holdings(
        self,
        account_id: str,
        reporting_currency: str = "USD",
    ) -> LedgerAccountHoldings:
        warnings_out: list[str] = []
        file_id = await self._resolve_file(warnings_out)

        inv_raw = await self._call_tool_safe("pp_list_investment_accounts", {"file": file_id})
        _collect_warnings(inv_raw, warnings_out)
        inv_items = _extract_items(
            inv_raw, "investmentAccounts", "portfolios", "accounts", "investment_accounts"
        )

        target_clean = account_id.strip()
        matched_inv: dict[str, Any] | None = None
        for inv in inv_items:
            inv_ids = {
                str(inv.get(k)).strip()
                for k in ("uuid", "id", "name")
                if inv.get(k) is not None
            }
            if target_clean in inv_ids or any(v.lower() == target_clean.lower() for v in inv_ids):
                matched_inv = inv
                break

        if matched_inv is None:
            raise KeyError(f"Investment account {account_id!r} not found in PP MCP")

        resolved_inv_id = str(_first_present(matched_inv, "uuid", "id", "name") or target_clean)
        resolved_inv_name = str(_first_present(matched_inv, "name") or target_clean)

        # Resolve linked referenceCashAccount UUID -> cash account balance
        cash_raw = await self._call_tool_safe("pp_list_cash_accounts", {"file": file_id})
        _collect_warnings(cash_raw, warnings_out)
        cash_items = _extract_items(cash_raw, "cashAccounts", "accounts", "cash_accounts")

        ref_raw = _first_present(
            matched_inv,
            "referenceCashAccount",
            "referenceCashAccountUuid",
            "referenceAccount",
            "cashAccount",
            "cashAccountUuid",
        )
        ref_uuid: str | None = None
        ref_name: str | None = None
        if isinstance(ref_raw, dict):
            ref_uuid = str(_first_present(ref_raw, "uuid", "id") or "").strip() or None
            ref_name = str(_first_present(ref_raw, "name") or "").strip() or None
        elif ref_raw is not None:
            ref_uuid = str(ref_raw).strip() or None

        matched_cash: dict[str, Any] | None = None
        for cash in cash_items:
            c_uuid = str(_first_present(cash, "uuid", "id") or "").strip()
            c_name = str(_first_present(cash, "name") or "").strip()
            if (ref_uuid and c_uuid == ref_uuid) or (
                ref_name and c_name.lower() == ref_name.lower()
            ):
                matched_cash = cash
                break

        if matched_cash is None and ref_uuid:
            try:
                single_cash = await self._call_tool_safe(
                    "pp_get_cash_account", {"file": file_id, "cashAccount": ref_uuid}
                )
                _collect_warnings(single_cash, warnings_out)
                if isinstance(single_cash, dict):
                    matched_cash = single_cash
            except Exception:
                matched_cash = None

        holdings_raw = await self._call_tool_safe(
            "pp_list_holdings",
            {"file": file_id, "reportingCurrency": reporting_currency},
        )
        _collect_warnings(holdings_raw, warnings_out)
        holding_items = _extract_items(
            holdings_raw, "holdings", "positions", "securities", "entries"
        )
        instrument_index = await self._load_instrument_index(file_id, warnings_out)

        # Separate PP MCP cash-account entries embedded in pp_list_holdings
        cash_holding_items: list[dict[str, Any]] = []
        security_holding_items: list[dict[str, Any]] = []
        for item in holding_items:
            entry_type = str(_first_present(item, "type", "kind") or "").strip().lower()
            if entry_type in ("cash-account", "cash_account", "cashaccount", "cash"):
                cash_holding_items.append(item)
            else:
                security_holding_items.append(item)

        cash_balance_usd = Decimal("0.00")
        matched_cash_holding: dict[str, Any] | None = None
        target_cash_uuids = {u for u in (ref_uuid,) if u}
        target_cash_names = {n.lower() for n in (ref_name,) if n}
        if matched_cash is not None:
            mc_uuid = str(_first_present(matched_cash, "uuid", "id") or "").strip()
            mc_name = str(_first_present(matched_cash, "name") or "").strip()
            if mc_uuid:
                target_cash_uuids.add(mc_uuid)
            if mc_name:
                target_cash_names.add(mc_name.lower())

        for ch in cash_holding_items:
            ch_uuid = str(_first_present(ch, "uuid", "id") or "").strip()
            ch_name = str(_first_present(ch, "name") or "").strip().lower()
            if (ch_uuid and ch_uuid in target_cash_uuids) or (
                ch_name and ch_name in target_cash_names
            ):
                matched_cash_holding = ch
                break

        if matched_cash_holding is not None:
            cash_val = _first_present(
                matched_cash_holding,
                "valuation",
                "marketValue",
                "balanceReportingCurrency",
                "convertedBalance",
                "balance",
            )
            cash_balance_usd = _to_decimal(cash_val, Decimal("0.00")).quantize(Decimal("0.01"))
        elif matched_cash is not None:
            cash_val = _first_present(
                matched_cash,
                "balanceReportingCurrency",
                "convertedBalance",
                "valuation",
                "marketValue",
                "currentBalance",
                "balance",
            )
            cash_balance_usd = _to_decimal(cash_val, Decimal("0.00")).quantize(Decimal("0.01"))
        else:
            warnings_out.append(f"MISSING_REFERENCE_CASH_ACCOUNT:{resolved_inv_name}")

        # Filter to the target account if holdings entries carry account metadata
        account_tagged = any(
            _first_present(
                item,
                "investmentAccount",
                "investmentAccountUuid",
                "account",
                "accountId",
                "accountUuid",
                "accountName",
                "portfolio",
                "portfolioUuid",
                "portfolioName",
            )
            is not None
            for item in security_holding_items
        )

        valid_acc_keys = {resolved_inv_id.lower(), resolved_inv_name.lower()}
        holdings: list[LedgerHolding] = []
        for item in security_holding_items:
            if account_tagged:
                acc_ref = _first_present(
                    item,
                    "investmentAccountUuid",
                    "investmentAccount",
                    "accountUuid",
                    "accountId",
                    "accountName",
                    "account",
                    "portfolioUuid",
                    "portfolioName",
                    "portfolio",
                )
                if isinstance(acc_ref, dict):
                    item_acc_vals = {
                        str(acc_ref.get(k)).strip().lower()
                        for k in ("uuid", "id", "name")
                        if acc_ref.get(k) is not None
                    }
                elif acc_ref is not None:
                    item_acc_vals = {str(acc_ref).strip().lower()}
                else:
                    item_acc_vals = set()
                if item_acc_vals and not (item_acc_vals & valid_acc_keys):
                    continue

            inst = item.get("instrument") if isinstance(item.get("instrument"), dict) else {}
            item_uuid = str(
                _first_present(item, "uuid", "instrumentUuid")
                or _first_present(inst, "uuid", "id")
                or ""
            ).strip()
            indexed_inst = instrument_index.get(item_uuid, {})

            ticker = str(
                _first_present(item, "ticker", "tickerSymbol", "symbol")
                or _first_present(inst, "ticker", "tickerSymbol", "symbol")
                or _first_present(indexed_inst, "tickerSymbol", "ticker", "symbol")
                or _first_present(item, "isin")
                or _first_present(inst, "isin")
                or _first_present(indexed_inst, "isin")
                or ""
            ).strip().upper()
            if not ticker:
                continue

            shares = _to_decimal(_first_present(item, "shares", "quantity", "units"))
            if shares <= 0:
                continue

            market_val = _to_decimal(
                _first_present(
                    item,
                    "marketValue",
                    "valuation",
                    "value",
                    "currentValue",
                    "marketValueReportingCurrency",
                )
            ).quantize(Decimal("0.01"))
            price_val = _to_decimal_or_none(
                _first_present(item, "price", "currentPrice", "quote", "latestPrice")
            )
            if price_val is None and shares > 0 and market_val > 0:
                price_val = (market_val / shares).quantize(Decimal("0.0001"))

            raw_weight = _to_decimal_or_none(
                _first_present(item, "weight", "portfolioWeight", "allocation")
            )
            weight_pct = (
                (raw_weight * _SCALE_100).quantize(Decimal("0.0001"))
                if raw_weight is not None
                else Decimal("0")
            )

            raw_return = _to_decimal_or_none(
                _first_present(item, "return", "totalReturn", "performance", "ttwror")
            )
            return_pct = (
                (raw_return * _SCALE_100).quantize(Decimal("0.0001"))
                if raw_return is not None
                else None
            )

            val_obj = item.get("valuation")
            val_ccy = val_obj.get("currency") if isinstance(val_obj, dict) else None
            holdings.append(
                LedgerHolding(
                    ticker=ticker,
                    name=str(
                        _first_present(item, "name")
                        or _first_present(inst, "name")
                        or _first_present(indexed_inst, "name")
                        or ticker
                    ),
                    isin=(
                        _first_present(item, "isin")
                        or _first_present(inst, "isin")
                        or _first_present(indexed_inst, "isin")
                    ),
                    currency=str(
                        _first_present(item, "currency", "currencyCode")
                        or val_ccy
                        or _first_present(indexed_inst, "currencyCode", "currency")
                        or reporting_currency
                    ).upper(),
                    shares=shares,
                    price_usd=price_val,
                    market_value_usd=market_val,
                    weight_pct=weight_pct,
                    return_pct=return_pct,
                    sector=_first_present(item, "sector") or _first_present(inst, "sector"),
                )
            )

        holdings_value_usd = sum((h.market_value_usd for h in holdings), Decimal("0.00")).quantize(
            Decimal("0.01")
        )
        account_nav_usd = (cash_balance_usd + holdings_value_usd).quantize(Decimal("0.01"))

        return LedgerAccountHoldings(
            account_id=resolved_inv_id,
            account_name=resolved_inv_name,
            reporting_currency=reporting_currency.upper(),
            as_of_utc=datetime.now(UTC),
            cash_balance_usd=cash_balance_usd,
            holdings_value_usd=holdings_value_usd,
            account_nav_usd=account_nav_usd,
            holdings=holdings,
            warnings=warnings_out,
        )

    async def list_matched_trades(
        self,
        account_id: str | None = None,
    ) -> list[LedgerTradeSummary]:
        warnings_out: list[str] = []
        file_id = await self._resolve_file(warnings_out)
        trades_raw = await self._call_tool_safe("pp_list_trades", {"file": file_id})
        trade_items = _extract_items(trades_raw, "trades", "transactions")
        instrument_index = await self._load_instrument_index(file_id, warnings_out)

        target_lower = account_id.strip().lower() if account_id else None
        results: list[LedgerTradeSummary] = []
        for idx, item in enumerate(trade_items):
            acc_ref = _first_present(
                item,
                "investmentAccount",
                "investmentAccountUuid",
                "account",
                "accountId",
                "accountUuid",
                "accountName",
                "portfolio",
            )
            acc_id = ""
            acc_name = ""
            if isinstance(acc_ref, dict):
                acc_id = str(_first_present(acc_ref, "uuid", "id", "name") or "").strip()
                acc_name = str(_first_present(acc_ref, "name") or acc_id).strip()
            elif acc_ref is not None:
                acc_id = str(acc_ref).strip()
                acc_name = str(_first_present(item, "accountName", "portfolioName") or acc_id).strip()

            if target_lower is not None and target_lower not in {acc_id.lower(), acc_name.lower()}:
                continue

            inst = item.get("instrument") if isinstance(item.get("instrument"), dict) else {}
            inst_uuid = str(_first_present(inst, "uuid", "id") or "").strip()
            indexed_inst = instrument_index.get(inst_uuid, {})
            ticker = str(
                _first_present(item, "ticker", "tickerSymbol", "symbol")
                or _first_present(inst, "ticker", "tickerSymbol", "symbol")
                or _first_present(indexed_inst, "tickerSymbol", "ticker", "symbol")
                or _first_present(inst, "name")
                or ""
            ).strip().upper()
            if not ticker:
                continue

            shares = abs(_to_decimal(_first_present(item, "shares", "quantity")))
            gross = abs(
                _to_decimal(
                    _first_present(
                        item,
                        "grossAmount",
                        "grossValue",
                        "entryValue",
                        "amount",
                        "totalAmount",
                    )
                )
            )
            price = _to_decimal_or_none(_first_present(item, "price", "unitPrice"))
            if price is None:
                price = (gross / shares).quantize(Decimal("0.0001")) if shares > 0 else Decimal("0")
            commission = abs(_to_decimal(_first_present(item, "fees", "fee", "commission")))
            tax = abs(_to_decimal(_first_present(item, "taxes", "tax")))
            net = _to_decimal(_first_present(item, "netAmount", "entryValue", "amount"), gross)
            trade_id = str(
                _first_present(item, "uuid", "id")
                or f"mcp-trade-{acc_id or 'all'}-{ticker}-{item.get('start') or idx}"
            )
            raw_tx_type = _first_present(item, "type", "txType", "action")
            if raw_tx_type:
                tx_type = str(raw_tx_type).upper()
            else:
                direction = str(_first_present(item, "direction") or "long").lower()
                tx_type = "SHORT" if direction == "short" else "BUY"
            exec_dt = _parse_dt(_first_present(item, "date", "executedAt", "timestamp", "start"))
            note = _first_present(item, "note", "notes")
            entry_val = item.get("entryValue")
            entry_ccy = entry_val.get("currency") if isinstance(entry_val, dict) else None
            ccy = str(
                _first_present(item, "currency", "currencyCode")
                or entry_ccy
                or _first_present(inst, "currencyCode", "currency")
                or "USD"
            ).upper()

            results.append(
                LedgerTradeSummary(
                    trade_id=trade_id,
                    account_id=acc_id,
                    account_name=acc_name,
                    ticker=ticker,
                    tx_type=tx_type,
                    executed_at_utc=exec_dt,
                    shares=shares,
                    price_usd=price,
                    gross_amount_usd=gross,
                    commission_usd=commission,
                    tax_usd=tax,
                    net_amount_usd=net,
                    currency=ccy,
                    note=str(note).strip() if note else None,
                )
            )
        return results

    async def list_raw_transaction_notes(
        self,
        account_id: str | None = None,
    ) -> list[LedgerTransactionNote]:
        # PP MCP does not expose full raw transaction notes reliably.
        return []
