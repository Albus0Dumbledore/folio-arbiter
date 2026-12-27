import { useState } from "react";
import {
  AlertTriangle,
  Check,
  Copy,
  Download,
  FileWarning,
  MessageSquarePlus,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";
import { api } from "@/api/client";
import type {
  ArbitrationRunView,
  InvalidationCondition,
  JudgeVerdict,
} from "@/api/types";
import {
  cn,
  fmtDateTime,
  fmtNum,
  fmtPct,
  fmtUsd,
  shortHash,
  toNumber,
} from "@/lib/format";
import { ModeBadge, ValidityBadge, VerdictBadge } from "./Badge";

function synthesizeFallbackMarkdown(run: ArbitrationRunView): string {
  if (run.verdict_card_md) return run.verdict_card_md;

  const lines: string[] = [
    `# FolioArbiter Verdict Card`,
    `- **Run ID**: \`${run.run_id}\``,
    `- **Mode / Validity**: \`${run.mode}\` / \`${run.validity_status}\` | **Tag**: \`${run.arb_tag ?? "N/A"}\``,
    `- **Monthly Official Quota**: ${run.monthly_official_used ?? "?"}/${run.monthly_official_limit ?? 3}`,
    `- **Final Verdict**: **${run.final_verdict}**`,
    `- **Order**: ${run.action ?? "—"} ${run.ticker ?? "—"} (${run.horizon ?? "—"}) @ ${run.account_id ?? "—"}`,
    `- **Execution Boundaries**: ${run.limit_only === false ? "MARKET_ALLOWED" : "LIMIT_ONLY"} | Cap ${fmtPct(run.final_position_cap_pct)} | Max USD ${fmtUsd(run.final_max_order_usd)} | Max Shares ${fmtNum(run.final_max_shares)}`,
  ];
  if (run.prior_7d_self_audit_count > 0) {
    lines.push(
      `- **7d Self-Audit Transparency Notice**: ${run.prior_7d_self_audit_count} prior SELF_AUDIT run(s) within 7 days.`
    );
  }
  const risks = getFatalRisks(run);
  if (risks.length > 0) {
    lines.push("", "## Top Fatal Risks");
    risks.forEach((r, i) => lines.push(`${i + 1}. ${r}`));
  }
  const invs = getInvalidations(run);
  if (invs.length > 0) {
    lines.push("", "## Invalidation Conditions");
    invs.forEach((c) =>
      lines.push(`- **${c.metric}** (${c.threshold}): ${c.rationale}`)
    );
  }
  lines.push(
    "",
    `> Bundle SHA256: \`${shortHash(run.bundle_sha256 ?? run.evidence_sha256, 16)}\` | Run SHA256: \`${shortHash(run.run_sha256, 16)}\` | Decision support only — zero auto-trading.`
  );
  return lines.join("\n");
}

function getFatalRisks(run: ArbitrationRunView): string[] {
  if (run.top_3_fatal_risks && run.top_3_fatal_risks.length > 0) {
    return run.top_3_fatal_risks;
  }
  const combined: string[] = [];
  if (run.model_a_verdict?.top_3_fatal_risks) {
    combined.push(...run.model_a_verdict.top_3_fatal_risks);
  }
  if (run.model_b_verdict?.top_3_fatal_risks) {
    for (const r of run.model_b_verdict.top_3_fatal_risks) {
      if (!combined.includes(r)) combined.push(r);
    }
  }
  if (combined.length > 0) return combined.slice(0, 3);
  const gateReasons = run.gate_result?.reasons ?? run.gate_reasons ?? [];
  if (gateReasons.length > 0) return gateReasons;
  const vetoReasons = run.code_veto_result?.reasons ?? run.code_veto_reasons ?? [];
  if (vetoReasons.length > 0) return vetoReasons;
  return [];
}

function getInvalidations(run: ArbitrationRunView): InvalidationCondition[] {
  if (run.invalidation_conditions && run.invalidation_conditions.length > 0) {
    return run.invalidation_conditions;
  }
  const out: InvalidationCondition[] = [];
  for (const v of [run.model_a_verdict, run.model_b_verdict]) {
    if (v?.invalidation_conditions) {
      for (const c of v.invalidation_conditions) {
        if (out.length < 3) out.push(c);
      }
    }
  }
  return out;
}

function JudgeCell({
  label,
  modelId,
  verdict,
  error,
}: {
  label: string;
  modelId?: string | null;
  verdict?: JudgeVerdict | null;
  error?: string | null;
}) {
  return (
    <div className="arb-panel flex flex-col gap-2.5 p-4">
      <div className="flex items-center justify-between gap-2">
        <div>
          <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            {label}
          </div>
          <div className="font-mono text-xs text-slate-200">
            {modelId ?? "N/A"}
          </div>
        </div>
        {verdict ? (
          <span
            className={cn(
              "rounded-md border px-2 py-0.5 font-mono text-xs font-bold",
              verdict.verdict === "APPROVE"
                ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                : verdict.verdict === "APPROVE_REDUCED"
                  ? "border-teal-500/40 bg-teal-500/15 text-teal-300"
                  : "border-rose-500/40 bg-rose-500/15 text-rose-300"
            )}
          >
            {verdict.verdict}
          </span>
        ) : (
          <span className="rounded-md border border-slate-700 bg-slate-800 px-2 py-0.5 font-mono text-xs text-slate-400">
            {error ? "FAILED" : "SKIPPED"}
          </span>
        )}
      </div>

      {verdict ? (
        <>
          <div className="grid grid-cols-3 gap-2 border-y border-slate-800 py-2 text-xs">
            <div>
              <div className="text-slate-500">Confidence</div>
              <div className="arb-num font-mono font-semibold text-slate-100">
                {(verdict.confidence * 100).toFixed(0)}%
              </div>
            </div>
            <div>
              <div className="text-slate-500">Rec. Cap</div>
              <div className="arb-num font-mono font-semibold text-slate-100">
                {fmtPct(verdict.recommended_position_cap_pct)}
              </div>
            </div>
            <div>
              <div className="text-slate-500">Risk Veto</div>
              <div
                className={cn(
                  "font-mono font-semibold",
                  verdict.risk_veto ? "text-rose-400" : "text-emerald-400"
                )}
              >
                {verdict.risk_veto ? "TRIGGERED" : "CLEAR"}
              </div>
            </div>
          </div>

          {verdict.risk_veto && verdict.risk_veto_reason && (
            <div className="rounded border border-rose-500/30 bg-rose-950/30 px-2.5 py-1.5 text-xs text-rose-200">
              <span className="font-semibold">Veto Reason:</span>{" "}
              {verdict.risk_veto_reason}
            </div>
          )}

          <p className="text-xs leading-relaxed text-slate-300">
            {verdict.core_thesis}
          </p>

          <div className="flex flex-wrap gap-1 pt-1">
            {verdict.cited_evidence_ids.map((id) => (
              <span
                key={id}
                className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300"
              >
                [{id}]
              </span>
            ))}
          </div>
        </>
      ) : error ? (
        <div className="rounded border border-rose-500/30 bg-rose-950/30 px-2.5 py-2 font-mono text-xs text-rose-300">
          {error}
        </div>
      ) : (
        <div className="text-xs text-slate-500">
          No LLM call executed on this side.
        </div>
      )}
    </div>
  );
}

export function VerdictDetailCard({
  run,
  onOpenNotes,
}: {
  run: ArbitrationRunView;
  onOpenNotes?: (run: ArbitrationRunView) => void;
}) {
  const [copied, setCopied] = useState(false);

  const gateReasons = run.gate_result?.reasons ?? run.gate_reasons ?? [];
  const vetoReasons =
    run.code_veto_result?.reasons ?? run.code_veto_reasons ?? [];
  const limitOnly =
    run.limit_only ?? run.code_veto_result?.limit_only ?? true;
  const estCommission =
    run.estimated_commission_usd ??
    run.code_veto_result?.estimated_commission_usd ??
    null;

  const isBuySide = run.action === "BUY" || run.action === "ADD";
  const halfDiscountApplied =
    run.half_position_discount_applied ??
    (run.mode === "ARBITRATION" && isBuySide);

  const fatalRisks = getFatalRisks(run);
  const invalidations = getInvalidations(run);
  const isShortCircuited =
    run.final_verdict === "HARD_REJECT" || run.final_verdict === "CODE_VETO";

  const handleCopyMarkdown = async () => {
    const md = synthesizeFallbackMarkdown(run);
    await navigator.clipboard.writeText(md);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  return (
    <article className="arb-card overflow-hidden">
      {/* Block 1: Top Status Banner */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#1E293B] bg-[#0F172A] px-5 py-3.5">
        <div className="flex flex-wrap items-center gap-2">
          <ModeBadge mode={run.mode} />
          <ValidityBadge status={run.validity_status} />
          {run.arb_tag && (
            <span className="rounded-md border border-emerald-500/30 bg-emerald-950/50 px-2 py-0.5 font-mono text-xs font-bold text-emerald-300">
              {run.arb_tag}
            </span>
          )}
          <span className="font-mono text-xs text-slate-400">
            Quota: {run.monthly_official_used ?? "—"}/
            {run.monthly_official_limit ?? 3}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={handleCopyMarkdown}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800/80 px-2.5 py-1.5 text-xs font-medium text-slate-200 transition-colors hover:border-slate-500 hover:bg-slate-800"
          >
            {copied ? (
              <>
                <Check className="h-3.5 w-3.5 text-emerald-400" />
                Copied MD
              </>
            ) : (
              <>
                <Copy className="h-3.5 w-3.5" />
                Copy Markdown
              </>
            )}
          </button>

          <a
            href={api.getCardPngUrl(run.run_id)}
            download={`verdict-${run.run_id}.png`}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800/80 px-2.5 py-1.5 text-xs font-medium text-slate-200 transition-colors hover:border-slate-500 hover:bg-slate-800"
          >
            <Download className="h-3.5 w-3.5" />
            Download PNG
          </a>

          {onOpenNotes && (
            <button
              type="button"
              onClick={() => onOpenNotes(run)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-500/40 bg-indigo-500/15 px-2.5 py-1.5 text-xs font-medium text-indigo-200 transition-colors hover:bg-indigo-500/25"
            >
              <MessageSquarePlus className="h-3.5 w-3.5" />
              Post-Verdict Notes
              {run.post_verdict_notes && run.post_verdict_notes.length > 0 && (
                <span className="rounded-full bg-indigo-500/30 px-1.5 text-[10px]">
                  {run.post_verdict_notes.length}
                </span>
              )}
            </button>
          )}
        </div>
      </div>

      {/* 7-day SELF_AUDIT transparency banner */}
      {run.prior_7d_self_audit_count > 0 && (
        <div className="flex items-start gap-2.5 border-b border-amber-500/30 bg-amber-500/10 px-5 py-2.5 text-xs text-amber-200">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
          <div>
            <span className="font-semibold">
              7-Day SELF_AUDIT Transparency Disclosure:
            </span>{" "}
            {run.prior_7d_self_audit_count} prior SELF_AUDIT run(s) recorded
            for this ticker within the last 7 days
            {run.prior_7d_self_audit_last_utc
              ? ` (latest: ${fmtDateTime(run.prior_7d_self_audit_last_utc)})`
              : ""}
            .
          </div>
        </div>
      )}

      {/* Superseded / Reroll notice */}
      {run.validity_status === "INVALID_REROLL" && (
        <div className="flex items-start gap-2.5 border-b border-amber-500/30 bg-amber-950/30 px-5 py-2.5 text-xs text-amber-200">
          <FileWarning className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
          <div>
            <span className="font-semibold">7-Day Anti-Reroll Lock Active:</span>{" "}
            This run is marked <code className="font-mono">INVALID_REROLL</code>{" "}
            and did not consume monthly quota. Superseded by official run{" "}
            <code className="font-mono text-amber-100">
              {run.superseded_by_run_id ?? "existing"}
            </code>
            .
          </div>
        </div>
      )}

      <div className="space-y-5 p-5">
        {/* Block 2: Final Verdict Header */}
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2.5">
              <span className="font-mono text-xl font-bold tracking-tight text-white">
                {run.ticker ?? "—"}
              </span>
              <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-xs font-semibold text-slate-200">
                {run.action ?? "—"}
              </span>
              <span className="rounded bg-slate-800/70 px-2 py-0.5 font-mono text-xs text-slate-400">
                {run.horizon ?? "—"}
              </span>
              <span className="text-xs text-slate-400">
                Account:{" "}
                <span className="font-mono text-slate-200">
                  {run.account_id ?? "—"}
                </span>
              </span>
            </div>
            {run.decision_summary && (
              <p className="text-sm text-slate-300">{run.decision_summary}</p>
            )}
          </div>

          <div className="flex flex-col items-end gap-1">
            <VerdictBadge verdict={run.final_verdict} size="lg" />
            <span className="font-mono text-[11px] text-slate-500">
              {fmtDateTime(run.created_at_utc)}
            </span>
          </div>
        </div>

        {/* Block 3: Execution Hard Boundaries */}
        <div className="arb-panel p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-300">
              <ShieldCheck className="h-4 w-4 text-emerald-400" />
              Execution Hard Boundaries
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {limitOnly && (
                <span className="rounded border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 font-mono text-[11px] font-bold text-amber-300">
                  LIMIT_ONLY
                </span>
              )}
              {halfDiscountApplied && (
                <span className="rounded border border-sky-500/40 bg-sky-500/15 px-2 py-0.5 font-mono text-[11px] font-semibold text-sky-300">
                  50% Half-Position Discount Applied
                </span>
              )}
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div>
              <div className="text-[11px] text-slate-400">Max Position Cap</div>
              <div className="arb-num font-mono text-base font-bold text-white">
                {fmtPct(run.final_position_cap_pct)}
              </div>
            </div>
            <div>
              <div className="text-[11px] text-slate-400">Max Order USD</div>
              <div className="arb-num font-mono text-base font-bold text-white">
                {fmtUsd(run.final_max_order_usd)}
              </div>
            </div>
            <div>
              <div className="text-[11px] text-slate-400">Max Shares</div>
              <div className="arb-num font-mono text-base font-bold text-white">
                {fmtNum(run.final_max_shares, 6)}
              </div>
            </div>
            <div>
              <div className="text-[11px] text-slate-400">Est. Commission</div>
              <div className="arb-num font-mono text-base font-semibold text-slate-200">
                {estCommission !== null ? fmtUsd(estCommission) : "—"}
              </div>
            </div>
          </div>
        </div>

        {/* Deterministic Gate / Code Veto Banner if triggered */}
        {(gateReasons.length > 0 || vetoReasons.length > 0) && (
          <div className="rounded-lg border border-rose-500/40 bg-rose-950/25 p-3.5 text-xs text-rose-200">
            <div className="mb-1.5 flex items-center gap-1.5 font-semibold text-rose-300">
              <ShieldAlert className="h-4 w-4" />
              {gateReasons.length > 0
                ? "Deterministic Gate Rejections"
                : "Layer-1 Account Constraint Veto"}
            </div>
            <ul className="list-disc space-y-0.5 pl-5 font-mono">
              {[...gateReasons, ...vetoReasons].map((reason, idx) => (
                <li key={idx}>{reason}</li>
              ))}
            </ul>
          </div>
        )}

        {/* Block 4: Dual-Model Panel Comparison */}
        <div>
          <div className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
            Heterogeneous Dual-Model Blind Judges
          </div>
          {isShortCircuited && !run.model_a_verdict && !run.model_b_verdict ? (
            <div className="arb-panel px-4 py-3 font-mono text-xs text-slate-400">
              SHORT-CIRCUITED (0 LLM calls) — Blocked prior to debate/consensus
              by{" "}
              <span className="font-semibold text-rose-300">
                {run.final_verdict}
              </span>
              .
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <JudgeCell
                label="Model A"
                modelId={run.model_a_id}
                verdict={run.model_a_verdict}
                error={run.model_a_error}
              />
              <JudgeCell
                label="Model B"
                modelId={run.model_b_id}
                verdict={run.model_b_verdict}
                error={run.model_b_error}
              />
            </div>
          )}
        </div>

        {/* Block 5 & 6: Fatal Risks & Invalidation Conditions */}
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <div className="arb-panel p-4">
            <div className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
              Top 3 Fatal Risks
            </div>
            {fatalRisks.length > 0 ? (
              <ol className="list-decimal space-y-1.5 pl-4 text-xs leading-relaxed text-slate-200">
                {fatalRisks.map((risk, idx) => (
                  <li key={idx}>{risk}</li>
                ))}
              </ol>
            ) : (
              <p className="text-xs text-slate-500">
                No fatal risk items recorded.
              </p>
            )}
          </div>

          <div className="arb-panel p-4">
            <div className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
              Quantifiable Invalidation Conditions
            </div>
            {invalidations.length > 0 ? (
              <div className="space-y-2">
                {invalidations.map((cond, idx) => (
                  <div
                    key={idx}
                    className="rounded border border-slate-800 bg-slate-900/70 px-3 py-2 text-xs"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono font-semibold text-amber-300">
                        {cond.metric}
                      </span>
                      <span className="font-mono text-slate-100">
                        {cond.threshold}
                      </span>
                    </div>
                    <p className="mt-1 text-slate-400">{cond.rationale}</p>
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-xs text-slate-500">
                {isShortCircuited
                  ? `N/A — Short-circuited by ${run.final_verdict}.`
                  : run.final_verdict === "INCOMPLETE_ERROR"
                    ? "N/A — Incomplete Run (Quota Rolled Back; Safe to Retry)."
                    : "No invalidation conditions recorded."}
              </p>
            )}
          </div>
        </div>

        {/* Block 7: Tamper-Evident Footer */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[#1E293B] pt-3 font-mono text-[11px] text-slate-500">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
            <span>run_id: {run.run_id}</span>
            <span>
              bundle_sha256:{" "}
              {shortHash(run.bundle_sha256 ?? run.evidence_sha256)}
            </span>
            <span>run_sha256: {shortHash(run.run_sha256)}</span>
            {toNumber(run.total_cost_usd) !== null && (
              <span>cost: {fmtUsd(run.total_cost_usd, 4)}</span>
            )}
          </div>
          <div className="text-slate-400">
            Decision support only — zero auto-trading
          </div>
        </div>
      </div>
    </article>
  );
}
