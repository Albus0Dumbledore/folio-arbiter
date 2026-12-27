import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export type DecimalLike = string | number | null | undefined;

export function toNumber(val: DecimalLike): number | null {
  if (val === null || val === undefined || val === "") return null;
  const n = typeof val === "number" ? val : Number(val);
  return Number.isFinite(n) ? n : null;
}

export function fmtUsd(val: DecimalLike, decimals = 2): string {
  const n = toNumber(val);
  if (n === null) return "—";
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  }).format(n);
}

export function fmtPct(val: DecimalLike, decimals = 2, signed = false): string {
  const n = toNumber(val);
  if (n === null) return "—";
  const prefix = signed && n > 0 ? "+" : "";
  return `${prefix}${n.toFixed(decimals)}%`;
}

export function fmtNum(val: DecimalLike, maxDecimals = 4): string {
  const n = toNumber(val);
  if (n === null) return "—";
  return new Intl.NumberFormat("en-US", {
    minimumFractionDigits: 0,
    maximumFractionDigits: maxDecimals,
  }).format(n);
}

export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toISOString().replace("T", " ").slice(0, 19) + " UTC";
}

export function shortHash(hash: string | null | undefined, len = 12): string {
  if (!hash) return "—";
  if (hash === "GENESIS") return "GENESIS";
  return hash.slice(0, len);
}
