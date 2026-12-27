from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path

from arbitration.providers.ledger_base import (
    LedgerAccountHoldings,
    LedgerAccountSummary,
    LedgerHolding,
    LedgerTradeSummary,
    LedgerTransactionNote,
    PortfolioLedgerProvider,
)

SHARE_SCALE = Decimal("100000000")
CENTS_SCALE = Decimal("100")

_PORTFOLIO_TX_MAP: dict[str, str] = {
    "BUY": "BUY",
    "SELL": "SELL",
    "DELIVERY_INBOUND": "DELIVERY_INBOUND",
    "DELIVERY_OUTBOUND": "DELIVERY_OUTBOUND",
    "TRANSFER_IN": "DELIVERY_INBOUND",
    "TRANSFER_OUT": "DELIVERY_OUTBOUND",
}


def _text(el: ET.Element | None, tag: str, default: str = "") -> str:
    if el is None:
        return default
    child = el.find(tag)
    if child is None or child.text is None:
        return default
    return child.text.strip()


def _parse_pp_datetime(raw: str) -> tuple[datetime, date]:
    raw = raw.strip()
    if not raw:
        now = datetime.now(UTC)
        return now, now.date()
    clean = raw.replace("Z", "+00:00")
    if "T" in clean:
        dt = datetime.fromisoformat(clean)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC), dt.date()
    d = date.fromisoformat(clean[:10])
    return datetime(d.year, d.month, d.day, 0, 0, tzinfo=UTC), d


def _stable_id(prefix: str, *parts: str) -> str:
    raw = "|".join(parts)
    return f"{prefix}:{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:24]}"


def _read_xml_bytes_readonly(path: Path) -> bytes:
    raw = path.read_bytes()
    if raw[:2] == b"PK":
        with zipfile.ZipFile(BytesIO(raw), "r") as zf:
            for candidate in ("data.xml",):
                if candidate in zf.namelist():
                    return zf.read(candidate)
            xml_names = [n for n in zf.namelist() if n.lower().endswith(".xml")]
            if xml_names:
                return zf.read(xml_names[0])
            raise ValueError(f"No XML payload found inside Portfolio Performance archive {path}")
    return raw


class _ParsedSecurity:
    __slots__ = ("uuid", "symbol", "name", "isin", "currency", "latest_price", "latest_price_date")

    def __init__(
        self,
        *,
        uuid: str,
        symbol: str,
        name: str,
        isin: str | None,
        currency: str,
        latest_price: Decimal | None,
        latest_price_date: date | None,
    ) -> None:
        self.uuid = uuid
        self.symbol = symbol
        self.name = name
        self.isin = isin
        self.currency = currency
        self.latest_price = latest_price
        self.latest_price_date = latest_price_date


class _ParsedPortfolio:
    __slots__ = ("uuid", "name", "currency", "ref_cash_uuid", "ref_cash_name")

    def __init__(
        self,
        *,
        uuid: str,
        name: str,
        currency: str,
        ref_cash_uuid: str | None,
        ref_cash_name: str | None,
    ) -> None:
        self.uuid = uuid
        self.name = name
        self.currency = currency
        self.ref_cash_uuid = ref_cash_uuid
        self.ref_cash_name = ref_cash_name


class _ParsedXmlLedger:
    def __init__(self) -> None:
        self.base_currency: str = "USD"
        self.securities: dict[str, _ParsedSecurity] = {}
        self.cash_accounts: dict[str, tuple[str, str]] = {}  # uuid -> (name, currency)
        self.cash_balances: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
        self.portfolios: dict[str, _ParsedPortfolio] = {}
        self.positions: dict[str, dict[str, Decimal]] = defaultdict(
            lambda: defaultdict(lambda: Decimal("0"))
        )
        self.trades: list[LedgerTradeSummary] = []
        self.notes: list[LedgerTransactionNote] = []
        self.warnings: list[str] = []


