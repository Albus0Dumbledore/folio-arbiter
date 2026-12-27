import React, { useEffect, useState } from "react";
import {
  BrowserRouter,
  NavLink,
  Navigate,
  Route,
  Routes,
  useLocation,
} from "react-router-dom";
import {
  QueryClient,
  QueryClientProvider,
  useQuery,
} from "@tanstack/react-query";
import {
  Activity,
  BarChart3,
  Layers,
  Moon,
  Scale,
  ShieldCheck,
  Sun,
} from "lucide-react";
import { api } from "@/api/client";
import { cn } from "@/lib/format";
import { ArbitrationConsolePage } from "@/pages/ArbitrationConsolePage";
import { AttributionPage } from "@/pages/AttributionPage";
import { VerdictWallPage } from "@/pages/VerdictWallPage";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 15_000,
      refetchOnWindowFocus: false,
    },
  },
});

type ThemeMode = "light" | "dark";

interface NavItem {
  to: string;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
}

const ARBITRATION_NAV: NavItem[] = [
  { to: "/arbitrate", label: "发起盲评仲裁", icon: Scale },
  { to: "/verdicts", label: "裁决卡片墙", icon: Layers },
];

const ATTRIBUTION_NAV: NavItem[] = [
  { to: "/attribution", label: "绩效归因与反事实", icon: BarChart3 },
];

const ROUTE_BREADCRUMBS: Record<string, [string, string]> = {
  "/arbitrate": ["交易仲裁", "发起盲评仲裁"],
  "/verdicts": ["交易仲裁", "裁决卡片墙"],
  "/attribution": ["复盘归因", "绩效归因与反事实"],
};

function useThemeMode(): [ThemeMode, (mode: ThemeMode) => void] {
  const [theme, setThemeState] = useState<ThemeMode>(() => {
    if (typeof window === "undefined") return "light";
    const saved = window.localStorage.getItem("folio-arbiter-theme");
    return saved === "dark" ? "dark" : "light";
  });

  useEffect(() => {
    const root = document.documentElement;
    if (theme === "dark") {
      root.classList.add("dark");
    } else {
      root.classList.remove("dark");
    }
    window.localStorage.setItem("folio-arbiter-theme", theme);
  }, [theme]);

  return [theme, setThemeState];
}

