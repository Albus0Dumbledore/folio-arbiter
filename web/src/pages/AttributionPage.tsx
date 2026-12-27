import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Link2, RefreshCw, ShieldAlert, TrendingUp } from "lucide-react";
import { api } from "@/api/client";
import type { CohortStats } from "@/api/types";
import { VerdictBadge } from "@/components/Badge";
import { BindTradeModal } from "@/components/BindTradeModal";
import { cn, fmtDateTime, fmtPct, fmtUsd, toNumber } from "@/lib/format";

function CohortMetricCard({
  title,
  subtitle,
  stats,
  accent,
}: {
  title: string;
  subtitle: string;
  stats: CohortStats;
  accent: "emerald" | "indigo" | "sky";
}) {
  const accentCls =
    accent === "emerald"
      ? "border-emerald-500/30"
      : accent === "indigo"
        ? "border-indigo-500/30"
        : "border-sky-500/30";

  return (
    <div className={cn("arb-card border-t-2 p-4", accentCls)}>
      <div className="flex items-start justify-between">
        <div>
          <h3 className="text-xs font-bold uppercase tracking-wider text-slate-200">
            {title}
          </h3>
          <p className="text-[11px] text-slate-400">{subtitle}</p>
        </div>
        <span className="arb-num rounded-md bg-slate-800 px-2 py-0.5 font-mono text-xs font-bold text-white">
          n={stats.count}
        </span>
      </div>

      <div className="mt-4 grid grid-cols-2 gap-3 text-xs">
        <div>
          <div className="text-slate-500">T+30 Win Rate</div>
          <div className="arb-num font-mono text-sm font-bold text-white">
            {fmtPct(stats.win_rate_t30_pct, 1)}
          </div>
        </div>
        <div>
          <div className="text-slate-500">T+30 Mean Ret</div>
          <div
            className={cn(
              "arb-num font-mono text-sm font-bold",
              (toNumber(stats.mean_return_t30_pct) ?? 0) >= 0
                ? "text-emerald-400"
                : "text-rose-400"
            )}
          >
            {fmtPct(stats.mean_return_t30_pct, 2, true)}
          </div>
        </div>
        <div>
          <div className="text-slate-500">T+90 Win Rate</div>
          <div className="arb-num font-mono text-sm font-bold text-white">
            {fmtPct(stats.win_rate_t90_pct, 1)}
          </div>
        </div>
        <div>
          <div className="text-slate-500">T+90 Mean Ret</div>
          <div
            className={cn(
              "arb-num font-mono text-sm font-bold",
              (toNumber(stats.mean_return_t90_pct) ?? 0) >= 0
                ? "text-emerald-400"
                : "text-rose-400"
            )}
          >
            {fmtPct(stats.mean_return_t90_pct, 2, true)}
          </div>
        </div>
      </div>
    </div>
  );
}

