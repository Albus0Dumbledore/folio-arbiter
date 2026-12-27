import type {
  ArbitrationMode,
  FinalVerdictType,
  TradeAction,
  TradeHorizon,
  ValidityStatusType,
} from "@/api/types";
import { cn } from "@/lib/format";

export const VALIDITY_LABELS: Record<ValidityStatusType, string> = {
  OFFICIAL: "正式裁决",
  SELF_AUDIT: "个人体检",
  INVALID_REROLL: "无效重跑",
  INCOMPLETE_ERROR: "未完成(已回滚)",
  QUOTA_EXCEEDED: "配额已用尽",
};

export const VERDICT_LABELS: Record<FinalVerdictType, string> = {
  APPROVED: "批准执行",
  APPROVED_CONSERVATIVE: "保守折中批准",
  NO_ACTION: "分歧/维持不动",
  REJECTED: "双模型否决",
  RISK_VETO: "风控一票否决",
  CODE_VETO: "账户硬风控否决",
  HARD_REJECT: "前置门禁拦截",
  INCOMPLETE_ERROR: "运行未完成",
};

export const MODE_LABELS: Record<ArbitrationMode, string> = {
  ARBITRATION: "正式仲裁",
  SELF_AUDIT: "个人体检",
};

export const ACTION_LABELS: Record<TradeAction, string> = {
  BUY: "建仓买入",
  ADD: "加仓买入",
  TRIM: "部分减仓",
  SELL: "清仓卖出",
  SHORT: "做空(禁止)",
};

export const HORIZON_LABELS: Record<TradeHorizon, string> = {
  CORE: "长期核心 (CORE)",
  SWING: "短期波段 (SWING)",
};

const VALIDITY_STYLES: Record<ValidityStatusType, string> = {
  OFFICIAL:
    "border-emerald-200 bg-[#E6F4EA] text-[#059669] dark:border-emerald-500/40 dark:bg-emerald-500/15 dark:text-emerald-300",
  SELF_AUDIT:
    "border-sky-200 bg-sky-50 text-sky-700 dark:border-sky-500/40 dark:bg-sky-500/15 dark:text-sky-300",
  INVALID_REROLL:
    "border-amber-200 bg-[#FEF3C7] text-[#B45309] dark:border-amber-500/40 dark:bg-amber-500/15 dark:text-amber-300",
  INCOMPLETE_ERROR:
    "border-slate-200 bg-slate-100 text-slate-600 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-300",
  QUOTA_EXCEEDED:
    "border-rose-200 bg-[#FCE8E6] text-[#E11D48] dark:border-rose-500/40 dark:bg-rose-500/15 dark:text-rose-300",
};

const VERDICT_STYLES: Record<FinalVerdictType, string> = {
  APPROVED:
    "border-emerald-300 bg-[#E6F4EA] text-[#059669] dark:border-emerald-500/50 dark:bg-emerald-500/20 dark:text-emerald-200",
  APPROVED_CONSERVATIVE:
    "border-teal-300 bg-teal-50 text-teal-700 dark:border-teal-500/50 dark:bg-teal-500/20 dark:text-teal-200",
  NO_ACTION:
    "border-amber-300 bg-[#FEF3C7] text-[#B45309] dark:border-amber-500/50 dark:bg-amber-500/20 dark:text-amber-200",
  REJECTED:
    "border-rose-300 bg-[#FCE8E6] text-[#E11D48] dark:border-rose-500/50 dark:bg-rose-500/20 dark:text-rose-200",
  RISK_VETO:
    "border-rose-400 bg-[#FCE8E6] text-[#BE123C] dark:border-rose-500/60 dark:bg-rose-600/25 dark:text-rose-100",
  CODE_VETO:
    "border-orange-300 bg-orange-50 text-orange-700 dark:border-orange-500/50 dark:bg-orange-500/20 dark:text-orange-200",
  HARD_REJECT:
    "border-rose-400 bg-[#FCE8E6] text-[#BE123C] dark:border-rose-600/60 dark:bg-rose-700/25 dark:text-rose-100",
  INCOMPLETE_ERROR:
    "border-slate-300 bg-slate-100 text-slate-700 dark:border-slate-500/50 dark:bg-slate-600/20 dark:text-slate-200",
};

export function ValidityBadge({
  status,
  className,
}: {
  status: ValidityStatusType;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-semibold",
        VALIDITY_STYLES[status] ?? VALIDITY_STYLES.INCOMPLETE_ERROR,
        className
      )}
      title={status}
    >
      {VALIDITY_LABELS[status] ?? status}
    </span>
  );
}

export function VerdictBadge({
  verdict,
  size = "md",
  className,
}: {
  verdict: FinalVerdictType;
  size?: "sm" | "md" | "lg";
  className?: string;
}) {
  const sizeCls =
    size === "lg"
      ? "px-3.5 py-1.5 text-sm"
      : size === "sm"
        ? "px-2 py-0.5 text-[11px]"
        : "px-2.5 py-1 text-xs";

  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-lg border font-bold",
        sizeCls,
        VERDICT_STYLES[verdict] ?? VERDICT_STYLES.INCOMPLETE_ERROR,
        className
      )}
      title={verdict}
    >
      <span>{VERDICT_LABELS[verdict] ?? verdict}</span>
      {size === "lg" && (
        <span className="font-mono text-[11px] font-semibold opacity-75">
          {verdict}
        </span>
      )}
    </span>
  );
}

export function ModeBadge({ mode }: { mode: ArbitrationMode }) {
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-semibold",
        mode === "ARBITRATION"
          ? "border-emerald-200 bg-emerald-50 text-[#059669] dark:border-emerald-500/40 dark:bg-emerald-500/15 dark:text-emerald-300"
          : "border-slate-200 bg-slate-100 text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300"
      )}
      title={mode}
    >
      {MODE_LABELS[mode] ?? mode}
    </span>
  );
}
