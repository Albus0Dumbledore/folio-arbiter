import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, RefreshCw, Search } from "lucide-react";
import { api } from "@/api/client";
import type { ArbitrationRunView, ValidityStatusType } from "@/api/types";
import { ModeBadge, ValidityBadge, VerdictBadge } from "@/components/Badge";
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
      <div className="arb-card flex flex-wrap items-center justify-between gap-3 p-4">
        <div className="flex flex-wrap items-center gap-1.5">
          {VALIDITY_FILTERS.map((status) => (
            <button
              key={status}
              type="button"
              onClick={() => setValidityFilter(status)}
              className={cn(
                "rounded-lg border px-2.5 py-1 font-mono text-[11px] font-semibold transition-colors",
                validityFilter === status
                  ? "border-emerald-500/50 bg-emerald-500/20 text-emerald-200"
                  : "border-[#334155] bg-[#0F172A] text-slate-400 hover:text-slate-200"
              )}
            >
              {status}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-2">
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-slate-500" />
            <input
              type="text"
              value={tickerFilter}
              onChange={(e) => setTickerFilter(e.target.value)}
              placeholder="Filter ticker..."
              className="arb-input w-40 py-1.5 pl-8 font-mono text-xs uppercase"
            />
          </div>

          <button
            type="button"
            onClick={() => runsQuery.refetch()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700"
          >
            <RefreshCw
              className={cn(
                "h-3.5 w-3.5",
                runsQuery.isFetching && "animate-spin"
              )}
            />
            Refresh
          </button>
        </div>
      </div>

      {runsQuery.isError && (
        <div className="rounded-lg border border-rose-500/40 bg-rose-950/30 p-4 text-xs text-rose-200">
          Failed to load historical runs:{" "}
          {runsQuery.error instanceof Error
            ? runsQuery.error.message
            : "Unknown error"}
        </div>
      )}

      {/* Split Wall: Left Run List, Right Full 7-Block Verdict Card */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        <div className="space-y-2.5 lg:col-span-4">
          {runsQuery.isLoading ? (
            <div className="arb-card p-6 text-center text-xs text-slate-400">
              Loading verdict history...
            </div>
          ) : filteredRuns.length === 0 ? (
            <div className="arb-card p-6 text-center text-xs text-slate-500">
              No arbitration runs match the current filters.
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
                    "arb-card block w-full p-3.5 text-left transition-colors",
                    isSelected
                      ? "border-emerald-500/60 bg-[#162032]"
                      : "hover:border-slate-600 hover:bg-[#141D2E]"
                  )}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-sm font-bold text-white">
                        {run.ticker ?? "—"}
                      </span>
                      <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                        {run.action ?? "—"}
                      </span>
                      <ModeBadge mode={run.mode} />
                    </div>
                    <VerdictBadge verdict={run.final_verdict} size="sm" />
                  </div>

                  <div className="mt-2 flex flex-wrap items-center gap-1.5">
                    <ValidityBadge status={run.validity_status} />
                    {run.arb_tag && (
                      <span className="font-mono text-[11px] text-emerald-300">
                        {run.arb_tag}
                      </span>
                    )}
                    {run.prior_7d_self_audit_count > 0 && (
                      <span
                        className="inline-flex items-center gap-1 rounded bg-amber-500/15 px-1.5 py-0.5 font-mono text-[10px] text-amber-300"
                        title="7-day SELF_AUDIT prior runs"
                      >
                        <AlertTriangle className="h-3 w-3" />
                        {run.prior_7d_self_audit_count}d7
                      </span>
                    )}
                  </div>

                  <div className="mt-2 flex items-center justify-between font-mono text-[11px] text-slate-400">
                    <span>Cap: {fmtPct(run.final_position_cap_pct)}</span>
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
            <div className="arb-card flex min-h-[320px] items-center justify-center p-8 text-xs text-slate-500">
              Select a run from the left to inspect its full 7-block Verdict
              Card.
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
