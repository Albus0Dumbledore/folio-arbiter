import React, { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  Loader2,
  Play,
  Shield,
  ShieldOff,
} from "lucide-react";
import { api } from "@/api/client";
import type {
  ArbitrationMode,
  ArbitrationRunView,
  ArbitrationSubmitPayload,
  TradeAction,
  TradeHorizon,
} from "@/api/types";
import { PostVerdictNotesDrawer } from "@/components/PostVerdictNotesDrawer";
import { VerdictDetailCard } from "@/components/VerdictDetailCard";
import { cn, fmtPct, fmtUsd } from "@/lib/format";

type SizingMode = "NONE" | "NOTIONAL" | "SHARES";

const ACTIONS: TradeAction[] = ["BUY", "ADD", "TRIM", "SELL", "SHORT"];
const HORIZONS: TradeHorizon[] = ["CORE", "SWING"];
const TICKER_RE = /^[A-Z0-9.\-]{1,12}$/;

export function ArbitrationConsolePage() {
  const queryClient = useQueryClient();

  const [mode, setMode] = useState<ArbitrationMode>("ARBITRATION");
  const [accountId, setAccountId] = useState("");
  const [ticker, setTicker] = useState("");
  const [action, setAction] = useState<TradeAction>("BUY");
  const [horizon, setHorizon] = useState<TradeHorizon>("SWING");
  const [sizingMode, setSizingMode] = useState<SizingMode>("NONE");
  const [sizingValue, setSizingValue] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);

  const [latestResult, setLatestResult] = useState<ArbitrationRunView | null>(
    null
  );
  const [notesTarget, setNotesTarget] = useState<ArbitrationRunView | null>(
    null
  );

  const accountsQuery = useQuery({
    queryKey: ["accounts"],
    queryFn: api.listAccounts,
  });

  const accounts = accountsQuery.data ?? [];

  useEffect(() => {
    if (!accountId && accounts.length > 0) {
      setAccountId(accounts[0].account_id);
    }
  }, [accountId, accounts]);

  const selectedAccount = accounts.find((a) => a.account_id === accountId);

  const submitMutation = useMutation({
    mutationFn: (payload: ArbitrationSubmitPayload) =>
      api.submitArbitration(payload),
    onSuccess: (res) => {
      setLatestResult(res);
      queryClient.invalidateQueries({ queryKey: ["arbitrations"] });
      queryClient.invalidateQueries({ queryKey: ["health"] });
      queryClient.invalidateQueries({ queryKey: ["attributions", "summary"] });
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setValidationError(null);

    const normalizedTicker = ticker.trim().toUpperCase();
    if (!TICKER_RE.test(normalizedTicker)) {
      setValidationError(
        "Ticker must be 1-12 uppercase alphanumeric characters (A-Z, 0-9, ., -)."
      );
      return;
    }
    if (!accountId) {
      setValidationError("Please select a configured account.");
      return;
    }

    const payload: ArbitrationSubmitPayload = {
      mode,
      account_id: accountId,
      ticker: normalizedTicker,
      action,
      horizon,
    };

    if (sizingMode !== "NONE") {
      const parsed = Number(sizingValue);
      if (!sizingValue.trim() || !Number.isFinite(parsed) || parsed <= 0) {
        setValidationError(
          sizingMode === "NOTIONAL"
            ? "Proposed Notional USD must be greater than 0."
            : "Proposed Shares must be greater than 0."
        );
        return;
      }
      if (sizingMode === "NOTIONAL") {
        payload.proposed_notional_usd = sizingValue.trim();
      } else {
        payload.proposed_shares = sizingValue.trim();
      }
    }

    submitMutation.mutate(payload);
  };

  return (
    <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
      {/* Left Column: Strictly Structured Blind Submission Form */}
      <section className="xl:col-span-5">
        <div className="arb-card p-5">
          <div className="mb-4 flex items-start justify-between gap-3 border-b border-[#1E293B] pb-4">
            <div>
              <h1 className="text-base font-bold text-white">
                Blind Arbitration Console
              </h1>
              <p className="mt-0.5 text-xs text-slate-400">
                Strictly structured parameters only. Evidence is frozen from
                read-only OpenBB &amp; PP ledgers.
              </p>
            </div>
            <Shield className="h-5 w-5 shrink-0 text-emerald-400" />
          </div>

          {/* Blind Review Guardrail Callout */}
          <div className="mb-5 flex items-start gap-2 rounded-lg border border-emerald-500/25 bg-emerald-950/20 px-3 py-2.5 text-xs text-emerald-200">
            <ShieldOff className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
            <span>
              <strong>Blind-Review Isolation:</strong> Free-text rationale and
              thesis fields are structurally prohibited before verdict.
              Post-decision notes are isolated to the Verdict Card Wall.
            </span>
          </div>

          <form onSubmit={handleSubmit} className="space-y-4">
            {/* Mode Segmented Toggle */}
            <div>
              <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wider text-slate-400">
                Arbitration Mode
              </label>
              <div className="grid grid-cols-2 gap-2 rounded-lg border border-[#1E293B] bg-[#0F172A] p-1">
                {(["ARBITRATION", "SELF_AUDIT"] as ArbitrationMode[]).map(
                  (m) => (
                    <button
                      key={m}
                      type="button"
                      onClick={() => setMode(m)}
                      className={cn(
                        "rounded-md px-3 py-2 font-mono text-xs font-semibold transition-colors",
                        mode === m
                          ? m === "ARBITRATION"
                            ? "bg-emerald-600 text-white"
                            : "bg-sky-600 text-white"
                          : "text-slate-400 hover:text-slate-200"
                      )}
                    >
                      {m}
                    </button>
                  )
                )}
              </div>
              <p className="mt-1.5 text-[11px] text-slate-400">
                {mode === "ARBITRATION"
                  ? "Official verdict: consumes 1/3 monthly quota, applies 50% buy-side cap discount, locks ticker for 7 days."
                  : "Self-audit: exempt from monthly quota & 50% discount, no lock, disclosed on subsequent 7-day official runs."}
              </p>
            </div>

            {/* Account Selector */}
            <div>
              <label
                htmlFor="arb-account"
                className="mb-1.5 block text-xs font-semibold uppercase tracking-wider text-slate-400"
              >
                Account Profile
              </label>
              {accountsQuery.isLoading ? (
                <div className="arb-panel px-3 py-2 text-xs text-slate-400">
                  Loading accounts from /api/v1/accounts...
                </div>
              ) : accountsQuery.isError ? (
                <div className="rounded-lg border border-rose-500/40 bg-rose-950/30 px-3 py-2 text-xs text-rose-200">
                  Failed to load accounts:{" "}
                  {accountsQuery.error instanceof Error
                    ? accountsQuery.error.message
                    : "Unknown error"}
                </div>
              ) : (
                <select
                  id="arb-account"
                  value={accountId}
                  onChange={(e) => setAccountId(e.target.value)}
                  className="arb-input font-mono text-xs"
                  required
                >
                  {accounts.length === 0 && (
                    <option value="">No configured accounts</option>
                  )}
                  {accounts.map((acct) => (
                    <option key={acct.account_id} value={acct.account_id}>
                      {acct.account_id} ({acct.pp_account_name})
                    </option>
                  ))}
                </select>
              )}

              {selectedAccount && (
                <div className="mt-2 grid grid-cols-3 gap-2 rounded-lg border border-[#1E293B] bg-[#0F172A] px-3 py-2 font-mono text-[11px] text-slate-300">
                  <div>
                    <span className="text-slate-500">Pos Cap:</span>{" "}
                    {fmtPct(selectedAccount.max_single_position_pct, 1)}
                  </div>
                  <div>
                    <span className="text-slate-500">Sector:</span>{" "}
                    {fmtPct(selectedAccount.max_sector_pct, 1)}
                  </div>
                  <div>
                    <span className="text-slate-500">Min:</span>{" "}
                    {fmtUsd(selectedAccount.min_order_notional_usd, 0)}
                  </div>
                  <div>
                    <span className="text-slate-500">Frac:</span>{" "}
                    {selectedAccount.allow_fractional ? "YES" : "NO"}
                  </div>
                  <div>
                    <span className="text-slate-500">Order:</span>{" "}
                    {selectedAccount.allow_market_order ? "MKT/LMT" : "LIMIT_ONLY"}
                  </div>
                  <div>
                    <span className="text-slate-500">Short:</span>{" "}
                    {selectedAccount.allow_short ? "YES" : "NO"}
                  </div>
                </div>
              )}
            </div>

            {/* Ticker & Horizon */}
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label
                  htmlFor="arb-ticker"
                  className="mb-1.5 block text-xs font-semibold uppercase tracking-wider text-slate-400"
                >
                  Ticker Symbol
                </label>
                <input
                  id="arb-ticker"
                  type="text"
                  value={ticker}
                  onChange={(e) => setTicker(e.target.value.toUpperCase())}
                  placeholder="NVDA"
                  maxLength={12}
                  autoComplete="off"
                  spellCheck={false}
                  className="arb-input font-mono uppercase"
                  required
                />
              </div>

              <div>
                <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wider text-slate-400">
                  Horizon
                </label>
                <div className="grid grid-cols-2 gap-1.5 rounded-lg border border-[#1E293B] bg-[#0F172A] p-1">
                  {HORIZONS.map((h) => (
                    <button
                      key={h}
                      type="button"
                      onClick={() => setHorizon(h)}
                      className={cn(
                        "rounded-md py-1.5 font-mono text-xs font-semibold transition-colors",
                        horizon === h
                          ? "bg-slate-700 text-white"
                          : "text-slate-400 hover:text-slate-200"
                      )}
                    >
                      {h}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            {/* Action Selector */}
            <div>
              <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wider text-slate-400">
                Action
              </label>
              <div className="grid grid-cols-5 gap-1.5">
                {ACTIONS.map((act) => {
                  const active = action === act;
                  const activeStyle =
                    act === "BUY" || act === "ADD"
                      ? "border-emerald-500 bg-emerald-500/20 text-emerald-200"
                      : act === "TRIM" || act === "SELL"
                        ? "border-amber-500 bg-amber-500/20 text-amber-200"
                        : "border-rose-500 bg-rose-500/20 text-rose-200";
                  return (
                    <button
                      key={act}
                      type="button"
                      onClick={() => setAction(act)}
                      className={cn(
                        "rounded-lg border py-2 font-mono text-xs font-bold transition-colors",
                        active
                          ? activeStyle
                          : "border-[#334155] bg-[#0F172A] text-slate-400 hover:border-slate-500 hover:text-slate-200"
                      )}
                    >
                      {act}
                    </button>
                  );
                })}
              </div>
              {action === "SHORT" && (
                <p className="mt-1.5 font-mono text-[11px] text-rose-400">
                  SHORT is unconditionally blocked by Fail-Closed Gate (0 LLM
                  calls).
                </p>
              )}
              {(action === "TRIM" || action === "SELL") && (
                <p className="mt-1.5 font-mono text-[11px] text-amber-300">
                  Exit actions are exempt from buy-side filters &amp; 50%
                  discount.
                </p>
              )}
            </div>

            {/* Optional Mutually-Exclusive Sizing */}
            <div>
              <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wider text-slate-400">
                Optional Proposed Sizing
              </label>
              <div className="grid grid-cols-3 gap-2">
                {(
                  [
                    { id: "NONE", label: "None" },
                    { id: "NOTIONAL", label: "Notional USD" },
                    { id: "SHARES", label: "Shares" },
                  ] as const
                ).map((opt) => (
                  <label
                    key={opt.id}
                    className={cn(
                      "flex cursor-pointer items-center justify-center gap-1.5 rounded-lg border px-2 py-2 text-xs font-medium transition-colors",
                      sizingMode === opt.id
                        ? "border-emerald-500/60 bg-emerald-500/15 text-emerald-200"
                        : "border-[#334155] bg-[#0F172A] text-slate-400 hover:text-slate-200"
                    )}
                  >
                    <input
                      type="radio"
                      name="sizingMode"
                      value={opt.id}
                      checked={sizingMode === opt.id}
                      onChange={() => {
                        setSizingMode(opt.id);
                        setSizingValue("");
                      }}
                      className="sr-only"
                    />
                    {opt.label}
                  </label>
                ))}
              </div>

              {sizingMode !== "NONE" && (
                <div className="mt-2">
                  <input
                    type="number"
                    step={sizingMode === "NOTIONAL" ? "0.01" : "0.0001"}
                    min="0"
                    value={sizingValue}
                    onChange={(e) => setSizingValue(e.target.value)}
                    placeholder={
                      sizingMode === "NOTIONAL"
                        ? "e.g. 5000.00"
                        : "e.g. 25"
                    }
                    className="arb-input font-mono"
                    required
                  />
                </div>
              )}
            </div>

            {(validationError || submitMutation.isError) && (
              <div className="flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-950/35 px-3 py-2.5 text-xs text-rose-200">
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
                <span>
                  {validationError ??
                    (submitMutation.error instanceof Error
                      ? submitMutation.error.message
                      : "Arbitration request failed")}
                </span>
              </div>
            )}

            <button
              type="submit"
              disabled={submitMutation.isPending || accounts.length === 0}
              className="flex w-full items-center justify-center gap-2 rounded-lg bg-emerald-600 px-4 py-2.5 text-sm font-semibold text-white transition-colors hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {submitMutation.isPending ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" />
                  Running Gate &amp; Dual-Model Panel...
                </>
              ) : (
                <>
                  <Play className="h-4 w-4" />
                  Execute Blind Arbitration
                </>
              )}
            </button>
          </form>
        </div>
      </section>

      {/* Right Column: Immediate Result Card */}
      <section className="xl:col-span-7">
        {submitMutation.isPending ? (
          <div className="arb-card flex min-h-[380px] flex-col items-center justify-center gap-3 p-8 text-center">
            <Loader2 className="h-8 w-8 animate-spin text-emerald-400" />
            <div className="text-sm font-semibold text-white">
              Freezing EvidenceBundle &amp; Running Heterogeneous Arbitration
            </div>
            <p className="max-w-md text-xs text-slate-400">
              Executing Deterministic Gate, Layer-1 Account Risk Check,
              anonymized Bull/Bear rebuttal, and parallel blind judge consensus.
            </p>
          </div>
        ) : latestResult ? (
          <VerdictDetailCard
            run={latestResult}
            onOpenNotes={(r) => setNotesTarget(r)}
          />
        ) : (
          <div className="arb-card flex min-h-[380px] flex-col items-center justify-center gap-2 p-8 text-center">
            <Shield className="h-9 w-9 text-slate-600" />
            <div className="text-sm font-semibold text-slate-300">
              Awaiting Blind Arbitration Submission
            </div>
            <p className="max-w-md text-xs text-slate-500">
              Submit a structured request on the left. The resulting 7-block
              Verdict Card, execution caps, and tamper-evident hashes will
              render here immediately.
            </p>
          </div>
        )}
      </section>

      <PostVerdictNotesDrawer
        run={notesTarget}
        onClose={() => setNotesTarget(null)}
      />
    </div>
  );
}
