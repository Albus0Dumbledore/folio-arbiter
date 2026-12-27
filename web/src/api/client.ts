import type {
  AccountProfile,
  AddNotePayload,
  ArbitrationRunView,
  ArbitrationSubmitPayload,
  AttributionComparisonReport,
  BindTradePayload,
  HealthResponse,
  PPTradeItem,
  PostVerdictNote,
} from "./types";

const BASE = "/api/v1";

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });

  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const err = await res.json();
      if (err?.detail) {
        detail =
          typeof err.detail === "string"
            ? err.detail
            : JSON.stringify(err.detail);
      }
    } catch {
      // ignore non-json error response
    }
    throw new Error(detail);
  }

  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

function qs(
  params: Record<string, string | number | boolean | undefined | null>
): string {
  const sp = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== "") sp.set(k, String(v));
  });
  const s = sp.toString();
  return s ? `?${s}` : "";
}

function unwrapList<T>(raw: T[] | { items?: T[]; accounts?: T[]; trades?: T[] }): T[] {
  if (Array.isArray(raw)) return raw;
  if (Array.isArray(raw.items)) return raw.items;
  if (Array.isArray(raw.accounts)) return raw.accounts;
  if (Array.isArray(raw.trades)) return raw.trades;
  return [];
}

export const api = {
  health: () => req<HealthResponse>("/health"),

  listAccounts: async (): Promise<AccountProfile[]> => {
    const raw = await req<AccountProfile[] | { accounts: AccountProfile[]; items?: AccountProfile[] }>(
      "/accounts"
    );
    return unwrapList(raw);
  },

  submitArbitration: (payload: ArbitrationSubmitPayload) =>
    req<ArbitrationRunView>("/arbitrations", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  listArbitrations: async (params?: {
    validity_status?: string;
    mode?: string;
    ticker?: string;
    limit?: number;
  }): Promise<ArbitrationRunView[]> => {
    const raw = await req<
      ArbitrationRunView[] | { items: ArbitrationRunView[]; total?: number }
    >(`/arbitrations${qs(params ?? {})}`);
    return unwrapList(raw);
  },

  getArbitration: (runId: string) =>
    req<ArbitrationRunView>(`/arbitrations/${encodeURIComponent(runId)}`),

  getCardPngUrl: (runId: string) =>
    `${BASE}/arbitrations/${encodeURIComponent(runId)}/card.png`,

  addPostVerdictNote: (runId: string, payload: AddNotePayload) =>
    req<PostVerdictNote | { note: PostVerdictNote; notes?: PostVerdictNote[] }>(
      `/arbitrations/${encodeURIComponent(runId)}/notes`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),

  getAttributionSummary: () =>
    req<AttributionComparisonReport>("/attributions/summary"),

  listPPTrades: async (): Promise<PPTradeItem[]> => {
    const raw = await req<
      PPTradeItem[] | { trades?: PPTradeItem[]; items?: PPTradeItem[] }
    >("/attributions/pp-trades");
    return unwrapList(raw);
  },

  bindTrade: (payload: BindTradePayload) =>
    req<Record<string, unknown>>("/attributions/bind", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  refreshCounterfactual: () =>
    req<Record<string, unknown>>("/attributions/refresh-counterfactual", {
      method: "POST",
    }),
};
