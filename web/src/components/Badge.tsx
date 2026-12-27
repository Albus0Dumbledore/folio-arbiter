import type {
  ArbitrationMode,
  FinalVerdictType,
  ValidityStatusType,
} from "@/api/types";
import { cn } from "@/lib/format";

const VALIDITY_STYLES: Record<ValidityStatusType, string> = {
  OFFICIAL:
    "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
  SELF_AUDIT:
    "border-sky-500/40 bg-sky-500/15 text-sky-300",
  INVALID_REROLL:
    "border-amber-500/40 bg-amber-500/15 text-amber-300",
  INCOMPLETE_ERROR:
    "border-slate-500/40 bg-slate-500/15 text-slate-300",
  QUOTA_EXCEEDED:
    "border-rose-500/40 bg-rose-500/15 text-rose-300",
};

const VERDICT_STYLES: Record<FinalVerdictType, string> = {
  APPROVED:
    "border-emerald-500/50 bg-emerald-500/20 text-emerald-200",
  APPROVED_CONSERVATIVE:
    "border-teal-500/50 bg-teal-500/20 text-teal-200",
  NO_ACTION:
    "border-amber-500/50 bg-amber-500/20 text-amber-200",
  REJECTED:
    "border-rose-500/50 bg-rose-500/20 text-rose-200",
  RISK_VETO:
    "border-rose-500/60 bg-rose-600/25 text-rose-100",
  CODE_VETO:
    "border-orange-500/50 bg-orange-500/20 text-orange-200",
  HARD_REJECT:
    "border-rose-600/60 bg-rose-700/25 text-rose-100",
  INCOMPLETE_ERROR:
    "border-slate-500/50 bg-slate-600/20 text-slate-200",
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
        "inline-flex items-center rounded-md border px-2 py-0.5 font-mono text-[11px] font-semibold tracking-wide",
        VALIDITY_STYLES[status] ?? VALIDITY_STYLES.INCOMPLETE_ERROR,
        className
      )}
    >
      {status}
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
        "inline-flex items-center rounded-lg border font-mono font-bold tracking-wide",
        sizeCls,
        VERDICT_STYLES[verdict] ?? VERDICT_STYLES.INCOMPLETE_ERROR,
        className
      )}
    >
      {verdict}
    </span>
  );
}

export function ModeBadge({ mode }: { mode: ArbitrationMode }) {
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-md border px-2 py-0.5 font-mono text-[11px] font-semibold",
        mode === "ARBITRATION"
          ? "border-indigo-500/40 bg-indigo-500/15 text-indigo-300"
          : "border-slate-600 bg-slate-800 text-slate-300"
      )}
    >
      {mode}
    </span>
  );
}