function ConsoleShell() {
  const location = useLocation();
  const [theme, setTheme] = useThemeMode();

  const healthQuery = useQuery({
    queryKey: ["health"],
    queryFn: api.health,
    retry: false,
    refetchInterval: 30_000,
  });

  const health = healthQuery.data;
  const isHealthy = health?.status === "ok" || health?.status === "healthy";

  const basePath = Object.keys(ROUTE_BREADCRUMBS).find((k) =>
    location.pathname.startsWith(k)
  );
  const [groupTitle, pageTitle] = basePath
    ? ROUTE_BREADCRUMBS[basePath]
    : ["交易仲裁", "发起盲评仲裁"];

  const renderGroup = (title: string, items: NavItem[]) => (
    <div className="mt-5 first:mt-2">
      <p className="px-3 text-[11px] font-medium tracking-wide text-slate-400 dark:text-slate-500">
        {title}
      </p>
      <nav className="mt-1.5 space-y-0.5">
        {items.map((item) => {
          const Icon = item.icon;
          return (
            <NavLink
              key={item.to}
              to={item.to}
              className={({ isActive }) =>
                cn(
                  "flex items-center gap-2.5 rounded-lg px-3 py-2 text-[13px] font-medium transition-colors",
                  isActive
                    ? "bg-[#E6F4EA] text-[#059669] dark:bg-emerald-950/60 dark:text-emerald-300"
                    : "text-slate-600 hover:bg-slate-100/70 hover:text-slate-900 dark:text-slate-400 dark:hover:bg-slate-800/70 dark:hover:text-slate-100"
                )
              }
            >
              <Icon className="h-4 w-4 shrink-0" />
              <span>{item.label}</span>
            </NavLink>
          );
        })}
      </nav>
    </div>
  );

  return (
    <div className="flex min-h-screen bg-[#F8FAFC] text-[#0F172A] dark:bg-[#0B1120] dark:text-[#F1F5F9]">
      {/* Fixed Left Sidebar (Aligned with FolioLab AppShell) */}
      <aside className="sticky top-0 flex h-screen w-[228px] shrink-0 flex-col border-r border-[#E2E8F0] bg-white px-3 py-4 dark:border-[#1E293B] dark:bg-[#111827]">
        {/* Brand Logo */}
        <div className="flex items-center gap-2.5 px-2 pb-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-[#059669] text-white shadow-sm">
            <ShieldCheck className="h-5 w-5" />
          </div>
          <div>
            <div className="text-sm font-bold leading-tight text-[#0F172A] dark:text-white">
              FolioArbiter
            </div>
            <div className="text-[11px] text-slate-400">AI 交易仲裁工作台</div>
          </div>
        </div>

        {/* Navigation Groups */}
        <div className="flex-1 overflow-y-auto pr-0.5">
          {renderGroup("交易仲裁", ARBITRATION_NAV)}
          {renderGroup("复盘归因", ATTRIBUTION_NAV)}

          {/* Active Heterogeneous Models Summary */}
          {health?.model_a && health?.model_b && (
            <div className="mt-6 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3 dark:border-[#1E293B] dark:bg-[#0F172A]">
              <p className="text-[10px] font-semibold tracking-wide text-slate-400 dark:text-slate-500">
                当前异构双模型
              </p>
              <div className="mt-1.5 space-y-1 font-mono text-[11px] text-slate-600 dark:text-slate-300">
                <div className="truncate" title={health.model_a}>
                  A · {health.model_a}
                </div>
                <div className="truncate" title={health.model_b}>
                  B · {health.model_b}
                </div>
              </div>
            </div>
          )}
        </div>

        {/* Bottom Motto (Aligned with FolioLab) */}
        <div className="mt-3 border-t border-slate-100 px-2 pt-3 dark:border-slate-800">
          <p className="text-[12px] leading-relaxed text-slate-400 dark:text-slate-500">
            先守底线，再求收益。仅作决策辅助，严禁自动下单。
          </p>
        </div>
      </aside>

      {/* Right Main Column */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* Top Toolbar (Aligned with FolioLab h-14 Header) */}
        <header className="sticky top-0 z-30 flex h-14 items-center justify-between border-b border-[#E2E8F0] bg-white/90 px-6 backdrop-blur dark:border-[#1E293B] dark:bg-[#111827]/90">
          <div className="flex items-center gap-2 text-sm">
            <span className="text-slate-400">{groupTitle}</span>
            <span className="text-slate-300 dark:text-slate-600">/</span>
            <span className="font-semibold text-[#0F172A] dark:text-white">
              {pageTitle}
            </span>
          </div>

          <div className="flex items-center gap-2.5">
            {health?.monthly_official_used !== undefined && (
              <span className="fl-num rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] px-2.5 py-1 text-xs font-medium text-slate-600 dark:border-[#1E293B] dark:bg-[#0F172A] dark:text-slate-300">
                本月正式配额：{health.monthly_official_used}/
                {health.monthly_official_limit ?? 3}
              </span>
            )}

            {health?.chain_ok !== undefined && (
              <span
                className={cn(
                  "rounded-lg px-2.5 py-1 text-xs font-semibold",
                  health.chain_ok
                    ? "bg-[#E6F4EA] text-[#059669] dark:bg-emerald-950/60 dark:text-emerald-300"
                    : "bg-[#FCE8E6] text-[#E11D48] dark:bg-rose-950/60 dark:text-rose-300"
                )}
              >
                {health.chain_ok ? "哈希链完整" : "哈希链异常"}
              </span>
            )}

            <div
              className={cn(
                "inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold",
                healthQuery.isLoading
                  ? "bg-slate-100 text-slate-500 dark:bg-slate-800 dark:text-slate-400"
                  : isHealthy
                    ? "bg-[#E6F4EA] text-[#059669] dark:bg-emerald-950/60 dark:text-emerald-300"
                    : "bg-[#FCE8E6] text-[#E11D48] dark:bg-rose-950/60 dark:text-rose-300"
              )}
            >
              <Activity className="h-3.5 w-3.5" />
              <span>
                {healthQuery.isLoading
                  ? "检测服务中..."
                  : isHealthy
                    ? "本地服务在线"
                    : "本地服务离线"}
              </span>
            </div>

            {/* Light / Dark Mode Switch (Identical to FolioLab) */}
            <div className="inline-flex items-center rounded-lg border border-[#E2E8F0] bg-[#F1F5F9] p-0.5 dark:border-slate-700 dark:bg-slate-800">
              <button
                type="button"
                onClick={() => setTheme("light")}
                className={cn(
                  "rounded-md p-1.5 transition-colors",
                  theme === "light"
                    ? "bg-white text-[#0F172A] shadow-sm"
                    : "text-slate-400 hover:text-slate-600"
                )}
                title="浅色模式"
                aria-label="浅色模式"
              >
                <Sun className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                onClick={() => setTheme("dark")}
                className={cn(
                  "rounded-md p-1.5 transition-colors",
                  theme === "dark"
                    ? "bg-slate-900 text-amber-300 shadow-sm"
                    : "text-slate-400 hover:text-slate-600"
                )}
                title="深色模式"
                aria-label="深色模式"
              >
                <Moon className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        </header>

        {/* Ledger / Service Connectivity Notice */}
        {health && health.pp_mcp_ok === false && health.ledger_warning && (
          <div className="border-b border-amber-200 bg-[#FEF3C7] px-6 py-2 text-xs text-[#92400E] dark:border-amber-900/60 dark:bg-amber-950/50 dark:text-amber-200">
            <strong>Portfolio Performance 账本连接提示：</strong>
            {health.ledger_warning}（请确认桌面端已开启 MCP 服务且账户名称与配置一致）。
          </div>
        )}

        {/* Page Body */}
        <main className="mx-auto w-full max-w-[1440px] flex-1 p-6">
          <Routes>
            <Route path="/" element={<Navigate to="/arbitrate" replace />} />
            <Route path="/arbitrate" element={<ArbitrationConsolePage />} />
            <Route path="/verdicts" element={<VerdictWallPage />} />
            <Route path="/attribution" element={<AttributionPage />} />
            <Route path="*" element={<Navigate to="/arbitrate" replace />} />
          </Routes>
        </main>
      </div>
    </div>
  );
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <ConsoleShell />
      </BrowserRouter>
    </QueryClientProvider>
  );
}

export default App;
