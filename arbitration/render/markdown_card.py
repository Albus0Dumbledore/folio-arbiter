"""Strict 7-block one-screen Markdown verdict card renderer (SPEC.md §8.1)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from arbitration.contracts.verdict import JudgeVerdict, VerdictCardPayload


def _fmt_utc(dt: datetime | None) -> str:
    if dt is None:
        return "N/A"
    utc_dt = dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    return utc_dt.strftime("%Y-%m-%d %H:%M UTC")


def _fmt_dec(val: Decimal | None, places: int = 2) -> str:
    if val is None:
        return "0"
    q = Decimal("1") if places == 0 else Decimal(f"1e-{places}")
    try:
        return f"{val.quantize(q)}"
    except Exception:
        return str(val)


def _fmt_shares(val: Decimal | None) -> str:
    if val is None or val == 0:
        return "0"
    norm = val.normalize()
    text = format(norm, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _short_hash(digest: str | None, *, prefix: str = "") -> str:
    if not digest:
        return "N/A"
    clean = digest.strip()
    if len(clean) <= 14:
        return f"{prefix}{clean}"
    return f"{prefix}{clean[:8]}...{clean[-6:]}"


def _format_judge_line(label: str, model_id: str | None, verdict: JudgeVerdict | None, error: str | None) -> str:
    name = f"{label} ({model_id})" if model_id else label
    if error:
        return f"- **{name}**: `FAILED` ({error})"
    if verdict is None:
        return f"- **{name}**: `FAILED` (no verdict returned)"
    veto_str = f"YES ({verdict.risk_veto_reason})" if verdict.risk_veto else "NO"
    return (
        f"- **{name}**: `{verdict.verdict}` | conf=`{verdict.confidence:.2f}` | "
        f"veto=`{veto_str}` | cap=`{_fmt_dec(verdict.recommended_position_cap_pct, 2)}%` — "
        f"{verdict.core_thesis}"
    )


def _build_panel_summary_lines(payload: VerdictCardPayload) -> list[str]:
    if payload.final_verdict in ("HARD_REJECT", "CODE_VETO"):
        reason_list = payload.gate_reasons if payload.final_verdict == "HARD_REJECT" else payload.code_veto_reasons
        detail = "; ".join(reason_list) if reason_list else payload.decision_summary
        return [
            "- **Status**: **SHORT-CIRCUITED (0 LLM calls)**",
            f"- **Trigger**: {detail or payload.final_verdict}",
        ]

    if payload.final_verdict == "INCOMPLETE_ERROR":
        a_ok = payload.model_a_verdict is not None and not payload.model_a_error
        b_ok = payload.model_b_verdict is not None and not payload.model_b_error
        a_state = (
            f"OK ({payload.model_a_verdict.verdict}, conf={payload.model_a_verdict.confidence:.2f})"
            if a_ok and payload.model_a_verdict is not None
            else f"FAILED ({payload.model_a_error or 'not reached'})"
        )
        b_state = (
            f"OK ({payload.model_b_verdict.verdict}, conf={payload.model_b_verdict.confidence:.2f})"
            if b_ok and payload.model_b_verdict is not None
            else f"FAILED ({payload.model_b_error or 'not reached'})"
        )
        lines = [
            f"- **Status**: INCOMPLETE_ERROR — Model A: {a_state} | Model B: {b_state}",
        ]
        if payload.decision_summary:
            lines.append(f"- **Detail**: {payload.decision_summary}")
        return lines

    lines = [
        _format_judge_line("Model A", payload.model_a_id, payload.model_a_verdict, payload.model_a_error),
        _format_judge_line("Model B", payload.model_b_id, payload.model_b_verdict, payload.model_b_error),
    ]
    if payload.decision_summary:
        lines.append(f"- **Consensus / Split**: {payload.decision_summary}")
    return lines


def _build_invalidation_lines(payload: VerdictCardPayload) -> list[str]:
    if payload.invalidation_conditions:
        return [
            f"{idx}. `[{cond.metric}]` **{cond.threshold}** — {cond.rationale}"
            for idx, cond in enumerate(payload.invalidation_conditions[:3], start=1)
        ]

    if payload.final_verdict == "HARD_REJECT":
        reasons = ", ".join(payload.gate_reasons) or "deterministic rule triggered"
        return [f"1. N/A — Blocked by Deterministic Gate ({reasons})"]
    if payload.final_verdict == "CODE_VETO":
        reasons = ", ".join(payload.code_veto_reasons) or "account constraint breached"
        return [f"1. N/A — Blocked by Layer-1 Account Constraint ({reasons})"]
    if payload.final_verdict == "INCOMPLETE_ERROR":
        return ["1. N/A — Incomplete Run (Quota Rolled Back; Safe to Retry)"]
    return ["1. N/A — No position approved"]


def render_markdown_card(payload: VerdictCardPayload) -> str:
    """Render the strict 7-block one-screen Markdown verdict card."""
    mode_label = "ARBITRATION 正式裁决" if payload.mode == "ARBITRATION" else "SELF_AUDIT 预检体检"
    tag_label = payload.arb_tag or "N/A"
    quota_label = f"{payload.monthly_official_used}/{payload.monthly_official_limit}"

    lines: list[str] = []

    # 1. Top status banner (+ 7-day SELF_AUDIT disclosure warning if > 0)
    lines.append("### 1. Status Banner / 状态横幅")
    lines.append(
        f"**Mode:** `{mode_label}` | **Status:** `{payload.validity_status}` | "
        f"**Tag:** `{tag_label}` | **Monthly Quota:** `{quota_label}`"
    )
    if payload.prior_7d_self_audit_count > 0:
        last_str = _fmt_utc(payload.prior_7d_self_audit_last_utc)
        lines.append(
            f"> ⚠ 透明度提示 / SELF_AUDIT Disclosure: 近 7 日曾对 **{payload.ticker}** 执行过 "
            f"**{payload.prior_7d_self_audit_count}** 次 `SELF_AUDIT`（最后一次 `{last_str}`）"
        )
    if payload.warnings:
        lines.append(f"> ⚠ Ledger/Data Warnings: `{'; '.join(payload.warnings)}`")
    lines.append("")

    # 2. Final verdict badge
    lines.append("### 2. Final Verdict / 最终裁决")
    lines.append(f"**`[{payload.final_verdict}]`** — `{payload.action} {payload.ticker}` ({payload.horizon})")
    lines.append("")

    # 3. Execution hard boundaries
    lines.append("### 3. Execution Hard Boundaries / 执行硬边界")
    order_type = "LIMIT_ONLY (仅限限价单)" if payload.limit_only else "LIMIT / MARKET"
    half_note = (
        " *(已应用 50% half-position discount / 50% 半仓折价)*"
        if payload.half_position_discount_applied
        else ""
    )
    lines.extend(
        [
            f"- **Target:** `{payload.action}` `{payload.ticker}` | **Horizon:** `{payload.horizon}` | **Account:** `{payload.account_id}`",
            f"- **Order Type:** `{order_type}`",
            (
                f"- **Effective Cap:** `{_fmt_dec(payload.final_position_cap_pct, 2)}%` | "
                f"**Max Order:** `${_fmt_dec(payload.final_max_order_usd, 2)}` | "
                f"**Max Shares:** `{_fmt_shares(payload.final_max_shares)}`{half_note}"
            ),
            f"- **Estimated Commission:** `${_fmt_dec(payload.estimated_commission_usd, 2)}`",
        ]
    )
    lines.append("")

    # 4. Dual-model panel summary
    lines.append("### 4. Dual-Model Panel / 异构双模型合议")
    lines.extend(_build_panel_summary_lines(payload))
    lines.append("")

    # 5. Top 3 Fatal Risks
    lines.append("### 5. Top 3 Fatal Risks / 致命风险")
    if payload.top_3_fatal_risks:
        for idx, risk in enumerate(payload.top_3_fatal_risks[:3], start=1):
            lines.append(f"{idx}. {risk}")
    else:
        lines.append("1. None recorded (short-circuited before panel risk extraction)")
    lines.append("")

    # 6. Quantifiable Invalidation Conditions
    lines.append("### 6. Invalidation Conditions / 客观失效退出条件")
    lines.extend(_build_invalidation_lines(payload))
    lines.append("")

    # 7. Tamper-evident footer watermark
    lines.append("### 7. Audit Watermark / 防篡改存证水印")
    frozen_str = _fmt_utc(payload.frozen_at_utc)
    bundle_short = _short_hash(payload.bundle_sha256, prefix="sha256:")
    run_short = _short_hash(payload.run_sha256, prefix="#")
    lines.append(
        f"`Frozen: {frozen_str} | Evidence: {bundle_short} | Chain: {run_short} | "
        f"Run: {payload.run_id} | 仅决策辅助，严禁自动下单 / Decision support only`"
    )

    return "\n".join(lines)