class PPXmlLedgerProvider(PortfolioLedgerProvider):
    """
    Strictly read-only Portfolio Performance XML provider supporting both:
      1) `XML with "id" attributes` (`id="N"` / `reference="N"`)
      2) Standard `.portfolio.xml` / `.portfolio` XStream relative XPath (`../../...`)
    NEVER modifies or writes back to the source file.
    """

    supports_raw_notes: bool = True

    def __init__(
        self,
        xml_path: str | Path | None = None,
        *,
        xml_bytes: bytes | None = None,
    ) -> None:
        if xml_path is None and xml_bytes is None:
            raise ValueError("Either xml_path or xml_bytes must be provided")
        self.xml_path = Path(xml_path) if xml_path is not None else None
        self._xml_bytes = xml_bytes

    def _load_bytes(self) -> bytes:
        if self._xml_bytes is not None:
            return self._xml_bytes
        assert self.xml_path is not None
        return _read_xml_bytes_readonly(self.xml_path)

    def _parse(self) -> _ParsedXmlLedger:
        root = ET.fromstring(self._load_bytes())
        ledger = _ParsedXmlLedger()
        ledger.base_currency = (_text(root, "baseCurrency", "USD") or "USD").upper()

        # Dual-mode resolver: id map + parent map for relative XPath
        id_map: dict[str, ET.Element] = {}
        parent_map: dict[ET.Element, ET.Element] = {}
        for parent in root.iter():
            eid = parent.attrib.get("id")
            if eid:
                id_map[eid] = parent
            for child in parent:
                parent_map[child] = parent

        def resolve_xpath(el: ET.Element, ref: str) -> ET.Element | None:
            cur: ET.Element | None = el
            for part in ref.split("/"):
                if not part or part == ".":
                    continue
                if cur is None:
                    return None
                if part == "..":
                    cur = parent_map.get(cur)
                else:
                    if "[" in part and part.endswith("]"):
                        tag, idx_s = part[:-1].split("[", 1)
                        try:
                            idx = int(idx_s) - 1
                        except ValueError:
                            return None
                    else:
                        tag, idx = part, 0
                    matches = [c for c in cur if c.tag == tag]
                    if idx < 0 or idx >= len(matches):
                        return None
                    cur = matches[idx]
            return cur

        def resolve(el: ET.Element | None) -> ET.Element | None:
            seen: set[int] = set()
            cur = el
            while cur is not None and "reference" in cur.attrib:
                obj_id = id(cur)
                if obj_id in seen:
                    return None
                seen.add(obj_id)
                ref = cur.attrib["reference"].strip()
                cur = id_map[ref] if ref in id_map else resolve_xpath(cur, ref)
            return cur

        # 1. Securities + latest historical price
        sec_by_elem: dict[int, _ParsedSecurity] = {}
        sec_node = root.find("securities")
        if sec_node is not None:
            for idx, s_raw in enumerate(sec_node.findall("security")):
                s_el = resolve(s_raw)
                if s_el is None or id(s_el) in sec_by_elem:
                    continue
                xml_id = s_el.attrib.get("id", str(idx))
                name = _text(s_el, "name") or "Unknown Security"
                uuid_str = _text(s_el, "uuid") or _stable_id("pp-sec", xml_id, name)
                isin = _text(s_el, "isin") or None
                symbol = (_text(s_el, "tickerSymbol") or isin or name[:20]).strip().upper()
                ccy = (_text(s_el, "currencyCode") or ledger.base_currency).upper()

                latest_px: Decimal | None = None
                latest_dt: date | None = None
                prices_el = resolve(s_el.find("prices"))
                if prices_el is not None:
                    for p_el in prices_el.findall("price"):
                        t_str = p_el.attrib.get("t", "").strip()
                        v_str = p_el.attrib.get("v", "").strip()
                        if not t_str or not v_str:
                            continue
                        try:
                            px = Decimal(v_str) / SHARE_SCALE
                            d = date.fromisoformat(t_str[:10])
                            if px > 0 and (latest_dt is None or d >= latest_dt):
                                latest_dt = d
                                latest_px = px
                        except Exception:
                            continue

                parsed_sec = _ParsedSecurity(
                    uuid=uuid_str,
                    symbol=symbol,
                    name=name,
                    isin=isin,
                    currency=ccy,
                    latest_price=latest_px,
                    latest_price_date=latest_dt,
                )
                sec_by_elem[id(s_el)] = parsed_sec
                ledger.securities[uuid_str] = parsed_sec

        # 2. Cash accounts (<accounts><account>)
        cash_by_elem: dict[int, tuple[str, str, str]] = {}  # elem_id -> (uuid, name, ccy)
        resolved_cash_els: list[tuple[ET.Element, str, str, str]] = []
        accounts_node = root.find("accounts")
        if accounts_node is not None:
            for idx, a_raw in enumerate(accounts_node.findall("account")):
                a_el = resolve(a_raw)
                if a_el is None or id(a_el) in cash_by_elem:
                    continue
                xml_id = a_el.attrib.get("id", str(idx))
                name = _text(a_el, "name") or "Cash Account"
                uuid_str = _text(a_el, "uuid") or _stable_id("pp-acc", xml_id, name)
                ccy = (_text(a_el, "currencyCode") or ledger.base_currency).upper()
                cash_by_elem[id(a_el)] = (uuid_str, name, ccy)
                ledger.cash_accounts[uuid_str] = (name, ccy)
                resolved_cash_els.append((a_el, uuid_str, name, ccy))

        # 3. Portfolios (<portfolios><portfolio>) + <referenceAccount> mapping
        resolved_port_els: list[tuple[ET.Element, _ParsedPortfolio]] = []
        seen_port_elems: set[int] = set()
        portfolios_node = root.find("portfolios")
        if portfolios_node is not None:
            for idx, p_raw in enumerate(portfolios_node.findall("portfolio")):
                p_el = resolve(p_raw)
                if p_el is None or id(p_el) in seen_port_elems:
                    continue
                seen_port_elems.add(id(p_el))
                xml_id = p_el.attrib.get("id", str(idx))
                name = _text(p_el, "name") or "Securities Portfolio"
                uuid_str = _text(p_el, "uuid") or _stable_id("pp-port", xml_id, name)

                ref_acc_el = resolve(p_el.find("referenceAccount"))
                ref_cash_uuid: str | None = None
                ref_cash_name: str | None = None
                ccy = ledger.base_currency
                if ref_acc_el is not None and id(ref_acc_el) in cash_by_elem:
                    ref_cash_uuid, ref_cash_name, ccy = cash_by_elem[id(ref_acc_el)]

                parsed_port = _ParsedPortfolio(
                    uuid=uuid_str,
                    name=name,
                    currency=ccy,
                    ref_cash_uuid=ref_cash_uuid,
                    ref_cash_name=ref_cash_name,
                )
                ledger.portfolios[uuid_str] = parsed_port
                resolved_port_els.append((p_el, parsed_port))

        def parse_units(tx_el: ET.Element) -> tuple[Decimal, Decimal]:
            fee_sum = Decimal("0")
            tax_sum = Decimal("0")
            units_el = resolve(tx_el.find("units"))
            if units_el is None:
                return fee_sum, tax_sum
            for u_raw in units_el.findall("unit"):
                u_el = resolve(u_raw)
                if u_el is None:
                    continue
                u_type = u_el.attrib.get("type", "").upper()
                amt_el = u_el.find("amount")
                if amt_el is not None and "amount" in amt_el.attrib:
                    val = abs(Decimal(amt_el.attrib["amount"])) / CENTS_SCALE
                    if u_type == "FEE":
                        fee_sum += val
                    elif u_type == "TAX":
                        tax_sum += val
            return fee_sum, tax_sum

        # 4. Portfolio transactions (positions, trades, raw notes)
        seen_ptx: set[str] = set()
        for p_el, port in resolved_port_els:
            txs_el = resolve(p_el.find("transactions"))
            if txs_el is None:
                continue
            for tx_raw in txs_el.findall("portfolio-transaction"):
                tx_el = resolve(tx_raw)
                if tx_el is None:
                    continue
                pp_type = _text(tx_el, "type").upper()
                mapped_type = _PORTFOLIO_TX_MAP.get(pp_type)
                if mapped_type is None:
                    continue

                tx_uuid = _text(tx_el, "uuid") or _stable_id(
                    "pp-ptx",
                    port.uuid,
                    _text(tx_el, "date"),
                    _text(tx_el, "amount"),
                    _text(tx_el, "shares"),
                )
                if tx_uuid in seen_ptx:
                    continue
                seen_ptx.add(tx_uuid)

                sec_el = resolve(tx_el.find("security"))
                sec = sec_by_elem.get(id(sec_el)) if sec_el is not None else None
                if sec is None:
                    ledger.warnings.append(f"UNRESOLVED_SECURITY_TX:{tx_uuid}")
                    continue

                qty = abs(Decimal(_text(tx_el, "shares", "0"))) / SHARE_SCALE
                if qty <= 0:
                    continue
                amount_total = abs(Decimal(_text(tx_el, "amount", "0"))) / CENTS_SCALE
                fee, tax = parse_units(tx_el)
                exec_at, _ = _parse_pp_datetime(_text(tx_el, "date"))
                ccy = (_text(tx_el, "currencyCode") or sec.currency or ledger.base_currency).upper()
                note = _text(tx_el, "note") or None

                if mapped_type in ("BUY", "DELIVERY_INBOUND"):
                    gross = max(Decimal("0"), amount_total - fee - tax)
                    net_amt = -amount_total if mapped_type == "BUY" else Decimal("0")
                    ledger.positions[port.uuid][sec.uuid] += qty
                else:
                    gross = amount_total + fee + tax
                    net_amt = amount_total if mapped_type == "SELL" else Decimal("0")
                    ledger.positions[port.uuid][sec.uuid] -= qty

                unit_px = (gross / qty).quantize(Decimal("0.0001")) if qty > 0 else Decimal("0")

                ledger.trades.append(
                    LedgerTradeSummary(
                        trade_id=tx_uuid,
                        account_id=port.uuid,
                        account_name=port.name,
                        ticker=sec.symbol,
                        tx_type=mapped_type,
                        executed_at_utc=exec_at,
                        shares=qty,
                        price_usd=unit_px,
                        gross_amount_usd=gross.quantize(Decimal("0.01")),
                        commission_usd=fee.quantize(Decimal("0.01")),
                        tax_usd=tax.quantize(Decimal("0.01")),
                        net_amount_usd=net_amt.quantize(Decimal("0.01")),
                        currency=ccy,
                        note=note,
                    )
                )

                if note:
                    ledger.notes.append(
                        LedgerTransactionNote(
                            tx_id=tx_uuid,
                            account_id=port.uuid,
                            account_name=port.name,
                            ticker=sec.symbol,
                            tx_type=mapped_type,
                            executed_at_utc=exec_at,
                            shares=qty,
                            price_usd=unit_px,
                            gross_amount_usd=gross.quantize(Decimal("0.01")),
                            note=note,
                        )
                    )

        # 5. Cash account transactions (cash balance + raw notes on cash txs if present)
        seen_atx: set[str] = set()
        for a_el, acc_uuid, acc_name, _acc_ccy in resolved_cash_els:
            txs_el = resolve(a_el.find("transactions"))
            if txs_el is None:
                continue
            for tx_raw in txs_el.findall("account-transaction"):
                tx_el = resolve(tx_raw)
                if tx_el is None:
                    continue
                pp_type = _text(tx_el, "type").upper()
                amount_total = abs(Decimal(_text(tx_el, "amount", "0"))) / CENTS_SCALE
                tx_uuid = _text(tx_el, "uuid") or _stable_id(
                    "pp-atx", acc_uuid, pp_type, _text(tx_el, "date"), _text(tx_el, "amount")
                )
                if tx_uuid in seen_atx:
                    continue
                seen_atx.add(tx_uuid)

                if pp_type in (
                    "DEPOSIT",
                    "DIVIDENDS",
                    "INTEREST",
                    "TAX_REFUND",
                    "FEES_REFUND",
                    "TRANSFER_IN",
                    "SELL",
                ):
                    ledger.cash_balances[acc_uuid] += amount_total
                elif pp_type in (
                    "REMOVAL",
                    "INTEREST_CHARGE",
                    "TAXES",
                    "FEES",
                    "TRANSFER_OUT",
                    "BUY",
                ):
                    ledger.cash_balances[acc_uuid] -= amount_total

                note = _text(tx_el, "note") or None
                if note and pp_type not in ("BUY", "SELL"):
                    sec_el = resolve(tx_el.find("security"))
                    sec = sec_by_elem.get(id(sec_el)) if sec_el is not None else None
                    exec_at, _ = _parse_pp_datetime(_text(tx_el, "date"))
                    ledger.notes.append(
                        LedgerTransactionNote(
                            tx_id=tx_uuid,
                            account_id=acc_uuid,
                            account_name=acc_name,
                            ticker=sec.symbol if sec is not None else None,
                            tx_type=pp_type,
                            executed_at_utc=exec_at,
                            shares=Decimal("0"),
                            price_usd=Decimal("0"),
                            gross_amount_usd=amount_total.quantize(Decimal("0.01")),
                            note=note,
                        )
                    )

        ledger.trades.sort(key=lambda t: t.executed_at_utc)
        ledger.notes.sort(key=lambda n: n.executed_at_utc)
        return ledger

    def _find_portfolio(
        self, ledger: _ParsedXmlLedger, account_id: str
    ) -> _ParsedPortfolio:
        clean = account_id.strip()
        if clean in ledger.portfolios:
            return ledger.portfolios[clean]
        lower = clean.lower()
        for port in ledger.portfolios.values():
            if port.name.lower() == lower or port.uuid.lower() == lower:
                return port
        raise KeyError(f"Portfolio account {account_id!r} not found in PP XML")

    async def list_accounts(self) -> list[LedgerAccountSummary]:
        ledger = self._parse()
        return [
            LedgerAccountSummary(
                account_id=port.uuid,
                name=port.name,
                currency=port.currency,
                reference_cash_account_id=port.ref_cash_uuid,
                reference_cash_account_name=port.ref_cash_name,
                kind="SECURITIES",
            )
            for port in ledger.portfolios.values()
        ]

    async def get_account_holdings(
        self,
        account_id: str,
        reporting_currency: str = "USD",
    ) -> LedgerAccountHoldings:
        ledger = self._parse()
        port = self._find_portfolio(ledger, account_id)
        warnings_out = list(ledger.warnings)

        if port.ref_cash_uuid is not None:
            cash_balance = ledger.cash_balances.get(port.ref_cash_uuid, Decimal("0.00")).quantize(
                Decimal("0.01")
            )
        else:
            cash_balance = Decimal("0.00")
            warnings_out.append(f"MISSING_REFERENCE_CASH_ACCOUNT:{port.name}")

        raw_holdings: list[tuple[_ParsedSecurity, Decimal, Decimal, Decimal]] = []
        for sec_uuid, shares in ledger.positions.get(port.uuid, {}).items():
            if shares <= 0:
                continue
            sec = ledger.securities.get(sec_uuid)
            if sec is None:
                continue
            if sec.latest_price is None or sec.latest_price <= 0:
                px = Decimal("0")
                mv = Decimal("0.00")
                warnings_out.append(f"MISSING_XML_PRICE:{sec.symbol}")
            else:
                px = sec.latest_price
                mv = (shares * px).quantize(Decimal("0.01"))
            raw_holdings.append((sec, shares, px, mv))

        holdings_value = sum((mv for _, _, _, mv in raw_holdings), Decimal("0.00")).quantize(
            Decimal("0.01")
        )
        account_nav = (cash_balance + holdings_value).quantize(Decimal("0.01"))

        holdings: list[LedgerHolding] = []
        for sec, shares, px, mv in raw_holdings:
            weight_pct = (
                (mv / account_nav * Decimal("100")).quantize(Decimal("0.0001"))
                if account_nav > 0
                else Decimal("0")
            )
            holdings.append(
                LedgerHolding(
                    ticker=sec.symbol,
                    name=sec.name,
                    isin=sec.isin,
                    currency=sec.currency,
                    shares=shares,
                    price_usd=px if px > 0 else None,
                    market_value_usd=mv,
                    weight_pct=weight_pct,
                )
            )

        return LedgerAccountHoldings(
            account_id=port.uuid,
            account_name=port.name,
            reporting_currency=reporting_currency.upper(),
            as_of_utc=datetime.now(UTC),
            cash_balance_usd=cash_balance,
            holdings_value_usd=holdings_value,
            account_nav_usd=account_nav,
            holdings=holdings,
            warnings=warnings_out,
        )

    async def list_matched_trades(
        self,
        account_id: str | None = None,
    ) -> list[LedgerTradeSummary]:
        ledger = self._parse()
        if account_id is None:
            return ledger.trades
        port = self._find_portfolio(ledger, account_id)
        return [t for t in ledger.trades if t.account_id == port.uuid]

    async def list_raw_transaction_notes(
        self,
        account_id: str | None = None,
    ) -> list[LedgerTransactionNote]:
        ledger = self._parse()
        if account_id is None:
            return ledger.notes
        port = self._find_portfolio(ledger, account_id)
        allowed_ids = {port.uuid}
        if port.ref_cash_uuid:
            allowed_ids.add(port.ref_cash_uuid)
        return [n for n in ledger.notes if n.account_id in allowed_ids]
