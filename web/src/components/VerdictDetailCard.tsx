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
import {
  ACTION_LABELS,
  HORIZON_LABELS,
  ModeBadge,
  ValidityBadge,
  VerdictBadge,
} from "./Badge";

const JUDGE_VERDICT_LABELS: Record<JudgeVerdict["verdict"], string> = {
  APPROVE: "同意执行",
  APPROVE_REDUCED: "保守降仓同意",
  REJECT: "否决/维持不动",
};

const METRIC_LABELS: Record<InvalidationCondition["metric"], string> = {
  PRICE_BELOW: "跌破价位",
  PRICE_ABOVE: "突破价位",
  DRAWDOWN_PCT: "最大回撤",
  FUNDAMENTAL_EVENT: "基本面事件",
  TIME_STOP_DAYS: "时间止损",
};

function synthesizeFallbackMarkdown(run: ArbitrationRunView): string {
  if (run.verdict_card_md) return run.verdict_card_md;

  const lines: string[] = [
    `# FolioArbiter 交易仲裁裁决卡`,
    `- **Run ID**: \`${run.run_id}\``,
    `- **模式 / 效力**: \`${run.mode}\` / \`${run.validity_status}\` | **标签**: \`${run.arb_tag ?? "无"}\``,
    `- **本月正式配额**: ${run.monthly_official_used ?? "?"}/${run.monthly_official_limit ?? 3}`,
    `- **最终裁决**: **${run.final_verdict}**`,
    `- **拟定操作**: ${run.action ?? "—"} ${run.ticker ?? "—"} (${run.horizon ?? "—"}) @ ${run.account_id ?? "—"}`,
    `- **执行硬边界**: ${run.limit_only === false ? "允许市价/限价" : "仅限限价单 (LIMIT_ONLY)"} | 仓位上限 ${fmtPct(run.final_position_cap_pct)} | 最大下单额 ${fmtUsd(run.final_max_order_usd)} | 最大股数 ${fmtNum(run.final_max_shares)}`,
  ];
  if (run.prior_7d_self_audit_count > 0) {
    lines.push(
      `- **近 7 日预检透明度提示**: 近 7 日曾对本标的执行过 ${run.prior_7d_self_audit_count} 次 SELF_AUDIT。`
    );
  }
  const risks = getFatalRisks(run);
  if (risks.length > 0) {
    lines.push("", "## 三大致命风险");
    risks.forEach((r, i) => lines.push(`${i + 1}. ${r}`));
  }
  const invs = getInvalidations(run);
  if (invs.length > 0) {
    lines.push("", "## 客观失效退出条件");
    invs.forEach((c) =>
      lines.push(`- **${c.metric}** (${c.threshold}): ${c.rationale}`)
    );
  }
  lines.push(
    "",
    `> 证据哈希: \`${shortHash(run.bundle_sha256 ?? run.evidence_sha256, 16)}\` | 链哈希: \`${shortHash(run.run_sha256, 16)}\` | 仅作决策辅助，严禁自动下单。`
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
          <div className="text-[11px] font-semibold text-slate-400 dark:text-slate-500">
            {label}
          </div>
          <div className="font-mono text-xs font-medium text-[#0F172A] dark:text-slate-200">
            {modelId ?? "未配置"}
          </div>
        </div>
        {verdict ? (
          <span
            className={cn(
              "rounded-md border px-2 py-0.5 text-xs font-bold",
              verdict.verdict === "APPROVE"
                ? "border-emerald-200 bg-[#E6F4EA] text-[#059669] dark:border-emerald-500/40 dark:bg-emerald-500/15 dark:text-emerald-300"
                : verdict.verdict === "APPROVE_REDUCED"
                  ? "border-teal-200 bg-teal-50 text-teal-700 dark:border-teal-500/40 dark:bg-teal-500/15 dark:text-teal-300"
                  : "border-rose-200 bg-[#FCE8E6] text-[#E11D48] dark:border-rose-500/40 dark:bg-rose-500/15 dark:text-rose-300"
            )}
            title={verdict.verdict}
          >
            {JUDGE_VERDICT_LABELS[verdict.verdict] ?? verdict.verdict}
          </span>
        ) : (
          <span className="rounded-md border border-slate-200 bg-slate-100 px-2 py-0.5 text-xs text-slate-500 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-400">
            {error ? "调用失败" : "已跳过"}
          </span>
        )}
      </div>

      {verdict ? (
        <>
          <div className="grid grid-cols-3 gap-2 border-y border-[#E2E8F0] py-2 text-xs dark:border-slate-800">
            <div>
              <div className="text-slate-500">置信度</div>
              <div className="fl-num font-mono font-semibold text-[#0F172A] dark:text-slate-100">
                {(verdict.confidence * 100).toFixed(0)}%
              </div>
            </div>
            <div>
              <div className="text-slate-500">建议上限</div>
              <div className="fl-num font-mono font-semibold text-[#0F172A] dark:text-slate-100">
                {fmtPct(verdict.recommended_position_cap_pct)}
              </div>
            </div>
            <div>
              <div className="text-slate-500">风控否决</div>
              <div
                className={cn(
                  "font-semibold",
                  verdict.risk_veto
                    ? "text-[#E11D48] dark:text-rose-400"
                    : "text-[#059669] dark:text-emerald-400"
                )}
              >
                {verdict.risk_veto ? "已触发 VETO" : "通过"}
              </div>
            </div>
          </div>

          {verdict.risk_veto && verdict.risk_veto_reason && (
            <div className="rounded-lg border border-rose-200 bg-[#FCE8E6] px-2.5 py-1.5 text-xs text-[#BE123C] dark:border-rose-500/30 dark:bg-rose-950/30 dark:text-rose-200">
              <span className="font-semibold">否决理由：</span>
              {verdict.risk_veto_reason}
            </div>
          )}

          <p className="text-xs leading-relaxed text-slate-700 dark:text-slate-300">
            {verdict.core_thesis}
          </p>

          <div className="flex flex-wrap gap-1 pt-1">
            {verdict.cited_evidence_ids.map((id) => (
              <span
                key={id}
                className="rounded border border-[#E2E8F0] bg-white px-1.5 py-0.5 font-mono text-[10px] text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300"
              >
                [{id}]
              </span>
            ))}
          </div>
        </>
      ) : error ? (
        <div className="rounded-lg border border-rose-200 bg-[#FCE8E6] px-2.5 py-2 font-mono text-xs text-[#E11D48] dark:border-rose-500/30 dark:bg-rose-950/30 dark:text-rose-300">
          {error}
        </div>
      ) : (
        <div className="text-xs text-slate-500">本侧模型未触发调用。</div>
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
    <article className="fl-card overflow-hidden">
      {/* Block 1: Top Status Banner */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#E2E8F0] bg-[#F8FAFC] px-5 py-3.5 dark:border-[#1E293B] dark:bg-[#0F172A]">
        <div className="flex flex-wrap items-center gap-2">
          <ModeBadge mode={run.mode} />
          <ValidityBadge status={run.validity_status} />
          {run.arb_tag && (
            <span className="rounded-md border border-emerald-200 bg-[#E6F4EA] px-2 py-0.5 font-mono text-xs font-bold text-[#059669] dark:border-emerald-500/30 dark:bg-emerald-950/50 dark:text-emerald-300">
              {run.arb_tag}
            </span>
          )}
          <span className="fl-num text-xs text-slate-500 dark:text-slate-400">
            当月正式配额：{run.monthly_official_used ?? "—"}/
            {run.monthly_official_limit ?? 3}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={handleCopyMarkdown}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800/80 dark:text-slate-200 dark:hover:bg-slate-800"
          >
            {copied ? (
              <>
                <Check className="h-3.5 w-3.5 text-[#059669]" />
                已复制 Markdown
              </>
            ) : (
              <>
                <Copy className="h-3.5 w-3.5" />
                复制 Markdown
              </>
            )}
          </button>

          <a
            href={api.getCardPngUrl(run.run_id)}
            download={`verdict-${run.run_id}.png`}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800/80 dark:text-slate-200 dark:hover:bg-slate-800"
          >
            <Download className="h-3.5 w-3.5" />
            下载水印 PNG
          </a>

          {onOpenNotes && (
            <button
              type="button"
              onClick={() => onOpenNotes(run)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-200 bg-[#E6F4EA] px-2.5 py-1.5 text-xs font-semibold text-[#059669] transition-colors hover:bg-emerald-100 dark:border-emerald-500/40 dark:bg-emerald-500/15 dark:text-emerald-300 dark:hover:bg-emerald-500/25"
            >
              <MessageSquarePlus className="h-3.5 w-3.5" />
              事后备注
              {run.post_verdict_notes && run.post_verdict_notes.length > 0 && (
                <span className="rounded-full bg-[#059669]/15 px-1.5 text-[10px]">
                  {run.post_verdict_notes.length}
                </span>
              )}
            </button>
          )}
        </div>
      </div>

      {/* 7-day SELF_AUDIT transparency banner */}
      {run.prior_7d_self_audit_count > 0 && (
        <div className="flex items-start gap-2.5 border-b border-amber-200 bg-[#FEF3C7] px-5 py-2.5 text-xs text-[#92400E] dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-200">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[#D97706] dark:text-amber-400" />
          <div>
            <span className="font-semibold">近 7 日个人体检透明度披露：</span>
            过去 7 天内曾对该标的执行过{" "}
            <strong>{run.prior_7d_self_audit_count}</strong> 次个人体检（
            <code className="font-mono">SELF_AUDIT</code>）
            {run.prior_7d_self_audit_last_utc
              ? `（最近一次：${fmtDateTime(run.prior_7d_self_audit_last_utc)}）`
              : ""}
            。
          </div>
        </div>
      )}

      {/* Superseded / Reroll notice */}
      {run.validity_status === "INVALID_REROLL" && (
        <div className="flex items-start gap-2.5 border-b border-amber-200 bg-[#FEF3C7]/70 px-5 py-2.5 text-xs text-[#92400E] dark:border-amber-500/30 dark:bg-amber-950/30 dark:text-amber-200">
          <FileWarning className="mt-0.5 h-4 w-4 shrink-0 text-[#D97706] dark:text-amber-400" />
          <div>
            <span className="font-semibold">7 日防重刷锁已触发：</span>
            本次运行被强制标记为 <code className="font-mono">INVALID_REROLL</code>{" "}
            且不重复扣除月度配额；正式裁决仍以首次记录{" "}
            <code className="font-mono font-semibold">
              {run.superseded_by_run_id ?? "既有记录"}
            </code>{" "}
            为准。
          </div>
        </div>
      )}

      <div className="space-y-5 p-5">
        {/* Block 2: Final Verdict Header */}
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono text-xl font-bold tracking-tight text-[#0F172A] dark:text-white">
                {run.ticker ?? "—"}
              </span>
              <span className="rounded-md bg-slate-100 px-2 py-0.5 text-xs font-semibold text-slate-700 dark:bg-slate-800 dark:text-slate-200">
                {run.action ? ACTION_LABELS[run.action] ?? run.action : "—"}
              </span>
              <span className="rounded-md bg-slate-100/80 px-2 py-0.5 text-xs text-slate-500 dark:bg-slate-800/70 dark:text-slate-400">
                {run.horizon ? HORIZON_LABELS[run.horizon] ?? run.horizon : "—"}
              </span>
              <span className="text-xs text-slate-500 dark:text-slate-400">
                账户：
                <span className="font-mono font-medium text-[#0F172A] dark:text-slate-200">
                  {run.account_id ?? "—"}
                </span>
              </span>
            </div>
            {run.decision_summary && (
              <p className="text-sm text-slate-600 dark:text-slate-300">
                {run.decision_summary}
              </p>
            )}
          </div>

          <div className="flex flex-col items-end gap-1">
            <VerdictBadge verdict={run.final_verdict} size="lg" />
            <span className="font-mono text-[11px] text-slate-400 dark:text-slate-500">
              {fmtDateTime(run.created_at_utc)}
            </span>
          </div>
        </div>

        {/* Block 3: Execution Hard Boundaries */}
        <div className="arb-panel p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-xs font-semibold text-[#0F172A] dark:text-slate-200">
              <ShieldCheck className="h-4 w-4 text-[#059669]" />
              执行硬边界（约束感知）
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {limitOnly && (
                <span className="rounded-md border border-amber-200 bg-[#FEF3C7] px-2 py-0.5 text-[11px] font-bold text-[#B45309] dark:border-amber-500/40 dark:bg-amber-500/15 dark:text-amber-300">
                  仅限限价单 (LIMIT_ONLY)
                </span>
              )}
              {halfDiscountApplied && (
                <span className="rounded-md border border-sky-200 bg-sky-50 px-2 py-0.5 text-[11px] font-semibold text-sky-700 dark:border-sky-500/40 dark:bg-sky-500/15 dark:text-sky-300">
                  已应用 50% 半仓折价
                </span>
              )}
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div>
              <div className="text-[11px] text-slate-500 dark:text-slate-400">
                生效仓位上限
              </div>
              <div className="fl-num font-mono text-base font-bold text-[#0F172A] dark:text-white">
                {fmtPct(run.final_position_cap_pct)}
              </div>
            </div>
            <div>
              <div className="text-[11px] text-slate-500 dark:text-slate-400">
                最大可下单金额
              </div>
              <div className="fl-num font-mono text-base font-bold text-[#0F172A] dark:text-white">
                {fmtUsd(run.final_max_order_usd)}
              </div>
            </div>
            <div>
              <div className="text-[11px] text-slate-500 dark:text-slate-400">
                最大合规股数
              </div>
              <div className="fl-num font-mono text-base font-bold text-[#0F172A] dark:text-white">
                {fmtNum(run.final_max_shares, 6)}
              </div>
            </div>
            <div>
              <div className="text-[11px] text-slate-500 dark:text-slate-400">
                预估佣金
              </div>
              <div className="fl-num font-mono text-base font-semibold text-slate-700 dark:text-slate-200">
                {estCommission !== null ? fmtUsd(estCommission) : "—"}
              </div>
            </div>
          </div>
        </div>

        {/* Deterministic Gate / Code Veto Banner if triggered */}
        {(gateReasons.length > 0 || vetoReasons.length > 0) && (
          <div className="rounded-lg border border-rose-200 bg-[#FCE8E6] p-3.5 text-xs text-[#BE123C] dark:border-rose-500/40 dark:bg-rose-950/25 dark:text-rose-200">
            <div className="mb-1.5 flex items-center gap-1.5 font-semibold text-[#E11D48] dark:text-rose-300">
              <ShieldAlert className="h-4 w-4" />
              {gateReasons.length > 0
                ? "前置确定性硬门禁拦截原因（0 LLM 调用）"
                : "一层账户/券商硬约束否决原因（0 LLM 调用）"}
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
          <div className="mb-2 text-xs font-semibold text-slate-500 dark:text-slate-400">
            异构双模型独立盲裁对比
          </div>
          {isShortCircuited && !run.model_a_verdict && !run.model_b_verdict ? (
            <div className="arb-panel px-4 py-3 text-xs text-slate-500 dark:text-slate-400">
              已在调用大模型前短路拦截（0 Token 消耗）— 触发节点：
              <span className="ml-1 font-mono font-semibold text-[#E11D48] dark:text-rose-300">
                {run.final_verdict}
              </span>
              。
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <JudgeCell
                label="评委模型 A"
                modelId={run.model_a_id}
                verdict={run.model_a_verdict}
                error={run.model_a_error}
              />
              <JudgeCell
                label="评委模型 B"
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
            <div className="mb-2 text-xs font-semibold text-[#0F172A] dark:text-slate-300">
              三大致命风险（Top 3 Fatal Risks）
            </div>
            {fatalRisks.length > 0 ? (
              <ol className="list-decimal space-y-1.5 pl-4 text-xs leading-relaxed text-slate-700 dark:text-slate-200">
                {fatalRisks.map((risk, idx) => (
                  <li key={idx}>{risk}</li>
                ))}
              </ol>
            ) : (
              <p className="text-xs text-slate-500">暂无致命风险条目。</p>
            )}
          </div>

          <div className="arb-panel p-4">
            <div className="mb-2 text-xs font-semibold text-[#0F172A] dark:text-slate-300">
              客观可量化失效退出条件
            </div>
            {invalidations.length > 0 ? (
              <div className="space-y-2">
                {invalidations.map((cond, idx) => (
                  <div
                    key={idx}
                    className="rounded-lg border border-[#E2E8F0] bg-white px-3 py-2 text-xs dark:border-slate-800 dark:bg-slate-900/70"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold text-[#D97706] dark:text-amber-300">
                        {METRIC_LABELS[cond.metric] ?? cond.metric}
                      </span>
                      <span className="font-mono font-semibold text-[#0F172A] dark:text-slate-100">
                        {cond.threshold}
                      </span>
                    </div>
                    <p className="mt-1 text-slate-600 dark:text-slate-400">
                      {cond.rationale}
                    </p>
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-xs text-slate-500">
                {isShortCircuited
                  ? `不适用 — 已由 ${run.final_verdict} 提前拦截。`
                  : run.final_verdict === "INCOMPLETE_ERROR"
                    ? "不适用 — 本次运行未完成（已自动回滚月度配额，可安全重试）。"
                    : "暂无失效退出条件记录。"}
              </p>
            )}
          </div>
        </div>

        {/* Block 7: Tamper-Evident Footer */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[#E2E8F0] pt-3 font-mono text-[11px] text-slate-400 dark:border-[#1E293B] dark:text-slate-500">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
            <span>run_id: {run.run_id}</span>
            <span>
              证据哈希：{shortHash(run.bundle_sha256 ?? run.evidence_sha256)}
            </span>
            <span>链哈希：{shortHash(run.run_sha256)}</span>
            {toNumber(run.total_cost_usd) !== null && (
              <span>模型成本：{fmtUsd(run.total_cost_usd, 4)}</span>
            )}
          </div>
          <div className="font-sans text-slate-500 dark:text-slate-400">
            仅作决策辅助，严禁自动下单
          </div>
        </div>
      </div>
    </article>
  );
}
