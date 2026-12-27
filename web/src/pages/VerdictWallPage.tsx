import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, RefreshCw, Search } from "lucide-react";
import { api } from "@/api/client";
import type { ArbitrationRunView, ValidityStatusType } from "@/api/types";
import {
  ACTION_LABELS,
  ModeBadge,
  VALIDITY_LABELS,
  ValidityBadge,
  VerdictBadge,
} from "@/components/Badge";
import { PostVerdictNotesDrawer } from "@/components/PostVerdictNotesDrawer";
import { VerdictDetailCard } from "@/components/VerdictDetailCard";
import { cn, fmtDateTime, fmtPct, shortHash } from "@/lib/format";

const VALIDITY_FILTERS: Array<"ALL" | ValidityStatusType> = [
  "ALL",
  "OFFICIAL",
  "SELF_AUDIT",
  "INVALID_REROLL",
  "INCOMPLETE_ERROR",
  "QUOTA_EXCEEDED",
];

export function VerdictWallPage() {
  const [validityFilter, setValidityFilter] = useState<
    "ALL" | ValidityStatusType
  >("ALL");
  const [tickerFilter, setTickerFilter] = useState("");
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [notesTarget, setNotesTarget] = useState<ArbitrationRunView | null>(
    null
  );

  const runsQuery = useQuery({
    queryKey: ["arbitrations"],
    queryFn: () => api.listArbitrations({ limit: 100 }),
  });

  const filteredRuns = useMemo(() => {
    const items = runsQuery.data ?? [];
    const q = tickerFilter.trim().toUpperCase();
    return items.filter((r) => {
      if (validityFilter !== "ALL" && r.validity_status !== validityFilter) {
        return false;
      }
      if (q && !(r.ticker ?? "").toUpperCase().includes(q)) {
        return false;
      }
      return true;
    });
  }, [runsQuery.data, validityFilter, tickerFilter]);

  useEffect(() => {
    if (
      filteredRuns.length > 0 &&
      (!selectedRunId || !filteredRuns.some((r) => r.run_id === selectedRunId))
    ) {
      setSelectedRunId(filteredRuns[0].run_id);
    }
  }, [filteredRuns, selectedRunId]);

  const detailQuery = useQuery({
    queryKey: ["arbitration", selectedRunId],
    queryFn: () => api.getArbitration(selectedRunId!),
    enabled: Boolean(selectedRunId),
  });

  const selectedListSummary = filteredRuns.find(
    (r) => r.run_id === selectedRunId
  );
  const activeRun = detailQuery.data ?? selectedListSummary ?? null;

  return (
    <div className="space-y-4">
      {/* Filter Toolbar */}
      <div className="fl-card flex flex-wrap items-center justify-between gap-3 p-4">
        <div className="flex flex-wrap items-center gap-1.5">
          {VALIDITY_FILTERS.map((status) => (
            <button
              key={status}
              type="button"
              onClick={() => setValidityFilter(status)}
              className={cn(
                "rounded-lg border px-2.5 py-1 text-xs font-semibold transition-colors",
                validityFilter === status
                  ? "border-[#059669] bg-[#E6F4EA] text-[#059669] dark:border-emerald-500/50 dark:bg-emerald-500/20 dark:text-emerald-200"
                  : "border-[#E2E8F0] bg-[#F8FAFC] text-slate-600 hover:text-[#0F172A] dark:border-[#334155] dark:bg-[#0F172A] dark:text-slate-400 dark:hover:text-slate-200"
              )}
            >
              {status === "ALL" ? "全部状态" : VALIDITY_LABELS[status]}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-2">
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-slate-400" />
            <input
              type="text"
              value={tickerFilter}
              onChange={(e) => setTickerFilter(e.target.value)}
              placeholder="按代码筛选..."
              className="arb-input w-40 py-1.5 pl-8 font-mono text-xs uppercase"
            />
          </div>

          <button
            type="button"
            onClick={() => runsQuery.refetch()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
          >
            <RefreshCw
              className={cn(
                "h-3.5 w-3.5",
                runsQuery.isFetching && "animate-spin"
              )}
            />
            刷新
          </button>
        </div>
      </div>

      {runsQuery.isError && (
        <div className="rounded-lg border border-rose-200 bg-[#FCE8E6] p-4 text-xs text-[#E11D48] dark:border-rose-500/40 dark:bg-rose-950/30 dark:text-rose-200">
          读取历史仲裁记录失败：
          {runsQuery.error instanceof Error
            ? runsQuery.error.message
            : "未知错误"}
        </div>
      )}

      {/* Split Wall: Left Run List, Right Full 7-Block Verdict Card */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        <div className="space-y-2.5 lg:col-span-4">
          {runsQuery.isLoading ? (
            <div className="fl-card p-6 text-center text-xs text-slate-500">
              正在加载历史裁决记录...
            </div>
          ) : filteredRuns.length === 0 ? (
            <div className="fl-card p-6 text-center text-xs text-slate-500">
              当前筛选条件下暂无仲裁记录。
            </div>
          ) : (
            filteredRuns.map((run) => {
              const isSelected = run.run_id === selectedRunId;
              return (
                <button
                  key={run.run_id}
                  type="button"
                  onClick={() => setSelectedRunId(run.run_id)}
                  className={cn(
                    "fl-card block w-full p-3.5 text-left transition-colors",
                    isSelected
                      ? "border-[#059669] bg-[#E6F4EA]/35 ring-1 ring-[#059669]/20 dark:border-emerald-500/60 dark:bg-[#162032]"
                      : "hover:border-slate-300 hover:bg-slate-50/70 dark:hover:border-slate-600 dark:hover:bg-[#141D2E]"
                  )}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-sm font-bold text-[#0F172A] dark:text-white">
                        {run.ticker ?? "—"}
                      </span>
                      <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                        {run.action
                          ? ACTION_LABELS[run.action] ?? run.action
                          : "—"}
                      </span>
                      <ModeBadge mode={run.mode} />
                    </div>
                    <VerdictBadge verdict={run.final_verdict} size="sm" />
                  </div>

                  <div className="mt-2 flex flex-wrap items-center gap-1.5">
                    <ValidityBadge status={run.validity_status} />
                    {run.arb_tag && (
                      <span className="font-mono text-[11px] font-semibold text-[#059669] dark:text-emerald-300">
                        {run.arb_tag}
                      </span>
                    )}
                    {run.prior_7d_self_audit_count > 0 && (
                      <span
                        className="inline-flex items-center gap-1 rounded bg-[#FEF3C7] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[#B45309] dark:bg-amber-500/15 dark:text-amber-300"
                        title="近 7 日个人体检次数"
                      >
                        <AlertTriangle className="h-3 w-3" />
                        7日预检 {run.prior_7d_self_audit_count}次
                      </span>
                    )}
                  </div>

                  <div className="mt-2 flex items-center justify-between font-mono text-[11px] text-slate-500 dark:text-slate-400">
                    <span>上限：{fmtPct(run.final_position_cap_pct)}</span>
                    <span>{shortHash(run.run_sha256, 8)}</span>
                    <span>{fmtDateTime(run.created_at_utc).slice(0, 16)}</span>
                  </div>
                </button>
              );
            })
          )}
        </div>

        <div className="lg:col-span-8">
          {activeRun ? (
            <VerdictDetailCard
              run={activeRun}
              onOpenNotes={(r) => setNotesTarget(r)}
            />
          ) : (
            <div className="fl-card flex min-h-[340px] items-center justify-center p-8 text-xs text-slate-500">
              请在左侧选择一条仲裁记录以查看完整的 7 区块裁决卡详情。
            </div>
          )}
        </div>
      </div>

      <PostVerdictNotesDrawer
        run={notesTarget}
        onClose={() => setNotesTarget(null)}
      />
    </div>
  );
}
