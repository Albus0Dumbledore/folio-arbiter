import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link2, X } from "lucide-react";
import { api } from "@/api/client";
import type { PPTradeItem } from "@/api/types";
import { fmtNum, fmtUsd } from "@/lib/format";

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
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/65 p-4 backdrop-blur-xs">
      <div className="arb-card w-full max-w-2xl overflow-hidden">
        <div className="flex items-center justify-between border-b border-[#1E293B] bg-[#0F172A] px-5 py-4">
          <div className="flex items-center gap-2">
            <Link2 className="h-4 w-4 text-emerald-400" />
            <h3 className="text-sm font-bold text-white">
              Bind Portfolio Performance Trade to Arbitration Run
            </h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4 p-5">
          {/* Step 1: Select PP Trade */}
          <div>
            <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wider text-slate-400">
              1. Portfolio Performance Trade (Read-Only MCP / XML)
            </label>
            {tradesQuery.isLoading ? (
              <div className="arb-panel p-4 text-xs text-slate-400">
                Loading PP trades...
              </div>
            ) : tradesQuery.isError ? (
              <div className="rounded-lg border border-rose-500/40 bg-rose-950/30 p-3 text-xs text-rose-200">
                {tradesQuery.error instanceof Error
                  ? tradesQuery.error.message
                  : "Failed to load PP trades"}
              </div>
            ) : trades.length === 0 ? (
              <div className="arb-panel p-4 text-xs text-slate-500">
                No PP trades returned from ledger provider.
              </div>
            ) : (
              <select
                value={selectedTradeId}
                onChange={(e) => setSelectedTradeId(e.target.value)}
                className="arb-input font-mono text-xs"
                required
              >
                <option value="">-- Select PP Trade --</option>
                {trades.map((t) => {
                  const id = getTradeId(t);
                  const ticker = t.ticker ?? t.symbol ?? "?";
                  const action = t.action ?? t.type ?? "?";
                  const dt = t.entry_date ?? t.date ?? "";
                  const price = t.entry_price_usd ?? t.price;
                  const shares = t.shares;
                  return (
                    <option key={id} value={id}>
                      {dt} | {ticker} {action} | {fmtNum(shares, 4)} sh @{" "}
                      {fmtUsd(price)} ({t.account_id ?? t.account_name ?? id})
                    </option>
                  );
                })}
              </select>
            )}
          </div>

          {/* Step 2: Select Arbitration Run */}
          <div>
            <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wider text-slate-400">
              2. Target Arbitration / Self-Audit Run
            </label>
            {runsQuery.isLoading ? (
              <div className="arb-panel p-4 text-xs text-slate-400">
                Loading arbitration runs...
              </div>
            ) : (
              <select
                value={selectedRunId}
                onChange={(e) => setSelectedRunId(e.target.value)}
                className="arb-input font-mono text-xs"
                required
              >
                <option value="">-- Select Arbitration Run --</option>
                {runs.map((r) => (
                  <option key={r.run_id} value={r.run_id}>
                    {r.arb_tag ?? r.run_id.slice(0, 12)} | {r.validity_status} |{" "}
                    {r.ticker ?? "?"} {r.action ?? "?"} → {r.final_verdict} (
                    {r.created_at_utc.slice(0, 10)})
                  </option>
                ))}
              </select>
            )}
          </div>

          {bindMutation.isError && (
            <div className="rounded-lg border border-rose-500/40 bg-rose-950/30 p-3 text-xs text-rose-200">
              {bindMutation.error instanceof Error
                ? bindMutation.error.message
                : "Binding failed"}
            </div>
          )}

          <div className="flex justify-end gap-2.5 border-t border-[#1E293B] pt-4">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-slate-700 px-4 py-2 text-xs font-medium text-slate-300 hover:bg-slate-800"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={
                bindMutation.isPending || !selectedTradeId || !selectedRunId
              }
              className="rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white transition-colors hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {bindMutation.isPending ? "Binding..." : "Confirm Manual Binding"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
