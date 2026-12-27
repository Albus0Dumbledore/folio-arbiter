import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link2, X } from "lucide-react";
import { api } from "@/api/client";
import type { PPTradeItem } from "@/api/types";
import { fmtNum, fmtUsd } from "@/lib/format";
import { VALIDITY_LABELS, VERDICT_LABELS } from "./Badge";

function getTradeId(t: PPTradeItem): string {
  return String(t.external_id ?? t.trade_id ?? t.id ?? "");
}

export function BindTradeModal({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const [selectedTradeId, setSelectedTradeId] = useState("");
  const [selectedRunId, setSelectedRunId] = useState("");

  const tradesQuery = useQuery({
    queryKey: ["attributions", "pp-trades"],
    queryFn: api.listPPTrades,
    enabled: open,
  });

  const runsQuery = useQuery({
    queryKey: ["arbitrations", "bindable"],
    queryFn: () => api.listArbitrations({ limit: 50 }),
    enabled: open,
  });

  const bindMutation = useMutation({
    mutationFn: api.bindTrade,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["attributions", "summary"] });
      queryClient.invalidateQueries({ queryKey: ["attributions", "pp-trades"] });
      setSelectedTradeId("");
      setSelectedRunId("");
      onClose();
    },
  });

  if (!open) return null;

  const trades = tradesQuery.data ?? [];
  const runs = (runsQuery.data ?? []).filter(
    (r) =>
      r.validity_status === "OFFICIAL" || r.validity_status === "SELF_AUDIT"
  );

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedTradeId || !selectedRunId) return;
    bindMutation.mutate({
      run_id: selectedRunId,
      pp_trade_external_id: selectedTradeId,
    });
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-xs dark:bg-black/70">
      <div className="arb-card w-full max-w-2xl overflow-hidden shadow-xl">
        <div className="flex items-center justify-between border-b border-[#E2E8F0] bg-[#F8FAFC] px-5 py-4 dark:border-[#1E293B] dark:bg-[#0F172A]">
          <div className="flex items-center gap-2">
            <Link2 className="h-4 w-4 text-[#059669]" />
            <h3 className="text-sm font-bold text-[#0F172A] dark:text-white">
              绑定 Portfolio Performance 实盘成交至仲裁记录
            </h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-200/70 hover:text-slate-700 dark:hover:bg-slate-800 dark:hover:text-white"
            aria-label="关闭窗口"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4 p-5">
          {/* Step 1: Select PP Trade */}
          <div>
            <label className="mb-1.5 block text-xs font-semibold text-slate-600 dark:text-slate-300">
              1. 选择 Portfolio Performance 实盘成交（只读 MCP / XML）
            </label>
            {tradesQuery.isLoading ? (
              <div className="arb-panel p-4 text-xs text-slate-500">
                正在读取 PP 成交记录...
              </div>
            ) : tradesQuery.isError ? (
              <div className="rounded-lg border border-rose-200 bg-[#FCE8E6] p-3 text-xs text-[#E11D48] dark:border-rose-500/40 dark:bg-rose-950/30 dark:text-rose-200">
                {tradesQuery.error instanceof Error
                  ? tradesQuery.error.message
                  : "读取 PP 成交记录失败"}
              </div>
            ) : trades.length === 0 ? (
              <div className="arb-panel p-4 text-xs text-slate-500">
                当前账本未返回可绑定的实盘成交记录。
              </div>
            ) : (
              <select
                value={selectedTradeId}
                onChange={(e) => setSelectedTradeId(e.target.value)}
                className="arb-input font-mono text-xs"
                required
              >
                <option value="">-- 请选择一笔 PP 实盘成交 --</option>
                {trades.map((t) => {
                  const id = getTradeId(t);
                  const ticker = t.ticker ?? t.symbol ?? "?";
                  const action = t.action ?? t.type ?? "?";
                  const dt = t.entry_date ?? t.date ?? "";
                  const price = t.entry_price_usd ?? t.price;
                  const shares = t.shares;
                  return (
                    <option key={id} value={id}>
                      {dt} | {ticker} {action} | {fmtNum(shares, 4)} 股 @{" "}
                      {fmtUsd(price)} ({t.account_id ?? t.account_name ?? id})
                    </option>
                  );
                })}
              </select>
            )}
          </div>

          {/* Step 2: Select Arbitration Run */}
          <div>
            <label className="mb-1.5 block text-xs font-semibold text-slate-600 dark:text-slate-300">
              2. 选择对应的仲裁 / 体检记录
            </label>
            {runsQuery.isLoading ? (
              <div className="arb-panel p-4 text-xs text-slate-500">
                正在读取仲裁历史...
              </div>
            ) : (
              <select
                value={selectedRunId}
                onChange={(e) => setSelectedRunId(e.target.value)}
                className="arb-input font-mono text-xs"
                required
              >
                <option value="">-- 请选择仲裁记录 --</option>
                {runs.map((r) => (
                  <option key={r.run_id} value={r.run_id}>
                    {r.arb_tag ?? r.run_id.slice(0, 12)} |{" "}
                    {VALIDITY_LABELS[r.validity_status] ?? r.validity_status} |{" "}
                    {r.ticker ?? "?"} {r.action ?? "?"} →{" "}
                    {VERDICT_LABELS[r.final_verdict] ?? r.final_verdict} (
                    {r.created_at_utc.slice(0, 10)})
                  </option>
                ))}
              </select>
            )}
          </div>

          {bindMutation.isError && (
            <div className="rounded-lg border border-rose-200 bg-[#FCE8E6] p-3 text-xs text-[#E11D48] dark:border-rose-500/40 dark:bg-rose-950/30 dark:text-rose-200">
              {bindMutation.error instanceof Error
                ? bindMutation.error.message
                : "绑定失败"}
            </div>
          )}

          <div className="flex justify-end gap-2.5 border-t border-[#E2E8F0] pt-4 dark:border-[#1E293B]">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-[#E2E8F0] bg-white px-4 py-2 text-xs font-medium text-slate-600 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300 dark:hover:bg-slate-800"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={
                bindMutation.isPending || !selectedTradeId || !selectedRunId
              }
              className="rounded-lg bg-[#059669] px-4 py-2 text-xs font-semibold text-white transition-colors hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {bindMutation.isPending ? "正在绑定..." : "确认手动绑定"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
