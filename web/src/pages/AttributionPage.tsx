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
      ? "border-t-[#059669]"
      : accent === "indigo"
        ? "border-t-indigo-500"
        : "border-t-sky-500";

  return (
    <div className={cn("fl-card border-t-2 p-4", accentCls)}>
      <div className="flex items-start justify-between">
        <div>
          <h3 className="text-xs font-bold text-[#0F172A] dark:text-slate-100">
            {title}
          </h3>
          <p className="mt-0.5 text-[11px] text-slate-500 dark:text-slate-400">
            {subtitle}
          </p>
        </div>
        <span className="fl-num rounded-md bg-slate-100 px-2 py-0.5 font-mono text-xs font-bold text-[#0F172A] dark:bg-slate-800 dark:text-white">
          n={stats.count}
        </span>
      </div>

      <div className="mt-4 grid grid-cols-2 gap-3 text-xs">
        <div>
          <div className="text-slate-500">T+30 胜率</div>
          <div className="fl-num font-mono text-sm font-bold text-[#0F172A] dark:text-white">
            {fmtPct(stats.win_rate_t30_pct, 1)}
          </div>
        </div>
        <div>
          <div className="text-slate-500">T+30 平均收益</div>
          <div
            className={cn(
              "fl-num font-mono text-sm font-bold",
              (toNumber(stats.mean_return_t30_pct) ?? 0) >= 0
                ? "text-[#059669] dark:text-emerald-400"
                : "text-[#E11D48] dark:text-rose-400"
            )}
          >
            {fmtPct(stats.mean_return_t30_pct, 2, true)}
          </div>
        </div>
        <div>
          <div className="text-slate-500">T+90 胜率</div>
          <div className="fl-num font-mono text-sm font-bold text-[#0F172A] dark:text-white">
            {fmtPct(stats.win_rate_t90_pct, 1)}
          </div>
        </div>
        <div>
          <div className="text-slate-500">T+90 平均收益</div>
          <div
            className={cn(
              "fl-num font-mono text-sm font-bold",
              (toNumber(stats.mean_return_t90_pct) ?? 0) >= 0
                ? "text-[#059669] dark:text-emerald-400"
                : "text-[#E11D48] dark:text-rose-400"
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
          metric: "T+30 胜率 (%)",
          AI仲裁单: toNumber(report.ai_arbitrated.win_rate_t30_pct) ?? 0,
          人工共识单: toNumber(report.manual_consensus.win_rate_t30_pct) ?? 0,
          个人体检单: toNumber(report.self_audited.win_rate_t30_pct) ?? 0,
        },
        {
          metric: "T+30 均益 (%)",
          AI仲裁单: toNumber(report.ai_arbitrated.mean_return_t30_pct) ?? 0,
          人工共识单: toNumber(report.manual_consensus.mean_return_t30_pct) ?? 0,
          个人体检单: toNumber(report.self_audited.mean_return_t30_pct) ?? 0,
        },
        {
          metric: "T+90 胜率 (%)",
          AI仲裁单: toNumber(report.ai_arbitrated.win_rate_t90_pct) ?? 0,
          人工共识单: toNumber(report.manual_consensus.win_rate_t90_pct) ?? 0,
          个人体检单: toNumber(report.self_audited.win_rate_t90_pct) ?? 0,
        },
        {
          metric: "T+90 均益 (%)",
          AI仲裁单: toNumber(report.ai_arbitrated.mean_return_t90_pct) ?? 0,
          人工共识单: toNumber(report.manual_consensus.mean_return_t90_pct) ?? 0,
          个人体检单: toNumber(report.self_audited.mean_return_t90_pct) ?? 0,
        },
      ]
    : [];

  return (
    <div className="space-y-5">
      {/* Header & Controls */}
      <div className="fl-card flex flex-wrap items-center justify-between gap-3 p-4">
        <div>
          <h1 className="text-base font-bold text-[#0F172A] dark:text-white">
            实盘绩效归因与反事实回溯
          </h1>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            对比 <strong className="text-[#059669]">AI 仲裁单（#ARB）</strong> 与{" "}
            <strong className="text-indigo-600 dark:text-indigo-400">
              人工共识单（#CONSENSUS）
            </strong>{" "}
            的实际胜率及收益，并自动回溯被拦截/否决单的 T+30 / T+90 反事实避坑效果。
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => refreshMutation.mutate()}
            disabled={refreshMutation.isPending}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-white px-3 py-2 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
          >
            <RefreshCw
              className={cn(
                "h-3.5 w-3.5",
                refreshMutation.isPending && "animate-spin"
              )}
            />
            {refreshMutation.isPending
              ? "正在回填 T+30/T+90 行情..."
              : "刷新反事实行情"}
          </button>

          <button
            type="button"
            onClick={() => setBindOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#059669] px-3 py-2 text-xs font-semibold text-white shadow-sm transition-colors hover:bg-emerald-700"
          >
            <Link2 className="h-3.5 w-3.5" />
            手动绑定 PP 成交
          </button>
        </div>
      </div>

      {summaryQuery.isError && (
        <div className="rounded-lg border border-rose-200 bg-[#FCE8E6] p-4 text-xs text-[#E11D48] dark:border-rose-500/40 dark:bg-rose-950/30 dark:text-rose-200">
          读取归因汇总失败：
          {summaryQuery.error instanceof Error
            ? summaryQuery.error.message
            : "未知错误"}
        </div>
      )}

      {refreshMutation.isError && (
        <div className="rounded-lg border border-rose-200 bg-[#FCE8E6] p-4 text-xs text-[#E11D48] dark:border-rose-500/40 dark:bg-rose-950/30 dark:text-rose-200">
          刷新反事实行情失败：
          {refreshMutation.error instanceof Error
            ? refreshMutation.error.message
            : "未知错误"}
        </div>
      )}

      {report && (
        <>
          {/* KPI Summary Row */}
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
            <CohortMetricCard
              title="AI 仲裁单"
              subtitle="正式标签 #ARB-YYWww-代码-序号"
              stats={report.ai_arbitrated}
              accent="emerald"
            />
            <CohortMetricCard
              title="人工共识单"
              subtitle="常规共识标签 #CONSENSUS"
              stats={report.manual_consensus}
              accent="indigo"
            />
            <CohortMetricCard
              title="个人体检单"
              subtitle="SELF_AUDIT 独立复核记录"
              stats={report.self_audited}
              accent="sky"
            />

            {/* Counterfactual Blocked Card */}
            <div className="fl-card border-t-2 border-t-[#D97706] p-4">
              <div className="flex items-start justify-between">
                <div>
                  <h3 className="text-xs font-bold text-[#0F172A] dark:text-slate-100">
                    被拦截 / 否决单（反事实）
                  </h3>
                  <p className="mt-0.5 text-[11px] text-slate-500 dark:text-slate-400">
                    门禁 / 风控 / 合议否决记录
                  </p>
                </div>
                <span className="fl-num rounded-md bg-[#FEF3C7] px-2 py-0.5 font-mono text-xs font-bold text-[#B45309] dark:bg-amber-500/20 dark:text-amber-300">
                  n={report.counterfactual_blocked_count}
                </span>
              </div>

              <div className="mt-4 grid grid-cols-2 gap-3 text-xs">
                <div>
                  <div className="text-slate-500">T+30 避坑率</div>
                  <div className="fl-num font-mono text-sm font-bold text-[#D97706] dark:text-amber-300">
                    {fmtPct(report.counterfactual_avoidance_rate_t30_pct, 1)}
                  </div>
                </div>
                <div>
                  <div className="text-slate-500">T+30 平均涨跌</div>
                  <div className="fl-num font-mono text-sm font-bold text-slate-700 dark:text-slate-200">
                    {fmtPct(report.counterfactual_mean_return_t30_pct, 2, true)}
                  </div>
                </div>
                <div>
                  <div className="text-slate-500">T+90 避坑率</div>
                  <div className="fl-num font-mono text-sm font-bold text-[#D97706] dark:text-amber-300">
                    {fmtPct(report.counterfactual_avoidance_rate_t90_pct, 1)}
                  </div>
                </div>
                <div>
                  <div className="text-slate-500">T+90 平均涨跌</div>
                  <div className="fl-num font-mono text-sm font-bold text-slate-700 dark:text-slate-200">
                    {fmtPct(report.counterfactual_mean_return_t90_pct, 2, true)}
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* Cohort Comparison Chart */}
          <div className="fl-card p-5">
            <div className="mb-4 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <TrendingUp className="h-4 w-4 text-[#059669]" />
                <h2 className="text-sm font-bold text-[#0F172A] dark:text-white">
                  多轨道实盘绩效对比（T+30 / T+90）
                </h2>
              </div>
              <span className="font-mono text-[11px] text-slate-400">
                更新时间：{fmtDateTime(report.generated_at_utc)}
              </span>
            </div>

            <div className="h-72 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart
                  data={chartData}
                  margin={{ top: 10, right: 20, left: 0, bottom: 5 }}
                >
                  <CartesianGrid strokeDasharray="3 3" stroke="#94A3B8" strokeOpacity={0.25} />
                  <XAxis
                    dataKey="metric"
                    stroke="#64748B"
                    tick={{ fill: "#64748B", fontSize: 12 }}
                  />
                  <YAxis
                    stroke="#64748B"
                    tick={{ fill: "#64748B", fontSize: 12 }}
                    unit="%"
                  />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "#FFFFFF",
                      borderColor: "#E2E8F0",
                      borderRadius: "10px",
                      color: "#0F172A",
                      fontSize: "12px",
                      boxShadow: "0 4px 12px rgba(15, 23, 42, 0.08)",
                    }}
                  />
                  <Legend wrapperStyle={{ fontSize: "12px" }} />
                  <Bar
                    dataKey="AI仲裁单"
                    fill="#059669"
                    radius={[4, 4, 0, 0]}
                  />
                  <Bar
                    dataKey="人工共识单"
                    fill="#6366F1"
                    radius={[4, 4, 0, 0]}
                  />
                  <Bar
                    dataKey="个人体检单"
                    fill="#0284C7"
                    radius={[4, 4, 0, 0]}
                  />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>

          {/* Counterfactual Blocked T+30 / T+90 Table */}
          <div className="fl-card overflow-hidden">
            <div className="flex items-center justify-between border-b border-[#E2E8F0] bg-[#F8FAFC] px-5 py-3.5 dark:border-[#1E293B] dark:bg-[#0F172A]">
              <div className="flex items-center gap-2">
                <ShieldAlert className="h-4 w-4 text-[#D97706]" />
                <h2 className="text-sm font-bold text-[#0F172A] dark:text-white">
                  被拦截 / 否决单反事实追踪表（T+30 / T+90）
                </h2>
              </div>
              <span className="font-mono text-xs text-slate-500 dark:text-slate-400">
                共 {report.counterfactual_items.length} 条追踪记录
              </span>
            </div>

            {report.counterfactual_items.length === 0 ? (
              <div className="p-8 text-center text-xs text-slate-500">
                暂无反事实追踪记录。被门禁、风控或双模型否决的正式仲裁将自动纳入本表。
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-[#E2E8F0] bg-[#F8FAFC] text-[11px] font-semibold text-slate-500 dark:border-[#1E293B] dark:bg-[#0F172A]/60 dark:text-slate-400">
                    <tr>
                      <th className="px-4 py-3">触发日期</th>
                      <th className="px-4 py-3">标的</th>
                      <th className="px-4 py-3">动作</th>
                      <th className="px-4 py-3">裁决</th>
                      <th className="px-4 py-3 text-right">冻结参考价</th>
                      <th className="px-4 py-3 text-right">T+30 价格</th>
                      <th className="px-4 py-3 text-right">T+30 涨跌</th>
                      <th className="px-4 py-3 text-center">T+30 评估</th>
                      <th className="px-4 py-3 text-right">T+90 价格</th>
                      <th className="px-4 py-3 text-right">T+90 涨跌</th>
                      <th className="px-4 py-3 text-center">T+90 评估</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#E2E8F0] font-mono dark:divide-[#1E293B]">
                    {report.counterfactual_items.map((item) => (
                      <tr
                        key={item.run_id}
                        className="hover:bg-slate-50 dark:hover:bg-[#141D2E]/80"
                      >
                        <td className="px-4 py-2.5 text-slate-600 dark:text-slate-300">
                          {item.entry_date}
                        </td>
                        <td className="px-4 py-2.5 font-bold text-[#0F172A] dark:text-white">
                          {item.ticker}
                        </td>
                        <td className="px-4 py-2.5 text-slate-600 dark:text-slate-300">
                          {item.action}
                        </td>
                        <td className="px-4 py-2.5 font-sans">
                          <VerdictBadge verdict={item.final_verdict} size="sm" />
                        </td>
                        <td className="fl-num px-4 py-2.5 text-right text-slate-700 dark:text-slate-200">
                          {fmtUsd(item.entry_price_usd)}
                        </td>
                        <td className="fl-num px-4 py-2.5 text-right text-slate-600 dark:text-slate-300">
                          {fmtUsd(item.price_t30_usd)}
                        </td>
                        <td
                          className={cn(
                            "fl-num px-4 py-2.5 text-right font-semibold",
                            (toNumber(item.return_t30_pct) ?? 0) < 0
                              ? "text-[#059669] dark:text-emerald-400"
                              : "text-slate-600 dark:text-slate-300"
                          )}
                        >
                          {fmtPct(item.return_t30_pct, 2, true)}
                        </td>
                        <td className="px-4 py-2.5 text-center font-sans">
                          <AvoidedBadge avoided={item.avoided_loss_t30} />
                        </td>
                        <td className="fl-num px-4 py-2.5 text-right text-slate-600 dark:text-slate-300">
                          {fmtUsd(item.price_t90_usd)}
                        </td>
                        <td
                          className={cn(
                            "fl-num px-4 py-2.5 text-right font-semibold",
                            (toNumber(item.return_t90_pct) ?? 0) < 0
                              ? "text-[#059669] dark:text-emerald-400"
                              : "text-slate-600 dark:text-slate-300"
                          )}
                        >
                          {fmtPct(item.return_t90_pct, 2, true)}
                        </td>
                        <td className="px-4 py-2.5 text-center font-sans">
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
    return <span className="text-slate-400">待到期</span>;
  }
  return avoided ? (
    <span className="rounded bg-[#E6F4EA] px-1.5 py-0.5 text-[10px] font-bold text-[#059669] dark:bg-emerald-500/15 dark:text-emerald-300">
      成功避坑
    </span>
  ) : (
    <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-500 dark:bg-slate-800 dark:text-slate-400">
      错失上涨
    </span>
  );
}
