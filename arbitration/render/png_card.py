"""1080px dark-slate high-contrast Pillow PNG verdict card renderer."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from arbitration.contracts.verdict import VerdictCardPayload
from arbitration.render.markdown_card import render_markdown_card

CARD_WIDTH = 1080
MARGIN_X = 36
CARD_PAD_X = 24
CONTENT_WIDTH = CARD_WIDTH - (MARGIN_X * 2) - (CARD_PAD_X * 2)

# Dark-slate high-contrast palette
BG_COLOR = (15, 23, 42)          # #0f172a
PANEL_BG = (30, 41, 59)          # #1e293b
PANEL_ALT = (23, 33, 49)         # #172131
BORDER_COLOR = (51, 65, 85)      # #334155
TEXT_PRIMARY = (248, 250, 252)   # #f8fafc
TEXT_SECONDARY = (148, 163, 184) # #94a3b8
TEXT_MUTED = (100, 116, 139)     # #64748b

WARN_BG = (69, 45, 16)
WARN_BORDER = (217, 119, 6)
WARN_TEXT = (253, 230, 138)

_VERDICT_COLORS: dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = {
    "APPROVED": ((6, 78, 59), (52, 211, 153)),
    "APPROVED_CONSERVATIVE": ((19, 78, 74), (45, 212, 191)),
    "NO_ACTION": ((120, 53, 15), (251, 191, 36)),
    "RISK_VETO": ((127, 29, 29), (248, 113, 113)),
    "CODE_VETO": ((127, 29, 29), (248, 113, 113)),
    "HARD_REJECT": ((127, 29, 29), (248, 113, 113)),
    "REJECTED": ((127, 29, 29), (248, 113, 113)),
    "INCOMPLETE_ERROR": ((124, 45, 18), (251, 146, 60)),
}

_FONT_CANDIDATES_REGULAR: tuple[str, ...] = (
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\segoeui.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)

_FONT_CANDIDATES_BOLD: tuple[str, ...] = (
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\segoeui.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)


def _load_font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = _FONT_CANDIDATES_BOLD if bold else _FONT_CANDIDATES_REGULAR
    for candidate in candidates:
        p = Path(candidate)
        if p.exists():
            try:
                return ImageFont.truetype(str(p), size=size)
            except Exception:
                continue
    return ImageFont.load_default()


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
    text = format(val.normalize(), "f")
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


def _wrap_text(
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
    draw: ImageDraw.ImageDraw,
) -> list[str]:
    """Wrap mixed CJK/ASCII text by pixel width."""
    if not text:
        return [""]

    lines: list[str] = []
    for raw_para in text.splitlines() or [""]:
        if not raw_para.strip():
            lines.append("")
            continue
        current = ""
        for ch in raw_para:
            candidate = current + ch
            if draw.textlength(candidate, font=font) <= max_width or not current:
                current = candidate
            else:
                # Prefer breaking at whitespace when near an ASCII word boundary
                if ch != " " and " " in current:
                    head, tail = current.rsplit(" ", 1)
                    if head and draw.textlength(tail + ch, font=font) < max_width * 0.65:
                        lines.append(head)
                        current = tail + ch
                        continue
                lines.append(current.rstrip())
                current = ch.lstrip() if ch == " " else ch
        if current:
            lines.append(current.rstrip())
    return lines or [""]


def _resolve_output_path(
    payload: VerdictCardPayload,
    output_path: Path | str | None,
    output_dir: Path | str | None,
) -> Path:
    if output_path is not None:
        p = Path(output_path)
        if p.is_dir() or (not p.suffix and output_dir is None):
            return p / f"{payload.run_id}.png"
        return p
    base_dir = Path(output_dir) if output_dir is not None else Path("data/cards")
    return base_dir / f"{payload.run_id}.png"


def render_png_card(
    payload: VerdictCardPayload,
    output_path: Path | str | None = None,
    *,
    output_dir: Path | str | None = None,
) -> Path:
    """Render a 1080px wide dark-slate high-contrast verdict card PNG with all 7 blocks."""
    dest = _resolve_output_path(payload, output_path, output_dir)
    dest.parent.mkdir(parents=True, exist_ok=True)

    font_title = _load_font(28, bold=True)
    font_badge = _load_font(26, bold=True)
    font_section = _load_font(18, bold=True)
    font_body = _load_font(17, bold=False)
    font_small = _load_font(14, bold=False)

    # Scratch draw context for exact pixel measurements
    scratch = Image.new("RGB", (CARD_WIDTH, 200), BG_COLOR)
    measure_draw = ImageDraw.Draw(scratch)

    # Build structured block contents
    mode_label = "ARBITRATION 正式裁决" if payload.mode == "ARBITRATION" else "SELF_AUDIT 预检体检"
    tag_label = payload.arb_tag or "N/A"
    quota_label = f"{payload.monthly_official_used}/{payload.monthly_official_limit}"

    # Block 1 items
    banner_line = (
        f"Mode: {mode_label}   |   Status: {payload.validity_status}   |   "
        f"Tag: {tag_label}   |   Quota: {quota_label}"
    )
    sa_warning_line: str | None = None
    if payload.prior_7d_self_audit_count > 0:
        sa_warning_line = (
            f"[!] 透明度提示 / SELF_AUDIT Disclosure: 近 7 日曾对 {payload.ticker} 执行过 "
            f"{payload.prior_7d_self_audit_count} 次 SELF_AUDIT（最后一次 {_fmt_utc(payload.prior_7d_self_audit_last_utc)}）"
        )
    data_warning_line: str | None = (
        f"[!] Warnings: {'; '.join(payload.warnings)}" if payload.warnings else None
    )

    # Block 3 items
    order_type = "LIMIT_ONLY (仅限限价单)" if payload.limit_only else "LIMIT / MARKET"
    half_note = "  [50% half-position discount / 50% 半仓折价]" if payload.half_position_discount_applied else ""
    exec_lines = [
        f"Target: {payload.action} {payload.ticker}   |   Horizon: {payload.horizon}   |   Account: {payload.account_id}",
        f"Order Type: {order_type}   |   Est. Commission: ${_fmt_dec(payload.estimated_commission_usd, 2)}",
        (
            f"Effective Cap: {_fmt_dec(payload.final_position_cap_pct, 2)}%   |   "
            f"Max Order: ${_fmt_dec(payload.final_max_order_usd, 2)}   |   "
            f"Max Shares: {_fmt_shares(payload.final_max_shares)}{half_note}"
        ),
    ]

    # Block 4 items
    if payload.final_verdict in ("HARD_REJECT", "CODE_VETO"):
        reasons = payload.gate_reasons if payload.final_verdict == "HARD_REJECT" else payload.code_veto_reasons
        panel_lines = [
            "SHORT-CIRCUITED (0 LLM calls)",
            f"Trigger: {'; '.join(reasons) if reasons else payload.decision_summary or payload.final_verdict}",
        ]
    elif payload.final_verdict == "INCOMPLETE_ERROR":
        a_ok = payload.model_a_verdict is not None and not payload.model_a_error
        b_ok = payload.model_b_verdict is not None and not payload.model_b_error
        a_st = (
            f"OK ({payload.model_a_verdict.verdict}, conf={payload.model_a_verdict.confidence:.2f})"
            if a_ok and payload.model_a_verdict is not None
            else f"FAILED ({payload.model_a_error or 'not reached'})"
        )
        b_st = (
            f"OK ({payload.model_b_verdict.verdict}, conf={payload.model_b_verdict.confidence:.2f})"
            if b_ok and payload.model_b_verdict is not None
            else f"FAILED ({payload.model_b_error or 'not reached'})"
        )
        panel_lines = [f"INCOMPLETE_ERROR — Model A: {a_st} | Model B: {b_st}"]
        if payload.decision_summary:
            panel_lines.append(payload.decision_summary)
    else:
        panel_lines = []
        for lbl, mid, v, err in (
            ("Model A", payload.model_a_id, payload.model_a_verdict, payload.model_a_error),
            ("Model B", payload.model_b_id, payload.model_b_verdict, payload.model_b_error),
        ):
            name = f"{lbl} ({mid})" if mid else lbl
            if err or v is None:
                panel_lines.append(f"{name}: FAILED ({err or 'missing'})")
            else:
                veto_txt = f"YES ({v.risk_veto_reason})" if v.risk_veto else "NO"
                panel_lines.append(
                    f"{name}: {v.verdict} | conf={v.confidence:.2f} | veto={veto_txt} | "
                    f"cap={_fmt_dec(v.recommended_position_cap_pct, 2)}% — {v.core_thesis}"
                )
        if payload.decision_summary:
            panel_lines.append(f"Consensus/Split: {payload.decision_summary}")

    # Block 5 items
    risk_lines = (
        [f"{i}. {r}" for i, r in enumerate(payload.top_3_fatal_risks[:3], start=1)]
        if payload.top_3_fatal_risks
        else ["1. None recorded (short-circuited before panel risk extraction)"]
    )

    # Block 6 items
    if payload.invalidation_conditions:
        inv_lines = [
            f"{i}. [{c.metric}] {c.threshold} — {c.rationale}"
            for i, c in enumerate(payload.invalidation_conditions[:3], start=1)
        ]
    elif payload.final_verdict == "HARD_REJECT":
        inv_lines = [f"1. N/A — Blocked by Deterministic Gate ({', '.join(payload.gate_reasons) or 'rule'})"]
    elif payload.final_verdict == "CODE_VETO":
        inv_lines = [f"1. N/A — Blocked by Layer-1 Account Constraint ({', '.join(payload.code_veto_reasons) or 'constraint'})"]
    elif payload.final_verdict == "INCOMPLETE_ERROR":
        inv_lines = ["1. N/A — Incomplete Run (Quota Rolled Back; Safe to Retry)"]
    else:
        inv_lines = ["1. N/A — No position approved"]

    # Block 7 watermark
    watermark_text = (
        f"Frozen: {_fmt_utc(payload.frozen_at_utc)}   |   "
        f"Evidence: {_short_hash(payload.bundle_sha256, prefix='sha256:')}   |   "
        f"Chain: {_short_hash(payload.run_sha256, prefix='#')}   |   "
        f"Run: {payload.run_id}\n"
        "仅决策辅助，严禁自动下单 / Decision support only"
    )

    # Pre-wrap all sections and measure exact heights
    line_h_body = 25
    line_h_small = 21
    section_gap = 16

    def prepare_panel(header: str, items: list[str], font=font_body, lh: int = line_h_body) -> tuple[str, list[str], int]:
        wrapped: list[str] = []
        for item in items:
            wrapped.extend(_wrap_text(item, font, CONTENT_WIDTH, measure_draw))
        height = 16 + 26 + 8 + len(wrapped) * lh + 16
        return header, wrapped, height

    b1_wrapped = _wrap_text(banner_line, font_body, CONTENT_WIDTH, measure_draw)
    b1_h = 18 + 34 + 8 + len(b1_wrapped) * line_h_body + 16
    sa_wrapped = _wrap_text(sa_warning_line, font_body, CONTENT_WIDTH, measure_draw) if sa_warning_line else []
    sa_h = (12 + len(sa_wrapped) * line_h_body + 12) if sa_wrapped else 0
    dw_wrapped = _wrap_text(data_warning_line, font_small, CONTENT_WIDTH, measure_draw) if data_warning_line else []
    dw_h = (10 + len(dw_wrapped) * line_h_small + 10) if dw_wrapped else 0

    # Block 2: Final Verdict Badge
    badge_text = f"2. FINAL VERDICT:  [{payload.final_verdict}]  —  {payload.action} {payload.ticker} ({payload.horizon})"
    badge_font = font_badge
    if measure_draw.textlength(badge_text, font=badge_font) > CONTENT_WIDTH:
        badge_font = _load_font(22, bold=True)
    badge_wrapped = _wrap_text(badge_text, badge_font, CONTENT_WIDTH, measure_draw)
    badge_lh = 32
    badge_h = 20 + len(badge_wrapped) * badge_lh + 18
    b3_header, b3_lines, b3_h = prepare_panel("3. EXECUTION HARD BOUNDARIES / 执行硬边界", exec_lines)
    b4_header, b4_lines, b4_h = prepare_panel("4. DUAL-MODEL PANEL / 异构双模型合议", panel_lines)
    b5_header, b5_lines, b5_h = prepare_panel("5. TOP 3 FATAL RISKS / 致命风险", risk_lines)
    b6_header, b6_lines, b6_h = prepare_panel("6. INVALIDATION CONDITIONS / 客观失效退出条件", inv_lines)

    b7_wrapped = _wrap_text(watermark_text, font_small, CONTENT_WIDTH, measure_draw)
    b7_h = 14 + len(b7_wrapped) * line_h_small + 14

    total_height = (
        28
        + b1_h
        + (10 + sa_h if sa_h else 0)
        + (10 + dw_h if dw_h else 0)
        + section_gap
        + badge_h
        + section_gap
        + b3_h
        + section_gap
        + b4_h
        + section_gap
        + b5_h
        + section_gap
        + b6_h
        + section_gap
        + b7_h
        + 28
    )

    img = Image.new("RGB", (CARD_WIDTH, total_height), BG_COLOR)
    draw = ImageDraw.Draw(img)

    y = 28

    # Block 1: Status Banner
    draw.rounded_rectangle(
        [(MARGIN_X, y), (CARD_WIDTH - MARGIN_X, y + b1_h)],
        radius=12,
        fill=PANEL_BG,
        outline=BORDER_COLOR,
        width=2,
    )
    draw.text((MARGIN_X + CARD_PAD_X, y + 16), "FOLIO-ARBITER  |  1. STATUS BANNER", fill=TEXT_PRIMARY, font=font_title)
    cur_y = y + 58
    for line in b1_wrapped:
        draw.text((MARGIN_X + CARD_PAD_X, cur_y), line, fill=TEXT_SECONDARY, font=font_body)
        cur_y += line_h_body
    y += b1_h

    if sa_wrapped:
        y += 10
        draw.rounded_rectangle(
            [(MARGIN_X, y), (CARD_WIDTH - MARGIN_X, y + sa_h)],
            radius=10,
            fill=WARN_BG,
            outline=WARN_BORDER,
            width=2,
        )
        wy = y + 12
        for line in sa_wrapped:
            draw.text((MARGIN_X + CARD_PAD_X, wy), line, fill=WARN_TEXT, font=font_body)
            wy += line_h_body
        y += sa_h

    if dw_wrapped:
        y += 10
        draw.rounded_rectangle(
            [(MARGIN_X, y), (CARD_WIDTH - MARGIN_X, y + dw_h)],
            radius=10,
            fill=WARN_BG,
            outline=WARN_BORDER,
            width=1,
        )
        wy = y + 10
        for line in dw_wrapped:
            draw.text((MARGIN_X + CARD_PAD_X, wy), line, fill=WARN_TEXT, font=font_small)
            wy += line_h_small
        y += dw_h

    y += section_gap

    # Block 2: Final Verdict Badge
    badge_bg, badge_fg = _VERDICT_COLORS.get(
        payload.final_verdict, ((30, 41, 59), (248, 250, 252))
    )
    draw.rounded_rectangle(
        [(MARGIN_X, y), (CARD_WIDTH - MARGIN_X, y + badge_h)],
        radius=12,
        fill=badge_bg,
        outline=badge_fg,
        width=2,
    )
    by = y + 20
    for line in badge_wrapped:
        draw.text((MARGIN_X + CARD_PAD_X, by), line, fill=badge_fg, font=badge_font)
        by += badge_lh
    y += badge_h + section_gap

    # Blocks 3..6
    def draw_panel(header: str, lines_out: list[str], height: int, *, fill_col=PANEL_BG) -> None:
        nonlocal y
        draw.rounded_rectangle(
            [(MARGIN_X, y), (CARD_WIDTH - MARGIN_X, y + height)],
            radius=12,
            fill=fill_col,
            outline=BORDER_COLOR,
            width=1,
        )
        draw.text((MARGIN_X + CARD_PAD_X, y + 16), header, fill=(56, 189, 248), font=font_section)
        ly = y + 50
        for line in lines_out:
            draw.text((MARGIN_X + CARD_PAD_X, ly), line, fill=TEXT_PRIMARY, font=font_body)
            ly += line_h_body
        y += height + section_gap

    draw_panel(b3_header, b3_lines, b3_h)
    draw_panel(b4_header, b4_lines, b4_h, fill_col=PANEL_ALT)
    draw_panel(b5_header, b5_lines, b5_h)
    draw_panel(b6_header, b6_lines, b6_h, fill_col=PANEL_ALT)

    # Block 7: Footer Watermark
    draw.rounded_rectangle(
        [(MARGIN_X, y), (CARD_WIDTH - MARGIN_X, y + b7_h)],
        radius=10,
        fill=(11, 18, 32),
        outline=BORDER_COLOR,
        width=1,
    )
    wy = y + 14
    for line in b7_wrapped:
        draw.text((MARGIN_X + CARD_PAD_X, wy), line, fill=TEXT_MUTED, font=font_small)
        wy += line_h_small

    img.save(dest, format="PNG")
    return dest


def build_card_renderer(
    cards_dir: Path | str = "data/cards",
) -> Callable[[VerdictCardPayload, str | Path | None], tuple[str, str | None]]:
    """Return a card_renderer callable compatible with ArbitrationWorkflow."""
    default_dir = Path(cards_dir)

    def _render(
        payload: VerdictCardPayload,
        target_cards_dir: str | Path | None = None,
    ) -> tuple[str, str | None]:
        resolved_dir = Path(target_cards_dir) if target_cards_dir is not None else default_dir
        md_text = render_markdown_card(payload)
        png_path = render_png_card(payload, resolved_dir / f"{payload.run_id}.png")
        return md_text, str(png_path)

    return _render
