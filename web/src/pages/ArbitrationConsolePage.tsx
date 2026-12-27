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
import { ACTION_LABELS, HORIZON_LABELS, MODE_LABELS } from "@/components/Badge";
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
        "美股/ETF 代码须为 1–12 位大写字母、数字、点号或连字符（如 NVDA、BRK.B）。"
      );
      return;
    }
    if (!accountId) {
      setValidationError("请先选择一个已配置的券商账户。");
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
            ? "拟下单金额（USD）必须大于 0。"
            : "拟下单股数必须大于 0。"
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
        <div className="fl-card p-5">
          <div className="mb-4 flex items-start justify-between gap-3 border-b border-[#E2E8F0] pb-4 dark:border-[#1E293B]">
            <div>
              <h1 className="text-base font-bold text-[#0F172A] dark:text-white">
                发起盲评交易仲裁
              </h1>
              <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                仅接收客观结构化参数，系统自动冻结 OpenBB 行情财报与 PP 只读账本快照。
              </p>
            </div>
            <Shield className="h-5 w-5 shrink-0 text-[#059669]" />
          </div>

          {/* Blind Review Guardrail Callout */}
          <div className="mb-5 flex items-start gap-2 rounded-lg border border-emerald-200 bg-[#E6F4EA] px-3 py-2.5 text-xs text-emerald-900 dark:border-emerald-500/25 dark:bg-emerald-950/25 dark:text-emerald-200">
            <ShieldOff className="mt-0.5 h-4 w-4 shrink-0 text-[#059669] dark:text-emerald-400" />
            <span>
              <strong>盲评输入隔离保障：</strong>
              裁决前数据结构层严格禁止填写双方立场、主观理由或自由文本，彻底防范模型迎合；事后复盘备注可在裁决卡片墙独立补充。
            </span>
          </div>

          <form onSubmit={handleSubmit} className="space-y-4">
            {/* Mode Segmented Toggle */}
            <div>
              <label className="mb-1.5 block text-xs font-semibold text-slate-600 dark:text-slate-300">
                运行模式
              </label>
              <div className="grid grid-cols-2 gap-1.5 rounded-lg border border-[#E2E8F0] bg-[#F1F5F9] p-1 dark:border-[#1E293B] dark:bg-[#0F172A]">
                {(["ARBITRATION", "SELF_AUDIT"] as ArbitrationMode[]).map(
                  (m) => (
                    <button
                      key={m}
                      type="button"
                      onClick={() => setMode(m)}
                      className={cn(
                        "rounded-md px-3 py-2 text-xs font-semibold transition-colors",
                        mode === m
                          ? m === "ARBITRATION"
                            ? "bg-[#059669] text-white shadow-sm"
                            : "bg-sky-600 text-white shadow-sm"
                          : "text-slate-600 hover:text-[#0F172A] dark:text-slate-400 dark:hover:text-slate-200"
                      )}
                    >
                      {MODE_LABELS[m]} ({m})
                    </button>
                  )
                )}
              </div>
              <p className="mt-1.5 text-[11px] text-slate-500 dark:text-slate-400">
                {mode === "ARBITRATION"
                  ? "正式双人分歧仲裁：计入本月 3 次配额，买侧强制应用 50% 半仓折价，同标的同向锁定 7 日防重刷。"
                  : "个人合规体检：不占月度配额、无半仓折价与周期锁；但近 7 日预检次数将在后续正式裁决卡顶部强制披露。"}
              </p>
            </div>

            {/* Account Selector */}
            <div>
              <label
                htmlFor="arb-account"
                className="mb-1.5 block text-xs font-semibold text-slate-600 dark:text-slate-300"
              >
                券商与账本账户
              </label>
              {accountsQuery.isLoading ? (
                <div className="arb-panel px-3 py-2 text-xs text-slate-500">
                  正在加载账户列表...
                </div>
              ) : accountsQuery.isError ? (
                <div className="rounded-lg border border-rose-200 bg-[#FCE8E6] px-3 py-2 text-xs text-[#E11D48] dark:border-rose-500/40 dark:bg-rose-950/30 dark:text-rose-200">
                  加载账户失败：
                  {accountsQuery.error instanceof Error
                    ? accountsQuery.error.message
                    : "未知错误"}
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
                    <option value="">暂无已配置账户</option>
                  )}
                  {accounts.map((acct) => (
                    <option key={acct.account_id} value={acct.account_id}>
                      {acct.account_id} ({acct.pp_account_name})
                    </option>
                  ))}
                </select>
              )}

              {selectedAccount && (
                <div className="mt-2 grid grid-cols-3 gap-2 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] px-3 py-2 text-[11px] text-slate-600 dark:border-[#1E293B] dark:bg-[#0F172A] dark:text-slate-300">
                  <div>
                    <span className="text-slate-400">单股上限：</span>
                    <span className="fl-num font-mono font-semibold text-[#0F172A] dark:text-slate-100">
                      {fmtPct(selectedAccount.max_single_position_pct, 1)}
                    </span>
                  </div>
                  <div>
                    <span className="text-slate-400">板块上限：</span>
                    <span className="fl-num font-mono font-semibold text-[#0F172A] dark:text-slate-100">
                      {fmtPct(selectedAccount.max_sector_pct, 1)}
                    </span>
                  </div>
                  <div>
                    <span className="text-slate-400">最小下单：</span>
                    <span className="fl-num font-mono font-semibold text-[#0F172A] dark:text-slate-100">
                      {fmtUsd(selectedAccount.min_order_notional_usd, 0)}
                    </span>
                  </div>
                  <div>
                    <span className="text-slate-400">碎股交易：</span>
                    <span className="font-semibold">
                      {selectedAccount.allow_fractional ? "支持" : "仅整股"}
                    </span>
                  </div>
                  <div>
                    <span className="text-slate-400">委托方式：</span>
                    <span className="font-semibold">
                      {selectedAccount.allow_market_order ? "市价/限价" : "仅限价"}
                    </span>
                  </div>
                  <div>
                    <span className="text-slate-400">做空权限：</span>
                    <span className="font-semibold">
                      {selectedAccount.allow_short ? "允许" : "禁止"}
                    </span>
                  </div>
                </div>
              )}
            </div>

            {/* Ticker & Horizon */}
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label
                  htmlFor="arb-ticker"
                  className="mb-1.5 block text-xs font-semibold text-slate-600 dark:text-slate-300"
                >
                  美股 / ETF 代码
                </label>
                <input
                  id="arb-ticker"
                  type="text"
                  value={ticker}
                  onChange={(e) => setTicker(e.target.value.toUpperCase())}
                  placeholder="例如：NVDA / MSFT"
                  maxLength={12}
                  autoComplete="off"
                  spellCheck={false}
                  className="arb-input font-mono uppercase"
                  required
                />
              </div>

              <div>
                <label className="mb-1.5 block text-xs font-semibold text-slate-600 dark:text-slate-300">
                  客观持有周期
                </label>
                <div className="grid grid-cols-2 gap-1 rounded-lg border border-[#E2E8F0] bg-[#F1F5F9] p-1 dark:border-[#1E293B] dark:bg-[#0F172A]">
                  {HORIZONS.map((h) => (
                    <button
                      key={h}
                      type="button"
                      onClick={() => setHorizon(h)}
                      className={cn(
                        "rounded-md py-1.5 text-xs font-semibold transition-colors",
                        horizon === h
                          ? "bg-white text-[#0F172A] shadow-sm dark:bg-slate-700 dark:text-white"
                          : "text-slate-500 hover:text-[#0F172A] dark:text-slate-400 dark:hover:text-slate-200"
                      )}
                      title={HORIZON_LABELS[h]}
                    >
                      {h === "CORE" ? "长期核心" : "短期波段"}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            {/* Action Selector */}
            <div>
              <label className="mb-1.5 block text-xs font-semibold text-slate-600 dark:text-slate-300">
                拟执行动作
              </label>
              <div className="grid grid-cols-5 gap-1.5">
                {ACTIONS.map((act) => {
                  const active = action === act;
                  const activeStyle =
                    act === "BUY" || act === "ADD"
                      ? "border-[#059669] bg-[#E6F4EA] text-[#059669] dark:border-emerald-500 dark:bg-emerald-500/20 dark:text-emerald-200"
                      : act === "TRIM" || act === "SELL"
                        ? "border-[#D97706] bg-[#FEF3C7] text-[#B45309] dark:border-amber-500 dark:bg-amber-500/20 dark:text-amber-200"
                        : "border-[#E11D48] bg-[#FCE8E6] text-[#E11D48] dark:border-rose-500 dark:bg-rose-500/20 dark:text-rose-200";
                  return (
                    <button
                      key={act}
                      type="button"
                      onClick={() => setAction(act)}
                      className={cn(
                        "rounded-lg border py-2 text-xs font-bold transition-colors",
                        active
                          ? activeStyle
                          : "border-[#E2E8F0] bg-white text-slate-600 hover:border-slate-300 hover:text-[#0F172A] dark:border-[#334155] dark:bg-[#0F172A] dark:text-slate-400 dark:hover:text-slate-200"
                      )}
                      title={ACTION_LABELS[act]}
                    >
                      <div>
                        {act === "BUY"
                          ? "买入"
                          : act === "ADD"
                            ? "加仓"
                            : act === "TRIM"
                              ? "减仓"
                              : act === "SELL"
                                ? "清仓"
                                : "做空"}
                      </div>
                      <div className="font-mono text-[10px] font-normal opacity-75">
                        {act}
                      </div>
                    </button>
                  );
                })}
              </div>
              {action === "SHORT" && (
                <p className="mt-1.5 text-[11px] font-medium text-[#E11D48] dark:text-rose-400">
                  做空（SHORT）将由前置硬门禁无条件拦截（0 LLM 调用）。
                </p>
              )}
              {(action === "TRIM" || action === "SELL") && (
                <p className="mt-1.5 text-[11px] font-medium text-[#B45309] dark:text-amber-300">
                  卖出/减仓动作自动豁免负盈利、财报窗口、追高与半仓折价限制，确保逃生通道畅通。
                </p>
              )}
            </div>

            {/* Optional Mutually-Exclusive Sizing */}
            <div>
              <label className="mb-1.5 block text-xs font-semibold text-slate-600 dark:text-slate-300">
                可选拟下单规模（二选一，留空则由风控自动测算合规上限）
              </label>
              <div className="grid grid-cols-3 gap-2">
                {(
                  [
                    { id: "NONE", label: "不指定" },
                    { id: "NOTIONAL", label: "按金额 (USD)" },
                    { id: "SHARES", label: "按股数" },
                  ] as const
                ).map((opt) => (
                  <label
                    key={opt.id}
                    className={cn(
                      "flex cursor-pointer items-center justify-center gap-1.5 rounded-lg border px-2 py-2 text-xs font-medium transition-colors",
                      sizingMode === opt.id
                        ? "border-[#059669] bg-[#E6F4EA] text-[#059669] dark:border-emerald-500/60 dark:bg-emerald-500/15 dark:text-emerald-200"
                        : "border-[#E2E8F0] bg-white text-slate-600 hover:text-[#0F172A] dark:border-[#334155] dark:bg-[#0F172A] dark:text-slate-400 dark:hover:text-slate-200"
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
                        ? "例如：5000.00"
                        : "例如：25"
                    }
                    className="arb-input font-mono"
                    required
                  />
                </div>
              )}
            </div>

            {(validationError || submitMutation.isError) && (
              <div className="flex items-start gap-2 rounded-lg border border-rose-200 bg-[#FCE8E6] px-3 py-2.5 text-xs text-[#E11D48] dark:border-rose-500/40 dark:bg-rose-950/35 dark:text-rose-200">
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                <span>
                  {validationError ??
                    (submitMutation.error instanceof Error
                      ? submitMutation.error.message
                      : "提交仲裁请求失败")}
                </span>
              </div>
            )}

            <button
              type="submit"
              disabled={submitMutation.isPending || accounts.length === 0}
              className="flex w-full items-center justify-center gap-2 rounded-lg bg-[#059669] px-4 py-2.5 text-sm font-semibold text-white shadow-sm transition-colors hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {submitMutation.isPending ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" />
                  正在执行硬门禁与异构双模型盲裁...
                </>
              ) : (
                <>
                  <Play className="h-4 w-4" />
                  启动盲评仲裁
                </>
              )}
            </button>
          </form>
        </div>
      </section>

      {/* Right Column: Immediate Result Card */}
      <section className="xl:col-span-7">
        {submitMutation.isPending ? (
          <div className="fl-card flex min-h-[420px] flex-col items-center justify-center gap-3 p-8 text-center">
            <Loader2 className="h-8 w-8 animate-spin text-[#059669]" />
            <div className="text-sm font-semibold text-[#0F172A] dark:text-white">
              正在冻结证据包并执行异构双模型仲裁
            </div>
            <p className="max-w-md text-xs text-slate-500 dark:text-slate-400">
              依次运行：前置硬规则门禁 → 一层账户风控验算 → 1 轮异构多空对抗反驳 → 双厂商并发低温盲裁 → 纯代码确定性仲裁与水印卡片渲染。
            </p>
          </div>
        ) : latestResult ? (
          <VerdictDetailCard
            run={latestResult}
            onOpenNotes={(r) => setNotesTarget(r)}
          />
        ) : (
          <div className="fl-card flex min-h-[420px] flex-col items-center justify-center gap-2.5 p-8 text-center">
            <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-[#E6F4EA] text-[#059669] dark:bg-emerald-950/60 dark:text-emerald-300">
              <Shield className="h-6 w-6" />
            </div>
            <div className="text-sm font-semibold text-[#0F172A] dark:text-slate-200">
              等待提交盲评仲裁请求
            </div>
            <p className="max-w-md text-xs leading-relaxed text-slate-500 dark:text-slate-400">
              在左侧填写客观交易参数并点击“启动盲评仲裁”。生成的 7 区块极简裁决卡、合规仓位上限、三大致命风险与防篡改哈希水印将立即呈现在此区域。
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
