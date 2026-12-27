import {
  BrowserRouter,
  NavLink,
  Navigate,
  Route,
  Routes,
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
  Scale,
  ShieldCheck,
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

function ConsoleShell() {
  const healthQuery = useQuery({
    queryKey: ["health"],
    queryFn: api.health,
    retry: false,
    refetchInterval: 30_000,
  });

  const health = healthQuery.data;
  const isHealthy = health?.status === "ok" || health?.status === "healthy";

  const navItems = [
    {
      to: "/arbitrate",
      label: "Blind Arbitration",
      icon: Scale,
    },
    {
      to: "/verdicts",
      label: "Verdict Card Wall",
      icon: Layers,
    },
    {
      to: "/attribution",
      label: "Attribution & Counterfactuals",
      icon: BarChart3,
    },
  ];

  return (
    <div className="min-h-screen bg-[#0B1120] text-[#F1F5F9]">
      {/* Top Bar */}
      <header className="sticky top-0 z-30 border-b border-[#1E293B] bg-[#111827]/95 backdrop-blur">
        <div className="mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-4 px-5 py-3">
          {/* Brand + Nav */}
          <div className="flex flex-wrap items-center gap-6">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-emerald-600 text-white shadow-sm">
                <ShieldCheck className="h-5 w-5" />
              </div>
              <div>
                <div className="text-sm font-bold tracking-tight text-white">
                  FolioArbiter
                </div>
                <div className="font-mono text-[10px] text-slate-400">
                  Blind AI Arbitration Console
                </div>
              </div>
            </div>

            <nav className="flex items-center gap-1 rounded-lg border border-[#1E293B] bg-[#0B1120] p-1">
              {navItems.map((item) => {
                const Icon = item.icon;
                return (
                  <NavLink
                    key={item.to}
                    to={item.to}
                    className={({ isActive }) =>
                      cn(
                        "inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition-colors",
                        isActive
                          ? "bg-emerald-600/20 text-emerald-300 ring-1 ring-emerald-500/40"
                          : "text-slate-400 hover:bg-slate-800/70 hover:text-slate-100"
                      )
                    }
                  >
                    <Icon className="h-3.5 w-3.5" />
                    <span>{item.label}</span>
                  </NavLink>
                );
              })}
            </nav>
          </div>

          {/* Live Health & Quota Status */}
          <div className="flex flex-wrap items-center gap-2.5">
            {health?.monthly_official_used !== undefined && (
              <span className="rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1 font-mono text-[11px] text-slate-300">
                Quota: {health.monthly_official_used}/
                {health.monthly_official_limit ?? 3}
              </span>
            )}

            {health?.chain_ok !== undefined && (
              <span
                className={cn(
                  "rounded-md border px-2.5 py-1 font-mono text-[11px] font-semibold",
                  health.chain_ok
                    ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                    : "border-rose-500/40 bg-rose-500/15 text-rose-300"
                )}
              >
                {health.chain_ok ? "HASH CHAIN OK" : "CHAIN BROKEN"}
              </span>
            )}

            <div
              className={cn(
                "inline-flex items-center gap-2 rounded-full border px-3 py-1 font-mono text-[11px] font-semibold",
                healthQuery.isLoading
                  ? "border-slate-700 bg-slate-900 text-slate-400"
                  : isHealthy
                    ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                    : "border-rose-500/40 bg-rose-500/15 text-rose-300"
              )}
            >
              <Activity className="h-3.5 w-3.5" />
              <span>
                {healthQuery.isLoading
                  ? "API CHECKING..."
                  : isHealthy
                    ? "API ONLINE"
                    : "API OFFLINE"}
              </span>
            </div>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="mx-auto max-w-[1440px] px-5 py-6">
        <Routes>
          <Route path="/" element={<Navigate to="/arbitrate" replace />} />
          <Route path="/arbitrate" element={<ArbitrationConsolePage />} />
          <Route path="/verdicts" element={<VerdictWallPage />} />
          <Route path="/attribution" element={<AttributionPage />} />
          <Route path="*" element={<Navigate to="/arbitrate" replace />} />
        </Routes>
      </main>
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
