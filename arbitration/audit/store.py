from __future__ import annotations

import inspect
import json
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from arbitration.config import RulesConfig
from arbitration.contracts.attribution import TradeAttributionRecord
from arbitration.contracts.hashing import canonical_json_dumps, compute_canonical_sha256
from arbitration.contracts.request import ArbitrationRequest
from arbitration.contracts.store import SectorCacheEntry, SectorCacheStore
from arbitration.contracts.verdict import ValidityStatusType

CANONICAL_RUN_HASH_FIELDS: tuple[str, ...] = (
    "run_id",
    "arb_tag",
    "mode",
    "validity_status",
    "lock_key",
    "period_bucket",
    "superseded_by_run_id",
    "account_id",
    "ticker",
    "action",
    "horizon",
    "proposed_notional_usd",
    "proposed_shares",
    "prior_7d_self_audit_count",
    "prior_7d_self_audit_meta_json",
    "evidence_sha256",
    "gate_passed",
    "gate_reasons_json",
    "code_veto_triggered",
    "code_veto_reasons_json",
    "model_a_id",
    "model_b_id",
    "bull_model_id",
    "bear_model_id",
    "debate_dossier_json",
    "model_a_raw_response",
    "model_b_raw_response",
    "model_a_verdict_json",
    "model_b_verdict_json",
    "final_verdict",
    "final_position_cap_pct",
    "final_max_order_usd",
    "final_max_shares",
    "total_cost_usd",
    "created_at_utc",
    "prev_run_sha256",
)

_DECIMAL_TEXT_FIELDS: frozenset[str] = frozenset(
    {
        "proposed_notional_usd",
        "proposed_shares",
        "final_position_cap_pct",
        "final_max_order_usd",
        "final_max_shares",
        "total_cost_usd",
    }
)

_SCHEMA_PATH = Path(__file__).with_name("schema.sql")


class LockCheckResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    lock_key: str
    period_bucket: str
    is_reroll: bool = False
    official_run_id: str | None = None
    official_arb_tag: str | None = None
    official_created_at_utc: datetime | None = None
    prior_7d_self_audit_count: int = 0
    prior_7d_self_audit_timestamps: list[str] = Field(default_factory=list)
    monthly_official_used: int = 0


class ChainVerifyResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    ok: bool
    checked_count: int
    broken_run_id: str | None = None
    reason: str | None = None


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _parse_utc_iso(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        return _ensure_utc(value)
    return _ensure_utc(datetime.fromisoformat(value))


def _normalize_decimal_text(value: Any, *, allow_none: bool) -> str | None:
    if value is None:
        return None if allow_none else "0"
    dec = value if isinstance(value, Decimal) else Decimal(str(value))
    if dec == 0:
        return "0"
    return format(dec.normalize(), "f")


def _serialize_json_text(value: Any, *, default: str | None = None) -> str | None:
    if value is None:
        return default
    if isinstance(value, str):
        return value
    if isinstance(value, BaseModel):
        return canonical_json_dumps(value)
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def normalize_action_direction(action: str) -> str:
    upper = action.strip().upper()
    if upper in ("BUY", "ADD"):
        return "BUY_SIDE"
    if upper in ("TRIM", "SELL"):
        return "SELL_SIDE"
    if upper == "SHORT":
        return "SHORT_SIDE"
    raise ValueError(f"Unsupported arbitration action: {action!r}")


def compute_lock_key(account_id: str, ticker: str, action: str) -> str:
    return f"{account_id}:{ticker.strip().upper()}:{normalize_action_direction(action)}"


def compute_period_bucket(now_utc: datetime) -> str:
    utc_dt = _ensure_utc(now_utc)
    iso_year, iso_week, _ = utc_dt.isocalendar()
    return f"{iso_year}-W{iso_week:02d}"


def determine_validity_status(
    mode: str,
    final_verdict: str,
    gate_reasons: list[str],
    is_reroll: bool,
) -> ValidityStatusType:
    """Resolve run validity status per SPEC §6.2 exhaustive decision table."""
    if final_verdict == "INCOMPLETE_ERROR":
        return "INCOMPLETE_ERROR"
    if mode == "ARBITRATION" and final_verdict == "HARD_REJECT" and "MONTHLY_QUOTA_EXCEEDED" in gate_reasons:
        return "QUOTA_EXCEEDED"
    if mode == "ARBITRATION" and is_reroll:
        return "INVALID_REROLL"
    if mode == "ARBITRATION":
        return "OFFICIAL"
    return "SELF_AUDIT"


def compute_run_sha256(row_mapping: dict[str, Any]) -> str:
    """Compute canonical SHA-256 over CANONICAL_RUN_HASH_FIELDS."""
    payload: dict[str, Any] = {}
    for field in CANONICAL_RUN_HASH_FIELDS:
        val = row_mapping.get(field)
        if field in ("gate_passed", "code_veto_triggered"):
            payload[field] = bool(val)
        elif field == "prior_7d_self_audit_count":
            payload[field] = int(val or 0)
        elif field in _DECIMAL_TEXT_FIELDS:
            allow_none = field in ("proposed_notional_usd", "proposed_shares")
            payload[field] = _normalize_decimal_text(val, allow_none=allow_none)
        else:
            payload[field] = val
    return compute_canonical_sha256(payload)


def _invoke_render_cards(
    render_cards_fn: Callable[..., Any] | None,
    run_record: dict[str, Any],
) -> tuple[str, str | None]:
    if render_cards_fn is None:
        return "", None

    sig = inspect.signature(render_cards_fn)
    positional_params = [
        p
        for p in sig.parameters.values()
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    if len(positional_params) == 4:
        result = render_cards_fn(
            run_record,
            run_record["prev_run_sha256"],
            run_record["run_sha256"],
            run_record["arb_tag"],
        )
    else:
        result = render_cards_fn(run_record)

    if isinstance(result, dict):
        return str(result.get("verdict_card_md", "")), result.get("verdict_card_png_path")
    if isinstance(result, tuple) and len(result) == 2:
        return str(result[0]), result[1]
    raise TypeError("render_cards_fn must return (verdict_card_md, verdict_card_png_path) or dict")


class AuditStore(SectorCacheStore):
    """SQLite WAL audit persistence, anti-reroll lock, quota, hash-chain, and sector cache."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        self._is_memory = self.db_path == ":memory:"
        self._mem_conn: sqlite3.Connection | None = None
        self._mem_lock = threading.RLock()

        if not self._is_memory:
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

        self.init_schema()

    def _configure_connection(self, conn: sqlite3.Connection) -> sqlite3.Connection:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 30000;")
        if not self._is_memory:
            conn.execute("PRAGMA journal_mode = WAL;")
        return conn

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        if self._is_memory:
            with self._mem_lock:
                if self._mem_conn is None:
                    self._mem_conn = self._configure_connection(
                        sqlite3.connect(":memory:", check_same_thread=False)
                    )
                yield self._mem_conn
            return

        conn = self._configure_connection(sqlite3.connect(self.db_path, timeout=30.0))
        try:
            yield conn
        finally:
            conn.close()

    def close(self) -> None:
        if self._mem_conn is not None:
            self._mem_conn.close()
            self._mem_conn = None

    def init_schema(self) -> None:
        ddl = _SCHEMA_PATH.read_text(encoding="utf-8")
        with self._connection() as conn:
            conn.executescript(ddl)
            conn.commit()

    # ------------------------------------------------------------------
    # SectorCacheStore protocol (30-day TTL)
    # ------------------------------------------------------------------

    def get_sector_cache(
        self,
        ticker: str,
        max_age_days: int = 30,
        *,
        now_utc: datetime | None = None,
    ) -> SectorCacheEntry | None:
        norm_ticker = ticker.strip().upper()
        with self._connection() as conn:
            row = conn.execute(
                """
                SELECT ticker, sector, industry, security_type, updated_at_utc
                FROM sector_cache
                WHERE ticker = ?
                """,
                (norm_ticker,),
            ).fetchone()
        if row is None:
            return None

        updated_at = _parse_utc_iso(row["updated_at_utc"])
        reference_now = _ensure_utc(now_utc or datetime.now(UTC))
        if reference_now - updated_at > timedelta(days=max_age_days):
            return None

        return SectorCacheEntry(
            ticker=row["ticker"],
            sector=row["sector"],
            industry=row["industry"],
            security_type=row["security_type"],
            updated_at_utc=updated_at,
        )

    def upsert_sector_cache(self, entry: SectorCacheEntry) -> None:
        norm_ticker = entry.ticker.strip().upper()
        updated_iso = _ensure_utc(entry.updated_at_utc).isoformat()
        with self._connection() as conn:
            conn.execute(
                """
                INSERT INTO sector_cache (ticker, sector, industry, security_type, updated_at_utc)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(ticker) DO UPDATE SET
                    sector = excluded.sector,
                    industry = excluded.industry,
                    security_type = excluded.security_type,
                    updated_at_utc = excluded.updated_at_utc
                """,
                (
                    norm_ticker,
                    entry.sector,
                    entry.industry,
                    entry.security_type,
                    updated_iso,
                ),
            )
            conn.commit()

    # Convenience aliases matching prompt phrasing
    get_sector = get_sector_cache
    upsert_sector = upsert_sector_cache

    # ------------------------------------------------------------------
    # Lock, Self-Audit Disclosure, and Monthly Quota Lookup
    # ------------------------------------------------------------------

    def check_lock_and_self_audit(
        self,
        request: ArbitrationRequest,
        rules: RulesConfig,
        now_utc: datetime | None = None,
    ) -> LockCheckResult:
        now = _ensure_utc(now_utc or datetime.now(UTC))
        lock_key = compute_lock_key(request.account_id, request.ticker, request.action)
        period_bucket = compute_period_bucket(now)

        lock_cutoff_iso = (
            now - timedelta(days=rules.anti_reroll.lock_window_days)
        ).isoformat()
        self_audit_cutoff_iso = (
            now - timedelta(days=rules.anti_reroll.self_audit_disclosure_lookback_days)
        ).isoformat()

        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        if month_start.month == 12:
            next_month_start = month_start.replace(year=month_start.year + 1, month=1)
        else:
            next_month_start = month_start.replace(month=month_start.month + 1)

        with self._connection() as conn:
            is_reroll = False
            official_run_id: str | None = None
            official_arb_tag: str | None = None
            official_created_at: datetime | None = None

            if request.mode == "ARBITRATION":
                lock_row = conn.execute(
                    """
                    SELECT run_id, arb_tag, created_at_utc
                    FROM arbitration_runs
                    WHERE mode = 'ARBITRATION'
                      AND validity_status = 'OFFICIAL'
                      AND lock_key = ?
                      AND created_at_utc >= ?
                    ORDER BY created_at_utc DESC
                    LIMIT 1
                    """,
                    (lock_key, lock_cutoff_iso),
                ).fetchone()
                if lock_row is not None:
                    is_reroll = True
                    official_run_id = lock_row["run_id"]
                    official_arb_tag = lock_row["arb_tag"]
                    official_created_at = _parse_utc_iso(lock_row["created_at_utc"])

            sa_rows = conn.execute(
                """
                SELECT created_at_utc
                FROM arbitration_runs
                WHERE mode = 'SELF_AUDIT'
                  AND validity_status = 'SELF_AUDIT'
                  AND ticker = ?
                  AND created_at_utc >= ?
                ORDER BY created_at_utc ASC
                """,
                (request.ticker.strip().upper(), self_audit_cutoff_iso),
            ).fetchall()
            sa_timestamps = [row["created_at_utc"] for row in sa_rows]

            quota_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM arbitration_runs
                WHERE mode = 'ARBITRATION'
                  AND validity_status = 'OFFICIAL'
                  AND created_at_utc >= ?
                  AND created_at_utc < ?
                """,
                (month_start.isoformat(), next_month_start.isoformat()),
            ).fetchone()
            monthly_official_used = int(quota_row["cnt"]) if quota_row is not None else 0

        return LockCheckResult(
            lock_key=lock_key,
            period_bucket=period_bucket,
            is_reroll=is_reroll,
            official_run_id=official_run_id,
            official_arb_tag=official_arb_tag,
            official_created_at_utc=official_created_at,
            prior_7d_self_audit_count=len(sa_timestamps),
            prior_7d_self_audit_timestamps=sa_timestamps,
            monthly_official_used=monthly_official_used,
        )

    @staticmethod
    def determine_validity_status(
        mode: str,
        final_verdict: str,
        gate_reasons: list[str],
        is_reroll: bool,
    ) -> ValidityStatusType:
        return determine_validity_status(mode, final_verdict, gate_reasons, is_reroll)

    # ------------------------------------------------------------------
    # Atomic Hash-Chained Persistence + Card Rendering
    # ------------------------------------------------------------------

    def _allocate_arb_tag_in_tx(
        self,
        conn: sqlite3.Connection,
        *,
        ticker: str,
        created_at_dt: datetime,
    ) -> str:
        iso_year, iso_week, _ = _ensure_utc(created_at_dt).isocalendar()
        prefix = f"#ARB-{iso_year % 100:02d}W{iso_week:02d}-{ticker.strip().upper()}-"
        rows = conn.execute(
            "SELECT arb_tag FROM arbitration_runs WHERE arb_tag LIKE ?",
            (f"{prefix}%",),
        ).fetchall()
        max_seq = 0
        for row in rows:
            tag = row["arb_tag"] or ""
            suffix = tag.removeprefix(prefix)
            if suffix.isdigit():
                max_seq = max(max_seq, int(suffix))
        return f"{prefix}{max_seq + 1:02d}"

    def persist_with_cards(
        self,
        run_data: dict[str, Any] | BaseModel,
        render_cards_fn: Callable[..., Any] | None = None,
        lock_window_days: int = 7,
        monthly_official_limit: int = 3,
    ) -> dict[str, Any]:
        """Atomically re-verify lock/quota, allocate arb_tag + hash-chain link, render cards, and insert run."""
        raw = (
            run_data.model_dump(mode="python")
            if isinstance(run_data, BaseModel)
            else dict(run_data)
        )

        run_id = str(raw.get("run_id") or uuid4().hex)
        mode = str(raw["mode"])
        validity_status = str(raw["validity_status"])
        ticker = str(raw["ticker"]).strip().upper()
        action = str(raw["action"]).strip().upper()
        account_id = str(raw["account_id"])
        horizon = str(raw["horizon"]).strip().upper()

        created_at_dt = (
            _parse_utc_iso(raw["created_at_utc"])
            if raw.get("created_at_utc") is not None
            else datetime.now(UTC)
        )
        created_at_iso = created_at_dt.isoformat()

        lock_key = str(raw.get("lock_key") or compute_lock_key(account_id, ticker, action))
        period_bucket = str(raw.get("period_bucket") or compute_period_bucket(created_at_dt))

        record: dict[str, Any] = {
            "run_id": run_id,
            "arb_tag": raw.get("arb_tag"),
            "mode": mode,
            "validity_status": validity_status,
            "lock_key": lock_key,
            "period_bucket": period_bucket,
            "superseded_by_run_id": raw.get("superseded_by_run_id"),
            "account_id": account_id,
            "ticker": ticker,
            "action": action,
            "horizon": horizon,
            "proposed_notional_usd": _normalize_decimal_text(
                raw.get("proposed_notional_usd"), allow_none=True
            ),
            "proposed_shares": _normalize_decimal_text(
                raw.get("proposed_shares"), allow_none=True
            ),
            "prior_7d_self_audit_count": int(raw.get("prior_7d_self_audit_count") or 0),
            "prior_7d_self_audit_meta_json": _serialize_json_text(
                raw.get("prior_7d_self_audit_meta_json"), default="[]"
            )
            or "[]",
            "evidence_sha256": str(raw["evidence_sha256"]),
            "evidence_bundle_json": _serialize_json_text(
                raw.get("evidence_bundle_json"), default="{}"
            )
            or "{}",
            "gate_passed": 1 if raw.get("gate_passed") else 0,
            "gate_reasons_json": _serialize_json_text(
                raw.get("gate_reasons_json"), default="[]"
            )
            or "[]",
            "code_veto_triggered": 1 if raw.get("code_veto_triggered") else 0,
            "code_veto_reasons_json": _serialize_json_text(
                raw.get("code_veto_reasons_json"), default="[]"
            )
            or "[]",
            "model_a_id": raw.get("model_a_id"),
            "model_b_id": raw.get("model_b_id"),
            "bull_model_id": raw.get("bull_model_id"),
            "bear_model_id": raw.get("bear_model_id"),
            "debate_dossier_json": _serialize_json_text(raw.get("debate_dossier_json")),
            "model_a_raw_response": raw.get("model_a_raw_response"),
            "model_b_raw_response": raw.get("model_b_raw_response"),
            "model_a_verdict_json": _serialize_json_text(raw.get("model_a_verdict_json")),
            "model_b_verdict_json": _serialize_json_text(raw.get("model_b_verdict_json")),
            "final_verdict": str(raw["final_verdict"]),
            "final_position_cap_pct": _normalize_decimal_text(
                raw.get("final_position_cap_pct"), allow_none=False
            ),
            "final_max_order_usd": _normalize_decimal_text(
                raw.get("final_max_order_usd"), allow_none=False
            ),
            "final_max_shares": _normalize_decimal_text(
                raw.get("final_max_shares"), allow_none=False
            ),
            "total_cost_usd": _normalize_decimal_text(
                raw.get("total_cost_usd"), allow_none=False
            ),
            "langfuse_trace_id": raw.get("langfuse_trace_id"),
            "created_at_utc": created_at_iso,
        }

        month_start = created_at_dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        if month_start.month == 12:
            next_month_start = month_start.replace(year=month_start.year + 1, month=1)
        else:
            next_month_start = month_start.replace(month=month_start.month + 1)

        with self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                tail = conn.execute(
                    "SELECT run_sha256 FROM arbitration_runs ORDER BY rowid DESC LIMIT 1"
                ).fetchone()
                prev_run_sha256 = str(tail["run_sha256"]) if tail is not None else "GENESIS"
                record["prev_run_sha256"] = prev_run_sha256

                quota_row = conn.execute(
                    """
                    SELECT COUNT(*) AS cnt
                    FROM arbitration_runs
                    WHERE mode = 'ARBITRATION'
                      AND validity_status = 'OFFICIAL'
                      AND created_at_utc >= ?
                      AND created_at_utc < ?
                    """,
                    (month_start.isoformat(), next_month_start.isoformat()),
                ).fetchone()
                used_before = int(quota_row["cnt"]) if quota_row is not None else 0

                if mode == "ARBITRATION" and record["final_verdict"] != "INCOMPLETE_ERROR":
                    lock_cutoff_iso = (
                        created_at_dt - timedelta(days=lock_window_days)
                    ).isoformat()
                    existing_official = conn.execute(
                        """
                        SELECT run_id
                        FROM arbitration_runs
                        WHERE mode = 'ARBITRATION'
                          AND validity_status = 'OFFICIAL'
                          AND lock_key = ?
                          AND created_at_utc >= ?
                        ORDER BY created_at_utc DESC, rowid DESC
                        LIMIT 1
                        """,
                        (lock_key, lock_cutoff_iso),
                    ).fetchone()

                    if existing_official is not None:
                        record["validity_status"] = "INVALID_REROLL"
                        record["superseded_by_run_id"] = str(existing_official["run_id"])
                        record["arb_tag"] = None
                    elif (
                        record["validity_status"] == "OFFICIAL"
                        and used_before >= monthly_official_limit
                    ):
                        record["validity_status"] = "QUOTA_EXCEEDED"
                        record["final_verdict"] = "HARD_REJECT"
                        record["gate_passed"] = 0
                        try:
                            gate_reasons = json.loads(record["gate_reasons_json"])
                            if not isinstance(gate_reasons, list):
                                gate_reasons = []
                        except Exception:
                            gate_reasons = []
                        if "MONTHLY_QUOTA_EXCEEDED" not in gate_reasons:
                            gate_reasons.append("MONTHLY_QUOTA_EXCEEDED")
                        record["gate_reasons_json"] = (
                            _serialize_json_text(gate_reasons, default="[]") or "[]"
                        )
                        record["final_position_cap_pct"] = "0"
                        record["final_max_order_usd"] = "0"
                        record["final_max_shares"] = "0"
                        record["arb_tag"] = None

                if record["validity_status"] == "OFFICIAL":
                    if not record["arb_tag"]:
                        record["arb_tag"] = self._allocate_arb_tag_in_tx(
                            conn, ticker=ticker, created_at_dt=created_at_dt
                        )
                    monthly_official_used = used_before + 1
                else:
                    record["arb_tag"] = None
                    monthly_official_used = used_before

                record["run_sha256"] = compute_run_sha256(record)

                render_record = {**record, "monthly_official_used": monthly_official_used}
                verdict_card_md, verdict_card_png_path = _invoke_render_cards(
                    render_cards_fn, render_record
                )
                record["verdict_card_md"] = verdict_card_md
                record["verdict_card_png_path"] = verdict_card_png_path

                conn.execute(
                    """
                    INSERT INTO arbitration_runs (
                        run_id, arb_tag, mode, validity_status, lock_key, period_bucket,
                        superseded_by_run_id, account_id, ticker, action, horizon,
                        proposed_notional_usd, proposed_shares,
                        prior_7d_self_audit_count, prior_7d_self_audit_meta_json,
                        evidence_sha256, evidence_bundle_json,
                        gate_passed, gate_reasons_json,
                        code_veto_triggered, code_veto_reasons_json,
                        model_a_id, model_b_id, bull_model_id, bear_model_id,
                        debate_dossier_json, model_a_raw_response, model_b_raw_response,
                        model_a_verdict_json, model_b_verdict_json,
                        final_verdict, final_position_cap_pct, final_max_order_usd,
                        final_max_shares, total_cost_usd,
                        verdict_card_md, verdict_card_png_path, langfuse_trace_id,
                        created_at_utc, prev_run_sha256, run_sha256
                    ) VALUES (
                        :run_id, :arb_tag, :mode, :validity_status, :lock_key, :period_bucket,
                        :superseded_by_run_id, :account_id, :ticker, :action, :horizon,
                        :proposed_notional_usd, :proposed_shares,
                        :prior_7d_self_audit_count, :prior_7d_self_audit_meta_json,
                        :evidence_sha256, :evidence_bundle_json,
                        :gate_passed, :gate_reasons_json,
                        :code_veto_triggered, :code_veto_reasons_json,
                        :model_a_id, :model_b_id, :bull_model_id, :bear_model_id,
                        :debate_dossier_json, :model_a_raw_response, :model_b_raw_response,
                        :model_a_verdict_json, :model_b_verdict_json,
                        :final_verdict, :final_position_cap_pct, :final_max_order_usd,
                        :final_max_shares, :total_cost_usd,
                        :verdict_card_md, :verdict_card_png_path, :langfuse_trace_id,
                        :created_at_utc, :prev_run_sha256, :run_sha256
                    )
                    """,
                    record,
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise

        return {**record, "monthly_official_used": monthly_official_used}

    def verify_chain(self) -> ChainVerifyResult:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM arbitration_runs ORDER BY rowid ASC"
            ).fetchall()

        expected_prev = "GENESIS"
        checked = 0
        for row in rows:
            row_dict = dict(row)
            run_id = str(row_dict["run_id"])
            if row_dict["prev_run_sha256"] != expected_prev:
                return ChainVerifyResult(
                    ok=False,
                    checked_count=checked,
                    broken_run_id=run_id,
                    reason=(
                        f"prev_run_sha256 mismatch: expected {expected_prev}, "
                        f"got {row_dict['prev_run_sha256']}"
                    ),
                )
            recomputed = compute_run_sha256(row_dict)
            if row_dict["run_sha256"] != recomputed:
                return ChainVerifyResult(
                    ok=False,
                    checked_count=checked,
                    broken_run_id=run_id,
                    reason=(
                        f"run_sha256 mismatch: expected {recomputed}, "
                        f"got {row_dict['run_sha256']}"
                    ),
                )
            expected_prev = str(row_dict["run_sha256"])
            checked += 1

        return ChainVerifyResult(ok=True, checked_count=checked)

    # ------------------------------------------------------------------
    # Run Queries & Isolated Post-Verdict Notes
    # ------------------------------------------------------------------

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM arbitration_runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        return dict(row) if row is not None else None

    def get_run_by_arb_tag(self, arb_tag: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM arbitration_runs WHERE arb_tag = ?",
                (arb_tag,),
            ).fetchone()
        return dict(row) if row is not None else None

    def list_runs(
        self,
        *,
        mode: str | None = None,
        validity_status: str | None = None,
        ticker: str | None = None,
        account_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if mode is not None:
            clauses.append("mode = ?")
            params.append(mode)
        if validity_status is not None:
            clauses.append("validity_status = ?")
            params.append(validity_status)
        if ticker is not None:
            clauses.append("ticker = ?")
            params.append(ticker.strip().upper())
        if account_id is not None:
            clauses.append("account_id = ?")
            params.append(account_id)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([limit, offset])

        with self._connection() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM arbitration_runs
                {where_sql}
                ORDER BY created_at_utc DESC, rowid DESC
                LIMIT ? OFFSET ?
                """,
                params,
            ).fetchall()
        return [dict(row) for row in rows]

    def add_post_verdict_note(
        self,
        run_id: str,
        author_alias: str,
        human_rationale: str,
        *,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        rationale_clean = human_rationale.strip()
        if not rationale_clean:
            raise ValueError("human_rationale must not be empty")
        alias_clean = author_alias.strip() or "operator"
        created_iso = _ensure_utc(now_utc or datetime.now(UTC)).isoformat()

        with self._connection() as conn:
            exists = conn.execute(
                "SELECT 1 FROM arbitration_runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            if exists is None:
                raise KeyError(f"Unknown run_id for post-verdict note: {run_id}")

            cursor = conn.execute(
                """
                INSERT INTO post_verdict_notes (run_id, author_alias, human_rationale, created_at_utc)
                VALUES (?, ?, ?, ?)
                """,
                (run_id, alias_clean, rationale_clean, created_iso),
            )
            conn.commit()
            note_id = cursor.lastrowid

        return {
            "id": note_id,
            "run_id": run_id,
            "author_alias": alias_clean,
            "human_rationale": rationale_clean,
            "created_at_utc": created_iso,
        }

    def list_post_verdict_notes(self, run_id: str) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT id, run_id, author_alias, human_rationale, created_at_utc
                FROM post_verdict_notes
                WHERE run_id = ?
                ORDER BY created_at_utc ASC, id ASC
                """,
                (run_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------
    # Trade Attribution & Counterfactual CRUD
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_attribution(row: sqlite3.Row) -> TradeAttributionRecord:
        def _opt_dec(val: str | None) -> Decimal | None:
            return Decimal(val) if val is not None else None

        return TradeAttributionRecord(
            id=int(row["id"]),
            attribution_type=row["attribution_type"],
            run_id=row["run_id"],
            arb_tag=row["arb_tag"],
            pp_trade_external_id=row["pp_trade_external_id"],
            account_id=row["account_id"],
            ticker=row["ticker"],
            action=row["action"],
            entry_date=date.fromisoformat(row["entry_date"]),
            entry_price_usd=Decimal(row["entry_price_usd"]),
            price_t30_usd=_opt_dec(row["price_t30_usd"]),
            return_t30_pct=_opt_dec(row["return_t30_pct"]),
            price_t90_usd=_opt_dec(row["price_t90_usd"]),
            return_t90_pct=_opt_dec(row["return_t90_pct"]),
            realized_pnl_usd=_opt_dec(row["realized_pnl_usd"]),
            realized_return_pct=_opt_dec(row["realized_return_pct"]),
            outcome_status=row["outcome_status"],
            updated_at_utc=_parse_utc_iso(row["updated_at_utc"]),
        )

    def upsert_attribution(self, record: TradeAttributionRecord) -> TradeAttributionRecord:
        def _dec_str(val: Decimal | None) -> str | None:
            return _normalize_decimal_text(val, allow_none=True)

        params = {
            "attribution_type": record.attribution_type,
            "run_id": record.run_id,
            "arb_tag": record.arb_tag,
            "pp_trade_external_id": record.pp_trade_external_id,
            "account_id": record.account_id,
            "ticker": record.ticker.strip().upper(),
            "action": record.action.strip().upper(),
            "entry_date": record.entry_date.isoformat(),
            "entry_price_usd": _normalize_decimal_text(record.entry_price_usd, allow_none=False),
            "price_t30_usd": _dec_str(record.price_t30_usd),
            "return_t30_pct": _dec_str(record.return_t30_pct),
            "price_t90_usd": _dec_str(record.price_t90_usd),
            "return_t90_pct": _dec_str(record.return_t90_pct),
            "realized_pnl_usd": _dec_str(record.realized_pnl_usd),
            "realized_return_pct": _dec_str(record.realized_return_pct),
            "outcome_status": record.outcome_status,
            "updated_at_utc": _ensure_utc(record.updated_at_utc).isoformat(),
        }

        with self._connection() as conn:
            if record.pp_trade_external_id is not None:
                cursor = conn.execute(
                    """
                    INSERT INTO trade_attributions (
                        attribution_type, run_id, arb_tag, pp_trade_external_id,
                        account_id, ticker, action, entry_date, entry_price_usd,
                        price_t30_usd, return_t30_pct, price_t90_usd, return_t90_pct,
                        realized_pnl_usd, realized_return_pct, outcome_status, updated_at_utc
                    ) VALUES (
                        :attribution_type, :run_id, :arb_tag, :pp_trade_external_id,
                        :account_id, :ticker, :action, :entry_date, :entry_price_usd,
                        :price_t30_usd, :return_t30_pct, :price_t90_usd, :return_t90_pct,
                        :realized_pnl_usd, :realized_return_pct, :outcome_status, :updated_at_utc
                    )
                    ON CONFLICT(pp_trade_external_id) DO UPDATE SET
                        attribution_type = excluded.attribution_type,
                        run_id = excluded.run_id,
                        arb_tag = excluded.arb_tag,
                        account_id = excluded.account_id,
                        ticker = excluded.ticker,
                        action = excluded.action,
                        entry_date = excluded.entry_date,
                        entry_price_usd = excluded.entry_price_usd,
                        price_t30_usd = COALESCE(excluded.price_t30_usd, trade_attributions.price_t30_usd),
                        return_t30_pct = COALESCE(excluded.return_t30_pct, trade_attributions.return_t30_pct),
                        price_t90_usd = COALESCE(excluded.price_t90_usd, trade_attributions.price_t90_usd),
                        return_t90_pct = COALESCE(excluded.return_t90_pct, trade_attributions.return_t90_pct),
                        realized_pnl_usd = COALESCE(excluded.realized_pnl_usd, trade_attributions.realized_pnl_usd),
                        realized_return_pct = COALESCE(excluded.realized_return_pct, trade_attributions.realized_return_pct),
                        outcome_status = excluded.outcome_status,
                        updated_at_utc = excluded.updated_at_utc
                    """,
                    params,
                )
                row = conn.execute(
                    "SELECT * FROM trade_attributions WHERE pp_trade_external_id = ?",
                    (record.pp_trade_external_id,),
                ).fetchone()
            elif record.run_id is not None and record.attribution_type == "COUNTERFACTUAL_BLOCKED":
                existing = conn.execute(
                    """
                    SELECT id FROM trade_attributions
                    WHERE run_id = ? AND attribution_type = 'COUNTERFACTUAL_BLOCKED'
                    """,
                    (record.run_id,),
                ).fetchone()
                if existing is not None:
                    params["id"] = existing["id"]
                    conn.execute(
                        """
                        UPDATE trade_attributions SET
                            arb_tag = :arb_tag,
                            account_id = :account_id,
                            ticker = :ticker,
                            action = :action,
                            entry_date = :entry_date,
                            entry_price_usd = :entry_price_usd,
                            price_t30_usd = COALESCE(:price_t30_usd, price_t30_usd),
                            return_t30_pct = COALESCE(:return_t30_pct, return_t30_pct),
                            price_t90_usd = COALESCE(:price_t90_usd, price_t90_usd),
                            return_t90_pct = COALESCE(:return_t90_pct, return_t90_pct),
                            outcome_status = :outcome_status,
                            updated_at_utc = :updated_at_utc
                        WHERE id = :id
                        """,
                        params,
                    )
                    row = conn.execute(
                        "SELECT * FROM trade_attributions WHERE id = ?", (existing["id"],)
                    ).fetchone()
                else:
                    cursor = conn.execute(
                        """
                        INSERT INTO trade_attributions (
                            attribution_type, run_id, arb_tag, pp_trade_external_id,
                            account_id, ticker, action, entry_date, entry_price_usd,
                            price_t30_usd, return_t30_pct, price_t90_usd, return_t90_pct,
                            realized_pnl_usd, realized_return_pct, outcome_status, updated_at_utc
                        ) VALUES (
                            :attribution_type, :run_id, :arb_tag, :pp_trade_external_id,
                            :account_id, :ticker, :action, :entry_date, :entry_price_usd,
                            :price_t30_usd, :return_t30_pct, :price_t90_usd, :return_t90_pct,
                            :realized_pnl_usd, :realized_return_pct, :outcome_status, :updated_at_utc
                        )
                        """,
                        params,
                    )
                    row = conn.execute(
                        "SELECT * FROM trade_attributions WHERE id = ?", (cursor.lastrowid,)
                    ).fetchone()
            else:
                cursor = conn.execute(
                    """
                    INSERT INTO trade_attributions (
                        attribution_type, run_id, arb_tag, pp_trade_external_id,
                        account_id, ticker, action, entry_date, entry_price_usd,
                        price_t30_usd, return_t30_pct, price_t90_usd, return_t90_pct,
                        realized_pnl_usd, realized_return_pct, outcome_status, updated_at_utc
                    ) VALUES (
                        :attribution_type, :run_id, :arb_tag, :pp_trade_external_id,
                        :account_id, :ticker, :action, :entry_date, :entry_price_usd,
                        :price_t30_usd, :return_t30_pct, :price_t90_usd, :return_t90_pct,
                        :realized_pnl_usd, :realized_return_pct, :outcome_status, :updated_at_utc
                    )
                    """,
                    params,
                )
                row = conn.execute(
                    "SELECT * FROM trade_attributions WHERE id = ?", (cursor.lastrowid,)
                ).fetchone()

            conn.commit()

        assert row is not None
        return self._row_to_attribution(row)

    def record_counterfactual_blocked(
        self,
        *,
        run_id: str,
        arb_tag: str | None,
        account_id: str,
        ticker: str,
        action: str,
        entry_date: date,
        entry_price_usd: Decimal,
        updated_at_utc: datetime | None = None,
    ) -> TradeAttributionRecord:
        record = TradeAttributionRecord(
            attribution_type="COUNTERFACTUAL_BLOCKED",
            run_id=run_id,
            arb_tag=arb_tag,
            pp_trade_external_id=None,
            account_id=account_id,
            ticker=ticker.strip().upper(),
            action=action.strip().upper(),
            entry_date=entry_date,
            entry_price_usd=entry_price_usd,
            outcome_status="COUNTERFACTUAL",
            updated_at_utc=_ensure_utc(updated_at_utc or datetime.now(UTC)),
        )
        return self.upsert_attribution(record)

    def list_attributions(
        self,
        *,
        attribution_type: str | None = None,
        outcome_status: str | None = None,
        ticker: str | None = None,
        account_id: str | None = None,
    ) -> list[TradeAttributionRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if attribution_type is not None:
            clauses.append("attribution_type = ?")
            params.append(attribution_type)
        if outcome_status is not None:
            clauses.append("outcome_status = ?")
            params.append(outcome_status)
        if ticker is not None:
            clauses.append("ticker = ?")
            params.append(ticker.strip().upper())
        if account_id is not None:
            clauses.append("account_id = ?")
            params.append(account_id)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connection() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM trade_attributions
                {where_sql}
                ORDER BY entry_date DESC, id DESC
                """,
                params,
            ).fetchall()
        return [self._row_to_attribution(row) for row in rows]

    def get_pending_counterfactuals(self) -> list[TradeAttributionRecord]:
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM trade_attributions
                WHERE attribution_type = 'COUNTERFACTUAL_BLOCKED'
                  AND (price_t30_usd IS NULL OR price_t90_usd IS NULL)
                ORDER BY entry_date ASC, id ASC
                """
            ).fetchall()
        return [self._row_to_attribution(row) for row in rows]

    def update_counterfactual_metrics(
        self,
        attribution_id: int,
        *,
        price_t30_usd: Decimal | None = None,
        return_t30_pct: Decimal | None = None,
        price_t90_usd: Decimal | None = None,
        return_t90_pct: Decimal | None = None,
        updated_at_utc: datetime | None = None,
    ) -> TradeAttributionRecord:
        now_iso = _ensure_utc(updated_at_utc or datetime.now(UTC)).isoformat()
        with self._connection() as conn:
            existing = conn.execute(
                "SELECT * FROM trade_attributions WHERE id = ?",
                (attribution_id,),
            ).fetchone()
            if existing is None:
                raise KeyError(f"Unknown trade_attributions id: {attribution_id}")

            conn.execute(
                """
                UPDATE trade_attributions SET
                    price_t30_usd = COALESCE(?, price_t30_usd),
                    return_t30_pct = COALESCE(?, return_t30_pct),
                    price_t90_usd = COALESCE(?, price_t90_usd),
                    return_t90_pct = COALESCE(?, return_t90_pct),
                    updated_at_utc = ?
                WHERE id = ?
                """,
                (
                    _normalize_decimal_text(price_t30_usd, allow_none=True),
                    _normalize_decimal_text(return_t30_pct, allow_none=True),
                    _normalize_decimal_text(price_t90_usd, allow_none=True),
                    _normalize_decimal_text(return_t90_pct, allow_none=True),
                    now_iso,
                    attribution_id,
                ),
            )
            conn.commit()
            updated = conn.execute(
                "SELECT * FROM trade_attributions WHERE id = ?",
                (attribution_id,),
            ).fetchone()

        assert updated is not None
        return self._row_to_attribution(updated)