export function AttributionPage() {
  const queryClient = useQueryClient();
  const [bindOpen, setBindOpen] = useState(false);

  const summaryQuery = useQuery({
    queryKey: ["attributions", "summary"],
    queryFn: api.getAttributionSummary,
  });

  const refreshMutation = useMutation({
    mutationFn: api.refreshCounterfactual,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["attributions", "summary"] });
    },
  });

  const report = summaryQuery.data;

  const chartData = report
    ? [
        {
          metric: "Win Rate T+30 (%)",
          AI_ARBITRATED: toNumber(report.ai_arbitrated.win_rate_t30_pct) ?? 0,
          MANUAL_CONSENSUS:
            toNumber(report.manual_consensus.win_rate_t30_pct) ?? 0,
          SELF_AUDITED: toNumber(report.self_audited.win_rate_t30_pct) ?? 0,
        },
        {
          metric: "Mean Ret T+30 (%)",
          AI_ARBITRATED:
            toNumber(report.ai_arbitrated.mean_return_t30_pct) ?? 0,
          MANUAL_CONSENSUS:
            toNumber(report.manual_consensus.mean_return_t30_pct) ?? 0,
          SELF_AUDITED: toNumber(report.self_audited.mean_return_t30_pct) ?? 0,
        },
        {
          metric: "Win Rate T+90 (%)",
          AI_ARBITRATED: toNumber(report.ai_arbitrated.win_rate_t90_pct) ?? 0,
          MANUAL_CONSENSUS:
            toNumber(report.manual_consensus.win_rate_t90_pct) ?? 0,
          SELF_AUDITED: toNumber(report.self_audited.win_rate_t90_pct) ?? 0,
        },
        {
          metric: "Mean Ret T+90 (%)",
          AI_ARBITRATED:
            toNumber(report.ai_arbitrated.mean_return_t90_pct) ?? 0,
          MANUAL_CONSENSUS:
            toNumber(report.manual_consensus.mean_return_t90_pct) ?? 0,
          SELF_AUDITED: toNumber(report.self_audited.mean_return_t90_pct) ?? 0,
        },
      ]
    : [];

  return (
    <div className="space-y-5">
      {/* Header & Controls */}
      <div className="arb-card flex flex-wrap items-center justify-between gap-3 p-4">
        <div>
          <h1 className="text-base font-bold text-white">
            Attribution &amp; Counterfactual Console
          </h1>
          <p className="text-xs text-slate-400">
            Compares <code className="font-mono">AI_ARBITRATED</code> vs{" "}
            <code className="font-mono">MANUAL_CONSENSUS</code> (#CONSENSUS)
            and tracks T+30 / T+90 counterfactual avoidance on blocked trades.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => refreshMutation.mutate()}
            disabled={refreshMutation.isPending}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-xs font-medium text-slate-200 transition-colors hover:bg-slate-700 disabled:opacity-50"
          >
            <RefreshCw
              className={cn(
                "h-3.5 w-3.5",
                refreshMutation.isPending && "animate-spin"
              )}
            />
            {refreshMutation.isPending
              ? "Backfilling T+30/T+90..."
              : "Refresh Counterfactuals"}
          </button>

          <button
            type="button"
            onClick={() => setBindOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-2 text-xs font-semibold text-white transition-colors hover:bg-emerald-500"
          >
            <Link2 className="h-3.5 w-3.5" />
            Bind PP Trade
          </button>
        </div>
      </div>

      {summaryQuery.isError && (
        <div className="rounded-lg border border-rose-500/40 bg-rose-950/30 p-4 text-xs text-rose-200">
          Failed to load attribution summary:{" "}
          {summaryQuery.error instanceof Error
            ? summaryQuery.error.message
            : "Unknown error"}
        </div>
      )}

      {refreshMutation.isError && (
        <div className="rounded-lg border border-rose-500/40 bg-rose-950/30 p-4 text-xs text-rose-200">
          Counterfactual refresh failed:{" "}
          {refreshMutation.error instanceof Error
            ? refreshMutation.error.message
            : "Unknown error"}
        </div>
      )}

      {report && (
        <>
          {/* KPI Summary Row */}
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
            <CohortMetricCard
              title="AI_ARBITRATED"
              subtitle="#ARB-YYWww-TICKER-NN"
              stats={report.ai_arbitrated}
              accent="emerald"
            />
            <CohortMetricCard
              title="MANUAL_CONSENSUS"
              subtitle="#CONSENSUS tag"
              stats={report.manual_consensus}
              accent="indigo"
            />
            <CohortMetricCard
              title="SELF_AUDITED"
              subtitle="SELF_AUDIT mode runs"
              stats={report.self_audited}
              accent="sky"
            />

            {/* Counterfactual Blocked Card */}
            <div className="arb-card border-t-2 border-amber-500/40 p-4">
              <div className="flex items-start justify-between">
                <div>
                  <h3 className="text-xs font-bold uppercase tracking-wider text-slate-200">
                    COUNTERFACTUAL_BLOCKED
                  </h3>
                  <p className="text-[11px] text-slate-400">
                    Gate / Risk / Judge rejected
                  </p>
                </div>
                <span className="arb-num rounded-md bg-amber-500/20 px-2 py-0.5 font-mono text-xs font-bold text-amber-300">
                  n={report.counterfactual_blocked_count}
                </span>
              </div>

              <div className="mt-4 grid grid-cols-2 gap-3 text-xs">
                <div>
                  <div className="text-slate-500">T+30 Avoidance</div>
                  <div className="arb-num font-mono text-sm font-bold text-amber-300">
                    {fmtPct(report.counterfactual_avoidance_rate_t30_pct, 1)}
                  </div>
                </div>
                <div>
                  <div className="text-slate-500">T+30 Mean Ret</div>
                  <div className="arb-num font-mono text-sm font-bold text-slate-200">
                    {fmtPct(report.counterfactual_mean_return_t30_pct, 2, true)}
                  </div>
                </div>
                <div>
                  <div className="text-slate-500">T+90 Avoidance</div>
                  <div className="arb-num font-mono text-sm font-bold text-amber-300">
                    {fmtPct(report.counterfactual_avoidance_rate_t90_pct, 1)}
                  </div>
                </div>
                <div>
                  <div className="text-slate-500">T+90 Mean Ret</div>
                  <div className="arb-num font-mono text-sm font-bold text-slate-200">
                    {fmtPct(report.counterfactual_mean_return_t90_pct, 2, true)}
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* Cohort Comparison Chart */}
          <div className="arb-card p-5">
            <div className="mb-4 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <TrendingUp className="h-4 w-4 text-emerald-400" />
                <h2 className="text-sm font-bold text-white">
                  Cohort Performance Comparison (T+30 / T+90)
                </h2>
              </div>
              <span className="font-mono text-[11px] text-slate-500">
                Updated: {fmtDateTime(report.generated_at_utc)}
              </span>
            </div>

            <div className="h-72 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart
                  data={chartData}
                  margin={{ top: 10, right: 20, left: 0, bottom: 5 }}
                >
                  <CartesianGrid strokeDasharray="3 3" stroke="#1E293B" />
                  <XAxis
                    dataKey="metric"
                    stroke="#94A3B8"
                    tick={{ fill: "#94A3B8", fontSize: 12 }}
                  />
                  <YAxis
                    stroke="#94A3B8"
                    tick={{ fill: "#94A3B8", fontSize: 12 }}
                    unit="%"
                  />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "#0F172A",
                      borderColor: "#334155",
                      borderRadius: "8px",
                      color: "#F1F5F9",
                      fontSize: "12px",
                    }}
                  />
                  <Legend wrapperStyle={{ fontSize: "12px" }} />
                  <Bar
                    dataKey="AI_ARBITRATED"
                    fill="#10B981"
                    radius={[4, 4, 0, 0]}
                  />
                  <Bar
                    dataKey="MANUAL_CONSENSUS"
                    fill="#6366F1"
                    radius={[4, 4, 0, 0]}
                  />
                  <Bar
                    dataKey="SELF_AUDITED"
                    fill="#38BDF8"
                    radius={[4, 4, 0, 0]}
                  />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>

          {/* Counterfactual Blocked T+30 / T+90 Table */}
          <div className="arb-card overflow-hidden">
            <div className="flex items-center justify-between border-b border-[#1E293B] bg-[#0F172A] px-5 py-3.5">
              <div className="flex items-center gap-2">
                <ShieldAlert className="h-4 w-4 text-amber-400" />
                <h2 className="text-sm font-bold text-white">
                  Counterfactual Blocked Trades (T+30 / T+90 Tracking)
                </h2>
              </div>
              <span className="font-mono text-xs text-slate-400">
                {report.counterfactual_items.length} tracked item(s)
              </span>
            </div>

            {report.counterfactual_items.length === 0 ? (
              <div className="p-8 text-center text-xs text-slate-500">
                No counterfactual blocked records yet. Blocked official runs
                appear here automatically.
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-[#1E293B] bg-[#0F172A]/60 font-mono text-[11px] uppercase text-slate-400">
                    <tr>
                      <th className="px-4 py-3">Date</th>
                      <th className="px-4 py-3">Ticker</th>
                      <th className="px-4 py-3">Action</th>
                      <th className="px-4 py-3">Verdict</th>
                      <th className="px-4 py-3 text-right">Entry Price</th>
                      <th className="px-4 py-3 text-right">T+30 Price</th>
                      <th className="px-4 py-3 text-right">T+30 Ret</th>
                      <th className="px-4 py-3 text-center">T+30 Avoided</th>
                      <th className="px-4 py-3 text-right">T+90 Price</th>
                      <th className="px-4 py-3 text-right">T+90 Ret</th>
                      <th className="px-4 py-3 text-center">T+90 Avoided</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#1E293B] font-mono">
                    {report.counterfactual_items.map((item) => (
                      <tr
                        key={item.run_id}
                        className="hover:bg-[#141D2E]/80"
                      >
                        <td className="px-4 py-2.5 text-slate-300">
                          {item.entry_date}
                        </td>
                        <td className="px-4 py-2.5 font-bold text-white">
                          {item.ticker}
                        </td>
                        <td className="px-4 py-2.5 text-slate-300">
                          {item.action}
                        </td>
                        <td className="px-4 py-2.5">
                          <VerdictBadge verdict={item.final_verdict} size="sm" />
                        </td>
                        <td className="arb-num px-4 py-2.5 text-right text-slate-200">
                          {fmtUsd(item.entry_price_usd)}
                        </td>
                        <td className="arb-num px-4 py-2.5 text-right text-slate-300">
                          {fmtUsd(item.price_t30_usd)}
                        </td>
                        <td
                          className={cn(
                            "arb-num px-4 py-2.5 text-right font-semibold",
                            (toNumber(item.return_t30_pct) ?? 0) < 0
                              ? "text-emerald-400"
                              : "text-slate-300"
                          )}
                        >
                          {fmtPct(item.return_t30_pct, 2, true)}
                        </td>
                        <td className="px-4 py-2.5 text-center">
                          <AvoidedBadge avoided={item.avoided_loss_t30} />
                        </td>
                        <td className="arb-num px-4 py-2.5 text-right text-slate-300">
                          {fmtUsd(item.price_t90_usd)}
                        </td>
                        <td
                          className={cn(
                            "arb-num px-4 py-2.5 text-right font-semibold",
                            (toNumber(item.return_t90_pct) ?? 0) < 0
                              ? "text-emerald-400"
                              : "text-slate-300"
                          )}
                        >
                          {fmtPct(item.return_t90_pct, 2, true)}
                        </td>
                        <td className="px-4 py-2.5 text-center">
                          <AvoidedBadge avoided={item.avoided_loss_t90} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      )}

      <BindTradeModal open={bindOpen} onClose={() => setBindOpen(false)} />
    </div>
  );
}

function AvoidedBadge({ avoided }: { avoided: boolean | null }) {
  if (avoided === null) {
    return <span className="text-slate-500">PENDING</span>;
  }
  return avoided ? (
    <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-bold text-emerald-300">
      AVOIDED LOSS
    </span>
  ) : (
    <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-400">
      MISSED GAIN
    </span>
  );
}
